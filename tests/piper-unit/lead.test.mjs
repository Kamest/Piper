// Lead (module `lead`): led work in the queue, the words of a recommendation, and the view's requests.
import './_sandbox.mjs';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';

class Text { constructor(data) { this.data = data; } get textContent() { return this.data; } remove() { this.parent?.drop(this); } }
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.className = ''; this.dataset = {}; this.listeners = {}; this.value = ''; this.disabled = false; }
  append(...nodes) { for (const x of nodes.filter(n => n !== null && n !== undefined)) { const n = typeof x === 'string' ? new Text(x) : x; n.parent = this; this.children.push(n); } }
  drop(c) { this.children.splice(this.children.indexOf(c), 1); }
  remove() { this.parent?.drop(this); }
  setAttribute(k, v) { this.attrs[k] = v; if (k === 'disabled') this.disabled = true; }
  addEventListener(k, f) { this.listeners[k] = f; }
  get classList() { return { add: c => { this.className += ' ' + c; } }; }
  get firstChild() { return this.children[0] ?? null; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); }
  replaceChildren() { this.children = []; }
  contains() { return false; }
  querySelector() { return null; }
  focus() {}
  select() {}
  setSelectionRange() {}
  get textContent() { return this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this.children = [new Text(v)]; }
}
globalThis.HTMLElement = Element;
globalThis.HTMLTextAreaElement = class extends Element {};
globalThis.HTMLInputElement = class extends Element {};
globalThis.document = { createElement: tag => new Element(tag), createTextNode: text => new Text(text), activeElement: null };
const asked = [];
let answer = {};
globalThis.fetch = async (url, opts = {}) => { asked.push([opts.method ?? 'GET', String(url), opts.body ? JSON.parse(opts.body) : null]); return new Response(JSON.stringify(answer), { status: 200, headers: { 'content-type': 'application/json' } }); };
globalThis.location = { origin: 'http://127.0.0.1:1', protocol: 'http:', host: '127.0.0.1:1', hash: '', search: '' };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.sessionStorage = globalThis.localStorage;
globalThis.requestAnimationFrame = f => { f(); return 0; };

const D = '../../piper/web/dist/';
const { buildQueue, isTurn, leadsLine, pickGroups, laterSessions, matchesText, rowSummary, menuSession, sessionOrder } = await import(D + 'queue.js');
const M = await import(D + 'lead.js');
const { createLead } = await import(D + 'leadview.js');
const { createLineChat, createTalk, sentWord, sendPrepared } = await import(D + 'linechat.js');
const walk = n => [n, ...(n.children ?? []).flatMap(walk)];
const buttons = n => walk(n).filter(e => e.tagName === 'button');
const press = (n, text) => { const b = buttons(n).find(e => e.textContent === text); assert.ok(b, 'button ' + text); return b.listeners.click(); };
/** the buttons under a recommendation, in their order */
const cardButtons = n => walk(n).filter(e => /\bpbtns\b/.test(e.className)).flatMap(buttons).map(b => b.textContent);
const settle = () => new Promise(r => setTimeout(r, 10));

const NOW = 1_800_000_000;
const sess = (id, extra = {}) => ({ id, kind: 'project', project: 'acme/shop', path: '/p/shop', title: id, task: '', state: 'working', phase: '', detail: '',
  created: NOW - 3600, pid: 1, instance: null, blocks: [], attest: null, rc: null, origin: 'gui', claude_session: null, gitlab: [], profile: null,
  hidden: false, notice: '', claude_mode: 'session', task_sent: true, network: {}, watch: [], since: NOW - 60, ...extra });
const task = (kind, id, extra = {}) => ({ kind, id, title: id, state: 'working', session: id, since: NOW - 60, compactions: 0, sessions: [id], ...extra });
const advice = (extra = {}) => ({ id: 'a1', what: 'turn', kind: 'session', ref: 's1', title: 's1', gate: '', session: 's1', verdict: 'continue', text: 'Go on.', reason: 'Inside the task.', at: NOW - 30, ...extra });
const proj = (extra = {}) => ({ project: 'acme/shop', session: 'ld', state: 'waiting', paused: false, hold: '', tasks: [], advice: [], ...extra });
const input = (over = {}) => ({ sessions: [], actions: [], events: [], seen: 0, board: new Map(), unseen: new Set(), pins: new Set(), order: [], label: s => s, now: NOW, ...over });
const turn = sid => ({ key: 'w:' + sid, kind: 'action', level: 'waiting', source: 'session', title: sid, body: '', quote: null, subject: { type: 'session', key: sid, label: sid, session: sid }, since: NOW - 100, actions: [] });

test('led work stands once among the others and is marked; a lead that asks nothing has no row', () => {
  const sessions = [sess('ld', { kind: 'lead', state: 'waiting' }), sess('s1'), sess('w1', { origin: 'line' }), sess('free')];
  const lead = { projects: [proj({ tasks: [task('session', 's1', { compactions: 2 }), task('line', 'l1', { title: 'Add export', state: 'gate', at: 'G2', step: 'Scope', sessions: ['w1'], issue: 482, compactions: null })] }), proj({ project: 'acme/blog' })] };
  const q = buildQueue(input({ sessions, lead }));
  assert.deepEqual(q.needs, []);
  assert.deepEqual(q.running.map(x => x.title).sort(), ['Line · Add export', 'free', 's1']);
  const [line, s1, free] = ['Line · Add export', 's1', 'free'].map(t => q.running.find(x => x.title === t));
  assert.equal(rowSummary(line), 'Scope · waits for you');
  assert.deepEqual(line.chips.map(c => c.label), ['led', '#482'], 'compactions not known are not said as 0');
  assert.deepEqual(s1.chips.map(c => c.label).slice(0, 2), ['led', '2 compactions']);
  assert.ok(!free.chips.some(c => c.label === 'led'));
  assert.deepEqual(q.led.map(x => x.title), ['Lead · acme/shop', 'Lead · acme/blog'], 'a search still finds them');
  assert.equal(menuSession(q.led[0]), '');
  assert.equal(new Set(Object.values(q).flat().filter(x => x?.key).map(x => x.key)).size, 5);
  assert.deepEqual(sessionOrder(sessions, new Set(), []).map(s => s.id).sort(), ['free', 's1', 'w1'], 'led sessions keep their ⌘1–9');
  assert.deepEqual(laterSessions(sessions, new Set(['ld'])), []);
});

test('what waits for you is in Your turn once and says what the lead recommends', () => {
  const lead = { projects: [proj({ tasks: [task('session', 's1', { state: 'waiting' }), task('session', 's2', { state: 'exited' }), task('line', 'l2', { state: 'done' })], advice: [advice()] })] };
  const q = buildQueue(input({ sessions: [sess('s1', { state: 'waiting' }), sess('s2', { state: 'exited', pid: null })], actions: [turn('s1')], lead }));
  assert.deepEqual(q.needs.map(x => [x.session, x.chips[0].label]), [['s1', 'lead: continue']]);
  assert.deepEqual(q.running, []);
  assert.deepEqual(q.ended.map(x => x.session), ['s2']);
});

test('a lead has a row only while it needs you: it asks (Your turn) or could not start (Blocked); paused never', () => {
  const lead = { projects: [proj({ project: 'a/asks', needs: 1 }), proj({ project: 'a/perm', asks: true }), proj({ project: 'a/bad', state: 'error' }), proj({ project: 'a/off', needs: 1, paused: true }), proj({ project: 'a/idle', advice: [advice()] })] };
  const q = buildQueue(input({ lead }));
  assert.deepEqual(q.needs.map(x => [x.project, isTurn(x), x.led.kind]), [['a/asks', true, 'lead'], ['a/perm', true, 'lead'], ['a/bad', false, 'lead']]);
  assert.match(rowSummary(q.needs[0]), /^asks you something/);
  assert.equal(leadsLine(lead.projects), '5 leads · 1 recommendation · 1 paused');
  assert.equal(leadsLine([proj()]), '1 lead');
});

test('a picker groups sessions as the overview: what waits, yours with the project, the steps of a line, the leads last', () => {
  const sessions = [sess('ld', { kind: 'lead', title: 'Lead · shop' }), sess('w1', { title: 'Build · Add export' }), sess('s1'), sess('r1'), sess('s2')];
  const lines = [task('line', 'l1', { title: 'Add export', sessions: ['w1', 'r1'], labels: { w1: 'Build' } })];
  const flat = g => g.map(x => [x.title, x.rows.map(r => [r.name, r.note])]);
  assert.deepEqual(flat(pickGroups(sessions, lines, new Set(['s2', 'r1']))), [['Waits for you', [['r1', 'acme/shop'], ['s2', 'acme/shop']]], ['Sessions', [['s1', 'acme/shop']]],
    ['Line · Add export', [['Build', '']]], ['Leads', [['Lead · shop', 'acme/shop']]]]);
  assert.deepEqual(pickGroups(sessions, lines, new Set()).flatMap(g => g.rows).length, sessions.length, 'nobody is lost');
  assert.deepEqual(flat(pickGroups([sess('s1')], [], new Set())), [['Sessions', [['s1', 'acme/shop']]]]);
  const main = readFileSync(new URL('../../piper/web/src/main.ts', import.meta.url), 'utf8');
  assert.equal(main.match(/= sessionPicks\(/g).length, 2, '+ Add pane and Choose panes… use the same groups');
  assert.match(main, /return keepOn\(\[\.\.\.sessions, \.\.\.actions, \.\.\.goTo, \.\.\.leads, \.\.\.ended\], on\)/);
});

test('an open line is one row, wherever it stands, and its sessions are under it', () => {
  const sessions = [sess('w1', { origin: 'line', state: 'waiting' }), sess('r1', { origin: 'line' }), sess('a1', { origin: 'line', state: 'exited', pid: null }), sess('free')];
  const line = (over = {}) => ({ ...task('line', 'l1', { title: 'Add export', state: 'active', at: 'review', step: 'Review by another agent', session: 'r1', sessions: ['a1', 'w1', 'r1'], issue: 482 }),
    project: 'acme/shop', labels: { a1: 'Intake and analysis', w1: 'Implementation', r1: 'Review by another agent' }, ...over });
  const all = q => ['needs', 'new', 'led', 'running', 'later', 'ended'].flatMap(k => q[k].map(x => [k, x.title]));
  // the writer finished its turn long ago: that is no turn of yours, and nobody but the line lists its sessions
  let q = buildQueue(input({ sessions, actions: [turn('w1')], lines: [line()] }));
  assert.deepEqual(all(q), [['running', 'free'], ['running', 'Line · Add export']].sort((a, b) => q.running.findIndex(x => x.title === a[1]) - q.running.findIndex(x => x.title === b[1])));
  const row = q.running.find(x => x.line);
  assert.deepEqual(row.line.kids.map(k => [k.title, k.session, k.glyph]), [['Review by another agent', 'r1', 'run'], ['Implementation', 'w1', 'idle'], ['Intake and analysis', 'a1', 'off']]);
  assert.ok(matchesText(row, 'implementation'));
  assert.match(row.line.kids[1].status, /^turn finished /);   // the line goes on by itself: nobody waits for you there
  assert.deepEqual(row.chips.map(c => c.label), ['#482']);
  // led: marked, in the same one place
  const lead = { projects: [proj({ tasks: [line()] })] };
  q = buildQueue(input({ sessions, actions: [turn('w1')], lines: [line()], lead }));
  assert.deepEqual(all(q).filter(x => /Line/.test(x[1])), [['running', 'Line · Add export']]);
  assert.deepEqual(q.running.find(x => x.line).chips.map(c => c.label), ['led', '#482']);
  assert.equal(q.needs.length, 0);
  // at a gate: only among what waits for you
  const gate = { key: 'line:l1:g04', kind: 'action', level: 'confirm', source: 'line', title: 'Gate G4 · Review findings', body: 'x', quote: null, since: NOW - 60, subject: { type: 'line', key: 'l1', label: 'acme/shop', project: 'acme/shop' }, actions: [] };
  q = buildQueue(input({ sessions, actions: [turn('w1'), gate], lines: [line({ state: 'gate', at: 'G4', step: 'Review findings' })], lead }));
  assert.deepEqual(all(q).filter(x => /Line/.test(x[1])), [['needs', 'Line · Add export']]);
  assert.match(rowSummary(q.needs[0]), /^Review findings · waits for you · /);
  assert.equal(q.needs[0].line.kids.length, 3);
  // what an agent asks, and a line you took over, still reach you by the session
  const ask = { ...turn('w1'), key: 'question:w1:q1', body: 'Which one?' };
  assert.deepEqual(buildQueue(input({ sessions, actions: [ask], lines: [line()] })).needs.map(x => x.session), ['w1']);
  assert.deepEqual(buildQueue(input({ sessions, actions: [turn('w1')], lines: [line({ state: 'paused' })] })).needs.map(x => x.session), ['w1']);
  // over: its sessions are ordinary ones again
  assert.deepEqual(buildQueue(input({ sessions, actions: [turn('w1')], lines: [] })).needs.map(x => x.session), ['w1']);
});

test('without a lead nothing of it is in the queue', () => {
  const q = buildQueue(input({ sessions: [sess('s1')] }));
  assert.deepEqual([q.led, q.running.length], [[], 1]);
});

test('the same gate opened again is another moment: an old recommendation is not on its card', () => {
  const old = advice({ what: 'gate', kind: 'line', ref: 'l1', gate: 'G5', key: 'gate:l1:g05' });
  assert.deepEqual([M.atGate(old, 'l1', 'g05'), M.atGate(old, 'l1', 'g09'), M.atGate(old, 'l2', 'g05'), M.atGate(undefined, 'l1', 'g05')], [true, false, false, false]);
});

test('the words: compactions, outcomes, agreement, the lead row', () => {
  assert.deepEqual([0, 1, 2, null, undefined].map(M.compactionWord), ['0 compactions', '1 compaction', '2 compactions', 'compactions not known', 'compactions not known']);
  assert.equal(M.outcomeWord(advice({ outcome: 'stale' })), 'outdated before you decided');
  assert.equal(M.outcomeWord(advice({ outcome: 'different', decision: 'return' })), 'you returned it, not as recommended');
  assert.equal(M.outcomeWord(advice({ outcome: 'different', decision: 'different' })), 'you dismissed it');
  assert.equal(M.outcomeWord(advice({ outcome: 'same', decision: 'sent' })), 'you sent it');
  assert.equal(M.scoreWord({ same: 0, different: 0, judged: 0, asked: 1, stale: 2 }), '');
  assert.equal(M.scoreWord({ same: 9, different: 1, judged: 10, asked: 0, stale: 0 }), '9 of 10 as recommended');
  assert.equal(M.scoreWord({ same: 9, different: 1, judged: 10, asked: 0, stale: 0, held: 0, back: 0 }), '9 of 10 as recommended');
  assert.equal(M.scoreWord({ same: 9, different: 1, judged: 10, asked: 0, stale: 0, held: 4, back: 1 }), '4 of 5 held up');
  assert.match(M.scoreTitle({ same: 9, different: 1, judged: 10, asked: 0, stale: 0, held: 4, back: 1 }), /9 of 10 as recommended/);
  assert.match(M.outcomeWord(advice({ outcome: 'same', decision: 'continue', proved: 'back' })), /but the work came back$/);
  assert.match(M.outcomeWord(advice({ outcome: 'acted', proved: 'held' })), /it held up$/);
  assert.deepEqual([1, 2].map((needs) => proj({ needs })).map(p => [M.leadGlyph(p), M.leadSub(p).split(' · ')[0]]), [['wait', 'asks you something'], ['wait', 'asks you 2 things']]);
  assert.deepEqual([proj(), proj({ paused: true }), proj({ hold: 'the plan limit' }), proj({ state: 'error' })].map(p => [M.leadGlyph(p), M.leadSub(p)]),
    [['idle', 'leads nothing yet'], ['off', 'paused by you'], ['idle', 'rests: the plan limit'], ['stuck', 'leads nothing yet']]);
  assert.equal(M.leadOf({ projects: [proj()] }, 'acme/shop@wt').project, 'acme/shop');
  assert.equal(M.leadOf({ projects: [proj()] }, 'acme/shop2'), undefined);
});

test('the powers of a lead: the same ones as piperd knows, their words, and what Piper did by itself is said as such', () => {
  const py = readFileSync(new URL('../../piper/lead.py', import.meta.url), 'utf8');
  const names = [...py.match(/^POWERS = \(([^)]*)\)/m)[1].matchAll(/"([a-z]+)"/g)].map((m) => m[1]);
  assert.deepEqual(M.POWERS.map(([k]) => k), names);
  assert.ok(M.POWERS.every(([, label, help]) => label && help.length > 30));
  assert.equal(M.powersWord(proj()), '');
  assert.equal(M.powersWord(proj({ powers: ['return', 'continue'] })), 'by itself: next step, return');
  assert.equal(M.powersWord(proj({ powers: M.POWERS.map(([k]) => k) })), 'by itself: next step, return, fix, handover, new session, new line');
  assert.match(M.POWERS_HELP, /All off until you switch them on/);
  assert.match(M.POWERS_HELP, /the push, the merge request, the merge .* always stay yours/);
  assert.equal(M.outcomeWord(advice({ outcome: 'acted', decision: 'lead' })), 'carried out by Piper, without your click');
  const src = readFileSync(new URL('../../piper/web/src/lines.ts', import.meta.url), 'utf8');
  const dialog = src.slice(src.indexOf('function projectDialog'), src.indexOf('function draw(force'));
  assert.match(dialog, /if \(led && powers\.join\(\) !== had\.join\(\)\) await call\('POST', '\/api\/lead\/powers', \{ project: led\.project, powers \}\)/);   // saved with the dialog, only when changed
  assert.match(dialog, /led \? h\('div', \{ class: 'st-fieldgroup' \}, h\('h3', \{ class: 'sc-heading' \}, 'Lead'\)/);            // a project without a lead shows no such switches
  const view = readFileSync(new URL('../../piper/web/src/leadview.ts', import.meta.url), 'utf8');
  assert.match(view, /a\.left \? h\('div', \{ class: 'pctx mut' \}, `Piper did not carry this out by itself/);
  const chat = readFileSync(new URL('../../piper/web/src/linechat.ts', import.meta.url), 'utf8');
  assert.match(chat, /c\.act \? 'Piper sent it for the lead' : 'you sent it'/);
  assert.match(chat, /DONE WITHOUT YOU/);
});

test('the view: a session recommendation is judged or sent here, a gate is decided in the line, off asks nothing', async () => {
  let on = false;
  const opened = [];
  const v = createLead({ on: () => on, toast: t => opened.push('toast ' + t), select: id => opened.push(id), hasSession: () => true, openLine: id => opened.push('line ' + id), openSettings() {}, changed() {} });
  v.show('acme/shop');
  await settle();
  assert.deepEqual(asked, []);
  on = true;
  const gate = advice({ id: 'a2', what: 'gate', kind: 'line', ref: 'l1', title: 'Add export', gate: 'G2', verdict: 'return', text: 'The test is missing.' });
  answer = { projects: [proj({ tasks: [task('session', 's1', { state: 'waiting' })], advice: [advice(), gate], history: [advice({ id: 'a0', outcome: 'same', decision: 'same' })], score: { same: 1, different: 0, judged: 1, asked: 0, stale: 0 }, wakes: 3, wakes_max: 60, waiting: 0 })] };
  v.show('acme/shop');
  await settle();
  assert.match(v.el.textContent, /1 of 1 as recommended/);
  assert.match(v.el.textContent, /3 of 60 wake-ups today/);
  press(v.el, 'Decide at the gate');
  assert.deepEqual(opened, ['line l1']);
  asked.length = 0;
  press(v.el, 'Send');
  await settle();
  assert.deepEqual(asked[0].slice(1), ['/api/lead/advice', { project: 'acme/shop', id: 'a1', decision: 'same', send: true }]);
  press(v.el, 'Take out');
  await settle();
  assert.deepEqual(asked.find(a => a[1] === '/api/lead/member')[2], { project: 'acme/shop', kind: 'session', id: 's1', on: false });
  assert.equal(buttons(v.el).filter(b => ['Continue', 'Return'].includes(b.textContent)).length, 0, 'no gate is decided in the lead view');
});

test('what waits for you comes first, then what was done without you today with the text it wrote, then the conversation', async () => {
  const note = (id, extra) => ({ id, kind: 'note', state: 'done', text: '', at: NOW, answered: NOW, answer: id, line: 'l1', title: 'Add export', ...extra });
  answer = { projects: [proj({ talk: [note('talked'), note('asks you', { needs: true })], acts: [{ at: NOW - 10, line: 'l1', title: 'Add export', did: '', wrote: '', left: '2 attempts in a row did not get it done' },
    { at: NOW - 50, line: 'l1', title: 'Add export', did: 'the work went back with a note', wrote: 'The test is missing.', left: '' }] })] };
  const opened = [];
  const v = createLead({ on: () => true, toast() {}, select() {}, hasSession: () => false, openLine: id => opened.push(id), openSettings() {}, changed() {} });
  v.sync(answer);
  v.show('acme/shop');
  await settle();
  const text = v.el.textContent;
  const at = ['Needs you', 'asks you', 'Done without you · today 1', 'left to you', '2 attempts in a row', 'the work went back with a note', 'The test is missing.', 'Conversation', 'talked', 'Led work'].map(x => text.indexOf(x));
  assert.ok(at.every((x, i) => x >= 0 && (!i || x > at[i - 1])), String(at));
  assert.equal(text.split('asks you').length, 2, 'said once, not again in the conversation');
  press(walk(v.el).find(e => (e.className ?? '').includes('ld-acts')), 'Add export');
  assert.deepEqual(opened, ['l1']);
  v.hide();
});

test('a paused lead: the chat says why Send is off also while you type, and resumes it there', async () => {
  const lead = proj({ paused: true });
  const chat = createLineChat({ lead: () => lead, toast: t => assert.fail(t), open() {}, select() {}, phase: () => '', hasSession: () => true, openSettings() {}, reload: async () => { lead.paused = false; } });
  const run = { id: 'l1', project: 'acme/shop', lead_chat: [] };
  const note = () => walk(chat.field).find(e => /Send is off/.test(e.textContent) && /\brow\b/.test(e.className));
  const button = text => buttons(chat.field).find(b => b.textContent.startsWith(text));
  const input = walk(chat.field).find(e => e.tagName === 'textarea');
  chat.draw(run);
  input.value = 'What is left?';
  input.listeners.input();
  assert.equal(button('Send').disabled, true);
  assert.doesNotMatch(note().className, /hidden/);
  button('Have it checked').listeners.click();   // a check needs no lead
  assert.equal(button('Start the check').disabled, false);
  assert.match(note().className, /hidden/);
  button('Ask the lead').listeners.click();
  asked.length = 0;
  button('Resume the lead').listeners.click();
  await settle();
  assert.deepEqual(asked.map(a => a.slice(1)), [['/api/lead/pause', { project: 'acme/shop', on: false }]]);
  assert.match(note().className, /hidden/);
  assert.equal(button('Send').disabled, false);
  assert.equal(input.value, 'What is left?', 'your words stay and are not sent by themselves');
});

test('Verify this answer sends the answer it stands under, and a failed one is tried again with it', () => {
  const sent = [];
  const talk = createTalk({ hasSession: () => true, phase: () => '', open() {}, again: (...a) => sent.push(a), send: async () => true, redraw() {} });
  const draw = (c) => { const el = new Element('div'); el.append(...talk.entry({ id: 'q1', kind: 'ask', text: 'Is it on test?', at: 1, state: 'done', answer: 'Yes.', answered: 2, ...c }, proj())); return el; };
  const failed = { id: 'q2', state: 'failed', by: 'direct', about: 'q1', answer: 'No report.' };
  press(draw({}), 'Verify…');
  assert.deepEqual(sent, [], 'one click starts no session without a sandbox');
  assert.match(draw({}).textContent, /without a sandbox starts/);
  press(draw({}), 'Cancel');
  assert.doesNotMatch(draw({}).textContent, /without a sandbox starts/);
  press(draw({}), 'Verify…');
  press(draw({}), 'Start the check');
  press(draw(failed), 'Try again…');
  assert.equal(sent.length, 1);
  press(draw(failed), 'Start the check');
  assert.deepEqual(sent, [['Is it on test?', 'check', 'q1'], ['Is it on test?', 'check', 'q1']]);
  assert.match(draw({ id: 'q2', state: 'checking', by: 'direct', about: 'q1' }).textContent, /VERIFY THE ANSWER.*verifies the answer/);
  assert.equal(buttons(draw({ helper: 's9' })).filter(b => b.textContent === 'Verify…').length, 0, 'a check is not checked again');
});

test('who answers is chosen anew for every question: after a check the field asks the lead again', async () => {
  const chat = createLineChat({ lead: () => proj(), toast: t => assert.fail(t), open() {}, select() {}, phase: () => '', hasSession: () => true, openSettings() {}, reload: async () => {} });
  const button = text => buttons(chat.field).find(b => b.textContent === text);
  const input = walk(chat.field).find(e => e.tagName === 'textarea');
  const type = text => { input.value = text; input.listeners.input(); };
  chat.draw({ id: 'l1', project: 'acme/shop', lead_chat: [] });
  button('Have it checked').listeners.click();
  assert.match(chat.field.textContent, /without a sandbox starts/);
  type('Look at the issue');
  asked.length = 0;
  button('Start the check').listeners.click();
  await settle();
  type('And now?');
  input.listeners.keydown({ key: 'Enter', preventDefault() {} });
  await settle();
  assert.deepEqual(asked.map(a => [a[1], a[2].text]), [['/api/lead/check', 'Look at the issue'], ['/api/lead/ask', 'And now?']]);
});

test('a running check is stopped from its question; a finished one offers no Stop', () => {
  const stopped = [];
  const talk = createTalk({ hasSession: () => true, phase: () => 'working', open() {}, again() {}, stop: sid => stopped.push(sid), send: async () => true, redraw() {} });
  const draw = (c) => { const el = new Element('div'); el.append(...talk.entry({ id: 'q1', kind: 'ask', text: 'Look', at: 1, by: 'direct', helper: 's9', ...c }, proj())); return el; };
  press(draw({ state: 'checking' }), 'Stop');
  assert.deepEqual(stopped, ['s9']);
  assert.equal(buttons(draw({ state: 'done', answer: 'Yes.', answered: 2 })).filter(b => b.textContent === 'Stop').length, 0);
});

test('one question is one entry; what waits for you is a card with its three answers in one row', () => {
  const talk = createTalk({ hasSession: () => true, phase: () => '', open() {}, again() {}, send: async () => true, redraw() {} });
  const done = talk.entry({ id: 'q1', kind: 'ask', text: 'On test?', at: 1, state: 'done', said: 'I do not know, a session looks.', helper: 's9', answer: 'Yes.', answered: 2 }, proj());
  assert.equal(done.length, 1);
  assert.doesNotMatch(done[0].textContent, /do not know/, 'the word in between is gone once the answer is there');
  const [card] = talk.entry({ id: 'n1', kind: 'note', text: '', at: 1, state: 'done', answer: 'Run it again?', answered: 2, needs: true, send: 'Run it.', to: 's1' }, proj());
  assert.match(card.className, /needs/);
  const row = buttons(card).find(b => b.textContent === 'Send to the session').parent;
  assert.deepEqual(buttons(row).map(b => b.textContent), ['Send to the session', 'Edit', 'Leave it be']);
});

test('the fold of a long answer and Verify are two buttons, and <details> in an answer is a fold', () => {
  const talk = createTalk({ hasSession: () => true, phase: () => '', open() {}, again() {}, send: async () => true, redraw() {} });
  const el = new Element('div');
  el.append(...talk.entry({ id: 'q1', kind: 'ask', text: 'Write the comment', at: 1, state: 'done', answered: 2, answer: `Summary.\n\n<details>\n<summary>Technical detail</summary>\n\n${'Long. '.repeat(300)}\n\n</details>\n\nEnd.` }, proj()));
  assert.deepEqual(buttons(el).map(b => [b.textContent, b.className]), [['Show all', 'small'], ['Verify…', 'small ghost']]);
  const details = walk(el).filter(e => e.tagName === 'details');
  assert.equal(details.length, 1);
  assert.match(details[0].textContent, /^Technical detail/);
  assert.doesNotMatch(el.textContent, /<\/?(details|summary)>/);
});

test('under the sent words stands what became of them', () => {
  assert.match(sentWord({ back: null }, 'working'), /works on it/);
  assert.match(sentWord({ back: null }, 'attention'), /waits for you/);
  assert.match(sentWord({ back: 1 }, 'working'), /was done with it/);
  const talk = createTalk({ hasSession: () => true, phase: () => 'working', open() {}, send: async () => true, redraw() {} });
  const el = new Element('div');
  el.append(...talk.entry({ id: 'n1', kind: 'note', text: '', at: 1, state: 'done', answer: 'Post it?', answered: 2, send: 'Post the comment.', sent: 3, to: 's1' }, proj()));
  assert.match(el.textContent, /you sent it to the session.*Post the comment\..*works on it/);
});

test('words sent on your order say so; words that newer ones replaced cannot be sent any more', () => {
  const talk = createTalk({ hasSession: () => true, phase: () => '', open() {}, send: async () => true, redraw() {} });
  const draw = (c) => { const el = new Element('div'); el.append(...talk.entry({ id: 'n1', kind: 'note', text: '', at: 1, state: 'done', answer: 'Two.', answered: 2, send: 'Add a test.', ...c }, proj())); return el; };
  assert.match(draw({ act: 'order', sent: 3 }).textContent, /sent on your word to the session.*Add a test\./);
  assert.doesNotMatch(draw({ act: 'order', sent: 3 }).textContent, /WITHOUT YOU/);
  const old = draw({ old: true });
  assert.match(old.textContent, /replaced by newer wordsAdd a test\./);
  assert.equal(buttons(old).length, 0);
});

test('the lead\'s view scrolls on a narrow screen, so its card never covers the way out', () => {
  const css = readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8');
  const narrow = css.slice(css.indexOf('.ln-detail { padding: var(--s3); overflow-y: visible; }'));
  assert.match(narrow.slice(0, 400), /\.ld-view > \.ln-detail \{ overflow-y: auto; \}/);
});

test('refused for keys in the prompt: the card says why and sends once you say that it is empty', async () => {
  const v = createLead({ on: () => true, toast: t => assert.fail(t), select() {}, hasSession: () => true, openLine() {}, openSettings() {}, changed() {} });
  answer = { projects: [proj({ advice: [advice()] })] };
  v.show('acme/shop');
  await settle();
  const real = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => (opts.method === 'POST' ? (asked.push([opts.method, String(url), JSON.parse(opts.body)]),
    new Response(JSON.stringify({ error: 'keys were pressed', typed: true, confirmation: 'reviewed' }), { status: 409, headers: { 'content-type': 'application/json' } })) : real(url, opts));
  press(v.el, 'Send');
  await settle();
  globalThis.fetch = real;
  assert.match(v.el.textContent, /Nothing was sent\. If its prompt is empty/);
  asked.length = 0;
  press(v.el, 'It is empty, send');
  await settle();
  assert.deepEqual(asked[0][2], { project: 'acme/shop', id: 'a1', decision: 'same', send: true, empty: 'reviewed' });
});

test('a prepared message echoes only the confirmation on its own button and drops it on refusal', async () => {
  const project = 'acme/shop';
  const talk = createTalk({ hasSession: () => true, phase: () => '', open() {}, redraw() {},
    send: (id, text, empty) => sendPrepared(project, id, text, () => {}, empty) });
  const draw = id => {
    const el = new Element('div');
    el.append(...talk.entry({ id, kind: 'note', text: '', at: 1, state: 'done', answer: 'Ready?', send: 'Proceed.' }, proj()));
    return el;
  };
  const real = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, opts) => {
    requests.push(JSON.parse(opts.body));
    const body = requests.length === 1 ? { error: 'keys', typed: true, confirmation: 'first' } : { error: 'changed' };
    return new Response(JSON.stringify(body), { status: 409, headers: { 'content-type': 'application/json' } });
  };
  try {
    press(draw('n1'), 'Send to the session');
    await settle();
    assert.match(draw('n2').textContent, /Send to the session/);
    press(draw('n1'), 'It is empty, send');
    await settle();
    assert.match(draw('n1').textContent, /Send to the session/);
    assert.deepEqual(requests, [{ project, id: 'n1', text: 'Proceed.' }, { project, id: 'n1', text: 'Proceed.', empty: 'first' }]);
  } finally { globalThis.fetch = real; }
});

test('your question about a session goes with that session, and the answer opens it', async () => {
  const opened = [];
  const field = () => walk(v.el).find(e => e.className === 'ld-say');
  const v = createLead({ on: () => true, toast: t => assert.fail(t), select: sid => opened.push(sid), hasSession: () => true, openLine() {}, openSettings() {}, changed() {} });
  answer = { projects: [proj({ talk: [{ id: 'q1', kind: 'ask', session: 's9', line: '', title: 'Export', text: 'And?', at: 1, state: 'done', answer: 'It lacks a test.', answered: 2 }] })] };
  v.show('acme/shop');
  await settle();
  press(v.el, 'Export');
  assert.deepEqual(opened, ['s9']);
  v.about('s7', 'Import');
  assert.match(v.el.textContent, /About the session Import/);
  assert.equal(field().value, M.OPINION);
  asked.length = 0;
  field().listeners.keydown({ key: 'Enter', preventDefault() {} });
  await settle();
  assert.deepEqual(asked.filter(x => x[0] === 'POST').map(x => [x[1].replace(/^.*(?=\/api)/, ''), x[2]]), [['/api/lead/say', { project: 'acme/shop', text: M.OPINION, session: 's7' }]]);
  assert.doesNotMatch(v.el.textContent, /About the session/);   // the next message is about the project again
  v.about('s7', 'Import');
  press(v.el, 'About the project instead');
  assert.equal(field().value, '');
});

test('a question of the agent is answered in its session: the card opens it and offers no Send', async () => {
  const opened = [];
  const v = createLead({ on: () => true, toast: t => assert.fail(t), select: sid => opened.push(sid), hasSession: () => true, openLine() {}, openSettings() {}, changed() {} });
  answer = { projects: [proj({ advice: [advice({ what: 'question', verdict: 'answer', text: 'Choose B.' })] })] };
  v.show('acme/shop');
  await settle();
  assert.match(v.el.textContent, /nothing is sent from here/);
  assert.deepEqual(cardButtons(v.el), ['Dismiss', 'Answer in the session']);
  press(v.el, 'Answer in the session');
  assert.deepEqual(opened, ['s1']);
});

test('a recommendation without words for the session is closed or leads to the session, finished work is only closed', async () => {
  const opened = [];
  const v = createLead({ on: () => true, toast: t => assert.fail(t), select: sid => opened.push(sid), hasSession: () => true, openLine() {}, openSettings() {}, changed() {} });
  for (const [verdict, says, does] of [['done', /holds this work for finished/, ['Dismiss']], ['ask_user', /prepared no words for the session/, ['Dismiss', 'Open the session']]]) {
    answer = { projects: [proj({ advice: [advice({ verdict, text: '' })] })] };
    v.show('acme/shop');
    await settle();
    assert.match(v.el.textContent, says);
    assert.deepEqual(cardButtons(v.el), does);
    assert.equal(buttons(v.el).find(b => b.textContent === does.at(-1)).className, 'primary');
  }
  press(v.el, 'Open the session');
  assert.deepEqual(opened, ['s1']);
  // with words: the click that sends them leads
  answer = { projects: [proj({ advice: [advice({ verdict: 'ask_user', text: 'Yes, push it.' })] })] };
  v.show('acme/shop');
  await settle();
  assert.doesNotMatch(v.el.textContent, /prepared no words|for finished/);
  assert.equal(buttons(v.el).find(b => b.textContent === 'Send').className, 'primary');
  asked.length = 0;
  press(v.el, 'Send');
  await settle();
  assert.deepEqual(asked[0][2], { project: 'acme/shop', id: 'a1', decision: 'same', send: true });
});

test('the words on the card are yours to change: what you wrote goes, under its own name, and Dismiss sends nothing', async () => {
  const opened = [];
  const v = createLead({ on: () => true, toast: t => assert.fail(t), select: sid => opened.push(sid), hasSession: () => true, openLine() {}, openSettings() {}, changed() {} });
  answer = { projects: [proj({ advice: [advice({ key: 'turn:s1:1' })] })] };
  v.show('acme/shop');
  await settle();
  const field = () => walk(v.el).find(e => e.dataset?.edit === 'turn:s1:1');
  assert.equal(field().value, advice().text);
  assert.deepEqual(cardButtons(v.el), ['Dismiss', 'Send']);
  press(v.el, 's1');   // the name opens the session
  assert.deepEqual(opened, ['s1']);
  field().value = '  ';
  field().listeners.input();
  assert.equal(buttons(v.el).find(b => b.textContent === 'Send').disabled, true);
  field().value = 'Go on, but skip the test.';
  field().listeners.input();
  v.show('acme/shop');   // news draws the view again: your words stay
  await settle();
  assert.equal(field().value, 'Go on, but skip the test.');
  asked.length = 0;
  press(v.el, 'Send');
  await settle();
  assert.deepEqual(asked[0][2], { project: 'acme/shop', id: 'a1', decision: 'edited', send: true, text: 'Go on, but skip the test.' });
  for (const [verdict, decision] of [['continue', 'different'], ['done', 'same']]) {
    answer = { projects: [proj({ advice: [advice({ verdict, text: verdict === 'done' ? '' : 'Go.' })] })] };
    v.show('acme/shop');
    await settle();
    asked.length = 0;
    press(v.el, 'Dismiss');
    await settle();
    assert.deepEqual(asked[0][2], { project: 'acme/shop', id: 'a1', decision });
  }
});

test('newer words of the lead never take the place of yours, and what cannot be seen is marked in the field', async () => {
  const v = createLead({ on: () => true, toast: t => assert.fail(t), select() {}, hasSession: () => true, openLine() {}, openSettings() {}, changed() {} });
  const field = () => walk(v.el).find(e => e.dataset?.edit === 'turn:s1:2');
  const show = async extra => { answer = { projects: [proj({ advice: [advice({ key: 'turn:s1:2', ...extra })] })] }; v.show('acme/shop'); await settle(); };
  await show();
  field().value = 'Mine.';
  field().listeners.input();
  await show({ id: 'a9', text: 'Newer.' });
  assert.equal(field().value, 'Mine.');
  assert.match(v.el.textContent, /The lead wrote newer words meanwhile/);
  asked.length = 0;
  press(v.el, 'Send');
  await settle();
  assert.deepEqual(asked[0][2], { project: 'acme/shop', id: 'a9', decision: 'edited', send: true, text: 'Mine.' });
  field().value = 'Mine.';
  field().listeners.input();
  await show({ id: 'b1', text: 'Newest.' });
  press(v.el, 'Use the lead’s');
  assert.equal(field().value, 'Newest.');
  await show({ id: 'b2', text: 're\u200bport.md' });
  assert.equal(field().value, 're[U+200B]port.md');
});

test('a recommended handover says that sending it starts a new session', async () => {
  const v = createLead({ on: () => true, toast: t => assert.fail(t), select() {}, hasSession: () => true, openLine() {}, openSettings() {}, changed() {} });
  answer = { projects: [proj({ advice: [advice({ verdict: 'handover', text: 'Hand the rest over.' })] })] };
  v.show('acme/shop');
  await settle();
  assert.match(v.el.textContent, /asks the session to start a new session/);
  assert.equal(buttons(v.el).filter(b => b.textContent === 'Send').length, 0);
  asked.length = 0;
  press(v.el, 'Send and hand over');
  await settle();
  assert.deepEqual(asked[0][2], { project: 'acme/shop', id: 'a1', decision: 'same', send: true });
});

test('how to try a line: the newer steps win, and a question for them is seen', () => {
  const lead = { text: 'by the lead', at: 50 };
  assert.deepEqual(M.tryOf({}), { text: '', by: '', at: 0, asked: false });
  assert.equal(M.tryOf({ howto: 'own', ended: 40 }).by, 'agent');
  assert.equal(M.tryOf({ howto: 'own', ended: 40, lead_howto: lead }).text, 'by the lead');
  assert.equal(M.tryOf({ howto: 'own', ended: 60, lead_howto: lead }).text, 'own', 'a later part of the line wrote its own');
  assert.equal(M.tryOf({ ended: 60, lead_howto: lead }).text, 'by the lead');
  assert.equal(M.tryOf({ lead_chat: [{ text: M.HOW, state: 'told' }] }).asked, true);
  assert.equal(readFileSync(new URL('../../piper/lead.py', import.meta.url), 'utf8').includes(`HOW = "${M.HOW}"`), true, 'both sides use the same words');
});
