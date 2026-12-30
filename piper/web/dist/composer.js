import { machineStorage } from './environment.js';
// Composer: a multi-line input under the terminal with
// templates and history. ⌘⏎ sends to the session (piperd types it as a bracketed paste
// + Enter, audited). Templates and history are per-browser conveniences (localStorage).
// D7: the only text input for a session - collapsed (target, 2 rows, ⏎ sends) it is the Conversation's reply
// bar and the queue's Reply r; the expand icon / ⌘E unfold it with the templates and To all….
import { isSend, sendHint } from './sendkeys.js';
import { kbd } from './clipkeys.js';
import { clear, fi, h } from './dom.js';
import { cutText, markBidi } from './text.js';
const HIST_KEY = 'piper.composer.history';
const DRAFT_KEY = 'piper.composer.draft'; // sessionStorage: survives a reload of this tab, never shows in another
const TPL_KEY = 'piper.composer.templates';
const HIST_MAX = 50;
const QUEUE_KEY = 'piper.composer.queue'; // sessionStorage, like the draft: a reload keeps (and still delivers) it
const QUEUE_TICK = 1000;
const QUEUE_COOL = 3000; // after a delivery: the session has time to start working before the next one goes
export function enqueue(q, to, text, id = String(Date.now()) + Math.random().toString(36).slice(2, 6)) {
    return [...q, { id, to, text }];
}
/** the next message to deliver: the oldest not failed one whose session is idle (one per session, oldest first) */
export function nextReady(q, busy, cooling = () => false) {
    const seen = new Set();
    for (const x of q) {
        if (seen.has(x.to))
            continue;
        seen.add(x.to);
        if (!x.failed && !busy(x.to) && !cooling(x.to))
            return x;
    }
    return null;
}
/** Edit: the message leaves the queue, its text goes back into the field */
export function takeQueued(q, id) {
    const x = q.find((y) => y.id === id);
    return { q: q.filter((y) => y.id !== id), text: x?.text ?? '' };
}
export const DEFAULT_TEMPLATES = [
    { name: 'Run tests', text: 'Run the whole relevant test suite and summarize the result (what passed, what did not and why).' },
    { name: 'Verify and summarize', text: 'Verify that the change does what it should (build + tests), and briefly summarize what you changed and what remains unverified.' },
    { name: 'Diff review', text: 'Go through the git_diff of your changes critically as a reviewer: bugs, missing tests, unnecessary changes.' },
    { name: 'Status', text: 'Where are you? What is done, what remains and what are you waiting on from me?' },
];
function load(key, dflt) {
    try {
        const raw = machineStorage(window.localStorage).getItem(key);
        return raw ? JSON.parse(raw) : dflt;
    }
    catch {
        return dflt;
    }
}
function save(key, v) {
    try {
        machineStorage(window.localStorage).setItem(key, JSON.stringify(v));
    }
    catch {
        /* private window: history just is not kept */
    }
}
/** newest first, no duplicates, at most HIST_MAX */
export function pushHistory(list, text) {
    return [text, ...list.filter((x) => x !== text)].slice(0, HIST_MAX);
}
/** the placeholder: where the text goes and that a working session queues it; full also says what sends it (D7) */
export function composerHint(title, compact, busy) {
    if (compact)
        return busy ? 'Claude is working - queued until the turn ends' : `Reply to ${title}…`;
    return `Message for the session${busy ? ' - Claude is working: queued until the turn ends' : ''} · ${sendHint('doc')} · ⌥↑/⌥↓ history`;
}
/** the collapsed composer's key line under the text */
export const COMPACT_KEYS = `${sendHint('chat')} · Esc close`;
/** the unsent text and its target session (a reload must not lose a written message) */
function draftStore() {
    try {
        return machineStorage(window.sessionStorage);
    }
    catch {
        return null;
    }
}
export function createComposer(deps) {
    const el = h('div', { class: 'composer hidden' });
    const ta = h('textarea', { rows: 4 });
    const tpl = h('select', { title: 'templates' });
    const target = h('span', { class: 'ctarget-label small' });
    let hist = load(HIST_KEY, []);
    let hpos = -1;
    let draft = ''; // what was typed before ⌥↑ started walking the history: ⌥↓ past the newest gives it back
    let bound = ''; // the session a draft is written for: switching the view does not retarget it
    let pinned = false; // Reply r: bound to that session even while empty, until sent / closed / it ends
    let compact = false;
    let revision = 0;
    let run;
    let inFlight;
    let stash = []; // nested replies retain each draft and its original recipient
    let sending = false;
    let queue = [];
    const sentAt = new Map();
    try {
        const raw = JSON.parse(draftStore()?.getItem(QUEUE_KEY) ?? '[]');
        if (Array.isArray(raw))
            queue = raw.filter((x) => !!x && typeof x.id === 'string' && typeof x.to === 'string' && typeof x.text === 'string');
    }
    catch { /* no queue */ }
    try {
        const d = JSON.parse(draftStore()?.getItem(DRAFT_KEY) ?? 'null');
        if (d && typeof d.text === 'string') {
            if (Array.isArray(d.stash))
                stash = d.stash.filter(x => x && typeof x.text === 'string' && typeof x.to === 'string');
            ta.value = d.text;
            bound = d.to ?? '';
            run = d.run;
            pinned = d.pinned === true;
            el.classList.remove('hidden');
        }
    }
    catch { /* no draft */ }
    const keepDraft = () => {
        try {
            if (ta.value || stash.length)
                draftStore()?.setItem(DRAFT_KEY, JSON.stringify({ text: ta.value, to: bound, run, pinned, stash }));
            else
                draftStore()?.removeItem(DRAFT_KEY);
        }
        catch { /* private window: the draft is just not kept */ }
    };
    /** show where ⌘⏎ sends; an empty draft follows the shown session */
    function sync() {
        const cur = deps.current();
        if (pinned && deps.live && !deps.live(bound))
            unpin();
        if (!pinned && (!bound || !ta.value.trim()))
            bound = cur;
        if (!ta.value.trim())
            run = deps.run?.(bound);
        target.textContent = markBidi(`To ${deps.title(bound)}${pinned && bound !== cur ? ' (reply)' : bound !== cur ? ' (not the shown session)' : ''}`);
        target.classList.toggle('warn', bound !== cur && !pinned);
        target.classList.toggle('pin', pinned);
        ta.placeholder = markBidi(kbd(composerHint(deps.title(bound), compact, !!deps.busy?.(bound)), 'Ctrl'));
        const why = deps.blocked?.(bound) || '';
        sendBtn.disabled = sending || !!why || !ta.value.trim();
        sendBtn.title = markBidi(why || kbd(sendHint(compact ? 'chat' : 'doc'), 'Ctrl'));
        keepDraft();
        drawQueue();
    }
    /** F05: the held messages of the session written to, as cards above the field */
    const qEl = h('div', { class: 'cqueue', role: 'list', 'aria-label': 'Queued messages' });
    function keepQueue() {
        try {
            const storage = draftStore();
            if (!storage)
                return false;
            if (queue.length)
                storage.setItem(QUEUE_KEY, JSON.stringify(queue));
            else
                storage.removeItem(QUEUE_KEY);
            return true;
        }
        catch {
            return false;
        }
    }
    function drawQueue() {
        clear(qEl);
        for (const x of queue.filter((y) => y.to === (bound || deps.current()))) {
            qEl.append(h('div', { class: `cq-card${x.failed ? ' failed' : ''}`, role: 'listitem' }, h('span', { class: 'cq-label' }, x === inFlight ? 'Sending…' : x.failed ? 'Check terminal' : 'Queued'), h('span', { class: 'cq-text', title: x.failed ? markBidi(x.failed) : 'sent when the turn ends' }, markBidi(cutText(x.text.replace(/\s+/g, ' '), 200))), x.failed && x !== inFlight ? h('button', { class: 'ghost small', onclick: () => {
                    const selected = deps.run?.(x.to);
                    deps.confirm(`Retry to ${deps.title(x.to)}?`, `${x.failed}\nCheck the terminal first.\n\n${x.text}`, () => {
                        if (!x.failed || x === inFlight || selected !== deps.run?.(x.to))
                            return;
                        x.run = selected;
                        delete x.failed;
                        keepQueue();
                        drawQueue();
                    });
                } }, 'Retry') : null, h('button', { class: 'ghost small', disabled: x === inFlight, title: 'back into the field', onclick: () => {
                    if (x === inFlight)
                        return;
                    if (!ta.value.trim())
                        run = x.run;
                    const t = takeQueued(queue, x.id);
                    queue = t.q;
                    keepQueue();
                    ta.value = ta.value.trim() ? `${t.text}\n${ta.value}` : t.text;
                    sync();
                    ta.focus();
                } }, 'Edit'), h('button', { class: 'icon small', disabled: x === inFlight, 'aria-label': 'Delete the queued message', title: 'delete', onclick: () => {
                    if (x === inFlight)
                        return;
                    queue = takeQueued(queue, x.id).q;
                    keepQueue();
                    drawQueue();
                } }, fi('x', 'gi'))));
        }
        qEl.classList.toggle('hidden', !qEl.childNodes.length);
    }
    /** deliver one held message whose session no longer works (a session that ended keeps it as Not sent) */
    async function deliver() {
        if (!queue.length || sending)
            return;
        for (const x of queue)
            if (!x.failed) {
                const why = deps.blocked?.(x.to);
                if (why)
                    x.failed = why;
                else if (deps.live && !deps.live(x.to))
                    x.failed = 'the session ended';
                else if (deps.run && (!x.run || x.run !== deps.run(x.to)))
                    x.failed = 'the target session changed';
            }
        const x = nextReady(queue, (id) => !!deps.busy?.(id), (id) => Date.now() - (sentAt.get(id) ?? 0) < QUEUE_COOL);
        if (x) {
            // A reload between submission and receipt must restore an uncertain
            // item, never a new ready-to-send copy. Persist this before the request.
            x.failed = 'Delivery unconfirmed. Check the terminal before retrying.';
            if (!keepQueue()) {
                x.failed = 'Queue storage unavailable. Check the saved queue before retrying.';
                deps.toast(x.failed);
                drawQueue();
                return;
            }
            sending = true;
            inFlight = x;
            sync();
            try {
                if (await deps.sendTo(x.to, x.text, x.run)) {
                    queue = queue.filter((y) => y.id !== x.id);
                    sentAt.set(x.to, Date.now());
                }
            }
            catch {
                deps.toast(x.failed);
            }
            finally {
                sending = false;
                inFlight = undefined;
                sync();
            }
        }
        keepQueue();
        drawQueue();
    }
    window.setInterval(() => void deliver(), QUEUE_TICK);
    ta.addEventListener('input', () => { revision++; sync(); });
    const templates = () => load(TPL_KEY, DEFAULT_TEMPLATES);
    const fillTemplates = () => {
        clear(tpl);
        tpl.append(h('option', { value: '' }, 'template…'));
        templates().forEach((t, i) => tpl.append(h('option', { value: String(i) }, t.name)));
    };
    tpl.addEventListener('change', () => {
        const t = templates()[Number(tpl.value)];
        if (t)
            ta.value = ta.value ? `${ta.value}\n${t.text}` : t.text;
        tpl.value = '';
        sync();
        ta.focus();
    });
    /** A draft still belongs to the original run, including when sent to a group. */
    function sameRun(to, selected, retry) {
        if (!deps.run || (selected && run === selected))
            return true;
        if (!selected) {
            deps.toast('The session is unavailable. Your draft was kept.');
            return false;
        }
        const raw = ta.value, rev = revision;
        deps.confirm(`Send to the new run of ${deps.title(to)}?`, raw.trim(), () => {
            if (sending || rev !== revision || raw !== ta.value || to !== bound || selected !== deps.run?.(to))
                return;
            run = selected;
            retry();
        });
        return false;
    }
    async function send() {
        const raw = ta.value, rev = revision;
        const text = raw.trim();
        if (!text || sending)
            return; // a second ⌘⏎ while the first is on its way
        const why = deps.blocked?.(bound || deps.current());
        if (why) {
            deps.toast(why);
            sync();
            return;
        }
        const to = bound || deps.current();
        const selected = deps.run?.(to);
        if (!sameRun(to, selected, send))
            return;
        sending = true;
        sendBtn.disabled = true;
        const busy = !!deps.busy?.(to);
        try {
            if (busy) { // F05: held as a card until the turn ends (Edit / ✕ while it waits)
                queue = enqueue(queue, to, text);
                queue[queue.length - 1].run = selected;
                if (!keepQueue()) {
                    queue.pop();
                    return deps.toast('Queue storage unavailable. Your draft was kept.');
                }
            }
            if (busy || await deps.sendTo(to, text, selected)) {
                hist = pushHistory(hist, text);
                save(HIST_KEY, hist);
                if (rev !== revision || ta.value !== raw || bound !== to || run !== selected)
                    return;
                hpos = -1;
                draft = '';
                ta.value = '';
                if (compact)
                    deps.toast(busy ? `Queued for ${deps.title(to)} - sent when the turn ends` : `Sent to ${deps.title(to)}`);
                if (pinned)
                    close(); // a reply from the queue is done
                else {
                    unpin();
                    sync();
                }
            }
        }
        finally {
            sending = false;
            sync();
        }
    }
    ta.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !e.isComposing) {
            e.preventDefault();
            e.stopPropagation(); // the global Esc (palette, grid focus) never sees it
            close();
        }
        else if (isSend(e, compact ? 'chat' : 'doc')) {
            e.preventDefault();
            void send();
        }
        else if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
            e.preventDefault();
            if (hpos === -1)
                draft = ta.value;
            hpos = Math.max(-1, Math.min(hist.length - 1, hpos + (e.key === 'ArrowUp' ? 1 : -1)));
            ta.value = hpos >= 0 ? hist[hpos] : draft;
            sync();
        }
    });
    const saveTpl = () => {
        const text = ta.value.trim();
        if (!text)
            return deps.toast('Write the template text first');
        const name = cutText(text.split('\n')[0], 40);
        save(TPL_KEY, [...templates(), { name, text }]);
        fillTemplates();
        deps.toast(`Template "${name}" saved`);
    };
    const toAll = () => {
        const raw = ta.value, text = raw.trim(), rev = revision;
        const to = bound || deps.current();
        if (!text || sending)
            return;
        if (!sameRun(to, deps.run?.(to), toAll))
            return;
        const group = () => [{ id: to, title: deps.title(to) }, ...deps.others(to)];
        const recipients = group().map((o) => ({ ...o, run: deps.run?.(o.id) }));
        if (recipients.length === 1)
            return deps.toast('There is no other live session');
        const changed = () => {
            const current = new Map(group().map((o) => [o.id, o.title]));
            return current.size !== recipients.length || recipients.some((o) => current.get(o.id) !== o.title || deps.live?.(o.id) === false || deps.blocked?.(o.id) ||
                deps.run && (!o.run || o.run !== deps.run(o.id)));
        };
        if (changed())
            return deps.toast('A session is unavailable. Your draft was kept.');
        deps.confirm(`Send to ${recipients.length} sessions?`, `${recipients.map((o) => o.title).join(', ')}\n\n${text}`, () => {
            if (sending || rev !== revision || raw !== ta.value || to !== bound || changed()) {
                return deps.toast('The draft or recipients changed. Review before sending.');
            }
            void (async () => {
                sending = true;
                const uncertain = [];
                try {
                    for (const [i, o] of recipients.entries()) {
                        // A previous delivery may have awaited a remote receipt.
                        if (i && changed()) {
                            uncertain.push(...recipients.slice(i).map((r) => r.title));
                            break;
                        }
                        try {
                            if (await deps.sendTo(o.id, text, o.run))
                                continue;
                        }
                        catch { /* keep the original */ }
                        uncertain.push(o.title);
                    }
                    if (uncertain.length)
                        return deps.toast(`Check delivery to ${uncertain.join(', ')}. Retry individually.`);
                    deps.toast(`Sent to ${recipients.length} sessions`);
                    hist = pushHistory(hist, text);
                    save(HIST_KEY, hist);
                    if (rev === revision && raw === ta.value && bound === to)
                        ta.value = '';
                }
                finally {
                    sending = false;
                    sync();
                }
            })();
        });
    };
    fillTemplates();
    const sendBtn = h('button', { class: 'primary', onclick: () => void send() }, 'Send');
    const sizeBtn = h('button', { class: 'csize', onclick: () => { setCompact(!compact); ta.focus(); } });
    el.append(qEl, ta, h('div', { class: 'crow' }, target, tpl, h('span', { class: 'ckeys small' }, markBidi(kbd(COMPACT_KEYS))), h('button', { class: 'cfull', title: 'save the text as a template', onclick: saveTpl }, '+ template'), h('button', { class: 'cfull', title: 'send the same to all live sessions', onclick: toAll }, 'To all…'), sizeBtn, sendBtn));
    /** the reply is over: a draft it put aside is back (closed, with its own target) */
    function unpin() {
        pinned = false;
        // An unsent reply remains active. Its predecessor remains a bound draft,
        // never a targetless history entry.
        if (!ta.value && stash.length) {
            const previous = stash.pop();
            ta.value = previous.text;
            bound = previous.to;
            run = previous.run;
        }
        keepDraft();
    }
    function setCompact(on) {
        compact = on;
        el.classList.toggle('compact', on);
        ta.rows = on ? 2 : 4;
        sizeBtn.replaceChildren(h('i', { class: `fi fi-${on ? 'expand' : 'shrink'}`, 'aria-hidden': 'true' }), on ? markBidi(kbd('⌘E')) : '');
        sizeBtn.title = markBidi(kbd(on ? 'the full composer: templates, To all… (⌘E)' : 'collapse (⌘E)'));
        sendBtn.title = markBidi(kbd(sendHint(on ? 'chat' : 'doc'), 'Ctrl'));
        sync();
    }
    setCompact(false);
    function close() {
        unpin();
        el.classList.add('hidden');
        sync();
        deps.closed?.();
    }
    return {
        el,
        open: () => !el.classList.contains('hidden'),
        compact: () => compact,
        setCompact,
        /** show (`on`) or hide; `opts.compact` picks the form, `opts.focus` false leaves the keyboard where it is */
        toggle(on, opts = {}) {
            const show = on ?? el.classList.contains('hidden');
            el.classList.toggle('hidden', !show);
            if (!show)
                unpin();
            if (show) {
                if (opts.compact !== undefined)
                    setCompact(opts.compact);
                sync();
                if (opts.focus !== false)
                    ta.focus();
            }
        },
        /** D7: Reply r in the queue - collapsed, pinned to `id`, the keyboard in it */
        replyTo(id) {
            if (bound !== id) {
                const at = stash.findIndex(x => x.to === id);
                const previous = at < 0 ? undefined : stash.splice(at, 1)[0];
                if (ta.value)
                    stash.push({ to: bound, text: ta.value, run });
                ta.value = previous?.text ?? '';
                run = previous?.run;
                draft = '';
                revision++;
            }
            bound = id;
            pinned = true;
            el.classList.remove('hidden');
            setCompact(true);
            ta.focus();
        },
        /** the shown session changed (select): an empty draft follows it, a written one keeps its target */
        sync,
        /** prepend text (review notes etc.) and open */
        put(text) {
            unpin();
            if (!ta.value.trim()) {
                bound = deps.current();
                run = deps.run?.(bound);
            }
            ta.value = ta.value ? `${text}\n${ta.value}` : text;
            el.classList.remove('hidden');
            sync();
            ta.focus();
        },
    };
}
//# sourceMappingURL=composer.js.map