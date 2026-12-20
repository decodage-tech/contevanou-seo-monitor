/**
 * 再発防止テスト（CI 用）
 *
 *   node --test tests/
 *
 * 1. 許可リストに禁止対象（予約・秘密・トークン等）が混入していないか
 * 2. コード / 設定 / ワークフローに秘密値が書かれていないか
 * 3. ワークフローが main 限定・二重実行防止になっているか
 *
 * docs/ と tests/ は「伏せ字の例示」を含むため走査対象から除外する。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, extname } from "node:path";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";
import { SECRET_PATTERNS, scanContent } from "../scripts/lib/backup-core.mjs";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");

const SCAN_DIRS = ["scripts", "config", ".github/workflows"];
const SCAN_EXT = new Set([".mjs", ".js", ".json", ".yml", ".yaml", ".disabled", ".py"]);

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (SCAN_EXT.has(extname(p))) out.push(p);
  }
  return out;
}

const files = SCAN_DIRS.flatMap((d) => walk(join(ROOT, d)));

test("走査対象ファイルが存在する", () => {
  assert.ok(files.length >= 5, `found ${files.length} files`);
});

test("コード・設定・ワークフローに秘密値が無い", () => {
  const hits = [];
  for (const f of files) {
    const text = readFileSync(f, "utf8");
    const r = scanContent(text, { allowEmails: ["info@contevanou.com"] });
    for (const b of r.blocking) hits.push(`${f}: ${b.pattern}`);
  }
  assert.deepEqual(hits, []);
});

test("許可リストに禁止対象が混入していない（要件9・10）", () => {
  const allowlist = JSON.parse(readFileSync(join(ROOT, "config/backup-allowlist.json"), "utf8"));
  const forbidden = [/reservation/i, /turnstile/i, /secret/i, /token/i, /checkout/i, /cart/i, /account/i];
  for (const s of allowlist.sources) {
    for (const re of forbidden) {
      assert.ok(!re.test(s.url), `forbidden source in allowlist: ${s.url}`);
    }
  }
  // 予約系ホストは絶対に対象外
  assert.ok(!allowlist.sources.some((s) => s.url.includes("reserve.contevanou.com")));
});

test("許可リストの全ソースが日英いずれかに割り当てられている", () => {
  const allowlist = JSON.parse(readFileSync(join(ROOT, "config/backup-allowlist.json"), "utf8"));
  for (const s of allowlist.sources) {
    assert.ok(["ja", "en"].includes(s.locale), `${s.url}: locale must be ja|en`);
    assert.ok(s.kind && s.name, `${s.url}: kind/name required`);
  }
  assert.equal(allowlist.sources.filter((s) => s.locale === "ja").length, 3);
  assert.equal(allowlist.sources.filter((s) => s.locale === "en").length, 3);
});

test("R2 トークン設定にトークン値が書かれていない", () => {
  const cfg = JSON.parse(readFileSync(join(ROOT, "config/r2-token.json"), "utf8"));
  const keys = Object.keys(cfg).map((k) => k.toLowerCase());
  for (const k of keys) {
    assert.ok(!/secret|accesskey|tokenvalue|password/.test(k), `suspicious key: ${k}`);
  }
  assert.equal(cfg.expiresAt, null, "No invented expiry date; runtime env required");
});

test("ワークフローは main 限定・二重実行防止・同期成功のみ（要件6・7）", () => {
  const wf = readFileSync(join(ROOT, ".github/workflows/r2-backup.yml"), "utf8");
  assert.match(wf, /concurrency:/);
  assert.match(wf, /cancel-in-progress:\s*false/);
  assert.match(wf, /branches:\s*\[main\]/);
  assert.match(wf, /head_branch\s*==\s*'main'/);
  assert.match(wf, /conclusion\s*==\s*'success'/);
  assert.match(wf, /decodage-tech\/contevanou-seo-monitor/);
  assert.match(wf, /CONTÉVANOU KB release/);
  assert.match(wf, /contevanou-ai-sync\.yml/);
  assert.match(wf, /run:\s*npm test/);
});

test("ワークフローに秘密値が直書きされていない", () => {
  const wf = readFileSync(join(ROOT, ".github/workflows/r2-backup.yml"), "utf8");
  // secrets.* 参照のみ許可。直書きの長い英数字列を検出
  const suspicious = wf.match(/(?:ACCESS_KEY|SECRET|TOKEN)\s*[:=]\s*["']?[A-Za-z0-9/+_-]{20,}/g) || [];
  assert.deepEqual(suspicious, []);
});

test("SECRET_PATTERNS は Turnstile 秘密鍵を検出できる", () => {
  const sample = "0x4AAAAAA" + "A".repeat(20);
  const r = scanContent(sample);
  assert.ok(r.blocking.some((b) => b.pattern === "turnstile_secret"));
  assert.ok(SECRET_PATTERNS.length >= 6);
});

test("a URL slug and a credential in another list item are separate fields", () => {
  const marker = "x".repeat(40);
  assert.equal(scanContent('/blogs/' + marker + ',/story/secret').blocking.length, 0);
  for (const sample of ['token=' + marker, marker + ' secret', 'cfut_' + marker]) {
    assert(scanContent(sample).blocking.some(b => b.pattern === "cloudflare_token"));
  }
});
