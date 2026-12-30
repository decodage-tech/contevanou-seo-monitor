import assert from "node:assert/strict";
import { test } from "node:test";
import { diagnoseWithGemini, GEMINI_MODEL, nextPacificMidnight } from "./gemini-provider.mjs";

const evidence = { handle: "test-watch", customer: "omit-customer" };
for (const [locale, domain] of [["ja", "www"], ["en", "en"]]) {
  evidence[locale] = {
    url: `https://${domain}.contevanou.com/products/test-watch`,
    title: locale === "ja" ? "腕時計 REF-01" : "Watch REF-01",
    metaDescription: "omit-raw-description",
    facts: { sku: "REF-01", price: 560000, currency: "JPY", supplier: "omit-supplier" },
    images: [{ id: "image-1", alt: locale === "ja" ? "blue_dial, front_view" : "" }, { id: "image-2", alt: "" }],
    links: [
      { url: `https://${domain}.contevanou.com/pages/access`, kind: "access" },
      { url: `https://${domain}.contevanou.com/pages/access?customer=omit-query`, kind: "access" },
      { url: "https://example.org/pages/omit-external", kind: "access" },
    ],
  };
}

function exampleDiagnosis() {
  const categories = ["seo", "meo", "aeo", "geo", "translation", "alt", "links", "inbound"];
  const section = {
    finding: { ja: "日英の品番が一致しています。", en: "The reference matches on both product pages." },
    draft: { ja: "商品名に品番を添えます。", en: "Add the reference to the product title." },
    status: "supported", sourceIds: ["ja-page", "en-page"],
  };
  return { sections: Object.fromEntries(categories.map(name => [name, structuredClone(section)])),
    altDrafts: [{ imageId: "en-image-1", alt: "Front view showing the blue dial." }],
    linkDrafts: [{ targetId: "ja-link-1", anchor: "店舗へのアクセス" }] };
}

function ok(output = exampleDiagnosis(), finishReason = "STOP") {
  return Response.json({
    responseId: "run-example", modelVersion: GEMINI_MODEL, usageMetadata: { promptTokenCount: 500 },
    candidates: [{ finishReason, content: { parts: [{ thought: true, text: "ignore" }, { text: JSON.stringify(output) }] } }],
  });
}

function invoke(response, sample = evidence) {
  return diagnoseWithGemini({ apiKey: "placeholder-key", evidence: sample, fetchImpl: async () => response });
}

test("requests only standard Gemini with sanitized evidence and returns source-bound drafts", async () => {
  const { result, usage } = await diagnoseWithGemini({ apiKey: "placeholder-key", evidence,
    fetchImpl: async (url, request) => {
      assert.equal(url, `https://generativelanguage.googleapis.com/v1/models/${GEMINI_MODEL}:generateContent`);
      assert.equal(request.headers["x-goog-api-key"], "placeholder-key");
      assert.equal(request.redirect, "error");
      assert.doesNotMatch(request.body, /omit-|placeholder-key/);
      const body = JSON.parse(request.body);
      assert.equal(body.tools, undefined);
      assert.equal(body.cachedContent, undefined);
      assert.equal(body.generationConfig.responseMimeType, "application/json");
      return ok();
    } });
  assert.equal(result.reviewStatus, "draft");
  assert.deepEqual(result.priority, ["inbound", "meo"]);
  assert.equal(result.linkDrafts[0].url, evidence.ja.links[0].url);
  assert.equal(result.altDrafts[0].sourceId, "ja-image-1");
  assert.deepEqual(result.altReviewIds, ["ja-image-2", "en-image-2"]);
  assert.match(result.sections.inbound.draft.ja, /東京・代々木.*店舗アクセス/);
  assert.match(result.sections.inbound.draft.en, /store access page.*Yoyogi, Tokyo/);
  assert.ok(result.sections.inbound.sourceIds.includes("en-link-1"));
  assert.equal(usage.promptTokenCount, 500);
});

test("rejects invalid evidence, made-up sources and truncated or unsourced drafts", async () => {
  await assert.rejects(invoke(ok(), { ...evidence, en: null }), { kind: "invalid_evidence" });
  const wrongLink = exampleDiagnosis();
  wrongLink.linkDrafts[0].targetId = "ja-link-2";
  await assert.rejects(invoke(ok(wrongLink)), { kind: "invalid_output" });
  const wrongAlt = exampleDiagnosis();
  wrongAlt.altDrafts[0].imageId = "en-image-2";
  await assert.rejects(invoke(ok(wrongAlt)), { kind: "invalid_output" });
  const wrongCitation = exampleDiagnosis();
  wrongCitation.sections.geo.sourceIds = ["unknown"];
  await assert.rejects(invoke(ok(wrongCitation)), { kind: "invalid_output" });
  await assert.rejects(invoke(ok(exampleDiagnosis(), "MAX_TOKENS")), { kind: "invalid_output" });
});

test("holds the 7776-STC-65501 silver ALT conflict without inventing a locale difference", async () => {
  const inspected = { handle: "7776-stc-65501" };
  for (const locale of ["ja", "en"]) {
    const page = structuredClone(evidence[locale]);
    inspected[locale] = { ...page, url: page.url.replace("test-watch", inspected.handle),
      title: "RAYMOND WEIL 7776-STC-65501", facts: { ...page.facts, sku: "7776-STC-65501", specs: { dial: "blue" } },
      images: [{ id: "image-1", alt: "silver_dial, front_view", altLength: 24 }],
    };
  }
  const generated = exampleDiagnosis();
  generated.sections.alt.finding.en = "The Japanese and English ALT descriptions name different dial colors.";
  generated.altDrafts[0].alt = "Silver dial viewed from the front.";
  const { result } = await diagnoseWithGemini({ apiKey: "placeholder-key", evidence: inspected,
    fetchImpl: async (_url, request) => {
      const sent = JSON.parse(JSON.parse(request.body).contents[0].parts[0].text);
      assert.deepEqual(sent.pages.map(page => page.facts.specs.dial), ["blue", "blue"]);
      assert.ok(sent.pages.every(page => page.images[0].dialColorNeedsReview));
      assert.doesNotMatch(request.body, /silver_dial/);
      return ok(generated);
    } });

  assert.deepEqual(result.altDrafts, []);
  assert.deepEqual(result.altReviewIds, ["ja-image-1", "en-image-1"]);
  assert.equal(result.sections.alt.status, "evidence_gap");
  assert.match(result.sections.alt.finding.en, /product specifications and existing image ALT/);
  assert.deepEqual(result.reviewWarnings.map(warning => [warning.kind, warning.imageId, warning.catalogColors, warning.altColors]), [
    ["dial_alt_color_conflict", "ja-image-1", ["blue"], ["silver"]],
    ["dial_alt_color_conflict", "en-image-1", ["blue"], ["silver"]],
  ]);
});

test("keeps overlapping dial-color evidence and discards machine labels in a proposed ALT", async () => {
  const sample = structuredClone(evidence);
  sample.ja.facts.specs = { dial: "blue_green / black" };
  const { result: compatible } = await invoke(ok(), sample);
  assert.equal(compatible.altDrafts.length, 1);
  assert.deepEqual(compatible.reviewWarnings, []);

  const generated = exampleDiagnosis();
  generated.altDrafts[0].alt = "front_view, blue_dial";
  const { result } = await invoke(ok(generated), sample);
  assert.deepEqual(result.altDrafts, []);
  assert.ok(result.altReviewIds.includes("en-image-1"));
  assert.deepEqual(result.reviewWarnings, [{ kind: "machine_label_in_alt_draft", imageId: "en-image-1" }]);
});

test("holds daily quota until Pacific midnight across standard and daylight time", async () => {
  for (const [from, to] of [
    ["2026-12-30T09:00:00Z", "2026-12-31T08:00:00.000Z"],
    ["2026-07-01T09:00:00Z", "2026-07-02T07:00:00.000Z"],
    ["2026-03-07T09:00:00Z", "2026-03-08T08:00:00.000Z"],
    ["2026-10-31T09:00:00Z", "2026-11-01T07:00:00.000Z"],
  ]) {
    assert.equal(new Date(nextPacificMidnight(Date.parse(from))).toISOString(), to);
  }
  const response = Response.json({ error: { details: [
    { "@type": "type.googleapis.com/google.rpc.QuotaFailure",
      violations: [{ quotaId: "GenerateRequestsPerDayPerProjectPerModel-FreeTier" }] },
  ] } }, { status: 429 });
  const retryAt = nextPacificMidnight() + 1000;
  await assert.rejects(invoke(response), { kind: "quota", reason: "daily_quota", retryAt });
});

test("honors provider RetryInfo and Retry-After and stops on free-tier restriction", async () => {
  const now = Date.now();
  const tooMany = Response.json({ error: { details: [
    { "@type": "type.googleapis.com/google.rpc.RetryInfo", retryDelay: "150.1s" },
  ] } }, { status: 429, headers: { "retry-after": "110" } });
  await assert.rejects(invoke(tooMany), error =>
    error.kind === "quota" && error.reason === "rate_limit" && error.retryAt >= now + 150100);
  const unavailable = Response.json({}, { status: 503, headers: { "retry-after": "100" } });
  await assert.rejects(invoke(unavailable), error => error.kind === "transient" && error.retryAt >= now + 100000);
  await assert.rejects(invoke(Response.json({ error: {
    message: "The Gemini API free tier is not available for this project.",
  } }, { status: 403 })), { kind: "fatal", reason: "free_tier_unavailable" });
  await assert.rejects(invoke(Response.json({ serviceTier: "priority" })), { kind: "fatal" });
});
