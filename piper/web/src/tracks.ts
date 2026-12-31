// Tracks (module `tracks`): the questions the sessions of a repository have for the human.
// A global view: the sessions with their open work on the left, their questions in a panel on the right (over the whole
// view when it is narrow). It sends answers, takes questions off the list and controls the search in replies. piperd delivers
// answers (sessions._deliver_answers) and writes private explanations on request. Nothing here asks piperd while the module is off.

import { ApiError, call } from './api.js';
import { ago, agoText, clear, fi, h, sideSplitter } from './dom.js';
import { kbd } from './clipkeys.js';
import { ciTone, ciLabel } from './gitpanel.js';
import { parseMarkdown, renderMarkdown } from './markdown.js';
import { duration } from './queue.js';
import { isSend } from './sendkeys.js';
import { showBidi } from './text.js';
import type { Track, TrackBranch, TrackPoint, TrackRun, TrackTree, TracksList, TracksSearchLimit, TracksSummary, TracksWork } from './types.js';

/** a session as the view needs it; null = it is no longer in Piper */
export interface TrackSession { title: string; project: string; word: string; glyph: string; live: boolean; agent?: string; model?: string }

/** the longest answer (tracks.ANSWER_MAX) */
export const ANSWER_MAX = 4000;
const many = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
const time = (at: string): number => Date.parse(at) / 1000;
const last = (p: TrackPoint) => p.answers[p.answers.length - 1];

export interface PointGroup<P extends TrackPoint = TrackPoint> { key: string; session: string; track: string; points: P[] }

/** the questions under the work they belong to: a group with a blocking one first, then the longest waiting.
 *  `oldest`: every question by itself, by age alone */
export function groupPoints<P extends TrackPoint>(points: P[], oldest = false): PointGroup<P>[] {
  const byAge = [...points].sort((a, b) => time(a.opened) - time(b.opened));
  if (oldest) return byAge.map((p) => ({ key: p.id, session: p.session, track: p.track, points: [p] }));
  const groups = new Map<string, PointGroup<P>>();
  for (const p of byAge) {
    const key = `${p.session}:${p.track}`;
    const g = groups.get(key) ?? { key, session: p.session, track: p.track, points: [] };
    g.points.push(p);
    groups.set(key, g);
  }
  const out = [...groups.values()];
  for (const g of out) g.points.sort((a, b) => Number(blocks(b)) - Number(blocks(a)));
  return out.sort((a, b) => Number(b.points.some(blocks)) - Number(a.points.some(blocks)));
}

/** the agent stands still until it is answered */
export const blocks = (p: TrackPoint): boolean => p.blocking && p.state === 'open';

export interface TrackRoot { session: string; tracks: { track: Track; depth: number }[]; open: number; blocking: number }

/** the sessions with open work or a question among `points`, those that stand still first, each with its open tracks as a tree */
export function trackRoots(tracks: Track[], points: TrackPoint[]): TrackRoot[] {
  const open = tracks.filter((t) => t.state === 'open');
  const ids = new Set([...points.map((p) => p.session), ...open.map((t) => t.session)]);
  const out = [...ids].map((session) => {
    const mine = open.filter((t) => t.session === session), rows: TrackRoot['tracks'] = [];
    const known = new Set(mine.map((t) => t.id));
    const add = (parent: string, depth: number) => {
      for (const t of mine) if ((known.has(t.parent) ? t.parent : '') === parent) { rows.push({ track: t, depth }); add(t.id, depth + 1); }
    };
    add('', 0);
    const waiting = points.filter((p) => p.session === session && p.state === 'open');
    return { session, tracks: rows, open: waiting.length, blocking: waiting.filter(blocks).length };
  });
  return out.sort((a, b) => Number(!!b.blocking) - Number(!!a.blocking) || Number(!!b.open) - Number(!!a.open));
}

/** where an answer is on its way to the agent */
export function answerState(p: TrackPoint, s: TrackSession | null): string {
  if (p.state === 'resolved') return 'The agent took it over';
  if (p.state === 'delivered') return 'Delivered to the agent';
  if (!s) return 'Not delivered: the session is no longer in Piper';
  return s.live ? 'Saved, the agent gets it in a moment' : 'Saved, the agent gets it when the session runs again';
}

/** the answer as one text: the picked option, then what was written to it */
export function answerText(p: TrackPoint): string {
  const a = last(p);
  if (!a) return '';
  const picked = p.options.find((o) => o.id === a.option)?.text ?? '';
  return [picked, a.text !== picked ? a.text : ''].filter(Boolean).join('\n');
}

export function explanationFiles(files: string[]): string {
  const names = files.slice(0, 5).map(showBidi).join(', ');
  return files.length > 5 ? `${names}, and ${files.length - 5} more` : names;
}

type SearchAction = { do: 'rest' | 'retry' } | { do: 'read'; newest: number } | { do: 'go'; why: TracksSearchLimit; until: number };
type SearchButton = { action: SearchAction; label: string; title?: string };

/** The search's notice and controls. The dates belong to the browser's day. */
export function scribeWords(s: TracksList['scribe'], now: number, failedAgo = '') {
  const buttons: SearchButton[] = [];
  let heading = '', text = '', lifted = '';
  const words = () => ({ heading, text, buttons, lifted });
  if (!s.on) {
    text = 'Questions an agent only writes in its reply are not looked for. Settings › Tracks turns the search on.';
    return words();
  }
  const local = (ts: number) => {
    const date = new Date(ts * 1000), today = new Date(now);
    const clock = date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
    if (date.toDateString() === today.toDateString()) return clock;
    return `${clock} on ${date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}`;
  };
  const past = (['limit', 'plan'] as const).flatMap(why => {
    const end = s.lifted?.[why];
    const what = why === 'limit' ? 'the daily limit' : '90% of your Claude plan';
    return end && end * 1000 > now ? [`${what} until ${local(end)}`] : [];
  });
  if (past.length) lifted = `The search goes on past ${past.join(' and ')}.`;
  const why = s.error;
  if (!why) return words();
  const budget = why === 'limit' || why === 'plan' || why === 'full';
  if (!budget && !s.unread) {
    text = `The last search for unreported questions failed ${failedAgo || `at ${local(s.at)}`}: ${why}`;
    return words();
  }
  heading = budget ? 'The search for unreported questions rests' : 'The search for unreported questions failed';
  const unread = s.unread === 1 ? '1 reply is unread' : `${s.unread} replies are unread`;
  const since = s.at ? `Since ${local(s.at)}, ${unread}` : `${unread[0]!.toUpperCase()}${unread.slice(1)}`;
  const end = s.until ? local(s.until) : '';
  if (why === 'full') {
    text = `${since}. Claude itself refuses requests until ${end ? `the plan resets at ${end}` : 'the plan resets'}.`;
  } else if (why === 'limit' || why === 'plan') {
    const reason = why === 'limit' ? `The daily limit of ${s.daily} replies was reached.` : 'Your Claude plan is at 90% or more.';
    text = `${since}. ${reason} ${end ? `The search resumes on its own at ${end}.` : 'The search resumes on its own when the limit resets.'}`;
    if (s.unread) buttons.push({ action: { do: 'read', newest: s.newest }, label: s.unread === 1 ? 'Read this reply now' : `Read these ${s.unread} now` });
    const effect = why === 'limit' ? 'Go over the daily limit' : 'Keep using your Claude plan';
    if (s.until) buttons.push({ action: { do: 'go', why, until: s.until }, label: 'Continue anyway', title: `${effect} until ${end}.` });
  } else {
    text = `${since}. ${why}`;
    buttons.push({ action: { do: 'retry' }, label: 'Try again' });
  }
  return words();
}

export interface WorkFact { text: string; cls: '' | 'ok' | 'bad'; title: string; href?: string; link?: 'pr' | 'ci' }
type Branch = TrackTree & Partial<Pick<TrackBranch, 'pr' | 'ci'>>;

/** what is left to do on a branch, in words: only what git or the forge said, never the agent */
export function workFacts(b: Branch): WorkFact[] {
  const out: WorkFact[] = [], fact = (text: string, title: string, cls: WorkFact['cls'] = '', href = '', link?: WorkFact['link']) => {
    out.push({ text, title, cls, ...(link ? { link } : {}), ...(/^https?:\/\//.test(href) ? { href } : {}) });
  };
  const pr = b.pr, merged = pr?.state === 'merged';
  if (!b.found && !pr) fact('No such branch here', 'the agent named a branch that git on this computer does not know');
  if (b.gone) fact('Remote branch deleted', 'Git reports that the branch this branch tracked is gone');
  if (b.dirty) fact(`${many(b.dirty, 'file')} not committed`, 'changed files in its worktree');
  if (b.only_here && !merged) fact(`${many(b.only_here, 'commit')} only here`, 'no remote branch known here has them');
  if (pr) {
    const word = merged ? 'merged' : pr.state === 'closed' ? 'closed' : 'open';
    fact(`${pr.forge === 'gitlab' ? 'MR !' : 'PR #'}${pr.iid} ${word}`, pr.title, merged ? 'ok' : '', pr.web_url, 'pr');
  }
  if (b.ci) {
    const cls = ciTone(b.ci.status);
    fact(`CI ${ciLabel(b.ci.status)}`, 'the newest pipeline of the branch', cls === 'ok' || cls === 'bad' ? cls : '', b.ci.web_url, 'ci');
  }
  return out;
}

function modelName(id: string): string {
  const modern = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/.exec(id);
  const legacy = /^claude-(\d+)(?:-(\d{1,2}))?-([a-z]+)(?:-\d{8})?$/.exec(id);
  const [family, major, minor] = modern ? modern.slice(1) : [legacy?.[3], legacy?.[1], legacy?.[2]];
  return family ? `${family.charAt(0).toUpperCase()}${family.slice(1)} ${major}${minor ? '.' + minor : ''}` : id;
}

type WorkState = 'wait' | 'failed' | 'running' | 'ci' | 'gone' | 'merged' | 'stopped' | 'idle';
const STATE: Record<WorkState, string> = {
  wait: 'Waits for you', failed: 'CI failed', running: 'Working', ci: 'CI running', gone: 'Session is gone',
  merged: 'Merged', stopped: 'Session does not run', idle: 'Idle',
};
const SESSION_NODE: Partial<Record<string, WorkState>> = { run: 'running', wait: 'wait', stuck: 'failed', off: 'stopped', idle: 'idle' };
const failed = (b?: Branch) => b?.ci?.status === 'failed';
const isMerged = (b?: Branch) => b?.pr?.state === 'merged';
/** a squash merge leaves commits that no remote branch has, although their work is there */
const local = (b?: Branch) => !!(b?.dirty || (b?.only_here && !isMerged(b)));
const firstBlocking = <P extends TrackPoint>(points: P[]): P | undefined =>
  points.filter(blocks).sort((a, b) => time(a.opened) - time(b.opened))[0];

export function workState(s: TrackSession | null, b: Branch | undefined, runs: TrackRun[], points: TrackPoint[]): WorkState {
  if (points.some(blocks)) return 'wait';
  if (failed(b)) return 'failed';
  if (runs.length) return 'running';
  if (b?.ci && ciTone(b.ci.status) === 'run') return 'ci';
  if (!s) return 'gone';
  if (isMerged(b)) return 'merged';
  return s.live ? 'idle' : 'stopped';
}

const COLUMNS = [
  { label: 'Work', icon: 'tk-pencil', title: 'Activity and the local branch' },
  { label: 'Push', icon: 'up', title: 'Commits on remote branches known to Git' },
  { label: 'CI', icon: 'refresh', title: 'The latest observed pipeline' },
  { label: 'Review', icon: 'chat', title: 'The observed pull or merge request' },
] as const;
type Tone = 'dot' | 'mut' | 'ok' | 'run' | 'warn' | 'bad' | 'part';
interface WorkIcon { tone: Tone; text: string; link?: WorkFact }

function workIcon(branch: string, b: Branch | undefined, runs: TrackRun[], points: TrackPoint[]): WorkIcon {
  if (points.some(blocks)) return { tone: 'warn', text: STATE.wait };
  if (runs.length) return { tone: 'run', text: STATE.running };
  if (isMerged(b)) return { tone: 'ok', text: STATE.merged };
  if (!branch) return { tone: 'dot', text: 'No branch named' };
  if (!b) return { tone: 'dot', text: 'Local branch not checked' };
  return b.found ? { tone: 'mut', text: 'Local branch exists' } : { tone: 'dot', text: 'No such branch here' };
}

function pushIcon(b: Branch | undefined): WorkIcon {
  if (b?.only_here === 0) return { tone: 'ok', text: 'All commits are on a remote' };
  if (!b?.only_here) return { tone: 'dot', text: 'Remote commit status unknown' };
  return isMerged(b) ? { tone: 'mut', text: `Merged; ${many(b.only_here, 'local commit')} in no remote branch` }
    : { tone: 'part', text: `${many(b.only_here, 'commit')} only here` };
}

/** the four columns of a row; a dot says what is unknown or missing, never that something was not done */
export function workIcons(branch: string, b: Branch | undefined, runs: TrackRun[], points: TrackPoint[]): WorkIcon[] {
  const facts = b ? workFacts(b) : [];
  const pr = facts.find((f) => f.link === 'pr'), ci = facts.find((f) => f.link === 'ci');
  return [workIcon(branch, b, runs, points), pushIcon(b),
    b?.ci && ci ? { tone: ciTone(b.ci.status), text: ci.text, link: ci } : { tone: 'dot', text: 'No pipeline reported' },
    b?.pr && pr ? { tone: isMerged(b) ? 'ok' : 'mut', text: pr.text, link: pr } : { tone: 'dot', text: 'No pull request reported' }];
}

/** the quiet line under a state while no command runs */
function branchNote(branch: string, b: Branch | undefined): string {
  if (!b) return '';
  if (b.dirty) return `${many(b.dirty, 'file')} not committed`;
  if (b.only_here && !isMerged(b)) return `${many(b.only_here, 'commit')} only here`;
  if (b.gone) return 'Remote branch deleted';
  return branch && !b.found ? 'No such branch here' : '';
}

type WorkFilter = 'failed' | 'working' | 'local';
interface WorkRow { branch?: Branch | undefined; runs: TrackRun[] }
const matches: Record<WorkFilter, (row: WorkRow) => boolean> = {
  failed: (row) => failed(row.branch), working: (row) => !!row.runs.length, local: (row) => local(row.branch),
};

export function overviewCounts<P extends TrackPoint>(points: P[], rows: WorkRow[], loose: Branch[]) {
  const waiting = points.filter((p) => p.state === 'open');
  return {
    still: waiting.filter(blocks), more: waiting.filter((p) => !p.blocking), sent: points.filter((p) => p.state === 'answered'),
    failed: rows.filter(matches.failed).length, working: rows.filter(matches.working).length,
    local: rows.filter(matches.local).length + loose.filter(local).length,
  };
}

export function narrowRoots(roots: TrackRoot[], rows: Map<string, WorkRow>, sessions: Map<string, WorkRow>, filter: WorkFilter | ''): TrackRoot[] {
  if (!filter) return roots;
  const match = matches[filter];
  return roots.flatMap((r) => {
    const keep = new Set<string>();
    for (const { track } of [...r.tracks].reverse()) {
      const row = rows.get(track.id);
      if (keep.has(track.id) || (row && match(row))) { keep.add(track.id); keep.add(track.parent); }
    }
    const tracks = r.tracks.filter(({ track }) => keep.has(track.id));
    const root = sessions.get(r.session);
    return tracks.length || (root && match(root)) ? [{ ...r, tracks }] : [];
  });
}

const longestCommand = (runs: TrackRun[]) => runs.filter((r) => r.kind === 'command')
  .reduce<TrackRun | undefined>((first, r) => !first || (r.since && (!first.since || r.since < first.since)) ? r : first, undefined);
const runSeconds = (r: TrackRun) => r.since ? Math.max(0, Date.now() / 1000 - r.since) : null;

function runTime(r: TrackRun): string {
  const elapsed = runSeconds(r);
  const age = elapsed === null ? '' : duration(Math.floor(elapsed));
  if (!r.usual) return age;
  const [short, long] = r.usual;
  const a = duration(Math.floor(short)), b = duration(Math.floor(long));
  const unit = b.slice(b.lastIndexOf(' '));
  const range = a === b ? b : `${a.endsWith(unit) ? a.slice(0, -unit.length) : a} to ${b}`;
  return [age, `usually ${range}`, elapsed !== null && elapsed > long ? 'Longer than usual' : ''].filter(Boolean).join(', ');
}

export type TrackUse = 'tracks' | 'lead' | 'none';

/** What a session's menu offers: who keeps an eye on it, never two at once. null = nothing to choose here, because Tracks
 *  is off for the project or Lines or the lead started the session. `led`: under the project's lead; null = the project has none */
export function trackUses(t: TracksSummary | null | undefined, s: { id: string; project: string; origin?: string | undefined }, led: boolean | null): { now: TrackUse; uses: TrackUse[] } | null {
  if (!t?.skip || t.skip.includes(s.project.split('@')[0]!) || s.origin === 'line' || s.origin === 'lead') return null;
  const uses: TrackUse[] = led === null ? ['tracks', 'none'] : ['tracks', 'lead', 'none'];
  if (led) return { now: 'lead', uses };
  return { now: t.off.includes(s.id) ? 'none' : 'tracks', uses };
}

export interface TracksDeps {
  /** the module is on; false = no request leaves this view */
  on(): boolean;
  toast(text: string): void;
  session(sid: string): TrackSession | null;
  /** shows the session's conversation */
  open(sid: string): void;
  openSettings(): void;
}

/** a question with its repository: ids count per repository, and a card can outlive the list it came with */
type Card = TrackPoint & { repo: string };

const GONE = 'A session no longer in Piper';
const FOCUS_PROMPT = 'What is unclear? (optional)';
const EXPLAIN_TITLE = "a separate Claude reads the conversation and the project's files and explains the question; the agent is not told";
const mark = (s: TrackSession | null) => h('span', { class: `st ${s?.glyph ?? 'off'}`, role: 'img', 'aria-label': s?.word ?? 'gone' });
const errText = (e: unknown) => String(e instanceof Error ? e.message : e);
/** the branches are read again this often while the view is open */
const WORK_MS = 30000;

export function createTracks(deps: TracksDeps) {
  const mapEl = h('div', { class: 'tk-map', tabindex: '-1' });
  const sideEl = h('section', { class: 'tk-side', id: 'questions', 'aria-label': 'Questions', tabindex: '-1' });
  const el = h('div', { class: 'tk-view closed', style: `--tk-columns:${COLUMNS.length}` }, mapEl, sideEl);
  sideSplitter(el, sideEl, '--tk-w', 'piper.w.tracks', 320, 900, 420, 'left', 380);

  let data: TracksList | null = null;
  let summary: TracksSummary | null = null;
  let seen = '';      // the version of the list on the screen
  let error = '';
  let repo = '';      // the human's choice; '' = the one piperd picks
  let sel: string | null = null;   // the open card; null = not chosen yet
  let oldest = false;
  let showAnswered = false;
  let panelOpen = false, panelFrom = '', outline = '';
  let filter: WorkFilter | '' = '', looseOpen = false;
  const details = new Set<string>();
  let fresh = false;   // the view was opened anew: piperd may pick another repository than the one on the screen
  let target = '';     // the question asked for last, "repository:question"
  let shown = false;
  let busy = '';
  let searchBusy = false;
  let loading: Promise<void> | null = null;
  let again = false;
  let drawn = '';
  let drawnRepo = '';
  let composing = false;   // a character is being put together (IME): taking the field out of the page would break it
  /** what is being written, kept outside the cards: a redraw must take neither the text nor the caret */
  const drafts = new Map<string, { box: HTMLTextAreaElement; option: string }>();
  const focuses = new Map<string, HTMLInputElement>();
  const starting = new Set<string>();
  const folds = new Map<string, boolean>();
  /** the questions of the cards with something written, also after the agent took them back */
  const held = new Map<string, Card>();
  /** answered here: they stay in place until the view is left, so that the human sees where the answer is */
  const answeredHere = new Set<string>();

  const keyOf = (p: Card) => `${p.repo}:${p.id}`;
  const explainKey = (repo: string, p: TrackPoint) => `${repo}:${p.id}:${p.opened}`;
  const typed = (p: Card): boolean => !!drafts.get(keyOf(p))?.box.value.trim();
  const written = (p: Card): boolean => { const d = drafts.get(keyOf(p)); return !!d && !!(d.box.value.trim() || d.option); };

  let work: TracksWork | null = null, workAt = 0, workBusy = false;
  const runTimes = new Map<HTMLElement, TrackRun>();
  const progressBars = new Map<HTMLProgressElement, TrackRun>();

  /** git and the forge, apart from the list: they are slower, and the questions do not wait for them */
  async function loadWork(): Promise<void> {
    const of = data?.repo ?? '';
    if (!of || workBusy || !shown || !deps.on()) return;
    workBusy = true;
    try {
      work = (await call<TracksWork>('GET', `/api/tracks/work?repo=${encodeURIComponent(of)}`)).data ?? null;
    } catch (e) {
      work = { repo: of, branches: {}, loose: [], more: 0, running: [], running_more: 0, error: errText(e), forge_error: '' };
    }
    workBusy = false;
    workAt = Date.now();
    if (shown) draw();
    if (shown && data && data.repo !== of) void loadWork();   // another project was picked meanwhile
  }

  const forget = (key: string) => { drafts.delete(key); held.delete(key); };
  const searchWords = () => data && scribeWords(data.scribe, Date.now(), agoText(data.scribe.at));

  /** the cards of the panel: what waits, what was just answered here, and what the human was writing to */
  function cards(): Card[] {
    const of = data?.repo ?? '', all = [...(data?.points ?? []), ...(data?.over ?? [])].map((p): Card => ({ ...p, repo: of }));
    const out = all.filter((p) => p.state === 'open' || p.state === 'answered' || answeredHere.has(keyOf(p)));
    for (const [key, p] of held) {
      if (p.repo !== of) continue;
      if (!typed(p)) held.delete(key);
      else if (!out.some((x) => x.id === p.id)) out.push(all.find((x) => x.id === p.id) ?? { ...p, state: 'withdrawn' });
    }
    return out;
  }

  async function load(): Promise<void> {
    if (!deps.on()) { data = null; return; }
    if (loading) { again = true; return loading; }
    loading = (async () => {
      do {
        again = false;
        const v = summary?.v ?? '', ask = repo || (fresh ? '' : data?.repo) || '';
        fresh = false;
        try {
          const got = (await call<TracksList>('GET', `/api/tracks${ask ? `?repo=${encodeURIComponent(ask)}` : ''}`)).data;
          if (got) {
            if (data?.repo !== got.repo) { filter = ''; looseOpen = false; details.clear(); }
            data = got;
            seen = v;
            if (sel && !sel.startsWith(`${got.repo}:`)) sel = null;   // a card of another repository
          }
          error = '';
        } catch (e) {
          error = errText(e);
          seen = '';   // the next sync tries again
        }
      } while (again);
      loading = null;
      if (shown) { draw(); void loadWork(); }
    })();
    return loading;
  }

  // ---------------------------------------------------------------- sending
  async function post(p: Card, op: 'answer' | 'dismiss', body: Record<string, string> = {}): Promise<void> {
    if (busy) return;
    const key = keyOf(p);
    busy = key;
    draw(true);
    try {
      await call('POST', `/api/tracks/${op}`, { repo: p.repo, id: p.id, ...body });
      forget(key);
      if (op === 'answer') answeredHere.add(key);
      else if (sel === key) sel = null;
    } catch (e) {   // the text stays where it was written
      deps.toast(`${op === 'answer' ? 'The answer was not saved' : 'Not removed'}: ${e instanceof ApiError && e.status === 404 ? 'the question is no longer there' : errText(e)}`);
    }
    busy = '';
    await load();
    draw(true);
    const now = document.activeElement;   // the button pressed was disabled meanwhile, or its card is gone
    if (shown && (!now || now === document.body)) (field(`text:${p.id}`) ?? field(`card:${p.id}`) ?? sideEl).focus({ preventScroll: true });
  }

  const field = (name: string) => [...sideEl.querySelectorAll<HTMLElement>('[data-f]')].find((x) => x.dataset.f === name);

  async function explain(p: Card, box: HTMLInputElement): Promise<void> {
    const key = explainKey(p.repo, p);
    if (composing || starting.has(key) || (data?.repo === p.repo && data.explained?.[p.id]?.state === 'running')) return;
    starting.add(key);
    draw();
    try {
      await call('POST', '/api/tracks/explain', { repo: p.repo, id: p.id, focus: box.value.trim() });
      box.value = '';
    } catch (e) {
      deps.toast(`The explanation could not be started: ${e instanceof ApiError && e.status === 404 ? 'the question is no longer there' : showBidi(errText(e))}`);
    }
    await load();
    starting.delete(key);
    if (shown) draw();
  }

  function answer(p: Card): void {
    const d = drafts.get(keyOf(p));
    if (d && written(p) && p.state === 'open') void post(p, 'answer', { text: d.box.value.trim(), option: d.option });
  }

  const composition = {
    oncompositionstart: () => { composing = true; },
    oncompositionend: () => { composing = false; setTimeout(() => { if (shown) draw(); }); },   // later: only then the text is in the field
  };

  function draftOf(p: Card): { box: HTMLTextAreaElement; option: string } {
    const key = keyOf(p);
    let d = drafts.get(key);
    if (!d) {
      const box = h('textarea', { rows: 3, maxlength: ANSWER_MAX, 'data-f': `text:${p.id}`, 'aria-label': 'Your answer',
        placeholder: p.options.length ? 'A note, or another answer' : 'Write an answer',
        oninput: () => {
          if (typed(p)) held.set(key, p); else held.delete(key);   // here, not at the next redraw: that one may already bring the closed question
          const go = sideEl.querySelector<HTMLButtonElement>(`[data-f="go:${p.id}"]`); if (go) go.disabled = !!busy || !written(p);
        },
        ...composition,
        onkeydown: (ev: Event) => { const e = ev as KeyboardEvent; if (isSend(e, 'doc')) { e.preventDefault(); answer(p); } } }) as HTMLTextAreaElement;
      d = { box, option: '' };
      drafts.set(key, d);
    }
    return d;
  }

  // ---------------------------------------------------------------- the panel
  const age = (at: string) => h('time', { class: 'tk-age', 'data-at': String(time(at)), title: new Date(time(at) * 1000).toLocaleString() }, ago(time(at)));

  function explanation(p: Card, canStart: boolean): HTMLElement | null {
    const key = explainKey(p.repo, p), entry = data?.repo === p.repo ? data.explained?.[p.id] : undefined;
    const text = entry?.text ? entry : undefined;
    const pending = starting.has(key), running = pending || entry?.state === 'running';
    if (!canStart && !text && !running && entry?.state !== 'failed') return null;
    const area = h('div', { class: 'tk-explain' });
    if (canStart) {
      let box = focuses.get(key);
      if (!box) {
        const input = h('input', { type: 'text', maxlength: 300, 'data-f': `focus:${p.id}`, 'aria-label': FOCUS_PROMPT, placeholder: FOCUS_PROMPT,
          ...composition, onkeydown: (ev: Event) => {
            const e = ev as KeyboardEvent;
            if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229 || composing) return;
            e.preventDefault();
            void explain(p, input);
          } });
        focuses.set(key, box = input);
      }
      box.readOnly = pending;
      const input = box;
      area.append(h('div', { class: 'tk-explain-row' }, input,
        h('button', { class: 'small', 'data-f': `explain:${p.id}`, title: EXPLAIN_TITLE, disabled: running, onclick: () => {
          input.focus({ preventScroll: true });
          void explain(p, input);
        } }, text ? 'Explain again' : 'Explain')));
    }
    if (running) area.append(h('p', { class: 'mut', role: 'status' }, "Reading the conversation and the project's files. This takes a minute or two."));
    else if (entry?.state === 'failed') area.append(h('p', { class: 'pwarn' }, `The explanation could not be written: ${showBidi(entry.error)}`));
    if (text) {
      const expanded = folds.get(key) ?? p.state === 'open';
      const note = h('div', { class: 'tk-explanation' }, h('div', { class: 'tk-explanation-head' },
        h('p', { class: 'mut' }, 'Explanation by Claude, ', age(text.at), text.focus ? ` · about: ${showBidi(text.focus)}` : null),
        h('button', { class: 'small', 'data-f': `fold:${p.id}`, 'aria-expanded': String(expanded),
          onclick: () => { folds.set(key, !expanded); draw(true); } }, expanded ? 'Hide explanation' : 'Show explanation')));
      if (expanded) {
        const md = renderMarkdown(parseMarkdown(showBidi(text.text)), { noImages: true });
        md.querySelectorAll<HTMLElement>('a, button').forEach((link, i) => { link.dataset.f = `explain-link:${p.id}:${i}`; });
        note.append(md, text.files.length ? h('p', { class: 'mut' }, `Read: ${explanationFiles(text.files)}`) : '',
          text.conversation ? '' : h('p', { class: 'mut' }, 'The conversation could not be read.'));
      }
      area.append(note);
    }
    return area;
  }

  function tag(p: TrackPoint): HTMLElement {
    if (blocks(p)) return h('span', { class: 'chip warn' }, 'Work stands still');
    if (p.state === 'open') return h('span', { class: 'chip' }, 'Work goes on');
    if (p.state === 'withdrawn') return h('span', { class: 'chip' }, 'Closed');
    return h('span', { class: 'chip ok' }, 'Answered');
  }

  function card(p: Card): HTMLElement {
    const key = keyOf(p), on = sel === key, s = deps.session(p.session);
    const box = h('article', { class: `tk-card${blocks(p) ? ' block' : ''}${on ? ' on' : ''}`, 'data-point': p.id },
      h('button', { class: 'tk-q', 'data-f': `card:${p.id}`, 'aria-expanded': String(on), onclick: () => {
        pickWork(p); sel = on ? '' : key; draw(true);
      } },
        h('b', {}, showBidi(p.title)), tag(p), age(p.opened)));
    if (on) box.append(body(p, s));
    return box;
  }

  function body(p: Card, s: TrackSession | null): HTMLElement {
    const box = h('div', { class: 'tk-body' }, h('p', { class: 'tk-text' }, showBidi(p.context)));
    if (p.meanwhile) box.append(h('p', { class: 'mut' }, `Meanwhile: ${showBidi(p.meanwhile)}`));
    const note = explanation(p, p.state === 'open' && !!s);
    if (note) box.append(note);
    const drop = (label: string, title: string, cls = 'small') => h('button', { class: cls, 'data-f': `drop:${p.id}`, disabled: !!busy, title, onclick: () => void post(p, 'dismiss') }, label);
    if (p.state !== 'open') {
      if (p.state !== 'withdrawn') box.append(h('blockquote', { class: 'tk-text' }, showBidi(answerText(p))), h('p', { class: 'mut', role: 'status' }, answerState(p, s)));
      if (typed(p)) {   // the agent took it back, or another window answered it, while the human was writing here
        box.append(h('p', { class: 'pwarn' }, `The question was ${p.state === 'withdrawn' ? 'closed' : 'answered elsewhere'} while you were writing. Your text was not sent.`), draftOf(p).box,
          h('div', { class: 'tk-acts' }, h('button', { class: 'small', 'data-f': `drop:${p.id}`, onclick: () => { forget(keyOf(p)); draw(true); } }, 'Discard the text')));
      }
      return box;
    }
    if (p.by === 'scribe') {
      box.append(h('p', { class: 'mut' }, 'Found in the text of a reply; the agent did not report it as a question. ',
        drop('Not a question', 'it leaves the list and is not found again', 'link')));
    }
    if (!s) {
      box.append(h('p', { class: 'pwarn' }, 'The session that asked is no longer in Piper: an answer would reach nobody.'),
        p.by === 'scribe' ? '' : h('div', { class: 'tk-acts' }, drop('Remove from the list', 'the question stays in the log')));
      return box;
    }
    const d = draftOf(p);
    if (p.options.length) {
      box.append(h('div', { class: 'tk-opts', role: 'group', 'aria-label': 'Options' }, ...p.options.map((o) =>
        h('button', { class: `tk-opt${d.option === o.id ? ' on' : ''}`, 'data-f': `opt:${p.id}:${o.id}`, 'aria-pressed': String(d.option === o.id), disabled: !!busy,
          onclick: () => { d.option = d.option === o.id ? '' : o.id; draw(true); } },
          h('span', { class: 'mono mut' }, o.id), h('span', {}, showBidi(o.text), p.recommend === o.id ? h('small', { class: 'mut' }, 'The agent recommends it') : null)))));
    }
    d.box.readOnly = busy === keyOf(p);   // not disabled: it would lose the focus
    box.append(d.box, h('div', { class: 'tk-acts' },
      h('button', { class: 'primary', 'data-f': `go:${p.id}`, disabled: !!busy || !written(p), onclick: () => answer(p) }, 'Send the answer', h('kbd', {}, kbd('⌘⏎', 'Ctrl'))),
      h('button', { class: 'small', 'data-f': `open:${p.id}`, onclick: () => deps.open(p.session) }, 'Open conversation'),
      p.by === 'scribe' ? null : drop('No longer needed', 'it leaves the list; the agent is not told')));
    if (!s.live) box.append(h('p', { class: 'mut' }, 'The session does not run. The agent gets the answer when you resume it.'));
    return box;
  }

  function drawSide(points: Card[]): void {
    const open = points.filter((p) => p.state === 'open').length;
    const onCards = new Set(points.map((p) => p.id));   // answered a moment ago: its card stays, a row would repeat it
    const over = (data?.over ?? []).filter((p) => !onCards.has(p.id));
    const total = (data?.over_total ?? 0) - ((data?.over.length ?? 0) - over.length);
    const groups = groupPoints(points, oldest);
    const titleOf = new Map((data?.tracks ?? []).map((t) => [t.id, t.title]));
    sideEl.append(h('header', { class: 'tk-head' }, h('h3', {}, 'Questions'), h('span', { class: 'mut' }, `${open} open`), h('span', { class: 'grow' }),
      h('button', { class: `pill${oldest ? ' on' : ''}`, 'data-f': 'oldest', 'aria-pressed': String(oldest), title: 'the longest waiting first, not under their work', onclick: () => { oldest = !oldest; draw(true); } }, 'Oldest first'),
      h('button', { class: 'icon', 'data-f': 'close', 'aria-label': 'Close the questions', onclick: closePanel }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }))));
    const list = h('div', { class: 'tk-list' });
    if (!groups.length) list.append(h('p', { class: 'mut' }, data?.unreadable ? 'No question can be shown here.' : 'No question waits for you here.'));
    for (const g of groups) {
      const s = deps.session(g.session);
      list.append(h('section', { class: 'tk-group' },
        h('header', {}, mark(s),
          h('div', { class: 'tk-name' }, h('b', {}, showBidi(titleOf.get(g.track) ?? s?.title ?? GONE)),
            g.track && s ? h('span', { class: 'mut' }, showBidi(s.title)) : null)),
        ...g.points.map(card)));
    }
    if (total) {
      list.append(h('button', { class: 'pill tk-more', 'data-f': 'over', 'aria-expanded': String(showAnswered), onclick: () => { showAnswered = !showAnswered; draw(true); } }, showAnswered ? 'Hide answered' : `Show ${total} answered`));
      if (showAnswered) {
        list.append(h('ul', { class: 'tk-over' }, ...over.map((p) => h('li', {}, h('span', { class: 'mut' }, showBidi(p.title)), h('span', { class: 'tk-text' }, showBidi(answerText(p))), age(p.changed)))));
        if (total > over.length) list.append(h('p', { class: 'mut' }, `The newest ${over.length} of ${total}.`));
      }
    }
    sideEl.append(list);
  }

  /** the search in the replies: that it rests or failed, and what the human can do about it */
  function searchNotice(): HTMLElement | null {
    const words = searchWords();
    if (!words || !words.text && !words.lifted) return null;
    const { heading, text, buttons, lifted } = words;
    const button = ({ action, label, title }: SearchButton) => h('button', { class: 'small', 'data-f': `search:${action.do}`,
      disabled: searchBusy, title, onclick: async (ev: Event) => {
        if (searchBusy) return;
        const pressed = ev.currentTarget as HTMLButtonElement;
        if (document.activeElement === pressed) mapEl.focus({ preventScroll: true });
        searchBusy = true;
        draw();
        try {
          const now = (await call<{ scribe?: TracksList['scribe'] }>('POST', '/api/tracks/search', action)).data?.scribe;
          if (data && now) data = { ...data, scribe: now };   // at once: the list may not be readable
        } catch (e) {
          deps.toast(`Could not change the search. ${errText(e)}`);
        } finally {
          searchBusy = false;
          if (shown) draw();
        }
        await load();
        if (!shown) return;
        if (document.activeElement === mapEl) {
          const next = mapEl.querySelector<HTMLElement>(`[data-f="search:${action.do}"]`) ?? mapEl.querySelector<HTMLElement>('button[data-f^="search:"]');
          next?.focus({ preventScroll: true });
        }
      } }, label);
    let said: HTMLElement | null = null;
    if (heading) {
      said = h('section', { class: 'tk-search-notice' }, h('h3', {}, heading), h('p', {}, showBidi(text)),
        buttons.length ? h('div', { class: 'tk-acts' }, ...buttons.map(button)) : null);
    } else if (text) said = h('p', { class: 'mut' }, showBidi(text));
    const region = heading || lifted ? { role: 'region', 'aria-label': 'Search for unreported questions' } : {};
    return h('div', { class: 'tk-search', ...region }, said,
      lifted ? h('div', { class: 'tk-acts mut' }, h('p', {}, lifted),
        data?.scribe.error === 'full' ? null : button({ action: { do: 'rest' }, label: 'Rest again' })) : null);
  }

  // ---------------------------------------------------------------- the tree
  function drawMap(points: Card[]): void {
    const seenWork = work?.repo === data?.repo ? work : null;
    const running = seenWork?.running ?? [], loose = seenWork?.loose ?? [];
    const active = new Set(running.map((r) => r.session));
    const delivered = (data?.points ?? []).filter((p) => p.state === 'delivered' && active.has(p.session));
    const roots = trackRoots(data?.tracks ?? [], [...points.filter((p) => p.state !== 'withdrawn'), ...delivered]);
    const openTracks = new Set(roots.flatMap((r) => r.tracks.map(({ track }) => track.id)));
    const tracks = new Map(roots.flatMap((r) => r.tracks.map(({ track }) => [track.id, {
      branch: track.branch ? seenWork?.branches[track.branch] : undefined, runs: running.filter((row) => row.track === track.id),
    }] as const)));
    const sessions = new Map(roots.map((r) => [r.session, { runs: running.filter((row) => row.session === r.session && !openTracks.has(row.track)) }]));
    const counts = overviewCounts(points, [...tracks.values(), ...sessions.values()], loose);
    if (filter && !counts[filter]) filter = '';
    const repos = data?.repos ?? [];
    const name = (r: TracksList['repos'][number]) => showBidi(r.project || 'A project no longer in Piper');
    mapEl.append(h('header', { class: 'tk-top' }, h('h2', {}, 'Tracks'),
      repos.length > 1 ? h('select', { 'aria-label': 'Project', 'data-f': 'repo', onchange: (ev: Event) => { repo = (ev.target as HTMLSelectElement).value; sel = null; target = ''; void load(); } },
        ...repos.map((r) => h('option', { value: r.id, selected: r.id === data?.repo }, name(r) + (r.open ? ` (${r.open})` : ''))))
        : repos[0] ? h('span', { class: 'mut' }, name(repos[0])) : null,
      h('span', { class: 'grow' }), h('button', { class: 'ghost', 'data-f': 'settings', title: 'projects without tracks, the search for unreported questions', onclick: () => deps.openSettings() }, 'Settings')));
    const notice = searchNotice();
    if (notice) mapEl.append(notice);
    const question = (id: string, label: string, list: Card[], title: string, warn = false) => list.length
      ? h('button', { class: `tk-counter${warn ? ' wait' : ''}`, 'data-f': id, title, onclick: () => reveal(list[0], id) }, fi('ask'), label) : null;
    const toggle = (id: WorkFilter, label: string, icon: string, title: string) => counts[id]
      ? h('button', { class: `tk-counter ${id}`, 'data-f': `filter:${id}`, 'aria-pressed': String(filter === id), title, onclick: () => {
        filter = filter === id ? '' : id;
        if (filter === 'local' && loose.some(local)) looseOpen = true;
        draw(true);
      } }, id === 'working' ? rowGlyph('running') : fi(icon), label) : null;
    if (repos.length) mapEl.append(h('div', { class: 'tk-counts' },
      question('n-still', `${counts.still.length} ${counts.still.length === 1 ? 'waits' : 'wait'} for you`, counts.still,
        'An agent cannot go on without your answer', true),
      toggle('failed', `${counts.failed} CI failed`, 'x', 'Show work with failed CI'),
      question('n-open', many(counts.more.length, 'more question'), counts.more, 'Questions where the work goes on'),
      toggle('working', `${counts.working} working`, '', 'Show work with running activity'),
      toggle('local', `${counts.local} only on this computer`, 'laptop', 'Show work with uncommitted files or commits only here'),
      question('n-sent', `${many(counts.sent.length, 'answer')} on the way`, counts.sent, 'Answers no agent has taken yet'),
      !counts.still.length && !counts.more.length && !counts.sent.length && data?.over_total
        ? h('button', { class: 'tk-counter', 'data-f': 'question-history', onclick: () => reveal(undefined, 'question-history') }, fi('ask'), 'Questions') : null));
    if (error) mapEl.append(h('p', { class: 'pwarn', role: 'alert' }, `Tracks could not be read: ${showBidi(error)}`));
    if (data?.settings_error) {
      mapEl.append(h('p', { class: 'pwarn' }, 'The settings of Tracks cannot be read, so nothing is recorded or shown. ', h('button', { class: 'link', onclick: () => deps.openSettings() }, 'Open the settings'), ' and save them again.'));
    }
    if (data?.damaged) mapEl.append(h('p', { class: 'pwarn' }, `${many(data.damaged, 'line')} of the log cannot be read and ${data.damaged === 1 ? 'was' : 'were'} left out.`));
    if (data?.unreadable) mapEl.append(h('p', { class: 'pwarn' }, `The log of ${many(data.unreadable, 'project')} cannot be read, so questions are missing here.`));
    if (!data) { if (!error) mapEl.append(h('p', { class: 'mut' }, 'Loading…')); return; }
    if (seenWork?.error) mapEl.append(h('p', { class: 'mut' }, `The branches could not be read: ${showBidi(seenWork.error)}`));
    if (seenWork?.forge_error) mapEl.append(h('p', { class: 'mut' }, `Pull requests and CI could not be read: ${showBidi(seenWork.forge_error)}`));
    const visible = narrowRoots(roots, tracks, sessions, filter);
    if (visible.length) {
      const activeCard = outline && points.find((p) => keyOf(p) === outline);
      const picked = panelOpen ? activeCard || points.find((p) => keyOf(p) === sel) : undefined;
      mapEl.append(h('div', { class: 'tk-grid tk-columns' }, h('div', { class: 'tk-icons' }, ...COLUMNS.map(({ label, title }) =>
        h('span', { title, 'aria-label': `${label}: ${title}` }, label)))));
      for (const r of visible) mapEl.append(drawRoot(r, points, picked, tracks, sessions.get(r.session)!.runs, openTracks));
    } else if (!roots.length && !data.settings_error && !data.unreadable) {
      mapEl.append(h('p', { class: 'mut' }, 'Nothing is open. A session records its questions here by itself, also those it only writes in a reply.'));
    }
    if (seenWork?.running_more) mapEl.append(h('p', { class: 'mut' }, `And ${seenWork.running_more} more running`));
    if (!filter || filter === 'local') drawLoose(filter ? loose.filter(local) : loose, seenWork?.more ?? 0);
  }

  type Row = WorkRow & {
    id: string; title: string; session: string; person: TrackSession | null; points: Card[];
    track?: Track; root?: boolean; picked: boolean; depth: number;
  };

  function rowGlyph(state: WorkState): HTMLElement {
    const icon = { wait: '', failed: 'x', running: '', ci: '', gone: '', merged: 'check', stopped: 'minus', idle: '' }[state];
    return icon ? fi(icon) : h('span', { class: `tk-glyph ${state}`, 'aria-hidden': 'true' }, state === 'wait' ? '!' : state === 'gone' ? '?' : null);
  }

  function runClock(r: TrackRun): HTMLElement {
    const clock = h('time', {}, showBidi(runTime(r)));
    runTimes.set(clock, r);
    return clock;
  }

  function progress(r: TrackRun | undefined, small = false): HTMLElement | null {
    if (!r?.usual || !r.since || r.usual[1] <= 0) return null;
    const bar = h('progress', { class: `tk-progress${small ? ' tiny' : ''}`, max: r.usual[1], value: Math.min(r.usual[1], runSeconds(r) ?? 0),
      'aria-label': showBidi(`${r.label}, elapsed time compared with the usual upper limit`) });
    progressBars.set(bar, r);
    return bar;
  }

  function who(row: Row, detail = false): HTMLElement | null {
    const agents = row.runs.filter((r) => r.kind === 'agent'), first = agents[0];
    const main = [row.person?.agent, row.person?.model && modelName(row.person.model)].filter(Boolean).join(' · ');
    if (!row.person && !first) return null;
    const meta = first ? modelName(first.model) : main;
    return h('div', { class: detail ? 'tk-detail-who' : 'tk-who' },
      h('span', {}, showBidi(first?.label ?? 'Main agent'),
        agents.length > 1 ? h('span', { class: 'mut' }, `, and ${agents.length - 1} more`) : null),
      meta ? h('span', { class: 'mut' }, showBidi(meta)) : null);
  }

  function factNode(f: WorkFact, id: string, compact = false): HTMLElement {
    return f.href ? h('a', { class: compact ? 'tk-pr' : 'tk-fact-link', href: f.href, target: '_blank', rel: 'noopener',
      'data-f': `branch:${id}:${f.link}${compact ? ':compact' : ''}`, title: showBidi(f.title) }, showBidi(f.text))
      : h('span', { title: showBidi(f.title) }, showBidi(f.text));
  }

  function branchMeta(branch: string, b?: Branch): HTMLElement {
    const where = b?.main ? 'in the main checkout' : b?.worktree ? `in ${b.worktree}` : '';
    return h('span', { class: 'tk-meta mono' }, showBidi(branch || 'no branch'), where ? h('span', {}, showBidi(where)) : null);
  }

  function drawDetail(row: Row, icons: WorkIcon[], facts: WorkFact[]): HTMLElement {
    const box = h('div', { class: 'tk-detail', id: `tk-detail-${row.id}` },
      who(row, true), row.track ? h('div', { class: 'mut' }, 'Opened ', age(row.track.opened)) : null,
      row.root && row.person ? h('div', { class: 'mut' }, showBidi(row.person.word)) : null);
    for (const r of row.runs) {
      const person = r.session === row.session ? row.person : deps.session(r.session);
      const actor = r.kind === 'agent' ? 'Subagent' : r.kind === 'monitor' ? 'Monitor · Main agent' : 'Command · Main agent';
      const source = r.session !== row.session ? person?.title ?? GONE : '';
      const model = r.model || (r.kind === 'agent' ? '' : person?.model ?? '');
      box.append(h('div', { class: 'tk-run-detail' },
        h('b', {}, showBidi(r.label)), r.since || r.usual ? runClock(r) : null,
        h('span', { class: 'mut' }, showBidi([actor, source, model && modelName(model)].filter(Boolean).join(' · '))),
        progress(r)));
    }
    if (icons.length) box.append(h('dl', { class: 'tk-detail-cols' }, ...COLUMNS.map(({ label, icon, title }, i) => {
      const value = icons[i]!;
      return h('div', { class: `tk-value tone-${value.tone}` },
        h('dt', { title }, fi(icon), label),
        h('dd', {}, value.link ? factNode(value.link, row.id) : showBidi(value.text)));
    })));
    const changes = facts.filter((f) => !f.link && !icons.some((icon) => icon.text === f.text));
    if (changes.length) box.append(h('div', { class: 'tk-changes' }, ...changes.map((f) => factNode(f, row.id))));
    return box;
  }

  function drawRow(row: Row): HTMLElement {
    const { id, person, points, branch, runs, track } = row;
    const wait = firstBlocking(row.root ? points.filter((p) => p.track === '' || !data?.tracks.some((t) => t.id === p.track && t.state === 'open')) : points);
    const state = workState(person, branch, runs, wait ? [wait] : []);
    const label = row.root && !wait && !runs.length && person ? person.word.charAt(0).toUpperCase() + person.word.slice(1) : STATE[state];
    const nodeState = row.root && !wait && !runs.length && person ? SESSION_NODE[person.glyph] ?? state : state === 'ci' ? 'running' : state;
    const open = details.has(id);
    const command = longestCommand(runs);
    const facts = branch ? workFacts(branch) : [], pr = facts.find((f) => f.link === 'pr');
    const icons = track ? workIcons(track.branch, branch, runs, points) : [];
    const q = firstBlocking(points) ?? points[0];
    const waitsAt = wait && Number.isFinite(time(wait.opened)) ? age(wait.opened) : null;
    const fallback = branchNote(track?.branch ?? '', branch);
    const quiet = command ? h('span', { class: 'mut tk-status-note' }, showBidi(command.label), command.since || command.usual ? ' ' : null, runClock(command))
      : fallback ? h('span', { class: 'mut tk-status-note' }, fallback) : null;
    const toggle = () => { if (open) details.delete(id); else details.add(id); draw(true); };
    const button = h('button', { class: 'tk-title', 'data-f': `detail:${id}`, 'aria-expanded': String(open),
      'aria-controls': open ? `tk-detail-${id}` : undefined, onclick: toggle }, showBidi(row.title));
    const grid = h('div', { class: `tk-grid tk-row ${nodeState}${row.picked ? ' sel' : ''}`, onclick: (event: Event) => {
      if ((event.target as Element).closest('a, button')) return;
      button.focus({ preventScroll: true });
      toggle();
    } },
    h('span', { class: `tk-node ${nodeState}`, 'aria-hidden': 'true' }, rowGlyph(nodeState)),
    h('div', { class: 'tk-row-name' },
      h('div', { class: 'tk-row-title' }, button, row.root && person ? h('button', { class: 'link tk-conversation', 'data-f': `conv:${row.session}`,
        onclick: () => deps.open(row.session) }, 'Open conversation') : null),
      track?.branch ? h('div', { class: 'tk-row-meta' }, branchMeta(track.branch, branch), pr ? factNode(pr, id, true) : null)
        : row.root && person ? h('span', { class: 'tk-meta' }, showBidi(person.project)) : null),
    h('div', { class: `tk-status ${state}` }, h('span', {}, showBidi(label), waitsAt ? ', ' : null, waitsAt), quiet),
    h('div', { class: 'tk-icons' }, ...icons.map(({ tone, text }, i) => {
      const { label, icon } = COLUMNS[i]!, tip = showBidi(`${label}: ${text}`);
      return h('div', { class: 'tk-cell' },
        h('span', { class: `tk-value tone-${tone}`, title: tip, role: 'img', 'aria-label': tip }, tone === 'dot' ? null : fi(icon)),
        i === 0 ? progress(command, true) : null);
    })),
    who(row) ?? h('div', { class: 'tk-who' }),
    q ? h('button', { class: `tk-questions${points.some(blocks) ? ' wait' : ''}`, 'data-f': `questions:${id}`,
      'aria-label': many(points.length, 'question'), title: many(points.length, 'question'), onclick: () => reveal(q, `questions:${id}`) },
      fi('ask'), String(points.length)) : null);
    return h('div', { class: 'tk-piece', style: `--depth:${Math.min(row.depth, 6)}` }, grid, open ? drawDetail(row, icons, facts) : null);
  }

  function drawRoot(r: TrackRoot, points: Card[], picked: Card | undefined, rows: Map<string, WorkRow>, runs: TrackRun[], openTracks: Set<string>): HTMLElement {
    const person = deps.session(r.session), own = points.filter((p) => p.session === r.session && p.state === 'open');
    const rowsById = new Map(r.tracks.map((entry) => [entry.track.id, entry]));
    const parentOf = (track: Track) => rowsById.get(track.parent);
    const lastChild = new Map(r.tracks.map(({ track }) => [parentOf(track)?.track.id ?? '', track.id]));
    const line = (level: number, kind: string) => h('span', { class: `tk-line ${kind}`, style: `--level:${Math.min(level, 6)}`, 'aria-hidden': 'true' });
    const root = drawRow({ id: `session:${r.session}`, title: person?.title ?? GONE, session: r.session, person, points: own, runs,
      root: true, depth: 0, picked: picked?.session === r.session && !openTracks.has(picked.track) });
    root.classList.add('tk-root-row');
    if (r.tracks.length) root.append(line(0, 'stem'));
    const tree = h('section', { class: 'tk-root', 'data-session': r.session }, root);
    if (r.tracks.length) tree.append(h('ul', {}, ...r.tracks.map(({ track, depth }) => {
      const entry = rows.get(track.id)!;
      const piece = drawRow({ ...entry, id: track.id, title: track.title, track, session: r.session, person, depth: depth + 1,
        points: points.filter((p) => p.track === track.id && p.state === 'open'), picked: picked?.track === track.id });
      const parent = parentOf(track);
      const connectors = [line(depth, 'elbow')];
      if (lastChild.get(parent?.track.id ?? '') !== track.id) connectors.push(line(depth, 'through'));
      for (let ancestor = parent; ancestor; ancestor = parentOf(ancestor.track)) {
        if (lastChild.get(parentOf(ancestor.track)?.track.id ?? '') !== ancestor.track.id) connectors.push(line(ancestor.depth, 'through'));
      }
      if (lastChild.has(track.id)) connectors.push(line(depth + 1, 'stem'));
      piece.append(...connectors);
      return h('li', { class: 'tk-track' }, piece);
    })));
    return tree;
  }

  function drawLoose(rows: (TrackTree & { branch: string })[], more: number): void {
    if (!rows.length && !more) return;
    const here = rows.filter(local).length;
    mapEl.append(h('section', { class: 'tk-loose' }, h('header', {},
      h('button', { class: 'tk-counter', 'data-f': 'loose', 'aria-expanded': String(looseOpen), onclick: () => { looseOpen = !looseOpen; draw(true); } },
        fi('branch'), 'Worktrees and branches'),
      here ? h('span', { class: 'tk-loose-count' }, fi('laptop'), `${here} only on this computer`) : null),
    looseOpen ? h('div', { class: 'tk-loose-card' },
      h('p', { class: 'mut' }, 'Worktrees and recent unmerged branches that no open track names'),
      h('ul', {}, ...rows.map((row) => {
        const s = row.sessions.map((id) => deps.session(id)).find((x) => x);
        return h('li', {}, branchMeta(row.branch, row),
          h('div', { class: 'tk-changes' }, ...workFacts(row).map((f) => factNode(f, `loose:${row.branch}`))),
          s ? h('span', { class: 'mut' }, showBidi(`${s.title}, ${s.word}`)) : null);
      })),
      more ? h('p', { class: 'mut' }, `${more} more are not looked at.`) : null) : null));
  }

  // ---------------------------------------------------------------- drawing
  const treeField = (name: string) => [...mapEl.querySelectorAll<HTMLElement>('[data-f]')].find((x) => x.dataset.f === name);

  function openPanel(on: boolean): void {
    panelOpen = on;
    el.classList.toggle('closed', !on);
    el.classList.toggle('asked', on);
  }

  function closePanel(): void {
    openPanel(false);
    draw(true);
    (treeField(panelFrom) ?? treeField('n-still') ?? treeField('n-open') ?? treeField('n-sent') ?? treeField('settings'))?.focus({ preventScroll: true });
  }

  function pickWork(p: Card): void {
    outline = keyOf(p);
    const opens = p.track && data?.tracks.some((t) => t.id === p.track && t.state === 'open');
    if (filter && !treeField(`detail:${opens ? p.track : `session:${p.session}`}`)) filter = '';
  }

  function reveal(p: Card | undefined, from = ''): void {
    panelFrom = from;
    openPanel(true);
    if (p) { pickWork(p); sel = keyOf(p); }
    draw(true);
    const at = p ? sideEl.querySelector<HTMLElement>(`[data-point="${p.id}"]`) : null;
    at?.scrollIntoView({ block: 'nearest' });
    (at?.querySelector<HTMLElement>('.tk-q') ?? sideEl).focus({ preventScroll: true });
  }

  function draw(force = false): void {
    if (composing) { if (force) drawn = ''; return; }
    const points = cards();
    const waiting = points.filter((p) => p.state === 'open');
    if (sel === null && data) { const first = waiting.find(blocks) ?? waiting[0]; if (first) sel = keyOf(first); }
    const ids = [...(data?.points ?? []), ...(data?.tracks ?? []), ...(work?.running ?? []), ...points].map((x) => x.session);
    const people = [...new Set([...ids, ...(work?.loose ?? []).flatMap((b) => b.sessions)])].map((id) => [id, deps.session(id)]);
    const sig = JSON.stringify([data, work, points, people, searchWords(), error, busy, searchBusy, [...starting], sel, oldest, showAnswered]);
    if (force || sig !== drawn) {
      drawn = sig;
      redraw(points);
    }
    const focused = document.activeElement;
    for (const t of el.querySelectorAll<HTMLElement>('time[data-at]')) if (!t.contains(focused)) t.textContent = showBidi(ago(Number(t.dataset.at)));
    for (const [t, r] of runTimes) t.textContent = showBidi(runTime(r));
    for (const [bar, r] of progressBars) bar.value = Math.min(r.usual![1], runSeconds(r) ?? 0);
  }

  /** everything again; the focus, the caret and both scroll positions stay */
  function redraw(points: Card[]): void {
    const at = document.activeElement instanceof HTMLElement && el.contains(document.activeElement) ? document.activeElement : null;
    const name = at?.dataset.f ?? '';
    const caret = at instanceof HTMLTextAreaElement || at instanceof HTMLInputElement
      ? [at.selectionStart, at.selectionEnd, at.selectionDirection, at.scrollTop, at.scrollLeft] as const : null;
    const sameRepo = drawnRepo === data?.repo;
    drawnRepo = data?.repo ?? '';
    const down = sideEl.querySelector('.tk-list')?.scrollTop ?? 0, top = mapEl.scrollTop;
    clear(mapEl);
    clear(sideEl);
    runTimes.clear();
    progressBars.clear();
    drawMap(points);
    drawSide(points);
    mapEl.scrollTop = top;
    const list = sideEl.querySelector('.tk-list');
    if (list) list.scrollTop = down;
    if (!name || (!sameRepo && name.includes(':'))) return;
    const next = [...el.querySelectorAll<HTMLElement>('[data-f]')].find((x) => x.dataset.f === name);
    const fallback = name.startsWith('focus:') ? field(`card:${name.slice(6)}`)
      : name.startsWith('filter:') ? treeField('settings') : null;
    (next ?? fallback)?.focus({ preventScroll: true });
    if (caret && next === at && caret[0] !== null && caret[1] !== null && (next instanceof HTMLTextAreaElement || next instanceof HTMLInputElement)) {
      next.setSelectionRange(caret[0], caret[1], caret[2] ?? undefined);
      next.scrollTop = caret[3];
      next.scrollLeft = caret[4];
    }
  }

  return {
    el,
    /** A question's key or an empty key to open the map from the search row. */
    show(to?: string): void {
      shown = true;
      const [r = '', id = ''] = (to ?? '').split(':');
      target = to ?? '';
      if (to === '') { sel = ''; openPanel(false); mapEl.scrollTop = 0; }
      else if (r && to) { repo = r; sel = to; outline = to; }
      if (id) openPanel(true);
      fresh = !r && !held.size;   // with an answer half written the repository stays
      draw(true);
      void load().then(() => {
        if (!id || !shown || target !== to || error) return;
        const p = cards().find((x) => keyOf(x) === to);
        if (p) reveal(p);
        else { sel = null; closePanel(); deps.toast('The question is no longer open'); }
      });
    },
    hide(): void {
      shown = false;
      openPanel(false);
      outline = '';
      answeredHere.clear();
    },
    /** a poll of /api/state, also one without news: reads the list again when it changed or could not be read, else draws
     *  what is not in the list: the sessions' states and the ages */
    sync(s: TracksSummary | null | undefined): void {
      summary = s ?? null;
      if (!shown) return;
      if (summary && summary.v !== seen) { void load(); return; }
      if (Date.now() - workAt > WORK_MS) void loadWork();
      draw();
    },
    count: (): number => summary?.open ?? 0,
  };
}
