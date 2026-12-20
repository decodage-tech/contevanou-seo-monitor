/**
 * CONTÉVANOU backup — pure core logic
 *
 * ここには副作用のない関数だけを置く（テスト対象）。
 * 実 I/O は scripts/backup.mjs / verify-restore.mjs が担当する。
 */

import { createHash } from "node:crypto";

// ---------------------------------------------------------------- hashing

export function sha256(buf) {
  return createHash("sha256").update(buf).digest("hex");
}

// ---------------------------------------------------------------- time / keys

export function datePrefix(d = new Date()) {
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return `daily/${y}/${m}/${day}`;
}

export function isoWeekPrefix(d = new Date()) {
  const t = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const dayNum = t.getUTCDay() || 7;
  t.setUTCDate(t.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
  const week = Math.ceil(((t - yearStart) / 86400000 + 1) / 7);
  return `weekly/${t.getUTCFullYear()}-W${String(week).padStart(2, "0")}`;
}

/** 日英の物理分離。ホストで locale を決める。 */
export function localeForHost(host) {
  if (host === "en.contevanou.com") return "en";
  if (host === "www.contevanou.com" || host === "contevanou.com") return "ja";
  return null;
}

/** バケット内キー。locale が決まらないものは _shared のみ許可。 */
export function keyFor({ locale, kind, name }) {
  if (locale !== "ja" && locale !== "en" && locale !== "_shared") {
    throw new Error(`invalid locale: ${locale}`);
  }
  if (!kind || !name) throw new Error("kind and name are required");
  return `${locale}/${kind}/${name}`;
}

// ---------------------------------------------------------------- allowlist

/**
 * 許可リスト方式。ここに無い URL は取得しない。
 * allowlist = { sources: [{ url, locale, kind, name }], sitemapIndex: { url, locale } }
 */
export function isAllowed(url, allowlist) {
  const urls = new Set(allowlist.sources.map((s) => s.url));
  if (allowlist.sitemapIndex?.url) urls.add(allowlist.sitemapIndex.url);
  return urls.has(url);
}

/** サイトマップの子 URL は索引のホスト配下のみ許可（オープンリダイレクト防止）。 */
export function isAllowedSitemapChild(url, allowlist) {
  const base = allowlist.sitemapIndex?.url;
  if (!base) return false;
  try {
    const b = new URL(base);
    const u = new URL(url);
    return u.protocol === "https:" && !u.username && !u.password && u.host === b.host && /\.xml($|\?)/.test(u.pathname + u.search);
  } catch {
    return false;
  }
}

// ---------------------------------------------------------------- contamination scan

/** 高信頼度の秘密情報パターン。1件でも検出したらバックアップを中止する。 */
export const SECRET_PATTERNS = [
  { name: "turnstile_secret", re: /0x4AAAAAA[A-Za-z0-9_-]{10,}/g },
  { name: "private_key", re: /-----BEGIN [A-Z ]*PRIVATE KEY-----/g },
  { name: "aws_access_key", re: /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g },
  { name: "github_token", re: /\bgh[pousr]_[A-Za-z0-9]{20,}\b/g },
  { name: "openai_key", re: /\bsk-[A-Za-z0-9]{20,}\b/g },
  { name: "jwt", re: /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g },
  { name: "bearer_token", re: /\bBearer\s+[A-Za-z0-9\-._~+/]{24,}=*/g },
  { name: "cloudflare_token", re: /\b(?:cfut|cfat)_[A-Za-z0-9_-]{24,}\b|\b[A-Za-z0-9_-]{40}\b(?=[^\n,]{0,64}\b(?:token|secret)\b)|(?:token|secret)[\s"':=]{1,12}[A-Za-z0-9_-]{40}\b/gi },
];

/** 個人情報の疑い。ブロックはせず警告のみ（公開連絡先は allowlist で除外）。 */
export const PII_PATTERNS = [
  { name: "email", re: /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g },
  { name: "jp_phone", re: /\b0\d{1,4}-\d{1,4}-\d{3,4}\b/g },
  { name: "intl_phone", re: /\+\d{1,3}[- ]?\d{2,4}[- ]?\d{3,4}[- ]?\d{3,4}/g },
];

/** 値を露出させないための伏せ字。先頭4文字と長さのみ。 */
export function redact(value) {
  const s = String(value);
  if (s.length <= 4) return `***(${s.length})`;
  return `${s.slice(0, 4)}***(${s.length})`;
}

/**
 * @returns {{ blocking: Array<{pattern:string, sample:string}>, warnings: Array<{pattern:string, count:number, samples:string[]}> }}
 */
export function scanContent(text, { allowEmails = [] } = {}) {
  const blocking = [];
  const warnings = [];
  const allowed = new Set(allowEmails.map((e) => e.toLowerCase()));

  for (const p of SECRET_PATTERNS) {
    const m = text.match(p.re);
    if (m?.length) {
      blocking.push({ pattern: p.name, sample: redact(m[0]) });
    }
  }

  for (const p of PII_PATTERNS) {
    const m = text.match(p.re) || [];
    const filtered = m.filter((v) => !allowed.has(v.toLowerCase()));
    if (filtered.length) {
      warnings.push({
        pattern: p.name,
        count: filtered.length,
        samples: [...new Set(filtered)].slice(0, 3).map(redact),
      });
    }
  }

  return { blocking, warnings };
}

// ---------------------------------------------------------------- sanity gate

/**
 * 取得データの健全性。不完全データで上書きしないための最終防波堤。
 * @returns {string[]} problems（空配列なら OK）
 */
export function sanityCheck(objects, prev, { minShrinkRatio = 0.9, expectedManifestFiles = 6 } = {}) {
  const problems = [];

  for (const o of objects) {
    if (!o.buf || o.buf.length === 0) problems.push(`${o.key}: empty`);
  }

  for (const o of objects.filter((x) => x.kind === "kb")) {
    const before = prev?.objects?.[o.key]?.bytes;
    if (before && o.buf.length < before * minShrinkRatio) {
      problems.push(`${o.key}: shrunk ${before} -> ${o.buf.length} B (<${minShrinkRatio * 100}% of previous)`);
    }
  }

  for (const o of objects.filter((x) => x.kind === "sitemap")) {
    const text = o.buf.toString("utf8");
    if (!/<urlset|<sitemapindex/.test(text)) problems.push(`${o.key}: not a sitemap`);
    if (!/<(url|sitemap)>/.test(text)) problems.push(`${o.key}: no <url>/<sitemap> entries`);
  }

  const manifest = objects.find((o) => o.key.endsWith("_shared/ai-delivery.json"));
  if (manifest) {
    try {
      const j = JSON.parse(manifest.buf.toString("utf8"));
      const n = Object.keys(j.files || {}).length;
      if (n !== expectedManifestFiles) {
        problems.push(`ai-delivery.json: expected ${expectedManifestFiles} files, got ${n}`);
      }
    } catch {
      problems.push("ai-delivery.json: invalid JSON");
    }
  } else {
    problems.push("ai-delivery.json: missing");
  }

  // 日英の両方が揃っているか
  for (const locale of ["ja", "en"]) {
    if (!objects.some((o) => o.key.startsWith(`${locale}/`))) {
      problems.push(`${locale}/: no objects`);
    }
  }

  return problems;
}

// ---------------------------------------------------------------- diff

export function diffObjects(objects, prev) {
  const changed = [];
  const unchanged = [];
  for (const o of objects) {
    const before = prev?.objects?.[o.key]?.sha256;
    const now = sha256(o.buf);
    o.sha256 = now;
    o.bytes = o.buf.length;
    if (before === now) unchanged.push(o);
    else changed.push(o);
  }
  return { changed, unchanged };
}

// ---------------------------------------------------------------- latest.json

export const PROTECTED_CURRENT = "protected/current";
export const PROTECTED_PREVIOUS = "protected/previous";

/**
 * 復旧用メタデータ。参照先は必ず「失効しない protected/」を指す。
 * daily/ と weekly/ は履歴として併記する。
 */
export function buildLatest({ generation, weekly, objects, verifiedAt, protectedPrefix = PROTECTED_CURRENT, previous = null }) {
  const refs = {};
  for (const o of objects) {
    refs[o.key] = {
      sha256: o.sha256,
      bytes: o.bytes,
      kind: o.kind,
      locale: o.locale,
      source: o.source,
      key: `${protectedPrefix}/${o.key}`,
      history: { daily: `${generation}/${o.key}`, weekly: weekly ? `${weekly}/${o.key}` : null },
    };
  }
  return {
    schema: protectedPrefix === PROTECTED_CURRENT ? 2 : 3,
    verifiedAt,
    generation,
    weekly: weekly || null,
    protected: protectedPrefix,
    protectedPrevious: previous?.protected !== protectedPrefix ? (previous?.protected || null) : (previous?.protectedPrevious || null),
    objects: refs,
    restore: {
      ja: {
        aeo: objects.filter(o=>o.key.startsWith("ja/aeo/")).map(o=>o.key),
        kb: ["ja/kb/llms-full.txt"],
        sitemap: objects.filter((o) => o.key.startsWith("ja/sitemap/")).map((o) => o.key),
      },
      en: {
        aeo: objects.filter(o=>o.key.startsWith("en/aeo/")).map(o=>o.key),
        kb: ["en/kb/llms-full.txt"],
        sitemap: objects.filter((o) => o.key.startsWith("en/sitemap/")).map((o) => o.key),
      },
      shared: objects.filter(o=>o.key.startsWith("_shared/")).map(o=>o.key),
    },
  };
}

/** latest.json が参照する全キー（存在検証の対象）。 */
export function referencedKeys(latest) {
  const keys = new Set();
  for (const v of Object.values(latest.objects || {})) {
    if (v.key) keys.add(v.key);
  }
  return [...keys];
}

/** 参照の構造的検証（I/O なし）。 */
export function validateLatestShape(latest) {
  const problems = [];
  if (![2,3].includes(latest?.schema)) problems.push("schema must be 2 or 3");
  if (!latest?.generation) problems.push("generation missing");
  const prefix = latest?.protected;
  if (latest?.schema === 2 ? prefix !== PROTECTED_CURRENT : !/^protected\/generations\/[a-f0-9]{64}$/.test(prefix || "")) problems.push("invalid protected prefix");
  const objs = Object.entries(latest?.objects || {});
  if (objs.length === 0) problems.push("objects empty");
  for (const [k, v] of objs) {
    if (!/^[a-f0-9]{64}$/.test(v.sha256 || "")) problems.push(`${k}: bad sha256`);
    if (!Number.isSafeInteger(v.bytes) || v.bytes <= 0) problems.push(`${k}: bad bytes`);
    if (!/^[A-Za-z0-9_][A-Za-z0-9_./-]*$/.test(k) || k.split("/").some(p=>!p || p==="." || p==="..")) problems.push("unsafe object key");
    if (v.key !== `${prefix}/${k}`) problems.push(`${k}: key must point to ${prefix}`);
  }
  for (const locale of ["ja", "en"]) {
    if (!objs.some(([k]) => k.startsWith(`${locale}/`))) problems.push(`${locale}/: missing`);
  }
  return problems;
}

// ---------------------------------------------------------------- token expiry

export function tokenExpiryStatus(expiresAt, now = new Date(), { warnDays = 30, failDays = 7 } = {}) {
  const exp = new Date(expiresAt);
  if (Number.isNaN(exp.getTime())) return { status: "invalid", daysLeft: null };
  const daysLeft = Math.floor((exp.getTime() - now.getTime()) / 86400000);
  if (daysLeft < 0) return { status: "expired", daysLeft };
  if (daysLeft < failDays) return { status: "fail", daysLeft };
  if (daysLeft < warnDays) return { status: "warn", daysLeft };
  return { status: "ok", daysLeft };
}
