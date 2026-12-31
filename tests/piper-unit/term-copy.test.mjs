// Exercise TermView's real event handlers; only its rendering addons and browser APIs are stubbed.
import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const renderer = `
      export class Terminal {
        options = {}; unicode = {}; parser = { registerOscHandler: (_n, fn) => { this.osc = fn; }, registerCsiHandler() {}, registerDcsHandler() {} };
        selection = ''; loadAddon() {} registerLinkProvider() {} onScroll() {} onRender() {}
        attachCustomKeyEventHandler(fn) { this.key = fn; }
        onData(fn) { this.input = fn; } onBinary(fn) { this.binary = fn; }
        hasSelection() { return !!this.selection; } getSelection() { return this.selection; }
        dispose() {} focus() {} reset() {}
      }
      export class FitAddon {} export class WebglAddon {} export class Unicode11Addon {}
      export class WebLinksAddon {} export class SearchAddon {}
    `;
class Element extends EventTarget {
  classList = {add() {}, remove() {}, toggle() {}};
  setAttribute(k,v) { this[k]=v; }
  style = {}; select() {} focus() {}
  append() {} remove() {} contains(node) { return node === this; }
}
globalThis.HTMLElement = Element;
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { platform: 'MacIntel' } });
globalThis.document = { createElement: () => new Element(), documentElement: {}, addEventListener() {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
globalThis.ClipboardItem = class { constructor(data) { this.data = data; } };
let timeout;
globalThis.window = {
  addEventListener() {},
  removeEventListener() {},
  setTimeout(fn) { timeout = fn; return 1; }, clearTimeout() { timeout = undefined; },
};
// Load the entire compiled module, replacing renderer imports only (no method extraction).
const moduleUrl = new URL('../../piper/web/dist/term.js', import.meta.url);
const source = readFileSync(moduleUrl, 'utf8').replace(/from '([^']+)'/g, (_match, specifier) =>
  `from '${specifier.startsWith('@xterm/') ? 'data:text/javascript;base64,' + Buffer.from(renderer).toString('base64') : new URL(specifier, moduleUrl).href}'`);
const { TermView, TERM_FLAGS, terminalBufferText } = await import('data:text/javascript;base64,' + Buffer.from(source + '\n//# sourceURL=' + moduleUrl.href).toString('base64'));
const tick = () => new Promise(setImmediate);
const osc = (text) => 'c;' + Buffer.from(text).toString('base64');
const key = (key, mods = {}) => ({ type: 'keydown', key, ctrlKey: false, altKey: false, shiftKey: false, metaKey: false, preventDefault() { this.prevented = true; }, ...mods });

test('touch copy reads local buffer, rejoins wraps and bounds logical lines and UTF-8 bytes', () => {
  const buffer = rows => ({ length: rows.length, getLine: i => rows[i] && ({
    isWrapped: !!rows[i][1], translateToString: trim => trim ? rows[i][0].trimEnd() : rows[i][0],
  }) });
  assert.deepEqual(terminalBufferText(buffer([['first '], ['continued', true], ['second'], ['']])),
    { text: 'first continued\nsecond', lines: 2, trimmed: false });
  const bounded = terminalBufferText(buffer(Array.from({length: 2100}, (_, i) => [String(i)])));
  assert.equal(bounded.lines, 2000);
  assert.equal(bounded.text.split('\n')[0], '100');
  assert.equal(bounded.trimmed, true);
  const unicode = terminalBufferText(buffer([['🙂'.repeat(100000)]]));
  assert.ok(new TextEncoder().encode(unicode.text).length <= 256 * 1024);
  assert.equal(unicode.text.includes('\ufffd'), false, 'never split a UTF-8 character');
  assert.equal(unicode.trimmed, true);
});

function setup(write) {
  const calls = [], notices = [];
  navigator.clipboard = {
    write: write ?? (async (items) => { calls.push(await items[0].data['text/plain']); }),
    writeText: async (text) => { calls.push(text); },
  };
  const view = new TermView('test', '/project', { onRefused: (...args) => notices.push(args) });
  return { view, calls, notices };
}

test('Safari refuses write() at once after a cancelled one: the arriving selection is written without a toast', async () => {
  // Live Safari 27 log: the item of a plain click is rejected after COPY_WAIT_MS, the next write()
  // fails in 1 ms with NotAllowedError, its OSC 52 arrives ~10 ms later and writeText() succeeds.
  const { view, calls, notices } = setup(async () => { throw new DOMException('refused', 'NotAllowedError'); });
  view.host.dispatchEvent(new Event('mouseup'));
  await tick();
  view.term.osc(osc('Grüße aus Köln'));
  await tick();
  assert.deepEqual(notices, [], 'a successful second attempt must not toast');
  assert.deepEqual(calls, ['Grüße aus Köln']);
});

test('early rejection with writeText denied too is reported when the selected UTF-8 text arrives; Copy retries', async () => {
  const { view, calls, notices } = setup(async () => { throw new Error('NotAllowedError'); });
  let denied = 0;
  navigator.clipboard.writeText = async () => { denied++; throw new DOMException('denied', 'NotAllowedError'); };
  view.host.dispatchEvent(new Event('mouseup'));
  await tick();
  assert.equal(notices.length, 0, 'an ordinary click with no OSC52 must stay quiet');
  view.term.osc(osc('Grüße aus Köln'));
  await tick();
  assert.equal(denied, 1);
  assert.equal(notices.length, 1, 'early write failure must not disappear');
  assert.equal(notices[0][1].label, 'Copy');
  navigator.clipboard.writeText = async (text) => { calls.push(text); };
  notices[0][1].run();
  await tick();
  assert.deepEqual(calls, ['Grüße aus Köln']);
});

test('late rejection retries writeText; a failed retry stays visible, without unhandled rejections', async () => {
  let rejectWrite;
  const { view, calls, notices } = setup(() => new Promise((_r, reject) => { rejectWrite = reject; }));
  view.host.dispatchEvent(new Event('mouseup'));
  view.term.osc(osc('selection'));
  rejectWrite(new Error('NotAllowedError'));
  await tick();
  assert.deepEqual(notices, []);
  assert.deepEqual(calls, ['selection']);
  navigator.clipboard.writeText = async () => { throw new Error('still denied'); };
  view.host.dispatchEvent(new Event('mouseup'));
  view.term.osc(osc('again'));
  rejectWrite(new Error('NotAllowedError'));
  await tick();
  assert.equal(notices.length, 1);
  notices[0][1].run();
  await tick();
  assert.equal(notices.length, 2);
});

test('Cmd+C repeats the TUI selection after automatic copy, never sends input; native selection wins', async () => {
  const { view, calls } = setup();
  view.host.dispatchEvent(new Event('mouseup'));
  view.term.osc(osc('Codex selection'));
  await tick();
  calls.length = 0; // another app replaced the clipboard
  const event = key('c', { metaKey: true });
  assert.equal(view.term.key(event), false);
  assert.equal(event.prevented, true);
  await tick();
  assert.deepEqual(calls, ['Codex selection']);
  view.term.selection = 'xterm selection';
  view.term.key(key('c', { metaKey: true }));
  await tick();
  assert.deepEqual(calls, ['Codex selection', 'xterm selection']);
  assert.equal(view.term.key(key('c', { ctrlKey: true })), true, 'Ctrl+C on Mac stays interrupt');
});

test('a fresh mouse selection or terminal input invalidates cached text', async () => {
  for (const invalidate of [
    view => view.host.dispatchEvent(new Event('mousedown')),
    view => view.term.key(key('x')),
    view => view.term.key(key('Escape')),
  ]) {
    const { view, calls } = setup();
    view.term.osc(osc('old selection'));
    await tick();
    calls.length = 0;
    invalidate(view);
    const event = key('c', { metaKey: true });
    assert.equal(view.term.key(event), true);
    await tick();
    assert.deepEqual(calls, [], 'Cmd+C must not restore obsolete text');
  }
});

test('mouse reports keep the gesture armed; modifier keys preserve the TUI selection', async () => {
  const { view, calls } = setup();
  view.host.dispatchEvent(new Event('mouseup'));
  view.term.input('\x1b[<0;10;5m');
  view.term.binary('\x1b[M#!!');
  assert.ok(view.pendingCopy);
  view.term.osc(osc('mouse selection'));
  await tick();
  view.term.key(key('Meta', { metaKey: true }));
  view.term.key(key('c', { metaKey: true }));
  await tick();
  assert.deepEqual(calls, ['mouse selection', 'mouse selection']);
});

test('plain clicks expire quietly; disposal cancels a pending write', async () => {
  const { view, calls, notices } = setup();
  view.host.dispatchEvent(new Event('mouseup'));
  timeout();
  await tick();
  assert.deepEqual(notices, []);
  view.host.dispatchEvent(new Event('mouseup'));
  view.dispose();
  await tick();
  assert.equal(view.pendingCopy, null);
  assert.deepEqual(calls, []);
});

test('early denial followed by an ordinary click timeout stays quiet and handled', async () => {
  const { view, notices } = setup(async () => { throw new Error('denied'); });
  view.host.dispatchEvent(new Event('mouseup'));
  await tick();
  timeout();
  await tick();
  assert.deepEqual(notices, []);
});

test('Enter keeps the optional /copy gesture armed after invalidating the previous selection', async () => {
  const { view, calls } = setup();
  TERM_FLAGS.armEnter = true;
  try {
    view.term.key(key('Enter'));
    assert.ok(view.pendingCopy);
    view.term.osc(osc('command output'));
    await tick();
    assert.deepEqual(calls, ['command output']);
  } finally { TERM_FLAGS.armEnter = false; }
});

test('replayed OSC52 never replaces the clipboard or leaves a cached selection', async () => {
  const { view, calls } = setup();
  view.replaying = true;
  view.term.osc(osc('historical secret'));
  assert.equal(view.term.key(key('c', { metaKey: true })), true);
  await tick();
  assert.deepEqual(calls, []);
});

test('reconnect and respawn discard the previous selection before replay/reset', async () => {
  globalThis.location = { protocol: 'http:', host: 'localhost' };
  globalThis.WebSocket = class { close() {} };
  const { view, calls } = setup();
  view.term.osc(osc('before reconnect'));
  await tick();
  view.connect();
  assert.equal(view.term.key(key('c', { metaKey: true })), true);
  view.replaying = false;
  view.term.osc(osc('before respawn'));
  await tick();
  calls.length = 0;
  view.ws.onmessage({ data: JSON.stringify({ t: 'respawn' }) });
  assert.equal(view.term.key(key('c', { metaKey: true })), true);
  await tick();
  assert.deepEqual(calls, []);
});

test('Copy retry uses a gesture-based fallback when Clipboard API remains denied', async () => {
  const { view, notices } = setup(async () => { throw new DOMException('denied', 'NotAllowedError'); });
  let copied = '', removed = false, restored = false;
  const originalCreate = document.createElement;
  document.activeElement = Object.assign(new Element(), { focus() { restored = true; } });
  document.body = { append(el) { copied = el.value; } };
  document.createElement = () => Object.assign(new Element(), { remove() { removed = true; } });
  document.execCommand = command => command === 'copy';
  navigator.clipboard.writeText = async () => { throw new DOMException('denied', 'NotAllowedError'); };
  try {
    view.host.dispatchEvent(new Event('mouseup'));
    view.term.osc(osc('Grüße aus Köln'));
    await tick();
    notices[0][1].run();
    await tick();
    assert.equal(copied, 'Grüße aus Köln');
    assert.equal(notices.length, 1, 'successful fallback must not report another refusal');
    assert.ok(removed);
    assert.ok(restored);
  } finally {
    document.createElement = originalCreate;
    delete document.execCommand;
    delete document.body;
    delete document.activeElement;
  }
});


test('clipboard denial uses its own notification instead of reporting refused terminal input', async () => {
  const { view, notices } = setup();
  const copyNotices = [];
  view.ev.onCopyFailed = (...args) => copyNotices.push(args);
  navigator.clipboard.writeText = async () => { throw new DOMException('denied', 'NotAllowedError'); };
  view.term.osc(osc('selected text'));
  await tick();
  assert.equal(notices.length, 0);
  assert.equal(copyNotices.length, 1);
  assert.match(copyNotices[0][0], /Click Copy to retry/);
  assert.equal(copyNotices[0][1].label, 'Copy');
});

const mouse = (type, button = 0) => Object.assign(new Event(type), { button });

test('Codex leaves the mouse to xterm: its native selection is copied on release, once and without an armed write', async () => {
  const { view, calls, notices } = setup();
  view.host.dispatchEvent(mouse('mousedown'));
  view.term.selection = 'Codex answer';
  view.host.dispatchEvent(mouse('mouseup'));
  await tick();
  assert.deepEqual(calls, ['Codex answer']);
  assert.equal(view.pendingCopy, null, 'no OSC 52 is awaited, so nothing can reject later');
  assert.deepEqual(notices, []);
});

test('a drag released outside the terminal copies too; a blank selection and other buttons do not', async () => {
  const { view, calls } = setup();
  const drag = (text, button = 0) => {
    view.host.dispatchEvent(mouse('mousedown', button));
    view.term.selection = text;
    view.releaseMouse({ button, target: new Element() });
  };
  drag('outside'); drag('  \n '); drag('right click', 2);
  view.releaseMouse({ button: 0, target: new Element() });   // a release without a press here
  await tick();
  assert.deepEqual(calls, ['outside']);
});

test('under a TUI that tracks the mouse an older Option selection is not copied again: its OSC 52 is', async () => {
  const { view, calls } = setup();
  view.term.modes = { mouseTrackingMode: 'any' };
  view.term.selection = 'older';
  view.host.dispatchEvent(mouse('mousedown'));
  view.host.dispatchEvent(mouse('mouseup'));
  view.term.osc(osc('from the TUI'));
  await tick();
  assert.deepEqual(calls, ['from the TUI']);
  view.host.dispatchEvent(mouse('mousedown'));
  view.term.selection = 'a new Option selection';
  view.host.dispatchEvent(mouse('mouseup'));
  await tick();
  assert.deepEqual(calls, ['from the TUI', 'a new Option selection']);
});

/** a mounted view whose own element takes the drop / paste, with the paths that reach the prompt */
function dropSetup(onFile) {
  globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
  const { view, notices } = setup();
  const pasted = [], classes = new Set();
  Object.assign(view.el, { classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), toggle() {} } });
  view.host.classList = view.el.classList;
  view.host.querySelector = () => null;
  view.term.open = () => {}; view.term.paste = (t) => pasted.push(t);
  view.connect = view.scheduleFit = () => {};
  view.ev.onFile = onFile ?? (async (f) => '/drop/' + f.name);
  view.mount(new Element());
  return { view, notices, pasted, classes };
}
const file = (name, type = '') => ({ name, type, size: 1 });
const transfer = (files, dirs = []) => ({ types: ['Files'], files, items: files.map((f) => ({ kind: 'file', type: f.type, getAsFile: () => f,
  webkitGetAsEntry: () => ({ name: f.name, isDirectory: dirs.includes(f.name) }) })) });
const send = (view, type, props) => {
  const e = Object.assign(new Event(type, { cancelable: true }), props);
  view.el.dispatchEvent(e);
  return e;
};

test('files of any type dropped on the terminal: one paste of their paths, no Enter', async () => {
  const { view, pasted, classes, notices } = dropSetup();
  assert.ok(send(view, 'dragover', { dataTransfer: transfer([]) }).defaultPrevented);
  assert.ok(classes.has('droptarget'));
  const e = send(view, 'drop', { dataTransfer: transfer([file('report.xlsx'), file('shot.png', 'image/png')]) });
  await tick();
  assert.ok(e.defaultPrevented);
  assert.equal(classes.has('droptarget'), false);
  assert.deepEqual(pasted, ['/drop/report.xlsx /drop/shot.png ']);
  assert.deepEqual(notices, []);
});

test('a dropped folder or a failed upload says so, pastes nothing and never lets the browser open the file', async () => {
  const { view, pasted, notices } = dropSetup(async () => { throw new Error('big.zip is larger than 50 MiB'); });
  assert.ok(send(view, 'drop', { dataTransfer: transfer([file('reports')], ['reports']) }).defaultPrevented);
  assert.ok(send(view, 'drop', { dataTransfer: transfer([file('big.zip')]) }).defaultPrevented);
  await tick();
  assert.deepEqual(pasted, []);
  assert.match(notices[0][0], /reports is a folder/);
  assert.match(notices[1][0], /larger than 50 MiB/);
});

test('files copied in Finder paste like a drop; text stays with xterm, a picture in two formats goes once', async () => {
  const { view, pasted } = dropSetup();
  send(view, 'paste', { clipboardData: transfer([file('a.xlsx'), file('b.csv')]) });
  await tick();
  assert.equal(send(view, 'paste', { clipboardData: { files: [], items: [{ kind: 'string', type: 'text/plain' }] } }).defaultPrevented, false);
  send(view, 'paste', { clipboardData: transfer([file('image.png', 'image/png'), file('image.tiff', 'image/tiff')]) });
  await tick();
  assert.deepEqual(pasted, ['/drop/a.xlsx /drop/b.csv ', '/drop/image.png ']);
});

test('a host shell takes no upload: files copied in Finder still paste as text there', async () => {
  const { view, pasted, notices } = dropSetup(async () => { throw new Error('not to a host shell'); });
  view.id = 'host-1';
  assert.equal(send(view, 'paste', { clipboardData: transfer([file('a.xlsx')]) }).defaultPrevented, false);
  await tick();
  assert.deepEqual([pasted, notices], [[], []]);
});
