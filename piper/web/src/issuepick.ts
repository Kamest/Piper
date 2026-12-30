// The issue list of a start dialog (New session, Start a line): search, #number or an address, a preview,
// ↑↓ and Enter. The dialog owns what choosing one means.

import { api, ApiError } from './api.js';
import { clear, h } from './dom.js';
import { missingIssueTracker } from './startwork.js';
import { kbd } from './clipkeys.js';
import type { Issue, IssueRow } from './types.js';

export interface IssuePickDeps {
  project: string;
  search?: string;
  phone: boolean;
  /** the dialog still shows this project */
  current(): boolean;
  /** what is typed names an issue of another project: true = the dialog went there */
  moved?(text: string): boolean;
  /** no issue tracker belongs to this project */
  unmapped?(): void;
  over(title: string, body: HTMLElement): void;
  choose(it: IssueRow, forgeProject: string | undefined, detail: () => Promise<Issue | null>): void;
}

export function issueList(o: IssuePickDeps): { nodes: HTMLElement[]; focus(): void } {
  const details = new Map<number, Promise<Issue | null>>();
  let items: IssueRow[] = [];
  let glProject: string | undefined;
  let at = -1;
  let seq = 0;
  let typing = 0;
  const detail = (it: IssueRow) => {
    if (!details.has(it.iid)) details.set(it.iid, api.issue(o.project, it.iid, glProject).then((r) => r.data));
    return details.get(it.iid)!;
  };
  const si = h('input', { type: 'search', placeholder: 'Search issues, #number or URL…', autocomplete: 'off', 'aria-label': 'Search issues' }) as HTMLInputElement;
  si.value = o.search ?? '';
  const rows = h('div', { class: 'plist' });
  const note = h('p', { class: 'mut small' });
  const mark = () => rows.querySelectorAll('.pitem').forEach((b, i) => b.classList.toggle('cursor', i === at));
  const preview = (it: IssueRow) => {
    const body = h('div', { class: 'ipreview' }, h('p', { class: 'mut' }, 'Loading issue…'));
    o.over(`#${it.iid} ${it.title}`, body);
    void detail(it).then((d) => {
      if (!d) return;
      const meta = [d.author && `author ${d.author}`, d.assignees?.length && `assigned to ${d.assignees.join(', ')}`,
        d.labels?.length && d.labels.join(', '), d.updated_at && `updated ${d.updated_at.slice(0, 10)}`].filter(Boolean).join(' · ');
      clear(body);
      if (d.web_url) body.append(h('a', { href: d.web_url, target: '_blank', rel: 'noopener' }, d.forge === 'github' ? 'GitHub ↗' : 'GitLab ↗'));
      if (meta) body.append(h('p', { class: 'mut small' }, meta));
      body.append(h('div', { class: 'body' }, d.description?.trim() || '(no description)'),
        ...(d.notes ?? []).map((n) => h('div', { class: 'inote' }, h('p', { class: 'mut small' }, `${n.author ?? '?'} · ${n.created_at?.slice(0, 10) ?? ''}`), h('div', { class: 'body' }, n.body))));
    }).catch((e: unknown) => body.replaceChildren(h('p', { class: 'bad' }, String(e instanceof Error ? e.message : e))));
  };
  const choose = (i: number) => { const it = items[i]; if (it) o.choose(it, glProject, () => detail(it)); };
  const load = async () => {
    const mine = ++seq;
    rows.classList.add('busy');
    if (!items.length) rows.replaceChildren(h('p', { class: 'mut small' }, 'Loading issues…'));
    try {
      const d = (await api.issues(o.project, si.value.trim())).data;
      if (mine !== seq || !o.current()) return;
      items = d?.issues ?? []; glProject = d?.projects?.[0]; at = -1;
      clear(rows);
      items.forEach((it, i) => rows.append(h('div', { class: 'wk-issue-row' },
        h('button', { class: 'pitem', type: 'button', onclick: () => choose(i) }, h('span', { class: 'wk-iid' }, `#${it.iid}`), h('span', { class: 'name' }, it.title),
          it.mine?.length ? h('span', { class: 'mut small' }, it.mine.includes('assigned') ? 'assigned to me' : 'mention') : null),
        h('button', { class: 'icon wk-issue-preview', type: 'button', title: 'Description and comments', 'aria-label': `Preview issue #${it.iid}`, onclick: () => preview(it) }, h('i', { class: 'fi fi-file', 'aria-hidden': 'true' })))));
      if (!items.length) rows.append(h('p', { class: 'mut small' }, si.value.trim() ? 'No matching issue.' : 'No open issues.'));
      note.textContent = o.phone ? '' : kbd('↑↓ select · ⏎ choose', 'Ctrl');   // no arrow keys on a phone
    } catch (e) {
      if (mine !== seq || !o.current()) return;
      if (e instanceof ApiError && missingIssueTracker(e.status, e.message)) {
        o.unmapped?.();
        rows.replaceChildren(h('p', { class: 'mut small' }, 'No issue tracker linked to this project.'));
      } else rows.replaceChildren(h('p', { class: 'bad' }, String(e instanceof Error ? e.message : e)));
    } finally { if (mine === seq) rows.classList.remove('busy'); }
  };
  si.addEventListener('input', () => {
    clearTimeout(typing);
    if (o.moved?.(si.value)) return;
    typing = window.setTimeout(() => void load(), 300);
  });
  si.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault(); if (!items.length) return;
      at = Math.max(0, Math.min(items.length - 1, at + (e.key === 'ArrowDown' ? 1 : -1)));
      mark(); rows.querySelectorAll('.pitem')[at]?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) { e.preventDefault(); choose(Math.max(0, at)); }
  });
  void load();
  return { nodes: [si, rows, note], focus: () => si.focus() };
}
