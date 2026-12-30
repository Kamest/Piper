// A line's brief at its first gate, laid out for the one who decides: the summary, then the open questions each with
// the recommended answer, then the rest folded under its heading. The section names are the ones the intake step is
// told to use (linerun.py TEMPLATES); a brief written otherwise is shown whole, in its own order.

import { h } from './dom.js';
import { inlineText, parseMarkdown, renderMarkdown, type Inline, type MdBlock } from './markdown.js';
import { markBidi } from './text.js';

export interface BriefSection { key: string; title: string; blocks: MdBlock[]; count: number }
export interface BriefQuestion { n: number; ask: Inline[]; recommended: Inline[]; more: MdBlock[] }

const KNOWN: [string, RegExp][] = [['summary', /^summary$/i], ['questions', /^open questions$/i], ['requirements', /^requirements$/i],
  ['files', /^files expected to change$/i], ['verify', /^how it will be verified$/i], ['notes', /^notes$/i]];
/** the marker the template asks for, the same word in every language */
const RECOMMENDS = /(?:^|[\s(])(?:recommendation|recommended)\s*:\s*/i;

const items = (blocks: MdBlock[]): number => blocks.reduce((n, b) => n + (b.t === 'list' ? b.items.length : 0), 0);

/** the brief's sections, what the human reads first in front; [] = it has none of the known ones */
export function briefSections(text: string): BriefSection[] {
  const out: BriefSection[] = [];
  for (const b of parseMarkdown(text)) {
    const title = b.t === 'h' ? inlineText(b.c).trim() : '';
    const key = title ? KNOWN.find(([, rx]) => rx.test(title))?.[0] ?? '' : '';
    if (b.t === 'h' && (key || b.level <= 2)) {
      if (b.level === 1 && !key && !out.length) continue;   // the document's own title: the line has it
      out.push({ key, title, blocks: [], count: 0 });
    } else if (out.length) out[out.length - 1]!.blocks.push(b);
    else out.push({ key: '', title: '', blocks: [b], count: 0 });
  }
  if (!out.some((s) => s.key)) return [];
  for (const s of out) s.count = items(s.blocks);
  const rank = (s: BriefSection) => { const i = KNOWN.findIndex(([k]) => k === s.key); return !s.title ? -1 : i < 0 ? KNOWN.length : i; };
  return out.filter((s) => s.blocks.length).map((s, i) => ({ s, i })).sort((a, b) => rank(a.s) - rank(b.s) || a.i - b.i).map((x) => x.s);
}

/** splits a paragraph where the recommendation begins */
function cut(c: Inline[]): [Inline[], Inline[]] | null {
  for (let i = 0; i < c.length; i++) {
    const x = c[i]!;
    if (x.t === 'b' && RECOMMENDS.test(inlineText(x.c) + ' ')) {
      const rest = inlineText(x.c).replace(RECOMMENDS, '');
      return [c.slice(0, i), [...(rest.trim() ? [{ t: 'text' as const, v: rest }] : []), ...c.slice(i + 1)]];
    }
    const m = x.t === 'text' ? RECOMMENDS.exec(x.v) : null;
    if (x.t === 'text' && m) return [[...c.slice(0, i), { t: 'text', v: x.v.slice(0, m.index) }], [{ t: 'text', v: x.v.slice(m.index + m[0].length) }, ...c.slice(i + 1)]];
  }
  return null;
}

/** the numbered questions; null = the section is written otherwise and is shown as it is */
export function briefQuestions(blocks: MdBlock[]): BriefQuestion[] | null {
  const list = blocks[0];
  if (blocks.length !== 1 || list?.t !== 'list' || !list.ordered) return null;
  return list.items.map((it, k) => {
    let recommended: Inline[] = [];
    const strip = (bs: MdBlock[]): MdBlock[] => bs.flatMap((b): MdBlock[] => {
      if (recommended.length) return [b];
      if (b.t === 'p') {
        const at = cut(b.c);
        if (!at) return [b];
        recommended = at[1];
        return inlineText(at[0]).trim() ? [{ ...b, c: at[0] }] : [];
      }
      if (b.t !== 'list') return [b];
      const left = b.items.map((x) => ({ ...x, blocks: strip(x.blocks) })).filter((x) => x.blocks.length);
      return left.length ? [{ ...b, items: left }] : [];
    });
    const rest = strip(it.blocks);
    const first = rest[0];
    let ask: Inline[] = [];
    if (first?.t === 'p') {
      const bold = first.c[0]?.t === 'b';
      ask = bold ? [first.c[0]!] : first.c;
      const tail = bold ? first.c.slice(1) : [];
      rest.splice(0, 1, ...(inlineText(tail).trim() ? [{ ...first, c: tail }] : []));
    }
    return { n: list.start + k, ask, recommended, more: rest };
  });
}

export interface BriefOpts {
  openRel(href: string): void;
  /** a folded part stays as the reader left it over a redraw */
  isOpen(key: string): boolean;
  setOpen(key: string, on: boolean): void;
  /** starts an answer in the note that goes back to the agent */
  answer?(n: number): void;
}

export function briefView(text: string, o: BriefOpts): HTMLElement {
  const md = (blocks: MdBlock[]) => renderMarkdown(blocks, o);
  const inline = (c: Inline[]) => md([{ t: 'p', c, line: 0 }]);
  const fold = (key: string, title: string, body: HTMLElement[], cls = 'ln-part') => {
    const d = h('details', { class: cls, open: o.isOpen(key) }, h('summary', {}, title), ...body) as HTMLDetailsElement;
    d.addEventListener('toggle', () => o.setOpen(key, d.open));
    return d;
  };
  const parts = briefSections(text);
  if (!parts.length) return h('div', { class: 'ln-brief' }, md(parseMarkdown(text)));
  const el = h('div', { class: 'ln-brief' });
  for (const s of parts) {
    const qs = s.key === 'questions' ? briefQuestions(s.blocks) : null;
    if (qs?.length) {
      el.append(h('section', { class: 'ln-part' }, h('h3', {}, `Questions for you · ${qs.length}`),
        o.answer ? h('p', { class: 'mut small' }, 'Approving accepts the recommended answers. To decide otherwise, answer the question and return the brief with the note.') : null,
        h('ol', { class: 'ln-qs' }, ...qs.map((q) => h('li', { class: 'ln-q', value: String(q.n) },
          h('div', { class: 'ln-ask' }, inline(q.ask)),
          q.recommended.length ? h('div', { class: 'ln-rec' }, h('span', { class: 'chip' }, 'Recommended'), inline(q.recommended))
            : h('div', { class: 'ln-rec' }, h('span', { class: 'chip warn' }, 'Needs your answer')),
          h('div', { class: 'ln-qmore' },
            q.more.length ? q.recommended.length ? fold(`q${q.n}`, 'Why', [md(q.more)], 'ln-why') : md(q.more) : null,
            o.answer ? h('button', { class: 'link small', onclick: () => o.answer!(q.n) }, q.recommended.length ? 'Answer differently' : 'Answer') : null))))));
    } else if (!s.title || s.key === 'summary' || s.key === 'questions') {
      el.append(h('section', { class: 'ln-part' }, s.title ? h('h3', {}, s.key === 'questions' ? 'Questions for you' : markBidi(s.title)) : null, md(s.blocks)));
    } else el.append(fold(s.key || s.title, markBidi(s.title + (s.count ? ` · ${s.count}` : '')), [md(s.blocks)]));
  }
  return el;
}
