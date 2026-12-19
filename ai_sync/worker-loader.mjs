// This file is inserted into the reviewed worker.js, never deployed on its own.
const memory = new Map();
async function readPublicDocument(request, env, hostname, path) {
  const key = hostname + path;
  let selected = null;
  for (const pointer of ["ai:current", "ai:previous"]) {
    try {
      const manifest = await env.AI_KB.get(pointer, "json");
      const hash = manifest?.files?.[key];
      if (manifest?.schema !== 1 || !(manifest.count >= 600) ||
          !/^[a-f0-9]{64}$/.test(hash)) continue;
      const bytes = await env.AI_KB.get("ai:file:" + hash, "arrayBuffer");
      if (!bytes || bytes.byteLength < 1000 || bytes.byteLength >= 1900000) continue;
      const actual = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
        v => v.toString(16).padStart(2, "0")).join("");
      if (actual !== hash) continue;
      selected = {bytes, hash};
      memory.set(key, selected);
      break;
    } catch {
      // A missing or lagging key must not expose a partially replicated release.
    }
  }
  if (!selected) {
    console.warn("AI delivery: verified pointer unavailable");
    selected = memory.get(key);
  }
  if (!selected) return new Response(null, {
    status: 503, headers: {"Cache-Control":"no-store", "Retry-After":"60"}
  });
  const etag = '"' + selected.hash + '"';
  const headers = {
    ...AI_FILE_HEADERS,
    "Content-Type": (path === "/agents.md" ? "text/markdown" : "text/plain") + "; charset=utf-8",
    "Cache-Control":"public, max-age=60, must-revalidate, no-transform",
    "X-CONTEVANOU-AI-Version": selected.hash.slice(0,16),
    "ETag": etag
  };
  const match = (request.headers.get("If-None-Match") || "").split(",")
    .some(v => v.trim() === "*" || v.trim().replace(/^W\//, "") === etag);
  return new Response(match || request.method === "HEAD" ? null : selected.bytes,
    {status:match ? 304 : 200, headers});
}

function isPublicDocument(request, hostname, path) {
  return (hostname === "www.contevanou.com" || hostname === "en.contevanou.com") &&
    (request.method === "GET" || request.method === "HEAD") &&
    ["/agents.md", "/llms.txt", "/llms-full.txt"].includes(path);
}
