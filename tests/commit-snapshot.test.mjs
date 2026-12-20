import test from 'node:test';
import assert from 'node:assert/strict';
import { commitSnapshot } from '../scripts/lib/commit-snapshot.mjs';
import { sha256 } from '../scripts/lib/backup-core.mjs';
function memory() {
  const map = new Map();
  let failAt = null;
  return {
    map,
    failAt: (k) => (failAt = k),
    async get(k) {
      return map.get(k) || null;
    },
    async usage() {
      return [...map.values()].reduce((n, x) => n + x.body.length, 0);
    },
    async putNew(k, b) {
      if (failAt && k.includes(failAt)) throw Error('injected write failure');
      if (map.has(k)) throw Error('exists');
      map.set(k, { body: Buffer.from(b), etag: sha256(b) });
    },
    async putPointer(k, b, etag) {
      if (map.get(k)?.etag !== etag) throw Error('412');
      map.set(k, { body: Buffer.from(b), etag: sha256(b) });
    },
  };
}
const objects = (v = 'a') =>
  ['ja', 'en'].map((locale) => ({
    key: `${locale}/kb/llms-full.txt`,
    buf: Buffer.from(v + locale),
    kind: 'kb',
    locale,
    source: 'fixture',
  }));
const date = new Date('2026-12-20T00:00:00Z');
const run = (s, o = {}) => commitSnapshot(s, objects(o.value), { date, ...o });
test('unchanged snapshot is complete every day and week, protected keys are immutable', async () => {
  const s = memory();
  const a = await run(s, { weekly: true });
  const b = await run(s, {
    previous: await s.get('restore/latest.json'),
    date: new Date('2026-12-27'),
    weekly: true,
  });
  assert.equal(a.latest.protected, b.latest.protected);
  assert.notEqual(a.latest.weekly, b.latest.weekly);
  for (const x of [a, b])
    for (const [k, v] of Object.entries(x.latest.objects)) {
      assert.equal(
        sha256((await s.get(`${x.latest.generation}/${k}`)).body),
        v.sha256,
      );
      assert.equal(
        sha256((await s.get(`${x.latest.weekly}/${k}`)).body),
        v.sha256,
      );
    }
});
test('same-day retry reuses complete immutable snapshot', async () => {
  const s = memory();
  await run(s, { weekly: true });
  const r = await run(s, {
    weekly: true,
    previous: await s.get('restore/latest.json'),
  });
  assert.equal(r.missing, 0);
});
test('interrupted upload leaves pointer and previous complete objects untouched', async () => {
  const s = memory();
  const a = await run(s);
  const prev = await s.get('restore/latest.json');
  s.failAt('en/kb');
  await assert.rejects(run(s, { previous: prev, value: 'b' }));
  assert.equal((await s.get('restore/latest.json')).etag, prev.etag);
  for (const v of Object.values(a.latest.objects))
    assert.equal(sha256((await s.get(v.key)).body), v.sha256);
});
test('competing writer cannot overwrite winner with stale pointer ETag', async () => {
  const s = memory();
  await run(s);
  const p = await s.get('restore/latest.json');
  await run(s, { previous: p, value: 'b' });
  const winner = await s.get('restore/latest.json');
  await assert.rejects(run(s, { previous: p, value: 'c' }), /412/);
  assert.equal((await s.get('restore/latest.json')).etag, winner.etag);
});
test('dry run and capacity gate perform zero writes', async () => {
  const s = memory();
  await run(s, { dryRun: true });
  assert.equal(s.map.size, 0);
  await assert.rejects(run(s, { maxBytes: 1 }), /storage/);
  assert.equal(s.map.size, 0);
});
test('existing damaged object fails closed', async () => {
  const s = memory();
  const a = await run(s);
  const p = await s.get('restore/latest.json');
  const k = Object.values(a.latest.objects)[0].key;
  s.map.set(k, { body: Buffer.from('corrupt'), etag: 'bad' });
  await assert.rejects(run(s, { previous: p }), /immutable/);
  assert.equal((await s.get('restore/latest.json')).etag, p.etag);
});
test('unsafe keys and duplicate keys fail before writes', async () => {
  const s = memory();
  await assert.rejects(
    commitSnapshot(s, [{ ...objects()[0], key: '../secret' }]),
  );
  await assert.rejects(commitSnapshot(s, [objects()[0], objects()[0]]));
  assert.equal(s.map.size, 0);
});
test('history expiry does not invalidate protected generation', async () => {
  const s = memory();
  const a = await run(s, { weekly: true });
  for (const k of s.map.keys())
    if (k.startsWith('daily/') || k.startsWith('weekly/')) s.map.delete(k);
  for (const v of Object.values(a.latest.objects))
    assert.equal(sha256((await s.get(v.key)).body), v.sha256);
});
test('read-back corruption after writes prevents pointer promotion', async () => {
  const s = memory();
  const original = s.putNew.bind(s);
  s.putNew = async (k, b, t) => {
    await original(k, b, t);
    if (k.includes('protected/') && k.endsWith('manifest.json'))
      s.map.set(k, { body: Buffer.from('bad'), etag: 'bad' });
  };
  await assert.rejects(run(s), /verification failed/);
  assert.equal(await s.get('restore/latest.json'), null);
});
