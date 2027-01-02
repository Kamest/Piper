// Tracks: questions and tasks from the computers that own their logs, in the view or beside a session.

import { api, ApiError, call } from './api.js';
import { ago, agoText, clear, h } from './dom.js';
import { kbd } from './clipkeys.js';
import { reference, scoped } from './environment.js';
import { isSend } from './sendkeys.js';
import { showBidi } from './text.js';
import type { TrackPoint, TracksList, TracksSearchLimit, TracksSession, TracksSummary } from './types.js';

/** the longest answer (tracks.ANSWER_MAX) */
export const ANSWER_MAX = 4000;
const time = (at: string): number => Date.parse(at) / 1000;
const question = (p: TrackPoint) => p.kind === 'decision';
export const blocks = (p: TrackPoint): boolean => p.blocking && p.state === 'open' && !p.later;
const byAge = (a: TrackPoint, b: TrackPoint) => time(a.opened) - time(b.opened);

export function orderPoints<P extends TrackPoint>(points: P[], oldest = false): P[] {
  return [...points].sort((a, b) => (oldest ? 0 : Number(blocks(b)) - Number(blocks(a))) || byAge(a, b));
}

export function tomorrow(now = new Date()): string {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1).toISOString();
}

const WAITS = {
  step: 'Goes to the agent after its current step',
  turn: 'Goes to the agent when it finishes this turn',
  prompt: 'Goes to the agent as soon as its prompt is free',
  resume: 'Goes to the agent when you resume the session',
  next: 'Goes to the agent with the next message',
  gone: 'The agent is gone',
};

export function answerState(p: TrackPoint): string {
  if (!p.waits) return 'The agent got it';
  const others = p.waits === 'gone' ? 0 : (p.waits_count ?? 1) - 1;
  return WAITS[p.waits] + (others ? `. Together with ${others === 1 ? '1 other answer' : `${others} others`}` : '');
}

export function answerText(p: TrackPoint): string {
  const a = p.answers[p.answers.length - 1];
  if (!a) return '';
  const picked = p.options.find((o) => o.id === a.option)?.text ?? '';
  return [picked, a.text !== picked ? a.text : ''].filter(Boolean).join('\n');
}

export function tracksPaneAllowed(t: TracksSummary | null | undefined, project: string): boolean {
  return !!t?.skip && !!project && !t.skip.includes(project.split('@')[0]!);
}

export function tracksCaption(t: TracksSummary | null | undefined, sid: string): string {
  const [questions, tasks] = t?.sessions?.[sid] ?? [0, 0];
  return [questions ? many(questions, 'question') : '', tasks ? `${tasks} to do` : ''].filter(Boolean).join(', ');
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

export type TrackUse = 'tracks' | 'lead' | 'none';

/** What a session's menu offers: who keeps an eye on it, never two at once. null = nothing to choose here, because Tracks
 *  is off for the project or Lines or the lead started the session. `led`: under the project's lead; null = the project has none */
export function trackUses(t: TracksSummary | null | undefined, s: { id: string; project: string; origin?: string | undefined }, led: boolean | null): { now: TrackUse; uses: TrackUse[] } | null {
  if (!t?.skip || !tracksPaneAllowed(t, s.project) || s.origin === 'line' || s.origin === 'lead') return null;
  const uses: TrackUse[] = led === null ? ['tracks', 'none'] : ['tracks', 'lead', 'none'];
  if (led) return { now: 'lead', uses };
  return { now: t.off.includes(s.id) ? 'none' : 'tracks', uses };
}

export interface TracksSource { host: string; label: string; online: boolean; summary?: TracksSummary | null | undefined }

interface TracksDeps {
  sources(): TracksSource[];
  toast(text: string): void;
  open(sid: string): void;
  openSettings(): void;
  beside?: boolean;
  status(state: string): { word: string; glyph: string; live: boolean };
  changed(host: string): void;
  read(key: string): string | null;
  write(key: string, value: string): void;
}

type Filter = 'all' | 'questions' | 'tasks';
type Op = 'answer' | 'dismiss' | 'settle' | 'reopen' | 'later';
type How = NonNullable<TrackPoint['settled']>;
interface Group { host: string; repo: string; project: string; scope: string; session: TracksSession }
interface Row { p: TrackPoint; group: Group; checking?: boolean }
interface Listing {
  source: TracksSource;
  data?: TracksList;
  error?: string;
  unsupported?: boolean;
  seen?: string;
  retryAt?: number;
  retryDelay?: number;
  loading?: Promise<void> | undefined;
  again?: boolean;
}

const groupKey = (g: Group) => `${g.host}:${g.repo}:${g.session.session}`;
const pointKey = (g: Group, id: string) => `${g.host}:${g.repo}:${id}`;
const rowKey = ({ p, group }: Row) => pointKey(group, p.id);
const sessionRef = (g: Group) => scoped(g.host, 'session', g.session.session);
const errText = (e: unknown) => e instanceof Error ? e.message : String(e);
const many = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
const age = (at: string) => h('time', { class: 'tk-age', 'data-at': String(time(at)), title: new Date(at).toLocaleString() }, ago(time(at)));
const answered = (p: TrackPoint) => p.state === 'resolved' && !p.settled;
const unavailable = (s: TracksSession) => s.gone || s.moved;
const skipped = (s: TracksSource, data?: TracksList) => data?.skip !== undefined ? data.skip : s.summary?.skip;
const scopeOf = (s: TracksSource, data?: TracksList) => JSON.stringify(skipped(s, data) ?? null);

export function createTracks(deps: TracksDeps) {
  const pane = !!deps.beside;
  const listEl = h('div', { class: 'tk-list', tabindex: '-1' });
  const head = h('header', { class: 'tk-top' });
  const el = h('section', { class: `tk-view${pane ? ' tk-beside' : ''}`, 'aria-label': pane ? 'Tracks beside the session' : 'Tracks' },
    pane ? null : head, listEl);
  const filterKey = 'piper.tracks.filter', orderKey = 'piper.tracks.order';
  const stored = pane ? null : deps.read(filterKey);
  let filter: Filter = stored === 'questions' || stored === 'tasks' ? stored : 'all';
  let oldest = !pane && deps.read(orderKey) === 'oldest';
  let later = false, showAnswered = false;
  let shown = false, sid = '', selected = '', target = '';
  let menu = '', confirm = '', drawn = '';
  const busy = new Set<string>();
  let composing = false;
  let deliveryTimer: ReturnType<typeof setTimeout> | undefined;
  let retryTimer: ReturnType<typeof setTimeout> | undefined;
  const lists = new Map<string, Listing>();
  const drafts = new Map<string, { box: HTMLTextAreaElement; option: string }>();
  const held = new Map<string, Row>();
  const recent = new Map<string, Row>();   // keep feedback until this view is left, even after the host drops a delivered task

  const field = (name: string) => [...el.querySelectorAll<HTMLElement>('[data-f]')].find(x => x.dataset.f === name);
  const forget = (key: string) => { drafts.delete(key); held.delete(key); };
  const path = () => `/api/tracks?all=1${sid ? `&session=${encodeURIComponent(reference(sid, 'session').raw)}` : ''}`;
  const visible = (source: TracksSource, data: TracksList, row: Row) => {
    const skip = skipped(source, data);
    return !data.settings_error && skip !== null && !skip?.includes(row.p.project);
  };

  function groups(): Group[] {
    const out = new Map<string, Group>();
    for (const { source, data, error } of lists.values()) {
      if (!source.online || (source.host && error)) continue;
      for (const g of data?.groups ?? []) for (const s of g.sessions) {
        const group = { host: source.host, repo: g.repo, project: g.project, scope: scopeOf(source, data), session: { ...s, points: [...s.points] } };
        if (sid && sessionRef(group) !== sid) continue;
        out.set(groupKey(group), group);
      }
    }
    const add = (row: Row, fallback: TrackPoint) => {
      const { group } = row, listing = lists.get(group.host);
      if (!listing?.data || !listing.source.online || (group.host && listing.error) || (sid && sessionRef(group) !== sid)) return;
      if (!visible(listing.source, listing.data, row)) return;
      const key = groupKey(group);
      const found = out.get(key);
      if (group.scope !== scopeOf(listing.source, listing.data)) return;
      const current = found ?? { ...group, session: { ...group.session, points: [], tracks: [] } };
      const index = current.session.points.findIndex(p => p.id === fallback.id);
      if (index < 0) current.session.points.push(fallback);
      else if (fallback.state === 'answered' && current.session.points[index]?.state === 'open') current.session.points[index] = fallback;
      out.set(key, current);
    };
    for (const row of recent.values()) add(row, row.p);
    for (const row of held.values()) add(row, { ...row.p, state: 'withdrawn', later: false });
    return [...out.values()];
  }

  function settleFeedback(entry: Listing, got: TracksList): void {
    const actual = new Map<string, Row>();
    for (const g of got.groups) for (const session of g.sessions) {
      const group = { host: entry.source.host, repo: g.repo, project: g.project, scope: scopeOf(entry.source, got), session };
      for (const p of session.points) actual.set(rowKey({ p, group }), { p, group });
    }
    for (const [key, row] of recent) {
      if (row.group.host !== entry.source.host) continue;
      const found = actual.get(key);
      if (found) {
        if (found.p.state === 'open' || found.p.settled !== row.p.settled) recent.delete(key);
        else recent.set(key, found);
      } else if (row.group.scope !== scopeOf(entry.source, got) || !visible(entry.source, got, row)) {
        recent.delete(key);
      } else if (!got.unreadable && !got.settings_error) {
        const p = { ...row.p, state: 'delivered' as const };
        delete p.waits;
        delete p.waits_count;
        recent.set(key, { group: row.group, p });
      }
    }
  }

  function scheduleDelivery(): void {
    if (!shown || deliveryTimer !== undefined) return;
    const pending = (e: Listing) => e.source.online && !e.error && e.data?.groups.some(g => g.sessions.some(s =>
      s.points.some(p => p.waits && p.waits !== 'gone')));
    const active = [...lists.values()].filter(pending);
    if (!active.length) return;
    const fast = active.some(e => e.data?.groups.some(g => g.sessions.some(s =>
      s.points.some(p => p.waits === 'step' || p.waits === 'turn' || p.waits === 'prompt'))));
    deliveryTimer = setTimeout(() => {
      deliveryTimer = undefined;
      for (const e of lists.values()) if (pending(e)) void load(e);
    }, fast ? 900 : 2500);
  }

  function scheduleRetry(): void {
    clearTimeout(retryTimer);
    if (!shown) return;
    const retry = [...lists.values()].filter(e => e.source.online && e.retryAt && !e.loading && !e.unsupported);
    if (!retry.length) return;
    const next = Math.min(...retry.map(e => e.retryAt!));
    retryTimer = setTimeout(() => {
      for (const e of retry) if (lists.get(e.source.host) === e && e.retryAt! <= Date.now()) void load(e);
      scheduleRetry();
    }, Math.max(0, next - Date.now()));
  }

  function load(e: Listing, afterWrite = false): Promise<void> {
    if (!e.source.online || e.unsupported || (e.retryAt ?? 0) > Date.now()) return Promise.resolve();
    if (e.loading) { if (afterWrite) e.again = true; return e.loading; }
    const url = path(), host = e.source.host;
    e.loading = (async () => {
      do {
        e.again = false;
        const v = e.source.summary?.v ?? '';
        try {
          const got = (await call<TracksList>('GET', url, undefined, undefined, 12000, host)).data;
          if (lists.get(host) !== e || !e.source.online) return;
          if (!Array.isArray(got?.groups)) throw new ApiError(404, 'The grouped Tracks list is unavailable');
          if (e.again) continue;   // this reading may have started before the click
          e.data = got!;
          delete e.error;
          delete e.retryAt;
          delete e.retryDelay;
          e.seen = v;
          settleFeedback(e, got!);
        } catch (error) {
          if (lists.get(host) !== e || !e.source.online) return;
          e.error = errText(error);
          e.unsupported = error instanceof ApiError && error.status === 404;
          if (host && !e.unsupported) {
            e.retryDelay = Math.min(60_000, (e.retryDelay ?? 500) * 2);
            e.retryAt = Date.now() + e.retryDelay;
          }
          return;
        }
      } while (e.again);
    })().finally(() => {
      e.loading = undefined;
      if (shown && lists.get(host) === e) {
        draw();
        if (target.startsWith(host + ':')) revealTarget();
        scheduleDelivery();
        scheduleRetry();
      }
    });
    return e.loading;
  }

  function sync(fresh = false): void {
    if (!shown) return;
    const sources = deps.sources().filter(s => !sid || s.host === reference(sid, 'session').host);
    for (const [host] of lists) if (!sources.some(s => s.host === host)) lists.delete(host);
    for (const source of sources) {
      const old = lists.get(source.host);
      // A reconnection can be to a newer server with the grouped endpoint.
      const sameScope = old && scopeOf(old.source) === scopeOf(source);
      const e = old && old.source.online === source.online && (sameScope || old.unsupported) ? old : { source };
      lists.set(source.host, e);
      e.source = source;
      if (fresh || e.seen !== (source.summary?.v ?? '') || (!source.host && e.error)) void load(e);
    }
    draw();
    scheduleDelivery();
    scheduleRetry();
  }

  async function change(g: Group, key: string, run: () => Promise<void>, failure: string): Promise<void> {
    if (busy.has(key)) return;
    busy.add(key);
    draw();
    const entry = lists.get(g.host);
    try {
      await run();
      deps.changed(g.host);
    } catch (error) {
      deps.toast(`${failure}. ${errText(error)}`);
    } finally {
      if (shown && entry && lists.get(g.host) === entry) await load(entry, true);
      busy.delete(key);
      draw();
    }
  }

  function post(row: Row, op: Op, args: Record<string, string> = {}): Promise<void> {
    const { p, group: g } = row, key = rowKey(row);
    const failure = { answer: 'The answer was not saved', dismiss: 'Could not discard the point', settle: 'Could not update the task',
      reopen: 'Could not undo', later: 'Could not change when the point is shown' }[op];
    return change(g, key, async () => {
      const { data } = await call<TrackPoint>('POST', `/api/tracks/${op}`, { repo: g.repo, id: p.id, ...args }, undefined, 0, g.host);
      if (op === 'answer' || op === 'dismiss') forget(key);
      if (op === 'reopen') recent.delete(key);
      if (shown && (!sid || sessionRef(g) === sid) && (op === 'answer' || op === 'settle')) {
        const answers = op === 'answer' ? [...p.answers, { text: args.text ?? '', option: args.option ?? '', at: '' }] : p.answers;
        recent.set(key, { group: g, p: { ...p, ...data, state: 'answered', answers }, checking: true });
        if (op === 'settle' && selected === key) selected = '';
      }
      menu = '';
    }, failure);
  }

  function openCard(key: string, write = false): void {
    selected = selected === key && !write ? '' : key;
    menu = '';
    draw(true);
    if (write) field(`text:${key}`)?.focus();
  }

  function draftOf(row: Row): { box: HTMLTextAreaElement; option: string } {
    const { p } = row, key = rowKey(row);
    let d = drafts.get(key);
    if (!d) {
      const box = h('textarea', { rows: 3, maxlength: ANSWER_MAX, 'data-f': `text:${key}`, 'aria-label': 'Your answer',
        placeholder: p.options.length ? 'A note, or another answer' : 'Write an answer',
        oninput: () => {
          if (box.value.trim()) held.set(key, row); else held.delete(key);
          const go = field(`send:${key}`) as HTMLButtonElement | undefined;
          if (go) go.disabled = !box.value.trim() && !drafts.get(key)?.option;
        },
        oncompositionstart: () => { composing = true; },
        oncompositionend: () => { composing = false; setTimeout(() => draw()); },
        onkeydown: (ev: Event) => {
          if (isSend(ev as KeyboardEvent, 'doc')) { ev.preventDefault(); send(row); }
        } });
      d = { box, option: '' };
      drafts.set(key, d);
    }
    return d;
  }

  function send(row: Row): void {
    const key = rowKey(row), d = drafts.get(key);
    // The textarea can survive a refresh that changed what can be done with this point.
    if (!d || d.box.readOnly || (!d.box.value.trim() && !d.option)) return;
    const current = groups().flatMap(g => g.session.points.map(p => ({ p, group: g }))).find(r => rowKey(r) === key);
    if (current?.p.state === 'open' && !current.p.later && !unavailable(current.group.session)) {
      void post(current, 'answer', { text: d.box.value.trim(), option: d.option });
    }
  }

  const act = (key: string, label: string, run: () => void, attrs: Parameters<typeof h<'button'>>[1] = {}) =>
    h('button', { type: 'button', class: 'small', 'data-f': key, onclick: run, ...attrs }, label);

  function detail(row: Row, flat: boolean): HTMLElement {
    const { p, group: g } = row, key = rowKey(row), s = g.session;
    const box = h('div', { class: 'tk-body' }, h('p', { class: 'tk-text' }, showBidi(p.context)));
    if (p.meanwhile) box.append(h('p', { class: 'mut tk-text' }, `Meanwhile: ${showBidi(p.meanwhile)}`));
    if (flat) box.append(sessionHeader(g), ...sessionNotes(g));
    const drop = (label: string, field = 'drop') => act(`${field}:${key}`, label, () => void post(row, 'dismiss'), { class: 'link' });
    if (p.state === 'open' && p.by === 'scribe') box.append(h('p', { class: 'mut' }, 'Found in the text of a reply. ',
      drop(question(p) ? 'Not a question' : 'Not a task', 'scribe')));
    if (p.state !== 'open' || (question(p) && (p.later || unavailable(s)))) {
      if (p.answers.length) box.append(h('blockquote', { class: 'tk-text' }, showBidi(answerText(p))));
      if (held.has(key)) {
        const d = draftOf(row);
        d.box.readOnly = true;
        box.append(h('p', { class: 'pwarn' }, p.state === 'open' ? 'Your answer is still here.' :
          `The question was ${p.state === 'withdrawn' ? 'closed' : 'answered elsewhere'} while you were writing. Your text was not sent.`),
          d.box, h('div', { class: 'tk-acts' }, act(`forget:${key}`, 'Discard the text', () => { forget(key); draw(true); })));
      }
      return box;
    }
    if (!question(p)) return box;
    const d = draftOf(row);
    if (p.options.length) {
      box.append(h('div', { class: 'tk-opts', role: 'group', 'aria-label': 'Options' }, ...p.options.map(o =>
        h('button', { class: `tk-opt${d.option === o.id ? ' on' : ''}`, 'data-f': `opt:${key}:${o.id}`, 'aria-pressed': String(d.option === o.id),
          onclick: () => { d.option = d.option === o.id ? '' : o.id; draw(true); } },
        h('span', { class: 'mono mut' }, o.id), h('span', {}, showBidi(o.text),
          p.recommend === o.id ? h('small', { class: 'mut' }, 'The agent recommends it') : null)))));
    }
    d.box.readOnly = busy.has(key);
    box.append(d.box, h('div', { class: 'tk-acts' },
      h('button', { class: 'primary', 'data-f': `send:${key}`, disabled: !d.box.value.trim() && !d.option,
        'aria-disabled': String(busy.has(key)), onclick: () => send(row) }, 'Send the answer', h('kbd', {}, kbd('⌘⏎', 'Ctrl'))),
      p.by === 'scribe' ? null : drop('No longer needed')));
    return box;
  }

  function pointRow(row: Row, flat = false): HTMLElement {
    const { p, group: g } = row, key = rowKey(row), s = g.session;
    const action = (id: string, label: string, run: () => void) =>
      act(`${id}:${key}`, label, run, { 'aria-label': `${label} · ${p.title}`, 'aria-disabled': String(busy.has(key)) });
    const where = flat ? `, ${repoName(g)}, ${s.title}` : '';
    const delivery = () => h('span', { class: 'tk-delivery mut', role: 'status' }, recent.get(key)?.checking
      ? 'Checking delivery…' : answerState(p));
    if (p.settled) return h('article', { class: 'tk-row tk-settled', 'data-row': key, 'data-f': `row:${key}`, tabindex: '-1' },
      h('span', {}, `${p.settled === 'done' ? 'Done' : "Won't do"}: ${p.title}${where}`),
      recent.get(key)?.p.settled === p.settled && p.state === 'answered' && p.waits
        ? action('undo', 'Undo', () => void post(row, 'reopen', { how: p.settled! })) : null, delivery());

    const on = selected === key;
    const defer = () => { menu = menu === key ? '' : key; draw(true); if (menu) field(`tomorrow:${key}`)?.focus(); };
    const actions = p.state !== 'open' ? [] : p.later ? [action('back', 'Bring back', () => void post(row, 'later', { until: 'none' }))]
      : question(p) && unavailable(s) ? [action('drop', 'Discard', () => void post(row, 'dismiss'))]
      : [
        ...(question(p) ? [action('answer', 'Answer', () => openCard(key, true))]
          : [action('done', 'Done', () => void post(row, 'settle', { how: 'done' })),
            action('decline', "Won't do", () => void post(row, 'settle', { how: 'declined' }))]),
        act(`later:${key}`, 'Later', defer, { 'aria-expanded': String(menu === key), 'aria-label': `Later · ${p.title}` }),
      ];
    const rowEl = h('article', { class: `tk-row${blocks(p) ? ' block' : ''}`, 'data-row': key, onkeydown: (ev: Event) => {
      if ((ev as KeyboardEvent).key !== 'Escape' || menu !== key) return;
      ev.stopPropagation();
      defer();
      field(`later:${key}`)?.focus();
    } },
    h('button', { class: 'tk-q', 'data-f': `row:${key}`, 'aria-expanded': String(on), onclick: () => openCard(key) },
      question(p) ? h('span', { class: 'tk-kind question', 'aria-hidden': 'true' }, '?') : h('span', { class: 'tk-kind', 'aria-hidden': 'true' }),
      h('span', { class: 'tk-title' }, h('span', { class: 'tk-label' }, showBidi(p.title)),
        h('small', { class: 'mut' }, blocks(p) ? h('b', {}, 'The agent waits for it, ') : null, age(p.opened), where))),
    actions.length ? h('div', { class: 'tk-acts tk-row-acts' }, ...actions) : null,
    p.state === 'answered' || p.state === 'delivered' || answered(p) ? delivery() : null);
    if (menu === key) rowEl.append(h('div', { class: 'tk-later tk-acts', role: 'group', 'aria-label': 'Put off until' },
      action('tomorrow', 'Until tomorrow', () => void post(row, 'later', { until: tomorrow() })),
      action('hold', 'Until I bring it back', () => void post(row, 'later', { until: 'hold' }))));
    if (on) rowEl.append(detail(row, flat));
    return rowEl;
  }

  function sessionHeader(g: Group): HTMLElement {
    const s = g.session, key = groupKey(g), status = deps.status(s.state);
    const gone = unavailable(s);
    const word = s.moved ? 'Moved to another computer' : s.gone ? 'No longer in Piper'
      : status.live ? status.word.slice(0, 1).toUpperCase() + status.word.slice(1) : 'Not running';
    const resume = (label: string) => act(`resume:${key}`, label, () => void change(g, key, async () => {
      await api.resumeConversation(sessionRef(g));
    }, 'Could not resume the session'), { class: 'link', 'aria-disabled': String(busy.has(key)) });
    const count = s.points.filter(p => p.state === 'open').length;
    const cancel = () => { confirm = ''; draw(true); field(`discard:${key}`)?.focus(); };
    const discard = () => {
      if (confirm !== key) { confirm = key; draw(true); return; }
      void change(g, key, async () => {
        const { data } = await call<{ discarded: string[] }>('POST', '/api/tracks/discard', { repo: g.repo, session: s.session }, undefined, 0, g.host);
        for (const id of data?.discarded ?? []) forget(pointKey(g, id));
        confirm = '';
      }, 'Could not discard the points');
    };
    return h('header', { class: 'tk-session' }, h('span', { class: 'tk-session-name' },
      h('span', { class: `st ${gone ? 'gone' : status.live ? status.glyph : 'off'}`, 'aria-hidden': 'true' }), h('b', {}, showBidi(s.title))),
      h('span', { class: gone ? 'tk-gone' : 'mut' }, word), h('span', { class: 'grow' }),
      gone ? s.restorable && !s.moved ? resume('Restore session') : null
        : status.live ? act(`open:${key}`, 'Open conversation', () => deps.open(sessionRef(g)), { class: 'link' }) : resume('Resume'),
      gone && count ? act(`discard:${key}`, confirm === key ? `Discard ${count}` : 'Discard all', discard, { class: 'link tk-gone' }) : null,
      gone && count && confirm === key ? act(`cancel:${key}`, 'Cancel', cancel, { class: 'link' }) : null);
  }

  const workNote = (g: Group) => g.session.tracks.length
    ? h('p', { class: 'tk-note mut' }, `Work: ${g.session.tracks.map(t => t.title).join(', ')}`) : null;

  function sessionNotes(g: Group): HTMLElement[] {
    const s = g.session, notes: string[] = [];
    if (unavailable(s)) {
      notes.push("The agent is gone: Done and Won't do only close the task here.");
      if (!s.restorable && !s.moved) notes.push('Its conversation is no longer stored.');
    } else if (!deps.status(s.state).live) notes.push('The agent gets your answers when you resume the session.');
    return notes.map(text => h('p', { class: 'tk-note mut' }, showBidi(text)));
  }

  const repoName = (g: Group) => g.project + (g.host ? ` · ${lists.get(g.host)?.source.label ?? 'Server'}` : '');

  function searchNotice(e: Listing, s: TracksList['scribe']): HTMLElement | null {
    const { heading, text, buttons, lifted } = scribeWords(s, Date.now(), agoText(s.at));
    if (!text && !lifted) return null;
    const searchButton = ({ action, label, title }: SearchButton) => {
      const key = `search:${e.source.host}:${action.do}`;
      return act(key, label, async () => {
        if (busy.has(key)) return;
        busy.add(key);
        draw();
        try {
          const got = (await call<{ scribe?: TracksList['scribe'] }>('POST', '/api/tracks/search', action, undefined, 0, e.source.host)).data?.scribe;
          if (got && e.data) e.data = { ...e.data, scribe: got };
        } catch (error) {
          deps.toast(`Could not change the search. ${errText(error)}`);
        } finally {
          busy.delete(key);
          draw();
          if (shown) await load(e, true);
        }
      }, { title, 'aria-disabled': String(busy.has(key)) });
    };
    return h('section', { class: 'tk-search', 'aria-label': 'Search for unreported questions' },
      heading ? h('div', { class: 'tk-search-notice' }, h('h3', {}, heading), h('p', {}, showBidi(text)),
        buttons.length ? h('div', { class: 'tk-acts' }, ...buttons.map(searchButton)) : null)
        : text ? h('p', { class: 'mut' }, showBidi(text)) : null,
      lifted ? h('div', { class: 'tk-acts mut' }, h('p', {}, lifted),
        s.error === 'full' ? null : searchButton({ action: { do: 'rest' }, label: 'Rest again' })) : null);
  }

  function notices(): void {
    for (const e of lists.values()) {
      const { source: s, data: d } = e;
      const prefix = s.host ? s.label + ' · ' : '';
      const note = (text: string, warn = false) => h('p', { class: warn ? 'pwarn' : 'mut' }, showBidi(prefix + text));
      if (!s.online || e.error) {
        const why = !s.online ? 'Server unavailable.' : e.unsupported ? 'Tracks is unavailable on this server.' : 'Tracks could not be read.';
        listEl.append(s.host ? note(why) : note(`Tracks could not be read: ${e.error}`, true));
      }
      if (!s.online || (s.host && e.error)) continue;
      if (!d) { if (!e.error) listEl.append(note('Loading…')); continue; }
      if (d.settings_error) {
        const warning = prefix + 'The settings of Tracks cannot be read, so nothing is recorded or shown. ';
        listEl.append(h('p', { class: 'pwarn' }, showBidi(warning), s.host ? 'Open Settings › Tracks on that server and save them again.'
          : act('fix-settings', 'Open the settings', deps.openSettings, { class: 'link' }), s.host ? null : ' and save them again.'));
      }
      if (d.damaged) listEl.append(note(`${many(d.damaged, 'line')} of the log cannot be read and ${d.damaged === 1 ? 'was' : 'were'} left out.`, true));
      if (d.unreadable) listEl.append(note(`The log of ${many(d.unreadable, 'project')} cannot be read, so questions or tasks are missing here.`, true));
      if (!pane) {
        const search = searchNotice(e, d.scribe);
        if (search) listEl.append(s.host ? h('div', { class: 'tk-search' }, h('b', {}, showBidi(s.label)), search) : search);
      }
    }
  }

  function drawHead(all: Group[]): void {
    if (pane) return;
    const points = all.flatMap(g => g.session.points);
    const open = points.filter(p => p.state === 'open' && !p.later);
    const questions = open.filter(question).length, tasks = open.length - questions;
    const pressed = (key: string, label: string, on: boolean, run: () => void) =>
      act(key, label, () => { menu = ''; run(); draw(true); }, { 'aria-pressed': String(on), class: `small${on ? ' on' : ''}` });
    clear(head);
    const kind = (value: Filter, label: string) => pressed(`filter:${value}`, label, filter === value, () => {
      filter = value; deps.write(filterKey, value);
    });
    const order = (value: boolean, label: string) => pressed(value ? 'oldest' : 'by-session', label, oldest === value, () => {
      oldest = value; deps.write(orderKey, oldest ? 'oldest' : 'session');
    });
    head.append(h('h2', {}, 'Tracks'), h('div', { class: 'tk-seg', role: 'group', 'aria-label': 'Filter Tracks' },
      kind('all', `All ${open.length}`), kind('questions', `Questions ${questions}`), kind('tasks', `To do ${tasks}`)),
    h('span', { class: 'grow' }),
    pressed('later', `Later ${points.filter(p => p.later).length}`, later, () => { later = !later; }),
    h('div', { class: 'tk-seg', role: 'group', 'aria-label': 'Order Tracks' }, order(false, 'By session'), order(true, 'Oldest first')),
    ...(lists.has('') ? [act('settings', 'Settings', deps.openSettings, { class: 'ghost' })] : []));
  }

  function drawList(all: Group[]): void {
    notices();
    const inFilter = (p: TrackPoint) => filter === 'all' || (filter === 'questions') === question(p);
    const kept = (key: string) => recent.has(key) || held.has(key);
    const byRepo = new Map<string, { heading: string; sessions: HTMLElement[] }>();
    const rowList: Row[] = [];
    const history: Row[] = [];
    const workOnly: HTMLElement[] = [];

    for (const g of all) {
      const points = g.session.points.filter(inFilter);
      for (const p of points) if (answered(p) && !kept(pointKey(g, p.id))) history.push({ p, group: g });
      const current = points.filter(p => (!answered(p) && p.state !== 'delivered') || kept(pointKey(g, p.id)));
      const rows = orderPoints(current.filter(p => pane || !!p.later === later));
      const work = workNote(g);
      if (oldest) {
        for (const p of rows) rowList.push({ p, group: g });
        if (work && !rows.length && !later) workOnly.push(h('div', { class: 'tk-flat-work' },
          h('b', {}, `${repoName(g)}, ${g.session.title}`), work));
        continue;
      }
      if (!rows.length && (!work || later)) continue;
      const header = !pane || unavailable(g.session) || !deps.status(g.session.state).live ? sessionHeader(g) : null;
      const section = h('section', { class: 'tk-group' }, header, work);
      if (pane) {
        const group = (title: string, items: TrackPoint[]) =>
          items.length ? h('section', { class: 'tk-kind-group' }, h('h3', {}, title), ...items.map(p => pointRow({ p, group: g }))) : null;
        const deferred = rows.filter(p => p.later);
        for (const part of [group('Questions', rows.filter(p => !p.later && question(p))), group('To do', rows.filter(p => !p.later && !question(p))),
          group(`Later ${deferred.length}`, deferred)]) if (part) section.append(part);
      } else section.append(...rows.map(p => pointRow({ p, group: g })));
      section.append(...sessionNotes(g));
      const key = `${g.host}:${g.repo}`, repo = byRepo.get(key) ?? { heading: repoName(g), sessions: [] };
      repo.sessions.push(section);
      byRepo.set(key, repo);
    }
    if (rowList.length || workOnly.length) {
      rowList.sort((a, b) => byAge(a.p, b.p));
      const seen = new Set<string>();
      const sorted = rowList.map(row => {
        const card = pointRow(row, true), key = groupKey(row.group);
        if (!seen.has(key)) {
          seen.add(key);
          const work = workNote(row.group);
          if (work && !later) card.append(work);
        }
        return card;
      });
      listEl.append(h('section', { class: 'tk-group', 'aria-label': 'Oldest first' }, ...sorted, ...workOnly));
    }
    for (const r of byRepo.values()) {
      listEl.append(h('section', { class: 'tk-repo' }, pane ? null : h('h3', {}, showBidi(r.heading)), ...r.sessions));
    }
    const read = [...lists.values()].some(e => e.data && !e.error && !e.data.settings_error && !e.data.unreadable);
    if (!byRepo.size && !rowList.length && !workOnly.length && read) {
      listEl.append(h('p', { class: 'mut' }, later ? 'Nothing is put off.' : 'Nothing is open.'));
    }
    const total = [...lists.values()].reduce((n, e) => {
      if (!e.source.online || e.source.host && e.error || !e.data) return n;
      return n + (e.data.over_total ?? history.filter(row => row.group.host === e.source.host).length);
    }, 0);
    if (history.length && !later) {
      listEl.append(act('answered', showAnswered ? 'Hide answered' : `Show ${total} answered`, () => { showAnswered = !showAnswered; draw(true); },
        { class: 'pill tk-more', 'aria-expanded': String(showAnswered) }));
      if (showAnswered) {
        history.sort((a, b) => time(b.p.changed) - time(a.p.changed));
        listEl.append(h('ul', { class: 'tk-over' }, ...history.map(({ p, group: g }) => h('li', {},
          h('b', {}, showBidi(p.title)), h('span', { class: 'mut' }, `${repoName(g)}, ${g.session.title}`),
          h('span', { class: 'tk-text' }, showBidi(answerText(p))), age(p.changed)))));
      }
    }
  }

  function draw(force = false): void {
    if (!shown || (composing && !force)) return;
    const all = groups();
    const sig = JSON.stringify([all, [...lists.values()].map(e => [e.source.host, e.source.label, e.source.online, e.data?.scribe, e.error, e.unsupported,
      e.data?.damaged, e.data?.unreadable, e.data?.settings_error, e.data?.over_total, e.data?.scribe.at && agoText(e.data.scribe.at)]),
    filter, oldest, later, showAnswered, selected, menu, confirm, [...busy], [...recent.keys()], [...held.keys()]]);
    if (force || drawn !== sig) {
      drawn = sig;
      const at = document.activeElement;
      const focused = at instanceof HTMLElement && el.contains(at) ? at.dataset.f : '';
      const row = focused && at instanceof HTMLElement ? at.closest<HTMLElement>('[data-row]')?.dataset.row : '';
      const old = row ? [...listEl.querySelectorAll<HTMLElement>('[data-row]')].map(e => e.dataset.row!) : [];
      const caret = focused && at instanceof HTMLTextAreaElement
        ? [at.selectionStart, at.selectionEnd, at.selectionDirection, at.scrollTop] as const : null;
      const top = listEl.scrollTop;
      clear(listEl);
      drawHead(all);
      drawList(all);
      listEl.scrollTop = top;
      if (focused) {
        const nextRow = row ? [row, ...old.slice(old.indexOf(row) + 1), ...old.slice(0, old.indexOf(row)).reverse()]
          .map(k => field(`undo:${k}`) ?? field(`row:${k}`)).find(Boolean) : undefined;
        const same = field(focused), prefix = focused.slice(0, focused.lastIndexOf(':') + 1);
        const search = focused.startsWith('search:')
          ? [...el.querySelectorAll<HTMLElement>('[data-f]')].find(e => e.dataset.f?.startsWith(prefix)) : undefined;
        const next = same ?? nextRow ?? search ?? listEl;
        next.focus({ preventScroll: true });
        if (!same && nextRow) next.scrollIntoView({ block: 'nearest' });
        if (caret && next instanceof HTMLTextAreaElement) { next.setSelectionRange(caret[0], caret[1], caret[2]); next.scrollTop = caret[3]; }
      }
    }
    for (const t of el.querySelectorAll<HTMLElement>('time[data-at]')) t.textContent = showBidi(ago(Number(t.dataset.at)));
  }

  const findRow = (key: string) => {
    for (const g of groups()) for (const p of g.session.points) if (rowKey({ p, group: g }) === key) return { p, group: g };
    return undefined;
  };

  function revealTarget(): void {
    if (!target) return;
    const e = lists.get(target.split(':')[0]!);
    if (!e?.data || e.loading || e.error || !e.source.online) return;
    const key = target, row = findRow(key);
    target = '';
    if (!row || row.p.state === 'resolved' || row.p.state === 'delivered') { deps.toast('The point is no longer open'); return; }
    filter = 'all';
    later = !!row.p.later;
    selected = key;
    draw(true);
    const f = field(`row:${key}`) ?? field(`undo:${key}`);
    f?.scrollIntoView({ block: 'nearest' });
    f?.focus({ preventScroll: true });
  }

  const trackKey = (value: string) => {
    const ref = reference(value, 'action');
    return `${ref.host}:${ref.raw}`;
  };

  return {
    el,
    show(to?: string): void {
      const fresh = !shown;
      shown = true;
      if (to !== undefined) {
        selected = '';
        target = to ? trackKey(to) : '';
      }
      sync(fresh);
      revealTarget();
    },
    showSession(id: string): void {
      if (shown && sid === id) { sync(); return; }
      if (sid !== id) { lists.clear(); recent.clear(); menu = confirm = ''; listEl.scrollTop = 0; }
      sid = id;
      shown = true;
      sync(true);
    },
    hide(): void {
      if (!shown) return;
      shown = false;
      recent.clear();
      target = menu = confirm = '';
      composing = false;
      clearTimeout(deliveryTimer);
      deliveryTimer = undefined;
      clearTimeout(retryTimer);
    },
    sync,
    count: () => deps.sources().reduce((n, s) => n + (s.online ? s.summary?.open ?? 0 : 0), 0),
    async settle(to: string, how: How): Promise<void> {
      const key = trackKey(to), entry = lists.get(reference(to, 'action').host);
      if (entry?.loading) await entry.loading;
      const row = findRow(key);
      if (row?.p.state === 'open' && !row.p.later) await post(row, 'settle', { how });
    },
  };
}
