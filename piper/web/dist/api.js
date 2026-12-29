// HTTP client for piperd's /api. The token arrives once in the URL fragment
// (`task piper:open` builds it), moves to localStorage and the address bar is
// scrubbed.
import { assertHostWrite, hosts, refHost, routeRequest, scopeResponse } from './environment.js';
import { transportFetch } from './transport.js';
const KEY = 'piper.token';
const responseTargets = new WeakMap();
export async function apiFetch(path, init, explicitHost) {
    const headers = init.headers instanceof Headers || Array.isArray(init.headers) ? Object.fromEntries(new Headers(init.headers)) : { ...init.headers };
    const json = typeof init.body === 'string' && new Headers(headers).get('Content-Type')?.includes('application/json');
    const routed = routeRequest(path, json ? JSON.parse(init.body) : undefined, explicitHost);
    assertHostWrite(routed.host, init.method ?? 'GET', routed.path);
    const r = await transportFetch(routed.path, { ...init, ...(json ? { body: JSON.stringify(routed.body) } : {}), headers: { ...Object.fromEntries(Object.entries(headers).filter(([name]) => name.toLowerCase() !== 'x-piper-environment')), ...(routed.host ? { 'X-Piper-Environment': routed.host } : {}) } });
    responseTargets.set(r, routed);
    return r;
}
/** a hung piperd (not a refused connection) must still show the "not responding" banner */
const STATE_TIMEOUT_MS = 8000;
export class ApiError extends Error {
    status;
    token;
    json;
    /** json: the error body piperd sent (e.g. 409 hidden_paths of an import), null when there was none */
    constructor(status, message, token = '', json = null) {
        super(message);
        this.status = status;
        this.token = token;
        this.json = json;
    }
}
function storage() {
    try {
        return window.localStorage;
    }
    catch {
        return null;
    }
}
// A token from this tab's URL is only a candidate until piperd accepts it: a stale or mistyped
// link in one tab must not overwrite (or, on its 401, wipe) the token every other tab uses.
let candidate = '';
/** takes `#token=` from the address bar (boot and every hashchange); true when there was one */
export function absorbFragmentToken() {
    const m = /(?:^|&)token=([^&]+)/.exec(location.hash.slice(1));
    if (!m?.[1])
        return false;
    let raw = m[1];
    try {
        raw = decodeURIComponent(raw);
    }
    catch { /* a cut %-escape: the rest as it is */ }
    candidate = cleanToken(raw);
    history.replaceState(null, '', location.pathname + location.search);
    return true;
}
export function token() {
    return candidate || (storage()?.getItem(KEY) ?? '');
}
export function setToken(t) {
    candidate = '';
    storage()?.setItem(KEY, cleanToken(t));
}
/** N8: piperd's tokens are URL-safe base64 - a zero-width / bidi / NBSP character copied with a link (or a paste)
 *  made every fetch throw (a header must be ISO-8859-1), which read as "piperd is not responding" */
function cleanToken(t) {
    return t.replace(/[^\x21-\x7e]/g, '');
}
/** drops the token piperd refused; true when another (the stored one) is left to try */
export function forgetToken(failed) {
    if (candidate && candidate === failed) {
        candidate = '';
        return !!token();
    }
    const st = storage();
    if (st?.getItem(KEY) === failed)
        st.removeItem(KEY);
    return !!token() && token() !== failed;
}
export async function call(method, path, body, etag, timeoutMs = 0, host) {
    const sent = token();
    const headers = { Authorization: 'Bearer ' + sent };
    if (body !== undefined)
        headers['Content-Type'] = 'application/json';
    if (etag)
        headers['If-None-Match'] = etag;
    const init = { method, headers, cache: 'no-store' };
    if (body !== undefined)
        init.body = JSON.stringify(body);
    if (timeoutMs)
        init.signal = AbortSignal.timeout(timeoutMs);
    let r;
    try {
        r = await apiFetch(path, init, host);
    }
    catch (e) {
        if (e instanceof DOMException && e.name === 'TimeoutError')
            throw new Error(timeoutMs
                ? `no answer in ${Math.round(timeoutMs / 1000)} s`
                : 'no answer before the transport deadline; check the outcome before repeating a change');
        throw e;
    }
    if (candidate && sent === candidate && r.ok)
        setToken(candidate);
    if (r.status === 304)
        return { data: null, etag: etag ?? '' };
    const text = await r.text();
    let json = null;
    try {
        json = text ? JSON.parse(text) : null;
    }
    catch {
        if (r.ok)
            throw new Error('Invalid JSON response. Check the current state before repeating a change.');
    }
    const target = responseTargets.get(r);
    json = scopeResponse(target.host, target.path, json);
    if (!r.ok) {
        const msg = json && typeof json === 'object' && 'error' in json ? String(json.error) : r.statusText;
        throw new ApiError(r.status, msg, sent, json);
    }
    return { data: json, etag: r.headers.get('ETag') ?? '' };
}
export const api = {
    state: (etag) => call('GET', '/api/state', undefined, etag, STATE_TIMEOUT_MS),
    ping: () => call('GET', '/api/ping'),
    create: (project, task, title, opts, agent = 'claude', remember = false, imageRebuild = false, runtime = 'hole', images = []) => call('POST', '/api/sessions', { project, task, title, runtime, ...(images.length ? { images } : {}), ...(opts && Object.keys(opts).length ? { opts } : {}), ...(agent !== 'claude' ? { agent } : {}), ...(remember ? { remember_for_project: true } : {}), ...(imageRebuild ? { image_rebuild: true } : {}) }),
    act: (id, action, options = {}) => call('POST', `/api/sessions/${encodeURIComponent(id)}/${action}`, options),
    /** 9.157: set aside for later (true) / back into Running */
    /** somebody looked at the session in the state that began at `since`: phones get no notification about that turn */
    sessionSeen: (id, since) => call('POST', `/api/sessions/${encodeURIComponent(id)}/seen`, { since }),
    setLater: (id, on) => call('POST', `/api/sessions/${encodeURIComponent(id)}/later`, { on }),
    rename: (id, title) => call('POST', `/api/sessions/${encodeURIComponent(id)}/title`, { title }),
    decide: (id, approve, always = false, sessionAlways = false, secret, similarHour = false) => call('POST', `/api/pending/${encodeURIComponent(id)}`, { approve, ...(always ? { always } : {}), ...(sessionAlways ? { session_always: true } : {}), ...(secret !== undefined ? { secret } : {}), ...(similarHour ? { similar_hour: true } : {}) }),
    httpAuthClosed: (id) => call('POST', `/api/http/auth/${encodeURIComponent(id)}/closed`, {}),
    httpAuthOpen: (id) => call('POST', `/api/http/auth/${encodeURIComponent(id)}/open`, {}),
    revokeApproval: (id, scope) => call('POST', `/api/sessions/${encodeURIComponent(id)}/revoke-approval`, { scope }),
    importProjects: () => call('POST', '/api/projects/import', {}),
    git: (id) => call('GET', `/api/sessions/${encodeURIComponent(id)}/git`),
    /** amend (W6): replaces HEAD; piperd refuses it once HEAD is on a remote branch */
    commit: (id, message, files, reviewed, amend = false) => call('POST', `/api/sessions/${encodeURIComponent(id)}/git/commit`, { message, files, ...(reviewed ? { reviewed } : {}), ...(amend ? { amend } : {}) }),
    /** W6: a commit message drafted by `claude -p` on the host from the checked files' diff (hidden files never sent) */
    gitMessage: (id, files, staged = false) => call('POST', `/api/sessions/${encodeURIComponent(id)}/git/message`, { files, ...(staged ? { staged: true } : {}) }),
    /** commit A: an MR title and description drafted the same way from the branch's commits and diff against `target` */
    mrMessage: (id, target) => call('POST', `/api/sessions/${encodeURIComponent(id)}/git/mr-message`, { target }),
    /** `piper attach <id>` in a new Ghostty window; without Ghostty ok=false and the command to copy */
    openTerminal: (id) => call('POST', `/api/sessions/${encodeURIComponent(id)}/open-terminal`, {}),
    fixExcludes: (id) => call('POST', `/api/sessions/${encodeURIComponent(id)}/fix-excludes`, {}),
    /** what a push would send: the commits, their files, checks (the Push dialog) */
    pushPreview: (id) => call('GET', `/api/sessions/${encodeURIComponent(id)}/git?push=1`),
    /** accept the uncovered files in their mount root (policy library_allow) and retry the start */
    allowUncovered: (id) => call('POST', `/api/sessions/${encodeURIComponent(id)}/allow-uncovered`, {}),
    push: (id, snapshot) => call('POST', `/api/sessions/${encodeURIComponent(id)}/git/push`, { ...(snapshot ? { snapshot } : {}) }),
    // workbench; a project key contains '/', so it travels in the query
    /** every file but .git - a file hidden from Claude too, flagged `hidden` (the GUI's full token) */
    list: (project, path) => call('GET', `/api/fs/list?${q({ project, path })}`),
    read: (project, path, offset = 0) => call('GET', `/api/fs/read?${q({ project, path, offset: String(offset), limit: '5000' })}`),
    files: (project) => call('GET', `/api/fs/files?${q({ project })}`),
    /** 1b: change tokens of open folders and files - the poll that finds edits made outside Piper */
    fsStat: (project, dirs, files) => call('POST', '/api/fs/stat', { project, dirs, files }),
    grep: (project, text, glob, opts = {}) => call('GET', `/api/fs/grep?${q({ project, q: text, glob, cs: opts.cs === false ? '0' : '', limit: opts.limit ? String(opts.limit) : '' })}`),
    /** file operations of the tree: the same guards as write (not while the session works, hidden never) */
    fsCreate: (project, path, kind, text = '') => call('POST', '/api/fs/create', kind === 'file' ? { project, path, kind, text } : { project, path, kind }),
    fsScratch: (project, ext) => call('POST', '/api/fs/scratch', { project, ext }),
    fsRename: (project, from, to) => call('POST', '/api/fs/rename', { project, from, to }),
    fsDelete: (project, path) => call('POST', '/api/fs/delete', { project, path }),
    fsRestore: (project, trash, replace = false) => call('POST', '/api/fs/restore', replace ? { project, trash, replace } : { project, trash }),
    /** the turns of the session that changed one file, newest first */
    fileTurns: (id, path) => call('GET', `/api/sessions/${encodeURIComponent(id)}/turns/file?${q({ path })}`),
    issues: (project, search) => call('GET', `/api/gitlab/issues?${q({ project, search })}`),
    issue: (project, iid, gl = '') => call('GET', `/api/gitlab/issue?${q({ project, iid: String(iid), gl })}`),
    conversation: (id, before) => call('GET', `/api/sessions/${encodeURIComponent(id)}/conversation${before === undefined ? '' : '?before=' + before}`),
    searchConversations: async (text) => {
        const targets = ['', ...[...hosts.values()].filter(h => h.online && h.host.mode === 'service').map(h => h.host.id)];
        const results = await Promise.allSettled(targets.map(host => call('GET', `/api/conversations/search?${q({ q: text })}`, undefined, undefined, 12000, host)));
        const answered = results.filter((r) => r.status === 'fulfilled');
        if (!answered.length)
            throw results[0].reason;
        return { data: { hits: answered.flatMap(r => r.value.data?.hits ?? []) }, etag: '' };
    },
    conversationHistory: (text = '', project = '', agent = '', period = '', offset = 0, external = false, host) => call('GET', `/api/conversations?${q({ q: text, project, agent, period, offset: String(offset), external: external ? '1' : '0' })}`, undefined, undefined, 12000, host),
    importConversation: (id, project, confirmCheckout = false, confirmHidden = false) => call('POST', `/api/conversations/${encodeURIComponent(id)}/import`, { project, confirm_checkout: confirmCheckout, ...(confirmHidden ? { confirm_hidden: true } : {}) }),
    conversationPreview: (id) => call('GET', `/api/conversations/${encodeURIComponent(id)}/preview`),
    resumeConversation: (id, fork = false) => call('POST', `/api/conversations/${encodeURIComponent(id)}/${fork ? 'fork' : 'resume'}`, {}),
    /** W8: an ended session goes on with a new task - resumed, compacted first, then the task typed */
    continueSession: (id, task) => call('POST', `/api/conversations/${encodeURIComponent(id)}/continue`, { task }),
    /** 9.140: the other agent continues this project session's work (stops it, hands over a document) */
    switchAgent: (id, confirmHidden = false) => call('POST', `/api/sessions/${encodeURIComponent(id)}/switch-agent`, confirmHidden ? { confirm_hidden: true } : {}),
    board: (host = '', gitSessions) => call('GET', '/api/board' + (gitSessions === undefined ? '' : `?${q({ git_sessions: JSON.stringify(gitSessions) })}`), undefined, undefined, 12000, host),
    audit: (session, limit = 300) => call('GET', `/api/audit?${q({ session, limit: String(limit) })}`),
    send: (id, text, run) => call('POST', `/api/sessions/${encodeURIComponent(id)}/send`, { text, run }),
    unlock: (id, what, on) => call('POST', `/api/sessions/${encodeURIComponent(id)}/unlock`, { what, on }),
    /** 9.54: arm / cancel `hole start -r` for the next start of any session */
    imageRebuild: (on) => call('POST', '/api/image/rebuild', { on }),
    startOpt: (id, what, on) => call('POST', `/api/sessions/${encodeURIComponent(id)}/start-opt`, { what, on }),
    allow: (id, domain) => call('POST', `/api/sessions/${encodeURIComponent(id)}/allow`, { domain }),
    // 9.7: editor, navigation, git history, CI, stack, diagnostics, IntelliJ, usage
    marks: (project, path) => call('GET', `/api/fs/marks?${q({ project, path })}`),
    /** name = exact symbol (go to definition); query = prefix/fuzzy (symbol search) */
    symbols: (project, name, query = '') => call('GET', `/api/fs/symbols?${q({ project, name, q: query })}`),
    /** save from the GUI: refused (409) when the file changed since `sha` or a session of the project is working */
    write: (project, path, text, sha) => call('POST', '/api/fs/write', { project, path, text, sha }),
    reviewFiles: (id, scope, n = 0) => call('GET', `/api/sessions/${encodeURIComponent(id)}/review?${q({ scope, n: String(n) })}`),
    reviewBlob: (id, review, path, side) => call('GET', `/api/sessions/${encodeURIComponent(id)}/review/blob?${q({ review, path, side })}`),
    reviewCheck: (id, review, path = '') => call('GET', `/api/sessions/${encodeURIComponent(id)}/review/check?${q({ review, ...(path ? { path } : {}) })}`),
    reviewActions: (id) => call('GET', `/api/sessions/${encodeURIComponent(id)}/review/config`),
    reviewStage: (id, review, path) => call('POST', `/api/sessions/${encodeURIComponent(id)}/review/stage`, { review, path }),
    reviewUnstage: (id, review, path) => call('POST', `/api/sessions/${encodeURIComponent(id)}/review/unstage`, { review, path }),
    reviewWrite: (id, review, path, text, sha) => call('POST', `/api/sessions/${encodeURIComponent(id)}/review/write`, { review, path, text, sha }),
    reviewDispatch: (id, text, target, items) => call('POST', `/api/sessions/${encodeURIComponent(id)}/review/dispatch`, { text, target, items: items.map(({ path, sha }) => ({ path, sha })), edit: items.some(x => x.actions.some(a => a.kind === 'edit') || (!x.actions.length && !!x.text.trim())) }),
    reviewHistory: (id, review, path) => call('GET', `/api/sessions/${encodeURIComponent(id)}/review/history?${q({ review, path })}`),
    turns: (id) => call('GET', `/api/sessions/${encodeURIComponent(id)}/turns`),
    reviewDone: (id) => call('POST', `/api/sessions/${encodeURIComponent(id)}/review/done`, {}),
    revertPreview: (id, n, undo = '') => call('GET', `/api/sessions/${encodeURIComponent(id)}/review/revert?${q({ n: String(n), undo })}`),
    revertTurn: (id, preview) => call('POST', `/api/sessions/${encodeURIComponent(id)}/review/revert`, { n: preview.n, undo: preview.undo, current: preview.current }),
    reviewNotes: (id, text, items) => call('POST', `/api/sessions/${encodeURIComponent(id)}/review/dispatch`, { text, target: 'current', items, edit: true }),
    /** files changed between two snapshots; to '' = the working tree now */
    turnFiles: (id, from, to) => call('GET', `/api/sessions/${encodeURIComponent(id)}/turn?${q({ from, to })}`),
    fileLog: (project, path, n = 50) => call('GET', `/api/git/log?${q({ project, path, n: String(n) })}`),
    blame: (project, path) => call('GET', `/api/git/blame?${q({ project, path })}`),
    graph: (project, n = 80) => call('GET', `/api/git/graph?${q({ project, n: String(n) })}`),
    // the Git window (W4/W5): branches, worktrees, the log as rows, one commit's files and sides
    gitBranches: (project) => call('GET', `/api/git/branches?${q({ project })}`),
    gitRows: (project, n = 300, ref = '') => call('GET', `/api/git/rows?${q({ project, n: String(n), ref })}`),
    gitCommitDetail: (project, commit) => call('GET', `/api/git/commit?${q({ project, commit })}`),
    gitBlob: (project, commit, path, side) => call('GET', `/api/git/blob?${q({ project, commit, path, side })}`),
    gitBranch: (project, body) => call('POST', '/api/git/branch', { project, ...body }),
    gitRemote: (project, action, mode = 'ff-only', pushTarget = false) => call('POST', `/api/git/${action}`, { project, mode, push_target: pushTarget }),
    gitWorktree: (project, body) => call('POST', '/api/git/worktree', { project, ...body }),
    ci: (project) => call('GET', `/api/git/ci?${q({ project })}`),
    mrDraft: (project, target = '') => call('GET', `/api/git/mr-draft?${q({ project, target })}`),
    createMr: (project, title, description, target, draft) => call('POST', '/api/git/mr', { project, title, description, target, draft }),
    stackOverview: () => call('GET', '/api/stack/overview'),
    stackStopAll: (roots) => call('POST', '/api/stack/stop-all', { roots }),
    stackOverviewJob: (root, id) => call('GET', `/api/stack/overview-job?${q({ root, id })}`),
    stack: (project) => call('GET', `/api/stack?${q({ project })}`),
    stackRestart: (project, service) => call('POST', '/api/stack/restart', { project, service }),
    stackAction: (project, verb, service) => call('POST', '/api/stack/action', { project, verb, service }),
    stackJob: (project, id, offset) => call('GET', `/api/stack/job?${q({ project, id, offset: String(offset) })}`),
    stackMode: (project, mode) => call('POST', '/api/stack/mode', { project, mode }),
    stackSetup: (project) => call('POST', '/api/stack/setup', { project }),
    stackCancel: (project, id) => call('POST', '/api/stack/cancel', { project, id }),
    diagnostics: (id) => call('GET', `/api/sessions/${encodeURIComponent(id)}/diagnostics`),
    ideaStatus: () => call('GET', '/api/idea/status'),
    ideaProblems: (project, path) => call('GET', `/api/idea/problems?${q({ project, path })}`),
    ideaSymbol: (project, path, line, col) => call('GET', `/api/idea/symbol?${q({ project, path, line: String(line), col: String(col) })}`),
    usage: () => call('GET', '/api/usage'),
    // GitLab inbox
    inbox: () => call('GET', '/api/inbox'),
    /** polls GitLab now (debounced by piperd) and answers with the fresh inbox (<= 20 s) */
    inboxRefresh: () => call('POST', '/api/inbox/refresh', {}),
    inboxItem: (key) => call('GET', `/api/inbox/item?${q({ key })}`),
    inboxSeen: (keys) => call('POST', '/api/inbox/seen', keys === 'all' ? { all: true } : { keys }),
    inboxUnseen: (key) => call('POST', '/api/inbox/unseen', { key }),
    /** marks every pending GitLab todo of the key as done (the GUI confirmed first) */
    inboxDone: (key) => call('POST', '/api/inbox/done', { key }),
    /** a new session (answers the session json) or, with `session`, a follow-up typed into it ({sent}) */
    inboxStart: (body) => call('POST', '/api/inbox/start', body),
    inboxComment: (key, body, operation, retry = false, draftDigest) => call('POST', '/api/inbox/comment', { key, body, operation, retry, ...(draftDigest ? { draft_digest: draftDigest } : {}) }),
    inboxRules: (rules, expected_rules) => call('POST', '/api/inbox/rules', { rules, ...(expected_rules ? { expected_rules } : {}) }),
    /** adds a discovered checkout (one of an item's candidates) to projects.json */
    projectAdd: (path, gl) => call('POST', '/api/projects/add', { path, gl }),
    projectDirectories: (path, host = '') => call('GET', `/api/projects/directories?${q({ path })}`, undefined, undefined, 0, host),
    projectCreate: (body, host = '') => call('POST', '/api/projects/create', body, undefined, 0, host),
    projectCreateJob: (id, host = '') => call('GET', `/api/projects/create/${encodeURIComponent(id)}`, undefined, undefined, 0, host),
    projectCreateCancel: (id, host = '') => call('POST', `/api/projects/create/${encodeURIComponent(id)}/cancel`, {}, undefined, 0, host),
    draft: (id) => call('GET', `/api/sessions/${encodeURIComponent(id)}/draft`),
    /** 9.12 D: a prompt into the live session, or piperd's summary into the state file */
    issueState: (id) => call('POST', `/api/sessions/${encodeURIComponent(id)}/issue-state`, {}),
    // 9.12: Mattermost (incoming webhook) + the half-written prompt
    presence: (visible) => call('POST', '/api/presence', { visible }),
    mmStatus: () => call('GET', '/api/mattermost'),
    mmTest: () => call('POST', '/api/mattermost/test', {}),
    /** the prompt is empty: piperd may type its automatic text (a handoff line) again */
    inputClear: (id, run, hold) => call('POST', `/api/sessions/${encodeURIComponent(id)}/input-clear`, { run, hold }),
};
const refreshing = new Map();
let hostsChecked = 0;
let discovering = false;
/** One host never blocks another or the local poll. Reads may retry; writes never do. */
export function refreshHost(id, changed = () => { }) {
    const row = hosts.get(id);
    if (!id || !row)
        return Promise.resolve();
    const existing = refreshing.get(id);
    if (existing)
        return existing;
    row.attemptedAt = Date.now();
    const request = (async () => {
        let dirty = false;
        try {
            const r = await call('GET', '/api/state', undefined, row.etag, 12000, id);
            if (hosts.get(id) !== row)
                return;
            dirty = !!r.data || !row.online || !!row.error;
            if (r.data)
                row.snapshot = r.data;
            row.etag = r.etag;
            row.online = true;
            row.checkedAt = Date.now();
            row.error = '';
            // A service upgrade can add capabilities. Probe separately so ping never delays its state.
            if (row.host.mode === 'service' && Date.now() - (row.capabilitiesCheckedAt ?? 0) > 30000) {
                row.capabilitiesCheckedAt = Date.now();
                void call('GET', '/api/ping', undefined, undefined, 12000, id)
                    .then(r => {
                    if (hosts.get(id) !== row)
                        return;
                    const capabilities = r.data?.capabilities ?? {};
                    const different = JSON.stringify(row.capabilities) !== JSON.stringify(capabilities);
                    row.capabilities = capabilities;
                    if (different)
                        changed();
                })
                    .catch(() => {
                    if (hosts.get(id) !== row || !row.capabilities)
                        return;
                    delete row.capabilities;
                    changed();
                });
            }
        }
        catch (e) {
            if (hosts.get(id) !== row)
                return;
            const error = e instanceof Error ? e.message : 'Server unavailable';
            dirty = row.online || row.error !== error;
            row.online = false;
            row.error = error;
        }
        finally {
            refreshing.delete(id);
            if (dirty)
                changed();
        }
    })();
    refreshing.set(id, request);
    return request;
}
export function refreshRemoteHosts(changed, force = false) {
    if (!discovering && (force || Date.now() - hostsChecked > 10000)) {
        discovering = true;
        void call('GET', '/api/environments').then(r => {
            const entries = r.data?.environments ?? [];
            const different = JSON.stringify([...hosts.values()].filter(r => r.host.id).map(r => r.host)) !== JSON.stringify(entries);
            for (const id of hosts.keys())
                if (id && !entries.some(h => h.id === id))
                    hosts.delete(id);
            for (const host of entries) {
                const old = hosts.get(host.id);
                if (old)
                    old.host = host;
                else
                    hosts.set(host.id, { host, etag: '', online: false, checkedAt: 0, error: '' });
            }
            hostsChecked = Date.now();
            if (different)
                changed();
            for (const host of entries)
                void refreshHost(host.id, changed);
        }).catch(() => { }).finally(() => { discovering = false; });
    }
    for (const [id, row] of hosts)
        if (id && (force || Date.now() - (row.attemptedAt ?? 0) > 5000))
            void refreshHost(id, changed);
}
function q(params) {
    return new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '')).toString();
}
/** one file's diff as plain text (the GUI shows everything; sessions get a filtered view via MCP) */
export async function gitDiff(id, path, untracked) {
    const q = `diff=${encodeURIComponent(path)}${untracked ? '&untracked=1' : ''}`;
    const r = await apiFetch(`/api/sessions/${encodeURIComponent(id)}/git?${q}`, {
        headers: { Authorization: 'Bearer ' + token() }, cache: 'no-store',
    });
    const text = await r.text();
    if (!r.ok)
        throw new ApiError(r.status, text);
    return text;
}
/** a file dropped from Finder into the Files tree: its raw bytes into `path` (never overwritten in place:
 *  conflict fail -> 409 code "conflict", keep-both -> "name copy.ext", replace -> the old file to Piper's trash) */
export async function fsUpload(project, path, file, conflict = 'fail', host) {
    const r = await apiFetch(`/api/fs/upload?${new URLSearchParams({ project, path, conflict })}`, {
        method: 'POST', body: file,
        headers: { Authorization: 'Bearer ' + token(), 'Content-Type': 'application/octet-stream' },
    }, host);
    const j = (await r.json().catch(() => ({})));
    if (!r.ok || !j.path)
        throw new ApiError(r.status, j.error ?? r.statusText, '', j);
    return { path: j.path, sha: j.sha ?? '', ...(j.trash ? { trash: j.trash } : {}) };
}
/** one file handed to a session, as piperd bounds it (sessions.FILE_DROP_MAX); a request to a server DROP_MAX */
const FILE_DROP_MAX = 50 << 20;
const REMOTE_DROP_MAX = 10 << 20;
/** hand a pasted / dropped file to a session; returns the path its agent reads it at */
export async function dropFile(id, file) {
    const max = refHost(id) ? REMOTE_DROP_MAX : FILE_DROP_MAX;
    if (file.size > max)
        throw new Error(`${file.name} is larger than ${max >> 20} MiB`);
    const r = await apiFetch(`/api/sessions/${encodeURIComponent(id)}/drop?${new URLSearchParams({ name: file.name })}`, {
        method: 'POST', body: file,
        headers: { Authorization: 'Bearer ' + token(), 'Content-Type': file.type || 'application/octet-stream' },
    });
    const j = (await r.json().catch(() => ({})));
    if (!r.ok || !j.path)
        throw new ApiError(r.status, j.error ?? r.statusText);
    return j.path;
}
async function text(path) {
    const r = await apiFetch(path, { headers: { Authorization: 'Bearer ' + token() }, cache: 'no-store' });
    const t = await r.text();
    if (!r.ok) {
        let msg = t;
        try {
            msg = String(JSON.parse(t).error ?? t);
        }
        catch { /* plain text */ }
        throw new ApiError(r.status, msg);
    }
    return t;
}
/** unified diff of a project file against HEAD (project-keyed; .git: 404) */
export const projectDiff = (project, path) => text(`/api/git/diff?${q({ project, path })}`);
/** unified diff of one commit */
export const commitDiff = (project, commit) => text(`/api/git/show?${q({ project, commit })}`);
/** a file only the session's sandbox has (its /tmp), read-only */
export const sandboxFile = (id, path) => text(`/api/sessions/${encodeURIComponent(id)}/sandbox-file?${q({ path })}`);
/** unified diff of one session turn (from/to snapshot trees; to '' = now), optionally one path */
export const turnDiff = (id, from, to, path = '') => text(`/api/sessions/${encodeURIComponent(id)}/turn?${q({ from, to, diff: path || '.' })}`);
export const reviewDiff = (id, review) => text(`/api/sessions/${encodeURIComponent(id)}/review/diff?${q({ review })}`);
/** the tail of one service's log from the stack provider (scrubbed there) */
export const stackLogs = (project, service, tail = 300) => text(`/api/stack/logs?${q({ project, service, tail: String(tail) })}`);
/** Download a binary artifact without navigating to a browser or executing an HTML report. */
export async function downloadFile(project, path) {
    const r = await apiFetch(`/api/fs/download?${q({ project, path })}`, { headers: { Authorization: 'Bearer ' + token() }, cache: 'no-store' });
    if (!r.ok)
        throw new ApiError(r.status, 'Could not download this artifact');
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement('a');
    a.href = url;
    a.download = path.split('/').pop() || 'artifact';
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 60000);
}
/** Save text already shown (a sandbox's /tmp file) as a file: Piper Desktop asks where, a browser uses Downloads. */
export function saveText(name, text) {
    const url = URL.createObjectURL(new Blob([text], { type: 'application/octet-stream' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = name || 'file';
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 60000);
}
/** an image only a session's sandbox has (its /tmp): a blob URL for the image viewer */
export async function sandboxImage(id, path) {
    const r = await apiFetch(`/api/sessions/${encodeURIComponent(id)}/sandbox-file?${q({ path, raw: '1' })}`, { headers: { Authorization: 'Bearer ' + token() }, cache: 'no-store' });
    if (!r.ok)
        throw new ApiError(r.status, (await r.text()).slice(0, 300));
    return URL.createObjectURL(await r.blob());
}
/** an image of the project as a blob: URL (CSP img-src allows blob:); the caller revokes it */
export async function rawImage(project, path) {
    const r = await apiFetch(`/api/fs/raw?${q({ project, path })}`, { headers: { Authorization: 'Bearer ' + token() }, cache: 'no-store' });
    if (!r.ok)
        throw new ApiError(r.status, (await r.text()).slice(0, 300));
    return URL.createObjectURL(await r.blob());
}
/** Files: the ⌘P index and the search, all=1 = the excluded tooling folders too */
export const fsIndex = (project, all = false, fresh = false) => call('GET', `/api/fs/files?${q({ project, all: all ? '1' : '', fresh: fresh ? '1' : '' })}`);
/** a terminal link the exact path did not resolve: files and folders ending with `path` (`a/.../b` elides folders) */
export const fsFind = (project, path) => call('GET', `/api/fs/find?${q({ project, path })}`);
/** literal / word / perFile / path: the Files search panel's options (1d); without them `text` is a regex */
export const fsGrep = (project, text, glob, opts = {}) => call('GET', `/api/fs/grep?${q({ project, q: text, glob, cs: opts.cs === false ? '0' : '', limit: opts.limit ? String(opts.limit) : '', all: opts.all ? '1' : '',
    literal: opts.literal ? '1' : '', word: opts.word ? '1' : '', per_file: opts.perFile ? String(opts.perFile) : '', path: opts.path ?? '' })}`);
/** K2: a project's git status without a session (Files' Changed scope, tree marks, branch) */
export const projectGitStatus = (project) => call('GET', `/api/git/status?${q({ project })}`);
//# sourceMappingURL=api.js.map