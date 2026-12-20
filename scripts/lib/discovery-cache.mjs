// Scoped wrapper for reviewed Worker modules. No KV writes or route changes.
export function discoveryCache(origin, now = Date.now) {
  const saved = new Map(),
    pending = new Map();
  const ttl = { '/robots.txt': [3600, 86400], '/.well-known/ucp': [300, 3600] };
  function view(x, request, age, stale = false) {
    const headers = new Headers(x.headers);
    headers.set('Age', String(Math.max(0, Math.floor(age))));
    if (stale) headers.set('Cache-Control', 'no-store');
    const tag = headers.get('ETag')?.replace(/^W\//, '');
    const match =
      !stale &&
      request.headers
        .get('If-None-Match')
        ?.split(',')
        .some(
          (s) =>
            s.trim() === '*' || (tag && s.trim().replace(/^W\//, '') === tag),
        );
    return new Response(match || request.method === 'HEAD' ? null : x.bytes, {
      status: match ? 304 : 200,
      headers,
    });
  }
  async function decode(res, path) {
    const h = res.headers,
      cc = h.get('cache-control') || '';
    if (
      res.status !== 200 ||
      !/(^|,)\s*public\s*(,|$)/i.test(cc) ||
      /no-store|private|no-cache|must-understand/i.test(cc) ||
      [
        'set-cookie',
        'www-authenticate',
        'cf-mitigated',
        'content-range',
        'cdn-cache-control',
        'cloudflare-cdn-cache-control',
        'pragma',
        'expires',
      ].some((k) => h.has(k)) ||
      (h.has('vary') && !/^accept-encoding$/i.test(h.get('vary').trim())) ||
      h.has('content-encoding')
    )
      return null;
    const max = Array.from(
      cc.matchAll(/(?:^|,)\s*(?:s-)?max-age\s*=\s*(\d+)\s*(?=,|$)/gi),
      (m) => +m[1],
    );
    if (!max.length || !/^\d+$/.test(h.get('age') || '0')) return null;
    const [limit, cap] = ttl[path],
      fresh = Math.min(...max, limit);
    const allow = Number(
      cc.match(/(?:^|,)\s*stale-if-error=(\d+)\s*(?=,|$)/i)?.[1] ?? 0,
    );
    const stale = /must-revalidate|proxy-revalidate|s-maxage/i.test(cc)
      ? fresh
      : Math.min(cap, Math.min(...max) + allow);
    const age = Number(h.get('age') || 0);
    if (!fresh || age >= fresh) return null;
    const mime = (h.get('content-type') || '')
      .split(';')[0]
      .trim()
      .toLowerCase();
    const body = res.clone().body;
    if (!body) return null;
    const chunks = [];
    let len = 0;
    for await (const part of body) {
      len += part.byteLength;
      if (len > 524288) return null;
      chunks.push(part);
    }
    const bytes = new Uint8Array(len);
    let i = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, i);
      i += chunk.length;
    }
    const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    if (
      /\uFFFD|<html|<script|\b(?:shpat_|cfut_|cfat_|ghp_)[a-z0-9_-]+|[\w.-]+@[\w.-]+\.[a-z]{2,}/i.test(
        text,
      )
    )
      return null;
    if (path === '/robots.txt') {
      if (
        mime !== 'text/plain' ||
        !/^user-agent:\s*\*/im.test(text) ||
        !/^disallow:/im.test(text)
      )
        return null;
    } else {
      if (mime !== 'application/json') return null;
      const u = JSON.parse(text).ucp;
      if (
        !u?.capabilities?.['dev.ucp.common.ask'] ||
        !u.services?.['dev.ucp.common']?.some(
          (x) =>
            x.transport === 'mcp' &&
            x.endpoint === 'https://7e7d24-a8.myshopify.com/api/ucp/mcp',
        )
      )
        return null;
    }
    const headers = new Headers();
    for (const k of [
      'Content-Type',
      'Cache-Control',
      'ETag',
      'Last-Modified',
      'Vary',
      'Content-Language',
      'X-Content-Type-Options',
      'Access-Control-Allow-Origin',
      'X-Robots-Tag',
      'Content-Security-Policy',
      'Link',
      'Strict-Transport-Security',
    ]) {
      if (h.has(k)) headers.set(k, h.get(k));
    }
    return { bytes, headers, fresh, stale, at: now() - age * 1000 };
  }
  return async function handle(req, env, ctx) {
    const u = new URL(req.url),
      path = u.pathname,
      h = req.headers;
    const forward = () => origin(req, env, ctx);
    if (
      u.protocol !== 'https:' ||
      !['www.contevanou.com', 'en.contevanou.com'].includes(u.host) ||
      u.search ||
      !Object.hasOwn(ttl, path) ||
      !['GET', 'HEAD'].includes(req.method) ||
      [
        'authorization',
        'cookie',
        'proxy-authorization',
        'cf-access-jwt-assertion',
        'x-api-key',
        'range',
        'if-range',
        'if-match',
        'if-modified-since',
        'if-unmodified-since',
        'cache-control',
        'pragma',
        'origin',
      ].some((k) => h.has(k))
    )
      return forward();
    const key = u.host + path;
    const previous = saved.get(key);
    const age = (x) => (now() - x.at) / 1000;
    if (previous && age(previous) < previous.fresh)
      return view(previous, req, age(previous));
    if (req.method === 'HEAD' || h.has('if-none-match')) return forward();
    if (pending.has(key)) {
      const x = await pending.get(key);
      return x ? view(x, req, age(x), age(x) >= x.fresh) : forward();
    }
    let finish;
    pending.set(
      key,
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    let result = null;
    try {
      let res;
      try {
        res = await forward();
      } catch (err) {
        if (previous && age(previous) < previous.stale) {
          result = previous;
          return view(previous, req, age(previous), true);
        }
        throw err;
      }
      if (
        [429, 500, 502, 503, 504].includes(res.status) &&
        previous &&
        age(previous) < previous.stale &&
        !res.headers.has('set-cookie') &&
        !res.headers.has('cf-mitigated')
      ) {
        result = previous;
        return view(previous, req, age(previous), true);
      }
      saved.delete(key);
      if (res.status === 200) {
        result = await decode(res, path).catch(() => null);
        if (result) saved.set(key, result);
      }
      return res;
    } finally {
      pending.delete(key);
      finish(result);
    }
  };
}
