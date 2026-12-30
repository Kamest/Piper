import { dragFile, nativeFileMenu, nativeFiles } from './nativefiles.js';
import { machineStorage, rawProjectKey, reference as envRef, refHost, scoped } from './environment.js';
// File browser: the whole project for the human -
// a file hidden from Claude (isolation policy / exclude) is opened, searched and edited like any other,
// marked with the eye icon (2026-10-07); only .git is never shown. "Insert" types `path:line` into the
// prompt (never file content).
// Layout: tree (scope All / Changed / Turn / Open, type-to-filter, tooling noise folded) | tabs,
// one-line header (breadcrumbs + symbol scope, icon actions), the code view, the bottom tool panel
// (Usages · Search · Problems · Diagnostics · Turns) and a status bar.
// The code view is CodeMirror 6 (cmeditor.ts): a file is always an editor, also while the
// project's session works; ⌘S writes through POST /api/fs/write with the sha lock (9.7 #6).
import { api, ApiError, call, downloadFile, fsGrep, fsIndex, fsUpload, projectDiff, rawImage, turnDiff } from './api.js';
import { clashes, collectDropped, dropDir, moveItem, moveRefused, movedTo, TAB_DRAG, tabDropIndex, TREE_DRAG } from './filedrop.js';
import { rangeSel, selLabel, toggleSel, topLevel } from './treesel.js';
import { imagePreview, openImageView } from './imageview.js';
import { appMod, copyOnSelect, isMac, kbd, selectionEditable } from './clipkeys.js';
import { altOwned, FILE_KEYS, keyName } from './shortcuts.js';
import { ago, clear, fi, h, sideSplitter } from './dom.js';
import { langOf } from './highlight.js';
import { closeMenu, openMenu } from './menu.js';
import { score } from './palette.js';
import { dirsOf, fileKind, leftCut, matchSpans, outline, parseLineCol, quickQuery, rankFiles, resolveRel, scopeAt, treeNav, usagePattern, } from './codenav.js';
import { parseMarkdown, renderMarkdown } from './markdown.js';
import { pairDiff, renderSideDiff } from './sidediff.js';
import { fileContent } from './editor.js';
import { docState, movedPaths, POLL_MS, saveFailure, SaveQueue, stateText } from './filedoc.js';
import { createEditor, createMergeReview, loadCM } from './cmeditor.js';
import { httpView, isHttpFile, newHttpTab, requestAt } from './httpview.js';
import { HIDDEN_TITLE, hiddenMark, isJunk } from './gitpanel.js';
import { confirmDiagSend, diagGroupsEl } from './diag.js';
import { cutText, showBidi, markBidi } from './text.js';
/** An explicit navigation during asynchronous restoration takes priority. */
export function restoredFileFocus(current, preferred, paths) {
    return paths.includes(current) ? current : paths.includes(preferred) ? preferred : paths.at(-1) ?? '';
}
/** Metadata survives even when Git emits no text hunks. */
export function diffMetadata(patch, left) {
    const lines = patch.split('\n').filter((line) => /^(old mode |new mode |new file mode |deleted file mode |Binary files |GIT binary patch|\\ No newline)/.test(line));
    if (left.mode === '120000')
        lines.push('HEAD: symlink (target text)');
    if (left.state === 'binary')
        lines.push('HEAD: binary file');
    if (left.state === 'too_large')
        lines.push('HEAD: too large to review');
    if (left.state === 'missing')
        lines.push('New file (absent from HEAD)');
    if (left.state === 'text' && left.text && !left.final_newline)
        lines.push('HEAD: no final newline');
    return lines;
}
/** GUI flags main.ts copies from /api/state (policies files_copy_on_select, files_copy_on_select_editor, files_keymap) */
export const FILES_FLAGS = { copyOnSelect: true, copyInEditable: true, keymap: 'intellij' };
// ---------------------------------------------------------------- external roots (a folder outside every project)
/** piperd's key of an external root: `external:<absolute folder path>` in place of a project key */
export const EXTERNAL_PREFIX = 'external:';
/** PDF, Office, archive and binary files: an External one shows the Download / Reveal card, never a text editor */
export const OUTSIDE_RE = /\.(?:pdf|zip|gz|tgz|bz2|xz|7z|rar|xlsx?|docx?|pptx?|odt|ods|odp|key|numbers|pages|dmg|pkg|exe|jar)$/i;
/** the absolute folder of an external root key (also a remote host's scoped key); '' = not one */
export function externalRootPath(key) {
    let raw = key;
    try {
        raw = envRef(key, key.startsWith('piper-ref:') ? 'project' : undefined).raw;
    }
    catch {
        return '';
    }
    return raw.startsWith(EXTERNAL_PREFIX + '/') ? raw.slice(EXTERNAL_PREFIX.length) : '';
}
export const isExternalKey = (key) => !!externalRootPath(key);
/** the root key of an absolute folder, scoped to its host (routeRequest sends a scoped key to that host) */
export function externalKey(path, host = '') {
    const clean = path.length > 1 ? path.replace(/\/+$/, '') : path;
    return scoped(host, 'project', EXTERNAL_PREFIX + clean);
}
/** the id of a node / tab inside an external root: `<root key>//<relative path>` (the root itself: rel '').
 *  A canonical absolute path never holds `//`, a relative one never starts with `/`, a scoped key holds no `/`. */
export const externalId = (root, rel) => `${root}//${rel}`;
/** an id -> its root key and relative path; null = a project path */
export function externalSplit(id) {
    const start = id.startsWith(EXTERNAL_PREFIX) ? EXTERNAL_PREFIX.length + 1 : id.startsWith('piper-ref:') ? 0 : -1;
    if (start < 0)
        return null;
    const i = id.indexOf('//', start);
    if (i < 0)
        return null;
    const root = id.slice(0, i);
    return isExternalKey(root) ? { root, rel: id.slice(i + 2) } : null;
}
/** the absolute path of an external id (its root's folder + the relative path) */
export function externalAbsolute(id) {
    const x = externalSplit(id);
    if (!x)
        return '';
    const base = externalRootPath(x.root);
    return x.rel ? `${base === '/' ? '' : base}/${x.rel}` : base;
}
/** what a person sees for a tree / tab id: an External one as its absolute path - the `//` between the root and
 *  the relative path is the id's separator (two nested roots stay apart), never shown; a project path as it is */
export const shownPath = (id) => (externalSplit(id) ? externalAbsolute(id) : id);
/** the message after Undo of a Copy / Move into the project: what is on disk now (a Replace put the original back) */
export function transferUndoText(mode, dest, name, replaced) {
    if (mode === 'copy')
        return replaced ? `Restored the original ${dest}` : `Removed the copy ${dest}`;
    return replaced ? `Moved ${name} back and restored the original ${dest}` : `Moved ${name} back`;
}
/** `/data/exchange/results/report.md:12:4` -> path, line, column (⌘P Open path, a pasted location) */
export function splitPathLine(raw) {
    const m = /^(.+?):(\d+)(?::(\d+))?$/.exec(raw.trim());
    return m ? { path: m[1], line: Number(m[2]), col: Number(m[3] ?? 0) } : { path: raw.trim(), line: 0, col: 0 };
}
/** a long folder path cut in the middle - the start and the last folder stay readable (`/data/exch…/results`) */
export function middleCut(path, max = 26) {
    if (path.length <= max)
        return path;
    const slash = path.lastIndexOf('/');
    const tail = slash > 0 ? path.slice(slash) : '';
    const room = max - tail.length - 1;
    if (room < 4)
        return '…' + path.slice(path.length - max + 1);
    return cutText(path, room) + '…' + tail;
}
/** bytes for a person: 812 B, 7.5 KiB, 3.4 MiB */
export function sizeText(n) {
    return n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KiB` : `${(n / (1024 * 1024)).toFixed(1)} MiB`;
}
/** the Git panel's id of project session `id` (piperd's `<id>~<name>`, the session over its agent's linked worktree)
 *  while Files shows that worktree (`target`), else the session's own: Git and Files show the same tree, and
 *  the panel keeps a selection, message and notes per tree (one never commits through the other) */
export function worktreeGitId(id, wt, target) {
    return wt && target === wt.project ? `${id}~${wt.name}` : id;
}
/** the branch the session's header names for Git panel id `gitId`: the checkout's (`branch`) on the session's own
 *  panel, else its agent's worktree's from the status that panel fetched (`treeBranch`) - '' until it arrives,
 *  never the checkout's branch over the worktree */
export function headerBranch(id, branch, wt, gitId, treeBranch) {
    return gitId === id ? { branch: branch ?? '', tree: '' } : { branch: treeBranch(gitId), tree: wt?.name ?? '' };
}
/** Where Files goes when the session's target (its agent's linked worktree, else its checkout `base`) changes
 *  from `prev` to `next`: `next` when Files still shows `prev`, holds no unsaved tab there and the move is between
 *  the checkout and a worktree, else '' (it stays, the banner offers the way). A project picked by hand is never
 *  left; a hop between two worktrees (subagents in several) is only offered, so Files does not jump around. */
export function worktreeFollow(shown, prev, next, base, dirtyHere) {
    return next && prev && next !== prev && shown === prev && !dirtyHere && (prev === base || next === base) ? next : '';
}
/** fsedit paths of the checkout that lie in its linked worktree `name`, relative to that worktree */
export function worktreeEdits(paths, name) {
    const prefix = `.claude/worktrees/${name}/`;
    return paths.filter((p) => p.startsWith(prefix)).map((p) => p.slice(prefix.length));
}
/** Markdown editing must be discoverable without guessing an icon. */
export function markdownModeControl(mode, choose) {
    return h('span', { class: 'db-segs file-md-mode', role: 'group', 'aria-label': 'Markdown mode' }, ...[['preview', 'eye', 'Preview'], ['code', 'pen', 'Edit']].map(([value, icon, label]) => h('button', { class: 'db-seg' + (mode === value ? ' on' : ''), 'aria-pressed': String(mode === value),
        onclick: () => choose(value) }, fi(icon), label)));
}
const SCOPES = ['all', 'changed', 'open', 'scratch'];
const PANEL_TABS = ['usages', 'search', 'problems', 'diag', 'turns'];
/** the stored JSON -> a Persisted (anything malformed falls back to the defaults, never throws) */
export function decodeView(raw) {
    if (!raw)
        return null;
    let o;
    try {
        o = JSON.parse(raw);
    }
    catch {
        return null;
    }
    if (!o || typeof o !== 'object')
        return null;
    const x = o;
    const strs = (v, max) => (Array.isArray(v) ? v.filter((p) => typeof p === 'string' && !!p).slice(0, max) : []);
    const pn = (x.panel && typeof x.panel === 'object' ? x.panel : {});
    const height = typeof pn.height === 'number' && Number.isFinite(pn.height) ? Math.max(120, Math.min(2000, pn.height)) : 240;
    return {
        tabs: strs(x.tabs, 15),
        active: typeof x.active === 'string' ? x.active : '',
        expanded: strs(x.expanded, 500),
        scope: SCOPES.includes(x.scope) ? x.scope : 'all',
        panel: { open: pn.open === true, tab: PANEL_TABS.includes(pn.tab) ? pn.tab : 'usages', height },
        recent: strs(x.recent, 12),
        external: (Array.isArray(x.external) ? x.external : []).flatMap((e) => {
            const r = (e && typeof e === 'object' ? e : {});
            // expanded '' = the root folder itself
            return typeof r.key === 'string' && isExternalKey(r.key) ? [{ key: r.key, expanded: (Array.isArray(r.expanded) ? r.expanded : []).filter((p) => typeof p === 'string').slice(0, 200) }] : [];
        }).slice(0, 20),
    };
}
/** `src/A.java:12` or `src/A.java:12-20` (the session's cwd is the project root) */
export function reference(path, sel) {
    if (!sel)
        return path;
    const [a, b] = sel[0] <= sel[1] ? sel : [sel[1], sel[0]];
    return a === b ? `${path}:${a}` : `${path}:${a}-${b}`;
}
/** a path's git mark: git (core.precomposeUnicode) reports a name in NFC, the listing has it as stored -
 *  decomposed (NFD) from macOS tools / archives (N6: such a new file showed no U) */
export function markAt(marks, p) {
    return marks?.get(p) ?? marks?.get(p.normalize('NFC'));
}
/** label of a compacted directory: Java-style dots below a source root, slashes elsewhere */
export function chainLabel(parent, name, chain) {
    if (!chain)
        return name;
    const javaRoot = /(^|\/)(java|kotlin|groovy|scala)$/.test(parent);
    return javaRoot ? `${name}.${chain.replace(/\//g, '.')}` : `${name}/${chain}`;
}
/** tab labels: the file name, with the parent directory when two tabs share a name */
export function tabLabels(paths) {
    const base = (p) => p.slice(p.lastIndexOf('/') + 1);
    return paths.map((p) => {
        const b = base(p);
        if (paths.filter((x) => base(x) === b).length < 2)
            return b;
        const parts = p.split('/');
        return parts.length > 1 ? `${b} · ${parts[parts.length - 2]}` : b;
    });
}
/** File scopes (layout A): All, Changed, Agent (the files of the turn picked in the Git panel) and Open; Scratches
 *  only while it is the scope - it is reached from the scratch menu and the breadcrumb */
export function scopePills(changed, turn, open, scratch = null, scratchOn = false) {
    const n = (x) => (x !== null && x > 0 ? x : null);
    const out = [['all', 'All', null], ['changed', 'Changed', n(changed)], ['turn', 'Agent', n(turn)], ['open', 'Open', n(open)]];
    if (scratchOn)
        out.push(['scratch', 'Scratches', n(scratch)]);
    return out;
}
/** Files > New scratch file (IDEA Scratches): the checkout's unversioned folder piperd creates them in (workbench.SCRATCH_DIR) */
export const SCRATCH_DIR = 'development/scratch';
/** the types the menu offers: label, extension (piperd's SCRATCH_TYPES has a starter for each) */
export const SCRATCH_TYPES = [['SQL', 'sql'], ['HTTP request', 'http'], ['JSON', 'json'], ['YAML', 'yaml'], ['XML', 'xml'],
    ['Markdown', 'md'], ['Java', 'java'], ['Shell script', 'sh'], ['Properties', 'properties'], ['Plain text', 'txt']];
export const isScratch = (path) => path.startsWith(SCRATCH_DIR + '/') && !path.slice(SCRATCH_DIR.length + 1).includes('/');
/** the scratch files of a development/scratch listing, by name (files only; a missing folder = none) */
export function scratchPaths(listing) {
    return (listing?.entries ?? []).filter((e) => e.type === 'file').map((e) => `${SCRATCH_DIR}/${e.name}`).sort((a, b) => a.localeCompare(b));
}
/** F06: the empty editor's hub - up to `max` changed files (and how many more), the recently opened ones */
export function emptyHub(changed, recent, max = 8, maxRecent = 5) {
    return { changed: changed.slice(0, max), more: Math.max(0, changed.length - max), recent: recent.slice(0, maxRecent) };
}
/** N10-B-2: the tree row the keyboard goes to when `gone` (and what was below it) left the tree - the row now in
 *  its place, else the last one; null = no row (the keyboard fell to <body> after a delete before) */
export function rowAfter(rows, gone) {
    const i = rows.indexOf(gone);
    if (i < 0)
        return null;
    const rest = rows.filter((p) => p !== gone && !p.startsWith(gone + '/'));
    return rest[Math.min(i, rest.length - 1)] ?? null;
}
/** lines of `next` that differ from `prev` (1-based, in `next`): the purple marks after a session edit */
export function changedLines(prev, next, max = 2000) {
    let a = 0;
    while (a < prev.length && a < next.length && prev[a] === next[a])
        a++;
    let b = 0;
    while (b < prev.length - a && b < next.length - a && prev[prev.length - 1 - b] === next[next.length - 1 - b])
        b++;
    const out = [];
    for (let i = a; i < next.length - b && out.length < max; i++)
        out.push(i + 1);
    // a pure deletion: mark the line after it
    if (!out.length && prev.length > next.length && a < next.length)
        out.push(a + 1);
    return out;
}
/** "Name · 3 d ago · summary" of a blame line (inline blame) */
export function blameText(b, now = Date.now() / 1000) {
    if (!b)
        return null;
    if (!b.commit || /^0+$/.test(b.commit))
        return 'not committed yet';
    const d = Math.max(0, now - b.time);
    const age = d < 3600 ? `${Math.max(1, Math.round(d / 60))} min ago` : d < 86400 ? `${Math.round(d / 3600)} h ago`
        : d < 86400 * 60 ? `${Math.round(d / 86400)} d ago` : `${Math.round(d / (86400 * 30))} mo ago`;
    const sum = b.summary.length > 60 ? cutText(b.summary, 59) + '…' : b.summary;
    return `${b.author} · ${age} · ${sum}`;
}
/** usages grouped like IntelliJ: Main / Test, then by file */
export function groupHits(hits) {
    const isTest = (p) => /(^|\/)(src\/)?test(s)?\/|Test\.[a-z]+$|\.test\.|\.spec\./i.test(p);
    const out = [];
    for (const group of ['Main', 'Test']) {
        const byFile = new Map();
        for (const x of hits)
            if (isTest(x.path) === (group === 'Test'))
                byFile.set(x.path, [...(byFile.get(x.path) ?? []), x]);
        if (byFile.size)
            out.push({ group, files: [...byFile].map(([path, hs]) => ({ path, hits: hs })) });
    }
    return out;
}
/** the search panel's query as a JS regex source for highlighting, with the server's semantics (projectfs.search_regex):
 *  literal text escaped, a whole word kept off neighbouring word characters - for text only at a word-character edge */
export function searchPattern(q, regex, word) {
    if (regex)
        return word ? `(?<!\\w)(?:${q})(?!\\w)` : q;
    const out = q.replace(/[.*+?^${}()|[\]\\/-]/g, '\\$&');
    return (word && /^\w/.test(q) ? '(?<!\\w)' : '') + out + (word && /\w$/.test(q) ? '(?!\\w)' : '');
}
/** matches a file shows in the search panel before "+ n more in this file" (S2: one file never eats the limit) */
// the error under the search field: the server already says "invalid regex: …" - say it once
export function searchError(error, rx) {
    if (/^invalid regex\b/i.test(error))
        return 'I' + error.slice(1);
    return (rx ? 'Invalid regex: ' : 'Search failed: ') + error;
}
export const SEARCH_PER_FILE = 50;
export const IMAGE_RE = /\.(png|jpe?g|gif|webp|svg|ico|bmp)$/i;
const MAC = isMac(navigator.platform || navigator.userAgent);
const SOURCE_ROOTS = /^(java|kotlin|groovy|scala)$/;
const RECENT_MAX = 12;
const LOCS_MAX = 30;
const TYPE_KINDS = new Set(['class', 'interface', 'enum', 'record', 'annotation', 'object', 'trait', 'type']); // symbols.py
const TABS_MAX = 15;
/** 9.41: an edited file saves itself after this much quiet (the same write as ⌘S) */
export const AUTOSAVE_MS = 2000;
/** the status bar's colour of each document state (app.css .fstatus .wstate) */
const STATE_CLASS = { clean: 'rw', dirty: 'dirty', saving: 'dirty', conflict: 'bad', missing: 'bad', readonly: 'ro' };
const EDITORS_MAX = 8; // live editors kept for quick tab switches (each holds its document)
const store = {
    get(k, d) {
        try {
            const v = machineStorage(window.localStorage).getItem(k);
            return v === null ? d : v === '1';
        }
        catch {
            return d;
        }
    },
    set(k, v) {
        try {
            machineStorage(window.localStorage).setItem(k, v ? '1' : '0');
        }
        catch { /* private window */ }
    },
    /** a project's view (K14): open tabs, the active file, expanded folders, scope, panel, recent files */
    view(project) {
        try {
            return decodeView(machineStorage(window.localStorage).getItem('piper.files.view.' + project));
        }
        catch {
            return null;
        }
    },
    saveView(project, p) {
        try {
            machineStorage(window.localStorage).setItem('piper.files.view.' + project, JSON.stringify(p));
        }
        catch { /* private window, quota */ }
    },
};
export function createFiles(deps) {
    const el = h('div', { class: 'files' });
    const leftEl = h('div', { class: 'fleft' });
    const rightEl = h('div', { class: 'fright' });
    el.append(leftEl, rightEl);
    // Notes: the external root alone - the tree, its toggle and its stored width belong to the real Files view
    const xo = deps.externalOnly;
    /** ⌘C / ⌘X in the tree: what ⌘V pastes (declared before the first draw - rows read it) */
    let clip = null;
    if (xo)
        el.classList.add('ext-only');
    const prepareTreeDrag = (e) => {
        const row = e.target.closest('[data-nav]');
        if (row?.dataset.ext)
            return; // an External row drags onto a project folder only (extDrag), never as text into a prompt
        const path = row?.dataset.nav;
        const abs = path ? absolutePath(path) : '';
        if (row && abs && !row.draggable)
            dragFile(row, abs, project, true);
    };
    leftEl.addEventListener('pointerover', prepareTreeDrag);
    leftEl.addEventListener('pointerdown', prepareTreeDrag);
    if (!xo)
        sideSplitter(el, leftEl, '--tree-w', 'piper.w.tree', 160, 520, 264);
    // a folder outside every project changes behind Piper's back (no session edit event): back in the window, in the
    // browser tab or in Files, its open listings and the shown external file are read again (a newer read wins -
    // reread queues one more). No polling: one listing per expanded External folder, only on those events
    const refreshExt = (shown = false) => {
        if (!project || (!shown && !el.isConnected))
            return;
        const v = view();
        for (const r of v.ext) {
            if (r.missing) {
                void loadExt(r, '', true);
                continue;
            } // back again (a remounted volume)?
            for (const rel of r.expanded)
                if (r.dirs.has(rel))
                    void loadExt(r, rel, true);
        }
        const t = cur();
        if (t && externalSplit(t.path) && t.file && !t.dirty)
            void reread(t, false, false, true);
    };
    window.addEventListener('focus', () => refreshExt());
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible')
        refreshExt(); });
    const views = new Map();
    let project = '';
    let projectReturn = null;
    let narrow = false;
    let treeWide = store.get('piper.files.tree', true);
    let treeNarrow = store.get('piper.files.treen', false);
    let showNoise = store.get('piper.files.noise', false);
    let blameOn = store.get('piper.files.blame', true);
    let useClock = 0;
    let refreshTimer = 0;
    let navSeq = 0;
    let navTarget = ''; // the file a jump / back / forward is opening: its activation is no new history step
    const reading = new WeakMap();
    const saves = new WeakMap();
    const saveQueue = (t) => { let q = saves.get(t); if (!q)
        saves.set(t, q = new SaveQueue()); return q; };
    let httpCur = null;
    // persistent parts of the right side, redrawn on their own
    const tabsEl = h('div', { class: 'ftabs', role: 'tablist' });
    const headEl = h('div', { class: 'fhead' });
    const bannerEl = h('div', { class: 'fbanners' });
    const bodyEl = h('div', { class: 'fbody' });
    const panelEl = h('div', { class: 'fpanel' });
    const statusEl = h('div', { class: 'fstatus' });
    const noteEl = h('div', { class: 'fnotebar hidden' });
    rightEl.append(tabsEl, headEl, bannerEl, bodyEl, noteEl, panelEl, ...(xo?.footer ? [xo.footer] : []), statusEl);
    const idea = { at: 0, ok: false };
    const view = () => {
        let v = views.get(project);
        if (!v) {
            const saved = project ? store.view(project) : null;
            v = { dirs: new Map(), expanded: new Set(['.', ...(saved?.expanded ?? [])]), tabs: [], active: '', scope: saved?.scope ?? 'all', filter: '',
                index: null, hidden: new Set(), policyUnreadable: false, policyError: '', restore: saved?.tabs.length ? saved : null, recent: saved?.recent ?? [], recentAt: new Map(), locs: [],
                back: [], fwd: [], panel: saved?.panel ?? { open: false, tab: 'usages', height: 240 }, usages: null,
                search: { q: '', glob: '', cs: false, word: false, rx: false, result: null, busy: false, cur: -1, all: false, seq: 0, error: '' }, turns: null, edit: null, fsSeq: new Map(), dirSeq: new Map(), agent: new Set(), sel: new Set(), selAnchor: '',
                ext: (saved?.external ?? []).map((e) => extRoot(e.key, e.expanded)), extError: '', extClosed: false };
            views.set(project, v);
        }
        return v;
    };
    /** the view of another project (created empty): sessionEdited records seqs of projects not shown */
    const view0 = (key) => {
        const was = project;
        project = key;
        view();
        project = was;
    };
    const cur = () => { const v = view(); return v.tabs.find((t) => t.path === v.active) ?? null; };
    // A mouse selection in the preview, the editor or a diff goes to the clipboard on release, as the agent
    // TUIs do in the terminal beside it (policy files_copy_on_select). The editor answers for itself: its
    // DOM selection covers only the rendered lines of a long document. With files_copy_on_select_editor off a
    // selection in an editable file is a paste target: the clipboard keeps what ⌘V is meant to put there.
    copyOnSelect({ root: bodyEl, win: window, enabled: () => FILES_FLAGS.copyOnSelect,
        text: () => {
            const sel = window.getSelection();
            const at = sel?.anchorNode ?? null;
            if (!FILES_FLAGS.copyInEditable && selectionEditable(at))
                return '';
            const ed = cur()?.ed;
            if (ed && at && ed.dom.contains(at))
                return ed.selection();
            return sel && at && bodyEl.contains(at) ? sel.toString() : '';
        },
        write: (text) => { void navigator.clipboard?.writeText(text).catch(() => deps.toast(`Copying the selection was blocked by the browser - use ${kbd('⌘C', 'Ctrl')}.`)); } });
    const msg = (e) => String(e instanceof Error ? e.message : e);
    const err = (e) => deps.toast(msg(e));
    const sessionOwns = () => deps.sessionOwns?.(project) !== false;
    const info = () => deps.projects().find((p) => p.key === project);
    const absolutePath = (path) => {
        if (externalSplit(path))
            return externalAbsolute(path);
        const root = view().root || deps.projectPath?.(project) || info()?.path;
        return root ? `${root.replace(/\/$/, '')}/${path}` : '';
    };
    const treeOn = () => (xo ? false : narrow ? treeNarrow : treeWide);
    // hidden only while a file is shown: without one, the tree is the only way in
    const applyTree = () => el.classList.toggle('tree-off', !treeOn() && !!project && !!cur());
    const textOf = (f) => f.lines.map((raw) => raw.slice(raw.indexOf('\t') + 1)).join('\n');
    // editable also while the project's session works (2026-10-07): the save's sha lock catches an edit of
    // Claude's (409: Reload / Overwrite), Claude Code refuses to Edit a file changed since its Read, and a file
    // hidden from Claude cannot be touched by it at all
    const writable = (t) => !!t.file?.sha;
    const roWhy = (t) => (!t.file?.sha ? 'piperd returns no file hash - cannot write' : '');
    /** a path known to be hidden from Claude (K10, S5) */
    const isHidden = (p) => view().hidden.has(p);
    const noteHidden = (t, p, hidden) => {
        const v = view();
        if (hidden)
            v.hidden.add(p);
        else
            v.hidden.delete(p);
        if (t)
            t.hidden = hidden;
    };
    /** S5: an @reference or a note on a file Claude cannot read still goes out, with a warning */
    const warnHidden = (p, what) => {
        if (isHidden(p))
            deps.toast(`${what} - but Claude cannot read ${p.split('/').pop()}: it is hidden from Claude (isolation policy / exclude)`);
        return isHidden(p);
    };
    /** the gutter's note lines of a file: the Git panel's notes of the project's session (K6) */
    const notesOf = (path) => (deps.notes?.(project) ?? []).filter((n) => n.path === path && !n.old);
    /** K14: the project's tabs, folders, scope and panel survive a reload (paths only, try/catch inside) */
    const persist = () => {
        const v = views.get(project);
        if (!project || !v || v.restore)
            return;
        store.saveView(project, { tabs: v.tabs.map((t) => t.path), active: v.active, expanded: [...v.expanded].filter((d) => d !== '.'),
            scope: v.scope, panel: { ...v.panel }, recent: v.recent, external: v.ext.map((r) => ({ key: r.key, expanded: [...r.expanded] })) });
    };
    const changedSet = () => deps.changed(project);
    const markOf = (p) => markAt(deps.marks?.(project), p);
    function setTree(on) {
        if (xo)
            return;
        if (narrow) {
            treeNarrow = on;
            store.set('piper.files.treen', on);
        }
        else {
            treeWide = on;
            store.set('piper.files.tree', on);
        }
        applyTree();
        drawTabs();
        if (on)
            leftEl.querySelector('[data-nav]')?.focus({ preventScroll: true });
    }
    async function loadDir(path) {
        const v = view();
        const dirs = v.dirs;
        const n = (v.dirSeq.get(path) ?? 0) + 1;
        v.dirSeq.set(path, n);
        let same = false;
        try {
            const r = await api.list(project, path);
            // a newer listing of the folder is on its way, or the project's listings were dropped (an inactive project)
            if (v.dirs !== dirs || v.dirSeq.get(path) !== n)
                return;
            if (r.data) {
                same = sameListing(v.dirs.get(path), r.data);
                listed(v, path, r.data);
            }
        }
        catch (e) {
            err(e);
        }
        if (same)
            return; // B2 / K8: stale-while-revalidate - an unchanged folder is not redrawn (rows, scroll, focus stay)
        drawLeft();
        if (!cur() && bodyEl.querySelector('.fe-hub')) {
            clear(bodyEl);
            bodyEl.append(emptyEl());
        }
    }
    const sameListing = (a, b) => !!a && a.truncated === b.truncated
        && !!a.policy_unreadable === !!b.policy_unreadable && JSON.stringify(a.entries) === JSON.stringify(b.entries);
    /** a directory listing arrived: keep it, learn its hidden entries and the policy state (K10, S2) */
    function listed(v, path, d) {
        v.dirs.set(path, d);
        if (d.root)
            v.root = d.root;
        v.policyUnreadable = !!d.policy_unreadable;
        v.policyError = d.policy_error ?? '';
        for (const e of d.entries) {
            const child = path === '.' ? e.name : `${path}/${e.name}`;
            if (e.type === 'file') {
                if (e.hidden)
                    v.hidden.add(child);
                else
                    v.hidden.delete(child);
            }
        }
    }
    function newTab(path) {
        return { path, file: null, text: '', image: '', mode: 'code', marks: null, problems: null, ed: null,
            dirty: false, caret: null, used: ++useClock, scroll: 0, claude: [], remote: null, banner: null, blame: null, blameLoading: false,
            md: null, http: null, hidden: false, epoch: 0, revision: 0 };
    }
    function dropEditor(t) {
        if (t.ed) {
            t.scroll = t.ed.scrollTop();
            t.ed.destroy();
            t.ed = null;
        }
        t.md = null;
    }
    /** the whole file (pages of 5000 lines): the editor needs all of it */
    async function readAll(id, project_ = project) {
        const x = externalSplit(id);
        const key = x ? x.root : project_, path = x ? x.rel : id;
        const r = await api.read(key, path, 0);
        let f = r.data;
        while (f && f.lines.length < f.total_lines) {
            const more = (await api.read(key, path, f.offset + f.lines.length)).data;
            if (!more || !more.lines.length)
                break;
            f = { ...f, lines: [...f.lines, ...more.lines] };
        }
        return f;
    }
    async function open(path, line = 0, quiet = false) {
        const v = view();
        const key = project;
        const nav = quiet ? navSeq : ++navSeq; // B16: only the newest navigation activates its tab
        let t = v.tabs.find((x) => x.path === path) ?? null;
        const fresh = !t;
        const x = externalSplit(path);
        const markdown = langOf(path) === 'md';
        const editMarkdown = markdown && xo?.editMarkdownOnOpen;
        try {
            if (!t) {
                t = newTab(path);
                // an External document / archive opens outside Piper (the card), even when its bytes would read as text
                if (x && OUTSIDE_RE.test(path))
                    t.card = { size: extSize(path), large: false };
                else if (IMAGE_RE.test(path)) {
                    try {
                        t.image = await rawImage(x ? x.root : project, x ? x.rel : path);
                    }
                    catch (e) {
                        if (!x || !(e instanceof ApiError) || e.status === 404)
                            throw e;
                        t.card = { size: extSize(path), large: true };
                    }
                }
                else {
                    let f = null;
                    // an external file with no inline view (binary 415, over the text limit 413): the Download / reveal card
                    try {
                        f = await readAll(path);
                    }
                    catch (e) {
                        if (!x || !(e instanceof ApiError) || (e.status !== 413 && e.status !== 415))
                            throw e;
                        t.card = { size: extSize(path), large: e.status === 413 };
                    }
                    if (!f && !t.card)
                        return;
                    if (f) {
                        t.file = f;
                        t.version = f.version || undefined;
                        t.hidden = !!f.hidden; // the view of the project it was opened in (the user may have switched meanwhile)
                        if (t.hidden)
                            v.hidden.add(path);
                        else
                            v.hidden.delete(path);
                        t.text = textOf(f);
                        if (markdown && !line && !editMarkdown)
                            t.mode = 'preview';
                    }
                }
            }
        }
        catch (e) {
            if (t && !x && deps.changed(key).has(path))
                t.mode = 'diff';
            else {
                if (!quiet)
                    err(e);
                return;
            }
        }
        if (key !== project)
            return;
        if (v.active !== path)
            flush(); // 9.41: the tab left saves its pending edit now
        if (fresh) {
            const twin = v.tabs.find((x) => x.path === path); // a second open of the path finished first
            if (twin)
                t = twin;
            else {
                v.tabs.push(t);
                trimTabs();
            }
        }
        if (quiet || nav !== navSeq)
            return; // restore content / a slow read: never steal a newer explicit navigation (B16)
        if (v.active !== path) {
            rememberLoc();
            navStep(path);
        }
        v.active = path;
        if (!quiet)
            deps.opened?.(project, path, line);
        t.used = ++useClock;
        if (editMarkdown && t.file && t.mode !== 'code') {
            t.mode = 'code';
            schedule(t);
        }
        else if (line && t.mode !== 'code')
            t.mode = 'code';
        if (x) {
            v.extError = '';
            revealExt(x.root, x.rel);
        } // External: the tree opens down to it (a stale "Refused" goes); ⌘P's recent files stay the project's
        else {
            v.recent = [path, ...v.recent.filter((p) => p !== path)].slice(0, RECENT_MAX);
            v.recentAt.set(path, Date.now() / 1000);
            if (v.scope === 'all' && !v.filter)
                reveal(path, false);
        }
        // Keep the active CodeMirror DOM attached when jumping within the same document.
        // Removing it while returning focus from a diff can reset the browser selection to line 1.
        if (line && t.mode === 'code' && t.ed && bodyEl.contains(t.ed.dom)) {
            gotoLineNum(line);
            drawPanel();
        }
        else
            drawRight(line);
        drawLeft();
        if (t.file && fresh) {
            void loadMarks(t);
            void loadProblems(t);
            if (t.hidden)
                drawBanners();
        }
        else if (t.file && !t.dirty)
            void reread(t, false);
    }
    function trimTabs() {
        const v = view();
        while (v.tabs.length > TABS_MAX) {
            const old = v.tabs.filter((t) => t.path !== v.active && !t.dirty).sort((a, b) => a.used - b.used)[0];
            if (!old)
                break;
            forget(old);
        }
    }
    function forget(t) {
        const v = view();
        unschedule(t);
        dropEditor(t);
        if (t.image)
            URL.revokeObjectURL(t.image);
        v.tabs = v.tabs.filter((x) => x !== t);
    }
    /** the app's own confirmation (not window.confirm: it blocks the page and looks foreign); Esc / Cancel = no */
    function ask(title, text, ok, then, counts = '') {
        const yes = h('button', { class: 'danger', onclick: () => { deps.closeModal(); then(); } }, ok);
        deps.modal(title, counts ? h('p', { class: 'mut' }, counts) : null, h('p', {}, showBidi(text)), h('div', { class: 'row fask' }, h('button', { onclick: () => deps.closeModal() }, 'Cancel'), yes));
        yes.focus();
    }
    function closeTab(path, sure = false) {
        const v = view();
        const t = path ? v.tabs.find((x) => x.path === path) : cur();
        if (!t)
            return;
        if (t.dirty && !sure)
            return ask('Discard unsaved changes?', `${externalAbsolute(t.path) || t.path} has changes that are not saved.`, 'Discard', () => closeTab(t.path, true));
        const i = v.tabs.indexOf(t);
        forget(t);
        if (v.active === t.path) {
            const next = v.tabs[Math.min(i, v.tabs.length - 1)];
            v.active = next?.path ?? '';
        }
        drawRight();
        drawLeft();
    }
    /** the tab-closing key: a browser keeps ⌘W for itself, Piper Desktop hands it to the page (report §4.5) */
    const closeKey = () => window.__piperNative ? kbd('⌘W') : '⌥W';
    /** close several tabs (the tab menu, 1e): the saved ones at once, the unsaved ones only after one confirmation */
    function closeTabs(paths) {
        const v = view();
        const tabs = v.tabs.filter((t) => paths.includes(t.path));
        for (const t of tabs)
            if (!t.dirty)
                closeTab(t.path);
        const dirty = tabs.filter((t) => t.dirty);
        if (!dirty.length)
            return;
        const names = dirty.map((t) => externalAbsolute(t.path) || t.path);
        ask('Discard unsaved changes?', `${names.slice(0, 5).join(', ')}${names.length > 5 ? ` and ${names.length - 5} more` : ''} ${names.length === 1 ? 'has' : 'have'} changes that are not saved.`, 'Discard', () => { for (const t of dirty)
            closeTab(t.path, true); });
    }
    /** a tab's context menu (1e): closing and the path - file operations such as Delete stay in the tree */
    function tabMenu(e, t) {
        e.preventDefault();
        const v = view();
        const others = v.tabs.filter((x) => x !== t).map((x) => x.path);
        // IntelliJ's "Close Unmodified": keep what has unsaved edits or git changes
        const unmodified = v.tabs.filter((x) => !x.dirty && (isExt(x) || !isChanged(x))).map((x) => x.path);
        const path = isExt(t) ? externalAbsolute(t.path) : t.path;
        menu({ x: e.clientX, y: e.clientY }, [
            [baseName(t.path)],
            ['Close', closeKey(), () => closeTab(t.path)],
            others.length ? ['Close Others', '', () => closeTabs(others)] : undefined,
            ['Close All', '', () => closeTabs(v.tabs.map((x) => x.path))],
            unmodified.length ? ['Close Unmodified', '', () => closeTabs(unmodified)] : undefined,
            null,
            ['Copy Path', '', () => void navigator.clipboard?.writeText(path).then(() => deps.toast('Copied'))],
        ]);
    }
    function activate(path) {
        const v = view();
        if (v.active === path)
            return;
        ++navSeq; // B16: a slower open() begun before this click no longer takes the activation back
        flush();
        rememberLoc();
        navStep(path);
        v.active = path;
        v.agent.delete(path);
        const t = cur();
        if (t)
            t.used = ++useClock;
        drawRight();
        drawLeft();
        // a tab shown again: the file may have changed meanwhile
        if (t?.file && !t.dirty)
            void reread(t, false);
    }
    /** expand the tree down to a path (its parent directories), loading what is missing */
    function reveal(path, isDir) {
        const v = view();
        const parts = path.split('/');
        for (let i = 1; i <= parts.length - (isDir ? 0 : 1); i++) {
            const d = parts.slice(0, i).join('/');
            v.expanded.add(d);
            if (!v.dirs.has(d))
                void loadDir(d);
        }
    }
    function invalidateIndex(v) {
        delete v.indexRequest;
        v.indexStale = true;
        v.index = null;
    }
    /** the ⌘P index; all = with the excluded tooling folders (K1), kept until it expires */
    async function index(all = false) {
        const v = view();
        if (v.index && Date.now() - v.index.at < 30000 && (v.index.all || !all))
            return v.index.files;
        const request = v.indexRequest = Symbol();
        const r = await fsIndex(project, all, v.indexStale);
        if (v.indexRequest !== request)
            return v.index?.files ?? [];
        delete v.indexStale;
        v.index = { at: Date.now(), files: r.data?.files ?? [], all };
        const hid = new Set(r.data?.hidden ?? []);
        for (const p of v.index.files)
            if (hid.has(p))
                v.hidden.add(p);
            else
                v.hidden.delete(p);
        if (r.data?.policy_unreadable !== undefined)
            v.policyUnreadable = r.data.policy_unreadable;
        if (r.data?.truncated)
            deps.toast('The project has more files than the index holds - find the rest by search');
        return v.index.files;
    }
    // ---------------------------------------------------------------- locations (⌘[ ⌘] and recent locations)
    function here() {
        const t = cur();
        if (!t)
            return null;
        return { path: t.path, line: t.caret?.line ?? 0 };
    }
    function rememberLoc() {
        const t = cur();
        if (!t?.ed || !t.caret)
            return;
        const v = view();
        const text = t.ed.text().split('\n', t.caret.line)[t.caret.line - 1]?.trim() ?? '';
        v.locs = [{ path: t.path, line: t.caret.line, text }, ...v.locs.filter((l) => !(l.path === t.path && Math.abs(l.line - t.caret.line) < 3))].slice(0, LOCS_MAX);
    }
    /** IntelliJ: switching to another file is a step of ⌘[ / ⌘] too; jump / back / forward record their own (navTarget) */
    function navStep(path) {
        const v = view();
        const at = here();
        if (navTarget === path)
            navTarget = '';
        else if (at && at.path !== path) {
            v.back.push(at);
            if (v.back.length > 50)
                v.back.shift();
            v.fwd = [];
        }
    }
    /** push the current place, then open the target (go to definition, results) */
    function jump(path, line) {
        const v = view();
        const at = here();
        if (at) {
            v.back.push(at);
            if (v.back.length > 50)
                v.back.shift();
            v.fwd = [];
        }
        navTarget = path === v.active ? '' : path;
        void open(path, line);
    }
    /** false: no jump of its own to go back to (the GUI's history takes over, policy nav_history) */
    function back() {
        const v = view();
        const b = v.back.pop();
        if (!b)
            return false;
        const at = here();
        if (at)
            v.fwd.push(at);
        navTarget = b.path === v.active ? '' : b.path;
        void open(b.path, b.line);
        return true;
    }
    function forward() {
        const v = view();
        const f = v.fwd.pop();
        if (!f)
            return false;
        const at = here();
        if (at)
            v.back.push(at);
        navTarget = f.path === v.active ? '' : f.path;
        void open(f.path, f.line);
        return true;
    }
    /** a filterable list in the modal: ↑↓ + Enter (⌥Enter = the row's alternative), the rows recomputed by `items` */
    function picker(title, placeholder, items, empty, opts = {}) {
        // a phone has no keyboard shortcuts: no ⌘P in the title, no key-only hints in the rows, no keys foot
        const phone = !!deps.phone?.();
        if (phone) {
            title = phoneNoKeys(title);
            if (opts.foot && isKeyHint(opts.foot)) {
                const { foot: _keys, ...rest } = opts;
                opts = rest;
            }
        }
        const input = h('input', { type: 'search', placeholder, autocomplete: 'off', spellcheck: 'false' });
        const list = h('div', { class: 'plist tall' });
        let rows = [];
        let sel = 0;
        let seq = 0;
        const name = (p) => {
            if (!p.spans?.length)
                return showBidi(p.name);
            const out = [];
            let at = 0;
            for (const [a, b] of p.spans) {
                if (a > at)
                    out.push(showBidi(p.name.slice(at, a)));
                out.push(h('b', { class: 'hit' }, showBidi(p.name.slice(a, b))));
                at = b;
            }
            if (at < p.name.length)
                out.push(showBidi(p.name.slice(at)));
            return out;
        };
        const draw = () => {
            clear(list);
            const shown = opts.sections ? opts.sections(rows) : rows;
            for (const r of shown) {
                if (typeof r === 'string') {
                    list.append(h('div', { class: 'psec' }, r));
                    continue;
                }
                const i = rows.indexOf(r);
                list.append(h('button', {
                    class: 'pitem' + (i === sel ? ' active' : ''), style: r.depth ? `padding-left:${10 + r.depth * 14}px` : undefined,
                    onclick: (event) => { deps.closeModal(); r.run(event); },
                }, h('span', { class: 'name' }, r.tag ? h('span', { class: 'kind' }, r.tag) : null, ...[name(r)].flat(), r.hidden ? hiddenMark() : null), h('span', { class: 'mut mono' }, phone && isKeyHint(r.sub) ? '' : showBidi(r.sub)), r.badge ? h('span', { class: 'pbadge' }, r.badge) : null));
            }
            list.querySelector('.pitem.active')?.scrollIntoView({ block: 'nearest' });
            if (!rows.length)
                list.append(h('p', { class: 'mut' }, empty(input.value)));
        };
        const update = async () => {
            const my = ++seq;
            const r = await Promise.resolve(items(input.value)).catch((e) => { err(e); return []; });
            if (my !== seq)
                return;
            rows = r;
            sel = Math.min(sel, Math.max(0, rows.length - 1));
            draw();
        };
        input.addEventListener('input', () => { sel = 0; void update(); });
        input.addEventListener('keydown', (e) => {
            if (e.key === 'ArrowDown') {
                sel = Math.min(sel + 1, rows.length - 1);
                draw();
                e.preventDefault();
            }
            else if (e.key === 'ArrowUp') {
                sel = Math.max(sel - 1, 0);
                draw();
                e.preventDefault();
            }
            else if (e.key === 'PageDown') {
                sel = Math.min(sel + 10, rows.length - 1);
                draw();
                e.preventDefault();
            }
            else if (e.key === 'PageUp') {
                sel = Math.max(sel - 10, 0);
                draw();
                e.preventDefault();
            }
            else if (e.key === 'Enter') {
                const p = rows[sel];
                if (p) {
                    deps.closeModal();
                    if (e.altKey && p.alt)
                        p.alt();
                    else
                        p.run(e);
                }
                e.preventDefault();
            }
        });
        // the phone's sheet head (S5, boards F1/F2): the title over the project it searches
        const sub = phone && project ? h('p', { class: 'psheet-sub' }, rawProjectKey(project)) : null;
        deps.modal(title, sub, input, list, opts.foot ? h('div', { class: 'pfoot mut small' }, opts.foot) : null);
        input.focus();
        void update();
        return { refresh: () => void update(), value: () => input.value, input };
    }
    function pickProject() {
        const ps = deps.projects().filter((x) => x.exists && refHost(x.key) === refHost(project));
        picker('Project', 'project…', (q) => ps.map((p) => ({ p, s: q.trim() ? score(q, p.key) : 0 }))
            .filter((x) => x.s !== null).sort((a, b) => b.s - a.s)
            .map((x) => ({ name: rawProjectKey(x.p.key), sub: x.p.path, run: () => show(x.p.key) })), () => 'no project');
    }
    // ---------------------------------------------------------------- Search Everywhere ⌘P
    /** all = the index and text search include the excluded tooling folders (K1, offered after an empty result) */
    function quickOpen(initial = '', all = false) {
        if (!project)
            return pickProject();
        const v = view();
        let files = [];
        let symTimer = 0;
        let textTimer = 0;
        let syms = [];
        let symsFor = '';
        let text = null;
        let textFor = '';
        const ref = (p, line) => reference(p, line ? [line, line] : null) + ' ';
        const insertRef = (p, line) => {
            if (!sessionOwns())
                return;
            if (!deps.insert(ref(p, line)))
                deps.toast('No live session of this project');
            else
                warnHidden(p, `Inserted ${p}`);
        };
        const wider = (raw) => (all ? [] : [{ name: 'Search the excluded folders too', sub: 'node_modules, target, .venv, .idea, caches…',
                tag: 'all', run: () => quickOpen(raw, true) }]);
        const openPick = (path, line, event) => {
            if (event && (MAC ? event.metaKey : event.ctrlKey))
                deps.showFiles?.(project);
            jump(path, line);
        };
        const fileRow = (path, line, spans = []) => {
            const slash = path.lastIndexOf('/');
            const name = path.slice(slash + 1);
            const ns = spans.filter(([a]) => a > slash).map(([a, b]) => [a - slash - 1, b - slash - 1]);
            const m = markOf(path);
            return { name, sub: slash > 0 ? leftCut(path.slice(0, slash), 54) : '', spans: ns, badge: m?.letter ?? (/(^|\/)test|Test\./.test(path) ? 'test' : ''),
                hidden: isHidden(path), run: (event) => openPick(path, line, event), alt: () => insertRef(path, line) };
        };
        const symRow = (s, q) => ({ name: s.name, tag: s.kind, sub: `${leftCut(s.path, 48)}:${s.line}`,
            spans: matchSpans(q, s.name) ?? [], hidden: isHidden(s.path), run: (event) => openPick(s.path, s.line, event), alt: () => insertRef(s.path, s.line) });
        const cmdRows = (q) => (deps.commands?.() ?? [])
            .map((c) => ({ c, s: score(q, c.label) })).filter((x) => x.s !== null).sort((a, b) => b.s - a.s)
            .slice(0, 8).map(({ c }) => ({ name: c.label, sub: c.hint ?? '', tag: 'action', spans: matchSpans(q, c.label) ?? [], run: () => c.run() }));
        const textRows = (r) => (r?.matches ?? []).slice(0, 20).map((m) => ({
            name: m.text.trim().slice(0, 120), sub: `${leftCut(m.path, 48)}:${m.line}`, tag: 'text', hidden: !!m.hidden || isHidden(m.path),
            run: (event) => openPick(m.path, m.line, event), alt: () => insertRef(m.path, m.line)
        }));
        const kinds = new Map();
        // the phone opens it from Open file in the tree bar (board F1); the title says that
        const pk = picker(deps.phone?.() ? 'Open file' : kbd('Search everywhere ⌘P'), 'file, #symbol, >action, /text · Foo.java:120', (input) => {
            kinds.clear();
            const qq = quickQuery(input);
            const raw = input.trim();
            const tag = (rows, k) => { for (const r of rows)
                kinds.set(r, k); return rows; };
            if (deps.openPath && (/^file:\/\//i.test(raw) || /^\/(?:[^/]+\/)+[^/]+/.test(raw)))
                return tag([{ name: 'Open path', sub: raw, run: () => deps.openPath(raw) }], 'FILES');
            if (raw.startsWith('>'))
                return tag(cmdRows(raw.slice(1).trim()), 'ACTIONS');
            if (raw.startsWith('/')) {
                const q = raw.slice(1);
                if (q.length < 2)
                    return [];
                if (q !== textFor) {
                    window.clearTimeout(textTimer);
                    textTimer = window.setTimeout(() => {
                        textFor = q;
                        fsGrep(project, usagePattern(q).replace(/\\b/g, ''), '', { all }).then((r) => { text = r.data; pk.refresh(); }).catch(err);
                    }, 250);
                    return tag(textRows(text), 'TEXT');
                }
                return text && !text.matches.length ? tag(wider(input), 'NOTHING FOUND') : tag(textRows(text), 'TEXT');
            }
            if (qq.kind === 'symbol') {
                if (!qq.q)
                    return [];
                if (qq.q !== symsFor) {
                    window.clearTimeout(symTimer);
                    symTimer = window.setTimeout(() => {
                        symsFor = qq.q;
                        api.symbols(project, '', qq.q).then((r) => { syms = r.data?.symbols ?? []; pk.refresh(); }).catch(err);
                    }, 150);
                }
                return tag(syms.slice(0, 60).map((s) => symRow(s, qq.q)), 'SYMBOLS');
            }
            if (!qq.q) {
                // recent locations first (file + line + text), then recent files
                const locs = v.locs.slice(0, 12).map((l) => ({ name: l.path.split('/').pop() ?? l.path, sub: `${l.line} · ${l.text.slice(0, 80)}`,
                    run: (event) => openPick(l.path, l.line, event), alt: () => insertRef(l.path, l.line) }));
                const seen = new Set(v.locs.map((l) => l.path));
                return [...tag(locs, 'RECENT LOCATIONS'), ...tag(v.recent.filter((f) => !seen.has(f)).map((f) => fileRow(f, qq.line)), 'RECENT FILES')];
            }
            const ranked = rankFiles(qq.q, files, { changed: changedSet(), open: new Set(v.tabs.map((t) => t.path)), recent: v.recent }, 40);
            const fileRows = ranked.length || !files.length ? tag(ranked.map((r) => fileRow(r.path, qq.line, r.spans)), 'FILES') : tag(wider(input), 'NO FILE');
            // symbols too when the query looks like a name (debounced, the index ranks exact/prefix first)
            let symRows = [];
            if (qq.q.length >= 3 && !qq.line && !qq.q.includes('/') && !qq.q.includes('.')) {
                if (qq.q !== symsFor) {
                    window.clearTimeout(symTimer);
                    symTimer = window.setTimeout(() => {
                        symsFor = qq.q;
                        api.symbols(project, '', qq.q).then((r) => { syms = r.data?.symbols ?? []; pk.refresh(); }).catch(() => { });
                    }, 200);
                }
                else
                    symRows = tag(syms.filter((s) => TYPE_KINDS.has(s.kind) || s.kind === 'method' || s.kind === 'function').slice(0, 6).map((s) => symRow(s, qq.q)), 'SYMBOLS');
            }
            const acts = qq.q.length >= 3 ? tag(cmdRows(qq.q).slice(0, 3), 'ACTIONS') : [];
            const find = qq.q.length >= 3 ? tag([{ name: `"${qq.q}" in the content of the project`, sub: kbd('⌘⇧F'), tag: 'text',
                    run: () => openSearch(qq.q) }], 'TEXT') : [];
            return [...fileRows, ...symRows, ...acts, ...find];
        }, (input) => {
            const raw = input.trim();
            if (raw.startsWith('/'))
                return raw.length > 2 ? (text ? 'nothing found' : 'searching…') : 'type text after /';
            if (raw.startsWith('>'))
                return 'no action';
            const qq = quickQuery(input);
            if (qq.kind === 'symbol')
                return qq.q ? 'no symbol (index of classes, methods, beans, keys…)' : 'type a symbol name after #';
            return qq.q ? (files.length ? 'nothing found' : 'loading the index…') : 'type part of a name or path · #Symbol · >action · /text';
        }, {
            foot: kbd(`↑↓ select · ⏎ open · ${MAC ? '⌘' : 'Ctrl'}+click / ${MAC ? '⌘' : 'Ctrl+'}⏎ open in Files · ⌥⏎ insert @reference into the prompt · Foo.java:120 line · empty = recent locations`),
            sections: (rows) => {
                const out = [];
                let last = '';
                for (const r of rows) {
                    const k = kinds.get(r) ?? '';
                    if (k && k !== last) {
                        out.push(k);
                        last = k;
                    }
                    out.push(r);
                }
                return out;
            },
        });
        if (initial) {
            pk.input.value = initial;
            pk.refresh();
        }
        index(all).then((f) => { files = f; pk.refresh(); }).catch(err);
    }
    function outlineOf(t) {
        return outline((t.ed ? t.ed.text() : t.text).split('\n'), t.path);
    }
    /** ⌘⇧O: classes, methods, headings of the current file */
    function showOutline() {
        const t = cur();
        if (!t?.file)
            return deps.toast('Open a text file');
        const all = outlineOf(t);
        picker(`Outline ${t.path.split('/').pop()}`, 'filter…', (q) => {
            const rows = q.trim()
                ? all.map((o) => ({ o, s: score(q, o.name) })).filter((x) => x.s !== null)
                    .sort((a, b) => b.s - a.s).map((x) => x.o)
                : all;
            return rows.slice(0, 400).map((o) => ({ name: o.name, tag: o.kind, sub: String(o.line), depth: q.trim() ? 0 : o.depth,
                spans: matchSpans(q, o.name) ?? [], run: () => gotoLineNum(o.line) }));
        }, () => (all.length ? 'nothing found' : 'nothing to outline in this file'));
    }
    function gotoLine() {
        const t = cur();
        if (!t?.file)
            return deps.toast('Open a text file');
        const n = (t.ed ? t.ed.text() : t.text).split('\n').length;
        const input = h('input', { type: 'text', placeholder: `line[:column] (1-${n})`, autocomplete: 'off', inputmode: 'numeric' });
        input.addEventListener('keydown', (e) => {
            if (e.key !== 'Enter')
                return;
            e.preventDefault();
            const lc = parseLineCol(input.value);
            if (!lc) {
                input.classList.add('notfound');
                return;
            }
            deps.closeModal();
            gotoLineNum(Math.max(1, Math.min(lc.line, n)), lc.col);
        });
        deps.modal(kbd('Go to line ⌘L', 'Ctrl'), input);
        input.focus();
    }
    function gotoLineNum(n, column = 1) {
        const t = cur();
        if (!t?.file)
            return;
        if (t.mode === 'preview' && t.md) {
            let best = null;
            t.md.querySelectorAll('[data-line]').forEach((b) => { if (Number(b.dataset.line) <= n)
                best = b; });
            best?.scrollIntoView({ block: 'start' });
            return;
        }
        if (t.mode !== 'code' || !t.ed) {
            t.mode = 'code';
            drawRight(n, column);
            return;
        }
        t.ed.reveal(n, true, column);
        t.ed.focus();
    }
    async function gotoDefinition(name, fromLine) {
        const t = cur();
        if (isExt(t))
            return;
        let hits = [];
        let building = false;
        try {
            const r = (await api.symbols(project, name)).data;
            hits = r?.symbols ?? [];
            building = !!r?.building;
        }
        catch (e) {
            return err(e);
        }
        // a Java/Kotlin constructor is named like its class: in a file that defines the type, the type wins
        const typeFiles = new Set(hits.filter((s) => TYPE_KINDS.has(s.kind)).map((s) => s.path));
        const elsewhere = hits.filter((s) => !(t && s.path === t.path && s.line === fromLine)
            && !(s.kind === 'method' && typeFiles.has(s.path)));
        // clicked the definition itself (or nothing is indexed): its usages, like IntelliJ
        if (!elsewhere.length) {
            // B12: the first scan of a large project runs in the background - an empty answer is not "no definition"
            if (!hits.length)
                deps.toast(building ? `Indexing symbols of the project - searching for usages of "${name}" meanwhile`
                    : `Definition "${name}" is not in the index - searching for usages`);
            return findUsages(name);
        }
        if (elsewhere.length === 1)
            return jump(elsewhere[0].path, elsewhere[0].line);
        const here_ = t?.path ?? '';
        const sorted = [...elsewhere].sort((a, b) => Number(b.path === here_) - Number(a.path === here_));
        picker(`Definitions of ${name} (${sorted.length})`, 'filter…', (q) => sorted
            .filter((s) => !q.trim() || score(q, `${s.path} ${s.text}`) !== null)
            .map((s) => ({ name: s.path.split('/').pop() ?? s.path, tag: s.kind, sub: `${s.path}:${s.line} · ${s.text}`, run: () => jump(s.path, s.line) })), () => 'Nothing matches.');
    }
    // ---------------------------------------------------------------- usages (⌥F7) - the bottom panel
    function findUsages(name) {
        const t = cur();
        if (isExt(t))
            return deps.toast('Find usages searches the project - not a file outside it');
        const n = name ?? (t?.caret?.selText && /^[\w$.-]{1,120}$/.test(t.caret.selText) ? t.caret.selText : t?.caret?.word) ?? '';
        if (!n)
            return deps.toast('Put the caret on an identifier (or select it)');
        const v = view();
        const mine = { title: n, hits: [], cur: -1, busy: true, note: '' };
        v.usages = mine;
        openPanel('usages');
        const key = project;
        void (async () => {
            // IntelliJ's MCP has no references tool: the whole word, case-sensitive
            try {
                const r = (await api.grep(key, usagePattern(n), '', { cs: true, limit: 1000 })).data;
                mine.hits = r?.matches ?? [];
                if (r?.truncated)
                    mine.note = 'truncated - the first 1000';
            }
            catch (e) {
                mine.note = msg(e);
            }
            mine.busy = false;
            // a newer ⌥F7 (or another project) owns the panel now: this answer stays in its own object
            if (key === project && v.usages === mine)
                drawPanel();
        })();
    }
    // ---------------------------------------------------------------- External: folders outside every project
    // Opened by a terminal link or ⌘P Open path to a file / folder outside the projects (main.ts openOutsideFile).
    // Their files are ordinary tabs (id `<root key>//<rel>`, piperd's /api/fs/* with the root key); never git,
    // search, notes or the session's prompt - Copy / Move into the project shown is how the session gets them.
    function extRoot(key, expanded = []) {
        return { key, dirs: new Map(), expanded: new Set(expanded), loading: new Set(), missing: '' };
    }
    const extOf = (key) => view().ext.find((r) => r.key === key);
    const isExt = (t) => !!t && !!externalSplit(t.path);
    const baseName = (p) => p.slice(p.lastIndexOf('/') + 1) || p;
    /** the size of an External file from its folder's listing (null = not listed) */
    function extSize(id) {
        const x = externalSplit(id);
        const r = x && extOf(x.root);
        if (!x || !r)
            return null;
        const slash = x.rel.lastIndexOf('/');
        const e = r.dirs.get(slash < 0 ? '' : x.rel.slice(0, slash))?.entries.find((d) => d.name === x.rel.slice(slash + 1));
        return typeof e?.size === 'number' ? e.size : null;
    }
    async function loadExt(r, rel, quiet = false) {
        if (r.loading.has(rel))
            return;
        const key = project;
        r.loading.add(rel);
        try {
            const d = (await api.list(r.key, rel || '.')).data;
            if (d) {
                r.dirs.set(rel, d);
                if (!rel)
                    r.missing = '';
            }
        }
        catch (e) {
            if (!rel) {
                r.missing = msg(e);
                r.dirs.clear();
            }
            else {
                r.dirs.delete(rel);
                r.expanded.delete(rel);
                if (!quiet)
                    err(e);
            }
        }
        finally {
            r.loading.delete(rel);
        }
        if (key === project)
            drawLeft();
    }
    /** the External tree opened down to a file / folder of a root */
    function revealExt(root, rel) {
        const r = extOf(root);
        if (!r)
            return;
        const parts = rel ? rel.split('/') : [];
        for (let i = 0; i < parts.length; i++) {
            const d = parts.slice(0, i).join('/');
            r.expanded.add(d);
            if (!r.dirs.has(d))
                void loadExt(r, d);
        }
    }
    /** a file / folder outside the projects into the External group of the shown project, the file as a tab */
    async function openExternal(root, rel, line = 0) {
        const v = view();
        let r = extOf(root);
        if (!r) {
            r = extRoot(root);
            v.ext.push(r);
        }
        v.extError = '';
        v.extClosed = false;
        r.expanded.add('');
        revealExt(root, rel);
        await loadExt(r, '');
        if (rel)
            await open(externalId(root, rel), line);
        else {
            if (!treeOn())
                setTree(true);
            drawLeft();
            focusRow(externalId(root, ''));
        }
        persist();
    }
    /** a path piperd refuses to show (Piper's state, the agents' homes, an extension's protected folder) */
    function externalRefused(text) {
        view().extError = text;
        if (!treeOn())
            setTree(true);
        drawLeft();
    }
    /** × of a root row: its tabs close (unsaved ones ask first), the folder leaves the group - nothing on disk changes */
    function removeExt(key, sure = false) {
        const v = view();
        const mine = v.tabs.filter((t) => externalSplit(t.path)?.root === key);
        if (!sure && mine.some((t) => t.dirty)) {
            return ask('Discard unsaved changes?', `${mine.filter((t) => t.dirty).map((t) => baseName(t.path)).join(', ')} - changes that are not saved.`, 'Discard', () => removeExt(key, true));
        }
        for (const t of mine)
            forget(t);
        if (mine.some((t) => t.path === v.active))
            v.active = v.tabs.at(-1)?.path ?? '';
        v.ext = v.ext.filter((r) => r.key !== key);
        v.extError = '';
        drawRight();
        drawLeft();
    }
    /** External rows drag onto a project folder (copy, ⌥ = move) - a custom type only, never text for a prompt */
    const EXT_DRAG = 'application/x-piper-external';
    function extDrag(row, id) {
        if (matchMedia('(pointer: coarse)').matches)
            return; // not on a phone: the ⋯ menu copies / moves there
        row.draggable = true;
        row.addEventListener('dragstart', (e) => {
            if (!e.dataTransfer)
                return;
            e.dataTransfer.setData(EXT_DRAG, id);
            e.dataTransfer.effectAllowed = 'copyMove';
        });
    }
    // ------------------------------------------------------------ drag & drop in the tree (IntelliJ's project view)
    // a project row onto a folder moves it (⌥ copies), Finder files / folders onto a folder are copied in (uploaded),
    // an External row is copied (⌥ moves) - the target folder is highlighted while the pointer is over it
    const dragKind = (e) => {
        const t = e.dataTransfer?.types ?? [];
        return t.includes(TREE_DRAG) ? 'tree' : t.includes(EXT_DRAG) ? 'ext' : t.includes('Files') ? 'files' : null;
    };
    const dropAt = (e) => {
        const kind = dragKind(e);
        if (!kind || xo || !project)
            return null;
        const row = e.target.closest('[data-nav]');
        if (row?.dataset.ext)
            return null;
        const box = e.target.closest('.tree:not(.fext)');
        if (!row && !box)
            return null;
        const dir = dropDir(row?.dataset.nav, row?.dataset.dir === '1');
        // the highlight is the folder the drop lands in: its own row, or the whole tree for the root
        const mark = dir === '.' ? box ?? leftEl : leftEl.querySelector(`.tnode[data-nav="${CSS.escape(dir)}"]`) ?? row;
        return { kind, dir, mark };
    };
    let treeDragFrom = '';
    leftEl.addEventListener('dragstart', (e) => {
        const row = e.target.closest('[data-nav]');
        treeDragFrom = '';
        if (!row || row.dataset.ext || !e.dataTransfer || e.defaultPrevented || !project)
            return;
        treeDragFrom = row.dataset.nav ?? '';
        e.dataTransfer.setData(TREE_DRAG, JSON.stringify({ project, path: treeDragFrom, paths: selFor(treeDragFrom) }));
        e.dataTransfer.effectAllowed = 'copyMove';
    });
    leftEl.addEventListener('dragend', () => { treeDragFrom = ''; leftEl.querySelectorAll('.droptarget').forEach((x) => x.classList.remove('droptarget')); });
    leftEl.addEventListener('dragover', (e) => {
        const d = dropAt(e);
        if (!d)
            return;
        if (d.kind === 'tree' && treeDragFrom && moveRefused(treeDragFrom, d.dir) && !e.altKey) {
            e.dataTransfer.dropEffect = 'none';
            leftEl.querySelectorAll('.droptarget').forEach((x) => x.classList.remove('droptarget')); // no folder lit where it cannot land
            return;
        }
        e.preventDefault();
        e.dataTransfer.dropEffect = d.kind === 'tree' ? (e.altKey ? 'copy' : 'move') : d.kind === 'ext' ? (e.altKey ? 'move' : 'copy') : 'copy';
        leftEl.querySelectorAll('.droptarget').forEach((x) => { if (x !== d.mark)
            x.classList.remove('droptarget'); });
        d.mark?.classList.add('droptarget');
    });
    leftEl.addEventListener('dragleave', (e) => {
        if (!leftEl.contains(e.relatedTarget))
            leftEl.querySelectorAll('.droptarget').forEach((x) => x.classList.remove('droptarget'));
    });
    leftEl.addEventListener('drop', (e) => {
        const d = dropAt(e);
        leftEl.querySelectorAll('.droptarget').forEach((x) => x.classList.remove('droptarget'));
        if (!d)
            return;
        e.preventDefault();
        if (d.kind === 'ext') {
            const id = e.dataTransfer.getData(EXT_DRAG);
            if (externalSplit(id))
                void transfer(id, e.altKey ? 'move' : 'copy', d.dir);
            return;
        }
        if (d.kind === 'tree') {
            let from = {};
            try {
                from = JSON.parse(e.dataTransfer.getData(TREE_DRAG));
            }
            catch {
                return;
            }
            if (from.project !== project || !from.path)
                return deps.toast('Drag between projects: copy the file, open the other project and paste it');
            const paths = from.paths?.length ? from.paths : [from.path];
            void (e.altKey ? copyInto(paths, d.dir) : moveInto(paths, d.dir));
            return;
        }
        void dropFiles(e.dataTransfer, d.dir);
    });
    // ------------------------------------------------------------ tab bar drag (IntelliJ): a tab dragged along the bar
    // lands before the tab under the pointer's left half (the mark shows where); Piper Desktop drags a file out natively,
    // so a tab dropped back onto the bar comes as a file - its path (pathFor) finds the tab and it is the same reorder
    const tabDrop = (e) => {
        const types = e.dataTransfer?.types ?? [];
        if (!types.includes(TAB_DRAG) && !types.includes('Files'))
            return null;
        const tabs = [...tabsEl.querySelectorAll('.ftab')];
        if (!tabs.length)
            return null;
        const at = tabDropIndex(tabs.map((t) => { const r = t.getBoundingClientRect(); return r.left + r.width / 2; }), e.clientX);
        return { at, mark: tabs[Math.min(at, tabs.length - 1)] ?? null, after: at >= tabs.length };
    };
    const unmarkTabs = () => tabsEl.querySelectorAll('.dropat, .dropafter').forEach((x) => x.classList.remove('dropat', 'dropafter'));
    tabsEl.addEventListener('dragover', (e) => {
        const d = tabDrop(e);
        if (!d)
            return;
        e.preventDefault();
        // a drop effect the source does not allow makes the browser cancel the drop
        e.dataTransfer.dropEffect = /move|all|uninitialized/i.test(e.dataTransfer.effectAllowed) ? 'move' : 'copy';
        unmarkTabs();
        d.mark?.classList.add(d.after ? 'dropafter' : 'dropat');
    });
    tabsEl.addEventListener('dragleave', (e) => { if (!tabsEl.contains(e.relatedTarget))
        unmarkTabs(); });
    tabsEl.addEventListener('dragend', unmarkTabs);
    tabsEl.addEventListener('drop', (e) => {
        const d = tabDrop(e);
        unmarkTabs();
        if (!d)
            return;
        e.preventDefault();
        e.stopPropagation();
        const v = view();
        let path = e.dataTransfer.getData(TAB_DRAG);
        if (!path) {
            const f = e.dataTransfer.files[0];
            const abs = f ? window.__piperNative?.pathFor?.(f) ?? '' : '';
            path = v.tabs.find((t) => abs && absolutePath(t.path) === abs)?.path ?? '';
            if (!path)
                return deps.toast('To copy files into the project, drop them onto a folder in the tree');
        }
        const from = v.tabs.findIndex((t) => t.path === path);
        if (from < 0)
            return;
        v.tabs = moveItem(v.tabs, from, d.at);
        persist();
        drawTabs();
    });
    // a tree row dropped onto the editor or the tab bar opens it (IntelliJ) - CodeMirror would type its path into
    // the open file and autosave that (found by a real-mouse audit); capture phase, so the editor never sees the drop
    const treeOpenDrop = (el) => {
        el.addEventListener('dragover', (e) => {
            if (!e.dataTransfer?.types.includes(TREE_DRAG))
                return;
            e.preventDefault();
            e.stopPropagation();
            e.dataTransfer.dropEffect = 'copy';
        }, true);
        el.addEventListener('drop', (e) => {
            if (!e.dataTransfer?.types.includes(TREE_DRAG))
                return;
            e.preventDefault();
            e.stopPropagation();
            unmarkTabs();
            let from = {};
            try {
                from = JSON.parse(e.dataTransfer.getData(TREE_DRAG));
            }
            catch {
                return;
            }
            if (from.project !== project)
                return;
            const isDir = (p) => leftEl.querySelector(`.tnode[data-nav="${CSS.escape(p)}"]`)?.dataset.dir === '1';
            const files = (from.paths?.length ? from.paths : from.path ? [from.path] : []).filter((p) => !isDir(p));
            void (async () => { for (const p of files)
                await open(p); })();
        }, true);
    };
    treeOpenDrop(bodyEl);
    treeOpenDrop(tabsEl);
    // ------------------------------------------------------------ tree selection (IntelliJ's project view)
    // ⇧-click / ⇧↑↓ select a range of the shown rows, ⌘-click (Ctrl elsewhere) one more, ⌘A all; Cut / Copy / Paste,
    // Delete, drag and the menu act on the whole selection. Shown only for more than one row - one row is the focus
    const treeRows = () => [...leftEl.querySelectorAll('.tree [data-nav]')].filter((r) => !r.dataset.ext);
    const selCls = (path) => {
        const v = view();
        return (v.sel.size > 1 && v.sel.has(path) ? ' sel' : '') + (clip?.cut && clip.project === project && clip.paths.includes(path) ? ' cut' : '');
    };
    function setSel(sel, anchor) {
        const v = view();
        v.sel = sel;
        v.selAnchor = anchor;
        for (const r of treeRows())
            r.classList.toggle('sel', sel.size > 1 && sel.has(r.dataset.nav ?? ''));
    }
    /** what an action on this row works on: the whole selection when the row is in it, else the row alone */
    function selFor(path) {
        const v = view();
        return v.sel.size > 1 && v.sel.has(path) ? topLevel([...v.sel]) : [path];
    }
    leftEl.addEventListener('click', (e) => {
        const row = e.target.closest('.tree [data-nav]');
        if (!row || row.dataset.ext || e.target.closest('.tmore') || !project)
            return;
        const p = row.dataset.nav ?? '';
        const v = view();
        if (e.shiftKey || (MAC ? e.metaKey : e.ctrlKey)) {
            // a modified click only selects: no file opens, no folder toggles
            e.preventDefault();
            e.stopPropagation();
            if (e.shiftKey) {
                const a = v.selAnchor || v.active || p;
                setSel(rangeSel(treeRows().map((r) => r.dataset.nav ?? ''), a, p), a);
            }
            else
                setSel(toggleSel(v.sel, p, v.active), p);
            row.focus();
        }
        else
            setSel(new Set([p]), p);
    }, true);
    /** ⌘C / ⌘X: the selected items wait for ⌘V on a folder (the paths go to the clipboard as text too) */
    function clipSet(paths, cut) {
        clip = { project, paths, cut };
        for (const r of treeRows())
            r.classList.toggle('cut', cut && paths.includes(r.dataset.nav ?? ''));
        void navigator.clipboard?.writeText(paths.join('\n')).catch(() => undefined);
        deps.toast(`${cut ? 'Cut' : 'Copied'} ${selLabel(paths)} - ${kbd('⌘V')} on a folder ${cut ? 'moves it there' : 'pastes a copy'}`);
    }
    async function paste(path, isDir) {
        const c = clip;
        if (!c)
            return deps.toast(`Nothing to paste - ${kbd('⌘C')} or ${kbd('⌘X')} files in the tree first`);
        if (c.project !== project)
            return deps.toast('Pasting into another project: drag the files from Finder instead');
        const dir = dropDir(path, isDir);
        if (!c.cut)
            return copyInto(c.paths, dir);
        clip = null;
        for (const r of treeRows())
            r.classList.remove('cut');
        return moveInto(c.paths, dir);
    }
    /** ⌫ on a selection: one question, everything to Piper's trash, one Undo restores it all */
    async function delMany(paths, sure = false) {
        const v = view();
        const under = (t, ps) => ps.some((p) => t.path === p || t.path.startsWith(p + '/'));
        if (v.tabs.some((t) => t.dirty && under(t, paths)))
            return deps.toast('An open file there has unsaved changes - save or discard them first');
        if (!sure)
            return ask(`Delete ${paths.length} items?`, `${paths.slice(0, 6).join(', ')}${paths.length > 6 ? ', …' : ''} - they go to Piper's trash (Undo in the next message).`, 'Delete', () => void delMany(paths, true));
        const key = project;
        const rows = treeRows().map((x) => x.dataset.nav ?? '');
        const gone = [];
        for (const p of paths) {
            try {
                gone.push([p, (await api.fsDelete(key, p)).data?.trash ?? '']);
            }
            catch (e) {
                deps.toast(`Not deleted: ${p}: ${msg(e)}`);
                break;
            }
        }
        if (!gone.length)
            return;
        const done = gone.map(([p]) => p);
        for (const t of v.tabs.filter((x) => under(x, done)))
            forget(t);
        if (!v.tabs.some((t) => t.path === v.active))
            v.active = v.tabs[0]?.path ?? '';
        const dirs = [...new Set(done.map(parentOf))];
        for (const d of dirs)
            await refreshDir(d);
        invalidateIndex(v);
        setSel(new Set(), '');
        deps.gitChanged?.(key);
        drawRight();
        if (key === project)
            focusRow(rows.find((r) => rows.indexOf(r) > rows.indexOf(done.at(-1)) && !done.some((p) => r === p || r.startsWith(p + '/'))), parentOf(done[0]));
        undoToast(`Deleted ${selLabel(done)} → Piper's trash`, async () => {
            for (const [, t] of gone)
                if (t)
                    await api.fsRestore(key, t);
            for (const d of dirs)
                await refreshDir(d);
            deps.gitChanged?.(key);
            deps.toast(`Restored ${selLabel(done)}`);
        });
    }
    /** tree rows dropped onto a folder (or cut and pasted): moved there (IntelliJ F6 without the dialog), one Undo for all */
    async function moveInto(paths, dir) {
        const todo = paths.filter((p) => !moveRefused(p, dir));
        if (!todo.length)
            return;
        const done = [];
        for (const from of todo) {
            const to = movedTo(from, dir);
            try {
                await renamePath(from, to, true);
                done.push([from, to]);
            }
            catch (e) {
                deps.toast(`Not moved: ${from}: ${msg(e)}`);
                break;
            }
        }
        if (!done.length)
            return;
        setSel(new Set(), '');
        for (const [, to] of done)
            reveal(to, view().dirs.has(to));
        drawLeft();
        undoToast(`Moved ${selLabel(done.map(([f]) => f))} to ${dir === '.' ? 'the project root' : dir}`, async () => {
            for (const [from, to] of [...done].reverse())
                await renamePath(to, from, true);
            for (const [from] of done)
                reveal(from, view().dirs.has(from));
            drawLeft();
        }, false);
    }
    /** ⌥ + drop, ⌘C ⌘V, F5 on a folder: copies there ("name copy.ext" when the name is taken), one Undo for all */
    async function copyInto(paths, dir) {
        const key = project;
        const made = [];
        for (const from of paths) {
            try {
                const r = (await call('POST', '/api/fs/transfer', { from: { project: rawProjectKey(key), path: from }, to: { project: rawProjectKey(key), dir },
                    mode: 'copy', conflict: 'keep-both', dry: false }, undefined, 0, refHost(key))).data;
                if (r)
                    made.push(r);
            }
            catch (e) {
                deps.toast(`Not copied: ${from}: ${msg(e)}`);
                break;
            }
            if (key !== project)
                return;
        }
        if (!made.length || key !== project)
            return;
        invalidateIndex(view());
        for (const d of new Set(made.map((r) => parentOf(r.path))))
            await refreshDir(d);
        for (const r of made)
            reveal(r.path, r.kind === 'dir');
        setSel(new Set(made.map((r) => r.path)), made[0].path);
        drawLeft();
        deps.gitChanged?.(key);
        const dests = made.map((r) => r.path);
        undoToast(`Copied ${paths.length === 1 ? baseName(paths[0]) + ' to ' + dests[0] : selLabel(dests) + ' to ' + (dir === '.' ? 'the project root' : dir)}`, async () => {
            for (const p of dests)
                await api.fsDelete(key, p);
            for (const d of new Set(dests.map(parentOf)))
                await refreshDir(d);
        }, false);
    }
    /** Finder / desktop files and folders dropped onto a folder: copied in (uploaded); a file of this checkout
     *  dragged out by Piper Desktop and back is moved instead. Names taken: Keep both / Replace / Cancel. */
    async function dropFiles(dt, dir, conflict, ready) {
        const key = project;
        let items;
        try {
            items = ready ?? await collectDropped(dt, window.__piperNative?.pathFor);
        }
        catch (e) {
            return deps.toast(`Not copied: ${msg(e)}`);
        }
        if (!items.length || key !== project)
            return;
        const root = (view().root || deps.projectPath?.(key) || info()?.path || '').replace(/\/$/, '');
        const inside = root ? items.filter((x) => !x.rel.includes('/') && x.abs?.startsWith(root + '/')) : [];
        if (inside.length && inside.length === items.filter((x) => !x.rel.includes('/')).length) {
            return moveInto(inside.map((x) => x.abs.slice(root.length + 1)), dir);
        }
        let taken = new Set();
        try {
            taken = new Set((await api.list(key, dir)).data?.entries.map((x) => x.name) ?? []);
        }
        catch { /* the upload says */ }
        const clash = clashes(items, taken);
        if (clash.length && !conflict) {
            const box = h('div', { class: 'row fask' }, h('button', { onclick: () => deps.closeModal() }, 'Cancel'), h('button', { onclick: () => { deps.closeModal(); void dropFiles(dt, dir, 'keep-both', items); } }, 'Keep both'), h('button', { class: 'danger', onclick: () => { deps.closeModal(); void dropFiles(dt, dir, 'replace', items); } }, 'Replace'));
            deps.modal(`${clash.length === 1 ? clash[0] : clash.length + ' items'} already in ${dir === '.' ? 'the project root' : dir}`, h('p', {}, 'Keep both adds "copy" to the new name; Replace moves the old one to Piper\'s trash first (Undo restores it).'), box);
            return;
        }
        const at = (rel) => `${dir === '.' ? '' : dir + '/'}${rel}`;
        const files = items.filter((x) => !x.dir).length;
        deps.toast(`Copying ${files} ${files === 1 ? 'file' : 'files'} into ${dir === '.' ? 'the project root' : dir}…`);
        const made = [], trash = [];
        // a top-level folder renamed by Keep both: its children follow
        const renamed = new Map();
        const place = (rel) => { const top = rel.split('/')[0]; const r = renamed.get(top); return at(r ? r + rel.slice(top.length) : rel); };
        try {
            for (const x of items) {
                if (key !== project)
                    return;
                const top = !x.rel.includes('/');
                if (x.dir) {
                    let path = place(x.rel);
                    if (top && clash.includes(x.rel)) {
                        if (conflict === 'replace') {
                            const r = (await api.fsDelete(key, path)).data;
                            if (r?.trash)
                                trash.push(r.trash);
                        }
                        else {
                            let n = 1, name = `${x.rel} copy`;
                            while (taken.has(name))
                                name = `${x.rel} copy ${++n}`;
                            renamed.set(x.rel, name);
                            path = at(name);
                        }
                    }
                    await api.fsCreate(key, path, 'dir');
                    if (top)
                        made.push(path);
                }
                else {
                    const r = await fsUpload(key, place(x.rel), x.file, top ? conflict ?? 'fail' : 'fail', refHost(key));
                    if (top)
                        made.push(r.path);
                    if (r.trash)
                        trash.push(r.trash);
                }
            }
        }
        catch (e) {
            deps.toast(`Not copied: ${msg(e)}`);
        }
        if (key !== project)
            return;
        invalidateIndex(view());
        await refreshDir(dir);
        if (made[0])
            reveal(made[0], items.find((x) => !x.rel.includes('/'))?.dir ?? false);
        drawLeft();
        deps.gitChanged?.(key);
        if (made.length)
            undoToast(`Copied ${made.length === 1 ? baseName(made[0]) : made.length + ' items'} into ${dir === '.' ? 'the project root' : dir}`, async () => {
                for (const p of made)
                    await api.fsDelete(key, p);
                for (const t of trash)
                    await api.fsRestore(key, t);
                await refreshDir(dir);
            }, false);
    }
    /** the folders of the shown project (the index's and the listed ones, empty ones too) */
    async function projectDirs() {
        const v = view();
        const files = await index();
        const listedDirs = [...v.dirs.entries()].flatMap(([d, l]) => l.entries.filter((e) => e.type === 'dir' && !e.link).map((e) => (d === '.' ? e.name : `${d}/${e.name}`)));
        return dirsOf(files, [...v.dirs.keys(), ...listedDirs]);
    }
    /** Copy / Move an External file or folder into the shown project: the destination, a dry run (counts, a name
     *  taken), Keep both / Replace, the Move confirmation, then the transfer and an Undo toast */
    async function transfer(id, mode, dir) {
        const x = externalSplit(id);
        if (!x || !x.rel || !project)
            return;
        const v = view();
        const dirty = v.tabs.find((t) => (t.path === id || t.path.startsWith(id + '/')) && t.dirty);
        if (dirty)
            return deps.toast(`${baseName(dirty.path)} has unsaved changes - save or discard them first`);
        if (refHost(x.root) !== refHost(project))
            return deps.toast(`${baseName(x.rel)} is on another computer than ${rawProjectKey(project)} - open a project of that computer`);
        const name = baseName(x.rel);
        if (dir === undefined) {
            let dirs;
            try {
                dirs = await projectDirs();
            }
            catch (e) {
                return err(e);
            }
            const verb = mode === 'copy' ? 'Copy' : 'Move';
            picker(`${verb} ${name} to…`, 'target folder…', (q) => {
                const r = q.trim() ? rankFiles(q, dirs, {}, 60).map((d) => d.path) : dirs.slice(0, 60);
                return r.map((d) => ({ name: d === '.' ? '(project root)' : d, sub: '', run: () => void transfer(id, mode, d) }));
            }, () => 'no such folder - create it first (⌥⇧N in the tree)', { foot: `${mode === 'copy' ? 'Copies' : 'Moves'} into ${rawProjectKey(project)} - the copy becomes visible to the session.` });
            return;
        }
        const key = project;
        const host = refHost(key);
        const body = (conflict, dry) => ({ from: { project: envRef(x.root).raw, path: x.rel }, to: { project: rawProjectKey(key), dir }, mode, conflict, dry });
        let plan;
        try {
            plan = (await call('POST', '/api/fs/transfer', body('fail', true), undefined, 0, host)).data;
        }
        catch (e) {
            return deps.toast(`Not ${mode === 'copy' ? 'copied' : 'moved'}: ${msg(e)}`);
        }
        if (!plan)
            return;
        const where = `${rawProjectKey(key)}${dir === '.' ? '' : '/' + dir}`;
        const go = (conflict) => {
            if (mode === 'copy')
                return void run(conflict);
            const folder = plan.kind === 'dir';
            ask(`Move ${name} into ${where}?`, folder ? 'The originals go to Piper\'s trash and the copies become visible to the session.'
                : 'The original goes to Piper\'s trash and the copy becomes visible to the session.', 'Move', () => void run(conflict), folder ? `${plan.files} ${plan.files === 1 ? 'file' : 'files'} · ${sizeText(plan.bytes)}` : '');
        };
        const run = async (conflict) => {
            let r;
            try {
                r = (await call('POST', '/api/fs/transfer', body(conflict, false), undefined, 0, host)).data;
            }
            catch (e) {
                return deps.toast(`Not ${mode === 'copy' ? 'copied' : 'moved'}: ${msg(e)}`);
            }
            if (!r)
                return;
            v.extError = ''; // a stale "Refused: …" of the External group: this action went through
            const dest = r.path;
            if (key === project) {
                invalidateIndex(v);
                await refreshDir(parentOf(dest));
                reveal(dest, r.kind === 'dir');
            }
            deps.gitChanged?.(key);
            const src = extOf(x.root);
            if (mode === 'move') {
                // the open tabs of the moved file / folder follow it into the project (they lose the External chip)
                for (const t of [...v.tabs]) {
                    if (t.path !== id && !t.path.startsWith(id + '/'))
                        continue;
                    if (t.card) {
                        if (v.active === t.path)
                            v.active = '';
                        forget(t);
                        continue;
                    }
                    const np = dest + t.path.slice(id.length);
                    if (v.active === t.path)
                        v.active = np;
                    t.path = np;
                    if (t.file)
                        void reread(t, false);
                }
                if (src)
                    void loadExt(src, parentOf(x.rel) === '.' ? '' : parentOf(x.rel), true);
                drawRight();
            }
            drawLeft();
            const undo = async () => {
                await api.fsDelete(key, dest);
                if (r.replaced)
                    await api.fsRestore(key, r.replaced);
                if (mode === 'move' && r.trash) {
                    await api.fsRestore(x.root, r.trash);
                    for (const t of v.tabs)
                        if (t.path === dest || t.path.startsWith(dest + '/')) {
                            const back = id + t.path.slice(dest.length);
                            if (v.active === t.path)
                                v.active = back;
                            t.path = back;
                            if (t.file)
                                void reread(t, false);
                        }
                    if (src)
                        await loadExt(src, parentOf(x.rel) === '.' ? '' : parentOf(x.rel), true);
                }
                await refreshDir(parentOf(dest));
                deps.gitChanged?.(key);
                if (key === project) {
                    drawRight();
                    drawLeft();
                }
                // routine outcomes: the Files toast only, not Recent alerts (errors still go through deps.toast)
                undoToast(transferUndoText(mode, dest, name, !!r.replaced), null, false);
            };
            undoToast(mode === 'copy' ? `Copied to ${dest} - now visible to the session` : `Moved to ${dest} - original in Piper's trash`, undo, false);
        };
        if (!plan.conflict)
            return go('fail');
        // the name is taken in the project: Keep both (piperd names it "name copy.ext") or Replace (the old one to the trash)
        const keep = h('button', { class: 'primary', onclick: () => { deps.closeModal(); go('keep-both'); } }, 'Keep both');
        deps.modal(`${plan.path} already exists`, h('p', {}, showBidi(`Keep both saves the copy as ${baseName(plan.keep_both ?? '')}. Replace moves the existing ${plan.path} to Piper's trash.`)), h('div', { class: 'row' }, h('button', { onclick: () => deps.closeModal() }, 'Cancel'), keep, h('button', { class: 'danger', onclick: () => { deps.closeModal(); go('replace'); } }, 'Replace')));
        keep.focus();
    }
    /** the context menu of an External row / tab (design 10) */
    async function extMenu(e, id, isDir) {
        if (e instanceof MouseEvent)
            e.preventDefault();
        const x = externalSplit(id);
        if (!x)
            return;
        const abs = externalAbsolute(id);
        const owner = project;
        const native = (await nativeItems(abs, isDir)).filter((it) => it && it.length > 1);
        if (project !== owner)
            return;
        menu(e instanceof MouseEvent ? { x: e.clientX, y: e.clientY } : e, [
            [x.rel ? baseName(x.rel) + (isDir ? '/' : '') : externalRootPath(x.root)],
            !isDir ? ['Open', '⏎', () => void open(id)] : undefined,
            x.rel ? ['Copy to project…', '', () => void transfer(id, 'copy')] : undefined,
            x.rel ? ['Move to project…', 'F6', () => void transfer(id, 'move')] : undefined,
            null,
            ['Copy absolute path', '⌥⇧C', () => void navigator.clipboard?.writeText(abs).then(() => deps.toast('Copied'))],
            // Notes has no banner with Save as… (the phone has no Reveal either): a copy through the browser or the desktop app's dialog
            xo && !isDir && x.rel ? ['Save as…', '', () => void downloadFile(x.root, x.rel).catch((err) => deps.toast(err instanceof Error ? err.message : String(err)))] : undefined,
            ...native,
            ...(xo ? [] : [null, ['Remove from External', '', () => removeExt(x.root)]]),
        ]);
    }
    function extRows(r, rel, depth) {
        const d = r.dirs.get(rel);
        const pad = `padding-left:${depth * 12 + 8}px`;
        if (!d) {
            if (!r.loading.has(rel))
                void loadExt(r, rel);
            return [h('div', { class: 'tnode mut', style: pad }, 'loading…')];
        }
        if (!d.entries.length)
            return [h('div', { class: 'tnode mut', style: pad }, 'empty folder')];
        const out = [];
        const entries = [...d.entries].sort((a, b) => (a.type === b.type ? 0 : a.type === 'dir' ? -1 : 1));
        for (const e of entries) {
            const child = rel ? `${rel}/${e.name}` : e.name;
            const id = externalId(r.key, child);
            if (e.type !== 'dir') {
                const row = fileRow(id, e.name, depth);
                row.dataset.ext = '1';
                extDrag(row, id);
                out.push(row);
                continue;
            }
            const isOpen = r.expanded.has(child);
            const row = h('button', {
                class: 'tnode dir', style: pad, title: showBidi(externalAbsolute(id)), 'data-nav': id, 'data-ext': '1', 'data-depth': depth, 'data-dir': '1', 'data-open': isOpen ? '1' : '',
                onclick: () => { if (isOpen)
                    r.expanded.delete(child);
                else {
                    r.expanded.add(child);
                    if (!r.dirs.has(child))
                        void loadExt(r, child);
                } drawLeft(); },
                oncontextmenu: (ev) => void extMenu(ev, id, true),
            }, h('span', { class: 'chev' + (isOpen ? ' open' : '') }), icon(e.name, true, isOpen), h('span', { class: 'nm' }, showBidi(e.name)));
            extDrag(row, id);
            out.push(row);
            if (isOpen)
                out.push(...extRows(r, child, depth + 1));
        }
        if (d.truncated)
            out.push(h('div', { class: 'tnode mut fext-note', style: pad }, 'Only the first 1,000 entries are shown. Open a subfolder to continue.'));
        return out;
    }
    /** the External group under the project tree (design 01 / 07 / 09a); null = no folder opened */
    function extGroup(q) {
        const v = view();
        if (!v.ext.length && !v.extError)
            return null;
        const box = h('div', { class: 'tree fext' + (v.extClosed ? ' closed' : ''), role: 'group', 'aria-label': 'External folders - not shared with the session' });
        // a "Refused: …" answers the last open: the next action in the group (a row, a folder, ×) makes it stale
        box.addEventListener('click', (e) => { if (v.extError && !e.target.closest('.b-error'))
            v.extError = ''; }, true);
        const label = [h('span', {}, 'EXTERNAL'), h('span', { class: 'fext-sub' }, ' · not shared')];
        box.append(narrow
            ? h('button', { class: 'fext-head', 'aria-expanded': String(!v.extClosed), onclick: () => { v.extClosed = !v.extClosed; drawLeft(); } }, h('span', { class: 'chev' + (v.extClosed ? '' : ' open') }), ...label, h('span', { class: 'grow' }), h('span', { class: 'n' }, String(v.ext.length)))
            : h('div', { class: 'fext-head', title: 'Folders outside every project: no Git, no search, never sent to the agent' }, ...label));
        if (v.extClosed)
            return box;
        if (v.extError) {
            box.append(h('div', { class: 'fbanner b-error', role: 'alert' }, h('span', { class: 'grow' }, showBidi(v.extError)), h('button', { class: 'mini icon', 'aria-label': 'dismiss', title: 'dismiss', onclick: () => { v.extError = ''; drawLeft(); } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }))));
        }
        for (const r of v.ext) {
            const path = externalRootPath(r.key);
            const host = refHost(r.key);
            const shown = (host ? host + ':' : '') + middleCut(path, narrow ? 30 : 26);
            const id = externalId(r.key, '');
            const isOpen = r.expanded.has('') && !r.missing;
            if (r.missing) {
                const gone = /does not exist|an existing external folder|no such/i.test(r.missing);
                box.append(h('div', { class: 'fext-rootrow missing' }, h('div', { class: 'tnode dir', title: showBidi((host ? host + ':' : '') + path) + ' - ' + r.missing, 'data-depth': 0 }, h('span', { class: 'chev' }), h('span', { class: 'fext-glyph', 'aria-hidden': 'true' }, '↗'), h('span', { class: 'nm' }, showBidi(shown))), h('button', { class: 'mini', onclick: () => removeExt(r.key) }, 'Remove')), h('div', { class: 'tnode mut fext-note', style: 'padding-left:32px' }, gone ? 'no longer exists' : showBidi(r.missing)));
                continue;
            }
            const row = h('button', {
                class: 'tnode dir fext-root' + (v.active === id ? ' active' : ''), title: showBidi((host ? host + ':' : '') + path), 'data-nav': id, 'data-ext': '1',
                'data-depth': 0, 'data-dir': '1', 'data-open': isOpen ? '1' : '',
                onclick: () => { if (isOpen)
                    r.expanded.delete('');
                else {
                    r.expanded.add('');
                    if (!r.dirs.has(''))
                        void loadExt(r, '');
                } drawLeft(); },
                oncontextmenu: (ev) => void extMenu(ev, id, true),
            }, h('span', { class: 'chev' + (isOpen ? ' open' : '') }), h('span', { class: 'fext-glyph', 'aria-hidden': 'true' }, '↗'), h('span', { class: 'nm' }, showBidi(shown)));
            box.append(h('div', { class: 'fext-rootrow' }, row, h('button', { class: 'fext-x', title: 'Remove from External (closes its tabs; nothing on disk changes)', 'aria-label': `Remove ${path} from External`, onclick: () => removeExt(r.key) }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }))));
            if (!isOpen)
                continue;
            if (q) {
                // the filter applies here too: the loaded files of the root that match
                const all = [...r.dirs.entries()].flatMap(([d, l]) => l.entries.filter((e) => e.type === 'file').map((e) => (d ? `${d}/${e.name}` : e.name)));
                const hits = rankFiles(q, all, {}, 60);
                if (!hits.length)
                    box.append(h('div', { class: 'tnode mut fext-note', style: 'padding-left:20px' }, 'nothing matches'));
                for (const m of hits) {
                    const fid = externalId(r.key, m.path);
                    const fr = fileRow(fid, m.path, 1);
                    fr.dataset.ext = '1';
                    extDrag(fr, fid);
                    box.append(fr);
                }
            }
            else
                box.append(...extRows(r, '', 1));
        }
        return box;
    }
    // ---------------------------------------------------------------- left: tree
    function icon(name, dir, open_ = false) {
        return h('span', { class: 'fi ' + (dir ? (open_ ? 'fi-diro' : 'fi-dir') : 'fi-' + fileKind(name)), 'aria-hidden': 'true' });
    }
    function badge(m) {
        return m ? h('span', { class: 'gm gm-' + m.cls, title: m.word }, m.letter) : null;
    }
    function fileRow(child, label, depth, extra = null, extra2 = null, cls = '') {
        const v = view();
        const m = markOf(child);
        const open_ = v.tabs.some((t) => t.path === child);
        return h('button', {
            class: 'tnode file' + (child === v.active ? ' active' : '') + (open_ ? ' opened' : '') + selCls(child) + (m ? ' gs-' + m.cls : changedSet().has(child) ? ' gs-mod' : '') + cls,
            style: `padding-left:${depth * 12 + 8}px`, title: showBidi(shownPath(child)), 'data-nav': child, 'data-depth': depth, 'data-dir': '',
            onclick: () => { if (narrow && matchMedia('(max-width: 640px)').matches)
                setTree(false); void open(child); }, oncontextmenu: (e) => void (externalSplit(child) ? extMenu(e, child, false) : treeMenu(e, child, false)),
        }, h('span', { class: 'chev' }), icon(label, false), h('span', { class: 'nm' }, showBidi(label)), extra, extra2, v.agent.has(child) ? h('span', { class: 'am', title: 'changed by the agent - not opened since' }) : null, badge(m), rowMore(child, label, false, externalSplit(child) ? (e) => void extMenu(e, child, false) : null));
    }
    /** phone (board 7): ⋯ at the row's end opens its menu as a sheet - a long press gives no context menu on iOS */
    function rowMore(path, label, isDir, ext) {
        if (!deps.phone?.())
            return null;
        return h('span', { class: 'tmore', role: 'button', tabindex: '0', 'aria-label': `Actions for ${label}`,
            onclick: (e) => { e.stopPropagation(); if (ext)
                ext(e);
            else
                void treeMenu(e, path, isDir); } }, h('i', { class: 'fi fi-more', 'aria-hidden': 'true' }));
    }
    function entryNode(path, e, depth, changed) {
        const v = view();
        const pad = `padding-left:${depth * 12 + 8}px`;
        const child = path === '.' ? e.name : `${path}/${e.name}`;
        // hidden from Claude (isolation policy / exclude): an ordinary entry here, marked - nothing in Files
        // sends file content to a session, only @references; an unreadable policy marks everything: one banner instead (S2)
        const hid = e.hidden && !v.policyUnreadable ? hiddenMark() : null;
        // a symbolic link: shown and opened, but ⌘P and search skip it (C5)
        const link = e.link ? h('span', { class: 'mut small', title: kbd('symbolic link - ⌘P and search skip it') }, '↗') : null;
        if (e.type !== 'dir')
            return [fileRow(child, e.name, depth, hid, link)];
        // compact packages: one node for the chain - but a source root (java/, kotlin/) stays its
        // own node, so the package below it reads com.acme.shop like in IntelliJ
        const chain = SOURCE_ROOTS.test(e.name) ? '' : e.chain ?? '';
        const full = chain ? `${child}/${chain}` : child;
        const isOpen = v.expanded.has(full);
        const n = [...changed].filter((c) => c.startsWith(full + '/')).length;
        const agent = [...v.agent].some((c) => c.startsWith(full + '/'));
        const out = [h('button', {
                class: 'tnode dir' + (n ? ' has-chg' : '') + selCls(full), style: pad, title: showBidi(full),
                'data-nav': full, 'data-depth': depth, 'data-dir': '1', 'data-open': isOpen ? '1' : '',
                onclick: () => {
                    if (isOpen)
                        v.expanded.delete(full);
                    else {
                        v.expanded.add(full);
                        if (!v.dirs.has(full))
                            void loadDir(full);
                    }
                    drawLeft();
                },
                oncontextmenu: (ev) => treeMenu(ev, full, true),
            }, h('span', { class: 'chev' + (isOpen ? ' open' : '') }), icon(e.name, true, isOpen), h('span', { class: 'nm' }, showBidi(chainLabel(path, e.name, chain))), hid, link, agent ? h('span', { class: 'am', title: 'the agent changed files here - not opened since' }) : null, n ? h('span', { class: 'cnt', title: `${n} changed` }, String(n)) : null, rowMore(full, e.name, true, null))]; // F06: the count in grey, the name carries the colour
        if (isOpen) {
            if (v.edit && v.edit.kind !== 'rename' && v.edit.dir === full)
                out.push(editRow(depth + 1));
            out.push(...tree(full, depth + 1, changed));
        }
        return out;
    }
    function tree(path, depth, changed) {
        const v = view();
        const d = v.dirs.get(path);
        if (!d)
            return [h('div', { class: 'tnode mut', style: `padding-left:${depth * 12 + 8}px` }, 'loading…')];
        const all = [...d.entries].sort((a, b) => (a.type === b.type ? 0 : a.type === 'dir' ? -1 : 1));
        // tooling noise: the server's one list (projectfs.NOISE, K1)
        const noise = all.filter((e) => e.noise);
        const entries = showNoise ? all : all.filter((e) => !e.noise);
        const out = [];
        for (const e of entries) {
            const child = path === '.' ? e.name : `${path}/${e.name}`;
            const chain = e.type === 'dir' && !SOURCE_ROOTS.test(e.name) ? e.chain ?? '' : ''; // a compacted node renames its last directory
            if (v.edit?.kind === 'rename' && v.edit.from === (chain ? `${child}/${chain}` : child))
                out.push(editRow(depth));
            else
                out.push(...entryNode(path, e, depth, changed));
        }
        // mock A s4: an open file that is gone from disk keeps its row here, struck through, until its tab closes
        for (const t of v.tabs) {
            if (t.banner?.kind !== 'missing' || isExt(t) || parentOf(t.path) !== path || entries.some((e) => (path === '.' ? e.name : `${path}/${e.name}`) === t.path))
                continue;
            const row = fileRow(t.path, baseName(t.path), depth, null, null, ' gone');
            row.title = markBidi(`${t.path} - no longer on disk`);
            out.push(row);
        }
        if (noise.length) {
            out.push(h('button', { class: 'tnode noise', style: `padding-left:${depth * 12 + 26}px`,
                title: kbd('tooling folders and files (IDE, OS, caches, build output) - Claude sees them as before; ⌘P and search skip them unless asked; click shows / hides them'),
                onclick: () => { showNoise = !showNoise; store.set('piper.files.noise', showNoise); drawLeft(); },
            }, showNoise ? `hide ${noise.length} system` : `+ ${noise.length} system  ${noise.map((x) => x.name).slice(0, 3).join(' ')}${noise.length > 3 ? ' …' : ''}`));
        }
        if (d.truncated)
            out.push(h('div', { class: 'tnode mut' }, '… (truncated)'));
        return out;
    }
    /** a flat list grouped by directory: the Changed / Turn / Open scopes and the filter; `scratch` = development/ and
     *  OS droppings go last, dimmed, like the Git panel's "scratch & OS" (K8) */
    function flat(paths, spans = null, scratch = false) {
        if (scratch) {
            const junk = paths.filter(isJunk);
            if (junk.length) {
                return [...flat(paths.filter((p) => !isJunk(p)), spans),
                    h('div', { class: 'tdir mono scratch', title: 'development/ scratch and OS files - the Git panel leaves them unchecked' }, `scratch & OS (${junk.length})`),
                    ...flat(junk, spans).map((x) => { x.classList.add('scratch'); return x; })];
            }
        }
        const byDir = new Map();
        for (const p of paths) {
            const d = p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '.';
            byDir.set(d, [...(byDir.get(d) ?? []), p]);
        }
        const out = [];
        const dirs = spans ? [...byDir.keys()] : [...byDir.keys()].sort();
        for (const d of dirs) {
            out.push(h('div', { class: 'tdir mono', title: showBidi(d) }, d === '.' ? '(root)' : showBidi(leftCut(d, 44))));
            for (const p of byDir.get(d)) {
                if (view().edit?.kind === 'rename' && view().edit?.from === p) {
                    out.push(editRow(1));
                    continue;
                }
                const name = p.slice(p.lastIndexOf('/') + 1);
                const sp = spans?.get(p);
                const row = fileRow(p, name, 1, isHidden(p) && !view().policyUnreadable ? hiddenMark() : null);
                if (sp?.length) {
                    const nm = row.querySelector('.nm');
                    clear(nm);
                    const off = p.length - name.length;
                    let at = 0;
                    for (const [a0, b0] of sp) {
                        const a = a0 - off;
                        const b = b0 - off;
                        if (b <= 0)
                            continue;
                        if (a > at)
                            nm.append(showBidi(name.slice(at, a)));
                        nm.append(h('b', { class: 'hit' }, showBidi(name.slice(Math.max(a, 0), b))));
                        at = b;
                    }
                    nm.append(showBidi(name.slice(at)));
                }
                out.push(row);
            }
        }
        return out;
    }
    /** the keyboard to the first of these tree rows that is shown, else the first row (never <body>: N10-B-2) */
    function focusRow(...navs) {
        const rows = [...leftEl.querySelectorAll('.tree [data-nav]')];
        const r = navs.map((n) => rows.find((x) => n != null && x.dataset.nav === n)).find(Boolean) ?? rows[0];
        r?.focus({ preventScroll: true });
        r?.scrollIntoView({ block: 'nearest' });
    }
    function editRow(depth) {
        const v = view();
        const ed = v.edit;
        const input = h('input', { type: 'text', class: 'tedit', value: ed.value, spellcheck: 'false', autocomplete: 'off',
            placeholder: ed.kind === 'dir' ? 'folder name' : ed.kind === 'rename' ? 'new name or path' : 'file name (a/b.txt makes folders)' });
        input.addEventListener('input', () => { ed.value = input.value; });
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                void commitEdit();
            }
            else if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                v.edit = null;
                drawLeft();
                // the keyboard stays in the tree: back on the row the edit started from (⇧F6 / ⌥N), not on <body>
                focusRow(ed.from ?? ed.at ?? ed.dir);
            }
        });
        input.addEventListener('blur', () => { window.setTimeout(() => { if (v.edit === ed && document.activeElement !== input) {
            v.edit = null;
            drawLeft();
        } }, 150); });
        window.requestAnimationFrame(() => {
            input.focus();
            const dot = ed.kind === 'rename' ? input.value.lastIndexOf('.') : -1;
            input.setSelectionRange(dot > 0 ? input.value.lastIndexOf('/') + 1 : input.value.length, dot > 0 ? dot : input.value.length);
        });
        return h('div', { class: 'tnode tedit-row', style: `padding-left:${depth * 12 + 8}px` }, h('span', { class: 'fi ' + (ed.kind === 'dir' ? 'fi-dir' : 'fi-new') }), input, h('span', { class: 'mut small' }, '⏎ ' + (ed.kind === 'rename' ? 'rename' : 'create') + ' · Esc'));
    }
    function drawLeft() {
        if (xo)
            return; // Notes draws its own list
        const v = view();
        const tscroll = leftEl.querySelector('.tree')?.scrollTop ?? 0;
        const extScroll = leftEl.querySelector('.fext')?.scrollTop ?? 0;
        const active = document.activeElement;
        const filterFocus = active?.classList.contains('tfilter') ?? false;
        const caret = filterFocus ? [active.selectionStart, active.selectionEnd] : null;
        const navFocus = active && leftEl.contains(active) ? active.dataset.nav ?? '' : '';
        const editing = active?.classList.contains('tedit') ?? false;
        clear(leftEl);
        const top = h('div', { class: 'ftop' }, h('button', { class: 'pchip', title: project ? `${rawProjectKey(project)} · switch project` : 'pick a project', 'aria-label': project ? `Project ${rawProjectKey(project)} – switch project` : 'pick a project', onclick: pickProject }, h('span', { class: 'fi fi-proj' }), h('span', { class: 'pl' }, project ? rawProjectKey(project) : 'pick a project'), h('span', { class: 'mut' }, ' ▾')), project && deps.phone?.() ? h('button', { class: 'icon tree-open', title: 'Open file - search the project\'s files', 'aria-label': 'Open file', onclick: () => quickOpen() }, h('span', { class: 'fi fi-search' })) : null, project ? h('button', { class: 'icon scratch-new', title: 'New scratch file', 'aria-label': 'New scratch file', onclick: (e) => scratchMenu(e.currentTarget) }, h('span', { class: 'fi fi-new' })) : null, project ? h('button', { class: 'icon tree-refresh', title: 'Refresh from disk', 'aria-label': 'Refresh from disk', onclick: () => void poll(true) }, '↻') : null, h('button', { class: 'icon', title: 'collapse all', 'aria-label': 'collapse all', onclick: () => { v.expanded = new Set(['.']); drawLeft(); } }, '⊟'), h('button', { class: 'icon tree-hide', title: 'hide tree', 'aria-label': 'hide tree', onclick: () => setTree(false) }, '«'));
        leftEl.append(top);
        if (!project)
            return;
        const wt = deps.worktreeHint?.(project);
        if (wt) {
            leftEl.append(h('div', { class: 'fbanner b-work wt-hint' }, h('span', { class: 'fi fi-branch', 'aria-hidden': 'true' }), // `fi` is the filter input below
            h('span', { class: 'grow' }, wt.text), h('button', { class: 'mini', onclick: () => wt.go() }, wt.action)));
        }
        const fi = h('input', { type: 'search', class: 'tfilter', placeholder: 'Filter', title: 'Filter - or just type in the tree', value: v.filter, autocomplete: 'off', spellcheck: 'false' });
        let ft = 0;
        fi.addEventListener('input', () => { v.filter = fi.value; window.clearTimeout(ft); ft = window.setTimeout(drawLeft, 80); });
        fi.addEventListener('keydown', (e) => {
            if (e.key === 'ArrowDown' || e.key === 'Enter') {
                const first = leftEl.querySelector('.tree [data-nav]');
                if (e.key === 'Enter' && first && v.filter)
                    first.click();
                else
                    first?.focus();
                e.preventDefault();
            }
            else if (e.key === 'Escape' && v.filter) {
                v.filter = '';
                e.preventDefault();
                e.stopPropagation();
                drawLeft();
            }
        });
        const ch = changedSet();
        // the turn picked in the Git panel (the newest unless one is chosen there, K7)
        const picked = deps.turnFiles?.(project) ?? null;
        const turn = picked?.files ?? null;
        const scratchList = v.dirs.get(SCRATCH_DIR);
        if (!scratchList)
            void loadScratch();
        const scratches = scratchPaths(scratchList);
        const scopes = scopePills(ch.size, turn ? turn.size : null, v.tabs.filter((t) => !externalSplit(t.path)).length, scratches.length, v.scope === 'scratch');
        const seg = h('div', { class: 'scope', role: 'tablist' }, ...scopes.map(([s, l, n]) => h('button', {
            class: v.scope === s ? 'on' : '', role: 'tab', 'aria-selected': v.scope === s ? 'true' : 'false',
            title: s === 'turn' ? `files the agent changed in the turn picked in the Git panel (the newest by default)${picked ? ` - turn ${picked.n}` : ''}` : s === 'changed' ? 'uncommitted changes' : s === 'open' ? 'open tabs' : s === 'scratch' ? `scratch files in ${SCRATCH_DIR} - never committed` : 'the whole project',
            onclick: () => { v.scope = s; drawLeft(); if (s === 'changed' || s === 'turn')
                deps.gitChanged?.(project); }, // fresh git status, not the last one the panel fetched
        }, l, n !== null ? h('span', { class: 'n' }, String(n)) : null)));
        leftEl.append(fi, seg);
        // S2: the isolation policy is unreadable - every file would carry the eye; one banner says it instead
        if (v.policyUnreadable) {
            leftEl.append(h('div', { class: 'fbanner b-hidden', title: v.policyError }, h('span', { class: 'fi fi-hidden' }), h('span', { class: 'grow' }, 'The isolation policy cannot be read - which files are hidden from Claude is unknown, so the eye marks are off and files are not moved until it can.')));
        }
        const box = h('div', { class: 'tree' });
        const q = v.filter.trim();
        if (q) {
            const pool = v.scope === 'changed' ? [...ch] : v.scope === 'turn' ? [...(turn ?? [])] : v.scope === 'open' ? v.tabs.map((t) => t.path).filter((p) => !externalSplit(p)) : v.scope === 'scratch' ? scratches : (v.index?.files ?? null);
            if (!pool) {
                box.append(h('p', { class: 'mut small' }, 'loading the file index…'));
                void index().then(() => drawLeft()).catch(err);
            }
            else {
                const r = rankFiles(q, pool, { changed: ch, open: new Set(v.tabs.map((t) => t.path)), recent: v.recent }, 200);
                if (!r.length) {
                    box.append(h('p', { class: 'mut small' }, 'nothing matches'));
                    // the index leaves the tooling folders out (K1): a file seen in the tree must still be findable
                    if (v.scope === 'all' && !v.index?.all) {
                        box.append(h('button', { class: 'link small', onclick: () => { void index(true).then(() => drawLeft()).catch(err); } }, 'Search the excluded folders too (node_modules, target, .venv, .idea…)'));
                    }
                }
                box.append(...flat(r.map((x) => x.path), new Map(r.map((x) => [x.path, x.spans]))));
            }
        }
        else if (v.scope === 'all') {
            if (v.edit && v.edit.kind !== 'rename' && v.edit.dir === '.')
                box.append(editRow(0));
            box.append(...tree('.', 0, ch));
            if (emptyProject())
                box.append(h('p', { class: 'mut small' }, 'No files yet'), h('button', { class: 'mini', onclick: () => startCreate('.', 'file') }, h('span', { class: 'fi fi-new' }), 'New file'));
        }
        else if (v.scope === 'scratch') {
            if (!scratchList)
                box.append(h('p', { class: 'mut small' }, 'loading the scratch files…'));
            else if (!scratches.length) {
                box.append(h('p', { class: 'mut small' }, `No scratch files yet - they live in ${SCRATCH_DIR} of this checkout and are never committed.`), h('button', { class: 'mini scratch-empty', onclick: (e) => scratchMenu(e.currentTarget) }, 'New scratch file…'));
            }
            box.append(...flat(scratches));
        }
        else {
            const paths = v.scope === 'changed' ? [...ch] : v.scope === 'turn' ? [...(turn ?? [])] : v.tabs.map((t) => t.path).filter((p) => !externalSplit(p));
            if (v.scope === 'turn' && !turn)
                box.append(h('p', { class: 'mut small' }, picked ? 'loading the turn\'s files…' : 'no turn of this project\'s session is known yet'));
            else if (!paths.length)
                box.append(h('p', { class: 'mut small' }, v.scope === 'open' ? 'no open file' : v.scope === 'turn' ? 'the turn changed nothing' : 'nothing changed'));
            box.append(...flat(paths, null, v.scope === 'changed'));
        }
        leftEl.append(box); // F06: no key strip under the tree - the keys are in the empty editor and ⌘K
        box.scrollTop = tscroll;
        // External folders under the project's tree: the scope pills do not apply, the filter does
        const ext = extGroup(q);
        if (ext) {
            leftEl.append(ext);
            ext.scrollTop = extScroll;
        }
        if (filterFocus) {
            fi.focus();
            if (caret && caret[0] !== null)
                fi.setSelectionRange(caret[0], caret[1]);
        }
        else if (navFocus && !editing) {
            const b = [...leftEl.querySelectorAll('[data-nav]')].find((x) => x.dataset.nav === navFocus);
            b?.focus({ preventScroll: true });
        }
        persist();
    }
    // tree keyboard: ↑↓ move, → expand, ← collapse / parent, Enter open; typing filters; ⌥N new, ⇧F6 rename,
    // F6 move, ⌫ delete, ⌥⏎ insert the path into the prompt, ⌥⇧C copy the path (focus in the tree only)
    leftEl.addEventListener('keydown', (e) => {
        const target = e.target;
        if (target instanceof HTMLInputElement)
            return;
        const b = target.closest?.('[data-nav]');
        const path = b?.dataset.nav ?? '';
        const isDir = b?.dataset.dir === '1';
        if (b?.dataset.ext && path) {
            if (e.key === 'F6' && !e.shiftKey) {
                e.preventDefault();
                return void transfer(path, 'move');
            }
            if (e.altKey && e.shiftKey && e.code === 'KeyC') {
                e.preventDefault();
                void navigator.clipboard?.writeText(externalAbsolute(path)).then(() => deps.toast('Copied'));
                return;
            }
            if (e.key === 'F6' || e.key === 'Backspace' || e.key === 'Delete' || (e.altKey && (e.key === 'Enter' || e.code === 'KeyN'))) {
                e.preventDefault();
                return;
            }
        }
        const mod = MAC ? e.metaKey : e.ctrlKey;
        if (path && !b?.dataset.ext) {
            if (mod && !e.altKey && !e.shiftKey && ['KeyA', 'KeyC', 'KeyX', 'KeyV'].includes(e.code)) {
                e.preventDefault();
                if (e.code === 'KeyA')
                    return setSel(new Set(treeRows().map((r) => r.dataset.nav ?? '')), path);
                if (e.code === 'KeyV')
                    return void paste(path, isDir);
                return clipSet(selFor(path), e.code === 'KeyX');
            }
            if (e.key === 'Escape' && view().sel.size > 1) {
                e.preventDefault();
                return setSel(new Set([path]), path);
            }
            if (e.shiftKey && !e.altKey && !mod && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
                e.preventDefault();
                const rows = treeRows();
                const t = rows[rows.indexOf(b) + (e.key === 'ArrowUp' ? -1 : 1)];
                if (!t)
                    return;
                const a = view().selAnchor || path;
                setSel(rangeSel(rows.map((r) => r.dataset.nav ?? ''), a, t.dataset.nav ?? ''), a);
                t.focus();
                t.scrollIntoView({ block: 'nearest' });
                return;
            }
            // F5 (IntelliJ Copy): a file is duplicated next to itself, a folder copied beside it
            if (e.key === 'F5' && !mod && !e.altKey) {
                e.preventDefault();
                return void (isDir ? copyInto([path], parentOf(path)) : duplicate(path));
            }
        }
        if (path && e.altKey && !e.metaKey && e.code === 'KeyN') {
            e.preventDefault();
            return startCreate(isDir ? path : parentOf(path), e.shiftKey ? 'dir' : 'file', path);
        }
        if (path && e.key === 'F6' && e.shiftKey) {
            e.preventDefault();
            return startRename(path);
        }
        if (path && e.key === 'F6' && !e.shiftKey) {
            e.preventDefault();
            return moveTo(path);
        }
        if (path && (e.key === 'Backspace' || e.key === 'Delete') && !e.altKey && !e.ctrlKey) {
            e.preventDefault();
            const ps = selFor(path);
            return void (ps.length > 1 ? delMany(ps) : del(path, isDir));
        }
        if (path && e.altKey && e.key === 'Enter') {
            e.preventDefault();
            insertPath(path);
            return;
        }
        if (path && e.altKey && e.shiftKey && e.code === 'KeyC') {
            e.preventDefault();
            void navigator.clipboard?.writeText(path).then(() => deps.toast('Copied'));
            return;
        }
        if (!b || e.metaKey || e.ctrlKey || e.altKey)
            return;
        if (e.key.length === 1 && /\S/.test(e.key)) {
            // speed search: typing goes to the filter
            const fi = leftEl.querySelector('.tfilter');
            if (fi) {
                view().filter += e.key;
                fi.value = view().filter;
                fi.focus();
                drawLeft();
                e.preventDefault();
            }
            return;
        }
        if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Enter', 'Home', 'End', 'PageUp', 'PageDown'].includes(e.key))
            return;
        const rows = [...leftEl.querySelectorAll('.tree [data-nav]')];
        const i = rows.indexOf(b);
        const r = treeNav(rows.map((x) => ({ depth: Number(x.dataset.depth ?? 0), dir: x.dataset.dir === '1', open: x.dataset.open === '1' })), i, e.key);
        e.preventDefault();
        const tgt = rows[r.i];
        if (!tgt)
            return;
        if (r.act !== 'none')
            tgt.click();
        else {
            tgt.focus();
            tgt.scrollIntoView({ block: 'nearest' });
            setSel(new Set([tgt.dataset.nav ?? '']), tgt.dataset.nav ?? '');
        }
    });
    /** a tree path into the prompt (S5: a hidden file is inserted, with a warning) */
    function insertPath(path) {
        if (deps.sessionOwns?.(project) === false || externalSplit(path))
            return;
        if (!deps.insert(path + ' '))
            deps.toast('No live session of this project');
        else
            warnHidden(path, `Inserted ${path}`);
    }
    // ---------------------------------------------------------------- file operations
    const parentOf = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '.');
    // file operations run also while the project's session works (2026-10-08): piperd refuses only one that
    // touches a file Claude edited in this turn, or that would show it a file hidden from it
    function startCreate(dir, kind, at) {
        const v = view();
        v.scope = 'all';
        v.filter = '';
        if (dir !== '.')
            reveal(dir, true);
        v.edit = { kind, dir, at, value: '' };
        drawLeft();
    }
    function startRename(path) {
        const v = view();
        // Keep the row's scope: a Changed symlink may intentionally be absent from All.
        if (v.scope === 'all' && !v.filter)
            reveal(path, false);
        v.edit = { kind: 'rename', dir: parentOf(path), from: path, value: path.slice(path.lastIndexOf('/') + 1) };
        drawLeft();
    }
    async function commitEdit() {
        const v = view();
        const ed = v.edit;
        if (!ed)
            return;
        const name = ed.value.trim().replace(/^\/+/, '');
        if (!name) {
            v.edit = null;
            drawLeft();
            return focusRow(ed.from ?? ed.at ?? ed.dir);
        }
        const key = project;
        // N10-B-2: Enter left the keyboard on <body> (only Esc put it back in the tree): the renamed / created row,
        // else the row the edit started from
        let target = null;
        let typing = false; // a new file opens in the editor: the caret is there, not in the tree
        try {
            if (ed.kind === 'rename') {
                const to = name.includes('/') && !name.startsWith('./') ? name : (ed.dir === '.' ? '' : ed.dir + '/') + name.replace(/^\.\//, '');
                if (to !== ed.from)
                    await renamePath(ed.from, to);
                target = to;
            }
            else {
                const path = (ed.dir === '.' ? '' : ed.dir + '/') + name;
                // a/b/c.txt: the folders first
                const parts = path.split('/');
                for (let i = ed.dir === '.' ? 1 : ed.dir.split('/').length + 1; i < parts.length + (ed.kind === 'dir' ? 1 : 0); i++) {
                    const d = parts.slice(0, i).join('/');
                    if (i === parts.length && ed.kind === 'dir')
                        await api.fsCreate(key, d, 'dir');
                    else if (i < parts.length)
                        await api.fsCreate(key, d, 'dir').catch((e) => { if (!(e instanceof ApiError && e.status === 409))
                            throw e; });
                }
                if (ed.kind === 'file')
                    await api.fsCreate(key, path, 'file', '');
                await refreshDir(parentOf(path));
                if (ed.kind === 'file') {
                    typing = true;
                    void open(path, 1);
                } // G-N11-9: line 1 = the caret in the editor (it fell to <body>)
                target = path;
                deps.toast(`Created ${path}`);
            }
        }
        catch (e) {
            deps.toast(`Not done: ${msg(e)}`);
        }
        deps.gitChanged?.(key);
        if (key !== project)
            return;
        v.edit = null;
        invalidateIndex(v);
        drawLeft();
        if (!typing)
            focusRow(target, target ? parentOf(target) : null, ed.from ?? ed.at ?? ed.dir);
    }
    async function renamePath(from, to, quiet = false) {
        const v = view();
        const dirty = v.tabs.find((x) => (x.path === from || x.path.startsWith(from + '/')) && x.dirty);
        if (dirty)
            throw new Error(`${dirty.path} has unsaved changes - save or discard them first`);
        await api.fsRename(project, from, to);
        for (const x of v.tabs) {
            if (x.path === from || x.path.startsWith(from + '/')) {
                const np = to + x.path.slice(from.length);
                if (v.active === x.path)
                    v.active = np;
                x.path = np;
                dropEditor(x);
                // the new name may be hidden from Claude, or no longer (A5): the next read says
                if (x.file)
                    void reread(x, false);
            }
        }
        v.recent = v.recent.map((p) => (p === from ? to : p));
        await refreshDir(parentOf(from));
        if (parentOf(to) !== parentOf(from))
            await refreshDir(parentOf(to));
        invalidateIndex(v);
        if (!quiet)
            deps.toast(`Renamed to ${to}`);
        drawRight();
    }
    function moveTo(path) {
        const v = view();
        void index().then((files) => {
            // every real folder: the ancestors of indexed files and the folders listed in the tree (empty ones too, C4)
            const listedDirs = [...v.dirs.entries()].flatMap(([d, l]) => l.entries.filter((e) => e.type === 'dir' && !e.link).map((e) => (d === '.' ? e.name : `${d}/${e.name}`)));
            const dirs = dirsOf(files, [...v.dirs.keys(), ...listedDirs]).filter((d) => d !== parentOf(path) && d !== path && !d.startsWith(path + '/'));
            const move = (d) => {
                const to = `${d === '.' ? '' : d + '/'}${path.split('/').pop()}`;
                void renamePath(path, to).then(() => { drawLeft(); focusRow(to, d, parentOf(path)); }).catch((e) => deps.toast(`Not moved: ${msg(e)}`));
            };
            picker(`Move ${path.split('/').pop()} to…`, 'target folder…', (q) => {
                const r = q.trim() ? rankFiles(q, dirs, {}, 60).map((x) => x.path) : dirs.slice(0, 60);
                return r.map((d) => ({ name: d === '.' ? '(project root)' : d, sub: '', run: () => move(d) }));
            }, () => 'no such folder - create it first (⌥⇧N in the tree)');
        }).catch(err);
    }
    async function duplicate(path) {
        try {
            const f = await readAll(path);
            if (!f)
                return;
            const dot = path.lastIndexOf('.');
            const base = dot > path.lastIndexOf('/') ? path.slice(0, dot) : path;
            const ext = dot > path.lastIndexOf('/') ? path.slice(dot) : '';
            let to = `${base} copy${ext}`;
            for (let i = 2; view().index?.files.includes(to) && i < 50; i++)
                to = `${base} copy ${i}${ext}`;
            await api.fsCreate(project, to, 'file', fileContent(textOf(f), f.eol ?? '\n', f.final_newline ?? true));
            await refreshDir(parentOf(to));
            invalidateIndex(view());
            startRename(to);
        }
        catch (e) {
            deps.toast(`Not duplicated: ${msg(e)}`);
        }
    }
    async function del(path, isDir, sure = false) {
        const v = view();
        const open_ = v.tabs.filter((x) => x.path === path || x.path.startsWith(path + '/'));
        if (open_.some((x) => x.dirty))
            return deps.toast('An open file there has unsaved changes - save or discard them first');
        if (!sure)
            return ask(`Delete ${isDir ? 'the folder ' : ''}${path}?`, 'It goes to Piper\'s trash (Undo in the next message).', 'Delete', () => void del(path, isDir, true));
        const key = project;
        const rows = [...leftEl.querySelectorAll('.tree [data-nav]')].map((x) => x.dataset.nav ?? '');
        try {
            const r = (await api.fsDelete(key, path)).data;
            for (const x of open_)
                forget(x);
            if (open_.some((x) => x.path === v.active))
                v.active = v.tabs[0]?.path ?? '';
            await refreshDir(parentOf(path));
            invalidateIndex(v);
            deps.gitChanged?.(key);
            drawRight();
            // N10-B-2: the keyboard was on the deleted row - the row in its place (it fell to <body>)
            if (key === project)
                focusRow(rowAfter(rows, path), parentOf(path));
            const trash = r?.trash ?? '';
            undoToast(`Deleted ${path} → Piper's trash`, trash ? async () => {
                await api.fsRestore(key, trash);
                await refreshDir(parentOf(path));
                deps.gitChanged?.(key);
                deps.toast(`Restored ${path}`);
            } : null);
        }
        catch (e) {
            deps.toast(`Not deleted: ${msg(e)}`);
        }
    }
    /** `log` = false: a routine success (Copy / Move and their Undo) stays out of Recent alerts. The toasts stack in one
     *  column like #toasts (at most 4), so a newer one never covers an older one's Undo */
    function undoToast(text, undo, log = true) {
        let stack = document.getElementById('ftoasts');
        if (!stack) {
            stack = h('div', { id: 'ftoasts', role: 'status', 'aria-live': 'polite' });
            document.body.append(stack);
        }
        const box = h('div', { class: 'ftoast' }, h('span', { class: 'ok' }, '✓ '), text);
        let pending = false;
        let failed = false;
        if (undo) {
            const button = h('button', { class: 'mini', onclick: () => {
                    if (pending)
                        return;
                    pending = true;
                    button.disabled = true;
                    void undo().then(() => box.remove()).catch((e) => {
                        failed = true; // keep the action while the user resolves the reported collision
                        deps.toast(`Not restored: ${msg(e)}`);
                    }).finally(() => { pending = false; button.disabled = false; });
                } }, 'Undo');
            box.append(button);
        }
        stack.append(box);
        while (stack.children.length > 4)
            stack.firstElementChild.remove();
        if (log)
            deps.notice?.(text);
        // 30 s to change your mind, and never while the pointer is on it (9 s was gone before you found Undo)
        let left = undo ? 30000 : 9000;
        const tick = window.setInterval(() => {
            if (!box.isConnected)
                return window.clearInterval(tick);
            if (pending || failed || box.matches(':hover'))
                return;
            left -= 500;
            if (left <= 0) {
                box.remove();
                window.clearInterval(tick);
            }
        }, 500);
    }
    // ---------------------------------------------------------------- scratch files (IDEA Scratches)
    let scratchLoading = '';
    /** the development/scratch listing; a missing folder is no scratch file, not an error */
    async function loadScratch() {
        const v = view();
        const key = project;
        if (!key || scratchLoading === key)
            return;
        scratchLoading = key;
        const dirs = v.dirs;
        try {
            const r = await api.list(key, SCRATCH_DIR);
            if (v.dirs === dirs)
                listed(v, SCRATCH_DIR, r.data ?? { entries: [] });
        }
        catch {
            if (v.dirs === dirs)
                v.dirs.set(SCRATCH_DIR, { entries: [] });
        }
        finally {
            scratchLoading = '';
        }
        if (project === key)
            drawLeft();
    }
    const SCRATCH_ICONS = { sql: 'fi-db', http: 'fi-http', json: 'fi-conf', yaml: 'fi-conf', xml: 'fi-code',
        md: 'fi-doc', java: 'fi-code', sh: 'fi-term', properties: 'fi-conf', txt: 'fi-file' };
    /** Files > New scratch file: the type menu */
    function scratchMenu(at) {
        if (!project)
            return;
        openMenu(at === 'center' ? { x: 0, y: 0 } : at, [{ group: 'NEW SCRATCH FILE' }, ...SCRATCH_TYPES.map(([label, ext]) => ({
                label, keys: '.' + ext, icon: SCRATCH_ICONS[ext], run: () => void createScratch(ext),
            })), null, { label: 'Show scratch files', run: () => { const v = view(); v.scope = 'scratch'; v.filter = ''; if (!treeOn())
                    setTree(true); drawLeft(); } }], { label: 'new scratch file', center: at === 'center', foot: `In ${SCRATCH_DIR} of this checkout · never committed · the agent can read it` });
    }
    async function createScratch(ext) {
        const key = project;
        try {
            const r = await api.fsScratch(key, ext);
            if (project !== key || !r.data)
                return;
            const v = view();
            v.scope = 'scratch';
            v.filter = '';
            await refreshDir(SCRATCH_DIR);
            await open(r.data.path, 1);
            deps.toast(`Created ${r.data.path.split('/').pop()}`);
            deps.gitChanged?.(key);
        }
        catch (e) {
            err(e);
        }
    }
    async function refreshDir(dir) {
        const v = view();
        try {
            const r = await api.list(project, dir);
            if (r.data)
                listed(v, dir, r.data);
            // a compacted chain may have changed shape: reload the parent too
            if (dir !== '.') {
                const p = await api.list(project, parentOf(dir));
                if (p.data)
                    listed(v, parentOf(dir), p.data);
            }
        }
        catch { /* the next expand loads it */ }
        drawLeft();
    }
    async function treeMenu(e, path, isDir) {
        e.preventDefault();
        const dir = isDir ? path : parentOf(path);
        const abs = absolutePath(path);
        const owner = project;
        const many = selFor(path);
        if (many.length === 1)
            setSel(new Set([path]), path);
        const pasteItem = clip?.project === project ? [`Paste ${selLabel(clip.paths)}${clip.cut ? ' (move)' : ''}`, kbd('⌘V'), () => void paste(path, isDir)] : undefined;
        if (many.length > 1) {
            return menu({ x: e.clientX, y: e.clientY }, [
                [`${many.length} items`],
                ['Cut', kbd('⌘X'), () => clipSet(many, true)],
                ['Copy', kbd('⌘C'), () => clipSet(many, false)],
                pasteItem,
                ['Delete', '⌫', () => void delMany(many), 'danger'],
                null,
                deps.sessionOwns?.(project) === false ? undefined : ['Insert @paths into the prompt', '', () => { for (const p of many)
                        insertPath(p); }],
                ['Copy paths', '', () => void navigator.clipboard?.writeText(many.join('\n')).then(() => deps.toast('Copied'))],
            ], `${kbd('⌘')}-click adds or removes a row, ⇧-click selects a range, Esc keeps one`);
        }
        const native = await nativeItems(abs, isDir);
        if (project !== owner)
            return;
        menu({ x: e.clientX, y: e.clientY }, [
            [isDir ? `${path.split('/').pop()}/` : path.split('/').pop() ?? path],
            ['New file', '⌥N', () => startCreate(dir, 'file')],
            ['New folder', '⌥⇧N', () => startCreate(dir, 'dir')],
            null,
            ['Cut', kbd('⌘X'), () => clipSet([path], true)],
            ['Copy', kbd('⌘C'), () => clipSet([path], false)],
            pasteItem,
            null,
            ['Rename', '⇧F6', () => startRename(path)],
            ['Duplicate', 'F5', () => void (isDir ? copyInto([path], parentOf(path)) : duplicate(path))],
            ['Move…', 'F6', () => moveTo(path)],
            ['Delete', '⌫', () => void del(path, isDir), 'danger'],
            null,
            deps.sessionOwns?.(project) === false ? undefined : [`Insert @${isDir ? 'folder' : 'file'} into the prompt`, '⌥⏎', () => insertPath(path)],
            isDir ? ['Search in this folder', kbd('⌘⇧F'), () => openSearch('', `${path}/**`)] : undefined,
            ['Copy path', '⌥⇧C', () => void navigator.clipboard?.writeText(path).then(() => deps.toast('Copied'))],
            ['Copy absolute path', '', () => void navigator.clipboard?.writeText(abs).then(() => deps.toast('Copied'))],
            ['Open in IntelliJ', '', () => { window.location.href = `idea://open?file=${encodeURIComponent(abs)}`; }],
            ...native,
        ], !window.__piperNative ? 'Finder and drag-out: in Piper Desktop. Copy absolute path gives the full path.' : refHost(project) ? 'Files are on the server; native actions are unavailable on this computer.' : 'file operations wait while the session works · audit gui-*');
    }
    // ---------------------------------------------------------------- right: tabs, header, body
    function drawTabs() {
        const v = view();
        clear(tabsEl);
        if (!xo)
            tabsEl.append(h('button', {
                class: 'ftree' + (treeOn() ? ' on' : ''), title: treeOn() ? 'hide tree' : 'show tree', 'aria-label': 'tree',
                onclick: () => setTree(!treeOn()),
            }, fi('tree', 'gi')));
        const labels = tabLabels(v.tabs.map((t) => t.path));
        v.tabs.forEach((t, i) => {
            const ext = isExt(t);
            const m = ext ? undefined : markOf(t.path);
            // one dot = unsaved (on the close button); the git state colours the name like in the tree (UX#9)
            const tab = h('div', {
                class: 'ftab' + (t.path === v.active ? ' on' : '') + (t.dirty ? ' dirty' : '') + (m ? ' gs-' + m.cls : !ext && changedSet().has(t.path) ? ' gs-mod' : '') + (t.claude.length ? ' claude' : '') + (v.agent.has(t.path) ? ' agent' : '') + (ext ? ' ext' : '') + (t.version === '' ? ' gone' : ''),
                title: showBidi(ext ? externalAbsolute(t.path) + (xo ? '' : ' - outside the project, not shared with the session') : t.path) + (m ? ` (${m.word})` : '') + (t.dirty ? ' (unsaved)' : ''), role: 'tab', 'aria-selected': t.path === v.active ? 'true' : 'false',
            }, h('button', { class: 'fname', onclick: () => activate(t.path) }, ext ? h('span', { class: 'fext-glyph', 'aria-hidden': 'true' }, '↗') : icon(t.path.split('/').pop() ?? '', false), h('span', { class: 'tl' }, showBidi(ext ? baseName(t.path) : labels[i])), projectReturn ? h('span', { class: 'chip file-project', title: info()?.path ?? '' }, rawProjectKey(project)) : null, t.hidden && !v.policyUnreadable ? hiddenMark() : null), h('button', { class: 'fclose', title: `${t.dirty ? 'unsaved - ' : ''}close (${closeKey()}, middle button)`, onclick: (e) => { e.stopPropagation(); closeTab(t.path); } }, t.dirty ? '●' : h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
            // drag along the bar reorders (TAB_DRAG); in a browser the same drag gives a prompt the path as text
            // after dragFile: its 'copy' would refuse the bar's move drop in a browser (a real drag left the order unchanged)
            tab.draggable = true;
            if (absolutePath(t.path) && !ext)
                dragFile(tab, absolutePath(t.path), project);
            tab.addEventListener('dragstart', (e) => {
                if (e.defaultPrevented || !e.dataTransfer)
                    return; // Piper Desktop: the native drag-out
                e.dataTransfer.setData(TAB_DRAG, t.path);
                e.dataTransfer.effectAllowed = 'copyMove';
            });
            tab.addEventListener('contextmenu', (e) => tabMenu(e, t));
            tab.addEventListener('auxclick', (e) => { if (e.button === 1) {
                e.preventDefault();
                closeTab(t.path);
            } });
            tab.addEventListener('mousedown', (e) => { if (e.button === 1)
                e.preventDefault(); });
            tabsEl.append(tab);
        });
        // layout A: every open file in one list at the bar's end (IntelliJ's "show hidden tabs")
        if (v.tabs.length) {
            const more = h('button', { class: 'ftree tabmore', title: kbd('open files (⌘E recent)', 'Ctrl'), 'aria-label': `${v.tabs.length} open files`,
                onclick: () => openFilesMenu(more, 'right') }, String(v.tabs.length), fi('chev-d', 'gi'));
            tabsEl.append(h('span', { class: 'grow' }), more);
        }
        tabsEl.querySelector('.ftab.on')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
    /** every open file in one menu: the tab bar's "N ▾" and, in the compact bar, the file name ▾ */
    function openFilesMenu(at, side) {
        const v = view();
        const labels = tabLabels(v.tabs.map((t) => t.path));
        openMenu(at, [{ group: 'OPEN FILES' }, ...v.tabs.map((t, i) => ({
                label: (t.dirty ? '● ' : '') + (isExt(t) ? baseName(t.path) : labels[i]), keys: t.path === v.active ? '✓' : '', run: () => activate(t.path)
            })),
            null, { label: 'Recent files…', keys: kbd('⌘E', 'Ctrl'), run: () => recentFiles() }], { label: 'open files', ...(side ? { side } : {}) });
    }
    function crumbs(t) {
        const box = h('div', { class: 'crumbs' });
        if (isScratch(t.path)) {
            box.append(h('button', { class: 'link', title: 'all scratch files', onclick: () => { const v = view(); v.scope = 'scratch'; v.filter = ''; if (!treeOn())
                    setTree(true); drawLeft(); } }, 'Scratches'), h('span', { class: 'sep' }, '›'), h('strong', {}, showBidi(t.path.slice(SCRATCH_DIR.length + 1))));
            return box;
        }
        const x = externalSplit(t.path);
        if (x && xo) { // Notes: `~/Documents/Piper Notes/` + the name - there is no tree to show it in
            const sub = x.rel.includes('/') ? x.rel.slice(0, x.rel.lastIndexOf('/') + 1) : '';
            box.append(h('span', { class: 'mut nt-dir' }, showBidi(middleCut(xo.label(x.root) + '/' + sub, narrow ? 20 : 48))), h('strong', {}, showBidi(baseName(x.rel))));
            return box;
        }
        if (x) {
            const dir = externalAbsolute(t.path).slice(0, -baseName(x.rel).length - 1) || '/';
            box.append(h('button', { class: 'link', title: 'show in the External group', onclick: () => { if (!treeOn())
                    setTree(true); revealExt(x.root, x.rel); drawLeft(); focusRow(t.path); } }, showBidi(middleCut(dir, narrow ? 20 : 40))), h('span', { class: 'sep' }, '›'), h('strong', {}, showBidi(baseName(x.rel))));
            return box;
        }
        const parts = t.path.split('/');
        // long paths: the first part, …, the last two directories; beside the terminal only the file name
        const shown = narrow ? [parts.length - 1] : parts.length > 5 ? [0, -1, parts.length - 3, parts.length - 2, parts.length - 1] : parts.map((_, i) => i);
        shown.forEach((i, k) => {
            if (k)
                box.append(h('span', { class: 'sep' }, '›'));
            if (i < 0) {
                box.append(h('span', { class: 'mut' }, '…'));
                return;
            }
            const p = parts[i];
            if (i === parts.length - 1) {
                box.append(h('strong', {}, showBidi(p)));
                return;
            }
            box.append(h('button', {
                class: 'link', title: 'show in tree',
                onclick: () => { const v = view(); v.scope = 'all'; v.filter = ''; if (!treeOn())
                    setTree(true); reveal(parts.slice(0, i + 1).join('/'), true); drawLeft(); },
            }, showBidi(p)));
        });
        // the symbol scope of the caret (class › method)
        if (t.caret && t.mode === 'code') {
            for (const o of scopeAt(outlineOf(t), t.caret.line).slice(narrow ? -1 : -2)) {
                box.append(h('span', { class: 'sep' }, '›'), h('button', { class: 'link sym sym-' + (TYPE_KINDS.has(o.kind) ? 'type' : 'fn'),
                    title: `${o.kind} · line ${o.line}`, onclick: () => gotoLineNum(o.line) }, TYPE_KINDS.has(o.kind) ? o.name : `${o.name}()`));
            }
        }
        return box;
    }
    const isChanged = (t) => !!t.marks && (t.marks.untracked || t.marks.added.length + t.marks.changed.length + t.marks.deleted.length > 0)
        || changedSet().has(t.path);
    function selOf(t) {
        return t.caret ? t.caret.sel : null;
    }
    function insertRef() {
        const t = cur();
        if (!t || !sessionOwns() || isExt(t))
            return;
        if (!deps.insert(reference(t.path, selOf(t)) + ' '))
            deps.toast('No live session of this project');
        else if (!warnHidden(t.path, `Inserted ${reference(t.path, selOf(t))}`))
            deps.toast(`Inserted ${reference(t.path, selOf(t))}`);
    }
    function drawHead() {
        const t = cur();
        clear(headEl);
        headEl.classList.toggle('hidden', !t);
        headEl.classList.toggle('ext', isExt(t));
        headEl.classList.remove('cbar');
        if (!t)
            return;
        const v = view();
        const f = t.file;
        const abs = absolutePath(t.path);
        const ib = (glyph, title, run, cls = '', disabled = false) => h('button', { class: 'ib ' + cls, title, 'aria-label': title, disabled, onclick: run }, glyph);
        if (isExt(t) && xo) { // Notes (board 01): the chip, Preview / Edit, Reveal in Finder, Copy path, more
            const more = ib(tbIcon('more'), 'more', () => void extMenu(more, t.path, false), 'more');
            const reveal = nativeFileMenu(abs, false, deps.toast).find((e) => !!e && 'run' in e);
            const path = crumbs(t);
            path.append(h('span', { class: 'scratch-chip ext-chip', title: xo.chipTitle }, xo.chip));
            headEl.append(path, h('div', { class: 'actions' }, f && langOf(t.path) === 'md' ? markdownModeControl(t.mode, (mode) => setMode(t, mode)) : null, reveal && !narrow ? h('button', { class: 'mini', onclick: reveal.run }, fi('diro'), reveal.label) : null, !narrow ? h('button', { class: 'mini', title: abs, onclick: () => void navigator.clipboard?.writeText(abs).then(() => deps.toast('Copied')) }, fi('copy'), 'Copy path') : null, more));
            return;
        }
        if (isExt(t)) {
            const more = ib(tbIcon('more'), 'more', () => void extMenu(more, t.path, false), 'more');
            const chip = h('span', { class: 'scratch-chip ext-chip', title: 'Not part of a project: no Git, no search, never sent to the agent.' }, narrow ? 'EXTERNAL' : 'EXTERNAL · NOT SHARED');
            // narrow (a phone, a grid pane): a compact chip right after the name (design 09b) - the banner says "not shared"
            const path = crumbs(t);
            if (narrow)
                path.append(chip);
            headEl.append(path, h('div', { class: 'actions' }, narrow ? null : chip, f && langOf(t.path) === 'md' ? markdownModeControl(t.mode, (mode) => setMode(t, mode)) : null, !narrow ? h('button', { class: 'mini', title: `Copy into ${rawProjectKey(project)} - the copy becomes visible to the session`, onclick: () => void transfer(t.path, 'copy') }, 'Copy to project…') : null, v.back.length ? ib(tbIcon('back'), kbd('back ⌘[', 'Ctrl'), back) : null, v.fwd.length ? ib(tbIcon('fwd'), kbd('forward ⌘]', 'Ctrl'), forward) : null, f ? ib(tbIcon('outline'), kbd('outline (⌘⇧O)'), showOutline, 'wide') : null, more));
            return;
        }
        const ij = () => { window.location.href = `idea://open?file=${encodeURIComponent(abs)}&line=${t.caret?.line ?? 1}`; };
        headEl.classList.toggle('cbar', narrow);
        if (narrow)
            return compactHead(t, ib, ij);
        const tg = (...xs) => {
            const kids = xs.filter((x) => !!x);
            return kids.length ? h('span', { class: 'tg' }, ...kids) : null;
        };
        // layout A: navigation · this file in git · the agent · ⋯ - IntelliJ, outline and the rest are in ⋯
        const acts = h('div', { class: 'actions' }, isScratch(t.path) && !narrow ? h('span', { class: 'scratch-chip', title: `${SCRATCH_DIR} is kept out of git (info/exclude)` }, 'SCRATCH · NOT IN GIT') : null, f && langOf(t.path) === 'md' ? markdownModeControl(t.mode, (mode) => setMode(t, mode)) : null, deps.marks?.(project).get(t.path)?.letter === 'U' ? h('button', { class: 'mini', title: 'Add the current file to Git', onclick: () => deps.stageFile?.(project, t.path) }, '+ Git') : null, tg(ib(tbIcon('back'), kbd('back ⌘[', 'Ctrl'), back, 'nav', !v.back.length), ib(tbIcon('fwd'), kbd('forward ⌘]', 'Ctrl'), forward, 'nav', !v.fwd.length)), tg(f ? ib(tbIcon('blame'), blameOn ? 'inline blame: on (click hides)' : 'inline blame: off', () => { blameOn = !blameOn; store.set('piper.files.blame', blameOn); t.ed?.refreshBlame(); drawHead(); if (blameOn)
            void loadBlame(t); }, (blameOn ? 'on' : '') + ' wide') : null, deps.history && f ? ib(tbIcon('history'), 'history and blame of the file', () => deps.history?.(project, t.path), 'wide') : null, isChanged(t) || t.mode === 'diff' ? ib(tbIcon('diff'), kbd('diff against HEAD (⌘⇧D)', 'Ctrl'), () => toggleDiff(), t.mode === 'diff' ? 'on' : '') : null), tg(sessionOwns() ? ib(tbIcon('at'), `insert ${showBidi(reference(t.path, selOf(t)))} into the prompt (⌥⏎) - the reference, never the content`, insertRef, 'at') : null, sessionOwns() && f && !t.hidden ? h('button', { class: 'mini', title: kbd('Actions for the selected code · ⌘⌥A', 'Ctrl'), onclick: () => reviewSelection(t) }, '+ Actions') : null), tg(ib(tbIcon('more'), 'more', async () => {
            const owner = project;
            const native = await nativeItems(abs, false);
            if (project !== owner || cur() !== t)
                return;
            menu(headEl.querySelector('.ib.more'), [
                ['Copy reference', '', () => void navigator.clipboard?.writeText(reference(t.path, selOf(t))).then(() => deps.toast('Copied'))],
                ['Copy path', '', () => void navigator.clipboard?.writeText(t.path).then(() => deps.toast('Copied'))],
                f ? ['File structure', kbd(FILE_KEYS[FILES_FLAGS.keymap].find((r) => r.id === 'outline')?.k ?? '', 'Ctrl'), showOutline] : undefined,
                f ? ['Find usages', '⌥F7', () => findUsages()] : undefined,
                sessionOwns() && f ? ['Note on the line for the review', '', () => { if (t.caret)
                        noteAt(t, t.caret.line); }] : undefined,
                f ? ['Fold all', kbd('⌘⌥[', 'Ctrl'), () => t.ed?.foldAll()] : undefined,
                f ? ['Unfold all', kbd('⌘⌥]', 'Ctrl'), () => t.ed?.unfoldAll()] : undefined,
                f ? ['Reload from disk', '', () => void loadFromDisk(t)] : undefined,
                ['Open in IntelliJ', '', ij],
                idea.ok && f ? ['IntelliJ: info on the symbol', '', () => void symbolInfo()] : undefined,
                t.problems ? [`Problems (${t.problems.length})`, '', () => openPanel('problems')] : undefined,
                ['Copy absolute path', '', () => void navigator.clipboard?.writeText(abs).then(() => deps.toast('Copied'))],
                ...native,
            ], !window.__piperNative ? 'Finder and drag-out: in Piper Desktop.' : '');
        }, 'more')));
        if (projectReturn)
            headEl.append(h('button', { class: 'ghost file-return', title: 'Back to the source session', onclick: projectReturn.back }, `← ${projectReturn.label}`));
        headEl.append(crumbs(t), acts);
    }
    /** layout C (a phone, Files beside the terminal): one row - tree · the file ▾ (open files) › symbol · state · @ · ⋯;
     *  the tab bar is gone and the rest of the head's tools are in ⋯ */
    function compactHead(t, ib, ij) {
        const v = view();
        const f = t.file;
        const name = isScratch(t.path) ? t.path.slice(SCRATCH_DIR.length + 1) : baseName(t.path);
        const path = h('div', { class: 'crumbs' });
        const sw = h('button', { class: 'link fsw', title: `${showBidi(t.path)} · open files`, onclick: () => openFilesMenu(sw) }, icon(name, false), h('strong', {}, showBidi(name)), fi('chev-d'));
        path.append(sw);
        if (t.caret && t.mode === 'code') {
            for (const o of scopeAt(outlineOf(t), t.caret.line).slice(-1)) {
                path.append(h('span', { class: 'sep' }, '›'), h('button', { class: 'link sym sym-' + (TYPE_KINDS.has(o.kind) ? 'type' : 'fn'),
                    title: `${o.kind} · line ${o.line}`, onclick: () => gotoLineNum(o.line) }, TYPE_KINDS.has(o.kind) ? o.name : `${o.name}()`));
            }
        }
        const st = f && t.mode !== 'diff' ? tabState(t) : null;
        const state = st ? h('span', { class: 'sstate ' + (st === 'conflict' || st === 'missing' ? 'bad' : st === 'clean' ? '' : 'warn') }, h('span', { class: 'l' }, stateText(st, t.autoTimer ? AUTOSAVE_MS / 1000 : 0).split(' · ')[0]), h('span', { class: 's' }, st === 'clean' ? '✓' : st === 'saving' ? '…' : st === 'readonly' ? '🔒' : st === 'dirty' ? '●' : '⚠')) : null;
        const more = ib(tbIcon('more'), 'more', async () => {
            const owner = project;
            const native = await nativeItems(absolutePath(t.path), false);
            if (project !== owner || cur() !== t)
                return;
            menu(more, [
                v.back.length ? ['Back', kbd('⌘[', 'Ctrl'), () => void back()] : undefined,
                v.fwd.length ? ['Forward', kbd('⌘]', 'Ctrl'), () => void forward()] : undefined,
                sessionOwns() && f && !t.hidden ? ['Actions for the selection', kbd('⌘⌥A', 'Ctrl'), () => reviewSelection(t)] : undefined,
                isChanged(t) || t.mode === 'diff' ? [t.mode === 'diff' ? 'Back to the code' : 'Diff against HEAD', kbd('⌘⇧D', 'Ctrl'), () => toggleDiff()] : undefined,
                deps.history && f ? ['History and blame', '', () => deps.history?.(project, t.path)] : undefined,
                f ? ['File structure', kbd(FILE_KEYS[FILES_FLAGS.keymap].find((r) => r.id === 'outline')?.k ?? '', 'Ctrl'), showOutline] : undefined,
                f ? ['Find usages', '⌥F7', () => findUsages()] : undefined,
                ['Search in the project', kbd('⌘⇧F', 'Ctrl'), () => openSearch()],
                f ? ['Reload from disk', '', () => void loadFromDisk(t)] : undefined,
                ['Copy reference', '', () => void navigator.clipboard?.writeText(reference(t.path, selOf(t))).then(() => deps.toast('Copied'))],
                ['Copy path', '', () => void navigator.clipboard?.writeText(t.path).then(() => deps.toast('Copied'))],
                deps.phone?.() ? undefined : ['Open in IntelliJ', '', ij],
                ...native,
                null,
                // layout C has no tab bar: the file closes here (its ✕ on a tab elsewhere)
                ['Close file', closeKey(), () => closeTab(t.path)],
            ]);
        }, 'more');
        headEl.append(h('button', { class: 'ib cb-nav' + (treeOn() ? ' on' : ''), title: treeOn() ? 'hide tree' : 'show tree', 'aria-label': 'tree', onclick: () => setTree(!treeOn()) }, fi('tree')), path, state ?? "", h('div', { class: 'actions' }, f && langOf(t.path) === 'md' ? markdownModeControl(t.mode, (mode) => setMode(t, mode)) : null, sessionOwns() ? ib(tbIcon('at'), `insert ${showBidi(reference(t.path, selOf(t)))} into the prompt - the reference, never the content`, insertRef, 'at') : null, more));
    }
    function reviewSelection(t) {
        if (!sessionOwns() || isExt(t))
            return;
        const file = t.mode === 'diff' ? diffFile : t.file;
        if (!file?.sha)
            return;
        if (t.hidden)
            return void deps.toast('Not for a session: ' + HIDDEN_TITLE);
        if (t.dirty || t.ed?.dirty())
            return void deps.toast('Save or discard your edits before collecting a versioned review target.');
        const caret = (t.mode === 'diff' ? diffEd : t.ed)?.caret() ?? t.caret;
        const [from, to] = caret?.sel ?? [1, file.total_lines];
        const text = (t.mode === 'diff' ? diffEd?.text() : t.ed?.text()) ?? t.text;
        deps.reviewTarget?.(project, { path: t.path, from, to, old: false, code: text.split('\n').slice(from - 1, to).join('\n'), sha: file.sha });
    }
    function setMode(t, m) {
        if (t.ed)
            t.scroll = t.ed.scrollTop();
        if (m === 'preview')
            t.md = null; // the editor may have changed since the previous render
        t.mode = m;
        drawRight();
        if (m === 'code')
            schedule(t); // S1: an edit whose autosave was due while the diff was shown saves now too
        else
            unschedule(t);
    }
    function toggleDiff() {
        const t = cur();
        if (t && !isExt(t))
            setMode(t, t.mode === 'diff' ? 'code' : 'diff');
    }
    function drawBanners() {
        const t = cur();
        clear(bannerEl);
        if (t && isExt(t))
            return extBanners(t);
        if (!t?.file)
            return;
        if (t.banner) {
            const b = t.banner;
            // mock A s3 / s4: a conflict or a file gone from disk leads with ⚠ and its first sentence in bold
            const cut = b.kind === 'conflict' || b.kind === 'missing' ? b.text.indexOf('. ') : -1;
            const box = h('div', { class: 'fbanner b-' + b.kind }, cut > 0 ? h('span', { class: 'bw', 'aria-hidden': 'true' }, '⚠') : null, h('span', { class: 'grow' }, ...(cut > 0 ? [h('strong', {}, b.text.slice(0, cut + 1)), b.text.slice(cut + 1)] : [b.text])));
            if (b.kind === 'conflict') {
                // design a.html #s3: compare first; nothing is lost either way (Load from disk has an Undo)
                box.append(h('button', { class: 'mini lead', onclick: () => void compareDisk(t) }, 'Compare'), h('button', { class: 'mini', title: kbd('Keep your text - ⌘S asks before it overwrites the disk', 'Ctrl'), onclick: () => keepMine(t) }, 'Keep mine'), h('button', { class: 'mini', onclick: () => void loadFromDisk(t) }, 'Load from disk'));
            }
            else if (b.kind === 'missing') {
                // design a.html #s4: the text goes somewhere real - never a write over a path that is gone (K4 / B3)
                box.append(h('button', { class: 'mini lead', onclick: () => saveAs(t) }, 'Save as…'), h('button', { class: 'mini', onclick: () => void createAgain(t) }, 'Create again'), h('button', { class: 'mini', onclick: () => closeTab(t.path) }, 'Close'));
            }
            else if (b.kind === 'claude' && t.undo != null) {
                box.append(h('button', { class: 'mini', onclick: () => undoLoad(t) }, 'Undo'), h('button', { class: 'mini icon', 'aria-label': 'dismiss', title: 'dismiss', onclick: () => { t.banner = null; t.undo = null; drawBanners(); } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
            }
            else if (b.kind === 'claude') {
                if (isChanged(t))
                    box.append(h('button', { class: 'mini', onclick: () => setMode(t, 'diff') }, kbd('Diff ⌘⇧D', 'Ctrl')));
                box.append(h('button', { class: 'mini', onclick: () => { t.banner = null; t.claude = []; t.ed?.setClaude([], false); drawBanners(); drawTabs(); } }, 'Seen'));
            }
            else
                box.append(h('button', { class: 'mini icon', 'aria-label': 'dismiss', title: 'dismiss', onclick: () => { t.banner = null; drawBanners(); } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
            bannerEl.append(box);
        }
        if (t.hidden && !view().policyUnreadable) {
            bannerEl.append(h('div', { class: 'fbanner b-hidden', title: HIDDEN_TITLE }, h('span', { class: 'fi fi-hidden' }), h('span', { class: 'grow' }, 'Excluded from AI by policy - sandbox coverage may vary. Manual Files operations remain available.')));
        }
        const why = roWhy(t);
        if (why && t.mode === 'code') {
            bannerEl.append(h('div', { class: 'fbanner b-ro' }, h('span', { class: 'lock' }, '🔒'), h('span', { class: 'grow' }, why), t.dirty ? h('button', { class: 'mini', onclick: () => void loadFromDisk(t) }, 'Discard mine') : null));
        } // layout A: "Claude is working" is in the status bar, not a banner over the code
    }
    /** an External file: its conflict / error banner, then the persistent "not shared" one with Copy / Move (design 02) */
    function extBanners(t) {
        if (t.banner) {
            const b = t.banner;
            const box = h('div', { class: 'fbanner b-' + b.kind }, h('span', { class: 'grow' }, b.text));
            if (b.kind === 'conflict' || (b.kind === 'claude' && t.remote)) {
                box.append(h('button', { class: 'mini', onclick: () => void loadFromDisk(t) }, 'Reload (drop mine)'), h('button', { class: 'mini danger', onclick: () => void save(true) }, 'Overwrite'));
            }
            else if (t.undo != null) {
                box.append(h('button', { class: 'mini', onclick: () => undoLoad(t) }, 'Undo'));
            }
            else
                box.append(h('button', { class: 'mini icon', 'aria-label': 'dismiss', title: 'dismiss', onclick: () => { t.banner = null; drawBanners(); } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
            bannerEl.append(box);
        }
        if (xo)
            return; // Notes: the view says once where the files are; no Copy / Move into a project from here
        const editable = !!t.file && writable(t);
        const text = `Outside every project - not shared with the session.${editable ? ' Edits save in place.' : ''}`;
        // design 11: the file itself, outside Piper - the desktop app's reveal and a copy saved anywhere (e.g. the Desktop)
        const x = externalSplit(t.path);
        const reveal = nativeFileMenu(externalAbsolute(t.path), false, deps.toast, project).find((e) => !!e && 'run' in e);
        const saveAs = () => void downloadFile(x.root, x.rel).catch((e) => deps.toast(e instanceof Error ? e.message : String(e)));
        const saveTitle = nativeFiles(project) ? 'Save a copy where you choose, e.g. the Desktop' : 'Save a copy through the browser (Downloads)';
        const acts = narrow
            ? [h('button', { class: 'mini icon fext-more', title: 'Copy / Move to the project', 'aria-label': 'more', onclick: (e) => {
                        const at = e.currentTarget;
                        menu(at, [['Copy to project…', '', () => void transfer(t.path, 'copy')], ['Move to project…', '', () => void transfer(t.path, 'move')], null,
                            reveal ? [reveal.label, '', reveal.run] : undefined, ['Save as…', '', saveAs],
                            ['Copy absolute path', '', () => void navigator.clipboard?.writeText(externalAbsolute(t.path)).then(() => deps.toast('Copied'))]]);
                    } }, tbIcon('more'))]
            : [h('button', { class: 'mini', onclick: () => void transfer(t.path, 'copy') }, 'Copy…'), h('button', { class: 'mini', onclick: () => void transfer(t.path, 'move') }, 'Move…'),
                h('span', { class: 'fext-sep', 'aria-hidden': 'true' }),
                reveal ? h('button', { class: 'mini fext-reveal', onclick: reveal.run }, reveal.label) : null,
                h('button', { class: 'mini fext-save', title: saveTitle, onclick: saveAs }, 'Save as…')];
        bannerEl.append(h('div', { class: 'fbanner b-hidden fext-banner' }, h('span', { class: 'fext-glyph', 'aria-hidden': 'true' }, '↗'), h('span', { class: 'grow' }, text), ...acts));
    }
    function drawStatus() {
        const t = cur();
        clear(statusEl);
        statusEl.classList.toggle('hidden', !t);
        if (!t)
            return;
        const v = view();
        const c = t.caret;
        const f = t.file;
        const bits = [];
        // layout A: the document's state first (✓ saved / ● unsaved / conflict), then where the last change came from
        if (t.mode === 'diff') {
            bits.push(h('span', { class: 'sstate wstate ro' }, '🔒 read-only review'));
        }
        else if (f) {
            const why = f.read_only ? 'Read-only on disk. Change file permissions before saving.' : roWhy(t);
            const st = f.read_only && !t.remote ? 'readonly' : tabState(t);
            // the words say what really happens next: "saves in 2 s" only while the timer runs (S1)
            bits.push(h('span', { class: 'sstate wstate ' + STATE_CLASS[st], title: why || kbd(`edits save themselves ${AUTOSAVE_MS / 1000} s after the last keystroke, or now with ⌘S (sha lock, audit gui-write); not while a banner asks`, 'Ctrl') }, st === 'readonly' && t.dirty ? '● unsaved · read-only now' : kbd(stateText(st, t.autoTimer ? AUTOSAVE_MS / 1000 : 0), 'Ctrl')));
        }
        else if (t.image)
            bits.push(h('span', {}, 'image'));
        if (!isExt(t) && deps.working(project) && !t.hidden) {
            bits.push(h('span', { class: 'origin work', title: kbd('Claude is working in this project - you can still edit; if it changes this file first, ⌘S asks before overwriting.', 'Ctrl') }, h('span', { class: 'st run' }), 'Claude is working'));
        }
        else if (t.claude.length && !isExt(t)) {
            bits.push(h('span', { class: 'origin', title: 'the marked lines are the last edit of the agent' }, h('span', { class: 'ag' }), 'Claude, last edit'));
        }
        bits.push(h('span', { class: 'grow' }));
        // the bottom panel's switches (IntelliJ's tool window buttons): a click opens it, a second click closes it
        if (!isExt(t)) {
            const probs = t.problems?.length ?? 0;
            const pts = [
                ['usages', 'Usages', v.usages ? String(v.usages.hits.length) : ''],
                ['search', 'Search', v.search.result ? `${v.search.result.matches.length}${v.search.result.truncated ? '+' : ''}` : ''],
                ['problems', 'Problems', probs ? String(probs) : ''],
                ['diag', 'Diagnostics', ''],
                ['turns', 'Turns', ''],
            ].filter(([k]) => (k !== 'diag' || !!deps.diagOn?.()) && (k !== 'usages' || !!v.usages || (v.panel.open && v.panel.tab === k))
                && (k !== 'turns' || (!isExt(t) && !!deps.sessionOf?.(project)) || (v.panel.open && v.panel.tab === k)));
            for (const [k, l, n] of pts) {
                const on = v.panel.open && v.panel.tab === k;
                bits.push(h('button', { class: 'pt' + (on ? ' on' : '') + (k === 'problems' && probs ? ' warn' : ''), 'data-panel': k,
                    title: kbd(on ? `close (⌘⌥↓) · F4 next · ⇧F4 previous` : `open ${l} (⌘⌥↓)`, 'Ctrl'), 'aria-pressed': on ? 'true' : 'false',
                    onclick: () => { if (on)
                        togglePanel();
                    else
                        openPanel(k); } }, l, n ? h('span', { class: 'n' }, n) : null));
            }
        }
        if (c && f) {
            bits.push(h('span', { class: 'pos', title: kbd('Go to line ⌘L', 'Ctrl'), onclick: () => gotoLine() }, c.cursors > 1 ? `${c.cursors} cursors · ${kbd(FILE_KEYS[FILES_FLAGS.keymap].find(r => r.id === 'nextOccurrence').k, 'Ctrl')} next · Esc one` : `Ln ${c.line}, Col ${c.col}`));
            if (c.sel[1] > c.sel[0])
                bits.push(h('span', {}, `${c.sel[1] - c.sel[0] + 1} lines`));
        }
        if (f)
            bits.push(h('span', { class: 'x', title: 'line endings' }, f.eol === '\r\n' ? 'CRLF' : 'LF'), h('span', { class: 'x', title: 'encoding' }, 'UTF-8'), h('span', { title: 'language (syntax highlighting)' }, langOf(t.path)));
        const br = isExt(t) ? '' : deps.branch?.(project) ?? '';
        if (isExt(t) && !xo)
            bits.push(h('span', { class: 'mut' }, 'External'));
        if (idea.ok && !isExt(t))
            bits.push(h('span', { class: 'idea', title: 'IntelliJ is running: Problems and symbol info come from it (usages are a whole-word text search)' }, h('i', {}), 'IDEA'));
        if (br)
            bits.push(h('span', { class: 'br', title: 'branch' }, fi('branch', 'gi'), showBidi(br)));
        statusEl.append(...bits.filter((x) => x !== null));
    }
    /** F06: the empty editor is a hub - Go to file / Search, the files changed in this session, the recent ones */
    function emptyProject() {
        const root = view().dirs.get('.');
        return !!root && !root.truncated && !root.entries.some(e => !e.noise);
    }
    function emptyEl() {
        if (xo)
            return xo.empty?.() ?? h('div', { class: 'fempty' }, h('p', { class: 'mut small' }, 'Pick a note on the left'));
        const v = view();
        const hub = emptyHub([...changedSet()], v.recent);
        const row = (p, right, cls = '') => {
            const name = p.slice(p.lastIndexOf('/') + 1);
            const dir = p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '';
            return h('button', { class: 'fe-row' + cls, title: showBidi(p), onclick: () => void open(p) }, h('span', { class: 'nm' }, showBidi(name)), h('span', { class: 'dir' }, showBidi(leftCut(dir, 40))), right);
        };
        const sec = (title, rows) => h('section', { class: 'fe-sec' }, h('div', { class: 'sec-h' }, title), ...rows);
        const changed = hub.changed.map((p) => {
            const m = markOf(p);
            return row(p, h('span', { class: 'gm', title: m?.word ?? 'changed' }, m?.letter ?? 'M'));
        });
        if (hub.more)
            changed.push(h('button', { class: 'fe-more link small', onclick: () => { v.scope = 'changed'; v.filter = ''; if (!treeOn())
                    setTree(true); drawLeft(); } }, `+ ${hub.more} more in Changed`));
        const recent = hub.recent.map((p) => { const at = v.recentAt.get(p); return row(p, at ? h('span', { class: 'when' }, ago(at)) : null); });
        return h('div', { class: 'fempty fe-hub' }, h('div', { class: 'fe-in' }, h('h3', { class: 'fe-title' }, showBidi(rawProjectKey(project))), h('div', { class: 'fe-acts' }, h('button', { onclick: () => quickOpen() }, 'Go to file', h('kbd', {}, kbd('⌘P'))), h('button', { onclick: () => openSearch() }, 'Search', h('kbd', {}, kbd('⌘⇧F')))), changed.length ? sec('Changed in this session', changed) : null, recent.length ? sec('Recently opened', recent) : null, emptyProject() ? h('div', {}, h('p', { class: 'mut small' }, 'No files yet'), h('button', { onclick: () => { if (!treeOn())
                setTree(true); startCreate('.', 'file'); } }, fi('new'), 'New file'))
            : !changed.length && !recent.length ? h('p', { class: 'mut small' }, 'Pick a file in the tree') : null));
    }
    function drawRight(line = 0, column = 1) {
        const t = cur();
        closeMenu();
        drawTabs();
        applyTree();
        drawHead();
        drawBanners();
        drawStatus();
        drawPanel();
        for (const x of view().tabs)
            if (x.ed && x !== t)
                x.scroll = x.ed.scrollTop();
        diffEd?.destroy();
        diffEd = null;
        diffFile = null;
        diffStep = null;
        clear(bodyEl);
        httpCur = null;
        if (!t) {
            bodyEl.append(project ? emptyEl() : h('div', { class: 'fempty' }, h('p', {}, 'Pick a project')));
            return;
        }
        if (t.mode === 'diff')
            return void bodyEl.append(diffBox(t));
        if (t.image) {
            const xi = externalSplit(t.path);
            const img = h('img', { src: t.image, alt: xi ? baseName(xi.rel) : t.path });
            const cap = h('div', { class: 'mut small' });
            img.addEventListener('load', () => { cap.textContent = markBidi(`${img.naturalWidth} × ${img.naturalHeight} px`); });
            const source = xi ? { path: xi.rel, url: t.image, context: externalRootPath(xi.root) } : { path: t.path, url: t.image, context: rawProjectKey(project) };
            bodyEl.append(imagePreview(img, () => openImageView(deps, source), cap));
            return;
        }
        if (t.card)
            return void bodyEl.append(extCard(t));
        const f = t.file;
        if (!f)
            return;
        if (t.mode === 'preview') {
            if (!t.md) {
                const blocks = parseMarkdown((t.ed ? t.ed.text() : t.text).split('\n'));
                const markdownProject = project;
                const xm = externalSplit(t.path);
                t.md = h('div', { class: 'fmd' }, renderMarkdown(blocks, {
                    openRel: (href) => {
                        if (xm) {
                            // a link of an External Markdown file: inside its root only
                            const r = resolveRel(xm.rel, href);
                            if (r && IMAGE_RE.test(r))
                                openImageView(deps, { path: r, context: externalRootPath(xm.root), load: () => rawImage(xm.root, r) });
                            else if (r)
                                void open(externalId(xm.root, r));
                            else
                                deps.toast(`Link outside ${externalRootPath(xm.root)}: ${href}`);
                            return;
                        }
                        const p = resolveRel(t.path, href);
                        if (p && IMAGE_RE.test(p))
                            openImageView(deps, { path: p, context: rawProjectKey(markdownProject), load: () => rawImage(markdownProject, p) });
                        else if (p)
                            jump(p, 0);
                        else
                            deps.toast(`Link outside the project: ${href}`);
                    },
                }));
            }
            bodyEl.append(t.md);
            return;
        }
        if (isHttpFile(t.path) && !isExt(t)) {
            const st = t.http ?? (t.http = newHttpTab());
            const tab = t;
            httpCur = httpView({ project, path: t.path, toast: deps.toast, modal: deps.modal, closeModal: deps.closeModal,
                openFile: (p, line) => void open(p, line ?? 0),
                linesChanged: () => httpLines(tab),
                changed: () => { if (cur() === tab)
                    httpLines(tab); } }, st);
            bodyEl.append(httpCur.bar);
        }
        const host = h('div', { class: 'fcode' });
        bodyEl.append(host);
        if (httpCur) {
            bodyEl.append(httpCur.res);
            httpCur.draw();
            void httpCur.load();
        }
        void mountEditor(t, host, line, column);
    }
    /** an External file without an inline view: binary, or past the preview limit (design 08) */
    function extCard(t) {
        const c = t.card;
        const x = externalSplit(t.path);
        if (!x)
            return h('div', { class: 'fempty' });
        const abs = externalAbsolute(t.path);
        // the desktop app's own reveal (its platform label); a browser shows it disabled with the hint
        const native = nativeFileMenu(abs, false, deps.toast, project).find((e) => !!e && 'run' in e);
        const reveal_ = h('button', { disabled: !native, title: native ? '' : 'Open it from the desktop app or your file manager.',
            onclick: () => native?.run() }, native?.label ?? 'Reveal in Finder');
        return h('div', { class: 'fempty fext-card' }, h('div', { class: 'fe-in' }, h('h3', { class: 'fe-title' }, h('span', { class: 'fext-glyph', 'aria-hidden': 'true' }, '↗'), ' ', showBidi(baseName(x.rel))), h('p', { class: 'mut small' }, [c.size !== null ? sizeText(c.size) : '', langOf(t.path)].filter((x) => x && x !== 'plain').join(' · ')), h('p', {}, !c.large ? 'No inline preview for this file type.' : c.size !== null && c.size <= 10 * 1024 * 1024
            ? 'Larger than the 2 MiB text preview limit.' : 'Larger than the 10 MiB preview and download limit.'), h('p', { class: 'mut small' }, 'PDF, Office, archive and binary files open outside Piper.'), h('div', { class: 'fe-acts' }, h('button', { disabled: c.size !== null && c.size > 10 * 1024 * 1024, onclick: () => void downloadFile(x.root, x.rel).catch(err) }, 'Download'), reveal_), h('p', { class: 'mut small' }, nativeFiles(project) ? 'Download saves a copy through the browser.' : 'Download saves a copy through the browser. Open it from the desktop app or your file manager.')));
    }
    async function prepareEditor(t) {
        const epoch = t.epoch;
        const key = project;
        const ed = await createEditor({
            path: t.path, text: t.text, readOnly: !writable(t), wrap: !!deps.phone?.() || matchMedia('(max-width: 480px)').matches, // layout C: a phone-wide window wraps too
            onDirty: (d) => { t.dirty = d; drawTabs(); drawStatus(); if (deps.working(key))
                drawBanners(); },
            onCaret: (c) => {
                const prevLine = t.caret?.line;
                t.caret = c;
                if (cur() === t) {
                    scheduleChrome();
                    if (blameOn && !t.blame && prevLine !== c.line)
                        void loadBlame(t);
                }
            },
            onEdit: () => {
                t.revision++;
                if (t.undo != null) {
                    t.undo = null; // a later edit must not be overwritten by the old banner
                    if (cur() === t)
                        drawBanners();
                }
                schedule(t);
            },
            onSave: () => void save(),
            onDefinition: (w, ln) => { t.caret = t.ed?.caret() ?? t.caret; void gotoDefinition(w, ln); },
            onMenu: (e, c) => { t.caret = c; codeMenu(t, e, c); },
            onNote: (ln) => noteAt(t, ln),
            blame: (ln) => (blameOn && !isExt(t) && t.blame ? blameText(t.blame[ln - 1]) : null),
            httpRun: (ln) => { const idx = requestAt(t.http?.info ?? null, ln); if (idx >= 0 && cur() === t)
                void httpCur?.run(idx); },
            extraKeys: [
                { key: 'Mod-l', run: () => { gotoLine(); return true; } },
                { key: 'Mod-i', run: () => true }, // ⌘I is Piper's context panel, not selectParentSyntax
                { key: 'Mod-Alt-ArrowDown', run: () => { togglePanel(); return true; } }, // the tool panel, not addCursorBelow
                { key: 'Mod-[', run: () => { if (!back())
                        deps.nav?.(-1); return true; } },
                { key: 'Mod-]', run: () => { if (!forward())
                        deps.nav?.(1); return true; } },
                { key: 'Mod-Shift-d', preventDefault: true, run: () => { toggleDiff(); return true; } },
                { key: 'Alt-Enter', run: () => { insertRef(); return true; } },
                { key: 'Mod-Alt-[', run: () => { t.ed?.foldAll(); return true; } },
                { key: 'Mod-Alt-]', run: () => { t.ed?.unfoldAll(); return true; } },
            ],
        });
        if (t.epoch !== epoch || !views.get(key)?.tabs.includes(t)) {
            ed.destroy();
            return;
        }
        t.ed = ed;
        ed.setMarks(t.marks);
        ed.setProblems(t.problems);
        if (!isExt(t))
            ed.setNotes(notesOf(t.path).map((n) => n.line));
        if (t.claude.length)
            ed.setClaude(t.claude, false);
        // a few live editors stay for quick tab switches; the least recently used others are rebuilt on demand
        const live = view().tabs.filter((x) => x.ed && x !== t && !x.dirty).sort((a, b) => a.used - b.used);
        while (live.length >= EDITORS_MAX)
            dropEditor(live.shift());
    }
    async function mountEditor(t, host, line, column) {
        // The pane can redraw while CodeMirror loads. Share the editor, but mount only in the current host.
        while (!t.ed) {
            try {
                t.edLoading ??= prepareEditor(t).finally(() => { delete t.edLoading; });
                await t.edLoading;
            }
            catch (e) {
                host.append(h('p', { class: 'bad' }, `The editor did not load: ${msg(e)}`));
                return;
            }
            if (cur() !== t || !bodyEl.contains(host))
                return;
        }
        host.append(t.ed.dom);
        if (deps.phone?.() && writable(t))
            host.append(editKeys(t));
        changesPill(t);
        t.ed.setReadOnly(!writable(t));
        if (line) {
            t.ed.reveal(line, true, column);
            t.ed.focus();
        }
        else if (t.scroll)
            t.ed.setScrollTop(t.scroll);
        if (t.http)
            httpLines(t);
        t.caret = t.ed.caret();
        drawStatus();
        drawHead();
    }
    /** board 8: on a phone a floating `Show changes · N lines` over the code of a changed file opens its diff */
    function changesPill(t) {
        const host = bodyEl.querySelector('.fcode');
        host?.querySelector('.fe-changes')?.remove();
        if (!host || !deps.phone?.() || cur() !== t || t.mode !== 'code' || isExt(t) || !isChanged(t))
            return;
        const m = t.marks, n = !m ? 0 : m.untracked ? (t.ed?.text() ?? t.text).split('\n').length
            : [...m.added, ...m.changed].reduce((sum, [a, b]) => sum + b - a + 1, 0);
        host.append(h('button', { type: 'button', class: 'fe-changes', onclick: () => setMode(t, 'diff') }, h('span', { class: 'fi fi-diff', 'aria-hidden': 'true' }), n ? `Show changes · ${n} line${n === 1 ? '' : 's'}` : 'Show changes'));
    }
    /** board 8b: the keys a phone keyboard hides, a row above it while the editor has the focus (mobile.css) */
    function editKeys(t) {
        const keys = [['tab', 'tab', 'Indent'], ['{', '{', ''], ['}', '}', ''], ['(', '(', ''], [')', ')', ''],
            [';', ';', ''], ['left', '←', 'Caret left'], ['right', '→', 'Caret right']];
        return h('div', { class: 'fe-keys', role: 'toolbar', 'aria-label': 'Editor keys' }, ...keys.map(([k, label, aria]) => h('button', {
            type: 'button', tabindex: '-1', ...(aria ? { 'aria-label': aria } : {}),
            onpointerdown: (e) => e.preventDefault(), // the editor keeps the focus (and the keyboard stays up)
            onclick: () => t.ed?.key(k)
        }, label)));
    }
    let chromeTimer = 0;
    /** caret moves: header crumbs + status bar, at most every 80 ms */
    function scheduleChrome() {
        window.clearTimeout(chromeTimer);
        chromeTimer = window.setTimeout(() => { drawHead(); drawStatus(); }, 80);
    }
    function httpLines(t) {
        if (!t.ed || !t.http?.info)
            return;
        const set = new Set();
        const n = t.ed.text().split('\n').length;
        let prev = -1;
        for (let i = 1; i <= n; i++) {
            const idx = requestAt(t.http.info, i);
            if (idx >= 0 && idx !== prev)
                set.add(i);
            prev = idx;
        }
        t.ed.setHttpLines(set);
    }
    /** Native entries never wait for piperd: a context menu must open even while the daemon restarts or is slow.
     *  The host validates the path again before every native action. */
    async function nativeItems(abs, directory) {
        if (!abs)
            return [];
        return nativeFileMenu(abs, directory, deps.toast, project).map((it) => !it ? null : 'group' in it ? [it.group] : [String(it.label), it.keys ?? '', it.run]);
    }
    /** a context menu: [label] = section title, null = separator, [label, keys, run, cls?] */
    function menu(at, items, foot = '') {
        const entries = items.map((it) => {
            if (!it)
                return it;
            if (it.length === 1)
                return { group: showBidi(it[0]) };
            const [label, keys, run, cls] = it;
            return { label: showBidi(label), keys: keys || undefined, run, danger: cls === 'danger' };
        });
        if (deps.menuSheet?.(entries, foot))
            return;
        openMenu(at, entries, { label: 'editor', back: () => cur()?.ed?.focus(), ...(foot ? { foot } : {}) });
    }
    function codeMenu(t, e, c) {
        if (isExt(t)) {
            // a file outside the project: no navigation, git or prompt - only the way into the project
            return menu({ x: e.clientX, y: e.clientY }, [
                ['Outline', kbd('⌘⇧O'), showOutline],
                null,
                ['Copy to project…', '', () => void transfer(t.path, 'copy')],
                ['Move to project…', '', () => void transfer(t.path, 'move')],
                null,
                ['Copy absolute path', '', () => void navigator.clipboard?.writeText(externalAbsolute(t.path)).then(() => deps.toast('Copied'))],
            ]);
        }
        const name = c.word;
        const ref = reference(t.path, c.sel);
        menu({ x: e.clientX, y: e.clientY }, [
            name ? ['NAVIGATE'] : undefined,
            name ? [`Go to definition of ${name}`, kbd('⌘click'), () => void gotoDefinition(name, c.line)] : undefined,
            name ? [`Find usages of ${name}`, '⌥F7', () => findUsages(name)] : undefined,
            ['Outline', kbd('⌘⇧O'), showOutline],
            null,
            sessionOwns() ? ['FOR CLAUDE'] : undefined,
            sessionOwns() ? [`Insert ${ref.length > 40 ? '…' + ref.slice(-38) : ref}`, '⌥⏎', insertRef] : undefined,
            sessionOwns() ? [`Note on line ${c.line} for the review`, 'gutter', () => noteAt(t, c.line)] : undefined,
            null,
            ['GIT'],
            isChanged(t) ? ['Diff against HEAD', kbd('⌘⇧D', 'Ctrl'), toggleDiff] : undefined,
            deps.history ? ['History and blame', '', () => deps.history?.(project, t.path)] : undefined,
            null,
            ['Copy reference', '', () => void navigator.clipboard?.writeText(ref).then(() => deps.toast('Copied'))],
            idea.ok && name ? [`IntelliJ: info on ${name}`, '', () => void symbolInfo()] : undefined,
        ]);
    }
    // ---------------------------------------------------------------- notes on a line (9.7 #3)
    function noteAt(t, n) {
        if (!sessionOwns() || isExt(t))
            return;
        const file = t.mode === 'diff' ? diffFile : t.file;
        if (!file?.sha)
            return;
        if (t.hidden)
            return void deps.toast('Not for a session: ' + HIDDEN_TITLE);
        if (t.dirty || t.ed?.dirty())
            return void deps.toast('Save or discard your edits before collecting a versioned review target.');
        const text = (t.mode === 'diff' ? diffEd?.text() : t.ed?.text()) ?? t.text;
        deps.reviewTarget?.(project, { path: t.path, from: n, to: n, old: false, code: text.split('\n')[n - 1] ?? '', sha: file.sha });
    }
    // ---------------------------------------------------------------- change markers, blame (9.7 #3, #7)
    async function loadMarks(t) {
        if (isExt(t))
            return;
        const key = project;
        try {
            t.marks = (await api.marks(key, t.path)).data;
        }
        catch {
            t.marks = null; // not a repo, or an older piperd: no markers, no noise
        }
        if (key !== project)
            return;
        if (!t.dirty)
            t.ed?.setMarks(t.marks);
        if (t === cur()) {
            drawHead();
            changesPill(t);
        }
    }
    async function loadBlame(t) {
        if (t.blame || t.blameLoading || !t.file || isExt(t))
            return;
        t.blameLoading = true;
        try {
            t.blame = (await api.blame(project, t.path)).data?.lines ?? [];
        }
        catch {
            t.blame = []; // untracked or not a repo
        }
        t.blameLoading = false;
        t.ed?.refreshBlame();
    }
    let diffEd = null;
    let diffFile = null;
    let diffStep = null;
    let diffEdge = 0;
    let diffAdvancing = false;
    function diffBox(t) {
        return mergeBox(t);
    }
    function mergeBox(t) {
        const box = h('div', { class: 'fdiff' }, h('p', { class: 'mut' }, 'Loading diff…'));
        const key = project;
        const query = new URLSearchParams({ project: key, path: t.path, tree: 'HEAD' });
        Promise.all([call('GET', '/api/fs/blob?' + query), projectDiff(key, t.path), loadCM()]).then(async ([response, patch, cm]) => {
            if (!box.isConnected || key !== project || t.mode !== 'diff')
                return;
            const left = response.data;
            if (!left)
                return;
            clear(box);
            const metadata = diffMetadata(patch, left);
            const header = h('div', { class: 'sbs-head small' }, h('span', { class: 'mut' }, 'HEAD → working tree · read-only'), h('button', { class: 'mini', title: 'Previous change, continuing across files', onclick: () => diffStep?.(-1) }, '↑ ⇧F7'), h('button', { class: 'mini', title: 'Next change, continuing across files', onclick: () => diffStep?.(1) }, '↓ F7'), h('button', { class: 'mini', onclick: () => deps.diff(key, t.path) }, 'Review in the Git panel'));
            box.append(header);
            for (const line of metadata)
                box.append(h('p', { class: 'mut small' }, line));
            const workingSymlink = /^new (?:file )?mode 120000$/m.test(patch) ||
                (left.mode === '120000' && !/^new mode 100/m.test(patch) && !/^deleted file mode /m.test(patch));
            if (workingSymlink) {
                box.append(h('p', { class: 'mut small' }, 'Working tree: symlink (target text in the patch)'), h('pre', { class: 'mono' }, patch || left.text || ''));
                return;
            }
            if (/^Binary files |^GIT binary patch/m.test(patch)) {
                box.append(h('p', { class: 'mut small' }, 'Binary change; text diff unavailable'));
                return;
            }
            const deleted = /^deleted file mode /m.test(patch);
            if (deleted)
                box.append(h('p', { class: 'mut small' }, 'Deleted from the working tree'));
            if (left.state === 'binary' || left.state === 'too_large')
                return;
            let right;
            try {
                right = deleted ? { path: t.path, total_lines: 0, offset: 0, lines: [], final_newline: true }
                    : (await api.read(key, t.path)).data;
                while (right && right.lines.length < right.total_lines) {
                    const more = (await api.read(key, t.path, right.lines.length)).data;
                    if (!more?.lines.length)
                        throw new Error('Incomplete working file');
                    if (more.sha !== right.sha)
                        throw new Error('File changed while loading the diff; reopen it');
                    right = { ...right, lines: [...right.lines, ...more.lines] };
                }
            }
            catch (e) {
                box.append(h('p', { class: 'bad' }, 'Working tree: ' + msg(e)));
                return;
            }
            if (!right || !box.isConnected || key !== project || t.mode !== 'diff')
                return;
            if (right.final_newline === false && right.total_lines)
                box.append(h('p', { class: 'mut small' }, 'Working tree: no final newline'));
            const original = left.text ?? '';
            const text = fileContent(textOf(right), right.eol, right.final_newline);
            if (original === text && !metadata.length)
                box.append(h('p', { class: 'mut small' }, 'No changes against HEAD.'));
            const editor = await createEditor({
                path: t.path, text, original, readOnly: true,
                onDirty: () => { }, onCaret: () => { }, onSave: () => { }, onDefinition: () => { }, onMenu: () => { },
                onNote: (line) => noteAt(t, line), blame: () => null,
                extraKeys: [
                    { key: 'F7', run: () => { diffStep?.(1); return true; }, preventDefault: true },
                    { key: 'Shift-F7', run: () => { diffStep?.(-1); return true; }, preventDefault: true },
                    { key: 'Mod-Shift-d', run: () => { toggleDiff(); return true; }, preventDefault: true },
                ],
            });
            if (!box.isConnected || key !== project || t.mode !== 'diff') {
                editor.destroy();
                return;
            }
            diffEd = editor;
            diffFile = right;
            diffStep = dir => {
                const view = cm.EditorView.findFromDOM(editor.dom);
                if (!view)
                    return;
                const before = view.state.selection.main.head;
                (dir > 0 ? cm.goToNextChunk : cm.goToPreviousChunk)({ state: view.state, dispatch: transaction => {
                        const after = transaction.state.selection.main.head;
                        if (dir > 0 ? after > before : after < before)
                            view.dispatch(transaction);
                    } });
                if (view.state.selection.main.head !== before) {
                    view.focus();
                    return;
                }
                if (diffAdvancing)
                    return;
                void advance();
                async function advance() {
                    diffAdvancing = true;
                    try {
                        const paths = deps.reviewPaths?.(key) ?? [...deps.changed(key)].sort();
                        const next = paths[paths.indexOf(t.path) + dir];
                        if (dir > 0)
                            await deps.reviewLeave?.(key, t.path, right?.sha ?? null, left?.oid ?? null, left?.mode ?? null);
                        if (!next) {
                            deps.toast(dir > 0 ? 'All changed files reviewed. Prepare the task in Review.' : 'First changed file.');
                            return;
                        }
                        diffEdge = dir;
                        await open(next);
                        const tab = cur();
                        if (tab?.path === next && key === project && tab.mode !== 'diff')
                            setMode(tab, 'diff');
                    }
                    catch (error) {
                        deps.toast(msg(error));
                    }
                    finally {
                        diffAdvancing = false;
                    }
                }
            };
            editor.setMarks(t.marks);
            editor.setNotes(notesOf(t.path).map((x) => x.line));
            box.append(editor.dom);
            editor.focus();
            if (diffEdge) {
                const view = cm.EditorView.findFromDOM(editor.dom), dir = diffEdge;
                diffEdge = 0;
                if (view) {
                    view.dispatch({ selection: { anchor: dir > 0 ? 0 : view.state.doc.length } });
                    (dir > 0 ? cm.goToNextChunk : cm.goToPreviousChunk)(view);
                    view.focus();
                }
            }
        }).catch((e) => { clear(box); box.append(h('p', { class: 'bad' }, msg(e))); });
        return box;
    }
    // ---------------------------------------------------------------- find in file (CodeMirror's panel: Aa, W, .*, replace)
    function find() {
        const t = cur();
        if (!t?.file)
            return deps.toast('Open a text file');
        if (t.mode !== 'code')
            setMode(t, 'code');
        const sel = t.caret?.selText && !t.caret.selText.includes('\n') ? t.caret.selText : '';
        if (t.ed)
            t.ed.find(sel || undefined);
        else
            window.setTimeout(() => t.ed?.find(sel || undefined), 150);
    }
    // ---------------------------------------------------------------- reading again, saving (9.7 #6)
    /** read the file again: a changed text replaces the editor's when it has no unsaved change (force = drop it) */
    function reread(t, force, bySession = false, fresh = false) {
        const pending = reading.get(t);
        if (pending) {
            // Periodic refreshes join the current read. An explicit reload, a newer session edit or a focus
            // refresh of an External file (fresh) must read once more afterwards, with at most one queued read.
            if (force || bySession || fresh) {
                pending.again = true;
                if (force)
                    pending.force = t.revision;
                pending.bySession ||= bySession;
            }
            return pending.promise;
        }
        const key = project, path = t.path;
        const run = { promise: Promise.resolve(false), again: false, force: force ? t.revision : null, bySession };
        run.promise = Promise.resolve().then(async () => {
            let applied = false;
            try {
                do {
                    if (key !== project || path !== t.path || !views.get(key)?.tabs.includes(t))
                        break;
                    const nextForce = run.force, nextBySession = run.bySession;
                    run.again = run.bySession = false;
                    run.force = null;
                    applied = await rereadOnce(t, nextForce, nextBySession, key, path);
                } while (run.again);
                return applied;
            }
            finally {
                reading.delete(t);
            }
        });
        reading.set(t, run);
        return run.promise;
    }
    async function rereadOnce(t, requested, bySession, key, path) {
        const force = requested !== null;
        const epoch = t.epoch;
        let f;
        try {
            f = await readAll(path, key);
        }
        catch (e) {
            const here = key === project && path === t.path && views.get(key)?.tabs.includes(t);
            // a project file that reads as absent is gone for Files (deleted, moved, another branch) - K4 / B3
            if (here && !externalSplit(path) && e instanceof ApiError && (e.status === 404 || e.status === 410)) {
                markGone(t);
                return true;
            }
            if (force && here) {
                t.banner = { kind: 'error', text: `Not reloaded: ${msg(e)}` };
                if (cur() === t) {
                    drawBanners();
                    drawStatus();
                }
            }
            return false; // preserve the editor and any draft when reading the source failed
        }
        if (!f || key !== project || path !== t.path || !views.get(key)?.tabs.includes(t))
            return false;
        // B10: a save or a newer read moved the baseline while this one ran - its answer is older; the poll looks again
        if (t.epoch !== epoch || saveQueue(t).busy)
            return false;
        if (force && requested !== t.revision) {
            // The consent to replace a draft only covers the version at the click.
            t.remote = f;
            t.banner = { kind: 'conflict', text: 'Your text changed while loading. Compare again before replacing it.' };
            unschedule(t);
            if (cur() === t) {
                drawBanners();
                drawStatus();
            }
            return true;
        }
        const next = textOf(f);
        if (t.version === '' || t.banner?.kind === 'missing') { // back on disk (Create again, a branch switched back)
            if (t.banner?.kind === 'missing')
                t.banner = null;
            if (cur() === t) {
                drawTabs();
                drawBanners();
                drawStatus();
            }
        }
        t.version = f.version || undefined;
        // the policy may have changed, or the tab was renamed (A5): the banner and the eye follow the read
        if (!!f.hidden !== t.hidden) {
            noteHidden(t, t.path, !!f.hidden);
            if (t.ed)
                t.ed.setReadOnly(!writable(t));
            if (cur() === t) {
                drawTabs();
                drawBanners();
                drawStatus();
            }
        }
        if (t.file?.sha && f.sha && t.file.sha === f.sha && !force) {
            if (t.file.read_only !== f.read_only) {
                t.file = f;
                if (cur() === t)
                    drawStatus();
            }
            // S3: the poll saw the change first ("on disk"); the agent's edit signal names who made it
            if (bySession && t.banner && t.banner.kind !== 'error' && t.banner.text.startsWith('Changed on disk') && !t.banner.text.includes('by Claude')) {
                t.banner = { ...t.banner, text: t.banner.kind === 'conflict' ? t.banner.text.replace('Changed on disk', 'Changed on disk by Claude')
                        : t.banner.text.replace('Changed on disk', 'Claude edited this file') };
                if (cur() === t)
                    drawBanners();
            }
            return true;
        }
        if (t.dirty && !force) {
            if (next !== t.text) {
                t.remote = f;
                // Keep Compare current without replacing an interrupted-write warning
                // with a claim that nothing was overwritten.
                if (t.banner?.recovery)
                    return true;
                // design a.html #s3; the origin is the agent's only with its edit signal (S3) - a poll sees "the disk"
                const who = bySession ? 'Changed on disk by Claude' : 'Changed on disk';
                t.banner = { kind: 'conflict', text: `${who} while you were typing. Nothing was overwritten, autosave is paused.` };
                unschedule(t);
                if (cur() === t) {
                    drawBanners();
                    drawStatus();
                }
            }
            return true;
        }
        const prev = (t.ed ? t.ed.text() : t.text).split('\n');
        t.epoch++;
        t.file = f;
        t.text = next;
        t.remote = null;
        if (force)
            t.banner = null;
        t.md = null;
        if (t.ed) {
            // Internal refreshes also fire onEdit. Keep the discarded draft available
            // until the user actually edits, dismisses the banner or restores it.
            const undo = t.undo;
            t.ed.replace(next);
            t.ed.setBaseline(next);
            t.undo = undo ?? null;
        }
        t.dirty = false;
        if (!force && prev.join('\n') !== next) {
            const lines = changedLines(prev, next.split('\n'));
            t.claude = lines;
            t.ed?.setClaude(lines, true);
            const where = lines.length === 1 ? `line ${lines[0]}` : `lines ${lines[0]}–${lines[lines.length - 1]}`;
            if (lines.length)
                t.banner = { kind: 'claude', text: bySession ? `Claude edited this file · ${where}` : `Changed on disk · ${where}` };
        }
        t.blame = null;
        if (blameOn && t.ed)
            void loadBlame(t);
        if (cur() === t) {
            drawTabs();
            drawBanners();
            drawStatus();
            if (t.mode !== 'code')
                drawRight();
        }
        void loadMarks(t);
        void loadProblems(t);
        return true;
    }
    /** "Load from disk" - the banner, the ⋯ menu, Discard mine: the file's text replaces the editor's; unsaved text
     *  is kept for Undo (B18), so the choice can be taken back */
    async function loadFromDisk(t) {
        const mine = t.dirty && t.ed ? t.ed.text() : null;
        await reread(t, true);
        if (t.banner?.kind === 'conflict' && t.remote && t.dirty)
            return;
        if (mine !== null && t.ed && t.dirty && t.ed.text() === mine && t.banner?.kind !== 'error' && t.banner?.kind !== 'missing') {
            return deps.toast('Not loaded: a save of this file was running - try again'); // the read was dropped (B10)
        }
        if (mine === null || t.dirty || !t.ed || t.ed.text() === mine || t.banner?.kind === 'error' || t.banner?.kind === 'missing')
            return;
        t.undo = mine;
        t.banner = { kind: 'claude', text: 'Loaded from disk - your unsaved text was replaced' };
        if (cur() === t)
            drawBanners();
    }
    /** Keep mine: the user's text stays; the next save (⌘S) asks before it overwrites the disk */
    function keepMine(t) {
        t.banner = { kind: 'claude', text: kbd('Keeping your text - ⌘S asks before it overwrites the change on disk', 'Ctrl') };
        if (!t.remote && t.file)
            t.remote = t.file; // a refused save: the next ⌘S confirms, then writes over the disk's sha
        if (cur() === t) {
            drawBanners();
            drawStatus();
        }
    }
    /** Compare: the disk's text beside the user's, read-only (@codemirror/merge); then Keep mine / Load from disk */
    let compareView = null;
    async function compareDisk(t) {
        if (!t.ed)
            return;
        const key = project;
        let disk = t.remote;
        if (!disk) {
            try {
                disk = await readAll(t.path, key);
            }
            catch (e) {
                return err(e);
            }
        }
        if (!disk || key !== project || !t.ed)
            return;
        const merge = await createMergeReview({ path: t.path, left: textOf(disk), right: t.ed.text(), onNote: () => { }, notes: () => new Map(), plain: true });
        compareView?.destroy();
        compareView = merge;
        const done = (then) => () => { deps.closeModal(); merge.destroy(); if (compareView === merge)
            compareView = null; then(); };
        deps.modal(`${baseName(t.path)}: on disk ↔ yours`, h('p', { class: 'mut small' }, 'Left: the file on disk now · right: your unsaved text. Nothing is written until you choose.'), h('div', { class: 'fcompare' }, merge.dom), h('div', { class: 'row fask' }, h('button', { onclick: done(() => keepMine(t)) }, 'Keep mine'), h('button', { onclick: done(() => void loadFromDisk(t)) }, 'Load from disk')));
    }
    /** Undo of "Load from disk": the replaced text is back, unsaved, and the conflict with it */
    function undoLoad(t) {
        if (t.undo == null || !t.ed)
            return;
        const mine = t.undo;
        t.undo = null;
        t.ed.replace(mine);
        t.dirty = t.ed.dirty();
        if (t.dirty && t.file) {
            // the disk's text is still the newer change: the conflict is back, autosave paused, ⌘S asks first
            t.remote = t.file;
            t.banner = { kind: 'conflict', text: 'Your text is back. The file on disk differs - nothing was overwritten, autosave is paused.' };
        }
        else
            t.banner = null;
        unschedule(t);
        if (cur() === t) {
            drawTabs();
            drawBanners();
            drawStatus();
        }
    }
    /** K4 / B3: the file is no longer on disk. The text stays; Save as… / Create again / Close - never an Overwrite
     *  that cannot succeed. Autosave stops until it is back. */
    function markGone(t) {
        if (t.version === '' && t.banner?.kind === 'missing')
            return;
        t.version = '';
        t.remote = null;
        unschedule(t);
        t.banner = { kind: 'missing', text: `This file is no longer on disk (deleted or moved). ${t.dirty ? 'Your text is still here.' : 'Its last text is still here.'}` };
        if (cur() === t) {
            drawTabs();
            drawBanners();
            drawStatus();
        }
    }
    /** Save as… (a vanished file): the text into a new project file, opened in a tab of its own */
    function saveAs(t) {
        const input = h('input', { type: 'text', value: t.path, spellcheck: 'false', autocomplete: 'off' });
        const go = async () => {
            const to = input.value.trim().replace(/^\/+/, '');
            if (!to || !t.ed)
                return;
            deps.closeModal();
            try {
                await api.fsCreate(project, to, 'file', fileContent(t.ed.text(), '\n', true));
            }
            catch (e) {
                return err(e);
            }
            if (to === t.path)
                return void recreated(t);
            deps.toast(`Saved as ${to}`);
            t.dirty = false; // the text lives on in the new file; the gone tab closes without asking
            closeTab(t.path, true);
            void open(to);
        };
        input.addEventListener('keydown', (e) => { if (e.key === 'Enter') {
            e.preventDefault();
            void go();
        } });
        deps.modal('Save as…', h('p', { class: 'mut' }, 'A path in the project - the text is written there as a new file.'), input, h('div', { class: 'row fask' }, h('button', { onclick: () => deps.closeModal() }, 'Cancel'), h('button', { onclick: () => void go() }, 'Save')));
        input.focus();
        input.select();
    }
    /** Create again: the vanished file is written back at its path with the editor's text */
    async function createAgain(t) {
        if (!t.ed)
            return;
        try {
            await api.fsCreate(project, t.path, 'file', fileContent(t.ed.text(), '\n', true));
        }
        catch (e) {
            return err(e);
        }
        recreated(t);
    }
    function recreated(t) {
        t.banner = null;
        t.version = undefined;
        t.dirty = false;
        deps.toast(`Created ${t.path} again`);
        deps.gitChanged?.(project);
        void loadFromDisk(t);
    }
    // ---------------------------------------------------------------- autosave (9.41)
    /** whether a quiet tab may save itself: never over a change on disk (`remote`, its banner asks), never after
     *  a failed save (conflict / error banner), never a read-only file or a diff review - ⌘S still does each of
     *  those on purpose. The sha lock stays: a write against a stale hash fails with the conflict banner. */
    /** 1a: the one state of a tab (filedoc.ts), from its flags */
    const tabState = (t) => docState({ dirty: t.dirty, saving: saveQueue(t).busy, gone: t.version === '' || t.banner?.kind === 'missing',
        conflict: !!t.remote || t.banner?.kind === 'conflict', writable: writable(t) });
    const autoOk = (t) => t.dirty && !!t.ed && writable(t) && t.mode === 'code' && !t.remote
        && t.banner?.kind !== 'conflict' && t.banner?.kind !== 'error' && t.banner?.kind !== 'missing';
    function unschedule(t) {
        if (t.autoTimer)
            clearTimeout(t.autoTimer);
        t.autoTimer = 0;
    }
    /** every edit restarts the quiet timer; the save runs only while the tab is still the shown one */
    function schedule(t) {
        unschedule(t);
        if (!autoOk(t))
            return;
        const key = project;
        t.autoTimer = window.setTimeout(() => {
            t.autoTimer = 0;
            if (key === project && cur() === t && autoOk(t))
                void save(false, null, t, true);
        }, AUTOSAVE_MS);
        if (cur() === t && !statusEl.textContent?.includes('saves in'))
            drawStatus(); // S1: the promise appears with the timer
    }
    /** leaving the tab, the project or the Files view: the pending autosave runs now */
    function flush() {
        const t = cur();
        if (t?.autoTimer && autoOk(t))
            void save(false, null, t, true);
        else if (t)
            unschedule(t);
    }
    async function save(force = false, overwrite = null, t = cur(), auto = false) {
        if (t)
            unschedule(t);
        if (!t?.file || !t.ed)
            return;
        if (t.version === '')
            return markGone(t); // K4: no write to a vanished file - its banner offers Save as…
        // B4: one write at a time - a save asked for meanwhile runs after it, with the sha that write answered
        const q = saveQueue(t);
        const first = !q.busy;
        const key = project; // a queued save writes where it was asked for, not into a project switched to meanwhile
        const run = q.run(() => saveNow(force, overwrite, t, auto, key));
        if (first && project && cur() === t)
            drawStatus(); // "saving…"
        return run.then(() => { if (key === project && cur() === t && !q.busy)
            drawStatus(); }); // the queue is idle: no "saving…" left
    }
    async function saveNow(force, overwrite, t, auto, key) {
        if (!t.file || !t.ed)
            return;
        const text = t.ed.text();
        if (!t.dirty && !force)
            return;
        const xs = externalSplit(t.path);
        const wkey = xs ? xs.root : key, wpath = xs ? xs.rel : t.path;
        if (!overwrite && (force || t.remote || t.banner?.recovery)) {
            if (auto || key !== project || cur() !== t)
                return;
            // Pin the disk version before showing the dialog. A second external edit
            // while it is open must fail the same SHA check as an ordinary save.
            const pin = { sha: t.remote?.sha ?? '', path: t.path, revision: t.revision, epoch: t.epoch };
            if (!pin.sha || t.remote === t.file) {
                try {
                    pin.sha = (await api.read(wkey, wpath, 0)).data?.sha ?? '';
                }
                catch (e) {
                    return err(e);
                }
            }
            if (!pin.sha || key !== project || cur() !== t || pin.path !== t.path || pin.revision !== t.revision) {
                return deps.toast('Not saved: compare the file again before overwriting.');
            }
            const confirm = () => { if (key === project && cur() === t)
                void save(force, pin, t); };
            return xs ? ask(`Overwrite ${externalAbsolute(t.path)} on disk?`, 'Your text replaces the other change, which is lost.', 'Overwrite', confirm)
                : ask(`Overwrite ${t.path} on disk?`, 'Your text replaces the other change, which is lost (git still has the last commit).', 'Overwrite', confirm);
        }
        if (overwrite && (overwrite.path !== t.path || overwrite.epoch !== t.epoch || overwrite.revision !== t.revision)) {
            return deps.toast('Not saved: compare the file again before overwriting.');
        }
        const sha = overwrite?.sha ?? t.file.sha ?? '';
        let wrote = null;
        try {
            // lines joined by LF, no final newline: piperd restores the file's own eol + final newline
            wrote = (await api.write(wkey, wpath, fileContent(text, '\n', false), sha)).data;
        }
        catch (e) {
            const code = e instanceof ApiError ? String(e.json?.code ?? '') : '';
            const why = e instanceof ApiError ? saveFailure(e.status, code) : 'error';
            if (why === 'conflict' || why === 'write_interference')
                t.remote = null; // never reuse a stale version for Compare
            if (why === 'write_interference') {
                unschedule(t);
                t.banner = { kind: 'conflict', text: msg(e), recovery: true };
            }
            else if (why === 'missing' && !xs)
                markGone(t);
            else
                t.banner = why === 'conflict'
                    ? { kind: 'conflict', text: `Not saved: the file changed on disk since you opened it. Nothing was overwritten, autosave is paused.` }
                    : { kind: 'error', text: `Not saved: ${msg(e)}` };
            if (key === project) {
                drawBanners();
                drawStatus();
            } // the status bar no longer promises an autosave
            return;
        }
        if (!auto)
            deps.toast(`Saved ${xs ? baseName(xs.rel) : t.path}`); // an autosave says it in the status bar only
        if (!xs)
            deps.gitChanged?.(key);
        t.banner = null;
        t.remote = null;
        // the lock of the next save is the sha of exactly what was written (piperd's answer) - never a
        // re-read, which could pick up someone else's write; typing during the request stays unsaved
        const lines = text.split('\n');
        t.file = { ...t.file, sha: wrote?.sha ?? '', total_lines: wrote?.total_lines ?? lines.length, offset: 0,
            lines: lines.map((l, i) => `${i + 1}\t${l}`) };
        t.blame = null;
        t.text = text;
        t.epoch++; // a read begun before this write is older than it (B10)
        t.version = wrote?.version || undefined;
        t.undo = null;
        t.ed.setBaseline(text);
        t.dirty = t.ed.dirty();
        if (t.http) {
            t.http.loaded = false;
            if (key === project && cur() === t) {
                httpCur?.draw();
                void httpCur?.load();
            }
        }
        if (key !== project)
            return;
        if (blameOn)
            void loadBlame(t);
        drawTabs();
        drawBanners();
        drawStatus();
        void loadMarks(t);
        void loadProblems(t);
    }
    // ---------------------------------------------------------------- IntelliJ bridge (9.7 #10)
    async function ideaOk() {
        if (Date.now() - idea.at < 60000)
            return idea.ok;
        idea.at = Date.now();
        try {
            idea.ok = !!(await api.ideaStatus()).data?.available;
        }
        catch {
            idea.ok = false;
        }
        return idea.ok;
    }
    async function loadProblems(t) {
        if (isExt(t)) {
            t.problems = null;
            return;
        }
        if (!(await ideaOk())) {
            t.problems = null;
            return;
        }
        const key = project;
        try {
            const r = (await api.ideaProblems(key, t.path)).data;
            t.problems = r?.available ? r.problems : null;
        }
        catch {
            t.problems = null;
        }
        if (key !== project)
            return;
        t.ed?.setProblems(t.problems);
        if (t === cur()) {
            drawHead();
            drawStatus();
            if (view().panel.tab === 'problems')
                drawPanel();
        }
    }
    async function symbolInfo() {
        const t = cur();
        if (!t?.caret?.word)
            return deps.toast('Put the caret on an identifier');
        const c = t.caret;
        try {
            const r = (await api.ideaSymbol(project, t.path, c.line, c.col)).data;
            if (!r?.available)
                return deps.toast('IntelliJ does not respond');
            // N9: an empty answer was a modal with the single word "nothing"
            if (!r.info?.trim())
                return deps.toast(`IntelliJ has no information on ${c.word}`);
            deps.modal(`${c.word} · IntelliJ`, h('pre', { class: 'idea-info' }, r.info));
        }
        catch (e) {
            err(e);
        }
    }
    // ---------------------------------------------------------------- the bottom tool panel
    function openPanel(tab) {
        const v = view();
        v.panel.open = true;
        v.panel.tab = tab;
        if (tab === 'turns')
            void loadTurns();
        else
            drawPanel();
    }
    function togglePanel() {
        const v = view();
        v.panel.open = !v.panel.open;
        drawPanel();
    }
    function openSearch(q = '', glob = '') {
        const v = view();
        if (q)
            v.search.q = q;
        if (glob)
            v.search.glob = glob;
        openPanel('search');
        window.requestAnimationFrame(() => {
            const i = panelEl.querySelector('input.sq');
            i?.focus();
            i?.select();
            if (q)
                void runSearch();
        });
    }
    async function runSearch() {
        const v = view();
        const s = v.search;
        if (!s.q.trim())
            return;
        const seq = s.seq = (s.seq || 0) + 1; // B7: an older, slower answer never replaces a newer one
        s.busy = true;
        s.result = null;
        s.error = '';
        s.cur = -1;
        drawPanel();
        const key = project;
        const asked = { q: s.q, cs: s.cs, all: s.all, literal: !s.rx, word: s.word };
        try {
            const r = await fsGrep(key, s.q, s.glob, { cs: s.cs, limit: 2000, all: s.all, literal: !s.rx, word: s.word, perFile: SEARCH_PER_FILE });
            if (seq !== s.seq)
                return;
            if (key === project) {
                s.result = r.data;
                s.asked = asked;
            }
        }
        catch (e) {
            if (seq !== s.seq)
                return;
            s.error = msg(e); // an invalid regex: under the field, not a toast and "0 matches" (B9)
        }
        s.busy = false;
        drawPanel();
    }
    /** "+ n more in this file": the file's matches without the per-file cap, in place of its first ones */
    async function searchMore(path) {
        const s = view().search;
        const seq = s.seq;
        const key = project;
        const a = s.asked; // the query the list came from, not what the field holds now
        if (!a)
            return;
        try {
            const r = await fsGrep(key, a.q, '', { cs: a.cs, limit: 2000, all: a.all, literal: a.literal, word: a.word, path });
            if (seq !== s.seq || key !== project || !s.result)
                return;
            const at = s.result.matches[s.cur];
            const more = { ...s.result.more };
            delete more[path];
            const all = [...s.result.matches.filter((m) => m.path !== path), ...(r.data?.matches ?? [])]
                .sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : a.line - b.line);
            s.result = { ...s.result, matches: all, more, truncated: s.result.truncated || !!r.data?.truncated };
            if (at)
                s.cur = all.findIndex((m) => m === at || (m.path === at.path && m.line === at.line)); // F4 goes on from the same hit
        }
        catch (e) {
            err(e);
        }
        drawPanel();
    }
    let diagnostic = '';
    /** F4 / ⇧F4: the next / previous result of the panel's list */
    function step(d) {
        const v = view();
        if (v.panel.open && v.panel.tab === 'diag') {
            const buttons = Array.from(el.querySelectorAll('.diagbody .ditem:enabled'));
            if (!buttons.length)
                return;
            const at = buttons.findIndex(b => b.title === diagnostic);
            const next = buttons[at < 0 ? (d > 0 ? 0 : buttons.length - 1) : (at + d + buttons.length) % buttons.length];
            next.click();
            return;
        }
        const list = v.panel.tab === 'search' ? v.search.result?.matches ?? [] : v.panel.tab === 'usages' ? v.usages?.hits ?? [] : [];
        if (!list.length)
            return;
        const st = v.panel.tab === 'search' ? v.search : v.usages;
        st.cur = (st.cur + d + list.length) % list.length;
        const m = list[st.cur];
        jump(m.path, m.line);
        drawPanel();
    }
    async function loadTurns() {
        const v = view();
        const t = cur();
        if (isExt(t)) {
            v.turns = { path: t.path, rows: [], diffPath: '', note: 'a file outside the project has no session turns' };
            return drawPanel();
        }
        const sid = deps.sessionOf?.(project) ?? '';
        if (!t || !sid) {
            v.turns = { path: t?.path ?? '', rows: [], diffPath: '', note: sid ? '' : 'no session of this project' };
            return drawPanel();
        }
        const pending = v.turns = { path: t.path, rows: null, diffPath: '', note: '' };
        drawPanel();
        try {
            const r = (await api.fileTurns(sid, t.path)).data;
            if (v.turns !== pending)
                return;
            v.turns = { path: t.path, rows: r?.turns ?? [], diffPath: r?.diff_path ?? t.path, note: '' };
        }
        catch (e) {
            if (v.turns !== pending)
                return;
            v.turns = { path: t.path, rows: [], diffPath: '', note: msg(e) };
        }
        drawPanel();
    }
    function hitRow(m, active, run, rx) {
        const text = m.text.trim().slice(0, 240);
        const tx = h('span', { class: 'tx mono' });
        const hit = rx ? rx.exec(text) : null;
        // a found line is the project's text: a bidi control in it is a mark, not a reordering (Trojan Source)
        if (hit && hit[0])
            tx.append(showBidi(text.slice(0, hit.index)), h('mark', {}, showBidi(hit[0])), showBidi(text.slice(hit.index + hit[0].length)));
        else
            tx.append(showBidi(text));
        return h('button', { class: 'hit' + (active ? ' on' : ''), onclick: run, 'data-nav': `${m.path}:${m.line}` }, h('span', { class: 'lno mono' }, String(m.line)), tx);
    }
    function hitList(hits, curIdx, pattern, cs, onPick, more, onMore) {
        const box = h('div', { class: 'hits' });
        let rx = null;
        try {
            rx = pattern ? new RegExp(pattern, cs ? '' : 'i') : null;
        }
        catch { /* PCRE-only syntax: no highlight */ }
        for (const g of groupHits(hits)) {
            box.append(h('div', { class: 'hgroup' }, g.group, h('span', { class: 'mut' }, ` ${g.files.reduce((n, f) => n + f.hits.length, 0)}`)));
            for (const f of g.files) {
                const slash = f.path.lastIndexOf('/');
                const hid = f.hits.some((x) => x.hidden) || isHidden(f.path);
                box.append(h('div', { class: 'hfile', title: showBidi(f.path) }, icon(f.path.slice(slash + 1), false), h('span', { class: 'hn' }, showBidi(f.path.slice(slash + 1))), hid && !view().policyUnreadable ? hiddenMark() : null, h('span', { class: 'mut mono hd' }, ' ' + showBidi(leftCut(f.path.slice(0, Math.max(0, slash)), 50))), h('span', { class: 'mut hc' }, ` ${f.hits.length}`)));
                for (const m of f.hits) {
                    const i = hits.indexOf(m);
                    box.append(hitRow(m, i === curIdx, () => onPick(i), rx));
                }
                const n = more?.[f.path] ?? 0;
                if (n && onMore)
                    box.append(h('button', { class: 'hit hmore', onclick: () => onMore(f.path) }, h('span', { class: 'lno' }), h('span', { class: 'tx' }, `+ ${n} more in this file`)));
            }
        }
        return box;
    }
    function drawPanel() {
        const v = view();
        clear(panelEl);
        panelEl.classList.toggle('open', v.panel.open);
        if (!project)
            return;
        persist();
        const t = cur();
        if (v.panel.tab === 'diag' && !deps.diagOn?.())
            v.panel.tab = 'usages';
        // layout A: no strip of tabs under the editor - the status bar's switches open the panel (IntelliJ tool windows);
        // an open panel has a slim title row: its name, the keys, ✕ - dragging the row sets the height
        drawStatus(); // its switches carry the counts and which one is open
        if (!v.panel.open)
            return;
        const names = { usages: 'Usages', search: 'Search', problems: 'Problems', diag: 'Diagnostics', turns: 'Turns' };
        const pclose = h('button', { class: 'ib pclose', title: kbd('close (⌘⌥↓)', 'Ctrl'), 'aria-label': 'close the panel', onclick: () => togglePanel() }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }));
        const strip = h('div', { class: 'ptitle' }, h('strong', {}, names[v.panel.tab]), h('span', { class: 'mut small' }, kbd('F4 next · ⇧F4 previous · ⌘⌥↓ close', 'Ctrl')), h('span', { class: 'grow' }), pclose);
        panelEl.append(strip);
        const body = h('div', { class: 'pbody', style: `height:${v.panel.height}px` });
        panelEl.append(body);
        // drag the title row = height
        strip.addEventListener('mousedown', (e) => {
            if (e.target.closest('button, input'))
                return;
            const y0 = e.clientY;
            const h0 = v.panel.height;
            const mv = (ev) => { v.panel.height = Math.max(120, Math.min(window.innerHeight * 0.7, h0 + (y0 - ev.clientY))); body.style.height = `${v.panel.height}px`; };
            const up = () => { window.removeEventListener('mousemove', mv); window.removeEventListener('mouseup', up); persist(); };
            window.addEventListener('mousemove', mv);
            window.addEventListener('mouseup', up);
        });
        if (v.panel.tab === 'usages') {
            const u = v.usages;
            if (!u)
                return void body.append(h('p', { class: 'mut pad' }, 'Put the caret on an identifier and press ⌥F7 (or right click > Find usages).'));
            body.append(h('div', { class: 'phead' }, h('strong', { class: 'mono' }, u.title), h('span', { class: 'mut' }, u.busy ? ' searching…' : ` ${u.hits.length} usages`), h('span', { class: 'grow' }), u.busy ? null : h('span', { class: 'prec', title: 'whole-word, case-sensitive text search (IntelliJ\'s MCP has no references tool)' }, 'text match'), u.note ? h('span', { class: 'mut small' }, ' ' + u.note) : null));
            body.append(hitList(u.hits, u.cur, usagePattern(u.title), true, (i) => { u.cur = i; const m = u.hits[i]; jump(m.path, m.line); drawPanel(); }));
        }
        else if (v.panel.tab === 'search') {
            const s = v.search;
            const qi = h('input', { type: 'search', class: 'sq mono', placeholder: s.rx ? 'regex (⏎ searches)' : 'text (⏎ searches)', value: s.q, autocomplete: 'off', spellcheck: 'false' });
            const gi = h('input', { type: 'search', class: 'sg mono', placeholder: 'glob, e.g. *.java or src/**', value: s.glob, autocomplete: 'off', spellcheck: 'false' });
            qi.addEventListener('input', () => { s.q = qi.value; s.all = false; });
            gi.addEventListener('input', () => { s.glob = gi.value; });
            const go = (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    void runSearch();
                }
                else if (e.key === 'ArrowDown') {
                    body.querySelector('.hit')?.focus();
                    e.preventDefault();
                }
            };
            qi.addEventListener('keydown', go);
            gi.addEventListener('keydown', go);
            // Aa match case · W whole words · .* regex (else literal text, 1d); a toggle re-runs a typed query
            const tog = (label, title, key) => {
                const b = h('button', { type: 'button', class: s[key] ? 'on' : '', title, 'aria-pressed': String(s[key]), 'data-opt': key, onclick: () => {
                        s[key] = !s[key];
                        b.classList.toggle('on', s[key]);
                        b.setAttribute('aria-pressed', String(s[key]));
                        if (key === 'rx')
                            qi.placeholder = s.rx ? 'regex (⏎ searches)' : 'text (⏎ searches)';
                        if (s.q.trim())
                            void runSearch();
                    } }, label);
                return b;
            };
            const opts = h('span', { class: 'scope stog', role: 'group', 'aria-label': 'search options' }, tog('Aa', 'match case', 'cs'), tog('W', 'whole words', 'word'), tog('.*', 'regular expression', 'rx'));
            // mock A s5: the query row is the panel's top row (its ✕ at the end), the keys go to the count below
            strip.classList.add('phead', 'psearch');
            strip.replaceChildren(qi, opts, gi, h('button', { class: 'mini', title: 'search the project (⏎)', onclick: () => void runSearch() }, 'Search'), pclose);
            if (s.error)
                body.append(h('p', { class: 'bad small pad serr', role: 'alert' }, searchError(s.error, s.rx)));
            if (s.busy)
                body.append(h('p', { class: 'mut pad' }, h('span', { class: 'spinner' }), ' searching…'));
            else if (s.result) {
                const more = Object.values(s.result.more ?? {}).reduce((a, n) => a + n, 0);
                const nf = new Set(s.result.matches.map((m) => m.path)).size;
                const nm = s.result.matches.length + more;
                body.append(h('div', { class: 'mut small pad' }, `${nm}${s.result.truncated ? '+' : ''} ${nm === 1 && !s.result.truncated ? 'match' : 'matches'} in ${nf} ${nf === 1 ? 'file' : 'files'}${s.result.truncated ? ' - truncated, narrow the query or glob' : ''}`, s.result.matches.length ? kbd(' · F4 next · ⇧F4 previous', 'Ctrl') : '', s.result.regex === 'ere' ? ' · this git has no PCRE: extended regex (no \\d, lookarounds)' : '', s.all ? ' · excluded folders included' : '', 
                // nothing: the tooling folders are left out by default (K1)
                !s.result.matches.length && !s.all ? h('button', { class: 'link small', onclick: () => { s.all = true; void runSearch(); } }, ' Search the excluded folders too (node_modules, target, .venv, .idea…)') : null));
                body.append(hitList(s.result.matches, s.cur, searchPattern(s.q, s.rx, s.word), s.cs, (i) => { s.cur = i; const m = s.result.matches[i]; jump(m.path, m.line); drawPanel(); }, s.result.more, (path) => void searchMore(path)));
            }
        }
        else if (v.panel.tab === 'problems') {
            if (!t?.file)
                return void body.append(h('p', { class: 'mut pad' }, 'Open a file.'));
            if (!t.problems)
                return void body.append(h('p', { class: 'mut pad' }, idea.ok ? 'IntelliJ has not answered for this file.' : 'Problems come from IntelliJ - it is not running (or its MCP server is off).'));
            if (!t.problems.length)
                return void body.append(h('p', { class: 'mut pad' }, `IntelliJ reports nothing in ${showBidi(t.path.split('/').pop() ?? '')}.`));
            for (const p of [...t.problems].sort((a, b) => a.line - b.line)) {
                body.append(h('button', { class: 'hit', onclick: () => gotoLineNum(p.line) }, h('span', { class: 'lno mono' }, String(p.line)), h('span', { class: 'sev ' + (/err/i.test(p.severity) ? 'bad' : 'warn') }, p.severity.toLowerCase()), h('span', { class: 'tx' }, p.message)));
            }
        }
        else if (v.panel.tab === 'diag') {
            const sid = deps.sessionOf?.(project) ?? '';
            if (!sid)
                return void body.append(h('p', { class: 'mut pad' }, 'No session of this project - diagnostics come from its last build output.'));
            body.append(h('p', { class: 'mut pad' }, h('span', { class: 'spinner' }), ' reading the last build output…'));
            const key = project;
            api.diagnostics(sid).then((r) => {
                if (v.panel.tab !== 'diag' || key !== project || !el.contains(body))
                    return;
                clear(body);
                const items = r.data?.items ?? [];
                if (!items.length)
                    return void body.append(h('p', { class: 'mut pad' }, r.data?.note || 'No errors in the last build output of the session.'));
                body.addEventListener('click', e => {
                    const item = e.target.closest('.ditem');
                    if (item)
                        diagnostic = item.title;
                }, true);
                // the Git panel's Diagnostics section, same groups and the same "Send to Claude" (K9)
                const send = deps.send;
                body.append(h('div', { class: 'phead' }, h('span', { class: 'mut small grow' }, r.data?.source ? `from ${r.data.source}` : ''), send ? h('button', { class: 'mini', title: 'send the error list to the session', onclick: () => confirmDiagSend(deps, (text) => send(key, text), items, r.data?.source ?? '') }, 'Send to Claude') : null), h('div', { class: 'diagbody pad' }, ...diagGroupsEl(items, key, (_p, path, line) => jump(path, line))));
            }).catch((e) => { clear(body); body.append(h('p', { class: 'bad pad' }, msg(e))); });
        }
        else if (v.panel.tab === 'turns') {
            const tt = v.turns;
            if (!t?.file)
                return void body.append(h('p', { class: 'mut pad' }, 'Open a file: its changes per turn of the session show here.'));
            if (!tt || tt.path !== t.path) {
                void loadTurns();
                return;
            }
            if (tt.rows === null)
                return void body.append(h('p', { class: 'mut pad' }, h('span', { class: 'spinner' }), ' loading…'));
            if (tt.note)
                body.append(h('p', { class: 'mut pad' }, tt.note));
            if (!tt.rows.length && !tt.note)
                body.append(h('p', { class: 'mut pad' }, `No turn of the session changed ${showBidi(t.path.split('/').pop() ?? '')}.`));
            const sid = deps.sessionOf?.(project) ?? '';
            for (const r of tt.rows) {
                const first = (r.prompt.split('\n').find((l) => l.trim()) ?? '').trim();
                body.append(h('button', { class: 'hit', title: r.prompt, onclick: (event) => void showTurnDiff(sid, r, tt.diffPath, t.path, event.currentTarget) }, h('span', { class: 'lno mono' }, `#${r.n}`), r.add === null ? h('span', { class: 'mut' }, 'binary') : h('span', { class: 'add' }, `+${r.add}`), r.del === null ? null : h('span', { class: 'del' }, `−${r.del}`), h('span', { class: 'mut small' }, `${new Date(r.at * 1000).toLocaleString()}${r.to === null ? ' · running' : ''}`), h('span', { class: 'tx' }, first.length > 90 ? cutText(first, 89) + '…' : first)));
            }
        }
    }
    let turnRequest;
    async function showTurnDiff(sid, r, diffPath, path, button) {
        const current = turnRequest = Symbol();
        const waiting = h('span', { role: 'status' }, h('span', { class: 'spinner' }), ' loading…');
        button.append(waiting);
        button.disabled = true;
        try {
            const text = await turnDiff(sid, r.from, r.to ?? '', diffPath);
            if (current !== turnRequest || !button.isConnected)
                return;
            const rows = pairDiff(text);
            deps.modal(`Turn ${r.n} · ${path.split('/').pop()}`, rows.length ? renderSideDiff(rows, langOf(path), (n) => { deps.closeModal(); jump(path, n); }) : h('p', { class: 'mut' }, 'no change'));
        }
        catch (e) {
            if (current === turnRequest && button.isConnected)
                err(e);
        }
        finally {
            waiting.remove();
            button.disabled = false;
        }
    }
    /** ⌘⇧E: the keyboard to the tree (the active row, else the first) */
    function focusTree() {
        if (!treeOn())
            setTree(true);
        (leftEl.querySelector('.tree [data-nav].active') ?? leftEl.querySelector('.tree [data-nav]'))?.focus();
    }
    // ---------------------------------------------------------------- keys inside Files (outside CodeMirror's own)
    /** ⌘E: the recently opened files, the previous one first (⏎ right away goes back to it, as in IntelliJ) */
    function recentFiles() {
        if (!project)
            return pickProject();
        const v = view();
        const all = [...new Set([...v.recent, ...v.tabs.map((t) => t.path)])];
        const list = [...all.filter((p) => p !== v.active), ...all.filter((p) => p === v.active)];
        const tabs = new Set(v.tabs.map((t) => t.path));
        picker('Recent files', 'recent file…', (q) => list.map((p) => ({ p, s: q.trim() ? score(q, p) : 0 }))
            .filter((x) => x.s !== null).sort((a, b) => b.s - a.s)
            .map(({ p }) => ({ name: baseName(p), sub: p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '',
            badge: p === v.active ? 'current' : tabs.has(p) ? 'open' : '', run: () => void open(p) })), () => 'no recent files', { foot: kbd('↑↓ select · ⏎ open · ⌘⇧O any file') });
    }
    /** a Files key of the keymap in use (shortcuts.ts FILE_KEYS) */
    function runFileKey(id) {
        const v = view();
        const t = cur();
        if (id === 'recent')
            return recentFiles();
        if (id === 'gotoFile')
            return quickOpen();
        if (id === 'outline') {
            if (t)
                showOutline();
            return;
        }
        if (id === 'closeTab') {
            if (t)
                closeTab();
            return;
        }
        if (id === 'prevTab' || id === 'nextTab') {
            const i = v.tabs.findIndex((x) => x.path === v.active);
            const n = v.tabs.length;
            if (n < 2)
                return;
            activate(v.tabs[(i + (id === 'nextTab' ? 1 : -1) + n) % n].path);
            cur()?.ed?.focus();
            return;
        }
        if (id === 'addCaret')
            return; // a mouse gesture (cmeditor clickAddsSelectionRange)
        if (t?.mode === 'code')
            t.ed?.command(id);
    }
    // the Files keys before CodeMirror's and Piper's own: with the focus in Files none of them leaves it (⌘E no Composer,
    // ⌘B no queue strip) and none types a character (⌥W); a key of the other keymap stays the editor's
    el.addEventListener('keydown', (e) => {
        if (e.isComposing || e.defaultPrevented)
            return;
        const name = keyName(e, MAC);
        const row = name ? FILE_KEYS[FILES_FLAGS.keymap].find((r) => r.keys.includes(name)) : undefined;
        if (!row || !altOwned(e))
            return;
        const target = e.target;
        // the editor's text only: the Find / Replace panel inside .cm-editor is a field like any other
        const inCode = !!target.closest?.('.cm-content');
        const field = !inCode && (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target.isContentEditable);
        if (row.editor && (!inCode || cur()?.mode !== 'code'))
            return; // a diff or a preview keeps its keys
        if (field && !/^(Ctrl|Mod)-/.test(name))
            return; // a field keeps its ⌥ keys and arrows
        e.preventDefault();
        e.stopPropagation();
        runFileKey(row.id);
        el.dispatchEvent(new CustomEvent('piper-filekey', { detail: { id: row.id, key: name } })); // the browser tests' witness
    }, true);
    el.addEventListener('keydown', (e) => {
        const typing = e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement;
        const inCode = e.target.closest?.('.cm-editor') !== null;
        if ((MAC ? e.metaKey : e.ctrlKey) && e.altKey && e.code === 'KeyA') {
            const t = cur();
            if (t)
                reviewSelection(t);
            e.preventDefault();
            e.stopPropagation();
            return;
        }
        if (e.key === 'F4') {
            step(e.shiftKey ? -1 : 1);
            e.preventDefault();
        }
        // ⌘⌥↓ (Ctrl+Alt+↓ off a Mac: Alt+⇧↓ moves a session in the queue there)
        else if ((MAC ? e.metaKey && e.altKey : e.ctrlKey && e.altKey && !e.metaKey) && e.key === 'ArrowDown' && !inCode) {
            togglePanel();
            e.preventDefault();
        } // the editor binds it itself
        else if (appMod(e, MAC) && e.shiftKey && e.code === 'KeyE' && !typing) { // the keyboard to the tree
            focusTree();
            e.preventDefault();
            e.stopPropagation(); // not Piper's ⌘E as well
        }
        else if (e.key === 'Escape' && !typing && !inCode)
            cur()?.ed?.focus();
    });
    const navKey = (e) => el.classList.toggle('navkey', e.metaKey || e.altKey);
    window.addEventListener('keydown', navKey);
    window.addEventListener('keyup', navKey);
    window.addEventListener('blur', () => el.classList.remove('navkey'));
    // ---------------------------------------------------------------- public
    function show(key) {
        projectReturn = null;
        if (key !== project) {
            flush();
            for (const t of view().tabs)
                if (t.ed)
                    t.scroll = t.ed.scrollTop();
            project = key;
            if (project && !xo && !view().dirs.has('.'))
                void loadDir('.');
            // folders expanded before a reload (K14)
            if (project && !xo)
                for (const d of view().expanded)
                    if (d !== '.' && !view().dirs.has(d))
                        void loadDir(d);
            // External folders of a reload: listed again (a folder gone meanwhile shows struck, with Remove)
            if (project)
                for (const r of view().ext)
                    if (!r.dirs.has(''))
                        void loadExt(r, '', true);
            if (!xo)
                void ideaOk().then(() => drawStatus());
            drawRight();
            if (project && view().restore)
                void restoreTabs();
        }
        else
            refreshExt(true); // back into Files (the view, a session of the same project): External as on disk now
        drawLeft();
    }
    /** K14: the tabs open before a reload, quietly (a file gone meanwhile is skipped), then the active one */
    async function restoreTabs() {
        const key = project;
        const v = view();
        const r = v.restore;
        if (!r)
            return;
        for (const p of r.tabs) {
            if (key !== project)
                return; // switched away: the rest opens on the next show
            if (!v.tabs.some((t) => t.path === p))
                await open(p, 0, true);
            r.tabs = r.tabs.filter((x) => x !== p);
        }
        v.restore = null;
        v.recent = [...new Set([...r.recent, ...v.recent])].slice(0, RECENT_MAX);
        v.expanded = new Set(['.', ...r.expanded]);
        const focus = restoredFileFocus(v.active, r.active, v.tabs.map((t) => t.path));
        if (focus)
            activate(focus);
        drawLeft();
    }
    /** git status arrived: re-mark the tree, re-read open files that are not being edited */
    function refreshMarks() {
        if (!el.isConnected || !project)
            return;
        drawLeft();
        drawTabs();
        // F06: the empty editor lists the changed files - git status came after it was drawn
        if (!cur() && bodyEl.querySelector('.fe-hub')) {
            clear(bodyEl);
            bodyEl.append(emptyEl());
        }
        window.clearTimeout(refreshTimer);
        refreshTimer = window.setTimeout(() => {
            for (const t of view().tabs)
                if (t.file && t.dirty)
                    void loadMarks(t);
            void poll(); // B11: a stat first - only a file whose change token moved is read again
        }, 250);
    }
    // ---------------------------------------------------------------- the disk poll (1b)
    // Edits outside Piper (Bash sed, git checkout, IntelliJ, another browser) have no edit signal: while Files is
    // shown, every POLL_MS and on focus, one POST /api/fs/stat of the open folders and files; only what moved is
    // listed / read again. A clean editor refreshes in place, a dirty one gets the conflict banner, a gone file #s4.
    let polling = false;
    const chainVer = new Map(); // project \0 folder inside a compacted row → its last change token
    async function poll(force = false) {
        if (polling || xo || !project || !el.isConnected || !el.getClientRects().length || document.visibilityState !== 'visible')
            return;
        const v = view(), key = project;
        const dirs = [...v.dirs.keys()].filter((d) => d === '.' || v.expanded.has(d));
        if (force)
            invalidateIndex(v);
        const tabs = v.tabs.filter((t) => (t.file || t.image) && !externalSplit(t.path));
        if (!dirs.length && !tabs.length)
            return;
        // a compacted row (src/main/java) lists only its last folder: a file dropped into a folder in between
        // (Finder, cp) changes neither listed folder, so the folders in between are asked too - a move reloads the parent
        const between = new Map();
        for (const d of dirs) {
            for (const e of v.dirs.get(d)?.entries ?? []) {
                if (e.type !== 'dir' || !e.chain || SOURCE_ROOTS.test(e.name))
                    continue;
                let p = d === '.' ? e.name : `${d}/${e.name}`;
                for (const part of ['', ...e.chain.split('/').slice(0, -1)]) {
                    if (part)
                        p = `${p}/${part}`;
                    between.set(p, d);
                }
            }
        }
        const asked = [...dirs, ...[...between.keys()].filter((p) => !dirs.includes(p))].slice(0, 1000 - tabs.length);
        polling = true;
        let r = null;
        try {
            r = (await api.fsStat(key, asked, tabs.map((t) => t.path))).data;
        }
        catch { /* offline or an older piperd: the next tick asks again */ }
        finally {
            polling = false;
        }
        if (!r || key !== project)
            return;
        const got = r.dirs;
        const reparent = new Set();
        for (const [p, parent] of between) {
            if (!(p in got) || dirs.includes(p))
                continue;
            const id = `${key}\0${p}`, now = got[p] ?? null;
            if (chainVer.has(id) && chainVer.get(id) !== now)
                reparent.add(parent);
            chainVer.set(id, now);
        }
        for (const p of reparent)
            void loadDir(p);
        const d = movedPaths((p) => v.dirs.get(p)?.version, Object.fromEntries(dirs.filter((p) => p in got).map((p) => [p, got[p] ?? null])));
        if (d.changed.length || d.back.length || d.gone.length || reparent.size)
            invalidateIndex(v);
        for (const p of force ? dirs : [...d.changed, ...d.back])
            if (r.dirs[p] !== null)
                void loadDir(p);
        const f = movedPaths((p) => tabs.find((t) => t.path === p)?.version, r.files);
        for (const t of tabs) {
            if (!v.tabs.includes(t))
                continue;
            if (t.image) {
                const path = t.path, version = r.files[path];
                if (version === null) {
                    t.version = '';
                    t.banner = { kind: 'missing', text: 'Image no longer on disk. Showing the last loaded version.' };
                    if (cur() === t)
                        drawBanners();
                }
                else if (version && (force || version !== t.version)) {
                    const epoch = ++t.epoch;
                    void rawImage(key, path).then(url => {
                        if (t.epoch !== epoch || !v.tabs.includes(t) || t.path !== path) {
                            URL.revokeObjectURL(url);
                            return;
                        }
                        if (t.image)
                            URL.revokeObjectURL(t.image);
                        t.image = url;
                        t.version = version;
                        t.banner = null;
                        if (cur() === t)
                            drawRight();
                    }).catch(e => { if (force && cur() === t)
                        err(e); });
                }
                continue;
            }
            if (f.gone.includes(t.path))
                markGone(t);
            else if (force || f.changed.includes(t.path) || f.back.includes(t.path))
                void reread(t, false);
        }
    }
    window.setInterval(() => void poll(), POLL_MS);
    window.addEventListener('focus', () => void poll());
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible')
        void poll(); });
    /** Session edits can create / remove files too: invalidate listings and the quick-open index. */
    function sessionEdited(key, sid, seq, paths, unknown = 0) {
        if (!views.has(key))
            view0(key);
        const v = views.get(key);
        const seen = v.fsSeq.get(sid);
        v.fsSeq.set(sid, seq);
        // the first sight of a session only records where it is; later bumps re-read
        if (seen === undefined || seq <= seen)
            return;
        const all = unknown > seen; // an edit without a known path (Codex apply_patch): every open tab
        for (const p of paths)
            if (key !== project || p !== v.active)
                v.agent.add(p);
        invalidateIndex(v);
        if (key !== project) {
            v.dirs = new Map();
            return;
        } // an inactive project reloads its folders on show
        // B2 / K8: stale-while-revalidate - open folders keep their rows while they reload in place (no "loading…",
        // scroll and focus stay); collapsed ones are dropped and reload on expand
        for (const d of [...v.dirs.keys()])
            if (d !== '.' && !v.expanded.has(d)) {
                v.dirs.delete(d);
                v.dirSeq.set(d, (v.dirSeq.get(d) ?? 0) + 1);
            }
        for (const dir of new Set(['.', ...v.expanded]))
            void loadDir(dir);
        for (const t of v.tabs)
            if (t.file && (all || paths.includes(t.path)))
                void reread(t, false, true);
        deps.gitChanged?.(key);
        drawLeft();
        drawTabs(); // the agent's dot on the tabs of the files it changed
    }
    /** the project's session started / stopped working: read-only on / off */
    function refreshWorking() {
        const t = cur();
        if (!t?.ed)
            return;
        t.ed.setReadOnly(!writable(t));
        drawBanners();
        drawStatus();
    }
    drawLeft();
    drawRight();
    return {
        el,
        show,
        /** a file / folder outside the projects: its root folder into the External group, the file as a tab */
        openExternal: (root, rel, line = 0) => openExternal(root, rel, line),
        externalRefused,
        returnToSession(label, back) { projectReturn = { label, back }; drawTabs(); drawHead(); },
        async openDirectory(key, path) {
            show(key);
            view().scope = 'all';
            view().filter = '';
            for (const dir of [...dirsOf([path + '/_']), path]) {
                view().expanded.add(dir);
                await loadDir(dir);
                if (project !== key)
                    return;
            }
            setTree(true);
            drawLeft();
            persist();
        },
        resumeHttp: () => httpCur?.resume(),
        project: () => project,
        open: (path, line = 0) => void open(path, line),
        /** open a file of any project (switches the project first) */
        openFile(key, path, line = 0) {
            if (key && key !== project)
                show(key);
            void open(path, line);
        },
        /** the side pane beside the terminal: tree collapsible, tabs + code */
        setNarrow(on) {
            if (narrow === on)
                return;
            narrow = on;
            el.classList.toggle('narrow', on);
            applyTree();
            drawTabs();
            drawHead();
            drawStatus();
            if (view().ext.length) {
                drawBanners();
                drawLeft();
            } // the External group / banner have a phone form
        },
        toggleTree: () => setTree(!treeOn()),
        focusTree,
        quickOpen: () => quickOpen(),
        /** ⌥⇧S / ⌘K "New scratch file…": the type menu in the middle of the window, like the palette - under a button
         *  that just appeared (the Files view opened by the key) it sat in a corner nobody looks at */
        newScratch() {
            if (!treeOn())
                setTree(true);
            scratchMenu('center');
        },
        searchMode() {
            const t = cur();
            const sel = t?.caret?.selText && !t.caret.selText.includes('\n') ? t.caret.selText : '';
            // the selection searches as typed text; only the regex mode (.*) needs it escaped
            openSearch(sel && view().search.rx ? sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') : sel);
        },
        refreshMarks,
        sessionEdited,
        refreshWorking,
        /** the Git panel's review notes changed (added, sent, discarded): the gutter marks follow (K6) */
        refreshNotes() {
            for (const [key, v] of views) {
                const notes = deps.notes?.(key) ?? [];
                for (const t of v.tabs)
                    t.ed?.setNotes(notes.filter((n) => n.path === t.path && !n.old).map((n) => n.line));
            }
        },
        closeTab: () => closeTab(),
        gotoLine,
        find,
        outline: showOutline,
        findUsages: () => findUsages(),
        back,
        forward,
        toggleDiff,
        togglePanel,
        showDiagnostics: () => openPanel('diag'),
        insertRef,
        save: () => void save(),
        /** 9.41: the shown tab's pending autosave runs now (the Files view is left, the page hides) */
        flush,
        /** Notes: the same, awaited - a server-side append must not race the editor's save */
        async flushNow() {
            const t = cur();
            if (t?.autoTimer && autoOk(t))
                await save(false, null, t, true);
            else if (t)
                unschedule(t);
        },
        /** Notes: an open tab of `id` is read again after a server-side write - only when it has no unsaved edits
         *  (a dirty one keeps the user's text; its save meets the sha lock and the conflict banner). The append is
         *  ours, so no "Changed on disk" banner: the purple marks show the new lines. false = left dirty */
        async reloadClean(id) {
            const t = view().tabs.find((x) => x.path === id);
            if (!t || !t.file)
                return true;
            if (t.dirty || t.ed?.dirty())
                return false;
            await reread(t, false, false, true);
            if (t.banner?.kind === 'claude' && !t.remote) {
                t.banner = null;
                if (cur() === t)
                    drawBanners();
            }
            if (cur() === t && t.ed && t.claude.length)
                t.ed.reveal(t.claude[t.claude.length - 1]);
            return true;
        },
        /** Notes: the id of the shown tab ('' = none) */
        activeId: () => cur()?.path ?? '',
        async refreshExternal(id) {
            const t = cur();
            return t?.path === id && t.file && isExt(t) ? reread(t, false, false, true) : false;
        },
        /** a text file (not an image) is shown: ⌘F / ⌘L belong to the file pane */
        hasFile: () => !!cur()?.file,
        /** unsaved edits anywhere (the page asks before it unloads) */
        dirty: () => [...views.values()].some((v) => v.tabs.some((t) => t.dirty)),
        /** an unsaved tab in the project shown: Files does not follow the agent elsewhere */
        dirtyHere: () => !!project && view().tabs.some((t) => t.dirty || !!t.ed?.dirty()),
        /** the worktree banner above the tree changed */
        hintChanged: () => drawLeft(),
    };
}
/** 9.114: the editor toolbar draws line icons like the rest of the app, not @ ◧ ⓑ ⏱ ☰ glyphs */
/** a hint that starts with a keyboard key (⌘⇧F, ↑↓ select, Ctrl+P): meaningless on a phone */
export function isKeyHint(s) {
    return !!s && /^\s*(?:[⌘⌥⇧⌃↑↓⏎]|(?:Ctrl|Alt|Shift)\+)/.test(s);
}
/** a title without its trailing shortcut (`Search everywhere ⌘P` → `Search everywhere`) */
export function phoneNoKeys(s) {
    return s.replace(/\s+\(?(?:[⌘⌥⇧⌃]+|(?:Ctrl|Alt|Shift)\+)\S*\)?\s*$/, '');
}
function tbIcon(name) {
    return h('i', { class: `fi fi-${name}`, 'aria-hidden': 'true' });
}
//# sourceMappingURL=files.js.map