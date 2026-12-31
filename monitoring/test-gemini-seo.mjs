import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { loadPublicProductEvidence } from "./gemini-evidence.mjs";
import { diagnoseWithGemini, nextPacificMidnight } from "./gemini-provider.mjs";
import { geminiSeoRequest, runGeminiSeo, withGeminiSeo } from "./gemini-seo.mjs";

const migration = readFileSync(new URL("gemini-seo.sql", import.meta.url), "utf8");
const snapshotMigration = readFileSync(new URL("gemini-seo-snapshot.sql", import.meta.url), "utf8");
const route = "https://worker.example/__seo/gemini";
const testToken = "test-only-gemini-admin-token-000000";
const startTime = Date.parse("2026-12-30T00:00:00Z");
const review = {
  result: { sections: { translation: { finding: { ja: "仕様を確認。", en: "Check the specifications." } } } },
  usage: { promptTokens: 38, outputTokens: 23 },
};

class D1Statement {
  constructor(statement, bindings = []) {
    this.statement = statement;
    this.bindings = bindings;
  }

  bind(...bindings) {
    return new D1Statement(this.statement, bindings);
  }

  async first() {
    return this.statement.get(...this.bindings) ?? null;
  }

  async all() {
    return { results: this.statement.all(...this.bindings) };
  }

  async run() {
    return this.execute();
  }

  execute() {
    return { meta: { changes: Number(this.statement.run(...this.bindings).changes) } };
  }
}

function fixture(t, initialTime = startTime) {
  const sqlite = new DatabaseSync(":memory:");
  t.after(() => sqlite.close());
  sqlite.exec(migration);
  sqlite.exec(snapshotMigration);
  const db = {
    prepare: t.mock.fn(sql => new D1Statement(sqlite.prepare(sql))),
    async batch(statements) {
      sqlite.exec("BEGIN TRANSACTION");
      try {
        const result = statements.map(statement => statement.execute());
        sqlite.exec("COMMIT");
        return result;
      } catch (error) {
        sqlite.exec("ROLLBACK");
        throw error;
      }
    },
  };
  let now = initialTime;
  t.mock.method(Date, "now", () => now);
  const env = {
    SHOPIFY_EVENTS_DB: db,
    GEMINI_SEO_MODE: "free-only",
    GEMINI_SEO_FREE_PROJECT: "gen-lang-client-0000000000",
    GEMINI_SEO_KEY: "test-only-api-key",
    GEMINI_SEO_DAILY_LIMIT: "10",
    GEMINI_SEO_ADMIN_TOKEN: testToken,
  };
  const loadEvidence = t.mock.fn(async handle => ({
    handle,
    ja: { url: `https://www.contevanou.com/products/${handle}`, title: "検証用腕時計", facts: { mpn: "TEST-1" } },
    en: { url: `https://en.contevanou.com/products/${handle}`, title: "Test watch", facts: { mpn: "TEST-1" } },
  }));
  const diagnose = t.mock.fn(async () => review);
  function run(overrides = {}) {
    return runGeminiSeo(env, { loadEvidence, diagnose, ...overrides });
  }
  function enqueue(batch, handles, priority, snapshot = {}) {
    return geminiSeoRequest(new Request(`${route}/queue`, {
      method: "POST",
      headers: { authorization: `Bearer ${testToken}` },
      body: JSON.stringify({ batch, handles, priority, ...snapshot }),
    }), env);
  }
  async function status(batch) {
    const result = await geminiSeoRequest(new Request(`${route}?batch=${batch}`, {
      headers: { authorization: `Bearer ${testToken}` },
    }), env);
    assert.equal(result.status, 200);
    return result.json();
  }
  function refresh(token = testToken) {
    return geminiSeoRequest(new Request(`${route}/refresh`, {
      headers: { authorization: `Bearer ${token}` },
    }), env);
  }
  return { db, env, loadEvidence, diagnose, run, enqueue, status, refresh, setTime: value => { now = value; } };
}

test("admin authorization protects the queue and valid requests are idempotent per batch", async t => {
  const fx = fixture(t);
  for (const token of [undefined, "invalid", `${testToken.slice(0, -1)}X`]) {
    const response = await geminiSeoRequest(new Request(`${route}/queue`, {
      method: "POST",
      headers: token ? { authorization: `Bearer ${token}` } : {},
      body: JSON.stringify({ batch: "pilot", handles: ["watch-one"] }),
    }), fx.env);
    assert.equal(response.status, 404);
  }
  assert.equal(fx.db.prepare.mock.callCount(), 0);
  assert.equal((await fx.enqueue("pilot", ["../orders"])).status, 400);
  const first = await fx.enqueue("pilot", ["watch-one", "watch-one", "watch-two"]);
  assert.equal(first.status, 202);
  assert.equal(first.headers.get("cache-control"), "no-store");
  assert.match(first.headers.get("x-robots-tag"), /noindex/);
  assert.deepEqual(await first.json(), {
    batch: "pilot", queued: ["watch-one", "watch-two"], inserted: 2, deferred: [],
  });
  assert.equal((await (await fx.enqueue("pilot", ["watch-one"])).json()).inserted, 0);
  assert.equal((await (await fx.enqueue("another", ["watch-one"])).json()).inserted, 1);
  assert.deepEqual((await fx.status("pilot")).jobs.map(job => job.state), ["pending", "pending"]);
});

function knownProduct(handle) {
  function page(host, title) {
    return {
      url: `https://${host}.contevanou.com/products/${handle}`,
      title,
      titleLength: title.length,
      metaDescriptionLength: 75,
      facts: { brand: "Example Watchmakers", mpn: "TEST-1", currency: "JPY", price: 50000,
        specs: { caseThickness: "11.8 mm", caseSize: "40 mm × 44 mm", dial: "blue / white" } },
      images: [{ id: "image-1", alt: "front_view, blue_dial", altLength: 50, altLanguage: "en" }],
      links: [{ url: `https://${host}.contevanou.com/pages/access`, kind: "access", linked: true }],
    };
  }
  return { handle, ja: page("www", "検証用腕時計"), en: page("en", "Test watch") };
}

test("verified D1 mode requires fresh authenticated evidence and drains through Gemini only", async t => {
  const fx = fixture(t);
  fx.env.GEMINI_SEO_SOURCE = "verified-d1";
  const handle = "watch-one";
  const product = knownProduct(handle);
  const capturedAt = new Date(startTime).toISOString();
  const snapshot = { evidence: [product], capturedAt };
  assert.equal((await fx.enqueue("pilot", [handle])).status, 400);
  for (const tamper of [
    item => { item.en.url += "?preview_theme_id=123"; },
    item => { item.en.links[0].url = "https://www.contevanou.com/pages/access"; },
    item => { item.ja.facts.privateMetafield = "hidden"; },
    item => { item.ja.images[0].alt = "Name and 090-1234-5678"; },
  ]) {
    const item = structuredClone(product);
    tamper(item);
    assert.equal((await fx.enqueue("pilot", [handle], 10, { ...snapshot, evidence: [item] })).status, 400);
  }
  assert.equal((await fx.enqueue("pilot", [handle], 10, {
    ...snapshot, capturedAt: new Date(startTime + 90_000).toISOString(),
  })).status, 400);
  assert.equal((await fx.status("pilot")).jobs.length, 0);
  const added = await fx.enqueue("pilot", [handle], 10, snapshot);
  assert.equal(added.status, 202);
  assert.equal((await added.json()).inserted, 1);
  assert.equal((await (await fx.enqueue("pilot", [handle], 10, snapshot)).json()).inserted, 0);
  assert.equal(await fx.run(), "review");
  assert.equal(fx.loadEvidence.mock.callCount(), 0);
  assert.deepEqual(fx.diagnose.mock.calls[0].arguments[0].evidence, product);
});

test("expired evidence makes no API request and refresh of the canonical pair resumes the original job", async t => {
  const fx = fixture(t);
  fx.env.GEMINI_SEO_SOURCE = "verified-d1";
  const handle = "watch-one";
  const product = knownProduct(handle);
  const first = { evidence: [product], capturedAt: new Date(startTime).toISOString() };
  await fx.enqueue("earlier", [handle], 10, first);
  const later = startTime + 37 * 3_600_000;
  fx.setTime(later);
  assert.equal(await fx.run(), "pending");
  const earlier = await fx.status("earlier");
  assert.equal(earlier.jobs[0].reason, "verified_public_evidence_required");
  assert.equal(earlier.jobs[0].attempts, 0);
  assert.equal(earlier.gate.requests, 0);
  assert.equal(fx.diagnose.mock.callCount(), 0);
  assert.equal(fx.loadEvidence.mock.callCount(), 0);

  product.en.title = "Refreshed test watch";
  const newest = { evidence: [product], capturedAt: new Date(later).toISOString() };
  assert.equal((await fx.enqueue("refresh", [handle], 11, newest)).status, 202);
  assert.equal(await fx.run(), "review");
  assert.equal(fx.diagnose.mock.calls[0].arguments[0].evidence.en.title, product.en.title);
  assert.equal((await fx.status("earlier")).jobs[0].state, "review");
});

test("renewal selects bounded, distinct pending pairs and updates original jobs without inserting", async t => {
  const fx = fixture(t);
  const handles = Array.from({ length: 12 }, (_, index) => "watch-" + String(index).padStart(2, "0"));
  const oldEvidence = { capturedAt: new Date(startTime).toISOString(), evidence: handles.map(knownProduct) };
  assert.equal((await fx.refresh()).status, 404);
  fx.env.GEMINI_SEO_SOURCE = "verified-d1";
  assert.equal((await fx.refresh("unauthorized")).status, 404);
  assert.equal((await fx.enqueue("older", handles, 10, oldEvidence)).status, 202);
  const first = handles[0];
  const duplicate = { ...oldEvidence, evidence: [knownProduct(first)] };
  assert.equal((await fx.enqueue("priority", [first], 1, duplicate)).status, 202);
  assert.deepEqual(await (await fx.refresh()).json(), { jobs: [] });
  const resume = startTime + 31 * 3_600_000;
  const providerLimit = Object.assign(new Error("429"), { kind: "quota", retryAt: resume });
  assert.equal(await fx.run({ diagnose: async () => { throw providerLimit; } }), "pending");

  const future = startTime + 30 * 3_600_000;
  fx.setTime(future - 1);
  assert.deepEqual(await (await fx.refresh()).json(), { jobs: [] });
  fx.setTime(future);
  const renew = await fx.refresh();
  assert.equal(renew.status, 200);
  assert.equal(renew.headers.get("cache-control"), "no-store");
  assert.deepEqual((await renew.json()).jobs, [
    { batch: "priority", handle: first },
    ...handles.slice(1, 10).map(handle => ({ batch: "older", handle })),
  ]);

  const renewed = { capturedAt: new Date(future).toISOString(), evidence: [knownProduct(first)], refreshOnly: true };
  const missing = await fx.enqueue("missing", [first], 1, renewed);
  assert.equal(missing.status, 409);
  assert.deepEqual(await missing.json(), { batch: "missing", queued: [], inserted: 0, deferred: [first] });
  assert.equal((await fx.status("missing")).jobs.length, 0);
  const existing = await fx.enqueue("priority", [first], 1, renewed);
  assert.equal(existing.status, 202);
  assert.equal((await existing.json()).inserted, 0);
  assert.ok(!(await (await fx.refresh()).json()).jobs.some(job => job.handle === first));
  const paused = await fx.status("priority");
  assert.equal(paused.gate.blocked_until_ms, resume);
  assert.equal(paused.jobs[0].available_ms, resume);
  assert.equal(paused.jobs[0].attempts, 1);
  assert.equal(await fx.run(), "idle");
  fx.setTime(resume);
  assert.equal(await fx.run(), "review");
  assert.equal((await fx.status("priority")).jobs[0].attempts, 2);
  assert.equal((await fx.status("older")).jobs.length, handles.length);
});

test("the JST selection reservation handles overlapping runs and reopens at the next midnight", async t => {
  const midnight = Date.parse("2026-12-31T15:00:00Z");
  const fx = fixture(t, midnight - 1);
  fx.env.GEMINI_SEO_SOURCE = "verified-d1";
  function select(token = testToken) {
    return geminiSeoRequest(new Request(`${route}/selection`, {
      method: "POST", headers: { authorization: `Bearer ${token}` },
    }), fx.env);
  }
  assert.equal((await select("invalid")).status, 404);
  const overlapping = await Promise.all([select(), select(), select()]);
  const results = await Promise.all(overlapping.map(result => result.json()));
  assert.equal(results.filter(result => result.alreadySelected).length, 2);
  assert.deepEqual(results.find(result => !result.alreadySelected), {
    day: "2026-12-31", jobs: [], excluded: [],
  });
  fx.setTime(midnight);
  assert.deepEqual(await (await select()).json(), { day: "2027-01-01", jobs: [], excluded: [] });
  assert.deepEqual(await (await select()).json(), { day: "2027-01-01", alreadySelected: true });
});

test("failed renewals enter cooldown, preserve provider deadlines and resume the original jobs", async t => {
  const fx = fixture(t);
  fx.env.GEMINI_SEO_SOURCE = "verified-d1";
  const old = ["watch-one", "watch-two"];
  function captured(handles, at) {
    return { capturedAt: new Date(at).toISOString(), evidence: handles.map(knownProduct) };
  }
  function mark(handles) {
    return geminiSeoRequest(new Request(`${route}/refresh`, {
      method: "POST", headers: { authorization: `Bearer ${testToken}` }, body: JSON.stringify({ handles }),
    }), fx.env);
  }
  await fx.enqueue("original", old, 10, captured(old, startTime));
  await fx.enqueue("duplicate", [old[1]], 20, captured([old[1]], startTime));
  const failureTime = startTime + 37 * 3_600_000;
  const due = failureTime + 72 * 3_600_000;
  const providerResume = due + 3_600_000;
  const providerLimit = Object.assign(new Error("429"), { kind: "quota", retryAt: providerResume });
  assert.equal(await fx.run({ diagnose: async () => { throw providerLimit; } }), "pending");

  fx.setTime(failureTime);
  const fresh = ["new-watch"];
  await fx.enqueue("new", fresh, 40, captured(fresh, failureTime));
  assert.equal((await mark([...old, old[0]])).status, 400);
  assert.deepEqual(await (await mark([...old, ...fresh])).json(), { held: 3 });
  assert.deepEqual(await (await mark(old)).json(), { held: 0 });
  assert.equal((await fx.status("new")).jobs[0].state, "pending");
  const failed = (await fx.status("original")).jobs;
  assert.deepEqual(failed.map(job => [job.state, job.reason, job.attempts, job.available_ms]), [
    ["held", "public_evidence_renewal_failed", 1, providerResume],
    ["held", "public_evidence_renewal_failed", 0, due],
  ]);
  assert.equal((await fx.status("duplicate")).jobs[0].state, "held");
  assert.deepEqual(await (await fx.refresh()).json(), { jobs: [] });
  assert.equal(fx.diagnose.mock.callCount(), 0);

  const selection = await geminiSeoRequest(new Request(`${route}/selection`, {
    method: "POST", headers: { authorization: `Bearer ${testToken}` },
  }), fx.env);
  assert.deepEqual((await selection.json()).excluded.sort(), [...old, ...fresh].sort());

  fx.setTime(due - 1);
  assert.ok(!(await (await fx.refresh()).json()).jobs.some(job => old.includes(job.handle)));
  fx.setTime(due);
  const targets = (await (await fx.refresh()).json()).jobs;
  assert.ok(targets.some(job => job.handle === old[1]));
  assert.ok(!targets.some(job => job.handle === old[0]));
  assert.equal((await fx.enqueue("original", old, 50, { ...captured(old, due), refreshOnly: true })).status, 202);
  const resumed = (await fx.status("original")).jobs;
  assert.deepEqual(resumed.map(job => [job.state, job.reason, job.attempts, job.available_ms]), [
    ["pending", null, 1, providerResume],
    ["pending", null, 0, due],
  ]);
  assert.equal((await fx.status("duplicate")).jobs[0].state, "pending");
  assert.ok(!(await (await fx.refresh()).json()).jobs.some(job => old.includes(job.handle)));
});

test("scheduled starts are spaced by 15 minutes even when stale evidence makes no Gemini call", async t => {
  const fx = fixture(t);
  fx.env.GEMINI_SEO_SOURCE = "verified-d1";
  const stale = ["watch-old"];
  await fx.enqueue("old", stale, 10, {
    capturedAt: new Date(startTime).toISOString(), evidence: stale.map(knownProduct),
  });
  const later = startTime + 37 * 3_600_000;
  fx.setTime(later);
  const fresh = ["watch-fresh"];
  await fx.enqueue("new", fresh, 20, {
    capturedAt: new Date(later).toISOString(), evidence: fresh.map(knownProduct),
  });
  const first = await geminiSeoRequest(new Request(`${route}/run?scheduled=1`, {
    method: "POST", headers: { authorization: `Bearer ${testToken}` },
  }), fx.env);
  assert.deepEqual(await first.json(), { outcome: "pending" });
  assert.equal((await fx.status("old")).gate.requests, 0);
  fx.setTime(later + 900_000 - 1);
  assert.equal(await fx.run({ scheduled: true }), "idle");
  assert.equal(fx.diagnose.mock.callCount(), 0);
  fx.setTime(later + 900_000);
  assert.equal(await fx.run({ scheduled: true }), "review");
  assert.equal(fx.diagnose.mock.callCount(), 1);
});

test("at most twenty Gemini requests including failures count in a Pacific day", async t => {
  const midnight = Date.parse("2026-12-30T08:00:00Z");
  const first = midnight - 6 * 3_600_000;
  const fx = fixture(t, first);
  fx.env.GEMINI_SEO_DAILY_LIMIT = "20";
  const watches = Array.from({ length: 20 }, (_, i) => `watch-${String(i).padStart(2, "0")}`);
  await fx.enqueue("day", watches, 10);
  const transient = Object.assign(new Error("temporary"), { kind: "transient" });
  const diagnosis = t.mock.fn(async () => {
    if (diagnosis.mock.callCount() === 0) throw transient;
    return review;
  });
  assert.equal(await fx.run({ scheduled: true, diagnose: diagnosis }), "pending");
  for (let i = 1; i < 20; i++) {
    fx.setTime(first + i * 900_000);
    assert.equal(await fx.run({ scheduled: true, diagnose: diagnosis }), "review");
  }
  fx.setTime(midnight - 1);
  assert.equal(await fx.run({ scheduled: true, diagnose: diagnosis }), "daily_limit");
  assert.equal(diagnosis.mock.callCount(), 20);
  const capped = await fx.status("day");
  assert.equal(capped.gate.requests, 20);
  assert.equal(capped.jobs.filter(job => job.state === "review").length, 19);
  fx.setTime(midnight);
  assert.equal(await fx.run({ scheduled: true, diagnose: diagnosis }), "review");
  assert.equal((await fx.status("day")).gate.requests, 1);
});

test("provider output persists only a known reason, never untrusted error text", async t => {
  const fx = fixture(t);
  await fx.enqueue("safe", ["watch-one"]);
  const fail = (kind, reason) => async () => { throw Object.assign(new Error("hidden"), { kind, reason }); };
  assert.equal(await fx.run({ diagnose: fail("invalid_output", "untrusted details") }), "held");
  assert.equal((await fx.status("safe")).jobs[0].reason, "diagnosis_needs_review");
  fx.setTime(startTime + 12_000);
  await fx.enqueue("config", ["watch-two"]);
  assert.equal(await fx.run({ diagnose: fail("fatal", "provider_http_403") }), "halted");
  const config = await fx.status("config");
  assert.equal(config.jobs[0].reason, "provider_http_403");
  assert.equal(config.gate.halted, "provider_http_403");
});

test("provider 429 persists a global hold and resumes the same jobs after Retry-After", async t => {
  const fx = fixture(t);
  await fx.enqueue("other", ["watch-two"], 20);
  await fx.enqueue("pilot", ["watch-one"], 10);
  const fetchImpl = t.mock.fn(async () => Response.json({ error: { status: "RESOURCE_EXHAUSTED" } }, {
    status: 429, headers: { "retry-after": "120" },
  }));
  assert.equal(await fx.run({ diagnose: args => diagnoseWithGemini({ ...args, fetchImpl }) }), "pending");
  const resume = startTime + 120_000;
  const queued = await fx.status("pilot");
  assert.equal(fetchImpl.mock.callCount(), 1);
  assert.equal(queued.gate.blocked_until_ms, resume);
  assert.equal(queued.gate.requests, 1);
  assert.deepEqual(queued.jobs[0], {
    handle: "watch-one", state: "pending", attempts: 1, available_ms: resume, reason: "gemini_quota",
    diagnosis: null, usage: null,
  });
  fx.setTime(resume - 1);
  assert.equal(await fx.run(), "idle");
  assert.equal((await fx.status("other")).jobs[0].attempts, 0);
  assert.equal(fx.diagnose.mock.callCount(), 0);
  fx.setTime(resume);
  assert.equal(await fx.run(), "review");
  assert.equal(await fx.run(), "idle");
  fx.setTime(resume + 12_000);
  assert.equal(await fx.run(), "review");
  const retried = (await fx.status("pilot")).jobs[0];
  assert.equal(retried.attempts, 2);
  assert.equal(retried.reason, null);
  assert.deepEqual(retried.diagnosis, review.result);
  assert.deepEqual(retried.usage, review.usage);
  assert.equal((await fx.status("other")).jobs[0].state, "review");
});

test("local free-tier request cap stops calls until the Pacific day rolls over", async t => {
  const midnight = Date.parse("2026-12-30T08:00:00Z");
  const fx = fixture(t, midnight - 60_000);
  fx.env.GEMINI_SEO_DAILY_LIMIT = "1";
  await fx.enqueue("pilot", ["watch-one", "watch-two"]);
  assert.equal(await fx.run(), "review");
  fx.setTime(midnight - 1);
  assert.equal(await fx.run(), "daily_limit");
  assert.equal(await fx.run(), "idle");
  assert.equal((await fx.status("pilot")).gate.blocked_until_ms, midnight);
  assert.equal(fx.loadEvidence.mock.callCount(), 1);
  assert.equal(fx.diagnose.mock.callCount(), 1);
  fx.setTime(midnight);
  assert.equal(await fx.run(), "review");
  const resumed = await fx.status("pilot");
  assert.equal(fx.diagnose.mock.callCount(), 2);
  assert.equal(resumed.gate.requests, 1);
  assert.equal(resumed.gate.period_end_ms, midnight + 86_400_000);
  assert.deepEqual(resumed.jobs.map(job => job.state), ["review", "review"]);
  assert.equal(nextPacificMidnight(Date.parse("2026-03-08T08:30:00Z")), Date.parse("2026-03-09T07:00:00Z"));
  assert.equal(nextPacificMidnight(Date.parse("2026-11-01T07:30:00Z")), Date.parse("2026-11-02T08:00:00Z"));
});

test("disabled, paid, unconfirmed and incomplete configurations do not open the database or call Gemini", async t => {
  const fx = fixture(t);
  const cases = [
    { GEMINI_SEO_MODE: "off" }, { GEMINI_SEO_MODE: "paid" }, { GEMINI_SEO_KEY: undefined },
    { GEMINI_SEO_FREE_PROJECT: "other-project" }, { GEMINI_SEO_DAILY_LIMIT: "21" },
    { GEMINI_SEO_DAILY_LIMIT: "0" }, { GEMINI_SEO_DAILY_LIMIT: "1.5" }, { SHOPIFY_EVENTS_DB: undefined },
  ];
  for (const overrides of cases) {
    assert.equal(await runGeminiSeo({ ...fx.env, ...overrides }, {
      loadEvidence: fx.loadEvidence, diagnose: fx.diagnose,
    }), "disabled");
  }
  assert.equal(fx.db.prepare.mock.callCount(), 0);
  assert.equal(fx.loadEvidence.mock.callCount(), 0);
  assert.equal(fx.diagnose.mock.callCount(), 0);
});

test("overlapping scheduled runs share one D1 lease and dispatch only one request", async t => {
  const fx = fixture(t);
  const { promise: firstRequest, resolve: markDispatched } = Promise.withResolvers();
  const { promise: finishRequest, resolve: finish } = Promise.withResolvers();
  await fx.enqueue("pilot", ["watch-one", "watch-two"]);
  const running = fx.run({ diagnose: async () => {
    markDispatched();
    return finishRequest;
  } });
  await firstRequest;
  assert.equal((await fx.status("pilot")).jobs[0].state, "running");
  const parallel = await Promise.all([fx.run(), fx.run(), fx.run()]);
  assert.deepEqual(parallel, ["idle", "idle", "idle"]);
  assert.equal(fx.loadEvidence.mock.callCount(), 1);
  assert.equal(fx.diagnose.mock.callCount(), 0);
  finish(review);
  assert.equal(await running, "review");
  fx.setTime(startTime + 12_000);
  assert.equal(await fx.run(), "review");
});

test("ineligible public evidence is held without a Gemini call or a request reservation", async t => {
  const fx = fixture(t);
  await fx.enqueue("pilot", ["watch-one"]);
  const fetchImpl = t.mock.fn(async () => new Response("<html>hidden</html>", {
    status: 200, headers: { "content-type": "text/html", "x-robots-tag": "noindex" },
  }));
  const loadEvidence = handle => loadPublicProductEvidence(handle, fetchImpl);
  assert.equal(await fx.run({ loadEvidence }), "held");
  assert.equal(fetchImpl.mock.callCount(), 2);
  assert.equal(fx.diagnose.mock.callCount(), 0);
  const data = await fx.status("pilot");
  assert.equal(data.gate.requests, 0);
  assert.equal(data.jobs[0].state, "held");
  assert.equal(data.jobs[0].reason, "storefront_ja_robots_http");
  assert.equal(data.jobs[0].attempts, 0);
});

test("an existing worker still handles its own fetch, cron, and waitUntil calls", async t => {
  const fx = fixture(t);
  const fetch = t.mock.fn(async () => new Response("legacy"));
  const scheduled = t.mock.fn(async (event, env, ctx) => {
    if (event.cron === "0 * * * *") ctx.waitUntil(Promise.resolve("legacy cron"));
  });
  const worker = withGeminiSeo({ fetch, scheduled });
  const tasks = [];
  const ctx = { waitUntil: task => tasks.push(task) };
  const request = new Request("https://worker.example/sitemap.xml");
  assert.equal(await (await worker.fetch(request, fx.env, ctx)).text(), "legacy");
  assert.deepEqual(fetch.mock.calls[0].arguments, [request, fx.env, ctx]);
  assert.equal((await worker.fetch(new Request(route), fx.env, ctx)).status, 404);
  assert.equal(fetch.mock.callCount(), 1);
  const legacyEvent = { cron: "0 * * * *" };
  await worker.scheduled(legacyEvent, fx.env, ctx);
  assert.deepEqual(scheduled.mock.calls[0].arguments, [legacyEvent, fx.env, ctx]);
  assert.equal(fx.db.prepare.mock.callCount(), 0);
  assert.deepEqual(await Promise.all(tasks), ["legacy cron"]);
  tasks.length = 0;
  const geminiEvent = { cron: "*/15 * * * *" };
  await worker.scheduled(geminiEvent, fx.env, ctx);
  assert.deepEqual(scheduled.mock.calls[1].arguments, [geminiEvent, fx.env, ctx]);
  assert.equal(tasks.length, 1);
  assert.deepEqual(await Promise.all(tasks), ["idle"]);
  assert.equal(fx.db.prepare.mock.callCount(), 1);
});

test("pilot declares ten unique publicly verified bilingual product pairs across six brands", () => {
  const pilot = JSON.parse(readFileSync(new URL("gemini-pilot.json", import.meta.url), "utf8"));
  assert.equal(pilot.handles.length, 10);
  assert.equal(new Set(pilot.handles).size, 10);
  assert.deepEqual(pilot.expected.map(product => product.handle), pilot.handles);
  assert.equal(new Set(pilot.expected.map(product => product.brand)).size, 6);
  for (const { handle, canonical, reference, caseThicknessMm } of pilot.expected) {
    assert.equal(canonical.ja, `https://www.contevanou.com/products/${handle}`);
    assert.equal(canonical.en, `https://en.contevanou.com/products/${handle}`);
    assert.ok(reference && caseThicknessMm > 0);
  }
});
