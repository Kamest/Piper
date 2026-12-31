// 9.155: ⋯ Redraw terminal takes the PTY size back on demand and reconnects a dead socket;
// __piperTermDiag() reports each view's input path (what reached it, what left, what was dropped and why).
// Loads the real compiled term.js; only xterm's addons, the socket and the browser globals are stubbed.
import './_sandbox.mjs';   // only inside the test sandbox (scripts/piper-sandbox.py)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const renderer = `
      export class Terminal {
        cols = 80; rows = 24; options = {}; modes = { mouseTrackingMode: "any" }; buffer = { active: { type: "normal" } };
        unicode = {}; queries = new Map(); textarea = null;
        parser = { registerOscHandler: (id, handler) => this.queries.set('osc' + id, handler), registerDcsHandler: ({intermediates, final}, handler) => this.queries.set('dcs' + intermediates + final, handler),
          registerCsiHandler: ({prefix, intermediates, final}, handler) => this.queries.set((prefix || '') + (intermediates || '') + final, handler) };
        loadAddon(a) { a.term = this; } registerLinkProvider() {} onScroll() {} onRender() {} attachCustomKeyEventHandler() {}
        onData(cb) { this.data = cb; } onBinary(cb) { this.binary = cb; } dispose() {} focus() { this.focused = true; } reset() {}
        refresh(a, b) { this.refreshed = [a, b]; }
        resize(c, r) { this.cols = c; this.rows = r; (globalThis.GRIDS ||= []).push(c + 'x' + r); }
        write(d, cb) { (globalThis.WRITES ||= []).push(d); cb?.(); }
      }
      export class FitAddon { fit() { this.term.cols = globalThis.PANE.cols; this.term.rows = globalThis.PANE.rows; } }
      export class WebglAddon {} export class Unicode11Addon {} export class WebLinksAddon {} export class SearchAddon {}
    `;
class Element extends EventTarget {
  isConnected = true; offsetParent = {}; className = 'x'; tagName = 'DIV';
  classList = { toggle() {}, add() {}, remove() {}, contains: () => false };
  setAttribute(k,v) { this[k]=v; }
  append() {} remove() {} contains(node) { return node === this; } querySelector() { return null; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 100 }; }
}
const win = new EventTarget();
const doc = new EventTarget();
let over = null;   // what elementFromPoint returns
Object.assign(doc, { createElement: () => new Element(), documentElement: {}, hidden: false, focused: true, activeElement: null });
doc.hasFocus = () => doc.focused;
doc.elementFromPoint = () => over;
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { platform: 'MacIntel' } });
globalThis.document = doc;
globalThis.location = { protocol: 'http:', host: 'piper.test' };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
globalThis.PANE = { cols: 124, rows: 47 };
let timers = [];
win.setTimeout = (fn) => { timers.push(fn); return timers.length; };
win.clearTimeout = () => {};
globalThis.window = win;
const flush = () => { while (timers.length) timers.shift()(); };
class FakeSocket {
  static OPEN = 1;
  static last;
  static count = 0;
  readyState = 1; sent = [];
  constructor() { FakeSocket.last = this; FakeSocket.count++; }
  send(m) { this.sent.push(typeof m === 'string' ? JSON.parse(m) : { bin: m.length }); }
  close() { this.readyState = 3; }
  server(msg) { this.onmessage({ data: JSON.stringify(msg) }); }
  resizes() { return this.sent.filter((m) => m.t === 'resize').map((m) => `${m.c}x${m.r}`); }
}
globalThis.WebSocket = FakeSocket;

const moduleUrl = new URL('../../piper/web/dist/term.js', import.meta.url);
const source = readFileSync(moduleUrl, 'utf8').replace(/from '([^']+)'/g, (_match, specifier) =>
  `from '${specifier.startsWith('@xterm/') ? 'data:text/javascript;base64,' + Buffer.from(renderer).toString('base64') : new URL(specifier, moduleUrl).href}'`);
const { TermView, termDiagText } = await import('data:text/javascript;base64,' + Buffer.from(source + '\n//# sourceURL=' + moduleUrl.href).toString('base64'));

function connected(id, options = {}) {
  const view = new TermView(id, '/project', { onRefused() {}, onExit() {}, onConnection() {}, onFile: async () => '', ...options });
  view.connect();
  const ws = FakeSocket.last;
  ws.onopen();
  ws.server({ t: 'hello', info: { cols: 124, rows: 47, tty: 0 } });
  flush();
  ws.server({ t: 'size', c: 124, r: 47 });
  ws.sent.length = 0;
  return { view, ws };
}

test('a phone shrank the PTY and this window yielded: Redraw takes the size back', () => {
  doc.focused = false;   // the PC window in the background while the phone is used
  const { view, ws } = connected('phone');
  ws.server({ t: 'size', c: 38, r: 32 });   // the phone fits the PTY to its narrow pane
  flush();
  assert.deepEqual(ws.resizes(), [], 'a window without focus does not fight');
  doc.focused = true;   // back at the PC, focus already in the window: no focus event
  assert.equal(view.term.cols, 38, 'the view follows the small PTY');
  ws.sent.length = 0;
  view.redraw();
  flush();
  assert.deepEqual(ws.resizes(), ['38x31', '124x47'], 'a real change for the PTY first, then this pane\'s size');
  assert.equal(view.term.cols, 124);
  assert.ok(view.term.focused, 'the keyboard goes to the terminal');
  view.dispose();
});

test('Redraw in sync still sends the size (SIGWINCH: Claude Code redraws) and bounces xterm\'s grid', () => {
  const { view, ws } = connected('sync');
  globalThis.GRIDS = [];
  view.redraw();
  flush();
  assert.deepEqual(globalThis.GRIDS, ['124x46'], 'one row less (never a column: full-width rules would wrap), then the fit');
  assert.equal(view.term.cols, 124, 'the fit brought the pane\'s width back');
  // Claude Code redraws (and re-sends its mouse / paste modes) only on a real size change: bounce the PTY too
  assert.deepEqual(ws.resizes(), ['124x46', '124x47'], 'one row shorter, then the pane\'s size again');
  assert.deepEqual(view.term.refreshed, [0, 45], 'every row of the bounced grid repainted');
  view.dispose();
});

test('Redraw claims its size; another focused window follows a claimed size instead of answering it', () => {
  doc.focused = true;
  const { view, ws } = connected('claim');
  view.redraw();
  flush();
  const sent = ws.sent.filter((m) => m.t === 'resize');
  assert.deepEqual(sent, [{ t: 'resize', c: 124, r: 46, claim: true }, { t: 'resize', c: 124, r: 47, used: true, claim: true }],
    'both Redraw resizes carry the claim');
  ws.sent.length = 0;
  globalThis.PANE = { cols: 124, rows: 47 };
  view.lastSize = '';   // a later ordinary fit claims nothing
  view.scheduleFit();
  flush();
  assert.deepEqual(ws.sent.filter((m) => m.t === 'resize'), [{ t: 'resize', c: 124, r: 47, used: true }], 'the claim is one-shot');
  view.dispose();

  // the phone, focused too: a claimed foreign size is followed, an unclaimed one answered once (9.55)
  const phone = connected('phone2');
  phone.view.reassertAt = 0;
  phone.ws.server({ t: 'size', c: 200, r: 50, claim: true });
  flush();
  assert.deepEqual(phone.ws.resizes(), [], 'no answer to a claim');
  assert.equal(phone.view.term.cols, 200, 'it follows the claimed PTY size');
  win.dispatchEvent(new Event('pointerdown'));
  flush();
  phone.ws.sent.length = 0;
  phone.view.reassertAt = 0;
  phone.ws.server({ t: 'size', c: 90, r: 30 });
  flush();
  assert.deepEqual(phone.ws.resizes(), ['124x47'], 'an unclaimed foreign size is still answered once');
  phone.view.dispose();
});

test('Redraw of a hidden view does not leave xterm one column short', () => {
  const { view, ws } = connected('hidden');
  view.el.offsetParent = null;
  globalThis.GRIDS = [];
  view.redraw();
  flush();
  assert.deepEqual(globalThis.GRIDS, [], 'no bounce while hidden: the fit cannot run');
  assert.deepEqual(ws.resizes(), []);
  view.dispose();
});

test('Redraw reconnects a closed socket at once instead of waiting for the backoff', () => {
  const { view, ws } = connected('dead');
  ws.readyState = 3;
  const before = FakeSocket.count;
  view.redraw();
  assert.equal(FakeSocket.count, before + 1, 'a new socket');
  assert.notEqual(FakeSocket.last, ws);
  view.dispose();
});

test('__piperTermDiag reports what reached the view, what left and what was dropped and why', () => {
  const { view, ws } = connected('diag');
  const diag = () => window.__piperTermDiag().find((d) => d.id === 'diag');
  let d = diag();
  assert.equal(d.socket, 'open');
  assert.equal(d.grid, '124x47');
  assert.equal(d.mouse, 'any');
  assert.equal(d.dropped, 0);
  assert.equal(d.sentAt, 0);

  view.term.data('x');
  d = diag();
  assert.ok(d.dataAt > 0 && d.sentAt > 0, 'typed and sent');
  assert.deepEqual(ws.sent.at(-1), { t: 'in', d: 'x' });

  ws.readyState = 3;   // closed without this view noticing yet
  view.term.data('y');
  view.term.binary('\x1b[<64;1;1M');
  d = diag();
  assert.equal(d.socket, 'closed');
  assert.equal(d.dropped, 2);
  assert.equal(d.dropWhy, 'socket closed');

  view.host.dispatchEvent(new Event('wheel'));
  view.host.dispatchEvent(new Event('keydown'));
  d = diag();
  assert.ok(d.wheelAt > 0 && d.keyAt > 0, 'the wheel and a key reached the view');

  over = new Element();   // something else lies over the terminal's centre
  over.tagName = 'DIV'; over.className = 'modal';
  assert.match(diag().top, /^div\.modal \(OVER the terminal\)$/);
  over = null;
  view.dispose();
});

test('Copy terminal diagnostics: this session first, every open view, no terminal content', () => {
  globalThis.matchMedia = () => ({ matches: true });
  const a = connected('other');
  const b = connected('mine');
  b.view.term.data('secret typed text');
  const out = JSON.parse(termDiagText('mine', [a.view, b.view], new Date('2026-11-01T10:00:00Z')));
  assert.equal(out.at, '2026-11-01T10:00:00.000Z');
  assert.equal(out.session, 'mine');
  assert.equal(out.standalone, true, 'the Dock web app');
  assert.deepEqual(out.terminals.map((t) => t.id), ['mine', 'other']);
  assert.equal(out.terminals[0].socket, 'open');
  assert.ok(out.terminals[0].sentAt > 0);
  assert.doesNotMatch(JSON.stringify(out), /secret typed text/);
  a.view.dispose(); b.view.dispose();
});

test('Redraw ends a dead-key composition that never finished; the diag shows it and the last key', () => {
  const { view } = connected('ime');
  const helper = { _isComposing: true, _isSendingComposition: false };
  view.term._core = { _compositionHelper: helper };
  view.term.textarea = { value: '\u02c7', blur() { this.blurred = true; } };
  const diag = () => window.__piperTermDiag().find((d) => d.id === 'ime');
  assert.equal(diag().composing, true);
  assert.equal(diag().textareaLength, 1);
  const key = new Event('keydown');
  Object.assign(key, { key: 'a', keyCode: 65, isComposing: true });
  view.host.dispatchEvent(key);
  flush();
  assert.match(diag().lastKey, /^letter keyCode=65 composing=true target=div\.thost active=none prevented=false$/, 'the kind of key, never the key');
  view.redraw();
  assert.equal(helper._isComposing, false, 'xterm takes keys again');
  assert.ok(view.term.textarea.blurred);
  assert.equal(view.term.textarea.value, '');
  assert.equal(diag().composing, false);
  view.dispose();
});

test('the modes piperd sends before a replay are written into the terminal; anything else is not', () => {
  const { view, ws } = connected('modes');
  globalThis.WRITES = [];
  ws.server({ t: 'modes', d: '\x1b[?1049h\x1b[?1000h\x1b[?2004h' });
  ws.server({ t: 'modes', d: '\x1b]52;c;ZXZpbA==\x07' });   // not a mode sequence
  ws.server({ t: 'modes', d: 'text' });
  assert.deepEqual(globalThis.WRITES, ['\x1b[?1049h\x1b[?1000h\x1b[?2004h']);
  view.dispose();
});

 test('SSH channel closure is persistent, blocks input and reconnects explicitly without replay', () => {
  const {view,ws}=connected('piper-ref:ssh-fixture:session:remote-one');
  const count=FakeSocket.count;
  ws.server({t:'channel-closed',error:'SSH terminal connection dropped'});
  assert.equal(view.channelClosed,true);
  assert.match(view.channelText.textContent,/Terminal channel closed/);
  assert.equal(view.channelButton.textContent,'Reconnect terminal');
  view.term.data('NEVER-REPLAY'); view.term.binary('NEVER-BINARY');
  assert.equal(ws.sent.some(m=>m.t==='in'||m.bin),false);
  view.connect(); assert.equal(FakeSocket.count,count,'returning to the pane cannot silently reconnect');
  view.channelButton.dispatchEvent(new Event('click'));
  assert.equal(FakeSocket.count,count+1);
  const next=FakeSocket.last; next.onopen();
  next.server({t:'hello',info:{cols:124,rows:47,tty:0}});flush();
  assert.equal(view.channelClosed,false);
  assert.equal(next.sent.some(m=>m.t==='in'||m.bin),false);
  view.term.data('NEW-INPUT');
  assert.equal(next.sent.at(-1).d,'NEW-INPUT');
  next.onclose({code:1011});
  assert.equal(view.channelClosed,true);
  view.channelButton.dispatchEvent(new Event('click'));
  FakeSocket.last.onclose({code:1011});
  assert.match(view.channelText.textContent,/Reconnect failed/);
  assert.equal(view.channelButton.disabled,false);
  view.dispose();
});

 test('remote authentication refusal restores an actionable reconnect banner', () => {
  const {view,ws}=connected('piper-ref:ssh-fixture:session:auth-one');
  ws.server({t:'channel-closed'});
  view.channelButton.dispatchEvent(new Event('click'));
  FakeSocket.last.onclose({code:4401});
  assert.equal(view.channelClosed,true);
  assert.equal(view.channelButton.disabled,false);
  assert.match(view.channelText.textContent,/Access refused.*Reload Piper/);
  view.dispose();
});
 test('service-mode exited input refusal is a process refusal, not SSH channel loss', () => {
  const {view,ws}=connected('piper-ref:service-fixture:session:service-one');
  ws.server({t:'refused',error:'exited'});
  assert.equal(view.channelClosed,false);
  view.dispose();
});

test('SSH-only exited input refusal uses the persistent channel recovery', async () => {
  const {hosts}=await import('../../piper/web/dist/environment.js');
  hosts.set('ssh-fixture',{host:{mode:'ssh'},online:true});
  const {view,ws}=connected('piper-ref:ssh-fixture:session:legacy-channel');
  try {
    ws.server({t:'refused',error:'exited'});
    assert.equal(view.channelClosed,true);
    assert.match(view.channelDetail.textContent,/Remote session may still be running/);
  } finally { view.dispose(); hosts.delete('ssh-fixture'); }
});

test('startup focus reports do not consume a paste with identical bytes', async () => {
  let locked = true;
  const {view, ws} = connected('focus-reports', { startupLocked: () => locked });
  try {
    ws.server({t:'hello', info:{cols:124, rows:47, tty:0, input_epoch:'start'}});
    flush();
    // xterm 6 setModePrivate reports current focus once per DECSET 1004.
    const set = view.term.queries.get('?h');
    assert.equal(set([1004, 1000, 1004]), false);
    view.term.data('\x1b[I');
    view.term.data('\x1b[O');
    assert.equal(view.diag().dataAt, 0);
    view.term.data('\x1b[I');
    assert.deepEqual(ws.sent.at(-1), {t:'in', d:'\x1b[I', seq:1, epoch:'start', report:true});
    ws.server({t:'input-ack', seq:1});
    // A renderer that emitted no reply cannot suppress a later input.
    assert.equal(set([1004]), false);
    await Promise.resolve();
    view.term.data('\x1b[O');
    assert.deepEqual(ws.sent.at(-1), {t:'in', d:'\x1b[O', seq:2, epoch:'start', report:true});
    ws.server({t:'refused', error:'locked'});
    locked = false;
    assert.equal(set([1004]), false);
    view.term.data('\r');
    assert.equal(ws.sent.filter(m => m.t === 'in').length, 2);
    assert.ok(ws.sent.some(m => m.t === 'input-hold'));
    assert.equal(ws.sent.some(m => m.t === 'input-resume'), false);
  } finally { view.dispose(); }
});

test('a startup lock suppresses only device queries, never user input or its recovery', () => {
  let locked = true;
  const {view, ws} = connected('device-queries', { startupLocked: () => locked });
  try {
    ws.server({t:'hello', info:{cols:124, rows:47, tty:0, input_epoch:'start'}});
    flush();
    // See the DA and deviceStatus handlers in vendor/xterm/xterm.mjs.
    for (const id of ['c', '>c', 'n', '?n']) assert.equal(view.term.queries.get(id)?.([id.endsWith('c') ? 0 : 6]), true, id);
    assert.equal(ws.sent.some(m => m.t === 'in'), false);
    // A user paste resembling a reply must still take the acknowledged input path.
    view.term.data('\x1b[?1;2c');
    assert.deepEqual(ws.sent.at(-1), {t:'in', d:'\x1b[?1;2c', seq:1, epoch:'start'});
    ws.server({t:'refused', error:'locked'});
    locked = false;
    for (const id of ['c', '>c', 'n', '?n']) assert.equal(view.term.queries.get(id)?.([0]), false, id);
    view.term.data('\r');
    assert.equal(ws.sent.filter(m => m.t === 'in').length, 1);
    assert.ok(ws.sent.some(m => m.t === 'input-hold'));
    assert.equal(ws.sent.some(m => m.t === 'input-resume'), false);
  } finally { view.dispose(); }
});

test('a missing digit or unacknowledged paste blocks Enter across reconnect until the user checks this PTY', () => {
  for (const lost of ['offline', 'in flight']) {
    const {view,ws}=connected('input-'+lost);
    const hello = {t:'hello',info:{cols:124,rows:47,tty:0,input_epoch:'run-1'}};
    ws.server(hello);
    view.term.data('mark 4');
    assert.deepEqual(ws.sent.at(-1),{t:'in',d:'mark 4',seq:1,epoch:'run-1'});
    ws.server({t:'input-ack',seq:1});
    if (lost==='in flight') view.term.data('2\r');
    ws.close(); ws.onclose({code:1006});
    if (lost==='offline') view.term.data('2');
    flush();
    const next=FakeSocket.last;next.onopen();next.server(hello);
    view.term.data('\r');
    assert.equal(next.sent.some(m=>m.t==='in'),false);
    assert.match(view.channelText.textContent,/input/i);
    assert.equal(next.sent.at(-1).t,'input-hold');
    next.server({t:'input-held',hold:'confirm-1',epoch:'run-1'});
    view.channelButton.dispatchEvent(new Event('click'));
    assert.equal(next.sent.at(-1).t,'input-resume');
    view.term.data('\r');
    assert.equal(next.sent.some(m=>m.t==='in'),false);
    next.server({t:'input-resumed',hold:'confirm-1',epoch:'run-1'});
    view.term.data('2');
    assert.deepEqual(next.sent.filter(m=>m.t==='in').map(m=>m.d),['2']);
    view.dispose();
  }
});

test('a lost focus or mouse report never asks the user to check the terminal', () => {
  const hello = {t:'hello',info:{cols:124,rows:47,tty:0,input_epoch:'run-1'}};
  // the encodings of vendor/xterm/xterm.mjs: _handleTextAreaFocus/Blur, SGR through onData, DEFAULT through onBinary
  const reports = [['data','\x1b[I'],['data','\x1b[O'],['data','\x1b[<35;12;7M'],['data','\x1b[<0;12;7m'],['binary','\x1b[M #$']];
  for (const [i,[via,bytes]] of reports.entries()) for (const lost of ['in flight','offline']) {
    const {view,ws}=connected('report-'+i+lost);
    ws.server(hello);
    if (lost==='in flight') { view.term[via](bytes); assert.equal(ws.sent.at(-1).seq,1); }
    ws.close(); ws.onclose({code:1006});
    if (lost==='offline') view.term[via](bytes);
    flush();
    const next=FakeSocket.last;next.onopen();next.server(hello);
    assert.equal(view.inputUncertain,false,lost+' '+JSON.stringify(bytes));
    view.term.data('x');
    assert.deepEqual(next.sent.filter(m=>m.t==='in').map(m=>m.d),['x']);
    view.dispose();
  }
});

// What vendor/xterm/xterm.mjs answers by itself: Claude Code sends DA1 at every start, Codex asks for the colours and the cursor.
const REPLIES = [['c','\x1b[?1;2c'],['>c','\x1b[>0;276;0c'],['n','\x1b[1;1R'],['?n','\x1b[?1;1R'],['$p','\x1b[4;2$y'],['?$p','\x1b[?2026;2$y'],
  ['dcs$q','\x1bP1$r0m\x1b\\'],['osc10','\x1b]10;rgb:ffff/ffff/ffff\x1b\\'],['osc11','\x1b]11;rgb:0000/0000/0000\x1b\\']];
const answer = (view, [query, bytes]) => { assert.equal(view.term.queries.get(query)([0]),false,query); view.term.data(bytes); };

test('a lost answer of the terminal to a query never asks the user to check the terminal', async () => {
  const hello = {t:'hello',info:{cols:124,rows:47,tty:0,input_epoch:'run-1'}};
  for (const reply of REPLIES) {
    const {view,ws}=connected('answer-'+reply[0]);
    ws.server(hello);
    answer(view,reply);
    assert.deepEqual(ws.sent.at(-1),{t:'in',d:reply[1],epoch:'run-1',seq:1,report:true});
    await Promise.resolve();
    ws.close(); ws.onclose({code:1006}); flush();
    const next=FakeSocket.last;next.onopen();next.server(hello);
    assert.equal(view.inputUncertain,false,reply[0]);
    view.term.data(reply[1]);   // the same bytes pasted by the user are still input
    assert.equal(next.sent.at(-1).report,undefined);
    view.dispose();
  }
});

test('the replayed queries of an ended session send nothing and Continue starts without the warning', async () => {
  const refused=[];
  const {view,ws}=connected('answer-ended',{onRefused:(why)=>refused.push(why)});
  ws.server({t:'hello',info:{cols:124,rows:47,tty:0,input_epoch:'run-1',alive:false}});
  for (const reply of REPLIES) answer(view,reply);   // parsed before the exit event of a long replay
  await Promise.resolve();
  assert.equal(ws.sent.some(m=>m.t==='in'),false);
  assert.deepEqual([view.inputUncertain,refused],[false,[]]);
  ws.server({t:'exit',rc:0});
  view.term.data('a');   // a key: told once, surely not delivered
  assert.equal(ws.sent.some(m=>m.t==='in'||m.t==='input-hold'),false);
  assert.deepEqual([view.inputUncertain,refused],[false,['exited']]);
  ws.server({t:'respawn',input_epoch:'run-2'});
  view.term.data('b');
  assert.deepEqual(ws.sent.at(-1),{t:'in',d:'b',epoch:'run-2',seq:1});
  view.dispose();
});

test('a key the ending process refused is not asked about in the process that replaces it', () => {
  const {view,ws}=connected('refused-respawn');
  ws.server({t:'hello',info:{cols:124,rows:47,tty:0,input_epoch:'run-1',alive:true}});
  view.term.data('a');
  ws.server({t:'refused',error:'exited'});
  ws.server({t:'input-held',hold:'h1',epoch:'run-1'});
  assert.equal(view.inputUncertain,true);
  ws.server({t:'exit',rc:0});
  ws.server({t:'respawn',input_epoch:'run-2'});
  assert.equal(view.inputUncertain,false);
  view.term.data('b');
  assert.deepEqual(ws.sent.at(-1),{t:'in',d:'b',epoch:'run-2',seq:2});
  view.dispose();
});

test('a report after an unconfirmed key does not hide that the key may be lost', () => {
  const hello = {t:'hello',info:{cols:124,rows:47,tty:0,input_epoch:'run-1'}};
  const {view,ws}=connected('report-after-key');
  ws.server(hello);
  view.term.data('\x1b[I'); view.term.data('2'); view.term.data('\x1b[O');
  ws.server({t:'input-ack',seq:1});
  ws.close(); ws.onclose({code:1006}); flush();
  const next=FakeSocket.last;next.onopen();next.server(hello);
  assert.equal(view.inputUncertain,true);
  view.dispose();
});

test('a mouse report over an ended or starting process is not sent to be refused', () => {
  let locked=true;
  const {view,ws}=connected('report-refused',{startupLocked:()=>locked});
  ws.server({t:'hello',info:{cols:124,rows:47,tty:0,input_epoch:'run-1'}});
  view.term.data('\x1b[<35;12;7M');
  locked=false;
  ws.server({t:'exit',rc:0});
  view.term.data('\x1b[<35;12;7M'); view.term.data('\x1b[O'); view.term.binary('\x1b[M #$');
  assert.equal(ws.sent.some(m=>m.t==='in'),false);
  assert.equal(view.inputUncertain,false);
  view.dispose();
});

test('a PTY host without acknowledgements asks only about input that did not leave', () => {
  {   // typed and sent, then piperd restarts: nothing is known to be missing, so nothing covers the terminal
    const {view,ws}=connected('input-legacy-sent');
    const hello={t:'hello',info:{cols:124,rows:47,tty:0}};
    ws.server(hello);
    view.term.data('mark 4');
    ws.close(); ws.onclose({code:1006}); flush();
    const next=FakeSocket.last;next.onopen();next.server(hello);
    assert.equal(view.inputUncertain,false);
    view.term.data('\r');
    assert.deepEqual(next.sent.filter(m=>m.t==='in').map(m=>m.d),['\r']);
    view.dispose();
  }
  const {view,ws}=connected('input-legacy');
  const hello={t:'hello',info:{cols:124,rows:47,tty:0}};
  ws.server(hello);
  view.term.data('mark 4');
  assert.equal(ws.sent.at(-1).d,'mark 4');
  ws.close(); ws.onclose({code:1006});
  view.term.data('2');   // typed while disconnected: this one is lost
  flush();
  const next=FakeSocket.last;next.onopen();next.server(hello);
  view.term.data('\r');
  assert.equal(next.sent.some(m=>m.t==='in'),false);
  assert.match(view.channelText.textContent,/input/i);
  view.channelButton.dispatchEvent(new Event('click'));
  view.term.data('2');
  assert.deepEqual(next.sent.filter(m=>m.t==='in').map(m=>m.d),['2']);
  view.dispose();
});
