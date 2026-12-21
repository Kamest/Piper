import './_sandbox.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// desktop/build/prepare.mjs copies these from the core. Desktop CI runs only on desktop/** changes, so a core
// change left the committed copies behind (text.js missed the sandbox-image startup step); core CI checks them.
const repo = new URL('../../', import.meta.url);
for (const [core, copy] of [
  ['piper/web/dist/text.js', 'desktop/src/ui/text.js'],
  ['piper/web/dist/restartview.js', 'desktop/src/ui/restartview.js'],
  ['piper/web/restart.css', 'desktop/src/ui/restart.css'],
]) {
  test(`${copy} is the core's ${core} (run desktop/build/prepare.mjs)`, () => {
    assert.ok(readFileSync(new URL(copy, repo)).equals(readFileSync(new URL(core, repo))));
  });
}
