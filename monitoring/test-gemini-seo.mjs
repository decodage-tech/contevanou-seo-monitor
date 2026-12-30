import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { loadPublicProductEvidence } from "./gemini-evidence.mjs";
import { diagnoseWithGemini, nextPacificMidnight } from "./gemini-provider.mjs";
import { geminiSeoRequest, runGeminiSeo, withGeminiSeo } from "./gemini-seo.mjs";

const migration = readFileSync(new URL("gemini-seo.sql", import.meta.url), "utf8");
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
  function enqueue(batch, handles, priority) {
    return geminiSeoRequest(new Request(`${route}/queue`, {
      method: "POST",
      headers: { authorization: `Bearer ${testToken}` },
      body: JSON.stringify({ batch, handles, priority }),
    }), env);
  }
  async function status(batch) {
    const result = await geminiSeoRequest(new Request(`${route}?batch=${batch}`, {
      headers: { authorization: `Bearer ${testToken}` },
    }), env);
    assert.equal(result.status, 200);
    return result.json();
  }
  return { db, env, loadEvidence, diagnose, run, enqueue, status, setTime: value => { now = value; } };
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
    { GEMINI_SEO_FREE_PROJECT: "other-project" }, { GEMINI_SEO_DAILY_LIMIT: "51" },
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
  const geminiEvent = { cron: "*/2 * * * *" };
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
