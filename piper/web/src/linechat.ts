// The chat with the project's lead about one line, beside the line. A question is kept with the line
// (POST /api/lead/ask, lead.py); the lead answers it in its own session, so the answer comes with a later poll.

import { call } from './api.js';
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
  openSettings(): void;
  reload(): Promise<void>;
}

/** why a question is not answered yet */
export function chatWaits(c: Pick<LeadChat, 'state' | 'answer' | 'by'>, lead: Pick<LeadProject, 'hold' | 'paused' | 'asks'> | undefined): string {
  if (c.state === 'failed') return c.answer || 'The lead ended its turn twice without an answer.';
  if (c.state === 'checking') return c.by === 'direct' ? 'It looks for itself, in a session without a sandbox…' : 'Handed to a session of the line, which looks at it…';
  if (!lead) return 'The project has no lead now.';
  if (lead.paused) return 'The lead is paused; it answers when you resume it.';
  if (lead.asks) return 'The lead’s own session waits for you.';
  if (c.state === 'told') return 'The lead reads the line…';
  return lead.hold ? `The lead rests: ${lead.hold}` : 'Sent. The lead answers when it is free…';
}

export function createLineChat(deps: ChatDeps) {
  const scroll = h('div', { class: 'feed-scroll', 'aria-live': 'polite' });
  const input = h('textarea', { class: 'feed-input', rows: '2', placeholder: 'Ask the lead about this line…', 'aria-label': 'Ask the lead about this line' });
  const send = h('button', { class: 'primary small feed-send' }, 'Send ', h('kbd', {}, '⏎'));
  const check = h('button', { class: 'small', title: 'a Claude session without a sandbox starts for this one question; it asks for permissions in its own terminal, changes no code and answers here' }, 'Check it yourself');
  const el = h('div', { class: 'ln-chat' }, scroll, h('div', { class: 'feed-compose' }, input,
    h('div', { class: 'feed-keys mut small' }, h('kbd', {}, '⇧⏎'), ' new line', h('span', { class: 'feed-spacer' }), check, send)));
  const drafts = new Map<string, string>();
  let run: LineRun | null = null;
  let sig = '';
  let busy = false;

  const ready = () => { const l = run && deps.lead(run.project); return !!l && !l.paused; };
  const sync = () => { send.disabled = busy || !input.value.trim() || !ready(); check.disabled = busy || !input.value.trim() || !run || !deps.lead(run.project); };
  async function ask(text: string, op: 'ask' | 'check' = 'ask'): Promise<void> {
    if (!run || busy || !text.trim()) return;
    const at = run;
    busy = true;
    sync();
    try {
      await call('POST', `/api/lead/${op}`, { project: at.project, line: at.id, text });
      drafts.delete(at.id);
      if (run?.id === at.id) input.value = '';
      await deps.reload();
    } catch (e) {
      deps.toast(`Lead: ${String(e instanceof Error ? e.message : e)}`);
    }
    busy = false;
    sync();
  }
  input.addEventListener('input', () => { if (run) drafts.set(run.id, input.value); sync(); });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!send.disabled) void ask(input.value); } });
  send.addEventListener('click', () => void ask(input.value));
  check.addEventListener('click', () => void ask(input.value, 'check'));

  const time = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  const bubble = (who: 'you' | 'lead' | 'checked', ts: number, text: string, ...more: (Node | null)[]) => h('div', { class: `feed-msg ${who === 'you' ? 'you' : 'agent'}` },
    h('div', { class: 'feed-msg-who mut' }, who === 'checked' ? 'lead, after a check' : who, h('span', { class: 'feed-time' }, ts ? time(ts) : '')), who === 'you' ? h('div', { class: 'feed-msg-text' }, showBidi(text)) : renderMarkdown(parseMarkdown(showBidi(text)), { openRel: () => undefined }), ...more);

  function draw(next: LineRun): void {
    const lead = deps.lead(next.project);
    const chat = next.lead_chat ?? [];
    if (run?.id !== next.id) input.value = drafts.get(next.id) ?? '';
    run = next;
    sync();
    const now = JSON.stringify([next.id, chat, lead && [lead.paused, lead.asks, lead.hold, lead.session], chat.map((c) => c.helper && deps.phase(c.helper))]);
    if (now === sig) return;
    sig = now;
    clear(scroll);
    input.disabled = !lead;
    input.placeholder = lead?.paused ? 'The lead is paused: resume it in its view. “Check it yourself” works also now.' : 'Ask the lead about this line…';
    if (!lead) {
      scroll.append(h('p', { class: 'mut' }, 'This project has no lead. A lead reads the line’s documents and answers what you ask about it.'),
        h('button', { class: 'small', onclick: () => deps.openSettings() }, 'Give the project a lead'));
      return;
    }
    if (!chat.length) scroll.append(h('p', { class: 'mut' }, 'Ask what was done, where to try it, or what was already tried on the test environment. The lead answers from the line’s record. What nobody has checked yet it hands to a session of the line; “Check it yourself” makes it look with its own hands, without a sandbox.'));
    for (const c of chat) {
      scroll.append(bubble('you', c.at, c.text));
      if (c.said) scroll.append(bubble('lead', c.told ?? 0, c.said));
      if (c.state === 'done') scroll.append(bubble(c.helper ? 'checked' : 'lead', c.answered ?? 0, c.answer ?? '', c.checks?.length ? h('div', { class: 'ln-chatchecks' }, ...checkRows(c.checks, !!c.helper)) : null,
        c.helper ? null : h('button', { class: 'link small', title: 'a Claude session without a sandbox looks for itself and answers here', onclick: () => void ask(c.text, 'check') }, 'Check it yourself')));
      else scroll.append(h('p', { class: 'mut small' }, showBidi(chatWaits(c, lead)), ' ',
        c.helper && deps.hasSession(c.helper) ? h('button', { class: 'link small', onclick: () => deps.open(c.helper!) }, ['trust', 'attention'].includes(deps.phase(c.helper)) ? 'It waits for you: open the session' : 'Open the session') : null, c.helper && c.state === 'failed' ? ' · ' : ' ',
        c.state === 'failed' ? h('button', { class: 'link small', onclick: () => void ask(c.text, c.by === 'direct' ? 'check' : 'ask') }, c.by === 'direct' ? 'Try again' : 'Ask again') : null,
        lead.asks && deps.hasSession(lead.session) ? h('button', { class: 'link small', onclick: () => deps.select(lead.session) }, 'Open its session') : null));
    }
    scroll.scrollTop = scroll.scrollHeight;
  }
  /** a question put into the field; you send it */
  const draft = (text: string) => { input.value = text; if (run) drafts.set(run.id, text); sync(); input.focus(); };
  return { el, draw, draft, focus: () => input.focus() };
}
