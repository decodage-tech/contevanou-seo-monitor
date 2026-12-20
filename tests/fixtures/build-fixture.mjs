#!/usr/bin/env node
/**
 * オフライン復旧テスト用フィクスチャ生成（R2 不要）
 *
 *   node tests/fixtures/build-fixture.mjs
 *   node scripts/verify-restore-local.mjs --dir=tests/fixtures/sample
 *
 * tests/fixtures/sample/ に manifest.json と日英のサンプルオブジェクトを作る。
 * 本番データは一切含まない（すべて合成文字列）。
 */

import { createHash } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = join(HERE, "sample");

const sha256 = (buf) => createHash("sha256").update(buf).digest("hex");

const FILES = {
  "ja/aeo/agents.md": "# CONTÉVANOU\nサンプル agents.md（合成データ）\n",
  "ja/aeo/llms.txt": "# llms.txt (ja)\n- /products/*\n",
  "ja/aeo/llms-full.txt": "# llms-full (ja)\n" + "日本語のダミー本文。\n".repeat(20),
  "ja/kb/llms-full.txt": "# KB (ja)\n" + "ダミー文書。\n".repeat(50),
  "ja/sitemap/sitemap-index.xml":
    '<?xml version="1.0"?><sitemapindex><sitemap><loc>https://sitemaps.contevanou.com/sitemap-1.xml</loc></sitemap></sitemapindex>',
  "ja/sitemap/sitemap-1.xml":
    '<?xml version="1.0"?><urlset><url><loc>https://www.contevanou.com/</loc></url></urlset>',
  "en/aeo/agents.md": "# CONTÉVANOU (EN)\nsample agents.md (synthetic)\n",
  "en/aeo/llms.txt": "# llms.txt (en)\n- /products/*\n",
  "en/aeo/llms-full.txt": "# llms-full (en)\n" + "English dummy body.\n".repeat(20),
  "en/kb/llms-full.txt": "# KB (en)\n" + "Dummy document.\n".repeat(50),
  "_shared/ai-delivery.json": JSON.stringify(
    {
      schema: 1,
      synthesized: true,
      files: {
        "www.contevanou.com/agents.md": "0".repeat(64),
        "www.contevanou.com/llms.txt": "0".repeat(64),
        "www.contevanou.com/llms-full.txt": "0".repeat(64),
        "en.contevanou.com/agents.md": "0".repeat(64),
        "en.contevanou.com/llms.txt": "0".repeat(64),
        "en.contevanou.com/llms-full.txt": "0".repeat(64),
      },
    },
    null,
    2
  ),
};

const objects = {};

for (const [key, text] of Object.entries(FILES)) {
  const buf = Buffer.from(text);
  const p = join(OUT, key);
  mkdirSync(dirname(p), { recursive: true });
  writeFileSync(p, buf);
  objects[key] = {
    sha256: sha256(buf),
    bytes: buf.length,
    kind: key.includes("/kb/") ? "kb" : key.includes("/sitemap/") ? "sitemap" : key.endsWith("ai-delivery.json") ? "manifest" : "aeo",
    locale: key.startsWith("ja/") ? "ja" : key.startsWith("en/") ? "en" : "_shared",
    source: "fixture",
  };
}

const manifest = {
  schema: 2,
  generation: "fixture/local",
  mode: "daily",
  runId: "fixture",
  startedAt: new Date().toISOString(),
  changed: Object.keys(objects),
  unchanged: [],
  objects,
  weekly: null,
  weeklySkipped: false,
  freshnessGate: { checked: false },
};

writeFileSync(join(OUT, "manifest.json"), JSON.stringify(manifest, null, 2));

console.log(`fixture written: ${OUT}`);
console.log(`objects: ${Object.keys(objects).length}`);
console.log(`verify with: node scripts/verify-restore-local.mjs --dir=${OUT}`);
