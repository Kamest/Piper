// The overview of a line (lineover.ts) and the chat's waiting words (linechat.ts): pure reading of its record.
import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

const O = await import('../../piper/web/dist/lineover.js');
const { chatWaits } = await import('../../piper/web/dist/linechat.js');
const row = (node, state = 'done') => ({ node, state, kind: /^G\d/.test(node) ? 'gate' : 'agent', label: node });
const rows = (...x) => x.map(n => { const [node, state] = n.split(':'); return row(node, state); });
const states = (run) => O.linePhases(run).map(p => p.state);

test('a finished line whose build failed twice stays red there, though you went on', () => {
  const rail = rows('intake', 'G1', 'implement', 'G2', 'verify:bad', 'G3', 'review', 'G4', 'fix', 'verify:bad', 'G3', 'review', 'G4', 'G5', 'push', 'ci', 'mr_draft', 'G7', 'mr', 'G8', 'deploy');
  const run = { rail, status: 'done', deploy_to: 'test' };
  assert.deepEqual(states(run), ['done', 'done', 'bad', 'done', 'done', 'done']);
  assert.equal(O.linePhases(run)[2].title, 'Build: failed, you went on');
});

test('a fix round takes the build back to what is to come; a project without a test branch has five phases', () => {
  const rail = rows('intake', 'G1', 'implement', 'G2', 'verify', 'G3', 'review', 'G4', 'fix:now', 'verify:todo', 'G3:todo', 'review:todo', 'G4:todo', 'G5:todo', 'push:todo', 'mr:todo');
  assert.deepEqual(states({ rail, status: 'active' }), ['done', 'done', '', 'next', '']);
});

test('the phases are those of the last part; a stopped line has no more to come', () => {
  assert.deepEqual(states({ rail: [...rows('intake', 'implement', 'verify'), { node: 'part', kind: 'part', state: 'done', label: 'Part 2' }, ...rows('intake', 'G1:now', 'implement:todo')], status: 'gate' }), ['next', '', '', '', '']);
  const stopped = O.linePhases({ rail: rows('intake', 'G1:bad'), status: 'stopped' });
  assert.deepEqual([stopped[0].title, stopped[1].title], ['Analysis: stopped by you', 'Implement: not done']);
});

const facts = { branch: '7-export', test_url: 'https://test.example.com/', issue: { iid: 7, web_url: 'https://git.example.com/acme/shop/-/issues/7' } };
test('the facts say what is missing and never call an unchecked thing passed', () => {
  const by = (run) => Object.fromEntries(O.lineFactRows(run, () => '14:05').map(r => [r.name, r]));
  let f = by({ status: 'gate', deploy_to: 'test', facts });
  assert.deepEqual([f.Pipeline.text, f['Merge request'].text, f['Test environment'].text], ['after the push', 'after the review and the push', 'not merged yet']);
  assert.equal(f['Test environment'].link.label, 'test.example.com ↗');
  f = by({ status: 'done', deploy_to: 'test', setup: { target: 'main' }, facts: { ...facts, merge_request: { iid: 9, web_url: 'javascript:alert(1)' }, pipeline: { ok: true, status: '', skipped: 'no pipeline' },
    build: { ok: false, exit: 1, by: 'agent' }, test: { branch: 'test', at: 5, current: false } } });
  assert.deepEqual([f.Pipeline.chip.label, f['Build and tests'].chip.label, f['Build and tests'].text], ['NOT CHECKED', 'FAILED', 'exit 1 · reported by the agent']);
  assert.deepEqual([f['Merge request'].link, f['Merge request'].text], [undefined, '!9 into main']);
  assert.equal(f['Test environment'].text, 'merged into test 14:05, without the newest commits');
});

test('a gate says what happened and what its buttons do', () => {
  const w = (gate, ctx = {}) => O.gateWords({ gate: { gate, ctx }, deploy_to: 'test' }, 'label');
  assert.deepEqual([w('G4', { findings: 2 }).title, w('G4', { findings: 2 }).ret, w('G4', { findings: 1 }).title], ['The review found 2 problems', 'Let the agent fix it', 'The review found 1 problem']);
  assert.equal(w('G4', { findings: 0, ok: false }).title, 'The review did not finish');
  assert.deepEqual([w('G3', { ok: false }).cont, w('G3', { ok: true }).title, w('G8').title, w('GX').title], ['Go on although it failed', 'Build and tests passed', 'Merge into test?', 'label']);
  assert.equal(w('G1').fix, '', 'a brief goes back only with your words');
});

test('an unanswered question says why', () => {
  assert.match(chatWaits({ state: 'new' }, { paused: false, hold: 'the plan limit' }), /rests: the plan limit/);
  assert.match(chatWaits({ state: 'new' }, { paused: true, hold: '' }), /paused/);
  assert.match(chatWaits({ state: 'failed' }, undefined), /without an answer/);
});
