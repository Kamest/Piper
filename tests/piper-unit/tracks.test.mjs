// Tracks (module `tracks`): how the questions are grouped and worded, and what the view asks piperd for.
import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

class Text { constructor(data) { this.data = data; } get textContent() { return this.data; } remove() { this.parent?.drop(this); } }
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.className = ''; this.dataset = {}; this.listeners = {}; this.value = ''; this.disabled = false; this.style = { setProperty() {}, getPropertyValue: () => '' }; }
  append(...nodes) { for (const x of nodes.filter(n => n !== null && n !== '')) { const n = typeof x === 'string' ? new Text(x) : x; n.parent?.drop(n); n.parent = this; this.children.push(n); } }
  insertBefore(n) { this.append(n); }
  before() {}
  after() {}
  drop(c) { const at = this.children.indexOf(c); if (at >= 0) this.children.splice(at, 1); c.parent = null; }
  remove() { this.parent?.drop(this); }
  setAttribute(k, v) { this.attrs[k] = v; if (k.startsWith('data-')) this.dataset[k.slice(5)] = v; if (k === 'disabled') this.disabled = true; }
  addEventListener(k, f) { this.listeners[k] = f; }
  get classList() { return { add: c => { this.className += ' ' + c; }, toggle: () => {} }; }
  get firstChild() { return this.children[0] ?? null; }
  removeChild(c) { this.drop(c); }
  replaceChildren() { for (const c of [...this.children]) this.drop(c); }
  contains(n) { return walk(this).includes(n); }
  querySelector() { return null; }
  querySelectorAll(sel) { return walk(this).filter(e => sel === '[data-f]' ? e.dataset?.f : sel === 'time[data-at]' ? e.tagName === 'time' : false); }
  getBoundingClientRect() { return { width: 0, height: 0 }; }
  setSelectionRange() {}
  scrollIntoView() {}
  focus() { document.activeElement = this; }
  get textContent() { return this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this.children = [new Text(v)]; }
}
const walk = n => [n, ...(n.children ?? []).flatMap(walk)];
globalThis.HTMLElement = Element;
globalThis.HTMLTextAreaElement = class extends Element {};
globalThis.HTMLInputElement = class extends Element {};
globalThis.document = { createElement: tag => tag === 'textarea' ? new HTMLTextAreaElement(tag) : new Element(tag), createTextNode: t => new Text(t), activeElement: null, documentElement: new Element('html'), addEventListener() {} };
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.addEventListener ??= () => {};
globalThis.location = { origin: 'http://127.0.0.1:1', protocol: 'http:', host: '127.0.0.1:1', hash: '', search: '' };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.sessionStorage = globalThis.localStorage;
let list, refuse = 0;
const asked = [];
globalThis.fetch = async (url, init = {}) => {
  asked.push([init.method ?? 'GET', String(url).replace('http://127.0.0.1:1', ''), init.body ? JSON.parse(init.body) : null]);
  const bad = refuse && init.method === 'POST';
  return new Response(JSON.stringify(bad ? { error: 'The question is closed' } : init.method === 'POST' ? { ok: true } : list), { status: bad ? refuse : 200, headers: { 'content-type': 'application/json' } });
};
const T = await import('../../piper/web/dist/tracks.js');
const { canDismiss } = await import('../../piper/web/dist/queue.js');
const later = () => new Promise(r => setTimeout(r, 20));
const at = min => new Date(Date.UTC(2026, 0, 1, 0, min)).toISOString().replace('.000', '');
const point = (id, more = {}) => ({ id, title: `Question ${id}`, context: 'Why it is asked.', kind: 'decision', track: '', session: 's1', by: 'agent', options: [], recommend: '',
  blocking: false, meanwhile: '', state: 'open', opened: at(1), changed: at(1), answers: [], ...more });
const LIST = (points, more = {}) => ({ repos: [{ id: 'r1', project: 'acme/shop', open: points.length, blocking: 0 }], repo: 'r1', tracks: [], points, over: [], over_total: 0,
  damaged: 0, settings_error: false, scribe: { on: true, calls: 1, daily: 200, error: '', at: 0 }, ...more });
const SESSION = { title: 'Checkout', project: 'acme/shop', word: 'working', glyph: 'run', live: true };

function view(more = {}) {
  asked.length = 0; refuse = 0; document.activeElement = null;
  const toasts = [], opened = [];
  const v = T.createTracks({ on: () => true, toast: t => toasts.push(t), session: id => id === 's1' ? SESSION : null, open: id => opened.push(id), openSettings() {}, ...more });
  return { v, toasts, opened, text: () => v.el.textContent, f: name => walk(v.el).find(e => e.dataset?.f === name) };
}
const type = (box, text) => { box.value = text; box.listeners.input?.({ target: box }); };

test('questions stand under their work: a group that stands still first, then the longest waiting', () => {
  const p = [point('q1', { opened: at(5), track: 't1' }), point('q2', { opened: at(1), track: 't2' }), point('q3', { opened: at(9), track: 't1', blocking: true })];
  assert.deepEqual(T.groupPoints(p).map(g => [g.track, g.points.map(x => x.id)]), [['t1', ['q3', 'q1']], ['t2', ['q2']]]);
  assert.deepEqual(T.groupPoints(p, true).map(g => g.points[0].id), ['q2', 'q1', 'q3']);
  assert.equal(T.blocks(point('q', { blocking: true, state: 'answered' })), false, 'an answered question holds nobody');
});

test('a session is a root with its open work as a tree; work under a closed parent does not get lost', () => {
  const t = (id, parent = '', state = 'open', session = 's1') => ({ id, title: id, parent, state, session, opened: at(1) });
  const roots = T.trackRoots([t('a'), t('b', 'a'), t('c', 'gone'), t('d', '', 'closed'), t('e', '', 'open', 's2')], [point('q1', { session: 's2', blocking: true })]);
  assert.deepEqual(roots.map(r => [r.session, r.tracks.map(x => x.track.id + x.depth), r.open, r.blocking]), [['s2', ['e0'], 1, 1], ['s1', ['a0', 'b1', 'c0'], 0, 0]]);
});

test('the way of an answer and the errors of the scribe are said in words', () => {
  const p = point('q1', { state: 'answered', options: [{ id: 'a', text: 'EUR' }], answers: [{ text: 'and the code', option: 'a', at: at(2) }] });
  assert.equal(T.answerText(p), 'EUR\nand the code');
  assert.equal(T.answerText({ ...p, answers: [{ text: 'EUR', option: 'a', at: at(2) }] }), 'EUR', 'the text of the option is not repeated');
  assert.match(T.answerState(p, SESSION), /in a moment/);
  assert.match(T.answerState(p, { ...SESSION, live: false }), /runs again/);
  assert.match(T.answerState(p, null), /Not delivered/);
  assert.match(T.answerState({ ...p, state: 'resolved' }, null), /took it over/);
  const s = { on: true, calls: 200, daily: 200, error: 'limit', at: 0 };
  assert.match(T.scribeWords(s), /limit of 200/);
  assert.equal(T.scribeWords({ ...s, calls: 3 }), '', 'the limit was raised or a new day began');
  assert.match(T.scribeWords({ ...s, error: 'claude: not logged in' }, () => '5 min ago'), /5 min ago: claude: not logged in/);
  assert.equal(T.scribeWords({ ...s, on: false }), '');
});

test('the module off: nothing is asked', async () => {
  const { v } = view({ on: () => false });
  v.sync(null); v.show(); await later();
  assert.deepEqual(asked, []);
  assert.equal(v.count(), 0);
});

test('the list is read when it changed, not on every poll', async () => {
  list = LIST([point('q1')]);
  const { v, text } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' });
  assert.equal(asked.length, 0, 'the view is not open');
  v.show(); await later();
  assert.match(text(), /Question q1/);
  v.sync({ open: 1, blocking: 0, v: 'a' }); await later();
  assert.equal(asked.length, 1);
  v.sync({ open: 2, blocking: 0, v: 'b' }); await later();
  assert.equal(asked.length, 2);
  assert.equal(v.count(), 2);
});

test('an answer is sent with its option and text; then the card says where it is', async () => {
  list = LIST([point('q1', { blocking: true, options: [{ id: 'a', text: 'EUR' }, { id: 'b', text: 'CZK' }], recommend: 'b' })]);
  const { v, text, f } = view();
  v.show('r1:q1'); await later();
  assert.ok(f('go:q1').disabled, 'nothing to send yet');
  f('opt:q1:b').listeners.click();
  assert.equal(f('opt:q1:b').attrs['aria-pressed'], 'true');
  type(f('text:q1'), '  add the code  ');
  list = LIST([point('q1', { blocking: true, state: 'answered', options: [{ id: 'b', text: 'CZK' }], answers: [{ text: 'add the code', option: 'b', at: at(3) }] })]);
  f('go:q1').listeners.click(); await later();
  assert.deepEqual(asked.find(a => a[0] === 'POST'), ['POST', '/api/tracks/answer', { repo: 'r1', id: 'q1', text: 'add the code', option: 'b' }]);
  assert.match(text(), /CZK\nadd the code/);
  assert.match(text(), /in a moment/);
});

test('a refused answer stays in its field', async () => {
  list = LIST([point('q1')]);
  const { v, toasts, f } = view();
  v.show(); await later();
  type(f('text:q1'), 'My answer');
  refuse = 409;
  f('go:q1').listeners.click(); await later();
  assert.equal(f('text:q1').value, 'My answer');
  assert.match(toasts[0], /not saved: .*closed/);
});

test('a question closed while the human writes keeps the text, also when no poll came in between', async () => {
  list = LIST([point('q1'), point('q2')]);
  const { v, text, f } = view();
  v.show('r1:q1'); await later();
  const box = f('text:q1');
  type(box, 'Half of a sentence');
  list = LIST([point('q2')]);
  v.sync({ open: 1, blocking: 0, v: 'b' }); await later();
  assert.match(text(), /closed while you were writing/);
  assert.equal(f('text:q1'), box, 'the same field, so the caret and its undo stay');
  assert.equal(f('go:q1'), undefined);
  f('drop:q1').listeners.click();
  assert.doesNotMatch(text(), /Question q1/);
});

test('a character being composed is not broken by a new list', async () => {
  list = LIST([point('q1')]);
  const { v, text, f } = view();
  v.show(); await later();
  const box = f('text:q1');
  box.listeners.compositionstart();
  list = LIST([point('q1'), point('q2')]);
  v.sync({ open: 2, blocking: 0, v: 'b' }); await later();
  assert.doesNotMatch(text(), /Question q2/);
  box.listeners.compositionend();
  v.sync({ open: 2, blocking: 0, v: 'b' });
  assert.match(text(), /Question q2/);
});

test('a session that is gone cannot be answered; a question the scribe found can be thrown out', async () => {
  list = LIST([point('q1', { session: 'gone' })]);
  let o = view();
  o.v.show(); await later();
  assert.match(o.text(), /would reach nobody/);
  assert.equal(o.f('text:q1'), undefined);
  assert.ok(o.f('drop:q1'));
  list = LIST([point('q2', { by: 'scribe' })]);
  o = view();
  o.v.show(); await later();
  const no = o.f('drop:q2');
  assert.equal(no.textContent, 'Not a question');
  no.listeners.click(); await later();
  assert.deepEqual(asked.find(a => a[0] === 'POST'), ['POST', '/api/tracks/dismiss', { repo: 'r1', id: 'q2' }]);
});

test('settings that cannot be read are said, not shown as an empty list', async () => {
  list = LIST([], { repos: [], repo: '', settings_error: true });
  const { v, text } = view();
  v.show(); await later();
  assert.match(text(), /cannot be read, so nothing is recorded/);
  assert.doesNotMatch(text(), /Nothing is open/);
});

test('a question leaves Needs you by its answer, not by a dismissal', () => {
  const row = source => ({ action: { key: 'k', level: 'blocked', source, actions: [], subject: { type: source, key: 'r1:q1' } } });
  assert.equal(canDismiss(row('track'), true), false);
  assert.equal(canDismiss(row('system'), true), true, 'the source is what decides');
});
