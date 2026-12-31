import { diagnoseWithGemini, nextPacificMidnight } from "./gemini-provider.mjs";
import { loadPublicProductEvidence, StorefrontEvidenceError } from "./gemini-evidence.mjs";
import {
  deferSnapshotRenewals, pendingSnapshotRenewals, readPublicSnapshot, readQueueBody,
  reserveSnapshotSelection, SNAPSHOT_REQUIRED,
  snapshotWrites, validateSnapshotBatch,
} from "./gemini-snapshot.mjs";

const ROUTE = "/__seo/gemini";
const LEASE_MS = 180_000;
const MIN_INTERVAL_MS = 12_000;
const SCHEDULED_INTERVAL_MS = 900_000;
const MAX_DAILY_CALLS = 20;
const MAX_QUEUE_SIZE = 250;
const REVIEW_RETENTION_MS = 30 * 86_400_000;
const HANDLE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const BATCH = /^[a-z0-9][a-z0-9-]{0,47}$/;
const HEADERS = {
  "content-type": "application/json; charset=UTF-8",
  "cache-control": "no-store",
  "x-robots-tag": "noindex, nofollow",
};
const PROVIDER_REASONS = new Set([
  "free_tier_verification_required", "free_tier_unavailable", "gemini_key_missing",
  "unexpected_provider_service_tier", "missing_public_product_page", "invalid_product_handle",
  "invalid_diagnosis_schema_or_sources", "invalid_diagnosis_sections",
    "invalid_diagnosis_citations", "invalid_diagnosis_language", "incomplete_or_blocked_diagnosis", "invalid_diagnosis_json",
]);

function response(value, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: HEADERS });
}

function authorized(request, token) {
  if (typeof token !== "string" || token.length < 32) return false;
  const actual = request.headers.get("authorization") || "";
  const expected = "Bearer " + token;
  if (actual.length !== expected.length) return false;
  let difference = 0;
  for (let i = 0; i < actual.length; i++) {
    difference |= actual.charCodeAt(i) ^ expected.charCodeAt(i);
  }
  return difference === 0;
}

function validBatch(batch) {
  return typeof batch === "string" && BATCH.test(batch);
}

function validHandle(handle) {
  return typeof handle === "string" && handle.length <= 120 && HANDLE.test(handle);
}

function configured(env) {
  const cap = Number(env.GEMINI_SEO_DAILY_LIMIT);
  return env.GEMINI_SEO_MODE === "free-only" &&
    /^gen-lang-client-\d{10}$/.test(env.GEMINI_SEO_FREE_PROJECT || "") &&
    !!env.GEMINI_SEO_KEY && !!env.SHOPIFY_EVENTS_DB &&
    Number.isInteger(cap) && cap > 0 && cap <= MAX_DAILY_CALLS;
}

async function enqueue(request, db, now, requireSnapshot) {
  const input = await readQueueBody(request);
  const { batch, handles, priority = 50, capturedAt, evidence, refreshOnly = false } = input ?? {};
  const valid = validBatch(batch) && Array.isArray(handles) &&
    handles.length > 0 && handles.length <= 20 && handles.every(validHandle) &&
    Number.isInteger(priority) && priority >= 0 && priority <= 100 && typeof refreshOnly === "boolean";
  if (!valid) return response({ error: "invalid_request" }, 400);

  const unique = [...new Set(handles)];
  const snapshot = evidence === undefined ? null : validateSnapshotBatch(evidence, capturedAt, unique, now);
  if ((evidence !== undefined || capturedAt !== undefined || requireSnapshot || refreshOnly) && !snapshot) {
    return response({ error: "invalid_evidence" }, 400);
  }

  const jobs = refreshOnly ? [] : unique.map(handle => db.prepare(`
    INSERT OR IGNORE INTO gemini_seo_jobs
      (batch, handle, state, priority, created_ms, updated_ms, available_ms)
    SELECT ?, ?, 'pending', ?, ?, ?, ?
    WHERE (SELECT count(*) FROM gemini_seo_jobs WHERE state IN ('pending','running')) < ?
  `).bind(batch, handle, priority, now, now, now, MAX_QUEUE_SIZE));
  const results = await db.batch([...jobs, ...snapshotWrites(db, batch, unique, snapshot, now)]);
  const persisted = await db.prepare("SELECT handle FROM gemini_seo_jobs WHERE batch = ?").bind(batch).all();
  const found = new Set(persisted.results.map(row => row.handle));
  const queued = unique.filter(handle => found.has(handle));
  return response({
    batch,
    queued,
    inserted: results.slice(0, jobs.length).reduce((total, item) => total + item.meta.changes, 0),
    deferred: unique.filter(handle => !found.has(handle)),
  }, queued.length === unique.length ? 202 : 409);
}

async function status(db, url) {
  const batch = url.searchParams.get("batch");
  if (!validBatch(batch)) return response({ error: "invalid_batch" }, 400);
  const rows = await db.prepare(`
    SELECT handle, state, attempts, available_ms, reason, diagnosis, usage
    FROM gemini_seo_jobs WHERE batch = ? ORDER BY handle LIMIT 250
  `).bind(batch).all();
  const gate = await db.prepare(`
    SELECT blocked_until_ms, halted, period_end_ms, requests FROM gemini_seo_gate WHERE id = 1
  `).first();
  return response({ batch, gate, jobs: rows.results.map(row => ({
    ...row,
    diagnosis: row.diagnosis ? JSON.parse(row.diagnosis) : null,
    usage: row.usage ? JSON.parse(row.usage) : null,
  })) });
}

export async function geminiSeoRequest(request, env) {
  if (!authorized(request, env.GEMINI_SEO_ADMIN_TOKEN)) return new Response("Not found", { status: 404 });
  if (!env.SHOPIFY_EVENTS_DB) return response({ error: "not_configured" }, 503);
  const db = env.SHOPIFY_EVENTS_DB;
  const url = new URL(request.url);
  const verifySnapshot = env.GEMINI_SEO_SOURCE === "verified-d1";
  try {
    if (request.method === "GET" && url.pathname === ROUTE) return await status(db, url);
    if (request.method === "GET" && url.pathname === ROUTE + "/refresh") {
      if (!verifySnapshot) return new Response("Not found", { status: 404 });
      const candidates = await pendingSnapshotRenewals(db, Date.now());
      return response({ jobs: candidates.filter(job => validBatch(job.batch) && validHandle(job.handle)) });
    }
    if (request.method === "POST" && url.pathname === ROUTE + "/selection" && verifySnapshot) {
      const selection = await reserveSnapshotSelection(db, Date.now());
      if (selection.alreadySelected) return response(selection);
      return response({
        ...selection,
        jobs: selection.jobs.filter(job => validBatch(job.batch) && validHandle(job.handle)),
        excluded: selection.excluded.filter(validHandle),
      });
    }
    if (request.method === "POST" && url.pathname === ROUTE + "/refresh" && verifySnapshot) {
      const handles = (await readQueueBody(request))?.handles;
      if (!Array.isArray(handles) || handles.length < 1 || handles.length > 5 ||
          !handles.every(validHandle) || new Set(handles).size !== handles.length) {
        return response({ error: "invalid_request" }, 400);
      }
      return response({ held: await deferSnapshotRenewals(db, handles, Date.now()) });
    }
    if (request.method === "POST" && url.pathname === ROUTE + "/queue") {
      return await enqueue(request, db, Date.now(), verifySnapshot);
    }
    if (request.method === "POST" && url.pathname === ROUTE + "/run") {
      const scheduled = url.searchParams.get("scheduled") === "1";
      return response({ outcome: await runGeminiSeo(env, { scheduled }) });
    }
  } catch {
    return response({ error: "diagnosis_storage_unavailable" }, 503);
  }
  return response({ error: "method_not_allowed" }, 405);
}

async function claim(db, now, lease, available) {
  return db.prepare(`
    UPDATE gemini_seo_jobs
    SET state = 'running', lease = ?, updated_ms = ?, available_ms = ?, reason = NULL
    WHERE (batch, handle) = (
      SELECT batch, handle FROM gemini_seo_jobs
      WHERE state IN ('pending','running') AND available_ms <= ?
      ORDER BY priority, created_ms, batch, handle LIMIT 1
    ) RETURNING batch, handle, attempts
  `).bind(lease, now, available, now).first();
}

async function updateJob(db, job, lease, now, state, available, reason, diagnosis = null, usage = null) {
  const result = await db.prepare(`
    UPDATE gemini_seo_jobs
    SET state = ?, updated_ms = ?, available_ms = ?, reason = ?, diagnosis = ?, usage = ?, lease = NULL
    WHERE batch = ? AND handle = ? AND lease = ?
  `).bind(state, now, available, reason, diagnosis, usage, job.batch, job.handle, lease).run();
  if (result.meta.changes !== 1) throw new Error("Job lease lost");
}

export async function runGeminiSeo(env, {
  now = Date.now,
  loadEvidence = loadPublicProductEvidence,
  diagnose = diagnoseWithGemini,
  scheduled = false,
} = {}) {
  if (!configured(env)) return "disabled";
  const db = env.SHOPIFY_EVENTS_DB;
  const started = now();
  const lease = crypto.randomUUID();
  const leaseUntil = started + LEASE_MS;
  const gate = await db.prepare(`
    UPDATE gemini_seo_gate SET lease = ?, lease_until_ms = ?
    WHERE id = 1 AND lease_until_ms <= ? AND blocked_until_ms <= ? AND halted IS NULL
      AND EXISTS (
        SELECT 1 FROM gemini_seo_jobs WHERE state IN ('pending','running') AND available_ms <= ?
      )
    RETURNING requests, period_end_ms
  `).bind(lease, leaseUntil, started, started, started).first();
  if (!gate) return "idle";
  try {
    const cap = Number(env.GEMINI_SEO_DAILY_LIMIT);
    if (gate.period_end_ms > started && gate.requests >= cap) {
      await db.prepare("UPDATE gemini_seo_gate SET blocked_until_ms = max(blocked_until_ms, ?) WHERE id = 1 AND lease = ?")
        .bind(gate.period_end_ms, lease).run();
      return "daily_limit";
    }

    const job = await claim(db, started, lease, leaseUntil);
    if (!job) return "idle";
    if (scheduled) {
      await db.prepare(`
        UPDATE gemini_seo_gate SET blocked_until_ms = max(blocked_until_ms, ?)
        WHERE id = 1 AND lease = ?
      `).bind(now() + SCHEDULED_INTERVAL_MS, lease).run();
    }
    let evidence;
    if (env.GEMINI_SEO_SOURCE === "verified-d1") {
      evidence = await readPublicSnapshot(db, job, now());
      if (!evidence) {
        const current = now();
        await updateJob(db, job, lease, current, "pending", current + 3_600_000, SNAPSHOT_REQUIRED);
        return "pending";
      }
    } else {
      try {
        evidence = await loadEvidence(job.handle);
      } catch (error) {
        const retry = error.kind === "transient" || error.kind === "network";
        const current = now();
        const reason = error instanceof StorefrontEvidenceError ? error.reason :
          retry ? "storefront_unavailable" : "public_source_ineligible";
        await updateJob(db, job, lease, current, retry ? "pending" : "held",
          retry ? current + 900_000 : current, reason);
        return retry ? "pending" : "held";
      }
    }

    const current = now();
    const periodEnd = nextPacificMidnight(current);
    const reservations = await db.batch([
      db.prepare(`
        UPDATE gemini_seo_gate
        SET requests = CASE WHEN period_end_ms = ? THEN requests + 1 ELSE 1 END,
            period_end_ms = ?, blocked_until_ms = max(blocked_until_ms, ?)
        WHERE id = 1 AND lease = ? AND lease_until_ms > ?
      `).bind(periodEnd, periodEnd, current + MIN_INTERVAL_MS, lease, current),
      db.prepare(`
        UPDATE gemini_seo_jobs SET attempts = attempts + 1
        WHERE batch = ? AND handle = ? AND lease = ?
      `).bind(job.batch, job.handle, lease),
    ]);
    if (reservations.some(item => item.meta.changes !== 1)) return "lease_expired";

    let output;
    try {
      output = await diagnose({ apiKey: env.GEMINI_SEO_KEY, evidence });
    } catch (error) {
      const failedAt = now();
      const retryAt = Number.isFinite(error.retryAt) ? error.retryAt : 0;
      if (error.kind === "quota" || error.kind === "transient") {
        const quota = error.kind === "quota";
        const delay = Math.min(3_600_000, 60_000 * (2 ** Math.min(6, job.attempts)));
        const resume = Math.max(failedAt + delay, retryAt);
        if (quota) {
          await db.prepare("UPDATE gemini_seo_gate SET blocked_until_ms = max(blocked_until_ms, ?) WHERE id = 1 AND lease = ?")
            .bind(resume, lease).run();
        }
        await updateJob(db, job, lease, failedAt, "pending", resume, quota ? "gemini_quota" : "gemini_unavailable");
        return "pending";
      }
      const safeReason = PROVIDER_REASONS.has(error.reason) ||
        (typeof error.reason === "string" && /^provider_http_[1-5][0-9]{2}$/.test(error.reason))
        ? error.reason : null;
      if (error.kind === "fatal") {
        const reason = safeReason ?? "gemini_configuration";
        await db.prepare("UPDATE gemini_seo_gate SET halted = ? WHERE id = 1 AND lease = ?")
          .bind(reason, lease).run();
        await updateJob(db, job, lease, failedAt, "pending", failedAt, reason);
        return "halted";
      }
      await updateJob(db, job, lease, failedAt, "held", failedAt, safeReason ?? "diagnosis_needs_review");
      return "held";
    }

    await updateJob(db, job, lease, now(), "review", now(), null,
      JSON.stringify(output.result), JSON.stringify(output.usage));
    await db.prepare(`
      DELETE FROM gemini_seo_jobs
      WHERE (batch, handle) IN (
        SELECT batch, handle FROM gemini_seo_jobs
        WHERE state IN ('review','held') AND updated_ms < ? LIMIT 20
      )
    `).bind(now() - REVIEW_RETENTION_MS).run();
    return "review";
  } finally {
    await db.prepare("UPDATE gemini_seo_gate SET lease = NULL, lease_until_ms = 0 WHERE id = 1 AND lease = ?")
      .bind(lease).run();
  }
}

export function withGeminiSeo(worker) {
  return {
    ...worker,
    async fetch(request, env, ctx) {
      const path = new URL(request.url).pathname;
      if (path === ROUTE || ["/queue", "/run", "/refresh", "/selection"].some(suffix => path === ROUTE + suffix)) {
        return geminiSeoRequest(request, env);
      }
      return worker.fetch(request, env, ctx);
    },
    async scheduled(event, env, ctx) {
      const legacy = worker.scheduled?.(event, env, ctx);
      // The dashboard's single-run schedule test does not provide a cron expression.
      if (!event.cron || event.cron === "*/15 * * * *") {
        ctx.waitUntil(runGeminiSeo(env, { scheduled: true }).then(outcome => {
          console.log("Gemini SEO", outcome);
          return outcome;
        })
          .catch(() => { console.error("Gemini SEO storage unavailable"); }));
      }
      await legacy;
    },
  };
}
