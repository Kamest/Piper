// Lead (module `lead`), the pure part: what the queue, a line's gate and the lead's view say about
// the led work. piperd owns the record (lead.py); a lead recommends, answers and hands work over; the human decides.

import type { LeadAdvice, LeadPlanItem, LeadProject, LeadScore, LeadSummary, LeadTask, LineRun } from './types.js';

const VERDICT: Record<string, string> = { continue: 'continue', return: 'return', handover: 'new session', done: 'finished', finish: 'finish',
  answer: 'answer', ask_user: 'your decision' };
const DECIDED: Record<string, string> = { same: 'you agreed', different: 'you dismissed it', sent: 'you sent it', edited: 'you sent it in your own words', continue: 'you continued', return: 'you returned it',
  takeover: 'you took it over', finish: 'you finished it', stop: 'you stopped it', skip: 'you went on without the fix', again: 'you ran the build again' };

export const verdictWord = (v: string): string => VERDICT[v] ?? v;

/** what Piper may carry out for a project's lead without your click: [power, switch label, what it means]. lead.py POWERS */
export const POWERS: [string, string, string][] = [
  ['continue', 'Send the next step', 'The lead’s words for the next step inside the assignment go to the session as a message, and a gate that may be switched off is passed when nothing is wrong.'],
  ['return', 'Return unfinished work', 'The work goes back to its agent with the lead’s note when something required is missing.'],
  ['fix', 'Let the agent fix it', 'A failed build, review findings or a red pipeline go back to the agent, within the fix rounds.'],
  ['handover', 'Hand over to a fresh session', 'A session that was compacted is told to pass its work to a new one. The new session still asks you where Security says so.'],
  ['start', 'Start a work session', 'A new session of this project with the task the lead writes, in a worktree of its own when it changes files: in a sandbox only, and only so many at a time as Settings › Lead says.'],
  ['lines', 'Start a line', 'A line for an issue or a task the lead picks: in a sandbox only, within the same number. Its brief still asks you before anything is written, and so do its push, merge request and merge.'],
];
export const POWERS_HELP = 'What Piper carries out for the project’s lead without your click, also in a session without a sandbox. All off until you switch them on; switched off it holds at once. The brief, the push, the merge request, the merge and anything sent to other people always stay yours. After two returns or fixes in a row, or as many steps without you as Settings › Lead says, the next one waits for you. What it did stands in the conversation with the lead.';
const POWER_SHORT: Record<string, string> = { continue: 'next step', return: 'return', fix: 'fix', handover: 'handover', start: 'new session', lines: 'new line' };
/** the chip of a lead that may act: short, so six of them fit a header; '' while every power is off */
export const powersWord = (p: Pick<LeadProject, 'powers'> | undefined): string => {
  const on = POWERS.filter(([k]) => p?.powers?.includes(k)).map(([k]) => POWER_SHORT[k] ?? k);
  return on.length ? `by itself: ${on.join(', ')}` : '';
};

/** the lead's plan of a bigger job: the words of a state, and how far it is ("3 of 8 done") */
export const PLAN_WORD: Record<LeadPlanItem['state'], string> = { todo: 'not started', doing: 'in work', waiting: 'waits for you', done: 'done', dropped: 'left out' };
export function planWord(items: LeadPlanItem[]): string {
  const count = (s: LeadPlanItem['state']) => items.filter((i) => i.state === s).length;
  const kept = items.length - count('dropped');
  return [`${count('done')} of ${kept} done`, count('doing') ? `${count('doing')} in work` : '', count('waiting') ? `${count('waiting')} waiting for you` : ''].filter(Boolean).join(' · ');
}

/** what came of a recommendation, for the history */
export function outcomeWord(a: LeadAdvice): string {
  if (a.outcome === 'stale') return 'outdated before you decided';
  if (a.outcome === 'acted') return `carried out by Piper, without your click${a.proved ? (a.proved === 'held' ? '; it held up' : '; the work came back') : ''}`;
  if (!a.outcome) return 'waits for you';
  const did = DECIDED[a.decision ?? ''] ?? '';
  if (a.proved) return `${did || 'decided'}, ${a.proved === 'held' ? 'and it held up' : 'but the work came back'}`;
  return a.outcome === 'different' && a.decision !== 'different' ? `${did || 'you decided'}, not as recommended` : did || 'decided';
}

/** what a request for the lead's opinion of a session starts with; you may write anything else */
export const OPINION = 'What do you think of this work, and what should come next?';

/** "9 of 10 as recommended"; '' until something was judged */
const agreed = (s: LeadScore | undefined): string => (s?.judged ? `${s.same} of ${s.judged} as recommended` : '');
/** what came of the advice ("4 of 5 held up"); your agreement only until some line shows it */
export const scoreWord = (s: LeadScore | undefined): string => {
  const known = (s?.held ?? 0) + (s?.back ?? 0);
  return known ? `${s!.held ?? 0} of ${known} held up` : agreed(s);
};
export const scoreTitle = (s: LeadScore | undefined): string => ((s?.held ?? 0) + (s?.back ?? 0)
  ? `advice to go on that was followed: how often the line came to its end without the work coming back (returned, or a red pipeline). You decided ${agreed(s) || 'none yourself'}`
  : 'recommendations you followed, of those you decided about; outdated ones do not count');

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
/** null = not known (Codex, or a session from before the counter) */
export const compactionWord = (n: number | null | undefined): string => (typeof n === 'number' ? plural(n, 'compaction') : 'compactions not known');

const LINE_OVER = ['done', 'stopped'];
const SESSION_OVER = ['exited', 'error', 'blocked'];
export const taskOver = (t: LeadTask): boolean => (t.kind === 'line' ? LINE_OVER : SESSION_OVER).includes(t.state);
const LINE_WAITS = ['gate', 'asks', 'stalled', 'paused'];
export const taskWaits = (t: LeadTask): boolean => (t.kind === 'line' ? LINE_WAITS : ['waiting', 'attention', 'trust']).includes(t.state);
/** a line's task in words: "The plan · waits for you" */
export function taskWord(t: LeadTask): string {
  if (t.kind === 'session') return taskOver(t) ? 'ended' : taskWaits(t) ? 'waits for you' : t.state === 'working' ? 'working' : 'starting';
  const step = t.step ?? '';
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
