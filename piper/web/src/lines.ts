// Lines (module `lines`): one task from an issue to a merge request, in fixed steps with gates.
// A global view: the lines on the left, the chosen line's rail of steps on the right with its open
// gate's card inside the rail, then the timeline. piperd runs the line (lines.py, linerun.py); this
// view only reads GET /api/lines and posts the human's decisions. Nothing here asks piperd while
// the module is off.

import { call } from './api.js';
import { fmtTokens } from './convo.js';
import { ago, clear, h } from './dom.js';
import { evidenceBox } from './evidence.js';
import { atGate, verdictWord } from './lead.js';
import { markBidi, showBidi } from './text.js';
import type { LeadAdvice, LineConductorProposal, LineProject, LineProposal, LineRailRow, LineRun, LineStatus, LineStripStep, LinesList, LinesSummary } from './types.js';

export type LineSection = 'needs' | 'running' | 'shadow' | 'done';

/** where a line sits in the list: what waits for the human first, what only records, what is over last */
export function lineSection(status: LineStatus, proposals: { decided?: number }[] = [], asks = false): LineSection {
  if ((status === 'active' && asks) || status === 'gate' || status === 'stalled' || status === 'paused' || proposals.some((p) => !p.decided)) return 'needs';
  if (status === 'active' || status === 'queued') return 'running';
  return status === 'shadow' ? 'shadow' : 'done';
}

/** the running step's session waits for the human: a question, a permission, or its start */
export const lineAsks = (run: { status: LineStatus; current?: { blocked?: boolean } | null }): boolean => run.status === 'active' && !!run.current?.blocked;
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
const DECIDED: Record<string, string> = { continue: 'continued by you', return: 'returned by you', takeover: 'taken over by you', stop: 'stopped by you', finish: 'finished by you' };
const WAITS: Record<string, string> = { queued: 'waits for a free slot', you: 'waits for you', stalled: 'stalled', paused: 'paused' };

/** the list row's second line */
export function lineSub(run: LineRun): string {
  const label = run.step?.label || run.at;
  const asks = (run.proposals ?? []).find((p) => !p.decided);
  if (asks && run.status !== 'gate') return `Proposal · ${asks.title} · waits for you`;
  switch (run.status) {
    case 'gate': return `${run.at} ${label} · waits for you`;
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
    return [DECIDED[row.decision ?? ''] ?? row.decision ?? '', row.secs !== undefined ? `waited ${dur(row.secs)}` : ''].filter(Boolean).join(' · ');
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
    row.node === 'verify' && row.host_verified === false && !row.skipped ? 'reported by the agent' : '',
  ].filter(Boolean);
  if (row.kind === 'agent') {
    // the name the agent's own transcript gives, else what the line asked for
    const model = row.tokens?.models?.length ? row.tokens.models.join(', ') : row.model ?? '';
    if (model) facts.push(model);
    if (row.tokens) facts.push(`${fmtTokens(row.tokens.input + row.tokens.output + row.tokens.cache_write)} tokens`);
  }
  return [who, ...facts, row.secs !== undefined ? dur(row.secs) : ''].filter(Boolean).join(' · ');
}

/** a line that is over and may get its next part (linelap.py) */
export const canContinue = (run: { status: LineStatus }): boolean => run.status === 'done' || run.status === 'stopped';

/** stopping a later part before any work was done in it: the line is finished as before, not stopped */
export const closesPart = (run: { part?: number; at: string }): boolean => (run.part ?? 1) > 1 && (run.at === 'intake' || run.at === 'G1');

/** the lines of one issue in a project: the open one, and the newest finished one to go on with */
export function linesOfIssue(lines: LineRun[], project: string, issue: { gl: string; type: string; iid: number }): { open?: LineRun | undefined; over?: LineRun | undefined } {
  const mine = lines.filter((r) => { const i = r.source?.issue; return r.project === project && !!i && i.gl === issue.gl && i.type === issue.type && i.iid === issue.iid; });
  return { open: mine.find((r) => r.status !== 'shadow' && !canContinue(r)),
    over: mine.filter((r) => r.status === 'done' || (r.status === 'stopped' && !!r.mr)).sort((a, b) => b.updated - a.updated)[0] };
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

/** why the gate asks: said on its card */
export function gateWhy(run: LineRun, mandatory: string[]): string {
  const g = run.gate;
  if (!g) return '';
  if (mandatory.includes(g.gate)) return `${g.gate} always asks: no level and no setting passes it.`;
  if (g.gate === 'GX') return 'Asks because a step did more than its scope allows.';
  if (g.gate === 'GM') return 'Asks because the state changed by hand during a step.';
  if (g.ctx.exhausted) return 'Asks because the fix rounds are used up.';
  if (g.ctx.unchanged) return 'Asks because the step changed nothing.';
  if (g.ctx.ok === false) return 'Asks because the step failed.';
  if (g.ctx.answered) return 'Asks because you answered the agent during the step.';
  if (g.ctx.host_verified === false) return 'Asks because the result is reported by the agent only.';
  return 'Asks at this project’s level.';
}

/** what the card's buttons may do now */
export function gateCan(run: LineRun, note: string, busy: boolean): { cont: boolean; ret: boolean; other: boolean } {
  const open = run.status === 'gate' && !!run.gate && !busy;
  return { cont: open && !!run.gate?.evidence, ret: open && !!note.trim() && !['GX', 'GM'].includes(run.gate?.gate ?? ''), other: open };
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

/** the same steps as one bar for the context panel, where an ordinary session shows its workflow (board.ts flowBar) */
export function lineBar(strip: LineStripStep[]): HTMLElement {
  const bar = h('ol', { class: 'fbar', 'aria-label': 'line steps' }, ...strip.map((st) =>
    h('li', { class: STRIP_CLASS[st.state] ?? '', title: `${st.label}: ${st.state}`, 'aria-label': `${st.label}: ${st.state}` })));
  const over = strip.filter((x) => x.state === 'done' || x.state === 'skipped').length;
  const at = strip.find((x) => x.state === 'now' || x.state === 'failed');
  const words = h('p', { class: 'fwords' }, `${over} of ${strip.length} passed`);
  if (at) words.append(at.state === 'failed' ? ' · failed: ' : ' · now: ', h('b', {}, at.kind === 'gate' ? `${at.node} ${at.label}` : at.label));
  return h('div', { class: 'fbox' }, bar, words);
}

export interface LineStart { project?: string; issue?: { key?: string; gl: string; type: string; iid: number; web_url: string; title: string } }

export interface LinesDeps {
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
  /** the project's lead: its recommendation for the open gate; is the line under it (null = the project has no lead) */
  advice?(id: string): LeadAdvice | undefined;
  led?(project: string, id: string): boolean | null;
  lead?(project: string, id: string, on: boolean): Promise<boolean>;
}

interface Draft { note: string; title?: string; target?: string; description?: string }

const errText = (e: unknown) => String(e instanceof Error ? e.message : e);
const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });

export function createLines(deps: LinesDeps) {
  const listEl = h('aside', { class: 'ln-list' });
  const mainEl = h('div', { class: 'ln-main' });
  const el = h('div', { class: 'ln-view' }, listEl, mainEl);
  let data: LinesList | null = null;
  let summary: LinesSummary | null = null;
  let error = '';
  let sel = '';
  let project = '';
  let busy = false;
  let loading: Promise<void> | null = null;
  let loadedAt = 0;
  let shown = false;
  let detailSig = '';
  const openParts = new Set<string>();
  const drafts = new Map<string, Draft>();

  const mandatory = () => data?.mandatory ?? ['G1', 'G5', 'G7', 'G8'];
  const runs = () => (data?.lines ?? []).filter((r) => !project || r.project === project);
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
      if (shown) draw();
    })();
    return loading;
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
          onclick: () => { if (picked) projectDialog(picked); else deps.openSettings(); } }, picked ? 'Project' : 'Settings'),
        h('button', { class: 'ghost q-new', title: 'start a line from a text', disabled: !data?.projects.length, onclick: () => startDialog({ project }) }, '+ Line')),
      pills.length > 1 || project ? h('div', { class: 'row left' }, ...pills) : null);
    const scroll = h('div', { class: 'q-scroll' });
    if (error) scroll.append(h('p', { class: 'q-empty bad' }, `Lines could not be read: ${error}`));
    if (data && !data.projects.length) {
      scroll.append(h('p', { class: 'q-empty' }, 'No project has lines yet. '),
        h('p', { class: 'q-empty' }, h('button', { class: 'small', onclick: () => deps.openSettings() }, 'Choose the projects')));
    } else if (data && !list.length && !proposals().length) {
      scroll.append(h('p', { class: 'q-empty' }, 'No line yet. + Line starts one from a text; the inbox starts one from an issue.'));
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
    listEl.append(h('div', { class: 'q-wrap' }, head, scroll));
  }

  function row(run: LineRun): HTMLElement {
    const glyph = lineGlyph(run.status, run.proposals, lineAsks(run));
    const pick = () => { sel = run.id; draw(true); };
    return h('div', { class: `qi g-${glyph}${run.id === sel ? ' sel' : ''}`, tabindex: '0', role: 'button', 'data-line': run.id,
      onclick: pick, onkeydown: (ev: Event) => { const e = ev as KeyboardEvent; if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } } },
      h('span', { class: `st ${glyph}`, role: 'img', 'aria-label': run.status }),
      h('span', { class: 'qi-title' }, showBidi(run.title)),
      h('span', { class: 'qi-age' }, ago(run.status === 'gate' && run.gate ? run.gate.opened : run.updated)),
      h('span', { class: 'qi-sub' }, (project ? '' : showBidi(run.project) + ' · ') + showBidi(lineSub(run))),
      h('span', { class: 'qi-chips' }, ...lineChips(run).map((c) => h('span', { class: 'qi-meta ' + (c.cls ?? '') }, c.label))));
  }

  function proposalRow(p: LineConductorProposal): HTMLElement {
    const id = conductorSel(p.id);
    const pick = () => { sel = id; draw(true); };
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
      run ? [deps.advice?.(run.id)?.id, deps.led?.(run.project, run.id)] : null]);
    if (!force && sig === detailSig) return;
    detailSig = sig;
    const focus = document.activeElement instanceof HTMLElement && mainEl.contains(document.activeElement) ? document.activeElement.dataset.f ?? '' : '';
    const scrollTop = mainEl.querySelector('.ln-detail')?.scrollTop ?? 0;
    clear(mainEl);
    if (ask) { conductorDetail(ask); return; }
    if (!run) {
      mainEl.append(h('div', { class: 'ln-detail' }, h('p', { class: 'mut' }, data ? 'Choose a line on the left.' : error ? '' : 'Loading…')));
      return;
    }
    const writer = run.sessions?.writer ?? '';
    const src = run.source?.issue;
    const settings = data?.projects.find((p) => p.key === run.project);
    const open = lineSection(run.status) !== 'done' && run.status !== 'shadow';
    const asks = lineAsks(run);
    const led = deps.led?.(run.project, run.id) ?? null;
    const state = run.status === 'gate' ? `gate ${run.at}` : asks ? 'waits for you' : run.status;
    mainEl.append(h('header', { class: 'head detail one', 'data-state': run.status === 'gate' ? 'waiting' : run.status },
      h('div', { class: 'dh-top' },
        h('span', { class: `st ${lineGlyph(run.status, run.proposals, lineAsks(run))}`, role: 'img', 'aria-label': asks ? 'waits for you' : run.status }),
        h('div', { class: 'title session-identity', title: `${showBidi(run.project)} · ${showBidi(run.title)}` },
          h('span', { class: 'session-project' }, showBidi(run.project)), h('span', { class: 'session-name-sep', 'aria-hidden': 'true' }, '/'),
          h('span', { class: 'session-label' }, showBidi(run.title))),
        h('div', { class: 'dh-chips' },
          src?.web_url && /^https?:\/\//.test(src.web_url) ? h('a', { class: 'chip link', href: src.web_url, target: '_blank', rel: 'noopener' }, `#${src.iid} ↗`) : null,
          run.branch ? h('span', { class: 'chip dh-branch', title: 'the branch and worktree of this line' }, showBidi(run.branch)) : null,
          settings ? h('button', { class: 'chip', title: 'level, gates and agents of this project', onclick: () => projectDialog(settings) }, `level ${settings.level}`) : null,
          h('span', { class: 'chip' + (sectionOf(run) === 'needs' ? ' warn' : '') }, state),
          run.deployed?.mr?.web_url && /^https?:\/\//.test(run.deployed.mr.web_url) ? h('a', { class: 'chip link', href: run.deployed.mr.web_url, target: '_blank', rel: 'noopener', title: 'merged into the test branch by the line' }, `on ${showBidi(run.deployed.to)} ↗`) : null,
          run.mr?.web_url && /^https?:\/\//.test(run.mr.web_url) ? h('a', { class: 'chip link', href: run.mr.web_url, target: '_blank', rel: 'noopener' }, `merge request !${run.mr.iid} ↗`) : null),
        h('span', { class: 'grow' }),
        h('div', { class: 'actions' },
          writer && deps.hasSession(writer) ? h('button', { class: 'small', title: 'the session that writes for this line', onclick: () => deps.select(writer) }, 'Session') : null,
          open && led !== null ? h('button', { class: 'small', disabled: busy, title: led ? 'the line goes on; the lead no longer watches it' : 'the lead reads this line and recommends at its gates; you decide',
            onclick: () => void deps.lead?.(run.project, run.id, !led).then(() => draw(true)) }, led ? 'Take from the lead' : 'Put under the lead') : null,
          canContinue(run) ? h('button', { class: 'small', disabled: busy, title: 'a change request or a further task: the same line goes on with its next part', onclick: () => continueDialog(run) }, 'Continue the line') : null,
          run.status === 'stalled' || run.status === 'paused' ? h('button', { class: 'small primary', disabled: busy, title: 'the line goes on from this step', onclick: () => void post(run, 'resume') }, 'Resume') : null,
          open ? h('button', { class: 'small', disabled: busy, title: 'the line ends here: its branch, worktree and sessions stay', onclick: () => stopDialog(run) }, closesPart(run) ? 'Close this part' : 'Stop the line') : null))));
    const detail = h('div', { class: 'ln-detail' });
    if (run.status === 'stalled') detail.append(h('p', { class: 'pwarn' }, `The step ended without a result${run.stalled ? ': ' + showBidi(run.stalled) : ''}. Nothing restarts by itself; Resume starts the step again.`));
    if (asks) detail.append(askCard(run));
    if (run.status === 'queued' && run.wait) detail.append(h('p', { class: 'mut' }, `Waits: ${showBidi(run.wait)}`));
    if (run.status === 'shadow') detail.append(h('p', { class: 'mut' }, 'Shadow: the line only records what it would do. Nothing was started.'));
    for (const p of (run.proposals ?? []).filter((x) => !x.decided)) detail.append(proposalCard(run, p));
    const parts = railParts(run.rail ?? []);
    parts.forEach((p, i) => {
      const head = `${p.label} · ${stamp(p.since || run.created)}`;
      if (i === parts.length - 1) {
        if (i) detail.append(h('div', { class: 'prop-h' }, head));
        detail.append(railOf(run, p.rows));
        return;
      }
      const key = `${run.id} ${p.label}`;   // an earlier part is folded: the open gate must not start screens below
      const box = h('details', { open: openParts.has(key) }, h('summary', { class: 'mut small' }, `${head} · ${p.rows.length} steps and gates`), railOf(run, p.rows)) as HTMLDetailsElement;
      box.addEventListener('toggle', () => { if (box.open) openParts.add(key); else openParts.delete(key); });
      detail.append(box);
    });
    detail.append(h('div', { class: 'prop-h' }, 'Timeline'), timeline(run));
    mainEl.append(detail);
    detail.scrollTop = scrollTop;
    if (focus) {
      const again = mainEl.querySelector<HTMLElement>(`[data-f="${focus}"]`);
      again?.focus();
      if (again instanceof HTMLTextAreaElement || again instanceof HTMLInputElement) again.setSelectionRange(again.value.length, again.value.length);
    }
  }

  /** the agent stopped in the middle of a step: what it waits for, and where the answer goes */
  function askCard(run: LineRun): HTMLElement {
    const id = String(run.current?.session ?? '');
    const ask = run.current?.ask ?? '';
    const again = h('button', { disabled: busy, title: 'the step starts anew from its beginning, without your answer', onclick: () => void post(run, 'resume') }, 'Run the step again');
    const answer = h('button', { class: 'primary', disabled: !id || !deps.hasSession(id), title: 'open the session of this step', onclick: () => deps.select(id) }, ask ? 'Answer in the session' : 'Open the session');
    return h('div', { class: 'pending ln-gate', tabindex: '0', 'aria-label': `The agent waits for you: ${run.step?.label ?? ''}` },
      h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, `${run.step?.label ?? 'The step'} · the agent waits for you`)),
      h('div', { class: 'pscroll' }, h('div', { class: 'pbody' }, h('div', { class: 'pctx' }, ask ? showBidi(ask) : 'The session waits for your approval before it starts.')),
        h('div', { class: 'pwhy' }, ask ? 'The step goes on after your answer; the gate after it then always asks.' : 'The step goes on once the session starts.')),
      h('div', { class: 'row pbtns' }, h('span', { class: 'grow' }), ask ? again : null, answer));
  }

  function railOf(run: LineRun, rows: LineRailRow[]): HTMLElement {
    const rail = h('ol', { class: 'ln-rail', 'aria-label': 'line steps' });
    for (const g of railGroups(rows)) {
      if (!g.loop) { rail.append(step(run, g.rows[0])); continue; }
      rail.append(h('li', { class: 'ln-loop' },
        h('div', { class: 'prop-h' }, `${g.loop === 'ci' ? 'Pipeline fix' : 'Fix loop'} · round ${g.round}${g.round <= 2 ? ' of 2' : ''}`),
        h('ol', { class: 'ln-rail' }, ...g.rows.map((r) => step(run, r)))));
    }
    return rail;
  }

  function step(run: LineRun, r: LineRailRow): HTMLElement {
    const openGate = r.kind === 'gate' && r.state === 'now' && run.status === 'gate' && run.gate?.id === r.id;
    const cls = `ln-step ${r.state === 'now' ? 'next' : r.state}${r.kind === 'gate' ? ' gate' : ''}`;
    const name = r.kind === 'gate' ? `${r.node} ${r.label}` : r.label;
    return h('li', { class: cls },
      h('span', { class: 'ln-mark', 'aria-hidden': 'true' }, railMark(r)),
      r.session && deps.hasSession(r.session)
        ? h('button', { class: 'link ln-name', title: 'open the session of this step', onclick: () => deps.select(String(r.session)) }, name)
        : h('span', { class: 'ln-name' }, name),
      h('span', { class: 'ln-meta' }, showBidi(railMeta(r, mandatory()))),
      openGate ? gateCard(run) : null);
  }

  function gateCard(run: LineRun): HTMLElement {
    const g = run.gate!;
    const d = draftOf(run);
    const label = data?.gates[g.gate] ?? run.step?.label ?? g.gate;
    const ev = g.evidence ?? null;
    const trouble = g.ctx.trouble === true || g.ctx.ok === false;
    const loop = run.loop === 'ci' ? `pipeline fix ${run.rounds.ci} of 2` : run.rounds.fix ? `fix round ${run.rounds.fix} of 2` : '';
    const body = h('div', { class: 'pbody' });
    if (typeof g.ctx.command === 'string' && g.ctx.command) body.append(h('div', { class: 'pfact' }, showBidi(g.ctx.command)));
    if (g.gate === 'G3' && g.ctx.host_verified === false) body.append(h('div', { class: 'pwarn' }, 'Reported by the agent, not verified by the host'));
    if (ev?.summary) body.append(h('div', { class: 'pctx' }, showBidi(ev.summary)));
    const advice = deps.advice?.(run.id);
    const scroll = h('div', { class: 'pscroll' }, advice && atGate(advice, run.id, g.id) ? adviceBox(advice, run) : null, body);
    if (!ev) scroll.append(h('section', { class: 'pevidence checking' }, h('div', { class: 'pe-head' }, h('span', {}, label), h('time', {}, 'checking…')),
      h('div', { class: 'pe-row mut' }, 'The host is reading the facts. Continue waits for them.')));
    if (ev?.text && g.gate !== 'G7') scroll.append(h('details', { class: 'pe-diffstat ln-text', open: true }, h('summary', {}, h('span', { class: 'mut' }, g.gate === 'G1' ? 'The brief · ' : 'Text · '), h('span', { class: 'pe-link' }, 'Fold')),
      h('pre', { class: 'pe-diff' }, showBidi(ev.text))));
    for (const b of ev?.boxes ?? []) scroll.append(evidenceBox(b));
    const field = (key: 'title' | 'target' | 'description', text: string, area = false) => {
      const first = run.mr_draft?.[key] ?? '';
      if (d[key] === undefined) d[key] = first;
      const input = area ? h('textarea', { rows: '6', 'data-f': key, 'aria-label': text }) : h('input', { type: 'text', 'data-f': key, 'aria-label': text });
      input.value = d[key] ?? '';
      input.addEventListener('input', () => { d[key] = input.value; });
      return h('label', { class: 'pctx' }, text, input);
    };
    if (g.gate === 'G7') scroll.append(field('title', 'Title'), field('target', 'Target branch'), field('description', 'Description', true));
    const note = h('textarea', { rows: '2', 'data-f': 'note', 'aria-label': 'Note to the agent', placeholder: 'What the agent should change' });
    note.value = d.note;
    const stop = closesPart(run)
      ? h('button', { title: 'Nothing has to change in the repository: the line is finished as before', onclick: () => stopDialog(run) }, 'Close this part')
      : h('button', { title: 'Stop the line: its branch and session stay', onclick: () => stopDialog(run) }, 'Stop the line');
    const take = h('button', { title: 'Work in the session by hand; the line waits until you resume it', onclick: () => void decide(run, 'takeover') }, 'Take over');
    const cont = h('button', { title: ev ? 'Go on to the next step' : 'Waits for the host’s facts', onclick: () => void decide(run, 'continue') }, 'Continue');
    const finish = g.can_finish && !closesPart(run)
      ? h('button', { title: g.gate === 'G8' ? 'The line is done; nothing is merged into the test branch' : 'Nothing has to change in the repository: the line is done without a push and a merge request',
        onclick: () => void decide(run, 'finish') }, g.gate === 'G8' ? 'Finish without it' : 'Finish without a change') : null;
    const same = g.gate === 'G2' && g.ctx.unchanged === true;   // Finish is the usual way on; the host lets Continue pass when there is something to push
    const ret = h('button', { title: 'Send the note to the agent and repeat the step', onclick: () => void decide(run, 'return') }, 'Return');
    (same && finish ? finish : trouble ? ret : cont).classList.add('primary');
    const sync = () => {
      const can = gateCan(run, note.value, busy);
      cont.disabled = !can.cont; if (finish) finish.disabled = !can.other; ret.disabled = !can.ret; stop.disabled = take.disabled = !can.other;
    };
    note.addEventListener('input', () => { d.note = note.value; sync(); });
    sync();
    if (!['GX', 'GM'].includes(g.gate)) scroll.append(h('label', { class: 'pctx' }, 'Note to the agent, sent with Return', note));
    scroll.append(h('div', { class: 'pwhy' }, gateWhy(run, mandatory())));
    return h('div', { class: 'pending ln-gate', tabindex: '0', 'aria-label': `Gate ${g.gate}: ${label}` },
      h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, `Gate ${g.gate} · ${label}`), loop ? h('span', { class: 'mut' }, loop) : null,
        h('span', { class: 'grow' }), g.ctx.ok === false ? h('span', { class: 'prisk high' }, 'FAILED') : trouble ? h('span', { class: 'prisk medium' }, 'NEEDS A LOOK') : null),
      scroll,
      h('div', { class: 'row pbtns' }, stop, h('span', { class: 'grow' }), take, finish, cont, ret));
  }

  /** the lead's word at the gate: it presses nothing, its text only goes into the note when you say so */
  function adviceBox(a: LeadAdvice, run: LineRun): HTMLElement {
    return h('section', { class: 'pevidence' }, h('div', { class: 'pe-head' }, h('span', {}, `The lead recommends: ${verdictWord(a.verdict)}`), h('time', {}, ago(a.at))),
      h('div', { class: 'pe-row' }, h('span', {}, showBidi(a.reason))),
      a.text ? h('div', { class: 'pe-row' }, h('span', {}, showBidi(a.text)), a.verdict === 'return' ? h('button', { class: 'link small', title: 'puts this text into the note below; nothing is sent',
        onclick: () => { draftOf(run).note = a.text; draw(true); } }, 'Use as the note') : null) : null);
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
          : brief ? 'Hand it to the line: the brief is written anew and G1 asks again.'
            : 'Hand it to the line: it goes through fix, build and tests, review and the push gate again.'}`)),
      h('div', { class: 'row pbtns' }, h('span', { class: 'grow' }), dismiss, accept));
  }

  function timeline(run: LineRun): HTMLElement {
    const rows = [...(run.timeline ?? [])].reverse().map((t) => {
      const [first = '', ...rest] = showBidi(t.text).split('\n');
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
  async function post(run: LineRun, op: 'resume' | 'stop' | 'gate' | 'proposal' | 'continue', body: Record<string, unknown> = {}): Promise<boolean> {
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

  async function decide(run: LineRun, decision: 'continue' | 'return' | 'takeover' | 'finish'): Promise<void> {
    const g = run.gate;
    if (!g) return;
    const d = draftOf(run);
    const values = g.gate === 'G7' && decision === 'continue' ? { title: d.title ?? '', target: d.target ?? '', description: d.description ?? '' } : undefined;
    const done = await post(run, 'gate', { gate: g.id, decision, note: d.note, ...(values ? { values } : {}) });
    if (done) drafts.delete(`${run.id}:${g.id}`);
  }

  /** the next part of a finished line: what is asked now, and where it will work */
  function continueDialog(run: LineRun): void {
    const issue = run.source?.issue;
    const text = h('textarea', { rows: '4', placeholder: issue ? 'What should be done now (the issue is read again in any case)' : 'What should be done now, in your words', 'aria-label': 'what to do now' });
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
  function startDialog(pre: LineStart = {}): void {
    if (!deps.on()) return;
    const projects = data?.projects ?? [];
    if (!projects.length) { deps.toast('No project has lines: choose them in Settings › Lines'); deps.openSettings(); return; }
    const pick = h('select', { 'aria-label': 'Project' }, ...projects.map((p) => h('option', { value: p.key }, showBidi(p.key))));
    pick.value = projects.some((p) => p.key === pre.project) ? String(pre.project) : projects[0]!.key;
    const issue = pre.issue && projects.some((p) => p.key === pre.project) ? pre.issue : undefined;
    const text = h('textarea', { rows: '4', placeholder: 'What should be done, in your words', 'aria-label': 'task' });
    const hint = h('p', { class: 'mut small' });
    const branch = issue ? branchField(() => pick.value, issue.iid) : null;
    const earlier = h('div', {});
    const say = () => {
      branch?.load();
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
      const p = projects.find((x) => x.key === pick.value);
      const off = p?.disabled_gates.length ? ` ${p.disabled_gates.join(', ')} ${p.disabled_gates.length === 1 ? 'is' : 'are'} switched off at level ${p.level}.` : '';
      hint.textContent = markBidi(p?.shadow_effective ? 'Shadow mode: the line only records what it would do; nothing starts.'
        : `Starts with Intake and analysis. G1, G5${p?.deploy ? ', G7 and G8' : ' and G7'} always ask.${off}`);
    };
    pick.addEventListener('change', say);
    say();
    const start = h('button', { class: 'primary wk-start' }, 'Start the line');
    const go = async () => {
      if (!issue && !text.value.trim()) { text.focus(); return; }
      start.disabled = true;
      try {
        const made = (await call<LineRun>('POST', '/api/lines', issue ? { project: pick.value, issue, title: issue.title, branch: branch?.value() ?? '' } : { project: pick.value, text: text.value })).data;
        deps.closeModal();
        if (made?.id) sel = made.id;
        await load();
        draw(true);
        deps.changed();
      } catch (e) {
        start.disabled = false;
        deps.toast(`Line not started: ${errText(e)}`);
      }
    };
    start.addEventListener('click', () => void go());
    text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void go(); } });
    deps.modal('Start a line', h('div', { class: 'workdlg ln-start' },
      h('div', { class: 'wk-pane' }, h('div', { class: 'wk-form' },
        h('div', { class: 'wk-project-field' }, h('label', { class: 'wk-label' }, 'Project'), pick,
          h('div', { class: 'wk-project-path mut small' }, 'Only projects listed in Settings › Lines.')),
        issue ? h('div', { class: 'wk-task' }, h('div', { class: 'wk-tasklabel' }, h('label', { class: 'wk-label' }, 'Issue')),
          h('input', { type: 'text', readonly: true, value: showBidi(`#${issue.iid} ${issue.title}`), 'aria-label': 'issue' }))
          : h('div', { class: 'wk-task' }, h('div', { class: 'wk-tasklabel' }, h('label', { class: 'wk-label' }, 'Task')), text),
        earlier, branch?.el ?? null, hint)),
      h('div', { class: 'row wk-foot' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'), start)));
    (issue ? start : text).focus();
  }

  // ---------------------------------------------------------------- one project's settings
  function projectDialog(p: LineProject): void {
    const v = { level: p.level, shadow: p.shadow, disabled_gates: [...p.disabled_gates], hold: p.hold, agent: p.agent, review_agent: p.review_agent, runtime: p.runtime, verify: p.verify, target: p.target ?? '', deploy: p.deploy ?? '',
      model_intake: p.model_intake ?? '', model_write: p.model_write ?? '', model_review: p.model_review ?? '' };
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
    const model = (key: 'model_intake' | 'model_write' | 'model_review', label: string, placeholder: string) => {
      const input = h('input', { type: 'text', value: v[key], placeholder, 'aria-label': label, autocapitalize: 'off', spellcheck: 'false' });
      input.addEventListener('input', () => { v[key] = input.value.trim(); });
      return input;
    };
    const save = h('button', { class: 'primary' }, 'Save');
    save.addEventListener('click', () => {
      save.disabled = true;
      v.verify = verify.value.trim();
      v.target = target.value.trim();
      v.deploy = deploy.value.trim();
      void call('POST', '/api/lines/project', { project: p.key, values: v }).then(async () => {
        deps.closeModal();
        await load();
        draw(true);
      }, (e) => { save.disabled = false; deps.toast(`Not saved: ${errText(e)}`); });
    });
    deps.modal(`Lines › ${p.key}`, h('div', { class: 'settings ln-project' },
      h('p', { class: 'mut' }, 'Set by you only. A session can neither read nor propose anything here.'),
      field('Level', 'L0 shadow: the line only records what it would do. L1 every gate asks. L2 and L3 skip the gates switched off below when nothing is wrong.',
        choices('Level', (data?.levels ?? ['L0', 'L1', 'L2', 'L3']).map((l) => [l, l]), () => v.level, (x) => { v.level = x; })),
      field('Target branch', 'A line starts from this branch as the server has it, and its merge request goes there. Empty: the repository’s default branch, unless most merged merge requests went elsewhere - then the line waits until you set it.', target),
      field('Test branch', 'After the merge request, G8 asks whether to merge the line’s branch into this one too, for a test by the client. The line’s branch stays; the deployment is up to the project’s pipeline. Empty: no such step.', deploy),
      field('Build and test command', 'Run by the line’s session in its sandbox; G3 then says “reported by the agent”. Empty: the project’s own build, or none.', verify),
      h('div', { class: 'st-fieldgroup' }, h('h3', { class: 'sc-heading' }, 'Gates'),
        ...gates.map(([id, label]) => {
          const locked = mandatory().includes(id);
          return field(`${id} ${label}`, locked ? 'Always asks.' : 'Asks; switched off it is passed at L2 and L3 when nothing is wrong.',
            sw(`${id} ${label}`, !v.disabled_gates.includes(id), locked, (on) => { v.disabled_gates = v.disabled_gates.filter((g) => g !== id).concat(on ? [] : [id]); }, ['asks', 'skipped']), 'sc-option');
        })),
      field('Shadow', 'The lines of this project only record their plan.', sw('Shadow', v.shadow, false, (on) => { v.shadow = on; }, ['on', 'off'])),
      field('Keep the session at a gate', 'Off: a session waiting at a gate is stopped after the timeout and resumed when you continue.', sw('Keep the session at a gate', v.hold, false, (on) => { v.hold = on; }, ['kept', 'stopped'])),
      field('Agent', 'Who writes: implementation and fixes.', choices('Agent', [['', 'Default'], ['claude', 'Claude'], ['codex', 'Codex']], () => v.agent, (x) => { v.agent = x; })),
      field('Review agent', 'Who reviews, in a fresh read-only session.', choices('Review agent', [['', 'The other one'], ['claude', 'Claude'], ['codex', 'Codex']], () => v.review_agent, (x) => { v.review_agent = x; })),
      field('Model for the analysis', 'A model name or alias for the agent’s --model. Empty: opus with Claude, which uses more of the plan than a smaller model; Codex keeps its own. “inherit”: the agent’s own default.', model('model_intake', 'Model for the analysis', 'opus')),
      field('Model for the implementation', 'Implementation, fixes and an agent-run build share one session and so one model. Empty: the agent’s own default. A change counts from the session’s next start.', model('model_write', 'Model for the implementation', 'the agent’s own')),
      field('Model for the review', 'As for the analysis. A name that belongs to the other agent is not used.', model('model_review', 'Model for the review', 'opus')),
      h('div', { class: 'row ln-save' }, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'), save)));
  }

  function draw(force = false): void {
    drawList();
    drawDetail(force);
  }

  return {
    el,
    /** the view is on screen (optionally on one line) */
    show(id = ''): void {
      shown = true;
      if (id) { sel = id; project = ''; }
      draw(true);
      void load().then(() => { if (id && (current() || currentProposal())) draw(true); });
    },
    hide(): void { shown = false; },
    /** every state poll: /api/state `lines`. Off or absent: the view forgets what it had and asks nothing. */
    sync(s: LinesSummary | null | undefined): void {
      summary = deps.on() ? s ?? null : null;
      if (!deps.on()) { data = null; error = ''; return; }
      if (shown && Date.now() - loadedAt > 1500) void load();
      else if (shown) drawDetail(false);
    },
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
