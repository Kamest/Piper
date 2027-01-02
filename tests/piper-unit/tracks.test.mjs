// Tracks (module `tracks`): how the questions are grouped and worded, and what the view asks piperd for.
import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

class Text { constructor(data) { this.data = data; } get textContent() { return this.data; } remove() { this.parent?.drop(this); } }
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.className = ''; this.dataset = {}; this.listeners = {}; this.value = ''; this.disabled = false; this.style = { setProperty() {}, getPropertyValue: () => '' }; }
  append(...nodes) { for (const x of nodes.filter(n => n !== null && n !== '')) { const n = typeof x === 'string' ? new Text(x) : x; n.parent?.drop(n); n.parent = this; this.children.push(n); } }
  insertBefore(n) { this.append(n); }
  before() {}
  after() {}
  drop(c) {
    const at = this.children.indexOf(c);
    if (at >= 0) this.children.splice(at, 1);
    if (walk(c).includes(document.activeElement)) document.activeElement = document.body;
    c.parent = null;
  }
  remove() { this.parent?.drop(this); }
  setAttribute(k, v) { this.attrs[k] = v; if (k.startsWith('data-')) this.dataset[k.slice(5)] = v; if (k === 'disabled') this.disabled = true; }
  addEventListener(k, f) { this.listeners[k] = f; }
  get classList() {
    return { add: c => { this.className += ' ' + c; }, remove: c => { this.className = this.className.split(' ').filter(x => x !== c).join(' '); },
      contains: c => this.className.split(' ').includes(c), toggle: () => {} };
  }
  get firstChild() { return this.children[0] ?? null; }
  removeChild(c) { this.drop(c); }
  replaceChildren() { for (const c of [...this.children]) this.drop(c); }
  contains(n) { return walk(this).includes(n); }
  closest(sel) {
    for (let n = this; n; n = n.parent) if (sel === '[data-row]' && n.dataset?.row) return n;
    return null;
  }
  querySelectorAll(sel) {
    return walk(this).filter(e => sel === '[data-f]' ? e.dataset?.f : sel === '[data-row]' ? e.dataset?.row : sel === 'time[data-at]' && e.tagName === 'time');
  }
  querySelector(sel) { return walk(this).find(e => sel.startsWith('.') && e.classList?.contains(sel.slice(1))); }
  setSelectionRange(start, end, direction) {
    this.selectionStart = start; this.selectionEnd = end; this.selectionDirection = direction;
  }
  scrollIntoView() {}
  focus() { if (!this.disabled) document.activeElement = this; }
  get textContent() { return this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this.children = [new Text(v)]; }
}
const walk = n => [n, ...(n.children ?? []).flatMap(walk)];
globalThis.HTMLElement = Element;
globalThis.HTMLTextAreaElement = class extends Element {};
globalThis.HTMLInputElement = class extends Element {};
globalThis.document = { createElement: tag => tag === 'textarea' ? new HTMLTextAreaElement(tag) : new Element(tag),
  createElementNS: (_, tag) => new Element(tag), createTextNode: t => new Text(t), activeElement: null,
  documentElement: new Element('html'), addEventListener() {} };
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.addEventListener ??= () => {};
globalThis.location = { origin: 'http://127.0.0.1:1', protocol: 'http:', host: '127.0.0.1:1', hash: '', search: '' };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.sessionStorage = globalThis.localStorage;
document.body = new Element('body');
let respond;
const asked = [];
globalThis.fetch = async (url, init = {}) => {
  const u = new URL(String(url), location.origin), host = new Headers(init.headers).get('X-Piper-Environment') ?? '';
  const req = { method: init.method ?? 'GET', path: u.pathname + u.search, body: init.body ? JSON.parse(init.body) : null, host };
  asked.push(req);
  const out = await respond(req, u);
  return new Response(JSON.stringify(out?.status ? { error: out.error } : out), { status: out?.status ?? 200 });
};
const T = await import('../../piper/web/dist/tracks.js');
const { hosts, scoped, scopeState, projectHosts } = await import('../../piper/web/dist/environment.js');
const { canDismiss, createQueue } = await import('../../piper/web/dist/queue.js');
const flush = () => new Promise(resolve => setImmediate(resolve));
const at = min => new Date(Date.UTC(2026, 0, 1, 0, min)).toISOString();
const point = (id, more = {}) => ({ id, project: 'acme/shop', title: `Question ${id}`, context: 'Why it is asked.', kind: 'decision', track: '', session: 's1', by: 'agent', options: [],
  recommend: '', blocking: false, meanwhile: '', state: 'open', opened: at(1), changed: at(1), answers: [], later: false, ...more });
const task = (id, more) => point(id, { title: `Task ${id}`, kind: 'action', ...more });
const SCRIBE = (more = {}) => ({ day: '2026-01-01', on: true, calls: 1, daily: 200, error: '', at: 0, unread: 0, newest: 0, until: null, lifted: {}, ...more });
const session = (points, more = {}) => ({ session: 's1', title: 'Checkout', agent: 'claude', state: 'working', gone: false, moved: false, restorable: false,
  points, tracks: [], ...more });
const repo = (sessions, more = {}) => ({ repo: 'r1', project: 'acme/shop', sessions, ...more });
const listing = (groups, more = {}) => ({ groups, later: 0, damaged: 0, unreadable: 0, settings_error: false, scribe: SCRIBE(), ...more });
const list = (points, more) => listing([repo([session(points, more)])]);
const summary = (v, extra) => ({ v, open: 1, blocking: 0, skip: [], off: [], ...extra });
const source = (v, more) => ({ host: '', label: 'This computer', online: true, summary: summary(v), ...more });

function view(t, more = {}) {
  const toasts = [], opened = [], changed = [], store = new Map();
  let sources = [source('a')];
  const v = T.createTracks({ sources: () => sources, toast: msg => toasts.push(msg), open: sid => opened.push(sid), openSettings() {},
    status: state => ({ word: state, glyph: 'run', live: state === 'working' || state === 'ready' }),
    changed: host => changed.push(host), read: k => store.get(k) ?? null, write: (k, val) => store.set(k, val), ...more });
  t.after(() => v.hide());
  const f = name => walk(v.el).find(e => e.dataset?.f === name);
  return { v, f, toasts, opened, changed, text: () => v.el.textContent,
    rows: () => v.el.querySelectorAll('[data-row]').map(e => e.dataset.row),
    click(name) { const el = f(name); assert.ok(el, name); el.focus(); return el.listeners.click({ currentTarget: el }); },
    sync(next) { sources = next; v.sync(); },
    store };
}
const type = (box, text) => { box.value = text; box.listeners.input({ target: box }); };
const request = (method, path, body = null, host = '') => ({ method, path, body, host });
const GET = '/api/tracks?all=1';
const key = (id, r = 'r1', host = '') => `${host}:${r}:${id}`;
const row = id => `row:${key(id)}`;

test.beforeEach(() => {
  asked.length = 0;
  hosts.clear();
  document.activeElement = null;
  respond = () => listing([]);
});

test('the search uses browser-local times, with the date only for a different day', () => {
  const now = new Date(2026, 0, 1, 15).getTime();
  const s = SCRIBE({ error: 'plan', at: new Date(2026, 0, 1, 14, 20).getTime() / 1000, unread: 7,
    until: new Date(2026, 0, 1, 18).getTime() / 1000 });
  const plan = T.scribeWords(s, now);
  assert.match(plan.text, /^Since 14:20, 7 replies are unread\. Your Claude plan is at 90% or more\..* at 18:00\.$/);
  assert.deepEqual(plan.buttons.map(b => b.label), ['Read these 7 now', 'Continue anyway']);
  assert.match(plan.buttons[1].title, /using your Claude plan until 18:00/);
  const end = new Date(2026, 0, 2, 2);
  const limit = T.scribeWords({ ...s, error: 'limit', unread: 1, until: end.getTime() / 1000 }, now);
  assert.match(limit.text, /1 reply is unread\. The daily limit of 200 replies was reached/);
  assert.ok(limit.text.includes(`02:00 on ${end.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}`));
  assert.equal(limit.buttons[0].label, 'Read this reply now');
  assert.match(limit.buttons[1].title, /Go over the daily limit until 02:00/);
  const full = T.scribeWords({ ...s, error: 'full' }, now);
  assert.match(full.text, /Claude itself refuses requests until the plan resets at 18:00/);
  assert.deepEqual(full.buttons, []);
  assert.equal(T.scribeWords({ ...s, error: '' }, now).text, '');
  const off = T.scribeWords({ ...s, on: false, lifted: { plan: s.until } }, now);
  assert.deepEqual([off.heading, off.lifted, off.buttons], ['', '', []]);
  assert.match(off.text, /not looked for.*Settings › Tracks/);
  assert.equal(T.scribeWords({ ...s, error: '', lifted: { plan: s.until, limit: 1 } }, now).lifted,
    'The search goes on past 90% of your Claude plan until 18:00.');
});

test('a session has Tracks, the lead or neither, and only what is switched on is offered', () => {
  const t = { skip: ['acme/blog'], off: ['s2'] }, s = (id, more) => ({ id, project: 'acme/shop@fix', ...more });
  assert.deepEqual(T.trackUses(t, s('s1'), null), { now: 'tracks', uses: ['tracks', 'none'] });
  assert.deepEqual(T.trackUses(t, s('s2'), null), { now: 'none', uses: ['tracks', 'none'] });
  assert.deepEqual(T.trackUses(t, s('s1'), false), { now: 'tracks', uses: ['tracks', 'lead', 'none'] });
  assert.equal(T.trackUses(t, s('s2'), true).now, 'lead', 'the lead wins, as in piperd');
  for (const origin of ['line', 'lead']) for (const led of [null, false, true]) assert.equal(T.trackUses(t, s('s1', { origin }), led), null, 'guided work is not in Tracks');
  assert.equal(T.trackUses(t, { id: 's1', project: 'acme/blog@fix' }, false), null);
  for (const off of [null, undefined, { skip: null, off: [] }, {}]) assert.equal(T.trackUses(off, s('s1'), false), null);
});

test('all repositories, session order, work, remembered filter and oldest first', async t => {
  respond = () => listing([
    repo([session([point('q1', { opened: at(2) }), task('q2', { blocking: true, opened: at(3) })],
      { tracks: [{ title: 'Checkout patch' }, { title: 'Follow-up' }] })]),
    repo([session([point('q1', { opened: at(1) })], { title: 'Set up the handbook' })], { repo: 'r2', project: 'acme/docs' }),
  ]);
  const storage = new Map();
  const x = view(t, { read: k => storage.get(k) ?? null, write: (k, v) => storage.set(k, v) });
  x.v.show(); await flush();
  assert.deepEqual(x.rows(), [':r1:q2', ':r1:q1', ':r2:q1']);
  assert.match(x.text(), /Work: Checkout patch, Follow-up/);
  assert.match(x.text(), /All 3Questions 2To do 1/);
  x.click('filter:questions');
  x.click('oldest');
  assert.deepEqual(x.rows(), [':r2:q1', ':r1:q1']);
  assert.match(x.text(), /acme\/docs, Set up the handbook/);
  const next = view(t, { read: k => storage.get(k) ?? null });
  next.v.show(); await flush();
  assert.deepEqual(next.rows(), x.rows());
  assert.equal(next.f('oldest').attrs['aria-pressed'], 'true');
});

test('each delivery route and batch size has its own wording', () => {
  for (const [waits, when] of Object.entries({
    step: 'after its current step', turn: 'when it finishes this turn', prompt: 'as soon as its prompt is free',
    resume: 'when you resume the session', next: 'with the next message',
  })) {
    assert.equal(T.answerState(point('q1', { waits, waits_count: 1 })), 'Goes to the agent ' + when);
  }
  assert.equal(T.answerState(point('q1', { waits: 'next', waits_count: 2 })), 'Goes to the agent with the next message. Together with 1 other answer');
  assert.match(T.answerState(point('q1', { waits: 'step', waits_count: 3 })), /Together with 2 others$/);
  assert.equal(T.answerState(point('q1', { waits: 'gone' })), 'The agent is gone');
  assert.equal(T.answerState(point('q1', { state: 'delivered' })), 'The agent got it');
});

test("Done and Won't do fetch the list immediately, Undo stops at receipt and delivery refreshes without a version change", async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const a = task('q1', { blocking: true });
  let points = [a, task('q2')];
  respond = req => {
    if (req.path.endsWith('/settle')) {
      points = points.map(p => p.id === req.body.id ? { ...p, state: 'answered', settled: req.body.how, waits: 'step', waits_count: 2 } : p);
      return { id: req.body.id, state: 'answered', settled: req.body.how };
    }
    if (req.path.endsWith('/reopen')) { points = [a, task('q2')]; return { id: 'q1', state: 'open' }; }
    return list(points);
  };
  const x = view(t);
  x.v.show(); await flush();
  x.click('done::r1:q1'); await flush();
  assert.deepEqual(asked.slice(1), [request('POST', '/api/tracks/settle', { repo: 'r1', id: 'q1', how: 'done' }), request('GET', GET)]);
  assert.match(x.text(), /Done: Task q1UndoGoes to the agent after its current step. Together with 1 other answer/);
  assert.equal(document.activeElement, x.f('undo::r1:q1'));
  x.click('undo::r1:q1'); await flush();
  assert.deepEqual(asked.at(-2), request('POST', '/api/tracks/reopen', { repo: 'r1', id: 'q1', how: 'done' }));
  assert.ok(x.f('done::r1:q1'));
  x.click('decline::r1:q2'); await flush();
  assert.match(x.text(), /Won't do: Task q2/);
  points = [a];
  t.mock.timers.tick(900); await flush();
  assert.match(x.text(), /Won't do: Task q2The agent got it/);
  assert.equal(x.f('undo::r1:q2'), undefined);
  x.v.hide(); x.v.show(); await flush();
  assert.doesNotMatch(x.text(), /Task q2/);
});

test('a saved task with an unreadable list is only confirmed delivered after a successful read', async t => {
  let phase = 'open';
  respond = req => {
    if (req.path.endsWith('/settle')) { phase = 'unknown'; return { state: 'answered', settled: 'done' }; }
    if (phase === 'unknown') return { status: 500, error: 'boom' };
    return list(phase === 'open' ? [task('q1')] : []);
  };
  const x = view(t);
  x.v.show(); await flush();
  x.click('done::r1:q1'); await flush();
  assert.match(x.text(), /Done: Task q1Checking delivery/);
  assert.doesNotMatch(x.text(), /The agent got it/);
  phase = 'got'; x.v.sync(); await flush();
  assert.match(x.text(), /The agent got it/);
});

test('a refused Undo shows the host conflict, refreshes the row and has no retrying Undo', async t => {
  let phase = 'open';
  respond = req => {
    if (req.path.endsWith('/settle')) { phase = 'wait'; return { state: 'answered', settled: 'done' }; }
    if (req.path.endsWith('/reopen')) { phase = 'got'; return { status: 409, error: 'The agent already got the task update.' }; }
    return list(phase === 'open' ? [task('q1')] : phase === 'wait' ? [task('q1', { state: 'answered', settled: 'done', waits: 'prompt' })] : []);
  };
  const x = view(t);
  x.v.show(); await flush();
  x.click('done::r1:q1'); await flush();
  x.click('undo::r1:q1'); await flush();
  assert.match(x.toasts[0], /already got/);
  assert.match(x.text(), /The agent got it/);
  assert.equal(x.f('undo::r1:q1'), undefined);
});

test('refreshing a different settlement from another window removes Undo', async t => {
  const task0 = task('q1');
  let p = task0;
  respond = req => {
    if (req.method === 'POST') p = { ...task0, state: 'answered', settled: 'done', waits: 'next' };
    return req.method === 'POST' ? p : list([p]);
  };
  const x = view(t);
  x.v.show(); await flush();
  x.click('done::r1:q1'); await flush();
  assert.ok(x.f('undo::r1:q1'));
  p = { ...p, settled: 'declined' };
  x.sync([source('b')]); await flush();
  assert.match(x.text(), /Won't do: Task q1/);
  assert.equal(x.f('undo::r1:q1'), undefined);
});

test('excluding a project hides its draft even when the repository has another display project', async t => {
  const p = point('q1', { project: 'acme/docs', title: 'Docs question' });
  let points = [p, task('q2')];
  respond = () => list(points);
  const x = view(t);
  x.v.show(); await flush();
  x.click('answer::r1:q1');
  const box = x.f('text::r1:q1');
  type(box, 'A draft for Docs.');
  points = [task('q2')];
  x.sync([source('b', { summary: summary('b', { skip: ['acme/docs'] }) })]); await flush();
  assert.deepEqual(x.rows(), [':r1:q2']);
  assert.equal(x.f('text::r1:q1'), undefined);
  points = [p, task('q2')];
  x.sync([source('c')]); await flush();
  assert.equal(x.f('text::r1:q1').value, 'A draft for Docs.');
});

test('a scope change that hides a settlement does not report delivery', async t => {
  const p = task('q1', { project: 'acme/old-docs', title: 'Docs task' });
  let points = [p, task('q2')];
  let skip = [];
  respond = req => {
    if (req.method === 'POST') {
      points = [{ ...p, state: 'answered', settled: 'done', waits: 'next' }, task('q2')];
      return points[0];
    }
    return listing([repo([session(points)])], { skip });
  };
  const x = view(t);
  x.v.show(); await flush();
  x.click('done::r1:q1'); await flush();
  assert.match(x.text(), /Done: Docs task/);
  points = [task('q2')];
  skip = ['acme/docs'];
  x.sync([source('b')]); await flush();   // the list saw the exclusion before the state poll
  assert.deepEqual(x.rows(), [':r1:q2']);
  assert.doesNotMatch(x.text(), /Docs task|The agent got it/);
});

test('a slow task mutation leaves another answer editable', async t => {
  let release;
  const slow = new Promise(resolve => { release = resolve; });
  respond = req => req.method === 'POST' ? slow : list([task('q1'), point('q2')]);
  const x = view(t);
  x.v.show(); await flush();
  x.click('done::r1:q1');
  x.click('answer::r1:q2');
  const box = x.f('text::r1:q2');
  assert.equal(box.readOnly, false);
  type(box, 'While the other write waits.');
  release({ id: 'q1', state: 'answered', settled: 'done' });
  await flush();
  assert.equal(x.f('text::r1:q2').value, 'While the other write waits.');
});

test('Show answered uses the full count while rendering the bounded list', async t => {
  respond = () => listing([repo([session([point('q1', { state: 'resolved', answers: [{ text: 'Yes.' }] })])])], { over_total: 79 });
  const x = view(t);
  x.v.show(); await flush();
  assert.equal(x.f('answered').textContent, 'Show 79 answered');
  x.click('answered');
  assert.equal(walk(x.v.el).filter(e => e.tagName === 'li').length, 1);
});

test('Later uses browser midnight and hold, hides blocking rows and counts, and automatically refreshes on expiry', async t => {
  const now = new Date(2026, 0, 1, 18);
  assert.equal(T.tomorrow(now), new Date(2026, 0, 2).toISOString());
  const p = point('q1', { blocking: true }), q = task('q2');
  let points = [p, q];
  respond = req => {
    if (req.method === 'POST') {
      points = points.map(p0 => p0.id === req.body.id ? { ...p0, later: req.body.until !== 'none' } : p0);
      return { ok: true };
    }
    return list(points);
  };
  const x = view(t);
  x.v.show(); await flush();
  x.click('later::r1:q1');
  assert.equal(document.activeElement, x.f('tomorrow::r1:q1'));
  x.click('tomorrow::r1:q1'); await flush();
  assert.deepEqual(asked.at(-2).body, { repo: 'r1', id: 'q1', until: T.tomorrow() });
  assert.match(x.text(), /All 1Questions 0To do 1Later 1/);
  assert.equal(document.activeElement, x.f(row('q2')));
  assert.equal(T.blocks({ ...p, later: true }), false);
  x.click('later::r1:q2'); x.click('hold::r1:q2'); await flush();
  assert.equal(asked.at(-2).body.until, 'hold');
  x.click('later');
  x.click('back::r1:q2'); await flush();
  assert.equal(asked.at(-2).body.until, 'none');
  assert.deepEqual(x.rows(), [key('q1')]);
  points = [p, q];
  x.sync([source('expired')]); await flush();
  assert.match(x.text(), /Later 0/);
  assert.match(x.text(), /Nothing is put off/);
  x.click('later');
  assert.deepEqual(x.rows(), [key('q1'), key('q2')]);
});

test('an answer uses its option and text, reports waits and survives delivery under Show answered', async t => {
  const q = point('q1', { options: [{ id: 'a', text: 'EUR' }, { id: 'b', text: 'CZK' }], recommend: 'b' });
  let p = q;
  respond = req => {
    if (req.method === 'POST') {
      p = { ...q, state: 'answered', waits: 'resume', answers: [{ option: req.body.option, text: req.body.text }] };
      return { state: 'answered', id: p.id };
    }
    return list([p], { state: 'exited' });
  };
  const x = view(t);
  x.v.show(); await flush();
  assert.match(x.text(), /Not runningResume.*The agent gets your answers when you resume the session/);
  x.click('answer::r1:q1');
  const box = x.f('text::r1:q1');
  assert.equal(document.activeElement, box);
  x.click('opt::r1:q1:b'); type(box, 'add the code');
  let prevented = false;
  const enter = { key: 'Enter', ctrlKey: false, metaKey: false, preventDefault: () => { prevented = true; } };
  box.listeners.keydown(enter);
  assert.equal(prevented, false);
  box.listeners.keydown({ ...enter, ctrlKey: true }); await flush();
  assert.equal(prevented, true);
  assert.deepEqual(asked.slice(1), [request('POST', '/api/tracks/answer', { repo: 'r1', id: 'q1', text: 'add the code', option: 'b' }), request('GET', GET)]);
  assert.equal(T.answerText(p), 'CZK\nadd the code');
  assert.equal(T.answerText({ ...p, answers: [{ text: 'CZK', option: 'b' }] }), 'CZK');
  assert.match(x.text(), /Goes to the agent when you resume the session/);
  p = { ...p, state: 'resolved', waits: undefined };
  x.sync([source('resolved')]); await flush();
  assert.match(x.text(), /The agent got it/);
  assert.doesNotMatch(x.text(), /Show 1 answered/);
  x.v.hide(); x.v.show(); await flush();
  x.click('answered');
  assert.match(x.text(), /CZK\nadd the code/);
});

test('polls preserve the focused textarea, IME composition, caret and text after a close in another window', async t => {
  let items = [point('q1')], fail = false;
  respond = req => req.method === 'POST' && fail ? { status: 409, error: 'The question is closed' } : list(items);
  const x = view(t), second = view(t);
  x.v.show('r1:q1'); second.v.show(); await flush();
  const box = x.f('text::r1:q1');
  box.focus(); type(box, 'Keep this draft'); box.setSelectionRange(2, 6, 'backward'); box.scrollTop = 18;
  box.listeners.compositionstart();
  items.push(point('q2', { title: 'A new question' }));
  x.sync([source('two')]); await flush();
  assert.doesNotMatch(x.text(), /A new question/);
  box.listeners.compositionend();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.match(x.text(), /A new question/);
  assert.equal(document.activeElement, box);
  assert.deepEqual([box.value, box.selectionStart, box.selectionEnd, box.selectionDirection, box.scrollTop], ['Keep this draft', 2, 6, 'backward', 18]);
  second.sync([source('two')]); await flush();
  second.click(row('q1')); second.click('drop::r1:q1');
  items = [items[1]];
  await flush();
  fail = true;
  x.click('send::r1:q1'); await flush();
  assert.match(x.toasts[0], /The answer was not saved/);
  assert.match(x.text(), /closed while you were writing/);
  assert.equal(x.f('text::r1:q1').value, 'Keep this draft');
  assert.equal(second.f(row('q1')), undefined);
  x.click('forget::r1:q1');
  assert.equal(x.f(row('q1')), undefined);
  assert.equal(document.activeElement, x.f(row('q2')));
});

test('gone sessions use their recorded titles, cannot be answered, restore on their owner and discard only after confirming', async t => {
  const r = repo([
    session([point('q1'), task('q2', { by: 'scribe' }), task('q3', { later: true })], { gone: true, restorable: true, title: 'Archived checkout' }),
    session([point('q4', { session: 's2' })], { session: 's2', gone: true, title: 'Missing conversation' }),
  ]);
  const remote = { id: 'server', label: 'Test server', mode: 'service' };
  hosts.set(remote.id, { host: remote, online: true });
  respond = req => {
    if (req.path.endsWith('/discard')) {
      r.sessions.shift();
      return { discarded: ['q1', 'q2', 'q3'] };
    }
    if (req.path.endsWith('/resume')) return { status: 409, error: 'The worktree was deleted.' };
    return listing([r]);
  };
  const x = view(t, { sources: () => [source('remote', { host: remote.id, label: remote.label })] });
  x.v.show(); await flush();
  assert.match(x.text(), /acme\/shop · Test serverArchived checkoutNo longer in PiperRestore sessionDiscard all/);
  assert.match(x.text(), /Missing conversationNo longer in PiperDiscard all.*The agent is gone/);
  assert.match(x.text(), /Its conversation is no longer stored/);
  assert.equal(x.f('resume:server:r1:s2'), undefined);
  assert.equal(x.f('answer:server:r1:q1'), undefined);
  assert.equal(x.f('drop:server:r1:q1').textContent, 'Discard');
  x.click('row:server:r1:q2');
  assert.match(x.text(), /Not a task/);
  x.click('resume:server:r1:s1'); await flush();
  assert.deepEqual(asked.at(-2), request('POST', '/api/conversations/s1/resume', {}, 'server'));
  assert.match(x.toasts[0], /worktree was deleted/);
  x.click('discard:server:r1:s1');
  assert.equal(x.f('discard:server:r1:s1').textContent, 'Discard 3');
  assert.ok(!asked.some(a => a.path.endsWith('/discard')));
  x.click('discard:server:r1:s1'); await flush();
  assert.deepEqual(asked.at(-2), request('POST', '/api/tracks/discard', { repo: 'r1', session: 's1' }, 'server'));
  assert.deepEqual(x.rows(), ['server:r1:q4']);
});

test('a failed, unsupported or offline server does not block the rest and is not polled in a loop', async t => {
  const old = source('a', { host: 'older', label: 'Older server' }), offline = source('a', { host: 'off', label: 'Offline server', online: false });
  let release;
  const slow = new Promise(resolve => { release = resolve; });
  respond = req => req.host === old.host ? slow : list([task('q1')]);
  const x = view(t);
  x.sync([source('a'), old, offline]); x.v.show(); await flush();
  assert.ok(x.f('done::r1:q1'));
  assert.ok(!asked.some(a => a.host === 'off'));
  release({ status: 404, error: 'not found' }); await flush();
  assert.match(x.text(), /Offline server · Server unavailable/);
  assert.match(x.text(), /Older server · Tracks is unavailable/);
  assert.ok(x.f('done::r1:q1'));
  x.sync([source('b'), { ...old, summary: summary('b') }, offline]); await flush();
  assert.equal(asked.filter(a => a.host === 'older').length, 1);
  assert.equal(asked.filter(a => !a.host).length, 2);
});

test('the pane reads only the active session and gives each kind its own card', async t => {
  const owner = { id: 'server', label: 'Test server', mode: 'service' };
  hosts.set(owner.id, { host: owner, online: true });
  let release;
  const slow = new Promise(resolve => { release = resolve; });
  const local = list([task('q1', { title: 'Local task' }), point('q2'), task('q3', { later: true })],
    { tracks: [{ title: 'Open export' }] });
  respond = req => req.host ? slow : local;
  const x = view(t, { beside: true, sources: () => [source('a'), source('r', { host: owner.id, label: owner.label })] });
  const sid = scoped(owner.id, 'session', 's1');
  x.v.showSession(sid); x.v.showSession('s1'); await flush();
  assert.deepEqual(asked, [request('GET', GET + '&session=s1', null, owner.id), request('GET', GET + '&session=s1')]);
  release(list([point('q1', { title: 'Remote question' })])); await flush();
  assert.match(x.text(), /To doLocal task/);
  assert.doesNotMatch(x.text(), /Remote question/);
  assert.match(x.text(), /Work: Open export/);
  assert.doesNotMatch(x.text(), /Checkout|Open conversation/);
  assert.equal(walk(x.v.el).filter(e => e.className === 'tk-kind-group').length, 3);
  x.v.showSession(sid); await flush();
  assert.match(x.text(), /Questions\?Remote question/);
  assert.doesNotMatch(x.text(), /Local task/);
  assert.equal(x.f('all-projects'), undefined);
  x.v.hide(); x.v.sync();
  assert.equal(asked.length, 3);
});

test('an ended session keeps its Resume header beside the session', async t => {
  respond = () => list([point('q1')], { state: 'exited' });
  const x = view(t, { beside: true });
  x.v.showSession('s1'); await flush();
  assert.match(x.text(), /CheckoutNot runningResume/);
});

test('a moved session shows Discard beside the session without a resume or lost transcript message', async t => {
  respond = () => list([point('q1'), task('q2')], { moved: true, gone: true, restorable: true, state: 'exited' });
  const x = view(t, { beside: true });
  x.v.showSession('s1'); await flush();
  assert.match(x.text(), /CheckoutMoved to another computerDiscard all/);
  assert.doesNotMatch(x.text(), /Restore session|Resume|no longer stored/);
  assert.ok(x.f('drop::r1:q1'));
  assert.ok(x.f('done::r1:q2'));
  const name = x.v.el.querySelector('.tk-session-name');
  assert.equal(name.firstChild.className, 'st gone');
  assert.equal(name.children[1].textContent, 'Checkout');
});

test('remote list failures retry at increasing intervals despite an unchanged summary version', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'] });
  const owner = { id: 'server', label: 'Test server', mode: 'service' };
  hosts.set(owner.id, { host: owner, online: true });
  const remote = v => source(v, { host: owner.id, label: owner.label });
  let phase = 'later';
  respond = () => phase === 'error' ? { status: 502, error: 'unavailable' } : list([task('q1', { later: phase === 'later' })]);
  const x = view(t);
  x.sync([remote('initial')]); x.v.show(); await flush();
  assert.deepEqual(x.rows(), []);
  phase = 'error';
  x.sync([remote('expired')]); await flush();
  assert.match(x.text(), /Test server · Tracks could not be read/);
  for (const delay of [1000, 2000, 4000, 8000, 16000, 32000, 60000, 60000]) {
    const before = asked.length;
    x.sync([remote('expired')]);
    t.mock.timers.tick(delay - 1); await flush();
    assert.equal(asked.length, before);
    if (delay === 60000 && before === 9) phase = 'returned';
    t.mock.timers.tick(1); await flush();
    assert.equal(asked.length, before + 1);
  }
  assert.deepEqual(x.rows(), ['server:r1:q1']);
  assert.doesNotMatch(x.text(), /could not be read/);
});

test('a remote Needs you task is scoped, opens correctly and settles on the owner even with duplicate local ids', async t => {
  const host = { id: 'server', label: 'Test server', mode: 'service' };
  const state = { sessions: [], projects: [], pending: [], queue: { actions: [{ key: 'track:r1:q1', source: 'track',
    subject: { type: 'track', key: 'r1:q1', label: 'Checkout' }, actions: [{ op: 'track', label: 'Done', args: { repo: 'r1', point: 'q1', how: 'done' } }] }] } };
  const snapshot = scopeState(host.id, state);
  hosts.set(host.id, { host, online: true, snapshot });
  const [action] = projectHosts({ ...state, queue: { actions: [] } }).queue.actions;
  const remote = task('q1', { title: 'Remote task' });
  let points = [remote];
  respond = req => {
    if (req.method === 'POST') { points = [{ ...remote, state: 'answered', settled: 'done', waits: 'next' }]; return { state: 'answered', settled: 'done' }; }
    return req.host ? list(points) : list([task('q1', { title: 'Local task' })]);
  };
  const x = view(t, { sources: () => [source('a'), source('a', { host: host.id, label: host.label })] });
  x.v.show(action.subject.key); await flush();
  assert.equal(x.f('row:server:r1:q1').attrs['aria-expanded'], 'true');
  await x.v.settle(action.subject.key, action.actions[0].args.how);
  assert.deepEqual(asked.slice(-2), [request('POST', '/api/tracks/settle', { repo: 'r1', id: 'q1', how: 'done' }, host.id), request('GET', GET, null, host.id)]);
  assert.match(x.text(), /Done: Remote task/);
  assert.ok(x.f('done::r1:q1'));
  assert.equal(canDismiss({ action }, true), false);
  hosts.get(host.id).online = false;
  assert.deepEqual(projectHosts({ ...state, queue: { actions: [] } }).queue.actions, []);
});

test('Needs you identifies the task owner and keeps a visible Dismiss for the search notice', t => {
  const host = { id: 'server', label: 'Test server', mode: 'service' };
  hosts.set(host.id, { host, online: true });
  const actions = [
    { key: 'track-search:1', source: 'track', level: 'waiting', title: 'Unread replies', body: 'Search awaits',
      subject: { type: 'track', key: '', label: 'Tracks' }, actions: [{ op: 'track', label: 'Open Tracks', args: {} }] },
    { key: scoped(host.id, 'action', 'track:r1:q1'), source: 'track', level: 'blocked', title: 'Merge the patch', body: 'Checkout',
      subject: { type: 'track', key: scoped(host.id, 'action', 'r1:q1') }, actions: [{ op: 'track', label: 'Done', args: { how: 'done' } }] },
  ];
  const dismissed = [];
  t.mock.method(globalThis, 'setInterval', () => 0);
  globalThis.window = globalThis;
  t.after(() => { delete globalThis.window; });
  const q = createQueue({ input: () => ({ sessions: [], actions, board: new Map(), events: [], order: [] }),
    feedOn: () => false, selected: () => false, muted: () => [], dismissed: () => 0, legacy: () => false,
    dismiss: it => dismissed.push(it.action.key), track() {} });
  q.render();
  assert.equal(q.el.querySelector('.qi-host').textContent, 'Test server · ');
  assert.equal(q.el.querySelector('.qi-track-settle').textContent, 'Done');
  const button = walk(q.el).find(e => e.tagName === 'button' && e.textContent === 'Dismiss e');
  assert.ok(button);
  button.listeners.click({ stopPropagation() {} });
  assert.deepEqual(dismissed, ['track-search:1']);
});

test('read, retry, continue and rest send their search controls to the host', async t => {
  const now = Date.now() / 1000, until = now + 3600;
  const stopped = SCRIBE({ error: 'plan', at: now - 60, unread: 7, newest: now, until });
  let s = stopped;
  respond = req => req.method === 'POST'
    ? { scribe: s = req.body.do === 'go' ? SCRIBE({ lifted: { plan: until } }) : SCRIBE() }
    : listing([], { scribe: s });
  const x = view(t);
  x.v.show(); await flush();
  await x.click('search::go');
  assert.match(x.text(), /The search goes on past 90%/);
  assert.equal(document.activeElement, x.f('search::rest'));
  await x.click('search::rest');
  s = stopped; x.sync([source('read')]); await flush(); await x.click('search::read');
  s = SCRIBE({ error: 'could not read reply', unread: 1, at: now }); x.sync([source('retry')]); await flush(); await x.click('search::retry');
  assert.deepEqual(asked.filter(a => a.method === 'POST').map(a => a.body), [
    { do: 'go', why: 'plan', until }, { do: 'rest' }, { do: 'read', newest: now }, { do: 'retry' },
  ]);
});

test('a local list error retries on sync without reporting that the requested question closed', async t => {
  let fail = true;
  respond = () => fail ? { status: 500, error: 'boom' } : list([point('q1')]);
  const x = view(t);
  x.v.show('r1:q1'); await flush();
  assert.match(x.text(), /Tracks could not be read: boom/);
  assert.deepEqual(x.toasts, []);
  fail = false;
  x.v.sync(); await flush();
  assert.equal(x.f(row('q1')).attrs['aria-expanded'], 'true');
  x.v.sync(); await flush();
  assert.equal(asked.length, 2);
});

test('settings and log warnings are visible, and the module off sends no request', async t => {
  const x = view(t, { sources: () => [] });
  x.v.show(); await flush();
  assert.equal(asked.length, 0);
  respond = () => listing([], { settings_error: true, damaged: 1, unreadable: 2 });
  const y = view(t);
  y.v.show(); await flush();
  assert.match(y.text(), /settings of Tracks cannot be read/);
  assert.match(y.text(), /1 line of the log cannot be read/);
  assert.match(y.text(), /log of 2 projects cannot be read/);
  assert.doesNotMatch(y.text(), /Nothing is open/);
});

test('pane eligibility honours left-out projects and the caption uses raw session counts', () => {
  const s = summary('a', { skip: ['acme/docs'], sessions: { s1: [1, 2], s2: [2, 0], s3: [0, 1] } });
  assert.equal(T.tracksPaneAllowed(s, 'acme/shop@change'), true);
  assert.equal(T.tracksPaneAllowed(s, 'acme/docs@change'), false);
  assert.equal(T.tracksPaneAllowed(s, ''), false);
  assert.equal(T.tracksPaneAllowed(null, 'acme/shop'), false);
  assert.equal(T.tracksCaption(s, 's1'), '1 question, 2 to do');
  assert.equal(T.tracksCaption(s, 's2'), '2 questions');
  assert.equal(T.tracksCaption(s, 's3'), '1 to do');
  assert.equal(T.tracksCaption(s, 's4'), '');
});

test('Needs you offers task buttons and polls without changes still reach Tracks', () => {
  const src = file => readFileSync(new URL(`../../piper/web/src/${file}.ts`, import.meta.url), 'utf8');
  assert.match(src('queue'), /deps.track\?\.\(a.subject.key, how\)/);
  assert.match(src('feed'), /op.op === 'track' && \(op.args.how === 'done' \|\| op.args.how === 'declined'\)\) deps.openTrack\?\.\(a.subject.key, op.args.how\)/);
  assert.match(src('main'), /else \{\s*tracksView.sync\(\);\s*tracksSide.sync\(\);/);
});

test('Tracks puts All projects before the pane tools and uses the same inset for all rows', () => {
  const main = readFileSync(new URL('../../piper/web/src/main.ts', import.meta.url), 'utf8');
  const css = readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8');
  const title = main.slice(main.indexOf('} else if (kind === \'tracks\')'), main.indexOf('el.append(h(\'span\', { class: \'pane-tools\' }'));
  assert.match(title, /Tracks.*follows the active session.*All projects/s);
  assert.doesNotMatch(css, /\.tk-row\.block\s*\{[^}]*border-inline-start/);
  assert.match(css, /\.qi-ops \.qi-track-settle\s*\{ min-width: 44px; min-height: 44px;/);
});
