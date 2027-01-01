// Lead (module `lead`), the view of one project's lead: its open recommendations, the led work, what it
// recommended before and how often the human agreed, and a line to tell it something. The human's
// decisions go through POST /api/lead/*; nothing here asks piperd while the module is off.
import { call } from './api.js';
import { ago, clear, h } from './dom.js';
import { compactionWord, leadGlyph, OPINION, outcomeWord, PLAN_WORD, planWord, POWERS, POWERS_HELP, powersWord, scoreTitle, scoreWord, taskOver, taskWaits, taskWord, verdictWord } from './lead.js';
import { stamp } from './lines.js';
import { createTalk, EMPTY, inputConfirmation, keepEdit, sendPrepared, toEnd, TYPED } from './linechat.js';
import { showBidi } from './text.js';
/** rows a text needs, for a browser without field-sizing; the field never takes the whole screen */
const rowsOf = (text) => Math.min(10, Math.max(2, text.split('\n').reduce((n, l) => n + Math.ceil((l.length || 1) / 70), 0)));
const errText = (e) => String(e instanceof Error ? e.message : e);
export function createLead(deps) {
    const el = h('div', { class: 'ln-main ld-view' });
    let summary = null;
    let data = null;
    let project = '';
    let shown = false;
    let busy = false;
    let error = '';
    let say = '';
    let toSay = false; // the field takes the cursor once it is there: the record may still be loading
    let of = null; // the session your message is about
    let sig = '';
    let asked = '';
    let talked = '';
    const wrote = new Set(); // the acts whose text is unfolded
    let typed;
    /** the words for a session as you changed them, by the moment they answer: the lead may write newer ones meanwhile, under a new id */
    const edits = new Map();
    const current = () => data?.projects.find((p) => p.project === project);
    async function load() {
        if (!deps.on()) {
            data = null;
            return;
        }
        try {
            data = (await call('GET', '/api/lead')).data;
            error = '';
        }
        catch (e) {
            error = errText(e);
        }
        if (shown)
            draw();
    }
    async function post(op, body) {
        if (busy || !deps.on())
            return false;
        busy = true;
        draw();
        let ok = true;
        try {
            await call('POST', `/api/lead/${op}`, body);
        }
        catch (e) {
            ok = false;
            const confirmation = op === 'advice' && inputConfirmation(e);
            if (confirmation)
                typed = { id: String(body.id), confirmation };
            else {
                typed = undefined;
                deps.toast(`Lead: ${errText(e)}`);
            }
        }
        busy = false;
        deps.changed();
        await load();
        return ok;
    }
    function openRef(a) {
        if (a.kind === 'line')
            deps.openLine(a.ref);
        else if (deps.hasSession(a.ref))
            deps.select(a.ref);
    }
    const talk = createTalk({ hasSession: deps.hasSession, phase: () => '', open: (sid) => deps.select(sid), redraw: () => draw(true),
        send: async (id, text, empty) => { const ok = await sendPrepared(project, id, text, deps.toast, empty); if (ok === true) {
            deps.changed();
            await load();
        } return ok; } });
    function card(p, a) {
        const empty = typed?.id === a.id ? typed.confirmation : '';
        const judge = (decision, more = {}) => post('advice', { project: p.project, id: a.id, decision, ...more });
        const what = a.what === 'gate' ? `decision: ${a.gate_label || 'gate'}` : a.what === 'question' ? 'question of the agent' : 'finished turn';
        const send = a.what === 'turn' && !!a.text;
        const over = a.verdict === 'handover';
        const asks = a.what === 'question'; // a dialog in the session's terminal: nothing can be sent into it from here
        const here = a.kind === 'line' || deps.hasSession(a.ref);
        const theirs = showBidi(a.text), mine = edits.get(a.key); // what cannot be seen is marked in the field too
        const newer = !!mine && mine.id !== a.id;
        const words = send ? h('textarea', { class: 'feed-input ld-words', rows: String(rowsOf(mine?.text ?? theirs)), 'aria-label': 'the text for the session' }) : null;
        const go = send ? h('button', { class: 'primary', disabled: busy, title: over ? 'the text goes to the session as your message; it then starts a new session that takes the work over, also led' : 'the text goes to the session as your message',
            onclick: () => {
                const text = (edits.get(a.key)?.text ?? theirs).trim(), same = text === theirs.trim();
                // your own words under their own name: a piperd that does not know it refuses, it never sends the lead's instead
                void judge(same ? 'same' : 'edited', { send: true, ...(same ? {} : { text }), ...(empty ? { empty } : {}) }).then((ok) => { if (ok)
                    edits.delete(a.key); });
            } }, empty ? EMPTY : over ? 'Send and hand over' : 'Send') : null;
        if (words && go) {
            words.value = mine?.text ?? theirs;
            words.dataset.edit = a.key;
            go.disabled = busy || !words.value.trim();
            words.addEventListener('input', () => {
                edits.set(a.key, { text: words.value, id: edits.get(a.key)?.id ?? a.id });
                go.disabled = busy || !words.value.trim();
                if (empty) {
                    typed = undefined;
                    draw(true);
                } // the confirmation was for the older words
            });
        }
        const close = h('button', { class: a.verdict === 'done' ? 'primary' : '', disabled: busy, title: 'the card goes away; nothing is sent, the session stays as it is',
            onclick: () => void judge(a.verdict === 'done' ? 'same' : 'different').then((ok) => { if (ok)
                edits.delete(a.key); }) }, 'Dismiss');
        const buttons = a.what === 'gate' ? [h('button', { class: 'primary', onclick: () => openRef(a) }, 'Decide at the gate')]
            : asks ? [close, h('button', { class: 'primary', disabled: !here, title: 'the session waits for your choice in its terminal', onclick: () => openRef(a) }, 'Answer in the session')]
                // without words for the session the way on is the session itself; finished work needs neither
                : [close, go ?? (a.verdict === 'done' ? null : h('button', { class: 'primary', disabled: !here, onclick: () => openRef(a) }, 'Open the session'))];
        return h('div', { class: 'pending', tabindex: '0', 'aria-label': `Recommendation: ${verdictWord(a.verdict)}, ${a.title}` }, h('div', { class: 'phead' }, h('span', { class: 'pdot' }), h('strong', {}, `Recommends: ${verdictWord(a.verdict)} · `, here ? h('button', { class: 'link ln-name', title: a.kind === 'line' ? 'open the line' : 'open the session', onclick: () => openRef(a) }, showBidi(a.title)) : showBidi(a.title)), h('span', { class: 'mut' }, `${what} · ${ago(a.at)}`)), h('div', { class: 'pscroll' }, h('div', { class: 'pbody' }, words ?? (a.text ? h('div', { class: 'pfact' }, theirs) : null), newer ? h('div', { class: 'pwarn' }, 'The lead wrote newer words meanwhile; the field keeps yours. ', h('button', { class: 'link', onclick: () => { edits.delete(a.key); draw(true); } }, 'Use the lead’s')) : null, h('div', { class: 'pctx' }, showBidi(a.reason)), asks ? h('div', { class: 'pctx mut' }, 'The session asks you in its terminal and waits there. This is what the lead would answer; nothing is sent from here.') : null, a.left ? h('div', { class: 'pctx mut' }, `Piper did not carry this out by itself: ${showBidi(a.left)}.`) : null, !send && !asks && a.what === 'turn' ? h('div', { class: 'pctx mut' }, a.verdict === 'done' ? 'The lead holds this work for finished.'
            : 'The lead prepared no words for the session. What you decide goes into the session itself.') : null, send && over ? h('div', { class: 'pctx mut' }, 'Sending this asks the session to start a new session for the rest of the work. The lead watches the new one too.') : null, empty ? h('div', { class: 'pwarn' }, TYPED) : null)), h('div', { class: 'row pbtns' }, ...buttons));
    }
    function task(p, t) {
        const over = taskOver(t), waits = taskWaits(t);
        const bad = t.state === 'stalled' || t.state === 'error';
        const name = (t.kind === 'line' || deps.hasSession(t.id)) ? h('button', { class: 'link ln-name', onclick: () => openRef({ kind: t.kind, ref: t.id }) }, showBidi(t.title)) : h('span', { class: 'ln-name' }, showBidi(t.title));
        return h('li', { class: `ln-step ${bad ? 'bad' : over ? 'done' : waits ? 'next' : ''}${t.state === 'gate' ? ' gate' : ''}` }, h('span', { class: 'ln-mark', 'aria-hidden': 'true' }, bad ? '✗' : over ? '✓' : waits ? '→' : '·'), name, h('span', { class: 'ln-meta' }, [t.kind, t.issue ? `#${t.issue}` : '', taskWord(t), t.kind === 'line' && t.compactions === null ? '' : compactionWord(t.compactions), t.since ? ago(t.since) : ''].filter(Boolean).join(' · '), ' ', h('button', { class: 'link small mut', disabled: busy, title: 'the work goes on, the lead no longer watches it', 'aria-label': showBidi(`Take ${t.title} from the lead`),
            onclick: () => void post('member', { project: p.project, kind: t.kind, id: t.id, on: false }) }, 'Take out')));
    }
    /** what the lead may do without your click: the same switches as in the line settings of the project, here also for a project without lines */
    function mayDialog(p) {
        const had = POWERS.map(([k]) => k).filter((k) => p.powers?.includes(k));
        const on = new Set(had);
        const inputs = [];
        const rows = POWERS.map(([k, label, help]) => {
            const input = h('input', { type: 'checkbox', role: 'switch', 'aria-label': label });
            const word = h('span', { class: 'mut small' });
            const paint = () => { word.textContent = on.has(k) ? 'by itself' : 'asks you'; };
            input.checked = on.has(k);
            input.addEventListener('change', () => { if (input.checked)
                on.add(k);
            else
                on.delete(k); paint(); });
            paint();
            inputs.push(input);
            return h('div', { class: 'st-field sc-option' }, h('div', { class: 'st-description' }, h('div', { class: 'st-label' }, label), h('div', { class: 'st-help mut small' }, help)), h('div', { class: 'st-ctl' }, h('div', { class: 'sc-switchline' }, h('label', { class: 'switch' }, input, h('span', { class: 'track', 'aria-hidden': 'true' })), word)));
        });
        const all = h('button', { type: 'button', onclick: () => { for (const i of inputs)
                if (!i.checked) {
                    i.checked = true;
                    i.dispatchEvent(new Event('change'));
                } } }, 'Switch all on');
        const save = h('button', { class: 'primary', onclick: () => {
                save.disabled = true;
                void call('POST', '/api/lead/powers', { project: p.project, powers: POWERS.map(([k]) => k).filter((k) => on.has(k)) }).then(async () => { deps.closeModal(); deps.changed(); await load(); }, (e) => { save.disabled = false; deps.toast(`Not saved: ${errText(e)}`); });
            } }, 'Save');
        deps.modal(`Lead › ${showBidi(p.project)}`, h('div', { class: 'settings ln-project' }, h('p', { class: 'mut' }, 'What you tell the lead to do in your message it does without any of these. They are for what it does between your messages.'), h('p', { class: 'mut small' }, POWERS_HELP), ...rows, h('div', { class: 'row ln-save' }, all, h('span', { class: 'grow' }), h('button', { onclick: () => deps.closeModal() }, 'Cancel'), save)));
    }
    /** the plan of a bigger job: what is done, what is in work and by whom, what is left */
    function planBox(p) {
        const items = p.plan?.items ?? [];
        if (!items.length)
            return [];
        const row = (i) => {
            const ref = i.ref ?? '', t = p.tasks.find((x) => x.id === ref);
            const isLine = t?.kind === 'line' || (!t && /^l[0-9a-f]{10}$/.test(ref) && !deps.hasSession(ref));
            const open = !ref || ref.startsWith('#') ? (ref ? h('span', {}, ref) : null)
                : isLine || deps.hasSession(ref) ? h('button', { class: 'link small', title: isLine ? 'open the line' : 'open the session', onclick: () => openRef({ kind: isLine ? 'line' : 'session', ref }) }, showBidi(t?.title ?? (isLine ? 'the line' : 'the session'))) : null;
            return h('li', { class: `ln-step ${i.state === 'done' ? 'done' : i.state === 'waiting' ? 'next' : i.state === 'dropped' ? 'skipped' : i.state === 'todo' ? 'todo' : ''}` }, h('span', { class: 'ln-mark', 'aria-hidden': 'true' }, i.state === 'done' ? '✓' : i.state === 'waiting' ? '→' : i.state === 'dropped' ? '–' : '·'), h('span', { class: 'ln-name' }, showBidi(i.text), i.note ? h('div', { class: 'mut small' }, showBidi(i.note)) : null), h('span', { class: 'ln-meta' }, PLAN_WORD[i.state] ?? i.state, open ? ' · ' : '', open));
        };
        return [h('div', { class: 'prop-h' }, `Plan${p.plan?.title ? ` · ${showBidi(p.plan.title)}` : ''} · ${planWord(items)}`),
            h('ol', { class: 'ln-rail', 'aria-label': 'the lead’s plan' }, ...items.map(row))];
    }
    /** today's acts under a power, and what was left to you with the reason; nothing of it ever left this computer's sessions */
    function actsBox(p) {
        const all = p.acts ?? [];
        if (!all.length)
            return null;
        const done = all.filter((a) => !a.left);
        const from = Math.min(...all.map((a) => a.at));
        const row = (a) => {
            const key = `${a.at} ${a.line}`;
            const words = a.wrote ? h('details', { class: 'ln-more', open: wrote.has(key) }, h('summary', { class: 'mut small' }, 'what it wrote'), h('p', { class: 'pctx' }, showBidi(a.wrote))) : null;
            words?.addEventListener('toggle', () => { if (words.open)
                wrote.add(key);
            else
                wrote.delete(key); });
            return h('div', { class: 'arow' + (a.left ? ' risk-push' : '') }, h('span', { class: 'atime', title: new Date(a.at * 1000).toLocaleString() }, stamp(a.at)), h('span', { class: 'aicon' }, h('span', { class: 'adot' })), h('span', { class: 'atext' }, h('b', {}, a.left ? 'left to you' : showBidi(a.did)), h('span', { class: 'mut' }, a.line || a.title ? ' · ' : '', a.line ? h('button', { class: 'link small', title: 'open the line', onclick: () => deps.openLine(a.line) }, showBidi(a.title || a.line)) : showBidi(a.title), a.left ? ` · ${showBidi(a.left)}` : ''), words), h('span', { class: 'aproj' }, ''));
        };
        return h('section', { class: 'pevidence ld-acts', 'aria-label': 'done without you today' }, h('div', { class: 'pe-head' }, h('span', {}, `Done without you · today ${done.length}`), h('time', {}, `since ${stamp(from)}`)), h('div', { class: 'audit ln-tl' }, h('div', { class: 'arows' }, ...all.map(row))), h('div', { class: 'pe-note' }, 'Nothing here was pushed, merged or sent outside: that is always yours.'));
    }
    const draw = (force = false) => keepEdit(el, () => drawAll(force));
    function drawAll(force) {
        const p = current();
        const next = JSON.stringify([project, p, busy, error, typed, of, talk.state()]);
        if (!force && next === sig)
            return;
        sig = next;
        const typing = document.activeElement instanceof HTMLInputElement && el.contains(document.activeElement);
        const top = el.querySelector('.ln-detail')?.scrollTop ?? 0;
        const heldTalk = el.querySelector('.ld-talk')?.scrollTop ?? 0;
        clear(el);
        if (!p) {
            el.append(h('div', { class: 'ln-detail' }, h('p', { class: 'mut' }, error || (data ? 'This project has no lead. Projects with one are listed in Settings › Lead.' : 'Loading…')), h('div', { class: 'row' }, h('button', { class: 'small', onclick: () => deps.openSettings() }, 'Settings'))));
            return;
        }
        const open = p.tasks.filter((t) => !taskOver(t));
        const score = scoreWord(p.score);
        el.append(h('header', { class: 'head detail one', 'data-state': p.state || 'exited' }, h('div', { class: 'dh-top' }, h('span', { class: `st ${leadGlyph(p)}`, role: 'img', 'aria-label': p.paused ? 'paused' : p.advice.length ? 'waits for you' : p.state === 'working' ? 'working' : 'idle' }), h('div', { class: 'title session-identity', title: `${showBidi(p.project)} · Lead` }, h('span', { class: 'session-project' }, showBidi(p.project)), h('span', { class: 'session-name-sep', 'aria-hidden': 'true' }, '/'), h('span', { class: 'session-label' }, 'Lead')), h('div', { class: 'dh-chips' }, powersWord(p) ? h('span', { class: 'chip warn', title: 'Piper carries these out for the lead without your click. Switched on by you for this project (What it may do); what it did stands in the conversation below' }, powersWord(p))
            : h('span', { class: 'chip', title: 'the lead does by itself only what you tell it in a message; everything else it recommends' }, 'you decide'), score ? h('span', { class: 'chip', title: scoreTitle(p.score) }, score) : null, h('span', { class: 'chip', title: 'wake-ups today and their daily limit (Settings › Lead)' }, `${p.wakes ?? 0} of ${p.wakes_max ?? 0} wake-ups today`), p.paused ? h('span', { class: 'chip warn' }, 'paused') : null), h('span', { class: 'grow' }), h('div', { class: 'actions' }, p.session && deps.hasSession(p.session) ? h('button', { class: 'small', title: 'what the lead reads and writes', onclick: () => deps.select(p.session) }, 'Session') : null, h('button', { class: 'small', title: 'what the lead carries out between your messages without your click', onclick: () => mayDialog(p) }, 'What it may do'), h('button', { class: 'small', disabled: busy, title: p.paused ? 'the lead watches again' : 'ends the lead’s session; the led work goes on', onclick: () => void post('pause', { project: p.project, on: !p.paused }) }, p.paused ? 'Resume the lead' : 'Pause the lead'), h('button', { class: 'small', onclick: () => deps.openSettings() }, 'Settings')))));
        const input = h('input', { class: 'ld-say', 'aria-label': of ? 'question to the lead about the session' : 'message to the lead', placeholder: of ? 'What do you want to know about it?' : 'Talk to the lead about the project', disabled: p.paused });
        input.value = say;
        input.addEventListener('input', () => { say = input.value; });
        input.addEventListener('keydown', (e) => {
            if (e.key !== 'Enter' || e.isComposing || !say.trim())
                return;
            e.preventDefault();
            const text = say, at = of;
            void post('say', { project: p.project, text, ...(at ? { session: at.id } : {}) }).then((ok) => { if (ok && say === text) {
                say = '';
                of = null;
                draw(true);
            } });
        });
        const said = p.talk ?? [];
        const needs = said.filter((c) => c.needs);
        const rest = said.filter((c) => !c.needs);
        const about = (c) => () => (c.session
            ? deps.hasSession(c.session) ? h('button', { class: 'link small', title: 'open the session', onclick: () => deps.select(c.session) }, showBidi(c.title || c.session)) : h('span', {}, showBidi(c.title || 'a removed session'))
            : c.line ? h('button', { class: 'link small', title: 'open the line', onclick: () => deps.openLine(c.line) }, showBidi(c.title || c.line)) : h('span', {}, 'the project'));
        const past = (p.history ?? []).filter((a) => a.outcome);
        let talkEl = null;
        const detail = h('div', { class: 'ln-detail' }, p.hold ? h('p', { class: 'pwarn' }, p.asks ? 'The lead’s own session waits for your answer in its terminal. ' : `The lead rests: ${showBidi(p.hold)}. `, p.asks && deps.hasSession(p.session)
            ? h('button', { class: 'link', onclick: () => deps.select(p.session) }, 'Open its session') : null) : null, p.advice.length || needs.length ? h('div', { class: 'prop-h' }, 'Needs you') : null, ...p.advice.map((a) => card(p, a)), needs.length ? h('div', { class: 'ln-chat ld-needs' }, ...needs.flatMap((c) => talk.entry(c, p, about(c)))) : null, actsBox(p), rest.length ? h('div', { class: 'prop-h' }, 'Conversation') : null, rest.length ? talkEl = h('div', { class: 'ln-chat ld-talk', 'aria-live': 'polite' }, ...rest.flatMap((c) => talk.entry(c, p, about(c)))) : null, of ? h('div', { class: 'row ld-of' }, h('span', { class: 'mut small' }, 'About the session ', h('b', {}, showBidi(of.title))), h('button', { class: 'link small', title: 'your message is then about the whole project', onclick: () => { if (say === OPINION)
                say = ''; of = null; draw(true); } }, 'About the project instead')) : null, input, ...planBox(p), h('div', { class: 'prop-h' }, 'Led work'), p.tasks.length ? h('ol', { class: 'ln-rail', 'aria-label': 'work under the lead' }, ...[...open, ...p.tasks.filter(taskOver)].map((t) => task(p, t)))
            : h('p', { class: 'mut' }, 'Nothing yet. Tell the lead what you want done: it looks through the issues, earlier sessions and documents, and starts the work. The project’s lines come under it by themselves; a session does by right click › Put under the lead.'), past.length ? h('div', { class: 'prop-h' }, 'What the lead recommended') : null, past.length ? h('div', { class: 'audit ln-tl' }, h('div', { class: 'arows' }, ...past.map((a) => h('div', { class: 'arow' + (a.outcome === 'different' || a.proved === 'back' ? ' risk-push' : '') }, h('span', { class: 'atime', title: new Date(a.at * 1000).toLocaleString() }, stamp(a.at)), h('span', { class: 'aicon' }, h('span', { class: 'adot' })), h('span', { class: 'atext', title: showBidi(a.reason) }, h('b', {}, `${showBidi(a.title)}: ${verdictWord(a.verdict)}`), h('span', { class: 'mut' }, ` · ${a.gate_label ? a.gate_label + ' · ' : ''}${outcomeWord(a)}`)), h('span', { class: 'aproj' }, ''))))) : null);
        el.append(detail);
        detail.scrollTop = top;
        const mark = `${p.project}:${rest.length}`;
        if (talkEl) {
            if (mark !== talked)
                toEnd(talkEl);
            else
                talkEl.scrollTop = heldTalk;
        }
        talked = mark;
        if (toSay) {
            toSay = false;
            input.scrollIntoView?.({ block: 'center' });
            input.focus();
            input.select();
        }
        else if (typing) {
            input.focus();
            input.setSelectionRange(say.length, say.length);
        }
    }
    return {
        el,
        project: () => project,
        show(key = '') {
            shown = true;
            if (key && key !== project) {
                project = key;
                say = '';
                of = null;
            }
            if (!project)
                project = summary?.projects[0]?.project ?? '';
            draw(true);
            void load();
        },
        /** your question about one session: the field is ready, nothing is asked before you send it */
        about(id, title) {
            if (!say.trim() || say === OPINION)
                say = OPINION;
            of = { id, title };
            toSay = true;
            draw(true);
        },
        hide() { shown = false; },
        /** every state poll: /api/state `lead`; the full record is asked for only when it changed and the view is open */
        sync(s) {
            summary = deps.on() ? s ?? null : null;
            if (!deps.on()) {
                data = null;
                asked = '';
                return;
            }
            const now = JSON.stringify(summary);
            if (shown && now !== asked) {
                asked = now;
                void load();
            }
        },
        summary: () => summary,
        member: (key, kind, id, on) => post('member', { project: key, kind, id, on }),
    };
}
//# sourceMappingURL=leadview.js.map