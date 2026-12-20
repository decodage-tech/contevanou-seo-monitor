import {
  S3Client,
  PutObjectCommand,
  GetObjectCommand,
  ListObjectsV2Command,
} from '@aws-sdk/client-s3';
import { sha256, tokenExpiryStatus } from './backup-core.mjs';
import { ensure } from './verified.mjs';
const req = (n) => {
  if (!process.env[n]) throw Error(`missing env: ${n}`);
  return process.env[n];
};
const BUCKET = process.env.R2_BUCKET || 'contevanou-backup';
if (BUCKET !== 'contevanou-backup') throw Error('unexpected bucket');
export function makeStore(prefix = '') {
  ensure(
    !prefix || /^isolated\/[0-9]+-[0-9]+\/$/.test(prefix),
    'invalid test prefix',
  );
  ensure(/^[0-9a-f]{32}$/.test(req('R2_ACCOUNT_ID')), 'unexpected account');
  const calls = { a: 0, b: 0 };
  const client = new S3Client({
    region: 'auto',
    endpoint: `https://${req('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com`,
    credentials: {
      accessKeyId: req('R2_ACCESS_KEY_ID'),
      secretAccessKey: req('R2_SECRET_ACCESS_KEY'),
    },
    maxAttempts: 2,
    requestChecksumCalculation: 'WHEN_REQUIRED',
  });
  const missing = (e) =>
    e?.$metadata?.httpStatusCode === 404 || e?.name === 'NoSuchKey';
  const conflict = (e) =>
    e?.$metadata?.httpStatusCode === 412 || e?.name === 'PreconditionFailed';
  const store = {
    async get(key) {
      calls.b++;
      try {
        const r = await client.send(
          new GetObjectCommand({ Bucket: BUCKET, Key: prefix + key }),
        );
        ensure(
          r.ContentLength > 0 && r.ContentLength <= 20971520,
          'unexpected object size',
        );
        return {
          body: Buffer.from(await r.Body.transformToByteArray()),
          etag: r.ETag,
        };
      } catch (e) {
        if (missing(e)) return null;
        throw e;
      }
    },
    async putNew(key, body, type) {
      calls.a++;
      try {
        await client.send(
          new PutObjectCommand({
            Bucket: BUCKET,
            Key: prefix + key,
            Body: body,
            ContentType: type || 'application/octet-stream',
            IfNoneMatch: '*',
          }),
        );
      } catch (e) {
        if (!conflict(e)) throw e;
        const old = await this.get(key);
        if (!old || sha256(old.body) !== sha256(body))
          throw Error('immutable write conflict');
      }
    },
    async putPointer(key, body, etag) {
      calls.a++;
      await client.send(
        new PutObjectCommand({
          Bucket: BUCKET,
          Key: prefix + key,
          Body: body,
          ContentType: 'application/json',
          ...(etag ? { IfMatch: etag } : { IfNoneMatch: '*' }),
        }),
      );
    },
    async usage() {
      let total = 0,
        token;
      do {
        calls.a++;
        const r = await client.send(
          new ListObjectsV2Command({
            Bucket: BUCKET,
            ContinuationToken: token,
          }),
        );
        if (r.IsTruncated && !r.NextContinuationToken)
          throw Error('bad pagination');
        for (const o of r.Contents || []) {
          ensure(Number.isSafeInteger(o.Size), 'unknown size');
          total += o.Size;
        }
        token = r.IsTruncated ? r.NextContinuationToken : undefined;
      } while (token);
      return total;
    },
  };

  return { ...store, calls };
}

export function checkExpiry() {
  const e = tokenExpiryStatus(req('R2_TOKEN_EXPIRES_AT'));
  ensure(
    !['invalid', 'expired'].includes(e.status),
    'invalid or expired token',
  );
  if (e.daysLeft <= 30)
    console.warn('::warning::Backup token expires in ' + e.daysLeft + ' days');
  ensure(e.status !== 'fail', 'rotate backup token');
}
