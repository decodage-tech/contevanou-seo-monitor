import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { resolve } from "node:path";

const origins = new Set(["https://www.contevanou.com", "https://en.contevanou.com"]);
const handlePattern = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const userAgent = "Contevanou-SEOMonitor/1.0 (+https://www.contevanou.com/)";
const preservedHeaders = ["content-type", "content-length", "x-robots-tag", "content-signal", "cf-mitigated"];

async function fetchPublicStorefront(request, verifiedLinks) {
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
  const response = await fetch(url, {
    method, redirect: "manual", credentials: "omit", signal: AbortSignal.timeout(12_000),
    headers: { Accept: "text/html", "User-Agent": userAgent },
  });
  const headers = new Headers();
  for (const key of preservedHeaders) {
    if (response.headers.has(key)) headers.set(key, response.headers.get(key));
  }
  if (method === "HEAD") verifiedLinks.set(url.href, { status: response.status, headers });
  return new Response(response.body, { status: response.status, headers });
}

async function capture(handles, runtime) {
  const { Miniflare } = createRequire(resolve(runtime, "package.json"))("miniflare");
  const source = await readFile(new URL("./gemini-evidence.mjs", import.meta.url), "utf8");
  const verifiedLinks = new Map();
  const worker = new Miniflare({
    compatibilityDate: "2025-06-17",
    modules: [
      {
        type: "ESModule",
        path: "collector.mjs",
        contents: `
          import { loadPublicProductEvidence } from "./gemini-evidence.mjs";
          export default {
            async fetch(request, env) {
              try {
                const handle = new URL(request.url).pathname.slice(1);
                const evidence = await loadPublicProductEvidence(handle, (url, init) => env.STOREFRONT.fetch(url, init));
                return Response.json(evidence);
              } catch {
                return new Response(null, { status: 422 });
              }
            },
          };
        `,
      },
      { type: "ESModule", path: "gemini-evidence.mjs", contents: source },
    ],
    serviceBindings: { STOREFRONT: request => fetchPublicStorefront(request, verifiedLinks) },
  });
  try {
    const capturedAt = new Date().toISOString();
    const evidence = [];
    for (const handle of handles) {
      const response = await worker.dispatchFetch(`http://localhost/${handle}`);
      if (response.ok) evidence.push(await response.json());
    }
    return { capturedAt, evidence };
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
