// W15: one "Start work" dialog for "what do I work on" (IntelliJ's New Project / Get from VCS): the kinds
// on the left (New session · From an issue · Resume conversation, ⌥1-3), the form on the right, one
// fixed size. Pure helpers here (node --test); main.ts startWork() builds the dialog.

import { baseProjectRef, rawProjectKey } from './environment.js';
import type { Agent, ProjectSessionDefaults, StartOpts } from './types.js';

export type WorkKind = 'new' | 'issue' | 'resume';

/** A dialog's unsaved drafts: switching/filtering projects never writes or loses another draft. */
export function startOptionsDrafts(saved: Record<string, ProjectSessionDefaults>, fallback: (keyof StartOpts)[]) {
  const drafts = new Map<string, { agent: Agent; opts: StartOpts; remember: boolean }>();
  return (project: string) => {
    const base = baseProjectRef(project);
    let draft = drafts.get(base);
    if (!draft) {
      const pref = saved[base];
      draft = { agent: pref?.agent ?? 'claude',
        opts: Object.fromEntries((pref?.opts ?? fallback).map((k) => [k, true])), remember: true };
      drafts.set(base, draft);
    }
    return draft;
  };
}

export interface WorkKindDef {
  id: WorkKind;
  label: string;
  sub: string;
  icon: string;
}

/** Only an untouched new draft may default to the sole installed agent. Never replace a user's choice. */
export function availableAgent(agent: Agent, available: Partial<Record<Agent, boolean>> | null | undefined, preferred: boolean, saved?: Agent): Agent {
  if (!preferred && saved) return saved;
  const other = agent === 'claude' ? 'codex' : 'claude';
  return !preferred && available?.[agent] === false && available?.[other] === true ? other : agent;
}

/** The work kinds; issue selection follows the GitLab/GitHub modules. */
export function workKinds(gitlab: boolean, github = false): WorkKindDef[] {
  const label = gitlab && github ? 'From an issue' : `From a ${gitlab ? 'GitLab' : 'GitHub'} issue`;
  return [
    { id: 'new', label: 'New session', sub: 'a project and a task', icon: '+' },
    ...(gitlab || github ? [{ id: 'issue' as const, label, sub: 'the task links the issue', icon: '#' }] : []),
    { id: 'resume', label: 'Resume conversation', sub: 'go on where it stopped', icon: '↺' },
  ];
}

/** ⌥1-3 (Alt off a Mac) → the index of the kind; by e.code, since ⌥digit types a character on a Mac */
export function kindKey(e: { altKey: boolean; metaKey: boolean; ctrlKey: boolean; shiftKey: boolean; code?: string }): number | null {
  if (!e.altKey || e.metaKey || e.ctrlKey || e.shiftKey) return null;
  const m = /^Digit([1-3])$/.exec(e.code ?? '');
  return m ? Number(m[1]) - 1 : null;
}

/** 9.54: the Options summary while an image rebuild is pending ('' = none) */
export function rebuildSummary(pending: boolean): string {
  return pending ? 'image rebuild at this start ⚠' : '';
}

/** F02: the folded Options line in the foot - every option that is on, or "sandbox default"; the agent has
 *  its own segment beside the project search. Any option on weakens the sandbox: a warning (amber, ⚠). */
export function optsSummary(picked: string[], labels: Record<string, string>): { text: string; risky: boolean } {
  const on = picked.map((k) => labels[k] ?? k);
  return { text: on.length ? on.join(' · ') : 'sandbox default', risky: on.length > 0 };
}

/** F02: an issue or merge request URL pasted as the task (Orca's paste-a-link). GitLab on any host
 *  (`…/-/issues/N`, `…/-/merge_requests/N`), GitHub (`/issues/N`, `/pull/N`) only with the github module;
 *  anything else - or a URL inside more text - stays plain task text. */
export interface ForgeRef { forge: 'gitlab' | 'github'; host: string; path: string; kind: 'issue' | 'mr'; iid: number }
export function parseForgeUrl(text: string, github: boolean): ForgeRef | null {
  const t = text.trim();
  const gl = /^https?:\/\/([^/\s]+)\/([^\s]+?)\/-\/(issues|work_items|merge_requests)\/(\d+)(?:[/?#]\S*)?$/.exec(t);
  if (gl) return { forge: 'gitlab', host: gl[1]!, path: gl[2]!, kind: gl[3] === 'merge_requests' ? 'mr' : 'issue', iid: Number(gl[4]) };
  const gh = github ? /^https?:\/\/github\.com\/([^/\s]+\/[^/\s]+)\/(issues|pull)\/(\d+)(?:[/?#]\S*)?$/.exec(t) : null;
  if (gh) return { forge: 'github', host: 'github.com', path: gh[1]!, kind: gh[2] === 'issues' ? 'issue' : 'mr', iid: Number(gh[3]) };
  return null;
}

/** F02: the Piper project a pasted URL belongs to - its GitLab path (or `gh:owner/repo`) in projects.json,
 *  an issue of its issue project (`issues`), else the one project whose last name segment is the repository's;
 *  '' when none or ambiguous */
export function projectForRef(ref: ForgeRef, projects: { key: string; gitlab?: string[]; issues?: string[] }[]): string {
  const want = ref.forge === 'github' ? 'gh:' + ref.path : ref.path;
  const same = (g: string) => g.toLowerCase() === want.toLowerCase();
  const linked = projects.filter((p) => (p.gitlab ?? []).some(same));
  if (linked.length === 1) return linked[0]!.key;
  const tracked = ref.kind === 'issue' && ref.forge === 'gitlab' && !linked.length ? projects.filter((p) => (p.issues ?? []).some(same)) : [];
  if (tracked.length === 1) return tracked[0]!.key;
  const repo = (ref.path.split('/').pop() ?? '').toLowerCase();
  const named = projects.filter((p) => (rawProjectKey(p.key).split('/').pop() ?? '').toLowerCase() === repo);
  return named.length === 1 ? named[0]!.key : '';
}

/** F02: the project a pasted URL switches the dialog to - '' to stay. A project the human picked by hand in
 *  the dialog stays (an old checkout may work on issues kept in its successor's repository); a preselected
 *  one follows the URL. */
export function refSwitch(ref: ForgeRef, projects: { key: string; gitlab?: string[]; issues?: string[] }[], chosen: string, picked: boolean): string {
  if (chosen && picked) return '';
  const found = projectForRef(ref, projects);
  return found !== chosen ? found : '';
}

/** F02: the chip under the task - "#412 title" (or "!7" for a merge request), the title once it is known */
export function refChip(ref: ForgeRef, title = ''): string {
  return `${ref.kind === 'mr' ? '!' : '#'}${ref.iid}${title ? ' ' + title : ''}`;
}

/** F02: the directory every project lives under (their longest common parent) - the list shows paths below it */
export function projectsRoot(paths: string[]): string {
  if (!paths.length) return '';
  const split = paths.map((p) => p.replace(/\/+$/, '').split('/'));
  const out: string[] = [];
  for (let i = 0; ; i++) {
    const seg = split[0]![i];
    // never the path itself: a single project still shows its parent
    if (seg === undefined || split.some((s) => s[i] !== seg || i >= s.length - 1)) break;
    out.push(seg);
  }
  return out.join('/');
}

/** Keep the full project key so equally named repositories remain distinguishable. */
export function projectRow(key: string, path: string, root: string): { name: string; dir: string } {
  const name = rawProjectKey(key);
  const rel = root && path.startsWith(root + '/') ? path.slice(root.length + 1) : path;
  const dir = rel.split('/').slice(0, -1).join('/');
  return { name, dir };
}

/** New project accepts normal Git URLs, never credentials in the address field. */
export function projectSourceIssue(raw: string): { message: string; credentials: boolean } {
  const value = raw.trim();
  const bad = { message: 'Use an HTTPS or SSH repository URL.', credentials: false };
  const secret = { message: 'The URL contains a password or token. Remove it; Git uses your saved credentials or SSH key.', credentials: true };
  if (!value || /[\x00-\x20]/.test(value)) return bad;
  if (/^(?:[A-Za-z0-9_.-]+@)?[A-Za-z0-9][A-Za-z0-9.-]*:[A-Za-z0-9_./~-]+$/.test(value) && !value.includes('://')) return { message: '', credentials: false };
  try {
    const url = new URL(value);
    if (url.password || /^[^/]+:\/\/[^/?#]*:[^/?#]*@/.test(value) || url.search || url.hash || url.username && (url.protocol !== 'ssh:' || !/^[A-Za-z0-9_.-]+$/.test(url.username))) return secret;
    if (!['https:', 'ssh:'].includes(url.protocol) || !url.hostname || url.pathname === '/') return bad;
    return { message: '', credentials: false };
  } catch { return bad; }
}

/** An explicit action removes credentials; blur masking never changes the retained input. */
export function cleanProjectSource(raw: string): string {
  try {
    const url = new URL(raw.trim());
    url.username = ''; url.password = ''; url.search = ''; url.hash = '';
    return url.toString();
  } catch { return ''; }
}

export function maskedProjectSource(raw: string): string {
  try {
    const url = new URL(raw.trim());
    const hadUser = !!(url.username || url.password), hadQuery = !!(url.search || url.hash);
    const clean = cleanProjectSource(raw);
    return clean.replace('://', hadUser ? '://••••@' : '://') + (hadQuery ? '?••••' : '');
  } catch { return '••••'; }
}

/** Suggest from the host's own project parent; never overwrite a manually edited location. */
export function projectLocation(root: string, source: string): string {
  if (!root) return '';
  let name = source.trim().replace(/[?#].*$/, '').replace(/\/+$/, '').split(/[/:]/).pop() ?? '';
  try { name = decodeURIComponent(name); } catch { name = ''; }
  name = name.replace(/\.git$/i, '').replace(/[^\p{L}\p{N}_.-]+/gu, '-').replace(/^[._-]+/, '');
  return root.replace(/\/$/, '') + '/' + (name || 'new-project');
}


/** Browse selects a parent, retaining an explicitly typed project leaf. */
export function projectLocationParent(location: string, fallback = ''): string {
  const path = location.trim().replace(/\/+$/, '');
  if (!path.startsWith('/')) return fallback;
  return path.slice(0, path.lastIndexOf('/')) || '/';
}
export function pickedProjectLocation(current: string, parent: string, source: string, manual: boolean): string {
  const root = parent.replace(/\/+$/, '');
  if (!manual) return projectLocation(root || '/', source);
  const leaf = current.trim().replace(/\/+$/, '').split('/').pop() || 'new-project';
  return root + '/' + leaf;
}

/** An unmapped checkout is a normal empty state; login, network and server failures remain errors. */
export function missingIssueTracker(status: number, message: string): boolean {
  return status === 400 && /no (?:GitLab project(?: and no GitHub repository)?|GitHub repository) is mapped/i.test(message);
}

/** 9.145: the default New worktree name - the task's first line (an attached issue's "#iid title"), folded to
 *  ascii, its first five words (the number counts), up to 40 characters; nothing to go by = session-MMDD-HHMM.
 *  `taken` (an existing worktree or feat/ branch) adds -2, -3 … */
export function worktreeSuggestion(source: string, taken: (name: string) => boolean, now = new Date()): string {
  const line = (source.split('\n').find((l) => l.trim()) ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const num = /^\s*[#!](\d+)\b/.exec(line)?.[1];
  const words = line.replace(/^\s*[#!]\d+\b/, '').split(/[^a-z0-9]+/).filter(Boolean);
  let base = [num, ...words].filter(Boolean).slice(0, 5).join('-');
  if (base.length > 40) {   // at a word boundary unless that leaves too little of one long word
    const at = base.slice(0, 41).lastIndexOf('-');
    base = (at >= 20 ? base.slice(0, at) : base.slice(0, 40)).replace(/-+$/, '');
  }
  const pad = (n: number) => String(n).padStart(2, '0');
  if (!base) base = `session-${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`;
  let name = base;
  for (let i = 2; taken(name); i++) name = `${base}-${i}`;
  return name;
}

/** 9.146: what Start session is doing - the New worktree add, then the start itself. */
export type LaunchPhase = { kind: 'worktree'; name: string; from: string } | { kind: 'start' };

export function launchPhaseText(phase: LaunchPhase, seconds: number): string {
  const s = Math.floor(seconds);
  const took = s >= 2 ? ` ${s} s` : '';
  return phase.kind === 'worktree'
    ? `Creating worktree ${phase.name} from ${phase.from}…${took}`
    : `Starting the session…${took}`;
}

/** A closed launcher must never turn a completed checkout preparation into a new session. */
export async function preparedStart<T>(preparation: Promise<T>, current: () => boolean,
  launch: (prepared: T) => Promise<boolean>): Promise<boolean> {
  const prepared = await preparation;
  return current() ? launch(prepared) : false;
}

/** Read every image from a paste without intercepting ordinary text paste. */
export function clipboardImages(data: Pick<DataTransfer, 'items' | 'files'> | null): File[] {
  const files = [...(data?.items ?? [])].filter(item => item.type.startsWith('image/'))
    .map(item => item.getAsFile()).filter((file): file is File => !!file);
  return files.length ? files : [...(data?.files ?? [])].filter(file => file.type.startsWith('image/'));
}

export function initialImagesError(files: readonly Blob[]): string {
  if (files.length > 8) return 'up to 8 images.';
  if (files.some(file => !['image/png', 'image/jpeg', 'image/gif', 'image/webp'].includes(file.type))) return 'use PNG, JPEG, GIF or WebP images.';
  if (files.some(file => !file.size)) return 'the image is empty.';
  if (files.reduce((sum, file) => sum + file.size, 0) > 10 * 1024 * 1024) return 'the image would take the total over 10 MB.';
  return '';
}

/** One bounded request starts the session only after all attachments can be decoded. */
export async function encodeInitialImages(files: readonly Blob[]): Promise<import('./types.js').InitialImage[]> {
  const error = initialImagesError(files);
  if (error) throw new Error(error);
  return Promise.all(files.map(async file => {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = '';
    for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
    return { type: file.type, data: btoa(binary) };
  }));
}
