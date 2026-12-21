import './_sandbox.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const desktop = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../desktop');
const lock = JSON.parse(readFileSync(path.join(desktop, 'package-lock.json'), 'utf8'));
const parts = v => v.split('-')[0].split('.').map(Number);
const below = (v, floor) => {
  const a = parts(v), b = parts(floor);
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] < b[i];
  return false;
};
const resolved = name => Object.entries(lock.packages)
  .filter(([key]) => key === `node_modules/${name}` || key.endsWith(`/node_modules/${name}`))
  .map(([key, value]) => [key, value.version]);

// Floors are the first patched versions of the advisories these packages had (GitHub Dependabot):
// Electron 45.8.2 is the 45.x patch line with the Chromium fixes, semver GHSA-rfgr-cjwv-66j6,
// minimatch GHSA-cf2h-pxjq-68xw and GHSA-c859-jr93-m5j4, tar GHSA-7c32-79xj-j3jp and the 8.0.0 set.
for (const [name, affectedFrom, floor] of [
  ['electron', '0.0.0', '45.8.2'],
  ['semver', '7.0.0', '7.8.6'],
  ['minimatch', '7.4.0', '11.0.8'],
  ['tar', '0.0.0', '8.0.2'],
]) {
  test(`desktop lockfile resolves no ${name} below ${floor}`, () => {
    const versions = resolved(name);
    assert.ok(versions.length, `${name} is in the lockfile`);
    const stale = versions.filter(([, v]) => !below(v, affectedFrom) && below(v, floor));
    assert.deepEqual(stale, []);
  });
}

test('the shipped updater loads the patched semver and still orders release versions', t => {
  const updater = path.join(desktop, 'node_modules/electron-updater/package.json');
  if (!existsSync(updater)) return t.skip('desktop dependencies are not installed');
  const semver = createRequire(updater)('semver');
  const own = JSON.parse(readFileSync(createRequire(updater).resolve('semver/package.json'), 'utf8')).version;
  assert.ok(!below(own, '7.8.6'), own);
  // what AppUpdater asks of it: a newer release, a prerelease channel and a malformed tag
  assert.equal(semver.gt('0.2.0', '0.1.8'), true);
  assert.equal(semver.gt('0.1.8', '0.1.8'), false);
  assert.deepEqual(semver.prerelease('0.2.0-beta.1'), ['beta', 1]);
  assert.equal(semver.parse('desktop-v0.2.0'), null);
});
