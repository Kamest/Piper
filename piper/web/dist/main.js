import { nativeFileMenu } from './nativefiles.js';
import { checkoutPath } from './filedrop.js';
import { applyFontSizes } from './fontsize.js';
import { mobileLimited, onTransportReady, reportTransportState, transportRevision } from './transport.js';
import { connectionLost, connectionRestored } from './restartui.js';
import { environmentId, machineKey, windowKey, windowSlot, workspaceOrder, moveWorkspace, shownElsewhere, workspaceNames, workspaceName, WORKSPACE_NAME_MAX, scoped, hosts, projectHosts, reference, linkedSessionRef, refHost, rawProjectKey, baseProjectRef, hostName, hostState, hostOffline, sshOnly, signinBrowserError } from './environment.js';
// Piper GUI: activity bar · queue of what wants you · the detail of
// what you picked (a session: terminal / conversation / files / history + its context panel; the
// GitLab inbox; the production check) · the Global agent in a drawer (⌘0).
// State comes from GET /api/state (ETag poll, 1.5 s); terminals stream over /ws/<id>.
// Workbench views (9.6) share the main area with the terminals, which are only hidden
// (never re-parented).
import { isSend } from './sendkeys.js';
import './legacy.js'; // first: carries the pre-rename browser state over
import { absorbFragmentToken, api, ApiError, call, refreshHost, refreshRemoteHosts, dropFile, forgetToken, fsFind, fsIndex, downloadFile, rawImage, projectGitStatus, sandboxFile as readSandboxFile, sandboxImage, saveText, setToken, token } from './api.js';
import { createEditor } from './cmeditor.js';
import { createAudit, flowBar, flowStrip, istateButton } from './board.js';
import { appKey, appMod, hostKey, scratchKey, isMac, kbd } from './clipkeys.js';
import { createComposer } from './composer.js';
import { createMoveUI, moveDisabled, movedReason } from './move.js';
import { createConvo, hiddenPaths, resumePicker } from './convo.js';
import { ago, agoText, clear, fi, fold, h, keepPromptFocus, unfold, sideSplitter } from './dom.js';
import { createFiles, externalKey, FILES_FLAGS, headerBranch, IMAGE_RE, splitPathLine, worktreeEdits, worktreeFollow, worktreeGitId } from './files.js';
import { openImageView } from './imageview.js';
import { createHttpPanel, httpTabWanted } from './httppanel.js';
import { mobilePushClient } from './mobilepush.js';
import { showMobilePushWelcome } from './mobilesettings.js';
import { hasHttpEnvDraft } from './httpview.js';
import { classBadge, createDbView, dbApi, dbCard } from './dbview.js';
import { createDbSection } from './dbsection.js';
import { issueList } from './issuepick.js';
import { blockGroupKey, startupStatus, startupElapsed, attachLabel, deniedDomain, exitReason, issueTask, plural, protectedText, showBidi, markBidi } from './text.js';
import { changeMark, createGitPanel, projectRel } from './gitpanel.js';
import { createTurnReview } from './turnreview.js';
import { createInbox, inboxCommands, inboxName, sessionFlow } from './inbox.js';
import { createProd } from './prod.js';
import { cardDanger, createFeed, decidedElsewhere, feedApi, pendingText } from './feed.js';
import { newlySeen, onUserInput, openMattermost, startPresence } from './mm.js';
import { createDiag } from './diag.js';
import { openHistory } from './history.js';
import { labelText, openMenu, placeMenu, peekPosition } from './menu.js';
import { parseToolPins, serializeToolPins, toggleToolPin, hiddenToolState, TOOL_PINS_KEY } from './navigation.js';
import { cardKey, cardModel, cardVisible, decisionButtons, GRANT_LABEL, HOST_RUN_KEEP_TITLE, KIND_SHORT, moreLine, questionParts, shownCard } from './decision.js';
import { evidenceBox } from './evidence.js';
import { NOTICE_MAX, NoticeLog } from './notices.js';
import { noticeWanted, showSecurityNotice } from './securitynotice.js';
import { restoreWanted, showRestoreNotice, wasWord } from './restorenotice.js';
import { showWhatsNew, whatsNewWanted } from './whatsnew.js';
import { LayerStack } from './layers.js';
import { branchNameProblem, shortDir, worktreeLabel, worktreeNameProblem } from './gitwindow.js';
import { createStack, createStackOverview } from './stack.js';
import { createUsage } from './usage.js';
import { adviceFor, isLed, leadOf, leadSub } from './lead.js';
import { createLead } from './leadview.js';
import { createLines, lineBar, lineNews, lineStrip, seenAsks } from './lines.js';
import { createTracks, tracksCaption, tracksPaneAllowed, trackUses } from './tracks.js';
import { createLimits } from './limits.js';
import { createTimesheet, startFocusBeat } from './timesheet.js';
import { canReveal, createNotes, isQuickNoteKey, notesApi, revealLabel, revealPath } from './notes.js';
import { openQuickNote } from './quicknote.js';
import { createSettings } from './settings.js';
import { coreUpdateNotice, loadExtensions, offerCard, pendingTitle, reinstallDialog, restartAnswered, restarting, updateNotice } from './extensions.js';
import { createHostView, exitText, hostItems, splitHosts, tildePath } from './hostterm.js';
import { createQuiet, quietBadge } from './quiet.js';
import { createSetup, keepOn, moduleOn, offModules } from './setup.js';
import { besideOnly, DB_HERE, dragSplit, FILES_PANE, fitFr, GRID_DB_MAX, GRID_MAX, gridPanes, hasPty, HTTP_PANE, TRACKS_PANE, keepPick, layoutChoices, layoutFor, migratePick, nextDbPane, paneKind, legacyFr, paneRects, presetOf, resetSplit, shapeKey, shapeOf, splitBars, splitBlock, swapPanes } from './gridlayout.js';
import { filesKeymapFor, filterShortcuts, keyChips, keyGate, shownShortcuts } from './shortcuts.js';
import { editMembers, restoreMembers, gridShown, LAYOUT_KEY, layoutCommands, layoutReduce, LEGACY_KEYS, migrateLayout, persisted, queueShown as layQueueShown, stripShown, FOLD_VIEWS, QUEUE_VIEWS, overviewElsewhere } from './layout.js';
import { openPalette } from './palette.js';
import { clipboardImages, initialImagesError, encodeInitialImages, kindKey, parseForgeUrl, refSwitch, refChip, availableAgent, startOptionsDrafts, workKinds, worktreeSuggestion, launchPhaseText, preparedStart, projectsRoot, projectLocation, projectLocationParent, pickedProjectLocation, projectSourceIssue, cleanProjectSource, maskedProjectSource } from './startwork.js';
import { directStatus, isoStatus, keepOpen, netStatus, sessionSummary, unlockRows } from './inspector.js';
import { ACTIVE, allowedFailed, canForget, canStop, continueLabel, createQueue, isTrackSearch, isTurn, laterSessions, moveTarget, NEEDS_LEVELS, ownRow, pickGroups, projectMonogram, projectShort, questionId, restoreToast, sessionName, sessionOrder } from './queue.js';
import { NavHistory } from './navhistory.js';
import { openUrl, TERM_FLAGS, termDiagText, TermView } from './term.js';
import { applyChoice } from './theme.js';
import { fileMatches, fileUrlReference, markdownText, mentionedProjects, onGithub, piperTarget, piperUrl, projectFileTargets, referenceProjects, referenceUrl, relativeFile, sessionScope } from './references.js';
const POLL_MS = 1500;
const BOARD_MS = 5000;
const LIVE = new Set(['ready', 'working', 'waiting', 'attention', 'trust', 'starting', 'attesting']);
const LABEL = {
    preflight: 'isolation check', blocked: 'blocked', preparing: 'preparing', spawning: 'spawning',
    trust: 'hole asks', starting: 'starting', attesting: 'verifying isolation', ready: 'ready',
    working: 'working', waiting: 'waiting for you', attention: 'needs attention', stopping: 'stopping',
    exited: 'ended', error: 'error',
};
let state = { sessions: [], pending: [], projects: [] };
let localState = state;
const moveUI = createMoveUI({ modal, closeModal, toast, session,
    changed: () => { etag = ''; render(); void poll(); },
    open: (id) => {
        if (session(id))
            select(id);
        else {
            pendingSelect = id;
            void refreshHost(refHost(id), remoteChanged).then(() => {
                if (!session(id)) {
                    pendingSelect = '';
                    toast(hostOffline(id) ? 'Server unavailable. Try Open on Server again when it reconnects.' : 'The moved session is no longer listed on Server.');
                }
            });
        }
    },
    showCard: (id) => {
        select(id);
        const p = state.pending.find(p => p.session === id);
        if (p) {
            pendingPick = p.id;
            renderPending();
            focusPending(p.id);
        }
        else
            terms.get(id)?.focus();
    },
});
let pendingHostLink = '';
let restoreHostSession = '';
function remoteChanged() {
    state = projectHosts(localState);
    if (restoreHostSession && session(restoreHostSession)) {
        const id = restoreHostSession;
        restoreHostSession = '';
        activate(id);
    }
    if (pendingSelect && session(pendingSelect)) {
        const id = pendingSelect;
        pendingSelect = '';
        select(id);
    }
    tracksView.sync();
    if (view === 'tracks' && !viewOn(view)) {
        tracksView.hide();
        view = 'term';
    }
    notifyTransitions();
    render();
    if (pendingHostLink) {
        const uri = pendingHostLink;
        const url = piperUrl(uri, location.href, window.__PIPER__?.origins);
        const id = url && piperTarget(url).session;
        if (url && id && session(linkedSessionRef(id, environmentId(url.search)))) {
            pendingHostLink = '';
            sessionUrl(uri);
        }
    }
}
let etag = '';
let active = '';
let autoSelectSession = windowSlot() === 1 && readLastView().autoSelect !== false;
// W12: the one layout (layout.ts) - center Single / Grid (D1/D2: Beside and Split are grid panes), the left and the right; the booleans below
// are read from it (syncLayout), only dispatch() changes it. The context panel: on by default from 1400 px.
let lay = loadLayout();
let inspector = false; // the right column shows the context panel
let lastActive = ''; // what ⌘\ pairs with
let prevStates = new Map();
let prevHistoryWarnings = new Map();
let prevAsks = null; // gates and questions of lines already announced
let prevPending = null; // confirmation ids already announced (null = not seeded yet)
// `${session id}:${detail}` of permission cards closed with × - N9: kept for the tab (sessionStorage), a reload brought
// every closed card back
const ASK_CLOSED_KEY = machineKey('piper.askClosed');
const askClosed = new Set((() => { try {
    return JSON.parse(sessionStorage.getItem(ASK_CLOSED_KEY) ?? '[]');
}
catch {
    return [];
} })());
function closeAsk(key) {
    askClosed.add(key);
    try {
        sessionStorage.setItem(ASK_CLOSED_KEY, JSON.stringify([...askClosed].slice(-50)));
    }
    catch { /* private window: this page only */ }
}
let pendingSelect = ''; // a session just started from the GUI: switch to it once /api/state lists it
let addStarted = ''; // that session joins an open grid as another pane (it replaces none)
let view = 'term';
let grid = false; // ⌘G: up to 9 panes at once (sessions, host shells, Database - W26), in the layout the user picked (W3) - the grid (or a zoomed pane, 9.45) is the center
let gridAdd = false; // 9.38: the "Add to grid" cell shows (gridSlot)
let gridAddBack = null; // Cancel from Single restores its remembered grid
let gridPick = loadGridPick(); // the user's panes, in order (9.45: null only until the first state migrates the old Automatic)
let gridLayout = presetOf(readStore('piper.gridlayout') ?? 'auto').id;
try {
    window.localStorage.removeItem('piper.gridpins');
}
catch { /* ok */ } // 9.45: no pins
let gridFocus = ''; // W26: the grid pane with the keyboard ('' = the active session's)
let gridShape = { dir: 'col', groups: [] };
let gridFr = { main: [], cross: [] };
let workspaceFr = null; // splitter positions of gridShape, dragged in the gaps
const sessionWorkspaces = new Map();
let workspaceOwner = '';
let globalWorkspace = null;
try {
    const stored = JSON.parse(readStore('piper.session-workspaces') ?? '[]');
    if (Array.isArray(stored))
        for (const entry of stored.slice(-100)) {
            if (!Array.isArray(entry) || typeof entry[0] !== 'string' || !entry[1])
                continue;
            const w = entry[1];
            if (!Array.isArray(w.pick) || !w.pick.every((id) => typeof id === 'string'))
                continue;
            sessionWorkspaces.set(entry[0], { pick: w.pick.slice(0, GRID_MAX), center: w.center?.kind === 'grid' ? { kind: 'grid' } : { kind: 'single' },
                preset: presetOf(w.preset ?? 'auto').id, fr: w.fr ?? { main: [], cross: [] } });
        }
}
catch { /* private window / an old preference */ }
function captureWorkspace() {
    return { pick: [...(gridPick ?? [active])], center: { ...lay.center }, preset: gridLayout,
        fr: { main: [...gridFr.main], cross: gridFr.cross.map((row) => [...row]) } };
}
const sharedWorkspace = (ids) => ids.filter((pane) => paneKind(pane) === 'session').length > 1;
function rememberWorkspace() {
    if (!workspaceOwner || sharedWorkspace(gridMembers()))
        return;
    sessionWorkspaces.set(workspaceOwner, captureWorkspace());
    writeStore('piper.session-workspaces', JSON.stringify([...sessionWorkspaces].slice(-100)));
}
function ownWorkspace(id) {
    if (workspaceOwner === id || sharedWorkspace(gridMembers()))
        return;
    if (!workspaceOwner)
        globalWorkspace = captureWorkspace();
    workspaceOwner = id;
    rememberWorkspace();
}
function switchWorkspace(id) {
    if (id === active && (workspaceOwner || !sessionWorkspaces.has(id)) || sharedWorkspace(gridMembers()))
        return;
    rememberWorkspace();
    const saved = sessionWorkspaces.get(id);
    if (!saved && !workspaceOwner)
        return;
    if (saved && !workspaceOwner)
        globalWorkspace = captureWorkspace();
    const next = saved ?? globalWorkspace;
    workspaceOwner = saved ? id : '';
    if (next) {
        gridPick = [...next.pick];
        gridLayout = next.preset;
        workspaceFr = next.fr;
        gridShape = { dir: 'col', groups: [] };
        lay = { ...lay, center: { ...next.center } };
        gridAdd = false;
        gridAddBack = null;
    }
}
/** views that are not about one session (no context panel, no composer) */
const GLOBAL_VIEWS = new Set(['quiet', 'gitlab', 'prod', 'audit', 'usage', 'timesheet', 'settings', 'db', 'setup', 'host', 'notes', 'lines', 'lead', 'tracks']);
/** a view that belongs to a feature module: gone while the module is off */
// D8: Audit is core (the security log) - its icon and palette row in every preset, no module
const VIEW_MODULE = { quiet: ['quiet'], http: ['http'], db: ['db'], gitlab: ['gitlab', 'github'], prod: ['prod'], usage: ['usage'], timesheet: ['timesheet'], lines: ['lines'], lead: ['lead'], tracks: ['tracks'], notes: ['notes'] };
/** a view whose module is off has none (W23: the inbox lives while GitLab or GitHub is on) */
function viewOn(v) {
    if (v === 'setup' && localMvp())
        return false;
    if (mobileLimited() && (v === 'settings' || v === 'setup'))
        return false;
    if (v === 'quiet' && localState.quiet?.active)
        return true;
    if (v === 'tracks')
        return trackSources().length > 0;
    if (sshOnly(active) && !GLOBAL_VIEWS.has(v))
        return v === 'term';
    const vm = VIEW_MODULE[v];
    return !vm || vm.some((m) => on(m));
}
/** a feature module is on (an older piperd sends none: everything on) */
const on = (m) => moduleOn(localState, m);
const localMvp = () => !!localState.features?.local_mvp;
let drawer = false; // ⌘0: the chat with the Global agent (Feed on) - it has the right column
let queueStrip = true; // the strip, not the whole queue (the user's mode, or folded in Files / HTTP)
syncLayout();
// ⇧⌘F12 hid every panel: this pill says so and brings them back
const zenPill = h('button', { class: 'zenpill', hidden: !lay.zen, title: 'bring the panels back (⇧⌘F12)', onclick: () => dispatch({ t: 'zen' }) }, 'panels hidden · ', h('kbd', {}, '⇧⌘F12'));
let selKey = ''; // the queue item last opened (its detail is on screen)
let boardData = new Map(); // GET /api/board: last prompt / answer, flow, issue status
const terms = new Map();
const actbar = document.getElementById('actbar');
let toolPins = parseToolPins(readStore(TOOL_PINS_KEY));
let toolsButton = null;
let toolsMenu = null;
window.addEventListener('storage', (e) => {
    if (e.key !== machineKey(TOOL_PINS_KEY) && e.key !== null)
        return;
    toolPins = parseToolPins(readStore(TOOL_PINS_KEY));
    renderActbar();
});
/** W13: every toast and desktop notification, for the bell (D11: Recent alerts, kept across reloads) */
const notices = new NoticeLog({ get: () => window.localStorage.getItem(machineKey('piper.alerts')), set: (v) => window.localStorage.setItem(machineKey('piper.alerts'), v) });
let closeNotices = null;
/** the bell's count follows a new notice (after the module is up: a toast can come before the queue exists) */
const bellSoon = () => { window.setTimeout(renderActbar, 0); };
const main = document.getElementById('main');
const insp = document.getElementById('inspector');
sideSplitter(document.getElementById('app'), insp, '--ctx-w', 'piper.w.ctx', 240, 560, () => innerWidth < 1400 ? 272 : 300, 'left', () => 280 + (document.getElementById('actbar')?.getBoundingClientRect().width ?? 64) + (document.getElementById('queue')?.getBoundingClientRect().width ?? 0), [main], document.documentElement.style);
const overlay = document.getElementById('overlay');
function machineCaption(ref = active) { return ref ? hostName(ref) : 'This computer'; }
function session(id) {
    return state.sessions.find((s) => s.id === id);
}
// ------------------------------------------------------------------ boot / token
function boot() {
    absorbFragmentToken();
    // `task piper:open` into a tab that is already open changes only the fragment: take the new token without a reload
    window.addEventListener('hashchange', () => {
        if (!absorbFragmentToken()) {
            if (polledOnce)
                sessionUrl(location.href);
            return;
        }
        if (document.getElementById('token-input'))
            closeModal();
        startBackground();
        if (!polling)
            void poll();
    });
    syncTheme();
    // N1: "Auto" follows the OS while the page is open
    window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { if (themeNow === 'auto') {
        themeNow = '';
        syncTheme();
    } });
    window.matchMedia('(max-width: 640px)').addEventListener('change', () => {
        if (!bodyEl.classList.contains('grid'))
            files.setNarrow(phoneWidth());
        const wasPhone = document.body.classList.contains('phone-shell');
        renderActbar();
        // Rotation changes the navigation even when no session state changes on the next poll.
        if (wasPhone !== phoneShell()) {
            renderHeader(session(active));
            syncTerminalKeys();
        }
    });
    document.addEventListener('keydown', globalKeys);
    // browsers ignore a permission request outside a user gesture: ask on the first click
    if (!mobilePushClient() && 'Notification' in window && Notification.permission === 'default') {
        document.addEventListener('pointerdown', () => void Notification.requestPermission(), { once: true });
    }
    else if (!mobilePushClient() && 'Notification' in window && Notification.permission === 'denied' && firstTimeHere('piper.notification-help')) {
        // 9.107: once per browser - the bell's footer keeps saying it (it came back on every reload)
        toast('Desktop notifications are blocked for Piper - allow them in the browser\'s site settings (and macOS System Settings → Notifications)', undefined, 'notification-help');
    }
    if (!token()) {
        askToken();
        return;
    }
    startBackground();
    void poll();
    void showMobilePushWelcome({ modal, closeModal, toast }, () => { settings.show('mobile'); setView('settings'); }).catch(() => { });
}
/** the loops that call the API: only once there is a token (boot, or the token dialog) */
let backgroundStarted = false;
function startBackground() {
    if (backgroundStarted)
        return;
    backgroundStarted = true;
    startPresence();
    onUserInput(tellSeen);
    window.setInterval(() => {
        if (document.hidden)
            return;
        document.querySelectorAll('.startup-clock').forEach((el) => {
            el.textContent = markBidi(startupElapsed(Number(el.dataset.since)) + ' in this step');
        });
    }, 1000);
    startFocusBeat(() => (GLOBAL_VIEWS.has(view) ? '' : active), () => on('timesheet')); // 9.12 A: which session the user works in
    void loadBoard();
    // only while something shows it (the queue's lines, the header, the context panel), never in a hidden tab
    window.setInterval(() => { if (!document.hidden && QUEUE_VIEWS.has(view))
        void loadBoard(); }, BOARD_MS);
}
// the token dialog is up: closed any other way than Continue (Esc, a click outside), the GUI polls again -
// another tab may have stored a valid token meanwhile; a refused one brings the dialog back (never a silent frozen GUI)
let tokenAsked = false;
function askToken(msg = '') {
    polling = false;
    tokenAsked = true;
    const input = h('input', { id: 'token-input', type: 'password', class: 'mono', placeholder: 'token', autocomplete: 'off' });
    modal('Access to Piper', h('p', {}, (msg ? msg + ' ' : '') + 'Open the GUI again with `task piper:open` (the token comes in the URL), or paste the token from `gui-token` in Piper\'s home ($PIPER_HOME, ~/.piper by default).'), input, h('div', { class: 'row' }, h('button', {
        // N10-D-11: an empty field asks again in place (it polled with no token: 3× 401, "Invalid token")
        class: 'primary', onclick: () => {
            if (!input.value.trim())
                return input.focus();
            setToken(input.value);
            tokenAsked = false;
            closeModal();
            startBackground();
            void poll();
        },
    }, 'Continue')));
    // a pasted token + Enter continues (the one field of the dialog)
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && input.value.trim()) {
        e.preventDefault();
        input.closest('.modal')?.querySelector('button.primary')?.click();
    } });
    input.focus();
}
// N9: another tab stored a token while this one asks for it: the dialog closes and the GUI polls with it
// (a refused one brings the dialog back) - before, it stayed up until the user pasted the token again
window.addEventListener('storage', (e) => {
    if (!tokenAsked || e.key !== 'piper.token' || !e.newValue)
        return;
    tokenAsked = false;
    closeModal();
    startBackground();
    void poll();
});
// ------------------------------------------------------------------ polling
let polledOnce = false;
let startupFailed = false;
let polling = false; // a poll loop is scheduled (the token dialog stops it, hashchange may restart it)
let pollTimer = 0;
let pollRequest = null;
function poll() {
    if (pollRequest)
        return pollRequest;
    polling = true;
    window.clearTimeout(pollTimer);
    pollRequest = pollState().finally(() => {
        pollRequest = null;
        if (polling)
            pollTimer = window.setTimeout(() => void poll(), document.hidden ? POLL_MS * 4 : POLL_MS);
    });
    return pollRequest;
}
// A verified mobile reconnect wakes one fresh poll after the cancelled old poll settles.
onTransportReady(() => {
    void (pollRequest ?? Promise.resolve()).then(() => { etag = ''; void poll(); });
});
async function pollState() {
    const owner = transportRevision();
    try {
        const r = await api.state(etag);
        if (owner !== transportRevision())
            return;
        reportTransportState(true, owner);
        connectionRestored();
        document.getElementById('banner')?.remove();
        // 9.168: the restarted piperd answers; 9.170: the setup card checks again (a reinstall removed its row)
        if (restartAnswered()) {
            etag = '';
            toast('Piper is answering again');
            setup.recheck();
        }
        if (!(r.data ?? localState).features?.local_mvp)
            refreshRemoteHosts(remoteChanged);
        if (r.data) {
            localState = r.data;
            state = projectHosts(localState);
            etag = r.etag;
            if (gridPick === null)
                storePick(migratePick(null, lay.center.kind === 'grid', liveIds())); // 9.45: Automatic is gone
            syncTheme();
            Object.assign(TERM_FLAGS, { hostLinks: !!state.gui_flags?.open_links_on_host, armEnter: !!state.gui_flags?.clipboard_arm_enter, dbSide: keyOn('⌘D'), clickFiles: !!state.gui_flags?.term_click_opens_files, nav: navOn() });
            FILES_FLAGS.copyOnSelect = state.gui_flags?.files_copy_on_select !== false;
            FILES_FLAGS.copyInEditable = state.gui_flags?.files_copy_on_select_editor !== false;
            FILES_FLAGS.keymap = filesKeymapFor(state.gui_flags?.files_keymap === 'classic' ? 'classic' : 'intellij', MAC);
            TermView.setFontSizeAll(state.gui_flags?.term_font_size);
            applyFontSizes(state.gui_flags);
            notifyTransitions();
            extensionRequests();
            inbox.sync(state.inbox);
            prod.sync(state.prod);
            leadView.sync(state.lead);
            linesView.sync(state.lines);
            tracksView.sync();
            feed.sync(state.feed);
            limits.sync(on('usage') ? state.limits : null, on('usage') && on('codex') ? state.codex_limits : null);
            restoreLast();
            syncFeatures();
            if (!on('composer') && composer.open())
                composer.toggle(false); // 9.44: the module went off (a restored draft stays stored)
            for (const x of state.sessions)
                if (x.kind === 'project') {
                    const seq = x.fsedit?.seq ?? 0;
                    files.sessionEdited(x.project, x.id, seq, x.fsedit?.paths ?? [], x.fsedit?.unknown ?? 0);
                    const wt = x.agent_worktree; // the agent's edits in its worktree reach that worktree's view too
                    const was = wtSeen.get(x.id);
                    wtSeen.set(x.id, wt?.project ?? '');
                    if (!wt)
                        continue;
                    // it moved there while this page watched: the edit that moved it re-reads the worktree's open tabs too
                    if (was !== undefined && was !== wt.project)
                        files.sessionEdited(wt.project, x.id, seq - 1, [], 0);
                    files.sessionEdited(wt.project, x.id, seq, worktreeEdits(x.fsedit?.paths ?? [], wt.name), x.fsedit?.unknown ?? 0);
                }
            followAgentWorktree();
            if (pendingSelect && session(pendingSelect)) {
                const id = pendingSelect;
                pendingSelect = '';
                select(id);
            }
            const firstState = !polledOnce;
            polledOnce = true;
            render();
            placeHostRuns();
            if (firstState) { // a draft restored after a reload names its session once one is shown
                if (quietView.restoreDraft())
                    setView('quiet');
                if (composer.open())
                    composer.sync();
                const target = piperTarget(new URL(location.href));
                if (target.session || target.view || target.path || target.table || target.commit)
                    sessionUrl(location.href);
            }
        }
        else {
            tracksView.sync();
            tracksSide.sync();
        }
        if (polledOnce)
            updateNotice(localState, { toast }); // 9.171: piperd runs older code than its checkout
        if (polledOnce)
            coreUpdateNotice(localState, { toast }); // the update prompt: a newer release to pull
    }
    catch (e) {
        if (reportTransportState(false, owner)) {
            document.getElementById('banner')?.remove();
        }
        else if (restarting()) { // Independent restart diagnostics remain available while piperd re-executes.
            document.getElementById('banner')?.remove();
        }
        else if (e instanceof ApiError && e.status === 401) {
            connectionRestored();
            document.getElementById('banner')?.remove(); // piperd answered: no "not responding" left over a restart
            // a refused link token falls back to the stored one; only a refused stored token asks
            if (!forgetToken(e.token)) {
                askToken('Invalid token.');
                return;
            }
            toast('The token in the link was refused - Piper goes on with the one saved in this browser.');
        }
        else {
            connectionLost();
            if (!polledOnce && !startupFailed) {
                startupFailed = true;
                render();
            }
        }
    }
}
/** a file only the session's sandbox has (its /tmp scratchpad): read from the container, shown read-only */
async function sandboxFile(sid, path, line) {
    // a screenshot the agent took: the image viewer, not the text editor ("a binary file")
    if (IMAGE_RE.test(path)) {
        const s = session(sid);
        openImageView({ modal: modalOver, closeModal }, { path, context: `${s ? projectShort(s) + ' · ' : ''}sandbox only, read-only`, load: () => sandboxImage(sid, path) });
        return;
    }
    let text;
    try {
        text = await readSandboxFile(sid, path);
    }
    catch (e) {
        toast(String(e instanceof Error ? e.message : e));
        return;
    }
    const box = h('div', { class: 'sbfile' });
    modal(path.slice(path.lastIndexOf('/') + 1), h('p', { class: 'mut small sbpath', title: path }, `${path} · in the sandbox only (not on this Mac), read-only`), box, 
    // design 12: no Finder reveal - the file is only in the container; Save as… writes the shown text where the user picks
    h('div', { class: 'row' }, h('button', { class: 'sb-save', title: 'Save a copy where you choose, e.g. the Desktop', onclick: () => saveText(path.slice(path.lastIndexOf('/') + 1), text) }, 'Save as…'), h('button', { onclick: () => void navigator.clipboard?.writeText(text).then(() => toast('Copied')) }, 'Copy'), button('Close', closeModal)));
    const ed = await createEditor({ path, text, readOnly: true, onDirty: () => { }, onCaret: () => { }, onSave: () => { },
        onDefinition: () => { }, onMenu: () => { }, onNote: () => { }, blame: () => null });
    box.append(ed.dom);
    if (line)
        ed.reveal(line, true);
}
/** policy nav_history: back / forward through sessions, views and opened files (mouse side buttons, ⌘[ / ⌘] outside Files) */
const nav = new NavHistory();
let navFile; // the file the user last opened in this session (Files tab or beside the terminal)
let navRestoring = false;
let navPop = false; // handling popstate: its own renders record nothing
let navIdx = 0; // this page's current browser history entry (history.state.piperNav)
let navSession = '';
function navOn() { return !!state.gui_flags?.nav_history; }
/** N1: the theme Settings › Interface chose (gui_flags.theme), applied when it changes; open terminals follow */
let themeNow = '';
applyFontSizes(window.__PIPER__?.fontSizes);
function syncTheme() {
    const want = state?.gui_flags?.theme || window.__PIPER__?.theme || 'dark'; // before the first poll: the boot blob's
    if (want === themeNow)
        return;
    const first = !themeNow;
    themeNow = want;
    applyChoice(window.__PIPER__?.themes, want);
    if (!first)
        TermView.rethemeAll();
}
function navRecord() {
    if (!navOn() || navRestoring || navPop || !active || phoneShell())
        return; // the phone's history is its screen stack (phoneHistory)
    if (navSession !== active) {
        navSession = active;
        navFile = undefined;
    } // the pane follows the new session's project
    const file = view === 'files' || filesPaneShown() ? navFile : undefined;
    // every stop is also a browser history entry: Safari turns the mouse's side buttons (and a swipe) into
    // history back / forward without a DOM event - popstate below is the one way both arrive
    if (!navIdx)
        history.replaceState({ piperNav: navIdx = 1 }, '');
    if (nav.visit({ session: active, view, ...(file ? { file } : {}) }))
        history.pushState({ piperNav: ++navIdx }, '');
}
window.addEventListener('popstate', (e) => {
    const i = e.state?.piperNav;
    if (!navOn() || phoneShell() || typeof i !== 'number' || i === navIdx)
        return;
    const dir = i < navIdx ? -1 : 1;
    navPop = true;
    try {
        for (let k = Math.abs(i - navIdx); k > 0; k--)
            navGo(dir); // a long-press history menu can jump several
    }
    finally {
        navPop = false;
    }
    navIdx = i;
});
function navGo(dir) {
    nav.prune((id) => !!session(id));
    const p = dir < 0 ? nav.goBack() : nav.goForward();
    if (!p)
        return;
    navRestoring = true;
    try {
        if (active !== p.session)
            activate(p.session);
        navSession = p.session;
        navFile = p.file;
        if (p.file && p.view === 'term') { // it was in the Files pane: the pane shows the files again
            showFilesPane();
        }
        setView(p.view);
        if (p.file) {
            files.show(p.file.project);
            void files.open(p.file.path, p.file.line);
        }
    }
    finally {
        navRestoring = false;
    }
    render();
}
// the mouse's side buttons (3 back, 4 forward): before the terminal and the browser's own history see them
window.addEventListener('mouseup', (e) => {
    if (!navOn() || (e.button !== 3 && e.button !== 4))
        return;
    e.preventDefault();
    e.stopPropagation();
    if (e.button === 3)
        history.back();
    else
        history.forward();
}, true);
function readLastView() {
    try {
        return JSON.parse(readStore('piper.last') ?? 'null') ?? {};
    }
    catch {
        return {};
    }
}
let lastRestored = false;
let lastSaved = '';
/** policy restore_view: a reload comes back to the last session and view (onboarding still opens first) */
function restoreLast() {
    if (lastRestored)
        return;
    lastRestored = true;
    if (!state.gui_flags?.restore_view)
        return;
    const last = readLastView();
    if (typeof last.active === 'string' && last.active) {
        if (session(last.active))
            activate(last.active);
        else if (refHost(last.active))
            restoreHostSession = last.active;
    }
    if (typeof last.view === 'string')
        setView(last.view);
}
function saveLast(force = false) {
    if (!force && (!lastRestored || !state.gui_flags?.restore_view))
        return;
    const v = JSON.stringify({ view, active, autoSelect: autoSelectSession ? undefined : false });
    if (force || v !== lastSaved) {
        lastSaved = v;
        writeStore('piper.last', v);
    }
}
/** after a poll: the first installation check, a hidden module's view left, the setup card redrawn */
let featSig = '';
let setupAuto = false; // not onboarded yet: the Setup view opens once per page load (a live session would hide the inline card)
let restoreShown = 0; // 9.141: the restore card's notice id, once per page (piperd forgets it as it opens)
let secNoticeShown = false; // the one-time Security screen: once per page (piperd forgets it as it opens)
let wnShown = false; // the one-time What's new screen: once per page (piperd forgets it as it opens)
let oneTimeThisPage = false; // this page load opened a one-time screen (setup, Security, restore): What's new waits for the next open
function syncFeatures() {
    globalStacks.sync(on('stack_overview') && on('stack'));
    if (!localMvp())
        setup.prime();
    if (state.features && !state.features.onboarded && !setupAuto) {
        setupAuto = true;
        oneTimeThisPage = true;
        setView('setup');
    }
    if (!viewOn(view)) {
        if (view === 'tracks')
            tracksView.hide();
        view = 'term';
    }
    reconcileLayout(); // a module / the Feed / the policy went off
    const sig = JSON.stringify([state.features ?? null, state.image_rebuild ?? {}]); // 9.54: the Setup image row follows a claimed / finished rebuild
    if (sig !== featSig) {
        featSig = sig;
        setup.redraw();
    }
    if (noticeWanted(state.security_notice, secNoticeShown, view === 'setup' || !!layers.top())) {
        secNoticeShown = true;
        oneTimeThisPage = true;
        showSecurityNotice(state.security_notice, { modal, closeModal, toast, openSecurity: () => { settings.show('security'); setView('settings'); } });
    }
    if (restoreWanted(state.interrupted_notice, restoreShown, view === 'setup' || !!layers.top())) {
        restoreShown = state.interrupted_notice.id;
        oneTimeThisPage = true;
        showRestoreNotice(state.interrupted_notice, restoreDeps());
    }
    if (whatsNewWanted(state.whats_new, wnShown, oneTimeThisPage, view === 'setup' || !!layers.top())) {
        wnShown = true;
        oneTimeThisPage = true;
        showWhatsNew({ modal, closeModal });
    }
}
/** 9.168: the listing on the first poll and whenever the count of waiting requests changes; a new request
 *  from a phone / remote browser is a toast here (only this computer approves it) */
let extRequests = -1;
const extSeen = new Set();
function extensionRequests() {
    const n = state.extension_requests ?? 0;
    if (n === extRequests)
        return;
    const first = extRequests < 0;
    extRequests = n;
    void loadExtensions().then((l) => {
        for (const p of l?.can_approve ? l.pending : []) {
            if (extSeen.has(p.id))
                continue;
            extSeen.add(p.id);
            if (!first)
                toast(pendingTitle(p), { label: 'Review', run: () => { settings.show('extensions'); setView('settings'); } });
        }
    }, () => { });
}
const extDeps = { toast, modal, closeModal, openSettings: () => { settings.show('extensions'); setView('settings'); } };
document.addEventListener('piper-extensions', () => { setup.redraw(); if (!session(active))
    render(); });
/** 9.141: the restore card's actions - Continue of each checked session, one after another */
function restoreDeps() {
    return {
        modal, closeModal, toast,
        running: () => state.sessions.filter((x) => ACTIVE.has(x.state)).length,
        restore: async (sid) => {
            try {
                await api.act(sid, 'retry');
                etag = '';
                return '';
            }
            catch (e) {
                return String(e instanceof Error ? e.message : e);
            }
        },
    };
}
/** the section's Restore…: the card again over the marked sessions (not marked seen again) */
function restoreInterrupted() {
    if (!state.interrupted_notice)
        return;
    restoreShown = state.interrupted_notice.id; // opened by hand: the poll does not open it once more after it closes
    showRestoreNotice(state.interrupted_notice, restoreDeps(), true);
}
function notifyTransitions() {
    const next = new Map(state.sessions.map((s) => [s.id, s.state]));
    const warnings = new Map();
    for (const s of state.sessions) {
        const warning = [s.storage_error, s.log_error].filter(Boolean).join(' '); // a failed turn snapshot: Review and the session bar, no bell
        if (warning) {
            warnings.set(s.id, warning);
            if (prevHistoryWarnings.get(s.id) !== warning) {
                notices.add(`${s.title}: ${warning}`, 'session', { label: 'Open', run: () => openSession(s.id) }, undefined, false, s.id);
                bellSoon();
            }
        }
        const was = prevStates.get(s.id);
        if (was === 'working' && s.state !== 'working' && s.kind === 'project') { // Claude finished a turn
            git.invalidate(s.id);
            if (gitId(s) !== s.id)
                git.invalidate(gitId(s));
            diag.invalidate(s.id);
        }
        if (was === 'working' && s.state !== 'working' && !onScreen(s.id) && !isLater(s.id))
            unseen.add(s.id);
        if (was && was !== s.state)
            boardSoon();
        if (was && was !== s.state && (s.state === 'waiting' || s.state === 'attention' || s.state === 'trust')
            && (!document.hasFocus() || s.id !== active) && !laterQuiet(s)) {
            notify(`${s.title}: ${LABEL[s.state] ?? s.state}`, s.detail || rawProjectKey(s.project), s.id);
        }
        // F21: no toast for a session the Global agent started - the drawer lists it under "Started by the agent"
    }
    prevStates = next;
    prevHistoryWarnings = warnings;
    // a confirmation card keeps its session `working` (the tool call waits), so no state change announces it
    const ids = new Set(state.pending.map((p) => p.id));
    if (prevPending) {
        for (const p of state.pending) {
            if (prevPending.has(p.id) || (!document.hidden && document.hasFocus()))
                continue;
            notify(`${p.title}: ${pendingText(p)}`, 'Waiting for your confirmation', `p:${p.id}`, () => (session(p.session) ? select(p.session, `a:p:${p.id}`) : undefined), p.session);
        }
    }
    prevPending = ids;
    const asks = [...state.lines?.asks ?? [], ...state.lead?.asks ?? []];
    for (const a of lineNews(prevAsks, asks)) {
        if (document.hasFocus() && (a.line ? view === 'lines' && linesView.line() === a.line : view === 'lead' && leadView.project() === a.project))
            continue;
        notify(`${a.title}: ${a.what}`, rawProjectKey(a.project), a.session || a.key, () => (a.line ? openLine(a.line) : openLead(a.project)), a.session || undefined);
    }
    prevAsks = seenAsks(prevAsks, asks);
}
/** G3: one "needs you" number - the queue's Needs you (queue.needs()) - in the title, the app badge, the Overview
 *  badge and the strip; New (GitLab, production, CI) is a separate "new" count in the title only */
let badgeSig = '';
function renderBadges() {
    const needs = queue.needs().length;
    const fresh = queue.fresh().length;
    const sig = `${needs}|${fresh}`;
    if (sig === badgeSig)
        return;
    badgeSig = sig;
    const nav = navigator;
    if (needs && nav.setAppBadge)
        void nav.setAppBadge(needs).catch(() => undefined);
    else if (nav.clearAppBadge)
        void nav.clearAppBadge().catch(() => undefined);
    const words = [needs ? String(needs) : '', fresh ? `${fresh} new` : ''].filter(Boolean).join(' · ');
    document.title = markBidi(words ? `(${words}) Piper` : 'Piper');
}
let boardTimer = 0;
/** a state changed: the last answer / prompt of the queue and the detail follow within a second */
function boardSoon() {
    window.clearTimeout(boardTimer);
    boardTimer = window.setTimeout(() => void loadBoard(), 900);
}
/** a desktop notification; a click selects the session `id`, or runs `onClick` */
function notify(title, body, id, onClick, sessionId = onClick ? undefined : id) {
    // W13: in Recent alerts too - the desktop one vanishes and may be off
    notices.add(body ? `${title} · ${body.split('\n')[0]}` : title, 'desktop', { label: 'Open', run: () => { if (onClick)
            onClick();
        else
            select(id); } }, undefined, false, sessionId);
    bellSoon();
    if (mobilePushClient())
        return; // mobile uses explicit Web Push consent and the push-only worker
    if (!('Notification' in window))
        return;
    if (Notification.permission === 'default')
        void Notification.requestPermission();
    if (Notification.permission !== 'granted')
        return;
    const n = new Notification(markBidi(title), { body: markBidi(body), tag: id }); // the OS draws it: no h() on the way
    n.onclick = () => {
        window.focus();
        if (onClick)
            onClick();
        else
            select(id);
    };
}
const windowWorkspaces = new Map();
// `piper.workspaces` keeps the tab order the user dragged; `piper.workspace-names` the names given to tabs (shared by all windows).
const readJson = (key) => { try {
    return JSON.parse(localStorage.getItem(key) ?? 'null');
}
catch {
    return null;
} };
const workspaceSlots = new Set(workspaceOrder(readJson('piper.workspaces')));
let workspaceTitles = workspaceNames(readJson('piper.workspace-names'));
const saveWorkspaceOrder = () => { try {
    localStorage.setItem('piper.workspaces', JSON.stringify([...workspaceSlots]));
}
catch { /* private window */ } };
const saveWorkspaceNames = () => { try {
    localStorage.setItem('piper.workspace-names', JSON.stringify(Object.fromEntries(workspaceTitles)));
}
catch { /* private window */ } };
workspaceSlots.add(windowSlot());
try {
    localStorage.setItem('piper.workspaces', JSON.stringify([...workspaceSlots]));
}
catch { /* private window */ }
let nativeWorkspaces = new Set();
const winbar = h('div', { id: 'winbar', role: 'navigation', 'aria-label': 'Workspaces', class: window.__piperNative ? 'native ' + window.__piperNative.platform : '' });
document.getElementById('app').before(winbar);
const nativeWorkspaceChanged = (slots) => { nativeWorkspaces = new Set(slots); for (const slot of slots)
    workspaceSlots.add(slot); renderWindowBar(); };
window.__piperNative?.workspaces?.(nativeWorkspaceChanged);
void window.__piperNative?.workspace('state', windowSlot()).then(nativeWorkspaceChanged).catch(() => { });
window.addEventListener('storage', e => {
    if (e.key === 'piper.workspace-names' || e.key === null) {
        workspaceTitles = workspaceNames(readJson('piper.workspace-names'));
        renderWindowBar();
    }
    if (e.key !== 'piper.workspaces' && e.key !== null)
        return;
    const slots = readJson('piper.workspaces');
    if (!Array.isArray(slots))
        return; // malformed preferences do not affect the active workspace
    workspaceSlots.clear();
    for (const slot of workspaceOrder(slots))
        workspaceSlots.add(slot);
    workspaceSlots.add(windowSlot());
    renderWindowBar();
});
function rememberWindowWorkspace() {
    rememberWorkspace();
    windowWorkspaces.set(windowSlot(), { active, lastActive, view, lay: structuredClone(lay), pick: gridPick && [...gridPick], preset: gridLayout,
        owner: workspaceOwner, global: globalWorkspace, sessions: [...sessionWorkspaces], fr: structuredClone(gridFr) });
    saveLast(true);
    writeStore(LAYOUT_KEY, JSON.stringify(persisted(lay, !!state.gui_flags?.restore_view))); // as setLayout: a reload brings the grid back
    saveWorkspaceOrder();
}
function clearWindowWorkspace(slot) {
    windowWorkspaces.delete(slot);
    try {
        for (const key of ['piper.last', LAYOUT_KEY, 'piper.grid', 'piper.gridlayout', 'piper.gridfr2', 'piper.gridfr', 'piper.session-workspaces'])
            localStorage.removeItem(windowKey(key, slot));
    }
    catch { /* private window */ }
}
async function chooseWindowWorkspace(slot) {
    if (slot === windowSlot())
        return;
    const fresh = !workspaceSlots.has(slot);
    if (nativeWorkspaces.has(slot)) {
        void window.__piperNative?.workspace('open', slot).catch(e => toast(String(e)));
        return;
    }
    if (view === 'settings' && settings.dirty()) {
        modal('Unsaved settings', h('p', {}, 'Settings has unsaved changes. Discard them?'), h('div', { class: 'row' }, button('Stay', closeModal), h('button', { class: 'danger', onclick: () => { closeModal(); settings.discard(); chooseWindowWorkspace(slot); } }, 'Discard')));
        return;
    }
    files.flush();
    rememberWindowWorkspace();
    if (window.__piperNative) {
        try {
            await window.__piperNative.workspace('claim', slot);
        }
        catch (e) {
            toast(String(e));
            return;
        }
    }
    tracksView.hide();
    tracksSide.hide();
    if (fresh)
        clearWindowWorkspace(slot);
    const url = new URL(location.href);
    if (slot === 1)
        url.searchParams.delete('window');
    else
        url.searchParams.set('window', String(slot));
    history.replaceState(history.state, '', url);
    workspaceSlots.add(slot);
    const last = fresh ? {} : readLastView();
    autoSelectSession = !fresh && slot === 1 && last.autoSelect !== false;
    const saved = windowWorkspaces.get(slot);
    sessionWorkspaces.clear();
    if (saved) {
        active = saved.active;
        lastActive = saved.lastActive;
        view = saved.view;
        lay = structuredClone(saved.lay);
        gridPick = saved.pick && [...saved.pick];
        gridLayout = saved.preset;
        workspaceOwner = saved.owner;
        globalWorkspace = saved.global;
        workspaceFr = saved.fr;
        for (const [id, w] of saved.sessions)
            sessionWorkspaces.set(id, w);
    }
    else {
        active = last.active ?? '';
        lastActive = '';
        view = last.view ?? 'term';
        lay = loadLayout();
        gridPick = fresh ? [] : loadGridPick();
        gridLayout = presetOf(readStore('piper.gridlayout') ?? 'auto').id;
        workspaceOwner = '';
        globalWorkspace = null;
        workspaceFr = null;
        try {
            const stored = JSON.parse(readStore('piper.session-workspaces') ?? '[]');
            if (Array.isArray(stored))
                for (const entry of stored)
                    if (Array.isArray(entry) && typeof entry[0] === 'string' && Array.isArray(entry[1]?.pick))
                        sessionWorkspaces.set(...entry);
        }
        catch { /* old or malformed storage */ }
    }
    gridShape = { dir: 'col', groups: [] };
    gridFr = { main: [], cross: [] };
    gridFocus = '';
    gridAdd = false;
    gridAddBack = null;
    filesFor = '';
    httpFor = '';
    dbHereFor = '';
    lastSaved = '';
    syncLayout();
    if (!viewOn(view))
        view = 'term';
    const target = view;
    view = 'term';
    setView(target);
    render();
    rememberWindowWorkspace();
}
async function addWindowWorkspace() {
    const slot = Array.from({ length: 99 }, (_, i) => i + 1).find(n => !workspaceSlots.has(n));
    if (slot)
        await chooseWindowWorkspace(slot);
    else
        toast('All 99 workspaces are in use');
}
async function closeWindowWorkspace(slot) {
    if (workspaceSlots.size === 1)
        return;
    if (slot === windowSlot()) {
        await chooseWindowWorkspace([...workspaceSlots].find(n => n !== slot));
        if (slot === windowSlot())
            return;
    }
    if (window.__piperNative) {
        try {
            await window.__piperNative.workspace('close', slot);
            nativeWorkspaces.delete(slot);
        }
        catch (e) {
            toast(String(e));
            return;
        }
    }
    workspaceSlots.delete(slot);
    clearWindowWorkspace(slot);
    if (workspaceTitles.delete(slot))
        saveWorkspaceNames(); // a later workspace in this slot starts unnamed
    saveWorkspaceOrder();
    renderWindowBar();
}
/** Moves workspace `slot` before `before` (to the end without it); the order is shared by every window */
function reorderWorkspace(slot, before) {
    const next = moveWorkspace([...workspaceSlots], slot, before);
    if (next.join() === [...workspaceSlots].join())
        return;
    workspaceSlots.clear();
    for (const n of next)
        workspaceSlots.add(n);
    saveWorkspaceOrder();
    renderWindowBar();
}
function renameWorkspace(slot) {
    const input = h('input', { type: 'text', value: workspaceTitles.get(slot) ?? '', maxlength: String(WORKSPACE_NAME_MAX), autocomplete: 'off',
        placeholder: workspaceCaption(slot, false).title, 'aria-label': 'Workspace name' });
    const save = () => {
        const name = workspaceName(input.value);
        if (name)
            workspaceTitles.set(slot, name);
        else
            workspaceTitles.delete(slot);
        saveWorkspaceNames();
        closeModal();
        renderWindowBar();
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') {
        e.preventDefault();
        save();
    } });
    modal('Rename workspace', h('div', {}, input, h('p', { class: 'mut small' }, 'Empty = named after its session.')), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', { class: 'primary', onclick: save }, 'Save')));
    input.focus();
    input.select();
}
function workspaceCaption(slot, named = true) {
    const value = slot === windowSlot() ? { active, view } : windowWorkspaces.get(slot) ?? (() => {
        try {
            return JSON.parse(localStorage.getItem(windowKey('piper.last', slot)) ?? '{}');
        }
        catch {
            return {};
        }
    })();
    const s = session(value.active ?? '');
    const title = s ? sessionName(s) : 'Overview'; // All projects is both its name and its project: said once
    const name = named ? workspaceTitles.get(slot) : undefined;
    if (name)
        return { title: name, sub: name === title ? '' : title, state: s?.state ?? '' }; // a named tab still says what it shows
    return { title, sub: s ? value.view === 'term' ? projectShort(s) === title ? '' : projectShort(s) : value.view ?? '' : '', state: s?.state ?? '' };
}
/** the sessions workspace `slot` shows: its active session and, while its grid is on, the grid's sessions (another
 *  window's tab that this page has not held: what it stored) */
function workspaceShows(slot) {
    const w = windowWorkspaces.get(slot);
    let shown = w?.active, pick = w ? w.pick : null, inGrid = w ? w.lay.center.kind === 'grid' : false;
    if (!w) {
        const read = (key) => { try {
            return JSON.parse(localStorage.getItem(machineKey(windowKey(key, slot))) ?? 'null');
        }
        catch {
            return null;
        } };
        const last = read('piper.last'), stored = read('piper.grid'), lo = read(LAYOUT_KEY);
        shown = typeof last?.active === 'string' ? last.active : undefined;
        pick = Array.isArray(stored) ? stored.filter((x) => typeof x === 'string') : null;
        inGrid = lo?.center?.kind === 'grid';
    }
    return [shown ?? '', ...(inGrid ? pick ?? [] : [])].filter((id) => id && paneKind(id) === 'session');
}
/** Overview: the other workspace tab a session is shown in - its place in the bar and its name */
function workspaceOfSession(sid) {
    if (workspaceSlots.size < 2)
        return null;
    const place = shownElsewhere([...workspaceSlots], windowSlot(), workspaceShows).get(sid);
    if (!place)
        return null;
    const slot = [...workspaceSlots][place - 1];
    return { place, name: workspaceCaption(slot).title, slot };
}
function workspaceMenu(anchor, slot) {
    const own = async (n) => {
        rememberWindowWorkspace();
        if (n === windowSlot()) {
            const other = [...workspaceSlots].find(slot => slot !== n && !nativeWorkspaces.has(slot));
            if (other)
                await chooseWindowWorkspace(other);
            else
                await addWindowWorkspace();
            if (n === windowSlot())
                return;
        }
        const bridge = window.__piperNative;
        if (bridge)
            void bridge.workspace('open', n).catch(e => toast(String(e)));
        else {
            const url = new URL(location.href);
            url.searchParams.set('window', String(n));
            window.open(url, '_blank', 'noopener');
        }
    };
    const order = [...workspaceSlots];
    const actions = (n) => [
        { label: 'Rename workspace…', run: () => renameWorkspace(n) },
        { label: 'Move left', disabled: order.indexOf(n) < 1, run: () => reorderWorkspace(n, order[order.indexOf(n) - 1]) },
        { label: 'Move right', disabled: order.indexOf(n) === order.length - 1, run: () => reorderWorkspace(n, order[order.indexOf(n) + 2]) },
        nativeWorkspaces.has(n) ? { label: 'Bring back to this window', run: () => { void window.__piperNative.workspace('bring', n).then(slots => { nativeWorkspaceChanged(slots); chooseWindowWorkspace(n); }).catch(e => toast(String(e))); } } : { label: 'Open in its own window', run: () => own(n) },
        { label: 'Close workspace', disabled: workspaceSlots.size === 1, run: () => closeWindowWorkspace(n), title: 'Sessions keep running' }
    ];
    openMenu(anchor, slot ? actions(slot) : [{ group: 'WORKSPACES IN THIS WINDOW' },
        ...order.map(n => { const c = workspaceCaption(n); return { label: c.title, hint: c.sub, on: n === windowSlot(), run: () => chooseWindowWorkspace(n) }; }),
        null, { label: 'New workspace', run: addWindowWorkspace }, ...actions(windowSlot())], { label: 'Workspaces' });
}
let draggedWorkspace = 0; // the slot of the tab being dragged; the bar is not rebuilt meanwhile (its drop marks would vanish)
function renderWindowBar() {
    if (draggedWorkspace)
        return;
    const content = h('div', { class: 'workspace-tabs', role: 'tablist' });
    for (const slot of workspaceSlots) {
        const c = workspaceCaption(slot);
        const native = nativeWorkspaces.has(slot);
        content.append(h('div', { class: 'workspace-tab' + (slot === windowSlot() ? ' on' : ''), role: 'tab', tabindex: '0', 'aria-selected': String(slot === windowSlot()),
            title: `${c.title}${c.sub ? ' · ' + c.sub : ''} · double-click = rename, drag = move`, draggable: 'true', 'data-slot': String(slot),
            onclick: () => chooseWindowWorkspace(slot), ondblclick: (e) => { if (e.target.closest('button'))
                return; renameWorkspace(slot); }, onkeydown: (e) => { if (['Enter', ' '].includes(e.key)) {
                e.preventDefault();
                chooseWindowWorkspace(slot);
            } }, oncontextmenu: (e) => { e.preventDefault(); workspaceMenu(e.currentTarget, slot); },
            onauxclick: (e) => { if (e.button === 1) {
                e.preventDefault();
                closeWindowWorkspace(slot);
            } } }, c.state ? h('span', { class: 'workspace-state', 'data-state': c.state, title: LABEL[c.state] ?? c.state }) : null, h('span', { class: 'workspace-title' }, c.title), h('span', { class: 'mut small workspace-sub' }, native ? '↗' : c.sub), h('button', { class: 'icon workspace-close', 'aria-label': `Close workspace ${c.title}`, title: 'Close workspace — sessions keep running', disabled: workspaceSlots.size === 1, onclick: (e) => { e.stopPropagation(); closeWindowWorkspace(slot); } }, fi('x'))));
    }
    const plus = h('button', { class: 'icon workspace-add', title: 'New workspace', 'aria-label': 'New workspace', onclick: addWindowWorkspace }, '+');
    const list = h('button', { class: 'ghost workspace-list', hidden: workspaceSlots.size < 2, onclick: (e) => workspaceMenu(e.currentTarget) }, `Workspaces ${workspaceSlots.size} ▾`);
    // A poll does not replace focused controls or an open menu's anchor unless their labels actually changed.
    const next = h('div', { class: 'workspace-bar-inner' }, content, plus, h('span', { class: 'grow' }), list);
    if (winbar.firstElementChild?.outerHTML !== next.outerHTML) {
        const previous = winbar.querySelector('.workspace-tabs');
        const changed = previous?.querySelector('.on')?.dataset.slot !== String(windowSlot());
        winbar.replaceChildren(next);
        content.scrollLeft = previous?.scrollLeft ?? 0;
        if (changed)
            content.querySelector('.on')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
}
// Drag a tab onto another one: it lands before or after it, by which half the pointer is over.
const workspaceDrop = (e) => {
    const tab = e.target?.closest('.workspace-tab');
    if (!draggedWorkspace || !tab)
        return null;
    const r = tab.getBoundingClientRect();
    return { tab, slot: Number(tab.dataset.slot), after: e.clientX > r.left + r.width / 2 };
};
const clearWorkspaceDrop = () => winbar.querySelectorAll('.drop-before,.drop-after,.dragging').forEach(el => el.classList.remove('drop-before', 'drop-after', 'dragging'));
winbar.addEventListener('dragstart', e => {
    const tab = e.target?.closest('.workspace-tab');
    if (!tab || !e.dataTransfer)
        return;
    draggedWorkspace = Number(tab.dataset.slot);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', tab.querySelector('.workspace-title')?.textContent ?? '');
    tab.classList.add('dragging');
});
winbar.addEventListener('dragover', e => {
    const drop = workspaceDrop(e);
    if (!drop)
        return;
    e.preventDefault();
    if (e.dataTransfer)
        e.dataTransfer.dropEffect = 'move';
    winbar.querySelectorAll('.drop-before,.drop-after').forEach(el => el.classList.remove('drop-before', 'drop-after'));
    if (drop.slot !== draggedWorkspace)
        drop.tab.classList.add(drop.after ? 'drop-after' : 'drop-before');
});
winbar.addEventListener('drop', e => {
    const drop = workspaceDrop(e), slot = draggedWorkspace;
    if (!drop)
        return;
    e.preventDefault();
    draggedWorkspace = 0;
    clearWorkspaceDrop();
    const order = [...workspaceSlots];
    if (drop.slot !== slot)
        reorderWorkspace(slot, drop.after ? order[order.indexOf(drop.slot) + 1] : drop.slot);
    else
        renderWindowBar();
});
winbar.addEventListener('dragend', () => { if (!draggedWorkspace)
    return; draggedWorkspace = 0; clearWorkspaceDrop(); renderWindowBar(); });
winbar.addEventListener('keydown', e => {
    if (e.key !== 'Tab' || !e.ctrlKey || e.metaKey || e.altKey)
        return;
    const slots = [...workspaceSlots], at = slots.indexOf(windowSlot());
    e.preventDefault();
    e.stopPropagation();
    chooseWindowWorkspace(slots[(at + (e.shiftKey ? slots.length - 1 : 1)) % slots.length]);
});
// ------------------------------------------------------------------ render
function render() {
    overlay.querySelectorAll('.wk-form').forEach(el => el.dispatchEvent(new Event('host-state-changed')));
    overlay.querySelectorAll('.gridchooser').forEach(el => el.dispatchEvent(new Event('session-state-changed')));
    settings.refreshServers();
    syncLayout(); // 9.45: the grid shows from its panes - a session that ended may turn it into Single
    migrateLater();
    if (active && !session(active))
        active = '';
    if (!active && autoSelectSession) {
        const first = state.sessions.find((s) => LIVE.has(s.state) && s.kind === 'project' && !s.hidden && !isLater(s.id))
            ?? state.sessions.find((s) => LIVE.has(s.state)) ?? state.sessions[0];
        if (first)
            active = first.id;
    }
    renderWindowBar();
    layout();
    queue.render();
    const gitSig = JSON.stringify(boardGitSessions());
    if (gitSig !== boardGitSig) {
        boardGitSig = gitSig;
        boardSoon();
    }
    renderBadges();
    renderQueueMini();
    files.refreshWorking();
    renderActbar();
    renderMain();
    dismissViewedNotices();
    renderInspector();
    saveLast();
    navRecord();
    renderPending();
    if (drawer)
        drawDrawerState();
    for (const [id, t] of terms) {
        if (!session(id)) {
            t.dispose();
            terms.delete(id);
        }
    }
    // Historical terminals can be replayed; keep only eight recent renderers.
    // Live sessions and panes the user is looking at retain their buffers and input.
    const ended = [...terms].filter(([id]) => ['exited', 'error', 'blocked'].includes(session(id)?.state ?? ''));
    const keep = new Set([active, linesView.pane(), ...(view === 'term' && grid ? gridIdsShown() : [])]);
    let excess = ended.length - 8;
    for (const [id, t] of ended) {
        if (excess <= 0)
            break;
        if (keep.has(id))
            continue;
        t.dispose();
        terms.delete(id);
        excess--;
    }
}
/** the queue is on screen: on, beside a view it belongs to - beside the grid too (W12 I6) */
function queueShown() {
    return layQueueShown(lay, view);
}
// F01 (reverts 9.57): the sessions are tiles in the rail under the pinned tools, whether the queue is open or folded.
// ⌘B / the Overview icon / the queue's fold button fold the whole queue to the rail alone (64 px). Files and HTTP fold
// it while there (W12: not stored - Terminal brings it back, ⌘B there keeps it whole). There a tile keeps the view.
const qmini = h('div', { id: 'qmini', role: 'group', 'aria-label': 'sessions' });
const qpeek = h('div', { class: 'qm-peek', role: 'tooltip' });
qpeek.hidden = true;
function stripOn() {
    return queueStrip;
}
function layout() {
    const mini = queueShown() && stripOn();
    document.body.classList.toggle('no-queue', !queueShown());
    document.body.classList.toggle('queue-mini', mini);
    qsplit.hidden = !queueShown() || mini;
}
/** ⌘B and the two fold buttons: the strip <-> the whole queue (a hidden queue comes back first) */
function toggleStrip() {
    dispatch({ t: 'strip' });
}
// a project's colour: the same project, the same tile, in every session
// ten hues far enough apart to tell at a glance; the Global agent (no project) is a neutral slate
const PROJECT_COLORS = ['#a78bfa', '#2dd4bf', '#f472b6', '#60a5fa', '#fb923c', '#a3e635', '#facc15', '#f87171', '#e879f9', '#d6a77a'];
function projectColor(p) {
    if (!p)
        return '#94a3b8';
    // the project's place in the configured list: neighbours (shop, shop2024) differ, the colour never changes
    const at = state.projects.findIndex((x) => x.key === p);
    let n = at;
    if (at < 0) {
        n = 2166136261; // not configured: FNV-1a of the name
        for (const c of p)
            n = Math.imul(n ^ c.charCodeAt(0), 16777619) >>> 0;
    }
    return PROJECT_COLORS[n % PROJECT_COLORS.length];
}
/** the tile's monogram (F01: two letters - acme-shop AS, shop2024 SH) and its #issue / project token (the peek's) */
function tileText(s) {
    if (s.kind === 'advisor')
        return ['GA', 'agent'];
    const name = rawProjectKey(s.project).split('/').pop() ?? rawProjectKey(s.project);
    const mono = projectMonogram(s.project, [...state.projects.map((p) => p.key), ...state.sessions.map((x) => x.project)]);
    if (s.issue)
        return [mono, `${s.issue.type === 'mr' ? '!' : '#'}${s.issue.iid}`];
    const nth = s.title.match(/ · (\d+)$/)?.[1];
    const token = name.match(/\d{2,}/)?.[0] ?? name.replace(/[^a-z0-9]/gi, '').slice(0, 4).toLowerCase();
    return [mono, nth ? `${token}·${nth}` : token];
}
function renderQueueMini() {
    // G4: the tiles in the one stable order of ⌘1–9 (sessionOrder: pins, your order); a failed / blocked start after
    // them. Waiting for you moves nothing: it is the tile's mark
    // the tile says what its Needs you row says (a blocked start: stuck, a question: wait)
    const waits = new Map(queue.needs().filter((x) => x.session).map((x) => [x.session, x.glyph]));
    const list = sessionOrder(state.sessions, railPins, railOrder, laterIds());
    // after them: a failed / blocked start, and a session in any other state the queue's Needs you holds
    // (a crash = exited with a Needs you item) - it must not drop off the rail
    const onRail = new Set(list.map((s) => s.id));
    for (const s of state.sessions) {
        if (!ownRow(s) || onRail.has(s.id))
            continue;
        if (s.state === 'error' || s.state === 'blocked' || waits.has(s.id)) {
            list.push(s);
            onRail.add(s.id);
        }
    }
    const aside = laterSessions(state.sessions, laterIds()).filter((s) => !onRail.has(s.id));
    const sig = JSON.stringify([active, [...unseen], [...waits], list.map((s) => [s.id, s.state, s.title, s.project, s.issue?.iid, s.since, s.detail]), aside.map((s) => [s.id, s.title])]);
    if (qmini.dataset.sig === sig)
        return;
    qmini.dataset.sig = sig;
    clear(qmini);
    qpeek.hidden = true;
    qmini.hidden = !list.length && !aside.length;
    for (const s of list) {
        const [mono, num] = tileText(s);
        const tile = h('button', {
            class: 'qm' + (s.id === active ? ' on' : '') + (unseen.has(s.id) ? ' unseen' : ''), style: `--pc: ${projectColor(s.project)}`,
            'aria-label': `${s.title} · ${LABEL[s.state] ?? s.state}`, 'aria-current': s.id === active ? 'true' : undefined, onclick: () => openSession(s.id),
        }, h('span', { class: 'qm-mono' }, mono), h('span', { class: 'qm-num' }, num), h('span', { class: `st ${waits.get(s.id) ?? glyphOf(s.state)}`, 'aria-hidden': 'true' }), h('span', { class: 'qm-n', 'aria-hidden': 'true' }));
        tile.dataset.sid = s.id;
        tile.addEventListener('mouseenter', () => showPeek(s, tile));
        tile.addEventListener('mouseleave', () => { qpeek.hidden = true; });
        // N9: the same session menu as a queue row ("right click on a session" in Keyboard shortcuts); the ContextMenu key too
        tile.addEventListener('contextmenu', (e) => {
            e.preventDefault();
            qpeek.hidden = true;
            openRailMenu(s, e.clientX || tile.getBoundingClientRect().right, e.clientY || tile.getBoundingClientRect().top, () => document.querySelector(`.qm[data-sid="${CSS.escape(s.id)}"]`)?.focus());
        }); // the compact rail's tile, not the hidden queue row
        tile.addEventListener('keydown', (e) => {
            if (e.key !== 'ContextMenu')
                return;
            e.preventDefault();
            const r = tile.getBoundingClientRect();
            openRailMenu(s, r.right, r.top);
        });
        qmini.append(tile);
    }
    if (aside.length) { // 9.157: the sessions set aside - one quiet tile, a click lists them
        const more = h('button', { class: 'qm qm-later', 'aria-label': `${aside.length} set aside for later`, title: `Later: ${aside.length} set aside - pick one to bring it back`,
            onclick: (e) => { const r = e.currentTarget.getBoundingClientRect(); laterMenu(r.right, r.top); } }, fi('later', 'qm-later-i'), h('span', { class: 'qm-later-n' }, String(aside.length))); // a clock + count, not a number like ⌘1-9's
        qmini.append(more);
    }
    numberStrip(); // more tiles than the height: the rail's middle scrolls (the active one is scrolled to)
    qmini.querySelector('button.qm.on')?.scrollIntoView({ block: 'nearest' });
}
/** 9.157: the rail's "later" tile - the sessions set aside; a pick opens it and brings it back into Running */
function laterMenu(x, y) {
    const list = laterSessions(state.sessions, laterIds());
    popMenu([{ group: 'Later' }, ...list.map((s) => ({ label: ACTIVE.has(s.state) ? sessionName(s) : h('span', { class: 'mut' }, sessionName(s)),
            hint: ACTIVE.has(s.state) ? undefined : 'ended', icon: 'fi-later', run: () => openSession(s.id),
            title: `${rawProjectKey(s.project) || 'Global agent'} · ${LABEL[s.state] ?? s.state} · ${ACTIVE.has(s.state) ? 'opens it and puts it back in Running' : 'opens History without resuming the agent'}` }))], x, y, 'sessions set aside for later', () => document.querySelector('.qm-later')?.focus());
}
/** ⌘1-9: the session's place in sessionOrder - the same number on the strip's tile and in the whole queue */
function sessionIds() {
    return sessionOrder(state.sessions, railPins, railOrder, laterIds()).map((s) => s.id);
}
function numberStrip() {
    const ids = sessionIds();
    for (const t of qmini.querySelectorAll('button.qm:not(.qm-later)')) { // 9.157: the clock tile has no number
        const i = ids.indexOf(t.dataset.sid ?? '');
        t.querySelector('.qm-n').textContent = markBidi(i >= 0 && i < 9 ? String(i + 1) : '');
    }
}
/** hover over a tile: what the session is - the title, project · since, what it does, the keys */
function showPeek(s, tile) {
    const k = sessionIds().indexOf(s.id);
    const [, num] = tileText(s);
    clear(qpeek);
    qpeek.append(h('div', { class: 'qp-title' }, h('span', { class: `st ${glyphOf(s.state)}`, 'aria-hidden': 'true' }), h('span', {}, s.issue ? `${s.issue.type === 'mr' ? '!' : '#'}${s.issue.iid} ${s.issue.title}` : s.title)), h('div', { class: 'qp-sub' }, h('i', { style: `background: ${projectColor(s.project)}` }), `${s.project ? rawProjectKey(s.project) : num} · ${ago(s.since)}`), h('div', { class: 'qp-detail' }, sessionDetail(s) || (LABEL[s.state] ?? s.state)), h('div', { class: 'qp-keys' }, kbd([k >= 0 && k < 9 ? `⌘${k + 1} jump` : '', 'click open', '⌘B queue'].filter(Boolean).join(' · '))));
    placePeek(tile);
}
/** the peek next to a strip tile, inside the window */
function placePeek(tile) {
    const r = tile.getBoundingClientRect();
    const viewport = window.visualViewport;
    const x = viewport?.offsetLeft ?? 0, y = viewport?.offsetTop ?? 0;
    const width = viewport?.width ?? window.innerWidth, height = viewport?.height ?? window.innerHeight;
    qpeek.hidden = false;
    const box = qpeek.getBoundingClientRect();
    const position = peekPosition({ left: r.left - x, right: r.right - x, top: r.top - y, bottom: r.bottom - y }, box.width, box.height, width, height);
    qpeek.style.left = `${position.left + x}px`;
    qpeek.style.top = `${position.top + y}px`;
}
// the Claude limits (limits.ts): bars at the bottom of the whole queue; folded, the mini tiles by the bell (F01)
const limits = createLimits({
    open: () => toggleStrip(),
    peek: (nodes, anchor) => { clear(qpeek); qpeek.append(...nodes); placePeek(anchor); },
    hidePeek: () => { qpeek.hidden = true; },
});
/** a session from the queue, the strip or ⌘1-9: it becomes active and the tab stays where it can - Files / HTTP
 * follow its project, Conversation / History show its own; otherwise (and the Global agent in Files / HTTP) its Terminal */
function openSession(id, key = '') {
    const s = session(id);
    if (!s)
        return;
    const endedLater = isLater(id) && !ACTIVE.has(s.state);
    backFromLater(id);
    qpeek.hidden = true;
    foldNarrowQueue(); // N10: a rail tile beside the whole queue (≤ 640 px) switched the session behind it
    if (endedLater) {
        activate(id, key);
        if (view === 'convo') {
            convo.hide();
            convo.show(id);
        }
        setView('convo');
        return;
    }
    const keep = (FOLD_VIEWS.has(view) || view === 'review' ? s.kind === 'project' : view === 'convo' || view === 'history');
    if (!keep)
        return select(id, key);
    activate(id, key);
    if (view === 'files')
        showFilesOf(s);
    else if (view === 'http')
        httpPanel.show(s.project);
    else if (view === 'convo') {
        convo.hide();
        convo.show(s.id);
    }
    else if (view === 'review')
        turnReview.show(gitId(s));
    else
        audit.show(s.id);
    render();
}
// the whole queue's width: a splitter on its right edge like the grid's (280-560 px, double-click = the default)
const Q_MIN = 280, Q_MAX = 560;
/** a narrow window keeps room for the detail: the chosen width, at most 40 % of the window */
const qWidth = (w) => `min(${w}px, 40vw)`;
const qsplit = h('div', { id: 'qsplit', title: 'drag to resize the queue, double-click = the default width' }, h('span', { class: 'qs-tip' }));
qsplit.hidden = true;
{
    const w = Number(readStore('piper.queue.w'));
    if (w >= Q_MIN && w <= Q_MAX)
        document.documentElement.style.setProperty('--q-w', qWidth(w));
}
qsplit.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    qsplit.setPointerCapture(e.pointerId);
    qsplit.classList.add('drag');
    for (const t of terms.values())
        t.freeze(true);
    const left = queue.el.getBoundingClientRect().left;
    const tip = qsplit.querySelector('.qs-tip');
    let w = 0;
    const move = (ev) => {
        const max = Math.max(Q_MIN, Math.min(Q_MAX, Math.floor(window.innerWidth * 0.4))); // what qWidth lets through
        w = Math.round(Math.min(max, Math.max(Q_MIN, ev.clientX - left)));
        document.documentElement.style.setProperty('--q-w', qWidth(w));
        tip.textContent = markBidi(`${w} px · ${Q_MIN} – ${max} · 2× click = default`);
    };
    const up = () => {
        qsplit.classList.remove('drag');
        qsplit.removeEventListener('pointermove', move);
        qsplit.removeEventListener('pointerup', up);
        qsplit.removeEventListener('pointercancel', up);
        if (w)
            writeStore('piper.queue.w', String(w));
        for (const t of terms.values())
            t.freeze(false);
    };
    qsplit.addEventListener('pointermove', move);
    qsplit.addEventListener('pointerup', up);
    qsplit.addEventListener('pointercancel', up);
});
qsplit.addEventListener('dblclick', () => {
    document.documentElement.style.removeProperty('--q-w');
    writeStore('piper.queue.w', '');
});
function dot(s) {
    return h('span', { class: 'dot st-' + (s.state === 'exited' && s.interrupted ? 'intr' : s.state), 'aria-hidden': 'true' });
}
/** a session state as the queue's mark (shape + colour; the word is next to it) */
function glyphOf(st) {
    return ['waiting', 'attention', 'trust'].includes(st) ? 'wait' : st === 'ready' ? 'idle' : ['error', 'blocked'].includes(st) ? 'stuck'
        : st === 'exited' || st === 'stopping' ? 'off' : 'run';
}
const NEEDS_YOU = ['attention', 'trust', 'waiting', 'blocked', 'error'];
// the order of Running, remembered in this browser (like the grid pick): dragged / ⌘⇧↑↓ order,
// pinned sessions (the keys keep their pre-9.16 names: nothing to migrate)
let railOrder = loadIds('piper.rail.order');
let railPins = new Set(loadIds('piper.rail.pins'));
/** sessions that finished a turn while you were not looking at them (cleared when you do) */
const unseen = new Set();
function loadIds(key) {
    try {
        const v = JSON.parse(readStore(key) ?? '[]');
        return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : [];
    }
    catch {
        return [];
    }
}
function saveRailOrder(ids) {
    railOrder = ids;
    writeStore('piper.rail.order', JSON.stringify(ids));
    queue.render();
    renderQueueMini(); // N8: the strip's tiles and numbers too - ⌘2 opened another session than tile 2 until a poll changed something
}
function togglePin(s) {
    if (railPins.has(s.id))
        railPins.delete(s.id);
    else
        railPins.add(s.id);
    // forgotten sessions drop out of the stored set
    railPins = new Set([...railPins].filter((id) => session(id)));
    writeStore('piper.rail.pins', JSON.stringify([...railPins]));
    queue.render();
    renderQueueMini();
}
/** 9.157: sessions set aside for later - out of Running, ⌘1–9, the rail and Your turn until opened again. piperd
 *  keeps the mark (Session.later), so every window and the phone agree */
const isLater = (id) => !!session(id)?.later;
function laterIds() {
    return new Set(state.sessions.filter((s) => s.later).map((s) => s.id));
}
/** piperd sets / clears the mark; the GUI shows it at once and takes it back when piperd refuses */
function markLater(s, on) {
    const live = session(s.id) ?? s;
    const was = live.later ?? 0;
    live.later = on ? Date.now() / 1000 : 0;
    void api.setLater(s.id, on).then(() => { etag = ''; }, (e) => {
        live.later = was;
        toast(String(e instanceof Error ? e.message : e));
        render();
    });
}
/** 9.157: set a session aside for later, or bring it back into Running. Setting the one on screen aside opens the
 *  one you came from, so it does leave the screen */
function setLater(s, on) {
    markLater(s, on);
    unseen.delete(s.id);
    if (on && gridMembers().includes(s.id))
        dispatch({ t: 'remove', id: s.id }); // set aside = off the screen, the grid too
    if (on && s.id === active) {
        const ids = sessionIds();
        const next = ids.includes(lastActive) ? lastActive : ids[0]; // the one you came from, else the first of Running
        if (next)
            openSession(next);
    }
    if (on)
        toast(`${sessionName(s)} set aside - Later in the Overview, a click brings it back`, { label: 'Undo', run: () => setLater(s, false) });
    render();
}
/** 9.157: a set-aside session's finished turn or question waits quietly (no desktop notification), as in the queue;
 *  trust and a card / permission (Blocked) still notify */
function laterQuiet(s) {
    if (!isLater(s.id) || s.state === 'trust')
        return false;
    const sid = (a) => String(a.subject.session ?? (a.subject.type === 'session' ? a.subject.key : ''));
    return !(state.queue?.actions ?? []).some((a) => a.level !== 'waiting' && NEEDS_LEVELS.includes(a.level) && sid(a) === s.id);
}
/** 9.157: opening a session set aside brings it back into Running (the user works on it again) */
function backFromLater(id) {
    const s = session(id);
    if (s?.later)
        markLater(s, false);
}
/** 9.157: the first 9.157 build kept the marks in this browser (piper.rail.later): hand the live ones to piperd once */
function migrateLater() {
    const ids = loadIds('piper.rail.later');
    if (!ids.length || !state.sessions.length)
        return;
    writeStore('piper.rail.later', '[]');
    for (const id of ids) {
        const s = session(id);
        if (s && !s.hidden && !s.later && ACTIVE.has(s.state) && !sshOnly(id))
            markLater(s, true);
    }
}
/** ⌘⇧↑ / ⌘⇧↓: move a session one place in Running (the same order as a drag) */
function moveInRail(id, d) {
    const ids = sessionIds();
    const i = ids.indexOf(id);
    const j = moveTarget(sessionOrder(state.sessions, railPins, railOrder, laterIds()), railPins, id, d);
    if (i < 0 || j < 0)
        return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    saveRailOrder(ids);
}
const ICONS = {
    plus: ['M12 5v14', 'M5 12h14'],
    overview: ['M3 3h18v18H3z', 'M3 9h18', 'M9 9v12'],
    grid: ['M4 4h7v7H4z', 'M13 4h7v7h-7z', 'M4 13h7v7H4z', 'M13 13h7v7h-7z'],
    agent: ['M20 15a2 2 0 0 1-2 2H8l-4 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z', 'M9 10h.01', 'M12 10h.01', 'M15 10h.01'],
    usage: ['M4 20V11', 'M10 20V5', 'M16 20v-6', 'M3 20h18'],
    lines: ['M6 4v16', 'M6 6h.01', 'M6 12h.01', 'M6 18h.01', 'M11 6h8', 'M11 12h8', 'M11 18h5'],
    tracks: ['M6 4v12a4 4 0 0 0 4 4h2', 'M6 9h6', 'M19 7a2 2 0 1 0-4 0c0 1.6 2 1.6 2 3.4', 'M17 13.500h.01', 'M15.500 20h.01'],
    time: ['M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z', 'M12 7v5l3 2'],
    audit: ['M12 3l8 3v6c0 5-3.5 8-8 9c-4.5-1-8-4-8-9V6z', 'M9 12l2 2l4-4'],
    stacks: ['M12 3l9 5l-9 5l-9-5z', 'M3 13l9 5l9-5'],
    db: ['M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3s-3.6 3-8 3s-8-1.3-8-3z', 'M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6', 'M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3'],
    settings: ['M4 7h9', 'M17 7h3', 'M4 17h3', 'M11 17h9', 'M15 5v4', 'M9 15v4'],
    'panel-open': ['M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z', 'M9 3v18', 'M14 9l3 3l-3 3'],
    'panel-close': ['M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z', 'M9 3v18', 'M16 15l-3-3l3-3'],
    bell: ['M6 16V11a6 6 0 0 1 12 0v5l2 2H4z', 'M10 20a2 2 0 0 0 4 0'],
    inbox: ['M4 4h16l2 10v5a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-5z', 'M2 14h6l2 3h4l2-3h6'],
    prod: ['M3 12h4l3-8l4 16l3-8h4'],
    keys: ['M3 6h18v12H3z', 'M7 10h.01', 'M11 10h.01', 'M15 10h.01', 'M8 14h8'],
    host: ['M4 5l7 7l-7 7', 'M13 19h7'],
    more: ['M5 12h.01', 'M12 12h.01', 'M19 12h.01'],
    chev: ['M9 6l6 6l-6 6'],
    pin: ['M16 9l3 3v2H5v-2l3-3V3h8z', 'M12 14v7'],
    notes: ['M13.4 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7.4', 'M2 6h4', 'M2 10h4', 'M2 14h4', 'M2 18h4', 'M21.4 5.6a1 1 0 1 0-3-3l-5 5a2 2 0 0 0-.5.9l-.8 2.9a.5.5 0 0 0 .6.6l2.9-.8a2 2 0 0 0 .9-.5z'],
};
function icon(name) {
    if (name === 'http')
        return fi('http');
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    for (const d of ICONS[name] ?? []) {
        const p = document.createElementNS(ns, 'path');
        p.setAttribute('d', d);
        svg.append(p);
    }
    return svg;
}
/** The same available destinations feed pinned buttons and All tools. Disabled modules keep their stored pins. */
const httpFilesOf = new Map();
function navigationTools() {
    const dash = window.__PIPER__?.dashboardUrl;
    const tools = [
        // W17: the shared forge inbox - pinned by default, unpinned in All tools like any other tool
        viewOn('gitlab') && { id: 'inbox', label: inboxName(state.inbox), key: '', active: view === 'gitlab', title: `the ${inboxName(state.inbox) === 'Inbox' ? 'GitLab + GitHub' : inboxName(state.inbox)} inbox: assigned, mentions, ${on('gitlab') ? 'MRs' : 'PRs'}, with preview and actions`, run: () => setView('gitlab'), count: state.inbox?.new ?? 0 },
        on('prod') && state.prod?.on && { id: 'prod', label: 'Production', key: '', active: view === 'prod', title: 'the morning production check: errors and alerts', run: () => setView('prod'), count: state.prod.new ?? 0 },
        on('db') && { id: 'db', label: 'Database', key: '', active: view === 'db', title: 'databases of your projects: tables, SQL console, connections, Claude\'s queries', run: () => openDb() },
        on('http') && { id: 'http', label: 'HTTP', key: '', active: view === 'http', title: 'HTTP requests and environments', run: () => setView('http'), hint: httpFilesOf.get(session(active)?.project ?? '')?.has === false ? 'No requests' : '' },
        state.host_terms?.on && { id: 'host', label: 'Host shells', key: '⌥F12', active: view === 'host', title: 'login shells on this Mac, no sandbox', run: () => toggleHost(), danger: true },
        on('lines') && { id: 'lines', label: 'Lines', key: '', active: view === 'lines', title: 'a task from an issue to a merge request in fixed steps, with gates you decide at', run: () => setView('lines'), count: linesView.count() },
        viewOn('tracks') && { id: 'tracks', label: 'Tracks', key: '', active: view === 'tracks', title: 'questions and tasks across your projects', run: () => setView('tracks'), count: tracksView.count() },
        on('usage') && { id: 'usage', label: 'Usage', key: '', active: view === 'usage', title: 'tokens per day and project; plan limits under the sessions', run: () => setView('usage') },
        on('timesheet') && { id: 'time', label: 'Time', key: '', active: view === 'timesheet', title: 'timesheet: your time by issue and day', run: () => setView('timesheet') },
        { id: 'audit', label: 'Audit', key: '', active: view === 'audit', title: 'security and operations records of piperd', run: () => setView('audit') },
        on('stack') && on('stack_overview') ? { id: 'stacks', label: 'Dev stacks', key: '', active: globalStacks.isOpen(), title: 'all running stacks, substacks and Stop all',
            run: () => { const button = stacksAnchor(); if (button)
                globalStacks.toggle(button); }, count: globalStacks.count() }
            : !!dash && on('stack') && state.stack_up !== false && { id: 'stacks', label: 'Dev stacks', key: '', active: false, title: 'Dev stacks dashboard ↗', href: dash, run: () => { window.open(dash, 'dev-stacks', 'noopener'); } },
        on('notes') && { id: 'notes', label: 'Notes', key: '⌘⇧J', active: view === 'notes', title: 'your own notes and stashed files on this computer - not part of any project or session', run: () => setView('notes') },
        { id: 'keys', label: 'Keys', key: '?', active: false, title: 'keyboard shortcuts', run: () => shortcuts() },
    ];
    return tools.filter((t) => !!t);
}
function stacksAnchor() {
    // Phone: the tab bar has neither a Dev stacks button nor All tools - the overview opens from More
    if (phoneShell())
        return actbar.querySelector('.ab-tab[aria-label="More"]');
    return actbar.querySelector('[aria-label="Dev stacks"]') ?? toolsButton;
}
function toolEntries() {
    return [{ group: 'All tools' }, ...navigationTools().map((t) => ({
            id: t.id, label: h('span', { class: 'nav-tool-label' }, icon(t.id), h('span', {}, t.label), t.count ? h('span', { class: 'nav-tool-count' }, String(t.count)) : null, t.href ? h('span', { 'aria-hidden': 'true' }, '↗') : null),
            search: t.label, title: t.title, hint: t.hint, keys: t.key ? kbd(t.key) : undefined, on: t.active,
            danger: t.danger && t.active, run: t.run,
            secondary: { label: `Pin ${t.label}`, activeLabel: `Unpin ${t.label}`, on: toolPins.includes(t.id), icon: icon('pin'), run: (pinned) => {
                    toolPins = toggleToolPin(toolPins, t.id, pinned);
                    writeStore(TOOL_PINS_KEY, serializeToolPins(toolPins));
                    renderActbar();
                } },
        }))];
}
function toggleTools() {
    if (toolsMenu) {
        toolsMenu.close(true);
        return;
    }
    if (!toolsButton)
        return;
    toolsMenu = openMenu(toolsButton, toolEntries(), { label: 'All tools', side: 'right', className: 'nav-tools', search: true,
        foot: 'Pin your tools to the sidebar · ← → choose action',
        back: () => toolsButton?.focus({ preventScroll: true }),
        closed: () => {
            toolsMenu = null;
            actSig = '';
            // An outside mousedown still needs to click its original rail button on mouseup.
            toolsButton?.classList.remove('expanded');
            toolsButton?.setAttribute('aria-expanded', 'false');
        },
    });
    renderActbar();
}
let actSig = '';
const PHONE_DETAIL = new Set(['term', 'convo', 'review', 'files', 'http', 'history']);
function renderActbar() {
    // F01: the rail's number is Blocked only (red: something stands); Your turn is the tiles' dots and the queue
    const needs = queue.needs().filter((x) => !isTurn(x)).length;
    const adv = state.sessions.find((s) => s.kind === 'advisor' && (LIVE.has(s.state) || s.state === 'blocked' || s.state === 'preflight'));
    const chat = state.feed?.on ? (state.feed.chat_queued ?? 0) : 0;
    const dash = window.__PIPER__?.dashboardUrl;
    const onAgent = drawer || (!state.feed?.on && view === 'term' && session(active)?.kind === 'advisor');
    const overviewOn = queueShown() && !stripOn() && view === 'term' && !onAgent && !zoomed();
    // the left hidden, another tool on screen: the icon shows the sessions first (layout.ts overview step)
    const overviewStep = lay.left !== 'queue' && overviewElsewhere(lay, view);
    const tools = navigationTools();
    const hidden = hiddenToolState(tools, toolPins);
    const sig = JSON.stringify([needs, !!adv, adv?.state, chat, view, grid, overviewOn, overviewStep, onAgent, dash, state.inbox?.new, state.prod?.new,
        state.features?.modules, state.stack_up, globalStacks.count(), globalStacks.isOpen(), notices.unread, !!closeNotices, !!state.host_terms?.on, !!state.prod?.on, toolPins, !!toolsMenu, linesView.count(), queueShown() && !stripOn(),
        phoneShell(), !!closeMoreSheet, mobileLimited()]);
    // Phone: a session's detail has ‹ Sessions in its header (S4), so the tab bar gives it the room (phase 1 decision)
    document.body.classList.toggle('phone-detail', phoneShell() && PHONE_DETAIL.has(view) && !overviewOn && !onAgent && !closeNotices && !!session(active));
    syncPhoneHistory();
    renderPhoneQuestion();
    if (sig === actSig)
        return;
    actSig = sig;
    document.body.classList.toggle('phone-shell', phoneShell());
    if (phoneShell()) {
        renderPhoneTabs(needs, chat, onAgent, overviewOn, tools);
        return;
    }
    // icons only: the name is in the tooltip and the accessible label
    const item = (name, label, key, on, title, run, badge) => h('button', { class: 'ab-item' + (on ? ' on' : ''), title: `${label} - ${title}${key ? ` (${kbd(key)})` : ''}`, 'aria-label': label, 'aria-pressed': String(on), onclick: run }, icon(name), badge ?? null);
    const badge = (n, cls, title) => (n ? h('span', { class: 'ab-badge ' + cls, title }, n > 99 ? '99+' : String(n)) : null);
    const focusedLabel = actbar.contains(document.activeElement) ? document.activeElement?.getAttribute('aria-label') : null;
    const scrollTop = actbar.querySelector('.ab-main')?.scrollTop ?? 0;
    if (!toolsButton)
        toolsButton = h('button', { class: 'ab-item', 'aria-label': 'All tools', 'aria-haspopup': 'menu', onclick: toggleTools }, icon('more'));
    toolsButton.className = 'ab-item' + (hidden.active ? ' on' : '') + (hidden.danger ? ' host' : '') + (toolsMenu ? ' expanded' : '');
    toolsButton.setAttribute('aria-pressed', String(!!hidden.active));
    toolsButton.setAttribute('aria-expanded', String(!!toolsMenu));
    toolsButton.title = showBidi('All tools - open or pin tools' + (hidden.active ? ` · ${tools.find((t) => t.id === hidden.active)?.label} active` : ''));
    toolsButton.replaceChildren(icon('more'));
    const hiddenBadge = badge(hidden.count, 'warn', `${hidden.count} new in hidden tools`);
    if (hiddenBadge)
        toolsButton.append(hiddenBadge);
    clear(actbar);
    const toolButton = (t) => {
        if (t.href)
            return h('a', { class: 'ab-item', 'aria-label': t.label, href: t.href, target: 'dev-stacks', rel: 'noopener', title: t.title }, icon(t.id));
        const button = item(t.id, t.label, t.key, t.active, t.title, t.run, badge(t.count ?? 0, '', `${t.count ?? 0} new in ${t.label}`));
        return t.danger ? hostItem(button) : button;
    };
    const pinned = tools.filter(t => t.id !== 'stacks' && t.id !== 'inbox' && toolPins.includes(t.id)).map(toolButton);
    const inboxTool = tools.find(t => t.id === 'inbox' && toolPins.includes(t.id));
    const stacksTool = tools.find(t => t.id === 'stacks' && toolPins.includes(t.id));
    const els = [
        h('div', { class: 'ab-brand', title: 'Piper' }, h('img', { src: '/piper/icon.svg', alt: 'Piper' })),
        // D12: lit only while it is the active place - the whole queue beside the terminal, no other icon's view
        item('overview', 'Overview', '', overviewOn, overviewOn ? 'fold the queue to the rail (⌘B)' : overviewStep ? 'back to the sessions · click again = the whole queue'
            : 'the whole queue: what is blocked, your turn, what is running (⌘B fold, ⇧⌘F12 hide)', () => dispatch({ t: 'overview', on: !overviewOn, step: true }), badge(needs, 'bad', `${needs} blocked - ${plural(needs, 'an agent waits', 'agents wait', 'agents wait')} for your decision`)),
        !on('agent') ? null : item('agent', 'Agent', '⌘0', onAgent, state.feed?.on ? 'chat with the Global agent' : adv ? 'the Global agent\'s terminal' : 'start the Global agent', () => openAgent(), chat ? badge(chat, '', `${chat} queued for the agent`) : adv ? null : h('span', { class: 'ab-dot off', title: 'not running' })),
        // W17: the shared forge inbox and the production report are places with their own icon (IntelliJ's stripe buttons) -
        // the queue's GitLab / Production pills only filter the queue
        inboxTool ? toolButton(inboxTool) : null,
        pinned.length ? h('div', { class: 'ab-sep', role: 'separator' }) : null,
        ...pinned,
        // F01: the sessions under the pinned tools (the same element across renders: renderQueueMini fills it)
        h('div', { class: 'ab-sep ab-sess-sep', role: 'separator' }),
        qmini,
        item('plus', 'New session', '', false, 'New session in the active project; choose another in the dialog', () => newSessionDialog(false, undefined, session(active)?.project ?? '')),
        h('div', { class: 'grow' }),
        toolsButton,
        // F01: the plan limits by the bell while the queue (and its bars) is folded
        queueShown() && !stripOn() ? null : limits.tile,
        stacksTool ? toolButton(stacksTool) : null,
        mobileLimited() ? null : item('settings', 'Settings', '⌘,', view === 'settings', 'features, GitLab, projects, sessions, isolation', () => setView('settings')),
        item('bell', 'Recent alerts', '', !!closeNotices, 'the last 24 hours, up to 100 alerts - kept across reloads in this browser', () => { if (closeNotices)
            closeNotices(false);
        else
            openNotices(); }, badge(notices.unread, 'warn', `${notices.unread} unread`))
    ];
    const split = els.findIndex((el) => el?.classList.contains('grow'));
    const present = (xs) => xs.filter((x) => !!x);
    actbar.append(els[0], h('div', { class: 'ab-main' }, ...present(els.slice(1, split))), h('div', { class: 'ab-foot' }, ...present(els.slice(split + 1))));
    actbar.querySelector('.ab-main').scrollTop = scrollTop;
    toolsMenu?.update(toolEntries());
    globalStacks.reanchor();
    if (focusedLabel && !toolsMenu) {
        const replacement = [...actbar.querySelectorAll('[aria-label]')].find((el) => el.getAttribute('aria-label') === focusedLabel);
        (replacement ?? toolsButton).focus({ preventScroll: true });
    }
}
/** Phone (the mobile export at phone width): a bottom tab bar replaces the rail - Claude board 1 / 1b. Every rail
 *  destination stays reachable: the sessions list, Inbox, Agent, Alerts, and More with the same tools as All tools. */
function renderPhoneTabs(needs, chat, onAgent, overviewOn, tools) {
    const badge = (n, cls, title) => (n ? h('span', { class: 'ab-badge ' + cls, title }, n > 99 ? '99+' : String(n)) : null);
    const tab = (name, label, on, run, extra, aria = label) => h('button', { class: 'ab-item ab-tab' + (on ? ' on' : ''), 'aria-label': aria, 'aria-pressed': String(on), onclick: run }, icon(name), h('span', { class: 'ab-label', 'aria-hidden': 'true' }, label), extra);
    const moreOn = !!closeMoreSheet || view === 'settings' || tools.some((t) => t.active && !t.href);
    const moreNew = tools.filter((t) => t.id !== 'stacks').reduce((n, t) => n + (t.count ?? 0), 0);
    const sessionsOn = !moreOn && !onAgent && !closeNotices && (overviewOn || view === 'term');
    clear(actbar);
    actbar.append(...[
        tab('overview', 'Sessions', sessionsOn, () => { closeMoreSheet?.(); if (!overviewOn)
            dispatch({ t: 'overview', on: true }); }, badge(needs, 'bad', `${needs} blocked`)),
        viewOn('gitlab') ? tab('inbox', inboxName(state.inbox), view === 'gitlab', () => { closeMoreSheet?.(); setView('gitlab'); }, badge(state.inbox?.new ?? 0, '', `${state.inbox?.new ?? 0} new in the inbox`)) : null,
        on('agent') ? tab('agent', 'Agent', onAgent, () => { closeMoreSheet?.(); openAgent(); }, chat ? badge(chat, '', `${chat} queued for the agent`) : null) : null,
        tab('bell', 'Alerts', !!closeNotices, () => { closeMoreSheet?.(); if (closeNotices)
            closeNotices(false);
        else
            openNotices(); }, badge(notices.unread, 'neutral', `${notices.unread} unread`), 'Recent alerts'),
        tab('more', 'More', moreOn, () => { if (closeMoreSheet)
            closeMoreSheet();
        else
            openMoreSheet(); }, badge(moreNew, 'warn', `${moreNew} new in More`)),
    ].filter((x) => !!x));
}
let closeMoreSheet = null;
/** Phone More: a bottom sheet (Claude board 1b, sheet S5) built from navigationTools(), so modules and extensions that
 *  turn tools on or off change it like the rail; Settings last, hidden on a backup computer like the rail's. */
function openMoreSheet() {
    closeMoreSheet?.();
    const tools = navigationTools().filter((t) => t.id !== 'keys');
    const row = (id, label, run, meta, metaCls = '') => sheetRow(icon(id), label, () => { closeMoreSheet?.(); run(); }, { meta, metaCls, chev: true });
    const toolRow = (t) => row(t.id, t.label, t.run, t.danger ? 'no sandbox' : t.id === 'stacks' && t.count ? `${t.count} running` : t.count ? `${t.count} new` : t.hint || undefined, t.danger ? 'bad' : t.id !== 'stacks' && t.count ? 'warn' : '');
    closeMoreSheet = phoneSheet('More', sheetHead('More', 'Tools turned on for this computer'), [
        sheetGroup(tools.filter((t) => !t.danger).map(toolRow)),
        sheetGroup(tools.filter((t) => t.danger).map(toolRow)),
        sheetGroup(mobileLimited() ? [] : [row('settings', 'Settings', () => setView('settings'))]),
    ], () => { closeMoreSheet = null; renderActbar(); });
    renderActbar();
}
/** Bottom sheet S5 (phone): scrim, grab handle, a head, groups, Cancel; Esc or a tap on the scrim closes it.
 *  Returns its close(); `closed` runs once however it closes. */
function phoneSheet(label, head, body, closed) {
    const sheet = h('section', { class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': label, tabindex: '-1' }, h('div', { class: 'sheet-grab', 'aria-hidden': 'true' }), head, ...body, h('button', { class: 'sheet-cancel', onclick: () => close() }, 'Cancel'));
    const scrim = h('div', { class: 'sheet-scrim', onclick: (e) => { if (e.target === scrim)
            close(); } }, sheet);
    const key = (e) => { if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close();
    } };
    let open = true;
    function close() {
        if (!open)
            return;
        open = false;
        scrim.remove();
        document.removeEventListener('keydown', key, true);
        closed?.();
    }
    document.addEventListener('keydown', key, true);
    document.body.append(scrim);
    sheet.focus({ preventScroll: true });
    return close;
}
function sheetHead(title, sub) {
    return h('header', { class: 'sheet-head' }, h('strong', {}, title), sub ? h('span', {}, sub) : null);
}
function sheetGroup(rows) {
    return rows.length ? h('div', { class: 'sheet-group' }, ...rows) : null;
}
function sheetRow(ic, label, run, o = {}) {
    return h('button', { class: 'sheet-row' + (o.danger ? ' danger' : ''), disabled: !!o.disabled, title: typeof o.disabled === 'string' ? o.disabled : o.title,
        onclick: run }, ic ?? h('span', { class: 'sheet-noicon', 'aria-hidden': 'true' }), h('span', { class: 'sheet-label' }, label), o.meta ? h('span', { class: 'sheet-meta ' + (o.metaCls ?? '') }, o.meta) : null, o.chev ? icon('chev') : null);
}
/** Phone: a context menu as a bottom sheet S5 - its first group title is the head, separators split groups,
 *  red items go last on their own (S8); shortcuts are dropped (no keyboard). */
function menuSheet(items) {
    let title = '';
    const groups = [[]], danger = [];
    const fic = (c) => (c?.startsWith('fi-') ? h('i', { class: 'fi ' + c, 'aria-hidden': 'true' }) : null);
    let shut = () => { };
    for (const it of items) {
        if (it === undefined || it === false)
            continue;
        if (it === null || 'group' in it) {
            if (it && !title && !groups.flat().length) {
                title = it.group;
                continue;
            }
            if (groups.at(-1).length)
                groups.push([]);
            continue;
        }
        (it.danger ? danger : groups.at(-1)).push(sheetRow(fic(it.icon), labelText(it.label), () => { shut(); it.run(); }, { danger: it.danger, disabled: it.disabled, title: it.title, meta: it.hint }));
    }
    shut = phoneSheet(title || 'actions', title ? sheetHead(title) : null, [...groups.map(sheetGroup), sheetGroup(danger)]);
}
let closeSessionSheet = null;
/** Phone ⋯ of a session (Claude boards 5 / 5c): Session info and Commit & Push, then every item of the session's
 *  rail menu (railEntries) except the ones a phone cannot do (grid, side by side, a native terminal, a host shell
 *  beside); destructive items last in their own group. What the desktop header shows as chips is in its subtitle. */
function openSessionSheet(s) {
    closeSessionSheet?.();
    const done = (run) => () => { closeSessionSheet?.(); run(); };
    const phoneOff = new Set(['fi-columns', 'fi-square-plus', 'fi-square-minus', 'fi-attach', 'fi-term', 'fi-open']);
    const fic = (c) => (c?.startsWith('fi-') ? h('i', { class: 'fi ' + c, 'aria-hidden': 'true' }) : null);
    const views = [];
    if (!sshOnly(s.id))
        views.push(sheetRow(fic('fi-panel-right'), 'Session info', done(() => openPhoneInfo()), { chev: true,
            ...(s.network?.denied?.length ? { meta: `${s.network.denied.length} refused`, metaCls: 'warn' } : {}) }));
    if (s.kind === 'project' && !sshOnly(s.id))
        views.push(sheetRow(fic('fi-branch'), 'Commit & Push', done(() => openPhoneInfo(git.el, true)), { chev: true }));
    const card = boardData.get(s.id);
    const issue = card?.issue ?? s.issue ?? null;
    if (issue && on(issueForge(issue)))
        views.push(sheetRow(fic('fi-open'), `${issueRef(issue)} ↗`, done(() => window.open(issue.web_url, '_blank', 'noopener')), { title: `${issue.title} - open it in ${forgeLabel(issue)}` }));
    if (!refHost(s.id) && (localState.quiet?.active || quietView.returnable(s.id))) {
        const role = quietBadge(localState.quiet, s.id);
        views.push(sheetRow(fic('fi-settings'), role ? `Back to Quiet window · ${role}` : 'Back to Quiet window', done(() => openQuiet(s.id))));
    }
    const groups = [views, []];
    const danger = [];
    for (const e of railEntries(s)) {
        if (!e || 'group' in e) {
            if (e !== false && e !== undefined && groups.at(-1).length)
                groups.push([]);
            continue;
        }
        if (e.icon && phoneOff.has(e.icon))
            continue;
        (e.danger ? danger : groups.at(-1)).push(sheetRow(fic(e.icon), labelText(e.label), done(e.run), { danger: e.danger, disabled: e.disabled, title: e.title, meta: e.hint }));
    }
    const att = s.attest && !s.attest.skipped ? (s.attest.ok ? '✓ isolated' : '✗ isolation') : '';
    const sub = [s.kind === 'project' ? rawProjectKey(s.project) : 'all projects', s.branch ? showBidi(s.branch) : '', refHost(s.id) ? hostName(s.id) : '',
        s.tty ? '⌨ in a terminal' : '', att].filter(Boolean).join(' · ');
    closeSessionSheet = phoneSheet(`actions ${s.kind === 'advisor' ? 'Global agent' : s.title}`, sheetHead(s.kind === 'advisor' ? 'Global agent' : headTitle(s), sub), [...groups.map(sheetGroup), sheetGroup(danger)], () => { closeSessionSheet = null; });
}
/** Phone: Back in the session header = the Sessions tab */
function phoneBack() {
    closeSessionSheet?.();
    closePhoneInfo();
    dispatch({ t: 'overview', on: true });
}
// Phone back (user: ‹ top left is a long reach; a swipe from the left edge went back out of the app and seemed to reload):
// the browser history mirrors the phone's screen stack - 0 a tab screen, 1 a session's detail, 2 a view pushed over it
// (PHONE_PUSHED). An entry is {...state, piperPhone: level} with the URL unchanged; back (Safari's edge swipe, Android's
// back, the installed app's own edge swipe below) pops one screen, never the page. Leaving a screen another way (‹, the
// tab bar) unwinds its entries, so a later swipe is never a no-op and reopening a screen adds no duplicate.
let phoneUnwind = 0; // our own history.go() is on its way: its popstate only confirms it (timestamp, a lost one expires)
function phoneLevel() {
    if (!document.body.classList.contains('phone-detail'))
        return 0;
    return PHONE_PUSHED[view] ? 2 : 1;
}
function phoneEntryLevel() {
    const n = history.state?.piperPhone;
    return typeof n === 'number' ? n : 0;
}
function syncPhoneHistory() {
    if (!phoneShell() || Date.now() - phoneUnwind < 1000)
        return;
    const want = phoneLevel(), at = phoneEntryLevel();
    try {
        if (want > at)
            for (let k = at + 1; k <= want; k++)
                history.pushState({ ...history.state, piperPhone: k }, '');
        else if (want < at) {
            phoneUnwind = Date.now();
            history.go(want - at);
        }
    }
    catch { /* an embedded viewer without history: ‹ still works */ }
}
window.addEventListener('popstate', () => {
    if (!phoneShell())
        return;
    if (Date.now() - phoneUnwind < 1000) {
        phoneUnwind = 0;
        syncPhoneHistory();
        return;
    }
    const to = phoneEntryLevel();
    if (phoneLevel() > to && phoneLevel() === 2)
        setView('term');
    if (phoneLevel() > to)
        phoneBack();
    syncPhoneHistory(); // forward, or an entry left behind: the history follows the screen
});
// The installed app (standalone) has no browser edge swipe: the same gesture here - a touch starting within 20 px of
// the left edge moving > 60 px right, mostly sideways. Not while text or the terminal has a selection.
function standaloneApp() {
    return window.matchMedia?.('(display-mode: standalone)').matches || navigator.standalone === true;
}
let edgeTouch = null;
document.addEventListener('touchstart', (e) => {
    edgeTouch = null;
    const t = e.touches[0];
    if (e.touches.length !== 1 || !t || t.clientX > 20 || !phoneShell() || !phoneLevel() || !standaloneApp())
        return;
    if (window.getSelection()?.toString() || terms.get(active)?.hasSelection())
        return;
    edgeTouch = { id: t.identifier, x: t.clientX, y: t.clientY };
}, { capture: true, passive: true });
document.addEventListener('touchmove', (e) => {
    if (!edgeTouch)
        return;
    const t = [...e.touches].find((x) => x.identifier === edgeTouch.id);
    if (!t)
        return;
    const dx = t.clientX - edgeTouch.x, dy = Math.abs(t.clientY - edgeTouch.y);
    if (dy > 24 && dy > dx) {
        edgeTouch = null;
        return;
    } // a scroll
    if (dx > 60 && dx > dy * 2) {
        edgeTouch = null;
        if (phoneEntryLevel() > 0)
            history.back();
        else if (phoneLevel() === 2)
            setView('term');
        else
            phoneBack();
    }
}, { capture: true, passive: true });
for (const end of ['touchend', 'touchcancel'])
    document.addEventListener(end, () => { edgeTouch = null; }, { capture: true, passive: true });
let phoneInfo = false;
let phoneCommit = false;
/** Phone Session info (Claude board 2c): the context panel, unchanged, full screen with Done; `at` = a section to show.
 *  `commit` (board 6): the Commit screen - the Git panel alone under a Commit header. */
function openPhoneInfo(at, commit = false) {
    phoneInfo = true;
    phoneCommit = commit;
    document.body.classList.add('phone-info');
    document.body.classList.toggle('phone-commit', commit);
    renderInspector();
    if (typeof at === 'string')
        unfold(at);
    const el = typeof at === 'string' ? insp.querySelector(`.sec[data-k="${at}"]`) : at;
    el?.scrollIntoView({ block: 'start' });
    insp.querySelector('.ph-info-done')?.focus({ preventScroll: true });
}
function closePhoneInfo() {
    if (!phoneInfo)
        return;
    phoneInfo = false;
    phoneCommit = false;
    document.body.classList.remove('phone-info', 'phone-commit');
    renderInspector();
}
/** The phone shell: phone width in the mobile export (it alone loads mobile.css). A narrow desktop window keeps the rail. */
function phoneShell() {
    return phoneWidth() && !!document.querySelector('link[rel="stylesheet"][href$="/mobile.css"]');
}
function hostItem(b) {
    b.classList.add('host');
    return b;
}
/** ⌥F12: the host Terminal view (W2) and back to the session's terminal */
function toggleHost() {
    setView(view === 'host' ? 'term' : 'host');
}
/** a host shell in `project` (session ⋯ menu, palette): the view, then the shell */
function openHostShell(project) {
    setView('host');
    if (view === 'host')
        void hostView.open(project);
}
/** the Overview icon: the queue on / off (off = the whole width for the terminal); on focuses it */
function toggleQueue(on) {
    dispatch(on === undefined ? { t: 'queue' } : { t: 'queue', on }); // W12 I6: beside the grid too - it no longer turns the grid off
}
/** ⌘⇧L: the keyboard into the queue from anywhere (the terminal keeps Esc) */
function focusQueue() {
    if (!queueShown())
        return toggleQueue(true);
    if (stripOn())
        return toggleStrip(); // the strip has no list to focus: the whole queue first
    queue.focus();
}
/** the keyboard back to what the detail shows (the terminal, a view) */
function focusDetail() {
    if (view === 'term') {
        const s = session(active);
        if (s && hasPty(s))
            terms.get(active)?.focus();
        else {
            const panel = grid ? sessionPanels.get(active) : panelEl;
            if (panel) {
                if (!grid)
                    panel.tabIndex = -1;
                panel.focus({ preventScroll: true });
            }
        }
    }
    else
        (main.querySelector('.view input, .view button, .view [tabindex="0"]'))?.focus({ preventScroll: true });
}
/** ≤ 640 px the whole queue takes the detail's place (app.css): a pick from it folds to the strip, the detail shows -
 *  not stored, the user's whole-queue mode stays (⌘B / Overview bring it back) */
function foldNarrowQueue() {
    if (matchMedia('(max-width: 640px)').matches && queueShown() && !stripOn())
        dispatch({ t: 'narrow' });
}
/** the queue's item opens its detail */
function openItem(it) {
    foldNarrowQueue();
    const prompt = it.action?.actions.find((op) => op.op === 'decide' && op.args.prompt === true);
    if (prompt) {
        openCredentialCard(String(prompt.args.id));
        return;
    }
    const request = it.action?.actions.find(op => op.op === 'decide')?.args.id;
    if (typeof request === 'string') {
        if (!state.pending.some(p => p.id === request))
            return;
        pendingPick = request;
        renderPending();
    }
    selKey = it.key; // GitLab / Production keep it; a session sets it in select()
    const a = it.action;
    const e = it.event;
    const subj = a?.subject ?? e?.subject;
    if (a && (a.level === 'gitlab' || a.subject.type === 'issue' || a.subject.type === 'mr'))
        return openGitlab(a.subject.key);
    if (a?.level === 'prod' || subj?.type === 'prod')
        return setView('prod');
    if (it.led?.kind === 'lead')
        return openLead(it.led.id);
    if (it.led?.kind === 'line')
        return openLine(it.led.id);
    if (subj?.type === 'line')
        return openLine(subj.key);
    if (subj?.type === 'track')
        return openTrack(subj.key);
    if (e && (subj?.type === 'issue' || subj?.type === 'mr'))
        return openGitlab(subj.key);
    if (it.session && session(it.session)) {
        const question = questionId(a);
        if (question) {
            // Work requiring an answer belongs in the native terminal. Preserve the
            // unsaved-Settings guard and the session's existing terminal/input.
            const show = () => select(it.session, it.key);
            if (toTerm(show))
                show();
        }
        else
            openSession(it.session, it.key);
        return;
    }
    const url = a?.actions.find((o) => o.op === 'url')?.args.url;
    if (typeof url === 'string' && /^https?:\/\//.test(url))
        window.open(url, '_blank', 'noopener');
    else
        toast('Nothing to open for this item');
}
let glKey = ''; // the inbox item the GitLab view was opened on
function openGitlab(key) {
    glKey = key;
    if (view !== 'gitlab')
        setView('gitlab');
    if (!inbox.reveal(key))
        toast('The item is no longer in the GitLab inbox');
}
function isSelected(it) {
    if (view === 'gitlab')
        return !!it.action && it.action.subject.key === glKey && (it.source === 'gitlab');
    if (view === 'prod')
        return it.source === 'prod';
    if (it.led?.kind === 'lead')
        return view === 'lead' && leadView.project() === it.led.id;
    // a folded line stands for its session on screen
    if (it.line)
        return view === 'lines' ? linesView.line() === it.line.id : QUEUE_VIEWS.has(view) && !queue.lineOpen(it.line.id) && it.line.kids.some((k) => k.session === active);
    if (!QUEUE_VIEWS.has(view) || !it.session || it.session !== active)
        return false;
    // the item it was opened from; when that one is gone (answered), every item of the session
    return !selKey || selKey === it.key || !queue.has(selKey);
}
/** ⌘0 / the Agent button: the chat drawer (Feed on), else the agent's terminal (started if needed) */
function openAgent() {
    if (!on('agent'))
        return;
    if (state.feed?.on)
        return toggleDrawer();
    const adv = state.sessions.find((s) => s.kind === 'advisor' && (LIVE.has(s.state) || s.state === 'blocked' || s.state === 'preflight'));
    if (adv) {
        select(adv.id);
    }
    else
        void start('advisor', '', '');
}
// ---- context menu of a session (right click in the queue, or the context-menu key on a focused item)
/** a session's actions (queue row, strip tile, board, the ⋯ in its own header) - F28: one version
 *  everywhere, what does not apply now is disabled with the reason; an icon column, keys only where they exist;
 *  Continue / Stop… and Remove last, red, under a line */
function copyTermDiag(sid) {
    const text = termDiagText(sid, terms.values());
    const show = () => {
        const ta = h('textarea', { class: 'mono', rows: '14', readonly: true });
        ta.value = text;
        modal('Terminal diagnostics', h('p', { class: 'mut small' }, 'The clipboard is not available: select the text and copy it yourself.'), ta, h('div', { class: 'row' }, h('button', { onclick: closeModal }, 'Close')));
        ta.select();
    };
    // written synchronously inside the menu click: Safari allows the clipboard only in a user gesture
    if (navigator.clipboard)
        void navigator.clipboard.writeText(text).then(() => toast('Terminal diagnostics are on the clipboard - paste them to whoever looks into it.'), show);
    else
        show();
}
function openRailMenu(s, x, y, back) {
    popMenu(railEntries(s), x, y, `actions ${s.kind === 'advisor' ? 'Global agent' : s.title}`, back ?? (() => document.querySelector(`.queue [data-sid="${CSS.escape(s.id)}"]`)?.focus()));
}
/** a session's actions: the rail / header ⋯ menu, and the phone ⋯ sheet */
function railEntries(s) {
    const live = LIVE.has(s.state) || s.state === 'stopping';
    const project = s.kind === 'project';
    const inGrid = gridMembers().includes(s.id);
    const order = sessionOrder(state.sessions, railPins, railOrder, laterIds());
    const inList = order.some((x) => x.id === s.id);
    const besideWhy = splitBlock(session(active), s);
    const open = (v) => () => { select(s.id); if (v !== 'term')
        setView(v); };
    const ended = s.state === 'exited' || s.state === 'error' || s.state === 'blocked';
    const switchTo = sshOnly(s.id) ? null : switchTarget(s, on('codex'), remoteAgents(s.id));
    const entries = [
        project ? { label: `New session in ${s.project}…`, icon: 'fi-plus', run: () => newSessionDialog(false, undefined, s.project) } : false,
        { label: 'Open', icon: 'fi-open', keys: '↵', run: open('term'), disabled: s.id === active && !grid && view === 'term' && 'this session is open' },
        on('grid') ? { label: 'Side by side', icon: 'fi-columns', run: () => splitWith(s.id), disabled: besideWhy || false, keys: kbd('⌘\\'),
            title: 'into the grid right after the active session (9.45: nothing in the grid is replaced)' } : false,
        hasTerminal(s) && on('grid') ? { label: inGrid ? 'Remove from grid' : 'Add to grid', icon: inGrid ? 'fi-square-minus' : 'fi-square-plus', run: () => dispatch(inGrid ? { t: 'remove', id: s.id } : { t: 'add', id: s.id }) } : false,
        { group: 'View' },
        !sshOnly(s.id) ? { label: 'Files', icon: 'fi-dir', run: open('files'), disabled: !project && 'only a project session has files' } : false,
        on('http') && !sshOnly(s.id) ? { label: 'HTTP requests', icon: 'fi-http', run: open('http'), disabled: !project && 'only a project session has HTTP requests' } : false,
        !sshOnly(s.id) ? { label: 'Conversation', icon: 'fi-chat', run: open('convo') } : false,
        !sshOnly(s.id) ? { label: 'History', icon: 'fi-history', run: open('history') } : false,
        terms.has(s.id) ? { label: 'Redraw terminal', icon: 'fi-refresh', run: () => { open('term')(); terms.get(s.id)?.redraw(); },
            title: 'Draw the terminal again at this window\'s size and send the size to the session. Use it when the terminal is small after a phone or another window used it, or when it stops taking keys or scrolling.' } : false,
        terms.has(s.id) ? { label: 'Copy terminal diagnostics', icon: 'fi-info', run: () => copyTermDiag(s.id),
            title: 'Copy what the terminals received, sent and dropped (sizes, socket state, timestamps; no terminal content). Use it while a terminal ignores keys or scrolling, then paste it into the report.' } : false,
        !refHost(s.id) && live && s.pid !== null && !s.tty ? { label: attachLabel(state.terminal_app), icon: 'fi-attach', run: () => void openInTerminal(s),
            title: 'piper attach in a new terminal window (Settings > Terminal): that terminal sets the size, Ctrl-] detaches, the session keeps running' } : false,
        project && !refHost(s.id) ? { label: 'Terminal beside this session', icon: 'fi-term', run: () => { select(s.id); newGridShell(); },
            title: 'a login shell on this Mac in the project\'s folder - no sandbox' } : false,
        { group: 'Order' },
        s.kind !== 'advisor' ? { label: railPins.has(s.id) ? 'Unpin' : 'Pin to top', icon: 'fi-pin', run: () => togglePin(s),
            title: 'a pinned session stays on top, even after it ends' } : false,
        inList ? { label: 'Move up', icon: 'fi-up', run: () => moveInRail(s.id, -1), keys: kbd('⌘⇧↑'),
            disabled: moveTarget(order, railPins, s.id, -1) < 0 && 'already at the top (pinned sessions stay on top)' } : false,
        inList ? { label: 'Move down', icon: 'fi-down', run: () => moveInRail(s.id, 1), keys: kbd('⌘⇧↓'),
            disabled: moveTarget(order, railPins, s.id, 1) < 0 && 'already at the bottom (pinned sessions stay on top)' } : false,
        s.kind !== 'prodcheck' && s.kind !== 'lead' && (ACTIVE.has(s.state) || ended) && s.state !== 'stopping' && !sshOnly(s.id) ? (isLater(s.id)
            ? { label: ended ? 'Back to Ended' : 'Back to Running', icon: 'fi-later', run: () => setLater(s, false), title: ended ? 'Back to Ended without resuming the agent' : 'into Running again: ⌘1–9, the rail and Your turn' }
            : { label: 'Set aside for later', icon: 'fi-later', run: () => setLater(s, true),
                title: ended ? 'Move to Later without resuming the agent. Opening it shows Conversation.' : 'Keeps it running but out of the way: off the rail, ⌘1–9, the grid and Your turn, folded under Later in the Overview. Its finished turns and questions wait there quietly; approval cards and permission requests still reach you. A click on it there brings it back.' }) : false,
        ...watchEntries(s),
        leadAskEntry(s),
        s.kind !== 'advisor' ? { label: 'Rename…', icon: 'fi-pen', run: () => renameSession(s) } : false,
        null,
        on('quiet') && s.kind !== 'prodcheck' && !refHost(s.id) && live ? { label: 'Request a quiet window…', icon: 'fi-settings', run: () => openQuiet(s.id, true), title: 'Ask other sessions to pause for heavy work',
            disabled: !localState.quiet && 'Restart Piper after updating it: this running controller has no Quiet window coordinator.' } : false,
        null,
        switchTo ? { label: `Continue with ${agentName(switchTo)}…`, icon: 'fi-fwd', run: () => confirmSwitch(s),
            disabled: movedReason(s) || (!s.claude_session && 'no saved conversation to hand over yet'),
            title: `stops this session and hands its conversation to ${agentName(switchTo)} as a file (9.140)` } : false,
        { label: 'Move to Server…', icon: 'fi-server', run: () => void moveUI.confirm(s), disabled: moveDisabled(s) },
        ended && !sshOnly(s.id) ? { label: continueLabel(s), icon: 'fi-refresh', run: () => void act(s, 'retry'), disabled: movedReason(s), ...(rebuildArmed() ? { title: 'rebuilds the sandbox image first (several minutes)' } : {}) } : false,
        canStop(s) ? { label: 'Stop…', icon: 'fi-square', run: () => confirmStop(s), danger: true } : false,
        canForget(s) ? { label: 'Remove', icon: 'fi-x', run: () => void act(s, 'forget'), title: sshOnly(s.id) ? 'remove the ended session from SSH session records' : 'from the list - transcript and audit stay', danger: true } : false,
    ];
    return entries;
}
/** a click on path:line in `v`'s terminal: Piper's editor - the Files tab (full) or the pane beside; IntelliJ for the
 *  Global agent, which has no Files view */
function openTermFile(v, path, line, full) {
    if (sshOnly(v.id))
        return toast('SSH-only: use the terminal for server files.');
    if (v.kind !== 'project') {
        openInIdea(path.startsWith('/') ? path : `${v.path}/${path}`, line, v.id);
        return;
    }
    if (active !== v.id)
        referenceSession(v.id);
    if (full) {
        setView('files');
    }
    else
        showFilesPane(); // D1: the grid's Files pane, no view switch (9.7 #1)
    files.show(v.project);
    files.open(path, line);
}
/** A reference to a session outside the current grid must actually reveal its terminal. */
function referenceSession(id) {
    select(id);
    if (view === 'term' && grid && !gridIdsShown().includes(id))
        dispatch({ t: 'single' });
}
/** All destinations keep the emitting session's project, even when another grid cell is active. */
function linkTask(task) { void task.catch(e => toast(e instanceof Error ? e.message : String(e))); }
function linkChoices(title, choices) {
    openMenu({ x: Math.max(8, Math.min(window.innerWidth - 320, 360)), y: 120 }, choices, { label: title, search: true, placeholder: title });
}
function chooseTerminalLink(shorter, joined, event, select) {
    const targets = [shorter, joined];
    if (!phoneShell()) {
        const title = shorter.kind === 'url' ? 'Choose link' : 'Choose file';
        openMenu({ x: event.clientX, y: event.clientY + 6 }, targets.map((target, i) => ({
            label: target.kind === 'url' ? target.url : target.path + (target.line ? `:${target.line}` : ''),
            hint: i === 0 ? 'Ends at the line break' : 'Continues on the next line',
            run: () => select(target),
        })), { label: title, search: false });
        return;
    }
    const tail = shorter.kind === 'url' ? shorter.url.lastIndexOf('/', shorter.url.replace(/\/$/, '').length - 1) + 1 : 0;
    const title = shorter.kind === 'url' ? 'Open which link?' : 'Open which target?';
    const prefix = shorter.kind === 'url' ? shorter.url.slice(0, tail) : shorter.path;
    const close = phoneSheet(title, sheetHead(title, prefix), [sheetGroup(targets.map((target, i) => {
            const run = () => { close(); select(target); };
            if (target.kind === 'file')
                return sheetRow(null, target.line ? `Line ${target.line}` : 'Open file', run, target.line ? {} : { meta: 'No line number' });
            const suffix = target.url.slice(tail);
            return sheetRow(null, suffix.length > 20 ? `…${suffix.slice(-19)}` : suffix, run, { meta: i === 0 ? 'Exact link' : 'Extends the link', title: target.url });
        }))]);
}
/** `said`: the text the reference stands in, when it is not the terminal's (a turn of the conversation) */
async function openReference(v, ref, full = false, said = '') {
    if (sshOnly(v.id))
        return toast('SSH-only: use the terminal for server paths and tools.');
    if (ref.kind === 'session') {
        const matches = state.sessions.filter(s => refHost(s.id) === refHost(v.id) && (reference(s.id, 'session').raw === ref.id || reference(s.id, 'session').raw.startsWith(ref.id)));
        if (matches.length === 1)
            referenceSession(matches[0].id);
        else if (matches.length)
            linkChoices('Choose session', matches.map(s => ({ label: s.title, run: () => referenceSession(s.id) })));
        else
            toast('Session not found');
        return;
    }
    if (ref.kind === 'gitlab') {
        // the module and the servers of the session's own computer; off = every number is GitLab's, as without the module
        const own = hostState(v.id) ?? localState, github = moduleOn(own, 'github');
        const server = (github && own.gitlab_host || state.gitlab_host) ?? '';
        const row = github ? session(v.id) ?? v : v; // an open terminal holds the row it was opened with
        // its project's mapping, unless that key names another checkout by now (a worktree: another repository)
        const rows = state.projects.filter(p => p.exists && refHost(p.key) === refHost(row.id) && (row.kind !== 'project'
            || p.key === baseProjectRef(row.project) && (p.key === row.project ? p.path === row.path : !!p.repo && p.repo === row.repo)));
        const scope = sessionScope(row, rows, github ? own.github_hosts ?? [] : null);
        let mentioned = [];
        if (github || !ref.project) {
            try {
                mentioned = mentionedProjects([v.task ?? '', terms.get(v.id)?.text() ?? '', github ? markdownText(said) : ''].join('\n'), server, scope);
            }
            catch { /* no buffer */ }
        }
        const projects = referenceProjects(ref, scope, mentioned).filter(p => onGithub(p) ? github : server);
        const go = (project) => openUrl(referenceUrl(server, project, ref.resource, ref.id), toast, sessionUrl);
        if (projects.length === 1) {
            go(projects[0]);
            return;
        }
        if (!projects.length) {
            toast(`No GitLab project ${github ? 'or GitHub repository ' : ''}is configured for this session`);
            return;
        }
        const choice = (project) => ({ label: project.replace(/^gh:/, ''), run: () => go(project) });
        if (!projects.some(onGithub))
            linkChoices('Choose GitLab project', projects.map(choice));
        else if (projects.every(onGithub))
            linkChoices('Choose GitHub repository', projects.map(choice));
        else
            linkChoices('Choose project', projects.map(project => ({ ...choice(project), hint: onGithub(project) ? 'GitHub' : 'GitLab' })));
        return;
    }
    if (v.kind !== 'project') {
        if (ref.kind === 'file')
            await openOutsideFile(v, ref.path, ref.line, ref.fallback ? () => openReference(v, { kind: 'file', path: ref.fallback, line: ref.line }, full) : undefined);
        else
            toast('This reference needs a project session');
        return;
    }
    if (ref.kind === 'commit') {
        // Verify the hash in this repository before showing the existing history / diff UI.
        await api.gitCommitDetail(v.project, ref.hash);
        referenceSession(v.id);
        openHistory({ toast, modal, closeModal, openFile: openBeside }, v.project, '', { commit: ref.hash });
        return;
    }
    if (ref.kind === 'db') {
        await openDbReference(v, ref.name);
        return;
    }
    if (ref.path.startsWith('~/')) {
        await openOutsideFile(v, ref.path, ref.line);
        return;
    } // the host's home
    const rel = relativeFile(ref.path, v.path);
    if (rel === null) {
        await openOutsideFile(v, ref.path, ref.line);
        return;
    }
    const show = async (path, directory = false) => {
        if (!directory && IMAGE_RE.test(path)) {
            openImageView({ modal: modalOver, closeModal }, { path, context: rawProjectKey(v.project), load: () => rawImage(v.project, path) });
            return;
        }
        referenceSession(v.id);
        if (directory) {
            showFilesPane();
            await files.openDirectory(v.project, path);
        }
        else if (/\.(?:http|rest)$/i.test(path) && on('http')) {
            setView('http');
            await httpPanel.openFile(v.project, path, ref.line);
        }
        else if (/\.(?:pdf|zip|gz|xlsx?|docx?|pptx?)$/i.test(path)) {
            await downloadFile(v.project, path);
            toast(`Downloaded ${path.split('/').pop()}`);
        }
        else {
            openTermFile(v, path, ref.line, full);
            if (ref.diagnostic && on('diag'))
                files.showDiagnostics();
        }
    };
    if (rel === '.') {
        await show(rel, true);
        return;
    }
    const slash = rel.lastIndexOf('/'), parent = slash < 0 ? '.' : rel.slice(0, slash), name = rel.slice(slash + 1);
    try {
        const listing = (await api.list(v.project, parent)).data;
        const entry = listing?.entries.find(e => e.name.normalize('NFC') === name.normalize('NFC'));
        if (entry) {
            await show(parent === '.' ? entry.name : `${parent}/${entry.name}`, entry.type === 'dir');
            return;
        }
    }
    catch (e) {
        if (!(e instanceof ApiError) || e.status !== 404)
            throw e;
    }
    // A human may name a sibling checkout explicitly; an exact path in this checkout still wins.
    const projects = state.projects.filter(p => p.exists && refHost(p.key) === refHost(v.id))
        .map(p => ({ key: reference(p.key, 'project').raw, path: p.path }));
    const siblings = projectFileTargets(rel, projects);
    if (siblings.length === 1) {
        await openOutsideFile(v, siblings[0].path, ref.line);
        return;
    }
    if (siblings.length) {
        linkChoices('Choose project', siblings.map(p => ({ label: p.project, run: () => linkTask(openOutsideFile(v, p.path, ref.line)) })));
        return;
    }
    // A project-relative symlink may target a different checkout or an external document.
    const absolute = `${v.path}/${rel}`;
    const target = (await call('GET', '/api/fs/target?path=' + encodeURIComponent(absolute), undefined, undefined, 0, refHost(v.id))).data;
    if (target && ['file', 'dir'].includes(target.kind) && (target.external || target.project !== reference(v.project, 'project').raw)) {
        await openOutsideFile(v, absolute, ref.line);
        return;
    }
    // The server searches the whole checkout (no listing cap: a nested worktree or a big development/ once hid
    // the file) for a path ending with the reference; `a/.../b` stands for any folders between.
    const found = await fsFind(v.project, rel).then(r => r.data, async (e) => {
        // a remote server older than /api/fs/find: its quick-open listing, as before
        if (!(e instanceof ApiError) || !/unknown fs operation/.test(e.message))
            throw e;
        const files = (await fsIndex(v.project, true)).data;
        return { matches: fileMatches(files?.files ?? [], rel).map(path => ({ path, type: 'file', tracked: false })), truncated: !!files?.truncated };
    });
    const all = found?.matches ?? [];
    // several: the versioned one is meant (copies in development/, build output); else all, versioned first
    const tracked = all.filter(m => m.tracked);
    const matches = tracked.length === 1 ? tracked : [...tracked, ...all.filter(m => !m.tracked)];
    if (matches.length === 1)
        await show(matches[0].path, matches[0].type === 'dir');
    else if (matches.length)
        linkChoices('Choose file', matches.map(m => ({ label: m.path, run: () => linkTask(show(m.path, m.type === 'dir')) })));
    else if (await mainCheckoutFile(v, rel, ref.line))
        return;
    else if (ref.fallback)
        await openReference(v, { kind: 'file', path: ref.fallback, line: ref.line }, full);
    else
        toast(found?.truncated ? `Not found within the search time limit: ${rel}` : `File not found in this project: ${rel}`);
}
/** A worktree session's agent often names a file of the main checkout - development/ is unversioned, so it is
 *  only there. The exact path in the main checkout of the same project, opened like any outside file. */
async function mainCheckoutFile(v, rel, line) {
    const base = baseProjectRef(v.project);
    if (base === v.project)
        return false;
    const main = state.projects.find(p => p.key === base && p.exists);
    if (!main)
        return false;
    const absolute = `${main.path.replace(/\/$/, '')}/${rel}`;
    let target = null;
    try {
        target = (await call('GET', '/api/fs/target?path=' + encodeURIComponent(absolute), undefined, undefined, 0, refHost(v.id))).data;
    }
    catch {
        return false;
    } // refused or unreachable: the usual "not found" follows
    if (!target || !['file', 'dir'].includes(target.kind))
        return false;
    await openOutsideFile(v, absolute, line);
    return true;
}
/** a path outside the session's project: a file of another project opens there; one outside every project
 *  opens in Files' External group beside the shown project - editable, Copy / Move bring it into the project.
 *  v = null: ⌘P Open path without a session (an absolute path, this computer or the shown project's host) */
async function openOutsideFile(v, path, line, fallback) {
    const host = v ? refHost(v.id) : refHost(files.project());
    const absolute = path.startsWith('/') || path.startsWith('~/') ? path : v ? `${v.path}/${path}` : '';
    if (!absolute) {
        toast('Open path: an absolute path (/…) without a session');
        return;
    }
    // the project whose Files shows the External folder: the session's, the one shown, the first one of that computer
    const shown = files.project();
    const home = v?.kind === 'project' ? v.project
        : shown && refHost(shown) === host ? shown : state.projects.find(p => p.exists && refHost(p.key) === host)?.key ?? '';
    const backTo = () => { if (v) {
        referenceSession(v.id);
        setView('term');
    } };
    let target;
    try {
        target = (await call('GET', '/api/fs/target?path=' + encodeURIComponent(absolute), undefined, undefined, 0, host)).data;
    }
    catch (e) {
        // Piper's own state, an agent's home: refused - said in the External group, nothing opens
        if (e instanceof ApiError && e.status === 404 && /^Refused/.test(e.message) && home) {
            if (v)
                referenceSession(v.id);
            setView('files');
            files.show(home);
            files.externalRefused(e.message);
            return;
        }
        throw e;
    }
    if (!target)
        return;
    if (host && target.project)
        target.project = scoped(host, 'project', target.project);
    if (target.kind === 'missing') {
        if (v && absolute.startsWith('/tmp/'))
            await sandboxFile(v.id, absolute, line);
        else if (fallback)
            await fallback(); // a tentative terminal join ("dev" | "elopment/…") tries its right part
        else
            toast(`${absolute} does not exist`);
        return;
    }
    const slash = target.path.lastIndexOf('/');
    const parent = target.path.slice(0, slash) || '/', name = target.path.slice(slash + 1);
    if (target.kind === 'file' && IMAGE_RE.test(target.path)) {
        const file = target.relative ?? target.path, project = target.project;
        openImageView({ modal: modalOver, closeModal }, { path: target.path, context: project ? rawProjectKey(project) : v ? projectShort(v) : parent,
            load: project ? () => rawImage(project, file) : () => rawImage(externalKey(parent, host), name) });
        return;
    }
    if (target.kind !== 'file' && target.kind !== 'dir') {
        toast('Unsupported file type');
        return;
    }
    if (!target.project && !home) {
        toast('Add a project first - a folder outside the projects opens beside one');
        return;
    }
    if (v)
        referenceSession(v.id);
    setView('files');
    if (view !== 'files')
        return;
    const where = target.project ?? home;
    files.show(where);
    if (target.project) {
        if (target.kind === 'dir')
            await files.openDirectory(target.project, target.relative ?? '.');
        else
            files.openFile(target.project, target.relative ?? '', line);
    }
    else if (target.kind === 'dir')
        await files.openExternal(externalKey(target.path, host), '', 0);
    else
        await files.openExternal(externalKey(parent, host), name, line);
    if (v && where !== v.project)
        files.returnToSession(`${projectShort(v)} · ${sessionName(v)}`, backTo);
}
async function openDbReference(v, name, connection = '') {
    if (!on('db')) {
        toast('Enable Databases in Settings → Features');
        return;
    }
    if (!/^[\p{L}_][\p{L}\p{N}_$]*(?:\.[\p{L}_][\p{L}\p{N}_$]*)?$/u.test(name))
        throw new Error('Invalid table reference');
    const connections = ((await dbApi.connections(v.project, v.id)).data?.connections ?? []).filter(c => c.project === v.project);
    const chosen = connection ? connections.find(c => c.name === connection) : connections.length === 1 ? connections[0] : undefined;
    if (!chosen) {
        if (!connections.length) {
            toast('No database connection for this project');
            return;
        }
        if (connection)
            throw new Error('The database connection does not belong to this project');
        linkChoices('Choose database connection', connections.map(c => ({ label: `${c.label || c.name} · ${c.class}`, run: () => linkTask(openDbReference(v, name, c.name)) })));
        return;
    }
    const parts = name.split('.'), table = parts.pop(), specified = parts[0];
    const schemas = specified ? [specified] : (await dbApi.meta(v.project, chosen.name, 'schemas', '', '', v.id)).data?.schemas ?? [];
    if (schemas.length > 32)
        throw new Error('Use schema.table to choose among more than 32 schemas');
    const hits = [];
    // Metadata only; neither terminal text nor a pasted SQL statement is executed.
    for (const schema of schemas) {
        const objects = (await dbApi.meta(v.project, chosen.name, 'objects', schema, '', v.id)).data?.objects ?? [];
        if (objects.some(o => o.name === table))
            hits.push(schema);
    }
    const show = async (schema) => {
        referenceSession(v.id);
        openDbPane(chosen.name);
        const pane = paneShown(DB_HERE) ? dbPane(DB_HERE).view : dbView;
        if (pane === dbView)
            openDb(chosen.name);
        await pane.openReference(v.project, chosen.name, schema, table);
    };
    if (hits.length === 1)
        await show(hits[0]);
    else if (hits.length)
        linkChoices('Choose table schema', hits.map(schema => ({ label: `${schema}.${table}`, run: () => linkTask(show(schema)) })));
    else
        toast(`Table not found: ${name}`);
}
/** Return true for every Piper URL, including unknown routes: never hand them to Chrome. */
function sessionUrl(uri, source = session(active)) {
    if (/^file:\/\//i.test(uri)) {
        try {
            const ref = fileUrlReference(uri);
            if (source)
                linkTask(openReference(source, ref));
        }
        catch {
            toast('Invalid file link');
        }
        return true;
    }
    const url = piperUrl(uri, location.href, window.__PIPER__?.origins, mobilePushClient());
    if (!url)
        return false;
    try {
        const target = piperTarget(url);
        const targetId = linkedSessionRef(target.session, environmentId(url.search), source?.id);
        const owner = targetId ? session(targetId) : source;
        if (target.session && !owner) {
            const host = refHost(targetId);
            if (host && !hosts.get(host)?.snapshot) {
                pendingHostLink = uri;
                return true;
            }
            toast('Session not found');
            return true;
        }
        // Selecting a session normally visits Terminal. A direct view link is one navigation,
        // so do not insert a transient Terminal entry between the source and its destination.
        if (owner && target.view && !target.path && !target.table && !target.commit && viewOn(target.view)) {
            backFromLater(owner.id);
            activate(owner.id);
        }
        else if (owner)
            referenceSession(owner.id);
        if (target.path && owner)
            linkTask(openReference(owner, { kind: 'file', path: target.path, line: target.line }, target.view === 'files'));
        else if (target.table && owner)
            linkTask(openDbReference(owner, target.table, target.connection));
        else if (target.commit && owner)
            linkTask(openReference(owner, { kind: 'commit', hash: target.commit }));
        else if (['term', 'files', 'http', 'db', 'convo', 'review', 'history', 'gitlab', 'prod', 'audit', 'usage', 'timesheet', 'settings', 'setup', 'host', 'quiet', 'notes', 'lines', 'lead', 'tracks'].includes(target.view))
            setView(target.view);
        else if (url.pathname === '/' || target.session) {
            if (owner)
                setView('term');
        }
        else
            toast('This Piper link has no supported destination');
    }
    catch {
        toast('Invalid Piper link');
    }
    return true;
}
// Markdown / GitLab anchors use the same browser policy as terminal URLs. Modified clicks must
// not turn an internal Piper link into a new Chrome window either.
function anchorLink(e) {
    const anchor = e.target?.closest?.('a[href]');
    if (!anchor || anchor.getAttribute('href') === '#' || anchor.hasAttribute('download') || !/^https?:/i.test(anchor.href))
        return;
    if (piperUrl(anchor.href, location.href, window.__PIPER__?.origins, mobilePushClient())) {
        e.preventDefault();
        e.stopImmediatePropagation();
        sessionUrl(anchor.href);
    }
    else if (TERM_FLAGS.hostLinks && !mobilePushClient()) {
        e.preventDefault();
        e.stopImmediatePropagation();
        openUrl(anchor.href, toast, sessionUrl);
    }
}
document.addEventListener('click', anchorLink, true);
document.addEventListener('auxclick', e => { if (e.button === 1)
    anchorLink(e); }, true);
function openInIdea(abs, line, owner = active) {
    if (refHost(owner))
        return toast('This path belongs to the server. Open it through the server workspace.');
    window.location.href = `idea://open?file=${encodeURIComponent(abs)}&line=${line || 1}`;
}
/** F04: a plain click on path:line asks where - Open in Files ↵, Open beside ⇧↵, Open in IDEA,
 *  Copy path; ⌘/Ctrl- and ⇧-click keep their direct ways (Files tab / IntelliJ) */
function pathMenu(e, v, rel, abs, line) {
    const at = line ? `:${line}` : '';
    const proj = !sshOnly(v.id) && v.kind === 'project' && !!rel;
    const sandbox = !sshOnly(v.id) && !rel && abs.startsWith('/tmp/');
    const copy = () => void navigator.clipboard?.writeText((rel || abs) + at).then(() => toast(`Copied ${(rel || abs) + at}`), () => toast('Copy refused by the browser'));
    const back = () => terms.get(v.id)?.focus();
    openMenu({ x: e.clientX, y: e.clientY + 6 }, [
        !proj && !sshOnly(v.id) ? { label: 'Open in Files', keys: '↵', run: () => linkTask(openOutsideFile(v, abs, line)), hint: 'outside projects' } : false,
        proj ? { label: 'Open in Files', keys: '↵', run: () => openTermFile(v, rel, line, true) } : false,
        proj ? { label: 'Open beside', keys: '⇧↵', run: () => openTermFile(v, rel, line, false) } : false,
        sandbox ? { label: 'Open (sandbox file)', run: () => void sandboxFile(v.id, abs, line), title: 'read-only, from the session\'s sandbox' } : false,
        !refHost(v.id) ? { label: 'Open in IDEA', run: () => openInIdea(abs, line, v.id), ...(proj || sandbox ? {} : { title: 'outside the project - only if it is on this Mac' }) } : false,
        ...nativeFileMenu(abs, false, toast, v.project),
        { label: 'Copy path', run: copy },
    ], { label: `${rel || abs}${at}`, className: 'pathmenu', back, search: false, ...(proj ? { shiftEnter: () => openTermFile(v, rel, line, false) } : {}) });
}
/** Phone (board P5b): a terminal path:line as a bottom sheet under the path */
function refSheet(v, ref) {
    const at = `${ref.path}${ref.line ? `:${ref.line}` : ''}`;
    menuSheet([{ group: at },
        { label: 'Open in Files', run: () => linkTask(openReference(v, ref)) },
        { label: 'Copy path', run: () => void navigator.clipboard?.writeText(at).then(() => toast(`Copied ${at}`), () => toast('Copy refused by the browser')) }]);
}
/** a context menu at x/y (W11: the one menu component); `back` gets the focus when it closes */
function popMenu(entries, x, y, label, back) {
    openMenu({ x, y }, entries, { label, ...(back ? { back } : {}) });
}
/** the session's terminal is shown right now (the active one, a grid pane) */
function onScreen(id) {
    if (drawer && session(id)?.kind === 'advisor')
        return true; // 9.14: its answers are in the chat drawer
    if (view !== 'term')
        return false;
    return id === active || (grid && gridIdsShown().includes(id));
}
/** The sessions actually visible in the foreground. */
function viewedSessions() {
    if (document.hidden || !document.hasFocus())
        return [];
    return state.sessions.filter((s) => (drawer && s.kind === 'advisor') ||
        (view === 'convo' && s.id === active) ||
        (view === 'term' && (grid ? gridIdsShown().includes(s.id) : s.id === active)));
}
/** Only a session actually visible in the foreground acknowledges its alerts. */
function dismissViewedNotices() {
    if (notices.dismissSessions(viewedSessions().map((s) => s.id)))
        bellSoon();
}
const seenTold = new Map();
/** The user is here: the finished turns on screen need no push to a phone. */
function tellSeen() {
    for (const s of newlySeen(viewedSessions(), seenTold)) {
        api.sessionSeen(s.id, s.since).catch((e) => { if (!(e instanceof ApiError))
            seenTold.delete(s.id); }); // a lost request: with the next input
    }
}
window.addEventListener('focus', dismissViewedNotices);
document.addEventListener('visibilitychange', dismissViewedNotices);
/** `key`: the queue item it was opened from (its highlight, its confirmation card) */
/** the session becomes the active one (the view stays) */
function activate(id, key = '') {
    const add = !!id && id === addStarted;
    if (add)
        addStarted = '';
    switchWorkspace(id);
    unseen.delete(id);
    gridFocus = ''; // the grid marks the active session's pane again
    if (id !== active && active)
        lastActive = active;
    applyLayout({ t: 'activate', id, add }); // I4: in the grid it stays; a grid of one session + Files / DB follows it (D1); elsewhere alone
    selKey = key;
    active = id;
    if (composer.open())
        composer.sync();
}
function select(id, key = '') {
    backFromLater(id);
    activate(id, key);
    setView('term');
    terms.get(id)?.focus();
}
/** `piper attach <id>` in a new terminal window (Settings > Terminal); elsewhere the command goes to the clipboard */
async function openInTerminal(s) {
    try {
        const r = (await api.openTerminal(s.id)).data;
        if (!r)
            return;
        if (r.ok) {
            toast(`Opened in ${r.terminal ?? 'the terminal'} - Ctrl-] there detaches, ${s.kind === 'advisor' ? 'the Global agent' : 'the session'} keeps running`);
            return;
        }
        const copied = await navigator.clipboard?.writeText(r.command).then(() => true, () => false);
        toast(`${r.error ?? 'Could not open a terminal'} - ${copied ? 'copied' : 'run'}: ${r.command}`);
    }
    catch (e) {
        toast(String(e instanceof Error ? e.message : e));
    }
}
/** N10-D-12: into the terminal view for a terminal layout (Composer, grid, ⌘\\, ⌘O / ⌘D); false = it stayed where it
 *  was (unsaved Settings and the user chose Stay) - the caller switches nothing on (the Composer opened over Settings) */
function toTerm(then) {
    if (view !== 'term')
        setView('term', then); // G-N11-8: "Discard" goes on with what was asked (it landed in the bare terminal)
    return view === 'term';
}
/** then: what to do once the view is v, when unsaved Settings asked first and the user chose Discard (G-N11-8) */
function setView(v, then) {
    if (!viewOn(v))
        return;
    if (v === view) {
        render();
        return;
    }
    if (view === 'settings' && settings.dirty()) { // unsaved Settings: ask before leaving
        modal('Unsaved settings', h('p', {}, 'Settings has unsaved changes. Discard them?'), h('div', { class: 'row' }, button('Stay', closeModal), h('button', { class: 'danger', onclick: () => {
                closeModal();
                settings.discard();
                setView(v);
                if (view === v)
                    then?.();
            } }, 'Discard')));
        return;
    }
    if (view === 'files' && v !== 'files')
        files.flush();
    if (view === 'notes' && v !== 'notes')
        notes.flush(); // 9.41: leaving Files saves a pending edit now
    if (view === 'convo')
        convo.hide();
    if (view === 'host')
        hostView.hide();
    if (view === 'lines' && v !== 'lines')
        linesView.hide();
    if (view === 'lead' && v !== 'lead')
        leadView.hide();
    if (view === 'tracks' && v !== 'tracks')
        tracksView.hide();
    composerDismissed = false;
    if (!viewOn(v))
        return; // a module that is off has no view (a key, an old link)
    // into Files / HTTP: the whole queue folds to the strip while there (the code gets the width) - not stored (W12 #5)
    applyLayout({ t: 'view', to: v });
    view = v;
    const s = session(active);
    if (v === 'files') {
        if (s && s.kind === 'project')
            showFilesOf(s);
        else
            files.show(files.project());
    }
    else if (v === 'http')
        httpPanel.show(s && s.kind === 'project' ? s.project : '');
    else if (v === 'db')
        dbView.show();
    else if (v === 'convo' && s)
        convo.show(s.id);
    else if (v === 'review' && s && s.kind === 'project')
        turnReview.show(gitId(s));
    else if (v === 'history' && s)
        audit.show(s.id);
    else if (v === 'audit')
        audit.show('');
    else if (v === 'gitlab')
        inbox.redraw();
    else if (v === 'prod')
        prod.redraw();
    else if (v === 'usage')
        usage.show();
    else if (v === 'lines')
        linesView.show();
    else if (v === 'lead')
        leadView.show();
    else if (v === 'tracks')
        tracksView.show();
    else if (v === 'timesheet')
        timesheet.show();
    else if (v === 'notes')
        notes.show();
    else if (v === 'settings')
        settings.show();
    else if (v === 'setup')
        setup.open();
    else if (v === 'host')
        hostView.show();
    // D7: the Composer lives under the terminal and Conversation; the one Conversation opened goes with it
    if ((v !== 'term' && v !== 'convo') || (composerAuto && v !== 'convo'))
        composer.toggle(false);
    composerAuto = false;
    if (v === 'files' && s && s.kind === 'project')
        git.prefetch(gitId(s));
    render();
}
// The body (and the xterm elements in it) is created once and never re-parented: a poll
// only swaps the header and the state panel, so a live terminal is not moved or hidden.
const bodyEl = h('div', { class: 'body' });
const viewEl = h('div', { class: 'view hidden' });
let headEl = h('header', { class: 'head' });
// D1: the grid's Files pane lends the Files view's browser (one instance - the Files tab takes it back, they are never
// on screen together)
const filesLabel = h('div', { class: 'tlabel' });
const filesPaneEl = h('div', { class: 'term filespane hidden' }, filesLabel);
// 9.42: the grid's HTTP pane lends the HTTP tab's panel the same way
const httpLabel = h('div', { class: 'tlabel' });
const httpPaneEl = h('div', { class: 'term httppane hidden' }, httpLabel);
const tracksLabel = h('div', { class: 'tlabel' });
const tracksPaneEl = h('div', { class: 'term trackspane hidden' }, tracksLabel);
let httpFor = ''; // the session the HTTP pane followed last
let filesFor = ''; // the session the Files pane followed last (once per switch: a poll must not redraw the tree)
// Files follows the agent into the linked worktree it edits (agent_worktree): per session the target Files
// last showed for it, the sessions whose "Show checkout" the user chose (no worktree is followed again until
// the agent's worktree is gone - subagents in several must not undo it) and the worktree last seen (fsedit re-reads)
const wtFollowed = new Map();
const wtDeclined = new Set();
const wtSeen = new Map();
let wtHintKey = '';
/** Files on a session's target, recorded as the one followed (a later move of its agent starts from here) */
function showFilesOf(s) {
    const t = filesTarget(s);
    wtFollowed.set(s.id, t);
    files.show(t);
}
/** the project Files shows for a project session: its agent's linked worktree, else the session's checkout */
function filesTarget(s) {
    const wt = s.agent_worktree?.project;
    return wt && !wtDeclined.has(s.id) ? wt : s.project;
}
/** the Git panel's id of a project session: `<id>~<worktree>` (piperd's view of the session over that worktree)
 *  while Files shows its agent's worktree - Git and Files show the same tree */
function gitId(s) {
    return worktreeGitId(s.id, s.agent_worktree, filesTarget(s));
}
/** the branch the session's header names: that of the tree its Git panel shows - its agent's worktree's
 *  branch from the status the panel already fetched (the session's own `branch` is the checkout's) */
function shownBranch(s) {
    return headerBranch(s.id, s.branch, s.agent_worktree, gitId(s), (id) => git.branch(id));
}
function branchChip(s) {
    const { branch, tree } = shownBranch(s);
    return branch ? h('span', { class: 'chip dh-branch', 'data-branch': branch, title: tree ? `git branch of the agent's worktree ${tree}` : 'git branch of the working tree' }, fi('branch', 'gi'), showBidi(branch)) : null;
}
/** the Git panel id behind Files' project: its session, else the active session viewing its agent's worktree */
function filesGitId(project) {
    const s = projectSession(project);
    if (s)
        return s.id;
    const a = session(active);
    return a?.kind === 'project' && a.agent_worktree?.project === project ? gitId(a) : '';
}
/** state arrived: the active session's agent moved between its checkout and a worktree - Files goes along
 *  when it still shows the previous target and has no unsaved tab there; the banner follows in any case */
function followAgentWorktree() {
    const s = session(active);
    if (s?.kind === 'project') {
        if (!s.agent_worktree)
            wtDeclined.delete(s.id);
        const next = filesTarget(s);
        const prev = wtFollowed.get(s.id) ?? next;
        // only while Files is on screen: a hidden pane catches up (from prev) when it shows again
        if (view === 'files' || filesPaneShown()) {
            wtFollowed.set(s.id, next);
            const go = worktreeFollow(files.project(), prev, next, s.project, files.dirtyHere());
            if (go)
                files.show(go);
        }
    }
    const key = s?.kind === 'project' ? `${s.id} ${s.agent_worktree?.project ?? ''} ${files.project()}` : '';
    if (key !== wtHintKey) {
        wtHintKey = key;
        files.hintChanged();
    }
}
/** FilesDeps.worktreeHint: the banner above the tree while the active session's agent works in a worktree */
function worktreeHint(project) {
    const s = session(active);
    const wt = s?.kind === 'project' ? s.agent_worktree : undefined;
    if (!s || !wt)
        return null;
    if (project === wt.project) {
        return { text: `The agent's latest edits are in worktree ${wt.name}`, action: 'Show checkout', go: () => {
                wtDeclined.add(s.id);
                wtFollowed.set(s.id, s.project);
                files.show(s.project);
                git.show(gitId(s)); // the Git panel goes along
            } };
    }
    const other = project.startsWith(`${s.project}@`); // another worktree of the checkout (the agent moved on)
    if (project === s.project || other) {
        return { text: other ? `The agent's latest edits are in worktree ${wt.name}` : `The agent's latest edits are in worktree ${wt.name}, not in this checkout`,
            action: 'Open worktree', go: () => {
                wtDeclined.delete(s.id);
                wtFollowed.set(s.id, wt.project);
                files.show(wt.project);
                git.show(gitId(s));
            } };
    }
    return null;
}
let dbHereFor = ''; // the same for the Database pane of the active session's project
let panelEl = null;
const sessionPanels = new Map();
bodyEl.append(viewEl);
/** the one terminal of a session, made when it is first shown */
function sessionTerm(v) {
    const have = terms.get(v.id);
    if (have)
        return have;
    const t = new TermView(v.id, v.path, {
        startupLocked: () => {
            const current = session(v.id);
            return !!current && current.runtime !== 'direct' && ['spawning', 'starting', 'attesting'].includes(current.state);
        },
        onCopyFailed: (message, retry) => toast(message, retry),
        onRefused: (why, retry) => toast(why === 'locked' ? 'The terminal is locked until the isolation check has passed.' : `Input refused: ${why}`, retry),
        onExit: () => undefined,
        onConnection: () => undefined,
        onFile: async (f) => (refHost(v.id) ? '' : checkoutPath(window.__piperNative?.pathFor?.(f) ?? '', v.path)) || dropFile(v.id, f),
        onOutside: (path, line) => (path.startsWith('/tmp/') ? void sandboxFile(v.id, path, line)
            : toast(`${path} is outside the project - ⇧+click opens it in IntelliJ if it is on this Mac.`)),
        onUrl: (uri) => sessionUrl(uri, v),
        onLinkChoice: chooseTerminalLink,
        onReference: (ref, e, chosen) => {
            // session C (board P5b): on the phone a tapped path:line asks first - Open in Files or Copy path, as a sheet;
            // a path without a line (an image, a folder) still opens at once
            if (!chosen && ref.kind === 'file' && ref.line && phoneShell()) {
                refSheet(v, ref);
                return;
            }
            linkTask(openReference(v, ref, e.metaKey || e.ctrlKey));
        },
        onOpenFile: (path, line, full) => openTermFile(v, path, line, full),
        onPathMenu: (e, rel, abs, line) => pathMenu(e, v, rel, abs, line),
        onFocus: () => { if (view === 'term' && grid && active !== v.id)
            makeActive(v.id); },
        onConversation: () => {
            if (active !== v.id)
                select(v.id);
            setView('convo');
        },
    });
    terms.set(v.id, t);
    t.el.dataset.sid = v.id;
    return t;
}
function renderHeader(s) {
    // the Database view is its own full-height workspace (its header line is in its left column)
    const nextHead = view === 'quiet' ? quietView.header() : view === 'db' || view === 'host' || view === 'lines' || view === 'lead' || view === 'tracks' || (view === 'notes' && phoneShell()) ? h('header', { class: 'head hidden' }) : GLOBAL_VIEWS.has(view) ? globalHeader() : s ? header(s) : h('header', { class: 'head hidden' });
    // the same header stays (a poll changed something else): no flicker, the spinner keeps turning
    nextHead.dataset.sid = s?.id ?? '';
    if (nextHead.outerHTML !== headEl.outerHTML) {
        headEl.replaceWith(nextHead);
        headEl = nextHead;
    }
    const backupStrip = document.getElementById('mobile-backup');
    if (backupStrip)
        headEl.after(backupStrip);
}
function renderMain() {
    syncTerminalKeys();
    const s = session(active);
    if (!s && !GLOBAL_VIEWS.has(view))
        view = 'term';
    renderHeader(s);
    bodyEl.classList.toggle('flush', view === 'db');
    if (view !== 'term') {
        const lent = view === 'lines' ? linesView.pane() : '';
        for (const t of terms.values())
            t.el.classList.toggle('hidden', t.id !== lent);
        for (const el of sessionPanels.values())
            el.classList.add('hidden');
        hideGridExtras([]);
        // G-N11-6: the grid's splitters (z-index 3) and Add cell stayed over the view (Database's Add, Settings' sections)
        bodyEl.classList.remove('grid');
        clearGridLayout();
        slotEl.remove();
        files.setNarrow(phoneWidth()); // 9.109: the Files tab at phone width is the narrow pane (tree as an overlay)
        holdEl?.remove();
        holdEl = null;
        panelEl?.remove();
        panelEl = null;
        if (view === 'quiet')
            quietView.update();
        const want = view === 'quiet' ? quietView.el : view === 'files' ? files.el : view === 'http' ? httpPanel.el : view === 'db' ? dbView.el : view === 'convo' ? convo.el : view === 'review' ? turnReview.el : view === 'gitlab' ? gitlabView : view === 'prod' ? prodView
            : view === 'usage' ? usage.el : view === 'lines' ? linesView.el : view === 'lead' ? leadView.el : view === 'tracks' ? tracksView.el : view === 'timesheet' ? timesheet.el : view === 'notes' ? notes.el : view === 'settings' ? settings.el : view === 'setup' ? setup.el : view === 'host' ? hostView.el : audit.el;
        if (viewEl.firstChild !== want && !(view === 'settings' && settings.el.closest('.wk-project-settings'))) {
            clear(viewEl);
            viewEl.append(want);
        }
        viewEl.classList.remove('hidden');
        if (view === 'lines')
            linesView.drawPane();
        if (view === 'files')
            files.resumeHttp();
        else if (view === 'review') { // the agent entered / left its worktree: Review follows it, as Git and Files do
            if (s && s.kind === 'project' && turnReview.shown() !== gitId(s))
                turnReview.show(gitId(s));
            else
                turnReview.sync();
        }
        else if (view === 'http')
            httpPanel.resume();
        convoComposer(s);
        if (view === 'gitlab') {
            inbox.redraw();
        }
        else if (view === 'host') {
            hostView.sync();
        }
        else if (view === 'prod') {
            // setView requests the report. Rendering again must not supersede that request.
            prodOff.classList.toggle('hidden', !!state.prod?.on);
        }
        return;
    }
    viewEl.classList.add('hidden');
    // a session without a terminal (blocked, ended) shows its panel alone
    const pty = (x) => !!x && hasPty(x);
    const visible = (grid ? gridSessions() : [s]).filter(pty);
    const shownIds = grid ? gridIdsShown() : [];
    // the focused pane: a host shell / Database pane the keyboard is in, else the active session
    const focusId = shownIds.includes(gridFocus) && paneKind(gridFocus) !== 'session' ? gridFocus : active;
    for (const v of visible) {
        const t = sessionTerm(v);
        if (t.el.parentElement !== bodyEl) { // new, or back from a line's pane: shown and fitted below
            bodyEl.append(t.el);
            t.el.classList.add('hidden');
        }
        t.mount(bodyEl);
    }
    // Map order is the last time a terminal was shown, not its creation time.
    for (const v of visible) {
        const t = terms.get(v.id);
        terms.delete(v.id);
        terms.set(v.id, t);
    }
    bodyEl.classList.toggle('grid', grid);
    files.setNarrow(grid && shownIds.includes(FILES_PANE));
    for (const t of terms.values()) {
        const show = visible.some((v) => v.id === t.id);
        const was = !t.el.classList.contains('hidden');
        t.el.classList.toggle('hidden', !show);
        t.el.classList.toggle('focused', grid && t.id === focusId);
        if (grid && show) {
            paneLabel(t.label, t.id);
            wireGridFocus(t.el, t.id);
        }
        t.el.querySelector(':scope > .progress')?.remove();
        // Each grid pane owns its transfer strip, independently of the active session.
        const oldMove = t.el.querySelector(':scope > .move-bar');
        const move = grid && show ? moveUI.bar(session(t.id)) : null;
        if (oldMove?.outerHTML !== move?.outerHTML) {
            oldMove?.remove();
            if (move)
                t.label.after(move);
            if (show)
                t.refit();
        }
        if (grid && show) {
            const v = session(t.id);
            if (v && ['preflight', 'preparing', 'spawning', 'starting', 'attesting'].includes(v.state)) {
                const progress = statePanel(v);
                if (progress)
                    t.el.append(progress);
            }
        }
        if (show && !was)
            t.refit();
    }
    // Starting / blocked / ended-without-PTY sessions still occupy their own pane beside Add or a project tool.
    for (const el of sessionPanels.values())
        el.classList.add('hidden');
    if (grid)
        for (const v of gridSessions().filter((x) => !hasPty(x))) {
            let el = sessionPanels.get(v.id);
            if (!el) {
                el = h('div', { class: 'term sessionpane', 'data-sid': v.id, tabindex: '0' }, h('div', { class: 'tlabel' }), h('div', { class: 'sessionstatus' }));
                sessionPanels.set(v.id, el);
            }
            el.classList.remove('hidden');
            el.classList.toggle('focused', v.id === focusId);
            if (el.parentElement !== bodyEl)
                bodyEl.append(el);
            paneLabel(el.firstElementChild, v.id);
            const content = el.lastElementChild;
            const next = statePanel(v) ?? h('p', { class: 'mut' }, 'No terminal yet');
            if (content.firstElementChild?.outerHTML !== next.outerHTML) {
                clear(content);
                content.append(next);
            }
            wireGridFocus(el, v.id);
        }
    // W26: the grid's host-shell, Database and (D1) Files panes (a host shell's terminal is the Host view's, Files the
    // Files view's browser - both lent to the grid)
    for (const id of shownIds) {
        const k = paneKind(id);
        if (k === 'session')
            continue;
        const t = k === 'host' ? hostView.term(id) : null;
        const d = k === 'db' ? dbPane(id) : null;
        const el = t?.el ?? d?.el ?? (k === 'http' ? httpPane() : k === 'tracks' ? tracksPane() : filesPane());
        const was = el.parentElement === bodyEl && !el.classList.contains('hidden');
        if (el.parentElement !== bodyEl)
            bodyEl.append(el);
        if (t)
            t.mount(bodyEl);
        el.classList.remove('hidden');
        if (k === 'files')
            files.resumeHttp();
        else if (k === 'http')
            httpPanel.resume();
        el.classList.toggle('hostpane', k === 'host');
        el.classList.toggle('focused', id === focusId);
        paneLabel(t?.label ?? d?.label ?? (k === 'http' ? httpLabel : k === 'tracks' ? tracksLabel : filesLabel), id);
        wireGridFocus(el, id);
        if (t && !was)
            t.refit();
        // the active session's Database pane follows its project once per switch
        if (d && (!was || (id === DB_HERE && dbHereFor !== active)))
            d.view.show();
        if (id === DB_HERE)
            dbHereFor = active;
    }
    hideGridExtras(shownIds);
    // bodyEl keeps the order of first mount; the grid orders its panes by CSS `order`
    if (grid)
        shownIds.forEach((id, i) => { const el = gridEl(id); if (el)
            el.style.order = String(i); });
    else
        visible.forEach((v, i) => {
            const t = terms.get(v.id);
            if (!t)
                return;
            t.el.style.order = String(i);
        });
    // Polls rebuild Single status panels; retain keyboard ownership only if the old panel had it.
    const panelFocused = !!panelEl?.contains(document.activeElement);
    panelEl?.remove();
    slotEl.remove();
    const previousHoldHost = holdEl?.parentElement;
    holdEl?.remove();
    holdEl = null;
    if (grid) {
        hostView.sync(); // shells closed elsewhere: their terminals go
        syncTerminalKeys();
        const slot = gridSlot(shownIds.length);
        if (slot)
            bodyEl.append(slot);
        gridCells = [...shownIds.map((id) => gridEl(id)).filter((x) => !!x), ...(slot ? [slot] : [])];
        layoutGrid();
        panelEl = gridCells.length ? null : h('div', { class: 'empty' }, h('h1', {}, 'The grid is empty'), h('p', {}, kbd('Nothing to show: no live session, host shell or Database pane. ⌘G turns the grid off.')));
        if (panelEl)
            bodyEl.append(panelEl);
        if (panelFocused)
            focusDetail();
        return;
    }
    clearGridLayout();
    const chooseSessions = !s && !autoSelectSession && state.sessions.some((session) => !session.hidden);
    // Keep the session picker available in an empty workspace even when installation checks have warnings.
    panelEl = !polledOnce ? h('div', { class: 'empty', role: 'status' }, startupFailed ? 'Loading sessions failed. Retrying…' : 'Loading sessions…')
        : s ? statePanel(s) : !chooseSessions && !localMvp() && setup.wanted(state) ? h('div', { class: 'panel setup-panel' }, setup.el) : emptyHub(chooseSessions);
    // the end bar is a strip above the body: inside it (a row beside the file pane) it would be a column
    if (panelEl?.classList.contains('endbar') || panelEl?.classList.contains('statusbars'))
        bodyEl.before(panelEl);
    else if (panelEl)
        bodyEl.append(panelEl);
    // session C (board P5a): on the phone the waiting input is a strip above the key dock, not only in Session info
    if (s?.hold && phoneShell()) {
        holdEl = holdStrip(s);
        const terminal = terms.get(s.id);
        const keys = terminal?.el.querySelector(':scope .thostwrap > .termkeys');
        if (keys) {
            keys.before(holdEl);
            // Make the last prompt line readable on the first frame with Send now.
            if (keys.parentElement !== previousHoldHost)
                terminal?.refit(true);
        }
        else
            bodyEl.after(holdEl);
    }
    if (panelFocused)
        focusDetail();
    syncTerminalKeys();
}
let holdEl = null;
/** Phone (board P5a): the text waiting for an empty prompt, with Send now (the Session info row's action) */
function holdStrip(s) {
    return h('div', { class: 'ph-hold', role: 'status' }, h('span', { class: 'ph-hold-ic', 'aria-hidden': 'true' }, '⌨'), h('span', { class: 'ph-hold-text' }, markBidi(`Waiting: ${s.hold}`)), h('button', { class: 'link', title: 'send the waiting text once the terminal prompt is empty',
        onpointerdown: keepPromptFocus(s.id),
        onclick: () => void api.inputClear(s.id, s.input_run, s.input_hold).catch((e) => toast('Not sent: ' + String(e instanceof Error ? e.message : e))) }, 'Send now'));
}
/** Selection and process state, not retained scrollback or WebSocket lifetime, own mobile input. */
function syncTerminalKeys() {
    const lent = view === 'lines' ? linesView.pane() : '';
    const shown = view === 'term' ? grid ? gridIdsShown() : [active] : lent ? [lent] : [];
    const focus = lent ? lent : grid && shown.includes(gridFocus) ? gridFocus : active;
    for (const [id, term] of terms) {
        const s = session(id);
        term.setInputState(!!s && !s.moved && hasPty(s) && !['exited', 'error', 'stopping', 'blocked'].includes(s.state), shown.includes(id) && id === focus, s ? sessionName(s) : id, shown.includes(id));
    }
    if (view !== 'host')
        for (const shell of hostItems(state)) {
            hostView.term(shell.id, false)?.setInputState?.(shell.alive, shown.includes(shell.id) && shell.id === focus, shell.title, shown.includes(shell.id));
        }
    // A new terminal is mounted after its first header was built. Fill its fixed
    // slot immediately; later headers preserve the same markup on unchanged polls.
    if (view === 'term' && grid)
        for (const id of shown) {
            const tools = gridEl(id)?.querySelector('.pane-tools');
            if (tools && !tools.querySelector('.termkeys-toggle')) {
                const control = paneKind(id) === 'host' ? hostView.term(id, false)?.keysToggle?.() : terms.get(id)?.keysToggle();
                if (control)
                    tools.prepend(control);
            }
        }
    if (view === 'term' && !grid) {
        const slot = headEl.querySelector('.session-keys-slot');
        if (slot && !slot.firstChild) {
            const control = terms.get(active)?.keysToggle();
            if (control)
                slot.append(control);
        }
    }
}
// D7: under Conversation the Composer opens collapsed by itself for a live session (the reply bar it replaced);
// Esc closes it until the next visit, leaving the view takes an auto-opened one along
let composerAuto = false;
let composerDismissed = false;
let hiddenTabs = loadHiddenTabs(); // 9.44: tabs / toggles the user unticked (right-click the session bar)
/** the session takes text now (piperd types it while Claude works too: Claude Code queues it, G5) */
function sendable(s) {
    return !!s && !s.moved && s.pid !== null && s.kind !== 'prodcheck' && ['waiting', 'attention', 'ready', 'working'].includes(s.state);
}
function convoComposer(s) {
    if (view !== 'convo' || !on('composer'))
        return;
    if (sendable(s)) {
        if (!composer.open() && !composerDismissed) {
            composer.toggle(true, { compact: true, focus: false });
            composerAuto = true;
        }
    }
    else if (composerAuto && composer.open()) {
        composer.toggle(false); // the session ended / is not one: nothing to reply to
    }
}
/** Claude Code's own English status lines ("Claude is waiting for your input") say nothing the state does not */
function sessionDetail(s) {
    if (!s.detail || /waiting for your input|needs your permission|^claude /i.test(s.detail))
        return '';
    return s.state === 'attention' || s.state === 'error' || s.state === 'stopping' || s.state === 'exited' ? s.detail : '';
}
function header(s) {
    if (phoneShell() && !grid)
        return phoneHeader(s);
    const live = LIVE.has(s.state) && s.pid !== null;
    const ended = s.state === 'exited' || s.state === 'error' || s.state === 'blocked';
    const card = boardData.get(s.id);
    const issue = card?.issue ?? s.issue ?? null;
    const tab = (v, label, title) => h('button', { class: 'tab' + (view === v ? ' on' : ''), title, 'aria-pressed': String(view === v), onclick: () => setView(v) }, label, v === 'review' && s.review_pending ? h('span', { class: 'chip link tr-tab-new' }, 'NEW') : null);
    // D13: the Global agent is its own kind - no project, so no Files / HTTP (not even disabled).
    // F03 (9.69): what goes beside the terminal is one "Beside ▾" (besideMenu); right-click = which tabs the bar shows
    const proj = s.kind === 'project';
    const shown = (k) => !sshOnly(s.id) && !hiddenTabs.has(k);
    const tabs = h('nav', { class: 'tabs', 'aria-label': 'session view', oncontextmenu: (e) => tabsMenu(e, s) }, tab('term', 'Terminal', 'the session terminal'), shown('convo') ? tab('convo', 'Conversation', 'readable conversation and token usage') : null, proj && shown('review') ? tab('review', 'Review', 'turn changes, line notes and Revert to here') : null, proj && shown('files') ? tab('files', 'Files', kbd('the whole project - files hidden from Claude marked with the eye (⌘P file, ⌘⇧F search)')) : null, proj && httpTabWanted(true, on('http'), view === 'http') && shown('http') ? tab('http', 'HTTP', 'every .http file of the project: run requests on dev / test / prod, results') : null, shown('history') ? tab('history', 'History', 'what happened in this session: prompts, cards, tool calls, exits') : null);
    const tabRow = h('div', { class: 'session-tabs-row' }, tabs, h('span', { class: 'session-keys-slot' }, view === 'term' && !grid ? terms.get(s.id)?.keysToggle() : null));
    const actions = h('div', { class: 'actions' });
    if (!refHost(s.id) && (localState.quiet?.active || quietView.returnable(s.id))) {
        const role = quietBadge(localState.quiet, s.id);
        actions.append(h('button', { class: 'quiet-back', onclick: () => openQuiet(s.id), title: 'Back to Quiet window', 'aria-label': 'Back to Quiet window' }, `${role ? `Quiet · ${role}` : 'Quiet window'} ‹ Back to Quiet window`));
    }
    // F03: Stop is an icon (a square, its word in the tooltip); G1: a start (preflight…spawning) too
    if (canStop(s))
        actions.append(h('button', { class: 'icon dh-stop', title: 'Stop the session', 'aria-label': 'Stop', onclick: () => confirmStop(s) }, h('i', { class: 'fi fi-square', 'aria-hidden': 'true' })));
    if (ended && !sshOnly(s.id) && (grid || s.state !== 'exited')) { // Single has the exit bar; the grid needs header actions
        // N8: a blocked start in Single has its own primary in the body (Approve and start) - one green button (T1)
        actions.append(h('button', { class: s.state === 'blocked' && !grid && approvesInBody(s) ? '' : 'primary', disabled: !!s.moved, title: movedReason(s), onclick: () => void act(s, 'retry') }, continueLabel(s)));
        if (canForget(s))
            actions.append(h('button', { title: 'from the list (transcript and audit stay)', onclick: () => void act(s, 'forget') }, 'Remove'));
    }
    actions.append(h('button', { class: 'icon', title: 'more: attach, grid, host shell, order, rename', 'aria-label': 'more actions', onclick: (e) => {
            const r = e.currentTarget.getBoundingClientRect();
            // the bar redraws on every poll: the focus goes back to the ⋯ that is there when the menu closes.
            // The header is kept while its HTML is unchanged, so read the session now (a move changes no header text).
            openRailMenu(session(s.id) ?? s, r.left - 180, r.bottom + 4, () => document.querySelector('button[aria-label="more actions"]')?.focus());
        } }, h('i', { class: 'fi fi-more', 'aria-hidden': 'true' })));
    const policy = hostState(s.id)?.gui_flags ?? state.gui_flags;
    const att = policy?.attestation === false || s.attest?.skipped ? null : s.attest;
    const iso = att ? h('button', { class: 'chip ' + (att.ok ? 'ok' : 'bad'), title: att.ok ? `isolation verified (${att.checks} checks) - details in the context panel` : 'isolation failed - details in the context panel', onclick: () => revealIsolation() }, att.ok ? '✓ isolated' : '✗ isolation') : null;
    const detail = sessionDetail(s);
    const word = s.state === 'waiting' ? 'waiting for you' : LABEL[s.state] ?? s.state;
    // Session bar: state, full title, branch / isolation / issue, tabs and layout controls.
    const name = s.kind === 'advisor' ? 'Global agent' : headTitle(s);
    return h('header', { class: 'head detail one', 'data-state': s.state }, h('div', { class: 'dh-top' }, h('span', { class: `st ${glyphOf(s.state)}`, role: 'img', 'aria-label': word,
        title: `${word} since ${new Date((s.since || s.created) * 1000).toLocaleString()}` }), h('div', { class: 'title session-identity', title: s.kind === 'advisor' ? 'all projects' : `${name} · ${s.kind === 'workspace' ? 'all projects' : rawProjectKey(s.project)} · ${s.path} · double-click = rename`,
        ondblclick: () => { if (s.kind !== 'advisor')
            renameSession(s); } }, proj ? h('span', { class: 'session-project' }, projectShort(s)) : null, proj ? h('span', { class: 'session-name-sep', 'aria-hidden': 'true' }, '/') : null, h('span', { class: 'session-label' }, name)), h('div', { class: 'dh-chips' }, refHost(s.id) ? h('span', { class: 'chip dh-host', title: 'Session host' }, fi('server'), hostName(s.id)) : null, s.agent === 'codex' ? h('span', { class: 'chip', title: 'the session runs the Codex CLI' }, 'Codex') : null, on('lines') && card?.line ? h('button', { class: 'chip link dh-line', title: `this session works for the line “${card.line.title}” - open the line`, onclick: () => openLine(card.line.id) }, `Line · ${card.line.label}`) : null, issue && on(issueForge(issue)) ? h('a', { class: 'chip link', href: issue.web_url, target: '_blank', rel: 'noopener', title: `${issue.title} - open it in ${forgeLabel(issue)}` }, `${issueRef(issue)} ↗`) : null, branchChip(s), s.tty ? h('span', { class: 'chip', title: 'attached in a native terminal (piper attach): it sets the terminal size; Ctrl-] there detaches' }, '⌨ in a terminal') : null, iso, detail ? h('span', { class: 'chip warn', title: detail }, detail) : null), tabRow, h('span', { class: 'grow' }), on('lines') && card?.line?.strip && !contextShown() ? lineStrip(card.line.strip) : on('workflow') && card?.flow && !contextShown() ? flowStrip(sessionFlow(card.flow, s)) : null, layoutControl(s, live), actions));
}
/** Phone session header (Claude boards 2 / 3, S4): ‹ Sessions, state, name over project · agent · state, ⋯;
 *  Done while typing; then the Terminal · Conversation · Review segment. Everything else is in ⋯ (openSessionSheet). */
const PHONE_PUSHED = { files: 'Files', http: 'HTTP requests', history: 'History' };
function phoneHeader(s) {
    const proj = s.kind === 'project';
    const ended = s.state === 'exited' || s.state === 'error' || s.state === 'blocked';
    const word = s.state === 'waiting' ? 'waiting for you' : LABEL[s.state] ?? s.state;
    const name = s.kind === 'advisor' ? 'Global agent' : headTitle(s);
    const detail = sessionDetail(s);
    const sub = [proj ? projectShort(s) : 'all projects', agentName(s.agent ?? 'claude'), refHost(s.id) ? hostName(s.id) : '', word].filter(Boolean).join(' · ');
    const shown = (k) => !sshOnly(s.id) && !hiddenTabs.has(k);
    const tab = (v, label) => h('button', { class: 'tab' + (view === v ? ' on' : ''), 'aria-pressed': String(view === v), onclick: () => setView(v) }, label, v === 'review' && s.review_pending ? h('span', { class: 'chip link tr-tab-new' }, 'NEW') : null);
    // board 7: a view from ⋯ (Files, HTTP, History) is a screen pushed over the session - ‹ returns to it, no segment
    const pushed = PHONE_PUSHED[view];
    if (pushed)
        return h('header', { class: 'head detail phone-head ph-pushed', 'data-state': s.state }, h('div', { class: 'ph-bar' }, h('button', { class: 'icon ph-back', 'aria-label': `Back to ${name}`, onclick: () => setView('term') }, h('i', { class: 'fi fi-chev-l', 'aria-hidden': 'true' })), h('div', { class: 'ph-id title' }, h('span', { class: 'ph-view' }, pushed), h('span', { class: 'ph-sub session-label', title: name }, name)), h('button', { class: 'icon ph-more', 'aria-label': 'more actions', 'aria-haspopup': 'dialog', onclick: () => openSessionSheet(session(s.id) ?? s) }, h('i', { class: 'fi fi-more', 'aria-hidden': 'true' })), h('button', { class: 'ph-done', onpointerdown: (e) => e.preventDefault(), onclick: () => document.activeElement?.blur?.() }, 'Done')));
    return h('header', { class: 'head detail phone-head', 'data-state': s.state }, h('div', { class: 'ph-bar' }, h('button', { class: 'icon ph-back', 'aria-label': 'Back to Sessions', onclick: () => phoneBack() }, h('i', { class: 'fi fi-chev-l', 'aria-hidden': 'true' })), h('span', { class: `st ${glyphOf(s.state)}`, role: 'img', 'aria-label': word }), h('div', { class: 'ph-id title session-identity' }, h('span', { class: 'session-label' }, name), h('span', { class: 'ph-sub' + (detail ? ' warn' : ''), title: detail || sub }, detail || sub)), ended && s.state !== 'exited' && !sshOnly(s.id)
        ? h('button', { class: 'ph-act' + (s.state === 'blocked' && approvesInBody(s) ? '' : ' primary'), disabled: !!s.moved, title: movedReason(s), onclick: () => void act(s, 'retry') }, continueLabel(s)) : null, h('button', { class: 'icon ph-more', 'aria-label': 'more actions', 'aria-haspopup': 'dialog', onclick: () => openSessionSheet(session(s.id) ?? s) }, h('i', { class: 'fi fi-more', 'aria-hidden': 'true' })), 
    // typing: the keyboard is up - Done puts it away (pointerdown keeps the focus until the click)
    h('button', { class: 'ph-done', onpointerdown: (e) => e.preventDefault(), onclick: () => document.activeElement?.blur?.() }, 'Done')), h('nav', { class: 'tabs ph-seg', 'aria-label': 'session view' }, tab('term', 'Terminal'), shown('convo') ? tab('convo', 'Conversation') : null, proj && shown('review') ? tab('review', 'Review') : null));
}
/** Preserve the project namespace in generated titles, and custom names verbatim. */
function headTitle(s) {
    return s.title;
}
/** F03: one "Beside ▾"
 *  - Files ⌘O, Database ⌘D, HTTP, Host shell, Another session… / Grid ⌘G, Composer ⌘E and the grid's Layout presets;
 *  a dot / the number of panes on it says what is beside now. Then the context panel. */
function layoutControl(s, live) {
    const box = h('div', { class: 'layoutctl' });
    const open = grid && !zoomed() && view === 'term';
    const n = on('grid') ? (open ? gridMembers() : restoreMembers(layoutCtx())).length : 0;
    const bb = h('button', { class: 'beside' + (open ? ' on' : ''), 'aria-haspopup': 'menu', 'aria-expanded': String(!!layoutMenuEl),
        title: kbd(open ? `beside the terminal: ${n} panes in the grid (⌘G single)` : 'put Files, a Database, HTTP, a host shell or another session beside the terminal'),
        onclick: () => (layoutMenuEl ? closeBeside() : besideMenu(bb, s, live)) }, h('i', { class: 'fi fi-grid', 'aria-hidden': 'true' }), 'Beside', open && n > 1 ? h('span', { class: 'bcount' }, String(n)) : null, h('i', { class: 'chev fi fi-chev-d', 'aria-hidden': 'true' }));
    box.append(bb);
    box.append(h('button', { class: 'icon' + (inspector ? ' on' : ''), title: kbd(inspector ? 'hide the context panel (⌘I)' : 'show the context panel (⌘I)'),
        'aria-label': 'context panel', 'aria-pressed': String(inspector), onclick: toggleInspector }, h('i', { class: 'fi fi-panel-right', 'aria-hidden': 'true' })));
    return box;
}
/** 9.44 (a contributor's opt-in, 9.37 removed it; now always on): the tabs / toggles the session bar can hide - key, label,
 *  shortcut, available for `s`. Terminal always stays. */
function tabItems(s) {
    const proj = s.kind === 'project';
    return [['convo', 'Conversation', '', true], ['review', 'Review', '', proj], ['files', 'Files', '', proj], ['http', 'HTTP', '', proj && on('http')],
        ['history', 'History', '', true], ['composer', 'Composer in Beside ▾', '⌘E', on('composer')]]; // F03: the pane toggles are Beside ▾ itself
}
function loadHiddenTabs() {
    try {
        return new Set(JSON.parse(readStore('piper.tabs.hidden') ?? '[]'));
    }
    catch {
        return new Set();
    }
}
function setHiddenTabs(next) {
    hiddenTabs = next;
    writeStore('piper.tabs.hidden', JSON.stringify([...next]));
    render();
}
/** 9.44: right-click the session bar = tick what it shows (IDEA's toolbar menu); kept per browser */
function tabsMenu(e, s) {
    e.preventDefault();
    if (sshOnly(s.id))
        return;
    const flip = (k) => { const n = new Set(hiddenTabs); if (n.has(k))
        n.delete(k);
    else
        n.add(k); setHiddenTabs(n); };
    const item = ([k, label, keys]) => ({ label, keys, on: !hiddenTabs.has(k), run: () => flip(k) });
    const items = tabItems(s).filter(([, , , avail]) => avail);
    popMenu([
        { group: 'Session bar' },
        ...items.filter(([, , keys]) => !keys).map(item), // the views, then the toggles (they have a shortcut)
        null,
        ...items.filter(([, , keys]) => !!keys).map(item),
        null,
        { label: 'Show all', run: () => setHiddenTabs(new Set()), disabled: hiddenTabs.size === 0 ? 'every tab is shown' : false,
            title: kbd('a hidden tab stays reachable from the rail menu, ⌘K and its shortcut') },
    ], e.clientX, e.clientY, 'session bar');
}
/** the context panel is on screen (the workflow strip is there, not in the header). D8: no width threshold - the
 *  panel is a column at every width since N10, the 1100 px check only doubled the strip into the header below it */
function contextShown() {
    return inspector && !GLOBAL_VIEWS.has(view);
}
/** the isolation details live folded in the context panel: open it there */
function revealIsolation() {
    if (phoneShell())
        return openPhoneInfo('iso');
    if (!inspector)
        toggleInspector();
    unfold('iso');
    insp.querySelector('.sec[data-k="iso"]')?.scrollIntoView({ block: 'start', behavior: 'smooth' });
}
const VIEW_TITLE = {
    gitlab: ['GitLab', 'assigned issues, mentions, reviews and your merge requests - Enter on a row = its main action'],
    prod: ['Production', 'the morning check of errors and alerts in production'],
    usage: ['Usage', 'tokens per day and per project (from the transcripts of Piper sessions)'],
    timesheet: ['Timesheet', 'your time by issue and day - an overview only, nothing is sent'],
    settings: ['Settings', 'features, projects, sessions, version control, tools, isolation and Piper’s environment'],
    setup: ['Setup', 'what this machine needs, and which parts of Piper you see'],
    audit: ['Audit', 'security and operations records of piperd (audit.log)'],
    db: ['Database', 'connections, tables and the SQL console - the same connections Claude uses'],
    notes: ['Notes', 'your own files on this Mac · not part of any project or session'],
};
function globalHeader() {
    const [title, sub] = view === 'setup' && state.features && !state.features.onboarded
        ? ['Welcome to Piper', 'a minute to set up, then your first session'] : view === 'gitlab' && inboxName(state.inbox) !== 'GitLab'
        ? [inboxName(state.inbox), on('gitlab') ? 'GitLab and GitHub: assigned issues, mentions, reviews, your MRs and PRs - Enter on a row = its main action'
                : 'assigned issues, mentions, reviews and your pull requests - Enter on a row = its main action']
        : VIEW_TITLE[view] ?? ['', ''];
    return h('header', { class: 'head' }, h('div', { class: 'titles' }, h('div', { class: 'title' }, title), h('div', { class: 'sub' }, sub)), view === 'notes' ? h('button', { class: 'nt-quick', onclick: () => quickNote() }, fi('pen'), 'Quick note', h('kbd', {}, kbd('⌘⇧J'))) : null);
}
function statePanel(s) {
    const move = moveUI.bar(s);
    const status = s.moved ? null : activityPanel(s);
    const warnings = [
        [s.storage_error, 'History not saved', ' · retrying'],
        [s.snapshot_error, 'Snapshot unavailable', ''],
        [s.log_error, 'Terminal log unavailable', ' · retrying'],
        [s.handed_warning, 'No environment files', ''],
    ].filter(([text]) => text);
    if (!warnings.length && !move)
        return status;
    return h('div', { class: 'statusbars' }, ...warnings.map(([text, title, retry]) => h('div', { class: 'endbar', role: 'status' }, h('span', { class: 'dot st-attention', 'aria-hidden': 'true' }), h('span', {}, h('strong', { class: 'warn' }, title), ' · ', warningText(text, title), retry))), move, status);
}
/** The warning's text without the bar's own title in front ("Snapshot unavailable. Check disk..." under the title
 *  Snapshot unavailable reads "Check disk..."), so the bar does not say it twice. */
function warningText(text, title) {
    return text.startsWith(title + '. ') ? text.slice(title.length + 2) : text;
}
function activityPanel(s) {
    if (hostOffline(s.id))
        return h('div', { class: 'endbar server-unavailable', role: 'status' }, h('span', { class: 'mut small' }, 'Server unavailable. Last known state; the agent may still be running.'), h('button', { class: 'link small', onclick: () => void refreshHost(refHost(s.id), remoteChanged) }, 'Try again'));
    if (s.state === 'blocked')
        return blockedPanel(s);
    if (['preflight', 'preparing', 'spawning', 'starting', 'attesting'].includes(s.state)) {
        const p = startupStatus(s);
        return h('section', { class: 'progress', 'aria-label': 'Session startup' }, h('div', { class: 'startup-head' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), h('div', { class: 'startup-heading' }, h('div', { class: 'startup-eyebrow' }, 'SESSION STARTUP'), h('strong', { role: 'status' }, p.title)), h('span', { class: 'startup-clock', 'data-since': String(p.since) }, startupElapsed(p.since) + ' in this step'), cancelStart(s)), h('p', { class: 'startup-hint' }, p.hint), h('ol', { class: 'startup-steps', 'aria-label': 'Startup stages' }, ...p.stages.map((label, i) => h('li', { class: 'step' + (i < p.step ? ' done' : i === p.step ? ' now' : ''),
            ...(i === p.step ? { 'aria-current': 'step' } : {}) }, h('span', { class: 'step-mark', 'aria-hidden': 'true' }, i < p.step ? '✓' : String(i + 1)), label))));
    }
    if (s.state === 'error') {
        const k18 = s.detail.includes('over-mount MISSING');
        return h('div', { class: 'panel bad' }, h('h2', {}, 'Error'), k18 ? h('p', {}, h('strong', {}, 'Docker did not hide the excluded directories (K18). '), 'Docker Desktop 4.90 detaches nested directory mounts shortly after the container starts, so excluded directories such as config/properties would be visible in the sandbox - so Piper did not let the session start. Files hidden via /dev/null work. The fix is on the Docker / hole side (piper/README.md, K18); until then run only projects without directory excludes, or use the Global agent.') : null, h('pre', {}, s.detail));
    }
    if (s.state === 'exited' && s.interrupted) { // 9.141: a restart stopped it, not the user
        const at = new Date(s.interrupted.at * 1000).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
        return h('div', { class: 'endbar interrupted', role: 'status' }, h('span', { class: 'dot st-intr', 'aria-hidden': 'true' }), h('span', {}, h('strong', {}, s.interrupted.cause === 'reboot' ? 'Interrupted by a restart' : 'Interrupted'), ' · ', wasWord(s.interrupted.was), ' · ', at, s.runtime === 'direct' ? ' · process stopped, worktree and conversation kept' : ' · sandbox gone, worktree and conversation kept'), h('span', { class: 'grow' }), h('button', { class: 'primary', disabled: !!s.moved, title: movedReason(s), onclick: () => void act(s, 'retry') }, continueLabel(s)), h('button', { onclick: () => setView('convo') }, 'Conversation'), h('button', { title: 'from the list (transcript and audit stay)', onclick: () => void act(s, 'forget') }, 'Remove'));
    }
    if (s.state === 'exited') {
        return h('div', { class: 'endbar', role: 'status' }, h('span', { class: 'dot st-exited', 'aria-hidden': 'true' }), h('span', {}, h('strong', {}, 'Session ended'), s.runtime === 'direct' ? ' · process ended · ' : ' · sandbox destroyed · ', exitReason(s.rc), s.notice ? ' · ' + kbd(s.notice) : ''), h('span', { class: 'grow' }), h('button', { class: 'primary', disabled: !!s.moved, title: movedReason(s), onclick: () => void act(s, 'retry') }, continueLabel(s)), h('button', { onclick: () => setView('convo') }, 'Conversation'), h('button', { title: 'from the list (transcript and audit stay)', onclick: () => void act(s, 'forget') }, 'Remove'));
    }
    return null;
}
/** G1: the start progress has its own way out - piperd's stop() cancels a start at its next step */
function cancelStart(s) {
    return h('button', { class: 'mini', disabled: s.state === 'stopping', title: 'stop the start (the sandbox, if any, is destroyed)',
        onclick: () => void act(s, 'stop') }, 'Cancel');
}
const KIND_TEXT = {
    'settings-changed': 'changed hole settings - check the diff and approve',
    'settings-new': 'hole settings not approved in Piper yet - review them once and approve',
    'uncovered': 'sensitive files without an exclude - the sandbox would see them',
    'forbidden-key': 'forbidden key in the settings',
    'protected-mounted': 'a mount would expose a protected directory',
    'forbidden-port': 'Piper port in hostGatewayDomains',
    'scan-incomplete': 'scan incomplete (depth/symlinks)',
    'worktree-link-unverified': 'worktree link could not be verified',
    'settings-invalid': 'unreadable settings',
    'settings-legacy': 'a hole 1.x key - hole 2 will not start with it; replace it with network.allow (see the hole migration guide)',
};
/** N8: the blocked panel's own primary is "Approve and start" (only changed hole settings) */
function approvesInBody(s) { return s.blocks.every((b) => b.kind === 'settings-changed'); }
function blockedPanel(s) {
    if (s.runtime === 'direct' && /Strict.*requires.*[Hh]ole/.test(s.detail)) {
        const useHole = h('button', { class: 'primary', onclick: async () => {
                useHole.disabled = true;
                try {
                    await api.act(s.id, 'retry', { runtime: 'hole' });
                    etag = '';
                    await poll();
                }
                catch (e) {
                    toast(e instanceof Error ? e.message : String(e));
                    useHole.disabled = false;
                }
            } }, 'Use Hole runtime');
        return h('div', { class: 'panel blocked' }, h('h2', {}, 'Start blocked'), h('p', {}, 'Direct runtime cannot run under Strict isolation. Strict stays on. Choose the Hole runtime to continue, or review the security level in Settings.'), h('p', { class: 'mut small' }, 'Your task and draft are kept.'), h('div', { class: 'row' }, h('button', { onclick: () => { settings.show('security'); setView('settings'); } }, 'Security settings'), useHole));
    }
    const onlySettings = approvesInBody(s);
    const uncovered = s.blocks.filter((b) => b.kind === 'uncovered');
    const worktree = s.blocks.some((b) => b.kind === 'worktree-link-unverified');
    // group by kind, then by the root the finding belongs to (b.detail for uncovered)
    const groups = new Map();
    // a protected mount first: it is what keeps the start blocked whatever else gets approved
    for (const b of [...s.blocks].sort((x, y) => Number(y.kind === 'protected-mounted') - Number(x.kind === 'protected-mounted'))) {
        const key = blockGroupKey(b);
        groups.set(key, [...(groups.get(key) ?? []), b]);
    }
    const body = h('div', {});
    for (const [key, list] of groups) {
        const [kind, root] = key.split('|');
        const title = `${KIND_TEXT[kind] ?? kind} (${list.length})${root ? ' · ' + root : ''}`;
        const items = h('ul', { class: 'findings' }, ...list.slice(0, 200).map((b) => h('li', {}, h('code', {}, root && b.path.startsWith(root + '/') ? b.path.slice(root.length + 1) : b.path), b.kind === 'settings-changed'
            ? h('pre', { class: 'diff' }, ...(b.diff ?? '').split('\n').map((l) => h('span', {
                class: l.startsWith('+') && !l.startsWith('+++') ? 'add' : l.startsWith('-') && !l.startsWith('---') ? 'del' : '',
            }, l + '\n')))
            : b.detail && b.kind !== 'uncovered' ? h('span', { class: 'mut' }, ' ' + b.detail) : null)));
        body.append(h('details', { open: list.length <= 8 }, h('summary', {}, title), items));
    }
    const fix = async () => {
        try {
            const r = await api.fixExcludes(s.id);
            const d = r.data;
            toast(`Added: ${d?.written.join(', ') || 'nothing'}${d?.skipped.length ? ' · not possible: ' + d.skipped.join('; ') : ''}`);
            etag = '';
        }
        catch (e) {
            toast(String(e instanceof Error ? e.message : e));
        }
    };
    // nothing in this panel unblocks a protected mount: it goes first, loud, and says which mount to change
    const callouts = s.blocks.filter((b) => b.kind === 'protected-mounted').map((b) => {
        const t = protectedText(b);
        return h('div', { class: 'protected-callout' }, h('strong', {}, t.title), h('p', {}, t.what), h('p', {}, t.fix), h('p', { class: 'mut' }, 'Approve, Add excludes and Allow in this project cannot unblock this.'));
    });
    const allow = () => {
        const roots = [...new Set(uncovered.map((b) => b.detail ?? ''))].filter(Boolean);
        modal('Allow in this project', h('p', {}, `The agent will see ${uncovered.length === 1 ? 'this file' : `these ${uncovered.length} files`} in this and every later session of ${roots.join(', ') || 'this project'}. The isolation check accepts them only in those roots, including later sessions; other projects are still checked.`), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', { class: 'danger', onclick: async () => {
                closeModal();
                try {
                    const r = await api.allowUncovered(s.id);
                    toast(`Allowed: ${r.data?.allowed.join(', ') || 'nothing'}`);
                    etag = '';
                }
                catch (e) {
                    toast(String(e instanceof Error ? e.message : e));
                }
            } }, 'Allow')));
    };
    return h('div', { class: 'panel' }, h('h2', {}, 'Start blocked'), ...callouts, worktree ? h('div', { class: 'worktree-callout' }, h('p', {}, 'Git lists a worktree whose link Piper cannot verify. It may be stale (for example after temporary files were removed), moved or damaged. This check also applies in Minimal.'), h('p', {}, 'On the host, in this session’s repository, inspect the worktree records first. This command changes nothing:'), h('pre', {}, 'git worktree prune --dry-run --verbose'), h('p', {}, 'Only after verifying that every listed record is obsolete, run git worktree prune in that repository. If the worktree still exists or was moved, repair its links instead. Do not delete its files to dismiss this warning. Then Retry.'), h('p', { class: 'mut' }, 'Approving settings or adding excludes cannot fix a worktree link.')) : null, h('p', { class: callouts.length ? 'mut' : '' }, onlySettings
        ? 'The hole settings changed since the last approval (or this is the first start). Check the diff and approve.'
        : worktree && s.blocks.every((b) => b.kind === 'worktree-link-unverified')
            ? 'Start is blocked until the worktree links are valid.'
            : 'The preflight found files or settings that would let the sandbox see sensitive content.' + (uncovered.length
                ? ' "Add excludes" writes the missing paths to .hole/settings.json of the project/library (for a library also to .git/info/exclude, so they stay out of commits) and approves its own write; settings you had not approved yet still need your review. "Allow in this project" lets the agent see these files in the listed roots, including later sessions.'
                : callouts.length || worktree ? '' : ' Fix the settings file below, then Retry.')), body, h('div', { class: 'row' }, uncovered.length ? h('button', { onclick: () => void fix() }, `Add excludes (${uncovered.length})`) : null, !callouts.length && uncovered.length ? h('button', { title: 'the files are meant to be visible: accept them in this project only', onclick: allow }, `Allow in this project (${uncovered.length})`) : null, onlySettings ? h('button', { class: 'primary', onclick: () => act(s, 'approve') }, 'Approve and start') : null, worktree ? h('button', { class: 'primary', disabled: !!s.moved, title: movedReason(s), onclick: () => void act(s, 'retry') }, 'Retry') : null));
}
function renderInspector() {
    // a global view (GitLab, Audit, Usage…) is not about one session: the whole width is its
    const off = !(phoneShell() ? phoneInfo : inspector) || GLOBAL_VIEWS.has(view) || !session(active); // no session: no empty column
    document.body.classList.toggle('no-inspector', off);
    // a poll rebuilds the inspector: keep where the user scrolled (folds: fold() and keepOpen() by key, W16)
    const scroll = insp.scrollTop;
    const sameSession = insp.dataset.session === active;
    // the Git panel & co. are the same elements after the rebuild: give the focus (and caret) back
    const focused = sameSession && document.activeElement instanceof HTMLElement && insp.contains(document.activeElement) ? document.activeElement : null;
    const caret = focused instanceof HTMLTextAreaElement || focused instanceof HTMLInputElement ? [focused.selectionStart, focused.selectionEnd] : null;
    insp.dataset.session = active;
    if (!sameSession)
        revealed.clear();
    clear(insp);
    window.queueMicrotask(() => {
        if (focused?.isConnected && document.activeElement !== focused) {
            focused.focus({ preventScroll: true });
            if (caret && caret[0] !== null) {
                try {
                    focused.setSelectionRange(caret[0], caret[1]);
                }
                catch { /* an input type without a caret */ }
            }
        }
        if (!sameSession)
            return;
        insp.scrollTop = scroll;
    });
    const s = session(active);
    if (!s || off)
        return;
    if (phoneShell())
        insp.append(h('header', { class: 'ph-info-head' }, h('div', {}, h('strong', {}, phoneCommit ? 'Commit' : 'Session info'), h('span', {}, phoneCommit && shownBranch(s).branch ? `${sessionName(s)} · ${showBidi(shownBranch(s).branch)}` : sessionName(s))), h('button', { class: 'ph-info-done', onclick: () => closePhoneInfo() }, 'Done')));
    if (sshOnly(s.id)) {
        const info = fold('info', 'Session');
        info.body.append(...serverProps(s), prop('Path', s.path, 'mut tail'));
        info.auto(true);
        insp.append(info.el);
        return;
    }
    const policy = hostState(s.id)?.gui_flags ?? state.gui_flags;
    const att = policy?.attestation === false || s.attest?.skipped ? null : s.attest;
    // 1. what needs you, 2. what you act on (Git, diagnostics, stack), 3. configuration, folded
    const needs = [];
    // 9.118: a waiting card is not repeated here - the card itself, the rail badge and the queue row show it
    if (att && !att.ok)
        needs.push(h('p', { class: 'bad' }, 'Isolation check failed:'), h('ul', { class: 'findings' }, ...att.failures.map((f) => h('li', {}, f))));
    if (policy?.l5_watch !== false && s.watch.length) {
        const finding = (path) => h('li', { class: 'watch-path' }, h('code', { title: path }, path.startsWith(s.path + '/') ? path.slice(s.path.length + 1) : path));
        needs.push(h('p', {}, h('strong', {}, `New sensitive files (L5) · ${s.watch.length}. `), 'They appeared in this session’s mounted project or libraries after the start, so the sandbox sees them uncovered. Stop the session, add excludes and start it again.'), h('ul', { class: 'findings watch-preview' }, ...s.watch.slice(0, 3).map(finding)));
        if (s.watch.length > 3)
            needs.push(keepOpen(h('details', { class: 'watch-more' }, h('summary', {}, `Show ${s.watch.length - 3} more paths`), h('ul', { class: 'findings watch-findings' }, ...s.watch.slice(3).map(finding))), `watch:${s.id}`));
    }
    const detail = sessionDetail(s);
    const attention = s.state === 'attention' && detail && !detail.startsWith('L5:');
    if (attention)
        needs.push(h('p', {}, detail));
    if (needs.length)
        insp.append(h('section', { class: 'alert' }, h('h3', {}, att && !att.ok || attention ? 'Needs you' : 'Isolation warning'), ...needs));
    // every section below is one header line with its state; the body opens when there is something to do
    insp.append(...workSections(s));
    // N10-D-7: only a project session has a checkout - the morning check (prodcheck) neither (git crashed, CI 404)
    if (s.kind === 'project') {
        insp.append(git.el);
        git.show(gitId(s));
        if (on('diag')) {
            insp.append(diag.el);
            diag.show(s.id);
        }
        if (on('stack') && state.stack_up !== false) { // no stack provider answering: no stack to show
            insp.append(stack.el);
            stack.show(s.project);
        }
        if (s.kind === 'project' && on('db')) {
            insp.append(dbSection.el);
            dbSection.show(s.id);
        }
    }
    // W16: three sections of property rows (IntelliJ's Properties) instead of one heap under five sub-headings
    const net = s.network ?? {};
    const bit = (x) => h('span', { class: x.tone, title: x.title }, ' ' + x.text);
    const isoRows = s.kind === 'project' ? unlockProps(s) : [];
    const ownConfig = s.claude_mode === 'none' ? !s.host_codex : s.claude_mode === 'session';
    if (s.runtime !== 'direct' && (att || policy?.attestation !== false || ownConfig || isoRows.length)) {
        const iso = fold('iso', 'Isolation');
        iso.el.classList.add('iso');
        iso.status.append(...isoStatus(att, state.gui_flags?.unlocks_required === false ? undefined : { ...s.unlock, git: !state.gui_flags?.git_hole && !!s.unlock?.git }).map(bit));
        iso.body.append(...[
            att || policy?.attestation !== false ? prop('Isolation check', att ? (att.ok ? `✓ ${att.checks} passed` : `✗ ${att.failures.length} of ${att.checks} failed`) : 'after the sandbox starts', att ? (att.ok ? 'ok' : 'bad') : 'mut', att?.ok ? 'Agent and DinD mounts verified.' : undefined) : null,
            ownConfig ? prop(s.claude_mode === 'none' ? '~/.codex' : '~/.claude', 'own (session)', 'mut') : null,
            ...isoRows,
        ].filter((x) => !!x));
        // a failed attestation or the advisor (no Git panel) shows it open
        iso.auto((!!att && !att.ok) || s.kind === 'advisor');
        insp.append(iso.el);
    }
    if (s.runtime === 'direct') {
        // one section of property rows like a sandboxed session's Isolation, not a loose heading
        const iso = fold('iso', 'Isolation');
        iso.el.classList.add('iso');
        iso.status.append(...directStatus(machineCaption(s.id)).map(bit));
        iso.body.append(prop('Sandbox', 'none - runs directly', 'warn'), h('p', { class: 'mut small' }, 'Native agent permissions apply. This session uses this machine’s login and files; Hole isolation and network filtering are unavailable.'));
        insp.append(iso.el);
    }
    const ns = netStatus(net);
    const nf = fold('net', 'Network');
    nf.status.append(...ns.bits.map(bit));
    // refused requests first (the one thing here you act on); none yet is one row under Access
    const refused = net.denied?.length
        ? [h('div', { class: 'prop-h' }, 'Refused'), ...net.denied.map((d) => {
                const dom = deniedDomain(d);
                return prop(d, '', 'mut', undefined, s.kind === 'project' && dom
                    ? h('button', { class: 'mini', title: `add ${dom} to the project's network.allow`, onclick: () => confirmAllow(s, dom) }, 'Allow…') : null);
            })]
        : [];
    const stopped = ['blocked', 'error', 'exited'].includes(s.state);
    nf.body.append(...[
        ...refused,
        !localMvp() && s.kind === 'project' ? h('div', { class: 'prop-h' }, 'Start options') : null,
        ...(!localMvp() && s.kind === 'project' ? Object.keys(START_OPT_TEXT).map((k) => startOptRow(s, k)) : []),
        !localMvp() && s.kind === 'project' ? h('p', { class: 'faint small' }, stopped ? 'Applies at the next start (Continue).' : 'Change them while the session is stopped, then Continue.') : null,
        h('div', { class: 'prop-h' }, 'Access'),
        // unfiltered by the setting for every session (not this session's start option): where to turn it off
        net.unrestricted && !s.opts?.unrestricted ? prop('Egress filter', 'off', 'warn', 'Network unrestricted (hole -u): the sandbox reaches anywhere, GitLab and internal services included. To turn it off: Settings › Sessions › Sandbox → Unfiltered network.', h('button', { class: 'mini lk', onclick: () => { settings.show('sandbox'); setView('settings'); } }, 'Settings')) : null,
        net.denied?.length ? null : prop('Refused', net.denied ? 'nothing' : 'listed when the session ends', 'mut'),
        net.unrestricted ? null : net.allow?.length
            ? keepOpen(h('details', { class: 'prop-list' }, h('summary', {}, h('span', {}, 'Allowed domains'), h('span', { class: 'mut' }, String(net.allow.length))), h('ul', { class: 'plain mono' }, ...net.allow.map((d) => h('li', {}, d)))), `allow:${s.id}`)
            : prop('Allowed domains', '0', 'mut'),
        net.gateway?.length ? prop('Host gateway', net.gateway.join(', '), 'mut') : null,
        // D13: the Global agent reads the GitLab of every project (sessions.py: the union) - "all projects", not a list
        on('gitlab') ? s.kind === 'advisor' || s.kind === 'workspace' ? prop('GitLab', s.gitlab.length ? `all projects · ${s.gitlab.length}` : 'none', 'mut', s.gitlab.length ? `${s.gitlab.join(', ')} - Piper tools use the host token; approval cards follow Settings › Security.` : 'No project has a GitLab repository.')
            : prop('GitLab', s.gitlab.length ? s.gitlab.join(', ') : 'none', 'mut', s.gitlab.length ? 'Piper tools use the host token; approval cards follow Settings › Security.' : 'No GitLab project (projects.json / origin).') : null,
        on('github') && (s.kind === 'project' || s.github?.length) ? prop('GitHub', s.github?.length ? s.github.join(', ') : 'none', 'mut', s.github?.length ? 'Piper tools use your host gh login; approval cards follow Settings › Security.' : 'No GitHub repository (projects.json / origin).') : null,
        s.gitlab_extra?.length ? prop('Also reads', s.gitlab_extra.join(', '), 'warn', 'allowed on a card, until the session ends; for every session: Settings › GitLab') : null,
    ].filter((x) => !!x));
    nf.auto(ns.open);
    if (s.runtime !== 'direct')
        insp.append(nf.el);
    const info = fold('info', 'Session');
    info.status.append(h('span', { title: s.instance ?? '' }, ' ' + sessionSummary(s.agent, s.instance, s.created))); // F13: words, the container below
    info.body.append(...serverProps(s), prop('Path', s.path, 'mut tail'), prop('Instance', s.instance ?? '—', 'mut'), prop(s.claude_mode === 'none' ? 'Codex session' : 'Claude session', midCut(s.claude_session ?? '—'), 'mut', s.claude_session ?? undefined), ...(s.switched_from ? switchedProps(s.switched_from) : []), prop('Created', new Date(s.created * 1000).toLocaleString(), 'mut'));
    info.auto(!!refHost(s.id));
    insp.append(info.el);
    insp.append(notInUse);
    syncNotInUse();
}
function serverProps(s) {
    const row = hosts.get(refHost(s.id));
    if (!row)
        return [];
    return [prop('Host', row.host.label, 'mut'), prop('SSH', row.host.host, 'mut'), prop('Runs', (row.host.mode === 'ssh' ? 'SSH only' : 'Piper service') + ' · ' + (s.runtime === 'direct' ? 'Direct' : 'Hole'), 'mut'), ...(hostOffline(s.id) ? [prop('Connection', 'Unavailable · last known state', 'mut')] : [])];
}
/** F13 (9.71, board CgvOq): a section of a module that is on but has nothing (Diagnostics no build, Stack none,
 *  Database none - `data-empty`, set by the section itself, also after a later fetch) leaves the panel for one
 *  line at its end: "Not in use: Diagnostics · Stack · Database"; a click brings that one back, opened */
const notInUse = h('p', { class: 'notinuse' });
const revealed = new Set();
function syncNotInUse() {
    const secs = [...insp.querySelectorAll(':scope > .sec')];
    for (const el of secs)
        el.classList.toggle('unused', el.hasAttribute('data-empty') && !revealed.has(el.dataset.k ?? ''));
    const hidden = secs.filter((el) => el.classList.contains('unused'));
    clear(notInUse);
    notInUse.hidden = !hidden.length;
    if (!hidden.length)
        return;
    notInUse.append('Not in use: ', ...hidden.flatMap((el, i) => {
        const k = el.dataset.k ?? '';
        return [i ? ' · ' : '', h('button', { class: 'link', title: 'show the section here', onclick: () => { revealed.add(k); unfold(k); syncNotInUse(); } }, el.querySelector('.sec-t')?.textContent ?? k)];
    }));
}
new MutationObserver(syncNotInUse).observe(insp, { subtree: true, attributes: true, attributeFilter: ['data-empty'] });
/** W23: a session's issue / PR lives on GitHub when its gl is "gh:owner/repo" */
function issueForge(i) {
    return i.gl.startsWith('gh:') ? 'github' : 'gitlab';
}
function forgeLabel(i) {
    return issueForge(i) === 'github' ? 'GitHub' : 'GitLab';
}
/** !12 for a GitLab MR, #12 for an issue and for a GitHub PR */
function issueRef(i) {
    return `${i.type === 'mr' && issueForge(i) === 'gitlab' ? '!' : '#'}${i.iid}`;
}
/** a long id as its ends (4f1c…9a2e); the whole one is the row's tooltip */
function midCut(x) {
    return x.length > 14 ? `${x.slice(0, 4)}…${x.slice(-4)}` : x;
}
/** W16: one property row - label · value · action; the explanation is the label's tooltip */
/** 9.140 (F29): the session whose work this one took over - Open while it is listed - and the worktree it worked in */
function switchedProps(f) {
    const src = session(f.session);
    const out = [prop('Continued from', `${agentName(f.agent)} · ${src?.title ?? f.title ?? f.session}`, 'mut', 'its conversation was handed over as piper-drop/handoff.md; it stays resumable', src ? h('button', { class: 'mini', onclick: () => select(f.session), title: 'open that session' }, 'Open') : null)];
    if (f.worktree)
        out.push(prop('Worktree', f.worktree + (f.branch ? ` · ${f.branch}` : ''), 'mut tail', 'where the previous agent last worked'));
    return out;
}
function prop(label, value, tone, title, action = null) {
    return h('div', { class: 'prop' }, h('span', { class: 'prop-l', title: title ?? label }, label), h('span', { class: 'prop-v ' + tone, title: value }, h('span', {}, value)), action ?? h('span', {}));
}
/** P1: the agent's closing line of its last answer under the workflow - what it says is left, in full; a claim,
 *  not a check. None without a line or while a turn runs (the server clears it then too). */
function closeBox(s) {
    if (typeof s.closable !== 'boolean' || ['working', 'stopping'].includes(s.state))
        return null;
    const why = s.closable ? '' : s.closable_reason ?? '';
    return h('div', { class: 'closebox' + (s.closable ? ' ok' : ''), role: 'status' }, h('div', { class: 'cb-t' }, s.closable ? '✓ Can close' : '◐ Not ready to close'), why ? h('div', { class: 'cb-why' }, why) : null, h('div', { class: 'cb-m' }, 'from the agent’s last answer' + (s.closable_at ? ` · ${agoText(s.closable_at)}` : '')));
}
/** Linked issue, optional workflow, the agent's closing line and waiting input in the context panel. */
function workSections(s) {
    const out = [];
    const card = boardData.get(s.id);
    const issue = card?.issue ?? s.issue ?? null;
    const flow = on('workflow') && card?.flow ? sessionFlow(card.flow, s) : null;
    const ist = card?.istate ?? null;
    const close = closeBox(s);
    const line = on('lines') && card?.line?.strip ? card.line : null; // a line's session: the line's steps, not a second guess
    if (line?.strip) {
        const sec = fold('line', 'Line');
        sec.actions.append(h('button', { class: 'mini', title: `open the line “${line.title}”`, onclick: () => openLine(line.id) }, 'Open'));
        sec.body.append(lineBar(line.strip));
        sec.auto(true);
        out.push(sec.el);
    }
    const withIssue = (issue || (flow && !line)) && on(issue ? issueForge(issue) : 'gitlab');
    if (withIssue) {
        const ref = issue ? `${issue.type === 'mr' ? (issueForge(issue) === 'github' ? 'PR ' : 'MR ') : 'Issue '}${issueRef(issue)}` : 'Workflow';
        const sec = fold('issue', issue ? h('span', { title: issue.title }, ref) : ref);
        if (issue) {
            sec.actions.append(h('button', { class: 'mini', title: `open it in the ${inboxName(state.inbox)} inbox`, onclick: () => openGitlab(issue.key) }, 'Inbox'), h('a', { class: 'mini', href: issue.web_url, target: '_blank', rel: 'noopener', title: `open it in ${forgeLabel(issue)}` }, `${forgeLabel(issue)} ↗`));
            // the header of the detail shows the session title: the issue title only when it says more
            if (!s.title.includes(issue.title))
                sec.body.append(h('p', { class: 'wk-issue' }, issue.title));
        }
        if (flow && !line)
            sec.body.append(flowBar(flow));
        if (close)
            sec.body.append(close);
        if (flow?.draft && !flow.draft.sent) {
            sec.body.append(h('button', { class: 'cdraft', title: flow.draft.path, onclick: () => inbox.openDraft(s.id, issue) }, '✎ Comment draft ready - review and send'));
        }
        // a live session gets the button only at its prompt; an ended one gets piperd's summary
        if (ist?.stale && (!ist.live || ist.prompt))
            sec.body.append(h('p', {}, istateButton(s, ist)));
        sec.auto(true);
        out.push(sec.el);
    }
    if (close && !withIssue) { // no issue section to sit under: a section of its own
        const sec = fold('closing', 'Closing');
        sec.body.append(close);
        sec.auto(true);
        out.push(sec.el);
    }
    if (s.hold) {
        const sec = fold('held-input', 'Waiting input');
        sec.body.append(h('p', { class: 'small' }, `⌨ ${s.hold} `, h('button', {
            class: 'link small', title: 'send the waiting text once the terminal prompt is empty',
            onpointerdown: keepPromptFocus(s.id),
            onclick: () => void api.inputClear(s.id, s.input_run, s.input_hold).catch((e) => toast('Not sent: ' + String(e instanceof Error ? e.message : e))),
        }, 'Send now')));
        sec.auto(true);
        out.push(sec.el);
    }
    return out;
}
// a Git panel id `<session>~<worktree>`: the session over its agent's linked worktree (gitId)
const gitBase = (id) => id.split('~')[0] ?? id;
const gitTree = (id) => id.includes('~') ? id.slice(id.indexOf('~') + 1) : '';
const gitProject = (id) => { const s = session(gitBase(id)); return s ? (gitTree(id) ? `${s.project}@${gitTree(id)}` : s.project) : ''; };
const git = createGitPanel({
    localOnly: localMvp,
    toast, modal, closeModal, modalOver, closeAllModals, phone: () => phoneShell(),
    session: (id) => session(gitBase(id)),
    sessionCreated: (id) => { void poll().then(() => { select(id); setView('term'); }); },
    openSourceFull: (id, path, line) => {
        if (gitBase(id) !== active)
            select(gitBase(id));
        setView('files');
        files.openFile(gitProject(id), path, line);
    },
    conversation: (id, index) => {
        id = gitBase(id);
        if (id !== active)
            lastActive = active;
        active = id;
        view = 'convo';
        convo.show(id, index);
        render();
    },
    projectPath: (id) => { const p = session(gitBase(id))?.path ?? ''; return p && gitTree(id) ? `${p}/.claude/worktrees/${gitTree(id)}` : p; },
    send: (id, text) => sendText(gitBase(id), text),
    openFile: (project, path, line) => openBeside(project, path, line),
    onNotes: () => files.refreshNotes(),
    openSession: (id) => { closeAllModals(); select(id); setView('term'); },
    newSession: (project) => { closeAllModals(); newSessionDialog(false, undefined, project); },
    sharedWith: (id) => {
        if (gitTree(id))
            return []; // the agent's worktree: the panel is the session's own
        const me = session(id);
        return me ? state.sessions.filter((x) => x.id !== id && x.kind === 'project' && x.path === me.path && refHost(x.id) === refHost(me.id) && !x.hidden && LIVE.has(x.state)).map((x) => x.title) : [];
    },
    workingIn: (id) => {
        id = gitBase(id);
        const me = session(id);
        return me ? state.sessions.filter((x) => x.kind === 'project' && x.path === me.path && refHost(x.id) === refHost(me.id) && !x.hidden && x.state === 'working').map((x) => x.title) : [];
    },
    requireReview: () => !!state.gui_flags?.commit_requires_review,
    onStatus: (id) => {
        files.refreshMarks();
        const s = gitTree(id) ? session(gitBase(id)) : undefined; // the worktree's branch arrived: the header names it
        if (s && s.id === active && gitId(s) === id &&
            (document.querySelector('.dh-branch')?.dataset.branch ?? '') !== shownBranch(s).branch)
            render();
    },
    project: gitProject,
    gitlab: (id) => on('gitlab') && (session(gitBase(id))?.gitlab.length ?? 0) > 0,
    ciEnabled: (forge) => on(forge),
    onCi: (project, ci) => {
        const was = ciSeen.get(project);
        const now = ci.pipeline ? `${ci.pipeline.id}:${ci.pipeline.status}` : '';
        ciSeen.set(project, now);
        // a pipeline that turned failed while you watched (not the one already failed at first sight)
        if (was !== undefined && was !== now && ci.pipeline?.status === 'failed' && (!!ci.github || state.gui_flags?.gitlab_notifications !== false)) {
            const s = state.sessions.find((x) => x.project === project && !x.hidden);
            notify(`Pipeline failed: ${project}`, `${ci.branch} · #${ci.pipeline.id}`, s?.id ?? active);
            toast(`Pipeline ${ci.branch} in ${project} failed`);
        }
    },
});
const ciSeen = new Map();
// Review over a Git panel id: the agent's worktree is the session with that tree's path (its turns come from
// piperd's view of it; the checkout's review summary is not the tree's)
const reviewSession = (id) => {
    const s = session(gitBase(id));
    if (!s || !gitTree(id))
        return s;
    const { review_summary: _checkout, ...rest } = s;
    return { ...rest, path: `${s.path}/.claude/worktrees/${gitTree(id)}` };
};
const turnReview = createTurnReview({ toast, modal, closeModal, session: reviewSession, changed: () => { etag = ''; void poll(); files.refreshMarks(); },
    phone: () => phoneShell(),
    sheet: (label, title, sub, groups) => {
        const close = phoneSheet(label, sheetHead(title, sub), groups.map((g) => sheetGroup(g.map((r) => sheetRow(r.on ? h('i', { class: 'fi fi-check', 'aria-hidden': 'true' }) : null, r.label, () => { close(); r.run(); }, { meta: r.meta, danger: r.danger, disabled: r.disabled || undefined })))));
    } });
const diag = createDiag({
    toast, modal, closeModal,
    project: (id) => session(id)?.project ?? '',
    openFile: (project, path, line) => openBeside(project, path, line),
    send: (id, text) => sendText(id, text),
});
const stack = createStack({ toast, modal, closeModal });
const globalStacks = createStackOverview({ toast, modal, closeModal, dashboard: () => window.__PIPER__?.dashboardUrl ?? '',
    anchor: stacksAnchor,
    changed: () => { actSig = ''; renderActbar(); } });
const dbSection = createDbSection({ pending: () => state.pending, open: (connection) => openDb(connection), openPane: (connection) => openDbPane(connection) }); // 9.37: the beside pair needs no grid module
const usage = createUsage();
/** Lead: one project's lead, opened from its row in Led projects */
const leadView = createLead({ on: () => on('lead'), toast, select: (sid) => openSession(sid), hasSession: (sid) => !!session(sid), openLine: (id) => openLine(id),
    openSettings: () => { settings.show('lead'); setView('settings'); }, modal, closeModal, changed: () => { etag = ''; } });
function openLead(project) {
    if (!on('lead')) {
        toast('Lead is switched off (Settings › Features)');
        return;
    }
    leadView.show(project);
    if (view !== 'lead')
        setView('lead');
}
/** the overview's line of leads: the only one opens at once, several are a menu */
function leadsMenu(at) {
    const list = state.lead?.projects ?? [];
    if (list.length === 1)
        return openLead(list[0].project);
    openMenu(at, list.map((p) => ({ label: markBidi(p.project), search: p.project, hint: leadSub(p), run: () => openLead(p.project) })), { label: 'Leads', back: () => at.focus() });
}
const leadFor = (s) => (on('lead') && s.kind === 'project' && !refHost(s.id) && s.origin !== 'line' ? leadOf(state.lead, s.project) : undefined);
/** a session's menu: what the project's lead thinks of it, led or not. You write the question, the answer comes in the lead's view. */
function leadAskEntry(s) {
    const p = leadFor(s);
    return !!p && { label: 'Ask the lead’s opinion…', icon: 'fi-later', run: () => { openLead(p.project); leadView.about(s.id, s.title); }, disabled: p.paused && 'The lead is paused.',
        title: 'the lead reads this session and says what it thinks; the session gets nothing and stays as it is' };
}
/** a session's menu: under its project's lead, or out again. A line's session goes with its line. */
function leadEntry(s) {
    const p = leadFor(s);
    if (!p)
        return false;
    const led = isLed(p, 'session', s.id);
    return { label: led ? 'Take from the lead' : 'Put under the lead', icon: 'fi-later', run: () => void leadView.member(p.project, 'session', s.id, !led),
        title: led ? 'the session goes on; the lead no longer watches it' : 'the lead reads its conversation and recommends the next step; it sends nothing by itself' };
}
const TRACK_USE = {
    tracks: { label: 'Tracks', title: 'its questions wait for you in Tracks until you answer them; nothing steers the session' },
    lead: { label: 'The project’s lead', title: 'the lead reads its conversation and recommends the next step; its new questions no longer go to Tracks' },
    none: { label: 'Neither', title: 'nobody watches it; what it asked before stays in Tracks' },
};
/** a session's menu: who keeps an eye on it, Tracks or the project's lead, never both. Where Tracks is off: the lead's own switch */
function watchEntries(s) {
    const p = on('lead') && s.kind === 'project' ? leadOf(state.lead, s.project) : undefined;
    const t = on('tracks') && s.kind === 'project' && !refHost(s.id) ? localState.tracks : null;
    const choice = trackUses(t, s, p ? isLed(p, 'session', s.id) : null);
    if (!choice)
        return [leadEntry(s)];
    const use = (to) => {
        call('POST', '/api/tracks/use', { id: s.id, use: to }).then(() => { etag = ''; void poll(); }, (e) => toast(`Tracks: ${String(e instanceof Error ? e.message : e)}`));
    };
    if (choice.uses.length === 2) {
        const kept = choice.now === 'tracks';
        return [{ label: 'Keep its questions in Tracks', icon: 'fi-later', on: kept, run: () => use(kept ? 'none' : 'tracks'), title: kept ? TRACK_USE.none.title : TRACK_USE.tracks.title }];
    }
    return [null, { group: 'Who watches it' }, ...choice.uses.map((u) => ({ ...TRACK_USE[u], icon: 'fi-later', on: u === choice.now, run: () => { if (u !== choice.now)
                use(u); } })), null];
}
/** Lines: its view, and the way from a queue row, a session's chip or the inbox to one line */
const linesView = createLines({ projects: () => state.projects, forge: () => ({ any: on('gitlab') || on('github'), github: on('github') }), codex: () => on('codex'), phone: () => phoneShell(),
    defaultRuntime: () => localState.default_runtime ?? 'hole', modalOver,
    startOpt: (k) => ({ label: k === 'docker' ? 'Docker' : START_OPT_TEXT[k].label, hint: START_OPT_TEXT[k].hint, enforced: !!localState.start_opts_enforced?.includes(k) }),
    on: () => on('lines'), toast, select: (sid) => openSession(sid), hasSession: (sid) => !!session(sid), modal, closeModal,
    openSettings: () => { settings.show('lines'); setView('settings'); }, changed: () => { actSig = ''; renderActbar(); },
    running: (sid) => { const s = session(sid); return !!s && canStop(s); }, stopSession: (sid) => { const s = session(sid); if (s)
        confirmStop(s); },
    endSession: async (sid) => { const s = session(sid); if (s && canStop(s))
        await act(s, 'stop'); },
    sessionPane: lendSession, focusSession: (sid) => terms.get(sid)?.focus(),
    freeze: (on) => { for (const t of terms.values())
        t.freeze(on); }, foldIcon: () => icon('panel-close'), pref: { get: (k) => readStore(k), set: writeStore },
    advice: (id) => on('lead') ? adviceFor(state.lead, 'line', id) : undefined,
    phase: (sid) => session(sid)?.state ?? '', leadOn: () => on('lead'), leader: (project) => on('lead') ? leadOf(state.lead, project) : undefined, leadSettings: () => { settings.show('lead'); setView('settings'); },
    led: (project, id) => { const p = on('lead') ? leadOf(state.lead, project) : undefined; return p ? isLed(p, 'line', id) : null; },
    lead: (project, id, yes) => leadView.member(project, 'line', id, yes),
    comment: (issue, text, onSent) => inbox.comment(issue, text, onSent) });
/** a session next to its line: the session view's own terminal, moved there while the line shows it (one terminal, one size) */
function lendSession(sid, into) {
    const v = session(sid);
    if (!v)
        return false;
    if (!hasPty(v)) {
        const next = statePanel(v) ?? h('p', { class: 'mut' }, 'No terminal yet');
        if (into.childElementCount !== 1 || into.firstElementChild?.outerHTML !== next.outerHTML)
            into.replaceChildren(next);
        return true;
    }
    const t = sessionTerm(v);
    const was = t.el.parentElement === into && !t.el.classList.contains('hidden');
    if (into.childElementCount !== 1 || into.firstElementChild !== t.el)
        into.replaceChildren(t.el);
    t.mount(into);
    t.el.classList.remove('hidden', 'focused', 'gcell');
    Object.assign(t.el.style, { left: '', top: '', width: '', height: '' }); // its place in the grid, which sets it again
    if (!was) {
        syncTerminalKeys();
        t.refit();
    }
    return true;
}
function openLine(id) {
    if (!on('lines')) {
        toast('Lines are switched off (Settings › Features)');
        return;
    }
    if (view !== 'lines')
        setView('lines');
    linesView.show(id);
}
function trackSources() {
    const sources = on('tracks') ? [{ host: '', label: 'This computer', online: true, summary: localState.tracks }] : [];
    for (const [host, e] of hosts) {
        if (e.host.mode !== 'service' || (e.snapshot && !moduleOn(e.snapshot, 'tracks')))
            continue;
        sources.push({ host, label: e.host.label, online: e.online, summary: e.snapshot?.tracks });
    }
    return sources;
}
function tracksOf(s) {
    if (s?.kind !== 'project' || s.hidden || sshOnly(s.id))
        return null;
    const owner = refHost(s.id) ? hostState(s.id) : localState;
    return owner && moduleOn(owner, 'tracks') ? owner.tracks : null;
}
function hasTracksPane(s) {
    return s?.kind === 'project' && tracksPaneAllowed(tracksOf(s), rawProjectKey(s.project));
}
const tracksDeps = {
    sources: trackSources, toast, read: readStore, write: writeStore,
    open: (sid) => { select(sid); setView('convo'); },
    status: (st) => ({ word: LABEL[st] ?? st, glyph: glyphOf(st), live: LIVE.has(st) || ['preflight', 'preparing', 'spawning', 'stopping'].includes(st) }),
    openSettings: () => { settings.show('tracks'); setView('settings'); },
    changed: (host) => {
        if (host)
            void refreshHost(host, remoteChanged);
        else {
            etag = '';
            void poll();
        }
    },
};
const tracksView = createTracks(tracksDeps);
const tracksSide = createTracks({ ...tracksDeps, beside: true });
function openTrack(key, how) {
    if (!viewOn('tracks')) {
        toast('Tracks is switched off (Settings › Features)');
        return;
    }
    const open = () => {
        tracksView.show(key);
        if (how)
            void tracksView.settle(key, how);
    };
    if (view !== 'tracks')
        setView('tracks', open);
    if (view === 'tracks')
        open();
}
const hostView = createHostView({
    state: () => state,
    makeTerm: (id, cwd) => new TermView(id, cwd, {
        onRefused: (why) => toast(`Host shell: ${why}`),
        onUrl: (uri) => sessionUrl(uri),
        onLinkChoice: chooseTerminalLink,
        onExit: () => undefined,
        onConnection: () => undefined,
        onFile: () => Promise.reject(new Error('a file goes to a session, not to a host shell')),
    }),
    currentProject: () => { const s = session(active); return s?.kind === 'project' ? s.project : ''; },
    openSettings: () => { settings.show('features'); setView('settings'); },
    toast,
    changed: () => { etag = ''; renderActbar(); },
    grid: {
        has: (id) => gridMembers().includes(id),
        toggle: (id) => {
            if (!on('grid'))
                return;
            const inGrid = gridMembers().includes(id);
            if (!inGrid && gridMembers().length >= GRID_MAX) {
                toast(`The grid has ${GRID_MAX} panes at most`);
                return;
            }
            gridEdit((l) => (inGrid ? l.filter((x) => x !== id) : [...l, id]));
            if (!inGrid)
                toast('In the grid - ⌘G in the terminal view shows it');
        },
    },
});
window.setInterval(() => hostView.closeStale(), 60_000); // D5: an ended shell outside the grid goes after 10 minutes
const notes = createNotes({
    toast: (text, action) => toast(text, action), modal, closeModal,
    quick: (mode, text) => quickNote(mode, text),
    settings: () => { settings.show('notes'); setView('settings'); },
    setDir: (dir) => notesApi.setDir(dir),
    commands: () => commands().filter((c) => !c.label.startsWith('File')),
    phone: () => phoneShell(), // board 07: its own top bar (‹ back to More), one-column list, capture bar, a file as its own screen
    back: () => { dispatch({ t: 'overview', on: true }); openMoreSheet(); },
    menuSheet: (items) => phoneShell() && (menuSheet(items), true),
});
/** ⌘⇧J (module notes): the quick note overlay - a line in the main note or a new file */
function quickNote(mode, text) {
    if (!on('notes'))
        return;
    openQuickNote({
        modal, closeModal, toast: (t, acts) => toast(t, acts),
        status: notes.status, beforeWrite: notes.beforeWrite, written: notes.written,
        openNotes: (name) => { setView('notes'); notes.show(name); },
        setDir: (dir) => notesApi.setDir(dir),
    }, mode, text);
}
const timesheet = createTimesheet({ toast, modal, closeModal, openSettings: (sec) => { settings.show(sec); setView('settings'); } });
const settings = createSettings({ toast, phone: () => phoneShell(), modal: (title, ...content) => {
        // A confirmation from the borrowed editor keeps both it and the launcher underneath.
        (topLayer()?.querySelector('.wk-project-settings') ? modalOver : modal)(title, ...content);
    }, closeModal, openRules: () => inbox.openRules(), openSetup: () => setView('setup'),
    openHttpEnv: () => {
        const s = session(active);
        const p = s?.kind === 'project' ? s.project : '';
        if (p)
            setView('http');
        void httpPanel.openEnvironments(p);
    },
    changed: () => {
        etag = '';
        dbView.settingsChanged();
        for (const pane of new Set([...dbPanes.values(), ...dbHerePanes.values()]))
            pane.view.settingsChanged();
    }, advanced: () => state.features?.preset !== 'basic', features: () => state.features });
const setup = createSetup({
    toast,
    openSettings: (sec) => { settings.show(sec); setView('settings'); },
    changed: () => { etag = ''; },
    features: () => state.features,
    runtime: () => state.default_runtime,
    applied: (f) => {
        state = { ...state, features: f };
        syncFeatures();
        render();
    },
    done: () => {
        setup.dismiss();
        if (view === 'setup')
            setView('term');
        else
            render();
    },
    newSession: () => newSessionDialog(),
    rebuild: () => rebuildState(),
    setRebuild: (on) => setRebuild(on),
    openExtensions: (hint) => { settings.showExtension(hint); setView('settings'); },
    reinstallService: () => reinstallDialog({ toast, modal, closeModal }),
    top: () => offerCard(extDeps),
});
/** 9.54: the pending image rebuild and the title of the start that took it */
function rebuildState() {
    const r = state.image_rebuild;
    const s = r?.session ? session(r.session) : undefined;
    return { pending: !!r?.at, by: s && s.rebuild && ['preflight', 'preparing', 'spawning', 'trust', 'starting', 'attesting'].includes(s.state) ? s.title : '' };
}
/** armed and not yet taken by a start that is still building: the next start takes it (a start during a build does not) */
function rebuildArmed() {
    const r = rebuildState();
    return r.pending && !r.by;
}
async function setRebuild(on) {
    try {
        const r = await api.imageRebuild(on);
        state = { ...state, image_rebuild: r.data?.image_rebuild ?? {} };
        etag = '';
        toast(on ? 'The next session start rebuilds the sandbox image (several minutes)' : 'Image rebuild canceled');
        render();
    }
    catch (e) {
        toast(String(e instanceof Error ? e.message : e));
    }
}
window.addEventListener('beforeunload', (e) => {
    if (settings.dirty() || dbView.hasUnsaved() || [...dbPanes.values(), ...dbHerePanes.values()].some((p) => p.view.hasUnsaved()))
        e.preventDefault();
});
// K2: a project without a session still shows its git state in Files (GET /api/git/status?project=)
const PROJ_GIT_MS = 10000;
const projGit = new Map();
function projectGit(project) {
    let e = projGit.get(project);
    if (!e) {
        e = { at: 0, busy: false, failed: false, marks: new Map(), branch: '' };
        projGit.set(project, e);
    }
    const ent = e;
    if (!ent.busy && Date.now() - ent.at > PROJ_GIT_MS) {
        ent.busy = true;
        void projectGitStatus(project).then((r) => {
            const st = r.data;
            if (!st)
                return;
            const path = state.projects.find((p) => p.key === project)?.path ?? '';
            const marks = new Map();
            for (const f of st.files) {
                const p = st.root && path ? projectRel(f.path, st.root, path) : f.path;
                if (!p.startsWith('/'))
                    marks.set(p, changeMark(f.x + f.y));
            }
            const moved = JSON.stringify([...marks]) !== JSON.stringify([...ent.marks]) || st.branch !== ent.branch;
            ent.marks = marks;
            ent.branch = st.branch;
            ent.failed = false;
            if (moved)
                files.refreshMarks();
        }).catch((e) => {
            if (!(e instanceof ApiError && e.status === 404) && !ent.failed)
                toast(`Git status of ${project}: ${String(e instanceof Error ? e.message : e)}`);
            ent.failed = true;
        })
            .finally(() => { ent.at = Date.now(); ent.busy = false; });
    }
    return ent;
}
const files = createFiles({
    opened: (project, path, line) => {
        navSession = active;
        navFile = { project, path, line };
        navRecord();
    },
    phone: () => phoneShell(),
    menuSheet: (items) => phoneShell() && (menuSheet(items), true),
    notice: (text) => { notices.add(text, 'files'); bellSoon(); },
    nav: (dir) => { if (navOn()) {
        if (dir < 0)
            history.back();
        else
            history.forward();
    } },
    toast, modal, closeModal,
    showFiles: (project) => { setView('files'); files.show(project); },
    projects: () => state.projects,
    projectPath: project => projectSession(project)?.path,
    insert: (text) => insertRef(text),
    sessionOwns: project => session(active)?.project === project,
    // ⌘P Open path: `path:line(:col)`, also without a session (an absolute path)
    openPath: raw => {
        const s = session(active) ?? null;
        if (/^file:\/\//i.test(raw)) {
            if (s)
                sessionUrl(raw, s);
            else
                toast('A file:// link needs a session');
            return;
        }
        const { path, line } = splitPathLine(raw);
        linkTask(openOutsideFile(s, path, line));
    },
    changed: (project) => {
        const g = filesGitId(project);
        return g ? git.changed(g) : new Set(projectGit(project).marks.keys());
    },
    diff: (project, path) => {
        const g = filesGitId(project);
        if (g)
            git.diffOf(g, path);
    },
    addNote: (project, path, line, text, excerpt) => session(active)?.project === project && addNote(project, path, line, text, excerpt),
    notes: (project) => { const g = filesGitId(project); return g ? git.notes(g) : []; },
    send: (project, text) => { const s = projectSession(project); return s ? sendText(s.id, text) : Promise.resolve(false); },
    diagOn: () => on('diag'),
    history: (project, path) => openHistory({ toast, modal, closeModal, openFile: openBeside }, project, path),
    reviewPaths: project => { const g = filesGitId(project); return g ? git.reviewPathsOf(g) : []; },
    reviewLeave: async (project, path, sha, leftOid, leftMode) => { const g = filesGitId(project); if (g)
        await git.viewedOf(g, path, sha, leftOid, leftMode); },
    stageFile: (project, path) => { const g = filesGitId(project); if (g)
        git.stageOf(g, path); },
    reviewTarget: (project, target) => { const g = filesGitId(project); if (g)
        git.actionsOf(g, target);
    else
        toast('Select a project session to collect review actions.'); },
    // saving from the GUI would race a Claude that is editing right now
    working: (project) => state.sessions.some((x) => x.kind === 'project' && (x.project === project || x.agent_worktree?.project === project) && !x.hidden && x.state === 'working'),
    marks: (project) => { const g = filesGitId(project); return g ? git.marks(g) : projectGit(project).marks; },
    turnFiles: (project) => { const s = projectSession(project); return s ? git.pickedTurnFiles(s.id) : null; },
    branch: (project) => { const s = projectSession(project); const g = filesGitId(project); return s ? s.branch || git.branch(s.id) : g ? git.branch(g) : projectGit(project).branch; },
    sessionOf: (project) => projectSession(project)?.id ?? '',
    gitChanged: (project) => { const g = filesGitId(project); if (g)
        git.invalidate(g); },
    commands: () => commands().filter((c) => !c.label.startsWith('File')),
    worktreeHint,
});
document.addEventListener('visibilitychange', () => { if (document.hidden)
    files.flush(); }); // 9.41
document.addEventListener('visibilitychange', () => { if (document.hidden)
    notes.flush(); }); // the Notes editor likewise
let unsentStartDraft = () => false;
window.addEventListener('beforeunload', (e) => {
    if (files.dirty() || notes.dirty() || git.dirty() || unsentStartDraft() || hasHttpEnvDraft())
        e.preventDefault();
});
/** the project's session the file browser works with: the active one when it is of that project, else the first live */
function projectSession(project) {
    const a = session(active);
    if (a?.kind === 'project' && a.project === project && !a.hidden)
        return a;
    return state.sessions.find((x) => x.kind === 'project' && x.project === project && !x.hidden && LIVE.has(x.state))
        ?? state.sessions.find((x) => x.kind === 'project' && x.project === project && !x.hidden);
}
const dbView = createDbView({
    onRegisterProject: () => { settings.show('projects'); setView('settings'); },
    toast, modal, closeModal,
    projects: () => state.projects.filter((p) => p.exists).map((p) => ({ key: p.key, title: p.title || rawProjectKey(p.key) })),
    pending: () => state.pending,
});
/** D1: the grid shows `pane` (Files / the active project's Database) on the Terminal tab */
function paneShown(pane) {
    return grid && view === 'term' && gridIdsShown().includes(pane);
}
function filesPaneShown() {
    return paneShown(FILES_PANE);
}
/** D1: the Files pane next to the active session (a click on a path, ⌘P, back / forward); where the grid cannot
 *  have it (a full grid, no project session) the Files tab; 9.37: also without the grid module (the beside pair) */
function showFilesPane() {
    if (sshOnly(active))
        return;
    if (filesPaneShown())
        return;
    const s = session(active);
    // A phone has no room beside the terminal: two halves of 390 px were both unusable.
    if (s?.kind !== 'project' || phoneWidth() || (grid && !gridMembers().includes(FILES_PANE) && gridMembers().length >= GRID_MAX)) {
        setView('files');
        return;
    }
    dispatch({ t: 'pane', pane: FILES_PANE });
}
/** D8/D1: the context panel's "Open pane" - the project's Database pane next to the session, on `connection` */
function openDbPane(connection) {
    if (!paneShown(DB_HERE))
        dispatch({ t: 'pane', pane: DB_HERE });
    if (paneShown(DB_HERE) && connection)
        dbPane(DB_HERE).view.show(connection);
}
/** D1: the grid's Files pane - the Files view's browser in it, on the active session's project once per switch */
function filesPane() {
    if (files.el.parentElement !== filesPaneEl)
        filesPaneEl.append(files.el);
    const s = session(active);
    if (filesFor !== active) {
        filesFor = active;
        if (s?.kind === 'project' && files.project() !== filesTarget(s))
            showFilesOf(s);
    }
    return filesPaneEl;
}
/** 9.42: the grid's HTTP pane - the HTTP tab's panel in it, on the active session's project once per switch */
function httpPane() {
    if (httpPanel.el.parentElement !== httpPaneEl)
        httpPaneEl.append(httpPanel.el);
    const s = session(active);
    if (httpFor !== active) {
        httpFor = active;
        if (s?.kind === 'project')
            httpPanel.show(s.project);
    }
    return httpPaneEl;
}
function tracksPane() {
    if (tracksSide.el.parentElement !== tracksPaneEl)
        tracksPaneEl.append(tracksSide.el);
    tracksSide.showSession(active);
    return tracksPaneEl;
}
/** the Database view: every connection of every project, tied to no session; `connection` picks one */
function openDb(connection = '') {
    if (view !== 'db')
        setView('db');
    dbView.show(connection);
    render();
}
const httpPanel = createHttpPanel({
    filesLoaded: (project, has) => {
        if (httpFilesOf.get(project)?.has === has)
            return;
        httpFilesOf.set(project, { has });
        render();
    },
    toast, modal, closeModal,
    openFile: (project, path, line) => { setView('files'); files.openFile(project, path, line); },
});
const convo = createConvo({
    toast, modal, closeModal,
    onReference: (id, ref, said) => { const s = session(id); if (s)
        linkTask(openReference(s, ref, false, said)); },
    openFile: (id, path, line) => {
        const s = session(id);
        if (!s)
            return;
        if (path.startsWith('/?')) {
            sessionUrl(path, s);
            return;
        }
        linkTask(openReference(s, { kind: 'file', path, line }));
    },
    resumeConversations: () => showResume(),
    jump: (id, turn) => {
        if (id !== active)
            lastActive = active;
        active = id;
        view = 'convo';
        convo.show(id, turn);
        render();
    },
});
const inbox = createInbox({
    line: (i) => on('lines') && i.type === 'issue' && i.project && linesView.enrolled(i.project)
        ? () => linesView.startDialog({ project: i.project, issue: { key: i.key, gl: i.gl, type: i.type, iid: i.iid, web_url: i.web_url, title: i.title } }) : null,
    notifications: (forge) => forge !== 'gitlab' || state.gui_flags?.gitlab_notifications !== false,
    sessions: () => state.sessions,
    projects: () => state.projects,
    label: (st) => LABEL[st] ?? st,
    select,
    openSession: (id) => {
        etag = '';
        if (session(id))
            select(id);
        else
            pendingSelect = id;
    },
    kick: () => { etag = ''; },
    started: rememberStarted,
    toast: (text, action) => toast(text, action),
    notify,
    modal,
    closeModal,
    editTask: (p) => newSessionDialog(false, p),
    showBoard: () => { if (view !== 'gitlab')
        setView('gitlab'); },
    openSettings: (section) => {
        settings.show(section);
        if (view !== 'settings')
            setView('settings');
    },
    boardVisible: () => view === 'gitlab',
    back: () => focusQueue(),
});
const prod = createProd({
    select,
    openSession: (id) => {
        etag = '';
        if (session(id))
            select(id);
        else
            pendingSelect = id;
    },
    kick: () => { etag = ''; },
    toast: (text) => toast(text),
    notify,
    showBoard: () => { if (view !== 'prod')
        setView('prod'); },
    openSettings: (section, filter) => {
        settings.show(section, filter);
        if (view !== 'settings')
            setView('settings');
    },
});
// 9.14 Feed: in the drawer (⌘0) only its chat with the Global agent; its actions and events are the queue's
const feed = createFeed({
    select,
    openInbox: (key) => openGitlab(key),
    openProd: () => setView('prod'),
    openLine: (id) => openLine(id),
    openTrack,
    decide: async (id, ok, always, sessionAlways) => {
        if (ok && state?.pending.some((p) => p.id === id && (p.kind === 'http_cert_passphrase' || p.kind === 'http_auth_signin'))) {
            openCredentialCard(id);
            return;
        }
        await api.decide(id, ok, always, sessionAlways);
        etag = '';
    },
    reply: (id, text) => sendText(id, text),
    toast: (text) => toast(text),
    shown: () => drawer && !document.hidden,
    back: () => toggleDrawer(false),
    title: (id) => {
        const s = session(id);
        return s ? (s.kind === 'advisor' ? 'Global agent' : s.title) : id;
    },
    chatOnly: true,
    changed: () => queue.render(),
});
// F21: the agent's state is said once - here, "Agent ● ready"
const drawerState = h('span', { class: 'dr-state' });
function drawDrawerState() {
    const st = feed.status();
    drawerState.className = 'dr-state' + (st.live ? ' live' : '');
    drawerState.textContent = markBidi(st.text);
}
// the drawer: over the detail, the queue stays visible and usable beside it
const drawerEl = h('aside', { id: 'drawer', class: 'drawer hidden', role: 'dialog', 'aria-label': 'Global agent chat' }, h('div', { class: 'drawer-head' }, h('h2', {}, 'Agent'), drawerState, h('span', { class: 'grow' }), h('button', { class: 'ghost', title: 'the agent\'s own terminal', onclick: () => {
        const adv = state.sessions.find((s) => s.kind === 'advisor' && LIVE.has(s.state));
        if (!adv)
            return toast('The Global agent is not running');
        toggleDrawer(false);
        select(adv.id);
    } }, 'Terminal'), h('button', { class: 'icon', title: kbd('close (Esc, ⌘0)'), 'aria-label': 'close', onclick: () => toggleDrawer(false) }, fi('x', 'gi'))), feed.el);
document.getElementById('app').append(drawerEl);
document.body.append(zenPill);
const drawerPhone = window.matchMedia('(max-width: 640px)');
drawerPhone.addEventListener('change', syncDrawerAccess);
/** On phones the Agent covers the detail; its hidden controls must leave keyboard navigation. */
function syncDrawerAccess() {
    const covered = drawer && drawerPhone.matches;
    if (!covered)
        main.inert = false; // before the card returns into it, so its focus survives
    placePending(covered);
    const focusCovered = covered && main.contains(document.activeElement);
    main.inert = covered;
    // a phone's Agent tab is a screen: the keyboard comes with a tap into the field, not with the tab
    if (focusCovered) {
        if (phoneShell())
            document.activeElement?.blur();
        else
            feed.focusInput();
    }
}
/** The approval card floats over the Agent too: inside the covered (inert) detail it would be visible but dead to taps,
 *  so it waits beside it in #app and returns when the detail is free. Moved, not rebuilt: a typed passphrase stays. */
function placePending(covered, box = document.getElementById('pending')) {
    const host = covered ? document.getElementById('app') : main;
    if (!box || box.parentElement === host)
        return;
    const focused = box.contains(document.activeElement) ? document.activeElement : null;
    const scroll = box.querySelector('.pscroll')?.scrollTop ?? 0;
    if (covered)
        host.append(box);
    else
        host.insertBefore(box, composer.el);
    const body = box.querySelector('.pscroll');
    if (body)
        body.scrollTop = scroll;
    focused?.focus({ preventScroll: true });
}
function toggleDrawer(on = !drawer) {
    if (on && !state.feed?.on)
        return openAgent();
    dispatch({ t: 'agent', on }); // I7: the right column; closing gives it back to what was there
}
/** the drawer's DOM follows `drawer` (after a dispatch) */
function drawDrawer(focus) {
    syncDrawerAccess();
    if (drawerEl.classList.contains('hidden') === !drawer)
        return;
    drawerEl.classList.toggle('hidden', !drawer);
    document.body.classList.toggle('drawer-open', drawer); // the floating confirmations move beside it
    renderActbar();
    if (drawer) {
        feed.show(false);
        drawDrawerState();
    }
    if (!focus)
        return;
    if (drawer) {
        if (!phoneShell())
            window.requestAnimationFrame(() => feed.focusInput());
    }
    else
        focusDetail();
}
// GitLab and Production: the full views of the queue's filters (and of its New items)
const prodOff = h('p', { class: 'mut view-off hidden' }, 'The production check is off: map a project to its observability project first. ', h('button', { class: 'link', onclick: () => { settings.show('prodcheck'); setView('settings'); } }, 'Settings → Production'));
const gitlabView = h('div', { class: 'board gl-view' }, inbox.el);
const prodView = h('div', { class: 'board prod-view' }, prodOff, prod.el);
const quietView = createQuiet({
    changed: render,
    state: () => localState.quiet,
    sessions: () => localState.sessions,
    seen: () => readStore('piper.quiet.seen') === '1',
    markSeen: () => writeStore('piper.quiet.seen', '1'),
    act: async (body) => { await call('POST', '/api/quiet', body); await poll(); },
    open: (sid) => { select(sid); setView('term'); },
    close: () => setView('term'),
    confirm: (title, text, run, label = 'Confirm and release') => modal(title, h('p', {}, text), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', { class: 'primary', onclick: () => { closeModal(); run(); } }, label))),
    error: toast,
    outdated: () => !!window.__PIPER__?.guiBuild && !!localState.gui_build && window.__PIPER__.guiBuild !== localState.gui_build,
    reload: () => window.location.reload(),
});
function openQuiet(sid = '', fresh = false) {
    quietView.open(sid || localState.quiet?.active?.owner || active, fresh);
    setView('quiet');
}
const queue = createQueue({
    previewsChanged: boardSoon,
    quiet: () => on('quiet') || localState.quiet?.active ? quietView.banner(sid => openQuiet(sid), view === 'quiet') : null,
    dangerOf: (id) => { const p = state.pending.find((x) => x.id === id); return p ? dangerLabel(p) : ''; },
    fold: () => toggleStrip(),
    foldIcon: () => icon('panel-close'),
    extra: () => limits.el,
    input: () => ({
        sessions: state.sessions.map(s => ({ ...s, quiet: quietBadge(refHost(s.id) ? hostState(s.id)?.quiet : localState.quiet, reference(s.id, 'session').raw) })),
        actions: state.queue?.actions ?? [],
        events: state.feed?.on ? feed.data().events ?? [] : [],
        seen: state.feed?.on ? feed.data().seen ?? 0 : 0,
        board: boardData,
        unseen,
        pins: railPins,
        order: railOrder,
        later: laterIds(),
        label: (st) => LABEL[st] ?? st,
        gone: state.pending_gone ?? [],
        lead: on('lead') ? state.lead ?? null : null,
        lines: on('lines') ? localState.lines?.items ?? [] : [],
    }),
    feedOn: () => !!state.feed?.on,
    legacy: () => !state.queue && state.sessions.length > 0,
    dismissed: () => state.queue?.dismissed ?? 0,
    selected: isSelected,
    open: openItem,
    track: openTrack,
    canReply: (sid) => { const s = session(sid); return !!s && s.pid !== null && ['waiting', 'attention', 'ready', 'working'].includes(s.state); },
    numberOf: (sid) => sessionIds().indexOf(sid),
    workspaceOf: (sid) => workspaceOfSession(sid),
    toWorkspace: (slot) => { void chooseWindowWorkspace(slot); },
    orderIds: () => sessionIds(),
    reply: (sid) => replyTo(sid),
    decide: async (id, ok, always, sessionAlways) => {
        try {
            await api.decide(id, ok, always, sessionAlways);
        }
        catch (e) {
            if (decidedElsewhere(e))
                return; // answered meanwhile: no error, the row goes with the next poll
            toast('Not decided: ' + String(e instanceof Error ? e.message : e));
            throw e;
        }
        finally {
            etag = '';
        }
    },
    restoreTrash: async (project, entries) => {
        const done = [];
        const failed = [];
        for (const t of entries) { // one at a time: each is its own guarded write, a refusal names its reason
            try {
                await api.fsRestore(project, t.id, true);
                done.push(t.path);
            }
            catch (e) {
                failed.push({ path: t.path, error: String(e instanceof Error ? e.message : e) });
            }
        }
        etag = ''; // the row shrinks or goes with the next poll
        toast(restoreToast(done, failed));
    },
    dismiss: (it) => {
        const a = it.action;
        if (!a)
            return;
        if (state.feed?.on || allowedFailed(a) || isTrackSearch(a)) {
            void feedApi.dismiss(a.key).then(() => { etag = ''; if (state.feed?.on)
                feed.reload(); }).catch((e) => toast(String(e instanceof Error ? e.message : e)));
        }
        else if (a.source === 'gitlab') {
            void api.inboxSeen([a.subject.key]).then(() => { etag = ''; }).catch((e) => toast(String(e instanceof Error ? e.message : e)));
        }
        else
            toast('Dismissing needs the Feed (Settings → Feed); a session item goes when it is answered');
    },
    undismiss: () => void feedApi.undismiss().then((r) => { etag = ''; feed.reload(); toast(`Restored: ${r.data?.restored ?? 0}`); })
        .catch((e) => toast(String(e instanceof Error ? e.message : e))),
    muted: () => {
        const m = state.feed?.on ? feed.data().muted ?? {} : {};
        const now = Date.now() / 1000;
        return Object.entries(m).filter(([, until]) => until > now).map(([key]) => ({ key, label: session(key)?.title ?? key }));
    },
    unmute: (keys) => void Promise.all(keys.map((k) => feedApi.mute(k, 0))).then(() => { etag = ''; feed.reload(); })
        .catch((e) => toast(String(e instanceof Error ? e.message : e))),
    mute: (it) => {
        const subj = it.action?.subject;
        if (!subj)
            return;
        void feedApi.mute(subj.key, 60).then(() => { etag = ''; feed.reload(); toast(`${subj.label || subj.key}: muted in the queue for an hour`); })
            .catch((e) => toast(String(e instanceof Error ? e.message : e)));
    },
    handOver: (subj) => {
        toggleDrawer(true);
        feed.handOver(subj);
    },
    // D8 (R14): Continue / Retry does what it says - resume or start again, no dialog; Find & resume… has the dialog
    continueSession: (sid) => { const s = session(sid); if (s)
        void act(s, 'retry'); },
    restoreInterrupted: () => restoreInterrupted(),
    dismissInterrupted: () => void call('POST', '/api/interrupted', { dismiss: 'all' }).then(() => { etag = ''; })
        .catch((e) => toast(String(e instanceof Error ? e.message : e))),
    rebuildPending: () => rebuildArmed(),
    resumeConversations: (sid) => showResume(sid),
    openLeads: leadsMenu,
    forget: (sid) => { const s = session(sid); if (s)
        void act(s, 'forget'); },
    menu: (sid, x, y) => { const s = session(sid); if (s)
        openRailMenu(s, x, y); },
    saveOrder: (ids) => saveRailOrder(ids),
    newSession: () => newSessionDialog(),
    palette: () => palette(),
    back: () => focusDetail(),
    shortcuts: () => shortcuts(),
    openSettings: (sec) => { settings.show(sec); setView('settings'); },
    markSeen: (ts) => void feedApi.seen(ts).then(() => { etag = ''; }).catch(() => undefined),
});
document.getElementById('queue').replaceWith(queue.el);
queue.el.id = 'queue';
queue.el.after(qsplit);
document.body.append(qpeek);
/** GET /api/board: the queue's second lines, the detail's header and context (every 5 s, not hidden) */
const boardByHost = new Map();
let boardSig = '';
let boardGitSig = '';
let boardBusy = false;
let boardAgain = false;
let boardFailures = 0;
function boardGitSessions() {
    const queueIds = queueShown() && !stripOn() ? queue.previewSessions()
        : queueShown() ? sessionOrder(state.sessions, railPins, railOrder, laterIds()).map(s => s.id) : [];
    return [...new Set([...queueIds, active, ...(grid && view === 'term' ? gridIdsShown() : [])])]
        .filter(sid => sid && session(sid)).sort();
}
async function loadBoard() {
    if (!token() || document.hidden || !QUEUE_VIEWS.has(view))
        return;
    if (boardBusy) {
        boardAgain = true;
        return;
    }
    boardBusy = true;
    try {
        const targets = ['', ...[...hosts.values()].filter(h => h.host.mode === 'service').map(h => h.host.id)];
        for (const id of boardByHost.keys())
            if (!targets.includes(id))
                boardByHost.delete(id);
        const ids = boardGitSessions();
        boardGitSig = JSON.stringify(ids);
        const shown = ids.map(sid => reference(sid, 'session'));
        const results = await Promise.allSettled(targets.filter(id => !id || hosts.get(id)?.online).map(async (id) => {
            const gitSessions = shown.filter(ref => ref.host === id).map(ref => ref.raw);
            const r = await api.board(id, gitSessions);
            if (!id || hosts.has(id))
                boardByHost.set(id, r.data?.cards ?? []);
        }));
        if (results.length && results.every(r => r.status === 'rejected'))
            throw new Error('No session previews available');
        const cards = [...boardByHost.values()].flat();
        const sig = JSON.stringify(cards);
        if (sig !== boardSig) {
            boardSig = sig;
            boardData = new Map(cards.map((c) => [c.id, c]));
            render();
        }
        boardFailures = 0;
    }
    catch {
        // A brief disconnect (including a daemon restart) is retried silently.
        // These are optional queue previews, not the conversation itself.
        if (++boardFailures === 3)
            toast('Session previews are temporarily unavailable. Retrying automatically.');
    }
    finally {
        boardBusy = false;
        if (boardAgain) {
            boardAgain = false;
            boardSoon();
        }
    }
}
const audit = createAudit({
    undoRevert: (sid, rid) => turnReview.undo(sid, rid),
    titleOf: (id) => {
        const s = session(id);
        return s ? (s.kind === 'advisor' ? 'Global agent' : s.title) : id;
    },
    select,
});
const composer = createComposer({
    current: () => active,
    title: (id) => {
        const s = session(id);
        return s ? (s.kind === 'advisor' ? 'Global agent' : s.title) : id;
    },
    run: (id) => session(id)?.input_run,
    sendTo: (id, text, run) => sendText(id, text, run),
    busy: (id) => session(id)?.state === 'working',
    live: (id) => sendable(session(id)),
    blocked: (id) => movedReason(session(id)),
    closed: () => {
        if (view === 'convo')
            composerDismissed = true;
        composerAuto = false;
        if (view === 'term')
            terms.get(active)?.focus();
        renderMain();
    },
    others: (id) => session(id)?.hidden ? [] : state.sessions.filter((s) => s.id !== id && s.kind === 'project' && !s.hidden && sendable(s))
        .map((s) => ({ id: s.id, title: s.kind === 'advisor' ? 'Global agent' : s.title })),
    confirm: (title, text, ok) => modal(title, h('pre', { class: 'confirm' }, text), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', { class: 'primary', onclick: () => { closeModal(); ok(); } }, 'Send'))),
    toast,
});
main.append(headEl, bodyEl, composer.el);
async function sendText(id, text, run = session(id)?.input_run) {
    const why = movedReason(session(id));
    if (why) {
        toast(why);
        return false;
    }
    try {
        await api.send(id, text, run);
        return true;
    }
    catch (e) {
        toast('Delivery unconfirmed. Check the terminal before retrying. ' + String(e instanceof Error ? e.message : e));
        return false;
    }
}
/** open a project file in the Files pane next to the terminal (D1), or in Files from another view */
function openBeside(project, path, line = 0) {
    if (view === 'term')
        showFilesPane();
    else
        setView('files');
    files.show(project);
    files.open(path, line);
}
/** a review note typed in the file preview: it joins the Git panel's notes of the project's session */
function addNote(project, path, line, text, excerpt) {
    const s = projectSession(project); // the session whose Git panel Files shows (K6)
    if (!s)
        return false;
    git.addNote(s.id, { path, line, old: false, text, ...(excerpt ? { excerpt } : {}) });
    return true;
}
/** a file reference from the browser into the active session's prompt (text only, no content) */
function insertRef(ref) {
    const s = session(active);
    const t = s ? terms.get(s.id) : undefined;
    if (!s || !t || !sendable(s))
        return false;
    const project = files.project();
    if (s.kind === 'project' && s.project !== project)
        return false;
    setView('term');
    t.insert(s.kind === 'advisor' ? `${project}:${ref}` : ref);
    return true;
}
/** DB "→ Claude": into the active session's Composer; 9.44 the Composer module off - pasted into its terminal (no Enter) */
function toSession(text) {
    if (on('composer'))
        return composer.put(text);
    const t = terms.get(active);
    if (!t || !sendable(session(active)))
        return toast('No running session to paste into');
    if (toTerm())
        t.insert(text);
}
/** Reply r in the queue (D7): the Composer collapsed and pinned to that session, under the terminal or Conversation;
 *  9.44 the Composer module off: that session's terminal, focused */
function replyTo(sid) {
    if (!sendable(session(sid)))
        return;
    if (!on('composer'))
        return select(sid);
    const go = () => {
        composer.replyTo(sid);
        composerAuto = false;
        renderMain();
    };
    if (view === 'term' || view === 'convo' || toTerm(go))
        go();
}
/** ⌘E / the header toggle (D7): closed → full, collapsed → full, full → closed (in Conversation: collapsed) */
function toggleComposer(on) {
    const s = session(active);
    if (!s || !LIVE.has(s.state))
        return toast('Composer is for a live session');
    if (view === 'convo') {
        if (composer.open() && !composer.compact())
            composer.setCompact(true);
        else
            composer.toggle(true, { compact: false });
        composerAuto = false; // the user's own now: it stays when the view changes to the terminal
        renderMain();
        return;
    }
    if (on !== false && composer.open() && composer.compact()) {
        composer.setCompact(false);
        renderMain();
        return;
    }
    if (!toTerm(() => toggleComposer(on)))
        return;
    const t = terms.get(active);
    t?.freeze(true);
    composer.toggle(on, { compact: false });
    if (!composer.open())
        t?.focus(); // N10-D-9: closed - the keyboard back to the terminal (it fell to <body>)
    renderMain();
    window.setTimeout(() => t?.freeze(false), 150);
}
const UNLOCK_TEXT = {
    projects: {
        label: 'Reading other projects',
        on: 'The sandbox reads every checkout in PROJECT_PATH (listing, reading and searching files).',
        warn: [
            'The agent will see the sources of every project in PROJECT_PATH (other clients too) and can carry them into this project or into its answer.',
            'Read only, through piperd on the host; in every project its own hidden files apply (.git, config/properties, keys…).',
        ],
    },
    projects_write: {
        label: 'Editing other projects',
        on: 'The sandbox may propose file changes and new files in the other checkouts; you confirm each one on a card with a diff. Includes reading.',
        warn: [
            'The agent will propose changes and new files in other projects on the host - code and build scripts too, which you or another session then run. You see every change as a diff and it is written only when you allow it.',
            'Still refused: its own project, .git or that project\'s hidden files, anything through a symlink, and a project another session is working in. Files that run by themselves (.envrc, .vscode, build scripts…) are marked on the card.',
        ],
    },
    db_write_other: {
        label: 'Writing other projects\' databases',
        on: 'The session may write to a database connection of another project (the agent named it and you allowed reading it on a card); each write is still confirmed on a card.',
        warn: [
            'Without it, a session writes only to its own project\'s databases; reading another project\'s connection always asks first.',
            'Production writes still ask every time; the "allow writes for this session" button exists only on dev.',
        ],
    },
    git: {
        label: 'Full git',
        on: 'The sandbox may run any git command on the host - merge, rebase, conflicts, stash, reset…; you confirm each command on a card.',
        warn: [
            'No filter: an allowed command runs exactly as shown on the card - reset --hard, push --force or git config too (which then applies to piperd\'s git and yours). Discarded changes include hidden files the agent does not see. The card marks dangerous commands, but read them.',
            'Still in place: git runs in the verified repository root, hooks do not run, no editor or terminal; the content of hidden files in diffs is not returned to the agent.',
        ],
    },
};
/** A session's START_OPTS: they shape the sandbox, so they change only while it is stopped (applied at Continue) */
function startOptRow(s, k) {
    const t = START_OPT_TEXT[k];
    const on = !!s.opts?.[k];
    const stopped = ['blocked', 'error', 'exited'].includes(s.state);
    return prop(t.label, on ? 'on' : 'off', on ? 'warn' : 'mut', `${t.hint}${on && t.off ? ' - ' + t.off : ''}`, stopped ? h('button', { class: 'mini', onclick: () => (on ? void setStartOpt(s, k, false) : confirmStartOpt(s, k)) }, on ? 'Turn off' : 'Turn on…') : null);
}
async function setStartOpt(s, k, on) {
    try {
        await api.startOpt(s.id, k, on);
        etag = '';
        toast(`${START_OPT_TEXT[k].label} ${on ? 'on' : 'off'} from the next start (${s.title})`);
    }
    catch (e) {
        toast(String(e instanceof Error ? e.message : e));
    }
}
function confirmStartOpt(s, k) {
    const t = START_OPT_TEXT[k];
    modal(`${t.label} for ${s.title}?`, h('p', { class: 'warn' }, h('strong', {}, 'Warning. '), t.warn), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', {
        class: 'primary', onclick: () => { closeModal(); void setStartOpt(s, k, true); },
    }, 'Turn on')));
}
/** Effective session locks (label · locked/unlocked · Unlock…/Lock). */
function unlockProps(s) {
    const rows = unlockRows(s.unlock, !!state.gui_flags?.git_hole, state.gui_flags?.unlocks_required !== false).map((r) => {
        const t = UNLOCK_TEXT[r.key];
        return prop(r.label, r.value, r.tone, r.action === 'lock' ? t.on : t.warn[0], localMvp() ? undefined : h('button', { class: 'mini', onclick: () => (r.action === 'lock' ? void setUnlock(s, r.key, false) : confirmUnlock(s, r.key)) }, r.action === 'lock' ? 'Lock' : 'Unlock…'));
    });
    const grants = (s.approval_grants ?? []).filter(g => g.expires_at * 1000 > Date.now()).map(g => prop(g.description, 'until ' + new Date(g.expires_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }), 'mut', undefined, h('button', { class: 'mini', onclick: () => { void api.revokeApproval(s.id, g.scope).then(() => { etag = ''; }).catch(e => toast(String(e))); } }, 'Revoke')));
    const sessions = (s.approvals ?? []).map(scope => {
        let label = 'Session approval', kind = '';
        try {
            const [k, cls] = JSON.parse(scope);
            kind = k ?? '';
            label = (GRANT_LABEL[kind] ?? KIND_SHORT[kind] ?? (kind || label)) + (cls ? ' · ' + cls.toUpperCase() : '');
        }
        catch { /* old scope */ }
        const row = prop(label, 'this session', 'mut', undefined, h('button', { class: 'mini', onclick: () => {
                void api.revokeApproval(s.id, scope).then(() => { etag = ''; }).catch(e => toast(String(e)));
            } }, 'Revoke'));
        if (kind === 'notes_access')
            row.firstElementChild?.prepend(fi('notes', 'prop-ic')); // board 08: the Notes grant row
        return row;
    });
    return [...(rows.length ? [...rows, h('p', { class: 'faint small' }, 'Unlocks apply at once, until locked or the session ends (also after Continue).')] : []),
        ...(grants.length || sessions.length ? [h('div', { class: 'prop-h' }, 'Approval grants'), ...sessions, ...grants] : [])];
}
async function setUnlock(s, what, on) {
    try {
        await api.unlock(s.id, what, on);
        etag = '';
        toast(`${UNLOCK_TEXT[what].label}: ${on ? 'unlocked' : 'locked'} (${s.title})`);
    }
    catch (e) {
        toast(String(e instanceof Error ? e.message : e));
    }
}
function confirmUnlock(s, what) {
    const t = UNLOCK_TEXT[what];
    modal(`${t.label} for ${s.title}?`, h('div', {}, h('p', { class: 'warn' }, h('strong', {}, 'Warning. '), t.warn[0]), h('p', {}, t.warn[1])), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', {
        class: 'primary', onclick: () => { closeModal(); void setUnlock(s, what, true); },
    }, 'Unlock')));
}
function confirmAllow(s, domain) {
    modal(`Allow ${domain}?`, h('p', {}, `Adds the domain to network.allow in ${s.path}/.hole/settings.json. Applies from the next session start; there you approve the settings change once more in the diff.`), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', {
        class: 'primary', onclick: () => {
            closeModal();
            api.allow(s.id, domain).then((r) => toast(r.data?.written ? `${domain} added - takes effect after a session restart` : `${domain} is already allowed`))
                .catch((e) => toast(String(e instanceof Error ? e.message : e)));
        },
    }, 'Allow')));
}
/** ⌘J: the next item of Needs you (in the queue's order), after the one on screen */
function nextWaiting() {
    const list = queue.needs();
    if (!list.length)
        return toast('Nothing is waiting for you');
    const at = list.findIndex((x) => x.key === selKey || (!selKey && x.session === active));
    openItem(list[(at + 1) % list.length]);
}
/** the file browser is on screen: the Files view, or the grid's Files pane */
function filesShown() {
    return view === 'files' || filesPaneShown();
}
/** ⌥⇧S / ⌘K New scratch file…: the type menu of Files, in the middle of the window - the Files view (the active
 *  session's project) when no file browser is on screen; without a project Files asks for one */
function newScratch() {
    if (sshOnly(active))
        return toast('SSH-only: use the terminal for server files.');
    if (!filesShown())
        setView('files');
    if (!files.project())
        return toast('Pick a project in Files - a scratch file lives in its checkout');
    files.newScratch();
}
function quickOpen() {
    // from the terminal the file opens in the Files pane; elsewhere in the Files view
    if (view === 'term' && session(active))
        showFilesPane();
    else if (view !== 'files')
        setView('files');
    files.quickOpen();
}
/** F17: the pending card the bar picked ('' = the stack's own choice: the queue's, a red one, the oldest) */
let pendingPick = '';
/** F17: over the terminal one whole card and a bar "N more waiting · ⌘J" - three cards stacked over
 *  the whole height hid the terminal. A session asking for permission in its terminal (Claude's own prompt) while it
 *  is not on screen is one of them ("question"), until closed; "waiting for your input" is the same state and is not */
function renderPending() {
    let box = document.getElementById('pending');
    if (pendingPick && !pendingPick.startsWith('s:') && !state.pending.some(p => p.id === pendingPick))
        pendingPick = '';
    const picked = pendingPick || (selKey.startsWith('a:p:') ? selKey.slice(4) : '');
    // N3: an off module's card waits in the queue and floats only when you pick its row
    const list = state.pending.filter((p) => cardVisible(p, (module) => on(module), p.id === picked));
    const asking = state.sessions.filter((s) => s.state === 'attention' && /permission/i.test(s.detail) && !s.hidden && !onScreen(s.id)
        && !askClosed.has(`${s.id}:${s.detail}`));
    document.body.classList.toggle('pending-open', !!(list.length || asking.length)); // Settings keeps Save/Revert clear of it
    if (!list.length && !asking.length) {
        box?.remove();
        pendingPick = '';
        scheduleToastPosition();
        return;
    }
    if (!box) {
        box = h('div', { id: 'pending' });
        placePending(drawer && drawerPhone.matches, box);
    }
    const pickedQuestion = asking.find((s) => `s:${s.id}` === pendingPick);
    const shown = pickedQuestion ? undefined : shownCard(list, picked, (p) => !!dangerLabel(p));
    const ask = shown ? null : pickedQuestion ?? asking[0];
    const rest = [...list.filter((p) => p !== shown).map((p) => KIND_SHORT[p.kind] ?? p.kind), ...asking.filter((s) => s !== ask).map(() => 'question')];
    const all = [...list.map((p) => p.id), ...asking.map((s) => 's:' + s.id)];
    const pageTo = (id) => {
        pendingPick = id;
        renderPending();
        focusPending(id);
    };
    // rebuilt only when what shows changes: a poll must not swap the button under the mouse
    const ids = [shown ? shown.id + (dangerLabel(shown) ? '!' : '') + (shown.kind === 'http_auth_signin' ? ':' + String(shown.payload?.state ?? '') : '') : `s:${ask.id}:${ask.detail}`, ...rest].join(' ');
    const evidenceKey = JSON.stringify(shown?.payload?.evidence ?? null);
    const order = JSON.stringify(all);
    if (box.dataset.ids === ids && box.dataset.order === order) {
        // Update only the facts: polling must not replace an Allow button under the pointer.
        if (shown && box.dataset.evidence !== evidenceKey) {
            box.querySelector('.pevidence')?.replaceWith(evidenceBox(shown.payload?.evidence));
            box.dataset.evidence = evidenceKey;
        }
        scheduleToastPosition();
        return;
    }
    box.dataset.ids = ids;
    box.dataset.order = order;
    box.dataset.evidence = evidenceKey;
    const restoreFocus = !!shown && box.dataset.request === shown.id && box.contains(document.activeElement);
    box.dataset.request = shown?.id ?? 's:' + ask.id;
    clear(box);
    box.append(shown ? pendingCard(shown) : askCard(ask));
    if (rest.length && phoneShell()) {
        // phone (board A): the card is a sheet; ‹ 1 of N › pages through the waiting cards
        const at = all.indexOf(shown ? shown.id : `s:${ask.id}`);
        const go = (d) => () => pageTo(all[(at + d + all.length) % all.length]);
        box.prepend(h('div', { class: 'ppager' }, h('button', { class: 'icon', 'aria-label': 'previous card', onclick: go(-1) }, h('i', { class: 'fi fi-chev-l', 'aria-hidden': 'true' })), h('span', { class: 'ppager-n', title: moreLine(rest) }, `${at + 1} of ${all.length}`), h('button', { class: 'icon', 'aria-label': 'next card', onclick: go(1) }, h('i', { class: 'fi fi-chev-r', 'aria-hidden': 'true' }))));
    }
    else if (rest.length) {
        // the bar shows the next one here; ⌘J goes through the whole queue (Needs you)
        const next = all[(all.indexOf(shown ? shown.id : `s:${ask.id}`) + 1) % all.length]; // round the stack, not back and forth
        box.append(h('button', { class: 'pmore', title: 'show the next card here', onclick: () => pageTo(next) }, h('span', { class: 'pdot' }), h('span', { class: 'pmore-n' }, markBidi(moreLine(rest).split(' · ')[0])), h('span', { class: 'pmore-k' }, markBidi(moreLine(rest).split(' · ').slice(1).join(' · '))), h('kbd', {}, kbd('⌘J'))));
    }
    if (restoreFocus)
        focusPending();
    scheduleToastPosition();
}
let questionPick = 0;
/** Phone Conversation (board 4): the agent's open question waits above the composer, ‹ 1 of N › when it asks several.
 *  Questions never authorize input (sessions.py): the dialog is answered in the session's terminal, so an option,
 *  Other… and the card's button open Terminal, where the dialog takes the number. */
function renderPhoneQuestion() {
    const s = document.body.classList.contains('phone-detail') && view === 'convo' ? session(active) : undefined;
    const qs = s?.questions ?? [];
    let box = document.getElementById('phone-question');
    if (!s || !qs.length) {
        box?.remove();
        questionPick = 0;
        return;
    }
    const at = Math.min(questionPick, qs.length - 1);
    const q = qs[at];
    const key = `${s.id}:${q.id}:${at}/${qs.length}`;
    if (box?.dataset.key === key)
        return; // a poll must not rebuild the option under the finger
    const parts = questionParts(q.text);
    const answer = () => setView('term');
    const page = (d) => () => { questionPick = (at + d + qs.length) % qs.length; renderPhoneQuestion(); };
    const card = h('section', { id: 'phone-question', class: 'phq', 'aria-label': 'question', 'data-key': key }, h('div', { class: 'phq-k' }, h('span', {}, 'Question'), qs.length > 1 ? h('span', { class: 'phq-pager' }, h('button', { class: 'icon', 'aria-label': 'previous question', onclick: page(-1) }, h('i', { class: 'fi fi-chev-l', 'aria-hidden': 'true' })), h('span', {}, `${at + 1} of ${qs.length}`), h('button', { class: 'icon', 'aria-label': 'next question', onclick: page(1) }, h('i', { class: 'fi fi-chev-r', 'aria-hidden': 'true' }))) : null), ...(parts.length ? parts : [{ title: q.text, options: [] }]).flatMap((part) => [
        h('div', { class: 'phq-t' }, markBidi(part.title)),
        ...part.options.map((o, i) => h('button', { class: 'phq-opt', title: 'answer in the terminal', onclick: answer }, h('span', {}, markBidi(o)), h('span', { class: 'phq-n' }, String(i + 1)))),
    ]), parts.some((part) => part.options.length) ? h('button', { class: 'phq-opt', title: 'answer in the terminal', onclick: answer }, h('span', {}, 'Other…')) : null, h('div', { class: 'phq-note' }, 'Answered in the terminal: its dialog takes the number.', h('button', { class: 'link', onclick: answer }, 'Open Terminal')));
    if (box)
        box.replaceWith(card);
    else
        main.insertBefore(card, composer.el);
}
/** ⌘J lands on the card (y / n work there, never in the terminal) */
function focusPending(expected) {
    const card = document.querySelector('#pending .pending');
    if (!card || (expected && card.parentElement?.dataset.request !== expected))
        return false;
    card.focus({ preventScroll: true });
    return true;
}
function askCard(s) {
    return h('div', { class: 'pending', tabindex: '0' }, h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, markBidi(sessionName(s))), h('span', { class: 'mut' }, 'question')), h('div', { class: 'pscroll' }, s.detail ? h('div', { class: 'pctx' }, markBidi(s.detail)) : null), h('div', { class: 'row pbtns' }, h('button', { onclick: () => { closeAsk(`${s.id}:${s.detail}`); pendingPick = ''; renderPending(); } }, 'Close'), h('button', { class: 'primary', onclick: () => select(s.id) }, 'Open terminal')));
}
/** the red Allow of a card ('' = an ordinary one): production, a foreign host, unmasking, a file the host runs
 *  (code out of the sandbox) - and a settings change that weakens the isolation (piperd marks it) */
function dangerLabel(p) {
    return cardDanger(p);
}
/** the card's text: a diff coloured, ⚠ warnings stand out (textContent only) */
function summaryPre(text) {
    const pre = h('pre', {});
    let inDiff = false;
    for (const line of text.split('\n')) {
        if (line.startsWith('--- ') || line.startsWith('@@'))
            inDiff = true;
        const cls = line.startsWith('⚠') ? 'w' : !inDiff ? '' : line.startsWith('+') && !line.startsWith('+++') ? 'add'
            : line.startsWith('-') && !line.startsWith('---') ? 'del' : line.startsWith('@@') ? 'hunk' : '';
        pre.append(cls ? h('span', { class: cls }, line) : document.createTextNode(markBidi(line)), '\n');
    }
    return pre;
}
function openCredentialCard(id) {
    pendingPick = id;
    renderPending();
    document.querySelector('#pending input[data-http-passphrase]')?.focus();
}
function pendingCard(p) {
    const credential = p.kind === 'http_cert_passphrase';
    const signin = p.kind === 'http_auth_signin';
    const waiting = signin && p.payload?.state === 'waiting';
    let opening = false;
    const input = credential ? h('input', { type: 'password', autocomplete: 'off', 'data-http-passphrase': '', 'aria-label': 'Passphrase' }) : null;
    const decide = (ok, always = false, sessionAlways = false, similarHour = false) => {
        if (signin && ok) {
            if (opening)
                return;
            const browserError = signinBrowserError(p, mobilePushClient());
            if (browserError) {
                toast(browserError);
                return;
            }
            // Keep a reference only to observe .closed, which works cross-origin.
            // Remove the opener and referrer before navigating to any provider content.
            const popup = window.open('about:blank', '_blank');
            if (!popup) {
                toast('Allow browser popups, then open sign-in again.');
                return;
            }
            popup.opener = null;
            const policy = popup.document.createElement('meta');
            policy.name = 'referrer';
            policy.content = 'no-referrer';
            popup.document.head.append(policy);
            opening = true;
            api.httpAuthOpen(p.id).then((result) => {
                if (!result.data?.url || popup.closed) {
                    popup.close();
                    return;
                }
                popup.location.replace(result.data.url);
                etag = '';
                const timer = window.setInterval(() => {
                    if (!state.pending.some((item) => item.id === p.id)) {
                        clearInterval(timer);
                        return;
                    }
                    if (!popup.closed)
                        return;
                    clearInterval(timer);
                    void api.httpAuthClosed(p.id).catch(() => { });
                }, 200);
            }).catch((e) => {
                popup.close();
                toast('Sign-in not opened: ' + String(e instanceof Error ? e.message : e));
            }).finally(() => { opening = false; });
            return;
        }
        if (credential && ok && !input?.value) {
            input?.focus();
            return;
        }
        if (card.dataset.decided)
            return; // one decision, one POST (a held key)
        card.dataset.decided = '1';
        for (const b of card.querySelectorAll('button'))
            b.disabled = true;
        pendingPick = '';
        const sending = api.decide(p.id, ok, always, sessionAlways, credential && ok ? input.value : undefined, similarHour);
        if (input)
            input.value = '';
        sending.then(() => { etag = ''; }).catch((e) => {
            etag = '';
            if (decidedElsewhere(e))
                return; // answered meanwhile (another tab, the queue): the next poll removes the card
            delete card.dataset.decided;
            for (const b of card.querySelectorAll('button'))
                b.disabled = false;
            if (input) {
                refreshCredentialButton();
                input.focus();
            }
            toast('Not decided: ' + String(e instanceof Error ? e.message : e));
        });
    };
    const db = p.kind.startsWith('db_write') && p.payload?.card ? p.payload.card : null;
    const danger = dangerLabel(p);
    const m = cardModel(p, danger);
    // W13 order Deny · Allow, the grant on the right; F17: "always" and "this session" in Allow's ▾ (changes 9.50),
    // the keys on the buttons as chips - never on a red grant (a deliberate click)
    const bs = decisionButtons({ allowLabel: credential ? 'Use for this run' : signin ? waiting ? 'Open again' : 'Open sign-in' : p.allow_label, always: p.always, sessionAlways: p.session_always, danger, chips: true,
        ...(p.kind === 'host_run' ? { alwaysDanger: true, alwaysTitle: HOST_RUN_KEEP_TITLE } : {}) });
    const pick = { deny: () => decide(false), always: () => decide(true, true), session: () => decide(true, false, true), allow: () => decide(true) };
    const extra = bs.filter((b) => b.role === 'always' || b.role === 'session');
    if (waiting)
        for (const b of bs) {
            delete b.key;
            if (b.role === 'deny')
                b.label = 'Cancel sign-in';
        }
    const openRule = () => { setView('settings'); settings.showRule(p.kind, p.why?.rule ?? undefined); };
    const menuLabel = (label, sub) => h('span', { class: 'pe-menu-text' }, h('span', {}, label), h('small', {}, sub));
    const btn = (b) => h('button', { class: b.cls || undefined, title: b.title, onclick: pick[b.role] }, b.label, b.key ? h('kbd', {}, b.key) : null);
    // Allow y ▾: the ▾ its own button (Tab reaches it), drawn as one pill with Allow
    const caret = (b) => h('button', { class: (b.cls || '') + ' pcaret', title: 'more ways to allow', 'aria-haspopup': 'menu', 'aria-label': 'more ways to allow',
        onclick: (e) => {
            if (phoneShell()) {
                allowSheet();
                return;
            }
            openMenu(e.currentTarget, [
                { label: 'Allow once', keys: danger ? undefined : 'y', run: pick.allow, ...(danger ? { danger: true } : {}) },
                ...extra.filter(x => x.role === 'session').map(x => ({ id: x.label, label: menuLabel(x.label, p.title + ' only, until it ends'), run: pick.session, ...(danger ? { danger: true } : {}) })),
                ...(p.similar ? [{ label: menuLabel('Allow similar for 1 hour', p.similar), run: () => decide(true, false, false, true), ...(danger ? { danger: true } : {}) }] : []),
                ...(p.why?.rule === null ? [] : [{ label: 'Change the rule…', run: openRule }]),
                ...extra.filter(x => x.role === 'always').map(x => ({ label: x.label, run: pick.always, title: x.title })),
            ], { className: 'pe-allow-menu', label: 'more ways to allow', back: () => card.focus() });
        } }, h('i', { class: 'fi fi-chev-d', 'aria-hidden': 'true' }));
    // phone: the same ways to allow as rows of a bottom sheet (S5), the red ones red (S8)
    const allowSheet = () => {
        const go = (run) => () => { close(); run(); };
        const red = !!danger;
        const close = phoneSheet('more ways to allow', sheetHead(p.title, m.short), [
            sheetGroup([
                sheetRow(null, 'Allow once', go(pick.allow), { danger: red }),
                ...extra.filter((x) => x.role === 'session').map((x) => sheetRow(null, x.label, go(pick.session), { danger: red, meta: 'until it ends' })),
                ...(p.similar ? [sheetRow(null, 'Allow similar for 1 hour', go(() => decide(true, false, false, true)), { danger: red, title: p.similar })] : []),
                ...extra.filter((x) => x.role === 'always').map((x) => sheetRow(null, x.label, go(pick.always), { title: x.title })),
            ]),
            p.why?.rule === null ? null : sheetGroup([sheetRow(null, 'Change the rule…', go(openRule), { chev: true })]),
        ], () => card.focus({ preventScroll: true }));
    };
    const buttons = h('div', { class: 'row pbtns' }, ...bs.filter((b) => !extra.includes(b)).map((b) => b.role === 'allow' && (extra.length || p.similar) ? h('span', { class: 'psplit' }, btn(b), caret(b)) : btn(b))); // a one-time card: no ▾
    const head = h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, markBidi(p.title)), h('span', { class: 'mut' }, markBidi(m.short)), h('span', { class: 'grow' }), h('span', { class: `prisk ${m.risk.level}` }, m.risk.word));
    const why = m.why ? h('div', { class: 'pwhy' }, 'Asks because ', p.why?.rule === null ? markBidi(m.why) : h('a', { href: '#', title: 'open the rule in Settings', onclick: (e) => {
            e.preventDefault();
            openRule();
        } }, markBidi(m.why))) : null;
    const whyDetail = m.whyDetail ? h('div', { class: 'pwhy mut' }, markBidi(m.whyDetail)) : null;
    const details = h('details', { class: 'pdetails' }, h('summary', {}, 'Details'), summaryPre(p.summary));
    if (p.kind === 'git_commit' && typeof p.payload?.preview === 'string')
        details.append(summaryPre(p.payload.preview));
    const card = h('div', { class: 'pending' + (danger ? ' pdanger' : '') + (db ? ' dbpending' : ''), tabindex: '0',
        'aria-label': `${p.title}: ${pendingText(p)} - y allow, n deny` }, head, h('div', { class: 'pscroll' }, db && !p.payload?.evidence ? dbCard(`${p.title}: ${pendingText(p)}`, db, h('span', {}))
        // the evidence box names the class and connection; the card keeps the other warnings (NO WHERE, full scans)
        : db ? h('div', { class: 'pbody' }, h('pre', { class: 'dbc-sql' }, db.sql), ...db.warnings.filter((w) => !w.startsWith('PROD · ')).map((w) => h('div', { class: 'pwarn' }, markBidi(w))), db.reason ? h('div', { class: 'pctx' }, markBidi(`Reason: ${db.reason}`)) : null, db.note ? h('div', { class: 'pctx' }, markBidi(db.note)) : null)
            : h('div', { class: 'pbody' }, m.fact ? h('div', { class: 'pfact' }, markBidi(m.fact), signin && typeof p.payload?.user_code === 'string' ? h('div', { class: 'row', style: 'justify-content:flex-start;align-items:center;margin-top:8px' }, h('strong', { style: 'font-size:var(--t-lg);font-weight:600' }, markBidi(p.payload.user_code)), h('button', { class: 'link', onclick: () => void navigator.clipboard?.writeText(String(p.payload.user_code)).catch(() => toast('Copy refused by the browser')) }, 'copy code')) : null) : null, m.httpApproval?.bodies ? h('div', { class: 'pctx' }, markBidi(m.httpApproval.bodies)) : null, m.dbRead?.scope ? h('div', { class: 'pctx' }, markBidi(m.dbRead.scope)) : null, ...m.warns.map((w) => h('div', { class: 'pwarn' }, markBidi(w))), m.httpApproval && m.context ? h('div', { class: 'pctx' }, markBidi(m.context)) : null, m.httpApproval?.requests ? h('div', { class: 'pfact' }, markBidi(m.httpApproval.requests)) : null, m.dbRead?.note ? h('div', { class: 'pctx' }, markBidi(m.dbRead.note)) : null, m.dbRead?.sql ? h('pre', { class: 'dbc-sql' }, markBidi(m.dbRead.sql)) : null, m.context && !waiting && !m.httpApproval ? h('div', { class: 'pctx' }, markBidi(m.context)) : null, p.kind === 'http_runtime_file' || p.kind === 'http_runtime_code' ? typeof p.payload?.preview === 'string'
                ? h('pre', {}, markBidi(p.payload.preview), h('span', { class: 'mut' }, '\n' + String(p.payload.preview_note ?? '')))
                : h('div', { class: 'pctx' }, `binary (${String(p.payload?.binary ?? 'application/octet-stream')}) - no preview; check the bytes and sha256${p.payload?.preview_note ? ' · ' + String(p.payload.preview_note) : ''}`)
                : null), p.kind === 'http_runtime_code' && Array.isArray(p.payload?.deps) && p.payload.deps.length
        ? h('details', { class: 'pdeps' }, h('summary', {}, `Imports (${p.payload.deps.length})`), ...p.payload.deps.map((value) => {
            const dep = value && typeof value === 'object' ? value : {};
            return h('div', {}, h('div', { class: 'pfact' }, markBidi(String(dep.file ?? ''))), h('div', { class: 'pctx' }, `${String(dep.bytes ?? '?')} bytes · sha256 ${String(dep.sha256 ?? '?')}`));
        })) : null, waiting ? h('div', { class: 'pbody' }, h('div', { class: 'pctx' }, h('span', { class: 'spinner' }), 'Waiting for the sign-in in your browser · ' + (p.payload?.after_browser === true ? 'close the sign-in tab when finished · ' : '') + m.context)) : null, input ? h('div', { class: 'pbody' }, h('label', {}, 'Passphrase', input), h('div', { class: 'pctx' }, 'Kept in memory for this run, cleared when the certificate is loaded; never stored, never sent to the session. Piper does not read keychains for it.')) : null, m.dbRead?.metadata ? null : evidenceBox(p.payload?.evidence), details, why, whyDetail, p.suggestion ? h('div', { class: 'pe-suggestion' }, h('span', {}, p.suggestion.text), h('button', { class: 'link', onclick: openRule }, p.suggestion.link)) : null), buttons);
    function refreshCredentialButton() {
        if (!input)
            return;
        const allow = buttons.querySelector('button.primary');
        if (allow)
            allow.disabled = !input.value || !!card.dataset.decided;
    }
    input?.addEventListener('input', refreshCredentialButton);
    refreshCredentialButton();
    if ((p.kind === 'http_runtime_code' || credential || signin) && p.payload?.by === 'gui') {
        card.dataset.httpProject = String(p.payload.project ?? '');
        card.dataset.httpFile = String(p.payload.file ?? '');
        card.dataset.httpRun = String(p.payload.run ?? '');
    }
    // y / n only here, with the focus on the card (⌘J) - the terminal's y never approves anything
    card.addEventListener('keydown', (e) => {
        const t = e.target;
        const act = cardKey(e, !!danger, t.matches('input, textarea, select, [contenteditable="true"]'));
        if (!act)
            return;
        e.preventDefault();
        e.stopPropagation();
        if (e.repeat || !card.isConnected || card.parentElement?.dataset.request !== p.id)
            return;
        if (!(waiting && act === 'allow'))
            pick[act]();
    });
    return card;
}
// ------------------------------------------------------------------ actions / dialogs
function button(label, fn) {
    return h('button', { onclick: fn }, label);
}
async function act(s, a) {
    if ((a === 'retry' || a === 'approve') && s.moved)
        return toast(movedReason(s));
    if (sshOnly(s.id) && (a === 'approve' || a === 'retry'))
        return toast('SSH-only: use the agent terminal or start a new session.');
    try {
        const r = (await api.act(s.id, a)).data;
        etag = '';
        // D8: Continue found no saved conversation - it started again with its task, not silently
        if (a === 'retry' && r?.lost)
            toast(`No saved conversation of ${s.title} to continue - it started again with its task`);
    }
    catch (e) {
        toast(String(e instanceof Error ? e.message : e));
    }
}
function renameSession(s) {
    const input = h('input', { type: 'text', value: s.title, maxlength: '200', autocomplete: 'off' });
    const save = async () => {
        const t = input.value.trim();
        if (!t || t === s.title) {
            closeModal();
            return;
        }
        try {
            const renamed = (await api.rename(s.id, t)).data;
            if (renamed?.title)
                Object.assign(session(s.id) ?? s, { title: renamed.title, title_source: renamed.title_source });
            etag = '';
            closeModal();
            render();
        }
        catch (e) {
            toast(String(e instanceof Error ? e.message : e));
        }
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') {
        e.preventDefault();
        void save();
    } });
    modal('Rename session', input, h('div', { class: 'row' }, button('Cancel', closeModal), h('button', { class: 'primary', onclick: () => void save() }, 'Save')));
    input.focus();
    input.select();
}
function confirmStop(s) {
    const why = s.runtime === 'direct' ? 'Stops the native agent process on ' + machineCaption(s.id) + '. Its saved conversation stays on that machine.' : s.claude_session ? 'The sandbox is destroyed. The conversation can be resumed later with Continue.'
        : 'The sandbox is destroyed. There is no conversation to resume yet: Retry starts the session again.';
    if (phoneShell()) { // S8 (Claude board 5b): the same texts in a confirmation sheet
        const close = phoneSheet(`Stop ${s.title}?`, sheetHead(`Stop ${s.title}?`, why), [h('button', { class: 'sheet-danger', onclick: () => { close(); void act(s, 'stop'); } }, 'Stop')]);
        return;
    }
    modal(`Stop ${s.title}?`, h('p', {}, why), h('div', { class: 'row' }, button('Cancel', closeModal), h('button', { class: 'danger', onclick: () => { closeModal(); void act(s, 'stop'); } }, 'Stop')));
}
function remoteAgents(id) { return refHost(id) ? hosts.get(refHost(id))?.snapshot?.agent_availability : undefined; }
/** The other agent: remote executable availability, local Codex module preference. */
function switchTarget(s, codexOn, available) {
    if (s.kind !== 'project')
        return null;
    if (available) {
        const target = s.agent === 'codex' ? 'claude' : 'codex';
        return available[target] ? target : null;
    }
    return (s.agent ?? 'claude') === 'claude' ? (codexOn ? 'codex' : null) : 'claude';
}
function agentName(a) {
    return a === 'codex' ? 'Codex' : 'Claude';
}
/** 9.140: always asked - a running session is stopped; `hidden` = the 409 of a conversation that touched files
 *  hidden from agents (R2: the paths, then Hand over anyway; never scrubbed) */
function confirmSwitch(s, hidden = null) {
    if (s.moved)
        return toast(movedReason(s));
    if (sshOnly(s.id))
        return;
    const to = switchTarget(s, on('codex'), remoteAgents(s.id));
    if (!to)
        return;
    const name = agentName(to);
    const go = async (confirmHidden) => {
        closeModal();
        try {
            const r = await api.switchAgent(s.id, confirmHidden);
            etag = '';
            const id = r.data?.session;
            if (id && session(id))
                select(id);
            else if (id)
                pendingSelect = id; // the next poll lists it
        }
        catch (e) {
            const paths = hiddenPaths(e);
            if (paths && !confirmHidden)
                confirmSwitch(s, paths);
            else
                toast(String(e instanceof Error ? e.message : e));
        }
    };
    const live = LIVE.has(s.state) || s.state === 'stopping';
    modal(`Continue with ${name}?`, hidden
        ? h('div', { class: 'resume-hidden', role: 'alertdialog', 'aria-label': 'Conversation holds hidden file content' }, h('p', {}, h('b', {}, 'The conversation touched files hidden from agents. '), `Their content may be in the messages ${name} gets:`), hidden.length ? h('ul', { class: 'st-warn' }, ...hidden.map((p) => h('li', {}, h('code', {}, p))))
            : h('p', { class: 'small' }, 'The isolation rule cannot be read, so the hidden files cannot be named.'))
        : h('p', {}, `${live ? `Stops this ${agentName(s.agent ?? 'claude')} session (its conversation stays resumable) and starts`
            : 'Starts'} ${name} in the same project. ${name} gets the conversation, the worktree it worked in and the git state as a file, and continues from your last request.`), h('div', { class: 'row' }, button('Cancel', closeModal), hidden
        ? h('button', { class: 'danger', onclick: () => void go(true) }, 'Hand over anyway')
        : h('button', { class: 'primary', onclick: () => void go(false) }, `Continue with ${name}`)));
}
/** Update the local cache immediately; a failed preference save must not cause a duplicate start. */
function rememberStarted(result) {
    if (result?.defaults_warning)
        toast(result.defaults_warning);
    if (result?.project_defaults) {
        state.project_session_defaults ??= {};
        state.project_session_defaults[baseProjectRef(result.project)] = result.project_defaults;
    }
}
let unconfirmedStart = '';
/** false = refused (toasted): the New session dialog stays open with the typed task */
async function start(project, task, title, opts = {}, agent = 'claude', remember = false, runtime = state.default_runtime ?? 'hole', worktree, images = [], current = () => true) {
    if (!current())
        return false;
    if (unconfirmedStart) {
        toast('A previous start has an unconfirmed outcome. Check the session list before starting again.', { label: 'Check sessions', run: () => { unconfirmedStart = ''; closeModal(); etag = ''; void poll(); } });
        return false;
    }
    if (!refHost(project) && localState.quiet?.active) {
        const a = localState.quiet.active;
        const requestKey = crypto.randomUUID();
        return new Promise((resolve) => {
            modalOver(`${a.title} has a quiet window for ${a.reason}`, h('p', {}, `${title || project} will start when the window ends. Nothing is lost; it stays queued until then.`), h('div', { class: 'row' }, button('Cancel', () => { closeModal(); resolve(false); }), h('button', { class: 'primary', onclick: (e) => {
                    const submit = e.currentTarget;
                    submit.disabled = true;
                    watcher.disconnect();
                    closeModal();
                    void call('POST', '/api/quiet', { action: 'queue_start', project, task, title, opts, agent, runtime, worktree, ...(images.length ? { images } : {}), remember_for_project: remember, request_key: requestKey })
                        .then(async () => { etag = ''; await poll(); resolve(true); toast('Session queued until the quiet window ends.'); })
                        .catch(error => { if (!(error instanceof ApiError))
                        unconfirmedStart = project; resolve(false); toast(String(error)); });
                } }, 'Wait until the window ends')));
            const gate = topLayer();
            const watcher = new MutationObserver(() => { if (!gate?.isConnected) {
                watcher.disconnect();
                resolve(false);
            } });
            watcher.observe(overlay, { childList: true });
        });
    }
    try {
        if (worktree) {
            const made = (await api.gitWorktree(project, worktree)).data;
            if (!made?.key)
                throw new Error('the worktree was not created');
            if (made.warning)
                toast(made.warning); // B2: a live session that does not shield it
            project = made.key;
        }
        if (!current())
            return false;
        const r = await api.create(project, task, title, opts, agent, remember, false, runtime, images);
        if (remember && !localMvp())
            writeStore('piper.runtime.' + baseProjectRef(project), runtime);
        rememberStarted(r.data);
        etag = '';
        const id = r.data?.id;
        if (id)
            addStarted = id;
        if (id && session(id))
            select(id);
        else if (id)
            pendingSelect = id; // the next poll lists it
        return true;
    }
    catch (e) {
        if (refHost(project) && (!(e instanceof ApiError) || e.status >= 500)) {
            unconfirmedStart = project;
            toast('Start outcome on ' + machineCaption(project) + ' is not confirmed. It may already be running; check the session list before repeating.', { label: 'Check sessions', run: () => { unconfirmedStart = ''; closeModal(); etag = ''; void poll(); } });
        }
        else
            toast(String(e instanceof Error ? e.message : e));
        return false;
    }
}
/** sessions.START_OPTS in the new-session dialog: what hole gets and why it weakens the sandbox */
const START_OPT_TEXT = {
    docker: {
        label: 'Docker (DinD)', hint: 'hole --with-docker',
        off: 'Turning it off drops the containers and images inside DinD.',
        warn: 'A privileged container with a Docker daemon (rootless inside) runs next to the sandbox - defence in depth, not a hard boundary. Only when the session really needs docker (docker compose, Testcontainers).',
    },
    unrestricted: {
        label: 'Unfiltered network', hint: 'hole -u',
        warn: 'The egress filter will be off: the sandbox reaches anywhere, GitLab and internal services included, and the allowed domains stop applying.',
    },
    idea: {
        label: 'IntelliJ MCP', hint: 'idea tools via host.internal',
        warn: 'IDEA runs on the host and offers execute_terminal_command, run configurations and file access: the session can run code outside the sandbox and read files the hidden-path filter withholds. IDEA must be running with Settings > Tools > MCP Server.',
    },
};
function startOptsBox() {
    let targetId = '', project = '', carriedAgent;
    let runtime = localState.default_runtime ?? 'hole';
    // All projects (sessions.WORKSPACE) runs Direct only: the choice made before it comes back when another project is picked
    let allProjects = false, beforeAll = runtime;
    const target = () => hosts.get(targetId)?.snapshot ?? localState;
    const draftsByHost = new Map();
    const drafts = () => { let d = draftsByHost.get(targetId); if (!d) {
        d = startOptionsDrafts(target().project_session_defaults ?? {}, target().start_opts_default ?? []);
        draftsByHost.set(targetId, d);
    } return d; };
    let draft = drafts()('');
    const resolved = new WeakSet();
    const preferred = new WeakSet();
    const availability = () => targetId && hosts.get(targetId)?.online ? hosts.get(targetId)?.snapshot?.agent_availability : undefined;
    const codexOn = () => !!targetId || moduleOn(target(), 'codex');
    const currentAgent = () => codexOn() ? draft.agent : 'claude';
    const canStart = () => availability()?.[currentAgent()] !== false;
    const agentStatus = h('span', { class: 'wk-agent-status mut small', 'aria-live': 'polite' });
    const agentNote = h('div', { class: 'wk-host-status wk-agent-note hidden', role: 'status' }, h('span', { class: 'mut small' }));
    const seg = h('div', { class: 'wk-agent seg', role: 'radiogroup', 'aria-label': 'Agent' });
    const agentBtns = ['claude', 'codex'].map(agent => h('button', { type: 'button', role: 'radio', 'data-agent': agent, onclick: () => { draft.agent = agent; carriedAgent = agent; preferred.add(draft); resolved.add(draft); sync(); } }, agent === 'claude' ? 'Claude' : 'Codex'));
    seg.append(...agentBtns);
    const runtimeEl = h('div', { class: 'seg wk-runtime', role: 'radiogroup', 'aria-label': 'Sandbox' });
    const runtimeBtns = ['hole', 'direct'].map(value => h('button', { type: 'button', role: 'radio', onclick: () => { runtime = value; sync(); } }, value === 'hole' ? 'Hole' : 'Direct'));
    const directOnly = h('span', { class: 'wk-direct-only mut small hidden' }, 'Direct');
    runtimeEl.append(...runtimeBtns, directOnly);
    const el = h('details', { class: 'startopts', open: true }, h('summary', { tabindex: '-1', onclick: (e) => e.preventDefault() }, h('span', { class: 'so-title wk-label' }, hosts.size ? 'Options' : 'Sandbox')));
    const choices = h('div', { class: 'so-choices' });
    const nativeText = h('span', {});
    const nativeNote = h('p', { class: 'mut small so-native hidden' }, fi('shield-off'), nativeText);
    const rebuildEl = h('p', { class: 'so-rebuild mut small hidden' }, 'Image rebuild at this start · ', h('button', { class: 'link small', type: 'button', onclick: () => void setRebuild(false).then(syncRb) }, 'Cancel rebuild'));
    function syncRb() { const armed = rebuildArmed(); rebuildEl.classList.toggle('hidden', !armed || !!targetId || runtime === 'direct'); }
    const body = h('div', { class: 'so-body' }, h('div', { class: 'so-line' }, choices, nativeNote), rebuildEl);
    const unavailable = h('p', { class: 'so-agent-note mut small hidden' }, 'Codex is switched off. This session uses Claude.');
    body.append(unavailable);
    el.append(body);
    const optionInputs = new Map();
    for (const key of Object.keys(START_OPT_TEXT)) {
        const cb = h('input', { type: 'checkbox' });
        cb.addEventListener('change', () => { if (cb.checked)
            draft.opts[key] = true;
        else
            delete draft.opts[key]; });
        optionInputs.set(key, cb);
        choices.append(h('label', { class: 'so-choice' }, cb, key === 'docker' ? 'Docker' : START_OPT_TEXT[key].label));
    }
    const remember = h('input', { type: 'checkbox', checked: true });
    remember.addEventListener('change', () => { draft.remember = remember.checked; });
    const rememberEl = h('label', { class: 'so-remember small', title: 'Saved when the session starts. Untick for a one-time choice.' }, remember, h('span', {}, 'Remember', h('span', { class: 'so-rem-long' }, ' for this project')));
    function sync() {
        const ssh = hosts.get(targetId)?.host.mode === 'ssh';
        const fixed = ssh || allProjects;
        if (localMvp())
            runtime = 'hole';
        else if (fixed)
            runtime = 'direct';
        const available = availability();
        if (project && targetId && !resolved.has(draft)) {
            const savedAgent = target().project_session_defaults?.[baseProjectRef(project)]?.agent;
            draft.agent = availableAgent(draft.agent, available, preferred.has(draft) || !!carriedAgent, savedAgent);
            if (savedAgent || carriedAgent)
                preferred.add(draft);
            if (available?.claude || available?.codex || preferred.has(draft))
                resolved.add(draft);
        }
        const missing = ['claude', 'codex'].filter(a => available?.[a] === false);
        agentStatus.textContent = markBidi(missing.length === 2 ? 'none installed' : missing.length ? agentName(missing[0]) + ' not installed' : '');
        const name = hosts.get(targetId)?.host.label ?? 'Server';
        const chosenMissing = !!project && !canStart();
        agentNote.classList.toggle('hidden', !chosenMissing);
        const other = currentAgent() === 'claude' ? 'codex' : 'claude';
        agentNote.firstChild.textContent = markBidi(missing.length === 2
            ? `Neither Claude nor Codex is installed on ${name}. Install one there — Piper picks it up automatically.`
            : `${agentName(currentAgent())} is no longer installed on ${name}. Your choice is kept — install ${agentName(currentAgent())} there${available?.[other] ? ' or switch to ' + agentName(other) : ''}. Piper notices it automatically.`);
        agentBtns.forEach((b, i) => { const now = b.dataset.agent === currentAgent(); b.classList.toggle('on', now); b.setAttribute('aria-checked', String(now)); b.tabIndex = now ? 0 : -1; b.disabled = !project || available?.[b.dataset.agent] === false || i === 1 && !codexOn(); b.hidden = i === 1 && !codexOn(); });
        runtimeBtns.forEach((b, i) => { const now = runtime === (i === 0 ? 'hole' : 'direct'); b.classList.toggle('on', now); b.setAttribute('aria-checked', String(now)); b.tabIndex = now ? 0 : -1; b.disabled = fixed || (localMvp() && i === 1); b.hidden = b.disabled; });
        directOnly.classList.toggle('hidden', !fixed);
        runtimeEl.classList.toggle('direct-only', fixed);
        nativeText.textContent = markBidi(allProjects ? `All projects runs Direct: the agent works in your account on ${targetId ? name : 'this computer'} with its native permissions and reads every project folder, configuration and secrets included.` : targetId ? `Direct: the agent works in your account on ${name} without the Hole sandbox.${ssh ? ` ${name} is SSH only; for Hole, add it again with Piper service.` : ''}` : 'No Hole sandbox: the agent runs in your account with its native permissions.');
        choices.classList.toggle('hidden', localMvp() || runtime === 'direct');
        nativeNote.classList.toggle('hidden', runtime !== 'direct');
        unavailable.classList.toggle('hidden', !project || codexOn() || draft.agent !== 'codex');
        const enforced = new Set(target().start_opts_enforced ?? []);
        for (const [key, cb] of optionInputs) {
            cb.checked = !!project && (!!draft.opts[key] || enforced.has(key));
            cb.disabled = !project || enforced.has(key);
            cb.closest('label').title = markBidi(enforced.has(key) ? 'Enabled globally' : START_OPT_TEXT[key].hint);
            cb.closest('label').hidden = key === 'idea' && !!targetId;
        }
        remember.checked = draft.remember;
        remember.disabled = !project;
        rememberEl.style.display = allProjects ? 'none' : '';
        syncRb();
    }
    for (const group of [seg, runtimeEl])
        group.addEventListener('keydown', e => { if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight')
            return; e.preventDefault(); const buttons = [...group.querySelectorAll('button:not(:disabled)')].filter(b => !b.hidden); const next = buttons.find(b => b !== document.activeElement); next?.click(); next?.focus(); });
    return { el, seg, agentStatus, agentNote, canStart, runtimeEl, rememberEl, host(id, preserveAgent = false) { carriedAgent = preserveAgent ? carriedAgent ?? (preferred.has(draft) ? draft.agent : undefined) : undefined; targetId = id; project = ''; runtime = hosts.get(id)?.host.mode === 'ssh' ? 'direct' : target().default_runtime ?? (id ? 'direct' : 'hole'); draft = drafts()(''); if (carriedAgent)
            draft.agent = carriedAgent; allProjects = false; sync(); }, lockDirect(on) { if (on === allProjects)
            return; if (on)
            beforeAll = runtime;
        else
            runtime = beforeAll; allProjects = on; sync(); }, load(key) { if (key !== project) {
            project = key;
            draft = drafts()(key);
            if (carriedAgent)
                draft.agent = carriedAgent;
            const saved = readStore('piper.runtime.' + baseProjectRef(key));
            if (saved === 'hole' || saved === 'direct')
                runtime = saved;
        } sync(); }, value: () => localMvp() || runtime === 'direct' ? {} : Object.fromEntries(Object.entries(draft.opts).filter(([k]) => k !== 'idea' || !targetId)), agent: currentAgent, runtime: () => runtime, remember: () => !allProjects && draft.remember };
}
/** no session and nothing to fix: the empty main area starts the first session and shows the first steps
 * . The tips go once any session exists; "n modules are off" keeps the gallery findable. */
function emptyHub(chooseSessions) {
    const local = localMvp();
    const TIPS = [
        ['Needs you comes first', 'The queue puts what waits for you on top: an answer, an approval card, a blocked start.'],
        ['⌘K does everything', 'New session, any view, any project' + (local ? '' : ', Setup') + '. Type what you mean.'],
        ['Changes, commit, push', 'The context panel shows the diff of a session; commit and push without leaving the page.'],
    ];
    const projects = state.projects.filter((p) => p.exists);
    const fresh = !state.sessions.some((x) => !x.hidden);
    const off = offModules(state.features);
    const shown = projects.length <= 6 ? projects : projects.slice(0, 5); // "+ 1 more" would only hide one
    const more = projects.length - shown.length;
    return h('div', { class: 'empty hub' }, offerCard(extDeps), h('h1', {}, fresh ? 'Start your first session' : 'No session'), h('p', {}, fresh ? 'Pick a project on ' + machineCaption() + (local ? ' to start a session in a Hole sandbox.'
        : '. Choose direct execution with the native agent login, or a Hole sandbox when it is installed.')
        : chooseSessions ? 'Open a session from the list, or start a new one.'
            : on('agent') ? 'Start a new session in a project, or start the Global agent.' : 'Start a new session in a project.'), projects.length ? h('div', { class: 'hub-projects' }, ...shown.map((p) => h('button', { class: 'pill', title: p.path, onclick: () => newSessionDialog(false, undefined, p.key) }, p.title || rawProjectKey(p.key))), more > 0 ? h('button', { class: 'link small', onclick: () => newSessionDialog() }, `+ ${more} more…`) : null) : null, h('div', { class: 'hub-start' }, h('button', { class: 'primary', onclick: () => newSessionDialog() }, '+ New session'), h('button', { class: 'link', onclick: () => showResume() }, 'Resume a conversation…'), chooseSessions && on('grid') ? h('button', { class: 'link', onclick: () => gridChooser() }, 'Choose panes…') : null), fresh ? h('div', { class: 'hub-tips' }, h('div', { class: 'tlabel-text' }, 'THE FIRST 10 MINUTES'), h('div', { class: 'hub-tip-row' }, ...(local ? TIPS.slice(0, 2) : TIPS).map(([t, d]) => h('div', { class: 'hub-tip' }, h('b', {}, kbd(t)), h('span', { class: 'mut small' }, d))))) : null, local ? null : h('div', { class: 'hub-links' }, off ? h('button', { class: 'link small', onclick: () => setView('setup') }, `${off} module${off === 1 ? ' is' : 's are'} off - see what they do ›`) : null, h('button', { class: 'link small', onclick: () => setView('setup') }, 'Installation check & features')));
}
/** W15: the Start work dialog on Resume conversation; `initial` = the conversation to select */
function showResume(initial = '') {
    startWork('resume', { initial });
}
/** Keep keyboard navigation inside a start dialog; its inner pickers handle Escape first. */
function startDialogFocus(root) {
    root.addEventListener('keydown', (e) => {
        if (e.key !== 'Tab')
            return;
        const targets = Array.from(root.querySelectorAll('button:not(:disabled), input:not(:disabled), textarea, select:not(:disabled), [tabindex="0"]'))
            .filter((el) => el.tabIndex >= 0 && el.getClientRects().length > 0);
        if (!targets.length)
            return;
        if (e.shiftKey && document.activeElement === targets[0]) {
            e.preventDefault();
            targets.at(-1).focus();
        }
        else if (!e.shiftKey && document.activeElement === targets.at(-1)) {
            e.preventDefault();
            targets[0].focus();
        }
    });
}
/** W15: one dialog for "what do I work on" (IntelliJ's New Project / Get from VCS). F02 (9.82): two tabs on top,
 *  New session ⌥1 · Resume conversation ⌥3; the issue kind is no tab - a pasted issue / MR URL fills the task,
 *  ⌥2 (or the link under the task) opens the issue picker. New ↔ issue is one form (project and task stay);
 *  Resume's pane is built once and keeps its search, its "New conversation…" switches to New with the project. */
function startWork(kind, o = {}) {
    const kinds = workKinds(on('gitlab'), on('github'));
    const form = sessionPane(kind === 'issue', undefined, o.pick ?? '');
    const formEl = h('div', { class: 'wk-pane' }, ...form.nodes);
    const body = h('div', { class: 'wk-body' });
    let resumeEl = null;
    const tabs = kinds.filter((k) => k.id !== 'issue');
    const items = tabs.map((k) => h('button', { class: 'wk-kind', type: 'button', role: 'tab', onclick: () => show(k.id) }, h('span', { class: 'wk-l' }, k.id === 'resume' ? 'Resume' : k.label, k.id === 'resume' ? h('span', { class: 'wk-resume-long' }, ' conversation') : null), h('kbd', { class: 'wk-key' }, kbd(k.id === 'resume' ? '⌥3' : '⌥1'))));
    const root = h('div', { class: 'workdlg' }, h('nav', { class: 'wk-tabs', role: 'tablist', 'aria-label': 'Kind of work' }, ...items, h('button', { class: 'icon wk-close', 'aria-label': 'Close dialog', onclick: () => form.close() }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }))), body);
    unsentStartDraft = () => root.isConnected && form.dirty();
    const show = (k, project) => {
        items.forEach((b, i) => {
            const now = tabs[i].id === k || (k === 'issue' && tabs[i].id === 'new');
            b.classList.toggle('on', now);
            b.setAttribute('aria-selected', String(now));
        });
        root.closest('.modal')?.setAttribute('aria-label', k === 'resume' ? 'Resume conversation' : 'New session');
        if (k !== 'resume') {
            body.replaceChildren(formEl);
            if (project)
                form.choose(project);
            form.issue(k === 'issue');
            return;
        }
        if (resumeEl) {
            body.replaceChildren(resumeEl);
            resumeEl.querySelector('input[type="search"]')?.focus();
            return;
        }
        const pane = h('div', { class: 'wk-pane wk-resume' });
        resumeEl = pane;
        body.replaceChildren(pane);
        resumePicker({ modal, closeModal, mount: (r) => pane.append(r),
            host: o.initial ? refHost(o.initial) : form.host(),
            newSession: (p, host) => { show('new'); void form.onHost(host ?? refHost(p), p); },
            switchTo: (id) => { const s = session(id); const to = s?.claude_session && !s.moved ? switchTarget(s, on('codex'), remoteAgents(s.id)) : null; return to && agentName(to); },
            switchAgent: (id) => { const s = session(id); if (s)
                confirmSwitch(s); },
            resumeBlocked: (id) => movedReason(session(id)),
            phone: () => phoneShell(),
            opened: (id) => {
                etag = '';
                if (session(id))
                    openSession(id);
                else
                    pendingSelect = id;
            },
        }, o.initial ?? '');
    };
    root.addEventListener('keydown', (e) => {
        const i = kindKey(e);
        const k = i === null ? undefined : ['new', 'issue', 'resume'][i];
        if (!k || !kinds.some((x) => x.id === k))
            return; // ⌥2 only with an issue module
        e.preventDefault();
        e.stopPropagation();
        show(k);
    });
    startDialogFocus(root);
    modal('Start work', root);
    show(kinds.some((k) => k.id === kind) ? kind : 'new');
}
/** W8: the newest ended session linked to issue `iid` of GitLab project `gl` that has a conversation to resume */
function resumableFor(gl, iid) {
    return state.sessions.filter((x) => !x.hidden && x.issue?.gl === gl && x.issue.iid === iid && x.issue.type === 'issue'
        && ['blocked', 'error', 'exited'].includes(x.state) && !!x.claude_session)
        .sort((a, b) => b.created - a.created)[0];
}
/** + Session, ⌘K, the hub: Start work on New session (or From a GitLab issue); the inbox prefill keeps its own
 *  single-pane dialog - the kind is given */
function newSessionDialog(fromIssue = false, prefill, pick = '') {
    if (!prefill)
        return startWork(fromIssue ? 'issue' : 'new', { pick });
    const pane = sessionPane(false, prefill, '');
    const root = h('div', { class: 'workdlg' }, h('div', { class: 'wk-tabs' }, h('h3', { class: 'wk-heading' }, 'New session'), h('span', { class: 'grow' }), h('button', { class: 'icon wk-close', 'aria-label': 'Close dialog', onclick: () => pane.close() }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }))), h('div', { class: 'wk-pane' }, ...pane.nodes));
    startDialogFocus(root);
    unsentStartDraft = () => root.isConnected && pane.dirty();
    modal(`New session: ${prefill.title}`, root);
    pane.focus();
}
/** The compact session launcher keeps project selection, task drafts and start options independent. */
function sessionPane(fromIssue, prefill, pick) {
    let targetId = refHost(prefill?.project || pick || (session(active)?.hidden ? '' : active));
    if (prefill)
        targetId = '';
    let projects = state.projects.filter(p => p.exists && refHost(p.key) === targetId);
    let hostLoading = false;
    let hostSeq = 0;
    let carryTaskAcrossHost = false;
    const forge = on('gitlab') || on('github');
    const filter = h('input', { id: 'new-session-project-search', type: 'search', placeholder: 'Search projects…', autocomplete: 'off',
        role: 'combobox', 'aria-label': 'Search projects', 'aria-expanded': 'true', 'aria-controls': 'new-session-projects' });
    const list = h('div', { class: 'plist', id: 'new-session-projects', role: 'listbox', 'aria-label': 'Projects' });
    const projectName = h('span', { class: 'name', id: 'new-session-project-name' });
    const projectRunning = h('span', { class: 'wk-running' });
    const projectButton = h('button', { class: 'wk-project', type: 'button', role: 'combobox', id: 'new-session-project', 'aria-labelledby': 'new-session-project-label new-session-project-name',
        'aria-haspopup': 'listbox', 'aria-controls': 'new-session-projects', 'aria-expanded': 'false' }, h('i', { class: 'fi fi-dir', 'aria-hidden': 'true' }), projectName, projectRunning, h('i', { class: 'fi fi-chev-d', 'aria-hidden': 'true' }));
    const pickerPath = h('div', { id: 'new-session-picker-path', class: 'wk-pop-path', hidden: true });
    const selectedPath = h('div', { id: 'new-session-selected-path', class: 'wk-project-path', hidden: true });
    filter.setAttribute('aria-describedby', pickerPath.id);
    projectButton.setAttribute('aria-describedby', selectedPath.id);
    const popover = h('div', { class: 'wk-project-pop wk-project-choice-pop hidden' }, h('div', { class: 'wk-search' }, h('span', { class: 'wk-sico', 'aria-hidden': 'true' }, h('i', { class: 'fi fi-search' })), filter), list, pickerPath, h('p', { class: 'wk-pop-keys' }, kbd('↑↓ move · Home/End · ⏎ choose · Esc close', 'Ctrl')));
    const projectField = h('div', { class: 'wk-project-field' }, h('label', { class: 'wk-label', id: 'new-session-project-label', for: 'new-session-project' }, 'Project'), projectButton, selectedPath, popover);
    const projectAdded = h('div', { class: 'wk-project-create-added hidden', role: 'status' });
    projectField.append(projectAdded);
    const task = h('textarea', { id: 'new-session-task', rows: 4, placeholder: forge ? 'Describe a task or paste an issue / MR URL…' : 'Describe the task (optional)…' });
    let imageDraft = { files: [], error: '' };
    const imageBox = h('div', { class: 'wk-images hidden', 'aria-label': 'Attached images' });
    const issueBox = h('div', { class: 'issues hidden' });
    const refEl = h('div', { class: 'wk-ref hidden' });
    const opts = startOptsBox();
    opts.host(targetId);
    const where = whereBox(() => draw(), () => attachedTitle || task.value);
    const startButton = h('button', { class: 'primary wk-start', type: 'button', title: kbd('⌘⏎ start', 'Ctrl'), onclick: () => launch() }, 'Start session', h('kbd', {}, kbd('⌘⏎', 'Ctrl')));
    let checkout = prefill?.project ?? pick;
    let chosen = baseProjectRef(checkout);
    let picked = false; // the human picked `chosen` in this dialog: a pasted URL no longer switches it (refSwitch)
    let title = prefill?.title ?? '';
    let attachedTask = '';
    let attachedTitle = '';
    let resumeId = '';
    let refUrl = '';
    let refTitle = false;
    let refSeq = 0;
    let cursor = 0;
    let issuesOf = '';
    let issueSearch = ''; // an issue URL of another project typed in the picker: it moves there with the URL
    let launching = false;
    const busyText = h('span', {});
    const busy = h('span', { class: 'wk-busy hidden', role: 'status', 'aria-live': 'polite' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), busyText);
    const unmapped = new Set();
    const draftsByProject = new Map();
    if (prefill)
        task.value = prefill.task;
    const issueLink = forge && !prefill ? h('button', { class: 'ghost small wk-issuelink', type: 'button', onclick: () => setIssues(!fromIssue) }) : null;
    const content = h('div', { class: 'wk-form' });
    // All projects (sessions.WORKSPACE): the first row when the host starts it; never for an inbox prefill (its own launch)
    const allKey = () => scoped(targetId, 'project', 'workspace');
    const isAll = (key) => !!key && key === allKey() && allOffered();
    const allOffered = () => !prefill && !!(targetId ? hosts.get(targetId)?.snapshot : localState)?.workspace_session;
    const allRow = () => ({ key: allKey(), title: 'All projects', path: projectsRoot(projects.map(p => p.path)), gitlab: [], exists: true });
    const matches = (text) => !filter.value || text.toLowerCase().includes(filter.value.toLowerCase());
    const visible = () => [...(allOffered() && matches('All projects\nevery project') ? [allRow()] : []),
        ...projects.filter((p) => matches(rawProjectKey(p.key) + '\n' + p.path))];
    const rowOf = (key) => isAll(key) ? allRow() : projects.find(p => p.key === key);
    const trackerAvailable = () => !!chosen && !isAll(chosen) && !unmapped.has(chosen) && state.projects.find((p) => p.key === chosen)?.issue_tracker !== false;
    function syncPickerPath() {
        const p = visible()[cursor] ?? rowOf(chosen);
        pickerPath.textContent = markBidi(p?.path ?? '');
        pickerPath.hidden = !p?.path;
        const selected = rowOf(chosen);
        selectedPath.textContent = markBidi(selected?.path ?? '');
        selectedPath.hidden = !selected?.path || !popover.classList.contains('hidden');
    }
    function revealProjectPicker() {
        if (!popover.isConnected || popover.classList.contains('hidden'))
            return;
        const f = content.getBoundingClientRect(), p = projectField.getBoundingClientRect();
        if (p.bottom > f.bottom - 20)
            content.scrollTop += Math.min(p.bottom - f.bottom + 20, Math.max(0, p.top - f.top - 18));
    }
    /** Typed a search and left it (Tab, a click elsewhere) without a pick: the highlighted match - the first one
     *  unless the arrows moved - is the project. Esc and an empty search keep the current choice. */
    function takeTyped() {
        if (popover.classList.contains('hidden') || !filter.value.trim())
            return;
        const vis = visible(), p = vis[cursor] ?? vis[0];
        if (p && p.key !== chosen)
            chooseProject(p.key, false, true);
    }
    function closeProjects(focus = true) {
        popover.classList.add('hidden');
        projectButton.setAttribute('aria-expanded', 'false');
        syncPickerPath();
        if (focus)
            projectButton.focus();
    }
    function drawList() {
        clear(list);
        const vis = visible();
        cursor = Math.max(0, Math.min(cursor, vis.length));
        vis.forEach((p, i) => {
            const all = isAll(p.key);
            const running = state.sessions.filter((s) => s.kind === (all ? 'workspace' : 'project') && s.project === p.key && !s.hidden && LIVE.has(s.state)).length;
            list.append(h('button', { id: `new-session-project-${i}`, type: 'button', role: 'option', tabindex: -1,
                class: 'pitem' + (p.key === chosen ? ' active' : '') + (i === cursor ? ' cursor' : ''), 'aria-label': `${rawProjectKey(p.key)} · ${p.path}`, 'data-project': p.key, 'aria-selected': String(p.key === chosen),
                onpointermove: (event) => { const pointer = event; if (!pointer.movementX && !pointer.movementY)
                    return; cursor = i; list.querySelector('.cursor')?.classList.remove('cursor'); document.getElementById(`new-session-project-${i}`)?.classList.add('cursor'); filter.setAttribute('aria-activedescendant', `new-session-project-${i}`); syncPickerPath(); },
                onclick: () => { chooseProject(p.key, false, true); closeProjects(false); if (fromIssue)
                    openIssues();
                else
                    task.focus(); } }, h('i', { class: 'fi fi-check', 'aria-hidden': 'true' }), h('span', { class: 'name' }, all ? p.title : rawProjectKey(p.key)), running ? h('span', { class: 'mut small' }, `${running} running`) : all ? h('span', { class: 'mut small' }, `Direct · ${projects.length} project${projects.length === 1 ? '' : 's'}`) : null));
            if (all && vis.length > 1)
                list.append(h('div', { class: 'wk-project-create-divider', role: 'separator' }));
        });
        filter.setAttribute('aria-activedescendant', cursor === vis.length ? 'new-session-project-create' : `new-session-project-${cursor}`);
        if (!vis.length)
            list.append(h('p', { class: 'mut small' }, projects.length ? markBidi(`No project matches “${filter.value}”.`) : 'No projects configured.'));
        if (!vis.length && !targetId && !hostLoading)
            list.append(h('button', { type: 'button', class: 'pitem wk-manage-projects', onclick: manageProjects }, fi('dir'), h('span', { class: 'grow' }, 'Add a project in Settings → Projects')), h('p', { class: 'mut small' }, 'Your draft is kept; Back or Save returns here.'));
        if (!projects.length && !targetId)
            list.append(h('button', { type: 'button', onclick: async (e) => {
                    const button = e.currentTarget;
                    button.disabled = true;
                    try {
                        const r = await api.importProjects();
                        etag = '';
                        const fresh = await api.state('');
                        if (!content.isConnected)
                            return;
                        if (fresh.data)
                            projects = projectHosts(fresh.data).projects.filter(p => p.exists && refHost(p.key) === targetId);
                        drawList();
                        draw();
                        toast(`Added: ${r.data?.added.length ?? 0}`);
                    }
                    catch (error) {
                        toast(String(error instanceof Error ? error.message : error));
                    }
                    finally {
                        button.disabled = false;
                    }
                } }, 'Import projects'));
        const unavailable = hostLoading || !!targetId && hosts.get(targetId)?.online !== true || hosts.get(targetId)?.host.mode === 'ssh';
        list.append(h('div', { class: 'wk-project-create-divider', role: 'separator' }), h('button', { id: 'new-session-project-create', type: 'button', role: 'option', tabindex: -1,
            class: 'pitem wk-project-create-entry' + (cursor === vis.length ? ' cursor' : ''), 'aria-selected': 'false', disabled: unavailable,
            title: unavailable ? 'Connect to a Piper server to create projects there.' : undefined, onclick: createProject }, fi('plus'), h('span', { class: 'grow' }, 'Clone or create a project…'), h('span', { class: 'mut small' }, 'your task is kept')));
        syncPickerPath();
    }
    function manageProjects() {
        const before = new Set(projects.map(p => p.key));
        const query = filter.value;
        const oldParent = settings.el.parentNode;
        const oldNext = settings.el.nextSibling;
        const section = settings.el.querySelector('.st-sec')?.dataset.sid;
        const back = h('button', { type: 'button', class: 'ghost wk-project-back', onclick: closeModal }, fi('back'), 'Back');
        const editor = h('div', { class: 'wk-project-settings' }, settings.el);
        modalOver('Settings → Projects', editor);
        const layer = topLayer();
        const box = layer.querySelector('.modal');
        box.classList.add('wk-project-modal');
        box.prepend(back);
        const saved = (event) => { if (event.detail === 'projects' && topLayer() === layer)
            closeModal(); };
        settings.el.addEventListener('settings-saved', saved);
        layer.addEventListener('close', () => {
            settings.el.removeEventListener('settings-saved', saved);
            if (oldParent)
                oldParent.insertBefore(settings.el, oldNext?.parentNode === oldParent ? oldNext : null);
            else
                settings.el.remove();
            if (section)
                settings.show(section);
            if (!content.isConnected)
                return;
            void api.state('').then(fresh => {
                if (!content.isConnected)
                    return;
                if (fresh.data)
                    projects = projectHosts(fresh.data).projects.filter(p => p.exists && refHost(p.key) === targetId);
                const added = projects.filter(p => !before.has(p.key));
                if (added.length === 1) {
                    chooseProject(added[0].key, true);
                    closeProjects(false);
                    task.focus();
                }
                else {
                    filter.value = query;
                    drawList();
                    draw();
                    popover.classList.remove('hidden');
                    filter.focus();
                }
            }).catch(error => { toast(String(error instanceof Error ? error.message : error)); task.focus(); });
        }, { once: true });
        settings.show('projects');
    }
    function createProject() {
        const creationHost = targetId;
        const rootPath = projectsRoot(projects.map(p => p.path));
        let mode = 'clone';
        let source = /^(?:https?:\/\/|ssh:\/\/|[^\s]+@[^\s]+:)/.test(filter.value.trim()) ? filter.value.trim() : '';
        let locationParent = rootPath, pickerOpen = false, pickerError = '';
        let locationEdited = false, sourceTouched = !!source, running = false, cancelling = false, pollingJob = false, retry = false;
        let started = 0, timer = 0;
        let job = null;
        closeProjects(false);
        const urlInput = h('input', { id: 'project-create-url', class: 'mono', value: source, type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'https://example.com/acme/shop.git' });
        const locationInput = h('input', { id: 'project-create-location', class: 'mono', type: 'text', value: projectLocation(rootPath, source), autocomplete: 'off', spellcheck: 'false', placeholder: '/workspace/projects/shop' });
        const urlError = h('div', { class: 'st-err', id: 'project-create-url-error', role: 'alert' });
        const locationError = h('div', { class: 'st-err', id: 'project-create-location-error', role: 'alert' });
        urlInput.setAttribute('aria-describedby', 'project-create-url-error');
        locationInput.setAttribute('aria-describedby', 'project-create-location-error');
        const removeCredentials = h('button', { class: 'link small', type: 'button', onclick: () => {
                source = cleanProjectSource(source);
                urlInput.value = source;
                sourceTouched = true;
                sync();
                urlInput.focus();
            } }, 'Remove it from the URL');
        const urlField = h('div', { class: 'wk-project-create-field' }, h('label', { class: 'wk-label', for: urlInput.id }, 'Repository URL'), urlInput, h('p', { class: 'mut small' }, 'HTTPS or SSH (git@example.com:acme/shop.git). Sign-in uses your Git credentials or SSH key.'), urlError, removeCredentials);
        const locationHint = h('p', { class: 'mut small' });
        const browseLocation = h('button', { type: 'button', 'aria-label': 'Choose parent folder', onclick: () => void pickParentFolder() }, 'Browse…');
        const locationField = h('div', { class: 'wk-project-create-field' }, h('label', { class: 'wk-label', for: locationInput.id }, 'Location'), h('div', { class: 'row wk-project-create-location' }, locationInput, browseLocation), locationHint, locationError);
        const statusText = h('span', {});
        const progress = h('div', { class: 'wk-project-create-progress hidden', role: 'status', 'aria-live': 'polite', tabindex: -1 }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), statusText);
        const error = h('div', { class: 'st-err hidden', role: 'alert' });
        const back = h('button', { type: 'button', class: 'ghost wk-project-back wk-project-create-back', onclick: () => closeModal() }, fi('back'), 'Back');
        const cancel = h('button', { type: 'button', onclick: () => void cancelJob() }, 'Cancel');
        const submit = h('button', { type: 'submit', class: 'primary' }, 'Clone');
        const keyHint = h('span', { class: 'mut small grow' });
        const choices = h('div', { class: 'st-choices', role: 'radiogroup', 'aria-label': 'Project source' });
        const modeButtons = ['clone', 'empty'].map(value => {
            const control = h('button', { type: 'button', class: 'st-chip', role: 'radio', 'aria-checked': String(mode === value), onclick: () => pickMode(value) }, value === 'clone' ? 'Clone a repository' : 'Empty project');
            control.addEventListener('keydown', event => {
                if (!['ArrowLeft', 'ArrowRight'].includes(event.key))
                    return;
                event.preventDefault();
                pickMode(value === 'clone' ? 'empty' : 'clone');
            });
            choices.append(control);
            return control;
        });
        const form = h('form', { class: 'wk-project-create' }, h('p', { class: 'mut' }, 'Adds it to Projects and returns to your New session draft. Nothing starts until you click Start session.'), choices, urlField, locationField, progress, error, h('div', { class: 'row wk-project-create-foot' }, keyHint, cancel, submit));
        modalOver('New project', form);
        const layer = topLayer();
        const box = layer.querySelector('.modal');
        box.classList.add('wk-project-modal', 'wk-project-create-modal');
        box.prepend(back);
        function pickServerFolder(initial) {
            return new Promise(resolve => {
                let displayed = '', parent = '/', loading = false, generation = 0, finished = false;
                const hostLabel = creationHost ? hosts.get(creationHost)?.host.label || 'Server' : 'This computer';
                const pathInput = h('input', { class: 'mono', type: 'text', value: initial, 'aria-label': 'Folder path', autocomplete: 'off', spellcheck: 'false' });
                const pickerError = h('div', { class: 'st-err', role: 'alert' });
                const list = h('div', { class: 'wk-project-create-folders', 'aria-label': 'Subfolders' });
                const useText = h('span', { class: 'mut mono small grow' });
                const up = h('button', { type: 'button', class: 'icon', 'aria-label': 'Up one folder', onclick: () => void loadFolder(displayed ? parent : projectLocationParent(pathInput.value, '/')) }, fi('up'));
                const go = h('button', { type: 'button', onclick: () => void loadFolder(pathInput.value.trim()) }, 'Go');
                const use = h('button', { type: 'button', class: 'primary', disabled: true, onclick: () => {
                        if (!displayed || loading || use.disabled)
                            return;
                        finished = true;
                        resolve(displayed);
                        closeModal();
                    } }, 'Use folder');
                const picker = h('div', { class: 'wk-project-create wk-project-create-picker' }, h('p', { class: 'mut small row left' }, fi('server'), 'Folders on', h('span', { class: 'chip mono' }, hostLabel), '— filesystem of the selected Piper host'), h('div', { class: 'row wk-project-create-location' }, up, pathInput, go), pickerError, list, h('div', { class: 'row wk-project-create-foot' }, useText, h('button', { type: 'button', onclick: () => closeModal() }, 'Cancel'), use));
                modalOver('Choose parent folder', picker);
                const pickerLayer = topLayer();
                pickerLayer.querySelector('.modal').classList.add('wk-project-create-picker-modal');
                pickerLayer.addEventListener('close', () => { if (!finished) {
                    finished = true;
                    resolve(null);
                } }, { once: true });
                pickerLayer.addEventListener('keydown', event => {
                    if (event.key === 'Escape') {
                        event.preventDefault();
                        event.stopPropagation();
                        closeModal();
                    }
                });
                pickerLayer.addEventListener('click', event => { if (event.target === pickerLayer)
                    closeModal(); });
                pathInput.addEventListener('keydown', event => {
                    if (event.key === 'Enter') {
                        event.preventDefault();
                        void loadFolder(pathInput.value.trim());
                    }
                });
                pathInput.addEventListener('input', () => { use.disabled = loading || !displayed || pathInput.value.trim() !== displayed; });
                async function loadFolder(path) {
                    const own = ++generation;
                    loading = true;
                    use.disabled = true;
                    pickerError.textContent = markBidi('');
                    pathInput.setAttribute('aria-invalid', 'false');
                    list.replaceChildren(h('p', { class: 'mut small', role: 'status' }, h('span', { class: 'spinner' }), ' Loading folders…'));
                    up.disabled = path === '/';
                    try {
                        const result = (await api.projectDirectories(path, creationHost)).data;
                        if (finished || own !== generation)
                            return;
                        if (!result)
                            throw new Error('No folders returned');
                        displayed = result.path;
                        parent = result.parent;
                        pathInput.value = displayed;
                        useText.textContent = markBidi(`Uses ${displayed}`);
                        up.disabled = displayed === '/';
                        list.replaceChildren(...result.directories.map(folder => h('button', { type: 'button', class: 'pitem', onclick: () => void loadFolder(folder.path) }, fi('dir'), h('span', { class: 'grow' }, folder.name), fi('chev-r'))));
                        if (!result.directories.length)
                            list.append(h('p', { class: 'mut small' }, 'No subfolders here. You can still use this folder.'));
                        if (result.more)
                            list.append(h('p', { class: 'mut small' }, 'More folders exist. Enter a more specific path to open them.'));
                        use.disabled = false;
                    }
                    catch (error) {
                        if (finished || own !== generation)
                            return;
                        displayed = '';
                        useText.textContent = markBidi('');
                        list.replaceChildren();
                        pickerError.textContent = markBidi(error instanceof ApiError && error.status === 404 ? `This folder doesn't exist on ${hostLabel}.`
                            : error instanceof ApiError && error.status === 403 ? "Piper isn't allowed to open this folder." : 'The folders could not be loaded. Check the path and try Go again.');
                        pathInput.setAttribute('aria-invalid', 'true');
                    }
                    finally {
                        if (own === generation)
                            loading = false;
                    }
                }
                void loadFolder(initial);
                pathInput.focus();
            });
        }
        async function pickParentFolder() {
            if (running || pickerOpen)
                return;
            pickerOpen = true;
            pickerError = '';
            sync();
            const initial = projectLocationParent(locationInput.value, locationParent);
            try {
                const native = window.__piperNative;
                const parent = !creationHost && native?.pickDirectory && native.platform !== 'win32'
                    ? await native.pickDirectory(initial) : await pickServerFolder(initial);
                if (parent && layer.isConnected) {
                    locationParent = parent;
                    locationInput.value = pickedProjectLocation(locationInput.value, parent, source, locationEdited);
                }
            }
            catch {
                pickerError = "Couldn't open the folder picker.";
            }
            finally {
                pickerOpen = false;
                sync();
                if (layer.isConnected)
                    browseLocation.focus();
            }
        }
        function pickMode(value) {
            if (running)
                return;
            mode = value;
            sync();
            (value === 'clone' ? urlInput : locationInput).focus();
        }
        function sync() {
            const issue = projectSourceIssue(source);
            const path = locationInput.value.trim();
            layer.dataset.escBlocked = running ? '1' : '';
            urlField.classList.toggle('hidden', mode !== 'clone');
            modeButtons.forEach((control, index) => {
                const selected = index === (mode === 'clone' ? 0 : 1);
                control.classList.toggle('on', selected);
                control.setAttribute('aria-checked', String(selected));
                control.tabIndex = selected ? 0 : -1;
                control.disabled = running;
            });
            urlInput.disabled = locationInput.disabled = running;
            urlError.textContent = markBidi(sourceTouched ? issue.message : '');
            removeCredentials.classList.toggle('hidden', !issue.credentials);
            locationError.textContent = markBidi(pickerError || (path && !path.startsWith('/') ? 'Enter an absolute destination folder.' : ''));
            browseLocation.disabled = running || pickerOpen;
            locationHint.textContent = 'Absolute path to a new or empty folder. Browse… picks the parent folder; the project name is added for you.';
            submit.disabled = running || pickerOpen || !path.startsWith('/') || mode === 'clone' && !!issue.message;
            submit.classList.toggle('hidden', running);
            submit.textContent = retry ? 'Try again' : mode === 'clone' ? 'Clone' : 'Create project';
            back.classList.toggle('hidden', running);
            cancel.disabled = running && (!job || cancelling || !job.can_cancel);
            cancel.textContent = markBidi(running ? cancelling ? 'Cancelling…' : mode === 'clone' ? 'Cancel clone' : 'Cancel creation' : 'Cancel');
            keyHint.textContent = markBidi(running ? '' : `⏎ ${mode === 'clone' ? 'Clone' : 'Create project'} · Esc Back`);
            progress.classList.toggle('hidden', !running);
            if (running)
                statusText.textContent = markBidi(cancelling ? 'Cancelling…' : `${mode === 'clone' ? 'Cloning into' : 'Creating'} ${path}… ${Math.floor((performance.now() - started) / 1000)} s`);
        }
        async function complete(result) {
            running = false;
            window.clearInterval(timer);
            job = result;
            if (result.state !== 'done' || !result.key) {
                retry = true;
                error.textContent = markBidi(result.state === 'cancelled' ? result.message || 'Cancelled. Nothing was added to Projects.' : `${mode === 'clone' ? 'Clone failed' : 'Could not create'}: ${result.message || 'Check the destination before retrying.'}`);
                error.classList.remove('hidden');
                sync();
                return;
            }
            etag = '';
            try {
                if (creationHost)
                    await refreshHost(creationHost, remoteChanged);
                else {
                    const fresh = await api.state('');
                    if (fresh.data)
                        projects = projectHosts(fresh.data).projects.filter(p => p.exists && refHost(p.key) === creationHost);
                }
                if (creationHost)
                    projects = state.projects.filter(p => p.exists && refHost(p.key) === creationHost);
            }
            catch { /* the completed job proves registration; the normal state poll will refresh the list */ }
            if (!projects.some(project => project.key === result.key)) {
                projects = [...projects, { key: result.key, path: result.path, title: rawProjectKey(result.key), exists: true, source: 'projects.json', gitlab: [] }];
            }
            if (topLayer() === layer)
                closeModal();
            if (content.isConnected && targetId === creationHost) {
                chooseProject(result.key, true);
                closeProjects(false);
                projectAdded.textContent = mode === 'clone' ? 'Cloned · added to Projects' : 'Created · added to Projects';
                projectAdded.classList.remove('hidden');
                task.focus();
            }
            else
                toast(`Project ${rawProjectKey(result.key)} added`);
        }
        async function checkJob() {
            sync();
            if (!job || pollingJob || !running)
                return;
            pollingJob = true;
            try {
                const result = (await api.projectCreateJob(job.id, creationHost)).data;
                if (result) {
                    job = result;
                    if (result.state !== 'running')
                        await complete(result);
                    else
                        sync();
                }
            }
            catch (failure) {
                error.textContent = markBidi('Could not check project creation. Reconnecting…');
                error.classList.remove('hidden');
                if (failure instanceof ApiError && failure.status === 404) {
                    running = false;
                    window.clearInterval(timer);
                    retry = true;
                    error.textContent = markBidi('Progress is no longer available. Check Projects and the destination folder before retrying.');
                    sync();
                }
            }
            finally {
                pollingJob = false;
            }
        }
        async function cancelJob() {
            if (!running) {
                closeModal();
                return;
            }
            if (!job || cancelling)
                return;
            cancelling = true;
            sync();
            try {
                const result = (await api.projectCreateCancel(job.id, creationHost)).data;
                if (result && result.state !== 'running')
                    await complete(result);
            }
            catch {
                cancelling = false;
                error.textContent = markBidi('Cancellation could not be confirmed. Check the current progress and try again.');
                error.classList.remove('hidden');
                sync();
            }
        }
        form.addEventListener('submit', event => {
            event.preventDefault();
            if (submit.disabled || running)
                return;
            sourceTouched = true;
            running = true;
            cancelling = false;
            retry = false;
            job = null;
            started = performance.now();
            error.classList.add('hidden');
            sync();
            progress.focus();
            void api.projectCreate({ mode, path: locationInput.value.trim(), ...(mode === 'clone' ? { url: source.trim() } : {}) }, creationHost).then(async (response) => {
                if (!response.data)
                    throw new Error('Project creation returned no job.');
                job = response.data;
                if (job.state !== 'running')
                    await complete(job);
                else {
                    sync();
                    if (!cancel.disabled)
                        cancel.focus();
                    timer = window.setInterval(() => void checkJob(), 1000);
                }
            }).catch(failure => {
                running = false;
                retry = true;
                window.clearInterval(timer);
                error.textContent = markBidi(failure instanceof ApiError ? failure.message : 'Project creation could not be confirmed. Check Projects and the destination folder before retrying.');
                error.classList.remove('hidden');
                sync();
            });
        });
        urlInput.addEventListener('input', () => {
            source = urlInput.value;
            sourceTouched = true;
            if (!locationEdited)
                locationInput.value = projectLocation(locationParent, source);
            sync();
        });
        urlInput.addEventListener('blur', () => { if (projectSourceIssue(source).credentials)
            urlInput.value = maskedProjectSource(source); });
        urlInput.addEventListener('focus', () => { urlInput.value = source; });
        locationInput.addEventListener('input', () => { locationEdited = true; pickerError = ''; locationParent = projectLocationParent(locationInput.value, locationParent); sync(); });
        layer.addEventListener('keydown', event => {
            if (event.key !== 'Escape')
                return;
            event.preventDefault();
            event.stopPropagation();
            if (!running)
                closeModal();
        });
        sync();
        urlInput.focus();
    }
    function openProjects() {
        filter.value = '';
        cursor = Math.max(0, projects.findIndex((p) => p.key === chosen));
        drawList();
        popover.classList.remove('hidden');
        projectButton.setAttribute('aria-expanded', 'true');
        syncPickerPath();
        // A phone opens the list without its keyboard: the keyboard squeezed the list, and the tap that closed it
        // moved the layout under the finger onto a neighbouring row. Tapping Search brings the keyboard.
        if (!matchMedia('(pointer: coarse)').matches)
            filter.focus({ preventScroll: true });
        else
            projectButton.focus({ preventScroll: true });
        list.querySelector('.cursor')?.scrollIntoView({ block: 'nearest' });
        requestAnimationFrame(revealProjectPicker);
    }
    function syncAttachment() {
        where.suggest(); // 9.145: an attached issue names the new worktree (#iid title)
        refEl.replaceChildren();
        refEl.classList.toggle('hidden', !attachedTask);
        if (!attachedTask)
            return;
        const num = /^#\d+ /.exec(attachedTitle)?.[0] ?? '';
        refEl.append(h('span', { class: 'chip wk-refchip', title: attachedTitle }, num ? h('b', {}, num.trim()) : null, ' ' + attachedTitle.slice(num.length)), h('button', { class: 'link small wk-unref', type: 'button', 'aria-label': 'Remove issue', onclick: () => {
                if (task.value === attachedTask)
                    task.value = '';
                attachedTask = attachedTitle = title = resumeId = '';
                syncAttachment();
            } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
        const prev = resumeId ? session(resumeId) : undefined;
        if (prev)
            refEl.append(h('button', { class: 'link small', type: 'button', disabled: !!prev.moved, title: movedReason(prev), onclick: () => void api.continueSession(prev.id, taskValue()).then(() => {
                    closeModal();
                    etag = '';
                    openSession(prev.id);
                }).catch((e) => toast(`Could not resume the session: ${String(e instanceof Error ? e.message : e)}`)) }, `Resume ${prev.title} instead`));
    }
    function draw(refreshBranches = false) {
        const all = isAll(chosen);
        projectName.textContent = markBidi(all ? 'All projects' : chosen ? rawProjectKey(chosen) : hostLoading ? 'Loading projects…' : 'Choose a project…');
        const running = state.sessions.filter(s => s.project === chosen && !s.hidden && LIVE.has(s.state)).length;
        projectRunning.textContent = markBidi(running ? `${running} running` : '');
        projectButton.removeAttribute('title');
        syncPickerPath();
        projectButton.disabled = launching || hostLoading || !!targetId && hosts.get(targetId)?.online !== true;
        const hasCheckout = !all && hosts.get(targetId)?.host.mode !== 'ssh';
        where.load(hasCheckout ? chosen : '', hasCheckout ? checkout : '', refreshBranches);
        where.el.classList.toggle('hidden', !hasCheckout);
        opts.lockDirect(all);
        opts.load(chosen);
        startButton.disabled = !chosen || !opts.canStart() || !all && !where.canStart() || launching || imageDraft.files.some(item => !item.image) || hostLoading || !!targetId && hosts.get(targetId)?.online !== true;
        task.readOnly = launching;
        startButton.firstChild.textContent = launching ? 'Starting…' : 'Start session';
        hostButton.disabled = launching || !!prefill;
        opts.rememberEl.classList.toggle('hidden', launching); // the footer status needs the room
        startButton.title = chosen ? kbd('⌘⏎ start', 'Ctrl') : 'Choose a project first';
        if (issueLink) {
            issueLink.disabled = !trackerAvailable() && !fromIssue;
            const off = !fromIssue && !!chosen && !trackerAvailable();
            issueLink.replaceChildren(fromIssue ? 'Back to task' : off ? 'No issue tracker linked' : 'Choose issue', off ? '' : h('kbd', {}, fromIssue ? 'Esc' : kbd('⌥2')));
        }
        task.classList.toggle('hidden', fromIssue);
        issueBox.classList.toggle('hidden', !fromIssue);
        content.classList.toggle('wk-picking-issue', fromIssue);
        drawImages();
    }
    function drawImages() {
        imageBox.replaceChildren();
        imageBox.classList.toggle('hidden', fromIssue || !imageDraft.files.length && !imageDraft.error);
        imageBox.classList.toggle('starting', launching);
        if (imageDraft.files.length) {
            imageBox.append(h('div', { class: 'wk-image-list' }, ...imageDraft.files.map((item, i) => h('div', { class: 'wk-image', 'aria-label': `Image ${i + 1}${item.image ? '' : ' loading'}` }, item.image ? h('img', { src: `data:${item.image.type};base64,${item.image.data}`, alt: `Attached image ${i + 1}` }) : h('span', { class: 'spinner', role: 'status', 'aria-label': 'Reading image' }), item.image ? h('button', { class: 'icon wk-image-remove', type: 'button', disabled: launching, 'aria-label': `Remove image ${i + 1}`, onclick: () => {
                    disarmDiscard(topLayer());
                    imageDraft.files.splice(i, 1);
                    imageDraft.error = '';
                    draw();
                } }, fi('x')) : null))), h('div', { class: 'wk-image-meta' }, `${imageDraft.files.length} of 8 images · ${(imageDraft.files.reduce((sum, item) => sum + item.file.size, 0) / (1024 * 1024)).toFixed(1)} MB of 10 MB`));
        }
        if (imageDraft.error)
            imageBox.append(h('div', { class: 'wk-image-error', role: 'alert' }, imageDraft.error));
    }
    task.addEventListener('paste', e => {
        if (launching)
            return;
        const files = clipboardImages(e.clipboardData);
        if (!files.length)
            return;
        disarmDiscard(topLayer());
        // Mixed text/image clips keep the browser's ordinary text insertion.
        if ([...(e.clipboardData?.items ?? [])].every(item => item.kind === 'file' && item.type.startsWith('image/')))
            e.preventDefault();
        const target = imageDraft;
        target.error = '';
        const error = initialImagesError([...target.files.map(item => item.file), ...files]);
        if (error) {
            target.error = 'Not added: ' + error;
            draw();
            return;
        }
        for (const file of files) {
            const item = { file };
            target.files.push(item);
            void encodeInitialImages([file]).then(encoded => { item.image = encoded[0]; }).catch(() => {
                target.files.splice(target.files.indexOf(item), 1);
                target.error = 'Could not read the image. Paste it again.';
            }).finally(() => { if (imageDraft === target)
                draw(); });
        }
        draw();
    });
    function chooseProject(target, keepTask = false, byHand = false) {
        const project = baseProjectRef(target);
        if (chosen !== project || target !== project)
            checkout = target;
        if (byHand)
            picked = true;
        if (carryTaskAcrossHost) {
            keepTask = true;
            carryTaskAcrossHost = false;
        }
        if (!chosen || prefill)
            keepTask = true; // the first task / issue prefill still needs its checkout
        if (chosen !== project) {
            projectAdded.classList.add('hidden');
            disarmDiscard(topLayer());
            // A task written before picking the right project goes with the pick, unless that project has a draft of its
            // own. Issue attachments and issue / MR URLs belong to their project and stay behind.
            const own = draftsByProject.get(project);
            const written = !!task.value.trim() && task.value !== attachedTask && !parseForgeUrl(task.value, on('github'));
            const carry = !keepTask && (written || imageDraft.files.length > 0)
                && !(own && (own.task.trim() || own.attachedTask || own.images.files.length));
            const carried = carry ? { task: written ? task.value : '', title: '', attachedTask: '', attachedTitle: '', resumeId: '', images: imageDraft } : undefined;
            if (carry)
                draftsByProject.delete(chosen);
            else if (chosen)
                draftsByProject.set(chosen, { task: task.value, title, attachedTask, attachedTitle, resumeId, images: imageDraft });
            chosen = project;
            if (!keepTask) {
                const draft = carried ?? draftsByProject.get(chosen);
                task.value = draft?.task ?? '';
                title = draft?.title ?? '';
                attachedTask = draft?.attachedTask ?? '';
                attachedTitle = draft?.attachedTitle ?? '';
                resumeId = draft?.resumeId ?? '';
                imageDraft = draft?.images ?? { files: [], error: '' };
                refUrl = '';
                refTitle = false;
                ++refSeq;
                syncAttachment();
            }
            issuesOf = '';
            if (fromIssue && !trackerAvailable())
                fromIssue = false;
        }
        draw(byHand);
        if (!attachedTask)
            syncRef();
    }
    function syncRef() {
        const ref = parseForgeUrl(task.value, on('github'));
        const url = ref ? task.value.trim() : '';
        if (url === refUrl)
            return;
        refUrl = url;
        const mine = ++refSeq;
        if (!ref) {
            if (attachedTask)
                return syncAttachment();
            refEl.classList.add('hidden');
            refEl.replaceChildren();
            if (refTitle)
                title = '';
            refTitle = false;
            return;
        }
        attachedTask = attachedTitle = resumeId = '';
        refTitle = true;
        const found = refSwitch(ref, projects, chosen, picked);
        if (found)
            chooseProject(found, true);
        const chip = h('span', { class: 'chip wk-refchip', title: url }, h('b', {}, refChip(ref)));
        refEl.classList.remove('hidden');
        refEl.replaceChildren(chip);
        if (!chosen)
            refEl.append(h('span', { class: 'mut small' }, 'Choose its project above.'));
        title = refChip(ref);
        if (ref.kind !== 'issue' || !chosen)
            return;
        // the pasted URL's own repository (an issue project, not the checkout); /-/work_items/N is /-/issues/N
        const same = (u) => u.replace(/\/-\/work_items\//, '/-/issues/');
        void api.issue(chosen, ref.iid, ref.forge === 'gitlab' ? ref.path : undefined).then((r) => {
            const d = r.data;
            if (mine !== refSeq || !d || d.web_url && !same(url).startsWith(same(d.web_url)))
                return;
            title = refChip(ref, d.title).slice(0, 200);
            chip.replaceChildren(h('b', {}, refChip(ref)), ' ' + markBidi(d.title));
        }).catch(() => { });
    }
    const taskValue = () => attachedTask && task.value.trim() && task.value !== attachedTask ? `${attachedTask}\n\nAdditional task:\n${task.value}` : task.value || attachedTask;
    function setIssues(on) {
        if (on && chosen && !trackerAvailable()) {
            fromIssue = false;
            draw();
            return;
        }
        fromIssue = on;
        closeProjects(false);
        draw();
        if (on && chosen)
            openIssues();
        else if (on)
            openProjects();
        else
            task.focus();
    }
    function openIssues() {
        if (!chosen || !trackerAvailable())
            return;
        if (issuesOf === chosen && issueBox.firstChild) {
            issueBox.querySelector('input')?.focus();
            return;
        }
        issuesOf = chosen;
        const project = chosen;
        const list = issueList({ project, search: issueSearch, phone: phoneShell(), current: () => project === chosen,
            unmapped: () => unmapped.add(project),
            over: (heading, body) => modalOver(heading, body, button('Back', closeModal)),
            moved: (text) => {
                // an issue URL of another project: its project, with the URL as the search there
                const ref = parseForgeUrl(text, on('github'));
                const other = ref ? refSwitch(ref, projects, project, picked) : '';
                if (!other)
                    return false;
                issueSearch = text;
                chooseProject(other, true);
                openIssues();
                issueSearch = '';
                return true;
            },
            choose: (it, glProject, detail) => {
                const replaceTask = !task.value.trim() || task.value === attachedTask || !!parseForgeUrl(task.value, on('github'));
                attachedTask = issueTask(it, glProject);
                attachedTitle = title = `#${it.iid} ${it.title}`.slice(0, 200);
                const initialTask = attachedTask;
                if (replaceTask)
                    task.value = attachedTask;
                refTitle = false;
                refUrl = '';
                ++refSeq;
                resumeId = glProject ? resumableFor(glProject, it.iid)?.id ?? '' : '';
                syncAttachment();
                void detail().then((d) => {
                    const last = d?.notes?.at(-1)?.id;
                    if (!last || chosen !== project || attachedTask !== initialTask)
                        return;
                    attachedTask = issueTask(it, glProject, last);
                    if (task.value === initialTask)
                        task.value = attachedTask;
                }).catch(() => { });
                setIssues(false);
            } });
        issueSearch = '';
        issueBox.replaceChildren(...list.nodes);
        list.focus();
    }
    function launch() {
        opts.load(chosen);
        const all = isAll(chosen);
        if (!chosen || !opts.canStart() || !all && !where.canStart() || launching || imageDraft.files.some(item => !item.image) || hostLoading || !!targetId && hosts.get(targetId)?.online !== true)
            return;
        closeProjects(false);
        const layer = content.closest('.olayer');
        const current = () => !!layer?.isConnected;
        launching = true;
        draw();
        // 9.146: git worktree add + the start take seconds - say what is happening and for how long
        const since = Date.now();
        let phase = { kind: 'start' };
        const tell = () => { busyText.textContent = markBidi(launchPhaseText(phase, (Date.now() - since) / 1000)); };
        const tick = window.setInterval(tell, 1000);
        const step = (p) => { phase = p; tell(); };
        tell();
        busy.classList.remove('hidden');
        const snapshot = { project: chosen, task: taskValue(), title, opts: opts.value(), agent: opts.agent(), remember: opts.remember(), runtime: opts.runtime(), images: imageDraft.files.map(item => item.image) };
        const go = !prefill && !targetId && localState.quiet?.active ? (async () => {
            const planned = all ? { project: snapshot.project } : where.plan(snapshot.project);
            return start(planned.project, snapshot.task, snapshot.title, snapshot.opts, snapshot.agent, snapshot.remember, snapshot.runtime, planned.worktree, snapshot.images, current);
        })() : preparedStart(all || hosts.get(targetId)?.host.mode === 'ssh' ? Promise.resolve(checkout) : where.key(snapshot.project, step), current, (key) => {
            step({ kind: 'start' });
            return prefill
                ? prefill.launch(key, snapshot.task, snapshot.opts, snapshot.agent, snapshot.remember, snapshot.runtime, snapshot.images)
                : start(key, snapshot.task, snapshot.title, snapshot.opts, snapshot.agent, snapshot.remember, snapshot.runtime, undefined, snapshot.images, current);
        });
        void go.catch((e) => { toast(String(e instanceof Error ? e.message : e)); return false; })
            .then((ok) => { window.clearInterval(tick); busy.classList.add('hidden'); launching = false; if (!current())
            return; if (ok)
            closeModal();
        else
            draw(); });
    }
    projectButton.addEventListener('click', () => popover.classList.contains('hidden') ? openProjects() : closeProjects());
    projectButton.addEventListener('keydown', (e) => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        openProjects();
    } });
    filter.addEventListener('input', () => { cursor = 0; drawList(); });
    filter.addEventListener('keydown', (e) => {
        const vis = visible();
        if (['ArrowDown', 'ArrowUp', 'Home', 'End', 'PageDown', 'PageUp'].includes(e.key)) {
            e.preventDefault();
            cursor = e.key === 'Home' ? 0 : e.key === 'End' ? vis.length : Math.max(0, Math.min(vis.length, cursor + (e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : e.key === 'PageDown' ? 5 : -5)));
            drawList();
            list.querySelector('.cursor')?.scrollIntoView({ block: 'nearest' });
        }
        else if (e.key === 'Enter') {
            e.preventDefault();
            e.stopPropagation();
            if (cursor === vis.length) {
                list.querySelector('.wk-project-create-entry')?.click();
                return;
            }
            if (!vis[cursor])
                return;
            chooseProject(vis[cursor].key, false, true);
            closeProjects(false);
            if (fromIssue)
                openIssues();
            else
                task.focus();
        }
        else if (e.key === 'Tab') {
            takeTyped();
            closeProjects(false);
        }
    });
    content.addEventListener('focusout', () => window.setTimeout(() => { if (!projectField.contains(document.activeElement)) {
        takeTyped();
        closeProjects(false);
    } }, 0));
    content.addEventListener('pointerdown', (e) => { if (!projectField.contains(e.target)) {
        takeTyped();
        closeProjects(false);
    } });
    const formKeys = (e) => {
        if (e.key === 'Escape' && (!popover.classList.contains('hidden') || fromIssue)) {
            e.preventDefault();
            e.stopPropagation();
            if (!popover.classList.contains('hidden'))
                closeProjects();
            else {
                setIssues(false);
                issueLink?.focus();
            }
        }
        else if (isSend(e, 'doc') && popover.classList.contains('hidden')) {
            e.preventDefault();
            launch();
        }
    };
    content.addEventListener('keydown', formKeys);
    task.addEventListener('input', () => { syncRef(); where.suggest(); });
    const hostLabel = h('span', { class: 'name' });
    const hostIcon = fi('laptop');
    const hostRunning = h('span', { class: 'wk-running' });
    const hostButton = h('button', { type: 'button', class: 'wk-project wk-host', 'aria-label': 'Host', 'aria-haspopup': 'menu', disabled: !!prefill, title: prefill ? 'Inbox starts on this computer' : undefined }, hostIcon, hostLabel, hostRunning, fi('chev-d'));
    const connectionNote = h('div', { class: 'wk-host-status hidden', role: 'status' });
    const syncHost = () => {
        hostLabel.textContent = markBidi(targetId ? hosts.get(targetId)?.host.label ?? 'Server' : 'This computer');
        const row = hosts.get(targetId);
        hostIcon.className = targetId ? 'server-dot' + (row?.online ? ' online' : '') : 'fi fi-laptop';
        hostRunning.textContent = markBidi(hostHint(targetId));
        const unavailable = !!targetId && !hostLoading && hosts.get(targetId)?.online !== true;
        connectionNote.classList.toggle('hidden', !unavailable && !hostLoading);
        connectionNote.replaceChildren(...[hostLoading ? h('span', { class: 'spinner' }) : null, h('span', { class: 'mut small' }, hostLoading ? 'Loading server projects…' : `Server unavailable${row?.checkedAt ? ' since ' + new Date(row.checkedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }) : ''}. Projects there can't be listed right now.`), !hostLoading ? h('button', { class: 'small', onclick: () => void chooseHost(targetId, false) }, 'Try again') : null].filter(Boolean));
    };
    function hostHint(id) {
        const row = hosts.get(id);
        if (id && !row?.online)
            return row?.attemptedAt ? 'unavailable' : 'not checked';
        const count = state.sessions.filter(s => refHost(s.id) === id && !s.hidden && LIVE.has(s.state)).length;
        return [row?.host.mode === 'ssh' ? 'SSH only' : '', count ? `${count} running` : ''].filter(Boolean).join(' · ');
    }
    async function chooseHost(id, reset = true) {
        const mine = ++hostSeq;
        if (reset) {
            targetId = id;
            chosen = checkout = '';
            carryTaskAcrossHost = true;
            resumeId = '';
            issuesOf = '';
            ++refSeq;
            fromIssue = false;
            opts.host(id, true);
            closeProjects(false);
            where.load('');
        }
        hostLoading = !!id;
        syncHost();
        draw();
        if (id)
            await refreshHost(id, remoteChanged);
        if (mine !== hostSeq || !content.isConnected)
            return;
        projects = state.projects.filter(p => p.exists && refHost(p.key) === targetId);
        hostLoading = false;
        syncHost();
        draw();
    }
    // Closing the project list recentres the dialog. Keep the host button under the pointer until click.
    hostButton.addEventListener('pointerdown', e => {
        if (e.button !== 0 || popover.classList.contains('hidden'))
            return;
        e.stopPropagation();
        e.preventDefault();
    });
    hostButton.addEventListener('click', () => {
        takeTyped();
        closeProjects(false);
        openMenu(hostButton, [
            { label: 'This computer', icon: 'fi-laptop', hint: hostHint(''), on: !targetId, run: () => void chooseHost('') }, null,
            ...[...hosts.values()].filter(row => !!row.host.id).map(row => ({ label: row.host.label, icon: row.online ? 'fi-host-online' : 'fi-host-offline', on: targetId === row.host.id, hint: hostHint(row.host.id), run: () => void chooseHost(row.host.id) })), null,
            { label: 'Manage servers…', icon: 'fi-settings', run: () => { closeModal(); setView('settings'); settings.show('servers'); } },
        ], { label: 'Session host', className: 'wk-host-menu' });
    });
    const hasServers = [...hosts.keys()].some(id => !!id);
    const hostRow = hasServers ? h('div', { class: 'wk-host-row' }, h('div', { class: 'wk-host-field' }, h('span', { class: 'wk-label' }, 'Host'), hostButton), h('div', { class: 'wk-runtime-field' }, h('span', { class: 'wk-label' }, 'Sandbox'), opts.runtimeEl)) : null;
    if (!hasServers)
        opts.el.querySelector('.so-line').prepend(opts.runtimeEl);
    syncHost();
    const top = h('div', { class: 'wk-project-row' }, projectField, opts.seg ? h('div', { class: 'wk-agent-field' }, h('div', { class: 'wk-agent-heading' }, h('span', { class: 'wk-label' }, 'Agent'), opts.agentStatus), opts.seg) : null);
    content.append(...[hostRow, connectionNote].filter((n) => !!n), top, opts.agentNote, h('div', { class: 'wk-task' }, h('div', { class: 'wk-tasklabel' }, h('label', { class: 'wk-label', for: 'new-session-task' }, 'Task'), issueLink), refEl, task, imageBox, issueBox), where.el, opts.el);
    const dirty = () => !!taskValue().trim() || imageDraft.files.length > 0 || [...draftsByProject].some(([project, d]) => project !== chosen && (!!d.task.trim() || !!d.attachedTask || d.images.files.length > 0));
    const close = () => {
        const layer = topLayer();
        if (!launching && dirty() && layer && !layer.dataset.escArmed) {
            layer.dataset.escArmed = '1';
            toast('The unfinished task or images will be discarded - close once more to discard', undefined, '', layer);
            return;
        }
        closeModal();
    };
    const footer = h('div', { class: 'row wk-foot' }, opts.rememberEl, busy, h('span', { class: 'grow' }), button('Cancel', close), startButton);
    footer.addEventListener('keydown', formKeys);
    opts.seg.addEventListener('click', () => draw());
    content.addEventListener('host-state-changed', () => { if (!hostLoading) {
        syncHost();
        draw();
    } });
    draw();
    if (prefill)
        syncRef();
    const focus = () => { if (chosen)
        task.focus();
    else
        openProjects(); };
    return { nodes: [content, footer], focus, dirty, close, issue(on) { setIssues(on); if (!on)
            focus(); }, choose(project) { chooseProject(project, false, true); }, host: () => targetId, async onHost(id, project = '') { await chooseHost(id); if (project)
            chooseProject(project, true); } };
}
/** 9.146: the New worktree From branch - searchable like the project picker. Its popover is fixed over the
 *  dialog (below the button, above it when there is no room), so opening it never scrolls the form. */
function branchPicker(changed) {
    let items = [];
    let value = '';
    let current = '';
    let cursor = 0;
    const label = h('span', { class: 'name' });
    const button = h('button', { type: 'button', class: 'wk-project wk-from', role: 'combobox', 'aria-label': 'New branch from', 'aria-haspopup': 'listbox',
        'aria-expanded': 'false', 'aria-controls': 'new-session-from-list' }, h('i', { class: 'fi fi-branch', 'aria-hidden': 'true' }), label, h('i', { class: 'fi fi-chev-d', 'aria-hidden': 'true' }));
    const search = h('input', { type: 'search', placeholder: 'Search branches…', autocomplete: 'off', spellcheck: 'false', role: 'combobox',
        'aria-label': 'Search branches', 'aria-expanded': 'true', 'aria-controls': 'new-session-from-list' });
    const list = h('div', { class: 'plist', id: 'new-session-from-list', role: 'listbox', 'aria-label': 'Branches' });
    const pop = h('div', { class: 'wk-project-pop wk-from-pop hidden' }, h('div', { class: 'wk-search' }, h('span', { class: 'wk-sico', 'aria-hidden': 'true' }, h('i', { class: 'fi fi-search' })), search), list, h('p', { class: 'wk-pop-keys' }, kbd('↑↓ move · ⏎ choose · Esc close', 'Ctrl')));
    const el = h('div', { class: 'wk-from-field' }, button, pop);
    const visible = () => {
        const q = search.value.trim().toLowerCase();
        return items.filter((b) => !q || b.name.toLowerCase().includes(q));
    };
    const show = () => { label.textContent = markBidi(value || 'HEAD'); button.title = markBidi(value || 'HEAD'); };
    const draw = () => {
        clear(list);
        const vis = visible();
        cursor = Math.max(0, Math.min(cursor, vis.length - 1));
        vis.forEach((b, i) => list.append(h('button', { id: `new-session-from-${i}`, type: 'button', role: 'option', tabindex: -1, title: markBidi(b.name),
            class: 'pitem' + (i === cursor ? ' cursor' : ''), 'aria-selected': String(b.name === value), onclick: () => choose(b.name) }, h('i', { class: 'fi fi-check', 'aria-hidden': 'true' }), h('span', { class: 'name' }, markBidi(b.name)), b.name === current ? h('span', { class: 'mut' }, 'current') : b.remote ? h('span', { class: 'mut' }, 'remote') : null)));
        search.setAttribute('aria-activedescendant', vis.length ? `new-session-from-${cursor}` : '');
        if (!vis.length)
            list.append(h('p', { class: 'mut small' }, markBidi(`No branch matches “${search.value}”.`)));
    };
    const place = () => {
        if (!el.isConnected) {
            close(false);
            return;
        }
        const r = button.getBoundingClientRect();
        const below = window.innerHeight - r.bottom - 12, above = r.top - 12;
        const up = below < 260 && above > below;
        pop.style.left = `${Math.max(8, r.left)}px`;
        pop.style.width = `${Math.min(r.width, window.innerWidth - 16)}px`;
        pop.style.top = up ? '' : `${r.bottom + 6}px`;
        pop.style.bottom = up ? `${window.innerHeight - r.top + 6}px` : '';
        list.style.maxHeight = `${Math.max(96, Math.min(240, (up ? above : below) - 96))}px`;
    };
    const outside = (e) => { if (!el.contains(e.target))
        close(false); };
    const moved = (e) => { if (!pop.contains(e.target))
        place(); };
    function open() {
        search.value = '';
        cursor = Math.max(0, items.findIndex((b) => b.name === value));
        draw();
        pop.classList.remove('hidden');
        button.setAttribute('aria-expanded', 'true');
        place();
        list.querySelector('.cursor')?.scrollIntoView({ block: 'nearest' });
        document.addEventListener('pointerdown', outside, true);
        window.addEventListener('scroll', moved, true);
        window.addEventListener('resize', place);
        search.focus();
    }
    function close(focus = true) {
        if (pop.classList.contains('hidden'))
            return;
        pop.classList.add('hidden');
        button.setAttribute('aria-expanded', 'false');
        document.removeEventListener('pointerdown', outside, true);
        window.removeEventListener('scroll', moved, true);
        window.removeEventListener('resize', place);
        if (focus)
            button.focus();
    }
    function choose(name) { value = name; show(); close(); changed(); }
    button.addEventListener('click', () => pop.classList.contains('hidden') ? open() : close());
    button.addEventListener('keydown', (e) => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        open();
    } });
    search.addEventListener('input', () => { cursor = 0; draw(); });
    search.addEventListener('keydown', (e) => {
        const vis = visible();
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            cursor = Math.max(0, Math.min(vis.length - 1, cursor + (e.key === 'ArrowDown' ? 1 : -1)));
            draw();
            list.querySelector('.cursor')?.scrollIntoView({ block: 'nearest' });
        }
        else if (e.key === 'Enter') {
            e.preventDefault();
            e.stopPropagation();
            if (vis[cursor])
                choose(vis[cursor].name);
        }
        else if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            close(); // only the list, not the dialog
        }
        else if (e.key === 'Tab')
            close(false);
    });
    el.addEventListener('focusout', () => window.setTimeout(() => { if (!el.contains(document.activeElement))
        close(false); }, 0));
    return {
        el,
        value: () => value,
        set(branches, cur, preferred = '') {
            items = branches;
            current = cur;
            value = preferred ? branches.some(b => b.name === preferred) ? preferred : ''
                : branches.some(b => b.name === cur) ? cur : branches[0]?.name || '';
            button.disabled = !branches.length;
            show();
            if (preferred && !value)
                label.textContent = 'Branch unavailable. Choose another';
        },
        unavailable(text) { button.disabled = true; value = ''; label.textContent = markBidi(text); button.title = markBidi(text); close(false); },
    };
}
/** S4: where a new session works - the main checkout, one of the project's worktrees, or a new worktree
 *  (`<project>/.claude/worktrees/<name>`, on a new branch of the same name) */
function whereBox(changed = () => { }, source = () => '') {
    // S4: Main checkout, Existing worktree (its picker), New worktree (name + hint). F02: one segment row, the
    // picker / name below it, the branch a new worktree starts from on the right
    const radio = (v) => h('input', { type: 'radio', name: 'where', value: v });
    const rMain = radio('main');
    const rOld = radio('old');
    const rNew = radio('new');
    const sel = h('select', { 'aria-label': 'the worktree' });
    const name = h('input', { type: 'text', placeholder: 'worktree name', 'aria-label': 'Worktree name', autocomplete: 'off', spellcheck: 'false' });
    // 9.145: the branch a new worktree starts from - the current one by default, any local or remote branch
    const from = branchPicker(() => sync());
    const newFields = h('div', { class: 'wnewf' }, h('label', { class: 'wnf' }, h('span', { class: 'wk-label' }, 'Name'), name), h('div', { class: 'wnf' }, h('span', { class: 'wk-label' }, 'From'), from.el));
    let edited = false; // a name the user typed is never replaced by the suggestion
    const card = (r, label) => h('label', { class: 'wcard' }, r, h('span', {}, label));
    const cMain = card(rMain, 'Main checkout');
    const cOld = card(rOld, 'Existing worktree');
    cMain.lastChild.replaceWith(h('span', {}, 'Main', h('span', { class: 'wk-where-long' }, ' checkout')));
    cOld.lastChild.replaceWith(h('span', {}, h('span', { class: 'wk-where-long' }, 'Existing '), h('span', { class: 'wk-worktree-desktop' }, 'worktree'), h('span', { class: 'wk-worktree-mobile' }, 'Worktree'), ' ▾'));
    const cNew = card(rNew, 'New worktree');
    const base = h('span', { class: 'wbase' });
    const newLine = h('span', { class: 'mut small wnew' });
    const noCommits = h('div', { class: 'wnew-empty mut small hidden' }, h('span', {}, 'This repository has no commits yet. Create the first commit to base a worktree on, or work in the existing main checkout.'), h('button', { type: 'button', class: 'link small', onclick: () => { rMain.checked = true; sync(); } }, 'Use main checkout'));
    // F02c (9.143): the row stays while no project is chosen (disabled) - the dialog does not grow when one is picked
    const el = h('div', { class: 'where off' }, h('span', { class: 'wk-label' }, 'Where'), h('div', { class: 'wrow' }, h('div', { class: 'wseg seg' }, cMain, cOld, cNew), h('span', { class: 'grow' }), base), h('div', { class: 'wextra' }, sel, newFields, newLine, noCommits));
    const checkoutOption = (checkout) => h('option', { value: checkout }, rawProjectKey(checkout).split('@')[1] ?? '');
    const idle = (why, worktree = '') => {
        for (const r of [rMain, rOld, rNew])
            r.disabled = true;
        rMain.checked = !worktree;
        rOld.checked = !!worktree;
        for (const [c, r] of [[cMain, rMain], [cOld, rOld], [cNew, rNew]])
            c.classList.toggle('on', r.checked);
        sel.replaceChildren(...(worktree ? [checkoutOption(worktree)] : []));
        sel.disabled = true;
        sel.classList.toggle('hidden', !worktree);
        newFields.classList.add('hidden');
        newLine.classList.add('hidden');
        base.classList.remove('hidden');
        base.replaceChildren(why);
        base.title = '';
        el.classList.add('off');
    };
    let of = '';
    let initialCheckout = '';
    let info = null;
    let refreshing = false;
    let seq = 0;
    const taken = (n) => !!(worktreeNameProblem(n, info?.worktrees ?? []) || branchNameProblem(`feat/${n}`, info?.local.map((b) => b.name) ?? []));
    const suggest = () => { if (info && !edited)
        name.value = worktreeSuggestion(source(), taken); };
    const sync = () => {
        const n = name.value.trim();
        const unborn = !!info && !info.local.length && !info.remote.length;
        noCommits.classList.toggle('hidden', !rNew.checked || !unborn);
        if (unborn)
            from.unavailable('No commits yet');
        for (const [c, r] of [[cMain, rMain], [cOld, rOld], [cNew, rNew]])
            c.classList.toggle('on', r.checked);
        sel.classList.toggle('hidden', !rOld.checked);
        newFields.classList.toggle('hidden', !rNew.checked);
        const live = info?.worktrees.find((w) => w.main)?.sessions.length ?? 0;
        cMain.title = markBidi(`${info?.current || 'detached'}${live ? ` · ${live} ${live === 1 ? 'session' : 'sessions'} running here` : ''}`);
        cOld.title = rOld.disabled ? 'none yet' : '';
        // 9.145: what the shown branch means - the main checkout works ON it; a new worktree picks its From instead
        base.classList.toggle('hidden', !rMain.checked);
        base.replaceChildren(h('span', { 'aria-hidden': 'true' }, '⑂ '), h('b', {}, markBidi(info?.current || 'HEAD')));
        base.title = markBidi(`The session works on ${info?.current || 'HEAD'} in the main checkout`);
        newLine.classList.toggle('hidden', !rNew.checked || unborn);
        newLine.textContent = markBidi(rNew.checked && n
            ? (worktreeNameProblem(n, info?.worktrees ?? []) || branchNameProblem(`feat/${n}`, info?.local.map((b) => b.name) ?? [])
                || `Creates ${shortDir(info?.root ?? '')}/.claude/worktrees/${n} on a new branch feat/${n} from ${from.value() || 'HEAD'}`)
            : 'Enter a worktree name.');
        changed();
    };
    for (const r of [rMain, rOld, rNew])
        r.addEventListener('change', () => { suggest(); sync(); if (rNew.checked)
            name.select(); });
    idle('Choose a project first');
    name.addEventListener('input', () => { edited = !!name.value.trim(); sync(); });
    function plan(project) {
        if (project !== of)
            return { project };
        if (!info)
            return { project: initialCheckout };
        if (rNew.checked && !from.value())
            throw new Error('Choose a base branch');
        if (rMain.checked)
            return { project };
        if (rOld.checked)
            return { project: sel.value || project };
        const n = name.value.trim();
        if (!info.local.length && !info.remote.length)
            throw new Error('This repository has no commits yet. Use main checkout or create the first commit.');
        const bad = worktreeNameProblem(n, info.worktrees) || branchNameProblem(`feat/${n}`, info.local.map((b) => b.name));
        if (bad)
            throw new Error(`Worktree: ${bad}`);
        return { project, worktree: { action: 'add', name: n, branch: `feat/${n}`, new: true, ...(from.value() ? { start: from.value() } : {}) } };
    }
    return {
        el,
        plan,
        load(project, checkout = project, refresh = false) {
            const same = project === of && checkout === initialCheckout;
            if (same && !refresh)
                return;
            of = project;
            initialCheckout = checkout;
            if (!same)
                info = null;
            refreshing = !!info;
            el.classList.remove('hidden');
            const worktree = checkout !== project ? checkout : '';
            if (!info) {
                idle(project ? 'Loading branches…' : 'Choose a project first', worktree);
                from.unavailable(project ? 'Checking branches…' : 'Choose a project first');
                noCommits.classList.add('hidden');
            }
            const mine = ++seq;
            if (!project)
                return;
            void api.gitBranches(project).then((r) => {
                if (mine !== seq)
                    return;
                if (!r.data)
                    throw new Error('Branches unavailable');
                // A refresh may finish after another selection in the still-open picker.
                const previous = info ? { create: rNew.checked, existing: rOld.checked ? sel.value : '',
                    branch: from.value() } : null;
                refreshing = false;
                info = r.data;
                clear(sel);
                const wts = info.worktrees.filter((w) => !w.main && w.key);
                sel.append(...wts.map((w) => h('option', { value: w.key, title: w.path }, `${worktreeLabel(w).replace(/^@/, '')} · ${w.branch || 'detached'}`)));
                // Keep the requested checkout if it disappeared from the listing. Starting it will report the server's error.
                if (worktree && !wts.some((w) => w.key === worktree))
                    sel.append(checkoutOption(worktree));
                sel.disabled = false;
                rMain.disabled = rNew.disabled = false;
                rOld.disabled = !sel.options.length;
                cOld.classList.toggle('off', rOld.disabled);
                rMain.checked = initialCheckout === project;
                rOld.checked = initialCheckout !== project;
                if (previous?.create)
                    rNew.checked = true;
                else if (previous?.existing) {
                    if (![...sel.options].some(w => w.value === previous.existing))
                        sel.append(checkoutOption(previous.existing));
                    rOld.disabled = false;
                    cOld.classList.remove('off');
                    rOld.checked = true;
                }
                else if (previous)
                    rMain.checked = true;
                if (rOld.checked)
                    sel.value = previous?.existing || initialCheckout;
                const cur = info.current;
                from.set([...(cur && info.local.some(b => b.name === cur) ? [{ name: cur, remote: false }] : []), ...info.local.filter((b) => b.name !== cur).map((b) => ({ name: b.name, remote: false })),
                    ...info.remote.map((b) => ({ name: b.name, remote: true }))], cur, previous?.branch);
                if (!previous) {
                    name.value = '';
                    edited = false;
                }
                suggest();
                el.classList.remove('off');
                sync();
            }).catch(() => {
                if (mine !== seq)
                    return;
                refreshing = false;
                if (!info)
                    idle('Branches unavailable', worktree);
                else
                    toast('Branches could not be refreshed. Keeping your selection.');
                changed();
            });
            changed();
        },
        /** F02: the session will share the main checkout (no worktree picked) */
        main: () => !info || rMain.checked,
        canStart: () => !refreshing && (!rNew.checked || !!info && !!from.value()),
        suggest() { suggest(); sync(); },
        async key(project, phase = () => { }) {
            const p = plan(project);
            if (!p.worktree)
                return p.project;
            phase({ kind: 'worktree', name: p.worktree.name, from: p.worktree.start || 'HEAD' });
            const r = (await api.gitWorktree(project, p.worktree)).data;
            if (!r?.key)
                throw new Error('the worktree was not created');
            if (r.warning)
                toast(r.warning); // B2: a live session that does not shield it
            etag = '';
            return r.key;
        },
    };
}
// W11: #overlay holds a stack of layers (layers.ts); each layer = div.olayer > .modal, the lower ones inert
const layers = new LayerStack();
const modalHints = new WeakMap();
/** Editing after a discard warning requires a fresh confirmation and removes the obsolete hint. */
function disarmDiscard(layer) {
    if (!layer)
        return;
    delete layer.dataset.escArmed;
    modalHints.get(layer)?.();
}
function modal(title, ...content) {
    title = showBidi(title); // a dialog title names a file / request / issue of the project: a bidi control is a mark
    mountOverlay(title, false, h('h2', {}, title), ...content.filter(Boolean));
}
/** a dialog over the open one (Git window → Push, History, a review's task): Esc / Cancel goes back to it */
function modalOver(title, ...content) {
    title = showBidi(title);
    mountOverlay(title, true, h('h2', {}, title), ...content.filter(Boolean));
}
function topLayer() {
    return layers.top();
}
/** every dialog (modal(), modalOver(), the palette) opens through here */
function mountOverlay(label, over, ...content) {
    const back = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null;
    const layer = h('div', { class: 'olayer' }, h('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': label }, ...content));
    const replaced = layers.open(layer, back, over);
    if (replaced) {
        replaced.remove();
        replaced.dispatchEvent(new Event('close'));
    }
    overlay.append(layer);
    for (const l of layers.all())
        l.inert = l !== layer;
    overlay.classList.add('open');
    overlay.classList.toggle('stacked', layers.depth > 1);
    // nothing behind the dialog takes focus or keys (Tab would reach the terminal)
    for (const c of document.body.children)
        if (c !== overlay && c.id !== 'toasts')
            c.inert = true;
}
// writing into a dialog's text area makes Esc ask first (the second Esc closes): a task or an
// MR description is not lost to an Esc meant for a search field (search boxes stay one Esc). Per layer.
overlay.addEventListener('input', (e) => {
    if (!(e.target instanceof HTMLTextAreaElement))
        return;
    const l = e.target.closest('.olayer');
    if (!l)
        return;
    l.dataset.dirty = '1';
    disarmDiscard(l); // written more after the warning: warn again
});
/** the top dialog goes; the one below (if any) is live again and its opener gets the focus */
function closeModal() {
    const gone = layers.pop();
    if (!gone) {
        closeAllModals();
        return;
    }
    gone.layer.remove();
    gone.layer.dispatchEvent(new Event('close'));
    const top = layers.top();
    if (!top) {
        closedAll(gone.back);
        return;
    }
    top.inert = false;
    overlay.classList.toggle('stacked', layers.depth > 1);
    if (gone.back?.isConnected && top.contains(gone.back))
        gone.back.focus({ preventScroll: true });
    else
        top.querySelector('button, input, select, textarea, [tabindex]')?.focus({ preventScroll: true });
}
/** leaving: every dialog goes (another session, a file, a link) */
function closeAllModals() {
    const all = layers.clear();
    for (const l of all) {
        l.layer.remove();
        l.layer.dispatchEvent(new Event('close'));
    }
    closedAll(all[all.length - 1]?.back ?? null);
}
function closedAll(back) {
    overlay.classList.remove('open', 'stacked');
    clear(overlay);
    for (const c of document.body.children)
        c.inert = false;
    syncDrawerAccess();
    if (main.inert && (view === 'term' || !back?.isConnected || main.contains(back))) {
        if (!phoneShell())
            feed.focusInput();
    }
    else if (view !== 'term' && back?.isConnected)
        back.focus({ preventScroll: true });
    else
        terms.get(active)?.focus();
    if (tokenAsked) {
        tokenAsked = false;
        if (!polling) {
            if (token())
                startBackground();
            void poll();
        }
    }
}
let toastPending = null, toastStack = null;
let toastFrame = 0;
const toastLayoutObserver = new ResizeObserver(scheduleToastPosition);
toastLayoutObserver.observe(main);
toastLayoutObserver.observe(composer.el);
toastLayoutObserver.observe(headEl);
toastLayoutObserver.observe(linesView.field);
window.addEventListener('resize', scheduleToastPosition);
/** Resize observers only schedule: layout writes during their delivery can cause a resize loop. */
function scheduleToastPosition() {
    if (toastFrame)
        return;
    toastFrame = window.requestAnimationFrame(() => {
        toastFrame = 0;
        syncToastPosition();
    });
}
/** Keep approvals above the composer and notifications above the card as the workspace resizes. */
function syncToastPosition() {
    const pending = document.getElementById('pending');
    const box = document.getElementById('toasts');
    const m = main.getBoundingClientRect();
    if (pending) {
        // the field you write into: a session's, or the lead's beside a line
        const own = composer.el.getBoundingClientRect(), c = own.height > 0 ? own : linesView.field.getBoundingClientRect(), header = headEl.getBoundingClientRect();
        main.style.setProperty('--pending-bottom', `${c.height > 0 ? Math.max(0, m.bottom - c.top) : 0}px`);
        main.style.setProperty('--pending-top', `${Math.max(0, header.bottom - m.top)}px`);
    }
    if (pending !== toastPending) {
        if (toastPending)
            toastLayoutObserver.unobserve(toastPending);
        toastPending = pending;
        if (pending)
            toastLayoutObserver.observe(pending);
    }
    if (box !== toastStack) {
        if (toastStack)
            toastLayoutObserver.unobserve(toastStack);
        toastStack = box;
        if (box)
            toastLayoutObserver.observe(box);
    }
    const p = pending?.getBoundingClientRect();
    const inline = !!p && p.height > 0 && p.width > 0;
    document.body.classList.toggle('pending-inline', inline);
    main.style.setProperty('--pending-room', `${inline ? Math.ceil(p.height) + 24 : 0}px`); // the lead's view scrolls its field above the card
    if (!box)
        return;
    if (!inline) {
        for (const name of ['left', 'bottom', 'width', 'height'])
            box.style.removeProperty('--toast-inline-' + name);
        box.classList.remove('toast-scroll');
        return;
    }
    const height = Math.max(44, p.top - 8 - Math.max(m.top + 8, 8));
    box.style.setProperty('--toast-inline-left', `${m.left + m.width / 2}px`);
    box.style.setProperty('--toast-inline-bottom', `${window.innerHeight - p.top + 8}px`);
    box.style.setProperty('--toast-inline-width', `${Math.max(0, Math.min(m.width - 24, window.innerWidth - 32))}px`);
    box.style.setProperty('--toast-inline-height', `${height}px`);
    box.classList.toggle('toast-scroll', box.scrollHeight > height);
}
/** a short message; click = select session `id`, or an explicit action button. W13: × closes it, the mouse over
 *  it holds it, and it stays in Recent alerts (the bell) */
function toast(text, action, cls = '', owner) {
    let box = document.getElementById('toasts');
    if (!box) {
        box = h('div', { id: 'toasts', role: 'status', 'aria-live': 'polite' });
        document.body.append(box);
    }
    const id = typeof action === 'string' ? action : '';
    const acts = Array.isArray(action) ? action : action && typeof action === 'object' ? [action] : []; // Notes: Reveal in Finder · Copy path
    const act = acts[0] ?? null;
    // N2: a state hint (blocked desktop notifications) is one alert, however many reloads repeat it
    notices.add(text, 'toast', act ?? (id ? { label: 'Open', run: () => select(id) } : undefined), undefined, cls === 'notification-help', id || undefined);
    bellSoon();
    const dismiss = () => {
        t.remove();
        if (owner) {
            if (modalHints.get(owner) === dismiss)
                modalHints.delete(owner);
            owner.removeEventListener('close', dismiss);
        }
    };
    const t = h('div', { class: 'toast' + (cls ? ' ' + cls : ''), onclick: () => { if (id)
            select(id); dismiss(); } }, h('span', {}, text), ...acts.map((a) => h('button', { class: 'tact', onclick: (e) => { e.stopPropagation(); dismiss(); a.run(); } }, a.label)), h('button', { class: 'tclose', title: 'close', 'aria-label': 'close', onclick: (e) => { e.stopPropagation(); dismiss(); } }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
    if (owner) {
        modalHints.get(owner)?.();
        modalHints.set(owner, dismiss);
        owner.addEventListener('close', dismiss, { once: true });
    }
    box.append(t);
    while (box.children.length > 4)
        box.firstElementChild.remove();
    scheduleToastPosition();
    let left = act ? 10000 : 6000;
    const tick = window.setInterval(() => {
        if (!t.isConnected) {
            dismiss();
            return window.clearInterval(tick);
        }
        if (t.matches(':hover'))
            return;
        if (cls === 'notification-help' && (document.body.classList.contains('pending-open') || overlay.classList.contains('open')))
            return;
        left -= 250;
        if (left <= 0) {
            dismiss();
            window.clearInterval(tick);
        }
    }, 250);
}
/** F28: may Piper show desktop notifications - on / blocked (how to allow) / not asked yet */
function desktopPermission(p = 'Notification' in window ? Notification.permission : 'unsupported') {
    if (p === 'granted')
        return { text: 'Desktop notifications on', cls: 'ok', title: 'shown while Piper is not on screen', empty: 'Desktop notifications are on.', ask: false };
    if (p === 'denied')
        return { text: 'Desktop notifications blocked', cls: 'warn', title: 'allow them in the browser\'s site settings (the lock icon by the address)', empty: 'Desktop notifications are blocked.', ask: false };
    if (p === 'default')
        return { text: 'Desktop notifications off', cls: 'off', title: 'the browser asks once', empty: 'Desktop notifications are off.', ask: true };
    return { text: 'No desktop notifications in this browser', cls: 'off', title: '', empty: '', ask: false };
}
/** W13: the Recent alerts list (IntelliJ's Notifications tool window) under the bell - a list, not a menu; opening marks read */
function openNotices(anchor) {
    closeNotices?.(false);
    const bell = () => anchor?.isConnected ? anchor : actbar.querySelector('button[aria-label="Recent alerts"]');
    const list = notices.list();
    const unread = notices.unread;
    const close = (focusBack = true) => {
        notices.dismiss(list.map((n) => n.id));
        pop.remove();
        window.removeEventListener('resize', place);
        window.removeEventListener('storage', storage);
        document.removeEventListener('mousedown', outside, true);
        closeNotices = null;
        bellSoon();
        if (focusBack)
            bell()?.focus();
    };
    closeNotices = close;
    const outside = (e) => { if (!pop.contains(e.target) && !bell()?.contains(e.target))
        close(false); };
    const storage = (e) => {
        if (e.key !== machineKey('piper.alerts') && e.key !== null)
            return;
        const current = new Set(notices.list().map((n) => n.id));
        for (const row of pop.querySelectorAll('.nt-item')) {
            if (!current.has(Number(row.dataset.notice)))
                row.remove();
        }
        if (!pop.querySelector('.nt-item'))
            empty();
        bellSoon();
    };
    const empty = () => {
        pop.querySelector('.nt-list')?.replaceWith(h('p', { class: 'mut nt-empty' }, emptyText));
        pop.querySelector('.nt-new')?.remove();
        const button = pop.querySelector('.nt-head button.link');
        if (button)
            button.disabled = true;
    };
    // N2: 24 h like the queue's times (an en-US browser showed "01:46 PM" beside the queue's 13:46)
    const time = (ts) => new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
    // F28: Needs you (an alert with its action) above Earlier; what happened first, the time under it;
    // the foot says whether desktop notifications may show and how long the list is kept
    const perm = desktopPermission();
    const emptyText = mobilePushClient() ? 'Nothing new.' : `Nothing new. ${perm.empty}`;
    const row = (n) => h('div', { 'data-notice': String(n.id), class: 'nt-item' + (n.read ? '' : ' unread') + (n.action ? ' act' : '') }, h('span', { class: 'nt-dot', 'aria-hidden': 'true' }), h('span', { class: 'nt-body' }, h('span', { class: 'nt-text' }, markBidi(n.text)), h('span', { class: 'nt-time' }, time(n.ts))), n.action ? h('button', { class: 'tact', onclick: () => { close(); n.action.run(); } }, n.action.label) : null);
    const needs = list.filter((n) => n.action);
    const earlier = list.filter((n) => !n.action);
    const pop = h('div', { id: 'notices', role: 'dialog', 'aria-label': 'Recent alerts', tabindex: '-1' }, h('div', { class: 'nt-head' }, h('b', {}, 'Alerts'), unread ? h('span', { class: 'nt-new' }, `${unread} new`) : null, h('span', { class: 'grow' }), h('button', { class: 'link', disabled: !list.length, onclick: () => {
            notices.clear();
            empty();
            bellSoon();
            pop.focus();
        } }, 'Clear all')), list.length ? h('div', { class: 'nt-list' }, needs.length ? h('div', { class: 'nt-sec' }, 'Needs you') : null, ...needs.map(row), needs.length && earlier.length ? h('div', { class: 'nt-sec' }, 'Earlier') : null, ...earlier.map(row))
        : h('p', { class: 'mut nt-empty' }, emptyText), h('div', { class: 'nt-foot' }, mobilePushClient() ? h('span', { class: 'mut' }, 'Phone notifications: Settings › Mobile access') : h('span', { class: 'nt-perm ' + perm.cls, title: perm.title }, perm.text), !mobilePushClient() && perm.ask ? h('button', { class: 'link', onclick: () => void Notification.requestPermission().then(() => { close(false); openNotices(anchor); }) }, 'Turn on') : null, h('span', { class: 'grow' }), h('span', { class: 'nt-keep', title: `the last ${NOTICE_MAX}, in this browser` }, 'Kept 24 h')));
    pop.addEventListener('keydown', (e) => { if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close();
    } });
    document.body.append(pop);
    function place() {
        pop.style.height = '';
        const r = bell()?.getBoundingClientRect();
        const pos = placeMenu(r ? { left: r.right + 6, top: r.bottom - 4, right: r.right + 6, bottom: r.bottom - 4 } : { x: 60, y: 60 }, pop.offsetWidth, pop.offsetHeight, window.innerWidth, window.innerHeight);
        pop.style.left = `${r ? Math.min(r.right + 6, window.innerWidth - pop.offsetWidth - 4) : pos.left}px`;
        pop.style.top = `${pos.top}px`;
        pop.style.height = `${pop.getBoundingClientRect().height}px`;
    }
    place();
    window.addEventListener('resize', place);
    window.addEventListener('storage', storage);
    document.addEventListener('mousedown', outside, true);
    notices.markRead();
    bellSoon();
    pop.focus();
}
function toggleInspector() {
    dispatch({ t: 'context' }); // I7: over the agent drawer it shows the context panel; a global view says why not
}
const MAC = isMac(navigator.platform || navigator.userAgent);
// ⌘ held (Alt off a Mac): the strip's tiles show their ⌘1-9 numbers
const holdKey = MAC ? 'Meta' : 'Alt';
window.addEventListener('keydown', (e) => { if (e.key === holdKey)
    document.body.classList.add('cmd-held'); });
window.addEventListener('keyup', (e) => { if (e.key === holdKey)
    document.body.classList.remove('cmd-held'); });
window.addEventListener('blur', () => document.body.classList.remove('cmd-held'));
/** ⌘-keys that reach Piper while the code editor has the focus; with the IntelliJ keys in Files ⌘E, ⌘B and ⌘⇧O are the
 *  editor's (recent files, declaration, go to file - report §4.5), so no editor key leaves Files */
const CODE_PASS = new Set(['p', 'k', 'j', 'o', 'i', ',', '\\', '.', '⇧f', '⇧f12', '⇧j', ...'0123456789']);
const CODE_PASS_CLASSIC = new Set([...CODE_PASS, 'b', 'e', '⇧o']);
const codePass = (k) => (FILES_FLAGS.keymap === 'classic' ? CODE_PASS_CLASSIC : CODE_PASS).has(k);
function globalKeys(e) {
    if (overlay.classList.contains('open')) {
        // a dialog owns the keyboard: no view switch behind it (⌘⏎ & co. are its own)
        if (e.key !== 'Escape')
            return;
        e.preventDefault();
        const top = topLayer();
        if (top?.dataset.escBlocked)
            return;
        if ((top?.dataset.dirty || top?.querySelector('.workdlg') && unsentStartDraft()) && !top.dataset.escArmed) {
            top.dataset.escArmed = '1';
            toast('The unfinished text will be discarded - Esc once more closes the dialog', undefined, '', top);
            return;
        }
        closeModal();
        return;
    }
    if (e.altKey && !e.metaKey && e.code === 'F7' && filesShown()) { // IntelliJ's Find Usages
        files.findUsages();
        e.preventDefault();
        return;
    }
    if (view === 'db' && dbView.onKey(e))
        return;
    const inGrid = grid && view === 'term';
    // W26: a Database pane of the grid - its keys (⌘⇧L new console, ⌘S, a console's ⌘E / ⌘↩) while the keyboard is in
    // it; ⌘P stays the search everywhere there (N-G9), the terminal keeps ⌘⇧L = the queue
    if (inGrid && e.key.toLowerCase() !== 'p')
        for (const p of dbPanes.values())
            if (p.el.contains(e.target) && p.view.onKey(e))
                return;
    // W2: ⌥F12 while the host module is on (D10/D15: the key lives with its Keys row), ⌥⇧T / ⌥⇧W in the view; W26: in the
    // grid ⌥⇧T opens a shell into the grid, ⌥⇧W closes the focused host-shell pane's shell (elsewhere it stays the terminal's)
    const hk = hostKey(e, view === 'host' || inGrid);
    if (hk === 'toggle' && !keyOn('⌥F12'))
        return;
    if (hk && hk === 'close' && view !== 'host' && !(paneKind(gridFocus) === 'host' && gridIdsShown().includes(gridFocus)))
        return;
    if (hk && (hk === 'toggle' || hostView.on())) {
        if (hk === 'toggle')
            toggleHost();
        else if (hk === 'new') {
            if (view === 'host')
                void hostView.open();
            else
                newGridShell();
        }
        else if (view === 'host')
            hostView.closeActive();
        else
            hostView.close(gridFocus);
        e.preventDefault();
        return;
    }
    if (scratchKey(e)) { // ⌥⇧S from anywhere, also while typing (IDEA's New Scratch File)
        newScratch();
        e.preventDefault();
        return;
    }
    if (!appMod(e, MAC))
        return; // ⌘ (Alt off a Mac): Ctrl+K, Esc etc. belong to the terminal
    // focus in the code editor: only Piper's navigation keys pass; the rest is the editor's
    // (⌘G next match, ⌘L go to line, ⌘F find, ⌘D, ⌘[ ⌘], ⌘S, ⌘⇧L … - files.ts binds them there)
    if (e.target.closest?.('.cm-editor') && !codePass(`${e.shiftKey ? '⇧' : ''}${appKey(e)}`))
        return;
    const list = sessionIds(); // the numbers: one order for the strip and the whole queue (G4)
    const typing = (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement)
        && !e.target.classList.contains('xterm-helper-textarea');
    if (e.shiftKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown') && !typing) {
        // the focused queue item, else the active session
        const f = document.activeElement instanceof HTMLElement && queue.el.contains(document.activeElement) ? document.activeElement.closest('[data-sid]')?.dataset.sid : '';
        moveInRail(f || active, e.key === 'ArrowUp' ? -1 : 1);
        e.preventDefault();
    }
    else if (isQuickNoteKey(e, MAC)) { // ⌘⇧J: the quick note; with the module off the key stays the browser's (no ⌘J)
        if (keyOn('⌘⇧J')) {
            quickNote();
            e.preventDefault();
        }
    }
    else if (/^[1-9]$/.test(appKey(e))) {
        const id = list[Number(appKey(e)) - 1];
        if (id)
            openSession(id); // the same as a click on its tile / queue row; in the grid it stays (I4)
        e.preventDefault();
    }
    else if (e.key.toLowerCase() === 'l' && e.shiftKey) {
        focusQueue();
        e.preventDefault();
    }
    else if (e.key === 'i') {
        toggleInspector();
        e.preventDefault();
    }
    else if (e.key === ',') {
        setView('settings');
        e.preventDefault();
    }
    else if (e.key === '.' && keyOn('⌘.')) { // 9.14's key for the Feed: its chat is the drawer now
        toggleDrawer();
        e.preventDefault();
    }
    else if (e.key === 'k') {
        palette();
        e.preventDefault();
    }
    else if (e.key.toLowerCase() === 'f' && e.shiftKey) {
        setView('files');
        files.searchMode();
        e.preventDefault();
    }
    else if (e.key === 'f') {
        const t = terms.get(active);
        // the file shown (Files, or beside the terminal while it has the focus) finds in itself
        if (filesShown() && files.hasFile() && (view === 'files' || files.el.contains(document.activeElement)))
            files.find();
        else if (view === 'files')
            files.searchMode();
        else if (t && view === 'term')
            findIn(t);
        else
            return; // nothing of ours to search here: the browser's own find
        e.preventDefault();
    }
    else if (e.key === 'l' && filesShown() && files.hasFile()) {
        files.gotoLine();
        e.preventDefault();
    }
    else if (e.key.toLowerCase() === 'o' && e.shiftKey && filesShown() && (files.hasFile() || FILES_FLAGS.keymap !== 'classic')) {
        if (FILES_FLAGS.keymap === 'classic')
            files.outline();
        else
            quickOpen(); // IntelliJ: ⌘⇧O goes to a file, ⌘F12 is the structure
        e.preventDefault();
    }
    else if (appKey(e) === '[' && filesShown() && (files.back() || !navOn())) {
        e.preventDefault();
    }
    else if (appKey(e) === ']' && filesShown() && (files.forward() || !navOn())) {
        e.preventDefault();
    }
    else if ((appKey(e) === '[' || appKey(e) === ']') && navOn()) { // Files without a jump of its own, or elsewhere: the GUI's back / forward
        if (appKey(e) === '[')
            history.back();
        else
            history.forward();
        e.preventDefault();
    }
    else if (e.key.toLowerCase() === 'd' && e.shiftKey && filesShown() && files.hasFile()) {
        files.toggleDiff();
        e.preventDefault();
    }
    else if (e.key.toLowerCase() === 'd' && !e.shiftKey && (view === 'files' || !keyOn('⌘D')) && filesShown() && files.hasFile()) { // in the Files pane ⌘D is the Database pane's key
        files.toggleDiff();
        e.preventDefault();
    }
    else if (e.key === 'p') {
        quickOpen();
        e.preventDefault();
    }
    else if (e.key === 'o' && !e.shiftKey) { // ⌘O: the Files pane next to the active session (D1)
        dispatch({ t: 'pane', pane: FILES_PANE });
        e.preventDefault();
    }
    else if (e.key === 'd' && !e.shiftKey && keyOn('⌘D')) { // ⌘D: the project's Database pane next to it (D1)
        dispatch({ t: 'pane', pane: DB_HERE });
        e.preventDefault();
    }
    else if (e.key === 'F12' && e.shiftKey) { // ⇧⌘F12: IntelliJ's Hide All Tool Windows - again restores them
        dispatch({ t: 'zen' });
        e.preventDefault();
    }
    else if (e.key === 'j') {
        // F17: first onto the floating card (y / n there), from it on through the queue
        if (document.activeElement?.closest('#pending') || !focusPending())
            nextWaiting();
        e.preventDefault();
    }
    else if (e.key === 'b') {
        if (view === 'lines' && !phoneShell())
            linesView.toggleList();
        else
            toggleStrip();
        e.preventDefault();
    }
    else if (e.key.toLowerCase() === 'e' && e.shiftKey && view === 'files') { // ⌘⇧E with the keyboard outside Files (after a tab click)
        files.focusTree();
        e.preventDefault();
    }
    else if (e.key === 'e' && !e.shiftKey && on('composer')) { // 9.44: the Composer module off - ⌘E stays the browser's
        toggleComposer();
        e.preventDefault();
    }
    else if (e.key === 'Enter' && e.shiftKey && view === 'term' && keyOn('⌘G') && gridMembers().length > 1) { // 9.45: zoom
        zoomPane(gridIdsShown().includes(gridFocus) && paneKind(gridFocus) !== 'session' ? gridFocus : active);
        e.preventDefault();
    }
    else if (e.key === 'g' && keyOn('⌘G')) { // A8: the grid module off - ⌘G stays the browser's (find next)
        toggleGrid();
        e.preventDefault();
    }
    else if (appKey(e) === '\\' && keyOn('⌘\\')) {
        toggleSplit();
        e.preventDefault();
    }
    else if (appKey(e) === '0' && keyOn('⌘0')) { // the agent module off: ⌘0 stays the browser's (actual size)
        openAgent();
        e.preventDefault();
    }
}
/** ⌘F: xterm renders to a canvas, the browser's own find cannot see it */
function findIn(t) {
    const input = h('input', { type: 'search', placeholder: 'Find in terminal (⏎ next, ⇧⏎ previous)', autocomplete: 'off' });
    input.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter')
            return;
        e.preventDefault();
        const found = e.shiftKey ? t.search.findPrevious(input.value) : t.search.findNext(input.value);
        input.classList.toggle('notfound', !found);
    });
    modal('Find', input);
    input.focus();
}
function hasTerminal(x) { return x.pid !== null && LIVE.has(x.state) && !x.hidden; }
/** the host module (D10): host shells can be grid panes (W26) */
function hostsOn() { return !!state.host_terms?.on; }
/** the live sessions, oldest first (stable: panes must not jump when states change) */
function liveIds() { return state.sessions.filter(hasTerminal).sort((a, b) => a.created - b.created).map((x) => x.id); } // hoisted: syncLayout runs at load
/** the grid's panes (W26: session ids, host shells `host-…`, Database panes `db:n`), the user's pick in its order -
 *  9.45: the whole state of the grid, also while Single shows */
function gridMembers() {
    // Explicitly selected sessions stay on screen when they finish; only new split partners must be live.
    return gridPanes(gridPick ?? migratePick(null, lay.center.kind === 'grid', liveIds()), state.sessions.filter((x) => !x.hidden).map((x) => x.id), hostsOn() ? hostItems(state).map((x) => x.id) : null, on('db'), on('http'), hasTracksPane(session(active)));
}
/** 9.45: the pane zoomed alone (⤢ on a Files / Database / HTTP / host-shell pane), '' = none */
function zoomed() {
    const c = lay.center;
    return c.kind === 'single' && c.pane && gridMembers().includes(c.pane) ? c.pane : '';
}
/** the pane ids shown now, in order: the grid's panes (9.45: all of them - a preset never hides one), a zoomed pane */
function gridIdsShown() {
    if (!grid)
        return [];
    const z = zoomed();
    if (z)
        return [z];
    const ids = gridMembers();
    return besideOnly(ids) ? [...ids.filter((id) => paneKind(id) === 'session'), ...ids.filter((id) => paneKind(id) !== 'session')] : ids;
}
/** the sessions among the shown panes */
function gridSessions() {
    return gridIdsShown().map((id) => session(id)).filter((x) => !!x);
}
function setGridLayout(id) {
    gridLayout = id;
    writeStore('piper.gridlayout', id);
    rememberWorkspace();
    if (grid)
        refreshGrid();
}
/** A shape that keeps the pane controls reachable at the workspace's current size. */
function effectiveGridLayout(n, id = gridLayout) {
    // A Beside pair stays side by side; explicit grids with several tools respect their preset.
    if (n === 2 && !gridAdd && !zoomed() && besideOnly(gridMembers()))
        return 'one-rest';
    if (gridAdd && gridMembers().length === 1)
        return 'columns';
    return layoutFor(id, n, bodyEl.clientWidth || Infinity, bodyEl.clientHeight || Infinity);
}
/** redraw the grid's panes with the terminals frozen (one fit each at the end) */
function refreshGrid() {
    for (const t of terms.values())
        t.freeze(true);
    renderMain();
    window.setTimeout(() => { for (const t of terms.values())
        t.freeze(false); }, 200);
}
/** W3: the layout picker under the Grid's layout button */
let layoutMenuEl = null;
let closeBeside = () => undefined;
/** F03: Beside ▾ - what can go beside the terminal (a tick = it is there; a click puts it there or takes it away),
 *  then the grid's Layout presets with their thumbnails (9.45) and Choose panes… */
function besideMenu(anchor, s, live) {
    if (sshOnly(active))
        return;
    layoutMenuEl?.remove();
    const proj = s.kind === 'project';
    const open = grid && !zoomed() && view === 'term';
    const n = gridMembers().length;
    const rest = open ? n : restoreMembers(layoutCtx()).length; // 9.45's "Grid n": what ⌘G brings back
    const names = { files: 'Files', http: 'HTTP', tracks: 'Tracks', db: 'Database', host: 'Terminal' };
    const restoredTools = restoreMembers(layoutCtx()).map(paneKind).filter(k => k !== 'session').map(k => names[k]);
    const restoreCaption = rest > 1 ? [...new Set(restoredTools), `Grid ${rest}`].join(' · ') : 'No saved layout';
    const full = editMembers(lay, layoutCtx()).length >= GRID_MAX;
    const row = (glyph, label, key, onNow, why, title, run, caption = '') => h('button', { role: 'menuitemcheckbox', class: 'bitem', 'aria-checked': String(onNow), disabled: !!why, title: why || title,
        onclick: () => { close(); run(); } }, h('span', { class: 'bcheck', 'aria-hidden': 'true' }, onNow ? '✓' : ''), glyph === 'tracks' ? icon('tracks') : fi(glyph), h('span', { class: 'grow' }, label, caption ? h('span', { class: 'small mut', style: 'display: block' }, caption) : null), key ? h('kbd', {}, kbd(key)) : null);
    const items = [
        proj ? row('dir', 'Files', '⌘O', paneShown(FILES_PANE), '', 'switch the beside tool to Files; use Choose panes for multiple tools', () => dispatch({ t: 'pane', pane: FILES_PANE })) : null,
        proj && on('db') ? row('db', 'Database', '⌘D', paneShown(DB_HERE), '', 'switch the beside tool to this project\'s databases; use Choose panes for multiple tools', () => dispatch({ t: 'pane', pane: DB_HERE })) : null,
        proj && on('http') ? row('http', 'HTTP', '', paneShown(HTTP_PANE), '', 'switch the beside tool to HTTP; use Choose panes for multiple tools', () => dispatch({ t: 'pane', pane: HTTP_PANE })) : null,
        hasTracksPane(s) ? row('tracks', 'Tracks', '', paneShown(TRACKS_PANE), '', 'show the questions and tasks of this session', () => dispatch({ t: 'pane', pane: TRACKS_PANE }), tracksCaption(tracksOf(s), reference(s.id, 'session').raw)) : null,
        proj ? row('term', 'Terminal', '⌥⇧T', hostItems(state).some((x) => x.session === s.id && paneShown(x.id)), refHost(s.id) ? 'Open the remote Piper directly to use its host shells.' : full ? `${GRID_MAX} panes at most` : '', hostsOn() ? 'a host shell in this session’s working directory' : 'Enable Host shells in Settings to open a terminal beside this session', () => newGridShell(anchor)) : null,
        on('grid') ? row('grid', 'Another session…', '', false, full ? `${GRID_MAX} panes at most` : '', 'Choose a session to add without restoring a previous layout', () => addPaneMenu(anchor)) : null,
    ].filter((x) => !!x);
    const thumb = (id) => {
        const p = presetOf(id);
        const sh = shapeOf(id, id === 'auto' ? Math.max(1, Math.min(n || 2, GRID_MAX)) : Math.min(p.cap, Math.max(n, 2)));
        return h('span', { class: `lthumb ${sh.dir}` }, ...sh.groups.map((k) => h('span', { class: 'lgroup' }, ...Array.from({ length: k }, () => h('span', { class: 'lcell' })))));
    };
    // 9.135: Layout only where it changes the screen - the open grid with 2+ panes, one card per distinct shape
    const choices = on('grid') && open ? layoutChoices(n, effectiveGridLayout(n), (id) => effectiveGridLayout(n, id) === id) : [];
    const box = h('div', { class: 'layoutmenu besidemenu', role: 'menu', 'aria-label': 'beside the terminal' }, proj ? h('div', { class: 'sec-h lsec', title: s.path }, `Beside this session · ${s.title}`) : null, ...items, on('grid') && !open ? h('div', { class: 'lsec', role: 'separator' }) : null, on('grid') && !open ? row('history', 'Restore previous layout', '⌘G', false, rest > 1 ? '' : 'No saved layout', 'Restore the previous pane selection', () => toggleGrid(true), restoreCaption) : null, on('composer') && !hiddenTabs.has('composer') ? row('pen', 'Composer', '⌘E', composer.open(), live && (view === 'term' || view === 'convo') ? '' : 'only for a running session in Terminal or Conversation', 'multi-line input with templates', () => toggleComposer()) : null, choices.length ? h('div', { class: 'sec-h lsec' }, 'Layout', h('span', { class: 'mut small' }, ` · ${n} panes in grid`)) : null, choices.length ? h('div', { class: 'lgrid' }, ...choices.map((c) => h('button', {
        role: 'menuitemradio', class: 'lcard' + (c.on ? ' on' : ''), 'aria-checked': String(c.on), disabled: c.disabled,
        title: c.disabled ? 'needs more space - a wider window or fewer panes' : presetOf(c.id).label,
        onclick: () => { close(); setGridLayout(c.id); },
    }, thumb(c.id), h('span', { class: 'llabel' }, presetOf(c.id).label)))) : null, 
    // Single offers Choose panes too: the dialog starts from what is on screen, not from a hidden earlier pick
    on('grid') ? h('div', { class: 'lfoot' }, h('button', { class: 'ghost', onclick: () => { close(); gridChooser(!open); } }, 'Choose panes…'), h('span', { class: 'grow' }), open ? h('button', { class: 'ghost', onclick: () => { close(); toggleGrid(false); } }, kbd('Single ⌘G')) : null) : null);
    const close = () => { box.remove(); layoutMenuEl = null; closeBeside = () => undefined; document.removeEventListener('mousedown', off, true); anchor.setAttribute('aria-expanded', 'false'); };
    closeBeside = close;
    const off = (ev) => { if (!(ev.target instanceof Node && (box.contains(ev.target) || anchor.contains(ev.target))))
        close(); };
    box.addEventListener('keydown', (e) => {
        const bs = [...box.querySelectorAll('button:not(:disabled)')];
        const i = bs.indexOf(document.activeElement);
        const d = { ArrowDown: 1, ArrowUp: -1, ArrowRight: 1, ArrowLeft: -1 }[e.key];
        if (d)
            bs[Math.max(0, Math.min(bs.length - 1, i + d))]?.focus();
        else if (e.key === 'Escape') {
            close();
            anchor.focus();
        }
        else
            return;
        e.preventDefault();
        e.stopPropagation();
    });
    document.body.append(box);
    const r = anchor.getBoundingClientRect();
    const w = box.getBoundingClientRect().width;
    box.style.left = `${Math.max(4, Math.min(r.right - w, window.innerWidth - w - 4))}px`;
    box.style.top = `${r.bottom + 4}px`;
    layoutMenuEl = box;
    anchor.setAttribute('aria-expanded', 'true');
    box.querySelector('button:not(:disabled)')?.focus();
    document.addEventListener('mousedown', off, true);
}
function loadGridPick() {
    try {
        const v = JSON.parse(window.localStorage.getItem(machineKey(windowKey('piper.grid'))) ?? 'null');
        return Array.isArray(v) ? v.filter((x) => typeof x === 'string').slice(0, 3 * GRID_MAX) : null; // + panes kept while their module is off
    }
    catch {
        return null;
    }
}
/** the grid's panes are `ids` from now on, remembered in this browser */
function storePick(ids) {
    const next = keepPick(ids, gridPick, hostsOn(), on('db'), on('http'), hasTracksPane(session(active)));
    if (sharedWorkspace(next) && workspaceOwner) {
        rememberWorkspace(); // keep the one-session tools before joining a shared grid
        workspaceOwner = ''; // explicit multi-agent grids retain their global restore/capacity rules
    }
    gridPick = next;
    rememberWorkspace();
    try {
        window.localStorage.setItem(machineKey(windowKey('piper.grid')), JSON.stringify(gridPick));
    }
    catch {
        /* private window: the pick lasts until reload */
    }
}
/** change the grid's panes (starting from what is shown now), remember it in this browser */
function gridEdit(fn) {
    storePick(fn(gridMembers()));
    if (grid) {
        for (const t of terms.values())
            t.freeze(true);
        renderMain();
        window.setTimeout(() => { for (const t of terms.values())
            t.freeze(false); }, 200);
    }
}
/** a grid pane's title: what it shows (session / HOST strip / Database connection), ◀ ▶ (swap with the neighbour),
 *  ⋯ (open it as its tab / view), ⤢ (9.45: that pane alone - Single; ⤡ back to the grid), ✕ (out of the grid only -
 *  a shell keeps running) */
function paneLabel(el, id) {
    clear(el);
    const ids = gridIdsShown();
    const at = ids.indexOf(id);
    const z = zoomed() === id;
    const fixed = besideOnly(ids);
    const canSwap = (from, to) => !fixed || (paneKind(from) !== 'session' && paneKind(to) !== 'session');
    const canMove = (d) => at + d >= 0 && at + d < ids.length && canSwap(id, ids[at + d]);
    const move = (d) => { if (canMove(d))
        gridEdit((l) => swapPanes(l, id, ids[at + d])); };
    // 9.45: drag the title onto another pane = the two swap places
    el.draggable = !z && ids.some((other) => other !== id && canSwap(id, other));
    el.ondragstart = (e) => { e.dataTransfer?.setData('application/x-piper-pane', id); if (e.dataTransfer)
        e.dataTransfer.effectAllowed = 'move'; };
    const pane = el.parentElement;
    if (pane) {
        pane.ondragover = (e) => { if ((!fixed || paneKind(id) !== 'session') && e.dataTransfer?.types.includes('application/x-piper-pane')) {
            e.preventDefault();
            pane.classList.add('droptarget');
        } };
        pane.ondragleave = () => pane.classList.remove('droptarget');
        pane.ondrop = (e) => {
            pane.classList.remove('droptarget');
            const from = e.dataTransfer?.getData('application/x-piper-pane');
            if (!from)
                return;
            e.preventDefault();
            if (from !== id && canSwap(from, id))
                gridEdit((l) => swapPanes(l, from, id));
        };
    }
    const kind = paneKind(id);
    let alone;
    if (kind === 'host') {
        const x = hostItems(state).find((i) => i.id === id);
        const ex = x ? exitText(x) : '';
        el.append(h('span', { class: 'ht-pill' + (ex ? ' dead' : '') }, ex ? 'HOST' : 'HOST · no sandbox'), h('span', { class: 'name' }, x?.title ?? 'Host shell'), ex ? h('span', { class: 'ht-rc' }, ex) : h('span', { class: 'mut small mono', title: markBidi(x?.path ?? '') }, markBidi(tildePath(x?.path ?? '', state.host_terms?.user ?? ''))));
        if (ex && x) {
            const again = h('button', { class: 'mini', title: `a new host shell in ${x.project}, in this pane`,
                onclick: () => void hostView.open(x.project, again, (nid) => gridEdit((l) => l.map((i) => (i === id ? nid : i))), x.session ?? '') }, 'New shell here');
            el.append(again, h('button', { class: 'mini', title: 'close the ended shell', onclick: () => hostView.close(id) }, 'Close'));
        }
        alone = ['this shell in the Host view (⌥F12)', () => { hostView.pick(id); setView('host'); }];
    }
    else if (kind === 'files') {
        const p = files.project();
        el.append(h('span', { class: 'name' }, 'Files'), h('span', { class: 'mut small' }, p ? `${p} · follows the active session` : 'follows the active session'));
        alone = ['the whole Files tab', () => setView('files')];
    }
    else if (kind === 'http') { // 9.42
        const p = httpPanel.project();
        el.append(h('span', { class: 'name' }, 'HTTP'), h('span', { class: 'mut small' }, p ? `${p} · follows the active session` : 'follows the active session'));
        alone = ['the whole HTTP tab', () => setView('http')];
    }
    else if (kind === 'tracks') {
        el.append(h('span', { class: 'name' }, 'Tracks'), h('span', { class: 'mut small', title: 'follows the active session' }, 'follows the active session'), h('button', { type: 'button', class: 'link tk-projects', onclick: () => setView('tracks') }, 'All projects'));
        alone = ['Tracks for all projects', () => setView('tracks')];
    }
    else if (kind === 'db') {
        const c = dbPanes.get(id)?.view.current();
        const here = id === DB_HERE ? ' · follows the active session' : '';
        if (c)
            el.append(classBadge(c.cls), h('span', { class: 'name' }, c.label), h('span', { class: 'mut small' }, c.project + here));
        else
            el.append(h('span', { class: 'name' }, 'Database'), h('span', { class: 'mut small' }, here ? 'the active session\'s project - pick a connection below' : 'no connection yet - pick one below'));
        alone = ['this connection in the Database view', () => openDb(c?.name ?? '')];
    }
    else {
        const s = session(id);
        // F14: the bar is the state (dot) and the name; the words in its tooltip
        if (s)
            el.append(dot(s), h('span', { class: 'name', ondblclick: (event) => { event.stopPropagation(); if (s.kind !== 'advisor')
                    renameSession(s); }, title: `${rawProjectKey(s.project)} · double-click = rename · ${LABEL[s.state] ?? s.state}${s.state === 'waiting' || s.state === 'attention' ? ' · ' + ago(s.since || s.created) : ''}` }, s.kind === 'advisor' ? 'Global agent' : s.title));
        if (s && ['exited', 'error', 'blocked'].includes(s.state))
            el.append(h('button', { class: 'mini primary', disabled: !!s.moved, title: movedReason(s), onclick: () => void act(s, 'retry') }, continueLabel(s)));
        alone = ['the session\'s Conversation tab', () => { select(id); setView('convo'); }];
    }
    const owner = kind === 'host' ? hostItems(state).find((x) => x.id === id)?.session : id === DB_HERE ? active : '';
    if (owner)
        el.append(h('span', { class: 'chip pane-owner small', title: `Remembered with ${session(owner)?.title ?? owner}` }, h('i', { class: 'fi fi-link', 'aria-hidden': 'true' }), session(owner)?.title ?? owner));
    const more = h('button', { class: 'mini', title: 'more', 'aria-label': 'pane menu', onclick: () => {
            const r = more.getBoundingClientRect();
            // F14: ◀ ▶ moved here from the bar (dragging the title swaps too)
            const why = (d) => canMove(d) ? false : fixed && at + d >= 0 && at + d < ids.length ? 'the agent stays on the left, project tools on the right' : 'no pane there';
            popMenu([{ label: `Open ${alone[0]}`, run: alone[1] }, { label: z ? 'Back to the grid' : 'Alone (Single)', run: () => zoomPane(id), keys: kbd('⇧⌘⏎') },
                z ? false : { label: 'Move left', title: 'swap with the pane before (or drag the title)', disabled: why(-1), run: () => move(-1) },
                z ? false : { label: 'Move right', title: 'swap with the pane after (or drag the title)', disabled: why(1), run: () => move(1) },
                null, { label: 'Remove from grid', run: () => dispatch({ t: 'remove', id }) }], r.left - 160, r.bottom + 4, 'pane menu', () => more.focus());
        } }, fi('more', 'gi'));
    el.append(h('span', { class: 'pane-tools' }, kind === 'host' ? hostView.term(id, false)?.keysToggle?.() : kind === 'session' ? terms.get(id)?.keysToggle() : null, h('button', { class: 'mini', 'data-act': z ? 'unzoom' : 'zoom', title: kbd(z ? 'back to the grid (⇧⌘⏎)' : 'this pane alone - the grid keeps its panes (⇧⌘⏎)'),
        'aria-label': z ? 'back to the grid' : 'this pane alone', onclick: () => zoomPane(id) }, fi(z ? 'shrink' : 'expand', 'gi')), more, h('button', { class: 'mini', 'data-act': 'remove', title: kind === 'host' ? 'remove from grid (the shell keeps running)' : 'remove from grid', 'aria-label': 'remove from grid',
        onclick: () => dispatch({ t: 'remove', id }) }, fi('x', 'gi'))));
}
/** 9.45: ⤢ / ⇧⌘⏎ - the pane alone (a session becomes the active one, Single); zoomed already = back to the grid */
function zoomPane(id) {
    if (zoomed() || (!grid && view === 'term' && gridMembers().length > 1 && lay.center.kind === 'single')) {
        dispatch({ t: 'zoom', pane: '' });
        return;
    }
    if (paneKind(id) === 'session') {
        if (id !== active)
            makeActive(id);
        dispatch({ t: 'single' });
        return;
    }
    dispatch({ t: 'zoom', pane: id });
}
/** W26: the Database panes of the grid, each its own DbView (own connection, `piper.db.grid-n`); made when first
 *  shown, kept while the page lives (a view has no dispose - its timers run only while it is visible). D1: `db:here`
 *  lists only the active session's project (what the DB side pane was, `piper.db.side`) */
const dbHerePanes = new Map();
const dbPanes = new Map();
function dbPane(id) {
    const project = id === DB_HERE ? session(active)?.project ?? '' : '';
    const owner = id === DB_HERE ? active : '';
    let p = id === DB_HERE ? dbHerePanes.get(owner) : dbPanes.get(id);
    const previous = dbPanes.get(id);
    if (id === DB_HERE && previous !== p)
        previous?.el.classList.add('hidden');
    if (!p) {
        const dv = createDbView({
            onRegisterProject: () => { settings.show('projects'); setView('settings'); },
            toast, modal, closeModal,
            projects: () => state.projects.filter((x) => x.exists).map((x) => ({ key: x.key, title: x.title || x.key })),
            pending: () => state.pending,
            storeKey: id === DB_HERE ? 'side-' + owner : `grid-${id.slice(3)}`, compact: true,
            ...(id === DB_HERE ? { scope: () => project, session: owner } : {}),
            toAgent: (text) => toSession(text),
            // "→ <session>": the active session's composer gets it; none = no button
            agentLabel: () => { const s = session(active); return s && hasTerminal(s) ? (s.kind === 'advisor' ? 'Global agent' : s.title) : ''; },
        });
        dv.el.tabIndex = -1; // a click into the pane takes the keyboard there (its ⌘⇧L, ⌘S)
        const label = h('div', { class: 'tlabel' });
        const el = h('div', { class: 'term dbpane hidden' }, label, dv.el);
        // a connection picked / switched in the pane: its title now, not at the next poll
        dv.el.addEventListener('click', () => window.setTimeout(() => { if (grid && view === 'term')
            paneLabel(label, id); }, 400));
        dv.show();
        p = { view: dv, el, label };
        if (id === DB_HERE)
            dbHerePanes.set(owner, p);
    }
    dbPanes.set(id, p);
    return p;
}
/** W26: the keyboard went into a grid pane - it is the focused one (a session pane also becomes the active one) */
const gridFocusWired = new WeakSet();
function wireGridFocus(el, id) {
    if (gridFocusWired.has(el))
        return;
    gridFocusWired.add(el);
    const focus = (event) => {
        // A title control owns its action. Activating the pane here would replace it before click.
        if (event.target instanceof Element && event.target.closest('.tlabel button'))
            return;
        if (!grid || view !== 'term' || gridFocus === id)
            return;
        gridFocus = id; // a session pane: its onFocus also makes it the active one
        for (const p of gridIdsShown())
            gridEl(p)?.classList.toggle('focused', p === id);
        if (paneKind(id) === 'session')
            makeActive(id);
        syncTerminalKeys();
    };
    el.addEventListener('focusin', focus);
    el.addEventListener('pointerdown', focus);
}
/** the element of a shown grid pane */
function gridEl(id) {
    const k = paneKind(id);
    const s = k === 'session' ? session(id) : undefined;
    return k === 'session' ? s && hasPty(s) ? terms.get(id)?.el : sessionPanels.get(id) : k === 'db' ? dbPanes.get(id)?.el : k === 'files' ? filesPaneEl : k === 'http' ? httpPaneEl : k === 'tracks' ? tracksPaneEl : hostView.term(id)?.el;
}
/** the project of the focused grid pane (⌥⇧T opens the shell there), else the active session's */
function gridProject() {
    const k = paneKind(gridFocus);
    if (gridFocus && k === 'host')
        return hostItems(state).find((x) => x.id === gridFocus)?.project ?? '';
    if (gridFocus && k === 'db')
        return dbPanes.get(gridFocus)?.view.current()?.key ?? '';
    if (gridFocus && k === 'files')
        return files.project();
    if (gridFocus && k === 'http')
        return httpPanel.project();
    const s = session(k === 'tracks' ? active : gridFocus || active);
    return s?.kind === 'project' ? s.project : '';
}
const hostRunSeen = new Map(); // host_run: the run_at of each shell already handled
let hostRunPrimed = false;
/** host_run (hostrun.py): an allowed agent command is typed into its session's host shell - that shell goes beside
 *  the session when the session is the one on screen (the same place as ⌥⇧T), without taking the keyboard */
function placeHostRuns() {
    for (const x of hostItems(state)) {
        const at = x.run_at ?? 0;
        if (!at || (hostRunSeen.get(x.id) ?? 0) >= at)
            continue;
        hostRunSeen.set(x.id, at);
        if (!hostRunPrimed || !x.alive || paneShown(x.id))
            continue; // a run from before this page loaded stays where it is
        if (x.session !== active) {
            toast(`${x.title}: an allowed agent command runs in its host shell (⌥F12)`);
            continue;
        }
        if (!on('grid')) {
            toast(`${x.title}: the allowed command runs in the host shell - Host shells (⌥F12)`);
            continue;
        }
        if (editMembers(lay, layoutCtx()).length >= GRID_MAX) {
            toast(`The grid has ${GRID_MAX} panes - the agent's command runs in the Host view (⌥F12)`);
            continue;
        }
        dispatch({ t: 'add', id: x.id });
    }
    hostRunPrimed = true;
}
/** ⌥⇧T in the grid / Add to grid: a new host shell into the grid (W26 decision); a full grid keeps it in the Host view */
function newGridShell(at) {
    if (refHost(active)) {
        toast('Open the remote Piper directly to use its host shells.');
        return;
    }
    if (!hostsOn()) {
        settings.showFeature('host', () => setView('term'));
        setView('settings');
        return;
    }
    const s = session(active);
    const owner = s?.kind === 'project' ? s.id : '';
    const place = (nid) => {
        if (owner && active !== owner)
            select(owner);
        if (editMembers(lay, layoutCtx()).length >= GRID_MAX) {
            toast(`The grid has ${GRID_MAX} panes - the new shell is in the Host view (⌥F12)`);
            hostView.pick(nid);
            setView('host');
            return;
        }
        dispatch({ t: 'add', id: nid });
        window.setTimeout(() => hostView.term(nid)?.focus(), 50);
    };
    const existing = owner && hostItems(state).find((x) => x.session === owner && x.alive);
    if (existing) {
        place(existing.id);
        return;
    }
    void hostView.open(s?.project ?? gridProject(), at ?? slotEl, place, owner);
}
/** a Database pane into the grid (the lowest free db:n) */
function addDbPane() {
    const id = nextDbPane(editMembers(lay, layoutCtx()));
    if (!id) {
        toast(`The grid has ${GRID_DB_MAX} Database panes at most`);
        return;
    }
    dispatch({ t: 'add', id }); // a full grid: the reducer says so
}
const slotEl = h('div', { class: 'term slot' });
let gridCells = [];
const splitEls = new Map();
let gridResizeFrame = 0;
new ResizeObserver(() => {
    if (!grid || view !== 'term' || gridResizeFrame)
        return;
    gridResizeFrame = requestAnimationFrame(() => { gridResizeFrame = 0; if (grid && view === 'term')
        renderMain(); });
}).observe(bodyEl);
/** the splits per shape (W3: piper.gridfr2 {shapeKey: GridFr}); the old piper.gridfr seeds the shapes it had */
function loadGridFr(sh) {
    try {
        const all = JSON.parse(readStore('piper.gridfr2') ?? '{}');
        return fitFr(sh, all[shapeKey(sh)] ?? legacyFr(sh, JSON.parse(readStore('piper.gridfr') ?? 'null')));
    }
    catch {
        return fitFr(sh, null);
    }
}
function saveGridFr() {
    rememberWorkspace();
    try {
        const all = JSON.parse(readStore('piper.gridfr2') ?? '{}');
        all[shapeKey(gridShape)] = gridFr;
        writeStore('piper.gridfr2', JSON.stringify(all));
    }
    catch {
        writeStore('piper.gridfr2', JSON.stringify({ [shapeKey(gridShape)]: gridFr }));
    }
}
/** place the panes and the splitters from gridFr (no DOM moves, only styles) */
function layoutGrid() {
    const sh = shapeOf(effectiveGridLayout(gridCells.length), gridCells.length); // a layout never hides a pane
    if (shapeKey(sh) !== shapeKey(gridShape)) {
        gridShape = sh;
        gridFr = workspaceFr ? fitFr(sh, workspaceFr) : loadGridFr(sh);
        workspaceFr = null;
    }
    const rects = paneRects(gridShape, gridFr);
    gridCells.forEach((c, i) => {
        const r = rects[i];
        c.classList.add('gcell');
        Object.assign(c.style, { left: r.left, top: r.top, width: r.width, height: r.height });
    });
    const bars = splitBars(gridShape, gridFr);
    const want = new Set(bars.map((b) => b.key));
    for (const [k, el] of splitEls)
        if (!want.has(k)) {
            el.remove();
            splitEls.delete(k);
        }
    for (const b of bars) {
        let el = splitEls.get(b.key);
        if (!el) {
            el = splitter(b);
            splitEls.set(b.key, el);
        }
        if (!el.isConnected)
            bodyEl.append(el);
        Object.assign(el.style, b.rect);
    }
}
/** W26: host-shell / Database panes the grid does not show now are hidden (a host shell's terminal back in the Host
 *  view is left alone there) */
function hideGridExtras(shown) {
    for (const [id, p] of dbPanes)
        if (!shown.includes(id))
            p.el.classList.add('hidden');
    if (!shown.includes(FILES_PANE))
        filesPaneEl.classList.add('hidden');
    if (!shown.includes(HTTP_PANE))
        httpPaneEl.classList.add('hidden');
    if (!shown.includes(TRACKS_PANE)) {
        tracksPaneEl.classList.add('hidden');
        tracksSide.hide();
    }
    for (const x of hostItems(state)) {
        if (shown.includes(x.id))
            continue;
        const el = hostView.term(x.id, false)?.el;
        if (el?.parentElement === bodyEl)
            el.classList.add('hidden');
    }
}
function clearGridLayout() {
    // Removed/replaced panes stay mounted but are no longer in gridCells. Clear their
    // old dimensions too, or reopening an idle session in Single keeps its grid width.
    for (const c of bodyEl.querySelectorAll(':scope > .gcell')) {
        c.classList.remove('gcell');
        Object.assign(c.style, { left: '', top: '', width: '', height: '' });
    }
    gridCells = [];
    gridShape = { dir: 'col', groups: [] };
    for (const el of splitEls.values())
        el.remove();
    splitEls.clear();
}
/** a splitter in the gap: drag to resize (terminals frozen while dragging), double-click = halfway between its neighbours */
function splitter(b) {
    const { group, index, bar } = b;
    const el = h('div', { class: `gsplit ${bar}`, title: 'drag to resize, double-click = halfway between its neighbours' });
    el.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        el.setPointerCapture(e.pointerId);
        el.classList.add('drag');
        for (const t of terms.values())
            t.freeze(true);
        const box = bodyEl.getBoundingClientRect();
        const move = (ev) => {
            gridFr = dragSplit(gridFr, group, index, bar === 'v' ? (ev.clientX - box.left) / box.width : (ev.clientY - box.top) / box.height);
            layoutGrid();
        };
        const up = () => {
            el.classList.remove('drag');
            el.removeEventListener('pointermove', move);
            el.removeEventListener('pointerup', up);
            el.removeEventListener('pointercancel', up);
            saveGridFr();
            for (const t of terms.values())
                t.freeze(false); // one fit (one SIGWINCH) per pane, at the end
        };
        el.addEventListener('pointermove', move);
        el.addEventListener('pointerup', up);
        el.addEventListener('pointercancel', up);
    });
    el.addEventListener('dblclick', () => {
        gridFr = resetSplit(gridFr, group, index);
        layoutGrid();
        saveGridFr();
    });
    return el;
}
/** the empty grid cell "Add to grid" (W26): a live session, a host shell (an open one or a new one) or a Database pane */
/** 9.38, 9.45: the grid is just its panes - the "Add to grid" cell only when asked for: "+ Add
 *  pane", or the Grid click with fewer than 2 panes (fx.add); adding a pane or × takes it away */
function gridSlot(shown) {
    if (!gridAdd || !on('grid'))
        return null; // 9.37: without the grid module only the beside pair - nothing to add
    const members = gridMembers();
    if (members.length >= GRID_MAX || zoomed() || shown >= GRID_MAX)
        return null;
    clear(slotEl);
    // F14: a thin "+ Add pane", the choice in a popover; the count only near the limit
    const add = h('button', { class: 'ghost slot-add', 'aria-haspopup': 'menu', onclick: () => addPaneMenu(add) }, '+ Add pane');
    slotEl.append(add);
    if (members.length >= GRID_MAX - 2)
        slotEl.append(h('span', { class: 'mut small slot-n' }, `${members.length} of ${GRID_MAX} panes`));
    slotEl.append(h('button', { class: 'icon ghost slot-x', title: 'cancel adding a pane', 'aria-label': 'close', onclick: cancelGridAdd }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' })));
    slotEl.style.order = '99';
    if (slotFresh) { // asked for just now (Beside ▾, Grid): the popover opens at once
        slotFresh = false;
        window.setTimeout(() => { if (add.isConnected)
            addPaneMenu(add); }, 0);
    }
    return slotEl;
}
let slotFresh = false;
/** the sessions a picker offers, grouped as the overview has them */
const sessionPicks = (list) => pickGroups(list, on('lines') ? localState.lines?.items ?? [] : [], new Set(queue.needs().map((x) => x.session).filter(Boolean)));
/** F14: what "+ Add pane" offers - one list as in Beside ▾: sessions, host shells, the active session's Files /
 *  HTTP / Database, more Database panes; typing filters */
function addPaneEntries() {
    const members = gridMembers();
    const rest = state.sessions.filter((x) => hasTerminal(x) && !members.includes(x.id));
    const hosts = hostsOn() ? hostItems(state).filter((x) => x.alive && !members.includes(x.id)) : null; // D5: an ended one is no pane to add
    const dbs = members.filter((x) => paneKind(x) === 'db' && x !== DB_HERE).length;
    const cur = session(active);
    const proj = cur?.kind === 'project';
    const pname = proj ? projectShort(cur) : '';
    const ic = (name) => h('i', { class: `fi fi-${name}`, 'aria-hidden': 'true' }); // 9.120: line icons, as Beside ▾
    const shell = () => ic('term');
    const gp = gridProject();
    const picks = sessionPicks(rest);
    const group = (g) => [{ group: showBidi(g.title) }, ...g.rows.map(({ session: x, name, note }) => ({ id: x.id,
            label: h('span', { class: 'ap-row' }, dot(x), ' ', markBidi(name), note ? h('span', { class: 'mut' }, ` — ${markBidi(note)}`) : null),
            search: [g.title, name, note, x.title].join(' '), title: LABEL[x.state] ?? x.state, run: () => dispatch({ t: 'add', id: x.id }) }))];
    return [
        ...picks.filter((g) => g.title !== 'Leads').flatMap(group),
        { label: '+ New session…', run: () => newSessionDialog() },
        hosts ? { group: 'Host shells' } : false,
        ...(hosts ?? []).map((x) => ({ id: x.id, label: h('span', { class: 'ap-row' }, shell(), ' ', markBidi(`Host shell · ${x.title}`)), search: `host shell ${x.title}`,
            title: `a login shell on this Mac - no sandbox · ${x.path}`, run: () => dispatch({ t: 'add', id: x.id }) })),
        hosts ? { label: h('span', { class: 'ap-row' }, shell(), ' ', gp ? `+ New host shell in ${state.projects.find((p) => p.key === gp)?.title || gp}` : '+ New host shell…'),
            search: 'new host shell', keys: '⌥⇧T', title: 'a login shell on this Mac - no sandbox', run: () => newGridShell() } : false,
        proj ? { group: 'Beside the active session' } : false,
        proj && !members.includes(FILES_PANE) ? { label: h('span', { class: 'ap-row' }, ic('dir'), `Files · ${pname}`), search: `files ${pname}`, keys: '⌘O', run: () => dispatch({ t: 'add', id: FILES_PANE }) } : false,
        proj && on('http') && !members.includes(HTTP_PANE) ? { label: h('span', { class: 'ap-row' }, ic('http'), `HTTP · ${pname}`), search: `http ${pname}`, run: () => dispatch({ t: 'add', id: HTTP_PANE }) } : false,
        hasTracksPane(cur) && !members.includes(TRACKS_PANE) ? { label: h('span', { class: 'ap-row' }, icon('tracks'), 'Tracks'),
            search: `tracks ${pname}`, run: () => dispatch({ t: 'add', id: TRACKS_PANE }) } : false,
        proj && on('db') && !members.includes(DB_HERE) ? { label: h('span', { class: 'ap-row' }, ic('db'), 'Database · this project'), search: 'database this project', keys: '⌘D', run: () => dispatch({ t: 'add', id: DB_HERE }) } : false,
        on('db') ? { group: 'Database' } : false,
        on('db') ? { label: h('span', { class: 'ap-row' }, ic('db'), '+ Database pane'), search: 'database pane', title: 'a Database pane with its own connection, picked in the pane', hint: `${dbs} of ${GRID_DB_MAX}`,
            disabled: dbs >= GRID_DB_MAX ? `${GRID_DB_MAX} Database panes at most` : false, run: addDbPane } : false,
        ...picks.filter((g) => g.title === 'Leads').flatMap(group),
    ];
}
function addPaneMenu(anchor) {
    openMenu(anchor, addPaneEntries(), { className: 'addpane', label: 'Add pane', search: true, placeholder: 'Session, shell, Files, DB…', back: () => anchor.focus() });
}
function cancelGridAdd() {
    const back = gridAddBack;
    gridAddBack = null;
    gridAdd = false;
    if (back)
        commitLayout({ state: back.state, fx: { pick: back.pick } });
    else {
        syncLayout();
        render();
    }
}
/** focus a pane without changing the layout (grid) */
function makeActive(id) {
    if (id === active)
        return;
    unseen.delete(id);
    lastActive = active;
    active = id;
    syncLayout();
    if (composer.open())
        composer.sync();
    queue.render();
    renderMain();
    renderInspector();
}
/** on: by default the opposite of what the rail's Grid shows (pressed = the grid in the terminal view, G-N11-7) */
function toggleGrid(on) {
    dispatch(on === undefined ? { t: 'grid' } : { t: 'grid', on });
}
/** "Choose panes…": the grid's panes by kind, GRID_MAX in all, GRID_DB_MAX Database panes */
function gridChooser(fromSingle = false) {
    let sessions = state.sessions.filter((x) => !x.hidden && x.state !== 'exited');
    const hosts = hostsOn() ? hostItems(state) : null;
    // Opening excludes ended sessions. A selected session ending later stays visible with its current state.
    const chosen = (fromSingle ? editMembers(lay, layoutCtx()) : gridMembers()).filter((id) => paneKind(id) !== 'session' || sessions.some((x) => x.id === id));
    const show = h('button', { class: 'primary', onclick: () => {
            closeModal();
            dispatch({ t: 'choose', ids: [...chosen] });
        } }, 'Show');
    const list = h('div', { class: 'plist gridchooser' });
    const draw = () => {
        sessions = state.sessions.filter((x) => !x.hidden && (x.state !== 'exited' || chosen.includes(x.id)));
        show.disabled = chosen.length === 0;
        clear(list);
        const item = (id, name, note, max, path = false) => {
            const cb = h('input', { type: 'checkbox' });
            cb.checked = chosen.includes(id);
            cb.disabled = !cb.checked && (chosen.length >= GRID_MAX || max);
            cb.addEventListener('change', () => {
                const i = chosen.indexOf(id);
                if (cb.checked && i < 0)
                    chosen.push(id);
                else if (!cb.checked && i >= 0)
                    chosen.splice(i, 1);
                draw();
                list.querySelector(`input[data-id="${CSS.escape(id)}"]`)?.focus();
            });
            cb.dataset.id = id;
            // a host shell's cwd gives way to its name (a path), a state / connection note keeps its width (N10-A-10)
            return h('label', { class: 'pitem' }, h('span', { class: 'name' }, cb, ' ', name), h('span', { class: path ? 'mut' : 'mut gstate', title: path ? note : undefined }, note));
        };
        const groups = sessionPicks(sessions);
        const section = (g) => [h('div', { class: 'mut small sgroup' }, showBidi(g.title)), ...g.rows.map(({ session: x, name, note }) => item(x.id, h('span', {}, showBidi(name), note ? h('span', { class: 'mut' }, ` — ${showBidi(note)}`) : null), LABEL[x.state] ?? x.state, false))];
        if (!sessions.length)
            list.append(h('div', { class: 'mut small sgroup' }, 'Sessions'), h('p', { class: 'mut small' }, 'No session'));
        list.append(...groups.filter((g) => g.title !== 'Leads').flatMap(section));
        if (hosts) {
            // D5: running shells (and chosen ones), the ended rest folded away
            const { live: up, ended } = splitHosts(hosts, chosen);
            const row = (x) => item(x.id, `HOST · ${x.title}`, exitText(x) || tildePath(x.path, state.host_terms?.user ?? ''), false, !exitText(x));
            list.append(h('div', { class: 'mut small sgroup' }, 'Host shells · no sandbox'), ...(up.length ? up.map(row) : [h('p', { class: 'mut small' }, kbd('No host shell running - ⌥⇧T in the grid opens one into it'))]));
            if (ended.length)
                list.append(h('details', { class: 'ht-endfold' }, h('summary', { class: 'mut small' }, `Ended (${ended.length})`), ...ended.map(row)));
        }
        // 9.37: ⌘O / ⌘D's panes too - kept on Show, so they must be visible and removable here
        const proj = session(active)?.kind === 'project';
        const tracks = hasTracksPane(session(active));
        const here = [proj || chosen.includes(FILES_PANE) ? item(FILES_PANE, 'Files', 'the active session\'s project · ⌘O', false) : null,
            on('http') && (proj || chosen.includes(HTTP_PANE)) ? item(HTTP_PANE, 'HTTP requests', 'the active session\'s project', false) : null,
            tracks || chosen.includes(TRACKS_PANE) ? item(TRACKS_PANE, 'Tracks', 'follows the active session', !tracks) : null,
            on('db') && (proj || chosen.includes(DB_HERE)) ? item(DB_HERE, 'Database · this project', 'follows the active session · ⌘D', false) : null].filter((x) => !!x);
        if (here.length)
            list.append(h('div', { class: 'mut small sgroup' }, 'Beside the active session'), ...here);
        if (on('db')) {
            const dbs = chosen.filter((x) => paneKind(x) === 'db' && x !== DB_HERE).length;
            list.append(h('div', { class: 'mut small sgroup' }, `Database · max ${GRID_DB_MAX}`), ...Array.from({ length: GRID_DB_MAX }, (_, i) => `db:${i + 1}`)
                .filter((id) => dbPanes.has(id) || chosen.includes(id)).map((id) => {
                const c = dbPanes.get(id)?.view.current();
                return item(id, c ? `${c.project} · ${c.label}` : 'Choose a database…', `Panel ${id.slice(3)}`, dbs >= GRID_DB_MAX);
            }));
            const next = nextDbPane([...dbPanes.keys(), ...chosen]);
            if (next)
                list.append(h('button', { class: 'grid-db-add', title: 'Choose a connection in the new panel', disabled: chosen.length >= GRID_MAX, onclick: () => {
                        chosen.push(next);
                        draw();
                        list.querySelector(`input[data-id="${next}"]`)?.focus();
                    } }, h('span', { class: 'grid-db-add-icon', 'aria-hidden': 'true' }, '+'), ' Add database panel'));
        }
        list.append(...groups.filter((g) => g.title === 'Leads').flatMap(section));
    };
    let version = JSON.stringify(state.sessions.map(x => [x.id, x.state, x.title, x.hidden]));
    list.addEventListener('session-state-changed', () => {
        const next = JSON.stringify(state.sessions.map(x => [x.id, x.state, x.title, x.hidden]));
        if (next === version)
            return;
        version = next;
        const focused = list.querySelector('input:focus')?.dataset.id;
        draw();
        if (focused)
            list.querySelector(`input[data-id="${CSS.escape(focused)}"]`)?.focus();
    });
    draw();
    modal(`Panes in the grid (max ${GRID_MAX})`, list, h('div', { class: 'row' }, button('Cancel', closeModal), show));
    list.querySelector('input:not([disabled])')?.focus(); // N10-A-7: the keyboard starts in the dialog (it stayed on body)
}
function readStore(key, slot = windowSlot()) {
    try {
        return window.localStorage.getItem(machineKey(windowKey(key, slot)));
    }
    catch {
        return null;
    }
}
function writeStore(key, value) {
    try {
        window.localStorage.setItem(machineKey(windowKey(key)), value);
    }
    catch {
        /* private window: lasts until reload */
    }
}
/** W12: `piper.layout`, the five keys before it migrated once (and removed) */
function loadLayout() {
    const own = readStore(LAYOUT_KEY);
    const l = migrateLayout((key) => key === LAYOUT_KEY ? own ?? readStore(key, 1) : readStore(key), window.innerWidth);
    if (own === null) {
        // Inherit the side panels from the main workspace and start with an empty center.
        l.center = { kind: 'single' };
        writeStore(LAYOUT_KEY, JSON.stringify(persisted(l, false)));
        if (readStore(LAYOUT_KEY) !== null)
            for (const k of LEGACY_KEYS) {
                try {
                    window.localStorage.removeItem(k);
                }
                catch { /* ok */ }
            }
    }
    return l;
}
/** the booleans the renderers read, from the layout */
function syncLayout() {
    // 9.45: a grid of one pane is Single (the Add cell aside); a zoomed Files / Database / host pane is drawn by the grid
    grid = gridShown(lay, 'term', gridMembers().length, gridAdd) || !!zoomed();
    queueStrip = stripShown(lay);
    inspector = lay.right === 'context';
    drawer = lay.right === 'agent';
}
/** an ended session keeps its pid (its scrollback stays readable) - not a live ⌘\ partner (W12 #3) */
const livePty = (x) => hasPty(x) && x.state !== 'exited' && x.state !== 'error';
function layoutCtx() {
    const cur = session(active);
    return {
        view, active, lastActive, ids: state.sessions.map((x) => x.id), gridIds: gridMembers(), gridOther: gridMembers().some((x) => paneKind(x) !== 'session'),
        shown: view === 'term' ? grid ? gridIdsShown() : cur && hasPty(cur) ? [active] : [] : [], adding: gridAdd, focus: gridFocus,
        hasPty: (id) => { const x = session(id); return !!x && livePty(x); },
        hasSession: (id) => !!session(id),
        isEnded: (id) => { const s = session(id); return !!s && ['exited', 'error'].includes(s.state); },
        splitBlock: (id) => {
            const x = id ? session(id) : undefined;
            return x && hasPty(x) && !livePty(x) ? 'this session has no terminal (blocked, starting or ended)' : splitBlock(cur, x);
        },
        paneBlock: (pane) => (!cur ? 'Open a session first' : cur.kind !== 'project' ? 'Files, HTTP, Tracks and Database panes belong to a project session'
            : pane === DB_HERE && !on('db') ? 'The Database module is off (Settings > Features)'
                : pane === HTTP_PANE && !on('http') ? 'The HTTP module is off (Settings > Features)'
                    : pane === TRACKS_PANE && !hasTracksPane(cur) ? 'Tracks is unavailable for this project' : ''),
        gridOn: on('grid'), feedOn: !!state.feed?.on, sessionView: !GLOBAL_VIEWS.has(view) && !!cur,
        narrow: matchMedia('(max-width: 640px)').matches,
    };
}
/** the new layout in place: stored, the booleans, the drawer, the zen pill (the caller renders) */
function setLayout(next) {
    if (next === lay)
        return false;
    lay = next;
    writeStore(LAYOUT_KEY, JSON.stringify(persisted(lay, !!state.gui_flags?.restore_view)));
    syncLayout();
    rememberWorkspace();
    zenPill.hidden = !lay.zen;
    return true;
}
/** an action without a render of its own (activate, a view switch - their caller renders) */
function applyLayout(a) {
    const r = layoutReduce(lay, a, layoutCtx());
    if (r.fx.pick)
        storePick(r.fx.pick); // 9.45: a live session picked in the queue takes the focused session pane
    if (setLayout(r.state))
        drawDrawer(false);
    else
        syncLayout();
}
/** after a poll: a module / the Feed / the policy went off (I5) */
function reconcileLayout() {
    const r = layoutReduce(lay, { t: 'reconcile' }, layoutCtx());
    if (!setLayout(r.state))
        return;
    drawDrawer(false);
    if (r.fx.toast)
        toast(r.fx.toast);
}
/** W12: every layout input (keys, rail, header, palette) - the reducer decides, this carries out the effects */
function dispatch(a) {
    if (a.t === 'add' && a.id === TRACKS_PANE && !hasTracksPane(session(active)))
        return;
    const c = layoutCtx();
    const first = layoutReduce(lay, a, c);
    if (first.fx.refuse)
        return toast(first.fx.refuse);
    if (session(active)?.kind === 'project' && (a.t === 'pane' || (a.t === 'add' && paneKind(a.id) !== 'session')))
        ownWorkspace(active);
    // the terminal view first: the result from where it was asked (⌘\ in Files shows the 2-pane grid, it does not close it)
    const run = () => commitLayout(layoutReduce(lay, a, c));
    if (first.fx.toTerm && view !== 'term') {
        if (toTerm(run))
            run();
        return;
    }
    commitLayout(first);
}
function commitLayout(r) {
    const was = drawer;
    if (r.fx.add && !gridAddBack && lay.center.kind === 'single')
        gridAddBack = { state: lay, pick: gridMembers() };
    if (!r.fx.add && (r.fx.pick || r.state.center.kind === 'single'))
        gridAddBack = null;
    if (r.fx.pick)
        storePick(r.fx.pick); // D1/D2/9.45: every add / remove edits the grid's panes
    const wasAdd = gridAdd;
    gridAdd = r.state.center.kind === 'grid' && (r.fx.add ?? (r.fx.pick ? false : gridAdd));
    if (gridAdd && !wasAdd && r.fx.add)
        slotFresh = true;
    if (!setLayout(r.state))
        syncLayout();
    if (r.fx.next) { // 9.45: ✕ on the focused pane - its neighbour takes the focus
        if (paneKind(r.fx.next) === 'session') {
            gridFocus = '';
            if (r.fx.next !== active) {
                lastActive = active;
                active = r.fx.next;
            }
        }
        else
            gridFocus = r.fx.next;
    }
    if (!gridIdsShown().includes(gridFocus))
        gridFocus = '';
    if (grid && view === 'term' && !zoomed()) { // the grid shows: its pane is the active one
        const panes = gridSessions();
        if (panes.length && !panes.some((x) => x.id === active))
            active = panes[0].id;
    }
    if (composer.open())
        composer.sync();
    if (r.fx.hub)
        setView(session(active) || !moduleOn(state, 'gitlab') ? 'term' : 'gitlab'); // a module that is off has no view
    for (const t of terms.values())
        t.freeze(true);
    render();
    drawDrawer(was !== drawer);
    if (r.fx.toast)
        toast(r.fx.toast);
    if (r.fx.focus === 'queue')
        queue.focus();
    else if (r.fx.focus === 'detail')
        focusDetail();
    window.setTimeout(() => { for (const t of terms.values())
        t.freeze(false); }, 200);
}
function toggleSplit() {
    dispatch({ t: 'split' }); // D2: the 2-pane grid of the active + the previous session; on screen = off
}
/** `id` side by side with the active session - a 2-pane grid (from the rail's menu; ⌘\ pairs with the previous one) */
function splitWith(id) {
    unseen.delete(id);
    dispatch({ t: 'splitWith', id });
}
/** a KeyGate of shortcuts.ts: a module, or the GUI condition behind a key (D15) */
function gateOn(g) {
    return !g ? true : g === 'feed' ? !!state.feed?.on : g === 'nav' ? navOn() : g === 'inbox' ? viewOn('gitlab') : g === 'host' ? hostsOn() : on(g);
}
/** a global key is live while its Keys row is shown - the handler and the dialog read the same registry */
const keyOn = (k) => gateOn(keyGate(k));
function shortcuts() {
    const swap = !!state.gui_flags?.term_click_opens_files; // policy term_click_opens_files
    const groups = shownShortcuts(gateOn, FILES_FLAGS.keymap);
    const desc = (r) => (swap && r.k === 'click on a path' ? 'a menu: Files ↵, beside ⇧↵, IntelliJ, copy (⌘+click: Files tab, ⇧+click: IntelliJ)' : r.d);
    // N4 (F18 / T1): a sheet - the header with a filter and × stays, the groups flow in columns, each row is
    // what it does on the left and its key chips on the right
    const cols = h('div', { class: 'ks-cols' });
    const body = h('div', { class: 'ks-body' }, cols); // the body scrolls, the columns inside it only flow (a column box with a height would overflow sideways)
    const draw = (q) => {
        const shown = filterShortcuts(groups, q);
        cols.replaceChildren(...shown.map((g) => h('section', { class: 'ks-group' }, h('h4', {}, g.title), ...g.rows.map((r) => {
            const m = g.ctrl || r.ctrl ? 'Ctrl' : 'Alt';
            return h('div', { class: 'ks-row' }, h('span', { class: 'ks-d' }, kbd(desc(r), m)), h('span', { class: 'ks-k' }, ...keyChips(r.k).map((c) => c.kind === 'key' ? h('kbd', {}, kbd(c.t, m))
                : h('span', { class: c.kind === 'sep' ? 'ks-sep' : 'ks-t' }, kbd(c.t, m)))));
        }))));
        if (!shown.length)
            cols.append(h('p', { class: 'ks-none' }, 'No key matches “' + q.trim() + '”.'));
    };
    const find = h('input', { type: 'search', class: 'ks-find', placeholder: 'Filter keys', 'aria-label': 'Filter keys',
        oninput: () => draw(find.value) });
    draw('');
    modal('Keyboard shortcuts', h('div', { class: 'keysheet' }, h('div', { class: 'ks-head' }, h('h3', {}, 'Keyboard shortcuts'), find, h('button', { class: 'ks-x', 'aria-label': 'Close', title: 'Close (Esc)', onclick: closeModal }, h('i', { class: 'fi fi-x', 'aria-hidden': 'true' }))), body));
    find.focus();
}
function commands() {
    const cmds = [];
    // F18: Sessions · Actions · Go to · Leads · Ended; a row without a group is an action
    const goTo = [];
    const go = (c) => goTo.push({ ...c, group: 'Go to' });
    // what you do most first: switch (the ones that wait for you on top), then views and actions; the ended sessions last
    const order = [...state.sessions].filter((s) => !s.hidden).sort((a, b) => Number(!NEEDS_YOU.includes(a.state)) - Number(!NEEDS_YOU.includes(b.state)) || Number(a.state === 'exited') - Number(b.state === 'exited'));
    // D12: one row per session (⏎ switches), its actions behind →; the ended ones are a group at the end
    const ended = [];
    for (const s of order) {
        const name = s.kind === 'advisor' ? 'Global agent' : s.title;
        const history = [s.kind === 'advisor' || s.kind === 'workspace' ? 'all projects' : rawProjectKey(s.project), s.branch, s.first_prompt, s.last_prompt].filter(Boolean).join(' · ');
        const sub = [{ label: 'Switch to it', run: () => select(s.id) }];
        if (canStop(s))
            sub.push({ label: 'Stop…', run: () => confirmStop(s) });
        const switchTo = !sshOnly(s.id) && s.claude_session ? switchTarget(s, on('codex'), remoteAgents(s.id)) : null;
        if (switchTo && !s.moved)
            sub.push({ label: `Continue with ${agentName(switchTo)}…`, hint: 'stops it, hands the conversation over as a file', run: () => confirmSwitch(s) });
        if (!s.moved && !sshOnly(s.id) && ['exited', 'error', 'blocked'].includes(s.state))
            sub.push({ label: continueLabel(s), hint: history, run: () => void act(s, 'retry') });
        // F18: state · branch, never the raw prompt (it still matches); ⇧↵ = beside the active one
        // 9.141: one a restart interrupted stays among the Sessions, marked, until restored or dismissed
        const intr = s.state === 'exited' && !!s.interrupted;
        const row = { label: name, icon: dot(s), hint: [LABEL[s.state] ?? s.state, s.branch].filter(Boolean).join(' · '), search: history, run: () => select(s.id), sub,
            ...(hasTerminal(s) && s.id !== active && on('grid') ? { beside: () => splitWith(s.id) } : {}) };
        if (intr)
            cmds.push({ ...row, group: 'Sessions', hint: ['interrupted · ' + wasWord(s.interrupted.was), s.branch].filter(Boolean).join(' · '), search: history + ' interrupted restart' });
        else if (['exited', 'error'].includes(s.state))
            ended.push({ ...row, group: 'Ended', folded: true });
        else
            cmds.push({ ...row, group: s.kind === 'lead' ? 'Leads' : 'Sessions' });
    }
    if (!mobileLimited() && !localMvp())
        cmds.push({ label: 'Server settings…', hint: 'SSH connections', run: () => { setView('settings'); settings.show('servers'); } });
    if (!state.sessions.some((s) => s.kind === 'advisor' && LIVE.has(s.state))) {
        cmds.push({ label: 'Start the Global agent', run: () => void start('advisor', '', ''), module: 'agent' });
    }
    cmds.push({ label: 'Resume conversation…', hint: 'search saved Claude and Codex conversations in all projects; resume or fork', run: () => showResume() });
    cmds.push({ label: 'New session…', hint: 'with a task', run: () => newSessionDialog() });
    if (!localMvp() && !rebuildState().by)
        cmds.push(rebuildArmed() // while a start builds the image: nothing to arm or cancel
            ? { label: 'Cancel the pending image rebuild', hint: 'the next start keeps the current image', run: () => void setRebuild(false) }
            : { label: 'Rebuild sandbox image at the next start', hint: 'a new agent CLI and apt packages, several minutes', run: () => void setRebuild(true) });
    // A1: the inbox and "from an issue" follow the forge modules (GitLab or GitHub), like the rail - not gitlab alone
    const forge = viewOn('gitlab') ? inboxName(state.inbox) : '';
    if (forge)
        cmds.push({ label: `New session from ${forge === 'Inbox' ? 'an' : `a ${forge}`} issue…`, hint: 'task from the issue and its comments', run: () => newSessionDialog(true) });
    // F18: the four "Queue: …" rows are one, their variants behind ›
    const qsub = [{ label: 'The whole queue', hint: 'Overview icon', run: () => dispatch({ t: 'overview' }) }];
    if (queueShown())
        qsub.push({ label: 'Hide (a wide terminal)', run: () => toggleQueue(false) });
    if (queueShown() && !stripOn())
        qsub.push({ label: 'Fold to the rail', hint: '⌘B', run: () => toggleStrip() });
    qsub.push({ label: 'Focus it', hint: '⌘⇧L', run: focusQueue });
    go({ label: 'Queue', hint: 'fold / focus', keys: queueShown() && !stripOn() ? '⌘B' : '⌘⇧L', search: 'queue overview hide fold focus', run: () => dispatch({ t: 'overview' }), sub: qsub });
    if (state.feed?.on)
        go({ label: 'Chat with the Global agent', hint: '⌘0', run: () => toggleDrawer(true) });
    if (state.inbox && forge) {
        const act = { focus: () => inbox.focus(), refresh: () => { setView('gitlab'); inbox.refresh(); }, rules: () => inbox.openRules() };
        for (const c of inboxCommands(forge, on('gitlab'), state.inbox.new))
            (c.act === 'focus' ? go : (x) => cmds.push(x))({ label: c.label, hint: c.hint, run: act[c.act] });
    }
    if (state.prod?.on) {
        go({ label: 'Production check', hint: 'the report of the morning check', run: () => setView('prod') });
        cmds.push({ label: 'Check production', hint: 'the morning production check of errors and alerts, now', run: () => { setView('prod'); prod.run('check'); } });
    }
    for (const c of layoutCommands(lay, view, GRID_MAX, gridMembers().length, gridAdd, restoreMembers(layoutCtx()).length))
        cmds.push({ label: c.label, hint: c.hint, run: () => dispatch(c.action), ...(c.module ? { module: c.module } : {}) });
    cmds.push({ label: 'Grid: choose panes…', hint: 'sessions, host shells, Database', run: gridChooser, module: 'grid' });
    if (hostsOn())
        cmds.push({ label: 'Grid: add host shell', hint: '⌥⇧T in the grid · no sandbox', run: () => newGridShell(), module: 'grid' });
    if (on('db'))
        cmds.push({ label: 'Grid: add Database pane', hint: `its own connection · max ${GRID_DB_MAX}`, run: addDbPane, module: 'grid' });
    cmds.push({ label: 'Next session waiting for you', hint: '⌘J', run: nextWaiting });
    if (railOrder.length)
        cmds.push({ label: 'Running: default session order', hint: 'drops the manual order', run: () => saveRailOrder([]) });
    // N9: the views of a session have nothing to show without one (an empty page): offered only with a session open
    const shown0 = session(active);
    if (shown0)
        go({ label: 'Project files', hint: 'browser', run: () => setView('files') });
    go({ label: 'HTTP requests', hint: '.http files', run: () => setView('http'), module: 'http' });
    go({ label: 'Database', hint: 'tables, SQL console, connections', run: () => openDb(), module: 'db' });
    if (state.host_terms?.on) { // W2
        go({ label: 'Host shells', hint: `${kbd('⌥F12')} · login shells on this Mac, no sandbox`, run: () => toggleHost() });
        for (const p of state.projects.filter((x) => x.exists && !refHost(x.key)))
            go({ label: `Host shell: ${p.title || rawProjectKey(p.key)}`, hint: 'no sandbox', run: () => openHostShell(p.key) });
    }
    go({ label: 'Open file…', hint: '⌘P', run: quickOpen });
    // D1: Files / the project's Database as a grid pane next to the session
    if (shown0?.kind === 'project')
        cmds.push({ label: filesPaneShown() ? 'Files pane: close' : 'Files pane beside the session', hint: '⌘O', run: () => dispatch({ t: 'pane', pane: FILES_PANE }) });
    if (shown0?.kind === 'project' && on('http'))
        cmds.push({ label: paneShown(HTTP_PANE) ? 'HTTP pane: close' : 'HTTP pane beside the session (this project\'s .http requests)', run: () => dispatch({ t: 'pane', pane: HTTP_PANE }) });
    if (hasTracksPane(shown0))
        cmds.push({ label: paneShown(TRACKS_PANE) ? 'Tracks pane: close' : 'Tracks pane beside the session', run: () => dispatch({ t: 'pane', pane: TRACKS_PANE }) });
    if (shown0?.kind === 'project' && on('db'))
        cmds.push({ label: paneShown(DB_HERE) ? 'Database pane: close' : 'Database pane beside the session (this project: dev / test / prod)', hint: '⌘D', run: () => dispatch({ t: 'pane', pane: DB_HERE }) });
    if (shown0)
        go({ label: 'Search the project…', hint: '⌘⇧F', run: () => { setView('files'); files.searchMode(); } });
    if (filesShown() && files.hasFile()) {
        cmds.push({ label: 'File: diff against HEAD', hint: '⌘⇧D', run: () => files.toggleDiff() });
        cmds.push({ label: 'File: find usages of the identifier at the caret', hint: '⌥F7', run: () => files.findUsages() });
        cmds.push({ label: 'File: insert the reference into the prompt', hint: '⌥⏎', run: () => files.insertRef() });
    }
    cmds.push({ label: 'New scratch file…', hint: '⌥⇧S · development/scratch, never committed', run: () => newScratch() });
    if (filesShown())
        cmds.push({ label: 'Files: tool panel (usages, search, problems, diagnostics, turns)', hint: kbd('⌘⌥↓', 'Ctrl'), run: () => files.togglePanel() });
    if (shown0)
        go({ label: 'Conversation', hint: 'active session, readable transcript', run: () => setView('convo') });
    const act0 = session(active);
    if (act0 && act0.pid !== null && LIVE.has(act0.state) && !act0.tty) {
        cmds.push({ label: attachLabel(state.terminal_app), hint: 'piper attach (Settings > Terminal)', run: () => void openInTerminal(act0) });
    }
    cmds.push({ label: 'Search the conversations of all sessions…', run: () => convo.searchAll() });
    if (shown0)
        go({ label: 'Session history', run: () => setView('history') });
    go({ label: 'Piper audit', hint: 'audit.log', run: () => setView('audit') });
    go({ label: 'Token usage', hint: 'per day and project', run: () => setView('usage'), module: 'usage' });
    go({ label: 'Lines', hint: 'tasks in fixed steps with gates', run: () => setView('lines'), module: 'lines' });
    if (on('lines'))
        cmds.push({ label: 'Lines: start a line', hint: 'from an issue or a text, in a project that has lines', run: () => { setView('lines'); linesView.startDialog(); }, module: 'lines' });
    if (viewOn('tracks'))
        go({ label: 'Tracks', hint: 'questions and tasks across your projects', run: () => setView('tracks') });
    go({ label: 'Timesheet', hint: 'time by issue and day', run: () => setView('timesheet'), module: 'timesheet' });
    { // Notes (module notes); the phone has the same screen (board 07)
        go({ label: 'Notes', hint: 'your own notes and stashed files on this computer', run: () => setView('notes'), module: 'notes' });
        cmds.push({ label: 'Notes: quick note', hint: 'a line at the end of the main note', keys: kbd('⌘⇧J'), run: () => quickNote('line'), module: 'notes' }, { label: 'Notes: new file', hint: 'a new file in the notes folder', run: () => quickNote('file'), module: 'notes' }, { label: 'Notes: paste as file', hint: 'the clipboard as its own file', run: () => void navigator.clipboard.readText().then((t) => quickNote('file', t), () => quickNote('file')), module: 'notes' });
        const folder = notes.status()?.path;
        if (folder && notes.status()?.state === 'ok' && canReveal())
            cmds.push({ label: 'Notes: reveal folder', hint: revealLabel(), run: () => revealPath(folder, toast), module: 'notes' });
    }
    if (!mobileLimited())
        go({ label: 'Settings', hint: '⌘, · features, GitLab, projects, isolation', run: () => setView('settings') });
    if (!mobileLimited() && !localMvp())
        go({ label: 'Setup: installation check & features', hint: 'what this machine needs, which modules you see', run: () => setView('setup') });
    const cur = session(active);
    if (cur?.kind === 'project') {
        go({ label: 'Git window', hint: `${rawProjectKey(cur.project)} · branches, worktrees, the log`, run: () => git.gitWindow(cur.project) });
    }
    if (on('composer'))
        cmds.push({ label: 'Composer', hint: '⌘E', run: () => toggleComposer() });
    go({ label: 'Recent alerts', hint: 'the last toasts and desktop notices (the bell)', run: () => openNotices() });
    go({ label: 'Keyboard shortcuts', hint: 'Keys in the activity bar', run: shortcuts });
    cmds.push({ label: 'Mattermost: notifications and test', hint: 'incoming webhook', run: () => void openMattermost(modal, toast), module: 'mattermost' });
    if (shown0)
        go({ label: 'Context panel: issue, Git, diagnostics, isolation', hint: '⌘I', run: toggleInspector });
    const dash = window.__PIPER__?.dashboardUrl;
    if (on('stack_overview') && on('stack'))
        go({ label: 'Show running stacks', hint: 'Including substacks · Stop all', module: 'stack_overview',
            run: () => { const button = stacksAnchor(); if (button)
                globalStacks.toggle(button); } });
    if (dash && state.stack_up !== false)
        go({ label: 'Open the stacks dashboard', hint: dash, run: () => window.open(dash, 'dev-stacks', 'noopener'), module: 'stack' });
    // D12: no "New session in <project>" rows - New session… picks the project
    const sessions = cmds.filter((c) => c.group === 'Sessions');
    const leads = cmds.filter((c) => c.group === 'Leads');
    const actions = cmds.filter((c) => c.group !== 'Sessions' && c.group !== 'Leads').map((c) => ({ ...c, group: 'Actions' }));
    return keepOn([...sessions, ...actions, ...goTo, ...leads, ...ended], on);
}
function palette() {
    const cmds = commands();
    openPalette((el, focus) => {
        mountOverlay('Commands', false, el);
        focus.focus();
    }, closeModal, cmds);
}
boot();
/** 9.107: true the first time this browser sees the key (storage blocked = every time) */
function firstTimeHere(key) {
    try {
        if (localStorage.getItem(key))
            return false;
        localStorage.setItem(key, '1');
    }
    catch { /* private window: show it */ }
    return true;
}
/** 9.109: a phone-width window (the N10 queries, 9.108) */
function phoneWidth() {
    return matchMedia('(max-width: 640px)').matches;
}
//# sourceMappingURL=main.js.map