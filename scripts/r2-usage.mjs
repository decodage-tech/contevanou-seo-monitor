#!/usr/bin/env node
/**
 * R2 容量・無料枠監視（読み取りのみ）
 *
 * プレフィックス別にオブジェクト数と合計バイトを集計し、
 * 10 GB-month の無料枠に対する使用率を出す（要件12）。
 *
 * 環境変数:
 *   R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET
 *   WARN_GB=7   FAIL_GB=9
 *
 * 終了コード: 0=正常, 1=FAIL_GB 超過
 */

import { S3Client, ListObjectsV2Command } from "@aws-sdk/client-s3";

const ACCOUNT_ID = process.env.R2_ACCOUNT_ID;
const BUCKET = process.env.R2_BUCKET || "contevanou-backup";
const WARN_GB = Number(process.env.WARN_GB || 7);
const FAIL_GB = Number(process.env.FAIL_GB || 9);
const FREE_TIER_GB = 10;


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

const PREFIXES = ["daily/", "weekly/", "protected/", "source/", "restore/", "state/"];

async function sumPrefix(prefix) {
  let count = 0;
  let bytes = 0;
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
    for (const o of r.Contents || []) {
      count++;
      bytes += o.Size || 0;
    }
    token = r.IsTruncated ? r.NextContinuationToken : undefined;
  } while (token);
  return { count, bytes };
}

async function main() {
  const rows = [];
  let totalBytes = 0;

  for (const p of PREFIXES) {
    const { count, bytes } = await sumPrefix(p);
    totalBytes += bytes;
    rows.push({ prefix: p, objects: count, gb: bytes / 1e9 });
  }

  const totalGb = (await sumPrefix("")).bytes / 1e9;
  const pct = (totalGb / FREE_TIER_GB) * 100;

  const pad = (s, n) => String(s).padEnd(n);
  console.log(`bucket=${BUCKET}`);
  console.log(pad("prefix", 14) + pad("objects", 10) + "GB now");
  console.log("-".repeat(36));
  for (const r of rows) {
    console.log(pad(r.prefix, 14) + pad(r.objects, 10) + r.gb.toFixed(4));
  }
  console.log("-".repeat(36));
  console.log(
    pad("TOTAL", 14) + pad("", 10) + `${totalGb.toFixed(4)} GB (${pct.toFixed(1)}% of ${FREE_TIER_GB} GB free)`
  );

  console.log("Point-in-time bucket usage only; billing and account-wide usage must be checked separately.");

  if (totalGb >= FAIL_GB) {
    console.error(`FAIL: ${totalGb.toFixed(2)} GB >= ${FAIL_GB} GB threshold`);
    process.exit(1);
  }
  if (totalGb >= WARN_GB) {
    console.warn(`WARN: ${totalGb.toFixed(2)} GB >= ${WARN_GB} GB threshold`);
  }
}

main().catch((e) => {
  console.error(`FATAL: ${e?.message || e}`);
  process.exit(1);
});
