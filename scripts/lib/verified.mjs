import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { XMLParser, XMLValidator } from 'fast-xml-parser';
import {
  keyFor,
  sha256,
  scanContent,
  sanityCheck,
  isAllowedSitemapChild,
} from './backup-core.mjs';
import { safeKey } from './commit-snapshot.mjs';

export const config = JSON.parse(
  readFileSync(new URL('../../config/backup-allowlist.json', import.meta.url)),
);
export const shared = [
  '_shared/public-faq.json',
  '_shared/ai-delivery.json',
  '_shared/discovery.json',
  '_shared/worker.mjs',
];
export const six = config.sources.map(keyFor);
export const digest = /^[a-f0-9]{64}$/;
export function ensure(ok, msg) {
  if (!ok) throw Error(msg);
}
export function bridge(mode, args = [], objects = []) {
  const data = Object.fromEntries(
    objects
      .filter((o) => [...six, ...shared].includes(o.key))
      .map((o) => [o.key, o.buf.toString('base64')]),
  );
  const permitted =
    mode === 'validate'
      ? []
      : [
          'CF_AI',
          ...(mode === 'collect'
            ? ['SHOP_ID', 'SHOP_SECRET', 'INPUT_KEY']
            : []),
          'GITHUB_EVENT_NAME',
          'GITHUB_REF',
          'RECOVERY_APPROVAL',
          'EXPECTED_CURRENT',
        ];
  const env = {
    PATH: process.env.PATH,
    PYTHONDONTWRITEBYTECODE: '1',
    BRIDGE_FD: '3',
  };
  for (const k of permitted) if (process.env[k]) env[k] = process.env[k];
  const proc = spawnSync(
    'python3',
    [
      fileURLToPath(new URL('../release-bridge.py', import.meta.url)),
      mode,
      ...args,
    ],
    {
      stdio: ['pipe', 'pipe', 'pipe', 'pipe'],
      env,
      input: JSON.stringify(data),
      timeout: 750000,
      maxBuffer: 12000000,
    },
  );
  ensure(proc.status === 0, 'release check failed at ' + mode);
  if (mode === 'collect')
    return Object.entries(JSON.parse(proc.output[3])).map(([key, b]) => ({
      key,
      buf: Buffer.from(b, 'base64'),
      kind: 'public',
      locale: '_shared',
      source: 'verified release',
      contentType: key.endsWith('.json')
        ? 'application/json'
        : 'text/javascript',
    }));
}

export function checkText(buf) {
  let text = new TextDecoder('utf-8', { fatal: true })
    .decode(buf)
    .normalize('NFKC');
  for (const phone of config.piiAllowPhones) text = text.replaceAll(phone, '');
  // In image loc elements only, a CDN asset UUID may contain three all-digit groups.
  text = text.replace(
    /(<image:loc>https:\/\/cdn\.shopify\.com\/s\/files\/[\w/.-]+_)[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}(?=\.(?:jpg|png|avif|webp)\?v=\d+<\/image:loc>)/gi,
    '$1uuid',
  );
  const report = scanContent(text, { allowEmails: config.piiAllowEmails });
  ensure(
    !report.blocking.length &&
      !report.warnings.length &&
      !/(?:cfut_|cfat_|art_v2_|shp(?:at|ss|ca|ua)_|github_pat_)[a-z0-9_-]+|(?:cookie|password|secret_key|access_token|api_key|customer_name|card_number|注文番号|顧客名|予約者|住所氏名|お客様氏名)\s*["']?\s*[:=]\s*["']?[^\s"']+|(?:^|[^0-9])0[789]0[ -]?\d{4}[ -]?\d{4}(?!\d)/i.test(
        text,
      ),
    'sensitive data detected',
  );
}
export function checkObject(o) {
  if (o.key !== '_shared/public-faq.json') return checkText(o.buf);
  // Bound contextual checks to a single FAQ, including its references.
  const rows = JSON.parse(
    new TextDecoder('utf-8', { fatal: true }).decode(o.buf),
  );
  ensure(Array.isArray(rows) && rows.length >= 600, 'incomplete FAQ');
  for (const row of rows) checkText(Buffer.from(JSON.stringify(row)));
}
export function xmlLinks(buf, index) {
  const text = new TextDecoder('utf-8', { fatal: true }).decode(buf);
  ensure(
    !/<!DOCTYPE|<!ENTITY/i.test(text) && XMLValidator.validate(text) === true,
    'unsafe XML',
  );
  const root = new XMLParser({
    ignoreAttributes: true,
    processEntities: false,
    parseTagValue: false,
  }).parse(text);
  const kids = index ? root.sitemapindex?.sitemap : root.urlset?.url;
  const entries = [kids].flat();
  ensure(
    entries.length > 0 &&
      entries.length <= (index ? 50 : 50000) &&
      entries.every((x) => typeof x?.loc === 'string'),
    'bad sitemap',
  );
  const urls = entries.map((x) => x.loc.replaceAll('&amp;', '&'));
  for (const loc of urls) {
    const u = new URL(loc);
    ensure(
      ['www.contevanou.com', 'en.contevanou.com'].includes(u.host) &&
        u.protocol === 'https:' &&
        !u.username &&
        !u.password &&
        !u.hash,
      'non-public URL',
    );
    if (index)
      ensure(
        isAllowedSitemapChild(loc, { sitemapIndex: index }) &&
          /^\/sitemap_[a-z_0-9]+\.xml$/.test(u.pathname) &&
          (!u.search || /^\?from=\d+&to=\d+$/.test(u.search)),
        'wrong child',
      );
    else
      ensure(
        !/^\/(account|checkout|cart|admin)(\/|$)/i.test(u.pathname),
        'non-public sitemap entry',
      );
  }
  ensure(new Set(urls).size === urls.length, 'duplicate XML entry');
  return urls;
}
export function validate(objects, previous = null) {
  const parts = new Map(objects.map((o) => [o.key, o.buf]));
  const expected = [...six, ...shared, '_shared/sitemap-supplement.xml'];
  ensure(
    parts.size === objects.length &&
      objects.every(
        (o) => safeKey(o.key) && o.buf?.length && o.buf.length <= 20971520,
      ),
    'invalid object',
  );
  for (const o of objects) checkObject(o);
  for (const idx of config.sitemapIndexes) {
    const key = keyFor({ ...idx, kind: 'sitemap' });
    expected.push(key);
    for (const loc of xmlLinks(parts.get(key), idx)) {
      const child = idx.locale + '/sitemap/child-' + sha256(loc) + '.xml';
      expected.push(child);
      xmlLinks(parts.get(child));
    }
  }
  xmlLinks(parts.get('_shared/sitemap-supplement.xml'));
  ensure(
    expected.length === parts.size && expected.every((k) => parts.has(k)),
    'incomplete or unexpected snapshot',
  );
  ensure(!sanityCheck(objects, previous).length, 'sanity check failed');
  bridge('validate', [], objects);
  return sha256(parts.get('_shared/ai-delivery.json'));
}
export function identity(rows) {
  return sha256(
    Buffer.from(
      JSON.stringify(
        rows.sort((a, b) => a[0].localeCompare(b[0])),
        null,
        2,
      ),
    ),
  );
}
export async function restore(store, id, validateSource = validate) {
  ensure(digest.test(id), 'invalid generation');
  const root = 'protected/generations/' + id + '/';
  const manifest = await store.get(root + 'manifest.json');
  ensure(
    manifest?.body?.length > 0 && manifest.body.length < 200000,
    'manifest missing',
  );
  const m = JSON.parse(manifest.body);
  const entries = Object.entries(m.objects || {});
  ensure(
    m.schema === 3 && entries.length > 0 && entries.length <= 120,
    'invalid manifest',
  );
  let total = 0;
  const rows = entries.map(([k, v]) => {
    ensure(
      safeKey(k) &&
        digest.test(v.sha256) &&
        Number.isSafeInteger(v.bytes) &&
        v.bytes > 0 &&
        v.bytes <= 20971520,
      'bad object',
    );
    total += v.bytes;
    return [k, v.sha256, v.bytes];
  });
  ensure(total < 150e6 && identity(rows) === id, 'generation mismatch');
  const objects = [];
  for (const [key, v] of entries) {
    const obj = await store.get(root + key);
    ensure(
      obj?.body?.length === v.bytes && sha256(obj.body) === v.sha256,
      'damaged generation',
    );
    objects.push({ key, buf: obj.body, kind: v.kind, locale: v.locale });
  }
  const release = validateSource(objects);
  return { objects, release };
}
