// Lead (module `lead`), the pure part: what the queue, a line's gate and the lead's view say about
// the led work. piperd owns the record (lead.py); a lead recommends, answers and hands work over; the human decides.

import type { LeadAdvice, LeadProject, LeadScore, LeadSummary, LeadTask, LineRun } from './types.js';

const VERDICT: Record<string, string> = { continue: 'continue', return: 'return', handover: 'new session', done: 'finished', finish: 'finish',
  answer: 'answer', ask_user: 'your decision' };
const DECIDED: Record<string, string> = { same: 'you agreed', different: 'you disagreed', sent: 'you sent it', continue: 'you continued', return: 'you returned it',
  takeover: 'you took it over', finish: 'you finished it', stop: 'you stopped it', skip: 'you went on without the fix', again: 'you ran the build again' };

export const verdictWord = (v: string): string => VERDICT[v] ?? v;

/** what came of a recommendation, for the history */
export function outcomeWord(a: LeadAdvice): string {
  if (a.outcome === 'stale') return 'outdated before you decided';
  if (!a.outcome) return 'waits for you';
  const did = DECIDED[a.decision ?? ''] ?? '';
  return a.outcome === 'different' && a.decision !== 'different' ? `${did || 'you decided'}, not as recommended` : did || 'decided';
}

/** "9 of 10 as recommended"; '' until something was judged */
export const scoreWord = (s: LeadScore | undefined): string => (s?.judged ? `${s.same} of ${s.judged} as recommended` : '');

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
/** null = not known (Codex, or a session from before the counter) */
export const compactionWord = (n: number | null | undefined): string => (typeof n === 'number' ? plural(n, 'compaction') : 'compactions not known');

const LINE_OVER = ['done', 'stopped'];
const SESSION_OVER = ['exited', 'error', 'blocked'];
export const taskOver = (t: LeadTask): boolean => (t.kind === 'line' ? LINE_OVER : SESSION_OVER).includes(t.state);
const LINE_WAITS = ['gate', 'asks', 'stalled', 'paused'];
export const taskWaits = (t: LeadTask): boolean => (t.kind === 'line' ? LINE_WAITS : ['waiting', 'attention', 'trust']).includes(t.state);
/** a line's task in words: "G2 The plan · waits for you" */
export function taskWord(t: LeadTask): string {
  if (t.kind === 'session') return taskOver(t) ? 'ended' : taskWaits(t) ? 'waits for you' : t.state === 'working' ? 'working' : 'starting';
  const step = t.state === 'gate' ? `${t.at} ${t.step}` : t.step ?? '';
  const how: Record<string, string> = { gate: 'waits for you', asks: 'the agent waits for you', stalled: 'stalled', paused: 'you took it over', queued: 'waits for a free slot',
    done: 'done', stopped: 'stopped', active: 'running' };
  return LINE_OVER.includes(t.state) ? how[t.state]! : [step, how[t.state] ?? t.state].filter(Boolean).join(' · ');
}

/** the state mark of a line's row */
export const taskGlyph = (t: LeadTask): 'wait' | 'run' | 'stuck' | 'off' => (t.state === 'stalled' ? 'stuck' : taskWaits(t) ? 'wait' : t.state === 'active' || t.state === 'working' ? 'run' : 'off');

/** the lead's own row: paused and resting win, then what waits for the human */
export function leadGlyph(p: LeadProject): 'wait' | 'run' | 'idle' | 'stuck' | 'off' {
  if (p.paused) return 'off';
  if (p.state === 'error' || p.state === 'blocked') return 'stuck';
  return p.asks || p.needs || p.advice.length ? 'wait' : p.state === 'working' ? 'run' : 'idle';
}

export function leadSub(p: LeadProject): string {
  if (p.paused) return 'paused by you';
  const open = p.tasks.filter((t) => !taskOver(t));
  const waits = open.filter(taskWaits).length;
  const facts = [p.needs ? (p.needs === 1 ? 'asks you something' : `asks you ${p.needs} things`) : '', p.advice.length ? plural(p.advice.length, 'recommendation') + ' for you' : '', open.length - waits ? `${open.length - waits} working` : '', waits ? `${waits} waiting` : '', p.hold ? `rests: ${p.hold}` : ''].filter(Boolean);
  return facts.join(' · ') || 'leads nothing yet';
}

export const leadOf = (s: LeadSummary | null | undefined, project: string): LeadProject | undefined => s?.projects.find((p) => p.project === project || project.startsWith(p.project + '@'));
export const isLed = (p: LeadProject | undefined, kind: LeadTask['kind'], id: string): boolean => !!p?.tasks.some((t) => t.kind === kind && t.id === id);
/** is it about this very opening of the line's gate? The same gate opens again after a fix, over another commit. */
export const atGate = (a: LeadAdvice | undefined, run: string, gate: string): boolean => a?.key === `gate:${run}:${gate}`;
/** the recommendation that stands for a session's turn or question, or a line's open gate */
export function adviceFor(s: LeadSummary | null | undefined, kind: LeadTask['kind'], id: string): LeadAdvice | undefined {
  for (const p of s?.projects ?? []) for (const a of p.advice) if (a.kind === kind && a.ref === id) return a;
  return undefined;
}

/** the question for the steps; the answer to these words stands on the line's card (lead.py HOW) */
export const HOW = 'How do I try this change by hand, step by step: where do I open it and what do I click?';

/** How to try a line by hand: the lead's steps when they are newer than the end of its last part, else the agent's own. */
export function tryOf(run: LineRun): { text: string; by: 'agent' | 'lead' | ''; at: number; asked: boolean } {
  const lead = run.lead_howto;
  const asked = (run.lead_chat ?? []).some((c) => c.text === HOW && ['new', 'told', 'checking'].includes(c.state));
  if (lead && (!run.howto || lead.at >= (run.ended ?? 0))) return { text: lead.text, by: 'lead', at: lead.at, asked };
  return { text: run.howto ?? '', by: run.howto ? 'agent' : '', at: 0, asked };
}
