import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  restore,
  checkObject,
  checkText,
  xmlLinks,
  config,
  validate,
} from '../scripts/lib/verified.mjs';
import { commitSnapshot } from '../scripts/lib/commit-snapshot.mjs';
import { needsWeekly, freshness, run } from '../scripts/backup.mjs';

function store() {
  const map = new Map();
  return {
    map,
    async get(k) {
      return map.get(k);
    },
    async putNew(k, b) {
      assert(!map.has(k));
      map.set(k, { body: Buffer.from(b) });
    },
    async putPointer(k, b, e) {
      assert.equal(map.get(k)?.etag, e);
      map.set(k, { body: Buffer.from(b), etag: 'first' });
    },
    async usage() {
      return 0;
    },
  };
}
const fake = (s = 'v1') =>
  ['ja', 'en'].map((locale) => ({
    key: locale + '/aeo/agents.md',
    locale,
    kind: 'aeo',
    buf: Buffer.from(s + locale),
  }));
test('read by generation with no latest, daily or weekly object', async () => {
  const s = store(),
    a = await commitSnapshot(s, fake(), { weekly: true });
  const id = a.latest.protected.split('/').at(-1);
  for (const k of s.map.keys())
    if (!k.startsWith('protected/')) s.map.delete(k);
  const input = await restore(s, id, (items) => items.length);
  assert.equal(input.release, 2);
  await assert.rejects(restore(s, id), /XML|sitemap/);
  await assert.rejects(restore(s, '../' + id), /invalid generation/);
  const k = a.latest.protected + '/ja/aeo/agents.md';
  s.map.get(k).body[0] ^= 1;
  await assert.rejects(restore(s, id), /damaged/);
  s.map.delete(k);
  await assert.rejects(restore(s, id), /damaged/);
});
test('a failed final generation guard cannot replace the previous pointer', async () => {
  const s = store();
  await commitSnapshot(s, fake());
  const previous = await s.get('restore/latest.json');
  await assert.rejects(
    commitSnapshot(s, fake('new'), {
      previous,
      beforeCommit: async () => {
        throw Error('superseded');
      },
    }),
    /superseded/,
  );
  assert.equal(await s.get('restore/latest.json'), previous);
});
test('rejects modified manifest before reading object keys', async () => {
  const s = store(),
    a = await commitSnapshot(s, fake());
  const key = a.latest.protected + '/manifest.json',
    id = a.latest.protected.split('/').at(-1);
  const m = JSON.parse(s.map.get(key).body);
  delete m.objects['ja/aeo/agents.md'];
  s.map.get(key).body = Buffer.from(JSON.stringify(m));
  await assert.rejects(restore(s, id), /generation mismatch/);
});
test('a missed weekly run is caught up and same week is not duplicated', () => {
  const week = { lastWeekly: 'weekly/2026-W51/x' };
  assert(needsWeekly(null, new Date('2026-12-20')));
  assert(!needsWeekly(week, new Date('2026-12-20')));
  assert(needsWeekly(week, new Date('2026-12-22')));
});
test('forbids customer data or credentials before any write', async () => {
  for (const v of [
    'person@example.invalid',
    '090-1111-2222',
    '09011112222',
    '03-3299-8008 user@example.invalid',
    'cfut_' + 'X'.repeat(36),
    'password: fake',
    '顧客名：例',
  ])
    assert.throws(() => checkText(Buffer.from(v)));
  checkText(Buffer.from('info@contevanou.com +81 3-3299-8008'));
  const rows = Array.from({ length: 600 }, () => ({
    title: 'Hello',
    answer: 'test',
  }));
  rows[72].answer = 'person@example.invalid';
  assert.throws(() =>
    checkObject({
      key: '_shared/public-faq.json',
      buf: Buffer.from(JSON.stringify(rows)),
    }),
  );
  const s = store();
  await assert.rejects(
    run(s, fake(), null, { hash: 'x' }, 'isolated', async () => {}),
  );
  assert.equal(s.map.size, 0);
});
test('XML loc accepts only public allowed hosts and encoded Shopify pagination', () => {
  const index = (loc) =>
    Buffer.from(
      '<sitemapindex><sitemap><loc>' + loc + '</loc></sitemap></sitemapindex>',
    );
  const url =
    'https://www.contevanou.com/sitemap_products_1.xml?from=1&amp;to=2';
  assert.deepEqual(xmlLinks(index(url), config.sitemapIndexes[0]), [
    url.replace('&amp;', '&'),
  ]);
  for (const u of [
    url.replace('www.', 'en.'),
    url.replace('www.', 'invalid.'),
    url + '&amp;token=1',
    url.replace('products', '../private'),
  ]) {
    assert.throws(() => xmlLinks(index(u), config.sitemapIndexes[0]));
  }
  assert.throws(() => xmlLinks(Buffer.from('<!DOCTYPE x><urlset/>')));
});
test('backup requires successful matching main run, SHA, attempt and receipt', async (t) => {
  const repo = 'decodage-tech/contevanou-seo-monitor',
    commit = '1'.repeat(40),
    hash = 'a'.repeat(64);
  const env = {
    GITHUB_EVENT_NAME: 'workflow_run',
    GITHUB_REPOSITORY: repo,
    GITHUB_REF: 'refs/heads/main',
    GITHUB_TOKEN: 'offline',
    GITHUB_SHA: commit,
    SYNC_RUN_ID: '121',
  };
  const prior = { ...process.env },
    old = global.fetch;
  t.after(() => {
    global.fetch = old;
    for (const k of Object.keys(env)) {
      if (k in prior) process.env[k] = prior[k];
      else delete process.env[k];
    }
  });
  Object.assign(process.env, env);
  const record = {
    id: 121,
    run_attempt: 1,
    event: 'schedule',
    name: 'CONTÉVANOU KB release',
    path: '.github/workflows/contevanou-ai-sync.yml',
    status: 'completed',
    conclusion: 'success',
    head_branch: 'main',
    head_sha: commit,
    head_repository: { full_name: repo },
    updated_at: new Date(Date.now() - 500).toISOString(),
  };
  const proof = {
    total_count: 1,
    artifacts: [
      {
        name: 'verified-1-' + hash,
        workflow_run: { head_sha: commit },
        expired: false,
      },
    ],
  };
  let row = record;
  global.fetch = async (url) =>
    Response.json(
      url.includes('/artifacts?') ? proof : { workflow_runs: [row] },
    );
  assert.equal((await freshness()).hash, hash);
  for (const change of [
    { id: 122 },
    { event: 'pull_request' },
    { conclusion: 'failure' },
    { head_branch: 'other' },
    { head_sha: 'x' },
    { head_repository: { full_name: 'fake' } },
    { updated_at: '2020-01-01' },
    { run_attempt: 2 },
  ]) {
    row = { ...record, ...change };
    await assert.rejects(freshness());
  }
  row = record;
  proof.artifacts = [];
  await assert.rejects(freshness());
});
test('no automatic backup, recovery or routine emergency writes on initial rollout', () => {
  const wf = readFileSync('.github/workflows/r2-backup.yml', 'utf8');
  assert.match(wf, /false && github.event_name == 'workflow_run'/);
  assert.match(wf, /BACKUP_ENABLED: 'false'/);
  assert.doesNotMatch(wf, /--publish|pull_request_target|schedule:/);
  const emergency = readFileSync(
    '.github/workflows/cloudflare-fallback.yml',
    'utf8',
  );
  assert.match(emergency, /secrets.CONTEVANOU_CF_FALLBACK_TOKEN/);
  assert.doesNotMatch(
    emergency,
    /secrets.CLOUDFLARE_API_TOKEN|secrets.CONTEVANOU_AI_CF_TOKEN/,
  );
  assert.match(emergency, /CONTEVANOU_CF_FALLBACK_WRITES == 'approved'/);
});
