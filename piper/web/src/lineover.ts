// The overview of one line: its phases, what came out of it, what was tried on the test environment, and the plain
// words of a gate. Pure reading of the line's record; lines.ts draws it.

import { h } from './dom.js';
import { showBidi } from './text.js';
import type { LeadCheck, LineRailRow, LineRun } from './types.js';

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
    case 'G5': return w('Push the branch?', 'Push');
    case 'G6': return bad ? w('The pipeline failed', 'Go on with the red pipeline', 'Fix what the pipeline reports.', 'skip') : w(label, 'Go on');
    case 'G7': return w('Create the merge request?', 'Go on with the merge request');
    case 'G8': return w(`Merge into ${run.deploy_to || 'the test branch'}?`, 'Merge for the test');
    default: return w(label, 'Continue');
  }
}
