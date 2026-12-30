// Lines (module `lines`): the view's pure reading of a line, and its silence while the module is off.
import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

class Text { constructor(data) { this.data = data; } get textContent() { return this.data; } remove() { this.parent?.drop(this); } }
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.className = ''; this.dataset = {}; this.listeners = {}; this.value = ''; this.disabled = false; }
  append(...nodes) { for (const x of nodes.filter(n => n !== null)) { const n = typeof x === 'string' ? new Text(x) : x; n.parent = this; this.children.push(n); } }
  drop(c) { this.children.splice(this.children.indexOf(c), 1); }
  remove() { this.parent?.drop(this); }
  setAttribute(k, v) { this.attrs[k] = v; if (k.startsWith('data-')) this.dataset[k.slice(5)] = v; if (k === 'disabled') this.disabled = true; }
  addEventListener(k, f) { this.listeners[k] = f; }
  get classList() { return { add: c => { this.className += ' ' + c; }, toggle: (c, on) => { this.className = this.className.split(' ').filter(x => x !== c).join(' ') + (on ? ' ' + c : ''); } }; }
  get firstChild() { return this.children[0] ?? null; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); }
  replaceChildren() { this.children = []; }
  contains() { return false; }
  querySelector() { return null; }
  focus() {}
  get textContent() { return this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this.children = [new Text(v)]; }
}
globalThis.HTMLElement = Element;
globalThis.HTMLTextAreaElement = class extends Element {};
globalThis.HTMLInputElement = class extends Element {};
globalThis.document = { createElement: tag => new Element(tag), createTextNode: text => new Text(text), activeElement: null };
const asked = [];
globalThis.fetch = async (url) => { asked.push(String(url)); return new Response(JSON.stringify(LIST), { status: 200, headers: { 'content-type': 'application/json' } }); };
globalThis.location = { origin: 'http://127.0.0.1:1', protocol: 'http:', host: '127.0.0.1:1', hash: '', search: '' };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.sessionStorage = globalThis.localStorage;

const L = await import('../../piper/web/dist/lines.js');
const { evidenceBox } = await import('../../piper/web/dist/evidence.js');
const walk = n => [n, ...(n.children ?? []).flatMap(walk)];
const cls = (n, c) => walk(n).filter(e => (e.className ?? '').split(' ').includes(c));

const base = { id: 'l0123456789', project: 'acme/shop', title: 'Add CSV export', created: 100, updated: 200, rounds: { fix: 0, ci: 0 }, loop: '',
  timeline: [], sessions: {}, branch: 'line-l0123456789', worktree: '', source: { kind: 'text' }, step: { node: 'verify', kind: 'fixed', label: 'Build and tests' },
  gate: null, waiting: '', rail: [], at: 'verify', status: 'active' };
const gate = { id: 'g3', gate: 'G3', ctx: { ok: false, trouble: true, host_verified: false, command: 'npm test' }, opened: 150, evidence: null };
const LIST = { lines: [{ ...base, status: 'gate', at: 'G3', gate, step: { node: 'G3', kind: 'gate', label: 'Build and tests' },
  rail: [{ node: 'verify', kind: 'fixed', label: 'Build and tests', state: 'bad', exit: 1, secs: 192 }, { node: 'G3', kind: 'gate', label: 'Build and tests', state: 'now', id: 'g3', since: 150 }] }],
  projects: [{ key: 'acme/shop', level: 'L2', shadow: false, disabled_gates: ['G2'], hold: false, agent: '', review_agent: '', runtime: '', verify: '', shadow_effective: false }],
  shadow: false, gates: { G1: 'Approve the brief', G3: 'Build and tests' }, mandatory: ['G1', 'G5', 'G7', 'G8'], skippable: ['G2', 'G3', 'G4', 'G6'], levels: ['L0', 'L1', 'L2', 'L3'] };

test('a line sits in one list section by its status, with the queue\'s state dot', () => {
  const sec = Object.fromEntries(['gate', 'stalled', 'paused', 'active', 'queued', 'shadow', 'done', 'stopped'].map(s => [s, L.lineSection(s)]));
  assert.deepEqual(sec, { gate: 'needs', stalled: 'needs', paused: 'needs', active: 'running', queued: 'running', shadow: 'shadow', done: 'done', stopped: 'done' });
  assert.deepEqual(['gate', 'stalled', 'active', 'queued', 'done'].map(s => L.lineGlyph(s)), ['wait', 'stuck', 'run', 'off', 'idle']);
});

test('a finished line with an open proposal waits for the human; a decided one does not', () => {
  const open = [{ id: 'p1', kind: 'ci', title: 'The pipeline failed', text: 'Pipeline #12 failed.', opened: 5 }];
  const decided = [{ ...open[0], decided: 9, decision: 'dismiss' }];
  assert.deepEqual([L.lineSection('done', open), L.lineSection('done', decided), L.lineSection('done')], ['needs', 'done', 'done']);
  assert.deepEqual([L.lineGlyph('done', open), L.lineGlyph('done', decided)], ['wait', 'idle']);
  assert.equal(L.lineSub({ ...base, status: 'done', mr: { iid: 218 }, proposals: open }), 'Proposal · The pipeline failed · waits for you');
  assert.equal(L.lineSub({ ...base, status: 'done', mr: { iid: 218 }, proposals: decided }), 'Done · merge request !218');
});

test('durations and the second line of a row read as words', () => {
  assert.deepEqual([12, 192, 360, 1440, 6120, 7200].map(L.dur), ['12 s', '3 min 12 s', '6 min', '24 min', '1 h 42 min', '2 h']);
  assert.equal(L.lineSub({ ...base, status: 'gate', at: 'G3', step: { node: 'G3', kind: 'gate', label: 'Build and tests' } }), 'Build and tests · waits for you');
  assert.equal(L.lineSub({ ...base, status: 'queued', wait: 'no free session slot' }), 'Build and tests · waits: no free session slot');
  assert.equal(L.lineSub({ ...base, status: 'stalled', stalled: 'the session ended' }), 'Stalled at Build and tests: the session ended');
  assert.equal(L.lineSub({ ...base, status: 'done', mr: { iid: 218 } }), 'Done · merge request !218');
  assert.deepEqual(L.lineChips({ ...base, status: 'gate', gate, rounds: { fix: 1, ci: 0 }, source: { kind: 'issue', issue: { iid: 482 } } }).map(c => c.label), ['#482', 'failed', 'fix round 1']);
});

test('a rail row names the model and the tokens of an agent step, without what the cache gave back', () => {
  const row = { node: 'intake', kind: 'agent', label: 'Intake', state: 'done', agent: 'claude', model: 'opus', secs: 360 };
  assert.equal(L.railMeta(row, []), 'agent · Claude · opus · 6 min');
  const tokens = { input: 1000, output: 2000, cache_read: 900000, cache_write: 9000, models: ['m-1'] };
  assert.equal(L.railMeta({ ...row, tokens }, []), 'agent · Claude · m-1 · 12 k tokens · 6 min');
});

test('a rail row says who did the step, what came out and how long it took or waited', () => {
  const m = (row) => L.railMeta(row, ['G1', 'G5', 'G7'], () => '4 min');
  assert.equal(m({ node: 'intake', kind: 'agent', label: 'Intake', state: 'done', agent: 'claude', secs: 360 }), 'agent · Claude · 6 min');
  assert.equal(m({ node: 'verify', kind: 'fixed', label: 'Build', state: 'bad', exit: 1, host_verified: false, secs: 192 }), 'fixed · exit 1 · reported by the agent · 3 min 12 s');
  assert.equal(m({ node: 'G2', kind: 'gate', label: 'x', state: 'skipped', why: 'level L2' }), 'skipped · level L2');
  assert.equal(m({ node: 'G1', kind: 'gate', label: 'x', state: 'done', decision: 'continue', secs: 840 }), 'continued by you · waited 14 min');
  assert.equal(m({ node: 'G3', kind: 'gate', label: 'x', state: 'now', since: 5 }), 'waits for you · 4 min');
  assert.equal(m({ node: 'G5', kind: 'gate', label: 'x', state: 'todo' }), 'always asks');
  assert.equal(m({ node: 'G4', kind: 'gate', label: 'x', state: 'todo' }), '');
  assert.equal(m({ node: 'implement', kind: 'agent', label: 'x', state: 'now', waits: 'queued' }), 'agent · waits for a free slot');
  assert.deepEqual(['done', 'bad', 'skipped', 'now', 'todo'].map(state => L.railMark({ state })), ['✓', '✗', '–', '→', '']);
});

test('the rows of one fix round are boxed together', () => {
  const rail = [{ node: 'G4' }, { node: 'fix', loop: 'fix', round: 1 }, { node: 'verify', loop: 'fix', round: 1 }, { node: 'G3', loop: 'fix', round: 1 }, { node: 'review' },
    { node: 'fix', loop: 'fix', round: 2 }, { node: 'verify', loop: 'fix', round: 2 }];
  assert.deepEqual(L.railGroups(rail).map(g => [g.loop, g.round ?? 0, g.rows.length]), [['', 0, 1], ['fix', 1, 3], ['', 0, 1], ['fix', 2, 2]]);
});

test('the gate card: Continue waits for the host\'s facts, Return for a note, nothing while a decision is sent', () => {
  const run = { ...base, status: 'gate', gate };
  assert.deepEqual(L.gateCan(run, '', false), { cont: false, ret: false, other: true });
  const ready = { ...run, gate: { ...gate, evidence: { boxes: [], text: '', summary: '', collected: 1 } } };
  assert.deepEqual(L.gateCan(ready, '', false), { cont: true, ret: false, other: true });
  assert.deepEqual(L.gateCan(ready, ' fix it ', false), { cont: true, ret: true, other: true });
  assert.deepEqual(L.gateCan(ready, 'fix it', true), { cont: false, ret: false, other: false });
  assert.equal(L.gateCan({ ...ready, gate: { ...ready.gate, gate: 'GX' } }, 'note', false).ret, false, 'a trouble gate has no step to return to');
  assert.equal(L.gateCan({ ...ready, status: 'stopped' }, 'note', false).cont, false);
  assert.match(L.gateWhy({ ...run, gate: { ...gate, gate: 'G5', ctx: {} } }, ['G1', 'G5', 'G7']), /always asks/);
  assert.match(L.gateWhy(run, ['G1', 'G5', 'G7']), /step failed/);
});

test('the session header strip marks a failed step and names gates by their id', () => {
  const strip = L.lineStrip([{ node: 'intake', kind: 'agent', label: 'Intake and analysis', state: 'done' }, { node: 'G1', kind: 'gate', label: 'Approve the brief', state: 'skipped' },
    { node: 'verify', kind: 'fixed', label: 'Build and tests', state: 'failed' }, { node: 'G3', kind: 'gate', label: 'Build and tests', state: 'now' }]);
  assert.deepEqual(strip.children.map(c => [c.className.trim(), c.textContent]), [['fstep done', '✓ Analysis'], ['fstep skipped', 'G1'], ['fstep bad', '✗ Build'], ['fstep next', 'G3']]);
});

test('the context panel shows a line\'s session the steps of the line as one bar', () => {
  const bar = L.lineBar([{ node: 'intake', kind: 'agent', label: 'Intake and analysis', state: 'done' }, { node: 'G2', kind: 'gate', label: 'Look at the change', state: 'skipped' },
    { node: 'G3', kind: 'gate', label: 'Build and tests', state: 'now' }, { node: 'push', kind: 'fixed', label: 'Push', state: 'todo' }]);
  assert.deepEqual(cls(bar, 'fbar')[0].children.map(c => c.className), ['done', 'skipped', 'next', '']);
  assert.equal(cls(bar, 'fwords')[0].textContent, '2 of 4 passed · now: Build and tests');
  const main = readFileSync(new URL('../../piper/web/src/main.ts', import.meta.url), 'utf8');
  assert.match(main, /if \(flow && !line\) sec\.body\.append\(flowBar\(flow\)\)/, 'never both bars');
});

test('evidence: the host names a chip\'s colour, and a log is plain text under the facts', () => {
  const box = evidenceBox({ title: 'Build and tests', state: 'ready', rows: [{ text: 'npm test - exit 1', chips: ['FAILED'], chip_tone: 'bad' }, { text: 'old row', chips: ['NOT PROTECTED'] }],
    log: '+ not an addition\n- not a removal', log_title: 'Log tail' });
  assert.deepEqual(cls(box, 'pe-chip').map(c => c.className), ['pe-chip bad', 'pe-chip ok']);
  const pre = walk(box).find(e => e.tagName === 'pre');
  assert.equal(pre.children.length, 1, 'one text node: no diff colouring');
  assert.equal(pre.textContent, '+ not an addition\n- not a removal');
  assert.match(cls(box, 'pe-log')[0].textContent, /Log tail · 2 lines/);
});

test('a finished or stopped line can be continued, and a later part is closed, not stopped, before any work', () => {
  assert.deepEqual(['done', 'stopped', 'gate', 'active', 'queued', 'stalled', 'paused', 'shadow'].map(status => L.canContinue({ status })),
    [true, true, false, false, false, false, false, false]);
  assert.deepEqual([[1, 'G1'], [2, 'G1'], [2, 'intake'], [2, 'G2'], [undefined, 'G1']].map(([part, at]) => L.closesPart({ part, at })), [false, true, true, false, false]);
  assert.equal(L.lineSub({ ...base, status: 'done', mr: { iid: 7, state: 'merged' } }), 'Done · merge request !7 merged');
  assert.deepEqual(L.lineChips({ ...base, part: 2 }).map(c => c.label), ['free text', 'part 2']);
});

test('the start of a line finds the issue\'s open line and its newest finished one', () => {
  const issue = { gl: 'acme/shop', type: 'issue', iid: 12 };
  const mk = (id, status, updated, more = {}) => ({ ...base, id, status, updated, source: { kind: 'issue', issue }, ...more });
  const all = [mk('a', 'done', 1), mk('b', 'done', 5), mk('c', 'stopped', 9), mk('d', 'shadow', 9), mk('e', 'done', 9, { project: 'acme/other' }),
    mk('f', 'done', 9, { source: { kind: 'issue', issue: { ...issue, iid: 13 } } })];
  const got = L.linesOfIssue(all, 'acme/shop', issue);
  assert.deepEqual([got.open?.id, got.over?.id], [undefined, 'b']);
  assert.equal(L.linesOfIssue([...all, mk('g', 'gate', 2)], 'acme/shop', issue).open.id, 'g');
});

test('a later part starts a new block of the rail and an old time carries its day', () => {
  const rail = [{ node: 'mr', kind: 'fixed' }, { node: 'part', kind: 'part', label: 'Part 2' }, { node: 'intake', kind: 'agent' }];
  assert.deepEqual(L.railParts(rail).map(p => [p.label, p.rows.map(r => r.node)]), [['Part 1', ['mr']], ['Part 2', ['intake']]]);
  assert.deepEqual(L.railParts([]).map(p => p.rows.length), [0]);
  const now = new Date(2026, 0, 20, 12, 0).getTime();
  assert.doesNotMatch(L.stamp(now / 1000 - 60, now), / /);
  assert.match(L.stamp(now / 1000 - 14 * 86400, now), /6.* /);
});

test('module off: the view asks piperd nothing and holds nothing', async () => {
  let on = false;
  const v = L.createLines({ on: () => on, toast() {}, select() {}, hasSession: () => false, modal() {}, closeModal() {}, openSettings() {}, changed() {} });
  v.sync({ projects: ['acme/shop'], open: 1, waiting: 1, shadow: false });
  v.show();
  v.startDialog();
  await new Promise(r => setTimeout(r, 20));
  assert.deepEqual(asked, [], 'no request while the module is off');
  assert.equal(v.count(), 0);
  assert.equal(v.enrolled('acme/shop'), false);
  on = true;
  v.sync({ projects: ['acme/shop'], open: 1, waiting: 1, shadow: false });
  v.show();
  await new Promise(r => setTimeout(r, 20));
  assert.equal(asked.length, 1);
  assert.match(asked[0], /\/api\/lines$/);
  assert.equal(v.count(), 1);
  assert.equal(v.enrolled('acme/shop'), true);
  assert.equal(cls(v.el, 'qi').length, 1, 'the line is listed');
  assert.equal(cls(v.el, 'ln-step').length, 2);
  const card = cls(v.el, 'ln-gate')[0];
  assert.ok(card, 'the open gate\'s card is in the overview');
  assert.ok(!cls(v.el, 'ln-rail').some(r => cls(r, 'ln-gate').length), 'and not among the folded steps');
  const buttons = walk(card).filter(e => e.tagName === 'button');
  assert.deepEqual(buttons.map(b => [b.textContent.replace(/ \S*⏎$| Ctrl.*$/, ''), b.disabled]), [['⋯', false], ['Add a note to the agent…', false], ['Go on although it failed', true], ['Let the agent fix it', false]]);
  on = false;
  v.sync({ projects: ['acme/shop'], open: 1, waiting: 1, shadow: false });
  assert.equal(v.count(), 0);
});

test('a change right after a load is loaded too, once', async () => {
  const v = L.createLines({ on: () => true, toast() {}, select() {}, hasSession: () => false, modal() {}, closeModal() {}, openSettings() {}, changed() {} });
  const state = { projects: ['acme/shop'], open: 1, waiting: 1, shadow: false };
  asked.length = 0;
  v.show();
  await new Promise(r => setTimeout(r, 20));
  v.sync(state);
  v.sync(state);
  assert.equal(asked.length, 1);
  await new Promise(r => setTimeout(r, 1600));
  assert.equal(asked.length, 2);
  v.hide();
});

test("a conductor's proposal has its own selection key and says why", () => {
  assert.equal(L.conductorSel('c3'), 'c:c3');
  assert.doesNotMatch('l0123456789', /:/);                    // a line's id never collides with it
  const p = { project: 'acme/shop', why: ['assigned', 'new comment'] };
  assert.equal(L.conductorSub(p), 'acme/shop · assigned, new comment');
  assert.equal(L.conductorSub({ ...p, shadow: true }, false), 'assigned, new comment · shadow');
  assert.equal(L.conductorSub({ project: 'acme/shop', why: [] }), 'acme/shop · news in the issue');
});

test('an agent that stopped in the middle of a step puts its line among what waits for the human', () => {
  const run = { ...base, step: { node: 'implement', kind: 'agent', label: 'Implementation' }, current: { session: 's1', blocked: true, ask: 'Claude has a question' } };
  assert.equal(L.lineAsks(run), true);
  assert.equal(L.lineAsks({ ...run, current: { session: 's1', blocked: false, ask: '' } }), false);
  assert.equal(L.lineAsks({ ...run, status: 'gate' }), false);
  assert.equal(L.stepWord({ at: 'review', step: { label: 'Review by another agent' } }), '“Review by another agent”');
  assert.equal(L.stepWord({ at: 'G1', step: null }), '“G1”');
  assert.deepEqual([L.lineSection('active', [], true), L.lineSection('active'), L.lineGlyph('active', [], true)], ['needs', 'running', 'wait']);
  assert.equal(L.lineSub(run), 'Implementation · the agent waits for you');
});

test('a finished line says what is on the test branch, and whether it is the newest state', () => {
  const run = { ...base, status: 'done', mr: { iid: 7 }, deployed: { to: 'test', at: 1, sha: 'a', current: true } };
  assert.equal(L.lineSub(run), 'Done · merge request !7 · on test');
  assert.equal(L.lineSub({ ...run, mr: null, deployed: { ...run.deployed, current: false } }), 'Done · an older state is on test');
  assert.equal(L.lineSub({ ...base, status: 'done' }), 'Done');
});

test('the project dialog scrolls, keeps Save in sight and asks for the branches before the gates', () => {
  const css = readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8');
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  assert.match(css, /\.settings\.ln-project \{[^}]*display: block;[^}]*overflow-y: auto;/);
  assert.match(css, /\.ln-project > \.ln-save \{[^}]*position: sticky; bottom: 0;/);
  const form = src.slice(src.indexOf("class: 'settings ln-project'"));
  const at = ["field('Level'", "field('Target branch'", "field('Test branch'", "'Gates'", 'ln-save'].map((x) => form.indexOf(x));
  assert.ok(at.every((x, i) => x > 0 && (i === 0 || x > at[i - 1])), String(at));
});

test('the dialog says about levels and gates what piperd does, and a gate the lead decided says so', () => {
  const py = readFileSync(new URL('../../piper/lines.py', import.meta.url), 'utf8');
  const rule = py.slice(py.indexOf('def gate_skipped'), py.indexOf('def end(run'));
  // the rules the words stand on: G2 at L2/L3 or switched off; G3 only a green build the host saw; G4 no findings; G6 at L3, the first failure
  assert.match(rule, /if gate == "G2":\n\s+return "level %s" % level if level in \("L2", "L3"\) else "switched off for the project" if disabled else ""/);
  assert.match(rule, /if not \(ctx\.get\("ok"\) and ctx\.get\("host_verified"\)\):\n\s+return ""/);
  assert.match(rule, /first pipeline failure" % level if level == "L3" else "switched off for the project" if disabled/);
  assert.match(L.LEVEL_HELP, /L1: every gate asks, except those switched off below\. L2 also passes Implementation done, a green build that Piper ran itself and a review without findings\. L3 also lets the agent fix the first red pipeline/);
  assert.doesNotMatch(L.LEVEL_HELP, /L2 and L3 skip the gates switched off below/);
  assert.deepEqual(Object.keys(L.GATE_HELP), ['G2', 'G3', 'G4', 'G6']);
  assert.match(L.GATE_HELP.G2, /Switched off it is passed at L1 too/);
  assert.match(L.GATE_HELP.G3, /one only reported by the agent always ask/);
  assert.match(L.GATE_HELP.G6, /L3 lets the agent fix the first red pipeline/);
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  assert.match(src, /A line without a sandbox \(Direct\): Piper runs it itself in the line’s worktree and measures the result and the time/);
  const m = (row) => L.railMeta(row, ['G1']);
  assert.equal(m({ node: 'G2', kind: 'gate', label: 'x', state: 'done', decision: 'continue', by: 'lead', secs: 4 }), 'continued by the lead · waited 4 s');
  assert.equal(m({ node: 'G2', kind: 'gate', label: 'x', state: 'done', decision: 'return', by: 'lead' }), 'returned by the lead');
  assert.equal(m({ node: 'G2', kind: 'gate', label: 'x', state: 'done', decision: 'continue', secs: 4 }), 'continued by you · waited 4 s');
  assert.equal(m({ node: 'verify', kind: 'fixed', label: 'Build', state: 'done', exit: 0, host_verified: true, secs: 12 }), 'fixed · exit 0 · measured by the host · 12 s');
});

test('Start a line takes the project defaults and says in words where a line works', () => {
  const p = { key: 'acme/shop', agent: 'codex', review_agent: 'codex', runtime: '', opts: ['docker'] };
  assert.deepEqual(L.lineSetup(p, 'hole', true), { agent: 'codex', review_agent: 'codex', runtime: 'hole', opts: ['docker'] });
  assert.deepEqual(L.lineSetup(p, 'direct', false), { agent: 'claude', review_agent: '', runtime: 'direct', opts: [] });
  assert.equal(L.setupText({ agent: 'claude', runtime: 'hole', opts: ['docker'] }, () => 'Docker'), 'Claude · Hole + Docker');
  assert.equal(L.setupText({ agent: 'codex', runtime: 'direct', opts: ['docker'] }, () => 'Docker'), 'Codex · Direct');
});

test('every setting of a project has a control in its dialog', () => {
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  const py = readFileSync(new URL('../../piper/lines.py', import.meta.url), 'utf8');
  const keys = [...py.slice(py.indexOf('PROJECT_DEFAULTS = {'), py.indexOf('HOLE_OPTS =')).matchAll(/"([a-z_]+)":/g)].map((m) => m[1]);
  assert.ok(keys.includes('opts') && keys.length >= 14, String(keys));
  const dialog = src.slice(src.indexOf('function projectDialog'), src.indexOf('function draw(force'));
  for (const k of keys) assert.match(dialog, new RegExp(k.startsWith('model_') ? `'${k}'` : `v\\.${k}\\b`), k);
});

test('a line that did not start says what holds it and lets its target branch be corrected', () => {
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  assert.match(src, /ask \|\| run\.current\?\.held \|\| 'The session waits/);
  const dialog = src.slice(src.indexOf('function setupDialog'), src.indexOf('function startDialog'));
  assert.match(dialog, /run\.worktree \? \{\} : \{ target: target\.value\.trim\(\) \}/);
  assert.match(dialog, /run\.worktree \? null : h\('div', \{ class: 'wk-task' \}/);
  assert.match(src, /setupDialog\(run\) \}, 'Change the target branch'/);
  assert.match(src, /const worker = String\(run\.current\?\.session \?\? ''\) \|\| \(run\.sessions\?\.writer/);   // the first step has no writer yet
});

test('both start dialogs share one issue list', () => {
  for (const f of ['main.ts', 'lines.ts']) assert.match(readFileSync(new URL(`../../piper/web/src/${f}`, import.meta.url), 'utf8'), /issueList\(\{ project/);
});

test('the empty view is drawn again when the list arrives, and leads to a first line', () => {
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  const draw = src.slice(src.indexOf('function drawDetail'), src.indexOf('function drawDetail') + 1600);
  assert.match(draw, /: data && !data\.lines\.length \? data\.projects : !!data\]\)/);   // "Loading…" stayed for good
  assert.match(draw, /data && !data\.lines\.length \? firstLine\(\)/);
});

test('beside a line stands the chat with its lead: it is no session, stays closed once closed, and is alone on a phone', () => {
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  assert.match(src, /pane: \(\) => \(shown && pane !== LEAD \? pane : ''\)/);   // the app would look for its terminal
  assert.match(src, /pref\?\.get\('piper\.lines\.chat'\) !== 'closed' && !deps\.phone\(\)/);
  assert.match(src, /if \(pane === LEAD\) deps\.pref\?\.set\('piper\.lines\.chat', 'closed'\)/);
  const css = readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8');
  assert.match(css, /\.ln-view\.with-session > :is\(\.ln-main, \.ln-list, \.ln-split\) \{ display: none; \}/);
});

test("a line's sessions open next to it, each once and named by its first step", () => {
  const rail = [{ node: 'intake', kind: 'agent', label: 'Intake and analysis', session: 'a1' }, { node: 'G1', kind: 'gate', label: 'G1' },
    { node: 'implement', kind: 'agent', label: 'Implementation', session: 'b2' }, { node: 'fix', kind: 'agent', label: 'Fix', session: 'b2' },
    { node: 'verify', kind: 'agent', label: 'Build and tests' }];
  assert.deepEqual(L.lineSessions({ rail }).map((x) => x.id), ['a1', 'b2']);
  const review = (session) => ({ node: 'review', kind: 'agent', label: 'Review', session });
  assert.deepEqual([[], [{ needs: false }], [{ needs: true }]].map((lead_chat) => L.leadNeeds({ lead_chat })), [false, false, true]);
  assert.deepEqual(L.lineSessions({ rail: [review('r1'), review('r2')] }).map((x) => x.label), ['Review', 'Review 2']);
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  assert.match(src, /if \(id !== LEAD && \(deps\.phone\(\) \|\| !deps\.sessionPane\)\) \{ deps\.select\(id\); return; \}/);
  assert.match(src, /onclick: \(\) => openPane\(worker\) \}, 'Session'\)/);
  const main = readFileSync(new URL('../../piper/web/src/main.ts', import.meta.url), 'utf8');
  // the terminal is lent: not hidden while the line shows it, kept alive, and put back by the session view
  assert.match(main, /classList\.toggle\('hidden', t\.id !== lent\)/);
  assert.match(main, /new Set\(\[active, linesView\.pane\(\)/);
  assert.match(main, /if \(t\.el\.parentElement !== bodyEl\) \{/);
  assert.match(main.slice(main.indexOf('function lendSession'), main.indexOf('function openLine')), /'gcell'\);\s*Object\.assign\(t\.el\.style, \{ left: '', top: '', width: '', height: '' \}\)/);   // out of the grid's cell
  assert.equal(main.split('new TermView(v.id').length, 2);   // one terminal per session
});

test('a finished line can be closed; it is listed again when it goes on or asks', () => {
  const run = { status: 'done', proposals: [] };
  assert.deepEqual([L.canClose(run), L.lineClosed(run)], [true, false]);
  assert.deepEqual([L.canClose({ ...run, closed: 5 }), L.lineClosed({ ...run, closed: 5 })], [false, true]);
  assert.deepEqual([L.canClose({ status: 'gate' }), L.lineClosed({ status: 'active', closed: 5 })], [false, false]);
  const asks = { status: 'done', closed: 5, proposals: [{ id: 'p1' }] };
  assert.deepEqual([L.canClose(asks), L.lineClosed(asks)], [false, false]);
});

test('the line and its session share the width half and half, never less than a quarter; the list folds, the names of the steps stay whole', () => {
  assert.deepEqual([0.5, 0.1, 0.9, NaN].map(L.lineShare), [0.5, 0.25, 0.75, 0.5]);
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  assert.match(src, /pref\?\.get\('piper\.lines\.split'\) \|\| 0\.5/);
  const css = readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8');
  assert.doesNotMatch(css, /\.ln-view\.with-session > \.ln-list \{ display: none/);   // the list stays next to an open session
  assert.match(css, /\.ln-step > \.ln-name \{[^}]*overflow-wrap: break-word/);        // button.link breaks anywhere
  assert.match(css, /\.ln-step \{[^}]*fit-content\(60%\)/);   // however much happened, the name keeps its width
  assert.match(css, /@container lnrail \(max-width: 620px\) \{ \.ln-step:not\(\.todo\) > \.ln-meta \{ grid-column: 2 \/ -1/);
});

test('where the line stands: what is done, what is on, what is left', () => {
  const r = (node, kind, label, state) => ({ node, kind, label, state });
  const rail = [r('intake', 'agent', 'Intake and analysis', 'done'), r('G1', 'gate', 'Brief', 'done'), r('implement', 'agent', 'Implementation', 'done'), r('verify', 'fixed', 'Build and tests', 'bad'),
    r('G3', 'gate', 'Build and tests', 'done'), r('review', 'agent', 'Review by another agent', 'done'), r('G4', 'gate', 'Review findings', 'now'), r('push', 'fixed', 'Push', 'todo'), r('ci', 'fixed', 'Pipeline', 'todo')];
  assert.deepEqual(L.lineFacts({ status: 'gate', step: { label: 'Review findings' }, rail }),
    { done: 'Analysis, Implementation, Review; not passed: Build', now: 'Review findings waits for your decision', left: 'Push, Pipeline' });
  // built again and green: the red one is history
  const again = [...rail.slice(0, 6), r('fix', 'agent', 'Fix', 'done'), r('verify', 'fixed', 'Build and tests', 'done'), r('push', 'fixed', 'Push', 'now')];
  assert.deepEqual(L.lineFacts({ status: 'active', step: { label: 'Push' }, rail: again }), { done: 'Analysis, Implementation, Review, Fix, Build', now: 'Push is running', left: '' });
  // a continued line speaks of its current part, a finished one has nothing left
  assert.equal(L.lineFacts({ status: 'done', step: { label: '' }, rail: [...rail, r('part', 'part', 'Part 2', 'done'), r('intake', 'agent', 'Intake and analysis', 'done')] }).done, 'Analysis');
  assert.equal(L.lineFacts({ status: 'done', step: { label: '' }, rail }).left, '');
  // nothing runs in shadow, and a line pauses also when Lines is switched off
  const at = (o) => L.lineFacts({ step: { label: 'Intake and analysis' }, rail: [r('intake', 'agent', 'Intake and analysis', 'now')], ...o });
  assert.deepEqual(at({ status: 'shadow' }), { done: '', now: 'a record only, nothing was started', left: '' });
  assert.deepEqual([at({ status: 'paused', paused_from: 'takeover' }).now, at({ status: 'paused', paused_from: 'active' }).now], ['you took the line over', 'the line is paused']);
});

test('a gate\'s button asks piperd for what it says', async () => {
  const { gateWords } = await import('../../piper/web/dist/lineover.js');
  const w = (g, ctx) => gateWords({ gate: { gate: g, ctx }, deploy_to: '' }, 'x');
  assert.deepEqual([w('G4', { findings: 2 }).cont, w('G4', { findings: 2 }).go], ['Go on without fixing', 'skip']);
  assert.equal(w('G6', { ok: false }).go, 'skip');
  assert.deepEqual([w('G3', { ok: false }).go, w('G4', { findings: 0 }).go, w('G5', {}).go], ['continue', 'continue', 'continue']);
  assert.equal(w('G3', { ok: true, skipped: 'no image' }).title, 'Build and tests did not run');
});

test('a gate where nothing was built offers no Return, and a build of a part says what was left out', async () => {
  const gate = (ctx) => ({ status: 'gate', gate: { gate: 'G3', ctx, evidence: {} } });
  assert.deepEqual(L.gateCan(gate({ ok: true, skipped: 'no build command' }), 'install it', false), { cont: true, ret: false, other: true });
  assert.equal(L.gateCan(gate({ ok: false }), 'fix it', false).ret, true);
  assert.equal(L.gateWhy(gate({ ok: true, host_verified: false, skipped: 'no build command' }), []), 'Asks because nothing was built.');
  const c = await cardOf({ gate: 'G3', ctx: { ok: true, unbuilt: 'docs/ was not built' }, evidence: EV({ boxes: [{ title: 'Build and tests', state: 'ready', rows: [{ text: 'docs/ was not built', chips: ['UNVERIFIED'] }] }] }) });
  assert.deepEqual(cls(c.card(), 'pwarn').map(x => x.textContent), ['docs/ was not built']);
  c.done();
});

test('a gate is announced once, and after a decision the longest waiting line is next', () => {
  const a = [{ key: 'line:l1:g1' }, { key: 'line:l2:g1' }];
  assert.deepEqual(L.lineNews(null, a), [], 'a load announces nothing');
  assert.deepEqual(L.lineNews(new Set(['line:l1:g1']), a), [a[1]]);
  const rec = { key: 'lead:a1', line: '' };
  const seen = L.seenAsks(L.seenAsks(new Set(), [a[0], rec]), []);
  assert.deepEqual([...seen], ['lead:a1'], 'a gate that closed is forgotten, a recommendation is said once');
  assert.deepEqual(L.lineNews(seen, [rec]), []);
  const r = (id, opened, status = 'gate') => ({ ...base, id, status, gate: { ...gate, opened } });
  assert.equal(L.nextWaiting([r('a', 1), r('b', 9), r('c', 5), r('d', 2, 'active')], 'a').id, 'c');
  assert.equal(L.nextWaiting([r('a', 1)], 'a'), null);
});

test('on a phone a tapped line comes into view: it stands under the list in the same column', async () => {
  let phone = true, went = 0;
  const v = L.createLines({ on: () => true, phone: () => phone, toast() {}, select() {}, hasSession: () => false, modal() {}, closeModal() {}, openSettings() {}, changed() {} });
  v.sync({ projects: ['acme/shop'], open: 1, waiting: 1, shadow: false });
  v.show();
  await new Promise(r => setTimeout(r, 20));
  const main = cls(v.el, 'ln-main')[0];
  main.offsetTop = 500; main.scrollIntoView = () => { went++; };
  const row = cls(v.el, 'qi')[0];
  row.listeners.click({ stopPropagation() {} });
  assert.equal(went, 1);
  phone = false;
  v.show('nope');
  await new Promise(r => setTimeout(r, 20));
  assert.equal(went, 1, 'beside the list nothing scrolls');
});

// the open gate's card, drawn by the real view; `sent`: what its answers post
const EV = (more = {}) => ({ boxes: [], text: '', summary: '', collected: 1, ...more });
async function cardOf(g, more = {}, advice) {
  const run = { ...base, status: 'gate', at: g.gate, gate: { id: 'g9', opened: 1, ctx: {}, evidence: EV(), ...g }, rail: [], ...more };
  const sent = [];
  const v = L.createLines({ on: () => true, phone: () => false, toast() {}, select() {}, hasSession: () => false, modal() {}, closeModal() {}, openSettings() {}, changed() {}, advice: () => typeof advice === 'function' ? advice() : advice });
  const real = globalThis.fetch;
  globalThis.fetch = async (url, opts) => { if (opts?.method === 'POST') sent.push(JSON.parse(opts.body)); return new Response(JSON.stringify({ ...LIST, lines: [run] }), { status: 200, headers: { 'content-type': 'application/json' } }); };
  v.sync({ projects: ['acme/shop'], open: 1, waiting: 1, shadow: false });
  v.show(run.id);
  await new Promise(r => setTimeout(r, 15));
  const card = () => cls(v.el, 'ln-gate')[0];
  const buttons = () => walk(card()).filter(e => e.tagName === 'button').map(b => b.textContent.replace(/ \S*⏎$| Ctrl.*$/, ''));
  const press = async (text) => { const b = walk(card()).find(e => e.tagName === 'button' && e.textContent.startsWith(text)); assert.ok(b && !b.disabled, `button ${text}`); b.listeners.click?.({ stopPropagation() {} }); await new Promise(r => setTimeout(r, 15)); };
  const tick = (name, on) => { const i = cls(card(), 'ln-check').find(x => x.textContent.startsWith(name)).children[0]; i.checked = on; i.listeners.change(); };
  return { el: v.el, card, buttons, press, tick, sent, redraw: () => v.show(run.id), done: () => { globalThis.fetch = real; v.hide(); } };
}
const returns = (more = {}) => ({ id: 'a1', key: 'gate:l0123456789:g9', what: 'gate', kind: 'line', ref: base.id, verdict: 'return', text: 'Add the header row.', reason: 'Point 2 is missing.', at: 1, ...more });

test('the lead\'s text for the agent is in sight, can be changed, and goes only with the answer that sends the work back', async () => {
  const g = { gate: 'G4', ctx: { ok: true, findings: 1, list: [{ severity: 'medium', text: 'The header is empty' }] } };
  let c = await cardOf(g, {}, returns());
  assert.match(cls(c.card(), 'ln-three')[0].textContent, /What is different1 medium: The header is emptyThe leadLet the agent fix it\. Point 2 is missing\.What happensFix, build and tests/);
  assert.match(cls(c.card(), 'ln-send')[0].textContent, /prepared by the lead EditAdd the header row\./);
  await c.press('Go on without fixing');
  assert.deepEqual(c.sent.map(x => [x.decision, x.note]), [['skip', '']], 'the other answer takes no text along');
  c.done();
  c = await cardOf(g, {}, returns());
  await c.press('Let the agent fix it');
  assert.deepEqual(c.sent.map(x => [x.decision, x.note]), [['return', 'Add the header row.']]);
  c.done();
  c = await cardOf(g, {}, returns());
  await c.press('Edit');
  const area = walk(c.card()).find(e => e.tagName === 'textarea');
  assert.equal(area.value, 'Add the header row.');
  area.value = 'Only the header.'; area.listeners.input();
  await c.press('Let the agent fix it');
  assert.equal(c.sent[0].note, 'Only the header.');
  c.done();
  c = await cardOf({ gate: 'G2', ctx: { ok: true } }, {}, returns());
  await c.press('Edit');
  const cleared = walk(c.card()).find(e => e.tagName === 'textarea');
  cleared.value = ''; cleared.listeners.input();
  assert.equal(walk(c.card()).find(e => e.tagName === 'button' && e.textContent.startsWith('Return with the note')).disabled, true, 'a text you deleted is not sent after all');
  c.done();
  c = await cardOf(push(THEN), { deploy_to: 'test' }, returns({ verdict: 'continue', text: '' }));
  assert.match(cls(c.card(), 'ln-three')[0].textContent, /The leadGo on\. /);
  c.done();
});

test('what is wrong is never folded, and a build that did not run offers to run again and no return', async () => {
  const c = await cardOf({ gate: 'G3', ctx: { ok: true, skipped: 'the image is missing' }, evidence: EV({ boxes: [
    { title: 'Build and tests', state: 'ready', rows: [{ text: 'Not run: the image is missing', chips: ['UNVERIFIED'] }] },
    { title: 'Left as it is by you', state: 'ready', rows: [{ text: '2 finding(s) of the review', chips: ['NOT FIXED'] }] },
    { title: 'Extra check', state: 'unavailable', rows: [{ text: 'no answer' }] }, { title: 'Theirs', state: 'ready', rows: [{ text: 'limit reached', chips: ['OVER'], chip_tone: 'bad' }, { text: 'fine', chips: ['OK'], chip_tone: 'ok' }] }] }) }, {}, returns());
  assert.deepEqual(cls(c.card(), 'pwarn').map(x => x.textContent), ['2 finding(s) of the review', 'Extra check: no answer', 'limit reached']);
  assert.deepEqual(c.buttons(), ['⋯', 'Set the test command…', 'Go on without them', 'Run it again']);
  assert.equal(cls(c.card(), 'ln-send').length, 0, 'the lead\'s text has nowhere to go here');
  await c.press('Run it again');
  assert.equal(c.sent[0].decision, 'again');
  c.done();
});

const THEN = { ci: true, mr: { draft: { title: 'Export', target: 'main', description: 'About.' }, refused: '' }, deploy: { to: 'test', refused: '', new: 3 } };
const push = (then) => ({ gate: 'G5', evidence: EV({ push: { head: '366b9ed123' }, then }) });
test('one card finishes the line: what is ticked goes in one decision, the push alone takes nothing along', async () => {
  let c = await cardOf(push(THEN), { deploy_to: 'test' });
  assert.match(c.card().textContent, /Finish the line/);
  assert.match(c.card().textContent, /pipeline is red or was not seen, when the merge has a conflict, or when the branch is no longer at 366b9ed\./);
  assert.deepEqual(c.buttons().slice(-3), ['Return it with a note…', 'Only push', 'Do all three']);
  await c.press('Do all three');
  assert.deepEqual([c.sent[0].decision, c.sent[0].values], ['continue', { title: 'Export', target: 'main', description: 'About.', then: ['mr', 'deploy'] }]);
  c.done();
  c = await cardOf(push(THEN), { deploy_to: 'test' });
  c.tick('Merge into test', false);
  assert.equal(c.buttons().at(-1), 'Do both');
  c.tick('Merge into test', true);
  c.tick('Create the merge request', false);
  assert.equal(cls(c.card(), 'ln-check').at(-1).children[0].disabled, true, 'no merge into the test branch without the merge request');
  assert.equal(walk(c.card()).filter(e => e.tagName === 'button').at(-1).disabled, true, 'nothing beyond the push is ticked');
  await c.press('Only push');
  assert.deepEqual([c.sent[0].decision, c.sent[0].values], ['continue', undefined]);
  c.done();
});

test('the merge request starts with the lead\'s words, also folded and also when they come later; what you wrote stays', async () => {
  const lead = returns({ verdict: 'continue', text: '', mr: { title: 'Totals', description: 'By the lead.' } });
  let c = await cardOf(push(THEN), { deploy_to: 'test' }, lead);
  assert.match(c.card().textContent, /Description · written by the lead/);
  await c.press('Do all three');
  assert.deepEqual(c.sent[0].values, { title: 'Totals', target: 'main', description: 'By the lead.', then: ['mr', 'deploy'] });
  c.done();
  let now;
  c = await cardOf(push(THEN), { deploy_to: 'test' }, () => now);
  const field = (name) => walk(c.card()).find(e => e.tagName === 'input' && e.attrs['aria-label'] === name);
  assert.equal(field('Title').value, 'Export');
  field('Into').value = 'develop'; field('Into').listeners.input();
  now = { ...lead, mr: { title: 'Totals', target: 'other' } };
  c.redraw();
  assert.deepEqual([field('Title').value, field('Into').value], ['Totals', 'develop']);
  for (const target of ['develop', 'third']) { now = { ...lead, mr: { target } }; c.redraw(); }   // also after it once proposed the same
  assert.equal(field('Into').value, 'develop');
  c.done();
});

test('the closing card says what cannot be agreed to and what is not checked; an older gate asks for the push as before', async () => {
  let c = await cardOf(push(null));
  assert.deepEqual([c.buttons().at(-1), cls(c.card(), 'ln-check').length], ['Push', 0]);
  c.done();
  c = await cardOf(push({ ci: false, mr: THEN.mr, deploy: { to: 'test', refused: 'test is protected', new: 0 } }), { deploy_to: 'test' });
  assert.match(c.card().textContent, /no pipeline is known in this repository: nothing checks the push first/);
  assert.match(c.card().textContent, /test is protected/);
  assert.equal(cls(c.card(), 'ln-check').at(-1).children[0].disabled, true);
  assert.equal(c.buttons().at(-1), 'Do both');
  c.done();
  c = await cardOf(push({ ...THEN, mr: null }), { deploy_to: 'test', mr: { iid: 7 } });
  await c.press('Do both');
  assert.deepEqual(c.sent[0].values.then, ['deploy'], 'a line that has its merge request');
  c.done();
});

test('a stop on the way says where and why, and a gate that is only being looked at asks nothing', async () => {
  const rail = [{ node: 'push', kind: 'fixed', label: 'Push', state: 'done' }, { node: 'ci', kind: 'fixed', label: 'Pipeline', state: 'done', status: 'success' }, { node: 'mr', kind: 'fixed', label: 'Merge request', state: 'done' }, { node: 'deploy', kind: 'fixed', label: 'Merge into the test branch', state: 'bad' }];
  let c = await cardOf({ gate: 'G8', can_finish: true, ctx: { ok: false, error: 'merge request !31 cannot be merged: conflict', held: 'the step before it did not finish: conflict' } }, { deploy_to: 'test', rail });
  assert.match(c.card().textContent, /The merge into test has a conflict.*stopped here/);
  assert.deepEqual(cls(c.card(), 'ln-step').map(x => x.className.replace('ln-step ', '')), ['done', 'done', 'done', 'bad']);
  assert.deepEqual(cls(c.card(), 'ln-step').map(x => cls(x, 'ln-meta')[0].textContent), ['done', 'pipeline success', 'done', 'failed']);
  assert.deepEqual(c.buttons().slice(-3), ['Finish without it', 'Try the merge again', 'Let the agent resolve it']);
  await c.press('Let the agent resolve it');
  assert.match(c.sent[0].note, /Do not merge or rebase test into this branch/);
  c.done();
  c = await cardOf({ gate: 'G7', evidence: null, passing: true });
  assert.deepEqual([c.buttons(), /You agreed to this at the push/.test(c.card().textContent)], [['⋯'], true]);
  c.done();
  c = await cardOf({ gate: 'G8', evidence: null, passing: true, polled: 1 });
  assert.match(c.card().textContent, /The pipeline of this commit runs once more/);
  c.done();
  assert.equal(L.railMeta({ node: 'G7', kind: 'gate', label: 'x', state: 'done', decision: 'continue', by: 'agreed', secs: 1 }, []), 'agreed to by you at the push · waited 1 s');
});

test('a brief is returned only with your words: the button opens the note first', async () => {
  const c = await cardOf({ gate: 'G1', evidence: EV({ text: '# Summary\nx\n' }) });
  assert.deepEqual(c.buttons().slice(-2), ['Return with a note…', 'Approve, start the work']);
  await c.press('Return with a note…');
  assert.deepEqual(c.sent, []);
  const back = walk(c.card()).find(e => e.tagName === 'button' && e.textContent === 'Return with the note');
  assert.equal(back.disabled, true);
  const area = walk(c.card()).find(e => e.tagName === 'textarea');
  area.value = 'Also the old feeds.'; area.listeners.input();
  await c.press('Return with the note');
  assert.deepEqual([c.sent[0].decision, c.sent[0].note], ['return', 'Also the old feeds.']);
  c.done();
});

test('no code of a gate stands on its card', async () => {
  for (const g of ['G1', 'G2', 'G3', 'G4', 'G5', 'G6', 'G7', 'G8']) {
    const c = await cardOf({ gate: g, ctx: g === 'G6' ? { ok: false } : {} }, { deploy_to: 'test' });
    assert.doesNotMatch(c.card().textContent, /\bG\d\b/, g);
    assert.ok(cls(c.card(), 'ln-foot').length && cls(c.card(), 'primary').length === 1, g);
    c.done();
  }
});

test('closing a finished line asks about the sessions that still run', async () => {
  const done = { ...base, id: 'l1', status: 'done', sessions: { writer: 'w', all: ['w', 'x'] }, lead_chat: [{ helper: 'h' }, { helper: 'h' }, {}] };
  assert.deepEqual(L.runningSessions(done, id => id === 'h').map(t => t.id), ['h']);
  assert.deepEqual(L.runningSessions(done, () => false), []);
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  assert.match(src, /onclick: \(\) => closeDialog\(run\) \}, 'Close'/);
  const calls = [];
  const v = L.createLines({ on: () => true, toast() {}, select() {}, hasSession: () => true, running: id => id === 'w', endSession: async () => {}, phase: () => 'waiting', modal: t => calls.push(t), closeModal() {}, openSettings() {}, changed() {} });
  const real = globalThis.fetch;
  globalThis.fetch = async (url, opts) => { if (opts?.method === 'POST') calls.push(String(url)); return new Response(JSON.stringify({ projects: [{ key: 'acme/shop', disabled_gates: [] }], conductor: [],
    lines: [{ ...done, rail: [{ node: 'implement', kind: 'agent', session: 'w', label: 'Implementation', state: 'done' }], lead_chat: [] }] }), { status: 200, headers: { 'content-type': 'application/json' } }); };
  v.sync({ projects: ['acme/shop'], open: 0, waiting: 0, shadow: false });
  v.show();
  await new Promise(r => setTimeout(r, 20));
  const x = walk(cls(v.el, 'ln-list')[0]).find(e => e.tagName === 'button' && cls(e, 'fi-x').length);
  x.listeners.click({ stopPropagation() {} });
  globalThis.fetch = real;
  assert.deepEqual(calls, ['Close the line'], 'the cross in the list asks as the button does');
  assert.match(readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8'), /\.ln-list \.ln-pills \{ flex-wrap: wrap; \}/);
});

test('a step whose agent works can be skipped or started anew, after a question', async () => {
  const seen = [];
  const run = { id: 'l1', project: 'acme/shop', title: 'A small fix', status: 'active', at: 'review', can_skip: true, can_again: true, created: 1, updated: 2, rounds: { fix: 0, ci: 0 }, loop: '',
    step: { node: 'review', kind: 'agent', label: 'Review by another agent' }, current: { session: 'r', blocked: false }, timeline: [], steps: [], gates: [], gate: null, strip: [], rail: [], sessions: {}, proposals: [], lead_chat: [] };
  const v = L.createLines({ on: () => true, toast: t => seen.push(t), select() {}, hasSession: () => true, running: () => true, phase: () => 'working',
    modal: (t, ...body) => seen.push([t, body]), closeModal() {}, openSettings() {}, changed() {}, startOpt: () => ({ label: '' }) });
  const real = globalThis.fetch;
  globalThis.fetch = async (url, opts) => { if (opts?.method === 'POST') seen.push([String(url), JSON.parse(opts.body)]); return new Response(JSON.stringify({ projects: [], conductor: [], lines: [run] }), { status: 200, headers: { 'content-type': 'application/json' } }); };
  v.sync({ projects: ['acme/shop'], open: 1, waiting: 0, shadow: false });
  v.show('l1');
  await new Promise(r => setTimeout(r, 20));
  const skip = walk(v.el).find(e => e.tagName === 'button' && e.textContent === 'Skip step');
  assert.ok(skip, 'the button stands in the head of the line, no gate is needed');
  skip.listeners.click();
  assert.equal(seen[0][0], 'Skip “Review by another agent”');
  assert.match(seen[0][1][0].textContent, /nobody did it/);
  walk(seen[0][1][1]).find(e => e.tagName === 'button' && e.textContent === 'Skip the step').listeners.click();
  await new Promise(r => setTimeout(r, 20));
  globalThis.fetch = real;
  assert.deepEqual(seen[1], ['/api/lines/l1/skip', { at: 'review' }]);
});

test('the words you read carry no inner numbers of the gates; the record of an older version neither', () => {
  assert.equal(L.noCodes('Gate G2 opened: Implementation done'), 'Gate opened: Implementation done');   // as linerun.py wrote it
  assert.equal(L.noCodes('You continued at G5 Push the branch, and agreed to the merge request'), 'You continued at Push the branch, and agreed to the merge request');
  // lines.py NODES: verify and G3 are both "Build and tests"
  assert.deepEqual([L.stepName({ kind: 'fixed', label: 'Build and tests' }), L.stepName({ kind: 'gate', label: 'Build and tests' })], ['Build and tests', 'Decision: Build and tests']);
  assert.equal(L.noCodes('Sheet G2 has a total'), 'Sheet G2 has a total');
});

test('the events of a line stand inside its steps, not as a second list beside them', async () => {
  const g = await cardOf({ gate: 'G5' }, { rail: [{ node: 'G3', kind: 'gate', label: 'Build and tests', state: 'done' }], timeline: [{ ts: 1, kind: 'gate', text: 'Gate G5 opened: Push the branch' }] });
  const folds = cls(g.el, 'ln-fold'), steps = folds.find(f => f.textContent.startsWith('Steps'));
  assert.deepEqual(folds.filter(f => !walk(steps).includes(f) || f === steps), [steps], 'one list');
  assert.match(steps.textContent, /Decision: Build and tests/);
  assert.match(cls(steps, 'ln-tl')[0].textContent, /Gate opened/);
  assert.doesNotMatch(steps.textContent, /G[1-8]/);
  g.done();
});

// a finished line whose branch got more commits: GET /api/lines/<id>/after as linelap.py answers it
const AFTER = { known: true, commits: 5, more: false, at: 100, subjects: ['Prices without VAT', 'Empty translation', 'c', 'd', 'e'], files: ['a.java', 'b.java'], file_count: 2, dirty: [], dirty_count: 0, unpushed: 2, in_test: false, can: true, why: '' };
async function afterOf(after, more = {}) {
  const run = { ...base, status: 'done', at: 'done', gate: null, rail: [], ...more }, asked = [], sent = [];
  const v = L.createLines({ on: () => true, phone: () => false, toast() {}, select() {}, hasSession: () => false, modal() {}, closeModal() {}, openSettings() {}, changed() {} });
  const real = globalThis.fetch;
  globalThis.fetch = async (url, opts) => {
    if (opts?.method === 'POST') sent.push(String(url)); else asked.push(String(url));
    return new Response(JSON.stringify(String(url).endsWith('/after') ? after : { ...LIST, lines: [run, { ...run, id: 'l9999999999' }] }), { status: 200, headers: { 'content-type': 'application/json' } });
  };
  v.sync({ projects: ['acme/shop'], open: 1, waiting: 1, shadow: false });
  v.show(run.id);
  await new Promise(r => setTimeout(r, 30));
  const box = () => cls(v.el, 'ln-after')[0];
  const press = async (text) => { const b = walk(box()).find(e => e.tagName === 'button' && e.textContent === text); assert.ok(b && !b.disabled, text); b.listeners.click({ stopPropagation() {} }); await new Promise(r => setTimeout(r, 30)); };
  return { box, press, asked, sent, done: () => { globalThis.fetch = real; v.hide(); } };
}

test('a finished line shows what came after its end and offers a review of that alone', async () => {
  const x = await afterOf(AFTER);
  assert.match(x.box().textContent, /5 commits, 2 files/);
  assert.match(x.box().textContent, /Prices without VAT · Empty translation · and 3 more/);
  assert.match(x.box().textContent, /NOT IN TEST2 of them not pushed either/);
  assert.equal(x.asked.filter(u => u.endsWith('/after')).length, 1, 'asked once, and only for the line on screen');
  await x.press('Show the changes');
  assert.match(x.box().textContent, /b\.java/);
  assert.deepEqual(x.sent, [], 'looking starts nothing');
  await x.press('Review these changes');
  assert.deepEqual(x.sent.map(u => u.replace(/^.*\/api/, '/api')), [`/api/lines/${base.id}/review`]);
  x.done();
});

test('nothing after the end: no block; not known or not committed is said and cannot be reviewed', async () => {
  let x = await afterOf({});
  assert.equal(x.box(), undefined);
  x.done();
  x = await afterOf({ known: false, can: false, why: 'the branch was rewritten after the line ended' });
  assert.match(x.box().textContent, /not known: the branch was rewritten/);
  assert.equal(walk(x.box()).some(e => e.tagName === 'button'), false);
  x.done();
  x = await afterOf({ ...AFTER, dirty: ['left.txt'], dirty_count: 1, can: false, why: 'commit or discard the uncommitted files first' });
  assert.match(x.box().textContent, /NOT COMMITTED1 file: left\.txt/);
  assert.equal(walk(x.box()).find(e => e.textContent === 'Review these changes').disabled, true);
  x.done();
  x = await afterOf(AFTER, { status: 'gate', at: 'G5', gate: { id: 'g9', gate: 'G5', opened: 1, ctx: {}, evidence: EV() } });
  assert.deepEqual([x.box(), x.asked.some(u => u.endsWith('/after'))], [undefined, false], 'a running line is not asked about');
  x.done();
});
