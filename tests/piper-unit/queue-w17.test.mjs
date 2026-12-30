// node --test: compact session list and its metadata.
import './_sandbox.mjs';   // only inside the test sandbox
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { buildQueue, capChips, closableChip, rowChips, rowSummary } from '../../piper/web/dist/queue.js';

const SRC = new URL('../../piper/web/src/', import.meta.url);
const read = (f) => readFileSync(new URL(f, SRC), 'utf8');
const css = readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8');

const NOW = 1_800_000_000;
const sess = (id, extra = {}) => ({ id, kind: 'project', project: 'team-x/demo', path: '/p/demo', title: id, task: '', state: 'working', phase: '', detail: '',
  created: NOW - 3600, pid: 1, instance: null, blocks: [], attest: null, rc: null, origin: 'gui', claude_session: null, gitlab: [], profile: null,
  hidden: false, notice: '', claude_mode: 'session', task_sent: true, network: {}, watch: [], since: NOW - 240, ...extra });
const act = (key, level, source, subject, extra = {}) => ({ key, kind: 'action', level, source, title: key, body: '', quote: null, subject,
  since: NOW - 100, actions: [], ...extra });
const input = (over = {}) => ({ sessions: [], actions: [], events: [], seen: 0, board: new Map(), unseen: new Set(), pins: new Set(), order: [],
  label: (s) => s, now: NOW, ...over });

test('compact sessions keep search visible and ignore obsolete stored filters', () => {
  const q = read('queue.ts');
  const head = q.slice(q.indexOf('function head('), q.indexOf('function secHead('));
  assert.doesNotMatch(q, /piper\.queue\.filter|searchOpen|q-filters/);
  assert.match(head, /placeholder: 'Find a session…'/);
  assert.match(head, /'aria-label': 'new session'/);
  assert.match(head, /deps\.palette\(\)/);
  assert.match(head, /h\('h2', \{\}, document\.body\.classList\.contains\('phone-shell'\) \? 'Sessions' : 'Overview'\)/);
  assert.match(head, /'aria-label': 'collapse to the strip'/);
  assert.match(head, /deps\.fold/);
  assert.match(head, /\+ Session/);
  assert.match(css, /\.q-collapse svg \{[^}]*width: 16px;[^}]*stroke: currentColor/);
  assert.doesNotMatch(read('main.ts'), /class: `dh-state/);
});

test('W17 rowChips: project · issue · L5 · subagents · shells · monitors · terminal · text held', () => {
  const s = sess('s', { issue: { iid: 42, type: 'issue', title: 'VAT' }, watch: ['/a', '/b'], subagents: { a: 'x', b: 'y' },
    background_tasks: { t1: 'shell', t2: 'monitor', t3: 'monitor' }, tty: true, hold: 'draft' });
  assert.deepEqual(rowChips(s, undefined).map((c) => c.label),
    ['team-x/demo', '#42', 'L5 · 2', '2 subagents', '1 shell', '2 monitors', 'terminal', 'text held']);
  assert.equal(rowChips(s, undefined)[0].proj, true, 'the project chip is marked: a group header drops it');
  assert.deepEqual(rowChips(sess('g', { kind: 'advisor' }), undefined).map((c) => c.label), ['all projects']);
  assert.deepEqual(rowChips(sess('o', { subagents: { a: 'x' } }), undefined).map((c) => c.label), ['team-x/demo', '1 subagent']);
  assert.equal(rowChips(s, undefined, [{ label: 'team-x/demo #42', cls: 'link' }]).some((c) => c.label === '#42'), false, 'a GitLab item\'s issue is not repeated');
});

test('waiting detail: a background task chip says what runs and for how long, the to-do list its progress', () => {
  const s = sess('w', { background_tasks: { b1: 'shell', m1: 'monitor', m2: 'monitor' },
    background_detail: { b1: { label: 'Run the full Maven test suite', since: NOW - 720 }, m1: { label: 'Pipeline #48 finishing', since: NOW - 300 },
      m2: { label: 'Deploy to test', since: NOW - 30 } },
    progress: { done: 2, total: 4, step: 'Checking the chip in the browser' } });
  const q = buildQueue(input({ sessions: [s] }));
  const chips = q.running[0].chips;
  assert.deepEqual(chips.map((c) => c.label), ['Run the full Maven test suite · 12 min', 'Pipeline #48 finishing +1 · 5 min', '2/4 done'],
    'the (oldest) task\'s description is visible text (the phone has no hover), the others a count and the tooltip');
  const ended = rowChips({ ...s, state: 'exited' }, undefined, [], 'w', NOW).map((c) => c.label);
  assert.deepEqual(ended, ['team-x/demo'], 'an ended session keeps its last tasks in its record: no ticking age, no progress');
  assert.equal(chips[1].title, 'Claude background monitors running: Pipeline #48 finishing (5 min) · Deploy to test (now)');
  assert.match(chips[2].title, /2 of 4 done · now: Checking the chip in the browser/);
  const long = rowChips(sess('l', { background_tasks: { b: 'shell' }, background_detail: { b: { label: 'x'.repeat(60), since: 0 } } }), undefined, [], 'l', NOW);
  assert.equal(long[1].label, 'x'.repeat(39) + '…', 'a long description is cut, an unknown start shows no age');
  const emoji = rowChips(sess('e', { background_tasks: { b: 'shell' }, background_detail: { b: { label: 'x'.repeat(38) + '👨'.repeat(4), since: 0 } } }), undefined, [], 'e', NOW);
  assert.equal(emoji[1].label, 'x'.repeat(38) + '…', 'the cut never leaves a lone surrogate');
  const finished = rowChips(sess('f', { progress: { done: 4, total: 4, step: '' } }), undefined, [], 'f', NOW);
  assert.deepEqual(finished.map((c) => c.label), ['team-x/demo'], 'a finished list is no longer a chip');
  const reported = rowChips(sess('r', { agent: 'codex', progress: { done: 3, total: 5, step: 'docs', src: 'line', since: NOW - 1200 } }), undefined, [], 'r', NOW);
  assert.equal(reported[1].label, '3/5 done', 'a progress line (also Codex) is the same chip');
  assert.equal(reported[1].title, 'The agent last reported 3 of 5 done (20 min) · docs', 'it says it is the last report and how old');
});

test('rowChips: a failed turn snapshot is not a session-list chip (only Review and the session detail say so)', () => {
  const labels = rowChips(sess('snap', { snapshot_error: 'Snapshot unavailable. Check disk space.' }), undefined).map((c) => c.label);
  assert.deepEqual(labels, ['team-x/demo']);
  const notify = read('main.ts').match(/function notifyTransitions[\s\S]*?const warning = ([^;]*);/);
  assert.ok(notify, 'notifyTransitions builds its warning');
  assert.doesNotMatch(notify[1], /snapshot_error/, 'a failed turn snapshot rings no bell');
});

test('session bar: a warning whose text starts with the bar title does not repeat it', () => {
  const src = read('main.ts');
  const fn = src.match(/function warningText\(text: string, title: string\): string \{([\s\S]*?)\n\}/);
  assert.ok(fn, 'warningText exists');
  const warningText = new Function('text', 'title', fn[1]);
  assert.equal(warningText('Snapshot unavailable. Check disk space, permissions and repository settings.', 'Snapshot unavailable'),
    'Check disk space, permissions and repository settings.');
  assert.equal(warningText('disk full', 'History not saved'), 'disk full');
  assert.match(src, /warningText\(text!, title!\)/, 'statePanel uses it');
});

test('a hole start question is not labelled as trust', () => {
  assert.doesNotMatch(read('main.ts'), /waiting for trust/);
  assert.doesNotMatch(read('feed.ts'), /waiting for trust/);
});

test('rowChips tolerates missing or null watch in API payloads', () => {
  const missing = sess('missing');
  delete missing.watch;
  for (const s of [missing, sess('null', { watch: null }), sess('empty')]) {
    assert.deepEqual(rowChips(s, undefined).map(c => c.label), ['team-x/demo']);
    assert.equal(buildQueue(input({ sessions: [s] })).running.length, 1);
  }
});

test('W17 capChips: four, then +N with the rest in the tooltip', () => {
  const c = (n) => Array.from({ length: n }, (_, i) => ({ label: 'c' + i }));
  assert.deepEqual(capChips(c(4)).map((x) => x.label), ['c0', 'c1', 'c2', 'c3']);
  const six = capChips(c(6));
  assert.deepEqual(six.map((x) => x.label), ['c0', 'c1', 'c2', 'c3', '+2']);
  assert.equal(six[4].title, 'c4 · c5');
});

test('session rows omit workflow next-step labels, including Review and Push', () => {
  const issue = { iid: 42, type: 'issue', title: 'VAT' };
  for (const flow of [
    { analysis: true, impl: true, verify: 0, draft: null, commits: 0, ahead: 0, pushed: false },
    { analysis: true, impl: true, verify: 1, draft: { sent: true }, commits: 1, ahead: 1, pushed: false },
  ]) {
    for (const state of ['working', 'attention']) {
      const s = sess('s', { issue, state });
      const q = buildQueue(input({ sessions: [s], board: new Map([['s', { issue, flow }]]),
        actions: state === 'attention' ? [act('w:s', 'waiting', 'session', { type: 'session', key: 's', session: 's' })] : [] }));
      const row = [...q.needs, ...q.running].find(x => x.session === 's');
      // F01: "project — #42 VAT" is the title, so neither the project nor the issue is a chip again
      assert.equal(row.title, s.title);
      assert.deepEqual(row.chips.map(c => c.label), []);
      assert.ok(row.chips.every(c => !c.title?.startsWith('next step:')));
    }
  }
});

test('W17 one anatomy: Running says the state in words, the facts are the same chips as in Needs you', () => {
  const s = sess('vat', { subagents: { a: 'x', b: 'y' }, background_tasks: { t: 'shell' }, tty: true });
  const q = buildQueue(input({ sessions: [s] }));
  assert.equal(q.running[0].sub, 'working', 'only the state: no counts, no project, no "in a terminal"');
  assert.equal(q.running[0].status, 'working 4 min');
  assert.deepEqual(q.running[0].chips.map((c) => c.label), ['2 subagents', '1 shell', 'terminal'], 'F01: the project is in the title');
  const idle = buildQueue(input({ sessions: [sess('i', { state: 'ready' })], board: new Map([['i', { last: 'Done, the check passes.' }]]) }));
  assert.equal(idle.running[0].sub, 'ready · Done, the check passes.', 'idle: the state + the last answer');
  assert.equal(idle.running[0].title, 'i');
  assert.equal(idle.running[0].status, 'ready 4 min');
  const waiting = buildQueue(input({ sessions: [{ ...s, state: 'attention' }],
    actions: [act('perm:vat', 'permission', 'session', { type: 'session', key: 'vat', session: 'vat' })] }));
  assert.deepEqual(waiting.needs[0].chips.map((c) => c.label), q.running[0].chips.map((c) => c.label), 'the same chips in Needs you');
  const confirm = buildQueue(input({ sessions: [s], actions: [act('c:1', 'confirm', 'confirm', { type: 'session', key: 'vat', session: 'vat' })] }));
  assert.equal(confirm.needs[0].title, s.title);
});

test('compact rows keep project metadata and important detail, without last-message previews', () => {
  const a = sess('a', { state: 'ready' }), b = sess('b');
  const q = buildQueue(input({ sessions: [a, b], board: new Map([['a', { last: 'Done. Would you like more?' }]]) }));
  // F01: a session row's second line is its state + time, never the last message
  assert.deepEqual(q.running.map(x => rowSummary(x)), ['team-x/demo · ready 4 min · ready · Done. Would you like more?', 'team-x/demo · working 4 min']);
  assert.ok(q.running.every(x => ['a', 'b'].includes(x.title) && !x.chips.some(c => c.label === 'team-x/demo')));
  const waiting = { ...q.running[0], session: '', status: undefined, action: { level: 'waiting' }, sub: 'Last answer?' };
  assert.equal(rowSummary(waiting), '');
  assert.equal(rowSummary({ ...waiting, action: { level: 'permission' }, sub: 'Allow access' }), 'Allow access');
  assert.equal(rowSummary({ ...waiting, action: { level: 'confirm', body: 'git push' } }), '', 'full confirmation body is rendered separately');
  assert.equal(rowSummary({ ...waiting, action: { level: 'blocked' }, sub: 'Mount refused' }), 'Mount refused');
  const stopped = buildQueue(input({ sessions: [sess('err', { state: 'error', detail: 'Start failed', last_prompt: 'Old task' }), sess('stop', { state: 'stopping', since: NOW - 15 })] }));
  assert.match(rowSummary(stopped.ended[0]), /team-x\/demo.*Start failed/);
  assert.match(rowSummary(stopped.needs[0]), /ignores TERM/);
  const src = read('queue.ts');
  assert.match(src, /box\.append\(\.\.\.sec\.running\.flatMap\(rowOf\)\)/);
  assert.match(src, /const summary = rowSummary\(it\)/);
  assert.match(src, /summary \|\| it\.session && refHost\(it\.session\) \? h\('span', \{ class: 'qi-sub'/);
  assert.doesNotMatch(src, /h\('pre', \{ class: 'qi-body' \}/, 'F01: the whole card is the floating one (⌘J)');
  assert.match(src, /'Find & resume'\)/);
});

test('compact rows wrap titles, align counts and retain accessible state', () => {
  assert.match(css, /\.qi-title \{[^}]*-webkit-line-clamp: 2/);
  assert.match(css, /\.qi\.confirm \.qi-title \{[^}]*-webkit-line-clamp: unset/);
  assert.match(css, /\.q-heading, \.q-sechead \.q-fold \{[^}]*justify-content: space-between/);
  assert.match(read('queue.ts'), /'aria-label': it\.session && hostOffline\(it\.session\) \? 'Server unavailable · last known state' : glyphWord\(it\)/);
  assert.match(read('main.ts'), /role: 'img', 'aria-label': word/);
});

test('Inbox and Production remain separate activity-bar views with their badges', () => {
  const m = read('main.ts');
  assert.match(m, /viewOn\('gitlab'\) && \{ id: 'inbox', label: inboxName\(state\.inbox\), key: '', active: view === 'gitlab'[^\n]*setView\('gitlab'\), count: state\.inbox\?\.new \?\? 0 \}/);
  assert.match(m, /inboxTool \? toolButton\(inboxTool\) : null/);
  assert.match(m, /on\('prod'\) && state\.prod\?\.on && \{ id: 'prod', label: 'Production'[^\n]*active: view === 'prod'[^\n]*setView\('prod'\)[^\n]*count: state\.prod\.new \?\? 0/);
  assert.match(m, /inbox: \['M4 4h16/);
  assert.ok(!m.includes('M12 21l-9-7l2.5-10l3 7h7l3-7l2.5 10z'), 'the shared inbox never uses the GitLab logo');
  assert.match(m, /prod: \['M3 12h4/);
});

test('queue issue chips omit the exact reference repeated in the displayed title', () => {
  const issue = { iid: 42, type: 'issue', title: 'VAT' };
  const labels = (title, type = 'issue') => rowChips(sess('s', { title, issue: { ...issue, type } }), undefined).map(c => c.label);
  assert.deepEqual(labels('#42 VAT'), ['team-x/demo']);
  assert.deepEqual(labels('Fix (#42): VAT'), ['team-x/demo']);
  assert.deepEqual(labels('#420 VAT'), ['team-x/demo', '#42']);
  assert.deepEqual(labels('#42x VAT'), ['team-x/demo', '#42']);
  assert.deepEqual(labels('VAT'), ['team-x/demo', '#42']);
  assert.deepEqual(labels('!42 VAT', 'mr'), ['team-x/demo']);
  assert.deepEqual(labels('#42 VAT', 'mr'), ['team-x/demo', '!42']);
  const s = sess('s', { title: '#42 VAT', issue });
  const running = buildQueue(input({ sessions: [s] }));
  assert.deepEqual(running.running[0].chips.map(c => c.label), []);
  const waiting = buildQueue(input({ sessions: [s], actions: [act('w', 'waiting', 'session', { type: 'session', key: 's', session: 's' })] }));
  assert.deepEqual(waiting.needs[0].chips.map(c => c.label), []);
  const confirm = buildQueue(input({ sessions: [s], actions: [act('c', 'confirm', 'confirm', { type: 'session', key: 's', session: 's' }, { title: 'Allow command' })] }));
  assert.deepEqual(confirm.needs[0].chips.map(c => c.label), ['#42'], 'a confirmation with a different title keeps the reference');
});

test('P1 closable chip: the agent\'s closing line - can close / unfinished with its reason, nothing without one', () => {
  const at = (extra) => rowChips(sess('c', { state: 'waiting', ...extra }), undefined, [], 'c', NOW);
  assert.deepEqual(at({}).map((c) => c.label), ['team-x/demo'], 'no line: no chip');
  assert.deepEqual(at({ closable: null }).map((c) => c.label), ['team-x/demo']);
  const yes = at({ closable: true, issue: { iid: 7, type: 'issue', title: 'T' }, watch: ['/a'], subagents: { a: 'x' } });
  assert.deepEqual(yes.map((c) => c.label).slice(0, 3), ['team-x/demo', '#7', 'can close'], 'right after the issue: capChips keeps it');
  assert.equal(yes[2].cls, 'ok');
  const no = at({ closable: false, closable_reason: 'CI is still running on the pushed branch, then deploy' })[1];
  assert.equal(no.cls, 'warn');
  assert.equal(no.label, 'unfinished: CI is still running on the push…', 'the phone has no hover: a short reason is visible');
  assert.equal(no.title, 'The agent\'s last report says it is not ready to close: CI is still running on the pushed branch, then deploy');
  assert.equal(at({ closable: false })[1].label, 'unfinished');
  assert.deepEqual(rowChips(sess('w', { closable: true }), undefined, [], 'w', NOW).map((c) => c.label), ['team-x/demo'],
    'hidden while a turn runs');
  assert.ok(rowChips(sess('e', { state: 'exited', closable: true }), undefined, [], 'e', NOW).some((c) => c.label === 'can close'));
  // a session that just finished its turn is listed in "Your turn" from its waiting action, chip capped at four
  const waiting = buildQueue(input({ sessions: [sess('s', { state: 'waiting', closable: false, closable_reason: 'push pending',
    issue: { iid: 9, type: 'issue', title: 'T' }, watch: ['/a'], subagents: { a: 'x' }, tty: true, hold: 'draft' })],
    actions: [act('w', 'waiting', 'session', { type: 'session', key: 's', session: 's' })] }));
  assert.equal(waiting.needs.length, 1);
  assert.ok(capChips(waiting.needs[0].chips).some((c) => c.label === 'unfinished: push pending'), 'shown in Your turn');
});

test('P1 closable: the context panel shows the closing line under the workflow, the session header does not', () => {
  // the row chip keeps its one helper
  const s = sess('h', { state: 'ready', closable: false, closable_reason: 'push pending' });
  assert.deepEqual(closableChip(s), rowChips(s, undefined, [], 'h', NOW).find((c) => c.label.startsWith('unfinished')));
  assert.equal(closableChip(sess('h', { state: 'working', closable: true })), null, 'hidden while a turn runs');
  // main.ts is not importable here: read its source (design of record: variant A, a box under the workflow bar)
  const main = readFileSync(new URL('../../piper/web/src/main.ts', import.meta.url), 'utf8');
  const box = main.slice(main.indexOf('function closeBox('), main.indexOf('function workSections('));
  assert.match(box, /\['working', 'stopping'\]\.includes\(s\.state\)\) return null/);
  assert.match(box, /'✓ Can close' : '◐ Not ready to close'/);
  assert.match(box, /why \? h\('div', \{ class: 'cb-why' \}, why\)/, 'the whole reason, not a cut one');
  assert.match(box, /agoText\(s\.closable_at\)/);
  const work = main.slice(main.indexOf('function workSections('), main.indexOf('// a Git panel id'));
  assert.ok(work.indexOf('sec.body.append(flowBar(flow))') < work.indexOf('if (close) sec.body.append(close)'), 'right under the workflow bar');
  assert.match(work, /if \(close && !withIssue\) \{[^}]*fold\('closing', 'Closing'\)/, 'without an issue: a section of its own');
  assert.ok(!main.includes('closableChip'), 'not in the session header nor the phone header line');
  const css = readFileSync(new URL('../../piper/web/app.css', import.meta.url), 'utf8');
  assert.match(css, /\.closebox \{[^}]*border-left: 2px solid var\(--warn\); background: var\(--warn-soft\);/);
  assert.match(css, /\.closebox\.ok \{ border-left-color: var\(--ok\); background: var\(--ok-soft\); \}/);
});
