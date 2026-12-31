const SITES = {
  ja: "https://www.contevanou.com",
  en: "https://en.contevanou.com",
};

const STORE_PAGES = {
  access: "/pages/access",
  visit: "/pages/visit-reservation",
  inquiry: "/pages/inquiry",
  "tax-free": "/pages/japan-tax-free-watch-jewelry-dealer",
};

const AVAILABILITY = new Set([
  "in_stock", "out_of_stock", "sold_out", "preorder", "backorder", "in_store_only",
  "discontinued", "limited_availability",
]);

const COLORS = [
  "blue_green", "blue", "green", "white", "black", "silver", "gold", "brown",
  "purple", "malachite", "skeleton",
];

const VISUAL_CUES = new Set([
  "front_view", "side_view", "angled_view", "close_up", "exhibition_caseback", "caseback",
  "movement", "rotor", "bracelet", "clasp", "strap", "crown", "pushers", "dial",
  "handless_dial", "star_map_dial", "date_display", "subdials",
  ...COLORS.map(color => color + "_dial"),
]);

const SIZE = /^[0-9]{1,3}(?:\.[0-9]{1,2})? mm(?: × [0-9]{1,3}(?:\.[0-9]{1,2})? mm){0,3}$/;
const MOVEMENT = /^(?:automatic|manual_winding|quartz|mechanical|X-Nihilo|[A-Z0-9.-]{2,18})(?: \/ (?:automatic|manual_winding|quartz|mechanical|X-Nihilo|[A-Z0-9.-]{2,18})){0,5}$/;
const SPECIFICATIONS = {
  caseDiameter: SIZE,
  caseThickness: SIZE,
  caseWidth: SIZE,
  caseSize: SIZE,
  caseMaterial: /^(?:316L stainless steel|stainless steel|titanium|gold|ceramic|platinum)$/,
  movement: MOVEMENT,
  calibre: MOVEMENT,
  waterResistance: /^[0-9]{1,4}(?:\.[0-9])? (?:bar|atm|気圧|m|メートル)(?: \/ [0-9]{1,4}(?:\.[0-9])? (?:bar|atm|気圧|m|メートル))?$/,
  powerReserve: /^[0-9]{1,3} h$/,
  dial: new RegExp("^(" + COLORS.join("|") + ")( / (" + COLORS.join("|") + "))*$"),
};

const PAGE_KEYS = ["url", "title", "titleLength", "metaDescriptionLength", "facts", "images", "links"];
const FACT_KEYS = ["brand", "sku", "mpn", "price", "currency", "availability", "specs"];
const IMAGE_KEYS = ["id", "alt", "altLength", "altLanguage"];
const LINK_KEYS = ["url", "kind", "linked"];
const FRESH_FOR_MS = 36 * 3_600_000;
const RENEW_AFTER_MS = 30 * 3_600_000;
const CLOCK_TOLERANCE_MS = 60_000;
const READ_LIMIT = 128 * 1024;
const RENEW_BACKOFF_MS = 72 * 3_600_000;
const RENEWAL_FAILED = "public_evidence_renewal_failed";
export const SNAPSHOT_REQUIRED = "verified_public_evidence_required";

function onlyKeys(value, allowed) {
  return !!value && typeof value === "object" && !Array.isArray(value) &&
    Object.keys(value).every(key => allowed.includes(key));
}

function boundedInteger(value, min, max) {
  return Number.isSafeInteger(value) && value >= min && value <= max;
}

function validCatalogText(value, limit) {
  return typeof value === "string" && value.length <= limit &&
    /^[\p{L}\p{N} .,'’+&()＆・ー\-_/–×]+$/u.test(value) &&
    !/www\.|\.com\b|\b(?:\+?81[- ]|0[1-9][0-9]?[- ]?)[0-9]{2,4}[- ][0-9]{4}\b/i.test(value);
}

function validReference(value) {
  return typeof value === "string" && value.length <= 64 &&
    /^[A-Z0-9][A-Z0-9._ -]*$/i.test(value) && /[0-9_-]/.test(value);
}

function validFacts(facts) {
  if (!onlyKeys(facts, FACT_KEYS) || !validCatalogText(facts.brand, 64)) return false;
  if (!facts.sku && !facts.mpn) return false;
  if ("sku" in facts && !validReference(facts.sku)) return false;
  if ("mpn" in facts && !validReference(facts.mpn)) return false;
  if (("price" in facts || "currency" in facts) &&
      (!boundedInteger(facts.price, 1, 100_000_000_000) || facts.currency !== "JPY")) return false;
  if ("availability" in facts && !AVAILABILITY.has(facts.availability)) return false;
  if (!onlyKeys(facts.specs, Object.keys(SPECIFICATIONS))) return false;
  return Object.entries(facts.specs).every(([key, value]) =>
    typeof value === "string" && value.length <= 180 && SPECIFICATIONS[key].test(value));
}

function validImage(image) {
  return onlyKeys(image, IMAGE_KEYS) && typeof image.id === "string" &&
    /^image-[1-9][0-9]?$/.test(image.id) && typeof image.alt === "string" && image.alt.length <= 256 &&
    (image.alt === "" || image.alt.split(", ").every(cue => VISUAL_CUES.has(cue))) &&
    boundedInteger(image.altLength, 0, 8_000) && ["en", "ja", "unknown"].includes(image.altLanguage);
}

function validLink(link, origin) {
  if (!onlyKeys(link, LINK_KEYS) || typeof link.url !== "string" ||
      typeof link.linked !== "boolean" || !link.url.startsWith(origin)) return false;
  const path = link.url.slice(origin.length);
  if (link.kind === "brand") return /^\/collections\/[a-z0-9][a-z0-9-]{0,119}$/.test(path);
  return Object.hasOwn(STORE_PAGES, link.kind) && path === STORE_PAGES[link.kind];
}

function validPage(page, origin, handle) {
  return onlyKeys(page, PAGE_KEYS) && page.url === `${origin}/products/${handle}` &&
    validCatalogText(page.title, 180) && boundedInteger(page.titleLength, 0, 8_000) &&
    boundedInteger(page.metaDescriptionLength, 0, 8_000) && validFacts(page.facts) &&
    Array.isArray(page.images) && page.images.length <= 12 && page.images.every(validImage) &&
    new Set(page.images.map(image => image.id)).size === page.images.length &&
    Array.isArray(page.links) && page.links.length <= 5 &&
    page.links.every(link => validLink(link, origin)) &&
    new Set(page.links.map(link => link.url)).size === page.links.length;
}

function validProduct(value, handle) {
  return onlyKeys(value, ["handle", "ja", "en"]) && value.handle === handle &&
    validPage(value.ja, SITES.ja, handle) && validPage(value.en, SITES.en, handle);
}

function fresh(capturedMs, now) {
  return Number.isSafeInteger(capturedMs) &&
    capturedMs >= now - FRESH_FOR_MS && capturedMs <= now + CLOCK_TOLERANCE_MS;
}

export async function readQueueBody(request) {
  if (!request.body || Number(request.headers.get("content-length")) > READ_LIMIT) return null;
  const reader = request.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let body = "";
  let size = 0;
  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) return JSON.parse(body + decoder.decode());
      size += chunk.value.byteLength;
      if (size > READ_LIMIT) {
        await reader.cancel();
        return null;
      }
      body += decoder.decode(chunk.value, { stream: true });
    }
  } catch {
    return null;
  } finally {
    reader.releaseLock();
  }
}

export function validateSnapshotBatch(evidence, capturedAt, handles, now) {
  if (typeof capturedAt !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(capturedAt)) return null;
  const capturedMs = Date.parse(capturedAt);
  if (!fresh(capturedMs, now) || !Array.isArray(evidence) || evidence.length !== handles.length) return null;
  const products = new Map(evidence.map(item => [item?.handle, item]));
  if (products.size !== handles.length || !handles.every(handle => validProduct(products.get(handle), handle))) return null;
  return { products, capturedMs };
}

export function snapshotWrites(db, batch, handles, snapshot, now) {
  if (!snapshot) return [];
  return handles.flatMap(handle => [
    db.prepare(`
      INSERT INTO gemini_seo_public_evidence (batch, handle, captured_ms, evidence)
      SELECT ?, ?, ?, ?
      WHERE EXISTS (SELECT 1 FROM gemini_seo_jobs WHERE batch = ? AND handle = ? AND state <> 'review')
      ON CONFLICT(batch, handle) DO UPDATE
        SET captured_ms = excluded.captured_ms, evidence = excluded.evidence
        WHERE excluded.captured_ms > gemini_seo_public_evidence.captured_ms
    `).bind(batch, handle, snapshot.capturedMs, JSON.stringify(snapshot.products.get(handle)), batch, handle),
    db.prepare(`
      UPDATE gemini_seo_jobs
      SET state = 'pending', reason = NULL,
        available_ms = CASE WHEN reason = ? THEN max(available_ms, ?) ELSE ? END, updated_ms = ?
      WHERE handle = ? AND EXISTS (
          SELECT 1 FROM gemini_seo_public_evidence WHERE batch = ? AND handle = ? AND captured_ms >= ?
        ) AND (
          (state = 'pending' AND reason = ?) OR
          (state = 'held' AND reason = ?) OR
          (batch = ? AND state = 'held' AND attempts = 0 AND reason IN
            ('storefront_ja_http_denied', 'storefront_en_http_denied', 'public_source_ineligible'))
        )
    `).bind(RENEWAL_FAILED, now, now, now, handle, batch, handle, snapshot.capturedMs, SNAPSHOT_REQUIRED,
      RENEWAL_FAILED, batch),
  ]);
}

export async function readPublicSnapshot(db, job, now) {
  // A later observation of the same canonical pair can refresh an older pending job.
  const row = await db.prepare(`
    SELECT captured_ms, evidence FROM gemini_seo_public_evidence
    WHERE handle = ? AND captured_ms BETWEEN ? AND ?
    ORDER BY captured_ms DESC, batch DESC LIMIT 1
  `).bind(job.handle, now - FRESH_FOR_MS, now + CLOCK_TOLERANCE_MS).first();
  if (!row) return null;
  try {
    const value = JSON.parse(row.evidence);
    return validProduct(value, job.handle) ? value : null;
  } catch {
    return null;
  }
}

export async function pendingSnapshotRenewals(db, now) {
  const rows = await db.prepare(`
    WITH candidates AS (
      SELECT batch, handle, priority, available_ms, created_ms, state = 'held' AS was_held,
        ROW_NUMBER() OVER (
          PARTITION BY handle ORDER BY state = 'held', priority, available_ms, created_ms, batch
        ) AS job_rank
      FROM gemini_seo_jobs AS job
      WHERE (state = 'pending' OR (state = 'held' AND reason = ? AND available_ms <= ?))
        AND NOT EXISTS (
          SELECT 1 FROM gemini_seo_public_evidence AS source
          WHERE source.handle = job.handle AND captured_ms BETWEEN ? AND ?
        ) AND NOT EXISTS (
          SELECT 1 FROM gemini_seo_jobs AS cooling
          WHERE cooling.handle = job.handle AND cooling.state = 'held'
            AND cooling.reason = ? AND cooling.updated_ms > ?
        )
    )
    SELECT batch, handle FROM candidates WHERE job_rank = 1
    ORDER BY was_held, priority, available_ms, created_ms, batch, handle LIMIT 10
  `).bind(RENEWAL_FAILED, now, now - RENEW_AFTER_MS + 1, now + CLOCK_TOLERANCE_MS,
    RENEWAL_FAILED, now - RENEW_BACKOFF_MS).all();
  return rows.results;
}

export async function reserveSnapshotSelection(db, now) {
  const day = new Date(now + 9 * 3_600_000).toISOString().slice(0, 10);
  const jobs = await pendingSnapshotRenewals(db, now);
  const excluded = await db.prepare(`
    SELECT DISTINCT handle FROM gemini_seo_jobs
    WHERE state IN ('pending', 'running') OR (state = 'held' AND reason = ?)
  `).bind(RENEWAL_FAILED).all();
  const reserved = await db.prepare(`
    INSERT INTO gemini_seo_selection (id, day) VALUES (1, ?)
    ON CONFLICT(id) DO UPDATE SET day = excluded.day WHERE gemini_seo_selection.day < excluded.day
    RETURNING day
  `).bind(day).first();
  if (!reserved) return { day, alreadySelected: true };
  return { day, jobs, excluded: excluded.results.map(row => row.handle) };
}

export async function deferSnapshotRenewals(db, handles, now) {
  const results = await db.batch(handles.map(handle => db.prepare(`
    UPDATE gemini_seo_jobs
    SET state = 'held', reason = ?, available_ms = max(available_ms, ?), updated_ms = ?
    WHERE handle = ? AND
      (state = 'pending' OR (state = 'held' AND reason = ? AND available_ms <= ?))
      AND NOT EXISTS (
        SELECT 1 FROM gemini_seo_public_evidence AS source
        WHERE source.handle = ? AND captured_ms BETWEEN ? AND ?
      )
  `).bind(RENEWAL_FAILED, now + RENEW_BACKOFF_MS, now, handle, RENEWAL_FAILED, now,
    handle, now - RENEW_AFTER_MS + 1, now + CLOCK_TOLERANCE_MS)));
  return results.reduce((held, result) => held + result.meta.changes, 0);
}
