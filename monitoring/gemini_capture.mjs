import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const origins = new Set(["https://www.contevanou.com", "https://en.contevanou.com"]);
const handlePattern = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const execute = promisify(execFile);
const transportPath = fileURLToPath(new URL("./gemini_fetch.py", import.meta.url));
const preservedHeaders = ["content-type", "x-robots-tag", "content-signal", "cf-mitigated"];
const transportReasons = new Set(["invalid_destination", "body_too_large", "tls_certificate", "timeout", "network"]);

function count(diagnostics, reason) {
  diagnostics[reason] = (diagnostics[reason] || 0) + 1;
}

async function fetchPublicStorefront(request, verifiedLinks, diagnostics) {
  const { method } = request;
  const url = new URL(request.url);
  const allowedPath = method === "GET" ? /^\/products\/[a-z0-9-]+$/ :
    method === "HEAD" && /^\/(?:collections|pages)\/[a-z0-9-]+$/;
  if (!origins.has(url.origin) || url.username || url.password || url.search || url.hash ||
      !allowedPath || !allowedPath.test(url.pathname)) {
    return new Response(null, { status: 400 });
  }

  if (method === "HEAD" && verifiedLinks.has(url.href)) {
    const { status, headers } = verifiedLinks.get(url.href);
    return new Response(null, { status, headers });
  }
  const locale = url.hostname === "en.contevanou.com" ? "en" : "ja";
  try {
    const { stdout } = await execute("python3", [transportPath, method, url.href], {
      encoding: "buffer", timeout: 15_000, maxBuffer: 2_064_000,
    });
    const separator = stdout.indexOf(10);
    if (separator < 1 || separator > 8192) throw new Error("Invalid public reply");
    const reply = JSON.parse(stdout.subarray(0, separator).toString("utf8"));
    if (!Number.isInteger(reply.status) || reply.status < 200 || reply.status > 599 || !reply.headers) {
      throw new Error("Invalid public reply");
    }
    const headers = new Headers();
    for (const key of preservedHeaders) {
      if (typeof reply.headers[key] === "string") headers.set(key, reply.headers[key]);
    }
    if (method === "HEAD") {
      verifiedLinks.set(url.href, { status: reply.status, headers });
      return new Response(null, { status: reply.status, headers });
    }
    const reason = transportReasons.has(reply.reason) ? reply.reason : `http_${reply.status}`;
    count(diagnostics, `transport_${locale}_${reason}`);
    const body = stdout.subarray(separator + 1);
    return new Response(body.length ? body : null, { status: reply.status, headers });
  } catch {
    if (method === "GET") count(diagnostics, `transport_${locale}_bridge_failure`);
    return new Response(null, { status: 503 });
  }
}

async function capture(handles, runtime) {
  const { Miniflare } = createRequire(resolve(runtime, "package.json"))("miniflare");
  const source = await readFile(new URL("./gemini-evidence.mjs", import.meta.url), "utf8");
  const verifiedLinks = new Map();
  const diagnostics = Object.create(null);
  const worker = new Miniflare({
    compatibilityDate: "2025-06-17",
    modules: [
      {
        type: "ESModule",
        path: "collector.mjs",
        contents: `
          import { loadPublicProductEvidence, StorefrontEvidenceError } from "./gemini-evidence.mjs";
          export default {
            async fetch(request, env) {
              try {
                const handle = new URL(request.url).pathname.slice(1);
                const evidence = await loadPublicProductEvidence(handle, (url, init) => env.STOREFRONT.fetch(url, init));
                return Response.json(evidence);
              } catch (error) {
                const reason = error instanceof StorefrontEvidenceError ? error.reason : "evidence_parser_failure";
                return Response.json({ reason }, { status: 422 });
              }
            },
          };
        `,
      },
      { type: "ESModule", path: "gemini-evidence.mjs", contents: source },
    ],
    serviceBindings: { STOREFRONT: request => fetchPublicStorefront(request, verifiedLinks, diagnostics) },
  });
  try {
    const capturedAt = new Date().toISOString();
    const evidence = [];
    const failed = [];
    for (const handle of handles) {
      const response = await worker.dispatchFetch(`http://localhost/${handle}`);
      const result = await response.json();
      if (response.ok) {
        evidence.push(result);
      } else {
        const accepted = /^storefront_(?:ja|en)_[a-z0-9_]{1,32}$/.test(result.reason);
        count(diagnostics, accepted ? result.reason : "evidence_parser_failure");
        if (accepted) failed.push(handle);
      }
    }
    return { capturedAt, evidence, failed, diagnostics };
  } finally {
    await worker.dispose();
  }
}

const handles = process.argv.slice(2);
const runtime = process.env.CONTEVANOU_GEMINI_MINIFLARE;
if (!runtime || !handles.length || handles.length > 10 ||
    !handles.every(handle => handle.length <= 120 && handlePattern.test(handle)) ||
    new Set(handles).size !== handles.length) {
  throw new Error("Incomplete verified public-evidence collection request");
}
try {
  process.stdout.write(JSON.stringify(await capture(handles, runtime)));
} catch {
  process.stderr.write("The public-evidence parser could not complete the request.\n");
  process.exitCode = 1;
}
