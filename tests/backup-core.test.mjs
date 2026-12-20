/**
 * backup-core のユニットテスト
 *
 *   node --test tests/
 *
 * ネットワーク / R2 へのアクセスは行わない。
 */

import test from "node:test";
import assert from "node:assert/strict";
import {
  sha256,
  datePrefix,
  isoWeekPrefix,
  localeForHost,
  keyFor,
  isAllowed,
  isAllowedSitemapChild,
  scanContent,
  redact,
  sanityCheck,
  diffObjects,
  buildLatest,
  referencedKeys,
  validateLatestShape,
  tokenExpiryStatus,
  PROTECTED_CURRENT,
} from "../scripts/lib/backup-core.mjs";

const ALLOWLIST = {
  sources: [
    { url: "https://www.contevanou.com/llms.txt", locale: "ja", kind: "aeo", name: "llms.txt" },
    { url: "https://en.contevanou.com/llms.txt", locale: "en", kind: "aeo", name: "llms.txt" },
  ],
  sitemapIndex: { url: "https://sitemaps.contevanou.com/sitemap.xml", locale: "ja" },
};

const obj = (key, text, kind = "aeo", locale = "ja") => ({
  key,
  buf: Buffer.from(text),
  kind,
  locale,
  source: `https://example.test/${key}`,
});

// ---------------------------------------------------------------- keys

test("datePrefix は JST 日付を daily/YYYY/MM/DD にする", () => {
  assert.equal(datePrefix(new Date("2026-12-19T03:00:00Z")), "daily/2026/12/19");
  assert.equal(datePrefix(new Date("2026-01-05T00:00:00Z")), "daily/2026/01/05");
});

test("isoWeekPrefix は ISO 週番号を返す", () => {
  assert.equal(isoWeekPrefix(new Date("2026-12-19T00:00:00Z")), "weekly/2026-W51");
});

test("localeForHost は日英を分離する", () => {
  assert.equal(localeForHost("www.contevanou.com"), "ja");
  assert.equal(localeForHost("contevanou.com"), "ja");
  assert.equal(localeForHost("en.contevanou.com"), "en");
  assert.equal(localeForHost("evil.example.com"), null);
});

test("keyFor は locale を必ず前置する", () => {
  assert.equal(keyFor({ locale: "ja", kind: "kb", name: "llms-full.txt" }), "ja/kb/llms-full.txt");
  assert.equal(keyFor({ locale: "en", kind: "kb", name: "llms-full.txt" }), "en/kb/llms-full.txt");
  assert.throws(() => keyFor({ locale: "fr", kind: "kb", name: "x" }));
  assert.throws(() => keyFor({ locale: "ja", kind: "", name: "x" }));
});

// ---------------------------------------------------------------- allowlist

test("許可リストに無い URL は拒否する（要件9）", () => {
  assert.equal(isAllowed("https://www.contevanou.com/llms.txt", ALLOWLIST), true);
  assert.equal(isAllowed("https://www.contevanou.com/checkout", ALLOWLIST), false);
  assert.equal(isAllowed("https://reserve.contevanou.com/api/reservations", ALLOWLIST), false);
});

test("サイトマップの子は索引ホスト配下のみ許可", () => {
  assert.equal(isAllowedSitemapChild("https://sitemaps.contevanou.com/sitemap-1.xml", ALLOWLIST), true);
  assert.equal(isAllowedSitemapChild("https://evil.example.com/sitemap-1.xml", ALLOWLIST), false);
  assert.equal(isAllowedSitemapChild("https://sitemaps.contevanou.com/secret.txt", ALLOWLIST), false);
});

// ---------------------------------------------------------------- contamination

test("Turnstile 秘密鍵の混入を検出する（要件10）", () => {
  const r = scanContent("key=0x4AAAAAA" + "T".repeat(20));
  assert.equal(r.blocking.length, 1);
  assert.equal(r.blocking[0].pattern, "turnstile_secret");
});

test("秘密鍵・AWS キー・JWT・Bearer を検出する", () => {
  const cases = [
    "-----BEGIN RSA " + "PRIVATE KEY-----",
    "AKIA" + "Z".repeat(16),
    "eyJ" + "X".repeat(15) + "." + "Y".repeat(15) + "." + "Z".repeat(15),
    "Authorization: Bearer " + "a".repeat(30),
  ];
  for (const c of cases) {
    assert.ok(scanContent(c).blocking.length > 0, `not detected: ${c}`);
  }
});

test("公開テキストはブロックしない", () => {
  const r = scanContent("# 商品紹介\n当店は日本酒を販売しています。");
  assert.equal(r.blocking.length, 0);
  assert.equal(r.warnings.length, 0);
});

test("メールは警告のみ、許可済みアドレスは除外する", () => {
  const text = "お問い合わせ: team@example.invalid / demo@example.invalid";
  const r = scanContent(text, { allowEmails: ["team@example.invalid"] });
  assert.equal(r.blocking.length, 0);
  assert.equal(r.warnings.length, 1);
  assert.equal(r.warnings[0].pattern, "email");
  assert.equal(r.warnings[0].count, 1);
});

test("redact は値を露出させない", () => {
  const out = redact("0x4AAAAAA" + "T".repeat(30));
  assert.ok(!out.includes("T".repeat(12)));
  assert.ok(out.startsWith("0x4A"));
});

// ---------------------------------------------------------------- sanity

test("空オブジェクトを検出する", () => {
  const problems = sanityCheck([obj("ja/aeo/llms.txt", "")], null);
  assert.ok(problems.some((p) => p.includes("empty")));
});

test("llms-full.txt の急減を異常とみなす（要件: 不完全データ防止）", () => {
  const prev = { objects: { "ja/kb/llms-full.txt": { bytes: 1000 } } };
  const objects = [
    obj("ja/kb/llms-full.txt", "x".repeat(500), "kb"),
    obj("en/kb/llms-full.txt", "x".repeat(1000), "kb"),
  ];
  const problems = sanityCheck(objects, prev);
  assert.ok(problems.some((p) => p.includes("shrunk")));
});

test("サイトマップでない XML を検出する", () => {
  const objects = [obj("ja/sitemap/sitemap-index.xml", "<html></html>", "sitemap")];
  const problems = sanityCheck(objects, null);
  assert.ok(problems.some((p) => p.includes("not a sitemap")));
});

test("AI 配信マニフェストが 6 件でない場合を検出する", () => {
  const manifest = obj(
    "_shared/ai-delivery.json",
    JSON.stringify({ files: { a: "1", b: "2" } }),
    "manifest",
    "_shared"
  );
  const problems = sanityCheck([manifest], null);
  assert.ok(problems.some((p) => p.includes("expected 6 files, got 2")));
});

test("日英どちらか欠けると異常", () => {
  const problems = sanityCheck([obj("ja/aeo/llms.txt", "a")], null);
  assert.ok(problems.some((p) => p.includes("en/: no objects")));
});

// ---------------------------------------------------------------- diff

test("内容が同一なら changed は 0（要件: 変更時のみ新世代）", () => {
  const objects = [obj("ja/aeo/llms.txt", "same")];
  const prev = { objects: { "ja/aeo/llms.txt": { sha256: sha256(Buffer.from("same")) } } };
  const { changed, unchanged } = diffObjects(objects, prev);
  assert.equal(changed.length, 0);
  assert.equal(unchanged.length, 1);
});

test("内容が変われば changed に入る", () => {
  const objects = [obj("ja/aeo/llms.txt", "new")];
  const prev = { objects: { "ja/aeo/llms.txt": { sha256: sha256(Buffer.from("old")) } } };
  const { changed } = diffObjects(objects, prev);
  assert.equal(changed.length, 1);
  assert.equal(changed[0].sha256, sha256(Buffer.from("new")));
});

// ---------------------------------------------------------------- latest.json

const sampleObjects = () => {
  const objects = [
    obj("ja/aeo/agents.md", "ja agents"),
    obj("ja/aeo/llms.txt", "ja llms"),
    obj("ja/aeo/llms-full.txt", "ja full", "kb"),
    obj("ja/kb/llms-full.txt", "ja kb", "kb"),
    obj("ja/sitemap/sitemap-index.xml", "<urlset><url></url></urlset>", "sitemap"),
    obj("en/aeo/agents.md", "en agents", "aeo", "en"),
    obj("en/aeo/llms.txt", "en llms", "aeo", "en"),
    obj("en/aeo/llms-full.txt", "en full", "kb", "en"),
    obj("en/kb/llms-full.txt", "en kb", "kb", "en"),
    obj("_shared/ai-delivery.json", JSON.stringify({ files: { a: 1, b: 2, c: 3, d: 4, e: 5, f: 6 } }), "manifest", "_shared"),
  ];
  diffObjects(objects, null);
  return objects;
};

test("latest.json は protected/current を参照する（要件2）", () => {
  const latest = buildLatest({ generation: "daily/2026/12/19", weekly: "weekly/2026-W51", objects: sampleObjects(), verifiedAt: "2026-12-19T00:00:00Z" });
  for (const v of Object.values(latest.objects)) {
    assert.ok(v.key.startsWith(`${PROTECTED_CURRENT}/`), `not protected: ${v.key}`);
  }
  assert.equal(latest.protected, PROTECTED_CURRENT);
  assert.deepEqual(validateLatestShape(latest), []);
});

test("latest.json が daily/ を直接指すと不正（要件2・3）", () => {
  const latest = buildLatest({ generation: "daily/2026/12/19", weekly: null, objects: sampleObjects(), verifiedAt: "2026-12-19T00:00:00Z" });
  latest.objects["ja/aeo/llms.txt"].key = "daily/2026/12/19/ja/aeo/llms.txt";
  const problems = validateLatestShape(latest);
  assert.ok(problems.some((p) => p.includes("must point to protected/current")));
});

test("referencedKeys は全参照キーを返す", () => {
  const latest = buildLatest({ generation: "daily/2026/12/19", weekly: null, objects: sampleObjects(), verifiedAt: "2026-12-19T00:00:00Z" });
  const keys = referencedKeys(latest);
  assert.equal(keys.length, 10);
  assert.ok(keys.every((k) => k.startsWith(`${PROTECTED_CURRENT}/`)));
});

test("sha256 が欠けた latest.json は不正", () => {
  const latest = buildLatest({ generation: "daily/2026/12/19", weekly: null, objects: sampleObjects(), verifiedAt: "2026-12-19T00:00:00Z" });
  delete latest.objects["ja/aeo/llms.txt"].sha256;
  assert.ok(validateLatestShape(latest).some((p) => p.includes("bad sha256")));
});

test("日英分離が latest.json に反映される", () => {
  const latest = buildLatest({ generation: "daily/2026/12/19", weekly: null, objects: sampleObjects(), verifiedAt: "2026-12-19T00:00:00Z" });
  assert.equal(latest.restore.ja.kb[0], "ja/kb/llms-full.txt");
  assert.equal(latest.restore.en.kb[0], "en/kb/llms-full.txt");
  assert.ok(latest.restore.ja.sitemap.every((k) => k.startsWith("ja/")));
});

// ---------------------------------------------------------------- token expiry

test("トークン有効期限の判定（要件8）", () => {
  const now = new Date("2026-12-19T00:00:00Z");
  assert.equal(tokenExpiryStatus("2027-03-19", now).status, "ok");
  assert.equal(tokenExpiryStatus("2027-01-10", now).status, "warn");
  assert.equal(tokenExpiryStatus("2026-12-22", now).status, "fail");
  assert.equal(tokenExpiryStatus("2026-12-01", now).status, "expired");
  assert.equal(tokenExpiryStatus("not-a-date", now).status, "invalid");
});
