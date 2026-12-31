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
  drop(c) { const at = this.children.indexOf(c); if (at >= 0) this.children.splice(at, 1); c.parent = null; }
  remove() { this.parent?.drop(this); }
  setAttribute(k, v) { this.attrs[k] = v; if (k.startsWith('data-')) this.dataset[k.slice(5)] = v; if (k === 'disabled') this.disabled = true; }
  addEventListener(k, f) { this.listeners[k] = f; }
  get classList() { return { add: c => { this.className += ' ' + c; }, remove: c => { this.className = this.className.split(' ').filter(x => x !== c).join(' '); }, toggle: () => {} }; }
  get firstChild() { return this.children[0] ?? null; }
  removeChild(c) { this.drop(c); }
  replaceChildren() { for (const c of [...this.children]) this.drop(c); }
  contains(n) { return walk(this).includes(n); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
  querySelectorAll(sel) { return walk(this).slice(1).filter(e => sel === '[data-f]' ? e.dataset?.f : sel === 'time[data-at]' ? e.tagName === 'time'
    : sel.startsWith('[data-f="') ? e.dataset?.f === sel.slice(9, -2)
    : sel === 'button[data-f^="search:"]' ? e.tagName === 'button' && e.dataset?.f?.startsWith('search:') : sel === '.tk-list' ? e.className === 'tk-list' : sel === 'a, button' ? ['a', 'button'].includes(e.tagName) : false); }
  getBoundingClientRect() { return { width: 0, height: 0 }; }
  setSelectionRange(start, end, direction) { this.selectionStart = start; this.selectionEnd = end; this.selectionDirection = direction; }
  scrollIntoView() {}
  focus() { if (!this.disabled) document.activeElement = this; }
  get textContent() { return this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this.children = [new Text(v)]; }
}
const walk = n => [n, ...(n.children ?? []).flatMap(walk)];
globalThis.HTMLElement = Element;
globalThis.HTMLTextAreaElement = class extends Element {};
globalThis.HTMLInputElement = class extends Element {};
globalThis.document = { createElement: tag => tag === 'textarea' ? new HTMLTextAreaElement(tag) : tag === 'input' ? new HTMLInputElement(tag) : new Element(tag),
  createTextNode: t => new Text(t), activeElement: null, documentElement: new Element('html'), addEventListener() {} };
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.addEventListener ??= () => {};
globalThis.location = { origin: 'http://127.0.0.1:1', protocol: 'http:', host: '127.0.0.1:1', hash: '', search: '' };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.sessionStorage = globalThis.localStorage;
let list, done = null, refuse = 0, broken = false, hold = null, holdGet = null;   // list: what is answered, or a function of the asked repository
const asked = [];
globalThis.fetch = async (url, init = {}) => {
  asked.push([init.method ?? 'GET', String(url).replace('http://127.0.0.1:1', ''), init.body ? JSON.parse(init.body) : null]);
  if (hold) await hold;
  if (holdGet && init.method !== 'POST') await holdGet;
  if (broken && init.method !== 'POST') return new Response(JSON.stringify({ error: 'boom' }), { status: 500, headers: { 'content-type': 'application/json' } });
  const bad = refuse && init.method === 'POST';
  return new Response(JSON.stringify(bad ? { error: 'The question is closed' } : init.method === 'POST' ? { ok: true, ...done } : typeof list === 'function' ? list(new URL(String(url), 'http://127.0.0.1:1').searchParams.get('repo') ?? '') : list), { status: bad ? refuse : 200, headers: { 'content-type': 'application/json' } });
};
const T = await import('../../piper/web/dist/tracks.js');
const { canDismiss } = await import('../../piper/web/dist/queue.js');
const later = () => new Promise(r => setTimeout(r, 20));
const at = min => new Date(Date.UTC(2026, 0, 1, 0, min)).toISOString().replace('.000', '');
const point = (id, more = {}) => ({ id, title: `Question ${id}`, context: 'Why it is asked.', kind: 'decision', track: '', session: 's1', by: 'agent', options: [], recommend: '',
  blocking: false, meanwhile: '', state: 'open', opened: at(1), changed: at(1), answers: [], ...more });
const SCRIBE = (more = {}) => ({ day: '2026-01-01', on: true, calls: 1, daily: 200, error: '', at: 0, unread: 0, newest: 0, until: null, lifted: {}, ...more });
const LIST = (points, more = {}) => ({ repos: [{ id: 'r1', project: 'acme/shop', open: points.length, blocking: 0 }], repo: 'r1', tracks: [], points, over: [], over_total: 0,
  explained: {}, damaged: 0, unreadable: 0, settings_error: false, scribe: SCRIBE(), ...more });
const SESSION = { title: 'Checkout', project: 'acme/shop', word: 'working', glyph: 'run', live: true };

function view(more = {}) {
  asked.length = 0; done = null; refuse = 0; broken = false; hold = holdGet = null; document.activeElement = null;
  const toasts = [], opened = [];
  const v = T.createTracks({ on: () => true, toast: t => toasts.push(t), session: id => id === 's1' ? SESSION : null, open: id => opened.push(id), openSettings() {}, ...more });
  return { v, toasts, opened, text: () => v.el.textContent, f: name => walk(v.el).find(e => e.dataset?.f === name) };
}
/** two repositories, each with a q1; r2 is the one that needs the human more */
const REPOS = [{ id: 'r1', project: 'acme/shop', open: 1, blocking: 0 }, { id: 'r2', project: 'acme/blog', open: 1, blocking: 1 }];
const SHOP = () => LIST([point('q1', { title: 'Of the shop' })], { repos: REPOS });
const BLOG = () => LIST([point('q1', { title: 'Of the blog', blocking: true })], { repos: REPOS, repo: 'r2' });
const open = f => f('text:q1')?.parent && f('card:q1').attrs['aria-expanded'] === 'true';
const type = (box, text) => { box.value = text; box.listeners.input?.({ target: box }); };
const explanation = (more = {}) => ({ state: 'ready', text: 'The cart has a **timeout**.', focus: '', files: [], conversation: true, at: at(3), error: '', ...more });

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

test('the way of an answer is said in words', () => {
  const p = point('q1', { state: 'answered', options: [{ id: 'a', text: 'EUR' }], answers: [{ text: 'and the code', option: 'a', at: at(2) }] });
  assert.equal(T.answerText(p), 'EUR\nand the code');
  assert.equal(T.answerText({ ...p, answers: [{ text: 'EUR', option: 'a', at: at(2) }] }), 'EUR', 'the text of the option is not repeated');
  assert.match(T.answerState(p, SESSION), /in a moment/);
  assert.match(T.answerState(p, { ...SESSION, live: false }), /runs again/);
  assert.match(T.answerState(p, null), /Not delivered/);
  assert.match(T.answerState({ ...p, state: 'resolved' }, null), /took it over/);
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

test('Continue anyway and Rest again post once, reload the list, and keep keyboard focus', async () => {
  const until = Date.now() / 1000 + 3600;
  const stopped = SCRIBE({ error: 'plan', at: until - 3700, unread: 7, until });
  list = LIST([], { repos: [], repo: '', scribe: stopped });
  const { v, f, text } = view();
  v.show(); await later();
  const go = f('search:go');
  let release; hold = new Promise(r => { release = r; });
  go.focus();
  go.listeners.click({ currentTarget: go });
  go.listeners.click({ currentTarget: go });
  assert.ok(f('search:read').disabled);
  assert.ok(f('search:go').disabled);
  assert.equal(asked.length, 2);
  list = { ...list, scribe: SCRIBE({ lifted: { plan: until } }) };
  hold = null; release(); await later();
  assert.deepEqual(asked.slice(1), [['POST', '/api/tracks/search', { do: 'go', why: 'plan', until }], ['GET', '/api/tracks', null]]);
  assert.match(text(), /The search goes on past 90% of your Claude plan until/);
  assert.equal(document.activeElement, f('search:rest'));
  list = { ...list, scribe: stopped };
  const rest = f('search:rest');
  rest.listeners.click({ currentTarget: rest }); await later();
  assert.deepEqual(asked.slice(-2), [['POST', '/api/tracks/search', { do: 'rest' }], ['GET', '/api/tracks', null]]);
  assert.ok(f('search:go'));
});

test('read and retry send their search controls and a refusal is a toast', async () => {
  const at = Date.now() / 1000;
  list = LIST([], { scribe: SCRIBE({ error: 'limit', at, unread: 1, newest: at + 1, until: at + 600 }) });
  const { v, f, text, toasts } = view();
  const press = async name => {
    const b = f(`search:${name}`);
    b.focus();
    b.listeners.click({ currentTarget: b }); await later();
  };
  v.show(); await later();
  refuse = 409;
  await press('read');
  assert.deepEqual(asked.at(-2), ['POST', '/api/tracks/search', { do: 'read', newest: at + 1 }]);
  assert.match(toasts[0], /Could not change the search\. .*closed/);
  assert.equal(document.activeElement, f('search:read'));
  refuse = 0;
  list = { ...list, scribe: SCRIBE({ error: 'not logged in', at, unread: 1 }) };
  await press('read');
  assert.match(text(), /The search for unreported questions failed.*1 reply is unread.*not logged in/);
  list = { ...list, scribe: SCRIBE({ error: 'not logged in', at }) };
  await press('retry');
  assert.deepEqual(asked.slice(-2), [['POST', '/api/tracks/search', { do: 'retry' }], ['GET', '/api/tracks?repo=r1', null]]);
  assert.match(text(), /The last search for unreported questions failed/);
  assert.equal(f('search:retry'), undefined);
});

test('a search control is available again while the list still fails and retries', async () => {
  const until = Date.now() / 1000 + 3600;
  list = LIST([], { scribe: SCRIBE({ lifted: { plan: until } }) });
  const { v, f } = view();
  v.show(); await later();
  let release, retry;
  holdGet = new Promise(r => { release = r; });
  broken = true;
  const rest = f('search:rest');
  rest.listeners.click({ currentTarget: rest });
  await later();
  const enabled = !f('search:rest').disabled;
  v.sync({ v: 'first' });
  holdGet = new Promise(r => { retry = r; });
  release(); await later();
  assert.equal(asked.filter(([method]) => method === 'GET').length, 3);
  const stillEnabled = !f('search:rest').disabled;
  v.sync({ v: 'second' });
  holdGet = null; retry(); await later();
  assert.ok(enabled);
  assert.ok(stillEnabled);
});

test('what holds after a click is shown also when the list cannot be read again', async () => {
  const until = Date.now() / 1000 + 3600;
  list = LIST([], { scribe: SCRIBE({ error: 'plan', at: until - 3700, unread: 1, until }) });
  const { v, f } = view();
  v.show(); await later();
  broken = true;
  done = { scribe: SCRIBE({ lifted: { plan: until } }) };
  const go = f('search:go');
  go.listeners.click({ currentTarget: go }); await later();
  assert.ok(f('search:rest') && !f('search:rest').disabled);
  assert.equal(f('search:go'), undefined);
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

test('an answered card stays in place until the view is left', async () => {
  list = LIST([point('q1')]);
  const { v, text, f } = view();
  v.show(); await later();
  type(f('text:q1'), 'Yes');
  list = LIST([], { over: [point('q1', { state: 'resolved', answers: [{ text: 'Yes', option: '', at: at(3) }] })], over_total: 1 });
  f('go:q1').listeners.click(); await later();
  assert.match(text(), /took it over/);
  v.hide(); v.show(); await later();
  assert.doesNotMatch(text(), /took it over/);
});

test('a question answered just now is its card, not also a row among the answered ones', async () => {
  list = LIST([point('q1')], { over: [point('q0', { state: 'resolved' })], over_total: 1 });
  const { v, text, f } = view();
  v.show(); await later();
  type(f('text:q1'), 'Yes');
  list = LIST([], { over: [point('q1', { state: 'resolved', answers: [{ text: 'Yes', option: '', at: at(3) }] }), point('q0', { state: 'resolved' })], over_total: 2 });
  f('go:q1').listeners.click(); await later();
  assert.equal(f('over').textContent, 'Show 1 answered');
  f('over').listeners.click();
  assert.equal(text().split('Question q1').length - 1, 1);
  assert.match(text(), /Question q0/);
  v.hide(); v.show(); await later();
  assert.equal(text().split('Question q1').length - 1, 1, 'its card is gone: now it is a row');
});

test('Enter makes a new line, with Ctrl it sends', async () => {
  list = LIST([point('q1')]);
  const { v, f } = view();
  v.show(); await later();
  type(f('text:q1'), 'Yes');
  const enter = more => f('text:q1').listeners.keydown({ key: 'Enter', preventDefault() {}, ...more });
  enter({}); await later();
  assert.equal(asked.filter(a => a[0] === 'POST').length, 0);
  enter({ ctrlKey: true }); await later();
  assert.equal(asked.filter(a => a[0] === 'POST').length, 1);
});

test('a refused answer stays in its field', async () => {
  list = LIST([point('q1')]);
  const { v, toasts, f } = view();
  v.show(); await later();
  const box = f('text:q1');
  type(box, 'My answer');
  box.focus();
  refuse = 409;
  let go; hold = new Promise(r => { go = r; });
  box.listeners.keydown({ key: 'Enter', ctrlKey: true, preventDefault() {} }); await later();
  assert.ok(box.readOnly, 'what is being sent does not change');
  assert.equal(box.disabled, false, 'a disabled field would lose the focus');
  hold = null; go(); await later();
  assert.equal(f('text:q1').value, 'My answer');
  assert.equal(document.activeElement, box);
  assert.equal(box.readOnly, false);
  assert.match(toasts[0], /not saved: .*closed/);
});

test('the focus does not fall out of the view with the button that was pressed', async () => {
  list = LIST([point('q1')]);
  const { v, f } = view();
  v.show(); await later();
  type(f('text:q1'), 'My answer');
  refuse = 409;
  document.activeElement = null;   // what a browser does with a focused button that becomes disabled
  f('go:q1').listeners.click(); await later();
  assert.equal(document.activeElement, f('text:q1'));
  refuse = 0; document.activeElement = null;
  list = LIST([point('q1', { state: 'answered', answers: [{ text: 'My answer', option: '', at: at(3) }] })]);
  f('go:q1').listeners.click(); await later();
  assert.equal(document.activeElement, f('card:q1'), 'answered: its card');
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
  assert.doesNotMatch(text(), /Question q2/, 'the browser first puts the text into the field');
  await later();
  assert.match(text(), /Question q2/);
});

test('a session that is gone cannot be answered; a question the scribe found can be thrown out', async () => {
  list = LIST([point('q1', { session: 'gone' })]);
  let o = view();
  o.v.show(); await later();
  assert.match(o.text(), /would reach nobody/);
  assert.equal(o.f('text:q1'), undefined);
  assert.equal(o.f('explain:q1'), undefined);
  assert.ok(o.f('drop:q1'));
  list = LIST([point('q2', { by: 'scribe' })]);
  o = view();
  o.v.show(); await later();
  const no = o.f('drop:q2');
  assert.equal(no.textContent, 'Not a question');
  no.listeners.click(); await later();
  assert.deepEqual(asked.find(a => a[0] === 'POST'), ['POST', '/api/tracks/dismiss', { repo: 'r1', id: 'q2' }]);
});

test('Explain starts from the card or Enter and the answer can still be sent', async () => {
  const q = point('q1', { meanwhile: 'Work on shipping.', options: [{ id: 'a', text: 'Keep it' }] });
  list = LIST([q]);
  const { v, f, text } = view();
  v.show(); await later();
  const box = f('focus:q1'), answer = f('text:q1');
  assert.equal(box.attrs.placeholder, 'What is unclear? (optional)');
  assert.equal(box.attrs['aria-label'], box.attrs.placeholder);
  assert.equal(box.attrs.maxlength, '300');
  assert.match(f('explain:q1').attrs.title, /a separate Claude.*the agent is not told/);
  assert.match(text(), /Meanwhile: Work on shipping\.Explain.*Keep it/);
  type(box, '  Why now?  ');
  type(answer, 'Half a sentence');
  const enter = more => box.listeners.keydown({ key: 'Enter', preventDefault() {}, ...more });
  enter({ isComposing: true }); enter({ keyCode: 229 });
  assert.equal(asked.filter(a => a[0] === 'POST').length, 0);
  list = LIST([q], { explained: { q1: explanation({ state: 'running', text: '', at: '' }) } });
  box.focus(); enter({}); await later();
  assert.deepEqual(asked.find(a => a[0] === 'POST'), ['POST', '/api/tracks/explain', { repo: 'r1', id: 'q1', focus: 'Why now?' }]);
  assert.equal(f('focus:q1'), box);
  assert.equal(document.activeElement, box);
  assert.equal(box.value, '');
  assert.ok(f('explain:q1').disabled);
  assert.match(text(), /Reading the conversation and the project's files\. This takes a minute or two\./);
  assert.ok(walk(v.el).some(e => e.attrs?.role === 'status' && e.textContent.startsWith('Reading the conversation')));
  enter({});
  assert.equal(asked.filter(a => a[0] === 'POST').length, 1);
  assert.equal(f('text:q1'), answer);
  assert.equal(answer.value, 'Half a sentence');
  assert.equal(answer.readOnly, false);
  f('opt:q1:a').listeners.click();
  f('go:q1').listeners.click(); await later();
  assert.deepEqual(asked.filter(a => a[0] === 'POST').at(-1), ['POST', '/api/tracks/answer', { repo: 'r1', id: 'q1', text: 'Half a sentence', option: 'a' }]);
});

test('a refused Explain restores the focus and keeps the optional text', async () => {
  list = LIST([point('q1')]);
  const { v, f, toasts } = view();
  v.show(); await later();
  const box = f('focus:q1'), button = f('explain:q1');
  type(box, 'Why?');
  refuse = 409;
  button.focus(); button.listeners.click(); await later();
  assert.match(toasts[0], /could not be started: .*closed/);
  assert.equal(f('focus:q1'), box);
  assert.equal(document.activeElement, box);
  assert.equal(box.value, 'Why?');
  assert.equal(f('explain:q1').disabled, false);
});

test('an explanation update preserves composition, selection and scroll', async () => {
  const q = point('q1');
  list = LIST([q]);
  const { v, f, text } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' }); v.show(); await later();
  const box = f('focus:q1');
  type(box, 'Why is it unclear?');
  box.focus(); box.setSelectionRange(4, 8, 'backward'); box.scrollLeft = 5;
  box.listeners.compositionstart();
  v.el.querySelector('.tk-list').scrollTop = 73;
  list = LIST([q], { explained: { q1: explanation() } });
  v.sync({ open: 1, blocking: 0, v: 'b' }); await later();
  f('oldest').listeners.click();
  box.listeners.keydown({ key: 'Enter', preventDefault() {} });
  assert.equal(asked.filter(a => a[0] === 'POST').length, 0);
  assert.doesNotMatch(text(), /Explanation by Claude/);
  box.listeners.compositionend(); await later();
  assert.match(text(), /Explanation by Claude/);
  assert.equal(f('focus:q1'), box);
  assert.equal(document.activeElement, box);
  assert.equal(box.value, 'Why is it unclear?');
  assert.deepEqual([box.selectionStart, box.selectionEnd, box.selectionDirection, box.scrollLeft], [4, 8, 'backward', 5]);
  assert.equal(v.el.querySelector('.tk-list').scrollTop, 73);
});

test('provenance and safe Markdown stay visible while Explain retries or fails', async t => {
  const q = point('q1'), now = Date.parse(at(4));
  const note = explanation({ text: '**Timeout** \u202e <script>code</script> ![Picture](https://example.com/image.png) '
    + '[Web](https://example.com/info) [File](docs/a.md) [Bad](javascript:bad())', focus: 'Why \u202e now?',
    files: ['a.py', 'b.ts', 'c\u202e.md', 'd.sh', 'e.css', 'f.txt', 'g.json', 'h.html'], conversation: false });
  const result = () => LIST([q], { explained: { q1: note } });
  t.mock.method(Date, 'now', () => now);
  list = result();
  const { v, f, text } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' }); v.show(); await later();
  assert.match(text(), /Explanation by Claude, .*about: Why \[U\+202E\] now\?/);
  assert.match(text(), /Read: a\.py, b\.ts, c\[U\+202E\]\.md, d\.sh, e\.css, and 3 more/);
  assert.match(text(), /The conversation could not be read/);
  assert.ok(walk(v.el).some(e => e.tagName === 'strong' && e.textContent === 'Timeout'));
  assert.match(text(), /\[U\+202E\] <script>code<\/script> Picture/);
  assert.ok(!walk(v.el).some(e => ['img', 'script'].includes(e.tagName)));
  assert.deepEqual(walk(v.el).filter(e => e.tagName === 'a').map(e => e.attrs.href), ['https://example.com/info']);
  const age = () => walk(v.el).find(e => e.tagName === 'time' && e.parent.textContent.startsWith('Explanation by Claude')).textContent;
  const first = age();
  t.mock.method(Date, 'now', () => now + 3600e3);
  v.sync({ open: 1, blocking: 0, v: 'a' });
  assert.notEqual(age(), first);
  assert.equal(f('explain:q1').textContent, 'Explain again');
  note.state = 'running'; list = result();
  f('explain:q1').listeners.click(); await later();
  assert.ok(f('explain:q1').disabled);
  assert.match(text(), /Timeout/);
  note.state = 'failed'; note.error = 'Could not read \u202e the files'; list = result();
  v.sync({ open: 1, blocking: 0, v: 'b' }); await later();
  assert.match(text(), /The explanation could not be written: Could not read \[U\+202E\] the files/);
  assert.match(text(), /Timeout/);
  assert.equal(f('explain:q1').disabled, false);
});

test('the explanation and its fold belong to one question in one repository', async () => {
  list = repo => repo === 'r2' ? BLOG() : { ...SHOP(), explained: { q1: explanation({ text: 'About the shop cart.' }) } };
  const { v, f, text } = view();
  const pick = async value => { f('repo').listeners.change({ target: { value } }); await later(); };
  v.show(); await later();
  type(f('focus:q1'), 'Why this cart?');
  f('fold:q1').focus(); f('fold:q1').listeners.click();
  assert.equal(f('fold:q1').attrs['aria-expanded'], 'false');
  assert.equal(document.activeElement, f('fold:q1'));
  await pick('r2');
  assert.doesNotMatch(text(), /Explanation by Claude|About the shop cart/);
  assert.equal(f('focus:q1').value, '');
  await pick('r1');
  assert.equal(f('focus:q1').value, 'Why this cart?');
  assert.equal(f('fold:q1').attrs['aria-expanded'], 'false');
  f('fold:q1').listeners.click();
  assert.match(text(), /About the shop cart/);
});

test('a retained draft loses its explanation when the current list omits the question', async () => {
  const q = point('q1'), explained = { q1: explanation() };
  list = LIST([q], { explained });
  const { v, f, text } = view();
  v.show(); await later();
  assert.match(text(), /The cart has a timeout/);
  type(f('text:q1'), 'Half an answer');
  list = LIST([point('q2')]);
  v.sync({ open: 1, blocking: 0, v: 'b' }); await later();
  assert.equal(f('explain:q1'), undefined);
  assert.equal(f('focus:q1'), undefined);
  assert.equal(f('fold:q1'), undefined);
  assert.doesNotMatch(text(), /The cart has a timeout/);
  assert.equal(f('text:q1').value, 'Half an answer');
});

test('an explanation listed for an answered card starts folded', async () => {
  list = LIST([point('q1', { state: 'answered' })], { explained: { q1: explanation() } });
  const answered = view();
  answered.v.show('r1:q1'); await later();
  assert.equal(answered.f('focus:q1'), undefined);
  assert.equal(answered.f('explain:q1'), undefined);
  assert.equal(answered.f('fold:q1').attrs['aria-expanded'], 'false');
});

test('settings that cannot be read are said, not shown as an empty list', async () => {
  list = LIST([], { repos: [], repo: '', settings_error: true });
  const { v, text } = view();
  v.show(); await later();
  assert.match(text(), /cannot be read, so nothing is recorded/);
  assert.doesNotMatch(text(), /Nothing is open/);
});

test('logs that cannot be read are said, not shown as an empty list', async () => {
  list = LIST([], { repos: [], repo: '', unreadable: 2 });
  const { v, text } = view();
  v.show(); await later();
  assert.match(text(), /The log of 2 projects cannot be read/);
  assert.doesNotMatch(text(), /Nothing is open|No question waits/);
});

test('the repository on the screen stays when another one needs the human more', async () => {
  list = SHOP();
  const { v, f, text } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' }); v.show(); await later();
  const box = f('text:q1');
  type(box, 'Half of a sentence');
  list = repo => repo === 'r1' ? SHOP() : BLOG();
  v.sync({ open: 2, blocking: 1, v: 'b' }); await later();
  assert.equal(asked.at(-1)[1], '/api/tracks?repo=r1');
  assert.equal(f('text:q1'), box);
  v.hide(); v.show(); await later();
  assert.match(text(), /Of the shop/, 'opened again: the text is still waiting there');
  type(box, '');
  v.hide(); v.show(); await later();
  assert.match(text(), /Of the blog/, 'nothing is written: piperd chooses');
  assert.ok(open(f));
});

test('a card still on the screen acts on its own repository', async () => {
  list = SHOP();
  const { v, f, text } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' }); v.show(); await later();
  f('text:q1').listeners.compositionstart();
  list = BLOG();
  v.sync({ open: 1, blocking: 1, v: 'b' }); await later();
  assert.match(text(), /Of the shop/);
  f('drop:q1').listeners.click(); await later();
  assert.deepEqual(asked.find(a => a[0] === 'POST')[2], { repo: 'r1', id: 'q1' });
});

test('the first card opens after a switch of the project, also when a poll came before the list', async () => {
  list = SHOP();
  const { v, f, text } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' }); v.show(); await later();
  let go; hold = new Promise(r => { go = r; });
  list = BLOG();
  f('repo').listeners.change({ target: { value: 'r2' } });
  v.sync({ open: 1, blocking: 0, v: 'a' });
  hold = null; go(); await later();
  assert.match(text(), /Of the blog/);
  assert.ok(open(f));
});

test('a list that cannot be read does not say that the question is closed', async () => {
  list = LIST([point('q1'), point('q2')]);
  const { v, f, text, toasts } = view();
  broken = true;
  v.show('r1:q2'); await later();
  assert.deepEqual(toasts, []);
  assert.match(text(), /could not be read/);
  broken = false;
  v.sync({ open: 2, blocking: 0, v: 'a' }); await later();
  assert.equal(f('card:q2').attrs['aria-expanded'], 'true', 'it opens once the list is there');
});

test('a row in Needs you opens the card of its question, in its repository', async () => {
  list = LIST([point('q1', { blocking: true }), point('q3')], { repo: 'r2' });
  const { v, f, toasts } = view();
  v.show('r2:q3'); await later();
  assert.equal(asked[0][1], '/api/tracks?repo=r2');
  assert.deepEqual(['q1', 'q3'].map(id => f(`card:${id}`).attrs['aria-expanded']), ['false', 'true']);
  v.show('r2:q9'); await later();
  assert.match(toasts[0], /no longer open/);
});

test('the search row opens Tracks without selecting a question', async () => {
  list = LIST([point('q1', { blocking: true })]);
  const { v, f, toasts } = view();
  v.show('r1:q1'); await later();
  assert.ok(open(f));
  v.show(''); await later();
  assert.equal(f('card:q1').attrs['aria-expanded'], 'false');
  assert.deepEqual(toasts, []);
});

test('a text belongs to the question of one repository', async () => {
  list = repo => repo === 'r2' ? BLOG() : SHOP();
  const { v, f } = view();
  const pick = async value => { f('repo').listeners.change({ target: { value } }); await later(); };
  v.show(); await later();
  type(f('text:q1'), 'For the shop');
  await pick('r2');
  assert.equal(f('text:q1').value, '');
  assert.ok(f('go:q1').disabled);
  await pick('r1');
  assert.equal(f('text:q1').value, 'For the shop');
});

test('only the question asked for last is looked for', async () => {
  list = repo => repo === 'r1' ? SHOP() : BLOG();
  const { v, toasts, text } = view();
  v.show('r1:q1'); v.show('r2:q1'); await later();
  assert.deepEqual(toasts, []);
  assert.match(text(), /Of the blog/);
});

test('a failed load is tried again with the next poll, also when nothing changed', async () => {
  list = SHOP();
  const { v, f, text } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' }); v.show(); await later();
  broken = true;
  f('repo').listeners.change({ target: { value: 'r2' } }); await later();
  assert.match(text(), /could not be read/);
  broken = false; list = BLOG();
  v.sync({ open: 1, blocking: 0, v: 'a' }); await later();
  assert.doesNotMatch(text(), /could not be read/);
  assert.match(text(), /Of the blog/);
});

test('the time of the last failed search goes on', async t => {
  const now = Date.now();
  list = LIST([point('q1')], { scribe: SCRIBE({ error: 'not logged in', at: now / 1000 - 5 }) });
  const { v, f } = view();
  v.sync({ open: 1, blocking: 0, v: 'a' }); v.show(); await later();
  const said = () => walk(v.el).find(e => e.tagName === 'p' && /last search/.test(e.textContent)).textContent, first = said();
  t.mock.method(Date, 'now', () => now + 3600e3);
  v.sync({ open: 1, blocking: 0, v: 'a' });
  assert.notEqual(said(), first);
  assert.ok(f('text:q1'));
});

const MAIN = readFileSync(new URL('../../piper/web/src/main.ts', import.meta.url), 'utf8');
test('the view hears of a poll without news', () => {
  const poll = MAIN.slice(MAIN.indexOf('async function pollState()'), MAIN.indexOf('async function sandboxFile'));
  assert.match(poll, /\} else if \(view === 'tracks'\) tracksView\.sync\(localState\.tracks\);/);
});

test('a session has the mark it has everywhere else', () => {
  const deps = MAIN.slice(MAIN.indexOf('const tracksView = createTracks('), MAIN.indexOf('function openTrack('));
  assert.match(deps, /glyph: glyphOf\(s\.state\)/);
});

test('a question leaves Needs you by its answer, not by a dismissal', () => {
  const row = source => ({ action: { key: 'k', level: 'blocked', source, actions: [], subject: { type: source, key: 'r1:q1' } } });
  assert.equal(canDismiss(row('track'), true), false);
  assert.equal(canDismiss(row('system'), true), true, 'the source is what decides');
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
