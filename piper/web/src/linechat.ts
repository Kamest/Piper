// The chat with the project's lead about one line, beside the line. A question is kept with the line
// (POST /api/lead/ask, lead.py); the lead answers it in its own session, so the answer comes with a later poll.

import { ApiError, call } from './api.js';
import { splitDetails, type RichNode } from './comment.js';
import { clear, h } from './dom.js';
import { checkRows } from './lineover.js';
import { parseMarkdown, renderMarkdown } from './markdown.js';
import { showBidi } from './text.js';
import type { LeadChat, LeadProject, LineRun } from './types.js';

export interface ChatDeps {
  lead(project: string): LeadProject | undefined;
  toast(text: string): void;
  /** a session of the line in the same pane */
  open(sid: string): void;
  select(sid: string): void;
  phase(sid: string): string;
  hasSession(sid: string): boolean;
  /** ends a session; it asks first */
  stop?: ((sid: string) => void) | undefined;
  openSettings(): void;
  reload(): Promise<void>;
}

/** why a question is not answered yet */
export function chatWaits(c: Pick<LeadChat, 'state' | 'answer' | 'by' | 'about'>, lead: Pick<LeadProject, 'hold' | 'paused' | 'asks'> | undefined): string {
  if (c.state === 'failed') return c.answer || 'The lead ended its turn twice without an answer.';
  if (c.state === 'checking') return c.about ? 'A session without a sandbox verifies the answer…' : c.by === 'direct' ? 'It looks for itself, in a session without a sandbox…' : 'Handed to a session of the line, which looks at it…';
  if (!lead) return 'The project has no lead now.';
  if (lead.paused) return 'The lead is paused; it answers when you resume it.';
  if (lead.asks) return 'The lead’s own session waits for you.';
  if (c.state === 'told') return 'The lead reads the line…';
  return lead.hold ? `The lead rests: ${lead.hold}` : 'Sent. The lead answers when it is free…';
}

/** what became of the words you sent to the session; the facts, also while the lead rests */
export function sentWord(c: Pick<LeadChat, 'back'>, phase: string): string {
  if (c.back) return `The session was done with it ${time(c.back)}.`;
  return ['trust', 'attention'].includes(phase) ? 'The session waits for you in its terminal.' : phase === 'waiting' ? 'The session stopped; the lead reads what came of it.' : 'The session works on it; the lead tells you what came of it.';
}

/** a report longer than this is folded under its first lines */
const LONG = 1200;
export interface TalkDeps {
  hasSession(sid: string): boolean;
  phase(sid: string): string;
  /** a session of the line */
  open(sid: string): void;
  /** the same words again; check: by a session without a sandbox, about: it verifies this answer of the lead */
  again?(text: string, op: 'ask' | 'check', about?: string): void;
  /** the prepared words go to the line's session as your message; null: you leave its question be */
  send(id: string, text: string | null, empty?: string): Promise<Sent>;
  /** ends the session of a running check; it asks first */
  stop?: ((sid: string) => void) | undefined;
  /** drawn again: something was unfolded or opened for a change */
  redraw(): void;
}

const time = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });

/** A refusal can carry a confirmation for this message and this version of the prompt. */
export type Sent = boolean | string;
export function inputConfirmation(e: unknown): string {
  if (!(e instanceof ApiError) || e.status !== 409) return '';
  const body = e.json as { typed?: unknown; confirmation?: unknown } | null;
  return body?.typed === true && typeof body.confirmation === 'string' ? body.confirmation : '';
}
export const TYPED = 'You pressed keys in that session since its last prompt, so text may be left there. Nothing was sent. If its prompt is empty, send it now.';
export const EMPTY = 'It is empty, send';

/** The conversation with a lead, drawn the same beside a line and in the lead's own view. */
export function createTalk(deps: TalkDeps) {
  const opened = new Set<string>();
  const edits = new Map<string, string>();
  const typed = new Map<string, string>();
  let busy = '';
  /** the message whose check waits for a second click: it starts a session without a sandbox */
  let armed = '';

  /** Markdown with <details> as real folds, as the comments have them; an opened one stays open in a redraw */
  function rich(text: string, id = ''): HTMLElement {
    const md = (t: string | string[]) => renderMarkdown(parseMarkdown(t), { openRel: () => undefined });
    const nodes = splitDetails(text);
    if (!nodes.some((n) => n.t === 'details')) return md(text);
    const build = (n: RichNode, key: string): HTMLElement => {
      if (n.t === 'md') return md(n.lines);
      const fold = h('details', { class: 'mddetails', open: n.open || opened.has(key) }, h('summary', {}, n.summary || 'Details'), ...n.children.map((c, i) => build(c, `${key}.${i}`)));
      if (id) fold.addEventListener('toggle', () => { if (fold.open) opened.add(key); else opened.delete(key); });
      return fold;
    };
    return h('div', { class: 'mdv' }, ...nodes.map((n, i) => build(n, `${id}:${i}`)));
  }

  /** a check by a session without a sandbox: the first click says what starts, the second starts it */
  function checkAgain(c: LeadChat, label: string, about?: string): HTMLElement {
    const set = (id: string) => () => { armed = id; deps.redraw(); };
    if (armed !== c.id) return h('button', { class: label.startsWith('Try') ? 'small' : 'small ghost', onclick: set(c.id) }, label);
    return h('div', { class: 'ln-arm small' }, h('span', {}, 'A Claude session without a sandbox starts. It gets your question and the answer, looks for itself, changes no code and reports here.'),
      h('div', { class: 'ln-acts' }, h('button', { class: 'small primary', onclick: () => { armed = ''; deps.redraw(); deps.again!(c.text, 'check', about); } }, 'Start the check'),
        h('button', { class: 'small ghost', onclick: set('') }, 'Cancel')));
  }

  /** the text of the lead, a long one under its fold, and the fold's button */
  function answer(id: string, text: string): [HTMLElement, HTMLElement | null] {
    const long = text.length > LONG;
    const folded = long && !opened.has(id);
    const body = rich(showBidi(text), id);
    if (folded) body.classList.add('clamp');
    return [body, long ? h('button', { class: 'small', 'aria-expanded': String(!folded), onclick: () => { if (folded) opened.add(id); else opened.delete(id); deps.redraw(); } }, folded ? 'Show all' : 'Show less') : null];
  }

  async function send(id: string, text: string | null, empty = ''): Promise<void> {
    if (busy) return;
    busy = id;
    deps.redraw();
    const sent = await deps.send(id, text, empty);
    if (typeof sent === 'string') typed.set(id, sent); else typed.delete(id);
    if (sent === true) edits.delete(id);
    busy = '';
    deps.redraw();
  }

  /** what the lead prepared for the session: you read it, change it, send it */
  function prepared(c: LeadChat, leave: HTMLElement | null): HTMLElement | null {
    if (!c.send) return leave && h('div', { class: 'ln-acts' }, leave);
    if (c.sent) return h('div', { class: 'ln-send' }, h('div', { class: 'mut small' }, `${c.act === 'order' ? 'sent on your word' : c.act ? 'Piper sent it for the lead' : 'you sent it'} to the session ${time(c.sent)}`), h('div', { class: 'feed-msg-text mut' }, showBidi(c.send)), c.to ? h('div', { class: 'mut small' }, sentWord(c, deps.phase(c.to)), ' ',
      deps.hasSession(c.to) ? h('button', { class: 'link small', onclick: () => deps.open(c.to!) }, 'Open the session') : null) : null);
    if (c.old) return h('div', { class: 'ln-send' }, h('div', { class: 'mut small' }, 'prepared for the session, replaced by newer words'), h('div', { class: 'feed-msg-text mut' }, showBidi(c.send)));
    const empty = typed.get(c.id);
    const edit = edits.get(c.id);
    const area = edit === undefined ? null : h('textarea', { class: 'feed-input', rows: '4', 'aria-label': 'the text for the session' });
    if (area) { area.value = edit!; area.dataset.edit = c.id; area.addEventListener('input', () => edits.set(c.id, area.value)); }
    return h('div', { class: 'ln-send' }, h('div', { class: 'mut small' }, 'goes to the session as your message'), area ?? h('div', { class: 'feed-msg-text' }, showBidi(c.send)),
      empty ? h('p', { class: 'pwarn' }, TYPED) : null,
      h('div', { class: 'ln-acts' }, h('button', { class: 'small primary', disabled: !!busy, title: 'it goes to the session as your message', onclick: () => void send(c.id, edits.get(c.id) ?? c.send!, empty) }, empty ? EMPTY : 'Send to the session'),
        area ? h('button', { class: 'small ghost', onclick: () => { edits.delete(c.id); deps.redraw(); } }, 'Cancel') : h('button', { class: 'small', onclick: () => { edits.set(c.id, c.send!); deps.redraw(); } }, 'Edit'), leave));
  }

  /** One question with its answer, or one word of the lead. Your question is the heading, the answer is text over the whole
   *  width; only what waits for you is a card. */
  function entry(c: LeadChat, lead: LeadProject, about: () => Node | null = () => null): HTMLElement[] {
    const note = c.kind === 'note';
    const leave = c.needs ? h('button', { class: 'small ghost', disabled: !!busy, title: 'it stops waiting for you; nothing is sent', onclick: () => void send(c.id, null) }, 'Leave it be') : null;
    const tags = [about(), c.about ? h('span', { class: 'pe-chip mut' }, 'VERIFY THE ANSWER') : null, c.act && c.act !== 'order' && note ? h('span', { class: 'pe-chip mut' }, 'DONE WITHOUT YOU') : null].filter((x): x is Node => !!x);
    const at = note ? c.answered ?? 0 : c.at;
    const when = h('span', { class: 'mut small ln-when', title: !note && c.answered ? `answered ${time(c.answered)}` : '' }, `${at ? time(at) : ''}${c.helper && c.state === 'done' ? ' · after a check' : ''}`);
    const box = (...body: (Node | null)[]) => [h('section', { class: `ln-qa${c.needs ? ' needs' : ''}${note && !c.needs ? ' note' : ''}` }, tags.length ? h('div', { class: 'ln-tags small' }, ...tags) : null, ...body)];
    if (note) {
      const [body, fold] = answer(c.id, c.answer ?? '');
      return box(h('div', { class: 'ln-q' }, c.needs ? h('b', {}, 'The lead needs your word') : body, when), c.needs ? body : null, fold && h('div', { class: 'ln-acts' }, fold), prepared(c, leave));
    }
    const q = h('div', { class: 'ln-q' }, h('b', {}, showBidi(c.text)), when);
    if (c.state === 'done') {
      const [body, fold] = answer(c.id, c.answer ?? '');
      const verify = c.helper || !deps.again ? null : checkAgain(c, 'Verify…', c.id);
      return box(q, body, c.checks?.length ? h('div', { class: 'ln-chatchecks' }, ...checkRows(c.checks, !!c.helper)) : null,
        armed === c.id ? verify : fold || verify ? h('div', { class: 'ln-acts' }, fold, verify) : null, prepared(c, leave));
    }
    const failed = c.state === 'failed';
    const works = !failed && !lead.paused && !lead.asks && !lead.hold || c.state === 'checking';
    const again = failed && deps.again ? c.by === 'direct' ? checkAgain(c, 'Try again…', c.about ?? undefined) : h('button', { class: 'small', onclick: () => deps.again!(c.text, 'ask', c.about ?? undefined) }, 'Ask again') : null;
    const helper = c.helper && deps.hasSession(c.helper) ? c.helper : '';
    const asks = !!helper && ['trust', 'attention'].includes(deps.phase(helper));
    return box(q, c.said ? answer(c.id, c.said)[0] : null,
      h('div', { class: 'ln-state' }, works ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : failed ? h('span', { class: 'dot st-error', 'aria-hidden': 'true' }) : null, h('span', { class: 'grow' }, showBidi(chatWaits(c, lead))),
        helper ? h('button', { class: 'small', onclick: () => deps.open(helper) }, asks ? 'It waits for you: open the session' : 'Open the session') : null,
        helper && deps.stop && c.state === 'checking' ? h('button', { class: 'small ghost', title: 'end the session of this check; the question stays here', onclick: () => deps.stop!(helper) }, 'Stop') : null,
        armed === c.id ? null : again,
        lead.asks && c.state !== 'checking' && deps.hasSession(lead.session) ? h('button', { class: 'small', onclick: () => deps.open(lead.session) }, 'Open its session') : null),
      armed === c.id ? again : null);
  }
  /** what a redraw depends on besides the record */
  const state = () => [[...opened], [...edits.keys()], [...typed], busy, armed];
  return { entry, state };
}

/** News redraws the conversation; the text you are just changing keeps the cursor. */
export function keepEdit(root: HTMLElement, redraw: () => void): void {
  const at = document.activeElement;
  const id = at instanceof HTMLTextAreaElement && root.contains(at) ? at.dataset.edit : undefined;
  const from = id ? (at as HTMLTextAreaElement).selectionStart : 0;
  redraw();
  const next = id ? [...root.querySelectorAll<HTMLTextAreaElement>('textarea[data-edit]')].find((x) => x.dataset.edit === id) : undefined;
  if (next) { next.focus({ preventScroll: true }); next.setSelectionRange(from, from); }
}

/** the newest message in sight, also after the layout settled */
export function toEnd(el: HTMLElement): void {
  const go = () => { el.scrollTop = el.scrollHeight; };
  go();
  requestAnimationFrame(go);
}

/** POST /api/lead/send, for both views */
export async function sendPrepared(project: string, id: string, text: string | null, toast: (t: string) => void, empty = ''): Promise<Sent> {
  try {
    await call('POST', '/api/lead/send', text === null ? { project, id, leave: true } : { project, id, text, ...(empty ? { empty } : {}) });
    return true;
  } catch (e) {
    const confirmation = inputConfirmation(e);
    if (confirmation) return confirmation;
    toast(`Lead: ${String(e instanceof Error ? e.message : e)}`);
    return false;
  }
}

export function createLineChat(deps: ChatDeps) {
  const scroll = h('div', { class: 'feed-scroll', 'aria-live': 'polite' });
  const input = h('textarea', { class: 'feed-input', rows: '2', placeholder: 'Ask about this line…', 'aria-label': 'Talk to the lead about this line' });
  const send = h('button', { class: 'primary small', title: '' }, 'Send');
  /** who answers. A check starts a session without a sandbox, so it is chosen anew for every question. */
  let mode: 'ask' | 'check' = 'ask';
  const modes = ([['ask', 'Ask the lead'], ['check', 'Have it checked']] as const).map(([id, label]) => ({ id, el: h('button', { type: 'button', onclick: () => { mode = id; sync(); input.focus(); } }, label) }));
  const hint = h('div', { class: 'mut small ln-hint' });
  // beside the grey Send, also while you type: the placeholder is gone then
  const resume = h('button', { class: 'small', title: 'the lead watches the project again and answers what waits here' }, 'Resume the lead');
  const rests = h('div', { class: 'row small hidden' }, h('span', { class: 'pwarn', role: 'status' }, 'The lead is paused, so Send is off.'), resume);
  const field = h('div', { class: 'feed-compose' }, input, rests,
    h('div', { class: 'ln-acts' }, h('div', { class: 'fm-seg', role: 'group', 'aria-label': 'who answers' }, ...modes.map((m) => m.el)), h('span', { class: 'grow' }), send), hint);
  const el = h('div', { class: 'ln-chat' }, scroll, field);
  const drafts = new Map<string, string>();
  let run: LineRun | null = null;
  let sig = '';
  let count = -1;
  let busy = false;

  const ready = () => { const l = run && deps.lead(run.project); return !!l && !l.paused; };
  const sync = () => {
    const paused = !!(run && deps.lead(run.project)?.paused);
    const checks = mode === 'check';
    rests.className = paused && !checks ? 'row small' : 'row small hidden';
    for (const m of modes) { m.el.className = m.id === mode ? 'on' : ''; m.el.setAttribute('aria-pressed', String(m.id === mode)); }
    send.textContent = checks ? 'Start the check' : 'Send';
    hint.textContent = checks ? 'A Claude session without a sandbox starts for this one question. It looks for itself, asks for permissions in its own terminal, changes no code and answers here.'
      : 'The lead answers from what the line recorded; what nobody has checked yet it hands to a session of the line. ⇧⏎ makes a new line.';
    resume.disabled = busy;
    send.title = paused && !checks ? 'the lead is paused' : '';
    send.disabled = busy || !input.value.trim() || !(checks ? run && deps.lead(run.project) : ready());
  };
  /** `typed`: the words come from the field, which is then empty; a click under a message leaves your draft */
  async function ask(text: string, op: 'ask' | 'check' = 'ask', typed = true, about?: string): Promise<void> {
    if (!run || busy || !text.trim()) return;
    const at = run;
    busy = true;
    sync();
    try {
      await call('POST', `/api/lead/${op}`, { project: at.project, line: at.id, text, ...(about ? { about } : {}) });
      if (typed) {
        drafts.delete(at.id);
        if (run?.id === at.id) { input.value = ''; mode = 'ask'; }
      }
      await deps.reload();
    } catch (e) {
      deps.toast(`Lead: ${String(e instanceof Error ? e.message : e)}`);
    }
    busy = false;
    sync();
  }
  input.addEventListener('input', () => { if (run) drafts.set(run.id, input.value); sync(); });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!send.disabled) void ask(input.value, mode); } });
  send.addEventListener('click', () => void ask(input.value, mode));
  resume.addEventListener('click', () => void (async () => {
    if (!run || busy) return;
    busy = true;
    sync();
    try {
      await call('POST', '/api/lead/pause', { project: run.project, on: false });
      await deps.reload();
    } catch (e) {
      deps.toast(`Lead: ${String(e instanceof Error ? e.message : e)}`);
    }
    busy = false;
    sync();
    input.focus();
  })());

  const talk = createTalk({ hasSession: deps.hasSession, phase: deps.phase, open: (sid) => (run && deps.lead(run.project)?.session === sid ? deps.select(sid) : deps.open(sid)),
    again: (text, op, about) => void ask(text, op, false, about), stop: deps.stop, redraw: () => { if (run) draw(run); },
    send: async (id, text, empty) => { const ok = !!run && await sendPrepared(run.project, id, text, deps.toast, empty); if (ok === true) await deps.reload(); return ok; } });

  const draw = (next: LineRun): void => keepEdit(scroll, () => drawAll(next));
  function drawAll(next: LineRun): void {
    const lead = deps.lead(next.project);
    const chat = next.lead_chat ?? [];
    if (run?.id !== next.id) { mode = 'ask'; input.value = drafts.get(next.id) ?? ''; count = -1; }
    run = next;
    sync();
    const now = JSON.stringify([next.id, chat, lead && [lead.paused, lead.asks, lead.hold, lead.session], chat.map((c) => c.helper && deps.phase(c.helper)), talk.state()]);
    if (now === sig) return;
    const grew = chat.length !== count || !scroll.childElementCount;   // unfolding or a change keeps the place
    const top = scroll.scrollTop;
    sig = now;
    count = chat.length;
    clear(scroll);
    input.disabled = !lead;
    if (!lead) {
      scroll.append(h('p', { class: 'mut' }, 'This project has no lead. A lead reads the line’s documents and answers what you ask about it.'),
        h('button', { class: 'small', onclick: () => deps.openSettings() }, 'Give the project a lead'));
      return;
    }
    if (!chat.length) scroll.append(h('p', { class: 'mut' }, 'The lead watches this line and writes here when something happens or drifts. Talk to it: what was done, where to try it, what comes next. What nobody has checked yet it hands to a session of the line; “Have it checked” starts a session that looks for itself, without a sandbox.'));
    for (const c of chat) scroll.append(...talk.entry(c, lead));
    if (grew) toEnd(scroll);
    else scroll.scrollTop = top;
  }
  /** a question put into the field; you send it */
  const draft = (text: string) => { input.value = text; if (run) drafts.set(run.id, text); sync(); input.focus(); };
  return { el, field, draw, draft, focus: () => input.focus() };
}
