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
  get classList() {
    const contains = c => this.className.split(/\s+/).includes(c);
    return { contains, add: c => { this.classList.toggle(c, true); }, toggle: (c, on = !contains(c)) => {
      this.className = [...this.className.split(/\s+/).filter(x => x && x !== c), ...(on ? [c] : [])].join(' ');
    } };
  }
  get firstChild() { return this.children[0] ?? null; }
  removeChild(c) { this.drop(c); }
  replaceChildren() { for (const c of [...this.children]) this.drop(c); }
  contains(n) { return walk(this).includes(n); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
  matches(sel) {
    const attr = /^([\w-]*)\[([\w-]+)(?:(\^?)="([^"]+)")?\]$/.exec(sel);
    if (attr) return (!attr[1] || this.tagName === attr[1]) && Object.hasOwn(this.attrs, attr[2]) && (!attr[4] || (attr[3] ? String(this.attrs[attr[2]]).startsWith(attr[4]) : this.attrs[attr[2]] === attr[4]));
    return sel.startsWith('.') ? this.classList.contains(sel.slice(1)) : this.tagName === sel;
  }
  closest(sel) { return sel.split(', ').some(s => this.matches(s)) ? this : this.parent?.closest(sel) ?? null; }
  querySelectorAll(sel) { return walk(this).slice(1).filter(e => e instanceof Element && sel.split(', ').some(s => e.matches(s))); }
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
let work = null, workAsked = 0;   // GET /api/tracks/work
globalThis.fetch = async (url, init = {}) => {
  if (String(url).includes('/api/tracks/work')) {
    workAsked++;
    return new Response(JSON.stringify(work ?? { repo: new URL(String(url), 'http://127.0.0.1:1').searchParams.get('repo'), branches: {}, loose: [], more: 0, error: '', forge_error: '' }), { status: 200, headers: { 'content-type': 'application/json' } });
  }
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

const BRANCH = { found: true, worktree: '', main: false, sessions: [], dirty: 0, only_here: 0, gone: false, pr: null, ci: null };
const PR = { iid: 32, title: 'Coupons', state: 'opened', web_url: 'https://example.com/pull/32', forge: 'github' };
const track = (id, more = {}) => ({ id, title: id, parent: '', branch: '', state: 'open', session: 's1', opened: at(1), ...more });
const failedCI = { status: 'failed', web_url: 'https://example.com/checks', sha: 'a' };
const RUN = { session: 's1', track: 't1', label: 'Run checkout tests', kind: 'command', model: '', since: 0, usual: null };
test('a branch is told by what git and the forge say', () => {
  const said = more => T.workFacts({ ...BRANCH, ...more }).map(f => f.text + (f.cls && ` (${f.cls})`));
  assert.deepEqual(said({}), []);
  assert.deepEqual(said({ found: false }), ['No such branch here']);
  assert.deepEqual(said({ gone: true }), ['Remote branch deleted']);
  assert.deepEqual(said({ dirty: 1, only_here: 2 }), ['1 file not committed', '2 commits only here']);
  assert.deepEqual(said({ dirty: null, only_here: null }), [], 'not known is not said as zero or as something to do');
  assert.deepEqual(said({ pr: PR, ci: { status: 'failed', web_url: '', sha: '' } }), ['PR #32 open', 'CI failed (bad)']);
  assert.deepEqual(said({ only_here: 3, pr: { ...PR, state: 'merged' } }), ['PR #32 merged (ok)'], 'squashed commits are not lost');
  assert.deepEqual(said({ found: false, pr: { ...PR, state: 'closed', forge: 'gitlab' } }), ['MR !32 closed']);
  assert.equal(T.workFacts({ ...BRANCH, pr: { ...PR, web_url: 'javascript:alert(1)' } })[0].href, undefined);
});

test('work state uses the first observed condition, and icon words distinguish unknown values', () => {
  const b = { ...BRANCH, pr: { ...PR, state: 'merged' }, ci: failedCI };
  const wait = point('q1', { blocking: true, track: 't1' });
  assert.equal(T.workState(null, b, [RUN], [wait]), 'wait');
  assert.equal(T.workState(null, b, [RUN], [{ ...wait, state: 'answered' }]), 'failed');
  assert.equal(T.workState(null, { ...b, ci: null }, [RUN], []), 'running');
  assert.equal(T.workState(null, { ...b, ci: null }, [], []), 'gone');
  assert.equal(T.workState({ ...SESSION, live: false }, { ...b, ci: null }, [], []), 'merged');
  assert.equal(T.workState({ ...SESSION, live: false }, BRANCH, [], []), 'stopped');
  assert.equal(T.workState(SESSION, BRANCH, [], []), 'idle', 'session activity alone says nothing about a particular track');
  const pending = { ...BRANCH, ci: { ...failedCI, status: 'pending' } };
  assert.equal(T.workState(SESSION, pending, [], []), 'ci', 'a pipeline is no working agent');
  assert.equal(T.workIcons('topic', pending, [], [])[0].tone, 'mut');
  const squashed = T.workIcons('topic', { ...BRANCH, only_here: 2, pr: { ...PR, state: 'merged' } }, [], [])[1];
  assert.deepEqual([squashed.tone, squashed.text], ['mut', 'Merged; 2 local commits in no remote branch']);
  const icons = (branch, facts, runs = [], points = []) => T.workIcons(branch, facts, runs, points).map(x => [x.tone, x.text]);
  assert.deepEqual(icons('topic', b), [['ok', 'Merged'], ['ok', 'All commits are on a remote'], ['bad', 'CI failed'], ['ok', 'PR #32 merged']]);
  assert.deepEqual(icons('topic', { ...BRANCH, only_here: 2, pr: PR, ci: { ...failedCI, status: 'running' } }, [RUN], [wait]),
    [['warn', 'Waits for you'], ['part', '2 commits only here'], ['run', 'CI running'], ['mut', 'PR #32 open']]);
  assert.deepEqual(icons('', undefined), [['dot', 'No branch named'], ['dot', 'Remote commit status unknown'],
    ['dot', 'No pipeline reported'], ['dot', 'No pull request reported']]);
  assert.equal(icons('topic', undefined)[0][1], 'Local branch not checked');
  assert.equal(icons('topic', { ...BRANCH, found: false })[0][1], 'No such branch here');
  assert.equal(icons('topic', BRANCH, [RUN])[0][0], 'run');
});

test('the counters use observed work, and narrowing keeps ancestors only where needed', () => {
  const points = [point('q1', { blocking: true }), point('q2'), point('q3', { state: 'answered' })];
  const entries = [track('t1'), track('t2', { parent: 't1' }), track('t3', { parent: 't2' }), track('t4'), track('t5', { session: 's2' })];
  const roots = T.trackRoots(entries, points);
  const rows = new Map([
    ['t3', { branch: { ...BRANCH, ci: failedCI, dirty: 3 }, runs: [] }],
    ['t4', { branch: { ...BRANCH, only_here: 3, pr: { ...PR, state: 'merged' } }, runs: [] }],
    ['t5', { branch: { ...BRANCH, dirty: null, only_here: null }, runs: [] }],
  ]);
  const sessions = new Map([['s1', { runs: [] }], ['s2', { runs: [RUN] }]]);
  const { still, more, sent, failed, working, local } = T.overviewCounts(points, [...rows.values(), ...sessions.values()], [{ ...BRANCH, only_here: 2 }]);
  assert.deepEqual([still[0].id, more[0].id, sent[0].id, failed, working, local], ['q1', 'q2', 'q3', 1, 1, 2]);
  const visible = filter => T.narrowRoots(roots, rows, sessions, filter).map(r => [r.session, r.tracks.map(({ track }) => track.id)]);
  assert.deepEqual(visible('failed'), [['s1', ['t1', 't2', 't3']]]);
  assert.deepEqual(visible('local'), [['s1', ['t1', 't2', 't3']]]);
  assert.deepEqual(visible('working'), [['s2', []]]);
  assert.equal(T.narrowRoots(roots, rows, sessions, ''), roots);
});

test('the tree draws four columns, parent lines, state marks and a question outline on demand', async () => {
  const tracks = [track('t1'), track('t2', { parent: 't1' }), track('t3', { parent: 't2', branch: 'fix/checkout' }), track('t4')];
  list = LIST([point('q1', { track: 't3', blocking: true }), point('q2', { track: 't2' })], { tracks });
  work = { repo: 'r1', branches: { 'fix/checkout': { ...BRANCH, pr: PR, ci: failedCI } }, loose: [], more: 0, running: [], error: '', forge_error: '' };
  try {
    const { v, f, opened } = view();
    const map = v.el.querySelector('.tk-map');
    const row = id => f(`detail:${id}`).closest('.tk-row');
    v.show(); await later();
    assert.ok(v.el.classList.contains('closed'));
    assert.deepEqual(map.querySelector('.tk-columns').querySelectorAll('span').map(x => x.textContent), ['Work', 'Push', 'CI', 'Review']);
    assert.equal(row('session:s1').querySelector('.tk-icons').children.length, 0);
    assert.match(row('t3').textContent, /Waits for you/);
    assert.equal(row('t3').querySelectorAll('[role="img"]').length, 4);
    assert.equal(row('t3').querySelectorAll('[role="img"]')[2].attrs.title, 'CI: CI failed');
    assert.equal(row('t3').closest('.tk-piece').attrs.style, '--depth:3');
    assert.ok(row('t3').closest('.tk-piece').querySelector('.elbow'));
    assert.ok(row('t3').closest('.tk-piece').querySelector('.through'), 'a following sibling keeps the outer line going');
    assert.ok(!f('filter:working') && !f('filter:local') && !f('n-sent'), 'zero counters are omitted');
    f('filter:failed').listeners.click();
    assert.equal(f('filter:failed').attrs['aria-pressed'], 'true');
    assert.ok(f('detail:t1') && f('detail:t2') && f('detail:t3') && !f('detail:t4'));
    f('filter:failed').listeners.click();
    assert.ok(f('detail:t4'));
    f('filter:failed').listeners.click();
    f('filter:failed').focus();
    work.branches['fix/checkout'] = { ...BRANCH, pr: PR };
    v.sync({ open: 2, blocking: 1, v: 'b' }); await later();
    assert.ok(!f('filter:failed') && f('detail:t4'), 'the filter ends when its last match goes away');
    assert.equal(document.activeElement, f('settings'));
    f('n-open').listeners.click();
    assert.ok(!v.el.classList.contains('closed'));
    assert.ok(row('t2').classList.contains('sel') && !row('t3').classList.contains('sel'));
    f('questions:t3').listeners.click();
    assert.ok(row('t3').classList.contains('sel'));
    assert.equal(f('card:q1').attrs['aria-expanded'], 'true');
    f('close').listeners.click();
    assert.ok(v.el.classList.contains('closed') && !row('t3').classList.contains('sel'));
    assert.equal(document.activeElement, f('questions:t3'));
    const link = f('branch:t3:pr:compact');
    row('t3').listeners.click({ target: link });
    assert.equal(f('detail:t3').attrs['aria-expanded'], 'false');
    row('t3').listeners.click({ target: row('t3').querySelector('.tk-status') });
    assert.equal(f('detail:t3').attrs['aria-expanded'], 'true');
    assert.equal(document.activeElement, f('detail:t3'));
    f('conv:s1').listeners.click();
    assert.deepEqual(opened, ['s1']);
    f('questions:t3').listeners.click();
    list = LIST([point('q2', { track: 't2' })], { tracks });
    f('drop:q1').listeners.click();
    await later();
    assert.ok(row('t2').classList.contains('sel'), 'the outline follows the next card when the selected one is dismissed');
  } finally { work = null; }
});

test('branch facts stay available and the loose work is folded by default', async () => {
  list = LIST([], { tracks: [{ id: 't1', title: 'Coupons', parent: '', branch: 'feat/coupons', state: 'open', session: 's1', opened: at(1) }] });
  work = { repo: 'r1', branches: { 'feat/coupons': { ...BRANCH, worktree: 'coupons', dirty: 4, pr: PR } }, more: 0, error: '', forge_error: 'no login',
    loose: [{ ...BRANCH, branch: 'try/old', worktree: 'old', only_here: 2, sessions: ['s1'] }] };
  const { v, text, f } = view();
  v.sync({ open: 0, blocking: 0, v: 'a' }); v.show(); await later();
  assert.match(text(), /Coupons.*feat\/coupons.*in coupons.*PR #32 open.*4 files not committed/s);
  assert.match(text(), /Worktrees and branches.*1 only on this computer/s);
  assert.equal(f('loose').attrs['aria-expanded'], 'false');
  assert.doesNotMatch(text(), /try\/old/);
  f('filter:local').listeners.click();
  assert.equal(f('loose').attrs['aria-expanded'], 'true');
  assert.match(text(), /Worktrees and branches.*try\/old.*in old.*2 commits only here.*Checkout, working/s);
  assert.match(text(), /could not be read: no login/);
  const n = workAsked;
  v.sync({ open: 0, blocking: 0, v: 'a' }); await later();
  assert.equal(workAsked, n, 'not with every poll');
  const now = Date.now;
  Date.now = () => now() + 31000;
  try { v.sync({ open: 0, blocking: 0, v: 'a' }); await later(); assert.equal(workAsked, n + 1); v.hide(); Date.now = () => now() + 90000; v.sync({ open: 0, blocking: 0, v: 'a' }); await later(); } finally { Date.now = now; }
  assert.equal(workAsked, n + 1, 'nothing is read for a closed view');
  work = null;
});

test('a redraw restores focus to the same branch row and forge link', async () => {
  const track = { id: 't1', title: 'Coupons', parent: '', branch: 'feat/coupons', state: 'open', session: 's1', opened: at(1) };
  list = LIST([], { tracks: [track, { ...track, id: 't2', title: 'Coupon tests' }] });
  work = { repo: 'r1', branches: { 'feat/coupons': { ...BRANCH, pr: PR,
    ci: { status: 'running', web_url: 'https://example.com/checks', sha: 'a' } } }, loose: [], more: 0, error: '', forge_error: '' };
  try {
    const { v, f } = view();
    v.show(); await later();
    f('detail:t2').listeners.click();
    const link = f('branch:t2:ci');
    assert.ok(link);
    const map = v.el.querySelector('.tk-map');
    map.scrollTop = 73;
    link.focus();
    work.branches['feat/coupons'] = { ...work.branches['feat/coupons'], dirty: 2,
      ci: { ...work.branches['feat/coupons'].ci, status: 'success', web_url: 'https://example.com/new-checks' } };
    v.sync({ open: 0, blocking: 0, v: 'b' }); await later();
    assert.notEqual(f('branch:t2:ci'), link);
    assert.equal(f('branch:t2:ci').attrs.href, 'https://example.com/new-checks');
    assert.equal(document.activeElement, f('branch:t2:ci'), 'focus follows the new CI link in the second row');
    assert.equal(f('detail:t2').attrs['aria-expanded'], 'true');
    assert.equal(map.scrollTop, 73);
  } finally { work = null; }
});

test('running rows follow their track or session and their ages continue without a redraw', async t => {
  const now = Date.parse(at(30));
  t.mock.method(Date, 'now', () => now);
  const track = { id: 't1', title: 'Coupons', parent: '', branch: '', state: 'open', session: 's1', opened: at(1) };
  list = LIST([point('q1'), point('q2', { session: 's2', state: 'delivered' })], { tracks: [track] });
  const run = (label, more = {}) => ({ session: 's1', track: 't1', label, kind: 'command', model: '',
    since: now / 1000 - 720, usual: [660, 960], ...more });
  work = { repo: 'r1', branches: {}, loose: [{ ...BRANCH, branch: 'try/shipping', gone: true }], more: 0,
    error: '', forge_error: '', running_more: 3, running: [
      run('Inspect coupons', { kind: 'agent', model: 'claude-opus-5-6', usual: null }),
      run('Run checkout tests'), ...Array.from({ length: 6 }, (_, i) => run(`Command ${i + 1}`)),
      run('Watch the build', { track: '', kind: 'monitor', since: now / 1000 - 45, usual: null }),
      run('Review \u202e shipping', { track: '', kind: 'agent', model: 'future-model', since: 0, usual: null }),
      run('Inspect shipping', { session: 's2', track: '', since: 0, usual: null }),
    ] };
  try {
    const { v, f, text } = view({ session: id => id === 's2' ? { ...SESSION, title: 'Shipping' } : { ...SESSION, agent: 'Claude', model: 'known-model' } });
    v.sync({ open: 1, blocking: 0, v: 'a' }); v.show('r1:q1'); await later();
    const map = v.el.querySelector('.tk-map');
    const small = map.querySelector('.tiny');
    assert.equal(small.value, 720);
    assert.match(small.attrs['aria-label'], /Run checkout tests.*usual upper limit/);
    for (const id of ['session:s1', 't1', 'session:s2']) f(`detail:${id}`).listeners.click();
    f('loose').listeners.click();
    assert.match(text(), /Watch the build45 s.*Review \[U\+202E\] shippingSubagent · future-model.*Coupons.*Inspect couponsOpus 5\.6/s);
    assert.match(text(), /Run checkout tests12 min, usually 11 to 16 min.*Command 6.*And 3 more running/s);
    assert.match(text(), /Main agent · known-model/);
    assert.ok(map.querySelectorAll('progress').filter(e => !e.classList.contains('tiny')).length > 1);
    assert.match(text(), /Shipping.*Inspect shipping/s);
    assert.match(text(), /recent unmerged branches that no open track names.*try\/shippingRemote branch deleted/s);
    const currentBar = map.querySelector('.tiny');
    const box = f('text:q1');
    type(box, 'Half a sentence');
    box.focus();
    box.setSelectionRange(2, 6, 'forward');
    t.mock.method(Date, 'now', () => now + 250e3);
    v.sync({ open: 1, blocking: 0, v: 'a' });
    assert.match(text(), /Run checkout tests16 min, usually 11 to 16 min, Longer than usual/);
    assert.equal(map.querySelector('.tiny'), currentBar);
    assert.equal(currentBar.value, 960);
    await later();
    assert.equal(f('text:q1'), box);
    assert.equal(document.activeElement, box);
    assert.equal(box.value, 'Half a sentence');
    assert.deepEqual([box.selectionStart, box.selectionEnd], [2, 6]);
  } finally { work = null; }
});
