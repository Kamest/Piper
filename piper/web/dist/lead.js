// Lead (module `lead`), the pure part: what the queue, a line's gate and the lead's view say about
// the led work. piperd owns the record (lead.py); a lead recommends, answers and hands work over; the human decides.
const VERDICT = { continue: 'continue', return: 'return', handover: 'new session', done: 'finished', finish: 'finish',
    answer: 'answer', ask_user: 'your decision' };
const DECIDED = { same: 'you agreed', different: 'you disagreed', sent: 'you sent it', continue: 'you continued', return: 'you returned it',
    takeover: 'you took it over', finish: 'you finished it', stop: 'you stopped it', skip: 'you went on without the fix', again: 'you ran the build again' };
export const verdictWord = (v) => VERDICT[v] ?? v;
/** what came of a recommendation, for the history */
export function outcomeWord(a) {
    if (a.outcome === 'stale')
        return 'outdated before you decided';
    if (!a.outcome)
        return 'waits for you';
    const did = DECIDED[a.decision ?? ''] ?? '';
    return a.outcome === 'different' && a.decision !== 'different' ? `${did || 'you decided'}, not as recommended` : did || 'decided';
}
/** "9 of 10 as recommended"; '' until something was judged */
export const scoreWord = (s) => (s?.judged ? `${s.same} of ${s.judged} as recommended` : '');
const plural = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`;
/** null = not known (Codex, or a session from before the counter) */
export const compactionWord = (n) => (typeof n === 'number' ? plural(n, 'compaction') : 'compactions not known');
const LINE_OVER = ['done', 'stopped'];
const SESSION_OVER = ['exited', 'error', 'blocked'];
export const taskOver = (t) => (t.kind === 'line' ? LINE_OVER : SESSION_OVER).includes(t.state);
const LINE_WAITS = ['gate', 'asks', 'stalled', 'paused'];
export const taskWaits = (t) => (t.kind === 'line' ? LINE_WAITS : ['waiting', 'attention', 'trust']).includes(t.state);
/** a line's task in words: "G2 The plan · waits for you" */
export function taskWord(t) {
    if (t.kind === 'session')
        return taskOver(t) ? 'ended' : taskWaits(t) ? 'waits for you' : t.state === 'working' ? 'working' : 'starting';
    const step = t.state === 'gate' ? `${t.at} ${t.step}` : t.step ?? '';
    const how = { gate: 'waits for you', asks: 'the agent waits for you', stalled: 'stalled', paused: 'you took it over', queued: 'waits for a free slot',
        done: 'done', stopped: 'stopped', active: 'running' };
    return LINE_OVER.includes(t.state) ? how[t.state] : [step, how[t.state] ?? t.state].filter(Boolean).join(' · ');
}
/** the state mark of a line's row */
export const taskGlyph = (t) => (t.state === 'stalled' ? 'stuck' : taskWaits(t) ? 'wait' : t.state === 'active' || t.state === 'working' ? 'run' : 'off');
/** the lead's own row: paused and resting win, then what waits for the human */
export function leadGlyph(p) {
    if (p.paused)
        return 'off';
    if (p.state === 'error' || p.state === 'blocked')
        return 'stuck';
    return p.asks || p.needs || p.advice.length ? 'wait' : p.state === 'working' ? 'run' : 'idle';
}
export function leadSub(p) {
    if (p.paused)
        return 'paused by you';
    const open = p.tasks.filter((t) => !taskOver(t));
    const waits = open.filter(taskWaits).length;
    const facts = [p.needs ? (p.needs === 1 ? 'asks you something' : `asks you ${p.needs} things`) : '', p.advice.length ? plural(p.advice.length, 'recommendation') + ' for you' : '', open.length - waits ? `${open.length - waits} working` : '', waits ? `${waits} waiting` : '', p.hold ? `rests: ${p.hold}` : ''].filter(Boolean);
    return facts.join(' · ') || 'leads nothing yet';
}
export const leadOf = (s, project) => s?.projects.find((p) => p.project === project || project.startsWith(p.project + '@'));
export const isLed = (p, kind, id) => !!p?.tasks.some((t) => t.kind === kind && t.id === id);
/** is it about this very opening of the line's gate? The same gate opens again after a fix, over another commit. */
export const atGate = (a, run, gate) => a?.key === `gate:${run}:${gate}`;
/** the recommendation that stands for a session's turn or question, or a line's open gate */
export function adviceFor(s, kind, id) {
    for (const p of s?.projects ?? [])
        for (const a of p.advice)
            if (a.kind === kind && a.ref === id)
                return a;
    return undefined;
}
/** the question for the steps; the answer to these words stands on the line's card (lead.py HOW) */
export const HOW = 'How do I try this change by hand, step by step: where do I open it and what do I click?';
/** How to try a line by hand: the lead's steps when they are newer than the end of its last part, else the agent's own. */
export function tryOf(run) {
    const lead = run.lead_howto;
    const asked = (run.lead_chat ?? []).some((c) => c.text === HOW && ['new', 'told', 'checking'].includes(c.state));
    if (lead && (!run.howto || lead.at >= (run.ended ?? 0)))
        return { text: lead.text, by: 'lead', at: lead.at, asked };
    return { text: run.howto ?? '', by: run.howto ? 'agent' : '', at: 0, asked };
}
//# sourceMappingURL=lead.js.map