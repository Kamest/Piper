/** Explicit host identity. UI keys carry their owner through callbacks, caches and drafts.
 * Nothing in this module routes from the current selection or the browser URL. */
import type { Pending, Session, State } from './types.js';
import type { FeedAction, Subject } from './feed.js';

export type RefKind = 'session' | 'project' | 'pending' | 'conversation' | 'http' | 'result' | 'action' | 'terminal';
export interface Host { id: string; label: string; host: string; project_path: string; mode: 'service' | 'ssh'; env_files?: boolean | undefined }
export interface HostSnapshot { host: Host; snapshot?: State; etag: string; online: boolean; attemptedAt?: number; checkedAt: number; error: string; capabilities?: { transfer?: boolean }; capabilitiesCheckedAt?: number }
export const hosts = new Map<string, HostSnapshot>();
const PREFIX = 'piper-ref:';
export function scoped(host: string, kind: RefKind, raw: string): string {
  if (!raw) return raw;
  if (raw.startsWith(PREFIX)) throw new Error('Reserved Piper reference in server data');
  return host ? PREFIX + host + ':' + kind + ':' + encodeURIComponent(raw) : raw;
}
export function reference(value: string, expected?: RefKind): { host: string; kind?: RefKind; raw: string } {
  if (!value.startsWith(PREFIX)) return { host: '', raw: value };
  const match = /^piper-ref:([A-Za-z0-9][A-Za-z0-9_-]{0,39}):(session|project|pending|conversation|http|result|action|terminal):(.+)$/.exec(value);
  if (!match || expected && match[2] !== expected) throw new Error('Invalid Piper reference');
  let raw: string;
  try { raw = decodeURIComponent(match[3]!); } catch { throw new Error('Invalid Piper reference encoding'); }
  if (!raw || raw.startsWith(PREFIX)) throw new Error('Invalid nested Piper reference');
  return { host: match[1]!, kind: match[2] as RefKind, raw };
}
/** Deep links may carry an explicit scoped ID or a raw ID in the emitting session's host. */
export function linkedSessionRef(id: string, host = '', source = ''): string {
  if (!id) return '';
  const ref = reference(id, 'session');
  if (ref.host) {
    if (host && ref.host !== host) throw new Error('Conflicting session link hosts');
    return id;
  }
  return scoped(host || (source ? refHost(source) : ''), 'session', id);
}
export const refHost = (value: string): string => reference(value).host;
export const rawProjectKey = (value: string): string => reference(value, 'project').raw;
export const baseProjectRef = (value: string): string => { const r = reference(value, 'project'); return scoped(r.host, 'project', r.raw.split('@')[0] ?? ''); };
export const projectName = (value: string): string => rawProjectKey(value).split('/').pop() || rawProjectKey(value);
export function hostName(value: string): string { const id = refHost(value); return id ? hosts.get(id)?.host.label ?? 'Server' : 'This computer'; }
export function hostState(value: string): State | undefined { return hosts.get(refHost(value))?.snapshot; }
export function sshOnly(value: string): boolean { return hosts.get(refHost(value))?.host.mode === 'ssh'; }
export function hostOffline(value: string): boolean { const id = refHost(value); return !!id && hosts.get(id)?.online !== true; }
/** Loopback OAuth callbacks require the browser on the HTTP execution computer. Device flow works across hosts. */
export function signinBrowserError(pending: Pending, mobile: boolean): string {
  return pending.payload?.grant === 'Authorization Code' && (mobile || !!refHost(pending.id) && !pending.local_provider)
    ? 'Authorization Code requires a browser on the computer running HTTP. Use Device Authorization here, or sign in from that computer’s desktop GUI.' : '';
}

/** Kept for old deep links only; it never influences HTTP or websocket routing. */
export function environmentId(search = globalThis.location?.search ?? ''): string {
  const value = new URLSearchParams(search).get('environment') ?? '';
  return /^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$/.test(value) && value !== 'local' ? value : '';
}
export const machineKey = (key: string): string => key;
/** 9.173: the desktop app's extra windows load `?window=2..99`; window 1 is the main window and every browser tab */
export function windowSlot(search = globalThis.location?.search ?? ''): number {
  const value = new URLSearchParams(search).get('window') ?? '';
  return /^(?:[2-9]|[1-9]\d)$/.test(value) ? Number(value) : 1;
}
/** What one window shows (its session, layout, grid and the per-session grids) is its own; the rest stays shared */
const WINDOW_KEYS = new Set(['piper.last', 'piper.layout', 'piper.grid', 'piper.gridlayout', 'piper.gridfr2', 'piper.gridfr', 'piper.session-workspaces']);
/** The storage key of `key` for window `slot`: unchanged in window 1, `key@slot` for a view key in another one */
export function windowKey(key: string, slot = windowSlot()): string {
  return slot > 1 && WINDOW_KEYS.has(key) ? key + '@' + slot : key;
}
/** The stored workspace tab order: valid slots 1–99 in the user's order, each once; anything else gives [1] */
export function workspaceOrder(value: unknown): number[] {
  const slots = Array.isArray(value) ? value.filter((n): n is number => Number.isInteger(n) && n >= 1 && n <= 99) : [];
  return slots.length ? [...new Set(slots)] : [1];
}
/** `order` with `slot` moved before `before` (to the end when `before` is absent or not in the order) */
export function moveWorkspace(order: number[], slot: number, before?: number): number[] {
  if (slot === before || !order.includes(slot)) return [...order];
  const rest = order.filter(n => n !== slot), at = before === undefined ? -1 : rest.indexOf(before);
  rest.splice(at < 0 ? rest.length : at, 0, slot);
  return rest;
}
/** Overview: the sessions another workspace tab shows, each with that tab's place (1-based) in `order`; the first tab wins.
 *  `shows(slot)` = the session ids a workspace shows (its active session, its grid). One tab alone: nothing to tell. */
export function shownElsewhere(order: number[], current: number, shows: (slot: number) => string[]): Map<string, number> {
  const out = new Map<string, number>();
  if (order.length < 2) return out;
  order.forEach((slot, i) => { if (slot !== current) for (const id of shows(slot)) if (id && !out.has(id)) out.set(id, i + 1); });
  return out;
}
export const WORKSPACE_NAME_MAX = 60;
/** The stored workspace names {slot: name}: trimmed, single-line, at most WORKSPACE_NAME_MAX characters, empty ones dropped */
export function workspaceNames(value: unknown): Map<number, string> {
  const names = new Map<number, string>();
  if (!value || typeof value !== 'object' || Array.isArray(value)) return names;
  for (const [key, name] of Object.entries(value as Record<string, unknown>)) {
    const slot = Number(key), clean = typeof name === 'string' ? workspaceName(name) : '';
    if (/^[1-9]\d?$/.test(key) && clean) names.set(slot, clean);
  }
  return names;
}
export const workspaceName = (name: string): string => name.replace(/\s+/g, ' ').trim().slice(0, WORKSPACE_NAME_MAX).trim();
export const machineStorage =<T extends Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>>(storage: T): T => storage;
export function terminalQuery(id: string): string { const host = refHost(id); return host ? '?environment=' + encodeURIComponent(host) : ''; }

function field(row: Record<string, unknown>, key: string, host: string, kind: RefKind): void {
  if (typeof row[key] === 'string' && row[key]) row[key] = scoped(host, kind, row[key] as string);
}
export function scopeSession(host: string, value: Session): Session {
  const row = structuredClone(value);
  row.id = scoped(host, 'session', row.id); row.project = scoped(host, 'project', row.project);
  if (row.parent) row.parent = scoped(host, 'session', row.parent);
  if (row.switched_from) row.switched_from.session = scoped(host, 'session', row.switched_from.session);
  return row;
}
function scopePending(host: string, value: Pending): Pending {
  const row = structuredClone(value); row.id = scoped(host, 'pending', row.id); row.session = scoped(host, 'session', row.session);
  // Notebook provider payloads belong to the notebook. Only the requesting session/decision is remote.
  if (row.payload && !value.id.startsWith('local-')) {
    field(row.payload, 'project', host, 'project'); field(row.payload, 'session', host, 'session');
  }
  return row;
}
function scopeSubject(host: string, value: Subject): Subject {
  const row = { ...value };
  if (row.session) row.session = scoped(host, 'session', row.session);
  if (row.project) row.project = scoped(host, 'project', row.project);
  if (row.type === 'session') row.key = scoped(host, 'session', row.key);
  if (row.type === 'confirm') row.key = scoped(host, 'pending', row.key);
  if (row.type !== 'session' && row.type !== 'confirm') row.key = scoped(host, 'action', row.key);
  return row;
}
export function scopeAction(host: string, value: FeedAction): FeedAction {
  const row = structuredClone(value); row.key = scoped(host, 'action', row.key); row.subject = scopeSubject(host, row.subject);
  if (row.project) row.project = scoped(host, 'project', row.project);
  for (const op of row.actions) {
    const args = op.args;
    if (typeof args.session === 'string') args.session = scoped(host, 'session', args.session);
    if (typeof args.project === 'string') args.project = scoped(host, 'project', args.project);
    if (typeof args.id === 'string' && ['open', 'reply', 'decide'].includes(op.op)) args.id = scoped(host, op.op === 'decide' ? 'pending' : 'session', args.id);
  }
  return row;
}
export function scopeState(host: string, value: State): State {
  const row = structuredClone(value);
  row.sessions = value.sessions.map(s => scopeSession(host, s));
  row.projects = value.projects.map(p => ({ ...p, key: scoped(host, 'project', p.key) }));
  row.pending = value.pending.map(p => scopePending(host, p));
  if (value.pending_gone) row.pending_gone = value.pending_gone.map(p => ({ ...p, id: scoped(host, 'pending', p.id), session: scoped(host, 'session', p.session) }));
  if (row.project_session_defaults) row.project_session_defaults = Object.fromEntries(Object.entries(row.project_session_defaults).map(([k, v]) => [scoped(host, 'project', k), v]));
  if (row.queue) row.queue.actions = row.queue.actions.map(a => scopeAction(host, a));
  if (row.host_terms?.items) row.host_terms.items = row.host_terms.items.map(t => ({ ...t, id: scoped(host, 'terminal', t.id), project: scoped(host, 'project', t.project), ...(t.session ? { session: scoped(host, 'session', t.session) } : {}) }));
  return row;
}
/** Only collections with explicit ownership are projected; visual settings and control plane stay local. */
export function projectHosts(local: State): State {
  const owners = [...hosts.values()].filter(h => h.host.id && h.snapshot);
  const snapshots = owners.map(h => h.snapshot!);
  return { ...local,
    sessions: [...local.sessions, ...snapshots.flatMap(s => s.sessions)],
    projects: [...local.projects, ...snapshots.flatMap(s => s.projects)],
    pending: [...local.pending, ...snapshots.flatMap(s => s.pending)],
    pending_gone: [...local.pending_gone ?? [], ...snapshots.flatMap(s => s.pending_gone ?? [])],
    project_session_defaults: Object.assign({}, local.project_session_defaults, ...snapshots.map(s => s.project_session_defaults ?? {})),
    queue: { ...local.queue, actions: [...local.queue?.actions ?? [], ...owners.flatMap(h => (h.snapshot?.queue?.actions ?? []).filter(a =>
      a.source === 'track' ? h.online && a.subject.type === 'track' && a.subject.key :
        a.subject.session || ['session', 'confirm'].includes(a.subject.type)))] },
  };
}

export interface RoutedRequest { path: string; body: unknown; host: string }
/** Endpoint manifest: identity fields only. SQL, file text, task, params and connection names are opaque. */
export function routeRequest(path: string, body?: unknown, explicitHost?: string): RoutedRequest {
  const url = new URL(path, 'http://piper.invalid');
  const target = new Set<string>();
  if (explicitHost !== undefined) target.add(explicitHost);
  const use = (value: string, kind: RefKind): string => {
    if (!value) return value;
    const ref = reference(value, kind === 'action' && url.pathname === '/api/feed/mute' ? undefined : kind);
    if (kind === 'action' && url.pathname === '/api/feed/mute' && ref.kind && !['action','session','pending','project'].includes(ref.kind)) throw new Error('Invalid mute reference');
    target.add(ref.host); return ref.raw;
  };
  let pathname = url.pathname;
  const sessionPath = /^\/api\/(sessions|conversations|host-terminals)\/([^/]+)(.*)$/.exec(pathname);
  if (sessionPath && pathname !== '/api/conversations/search') {
    const kind = sessionPath[1] === 'conversations' ? 'conversation' : sessionPath[1] === 'host-terminals' ? 'terminal' : 'session';
    const value = decodeURIComponent(sessionPath[2]!);
    // Piper's conversation endpoints also accept session IDs for resume/continue.
    const actual = reference(value).kind;
    const raw = use(value, kind === 'conversation' && actual === 'session' ? 'session' : kind);
    pathname = '/api/' + sessionPath[1] + '/' + encodeURIComponent(raw) + sessionPath[3];
  }
  const pendingPath = /^\/api\/pending\/([^/]+)$/.exec(pathname);
  if (pendingPath) pathname = '/api/pending/' + encodeURIComponent(use(decodeURIComponent(pendingPath[1]!), 'pending'));
  const authPath = /^\/api\/http\/auth\/([^/]+)\/(open|closed)$/.exec(pathname);
  if (authPath) pathname = '/api/http/auth/' + encodeURIComponent(use(decodeURIComponent(authPath[1]!), 'pending')) + '/' + authPath[2];
  const projectEndpoint = /^\/api\/(fs\/|git\/|db\/|http\/|stack(?:\/|$)|gitlab\/|projects\/|conversations(?:$|\/))/.test(pathname) || pathname === '/api/sessions';
  const sessionEndpoint = projectEndpoint || /^\/api\/(audit|hold|interrupted|timesheet\/focus|feed(?:\/|$))/.test(pathname);
  const kinds: Record<string, RefKind> = {};
  if (projectEndpoint) kinds.project = 'project';
  if (sessionEndpoint) kinds.session = 'session';
  if (pathname === '/api/host-terminals') { kinds.project = 'project'; kinds.session = 'session'; }
  if (pathname === '/api/http/run' || pathname === '/api/http/share') kinds.id = 'http';
  if (pathname === '/api/db/fetch') kinds.result_id = 'result';
  if (pathname === '/api/db/cancel') kinds.owner = 'session';
  if (pathname === '/api/feed/dismiss' || pathname === '/api/feed/mute') kinds.key = 'action';
  for (const [key, kind] of Object.entries(kinds)) if (url.searchParams.has(key) && !(key === 'owner' && url.searchParams.get(key) === 'gui')) url.searchParams.set(key, use(url.searchParams.get(key)!, kind));
  let data = body;
  if (body && typeof body === 'object' && !Array.isArray(body)) {
    const input = body as Record<string, unknown>;
    const next = { ...input };
    for (const [key, kind] of Object.entries(kinds)) if (typeof next[key] === 'string' && !(key === 'owner' && next[key] === 'gui')) next[key] = use(next[key] as string, kind);
    // Unknown scoped identity fields must never fall back to this computer.
    for (const [key, value] of Object.entries(input)) if (!kinds[key] && ['id', 'project', 'session', 'owner', 'key', 'result_id'].includes(key) && typeof value === 'string' && value.startsWith(PREFIX)) throw new Error('Unsupported remote operation');
    data = next;
  }
  for (const [key, value] of url.searchParams) if (!kinds[key] && ['id', 'project', 'session', 'owner', 'key', 'result_id'].includes(key) && value.startsWith(PREFIX)) throw new Error('Unsupported remote operation');
  if (target.size > 1) throw new Error('Operation combines references from different hosts');
  const host = [...target][0] ?? '';
  if (host && pathname.startsWith('/api/environments')) throw new Error('Server settings belong to this computer');
  return { path: pathname + url.search, body: data, host };
}
export function assertHostWrite(host: string, method: string, path: string): void {
  if (!host) return;
  const row = hosts.get(host);
  if (method !== 'GET' && row?.online !== true) throw new Error('Server unavailable. Refresh its state before another operation.');
  if (row?.host.mode === 'ssh' && path !== '/api/state' && !(method === 'POST' && (path === '/api/sessions' || /^\/api\/sessions\/[^/]+\/(stop|title|forget)$/.test(path)))) throw new Error('SSH only supports direct sessions and their terminal, stop, rename and remove.');
}

/** Scope only declared response identities. Never traverse user content, rows or parameters. */
export function scopeResponse(host: string, path: string, value: unknown): unknown {
  if (!value || typeof value !== 'object') return value;
  const pathname = new URL(path, 'http://piper.invalid').pathname;
  if (pathname === '/api/state') return scopeState(host, value as State);
  const data = structuredClone(value) as Record<string, any>;
  if (pathname === '/api/sessions' && data.id) return scopeSession(host, data as Session);
  const set = (row: Record<string, unknown>, key: string, kind: RefKind) => field(row, key, host, kind);
  if (pathname === '/api/board' && Array.isArray(data.cards)) for (const row of data.cards) { set(row, 'id', 'session'); set(row, 'session', 'session'); set(row, 'project', 'project'); }
  if (pathname === '/api/git/branches') for (const row of data.worktrees ?? []) set(row, 'key', 'project');
  if (pathname === '/api/git/worktree' || pathname === '/api/projects/add' || /^\/api\/projects\/create(?:\/[^/]+(?:\/cancel)?)?$/.test(pathname)) set(data, 'key', 'project');
  if (pathname === '/api/projects/import' && Array.isArray(data.added)) data.added = data.added.map((p: string) => scoped(host, 'project', p));
  if (/^\/api\/(sessions|conversations)\//.test(pathname) || pathname === '/api/feed/chat/start') { set(data, 'session', 'session'); set(data, 'from', 'session'); }
  if (pathname === '/api/conversations') {
    for (const row of data.items ?? []) {
      set(row, 'session', 'session'); set(row, 'conversation', 'conversation'); set(row, 'project', 'project');
      if (row.import_from) set(row.import_from, 'conversation', 'conversation');
      if (row.fork_from) { set(row.fork_from, 'session', 'session'); set(row.fork_from, 'conversation', 'conversation'); }
    }
    for (const row of [...data.projects ?? [], ...data.targets ?? []]) set(row, 'key', 'project');
  }
  if (pathname === '/api/conversations/search') for (const row of data.hits ?? []) { set(row, 'session', 'session'); set(row, 'id', 'session'); set(row, 'project', 'project'); }
  if (pathname === '/api/host-terminals') { set(data, 'id', 'terminal'); set(data, 'project', 'project'); set(data, 'session', 'session'); }
  if (pathname === '/api/http/run' || pathname === '/api/http/share') { set(data, 'id', 'http'); set(data, 'project', 'project'); }
  if (pathname === '/api/http/runs') for (const row of data.runs ?? []) set(row, 'id', 'http');
  if (pathname === '/api/http/files') for (const row of data.files ?? []) if (row.last) set(row.last, 'id', 'http');
  if (pathname.startsWith('/api/db/')) {
    set(data, 'result_id', 'result'); set(data, 'project', 'project');
    for (const row of data.connections ?? []) set(row, 'project', 'project');
    if (pathname === '/api/db/all') for (const group of data.projects ?? []) { set(group, 'project', 'project'); for (const row of group.connections ?? []) set(row, 'project', 'project'); }
    for (const row of data.running ?? []) if (row.owner && row.owner !== 'gui') set(row, 'owner', 'session');
    for (const row of data.queries ?? []) set(row, 'session', 'session');
  }
  return data;
}
