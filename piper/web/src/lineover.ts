// The overview of one line: its phases, what came out of it, what was tried on the test environment, and the plain
// words of a gate. Pure reading of the line's record; lines.ts draws it.

import { h } from './dom.js';
import { briefQuestions, briefSections } from './linebrief.js';
import { showBidi } from './text.js';
import type { Evidence } from './evidence.js';
import type { LeadCheck, LineGate, LineRailRow, LineRun, LineThen } from './types.js';

export type PhaseState = 'done' | 'bad' | 'next' | 'skipped' | '';
export interface LinePhase { label: string; state: PhaseState; title: string }

const PHASES: [string, string[]][] = [
  ['Analysis', ['intake', 'G1']], ['Implement', ['implement', 'G2']], ['Build', ['verify', 'G3']], ['Review', ['review', 'fix', 'G4']],
  ['Merge request', ['push', 'G5', 'ci', 'G6', 'mr_draft', 'mr', 'G7']], ['Test', ['G8', 'deploy']]];

/** the line's current part in at most six phases. A step that failed keeps its phase red, also when you went on. */
export function linePhases(run: Pick<LineRun, 'rail' | 'status' | 'deploy_to'>): LinePhase[] {
  const rail = run.rail ?? [];
  const rows = rail.slice(rail.map((r) => r.kind).lastIndexOf('part') + 1);
  const over = run.status === 'done' || run.status === 'stopped';
  return PHASES.filter(([label]) => label !== 'Test' || !!run.deploy_to || rows.some((r) => r.node === 'deploy')).map(([label, nodes]) => {
    const last = new Map<string, LineRailRow>();
    for (const r of rows) if (nodes.includes(r.node)) last.set(r.node, r);
    const own = [...last.values()];
    const work = own.filter((r) => r.kind !== 'gate');
    const has = (s: LineRailRow['state'], of = own) => of.some((r) => r.state === s);
    if (has('now')) return { label, state: 'next', title: `${label}: now` };
    if (has('bad', work)) return { label, state: 'bad', title: over || rows.at(-1)?.state !== 'bad' ? `${label}: failed, you went on` : `${label}: failed` };
    if (has('bad')) return { label, state: 'bad', title: `${label}: stopped by you` };
    if (!work.length || has('todo', work)) return { label, state: '', title: `${label}: ${over ? 'not done' : 'to come'}` };
    if (work.every((r) => r.state === 'skipped')) return { label, state: 'skipped', title: `${label}: skipped` };
    return { label, state: 'done', title: `${label}: done` };
  });
}

export function phaseBar(phases: LinePhase[], names = false): HTMLElement {
  const bar = h('ol', { class: 'fbar', 'aria-label': 'phases of the line' }, ...phases.map((p) => h('li', { class: p.state, title: p.title, 'aria-label': p.title })));
  return names ? h('div', { class: 'ln-flow' }, bar, h('div', { class: 'ln-flownames', 'aria-hidden': 'true' }, ...phases.map((p) => h('span', { class: p.state, title: p.title }, p.label)))) : bar;
}

export interface FactRow { name: string; chip?: { label: string; cls: string }; link?: { label: string; href: string }; mono?: string; text?: string }
const web = (u?: string): string => (u && /^https?:\/\//.test(u) ? u : '');

/** issue, branch, merge request, pipeline, build, test environment: what the line recorded, "not yet" where it is not there */
export function lineFactRows(run: LineRun, when: (ts: number) => string): FactRow[] {
  const f = run.facts;
  if (!f) return [];
  const over = run.status === 'done' || run.status === 'stopped';
  const later = (text: string) => (over ? 'none' : text);
  const out: FactRow[] = [];
  const issue: FactRow = { name: 'Issue' };
  if (f.issue && web(f.issue.web_url)) issue.link = { label: `#${f.issue.iid} ↗`, href: f.issue.web_url };
  else issue.text = f.issue ? `#${f.issue.iid}` : 'none, started from a text';
  out.push(issue, f.branch ? { name: 'Branch', mono: f.branch } : { name: 'Branch', text: later('made at the start of the work') });
  const mr = f.merge_request;
  const target = run.setup?.target ? `into ${run.setup.target}` : '';
  out.push(mr ? { name: 'Merge request', ...(web(mr.web_url) ? { link: { label: `!${mr.iid} ↗`, href: mr.web_url! } } : {}), text: [web(mr.web_url) ? '' : `!${mr.iid}`, target].filter(Boolean).join(' ') }
    : { name: 'Merge request', text: later('after the review and the push') });
  const p = f.pipeline;
  out.push(!p ? { name: 'Pipeline', text: later('after the push') } : p.skipped ? { name: 'Pipeline', chip: { label: 'NOT CHECKED', cls: 'warn' }, text: p.skipped }
    : { name: 'Pipeline', chip: p.ok ? { label: 'PASSED', cls: 'ok' } : { label: 'FAILED', cls: 'bad' }, text: p.ok ? '' : p.status });
  const b = f.build;
  out.push(!b ? { name: 'Build and tests', text: later('after the implementation') } : b.skipped ? { name: 'Build and tests', chip: { label: 'NOT RUN', cls: 'warn' }, text: b.skipped }
    : { name: 'Build and tests', chip: b.ok ? { label: 'OK', cls: 'ok' } : { label: 'FAILED', cls: 'bad' },
      text: [b.ok || b.exit === null || b.exit === undefined ? '' : `exit ${b.exit}`, b.by === 'agent' ? 'reported by the agent' : ''].filter(Boolean).join(' · ') });
  const t = f.test;
  const test: FactRow = { name: 'Test environment', text: t ? `merged into ${t.branch} ${when(t.at ?? 0)}${t.current ? '' : ', without the newest commits'}` : run.deploy_to ? later('not merged yet') : 'no test branch set' };
  if (web(f.test_url)) test.link = { label: `${f.test_url.replace(/^https?:\/\//, '').replace(/\/$/, '')} ↗`, href: f.test_url };
  if (t && !t.current) test.chip = { label: 'OLDER', cls: 'warn' };
  out.push(test);
  return out;
}

export function factGrid(rows: FactRow[]): HTMLElement {
  return h('dl', { class: 'ln-facts' }, ...rows.map((r) => h('div', {}, h('dt', {}, r.name), h('dd', {},
    r.chip ? h('span', { class: `pe-chip ${r.chip.cls}` }, r.chip.label) : null, r.chip ? ' ' : null,
    r.link ? h('a', { href: r.link.href, target: '_blank', rel: 'noopener' }, showBidi(r.link.label)) : null, r.link ? ' ' : null,
    r.mono ? h('span', { class: 'mono' }, showBidi(r.mono)) : null, r.text ? h('span', { class: 'mut' }, showBidi(r.text)) : null))));
}

const CHECK: Record<LeadCheck['state'], [string, string]> = { reported: ['REPORTED', 'ok'], failed: ['FAILED', 'bad'], open: ['NOT CHECKED', 'warn'] };

/** what there is to try on the test environment. "Reported" is somebody's word found in the record;
 *  `looked`: a session was sent to look. Neither is the host's own check. */
export function checkRows(checks: LeadCheck[], looked = false): HTMLElement[] {
  return checks.map((c) => h('div', { class: 'pe-row' }, h('span', { class: `pe-chip ${CHECK[c.state][1]}` }, looked && c.state === 'reported' ? 'CHECKED' : CHECK[c.state][0]),
    h('span', {}, showBidi(c.text), c.evidence ? h('span', { class: 'mut' }, ` · ${showBidi(c.evidence)}`) : null)));
}

/** something beyond the push can be agreed to on its card */
export const canAgree = (then: LineThen | null | undefined): boolean => !!then && (!!then.mr && !then.mr.refused || !then.mr && !!then.deploy && !then.deploy.refused);

/** the test branch holds other people's unfinished work: taken into the line's branch it would go out with its merge request */
const conflictNote = (to: string, error: string): string => `The merge of this branch into ${to} has a conflict: ${error}\nChange this line's own code so that it no longer conflicts. Do not merge or rebase ${to} into this branch: work of others that is not finished is there. When that is not possible, change nothing and say what a person has to resolve.`;

const plural = (n: number, one: string): string => `${n} ${one}${n === 1 ? '' : 's'}`;
const boxesOf = (g: LineGate | null): Evidence[] => g?.evidence?.boxes ?? [];

/** the first line of a gate's card: what is different now, the fact in front and its detail after it */
export function gateDiff(run: Pick<LineRun, 'gate' | 'deploy_to' | 'branch'>): { fact: string; text: string } {
  const g = run.gate, c = g?.ctx ?? {}, ev = g?.evidence;
  const say = (fact: string, text: unknown = ''): { fact: string; text: string } => ({ fact, text: String(text ?? '') });
  const changes = boxesOf(g).find((b) => b.title === 'Changes')?.rows ?? [];
  const last = changes.find((r) => r.chips?.includes('COMMIT'))?.text ?? '';
  switch (g?.gate) {
    case 'G1': {
      const parts = briefSections(ev?.text ?? '');
      const blocks = parts.find((s) => s.key === 'questions')?.blocks;
      const qs = blocks ? briefQuestions(blocks) : null;
      const open = qs?.filter((q) => !q.recommended.length).length ?? 0;
      return !ev?.text ? say(ev ? 'The brief is missing.' : '') : qs?.length ? say(`${plural(qs.length, 'question')}.`, open ? `${open} without a recommended answer: write it in the note.` : 'Each has a recommended answer; without a note the work starts with them.')
        : blocks ? say('The brief has open questions.', 'They stand below.') : say('The brief is written.', parts.length ? 'It asks you nothing.' : 'Read it below.');
    }
    case 'G2': return c.unchanged ? say('Nothing was changed.', ev?.summary) : c.ok === false ? say('The step failed:', c.error) : say(changes[0]?.text ? `${changes[0].text}.` : 'The work is done.', ev?.summary || last);
    case 'G3': return c.skipped ? say('Nothing was built or tested:', c.skipped)
      : say(c.ok === false ? `Failed${typeof c.exit === 'number' ? ` with exit ${c.exit}` : ''}:` : 'Passed:', c.error || c.command || c.what || 'the build');
    case 'G4': {
      const list = Array.isArray(c.list) ? c.list as { severity?: string; text?: string }[] : [];
      if (!c.findings) return c.ok === false ? say('The review gave no result:', c.error) : say('No findings.', ev?.summary);
      const by = ['high', 'medium', 'low'].map((s) => [list.filter((f) => f.severity === s).length, s] as const).filter(([n]) => n);
      return say(by.length ? `${by.map(([n, s]) => `${n} ${s}`).join(', ')}:` : `${plural(Number(c.findings), 'finding')}:`, (list.find((f) => f.severity === by[0]?.[1]) ?? list[0])?.text);
    }
    case 'G5': return c.ok === false ? say('The push did not go through:', c.error) : say(changes[0]?.text ? `${changes[0].text}.` : `${run.branch}.`, last);
    case 'G6': { const p = c.pipeline as { id?: number; status?: string } | undefined; return say('The pipeline is red.', p?.id ? `Pipeline ${p.id}: ${p.status ?? 'failed'}` : c.error); }
    case 'G7': return c.ok === false ? say('The merge request was not made:', c.error) : say('The branch is on the server.', 'Its merge request is not made yet.');
    case 'G8': return c.ok === false ? say('Nothing was merged:', c.error) : say('The merge request exists.', `${run.deploy_to || 'The test branch'} does not have the change yet.`);
    case 'GX': return say('A step did more than its scope allows.', Array.isArray(c.scope) ? c.scope.join('; ') : '');
    case 'GM': return say('The work was changed by hand.', 'You typed into the session during the step, or took the line over.');
    default: return say(ev?.summary ?? '');
  }
}

const LOUD = ['NOT DONE', 'NOT FIXED', 'SCOPE', 'MANUAL', 'ANSWERED', 'NOT COMMITTED', 'UNVERIFIED', 'NEEDS YOU'];
/** what must stay in sight on the card while its details are folded: every bad or unverified fact, also an extension's */
export function gateWarns(run: Pick<LineRun, 'gate' | 'deploy_to' | 'branch'>): string[] {
  const g = run.gate, out: string[] = [];
  // the first line says these already, in the host's words; the agent's words (a commit, a summary) never hide a warning
  const said = [g?.ctx.error, g?.ctx.skipped, g?.ctx.skipped && `Not run: ${g.ctx.skipped}`];
  if (g?.ctx.held && !(g.ctx.error && String(g.ctx.held).includes(String(g.ctx.error)))) out.push(`You agreed to this at the push, but it asks: ${String(g.ctx.held)}.`);
  for (const b of boxesOf(g)) {
    if (b.state === 'unavailable' || b.state === 'error') { out.push(`${b.title}: ${b.rows[0]?.text ?? 'could not check'}`); continue; }
    if (b.title === 'Requirements of the brief') {
      const n = b.rows.filter((r) => r.chips?.some((c) => c === 'NOT DONE' || c === 'PARTLY')).length;
      if (n) out.push(`${plural(n, 'requirement')} of the brief ${n === 1 ? 'is' : 'are'} not done.`);
      continue;
    }
    const shown = b.title === 'Review findings' ? ['UNVERIFIED', 'NEEDS YOU'] : null;   // the findings themselves are the card's first line
    for (const r of b.rows) if (shown ? r.chips?.some((c) => shown.includes(c)) : r.chip_tone === 'bad' || r.chips?.some((c) => LOUD.includes(c))) out.push(r.text);
  }
  return [...new Set(out)].filter((x) => x && !said.includes(x));
}

/** the folded facts by their names: “Review findings, requirements of the brief” */
export const factsTitle = (boxes: Pick<Evidence, 'title'>[]): string => boxes.map((b, i) => (i ? b.title.charAt(0).toLowerCase() + b.title.slice(1) : b.title)).join(', ') || 'What the host read';

/** the third line: what the main answer sets going */
export function gateNext(run: Pick<LineRun, 'gate' | 'deploy_to'>, answer: 'go' | 'fix' | 'again' | 'finish'): string {
  const g = run.gate;
  if (answer === 'again') return 'The same command runs once more; nothing else changes.';
  if (answer === 'finish') return g?.gate === 'G8' ? 'The line is done; nothing is merged into the test branch.' : 'The line is done without a push and a merge request.';
  if (answer === 'fix') return g?.gate === 'G1' ? 'The brief is written again with your note, then it asks again.' : g?.gate === 'G2' ? 'The implementation goes on with the note, then it asks again.'
    : g?.gate === 'G4' ? 'Fix, build and tests, then the review again.' : 'Fix, build and tests, then the push asks again.';
  switch (g?.gate) {
    case 'G1': return 'The implementation starts.';
    case 'G2': return 'The build and the tests run.';
    case 'G3': return g.ctx.ok === false || g.ctx.skipped ? 'The review starts, although nothing proves the change.' : 'The review starts.';
    case 'G4': return g.ctx.findings ? 'The push asks next; the findings stay written there.' : 'The push asks next.';
    case 'G5': return 'The branch goes to the server and its pipeline runs; the merge request then asks.';
    case 'G6': return 'The merge request asks next; the red pipeline stays written there.';
    case 'G7': return run.deploy_to ? `A draft merge request is made; the merge into ${run.deploy_to} then asks.` : 'A draft merge request is made and the line is done.';
    case 'G8': return `Only this line’s branch is merged into ${run.deploy_to || 'the test branch'}; the line is done then.`;
    default: return 'The line goes on where it stopped.';
  }
}

/** a gate in plain words: what happened or is asked, and what the two buttons do. `fix`: the note Return sends when you wrote none. */
export function gateWords(run: Pick<LineRun, 'gate' | 'deploy_to'>, label: string): { title: string; cont: string; ret: string; fix: string; /** what the first button asks piperd for */ go: 'continue' | 'skip' } {
  const g = run.gate;
  const c = g?.ctx ?? {};
  const n = typeof c.findings === 'number' ? c.findings : 0;
  const bad = c.ok === false;
  const w = (title: string, cont: string, fix = '', go: 'continue' | 'skip' = 'continue') => ({ title, cont, ret: fix ? 'Let the agent fix it' : 'Return with the note', fix, go });
  switch (g?.gate) {
    case 'G1': return w('Approve the brief', 'Approve, start the work');
    case 'G2': return bad ? w('The implementation did not finish', 'Go on anyway') : c.unchanged ? w('Nothing was changed', 'Go on') : w('The implementation is done', 'Go on to the build');
    case 'G3': return typeof c.skipped === 'string' && c.skipped ? w('Build and tests did not run', 'Go on without them') : bad ? w('Build and tests failed', 'Go on although it failed', 'Fix what the build and tests report.') : w('Build and tests passed', 'Go on to the review');
    case 'G4': return n ? w(`The review found ${n} ${n === 1 ? 'problem' : 'problems'}`, 'Go on without fixing', 'Fix the findings of the review.', 'skip')
      : bad ? w('The review did not finish', 'Go on without it') : w('The review found nothing', 'Go on to the push');
    case 'G5': return w(canAgree(g.evidence?.then) ? 'Finish the line' : 'Push the branch?', canAgree(g.evidence?.then) ? 'Only push' : 'Push');
    case 'G6': return bad ? w('The pipeline failed', 'Go on with the red pipeline', 'Fix what the pipeline reports.', 'skip') : w(label, 'Go on');
    case 'G7': return w('Create the merge request?', 'Go on with the merge request');
    case 'G8': return !bad ? w(`Merge into ${run.deploy_to || 'the test branch'}?`, 'Merge for the test')
      : /conflict/i.test(String(c.error ?? '')) ? { ...w(`The merge into ${run.deploy_to || 'the test branch'} has a conflict`, 'Try the merge again', conflictNote(run.deploy_to || 'the test branch', String(c.error ?? ''))), ret: 'Let the agent resolve it' }
      : w(`The merge into ${run.deploy_to || 'the test branch'} did not go through`, 'Try the merge again');
    default: return w(label, 'Continue');
  }
}
