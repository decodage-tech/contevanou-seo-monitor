#!/usr/bin/env node
import { pathToFileURL } from 'node:url';
import { sha256, keyFor, isoWeekPrefix } from './lib/backup-core.mjs';
import { commitSnapshot } from './lib/commit-snapshot.mjs';
import { makeStore, checkExpiry } from './lib/r2.mjs';
import {
  config as cfg,
  ensure,
  validate,
  restore,
  digest,
  bridge,
  xmlLinks,
} from './lib/verified.mjs';
const req = (n) => {
  if (!process.env[n]) throw Error(`missing env: ${n}`);
  return process.env[n];
};
export async function freshness() {
  const repo = req('GITHUB_REPOSITORY');
  if (repo !== 'decodage-tech/contevanou-seo-monitor')
    throw Error('unexpected repository');
  const commit = req('GITHUB_SHA');
  ensure(
    process.env.GITHUB_REF === 'refs/heads/main' &&
      /^[a-f0-9]{40}$/.test(commit),
    'unexpected ref',
  );
  const event = process.env.GITHUB_EVENT_NAME;
  const file = 'contevanou-ai-sync.yml';
  const r = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/${file}/runs?branch=main&per_page=1`,
    {
      redirect: 'error',
      signal: AbortSignal.timeout(20000),
      headers: {
        authorization: `Bearer ${req('GITHUB_TOKEN')}`,
        accept: 'application/vnd.github+json',
      },
    },
  );
  if (!r.ok) throw Error('sync status unavailable');
  const run = (await r.json()).workflow_runs?.[0];
  const age = (Date.now() - Date.parse(run?.updated_at)) / 60000;
  if (
    !run ||
    run.conclusion !== 'success' ||
    run.head_branch !== 'main' ||
    run.status !== 'completed' ||
    !Number.isFinite(age) ||
    age < 0 ||
    age > 180
  )
    throw Error('latest main sync is not a fresh success');
  ensure(
    run.head_sha === commit &&
      run.path === '.github/workflows/' + file &&
      run.head_repository?.full_name === repo &&
      run.name === 'CONTÉVANOU KB release' &&
      ['schedule', 'push', 'workflow_dispatch'].includes(run.event),
    'unexpected source',
  );
  ensure(
    ['workflow_run', 'workflow_dispatch'].includes(event),
    'unexpected event',
  );
  if (event === 'workflow_run')
    ensure(String(run.id) === req('SYNC_RUN_ID'), 'run changed');
  const ar = await fetch(
    'https://api.github.com/repos/' +
      repo +
      '/actions/runs/' +
      run.id +
      '/artifacts?per_page=100',
    {
      redirect: 'error',
      signal: AbortSignal.timeout(20000),
      headers: { authorization: 'Bearer ' + req('GITHUB_TOKEN') },
    },
  );
  ensure(ar.ok, 'proof unavailable');
  const evidence = await ar.json();
  const proof = evidence.artifacts.filter(
    (a) => !a.expired && a.name.startsWith('verified-' + run.run_attempt + '-'),
  );
  ensure(
    evidence.total_count <= 100 &&
      proof.length === 1 &&
      proof[0].workflow_run?.head_sha === commit,
    'missing release evidence',
  );
  const hash = proof[0].name.split('-').at(-1);
  ensure(
    digest.test(hash) &&
      proof[0].name === 'verified-' + run.run_attempt + '-' + hash,
    'invalid proof',
  );
  console.log('Verified main sync', run.id, hash);
  return { id: run.id, hash };
}
async function readPublic(url, kind) {
  const u = new URL(url);
  if (
    u.protocol !== 'https:' ||
    u.username ||
    u.password ||
    u.hash ||
    ![
      'www.contevanou.com',
      'en.contevanou.com',
      'sitemaps.contevanou.com',
    ].includes(u.hostname) ||
    u.port
  )
    throw Error('unapproved public URL');
  const r = await fetch(url, {
    redirect: 'error',
    signal: AbortSignal.timeout(25000),
    headers: { 'user-agent': 'contevanou-backup/3.0' },
  });
  const ct = r.headers.get('content-type') || '';
  // Shopify sets session headers on public XML. Never persist headers or replay cookies.
  if (
    kind === 'sitemap' &&
    /private|no-store/i.test(r.headers.get('cache-control') || '')
  )
    throw Error('restricted XML');
  if (
    r.status !== 200 ||
    (kind !== 'sitemap' && r.headers.has('set-cookie')) ||
    /text\/html/i.test(ct) ||
    r.headers.get('cf-mitigated') === 'challenge'
  )
    throw Error(`invalid public response: ${u.hostname}${u.pathname}`);
  if (
    kind === 'sitemap' ? !/xml/i.test(ct) : !/text\/(plain|markdown)/i.test(ct)
  )
    throw Error('unexpected content type');
  const chunks = [];
  let size = 0;
  for await (const chunk of r.body) {
    size += chunk.length;
    if (size > 20 * 1024 * 1024) throw Error('public response too large');
    chunks.push(chunk);
  }
  const buf = Buffer.concat(chunks);
  if (!buf.length) throw Error('empty body');
  new TextDecoder('utf-8', { fatal: true }).decode(buf);
  return { buf, contentType: ct };
}
export async function collect(supply = readPublic) {
  const objects = [];
  const files = {};
  for (const s of cfg.sources) {
    const data = await supply(s.url, s.kind);
    const text = data.buf.toString('utf8');
    if (
      !/CONTÉVANOU|コントワーヌ/i.test(text) ||
      /^\s*<(?:!doctype|html)/i.test(text) ||
      /\{\{\s*agents\./.test(text)
    )
      throw Error('invalid AI content');
    objects.push({
      ...data,
      key: keyFor(s),
      kind: s.kind,
      locale: s.locale,
      source: s.url,
    });
    files[new URL(s.url).host + new URL(s.url).pathname] = sha256(data.buf);
  }
  if (Object.keys(files).length !== 6)
    throw Error('expected six distinct AI documents');
  for (const idx of cfg.sitemapIndexes) {
    const root = await supply(idx.url, 'sitemap');
    const add = (data, url, name) =>
      objects.push({
        ...data,
        key: keyFor({ locale: idx.locale, kind: 'sitemap', name }),
        kind: 'sitemap',
        locale: idx.locale,
        source: url,
      });
    add(root, idx.url, idx.name);
    for (const loc of xmlLinks(root.buf, idx)) {
      const data = await supply(loc, 'sitemap');
      xmlLinks(data.buf);
      add(data, loc, 'child-' + sha256(loc) + '.xml');
    }
  }
  const extra = await supply(cfg.supplement, 'sitemap');
  xmlLinks(extra.buf);
  objects.push({
    ...extra,
    key: '_shared/sitemap-supplement.xml',
    kind: 'sitemap',
    locale: '_shared',
    source: cfg.supplement,
  });
  return objects;
}
export function needsWeekly(prev, date) {
  return !(prev?.lastWeekly || prev?.weekly || '').startsWith(
    isoWeekPrefix(date) + '/',
  );
}
export async function run(store, objects, previous, proof, mode, guard) {
  const prev = previous ? JSON.parse(previous.body.toString()) : null;
  const release = validate(objects, prev);
  ensure(release === proof.hash, 'mixed release');
  const date = new Date(Date.now() + 9 * 3600 * 1000);
  const result = await commitSnapshot(store, objects, {
    previous,
    date,
    weekly: needsWeekly(prev, date) || mode === 'isolated',
    dryRun: mode === 'dry',
    beforeCommit: async (id) => {
      ensure(
        (await restore(store, id)).release === release,
        'cannot recover uploaded generation',
      );
      await guard();
    },
  });
  const { a, b } = store.calls;
  console.log(
    'Mode',
    mode,
    'generation',
    result.latest.protected,
    'objects',
    objects.length,
    'projectedBytes',
    result.projected,
  );
  console.log(
    'This run only, estimated logical class A/B calls through readback',
    a,
    b,
    'projected monthly GB at constant size',
    result.projected / 1e9,
    'gross marginal USD before free allowances and rounding',
    (
      (a * 4.5) / 1e6 +
      (b * 0.36) / 1e6 +
      (result.projected * 0.015) / 1e9
    ).toFixed(6),
  );
  return result;
}
async function main() {
  const mode = process.argv.includes('--dry-run') ? 'dry' : req('MODE');
  ensure(['dry', 'isolated', 'auto'].includes(mode), 'unexpected mode');
  ensure(
    mode !== 'auto' ||
      (process.env.GITHUB_EVENT_NAME === 'workflow_run' &&
        process.env.BACKUP_ENABLED === 'true'),
    'automatic backup disabled',
  );
  checkExpiry();
  const proof = await freshness();
  const prefix =
    mode === 'isolated'
      ? 'isolated/' +
        req('GITHUB_RUN_ID') +
        '-' +
        req('GITHUB_RUN_ATTEMPT') +
        '/'
      : '';
  const store = makeStore(prefix);
  const last = await store.get('restore/latest.json');
  const verified = bridge('collect', [proof.hash]);
  const first = await collect(),
    second = await collect();
  const summary = (objs) =>
    JSON.stringify(objs.map((o) => [o.key, sha256(o.buf)]));
  ensure(summary(first) === summary(second), 'unstable public bytes');
  const result = await run(
    store,
    [...first, ...verified],
    last,
    proof,
    mode,
    async () => {
      const latest = await freshness();
      ensure(
        proof.id === latest.id && proof.hash === latest.hash,
        'release superseded',
      );
      bridge('guard', [proof.hash]);
    },
  );
  if (mode === 'isolated') {
    const pointer = await store.get('restore/latest.json');
    let conflict = false;
    try {
      await store.putPointer('restore/latest.json', pointer.body, undefined);
    } catch (e) {
      conflict = e.$metadata?.httpStatusCode === 412;
    }
    ensure(conflict, 'conditional write not enforced');
    const id = result.latest.protected.split('/').at(-1);
    const recovered = await restore(store, id);
    ensure(
      recovered.release === proof.hash &&
        sha256((await store.get('restore/latest.json')).body) ===
          sha256(pointer.body),
      'isolated restore failed',
    );
    console.log('Isolated readback and conditional conflict verified');
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  main().catch(() => {
    console.error(
      '::error::Backup blocked. Inspect permissions, public checks and generation status.',
    );
    process.exitCode = 1;
  });
