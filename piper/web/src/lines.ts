// Lines (module `lines`): one task from an issue to a merge request, in fixed steps with gates.
// A global view: the lines on the left; the chosen line's overview (summary, phases, the open gate, what came out);
// beside it the chat with the lead (linechat.ts) or a session of the line. piperd runs the line (lines.py, linerun.py); this
// view only reads GET /api/lines and posts the human's decisions. Nothing here asks piperd while
// the module is off.

import { api, call } from './api.js';
import { kbd } from './clipkeys.js';
import { fmtTokens } from './convo.js';
import { ago, clear, h } from './dom.js';
import { evidenceBox } from './evidence.js';
import { issueList } from './issuepick.js';
import { atGate, HOW, POWERS, POWERS_HELP, tryOf, verdictWord } from './lead.js';
import { briefView } from './linebrief.js';
import { chatWaits, createLineChat } from './linechat.js';
import { canAgree, checkRows, factGrid, factsTitle, gateDiff, gateNext, gateWarns, gateWords, lineFactRows, linePhases, phaseBar } from './lineover.js';
import { parseMarkdown, renderMarkdown } from './markdown.js';
import { toggleMenu, type MenuEntry } from './menu.js';
import { parseForgeUrl, projectForRef } from './startwork.js';
import { markBidi, showBidi } from './text.js';
import type { LeadAdvice, LeadProject, LineAfter, LineAsk, LineConductorProposal, LineProject, LineProposal, LineRailRow, LineRun, LineStatus, LineStripStep, LinesList, LinesSummary, LineThen, Project, SessionIssue, StartOpts } from './types.js';

export type LineSection = 'needs' | 'running' | 'shadow' | 'done';

/** where a line sits in the list: what waits for the human first, what only records, what is over last */
export function lineSection(status: LineStatus, proposals: { decided?: number }[] = [], asks = false): LineSection {
  if ((status === 'active' && asks) || status === 'gate' || status === 'stalled' || status === 'paused' || proposals.some((p) => !p.decided)) return 'needs';
  if (status === 'active' || status === 'queued') return 'running';
  return status === 'shadow' ? 'shadow' : 'done';
}

/** the running step's session waits for the human: a question, a permission, or its start */
export const lineAsks = (run: { status: LineStatus; current?: { blocked?: boolean } | null }): boolean => run.status === 'active' && !!run.current?.blocked;
/** the step a line stands at, as its buttons name it */
export const stepWord = (run: { at: string; step?: { label: string } | null }): string => `“${run.step?.label || run.at}”`;
const sectionOf = (run: LineRun): LineSection => lineSection(run.status, run.proposals, lineAsks(run));

export const SECTIONS: { id: LineSection; cls: string; title: string; hint: string }[] = [
  { id: 'needs', cls: 'needs blocked', title: 'Waits for you', hint: 'a gate is open, or the line stopped' },
  { id: 'running', cls: 'running', title: 'Running', hint: '' },
  { id: 'shadow', cls: 'later', title: 'Shadow', hint: 'records only' },
  { id: 'done', cls: 'recent', title: 'Done', hint: '' },
];

/** the list selection of a conductor's proposal ("c:<id>": a line's id never has a colon) */
export const conductorSel = (id: string): string => `c:${id}`;

/** the second line of a conductor's proposal in the list */
export function conductorSub(p: { project: string; why: string[]; shadow?: boolean }, withProject = true): string {
  return [withProject ? p.project : '', p.why.join(', ') || 'news in the issue', p.shadow ? 'shadow' : ''].filter(Boolean).join(' · ');
}

/** the state dot of a line (the queue's glyph classes) */
export function lineGlyph(status: LineStatus, proposals: { decided?: number }[] = [], asks = false): string {
  return (status === 'active' && asks) || status === 'gate' || status === 'paused' || proposals.some((p) => !p.decided) ? 'wait' : status === 'stalled' ? 'stuck' : status === 'active' ? 'run'
    : status === 'done' || status === 'stopped' ? 'idle' : 'off';
}

/** "6 min", "3 min 12 s" under ten minutes, "1 h 42 min" */
export function dur(secs: number): string {
  const s = Math.max(0, Math.round(secs));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 10 && s % 60) return `${m} min ${s % 60} s`;
  if (m < 60) return `${m} min`;
  return m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${Math.floor(m / 60)} h`;
}

const AGENT: Record<string, string> = { claude: 'Claude', codex: 'Codex' };
const DECIDED: Record<string, string> = { continue: 'continued by you', return: 'returned by you', takeover: 'taken over by you', stop: 'stopped by you', finish: 'finished by you', skip: 'went on without the fix', again: 'run once more by you' };
const BY_LEAD: Record<string, string> = { continue: 'continued by the lead', return: 'returned by the lead' };
const WAITS: Record<string, string> = { queued: 'waits for a free slot', you: 'waits for you', stalled: 'stalled', paused: 'paused' };

/** the list row's second line */
export function lineSub(run: LineRun): string {
  const label = run.step?.label || run.at;
  const asks = (run.proposals ?? []).find((p) => !p.decided);
  if (asks && run.status !== 'gate') return `Proposal · ${asks.title} · waits for you`;
  switch (run.status) {
    case 'gate': return `${gateWords(run, label).title.replace(/\?$/, '')} · waits for you`;
    case 'active': return lineAsks(run) ? `${label} · the agent waits for you` : `${label} · ${run.step?.kind === 'agent' ? 'the agent is working' : 'running'}`;
    case 'queued': return `${label} · waits: ${run.wait || 'a free slot'}`;
    case 'stalled': return `Stalled at ${label}${run.stalled ? ': ' + run.stalled : ''}`;
    case 'paused': return `Paused at ${label} · you took it over`;
    case 'shadow': return 'Shadow · would start Intake and analysis';
    case 'stopped': return 'Stopped by you';
    default: return ['Done', run.mr?.iid ? `merge request !${run.mr.iid}${run.mr.state === 'merged' || run.mr.state === 'closed' ? ' ' + run.mr.state : ''}` : '',
      run.deployed ? `${run.deployed.current === false ? 'an older state is on' : 'on'} ${run.deployed.to}` : ''].filter(Boolean).join(' · ');
  }
}

export interface LineChip { label: string; cls?: string }

/** the list row's chips: where the task came from, what is wrong at the gate, the fix round */
export function lineChips(run: LineRun): LineChip[] {
  const out: LineChip[] = [{ label: run.source?.issue ? `#${run.source.issue.iid}` : 'free text' }];
  if (run.status === 'shadow') out.push({ label: 'nothing runs' });
  if ((run.part ?? 1) > 1) out.push({ label: `part ${run.part}` });
  const ctx = run.gate?.ctx ?? {};
  if (run.status === 'gate' && ctx.ok === false) out.push({ label: 'failed', cls: 'bad' });
  else if (run.status === 'gate' && typeof ctx.findings === 'number' && ctx.findings > 0) out.push({ label: `${ctx.findings} ${ctx.findings === 1 ? 'finding' : 'findings'}`, cls: 'warn' });
  const open = lineSection(run.status) !== 'done' && run.status !== 'shadow';
  if (open && run.loop === 'ci' && run.rounds.ci) out.push({ label: `pipeline fix ${run.rounds.ci}`, cls: 'warn' });
  else if (open && run.rounds.fix) out.push({ label: `fix round ${run.rounds.fix}`, cls: 'warn' });
  else if (!open && run.rounds.fix) out.push({ label: `${run.rounds.fix} fix ${run.rounds.fix === 1 ? 'round' : 'rounds'}` });
  return out;
}

export function railMark(row: LineRailRow): string {
  return row.state === 'done' ? '✓' : row.state === 'bad' ? '✗' : row.state === 'skipped' ? '–' : row.state === 'now' ? '→' : '';
}

/** the right-hand words of a rail row: who did it, what came out, how long it took or waited */
export function railMeta(row: LineRailRow, mandatory: string[], sinceText: (ts: number) => string = ago): string {
  if (row.kind === 'gate') {
    if (row.state === 'skipped') return `skipped · ${row.why ?? ''}`;
    if (row.state === 'now') return `waits for you${row.since ? ' · ' + sinceText(row.since) : ''}`;
    if (row.state === 'todo') return mandatory.includes(row.node) ? 'always asks' : '';
    return [row.by === 'agreed' ? 'agreed to by you at the push' : row.by === 'lead' ? BY_LEAD[row.decision ?? ''] ?? 'decided by the lead' : DECIDED[row.decision ?? ''] ?? row.decision ?? '', row.secs !== undefined ? `waited ${dur(row.secs)}` : ''].filter(Boolean).join(' · ');
  }
  if (row.state === 'todo') return '';
  const who = row.kind === 'agent' ? ['agent', AGENT[row.agent ?? ''] ?? row.agent ?? ''].filter(Boolean).join(' · ') : 'fixed';
  if (row.state === 'now' || (row.state === 'bad' && row.waits)) {
    return [who, row.waits ? WAITS[row.waits] ?? row.waits : row.since ? `running · ${sinceText(row.since)}` : 'starting'].join(' · ');
  }
  const facts = [
    row.skipped ? `not run: ${row.skipped}` : '',
    row.exit !== undefined ? `exit ${row.exit}` : '',
    row.status ? `pipeline ${row.status}` : '',
    row.findings !== undefined ? `${row.findings} ${row.findings === 1 ? 'finding' : 'findings'}` : '',
    row.node === 'verify' && !row.skipped ? (row.host_verified === false ? 'reported by the agent' : row.host_verified ? 'measured by the host' : '') : '',
  ].filter(Boolean);
  if (row.kind === 'agent') {
    // the name the agent's own transcript gives, else what the line asked for
    const model = row.tokens?.models?.length ? row.tokens.models.join(', ') : row.model ?? '';
    if (model) facts.push(model);
    if (row.tokens) facts.push(`${fmtTokens(row.tokens.input + row.tokens.output + row.tokens.cache_write)} tokens`);
  }
  return [who, ...facts, row.secs !== undefined ? dur(row.secs) : ''].filter(Boolean).join(' · ');
}

/** the same at the closing card, where every step is Piper's own: what came out of it, no kind */
export function closingMeta(row: LineRailRow): string {
  if (row.state === 'bad' || row.state === 'now') return row.state === 'bad' ? 'failed' : 'waits for you';
  return railMeta(row, []).replace(/^fixed( · )?/, '') || (row.state === 'done' ? 'done' : '');
}

/** a line that is over and may get its next part (linelap.py) */
/** a finished line the human closed is out of the list; one that asks something is in it again */
export const lineClosed = (run: Pick<LineRun, 'status' | 'closed' | 'proposals'>): boolean => !!run.closed && canContinue(run) && !(run.proposals ?? []).some((p) => !p.decided);
export const canClose = (run: Pick<LineRun, 'status' | 'closed' | 'proposals'>): boolean => canContinue(run) && !run.closed && !(run.proposals ?? []).some((p) => !p.decided);
export const canContinue = (run: { status: LineStatus }): boolean => run.status === 'done' || run.status === 'stopped';

/** stopping a later part before any work was done in it: the line is finished as before, not stopped */
export const closesPart = (run: { part?: number; at: string }): boolean => (run.part ?? 1) > 1 && (run.at === 'intake' || run.at === 'G1');

/** the lines of one issue in a project: the open one, and the newest finished one to go on with */
export function linesOfIssue(lines: LineRun[], project: string, issue: { gl: string; type: string; iid: number }): { open?: LineRun | undefined; over?: LineRun | undefined } {
  const mine = lines.filter((r) => { const i = r.source?.issue; return r.project === project && !!i && i.gl === issue.gl && i.type === issue.type && i.iid === issue.iid; });
  return { open: mine.find((r) => r.status !== 'shadow' && !canContinue(r)),
    over: mine.filter((r) => r.status === 'done' || (r.status === 'stopped' && !!r.mr)).sort((a, b) => b.updated - a.updated)[0] };
}

/** the sessions of a line that still run, each once */
export const runningSessions = (run: LineRun, running: (sid: string) => boolean): { id: string; label: string }[] =>
  [...lineSessions(run), ...(run.lead_chat ?? []).filter((c) => c.helper).map((c) => ({ id: c.helper!, label: 'Check' }))]
    .filter((t, i, all) => running(t.id) && all.findIndex((x) => x.id === t.id) === i);

/** the line's share of the width next to its session: half by default, never less than a quarter for either */
export const lineShare = (x: number): number => (Number.isFinite(x) ? Math.min(0.75, Math.max(0.25, x)) : 0.5);

/** the lead waits for your word about it */
export const leadNeeds = (run: Pick<LineRun, 'lead_chat'>): boolean => !!run.lead_chat?.some((c) => c.needs);

/** the sessions that worked on a line, each once, named by the first step it did */
export function lineSessions(run: Pick<LineRun, 'rail'>): { id: string; label: string }[] {
  const out = new Map<string, string>();
  for (const r of run.rail ?? []) if (r.kind === 'agent' && r.session && !out.has(r.session)) out.set(r.session, STRIP_SHORT[r.node] ?? r.label);
  const seen = new Map<string, number>();   // a second review is "Review 2"
  return [...out].map(([id, label]) => { const n = (seen.get(label) ?? 0) + 1; seen.set(label, n); return { id, label: n > 1 ? `${label} ${n}` : label }; });
}

/** a time in the timeline: the clock, with the day in front when it was not today */
export function stamp(ts: number, now = Date.now()): string {
  const d = new Date(ts * 1000);
  return d.toDateString() === new Date(now).toDateString() ? clock(ts) : `${d.toLocaleDateString([], { day: 'numeric', month: 'numeric' })} ${clock(ts)}`;
}

export type RailItem = { loop: ''; rows: [LineRailRow] } | { loop: 'fix' | 'ci'; round: number; rows: LineRailRow[] };

/** the rail with every fix round's rows boxed together */
export function railGroups(rail: LineRailRow[]): RailItem[] {
  const out: RailItem[] = [];
  for (const r of rail) {
    const last = out[out.length - 1];
    if (r.loop && last && last.loop === r.loop && last.round === r.round) last.rows.push(r);
    else if (r.loop) out.push({ loop: r.loop, round: r.round ?? 1, rows: [r] });
    else out.push({ loop: '', rows: [r] });
  }
  return out;
}

/** the rail's parts, the last one is where the line is now; a line that was never continued has one */
export function railParts(rail: LineRailRow[]): { label: string; since: number; rows: LineRailRow[] }[] {
  const out: { label: string; since: number; rows: LineRailRow[] }[] = [{ label: 'Part 1', since: 0, rows: [] }];
  for (const r of rail) {
    if (r.kind === 'part') out.push({ label: r.label, since: r.since ?? 0, rows: [] });
    else out[out.length - 1]!.rows.push(r);
  }
  return out;
}

/** where the line stands, from its record alone: what is done, what runs or waits, what is left */
export function lineFacts(run: Pick<LineRun, 'rail' | 'status' | 'step' | 'wait'> & Partial<Pick<LineRun, 'current' | 'paused_from'>>): { done: string; now: string; left: string } {
  const rows = railParts(run.rail ?? []).at(-1)!.rows.filter((r) => r.state !== 'skipped');
  const names = (l: LineRailRow[]) => [...new Set(l.map((r) => STRIP_SHORT[r.node] ?? r.label))];
  const work = rows.filter((r) => r.kind === 'agent' || r.kind === 'fixed');
  const failed = names(work.filter((r) => r.state === 'bad' && !work.slice(work.indexOf(r) + 1).some((x) => x.node === r.node)));
  const done = names(work.filter((r) => r.state === 'done')).filter((x) => !failed.includes(x));
  const over = run.status === 'done' || run.status === 'stopped';
  const at = rows.find((r) => r.state === 'now');
  const name = at ? (at.kind === 'gate' ? at.label : STRIP_SHORT[at.node] ?? at.label) : run.step?.label || 'the line';
  const now = run.status === 'shadow' ? 'a record only, nothing was started' : run.status === 'done' ? 'the line is finished' : run.status === 'stopped' ? 'you stopped the line'
    : run.status === 'gate' ? `${name} waits for your decision` : lineAsks(run) ? `${name}: the agent waits for your answer`
    : run.status === 'stalled' ? `${name} stopped without a result` : run.status === 'paused' ? (run.paused_from === 'takeover' ? 'you took the line over' : 'the line is paused')
    : run.status === 'queued' ? `${name} waits${run.wait ? `: ${run.wait}` : ' for its turn'}` : `${name} is running`;
  return { done: [done.join(', '), failed.length ? `not passed: ${failed.join(', ')}` : ''].filter(Boolean).join('; '), now,
    left: over || run.status === 'shadow' ? '' : names(work.filter((r) => r.state === 'todo')).join(', ') };
}

/** the project dialog's words about levels and gates: what lines.py gate_skipped does, no more */
export const LEVEL_HELP = 'L0 shadow: the line only records what it would do. L1: every gate asks, except those switched off below. L2 also passes Implementation done, a green build that Piper ran itself and a review without findings. L3 also lets the agent fix the first red pipeline. Nothing is passed when something is wrong, and the brief, the push, the merge request and the test branch are always yours: the last two ask by themselves, or together with the push.';
export const GATE_HELP: Record<string, string> = {
  G2: 'L2 and L3 pass it. Switched off it is passed at L1 too.',
  G3: 'L2 and L3 pass a green build that Piper or the host ran itself. Switched off the same holds at L1. A red build and one only reported by the agent always ask.',
  G4: 'L2 and L3 pass a review without findings. Switched off the same holds at L1. Findings always ask.',
  G6: 'L3 lets the agent fix the first red pipeline. Switched off the same holds at L1 and L2. A second red pipeline always asks, and so does the first when you agreed to finish the line at the push.',
};

/** why the gate asks: said on its card */
export function gateWhy(run: LineRun, mandatory: string[]): string {
  const g = run.gate;
  if (!g) return '';
  if (mandatory.includes(g.gate)) return g.gate === 'G7' || g.gate === 'G8' ? 'This asks unless you agreed to it at the push: no level and no setting passes it.' : 'This always asks: no level and no setting passes it.';
  if (g.gate === 'GX') return 'Asks because a step did more than its scope allows.';
  if (g.gate === 'GM') return 'Asks because the state changed by hand during a step.';
  if (g.ctx.exhausted) return 'Asks because the fix rounds are used up.';
  if (g.ctx.unchanged) return 'Asks because the step changed nothing.';
  if (g.ctx.ok === false) return 'Asks because the step failed.';
  if (g.ctx.answered) return 'Asks because you answered the agent during the step.';
  if (g.gate === 'G3' && g.ctx.skipped) return 'Asks because nothing was built.';
  if (g.ctx.host_verified === false) return g.ctx.unbuilt ? 'Asks because a part of the change was not built.' : 'Asks because the result is reported by the agent only.';
  return 'Asks at this project’s level.';
}

/** what of a line asks now and was not announced yet; the first state after a load announces nothing */
export const lineNews = (seen: Set<string> | null, asks: LineAsk[]): LineAsk[] => seen ? asks.filter((a) => !seen.has(a.key)) : [];

/** what is announced already. The lead's stay: right after a restart of piperd they are away for a moment and come back the same */
export const seenAsks = (seen: Set<string> | null, asks: LineAsk[]): Set<string> => new Set([...asks.map((a) => a.key), ...[...seen ?? []].filter((k) => k.startsWith('lead:'))]);

/** the line that waits for you longest, besides the one you just decided */
export const nextWaiting = (list: LineRun[], id: string): LineRun | null => list.filter((r) => r.id !== id && r.status === 'gate' && !lineClosed(r))
  .sort((a, b) => (a.gate?.opened ?? 0) - (b.gate?.opened ?? 0))[0] ?? null;

/** what the card's buttons may do now */
export function gateCan(run: LineRun, note: string, busy: boolean, fix = ''): { cont: boolean; ret: boolean; other: boolean } {
  const open = run.status === 'gate' && !!run.gate && !busy;
  const unbuilt = run.gate?.gate === 'G3' && !!run.gate.ctx.skipped;   // nothing was built: the agent would have nothing to fix
  return { cont: open && !!run.gate?.evidence, ret: open && !!(note.trim() || fix) && !['GX', 'GM'].includes(run.gate?.gate ?? '') && !unbuilt, other: open };
}

const STRIP_SHORT: Record<string, string> = { intake: 'Analysis', implement: 'Implementation', verify: 'Build', review: 'Review', fix: 'Fix', push: 'Push', ci: 'Pipeline', mr_draft: 'MR draft', mr: 'Merge request', deploy: 'Test branch' };
const STRIP_CLASS: Record<string, string> = { done: 'done', skipped: 'skipped', failed: 'bad', now: 'next', todo: '' };

/** the line's steps in the session header, where an ordinary session shows its issue workflow */
export function lineStrip(strip: LineStripStep[]): HTMLElement {
  return h('ol', { class: 'cflow', 'aria-label': 'line steps' }, ...strip.map((st) => {
    const label = st.kind === 'gate' ? st.node : STRIP_SHORT[st.node] ?? st.label;
    const mark = st.state === 'done' ? '✓ ' : st.state === 'failed' ? '✗ ' : '';
    return h('li', { class: `fstep ${STRIP_CLASS[st.state] ?? ''}`, title: `${st.kind === 'gate' ? st.node + ' ' : ''}${st.label}: ${st.state}` }, mark + label);
  }));
}

const AFTER_MS = 30_000;
const plural = (n: number, one: string): string => `${n} ${one}${n === 1 ? '' : 's'}`;

/** a row of the steps: a gate often has the name of the step it decides about */
export const stepName = (r: Pick<LineRailRow, 'kind' | 'label'>): string => (r.kind === 'gate' ? `Decision: ${r.label}` : r.label);

/** a record's words without the inner numbers of the gates ("Gate G2 opened: Implementation done"); older records have them */
export const noCodes = (text: string): string => text.replace(/\b(Gate|at) G[1-8MX] (?=\S)/g, '$1 ');

/** the same steps as one bar for the context panel, where an ordinary session shows its workflow (board.ts flowBar) */
export function lineBar(strip: LineStripStep[]): HTMLElement {
  const bar = h('ol', { class: 'fbar', 'aria-label': 'line steps' }, ...strip.map((st) =>
    h('li', { class: STRIP_CLASS[st.state] ?? '', title: `${st.label}: ${st.state}`, 'aria-label': `${st.label}: ${st.state}` })));
  const over = strip.filter((x) => x.state === 'done' || x.state === 'skipped').length;
  const at = strip.find((x) => x.state === 'now' || x.state === 'failed');
  const words = h('p', { class: 'fwords' }, `${over} of ${strip.length} passed`);
  if (at) words.append(at.state === 'failed' ? ' · failed: ' : ' · now: ', h('b', {}, at.label));
  return h('div', { class: 'fbox' }, bar, words);
}

export interface LineStart { project?: string; issue?: { key?: string; gl: string; type: string; iid: number; web_url: string; title: string } }

type Setup = { agent: string; review_agent: string; runtime: 'hole' | 'direct'; opts: (keyof StartOpts)[] };
const HOLE_OPTS: (keyof StartOpts)[] = ['docker', 'unrestricted', 'idea'];

/** what a new line of the project works with until the human says otherwise */
export function lineSetup(p: LineProject | undefined, fallback: 'hole' | 'direct', codex: boolean): Setup {
  const runtime = p?.runtime === 'direct' || p?.runtime === 'hole' ? p.runtime : fallback;
  const agent = (a: string | undefined) => a === 'codex' && !codex ? '' : a ?? '';
  return { agent: agent(p?.agent) || 'claude', review_agent: agent(p?.review_agent), runtime, opts: runtime === 'direct' ? [] : [...(p?.opts ?? [])] };
}

/** "Claude · Hole + Docker" */
export function setupText(s: Pick<Setup, 'agent' | 'runtime' | 'opts'>, label: (k: keyof StartOpts) => string): string {
  return `${AGENT[s.agent] ?? s.agent} · ${s.runtime === 'direct' ? 'Direct' : ['Hole', ...s.opts.map(label)].join(' + ')}`;
}

export interface LinesDeps {
  /** what the New session dialog knows too: the checkouts, the forges, the sandbox options */
  projects(): Project[];
  forge(): { any: boolean; github: boolean };
  codex(): boolean;
  phone(): boolean;
  defaultRuntime(): 'hole' | 'direct';
  startOpt(key: keyof StartOpts): { label: string; hint: string; enforced: boolean };
  modalOver(title: string, ...content: (Node | null)[]): void;
  /** the module is on; false = no request leaves this view */
  on(): boolean;
  toast(text: string): void;
  select(sid: string): void;
  hasSession(sid: string): boolean;
  modal(title: string, ...content: (Node | null)[]): void;
  closeModal(): void;
  /** Settings › Lines: the projects that have lines */
  openSettings(): void;
  /** the app draws its navigation again (the count next to Lines) */
  changed(): void;
  /** puts the session's live terminal (or its state) into the line's own pane; false = there is no such session */
  sessionPane?(id: string, into: HTMLElement): boolean;
  focusSession?(id: string): void;
  /** the session runs, so it can be stopped */
  running?(sid: string): boolean;
  /** asks first, then stops the session */
  stopSession?(sid: string): void;
  /** stops it at once: the dialog here asked */
  endSession?(sid: string): Promise<void>;
  /** the terminals keep their size while a splitter is dragged, and are fitted once at its end */
  freeze?(on: boolean): void;
  foldIcon?(): Node;
  /** what this window remembers: the list folded, the line's share of the width */
  pref?: { get(key: string): string | null; set(key: string, value: string): void };
  /** the project's lead: its recommendation for the open gate; is the line under it (null = the project has no lead) */
  advice?(id: string): LeadAdvice | undefined;
  phase?(sid: string): string;
  leader?(project: string): LeadProject | undefined;
  leadOn?(): boolean;
  leadSettings?(): void;
  led?(project: string, id: string): boolean | null;
  lead?(project: string, id: string, on: boolean): Promise<boolean>;
  /** the dialog that writes a comment to an issue: preview, and one click that sends it */
  comment?(issue: SessionIssue, text: string, onSent: () => void): void;
}

/** note: what you wrote for the agent (the lead's text comes into it only by Edit); mr, test: what is ticked at the push */
interface Draft { note: string; edit?: boolean; title?: string; target?: string; description?: string; mr?: boolean; test?: boolean; then?: string[]; own?: Partial<Record<'title' | 'target' | 'description', boolean>> }

const cap = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);
const errText = (e: unknown) => String(e instanceof Error ? e.message : e);
const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });

export function createLines(deps: LinesDeps) {
  const listEl = h('aside', { class: 'ln-list' });
  const mainEl = h('div', { class: 'ln-main' });
  const triedText = new Map<string, string>();   // what you typed and did not send, by line
  const paneBar = h('div', { class: 'ln-sbar' });
  const paneBody = h('div', { class: 'ln-sbody' });
  const paneEl = h('aside', { class: 'ln-session', 'aria-label': 'session of the line' }, paneBar, paneBody);
  const stripEl = h('nav', { class: 'ln-strip', 'aria-label': 'lines' });
  const splitEl = h('div', { class: 'gsplit v ln-split', role: 'separator', 'aria-orientation': 'vertical', title: 'drag to resize, double-click = half and half' });
  const el = h('div', { class: 'ln-view' }, listEl, stripEl, mainEl);
  /** narrow: the line stands under the list in one scrolling column, so choosing it goes there */
  const toDetail = (): void => { if (mainEl.offsetTop > 0 && deps.phone()) mainEl.scrollIntoView({ block: 'start' }); };
  let decided = '';                          // the line decided last: from there you go on to the next one that waits
  let gateGo: (() => void) | null = null;    // the main answer of the gate on screen, for its key
  mainEl.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || !(e.metaKey || e.ctrlKey) || e.shiftKey || e.repeat || !gateGo || !(e.target instanceof HTMLElement) || !e.target.closest('.ln-gate')) return;
    e.preventDefault();
    gateGo();
  });
  let folded = deps.pref?.get('piper.lines.fold') === '1';
  let share = lineShare(Number(deps.pref?.get('piper.lines.split') || 0.5));
  let pane = '';      // the session open next to the line, and the line it belongs to
  let paneOf = '';
  let paneSig = '';
  const LEAD = 'lead';   // the pane shows the chat with the lead instead of a session
  let data: LinesList | null = null;
  let summary: LinesSummary | null = null;
  let error = '';
  let sel = '';
  let project = '';
  let busy = false;
  let loading: Promise<void> | null = null;
  let loadedAt = 0;
  let again: ReturnType<typeof setTimeout> | null = null;
  let shown = false;
  let detailSig = '';
  const openParts = new Set<string>();
  const afters = new Map<string, { updated: number; at: number; data: LineAfter }>();   // what came after a line's end, as last read
  const drafts = new Map<string, Draft>();
  const openBrief = new Set<string>();   // parts of a brief the reader unfolded

  const mandatory = () => data?.mandatory ?? ['G1', 'G5', 'G7', 'G8'];
  let showClosed = false;
  const mine = () => (data?.lines ?? []).filter((r) => !project || r.project === project);
  const runs = () => mine().filter((r) => showClosed || !lineClosed(r));
  const current = () => data?.lines.find((r) => r.id === sel) ?? null;
  const proposals = () => (data?.conductor ?? []).filter((p) => !project || p.project === project);
  const currentProposal = () => data?.conductor?.find((p) => conductorSel(p.id) === sel) ?? null;
  const draftOf = (run: LineRun): Draft => {
    const key = `${run.id}:${run.gate?.id ?? ''}`;
    let d = drafts.get(key);
    if (!d) { d = { note: '' }; drafts.set(key, d); }
    return d;
  };

  async function load(): Promise<void> {
    if (!deps.on()) { data = null; return; }
    if (loading) return loading;
    loading = (async () => {
      try {
        data = (await call<LinesList>('GET', '/api/lines')).data;
        error = '';
        if (project && !data?.projects.some((p) => p.key === project)) project = '';
        if (!current() && !currentProposal()) sel = pickFirst();
      } catch (e) {
        error = errText(e);
      } finally {
        loadedAt = Date.now();
        loading = null;
      }
      openChat();
      if (shown) draw();
    })();
    return loading;
  }

  // ---------------------------------------------------------------- a session next to its line
  /** the frame: the list whole or as a strip, and the session next to the line */
  function frame(): void {
    el.className = 'ln-view' + (folded ? ' folded' : '') + (pane ? ' with-session' : '');
    if (pane) { el.style.setProperty('--ln-a', `${share}fr`); el.style.setProperty('--ln-b', `${1 - share}fr`); }
  }
  function toggleList(): void {
    folded = !folded;
    deps.pref?.set('piper.lines.fold', folded ? '1' : '');
    frame();
  }
  function setShare(x: number): void {
    share = lineShare(x);
    frame();
  }
  splitEl.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    splitEl.setPointerCapture(e.pointerId);
    splitEl.classList.add('drag');
    deps.freeze?.(true);
    const from = mainEl.getBoundingClientRect().left;
    const width = paneEl.getBoundingClientRect().right - from;
    const move = (ev: PointerEvent) => setShare((ev.clientX - from) / width);
    const up = () => {
      splitEl.classList.remove('drag');
      splitEl.removeEventListener('pointermove', move);
      splitEl.removeEventListener('pointerup', up);
      splitEl.removeEventListener('pointercancel', up);
      deps.pref?.set('piper.lines.split', String(share));
      deps.freeze?.(false);
    };
    splitEl.addEventListener('pointermove', move);
    splitEl.addEventListener('pointerup', up);
    splitEl.addEventListener('pointercancel', up);
  });
  splitEl.addEventListener('dblclick', () => { setShare(0.5); deps.pref?.set('piper.lines.split', '0.5'); });

  /** another line picked while a session is open: its own session takes the place */
  function pick(id: string): void {
    sel = id;
    const run = pane ? current() : null;
    if (run && pane === LEAD) paneOf = id;
    else if (run) {
      const own = [String(run.current?.session ?? ''), run.sessions?.writer ?? '', ...lineSessions(run).map((x) => x.id).reverse()];
      pane = own.find((x) => x && deps.hasSession(x)) ?? (deps.leader?.(run.project) ? LEAD : '');
      paneOf = id;
    }
    draw(true);
    toDetail();
  }
  /** a step's session opens beside its line (on a phone it opens on its own) */
  function openPane(id: string): void {
    if (!id) return;
    if (id !== LEAD && (deps.phone() || !deps.sessionPane)) { deps.select(id); return; }
    pane = id;
    paneOf = sel;
    draw(true);
    if (id === LEAD) { deps.pref?.set('piper.lines.chat', ''); chat.focus(); }
    else deps.focusSession?.(id);
  }
  /** beside a line of a project with a lead stands the chat, where there is room, until you close it */
  function openChat(): void {
    const run = shown && !pane ? current() : null;
    if (!run || run.status === 'shadow' || !deps.leader?.(run.project)) return;
    if (deps.pref?.get('piper.lines.chat') !== 'closed' && !deps.phone() && el.clientWidth >= 1200) { pane = LEAD; paneOf = run.id; }
  }
  const chat = createLineChat({ lead: (p) => deps.leader?.(p), toast: deps.toast, select: deps.select, open: (id) => openPane(id), phase: (id) => deps.phase?.(id) ?? '', hasSession: deps.hasSession, stop: deps.stopSession,
    openSettings: () => (deps.leadSettings ?? deps.openSettings)(), reload: () => load() });
  function closePane(): void {
    if (pane === LEAD) deps.pref?.set('piper.lines.chat', 'closed');
    pane = '';
    drawPane();
    draw(true);
  }
  /** also on every render of the app: the terminal is the app's own, lent to this pane while it is open */
  function drawPane(): void {
    const run = pane && paneOf === sel ? current() : null;
    if (!run || !(pane === LEAD ? deps.leadOn?.() : deps.hasSession(pane))) pane = '';
    frame();
    if (!pane || !run) { paneEl.remove(); splitEl.remove(); clear(paneBody); paneSig = ''; return; }
    const tabs = [...(deps.leadOn?.() ? [{ id: LEAD, label: 'Lead' }] : []), ...lineSessions(run), ...(run.lead_chat ?? []).filter((c) => c.helper && deps.hasSession(c.helper)).map((c, i) => ({ id: c.helper!, label: i ? `Check ${i + 1}` : 'Check' }))]
      .filter((t) => t.id === LEAD || deps.hasSession(t.id));
    const runs = pane !== LEAD && !!deps.running?.(pane);
    const next = JSON.stringify([pane, tabs, runs]);
    if (next !== paneSig) {
      paneSig = next;
      paneBar.replaceChildren(h('div', { class: 'seg', role: 'group', 'aria-label': 'the lead and the sessions of the line' }, ...tabs.map((t) =>
        h('button', { class: t.id === pane ? 'on' : '', 'aria-pressed': String(t.id === pane), onclick: () => openPane(t.id) }, t.label))),
        h('span', { class: 'grow' }), ...(runs ? [h('button', { class: 'ghost small', title: 'end this session; the line and the conversation stay', onclick: () => deps.stopSession?.(pane) }, 'Stop')] : []),
        ...(pane === LEAD ? [] : [h('button', { class: 'ghost small', title: 'the whole session view, with its files and changes', onclick: () => deps.select(pane) }, 'Open on its own')]),
        h('button', { class: 'ghost small', 'aria-label': pane === LEAD ? 'Close the chat' : 'Close the session', title: 'close it: the line has the whole width', onclick: closePane }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
    }
    if (paneEl.parentElement !== el) el.append(splitEl, paneEl);
    if (pane === LEAD) {
      if (paneBody.childElementCount !== 1 || paneBody.firstElementChild !== chat.el) paneBody.replaceChildren(chat.el);
      chat.draw(run);
    } else deps.sessionPane?.(pane, paneBody);
  }

  function pickFirst(): string {
    const list = runs();
    for (const s of SECTIONS) {
      const hit = list.find((r) => sectionOf(r) === s.id);
      if (hit) return hit.id;
    }
    return '';
  }

  // ---------------------------------------------------------------- the list
  function drawList(): void {
    clear(listEl);
    const list = runs();
    const pills = (data?.projects ?? []).map((p) => {
      const n = (data?.lines ?? []).filter((r) => r.project === p.key && sectionOf(r) === 'needs').length;
      return h('button', { class: 'pill' + (project === p.key ? ' on' : ''), title: `only the lines of ${showBidi(p.key)} - click again for all`,
        onclick: () => { project = project === p.key ? '' : p.key; if (!runs().some((r) => r.id === sel) && !proposals().some((x) => conductorSel(x.id) === sel)) sel = pickFirst(); draw(true); } },
        markBidi(p.key), ' ', h('span', { class: 'count' + (n ? ' wait' : '') }, String(n)));
    });
    const picked = data?.projects.find((p) => p.key === project) ?? (data?.projects.length === 1 ? data.projects[0] : undefined);
    const head = h('div', { class: 'q-head' },
      h('div', { class: 'q-title' }, h('h2', {}, 'Lines'), h('span', { class: 'grow' }),
        h('button', { class: 'ghost', title: picked ? `level, gates and agents of ${showBidi(picked.key)}` : 'the projects that have lines',
          onclick: () => { if (picked) projectDialog(picked); else projectsDialog(); } }, picked ? 'Project' : 'Projects'),
        h('button', { class: 'ghost q-new', title: 'start a line from an issue or a text', disabled: !data?.projects.length, onclick: () => startDialog({ project }) }, '+ Line'),
        h('button', { class: 'ghost q-collapse', title: kbd('collapse to the strip (⌘B)'), 'aria-label': 'collapse to the strip', onclick: toggleList }, deps.foldIcon?.() ?? '«')),
      pills.length > 1 || project ? h('div', { class: 'row left ln-pills' }, ...pills) : null);
    const scroll = h('div', { class: 'q-scroll' });
    if (error) scroll.append(h('p', { class: 'q-empty bad' }, `Lines could not be read: ${error}`));
    if (data && !data.projects.length) {
      scroll.append(h('p', { class: 'q-empty' }, 'No project has lines yet. '),
        h('p', { class: 'q-empty' }, h('button', { class: 'small', onclick: () => deps.openSettings() }, 'Choose the projects')));
    } else if (data && !list.length && !proposals().length) {
      scroll.append(h('p', { class: 'q-empty' }, 'No line yet.'));
    }
    const asks = proposals();
    if (asks.length) {
      scroll.append(h('section', { class: 'q-sec needs blocked ln-conductor' },
        h('div', { class: 'q-sechead' }, h('div', { class: 'q-heading' }, h('span', { class: 'q-sectitle' }, 'Proposals'), h('span', { class: 'q-count' }, String(asks.length))),
          h('span', { class: 'q-hint' }, 'the conductor: nothing starts until you decide')),
        ...asks.map(proposalRow)));
    }
    for (const s of SECTIONS) {
      const rows = list.filter((r) => sectionOf(r) === s.id);
      if (!rows.length) continue;
      scroll.append(h('section', { class: `q-sec ${s.cls}` },
        h('div', { class: 'q-sechead' }, h('div', { class: 'q-heading' }, h('span', { class: 'q-sectitle' }, s.title), h('span', { class: 'q-count' }, String(rows.length))),
          s.hint ? h('span', { class: 'q-hint' }, s.hint) : null),
        ...rows.map(row)));
    }
    const closed = mine().filter(lineClosed).length;
    if (closed) scroll.append(h('p', { class: 'q-empty' }, `${closed} closed · `, h('button', { class: 'link small', onclick: () => { showClosed = !showClosed; if (!runs().some((r) => r.id === sel)) sel = pickFirst(); draw(true); } }, showClosed ? 'hide them' : 'show them')));
    listEl.append(h('div', { class: 'q-wrap' }, head, scroll));
    clear(stripEl);
    stripEl.append(h('button', { class: 'ghost', title: kbd('show the list of lines (⌘B)'), 'aria-label': 'show the list of lines', onclick: toggleList }, '»'),
      ...SECTIONS.flatMap((s) => list.filter((r) => sectionOf(r) === s.id)).map((r) => h('button', { class: 'ghost' + (r.id === sel ? ' on' : ''),
        title: `${showBidi(r.title)} - ${showBidi(lineSub(r))}`, 'aria-label': showBidi(r.title), 'aria-pressed': String(r.id === sel), onclick: () => pick(r.id) },
        h('span', { class: `st ${lineGlyph(r.status, r.proposals, lineAsks(r))}`, 'aria-hidden': 'true' }))));
  }

  function row(run: LineRun): HTMLElement {
    const glyph = lineGlyph(run.status, run.proposals, lineAsks(run));
    const choose = () => pick(run.id);
    return h('div', { class: `qi g-${glyph}${run.id === sel ? ' sel' : ''}`, tabindex: '0', role: 'button', 'data-line': run.id,
      onclick: choose, onkeydown: (ev: Event) => { const e = ev as KeyboardEvent; if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } } },
      h('span', { class: `st ${glyph}`, role: 'img', 'aria-label': run.status }),
      h('span', { class: 'qi-title' }, showBidi(run.title)),
      h('span', { class: 'qi-age' }, ago(run.status === 'gate' && run.gate ? run.gate.opened : run.updated)),
      h('span', { class: 'qi-sub' }, (project ? '' : showBidi(run.project) + ' · ') + showBidi(lineSub(run))),
      run.status === 'shadow' ? null : phaseBar(linePhases(run)),
      h('span', { class: 'qi-chips' }, leadNeeds(run) ? h('span', { class: 'qi-meta link', title: 'its message stands in the chat beside the line' }, 'lead: asks you') : null, ...lineChips(run).map((c) => h('span', { class: 'qi-meta ' + (c.cls ?? '') }, c.label)),
        lineClosed(run) ? h('span', { class: 'qi-meta' }, 'closed') : null,
        canClose(run) ? h('span', { class: 'qi-ops' }, h('button', { class: 'mini ghost', disabled: busy, title: 'Close: out of the list; asks whether its running sessions end too', 'aria-label': `Close ${showBidi(run.title)}`,
          onclick: (e: Event) => { e.stopPropagation(); closeDialog(run); } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }))) : null));
  }

  function proposalRow(p: LineConductorProposal): HTMLElement {
    const id = conductorSel(p.id);
    const pick = () => { sel = id; draw(true); toDetail(); };
    return h('div', { class: `qi g-wait${id === sel ? ' sel' : ''}`, tabindex: '0', role: 'button', 'data-proposal': p.id,
      onclick: pick, onkeydown: (ev: Event) => { const e = ev as KeyboardEvent; if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } } },
      h('span', { class: 'st wait', role: 'img', 'aria-label': 'proposal' }),
      h('span', { class: 'qi-title' }, `#${p.iid} ${showBidi(p.title)}`),
      h('span', { class: 'qi-age' }, ago(p.opened)),
      h('span', { class: 'qi-sub' }, showBidi(conductorSub(p, !project))),
      h('span', { class: 'qi-chips' }, h('span', { class: 'qi-meta' }, 'start a line?')));
  }

  /** the conductor's proposal in the detail: the same card as a gate, two answers */
  function conductorDetail(p: LineConductorProposal): void {
    const answer = async (decision: 'accept' | 'dismiss'): Promise<void> => {
      if (busy || !deps.on()) return;
      const picked = branch.value();
      busy = true;
      draw(true);
      let line = '';
      try {
        line = (await call<{ line?: string | null }>('POST', '/api/lines/conductor', { proposal: p.id, decision, branch: decision === 'accept' ? picked : '' })).data?.line ?? '';
      } catch (e) {
        deps.toast(`Conductor: ${errText(e)}`);
      }
      busy = false;
      await load();
      if (line) sel = line;
      else if (!currentProposal()) sel = pickFirst();
      draw(true);
      deps.changed();
    };
    const branch = branchField(() => p.project, p.iid);
    branch.load();
    const accept = h('button', { class: 'primary', disabled: busy, title: p.shadow ? 'Shadow: the line only records its plan' : 'The line starts with step 1: it reads the issue and writes the brief you approve at G1',
      onclick: () => void answer('accept') }, 'Start the line');
    const dismiss = h('button', { disabled: busy, title: 'Nothing starts; the proposal is closed', onclick: () => void answer('dismiss') }, 'Dismiss');
    mainEl.append(h('header', { class: 'head detail one', 'data-state': 'waiting' },
      h('div', { class: 'dh-top' },
        h('span', { class: 'st wait', role: 'img', 'aria-label': 'proposal' }),
        h('div', { class: 'title session-identity', title: `${showBidi(p.project)} · ${showBidi(p.title)}` },
          h('span', { class: 'session-project' }, showBidi(p.project)), h('span', { class: 'session-name-sep', 'aria-hidden': 'true' }, '/'),
          h('span', { class: 'session-label' }, showBidi(p.title))),
        h('div', { class: 'dh-chips' },
          p.web_url && /^https?:\/\//.test(p.web_url) ? h('a', { class: 'chip link', href: p.web_url, target: '_blank', rel: 'noopener' }, `#${p.iid} ↗`) : null,
          h('span', { class: 'chip warn' }, 'proposal')))),
      h('div', { class: 'ln-detail' },
        h('div', { class: 'pending ln-gate ln-proposal', tabindex: '0', 'aria-label': `Proposal: start a line from issue ${p.iid}` },
          h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, 'Proposal · Start a line'), h('span', { class: 'grow' }), h('span', { class: 'mut' }, clock(p.opened))),
          h('div', { class: 'pscroll' }, h('div', { class: 'pbody' }, h('div', { class: 'pctx' }, `Issue #${p.iid} of ${showBidi(p.project)}: ${p.why.join(', ') || 'news'}.`)),
            h('div', { class: 'pwhy' }, p.shadow
              ? 'This project is in shadow: starting records what the line would do and starts nothing.'
              : 'Nothing starts until you decide. The line replaces the inbox’s “analyze only” session for this issue: its first step reads the issue and writes the brief.'), p.shadow ? null : branch.el),
          h('div', { class: 'row pbtns' }, h('span', { class: 'grow' }), dismiss, accept))));
  }

  // ---------------------------------------------------------------- the detail
  function drawDetail(force: boolean): void {
    const run = current();
    // the same line in the same state keeps its DOM: a poll must not take a typed note, the focus or the scroll
    const ask = run ? null : currentProposal();
    const sig = JSON.stringify([run?.id, run?.updated, run?.status, run?.gate?.id, run?.gate?.evidence?.collected ?? null, busy, error && !data, ask,
      run ? [pane, run.lead_note?.at, run.message, run.commented, run.tried?.at, deps.leader?.(run.project)?.hold, deps.leader?.(run.project)?.paused, !!deps.leader?.(run.project), run.closed, deps.advice?.(run.id)?.id, deps.led?.(run.project, run.id)] : data && !data.lines.length ? data.projects : !!data]);
    if (!force && sig === detailSig) return;
    detailSig = sig;
    const focus = document.activeElement instanceof HTMLElement && mainEl.contains(document.activeElement) ? document.activeElement.dataset.f ?? '' : '';
    const scrollTop = mainEl.querySelector('.ln-detail')?.scrollTop ?? 0;
    clear(mainEl);
    if (ask) { conductorDetail(ask); return; }
    if (!run) {
      mainEl.append(data && !data.lines.length ? firstLine() : h('div', { class: 'ln-detail' }, h('p', { class: 'mut' }, data ? 'Choose a line on the left.' : error ? '' : 'Loading…')));
      return;
    }
    const worker = String(run.current?.session ?? '') || (run.sessions?.writer ?? '');   // of the running step, else the one that writes
    const settings = data?.projects.find((p) => p.key === run.project);
    const open = lineSection(run.status) !== 'done' && run.status !== 'shadow';
    const asks = lineAsks(run);
    const led = deps.led?.(run.project, run.id) ?? null;
    const entries: MenuEntry[] = [
      (open || run.status === 'done' && !lineClosed(run)) && led !== null && { label: led ? 'Take from the lead' : 'Put under the lead', title: led ? 'the line goes on; the lead no longer watches it' : 'the lead reads this line and recommends at its gates; you decide',
        run: () => void deps.lead?.(run.project, run.id, !led).then(() => draw(true)) },
      run.setup && run.status !== 'shadow' && { label: 'Agent and sandbox of this line…', hint: setupText(run.setup, (k) => deps.startOpt(k).label), run: () => setupDialog(run) },
      settings && { label: 'Lines of this project…', hint: `level ${settings.level}`, run: () => projectDialog(settings) },
      open && null,
      run.can_skip && { label: `Skip ${stepWord(run)}…`, disabled: busy, title: 'the line goes on without this step', run: () => skipDialog(run) },
      run.can_again && { label: `Run ${stepWord(run)} again…`, disabled: busy, title: 'the step starts anew from its beginning', run: () => againDialog(run) },
      open && { label: closesPart(run) ? 'Close this part' : 'Stop the line…', danger: true, disabled: busy, title: 'the line ends here: its branch, worktree and sessions stay', run: () => stopDialog(run) }];
    const more = h('button', { class: 'small ghost', 'aria-label': 'more actions', title: 'more actions' }, '⋯');
    more.addEventListener('click', () => toggleMenu(more, () => entries, { label: 'the line' }));
    mainEl.append(h('header', { class: 'head detail one', 'data-state': run.status === 'gate' ? 'waiting' : run.status },
      h('div', { class: 'dh-top' },
        h('span', { class: `st ${lineGlyph(run.status, run.proposals, lineAsks(run))}`, role: 'img', 'aria-label': asks ? 'waits for you' : run.status }),
        h('div', { class: 'title session-identity', title: `${showBidi(run.project)} · ${showBidi(run.title)}` },
          h('span', { class: 'session-project' }, showBidi(run.project)), h('span', { class: 'session-name-sep', 'aria-hidden': 'true' }, '/'),
          h('span', { class: 'session-label' }, showBidi(run.title))),
        h('span', { class: 'grow' }),
        h('div', { class: 'actions' },
          run.status === 'stalled' || run.status === 'paused' ? h('button', { class: 'small primary', disabled: busy, title: 'the line goes on from this step', onclick: () => void post(run, 'resume') }, 'Resume') : null,
          run.can_skip ? h('button', { class: 'small', disabled: busy, title: `the line goes on without ${stepWord(run)}; the gates before the push say that nobody did it`, onclick: () => skipDialog(run) }, 'Skip step') : null,
          canContinue(run) ? h('button', { class: 'small', disabled: busy, title: 'a change request or a further task: the same line goes on with its next part', onclick: () => continueDialog(run) }, 'Continue the line') : null,
          canClose(run) ? h('button', { class: 'small', disabled: busy, title: 'out of the list; asks whether its running sessions end too', onclick: () => closeDialog(run) }, 'Close') : null,
          lineClosed(run) ? h('button', { class: 'small', disabled: busy, title: 'back in the list', onclick: () => void close(run, false) }, 'Back to the list') : null,
          deps.leadOn?.() && pane !== LEAD ? h('button', { class: 'small', title: 'ask the lead about this line', onclick: () => openPane(LEAD) }, 'Lead') : null,
          worker && !pane && deps.hasSession(worker) ? h('button', { class: 'small', title: run.current?.session ? 'the session of the running step' : 'the session that writes for this line', onclick: () => openPane(worker) }, 'Session') : null,
          more))));
    const detail = h('div', { class: 'ln-detail' });
    if (run.status !== 'shadow') detail.append(phaseBar(linePhases(run), true));
    gateGo = null;
    const next = decided === run.id && run.status !== 'gate' ? nextWaiting(runs(), run.id) : null;
    if (next) detail.append(h('div', { class: 'row ln-next' }, h('span', { class: 'grow mut' }, 'Decided. Another line waits for you.'),
      h('button', { class: 'primary', 'data-f': 'next', title: showBidi(next.title), onclick: () => { decided = ''; sel = next.id; draw(true); toDetail(); mainEl.querySelector<HTMLElement>('.ln-gate')?.focus(); } }, `Next: ${showBidi(next.title.length > 40 ? next.title.slice(0, 39) + '…' : next.title)}`)));
    if (run.status === 'stalled') detail.append(h('p', { class: 'pwarn' }, `The step ended without a result${run.stalled ? ': ' + showBidi(run.stalled) : ''}. Nothing restarts by itself; Resume starts the step again.`,
      run.worktree || !run.setup ? null : h('span', {}, ' ', h('button', { class: 'small', disabled: busy, onclick: () => setupDialog(run) }, 'Change the target branch'))));
    if (asks) detail.append(askCard(run));
    if (run.status === 'queued' && run.wait) detail.append(h('p', { class: 'mut' }, `Waits: ${showBidi(run.wait)}`));
    if (run.status === 'shadow') detail.append(h('p', { class: 'mut' }, 'Shadow: the line only records what it would do. Nothing was started.'));
    for (const p of (run.proposals ?? []).filter((x) => !x.decided)) detail.append(proposalCard(run, p));
    if (run.status === 'gate' && run.gate) detail.append(gateCard(run));
    detail.append(standBox(run));
    const after = afterBox(run);
    if (after) detail.append(after);
    const howto = tryBox(run);
    if (howto) detail.append(howto);
    const tried = triedBox(run);
    if (tried) detail.append(tried);
    const message = messageBox(run);
    if (message) detail.append(message);
    const facts = run.status === 'shadow' ? [] : lineFactRows(run, stamp);
    if (facts.length) detail.append(factGrid(facts));
    const parts = railParts(run.rail ?? []);
    const steps = parts.reduce((n, p) => n + p.rows.filter((r) => r.kind !== 'gate' && (r.state === 'done' || r.state === 'bad')).length, 0);
    detail.append(fold(run, 'steps', `Steps · ${steps}${run.rounds.fix ? `, ${run.rounds.fix} fix ${run.rounds.fix === 1 ? 'round' : 'rounds'}` : ''}`, () => parts.flatMap((p) => [
      parts.length > 1 ? h('div', { class: 'prop-h' }, `${p.label} · ${stamp(p.since || run.created)}`) : null, railOf(p.rows)]).concat(fold(run, 'timeline', 'Every event by time', () => [timeline(run)])), run.status === 'shadow'));
    const brief = [...(run.gates ?? [])].reverse().find((g) => g.gate === 'G1' && g.evidence?.text);
    if (brief && brief.id !== run.gate?.id) detail.append(fold(run, 'brief', 'Brief', () => [briefView(showBidi(brief.evidence!.text), { openRel: () => undefined,
      isOpen: (k) => openBrief.has(`${brief.id}:${k}`), setOpen: (k, on) => { if (on) openBrief.add(`${brief.id}:${k}`); else openBrief.delete(`${brief.id}:${k}`); } })]));
    mainEl.append(detail);
    detail.scrollTop = scrollTop;
    if (focus) {
      const again = mainEl.querySelector<HTMLElement>(`[data-f="${focus}"]`);
      again?.focus();
      if (again instanceof HTMLTextAreaElement || again instanceof HTMLInputElement) again.setSelectionRange(again.value.length, again.value.length);
    }
  }

  /** a part of the overview that is folded until you want it; what you unfold stays unfolded */
  function fold(run: LineRun, name: string, title: string, body: () => (Node | null)[], first = false): HTMLElement {
    const key = `${run.id} ${name}`;
    const box = h('details', { class: 'ln-fold', open: first || openParts.has(key) }, h('summary', {}, title), ...body()) as HTMLDetailsElement;
    box.addEventListener('toggle', () => { if (box.open) openParts.add(key); else openParts.delete(key); });
    return box;
  }

  /** a line that ended: what somebody still did on its branch, and a review of that alone. Asked for the line on screen. */
  function afterBox(run: LineRun): HTMLElement | null {
    if (run.status !== 'done' && run.status !== 'stopped') return null;
    const had = afters.get(run.id);
    if (!had || had.updated !== run.updated || Date.now() - had.at > AFTER_MS) {
      afters.set(run.id, { updated: run.updated, at: Date.now(), data: had?.data ?? {} });
      void call<LineAfter>('GET', `/api/lines/${encodeURIComponent(run.id)}/after`).then(({ data }) => {
        const now = data ?? {};
        const was = afters.get(run.id);
        afters.set(run.id, { updated: run.updated, at: Date.now(), data: now });
        if (JSON.stringify(was?.data) !== JSON.stringify(now) && shown && sel === run.id) draw(true);
      }, () => undefined);   // no answer: what is known stays, the next look asks again
    }
    const a = had?.data ?? {};
    if (a.known === undefined) return null;
    const head = (when: number | undefined) => h('div', { class: 'pe-head' }, h('span', {}, 'Changed after the line ended'), when ? h('time', {}, ago(when)) : null);
    if (!a.known) return h('section', { class: 'pevidence ln-after', 'aria-label': 'changed after the line ended' }, head(0), h('div', { class: 'pe-row mut' }, `What changed is not known: ${a.why ?? ''}.`));
    const n = a.commits ?? 0, subjects = a.subjects ?? [], more = n - 2;
    const chips = [
      a.in_test === false && n ? h('div', { class: 'pe-row' }, h('span', { class: 'pe-chip warn' }, 'NOT IN TEST'), h('span', { class: 'mut' }, a.unpushed ? `${a.unpushed} of them not pushed either` : 'as this computer last saw the server'))
        : a.unpushed ? h('div', { class: 'pe-row' }, h('span', { class: 'pe-chip warn' }, 'NOT PUSHED'), h('span', { class: 'mut' }, plural(a.unpushed, 'commit'))) : null,
      a.dirty_count ? h('div', { class: 'pe-row' }, h('span', { class: 'pe-chip warn' }, 'NOT COMMITTED'), h('span', { class: 'mut' }, `${plural(a.dirty_count, 'file')}: ${showBidi((a.dirty ?? []).join(', '))}${a.dirty_count > (a.dirty ?? []).length ? ', …' : ''}`)) : null];
    const key = `${run.id} after`;
    const open = openParts.has(key);
    const list = open ? [h('div', { class: 'pe-row mut' }, 'Commits'), ...subjects.map((x) => h('div', { class: 'pe-row' }, showBidi(x))), n > subjects.length ? h('div', { class: 'pe-row mut' }, `and ${n - subjects.length} more`) : null,
      h('div', { class: 'pe-row mut' }, 'Files'), ...(a.files ?? []).map((x) => h('div', { class: 'pe-row mono' }, showBidi(x)))] : [];
    return h('section', { class: 'pevidence ln-after', 'aria-label': 'changed after the line ended' }, head(a.at),
      n ? h('div', { class: 'pe-row' }, h('b', {}, `${plural(n, 'commit')}${a.more ? ' or more' : ''}, ${plural(a.file_count ?? 0, 'file')}`), h('span', { class: 'mut' }, 'the line did not review them')) : null,
      n && !open ? h('div', { class: 'pe-row mut' }, `${showBidi(subjects.slice(0, 2).join(' · '))}${more > 0 ? ` · and ${more} more` : ''}`) : null,
      ...chips, ...list,
      n ? h('div', { class: 'row pbtns' },
        h('button', { class: 'link small', 'aria-expanded': String(open), 'data-f': 'after', onclick: () => { if (open) openParts.delete(key); else openParts.add(key); draw(true); } }, open ? 'Hide the changes' : 'Show the changes'),
        h('span', { class: 'grow' }),
        h('button', { class: 'primary', disabled: busy || !a.can, title: a.can ? 'another agent reads only these changes against the brief; its findings ask you here, and nothing is pushed without you' : a.why ?? '',
          onclick: () => void post(run, 'review') }, 'Review these changes')) : null,
      n && !a.can && a.why ? h('p', { class: 'mut small' }, `To review them, ${a.why}.`) : null);
  }

  /** a line that ended: how a person tries the change, step by step; the agent that made it wrote it */
  function tryBox(run: LineRun): HTMLElement | null {
    const lead = deps.leader?.(run.project);
    const how = tryOf(run);
    const ask = (label: string) => h('button', { class: 'link small', disabled: !!lead?.paused, onclick: () => { openPane(LEAD); chat.draft(HOW); } }, label);
    if (!how.text) {
      if (run.status !== 'done' || !lead) return null;
      return h('section', { class: 'pevidence ln-try' }, h('div', { class: 'pe-head' }, h('span', {}, 'How to try it by hand')),
        h('div', { class: 'pe-row mut' }, how.asked ? 'The lead is writing them; they will stand here.' : 'The agent of this line left no steps.'),
        how.asked ? null : h('div', { class: 'pe-row' }, ask('Ask the lead for them')));
    }
    const body = () => renderMarkdown(parseMarkdown(showBidi(how.text)), { openRel: () => undefined });
    if (run.status !== 'done') return fold(run, 'try', 'How to try it by hand', () => [body()]);
    const site = run.facts?.test_url && /^https?:\/\//.test(run.facts.test_url) ? run.facts.test_url : '';
    return h('section', { class: 'pevidence ln-try', 'aria-label': 'how to try it by hand' }, h('div', { class: 'pe-head' }, h('span', {}, 'How to try it by hand'),
      site ? h('a', { href: site, target: '_blank', rel: 'noopener' }, 'Open the test environment ↗') : null), body(),
      h('p', { class: 'mut small' }, how.by === 'agent' ? 'Written by the agent that made the change.' : `Written by the lead, ${new Date(how.at * 1000).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' })}. `,
        how.asked ? 'The lead is writing them anew.' : how.by === 'lead' && lead ? ask('Ask for them anew') : null));
  }

  /** a finished line: what is to be tried on the test environment and what somebody already tried */
  function triedBox(run: LineRun): HTMLElement | null {
    if (run.status !== 'done' || !run.deployed) return null;
    const checks = run.lead_note?.end === run.ended ? run.lead_note?.checks ?? [] : [];   // not an earlier part's
    const lead = deps.leader?.(run.project);
    if (!checks.length && !lead) return null;
    const known = checks.filter((c) => c.state !== 'open').length;
    const again = h('button', { class: 'link small', disabled: busy || !!lead?.paused, title: 'the lead reads the record and lists what to try and what is known', onclick: () => void sumUp(run) }, checks.length ? 'Read the record again' : 'Let the lead list it');
    return h('section', { class: 'pevidence', 'aria-label': 'tried on the test environment' },
      h('div', { class: 'pe-head' }, h('span', {}, 'Tried on the test environment'), h('time', {}, checks.length ? `${known} of ${checks.length}` : '')),
      ...(checks.length ? checkRows(checks) : [h('div', { class: 'pe-row mut' }, 'Nobody wrote down yet what to try there.')]),
      lead ? h('div', { class: 'pe-row' }, again) : null);
  }

  /** a finished line from an issue: after you tried it, the comment for the issue. The lead writes it, you read and send it */
  function messageBox(run: LineRun): HTMLElement | null {
    const issue = run.source?.issue;
    if (run.status !== 'done' || !issue || !deps.comment) return null;
    const ref = `#${issue.iid}`;
    const write = (text: string) => deps.comment!({ key: issue.key ?? `${issue.gl}#${issue.type}#${issue.iid}`, gl: issue.gl, type: 'issue', iid: issue.iid, title: issue.title ?? run.title, web_url: issue.web_url },
      text, () => { void load().then(() => draw(true)); });
    const said = run.tried ? h('div', { class: 'pe-row mut' }, `You tried it ${stamp(run.tried.at)}: ${showBidi(run.tried.text || 'it works')}`) : null;
    const box = (state: string, ...body: (Node | null)[]) => h('section', { class: 'pevidence ln-msg', 'aria-label': 'the message for the issue' },
      h('div', { class: 'pe-head' }, h('span', {}, `Message for issue ${ref}`), h('time', {}, state)), ...body);
    if (run.commented) return box(`sent ${stamp(run.commented)}`, said, h('div', { class: 'pe-row' }, 'The comment is in the issue. ',
      h('button', { class: 'link small', onclick: () => write('') }, 'Write another')));
    if (!run.tried) {
      const text = h('textarea', { rows: '2', 'data-f': 'tried', placeholder: 'What you tried and what you saw (it may stay empty)', 'aria-label': 'what you tried and what you saw' });
      text.value = triedText.get(run.id) ?? '';
      text.addEventListener('input', () => triedText.set(run.id, text.value));
      const works = h('button', { class: 'primary', disabled: busy, title: 'nothing is sent: you read the message first', onclick: () => void triedIt(run, text.value, write) }, 'It works, prepare the message');
      return box('when you have tried it', text, h('div', { class: 'row pbtns' }, h('span', { class: 'grow' }),
        h('button', { disabled: busy, title: 'the line goes on with what you write here', onclick: () => continueDialog(run, text.value) }, 'It does not work…'), works));
    }
    const m = run.message;
    const again = h('button', { class: 'link small', disabled: busy, onclick: () => void triedIt(run, run.tried?.text ?? '', write) }, 'Let the lead write it again');
    if (m?.state === 'done' && m.answer) return box('a draft, not sent', said, h('div', { class: 'ln-msgtext' }, showBidi(m.answer)),
      h('div', { class: 'row pbtns' }, deps.leader?.(run.project) ? again : null, h('span', { class: 'grow' }), h('button', { class: 'primary', onclick: () => write(m.answer ?? '') }, 'Read and send…')));
    const lead = deps.leader?.(run.project);
    return box('not sent', said, h('div', { class: 'pe-row mut' }, m ? (m.state === 'failed' ? 'The lead ended its turn twice without a message.' : `The lead writes it. ${showBidi(chatWaits(m, lead))}`)
      : 'Nobody drafts it: the project has no lead, or it is paused.'),
    h('div', { class: 'row pbtns' }, m && m.state !== 'failed' || !lead || lead.paused ? null : again, h('span', { class: 'grow' }), h('button', { onclick: () => write(run.tried?.text ?? '') }, 'Write it yourself…')));
  }

  /** you tried it and it works: the line keeps your words and the lead drafts the message; without a lead you write it */
  async function triedIt(run: LineRun, text: string, write: (text: string) => void): Promise<void> {
    if (!await post(run, 'tried', { text })) return;
    triedText.delete(run.id);
    const lead = deps.leader?.(run.project);
    if (!lead || lead.paused) write(text);
  }

  async function sumUp(run: LineRun): Promise<void> {
    try {
      await call('POST', '/api/lead/ask', { project: run.project, line: run.id, sum: true });
      deps.toast('The lead reads the line; the list appears here');
    } catch (e) {
      deps.toast(`Lead: ${errText(e)}`);
    }
  }

  /** the agent stopped in the middle of a step: what it waits for, and where the answer goes */
  function askCard(run: LineRun): HTMLElement {
    const id = String(run.current?.session ?? '');
    const ask = run.current?.ask ?? '';
    const again = h('button', { disabled: busy, title: 'the step starts anew from its beginning, without your answer', onclick: () => void post(run, 'resume') }, 'Run the step again');
    const answer = h('button', { class: 'primary', disabled: !id || !deps.hasSession(id), title: 'open the session of this step', onclick: () => openPane(id) }, ask ? 'Answer in the session' : 'Open the session');
    return h('div', { class: 'pending ln-gate', tabindex: '0', 'aria-label': `The agent waits for you: ${run.step?.label ?? ''}` },
      h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, `${run.step?.label ?? 'The step'} · the agent waits for you`)),
      h('div', { class: 'pscroll' }, h('div', { class: 'pbody' }, h('div', { class: 'pctx' }, showBidi(ask || run.current?.held || 'The session waits for your approval before it starts.'))),
        h('div', { class: 'pwhy' }, ask ? 'The step goes on after your answer; the gate after it then always asks.' : 'The step goes on once the session starts.')),
      h('div', { class: 'row pbtns' }, h('span', { class: 'grow' }), ask ? again : null, answer));
  }

  function railOf(rows: LineRailRow[]): HTMLElement {
    const rail = h('ol', { class: 'ln-rail', 'aria-label': 'line steps' });
    for (const g of railGroups(rows)) {
      if (!g.loop) { rail.append(step(g.rows[0])); continue; }
      rail.append(h('li', { class: 'ln-loop' },
        h('div', { class: 'prop-h' }, `${g.loop === 'ci' ? 'Pipeline fix' : 'Fix loop'} · round ${g.round}${g.round <= 2 ? ' of 2' : ''}`),
        h('ol', { class: 'ln-rail' }, ...g.rows.map((r) => step(r)))));
    }
    return rail;
  }

  function step(r: LineRailRow, meta = railMeta(r, mandatory())): HTMLElement {
    const cls = `ln-step ${r.state === 'now' ? 'next' : r.state}${r.kind === 'gate' ? ' gate' : ''}`;
    const name = stepName(r);
    return h('li', { class: cls },
      h('span', { class: 'ln-mark', 'aria-hidden': 'true' }, railMark(r)),
      r.session && deps.hasSession(r.session)
        ? h('button', { class: 'link ln-name', title: 'open the session of this step', ...(r.session === pane ? { 'aria-current': 'true' } : {}), onclick: () => openPane(String(r.session)) }, name)
        : h('span', { class: 'ln-name' }, name),
      h('span', { class: 'ln-meta' }, showBidi(meta)));
  }

  /** The open gate: three lines and the answers. What the host read stands folded under them; what is wrong never does. */
  function gateCard(run: LineRun): HTMLElement {
    const g = run.gate!;
    const d = draftOf(run);
    const label = data?.gates[g.gate] ?? run.step?.label ?? g.gate;
    const words = gateWords(run, label);
    const ev = g.evidence ?? null;
    const loop = run.loop === 'ci' ? `pipeline fix ${run.rounds.ci} of 2` : run.rounds.fix ? `fix round ${run.rounds.fix} of 2` : '';
    const stopped = !!g.ctx.held || ['G6', 'G7', 'G8'].includes(g.gate) && (g.ctx.ok === false || !!run.agreed);
    const unbuilt = g.gate === 'G3' && !!g.ctx.skipped;       // the agent would have nothing to fix
    const extra = ['GX', 'GM'].includes(g.gate);
    const advice = deps.advice?.(run.id);
    const lead = advice && atGate(advice, run.id, g.id) ? advice : undefined;
    const theirs = lead?.verdict === 'return' && !extra && !unbuilt ? lead.text : '';   // goes only with the answer that returns the work
    const ready = d.edit ? words.fix : theirs || words.fix;   // opened for editing, only what you left there goes
    const closing = g.gate === 'G5' && canAgree(ev?.then) ? closingBox(run, ev!.then!, d, lead?.mr ?? {}) : null;

    // the answers
    const ret = extra || unbuilt ? null : h('button', { title: words.fix ? `Sends the note to the agent; without one: ${words.fix}` : 'Sends the note to the agent and repeats the step',
      onclick: () => void decide(run, 'return', ready) }, words.ret);
    const cont = h('button', { title: ev ? 'Go on to the next step' : 'Waits for the host’s facts', onclick: () => void decide(run, words.go) }, words.cont);
    const again = unbuilt ? h('button', { onclick: () => void decide(run, 'again') }, 'Run it again') : null;
    const canFinish = g.can_finish && !closesPart(run);
    const same = g.gate === 'G2' && g.ctx.unchanged === true;   // Finish is the usual way on; the host lets Continue pass when there is something to push
    const finish = canFinish && (same || g.gate === 'G8') ? h('button', { onclick: () => void decide(run, 'finish') }, g.gate === 'G8' ? 'Finish without it' : 'Finish without a change') : null;
    const back = !!ret && (!!words.fix || g.ctx.ok === false && g.gate !== 'G7' && g.gate !== 'G8' || !!theirs);
    const first = same && finish ? finish : back ? ret : again ?? closing?.all ?? (extra ? null : cont);   // never one that cannot be pressed
    first?.classList.add('primary');
    first?.append(' ', h('kbd', {}, kbd('⌘⏎', 'Ctrl')));
    const typed = () => !!d.note.trim();
    gateGo = () => { const b = typed() && ret ? ret : first; if (b && !b.disabled) b.click(); };   // a note you wrote is for the agent
    const more = h('button', { class: 'small ghost', 'aria-label': 'more answers', title: 'more answers' }, '⋯');
    more.addEventListener('click', () => toggleMenu(more, () => [
      canFinish && !finish && { label: 'Finish without a change', disabled: busy, title: 'Nothing has to change in the repository: the line is done without a push and a merge request', run: () => void decide(run, 'finish') },
      { label: 'Take over', disabled: busy, title: 'Work in the session by hand; the line waits until you resume it', run: () => void decide(run, 'takeover') }, null,
      closesPart(run) ? { label: 'Close this part', disabled: busy, title: 'Nothing has to change in the repository: the line is finished as before', run: () => stopDialog(run) }
        : { label: 'Stop the line…', danger: true, disabled: busy, title: 'Its branch, worktree and session stay', run: () => stopDialog(run) }], { label: 'more answers' }));

    if (g.passing) gateGo = () => undefined;   // nothing to answer; ⋯ still stops it or takes it over
    if (g.passing) return h('div', { class: 'pending ln-gate', 'aria-label': words.title }, h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, words.title), h('span', { class: 'grow' }), more),
      h('div', { class: 'pctx' }, g.polled ? 'You agreed to this at the push. The pipeline of this commit runs once more: green, the line goes on; otherwise it asks you.'
        : 'You agreed to this at the push. The host looks whether everything is as you saw it…'));

    // the three lines
    const diff = gateDiff(run);
    const verdict = !lead ? '' : lead.verdict === 'continue' ? (words.go === 'skip' && !g.ctx.exhausted ? words.ret : closing ? 'Go on' : words.cont) : lead.verdict === 'return' ? words.ret : lead.verdict === 'ask_user' ? 'Decide yourself' : cap(verdictWord(lead.verdict));
    const next = first === finish && finish ? 'finish' : first === again && again ? 'again' : first === ret && ret ? 'fix' : 'go';
    const line = (name: string, fact: string, text: string) => [h('dt', {}, name), h('dd', {}, h('span', { class: 'ln-clamp', title: showBidi(`${fact} ${text}`.trim()) }, fact ? h('b', {}, showBidi(fact)) : null, fact && text ? ' ' : null, showBidi(text)))];
    const three = h('dl', { class: 'ln-three' }, ...(ev || diff.fact ? line('What is different', diff.fact, diff.text) : []), ...(lead ? line('The lead', `${verdict}.`, lead.reason) : []),
      ...(closing ? [] : line('What happens', '', gateNext(run, next))));

    // the text for the agent: the lead's as it is until you change it
    const note = h('textarea', { rows: '3', 'data-f': 'note', 'aria-label': 'Note to the agent', placeholder: 'What the agent should change' });
    note.value = d.note;
    const edit = (text: string) => { d.edit = true; d.note = text; draw(true); mainEl.querySelector<HTMLElement>('[data-f="note"]')?.focus(); };
    // without a text there is nothing to return: at the last steps a link opens the note, elsewhere the button itself does
    const empty = !!ret && !d.edit && !theirs && !words.fix;
    const last = ['G5', 'G7', 'G8'].includes(g.gate);
    const open = empty && !last ? h('button', { title: 'write what the agent should change', onclick: () => edit('') }, 'Return with a note…') : null;
    const to = !ret || open ? null : d.edit ? h('label', { class: 'pctx' }, `Goes to the agent with “${words.ret}”`, note)
      : theirs ? h('div', { class: 'ln-send' }, h('div', { class: 'feed-msg-who mut' }, `Goes to the agent with “${words.ret}” · prepared by the lead `, h('button', { class: 'link small', onclick: () => edit(theirs) }, 'Edit')),
        h('div', { class: 'feed-msg-text mut ln-clamp', title: showBidi(theirs) }, showBidi(theirs)))
        : h('button', { class: 'link small ln-addnote', onclick: () => edit('') }, empty ? 'Return it with a note…' : 'Add a note to the agent…');

    // what is behind them
    const brief = g.gate === 'G1' && !!ev?.text;
    const boxes = ev?.boxes ?? [];
    const rest: (Node | null)[] = [];
    if (brief) rest.push(fold(run, `brief ${g.id}`, 'Brief', () => [briefView(showBidi(ev!.text), { openRel: () => undefined, isOpen: (k) => openBrief.has(`${g.id}:${k}`),
      setOpen: (k, on) => { if (on) openBrief.add(`${g.id}:${k}`); else openBrief.delete(`${g.id}:${k}`); },
      answer: (n) => { edit(`${d.note.trimEnd()}${d.note.trim() ? '\n' : ''}Question ${n}: `); mainEl.querySelector<HTMLElement>('[data-f="note"]')?.scrollIntoView({ block: 'center' }); } })], true));
    if (ev && (boxes.length || ev.text && !brief)) rest.push(fold(run, `facts ${g.id}`, showBidi(factsTitle(boxes)), () => [
      ev.summary && !brief ? h('div', { class: 'pctx' }, showBidi(ev.summary)) : null, ...boxes.map((b) => evidenceBox(b)),
      ev.text && !brief && g.gate !== 'G7' ? h('pre', { class: 'pe-diff ln-gatetext' }, showBidi(ev.text)) : null]));
    if (lead) rest.push(fold(run, `lead ${g.id}`, 'Why the lead says so', () => [h('p', { class: 'pctx' }, showBidi(lead.reason)),
      lead.text ? h('p', { class: 'pctx' }, showBidi(`${lead.verdict === 'return' ? 'Its text for the agent' : 'Its words'}: ${lead.text}`)) : null]));

    const field = (key: 'title' | 'target' | 'description', text: string, first: string, area = false) => mrField(d, key, text, first, area);
    const fields = g.gate === 'G7' ? h('div', { class: 'ln-fields' }, field('title', 'Title', lead?.mr?.title ?? run.mr_draft?.title ?? ''), field('target', 'Into', lead?.mr?.target ?? run.mr_draft?.target ?? ''),
      field('description', lead?.mr?.description ? 'Description · written by the lead' : 'Description', lead?.mr?.description ?? run.mr_draft?.description ?? '', true)) : null;
    const sync = () => {
      const can = gateCan(run, d.note, busy, ready);
      cont.disabled = !can.cont;
      if (closing) closing.all.disabled = !can.cont || !closing.some();
      for (const b of [finish, again, open]) if (b) b.disabled = !can.other;
      if (ret) ret.disabled = !can.ret;
    };
    note.addEventListener('input', () => { d.note = note.value; sync(); });
    closing?.on(sync);
    sync();
    const command = unbuilt ? h('button', { class: 'link small', onclick: () => { const p = data?.projects.find((x) => x.key === run.project); if (p) projectDialog(p); } }, 'Set the test command…') : null;
    const mark = g.ctx.ok === false ? h('span', { class: 'prisk high' }, 'FAILED') : g.ctx.trouble === true ? h('span', { class: 'prisk medium' }, 'NEEDS A LOOK') : null;
    const buttons = [open ?? (empty ? null : ret), finish, cont, again, closing?.all ?? null].filter((b): b is HTMLButtonElement => !!b && b !== first);
    return h('div', { class: 'pending ln-gate', tabindex: '0', 'aria-label': `Your decision: ${words.title}` },
      h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, words.title), loop || stopped ? h('span', { class: 'mut' }, [loop, stopped ? 'stopped here' : ''].filter(Boolean).join(' · ')) : null,
        h('span', { class: 'grow' }), mark, more),
      three, ...gateWarns(run).map((x) => h('div', { class: 'pwarn' }, showBidi(x))),
      ev ? null : h('div', { class: 'pctx' }, 'The host is reading the facts; going on waits for them.'),
      stopped ? closingSteps(run) : null, closing?.el ?? null, fields, to, ...rest,
      h('div', { class: 'pwhy' }, gateWhy(run, mandatory())),
      h('div', { class: 'row pbtns ln-foot' }, command, h('span', { class: 'grow' }), ...buttons, first));
  }

  /** what a field starts with; newer words of the lead come in only where you changed nothing */
  function prefill(d: Draft, key: 'title' | 'target' | 'description', first: string): void {
    if (d[key] === undefined || !d.own?.[key]) d[key] = first;
  }

  function mrField(d: Draft, key: 'title' | 'target' | 'description', text: string, first: string, area = false): HTMLElement {
    prefill(d, key, first);
    const input = area ? h('textarea', { rows: '6', 'data-f': key, 'aria-label': text }) : h('input', { type: 'text', 'data-f': key, 'aria-label': text });
    input.value = d[key] ?? '';
    input.addEventListener('input', () => { d[key] = input.value; d.own = { ...d.own, [key]: true }; });
    return h('label', {}, text, input);
  }

  /** the push, the merge request and the test branch in one decision: what is ticked, and what stops it on the way */
  function closingBox(run: LineRun, then: LineThen, d: Draft, by: NonNullable<LeadAdvice['mr']>): { el: HTMLElement; all: HTMLButtonElement; some(): boolean; on(f: () => void): void } {
    const head = (run.gate?.evidence?.push?.head ?? '').slice(0, 7);
    let changed = (): void => undefined;
    const mrOk = !!then.mr && !then.mr.refused;
    const testOk = !!then.deploy && !then.deploy.refused;
    if (d.mr === undefined) d.mr = mrOk;
    if (d.test === undefined) d.test = testOk;
    if (then.mr) prefill(d, 'description', by.description ?? then.mr.draft.description ?? '');   // folded or not, what stands there goes
    const withMr = () => mrOk && !!d.mr;
    const withTest = () => testOk && !!d.test && (withMr() || !then.mr);
    const all = h('button', { onclick: () => { d.then = [...(withMr() ? ['mr'] : []), ...(withTest() ? ['deploy'] : [])]; void decide(run, 'continue'); } });
    const words = h('span', {});
    all.append(words);
    const row = (name: string, text: string, on: boolean, fixed: boolean, set?: (v: boolean) => void) => {
      const box = h('input', { type: 'checkbox', checked: on, disabled: fixed });
      box.checked = on;
      box.addEventListener('change', () => { set?.(box.checked); update(); });
      return { box, el: h('label', { class: 'ln-check' }, box, h('b', {}, name), h('span', { class: 'mut' }, showBidi(text))) };
    };
    const push = row('Push the branch', `${run.branch} → the server${head ? `, last commit ${head}` : ''}`, true, true);
    const mr = then.mr ? row('Create the merge request', then.mr.refused || (then.ci ? 'when the pipeline is green' : 'no pipeline is known in this repository: nothing checks the push first'), !!d.mr && mrOk, !mrOk, (v) => { d.mr = v; }) : null;
    const test = then.deploy ? row(`Merge into ${then.deploy.to}`, then.deploy.refused || `${then.deploy.new} ${then.deploy.new === 1 ? 'commit is' : 'commits are'} new for it; only this line’s branch${then.mr ? '' : then.ci ? ', when the pipeline is green' : ', without a pipeline'}`,
      withTest(), !testOk, (v) => { d.test = v; }) : null;
    const fields = then.mr && mrOk ? h('div', { class: 'ln-fields' }, mrField(d, 'title', 'Title', by.title ?? then.mr.draft.title ?? ''), mrField(d, 'target', 'Into', by.target ?? then.mr.draft.target ?? ''),
      fold(run, `mr ${run.gate?.id ?? ''}`, by.description ? 'Description · written by the lead' : 'Description', () => [mrField(d, 'description', '', by.description ?? then.mr!.draft.description ?? '', true)])) : null;
    const update = () => {
      if (test) { test.box.disabled = !testOk || !!then.mr && !withMr(); test.box.checked = withTest(); }   // there is no merge into the test branch without the merge request
      fields?.classList.toggle('hidden', !withMr());
      const n = 1 + Number(withMr()) + Number(withTest());
      words.textContent = n === 3 ? 'Do all three' : n === 2 ? 'Do both' : 'Push';
      changed();
    };
    const el = h('div', { class: 'ln-closing' }, h('div', { class: 'ln-checks' }, push.el, mr?.el ?? null, test?.el ?? null), fields,
      h('div', { class: 'pwhy' }, `It stops and asks you when ${then.ci ? 'the pipeline is red or was not seen' : 'a pipeline is red'}, when the merge has a conflict, or when the branch is no longer at ${head || 'this commit'}.`));
    update();
    return { el, all, some: () => withMr() || withTest(), on: (f) => { changed = f; } };
  }

  /** where the last steps stopped: what is done of them and what is not */
  function closingSteps(run: LineRun): HTMLElement {
    const rows = railParts(run.rail ?? []).at(-1)!.rows;
    const last = ['push', 'ci', 'mr', 'deploy'].map((n) => rows.filter((r) => r.node === n).at(-1)).filter((r): r is LineRailRow => !!r);
    return h('ol', { class: 'ln-rail', 'aria-label': 'the last steps' }, ...last.map((r) => step(r, closingMeta(r))));
  }

  /** the head of the line: the lead's summary; what moved since it, or without a lead the facts alone */
  function standBox(run: LineRun): HTMLElement {
    const note = run.lead_note;
    const f = lineFacts(run);
    const facts = [f.done && `Done: ${f.done}.`, `Now: ${f.now}.`, f.left && `Left: ${f.left}.`].filter(Boolean).join(' ');
    const moved = note && (note.end ? note.end !== run.ended : note.gate !== run.gate?.id);
    return h('section', { class: 'pevidence ln-stand', 'aria-label': 'where the line stands' },
      h('div', { class: 'pe-head' }, h('span', {}, note ? 'Summary by the lead' : 'Where it stands'), note ? h('time', {}, ago(note.at)) : null),
      h('p', {}, showBidi(note ? note.text : facts)),
      moved ? h('p', { class: 'mut' }, showBidi(`Since then: ${cap(f.now)}.${f.left ? ` Left: ${f.left}.` : ''}`)) : null);
  }

  /** an event's proposal (lineevents.py): what happened, and the two answers; nothing moves before one */
  function proposalCard(run: LineRun, p: LineProposal): HTMLElement {
    const can = !busy && p.can === true;
    const news = p.kind === 'issue';
    const over = news && canContinue(run);
    const brief = news && (run.at === 'G1' || over);
    const accept = h('button', { class: 'primary', disabled: !can, title: !can ? 'The line cannot take it now: decide it when the line waits at a gate'
      : brief ? 'The line writes the brief anew with it and asks you to approve it again' : 'The line works it in, runs the build and tests and asks you again before the push',
      onclick: () => void post(run, 'proposal', { proposal: p.id, decision: 'accept' }) }, news ? 'Hand it to the line' : 'Fix it');
    const dismiss = h('button', { disabled: busy, title: 'Nothing changes; the proposal is closed', onclick: () => void post(run, 'proposal', { proposal: p.id, decision: 'dismiss' }) }, 'Dismiss');
    return h('div', { class: 'pending ln-gate ln-proposal', tabindex: '0', 'aria-label': `Proposal: ${p.title}` },
      h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, `Proposal · ${p.title}`), h('span', { class: 'grow' }), h('span', { class: 'mut' }, clock(p.opened))),
      h('div', { class: 'pscroll' }, h('div', { class: 'pbody' }, h('div', { class: 'pctx' }, showBidi(p.text)),
        p.url && /^https?:\/\//.test(p.url) ? h('a', { class: 'pe-link', href: p.url, target: '_blank', rel: 'noopener' }, 'Open on the forge ↗') : null),
        h('div', { class: 'pwhy' }, `Nothing happens until you decide. ${!news ? 'Fix it sends the line through fix, build and tests, and the push gate again.'
          : over ? 'Hand it to the line: it goes on with its next part, from a new brief and every gate again.'
          : brief ? 'Hand it to the line: the brief is written anew and asks for your approval again.'
            : 'Hand it to the line: it goes through fix, build and tests, review and the push gate again.'}`)),
      h('div', { class: 'row pbtns' }, h('span', { class: 'grow' }), dismiss, accept));
  }

  function timeline(run: LineRun): HTMLElement {
    const rows = [...(run.timeline ?? [])].reverse().map((t) => {
      const [first = '', ...rest] = showBidi(noCodes(t.text)).split('\n');
      const cut = first.indexOf(': ');
      const title = cut > 0 ? first.slice(0, cut) : first;
      const more = cut > 0 ? first.slice(cut + 2) : '';
      return h('div', { class: 'arow' + (t.kind === 'gate' ? ' risk-push' : t.kind === 'stalled' ? ' risk-prod' : '') },
        h('span', { class: 'atime', title: new Date(t.ts * 1000).toLocaleString() }, stamp(t.ts)),
        h('span', { class: 'aicon' }, h('span', { class: 'adot' })),
        h('span', { class: 'atext' }, h('b', {}, title), more ? h('span', { class: 'mut' }, ` · ${more}`) : null,
          rest.length ? h('details', { class: 'ln-more' }, h('summary', { class: 'mut small' }, `${rest.length} more lines`), h('pre', { class: 'pe-diff' }, rest.join('\n'))) : null),
        h('span', { class: 'aproj' }, ''));
    });
    return h('div', { class: 'audit ln-tl' }, h('div', { class: 'arows' }, ...rows));
  }

  // ---------------------------------------------------------------- decisions
  /** a finished line whose sessions still run: with it they end, or go on */
  function closeDialog(run: LineRun): void {
    const live = runningSessions(run, (sid) => !!deps.running?.(sid));
    if (!live.length || !deps.endSession) { void close(run, true); return; }
    const one = live.length === 1;
    const works = live.some((t) => deps.phase?.(t.id) === 'working');
    deps.modal('Close the line', h('p', {}, `“${showBidi(run.title)}” leaves the list. ${one ? `Its session ${live[0]!.label} still runs` : `${live.length} of its sessions still run: ${live.map((t) => t.label).join(', ')}`}.`),
      works ? h('p', { class: 'pwarn' }, 'It works right now: stopping ends that.') : null,
      h('p', { class: 'mut' }, 'The conversation, the branch and the worktree stay. A line you continue starts a new session.'),
      h('div', { class: 'row' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'),
        h('button', { onclick: () => { deps.closeModal(); void close(run, true); } }, 'Only close'),
        h('button', { class: 'primary', onclick: () => { deps.closeModal(); void close(run, true, live.map((t) => t.id)); } }, one ? 'Close and stop the session' : 'Close and stop the sessions')));
  }

  async function close(run: LineRun, on: boolean, end: string[] = []): Promise<void> {
    if (!await post(run, 'close', { on })) return;
    for (const sid of end) await deps.endSession?.(sid);
    if (on && sel === run.id && !showClosed) { sel = pickFirst(); draw(true); }
  }

  async function post(run: LineRun, op: 'close' | 'resume' | 'skip' | 'stop' | 'gate' | 'proposal' | 'continue' | 'setup' | 'tried' | 'review', body: Record<string, unknown> = {}): Promise<boolean> {
    if (busy || !deps.on()) return false;
    busy = true;
    draw(true);
    let ok = true;
    try {
      await call('POST', `/api/lines/${encodeURIComponent(run.id)}/${op}`, body);
    } catch (e) {
      ok = false;
      deps.toast(`Line: ${errText(e)}`);
    }
    busy = false;
    await load();
    draw(true);
    deps.changed();
    return ok;
  }

  async function decide(run: LineRun, decision: 'continue' | 'skip' | 'again' | 'return' | 'takeover' | 'finish', fix = ''): Promise<void> {
    const g = run.gate;
    if (!g) return;
    const d = draftOf(run);
    const then = g.gate === 'G5' ? d.then ?? [] : [];
    delete d.then;   // one press, one answer: a refused one is not repeated by “Only push”
    const values = decision === 'continue' && (g.gate === 'G7' || then.length) ? { title: d.title ?? '', target: d.target ?? '', ...(d.description === undefined ? {} : { description: d.description }), ...(then.length ? { then } : {}) } : undefined;
    const note = decision !== 'return' ? '' : d.note.trim() ? d.note : fix;   // the text for the agent goes only with the answer that sends the work back
    const done = await post(run, 'gate', { gate: g.id, decision, note, ...(values ? { values } : {}) });
    if (!done) return;
    drafts.delete(`${run.id}:${g.id}`);
    decided = run.id;
    draw(true);
    mainEl.querySelector<HTMLElement>('[data-f="next"]')?.focus();   // one key decides, another one moves on: never two gates by one press
  }

  /** the next part of a finished line: what is asked now, and where it will work */
  function continueDialog(run: LineRun, first = ''): void {
    const issue = run.source?.issue;
    const text = h('textarea', { rows: '4', placeholder: issue ? 'What should be done now (the issue is read again in any case)' : 'What should be done now, in your words', 'aria-label': 'what to do now' });
    text.value = first;
    const go = h('button', { class: 'primary' }, 'Continue the line');
    const send = async () => {
      if (!issue && !text.value.trim()) { text.focus(); return; }
      go.disabled = true;
      if (await post(run, 'continue', { text: text.value })) deps.closeModal();
      else go.disabled = false;
    };
    go.addEventListener('click', () => void send());
    text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void send(); } });
    deps.modal('Continue the line', h('div', { class: 'workdlg ln-start' }, h('div', { class: 'wk-pane' }, h('div', { class: 'wk-form' },
      h('p', { class: 'mut' }, showBidi(run.title)),
      h('div', { class: 'wk-task' }, h('div', { class: 'wk-tasklabel' }, h('label', { class: 'wk-label' }, 'What to do now')), text),
      h('p', { class: 'mut small' }, `Part ${(run.part ?? 1) + 1} starts with a new brief and asks at every gate again. ${run.branch
        ? 'The line goes on in its branch and its open merge request. Once that is merged into the target branch it takes a new branch from there; a merge into a test branch does not count.' : ''} A removed worktree is made again.`)))),
      h('div', { class: 'row wk-foot' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'), go));
    text.focus();
  }

  /** the branches an issue already has: "" = a new one. Hidden while there is none. */
  function branchField(project: () => string, iid: number): { el: HTMLElement; value: () => string; load: () => void } {
    const pick = h('select', { 'aria-label': 'Branch' });
    const box = h('div', {});
    const field = h('div', { class: 'wk-task' }, h('div', { class: 'wk-tasklabel' }, h('label', { class: 'wk-label' }, 'Branch')), pick,
      h('p', { class: 'mut small' }, 'This issue already has a branch. The line goes on there only when you choose it.'));
    let asked = '';
    const load = () => {
      const key = asked = project();
      clear(box);
      clear(pick);
      void call<{ branches: { name: string; date: string; where: string }[] }>('GET', `/api/lines/branches?project=${encodeURIComponent(key)}&iid=${iid}`).then((r) => {
        const rows = r.data?.branches ?? [];
        if (asked !== key || !rows.length) return;
        pick.append(h('option', { value: '' }, 'a new branch from the target branch'),
          ...rows.map((b) => h('option', { value: b.name }, `go on in ${showBidi(b.name)} · ${b.date.slice(0, 10)}${b.where === 'server' ? ' · only on the server' : ''}`)));
        pick.value = '';
        box.append(field);
      }, () => { /* the line's first gate names such a branch too */ });
    };
    return { el: box, value: () => (box.firstChild ? pick.value : ''), load };
  }

  const ask = (title: string, text: string, label: string, go: () => void) => deps.modal(title, h('p', {}, text),
    h('div', { class: 'row' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'),
      h('button', { class: 'primary', onclick: () => { deps.closeModal(); go(); } }, label)));

  /** any step but the push and what follows it may be left out, also while its agent works */
  function skipDialog(run: LineRun): void {
    const session = run.current?.session ? ' Its session ends; what it changed stays in the worktree.' : '';
    ask(`Skip ${stepWord(run)}`, `“${showBidi(run.title)}” goes on without this step.${session} The gates before the push and the merge request say that nobody did it.`,
      'Skip the step', () => void post(run, 'skip', { at: run.at }));
  }

  function againDialog(run: LineRun): void {
    ask(`Run ${stepWord(run)} again`, 'The step starts from its beginning. Its session ends if it still works; what it changed stays in the worktree.',
      'Run it again', () => void post(run, 'resume'));
  }

  function stopDialog(run: LineRun): void {
    if (closesPart(run)) {
      deps.modal('Close this part', h('p', {}, `Part ${run.part} of “${showBidi(run.title)}” ends without a change. The line is finished as before; nothing is pushed or deleted.`),
        h('div', { class: 'row' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'),
          h('button', { class: 'primary', onclick: () => { deps.closeModal(); void post(run, 'stop'); } }, 'Close this part')));
      return;
    }
    deps.modal('Stop the line', h('p', {}, `“${showBidi(run.title)}” ends at ${run.step?.label || run.at}. Its branch, worktree and sessions stay; nothing is pushed or deleted.`),
      h('div', { class: 'row' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'),
        h('button', { class: 'primary danger', onclick: () => { deps.closeModal(); void post(run, 'stop'); } }, 'Stop the line')));
  }

  // ---------------------------------------------------------------- starting a line
  /** the agent, the sandbox and its options, as in New session */
  function setupControls(first: Setup): { agent: HTMLElement; review: HTMLElement; sandbox: HTMLElement; value(): Setup; set(v: Setup): void } {
    let v = first;
    const seg = <T extends string>(name: string, cls: string, items: [T, string][], get: () => T, set: (x: T) => void) => {
      const el = h('div', { class: `${cls} seg`, role: 'radiogroup', 'aria-label': name });
      const buttons = items.map(([id, text]) => h('button', { type: 'button', role: 'radio', disabled: id === 'codex' && !deps.codex(), onclick: () => { set(id); draw(); } }, text));
      el.append(...buttons);
      el.addEventListener('keydown', (e) => {
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
        e.preventDefault();
        const to = buttons.filter((b) => !b.disabled);
        const next = to[(to.indexOf(document.activeElement as HTMLButtonElement) + (e.key === 'ArrowRight' ? 1 : to.length - 1)) % to.length];
        next?.click();
        next?.focus();
      });
      const paint = () => buttons.forEach((b, i) => { const on = items[i]![0] === get(); b.classList.toggle('on', on); b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; });
      return { el, paint };
    };
    const agent = seg('Agent', 'wk-agent', [['claude', 'Claude'], ['codex', 'Codex']], () => v.agent, (x) => { v.agent = x; });
    const runtime = seg<'hole' | 'direct'>('Sandbox', 'wk-runtime', [['hole', 'Hole'], ['direct', 'Direct']], () => v.runtime, (x) => { v.runtime = x; });
    const review = h('select', { 'aria-label': 'Review agent' }, h('option', { value: '' }, 'The other agent'), h('option', { value: 'claude' }, 'Claude'), h('option', { value: 'codex', disabled: !deps.codex() }, 'Codex'));
    review.addEventListener('change', () => { v.review_agent = review.value; });
    const boxes = HOLE_OPTS.map((k) => {
      const o = deps.startOpt(k);
      const input = h('input', { type: 'checkbox', disabled: o.enforced });
      input.addEventListener('change', () => { v.opts = HOLE_OPTS.filter((x) => x === k ? input.checked : v.opts.includes(x)); });
      return { k, input, enforced: o.enforced, el: h('label', { class: 'so-choice', title: o.enforced ? 'Enabled globally' : o.hint }, input, o.label) };
    });
    const choices = h('div', { class: 'so-choices' }, ...boxes.map((b) => b.el));
    const native = h('p', { class: 'mut small so-native' }, h('i', { class: 'fi fi-shield-off', 'aria-hidden': 'true' }),
      h('span', {}, 'No sandbox: the agents run in your account with your own git login. The gates still ask, but only in Hole do the agents have no login to push with.'));
    const sandbox = h('div', { class: 'startopts ln-sandbox' }, h('span', { class: 'wk-label' }, 'Sandbox'), h('div', { class: 'so-line' }, runtime.el, choices, native));
    const draw = () => {
      agent.paint();
      runtime.paint();
      review.value = v.review_agent;
      for (const b of boxes) b.input.checked = b.enforced || v.opts.includes(b.k);
      choices.classList.toggle('hidden', v.runtime === 'direct');
      native.classList.toggle('hidden', v.runtime !== 'direct');
    };
    draw();
    return { agent: h('div', { class: 'wk-agent-field' }, h('div', { class: 'wk-agent-heading' }, h('span', { class: 'wk-label' }, 'Agent')), agent.el),
      review: h('div', { class: 'wk-agent-field' }, h('div', { class: 'wk-agent-heading' }, h('span', { class: 'wk-label' }, 'Review')), review), sandbox,
      value: () => ({ ...v, opts: v.runtime === 'direct' ? [] : [...v.opts] }), set: (x) => { v = x; draw(); } };
  }

  const defaultsOf = (key: string) => lineSetup(data?.projects.find((p) => p.key === key), deps.defaultRuntime(), deps.codex());

  /** another agent or sandbox for a line that is on its way */
  function setupDialog(run: LineRun): void {
    const now = run.setup!;
    const working = run.status === 'active';
    const c = setupControls({ agent: now.agent, review_agent: now.review_agent, runtime: now.runtime, opts: [...now.opts] });
    const target = h('input', { type: 'text', 'aria-label': 'target branch', autocapitalize: 'off', spellcheck: 'false', autocomplete: 'off',
      placeholder: data?.projects.find((p) => p.key === run.project)?.target || 'the default branch' });
    target.value = now.own.includes('target') ? now.target : '';
    const save = h('button', { class: 'primary', disabled: working }, 'Save');
    save.addEventListener('click', () => {
      save.disabled = true;
      void post(run, 'setup', { setup: { ...c.value(), ...(run.worktree ? {} : { target: target.value.trim() }) } }).then((ok) => { if (ok) deps.closeModal(); else save.disabled = false; });
    });
    deps.modal('Agent and sandbox', h('div', { class: 'workdlg ln-start' }, h('div', { class: 'wk-pane' }, h('div', { class: 'wk-form' },
      h('p', { class: 'mut' }, showBidi(run.title)), h('div', { class: 'wk-project-row' }, c.agent, c.review), c.sandbox,
      run.worktree ? null : h('div', { class: 'wk-task' }, h('label', { class: 'wk-label' }, 'Target branch'), target,
        h('p', { class: 'mut small' }, 'The line starts from it and its merge request goes there. Empty: the project’s.')),
      h('p', { class: 'mut small' }, working ? 'A step is running. Change this when it ends.'
        : 'Applies from the next step. Another agent or sandbox starts a new session; the brief and the results of the earlier steps go on with it.'))),
      h('div', { class: 'row wk-foot' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'), save)));
  }

  function startDialog(pre: LineStart = {}): void {
    if (!deps.on()) return;
    const projects = data?.projects ?? [];
    if (!projects.length) { deps.toast('No project has lines: choose them in Settings › Lines'); deps.openSettings(); return; }
    const forge = deps.forge();
    const pick = h('select', { 'aria-label': 'Project' }, ...projects.map((p) => h('option', { value: p.key }, showBidi(p.key))));
    pick.value = projects.some((p) => p.key === pre.project) ? String(pre.project) : projects.some((p) => p.key === project) ? project : projects[0]!.key;
    let issue = pre.issue && projects.some((p) => p.key === pre.project) ? pre.issue : undefined;
    let branch: ReturnType<typeof branchField> | null = null;
    let listOf = '';      // the project whose issues the list shows
    let picking = false;
    let search = '';
    let refSeq = 0;
    const text = h('textarea', { rows: '4', 'aria-label': 'task' });
    const chip = h('div', { class: 'wk-ref hidden' });
    const list = h('div', { class: 'issues hidden' });
    const toggle = h('button', { class: 'ghost small wk-issuelink', type: 'button', onclick: () => showIssues(!picking) });
    const branchBox = h('div', { class: 'ln-branch' });
    const hint = h('p', { class: 'mut small' });
    const earlier = h('div', {});
    const target = h('input', { type: 'text', 'aria-label': 'target branch', autocapitalize: 'off', spellcheck: 'false', autocomplete: 'off' });
    const lead = h('input', { type: 'checkbox', checked: true });
    const leadBox = h('label', { class: 'so-choice' }, lead, 'Put it under the project’s lead: it recommends at the gates, you decide');
    const remember = h('input', { type: 'checkbox' });
    const c = setupControls(defaultsOf(pick.value));
    const proj = () => projects.find((x) => x.key === pick.value);
    const tracker = () => forge.any && deps.projects().find((p) => p.key === pick.value)?.issue_tracker !== false;
    const start = h('button', { class: 'primary wk-start', type: 'button' }, 'Start the line', h('kbd', {}, kbd('⌘⏎', 'Ctrl')));

    const say = () => {
      const p = proj();
      clear(earlier);
      const had = issue ? linesOfIssue(data?.lines ?? [], pick.value, issue) : {};
      const line = had.open ?? had.over;
      if (line) {
        earlier.append(h('div', { class: 'pwarn' }, had.open ? 'This issue already has an open line. ' : 'This issue has a finished line. A change request goes on there, with its brief and its branch. ',
          h('button', { class: 'small', onclick: () => {
            deps.closeModal();
            sel = line.id;
            draw(true);
            if (!had.open) continueDialog(line);
          } }, had.open ? 'Open it' : 'Continue it')));
      }
      chip.classList.toggle('hidden', !issue);
      if (issue) {
        chip.replaceChildren(h('span', { class: 'chip wk-refchip', title: showBidi(issue.title) }, h('b', {}, `#${issue.iid}`), ' ' + showBidi(issue.title)),
          h('button', { class: 'link small wk-unref', type: 'button', 'aria-label': 'Remove issue', onclick: () => { setIssue(undefined); text.focus(); } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
      }
      text.placeholder = issue ? 'What the issue does not say (optional)…' : tracker() ? 'Describe the task or paste an issue URL…' : 'What should be done, in your words…';
      text.classList.toggle('hidden', picking);
      list.classList.toggle('hidden', !picking);
      toggle.disabled = !tracker() && !picking;
      toggle.replaceChildren(picking ? 'Back to task' : !tracker() ? 'No issue tracker linked' : issue ? 'Choose another issue' : 'Choose issue');
      toggle.classList.toggle('hidden', !forge.any);
      target.placeholder = markBidi(p?.target || 'the default branch');
      leadBox.classList.toggle('hidden', !!p?.shadow_effective || (deps.led?.(pick.value, '') ?? null) === null);
      const off = p?.disabled_gates.length ? ` ${p.disabled_gates.map((g) => data?.gates[g] ?? g).join(', ')} ${p.disabled_gates.length === 1 ? 'is' : 'are'} switched off at level ${p.level}.` : '';
      hint.textContent = markBidi(p?.shadow_effective ? 'Shadow mode: the line only records what it would do; nothing starts.'
        : `Starts with Intake and analysis and stops with a brief for you. Only you approve the brief, the push, the merge request${p?.deploy ? ' and the merge into the test branch' : ''}; the last ones can be agreed to at the push.${off}`);
    };
    const setIssue = (to: LineStart['issue']) => {
      ++refSeq;
      issue = to;
      clear(branchBox);
      branch = to ? branchField(() => pick.value, to.iid) : null;
      if (branch) { branchBox.append(branch.el); branch.load(); }
      say();
    };
    const showIssues = (on: boolean) => {
      picking = on && tracker();
      say();
      if (!picking) { text.focus(); return; }
      if (listOf === pick.value && !search && list.firstChild) { list.querySelector('input')?.focus(); return; }
      const key = listOf = pick.value;
      const rows = issueList({ project: key, search, phone: deps.phone(), current: () => key === pick.value && list.isConnected,
        over: (heading, body) => deps.modalOver(heading, body, h('button', { onclick: () => deps.closeModal() }, 'Back')),
        moved: (typed) => elsewhere(typed),
        choose: (it, gl) => {
          picking = false;
          setIssue({ gl: gl ?? '', type: 'issue', iid: it.iid, web_url: it.web_url ?? '', title: it.title });
          text.focus();
        } });
      search = '';
      list.replaceChildren(...rows.nodes);
      rows.focus();
    };
    /** an address of another project that has lines: go there and look for it */
    const elsewhere = (typed: string): boolean => {
      const ref = parseForgeUrl(typed, forge.github);
      if (!ref || ref.kind !== 'issue') return false;
      const to = projectForRef(ref, deps.projects().filter((p) => projects.some((x) => x.key === p.key)));
      if (!to || to === pick.value) return false;
      pick.value = to;
      changed();
      search = typed;
      showIssues(true);
      return true;
    };
    /** a pasted address is the issue, not the task's text */
    const pasted = () => {
      const typed = text.value.trim();
      const ref = parseForgeUrl(typed, forge.github);
      if (!ref || ref.kind !== 'issue' || /\s/.test(typed)) return;
      const to = projectForRef(ref, deps.projects().filter((p) => projects.some((x) => x.key === p.key)));
      if (!to) { hint.textContent = 'This issue belongs to no project that has lines.'; return; }
      if (to !== pick.value) { pick.value = to; changed(); }
      const mine = ++refSeq;
      hint.textContent = markBidi(`Reading #${ref.iid}…`);
      void api.issues(to, typed).then((r) => {   // an address asks for that one issue, in one request
        if (mine !== refSeq || text.value.trim() !== typed) return;
        const it = r.data?.issues.find((x) => x.iid === ref.iid);
        if (!it) { hint.textContent = markBidi(`#${ref.iid} was not found`); return; }
        text.value = '';
        setIssue({ gl: r.data?.projects?.[0] ?? '', type: 'issue', iid: it.iid, web_url: it.web_url ?? '', title: it.title });
      }, (e: unknown) => { if (mine === refSeq) hint.textContent = markBidi(`#${ref.iid} could not be read: ${errText(e)}`); });
    };
    const changed = () => {
      c.set(defaultsOf(pick.value));
      target.value = '';
      picking = false;
      setIssue(undefined);
    };
    pick.addEventListener('change', () => { const was = picking; changed(); if (was) showIssues(true); });
    text.addEventListener('input', pasted);

    const go = async () => {
      if (start.disabled) return;
      if (picking && !issue) { list.querySelector('input')?.focus(); return; }
      if (!issue && !text.value.trim()) { text.focus(); return; }
      if (!issue && parseForgeUrl(text.value.trim(), forge.github)) { deps.toast('The issue is not read yet'); return; }
      start.disabled = true;
      const setup = { ...c.value(), ...(target.value.trim() ? { target: target.value.trim() } : {}) };
      const key = pick.value;
      const p = proj()!;
      try {
        const made = (await call<LineRun>('POST', '/api/lines', { project: key, text: text.value, setup,
          ...(issue ? { issue, title: issue.title, branch: branch?.value() ?? '' } : {}) })).data;
        if (made?.id && lead.checked && !leadBox.classList.contains('hidden')) await deps.lead?.(key, made.id, true);
        if (remember.checked) await call('POST', '/api/lines/project', { project: key, values: { ...projectValues(p), ...c.value() } }).catch((e: unknown) => deps.toast(`The line started; the choice was not remembered: ${errText(e)}`));
        deps.closeModal();
        if (made?.id) { sel = made.id; if (project && project !== key) project = key; }
        await load();
        draw(true);
        deps.changed();
      } catch (e) {
        start.disabled = false;
        deps.toast(`Line not started: ${errText(e)}`);
      }
    };
    start.addEventListener('click', () => void go());
    const root = h('div', { class: 'workdlg ln-start' },
      h('div', { class: 'wk-pane' }, h('div', { class: 'wk-form' },
        h('div', { class: 'wk-project-row' }, h('div', { class: 'wk-project-field' }, h('label', { class: 'wk-label' }, 'Project'), pick), c.agent, c.review),
        h('div', { class: 'wk-task' }, h('div', { class: 'wk-tasklabel' }, h('label', { class: 'wk-label' }, 'Task'), toggle), chip, text, list),
        earlier, branchBox, c.sandbox,
        h('div', { class: 'wk-task' }, h('label', { class: 'wk-label' }, 'Target branch'), target,
          h('p', { class: 'mut small' }, 'The line starts from it and its merge request goes there.')),
        leadBox, hint)),
      h('div', { class: 'row wk-foot' }, h('label', { class: 'so-remember small', title: 'The agents, the sandbox and its options become this project’s default for lines' }, remember, h('span', {}, 'Remember', h('span', { class: 'so-rem-long' }, ' for this project'))),
        h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'), start));
    root.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void go(); }
      else if (e.key === 'Escape' && picking) { e.preventDefault(); e.stopPropagation(); showIssues(false); }
      else if (e.altKey && e.code === 'Digit2' && tracker()) { e.preventDefault(); showIssues(!picking); }
    });
    deps.modal('Start a line', root);
    setIssue(issue);
    if (issue) start.focus();
    else if (tracker()) showIssues(true);
    else text.focus();
  }

  /** no line yet: what a line is, and each project's way in */
  function firstLine(): HTMLElement {
    const ps = data?.projects ?? [];
    return h('div', { class: 'empty hub ln-first' }, h('h1', {}, ps.length ? 'Start your first line' : 'No project has lines yet'),
      h('p', {}, 'A line takes one issue through analysis, implementation, tests and review to a merge request. It stops at the gates and waits for your decision.'),
      ps.length ? h('div', { class: 'ln-ways' }, ...ps.map(projectRow)) : h('div', { class: 'hub-start' }, h('button', { class: 'primary', onclick: () => deps.openSettings() }, 'Choose the projects')),
      ps.length ? h('div', { class: 'hub-links' }, h('button', { class: 'link small', onclick: () => deps.openSettings() }, 'Add or remove projects…')) : null);
  }
  function projectRow(p: LineProject): HTMLElement {
    const facts = [`level ${p.level}`, setupText(lineSetup(p, deps.defaultRuntime(), deps.codex()), (k) => deps.startOpt(k).label),
      `merge request to ${p.target || 'the default branch'}`, p.deploy ? `test branch ${p.deploy}` : 'no test branch'];
    return h('div', { class: 'ln-way' }, h('div', { class: 'grow' }, h('b', {}, showBidi(p.key)), h('div', { class: 'mut small' }, showBidi(facts.join(' · ')))),
      h('button', { class: 'small', onclick: () => projectDialog(p) }, 'Settings'),
      h('button', { class: 'small primary', onclick: () => { deps.closeModal(); startDialog({ project: p.key }); } }, 'Start a line'));
  }
  function projectsDialog(): void {
    deps.modal('Projects with lines', h('div', { class: 'ln-ways' }, ...(data?.projects ?? []).map(projectRow)),
      h('div', { class: 'row' }, h('span', { class: 'grow' }), h('button', { onclick: () => { deps.closeModal(); deps.openSettings(); } }, 'Add or remove projects…'), h('button', { onclick: () => deps.closeModal() }, 'Close')));
  }

  // ---------------------------------------------------------------- one project's settings
  const projectValues = (p: LineProject) => ({ level: p.level, shadow: p.shadow, disabled_gates: [...p.disabled_gates], hold: p.hold, agent: p.agent, review_agent: p.review_agent, runtime: p.runtime,
    opts: [...(p.opts ?? [])], verify: p.verify, target: p.target ?? '', deploy: p.deploy ?? '', test_url: p.test_url ?? '', model_intake: p.model_intake ?? '', model_write: p.model_write ?? '', model_review: p.model_review ?? '' });
  function projectDialog(p: LineProject): void {
    const v = projectValues(p);
    const field = (label: string, help: string, ctl: Node, cls = '') => h('div', { class: 'st-field ' + cls },
      h('div', { class: 'st-description' }, h('div', { class: 'st-label' }, label), h('div', { class: 'st-help mut small' }, help)), h('div', { class: 'st-ctl' }, ctl));
    const choices = (name: string, opts: [string, string][], get: () => string, set: (x: string) => void) => {
      const box = h('span', { class: 'st-choices', role: 'radiogroup', 'aria-label': name });
      const paint = () => { clear(box); box.append(...opts.map(([val, text]) => h('button', { type: 'button', class: 'st-chip' + (get() === val ? ' on' : ''), role: 'radio', 'aria-checked': String(get() === val),
        onclick: () => { set(val); paint(); } }, text))); };
      paint();
      return box;
    };
    const sw = (label: string, on: boolean, locked: boolean, set: (x: boolean) => void, words: [string, string]) => {
      const input = h('input', { type: 'checkbox', role: 'switch', 'aria-label': label });
      input.checked = on;
      input.disabled = locked;
      const word = h('span', { class: 'mut small' }, on ? words[0] : words[1]);
      input.addEventListener('change', () => { set(input.checked); word.textContent = markBidi(input.checked ? words[0] : words[1]); });
      return h('div', { class: 'sc-switchline' }, h('label', { class: 'switch' }, input, h('span', { class: 'track', 'aria-hidden': 'true' })), word);
    };
    const gates = Object.entries(data?.gates ?? {}).filter(([id]) => /^G\d$/.test(id));
    const verify = h('input', { type: 'text', value: v.verify, placeholder: 'npm test', 'aria-label': 'build and test command' });
    const target = h('input', { type: 'text', value: v.target, placeholder: 'the default branch', 'aria-label': 'target branch', autocapitalize: 'off', spellcheck: 'false' });
    const deploy = h('input', { type: 'text', value: v.deploy, placeholder: 'none', 'aria-label': 'test branch', autocapitalize: 'off', spellcheck: 'false' });
    const testUrl = h('input', { type: 'text', value: v.test_url, placeholder: 'https://test.example.com', 'aria-label': 'test environment', autocapitalize: 'off', spellcheck: 'false' });
    const model = (key: 'model_intake' | 'model_write' | 'model_review', label: string, placeholder: string) => {
      const input = h('input', { type: 'text', value: v[key], placeholder, 'aria-label': label, autocapitalize: 'off', spellcheck: 'false' });
      input.addEventListener('input', () => { v[key] = input.value.trim(); });
      return input;
    };
    const optBox = h('div', { class: 'so-choices' });
    const holeOpts = () => optBox.replaceChildren(...HOLE_OPTS.map((k) => {
      const o = deps.startOpt(k);
      const input = h('input', { type: 'checkbox', disabled: o.enforced || v.runtime === 'direct' });
      input.checked = o.enforced || v.opts.includes(k);
      input.addEventListener('change', () => { v.opts = HOLE_OPTS.filter((x) => x === k ? input.checked : v.opts.includes(x)); });
      return h('label', { class: 'so-choice', title: o.enforced ? 'Enabled globally' : o.hint }, input, o.label);
    }));
    holeOpts();
    const led = deps.leader?.(p.key);
    const had = POWERS.map(([k]) => k).filter((k) => led?.powers?.includes(k));
    let powers = [...had];
    const save = h('button', { class: 'primary' }, 'Save');
    save.addEventListener('click', () => {
      save.disabled = true;
      v.verify = verify.value.trim();
      v.target = target.value.trim();
      v.deploy = deploy.value.trim();
      v.test_url = testUrl.value.trim();
      void call('POST', '/api/lines/project', { project: p.key, values: v }).then(async () => {
        if (led && powers.join() !== had.join()) await call('POST', '/api/lead/powers', { project: led.project, powers });
        deps.closeModal();
        await load();
        draw(true);
      }, (e) => { save.disabled = false; deps.toast(`Not saved: ${errText(e)}`); });
    });
    deps.modal(`Lines › ${p.key}`, h('div', { class: 'settings ln-project' },
      h('p', { class: 'mut' }, 'Set by you only. A session can neither read nor propose anything here.'),
      field('Level', LEVEL_HELP,
        choices('Level', (data?.levels ?? ['L0', 'L1', 'L2', 'L3']).map((l) => [l, l]), () => v.level, (x) => { v.level = x; })),
      field('Target branch', 'A line starts from this branch as the server has it, and its merge request goes there. Empty: the repository’s default branch, unless most merged merge requests went elsewhere - then the line waits until you set it.', target),
      field('Test branch', 'After the merge request the line asks whether to merge the line’s branch into this one too, for a test by the client. The line’s branch stays; the deployment is up to the project’s pipeline. Empty: no such step.', deploy),
      field('Test environment', 'The address where the test branch runs. It stands in the overview of a line and the lead names it when you ask where to try the change. No login in it.', testUrl),
      field('Build and test command', 'A line without a sandbox (Direct): Piper runs it itself in the line’s worktree and measures the result and the time. In Hole the line’s session runs it in its sandbox and the result says “reported by the agent”. Empty: the project’s own build, or none.', p.verify_hint ? h('div', { class: 'row' }, verify, h('button', { type: 'button', class: 'small', title: 'found in the project’s files; nothing is saved before Save', onclick: () => { verify.value = p.verify_hint!; verify.focus(); } }, `Use “${p.verify_hint}”`)) : verify),
      h('div', { class: 'st-fieldgroup' }, h('h3', { class: 'sc-heading' }, 'Gates'),
        ...gates.map(([id, label]) => {
          const locked = mandatory().includes(id);
          return field(label, locked ? 'Always asks.' : GATE_HELP[id] ?? 'Asks; switched off it is passed when nothing is wrong.',
            sw(label, !v.disabled_gates.includes(id), locked, (on) => { v.disabled_gates = v.disabled_gates.filter((g) => g !== id).concat(on ? [] : [id]); }, ['asks', 'skipped']), 'sc-option');
        })),
      led ? h('div', { class: 'st-fieldgroup' }, h('h3', { class: 'sc-heading' }, 'Lead'), h('p', { class: 'mut small' }, POWERS_HELP),
        ...POWERS.map(([k, label, help]) => field(label, help, sw(label, powers.includes(k), false, (on) => { powers = POWERS.map(([x]) => x).filter((x) => (x === k ? on : powers.includes(x))); }, ['by itself', 'asks you']), 'sc-option'))) : null,
      field('Shadow', 'The lines of this project only record their plan.', sw('Shadow', v.shadow, false, (on) => { v.shadow = on; }, ['on', 'off'])),
      field('Keep the session at a gate', 'Off: a session waiting at a gate is stopped after the timeout and resumed when you continue.', sw('Keep the session at a gate', v.hold, false, (on) => { v.hold = on; }, ['kept', 'stopped'])),
      field('Agent', 'Who writes: implementation and fixes.', choices('Agent', [['', 'Default'], ['claude', 'Claude'], ['codex', 'Codex']], () => v.agent, (x) => { v.agent = x; })),
      field('Review agent', 'Who reviews, in a fresh read-only session.', choices('Review agent', [['', 'The other one'], ['claude', 'Claude'], ['codex', 'Codex']], () => v.review_agent, (x) => { v.review_agent = x; })),
      field('Sandbox', 'Where the line’s sessions run. In Hole the agents have no login to push with. Direct runs them in your account with your own git login. Start a line can choose otherwise for one line.',
        choices('Sandbox', [['', `Default (${deps.defaultRuntime() === 'direct' ? 'Direct' : 'Hole'})`], ['hole', 'Hole'], ['direct', 'Direct']], () => v.runtime, (x) => { v.runtime = x; if (x === 'direct') v.opts = []; holeOpts(); })),
      field('Hole options', 'What the line’s Hole sessions start with, as in New session.', optBox),
      field('Model for the analysis', 'A model name or alias for the agent’s --model. Empty: opus with Claude, which uses more of the plan than a smaller model; Codex keeps its own. “inherit”: the agent’s own default.', model('model_intake', 'Model for the analysis', 'opus')),
      field('Model for the implementation', 'Implementation, fixes and an agent-run build share one session and so one model. Empty: opus with Claude, always the newest one; Codex keeps its own. A change counts from the session’s next start.', model('model_write', 'Model for the implementation', 'opus')),
      field('Model for the review', 'As for the analysis. A name that belongs to the other agent is not used.', model('model_review', 'Model for the review', 'opus')),
      h('div', { class: 'row ln-save' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'), save)));
  }

  function draw(force = false): void {
    if (pane || paneSig) drawPane();   // first: another line, or a session that is gone, closes it
    drawList();
    drawDetail(force);
  }

  return {
    el,
    /** where you write to the lead: an approval card stands above it */
    field: chat.field,
    /** the view is on screen (optionally on one line) */
    show(id = ''): void {
      shown = true;
      if (id) { sel = id; project = ''; }
      draw(true);
      void load().then(() => { if (id && (current() || currentProposal())) { draw(true); toDetail(); } });
    },
    hide(): void { shown = false; },
    /** every state poll: /api/state `lines`. Off or absent: the view forgets what it had and asks nothing. */
    sync(s: LinesSummary | null | undefined): void {
      summary = deps.on() ? s ?? null : null;
      if (!deps.on()) { data = null; error = ''; return; }
      if (!shown) return;
      const wait = loading ? 1500 : 1500 - (Date.now() - loadedAt);
      if (wait <= 0) { void load(); return; }
      drawDetail(false);
      again ??= setTimeout(() => { again = null; if (shown) void load(); }, wait);   // what changed just after a load is not lost
    },
    /** the session whose terminal is in the line's pane now ("" = none), and the pane drawn again */
    pane: () => (shown && pane !== LEAD ? pane : ''),
    drawPane,
    toggleList,
    line: () => (shown ? sel : ''),
    /** lines that wait for the human: the number next to Lines in the navigation */
    count: () => summary?.waiting ?? 0,
    startDialog(pre: LineStart = {}): void {
      if (data) startDialog(pre);
      else void load().then(() => startDialog(pre));
    },
    /** the enrolled projects, once the list was read (the inbox asks before it offers "Start a line") */
    enrolled: (key: string) => (summary?.projects ?? []).includes(key),
  };
}
