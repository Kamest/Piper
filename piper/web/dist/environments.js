/** Native Settings → Servers. */
import { call } from './api.js';
import { fi, h } from './dom.js';
import { hosts } from './environment.js';
import { markBidi } from './text.js';
import { createServerSetup } from './serverSetup.js';
import { mobileLimited } from './transport.js';
export function createServerSettings(deps) {
    const el = h('div', { class: 'server-settings' });
    let servers = [], providers = [];
    let draft = null, original = null;
    let busy = false, loaded = false, result = '', failed = false, probe = null;
    let probeFailed = false;
    const setups = new Map();
    const setup = (server) => {
        let panel = setups.get(server.id);
        if (!panel) {
            panel = createServerSetup(server, deps, () => draft?.id === server.id && !mobileLimited());
            setups.set(server.id, panel);
        }
        return panel;
    };
    const rootMismatch = () => draft?.mode === 'service' && !!probe?.service_running && probe.project_root_matches === false;
    const connectionResult = (server) => rootMismatch() ? 'Connected over SSH · Piper service runs in another projects folder' : probe?.service_running && server.mode === 'service' ? 'Connected · Piper service' : server.mode === 'ssh' ? 'Connected over SSH · SSH only' : probe?.service_installed ? 'Connected over SSH · Piper service is not running' : 'Connected over SSH · Piper service is not installed yet';
    const checkedProbes = new Map();
    let providerBusy = false, providerOpen = false, providerError = '', providerRemote = '', providerLocal = '';
    const dirty = () => !!draft && (!original || JSON.stringify(draft) !== JSON.stringify(original));
    const read = async () => {
        const r = await call('GET', '/api/environments');
        servers = r.data?.environments ?? [];
        providers = r.data?.providers ?? [];
        loaded = true;
        el.dispatchEvent(new CustomEvent('servers-loaded', { bubbles: true }));
    };
    function choose(server, copy) {
        if (dirty())
            return deps.modal('Discard server changes?', h('p', {}, 'The server has unsaved changes.'), h('div', { class: 'row' }, h('button', { onclick: deps.closeModal }, 'Keep editing'), h('button', { onclick: () => { draft = null; deps.closeModal(); choose(server, copy); } }, 'Discard changes')));
        original = server ? { ...server } : null;
        draft = server ? { ...server } : { id: 'server-' + crypto.randomUUID().slice(0, 12), label: copy?.label ?? '', host: copy?.host ?? '', project_path: copy?.project_path ?? '', mode: copy?.mode ?? 'service' };
        const status = server ? hosts.get(server.id) : undefined;
        probe = server ? checkedProbes.get(server.id) ?? null : null;
        result = server ? status?.online ? server.mode === 'ssh' ? 'Connected over SSH · SSH only' : 'Connected · Piper service' : status?.snapshot ? 'Server unavailable · last known state' : probe ? probe.service_running && server.mode === 'service' ? 'Connected · Piper service' : server.mode === 'ssh' ? 'Connected over SSH · SSH only' : probe?.service_installed ? 'Connected over SSH · Piper service is not running' : 'Connected over SSH · Piper service is not installed yet' : 'Connection not checked' : '';
        if (server && rootMismatch())
            result = connectionResult(server);
        failed = probeFailed = false;
        providerOpen = false;
        providerError = providerRemote = providerLocal = '';
        draw();
        el.querySelector('input')?.focus();
    }
    async function run(action, message) {
        if (busy)
            return;
        busy = true;
        failed = probeFailed = false;
        result = message;
        draw();
        try {
            await action();
        }
        catch (e) {
            failed = true;
            result = e instanceof Error ? e.message : 'Request failed';
        }
        finally {
            busy = false;
            draw();
        }
    }
    async function test(server) {
        probe = (await call('POST', `/api/environments/${server.id}/probe`, {}, undefined, 40000).catch(e => { probeFailed = true; throw e; })).data;
        if (probe)
            checkedProbes.set(server.id, probe);
        result = connectionResult(server);
        deps.changed();
    }
    function save() {
        if (!draft || busy || providerBusy)
            return;
        const snapshot = { ...draft };
        void run(async () => {
            const saved = (await call('POST', '/api/environments', { ...snapshot, existing: !!original })).data;
            original = { ...saved };
            draft = { ...saved };
            await read();
            deps.changed();
            await test(saved);
        }, 'Connecting…');
    }
    function mark() {
        const changed = dirty();
        el.querySelector('.st-savebar').hidden = !changed;
        const save = el.querySelector('.st-save');
        save.disabled = busy || providerBusy || !draft?.label.trim() || !draft.host.trim() || !draft.project_path.startsWith('/');
        el.dispatchEvent(new CustomEvent('server-dirty', { bubbles: true, detail: changed }));
    }
    const button = (text, go, className = '') => h('button', { type: 'button', class: className, disabled: busy || providerBusy, onclick: go }, text);
    function load() {
        if (busy)
            return;
        busy = true;
        failed = false;
        result = '';
        draw();
        void read().catch(e => { result = e instanceof Error ? e.message : 'Loading failed'; failed = true; })
            .finally(() => { busy = false; draw(); });
    }
    function draw() {
        const retained = new Set(servers.map(server => server.id));
        if (draft)
            retained.add(draft.id);
        for (const [id, panel] of setups) {
            if (!retained.has(id)) {
                panel.dispose();
                setups.delete(id);
            }
        }
        for (const id of checkedProbes.keys())
            if (!retained.has(id))
                checkedProbes.delete(id);
        for (const panel of setups.values())
            panel.hide();
        queueMicrotask(refresh);
        el.replaceChildren();
        el.setAttribute('aria-busy', String(busy || providerBusy));
        if (!draft) {
            if (!loaded) {
                if (failed)
                    el.append(h('p', { class: 'bad', role: 'alert' }, markBidi(result)), button('Try again', load));
                else
                    el.append(h('p', { class: 'mut' }, 'Loading servers…'));
                return;
            }
            if (result && failed)
                el.append(h('p', { class: 'bad', role: 'alert' }, markBidi(result)));
            const list = h('div', { class: servers.length ? 'server-list' : 'server-empty' });
            if (!servers.length)
                list.append(h('b', {}, 'No servers yet'), h('p', { class: 'mut small' }, 'Add a server you can reach with ssh from this computer. Piper can install a small service there so sessions keep their state when this computer disconnects, or work over plain SSH.'), h('button', { class: 'primary', onclick: () => choose(null) }, fi('plus'), 'Add server'));
            for (const server of servers) {
                const status = hosts.get(server.id);
                const running = status?.snapshot?.sessions.filter(s => !s.hidden && !['exited', 'error', 'blocked'].includes(s.state)).length ?? 0;
                const count = !status?.checkedAt && !status?.snapshot ? 'Not checked' : !status.online ? 'Server unavailable' : running ? `${running} ${running === 1 ? 'session' : 'sessions'}` : 'Connected';
                const row = h('button', { type: 'button', class: 'server-row', disabled: busy || providerBusy, onclick: () => choose(server) }, h('span', { class: 'server-dot' + (status?.online ? ' online' : '') }), h('span', { class: 'server-row-main' }, h('b', {}, server.label), h('span', { class: 'mut small mono', title: server.host + ' · ' + server.project_path }, server.host + ' · ' + server.project_path), h('span', { class: 'server-row-summary' }, (server.mode === 'ssh' ? 'SSH only' : 'Piper service') + ' · ' + count)), h('span', { class: 'mut small server-mode' }, server.mode === 'ssh' ? 'SSH only' : 'Piper service'), h('span', { class: 'mut small server-count' }, count), fi('chev-r'));
                if (server.mode === 'service' && !mobileLimited())
                    list.append(h('div', { class: 'server-with-setup' }, row, setup(server).summary()));
                else
                    list.append(row);
            }
            el.append(list);
            if (servers.length)
                el.append(h('button', { class: 'server-add', onclick: () => choose(null) }, fi('plus'), 'Add server'), h('p', { class: 'server-list-note mut small' }, 'Settings always belong to this computer. Each server keeps its own sessions; if one becomes unavailable, only its sessions are affected.'));
            return;
        }
        const target = draft;
        const running = hosts.get(target.id)?.snapshot?.sessions.filter(s => !s.hidden && !['exited', 'error', 'blocked'].includes(s.state)).length ?? 0;
        const back = () => {
            if (dirty())
                return deps.modal('Discard server changes?', h('p', {}, 'The server has unsaved changes.'), h('div', { class: 'row' }, button('Keep editing', deps.closeModal), button('Discard changes', () => { draft = original = null; deps.closeModal(); draw(); })));
            draft = original = null;
            result = '';
            draw();
        };
        el.append(h('div', { class: 'server-crumb' }, 'Sessions › Servers › ' + (original?.label || 'New server')), h('button', { class: 'link small server-back', onclick: back }, fi('chev-l'), 'Servers'));
        if (original?.mode !== 'service' || mobileLimited())
            el.append(h('h3', { class: 'server-title' }, original?.label || 'Add server'));
        if (probeFailed && failed)
            el.append(h('div', { class: 'server-status', role: 'alert' }, h('span', { class: 'server-error-dot' }), h('span', { class: 'mut small' }, "Can't connect over SSH")), h('div', { class: 'server-install server-ssh-error' }, h('p', { class: 'mono' }, markBidi(result)), /host key verification failed/i.test(result) ? h('p', { class: 'mut small' }, 'Connect once from a terminal on this computer to confirm the key, then try again:') : null, /host key verification failed/i.test(result) ? h('div', { class: 'server-ssh-command' }, h('code', {}, 'ssh ' + target.host), h('button', { class: 'ghost', 'aria-label': 'Copy SSH command', onclick: () => void navigator.clipboard.writeText('ssh ' + target.host).then(() => deps.toast('Copied')).catch(() => deps.toast('Could not copy')) }, fi('copy'))) : null, button('Try again', () => void run(() => test({ ...original }), 'Connecting…'), 'primary')));
        else if (result)
            el.append(h('div', { class: 'server-status', role: failed || rootMismatch() ? 'alert' : 'status', 'aria-live': 'polite' }, busy ? h('span', { class: 'spinner' }) : h('span', { class: rootMismatch() ? 'server-error-dot' : 'server-dot' + (!failed && (probe || hosts.get(target.id)?.online) ? ' online' : '') }), h('span', { class: rootMismatch() ? 'small' : failed ? 'bad' : 'mut small' }, markBidi(result)), original && !busy ? button('Test again', () => void run(() => test({ ...original }), 'Connecting…'), 'small') : null));
        if (original?.mode === 'service' && !mobileLimited()) {
            const panel = setup(original);
            panel.show(probe?.platform ?? '', original.label);
            el.append(panel.el);
        }
        el.append(h('h3', { class: 'server-group' }, 'Connection'));
        const field = (key, title, help, placeholder) => {
            const fixed = !!original && key !== 'label';
            const input = h('input', { id: 'server-' + key, value: target[key], placeholder, readonly: fixed, disabled: busy, autocomplete: 'off', spellcheck: 'false', class: 'st-wide' + (key !== 'label' ? ' mono' : '') });
            input.addEventListener('input', () => { target[key] = input.value; mark(); });
            return h('div', { class: 'st-field server-field' }, h('div', {}, h('label', { for: input.id }, title), h('div', { class: 'mut small' }, fixed ? running ? `Fixed — ${running} ${running === 1 ? 'session runs' : 'sessions run'} here.` : 'Fixed for this server.' : original ? 'Shown in New session and in the queue.' : help)), h('div', { class: fixed ? 'server-locked' : '' }, fixed ? fi('lock') : null, input));
        };
        el.append(field('label', 'Name', 'Shown in New session and next to its sessions in the queue. You can rename it any time.', 'Build box'), field('host', 'SSH host', 'user@host or an alias from your ~/.ssh/config. Piper connects the same way ssh does from this computer.', 'dev@build-01'), field('project_path', 'Projects folder', 'Piper lists the Git checkouts inside it.', '/home/dev/projects'));
        if (!original)
            el.append(h('h3', { class: 'server-group' }, 'How Piper runs there'));
        const choices = h('div', { class: 'sc-levels server-levels', role: 'radiogroup', 'aria-label': 'Server connection mode' });
        for (const [mode, title, text] of [['service', 'Piper service', 'Piper installs a small service in your account on the server (no sudo, no open ports). Sessions keep running there when this computer sleeps or disconnects — until one needs an approval or a sign-in, or the server stops. Hole sandbox or direct.'], ['ssh', 'SSH only', 'Nothing is installed. Sessions run directly in your account, without the Hole sandbox; Piper follows them over SSH while this computer is connected.']]) {
            choices.append(h('button', { type: 'button', class: 'sc-level' + (target.mode === mode ? ' on' : ''), role: 'radio', 'aria-checked': String(target.mode === mode), disabled: busy || !!original, onclick: () => { target.mode = mode; draw(); } }, h('span', { class: 'sc-radio' }), h('span', { class: 'sc-level-body' }, h('span', { class: 'server-mode-title' }, h('b', {}, title), mode === 'service' ? h('span', { class: 'server-recommended' }, 'Recommended') : null), h('span', { class: 'mut small' }, text))));
        }
        if (original)
            el.append(h('div', { class: 'st-field server-field' }, h('div', {}, h('label', {}, 'Runs there'), h('div', { class: 'mut small' }, target.mode === 'ssh' ? 'Direct sessions over SSH.' : 'Hole sandbox or direct, chosen per session.')), h('div', { class: 'server-locked' }, fi('lock'), h('span', {}, markBidi(target.mode === 'ssh' ? 'SSH only' : rootMismatch() ? `Piper service · runs in ${probe?.service_project_root ?? 'unknown'}` : 'Piper service')))));
        else
            el.append(choices);
        if (original && target.mode === 'service') {
            const files = h('input', { type: 'checkbox', id: 'server-env-files', role: 'switch', disabled: busy });
            files.checked = !!target.env_files;
            files.addEventListener('change', () => { target.env_files = files.checked || undefined; mark(); }); // undefined: as a server that never had it
            el.append(h('div', { class: 'st-field server-field' }, h('div', {}, h('label', { for: files.id }, 'Environment files of this computer'), h('div', { class: 'mut small' }, 'A Hole session you start there from this computer gets every variable from Settings › Sandbox › Environment files and the variables your Hole settings map from them, read again at each start. Piper on the server keeps them in memory for that start, not in a file; only a variable used in a mount path is stored as part of that path. Sessions an agent proposes there, the Quiet window queue starts or that start without this computer do not get them.')), h('label', { class: 'switch' }, files, h('span', { class: 'track', 'aria-hidden': 'true' }))));
        }
        el.append(h('p', { class: 'server-fixed mut small' }, original ? 'To use another host, folder or SSH only, add another server. This one keeps its sessions.' : 'Host, folder and this choice are fixed once the server is added. To change them later, add another server.'));
        if (probe && target.mode === 'ssh')
            el.append(h('h3', { class: 'server-group' }, 'On the server'), h('div', { class: 'server-capabilities small' }, ...['claude', 'codex', 'tmux'].map(key => h('span', { 'data-agent-capability': key, class: probe[key] ? '' : 'mut' }, fi(probe[key] ? 'check' : 'minus'), key === 'claude' ? 'Claude' : key === 'codex' ? 'Codex' : key))));
        const details = h('details', { class: 'server-more' }, h('summary', {}, 'Technical details', h('span', { class: 'mut small' }, original ? 'service and version' : 'SSH port, key and jump host come from ~/.ssh/config')), h('p', { class: 'mut small' }, 'SSH port, key and jump hosts come from ~/.ssh/config. Piper requires a verified host key and Python 3.10+. The service uses ~/.local/share/piper-server, ~/.piper-server, systemd --user piper-server.service and loopback port 17896. SSH-only requires tmux.'));
        el.append(details);
        if (!original)
            el.append(h('details', { class: 'server-more' }, h('summary', {}, "This computer's HTTP & database tools", h('span', { class: 'mut small' }, 'optional · off')), h('p', { class: 'mut small' }, 'Add and connect the server first to map its projects to this computer.')));
        if (original?.mode === 'service') {
            const mappings = providers.filter(p => p.environment === target.id && p.enabled);
            const remote = h('input', { value: providerRemote, placeholder: 'group/repo', 'aria-label': 'Project on ' + target.label, class: 'mono', disabled: busy || providerBusy });
            const local = h('input', { value: providerLocal, placeholder: 'group/repo', 'aria-label': 'Project on this computer', class: 'mono', disabled: busy || providerBusy });
            const update = async (mapping) => {
                if (busy || providerBusy)
                    return;
                providerBusy = true;
                providerError = '';
                draw();
                try {
                    await call('POST', '/api/environments/provider', { environment: target.id, ...mapping });
                    await read();
                    providerRemote = providerLocal = '';
                    deps.changed();
                }
                catch (e) {
                    providerError = e instanceof Error ? e.message : 'Could not update this mapping';
                    // The controller rotates/revokes the local grant before contacting the server.
                    // Read its authoritative state even if remote delivery failed; never replay the mutation.
                    try {
                        await read();
                        deps.changed();
                    }
                    catch { /* keep the error and last known mappings */ }
                }
                finally {
                    providerBusy = false;
                    draw();
                }
            };
            const add = button('Add mapping', () => void update({ remote_project: remote.value.trim(), local_project: local.value.trim(), enabled: true }), 'small server-provider-add');
            const inputs = () => {
                providerRemote = remote.value;
                providerLocal = local.value;
                add.disabled = busy || providerBusy || !providerRemote.trim() || !providerLocal.trim();
            };
            remote.addEventListener('input', inputs);
            local.addEventListener('input', inputs);
            inputs();
            const list = h('div', { class: 'server-provider-list' });
            if (mappings.length)
                list.append(h('div', { class: 'server-provider-head' }, h('span', {}, 'On ' + target.label), h('span', {}, 'On this computer')));
            else
                list.append(h('p', { class: 'mut small' }, 'No projects mapped yet.'));
            for (const p of mappings)
                list.append(h('div', { class: 'server-provider' }, h('span', { class: 'mono' }, p.remote_project), h('span', { class: 'mut', 'aria-hidden': 'true' }, '→'), h('span', { class: 'mono' }, p.local_project), button('Revoke', () => void update({ ...p, enabled: false }), 'small')));
            list.append(h('div', { class: 'server-provider server-provider-new' }, h('label', {}, h('span', { class: 'small mut server-provider-label' }, 'Project on ' + target.label), remote), h('span', { class: 'mut server-provider-arrow', 'aria-hidden': 'true' }, '→'), h('label', {}, h('span', { class: 'small mut server-provider-label' }, 'Project on this computer'), local), add));
            const fold = h('details', { class: 'server-more server-providers', open: providerOpen }, h('summary', {}, "This computer's HTTP & database tools", h('span', { class: 'mut small' }, mappings.length ? `optional · ${mappings.length} projects mapped` : 'optional · off')), h('p', { class: 'mut small' }, `Map one project on ${target.label} to one project on this computer. Sessions in that server project get all approved HTTP requests and databases of the local project. Credentials stay on this computer and your approval rules still apply. Applies to new sessions; unavailable while this computer is disconnected.`), list, providerError ? h('p', { class: 'bad small', role: 'alert' }, markBidi(providerError)) : null);
            fold.addEventListener('toggle', () => { providerOpen = fold.open; });
            el.append(fold);
        }
        if (original) {
            const remove = button('Remove server…', () => deps.modal('Remove server connection?', h('p', {}, 'Removes this connection from Piper. Agents, processes and files on the server are kept. Notebook tool mappings are revoked.'), h('div', { class: 'row' }, button('Cancel', deps.closeModal), button('Remove connection', () => { deps.closeModal(); void run(async () => { await call('POST', `/api/environments/${target.id}/remove`, {}); draft = original = null; await read(); deps.changed(); result = ''; }, 'Removing connection…'); }, 'danger'))), 'link small server-remove');
            remove.disabled = busy || providerBusy || running > 0;
            el.append(h('div', { class: 'server-remove-row' }, remove, running ? h('span', { class: 'mut small' }, `Stop or end its ${running} ${running === 1 ? 'session' : 'sessions'} first.`) : null));
        }
        const footer = h('div', { class: 'st-savebar' }, h('span', { class: 'st-sdot' }), h('span', { class: 'st-scount grow' }, original ? 'Unsaved changes' : 'New server'), button(original ? 'Discard' : 'Cancel', () => { draft = original ? { ...original } : null; if (!draft)
            original = null; draw(); }, 'ghost st-undo'), h('button', { class: 'primary st-save', disabled: busy || providerBusy, onclick: save }, original ? 'Save' : 'Add and connect', h('kbd', {}, '⌘S')));
        el.append(footer);
        mark();
    }
    function refresh() {
        for (const panel of setups.values())
            panel.refresh();
        const status = original ? hosts.get(original.id) : undefined;
        const available = status?.online ? status.snapshot?.agent_availability : undefined;
        if (!available)
            return;
        for (const key of ['claude', 'codex']) {
            const cap = el.querySelector(`[data-agent-capability="${key}"]`);
            if (cap) {
                cap.classList.toggle('mut', !available[key]);
                cap.replaceChildren(fi(available[key] ? 'check' : 'minus'), key === 'claude' ? 'Claude' : 'Codex');
            }
        }
    }
    return { el, dirty, refresh, count: () => servers.length, show() { if (!loaded)
            load();
        else
            draw(); }, discard() { draft = original ? { ...original } : null; }, save };
}
//# sourceMappingURL=environments.js.map