// Command palette: one fuzzy list of everything the GUI
// can do - start a session in a project, switch, stop, resume, the advisor, the stacks
// dashboard. ↑/↓ + Enter, Esc closes (handled by the modal). D12: a session is one row, its actions behind →
// (← or Backspace in an empty field back); the ended sessions are a group at the end, folded to one row (9.136).
import { kbd } from './clipkeys.js';
import { clear, h } from './dom.js';
import { markBidi } from './text.js';
/** 9.136: dead things wait folded - a folded group's rows become one row that opens it (only while nothing is typed) */
export function foldGroups(items, typed, open) {
    if (typed)
        return items;
    const out = [];
    for (const c of items) {
        if (!c.folded || !c.group || open.has(c.group)) {
            out.push(c);
            continue;
        }
        if (out.some((x) => x.unfold === c.group))
            continue;
        const n = items.filter((x) => x.folded && x.group === c.group).length;
        out.push({ label: `${n} ${c.group.toLowerCase()}`, hint: 'show them (or type to search)', group: c.group, unfold: c.group, run: () => undefined });
    }
    return out;
}
/** F18: a row's shortcut and its short description - a hint "⌘B · fold" is both, "⌘K" only a key, "18 new" only text */
export function splitHint(c) {
    if (c.keys)
        return { keys: c.keys, desc: c.hint ?? '' };
    const m = /^((?:[⌘⌥⇧⌃]+|Ctrl\+)\S*)(?: · (.*))?$/.exec(c.hint ?? '');
    return m ? { keys: m[1], desc: m[2] ?? '' } : { keys: '', desc: c.hint ?? '' };
}
/** subsequence match with a small bonus for word starts; null = no match */
export function score(query, text) {
    const q = query.toLowerCase().trim();
    if (!q)
        return 0;
    const t = text.toLowerCase();
    let at = 0;
    let s = 0;
    for (const ch of q) {
        const i = t.indexOf(ch, at);
        if (i < 0)
            return null;
        s += i === at ? 3 : 1;
        if (i === 0 || /[\s/·:-]/.test(t[i - 1] ?? ''))
            s += 2;
        at = i + 1;
    }
    return s - t.length / 100;
}
/** what the palette lists: every command in its own order for an empty query (a first-40 cut hid the rest),
 *  else the matches best first */
export function pick(commands, query) {
    if (!query.trim())
        return commands.slice();
    return commands
        .map((c) => ({ c, s: score(query, [c.label, kbd(c.hint ?? ''), c.search ?? ''].join(' ')) }))
        .filter((x) => x.s !== null)
        .sort((a, b) => b.s - a.s)
        .slice(0, 100)
        .map((x) => x.c);
}
export function openPalette(mount, close, commands) {
    const input = h('input', { type: 'search', placeholder: 'Command, project or session', autocomplete: 'off' });
    const crumb = h('div', { class: 'pcrumb mut' });
    const list = h('div', { class: 'plist' });
    let items = [];
    let sel = 0;
    let parent = null; // the row whose actions are listed
    const unfolded = new Set(); // 9.136: folded groups opened in this palette
    const runIt = (c, beside = false) => {
        if (c.unfold) {
            unfolded.add(c.unfold);
            draw();
            return;
        }
        close();
        if (beside && c.beside)
            c.beside();
        else
            c.run();
    };
    const history = [];
    const enter = (c) => {
        history.push({ parent, query: input.value, selected: items.indexOf(c),
            start: input.selectionStart ?? 0, end: input.selectionEnd ?? 0 });
        parent = c;
        input.value = '';
        sel = 0;
        draw();
        input.focus();
    };
    const back = () => {
        const previous = history.pop();
        if (!previous)
            return;
        parent = previous.parent;
        input.value = previous.query;
        sel = previous.selected;
        draw();
        input.focus();
        input.setSelectionRange(previous.start, previous.end);
    };
    const draw = () => {
        items = foldGroups(pick(parent?.sub ?? commands, input.value), !!input.value.trim(), unfolded);
        sel = Math.min(sel, Math.max(0, items.length - 1));
        clear(list);
        crumb.hidden = !parent;
        clear(crumb);
        if (parent)
            crumb.append(h('button', { class: 'mini', title: 'back (←)', onclick: back }, '←'), markBidi(` ${parent.label}`));
        let group;
        const typed = !!input.value.trim();
        items.forEach((c, i) => {
            if (!typed && c.group && c.group !== group)
                list.append(h('div', { class: 'psec' }, c.group));
            group = c.group;
            // F18: name, a short grey description, the group while typing (one list by match), the key as a chip on the right
            const { keys, desc } = splitHint(c);
            list.append(h('button', { class: 'pitem' + (i === sel ? ' active' : '') + (c.unfold ? ' punfold' : ''), 'aria-expanded': c.unfold ? 'false' : undefined, onclick: (e) => runIt(c, e.shiftKey) }, h('span', { class: 'name' }, c.icon ? c.icon.cloneNode(true) : null, h('span', { class: 'plabel' }, markBidi(c.label)), desc ? h('span', { class: 'pdesc', title: kbd(desc) }, markBidi(kbd(desc))) : null), typed && c.group ? h('span', { class: 'pgrp' }, c.group) : null, keys ? h('kbd', { class: 'pkey' }, kbd(keys)) : null, c.sub?.length ? h('span', { class: 'psub', role: 'button', title: 'its actions (→)', 'aria-label': `actions of ${c.label}`,
                onclick: (e) => { e.stopPropagation(); enter(c); } }, h('i', { class: 'fi fi-chev-r', 'aria-hidden': 'true' })) : null));
        });
        if (!items.length)
            list.append(h('p', { class: 'mut' }, 'nothing found'));
        list.querySelector('.active')?.scrollIntoView({ block: 'nearest' });
    };
    input.addEventListener('input', () => { sel = 0; draw(); });
    input.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowDown') {
            sel = Math.min(sel + 1, items.length - 1);
            draw();
            e.preventDefault();
        }
        else if (e.key === 'ArrowUp') {
            sel = Math.max(sel - 1, 0);
            draw();
            e.preventDefault();
        }
        else if (e.key === 'ArrowRight' && items[sel]?.sub?.length && input.selectionStart === input.value.length) {
            enter(items[sel]);
            e.preventDefault();
        }
        else if (parent && (e.key === 'ArrowLeft' || e.key === 'Backspace') && !input.value) {
            back();
            e.preventDefault();
        }
        else if (e.key === 'Enter') {
            const c = items[sel];
            if (c)
                runIt(c, e.shiftKey);
            e.preventDefault();
        }
    });
    draw();
    const foot = h('div', { class: 'pal-foot' }, h('span', {}, h('kbd', {}, '↵'), ' open'), h('span', {}, h('kbd', {}, '⇧↵'), ' beside'), h('span', {}, h('kbd', {}, 'esc'), ' close'));
    mount(h('div', { class: 'palette' }, crumb, input, list, foot), input);
}
//# sourceMappingURL=palette.js.map