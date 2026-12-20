import test from 'node:test';
import assert from 'node:assert/strict';
import { discoveryCache } from '../scripts/lib/discovery-cache.mjs';
const robots =
  'User-agent: *\nDisallow: /private\nUser-agent: GPTBot\nDisallow: /\n';
const ucp = JSON.stringify({
  ucp: {
    capabilities: { 'dev.ucp.common.ask': [{}] },
    services: {
      'dev.ucp.common': [
        {
          transport: 'mcp',
          endpoint: 'https://7e7d24-a8.myshopify.com/api/ucp/mcp',
        },
      ],
    },
  },
});
const request = (opt = {}, p = '/robots.txt', lang = 'www') =>
  new Request('https://' + lang + '.contevanou.com' + p, opt);
const response = (b = robots, status = 200, headers = {}) =>
  new Response(b, {
    status,
    headers: {
      'Content-Type': b === robots ? 'text/plain' : 'application/json',
      'Cache-Control': 'public,max-age=6000,stale-if-error=90000',
      ETag: '"tag"',
      ...headers,
    },
  });
test('separate domains, coalesced requests, HEAD and 304, policies survive', async () => {
  let hits = 0;
  const fn = discoveryCache(async () => {
    hits++;
    return response();
  });
  const out = await Promise.all(Array.from({ length: 8 }, () => fn(request())));
  for (const x of out) assert.equal(await x.text(), robots);
  assert.equal(hits, 1);
  assert.equal(await (await fn(request({ method: 'HEAD' }))).text(), '');
  assert.equal(
    (await fn(request({ headers: { 'If-None-Match': 'W/"tag"' } }))).status,
    304,
  );
  assert.equal(hits, 1);
  await fn(request({}, '/robots.txt', 'en'));
  assert.equal(hits, 2);
  for (const k of [
    'Authorization',
    'Cookie',
    'Range',
    'CF-Access-Jwt-Assertion',
    'Cache-Control',
  ])
    await fn(request({ headers: { [k]: 'x' } }));
  for (const path of ['/llms.txt', '/robots.txt?preview=1', '/checkout'])
    await fn(request({}, path));
  assert.equal(hits, 10);
});
test('never share restricted, invalid, cookie-bearing or nonpublic data', async () => {
  for (const headers of [
    { 'Set-Cookie': 'mock=1' },
    { 'Cache-Control': 'private' },
    { 'Cache-Control': 'public,no-store' },
    { Vary: 'Cookie' },
    { 'Content-Type': 'text/html' },
  ]) {
    let calls = 0;
    const fn = discoveryCache(() => {
      calls++;
      return response(robots, 200, headers);
    });
    await fn(request());
    await fn(request());
    assert.equal(calls, 2);
  }
  for (const value of ['{', '{}', ucp.replace('7e7d24-a8', 'invalid')]) {
    let calls = 0;
    const fn = discoveryCache(() => {
      calls++;
      return response(value);
    });
    for (let i = 0; i < 2; i++) await fn(request({}, '/.well-known/ucp'));
    assert.equal(calls, 2);
  }
});
test('error allowlist and absolute stale caps', async () => {
  for (const status of [401, 403, 404, 429, 500, 502, 503, 504, 501]) {
    for (const [p, b, ttl, cap] of [
      ['/robots.txt', robots, 3600, 86400],
      ['/.well-known/ucp', ucp, 300, 3600],
    ]) {
      let t = 0;
      const fn = discoveryCache(
        () => (t ? response('fail', status) : response(b)),
        () => t * 1000,
      );
      await fn(request({}, p));
      t = ttl - 1;
      assert.equal((await fn(request({}, p))).status, 200);
      t = ttl;
      assert.equal(
        (await fn(request({}, p))).status,
        [429, 500, 502, 503, 504].includes(status) ? 200 : status,
      );
      t = cap;
      assert.equal((await fn(request({}, p))).status, status);
    }
  }
});
test('origin can limit TTL and prohibit stale responses on network failure', async () => {
  for (const cc of [
    'public, max-age=60',
    'public, max-age=60, must-revalidate',
    'public, max-age=60, stale-if-error=20',
  ]) {
    let t = 0;
    const fn = discoveryCache(
      () => {
        if (t) throw Error('offline');
        return response(ucp, 200, { 'Cache-Control': cc });
      },
      () => t * 1000,
    );
    const req = request({}, '/.well-known/ucp');
    await fn(req);
    t = 61;
    if (cc.includes('stale-if-error'))
      assert.equal(await (await fn(req)).text(), ucp);
    else await assert.rejects(fn(req));
    t = 81;
    await assert.rejects(fn(req));
  }
});
