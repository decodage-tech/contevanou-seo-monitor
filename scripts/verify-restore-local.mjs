#!/usr/bin/env node
/**
 * オフライン復旧テスト（R2 不要）
 *
 * ローカルに展開したバックアップ（manifest.json + オブジェクト）を
 * SHA-256 とバイト数で検証する。R2 開設前でも復旧手順を演習できる。
 *
 * 使い方:
 *   node scripts/verify-restore-local.mjs --dir=./fixture
 *   node scripts/verify-restore-local.mjs --dir=./fixture --manifest=./fixture/manifest.json
 *
 * ディレクトリ構成（manifest.json の objects キーと一致させる）:
 *   fixture/
 *     manifest.json
 *     ja/aeo/agents.md
 *     ja/kb/llms-full.txt
 *     ...
 */

import { createHash } from "node:crypto";
import { safeKey } from "./lib/commit-snapshot.mjs";
import { readFileSync, existsSync, statSync, realpathSync } from "node:fs";
import { join, resolve, relative, isAbsolute } from "node:path";

const args = Object.fromEntries(
  process.argv.slice(2).map((a) => {
    const [k, v = "true"] = a.replace(/^--/, "").split("=");
    return [k, v];
  })
);

const dir = resolve(args.dir || ".");
const manifestPath = resolve(args.manifest || join(dir, "manifest.json"));

if (!existsSync(manifestPath)) {
  console.error(`manifest not found: ${manifestPath}`);
  process.exit(1);
}

const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const objects = manifest.objects || {};

if (!Object.keys(objects).length) {
  console.error("manifest.objects is empty");
  process.exit(1);
}

const sha256 = (buf) => createHash("sha256").update(buf).digest("hex");

const rows = [];
let failed = 0;

for (const [key, want] of Object.entries(objects)) {
  if (!safeKey(key)) { failed++; rows.push({ key: "[unsafe key]", status: "FAIL", bytes: "-", expect: "-" }); continue; }
  const p = join(dir, key);
  if (!existsSync(p) || !statSync(p).isFile()) {
    failed++;
    rows.push({ key, bytes: "-", expect: want.bytes, status: "MISSING" });
    continue;
  }
  const rel = relative(realpathSync(dir), realpathSync(p));
  if (rel.startsWith("..") || isAbsolute(rel)) { failed++; rows.push({key, bytes:"-", expect:want.bytes,status:"OUTSIDE"}); continue; }
  const buf = readFileSync(p);
  const got = sha256(buf);
  const ok = got === want.sha256 && buf.length === want.bytes;
  if (!ok) failed++;
  rows.push({
    key,
    bytes: buf.length,
    expect: want.bytes,
    status: ok ? "PASS" : "FAIL",
  });
}

const pad = (s, n) => String(s).padEnd(n);
console.log(`dir=${dir}`);
console.log(pad("object", 34) + pad("bytes", 10) + pad("expect", 10) + "status");
console.log("-".repeat(66));
for (const r of rows) console.log(pad(r.key, 34) + pad(r.bytes, 10) + pad(r.expect, 10) + r.status);

console.log("");
if (failed) {
  console.error(`RESULT: FAIL (${failed}/${rows.length} objects)`);
  process.exit(1);
}
console.log(`RESULT: PASS (${rows.length}/${rows.length} objects)`);
