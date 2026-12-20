import { restore, bridge, ensure, digest } from './lib/verified.mjs';
import { makeStore, checkExpiry } from './lib/r2.mjs';

// The default mode only validates immutable input. No production dispatch in this revision.
async function main() {
  const id = process.env.GENERATION;
  ensure(digest.test(id), 'specify a generation digest');
  checkExpiry();
  const { objects, release } = await restore(makeStore(), id);
  console.log(
    'DRY RUN verified',
    id,
    'release',
    release,
    'objects',
    objects.length,
  );
  if (process.argv.includes('--publish')) {
    const current = process.env.EXPECTED_CURRENT;
    ensure(
      process.env.GITHUB_EVENT_NAME === 'workflow_dispatch' &&
        process.env.GITHUB_REF === 'refs/heads/main' &&
        process.env.RECOVERY_APPROVAL === id &&
        digest.test(current) &&
        process.env.REVIEWED_RELEASE === release,
      'protected approval and dry-run digests required',
    );
    bridge('publish', [id, current], objects);
    console.log('Restored via existing release pipeline');
  }
}
main().catch(() => {
  console.error(
    '::error::Recovery stopped. Check approved digests and publication status.',
  );
  process.exitCode = 1;
});
