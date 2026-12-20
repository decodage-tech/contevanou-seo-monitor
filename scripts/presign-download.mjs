#!/usr/bin/env node
/**
 * R2 ダウンロードリンク（presigned URL）発行
 *
 * バケットは非公開のまま。短命の署名付き URL だけを発行する。
 * 署名付き URL は S3 API エンドポイントでのみ有効（カスタムドメイン不可）。
 *
 * 必要な環境変数:
 *   R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY
 *   R2_BUCKET (default: contevanou-backup)
 *
 * 使い方:
 *   node scripts/presign-download.mjs restore/latest.json
 *   node scripts/presign-download.mjs --latest                  # latest.json が参照する全オブジェクト
 *   node scripts/presign-download.mjs --list=protected/current/ # キー一覧（URL は発行しない）
 *   node scripts/presign-download.mjs --latest --expires=3600 --out=urls.txt
 *
 * 注意:
 *   - 発行した URL は「その時間だけ誰でも取得できる」資格情報。ログ・Issue・チャットに貼らない。
 *   - --out で書き出すファイルは 0600 で作成する。
 *   - 既定の有効期限は 900 秒（15分）。R2 の上限は 604800 秒（7日）。
 */

import { validateLatestShape } from "./lib/backup-core.mjs";
import { writeFileSync } from "node:fs";
import {
  S3Client,
  GetObjectCommand,
  ListObjectsV2Command,
} from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";

const MAX_EXPIRES = 604800;

function req(name) {
  const v = process.env[name];
  if (!v) {
    console.error(`missing env: ${name}`);
    process.exit(1);
  }
  return v;
}

const ACCOUNT_ID = req("R2_ACCOUNT_ID");
const BUCKET = process.env.R2_BUCKET || "contevanou-backup";

const args = process.argv.slice(2);
const flags = {};
const positional = [];
for (const a of args) {
  if (a.startsWith("--")) {
    const [k, v = "true"] = a.replace(/^--/, "").split("=");
    flags[k] = v;
  } else {
    positional.push(a);
  }
}

const expiresIn = Math.min(Number(flags.expires || 900), MAX_EXPIRES);
if (!Number.isFinite(expiresIn) || expiresIn <= 0) {
  console.error("invalid --expires");
  process.exit(1);
}

const s3 = new S3Client({
  region: "auto",
  endpoint: `https://${ACCOUNT_ID}.r2.cloudflarestorage.com`,
  credentials: {
    accessKeyId: req("R2_ACCESS_KEY_ID"),
    secretAccessKey: req("R2_SECRET_ACCESS_KEY"),
  },
});

async function getJson(key) {
  const r = await s3.send(new GetObjectCommand({ Bucket: BUCKET, Key: key }));
  const chunks = [];
  for await (const c of r.Body) chunks.push(c);
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

async function listKeys(prefix) {
  const out = [];
  let token;
  do {
    const r = await s3.send(
      new ListObjectsV2Command({
        Bucket: BUCKET,
        Prefix: prefix,
        ContinuationToken: token,
        MaxKeys: 1000,
      })
    );
    for (const o of r.Contents || []) out.push({ key: o.Key, size: o.Size });
    token = r.IsTruncated ? r.NextContinuationToken : undefined;
  } while (token);
  return out;
}

async function presign(key) {
  return getSignedUrl(s3, new GetObjectCommand({ Bucket: BUCKET, Key: key }), { expiresIn });
}

async function main() {
  // ---- キー一覧モード（URL は出さない）
  if (flags.list) {
    const prefix = flags.list === "true" ? "" : flags.list;
    const keys = await listKeys(prefix);
    console.log(`bucket=${BUCKET} prefix="${prefix}" objects=${keys.length}`);
    for (const k of keys) console.log(`${String(k.size).padStart(10)}  ${k.key}`);
    return;
  }

  // ---- 対象キーの決定
  let keys;
  if (flags.latest) {
    const latest = await getJson("restore/latest.json");
    if (validateLatestShape(latest).length) throw Error("invalid latest manifest");
    keys = Object.values(latest.objects || {})
      .map((v) => v.key)
      .filter(Boolean);
    if (!keys.length) {
      console.error("restore/latest.json has no object references");
      process.exit(1);
    }
    console.log(`# generation=${latest.generation} objects=${keys.length} expiresIn=${expiresIn}s`);
  } else if (positional.length) {
    keys = positional;
  } else {
    console.error(
      "usage: presign-download.mjs <key> | --latest | --list=<prefix> [--expires=900] [--out=file]"
    );
    process.exit(1);
  }

  // ---- 発行
  const lines = [];
  for (const key of keys) {
    const url = await presign(key);
    lines.push(flags.json === "true" ? JSON.stringify({ key, url, expiresIn }) : url);
  }

  const body = lines.join("\n") + "\n";

  if (flags.out) {
    writeFileSync(flags.out, body, { mode: 0o600, flag: "wx" });
    console.log(`wrote ${lines.length} URL(s) to ${flags.out} (mode 0600)`);
    console.log("このファイルは共有しないこと。不要になったら削除する。");
  } else {
    if (process.env.CI || !process.stdout.isTTY) throw Error("signed URLs require a private terminal or --out");
    process.stdout.write(body);
    console.error(
      `\n# ${lines.length} URL(s), valid for ${expiresIn}s. 共有・貼り付け禁止。`
    );
  }
}

main().catch((e) => {
  console.error(`FATAL: ${e?.message || e}`);
  process.exit(1);
});
