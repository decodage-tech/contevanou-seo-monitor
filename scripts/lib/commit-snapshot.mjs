import {
  sha256,
  datePrefix,
  isoWeekPrefix,
  diffObjects,
  buildLatest,
  validateLatestShape,
} from './backup-core.mjs';
export function safeKey(key) {
  return (
    typeof key === 'string' &&
    /^[A-Za-z0-9_][A-Za-z0-9_./-]*$/.test(key) &&
    key.split('/').every((p) => p && p !== '.' && p !== '..')
  );
}
const json = (o) => Buffer.from(JSON.stringify(o, null, 2));
export async function commitSnapshot(
  store,
  objects,
  {
    previous,
    date = new Date(),
    weekly = false,
    dryRun = false,
    maxBytes = 9e9,
    beforeCommit = null,
  } = {},
) {
  if (
    !objects.length ||
    new Set(objects.map((o) => o.key)).size !== objects.length ||
    objects.some((o) => !safeKey(o.key) || !o.buf?.length)
  )
    throw Error('invalid snapshot keys or bodies');
  const prev = previous ? JSON.parse(previous.body.toString('utf8')) : null;
  if (prev && validateLatestShape(prev).length)
    throw Error('existing latest invalid; manual recovery required');
  if (previous && !previous.etag) throw Error('missing pointer ETag');
  objects = [...objects].sort((a, b) => a.key.localeCompare(b.key));
  diffObjects(objects, prev);
  const id = sha256(
    json(
      objects
        .map((o) => [o.key, o.sha256, o.bytes])
        .sort((a, b) => a[0].localeCompare(b[0])),
    ),
  );
  const day = `${datePrefix(date)}/${id}`,
    week = `${isoWeekPrefix(date)}/${id}`,
    protectedPrefix = `protected/generations/${id}`;
  const latest = buildLatest({
    generation: day,
    weekly: weekly ? week : null,
    objects,
    verifiedAt: new Date().toISOString(),
    protectedPrefix,
    previous: prev,
  });
  if (validateLatestShape(latest).length)
    throw Error('invalid candidate manifest');
  const manifest = json({
    schema: 3,
    objects: Object.fromEntries(
      objects.map((o) => [
        o.key,
        {
          sha256: o.sha256,
          bytes: o.bytes,
          kind: o.kind,
          locale: o.locale,
          source: o.source,
        },
      ]),
    ),
  });
  const prefixes = [day, ...(weekly ? [week] : []), protectedPrefix];
  const plan = prefixes.flatMap((p) => [
    ...objects.map((o) => ({
      key: `${p}/${o.key}`,
      body: o.buf,
      type: o.contentType,
    })),
    { key: `${p}/manifest.json`, body: manifest, type: 'application/json' },
  ]);
  const missing = [];
  for (const item of plan) {
    const existing = await store.get(item.key);
    if (!existing) missing.push(item);
    else if (sha256(existing.body) !== sha256(item.body))
      throw Error(`immutable object differs: ${item.key}`);
  }
  latest.lastWeekly = weekly ? week : prev?.lastWeekly || prev?.weekly || null;
  const pointer = json(latest);
  const projected =
    (await store.usage()) +
    missing.reduce((n, o) => n + o.body.length, 0) +
    pointer.length;
  if (projected >= maxBytes)
    throw Error('projected storage exceeds configured limit');
  if (projected >= 7e9)
    console.warn('::warning::Projected R2 usage at least 7 GB');
  if (dryRun)
    return { latest, missing: missing.length, projected, dryRun: true };
  for (const item of missing) {
    await store.putNew(item.key, item.body, item.type);
  }
  for (const item of plan) {
    const actual = await store.get(item.key);
    if (
      !actual ||
      actual.body.length !== item.body.length ||
      sha256(actual.body) !== sha256(item.body)
    )
      throw Error(`verification failed: ${item.key}`);
  }
  if (beforeCommit) await beforeCommit(id);
  // Atomic conditional pointer update. No mutable protected objects, no expiring locks.
  // A competing writer cannot replace a newer pointer read after this run started.
  await store.putPointer('restore/latest.json', pointer, previous?.etag);
  const saved = await store.get('restore/latest.json');
  if (!saved || sha256(saved.body) !== sha256(pointer))
    throw Error('pointer verification failed or concurrent commit');
  return { latest, missing: missing.length, projected, dryRun: false };
}
