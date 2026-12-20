#!/usr/bin/env node
/**
 * 復旧テスト（読み取りのみ）
 *
 * - restore/latest.json の構造検証
 * - 参照先キーが全て存在するか（要件3）
 * - 全オブジェクトの SHA-256 照合（要件5）
 * - 任意世代（daily/ weekly/）の検証
 *
 * 1件でも不一致・欠落なら exit 1。
 *
 * 使い方:
 *   node scripts/verify-restore.mjs
 *   node scripts/verify-restore.mjs --generation=daily/2026/12/19
 *   node scripts/verify-restore.mjs --generation=weekly/2026-W51
 *   node scripts/verify-restore.mjs --refs-only     # 参照先の存在確認だけ
 *   node scripts/verify-restore.mjs --sample=5
 */

import { createHash } from "node:crypto";
import {
  S3Client,
  GetObjectCommand,
  HeadObjectCommand,
} from "@aws-sdk/client-s3";
import { safeKey } from "./lib/commit-snapshot.mjs";
import { validateLatestShape, referencedKeys } from "./lib/backup-core.mjs";

const ACCOUNT_ID = process.env.R2_ACCOUNT_ID;
const BUCKET = process.env.R2_BUCKET || "contevanou-backup";
if (!ACCOUNT_ID) {
  console.error("missing env: R2_ACCOUNT_ID");
  process.exit(1);
}

const s3 = new S3Client({
  region: "auto",
  endpoint: `https://${ACCOUNT_ID}.r2.cloudflarestorage.com`,
  credentials: {
    accessKeyId: process.env.R2_ACCESS_KEY_ID,
    secretAccessKey: process.env.R2_SECRET_ACCESS_KEY,
  },
});

const args = Object.fromEntries(
  process.argv.slice(2).map((a) => {
    const [k, v = "true"] = a.replace(/^--/, "").split("=");
    return [k, v];
  })
);

async function get(key) {
  const r = await s3.send(new GetObjectCommand({ Bucket: BUCKET, Key: key }));
  const chunks = [];
  for await (const c of r.Body) chunks.push(c);
  return Buffer.concat(chunks);
}

async function exists(key) {
  try {
    await s3.send(new HeadObjectCommand({ Bucket: BUCKET, Key: key }));
    return true;
  } catch {
    return false;
  }
}

function sha256(buf) {
  return createHash("sha256").update(buf).digest("hex");
}

async function main() {
  const latest = JSON.parse((await get("restore/latest.json")).toString("utf8"));

  // ---- 1. 構造検証
  const shape = validateLatestShape(latest);
  if (shape.length) {
    console.error("latest.json shape INVALID:");
    for (const p of shape) console.error(`  - ${p}`);
    process.exit(1);
  }
  console.log(`latest.json: schema=${latest.schema} generation=${latest.generation} weekly=${latest.weekly}`);

  // ---- 2. 参照先の存在検証（要件3）
  const refs = referencedKeys(latest);
  const missing = [];
  for (const k of refs) {
    if (!(await exists(k))) missing.push(k);
  }
  if (missing.length) {
    console.error(`REFERENCE CHECK FAILED (${missing.length}/${refs.length} missing):`);
    for (const m of missing) console.error(`  - ${m}`);
    process.exit(1);
  }
  console.log(`reference check: ${refs.length}/${refs.length} keys exist`);

  if (args["refs-only"]) {
    console.log("RESULT: PASS (refs only)");
    return;
  }

  // ---- 3. ハッシュ検証
  let entries;
  if (args.generation) {
    if (!safeKey(args.generation) || !/^(daily|weekly|protected\/generations)\//.test(args.generation)) throw Error("invalid generation");
    const manifest = JSON.parse((await get(`${args.generation}/manifest.json`)).toString("utf8"));
    entries = Object.entries(manifest.objects).map(([k, v]) => [k, v, `${args.generation}/${k}`]);
  } else {
    entries = Object.entries(latest.objects).map(([k, v]) => [k, v, v.key]);
  }

  if (!entries.length || entries.some(([key,v])=>!safeKey(key)||!v||!Number.isSafeInteger(v.bytes)||v.bytes<=0||!/^([a-f0-9]{64})$/.test(v.sha256))) throw Error("invalid or empty manifest");
  if (args.sample) {const n=Number(args.sample);if(!Number.isSafeInteger(n)||n<1)throw Error("invalid sample count"); entries = entries.slice(0,n); }

  const rows = [];
  let failed = 0;

  for (const [key, want, fullKey] of entries) {
    try {
      const buf = await get(fullKey);
      const got = sha256(buf);
      const ok = got === want.sha256 && buf.length === want.bytes;
      if (!ok) failed++;
      rows.push({ key, bytes: buf.length, expect: want.bytes, status: ok ? "PASS" : "FAIL" });
    } catch (e) {
      failed++;
      rows.push({ key, bytes: "-", expect: want.bytes, status: `ERROR ${e.name}` });
    }
  }

  const pad = (s, n) => String(s).padEnd(n);
  console.log("");
  console.log(pad("object", 34) + pad("bytes", 10) + pad("expect", 10) + "status");
  console.log("-".repeat(66));
  for (const r of rows) console.log(pad(r.key, 34) + pad(r.bytes, 10) + pad(r.expect, 10) + r.status);

  console.log("");
  if (failed) {
    console.error(`RESULT: FAIL (${failed}/${rows.length} objects)`);
    process.exit(1);
  }
  console.log(`RESULT: PASS (${rows.length}/${rows.length} objects)`);
}

main().catch((e) => {
  console.error(`FATAL: ${e?.message || e}`);
  process.exit(1);
});
