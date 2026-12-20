// Read-only extension of the existing sitemap-supplement module.
async function gitXml(env, legacy, metadata) {
  const fallback = { cur: legacy, meta: metadata };
  if (legacy.source !== "kv") return fallback;
  try {
    const blob = await env.SITEMAP_KV.get("xml:github:v1");
    if (!blob || blob.length > 1900000) return fallback;
    const doc = JSON.parse(blob);
    if (doc.version !== 1 || doc.base !== await sha256Hex(legacy.xml) ||
        doc.base !== metadata.sha256 || doc.baseUpdatedAt !== metadata.updatedAt) return fallback;
    for (const [source, part] of [["github", doc.current], ["github-previous", doc.previous]]) {
      if (!part || typeof part.xml !== "string" || part.xml.length > 900000 ||
          !Number.isFinite(Date.parse(part.updatedAt)) || await sha256Hex(part.xml) !== part.sha256) continue;
      const locs = [...part.xml.matchAll(/<loc>([^<>]+)<\/loc>/g)].map(x => x[1]);
      const body = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
        locs.map(u => "  <url>\n    <loc>" + u + "</loc>\n  </url>\n").join("") + "</urlset>";
      if (!locs.length || body !== part.xml || locs.length !== new Set(locs).size ||
          !locs.every(u => /^https:\/\/(?:www|en)\.contevanou\.com\/(?:pages|blogs|collections|products|policies)\/[a-zA-Z0-9._%~\/-]+$/.test(u) &&
            new URL(u).href === u && !/%(?:2f|5c|25|00|3f|23)/i.test(u)) ||
          !["www", "en"].every(h => locs.some(u => u.startsWith("https://" + h + ".")))) continue;
      return { cur: { xml: part.xml, source }, meta: {
        source, updatedAt: part.updatedAt, sha256: part.sha256,
        urlCount: locs.length, duplicateCount: 0, bytes: new TextEncoder().encode(part.xml).length
      } };
    }
  } catch { /* Preserve the previous endpoint if KV is unavailable. */ }
  return fallback;
}
