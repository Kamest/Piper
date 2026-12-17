import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

class Element extends EventTarget {
  constructor(tag) { super(); this.tagName = tag; this.children = []; }
  setAttribute(key, value) { if (key === 'value') this.value = value; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  getClientRects() { return []; }
  get textContent() { return this.children.map(n => n.textContent).join(''); }
  focus() {}
  querySelector(selector) { return descendants(this).find(n => selector.startsWith('.') ? n.className?.split(' ').includes(selector.slice(1)) : n.tagName === selector) ?? null; }
}
const descendants = node => node.children.flatMap(child => child instanceof Element ? [child, ...descendants(child)] : []);
globalThis.document = Object.assign(new EventTarget(), { createElement: tag => new Element(tag), createTextNode: text => ({ textContent: text }) });
globalThis.window = { clearTimeout, setTimeout, localStorage: { getItem: () => 'fixture', setItem() {}, removeItem() {} } };
globalThis.CustomEvent ??= class extends Event {};
const { createServerSettings } = await import('../../piper/web/dist/environments.js');
const { hosts } = await import('../../piper/web/dist/environment.js');
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

test('Claude Pen R3 exposes Recommended as a separate service badge', async () => {
  globalThis.fetch = async () => new Response('{"environments":[],"providers":[]}');
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  settings.show(); await tick();
  descendants(settings.el).find(n => n.tagName === 'button' && n.textContent === 'Add server').dispatchEvent(new Event('click'));
  const badge = descendants(settings.el).find(n => n.tagName === 'span' && n.textContent === 'Recommended');
  assert.ok(badge, 'R3 requires a separate Recommended badge beside Piper service');
  assert.ok(descendants(settings.el).some(n => n.tagName === 'span' && n.textContent.includes('no sudo, no open ports')),
    'the badge must not replace the service explanation');
});

test('Servers initial load failure exposes retry and recovers without losing the page', async () => {
  let calls = 0, recover;
  globalThis.fetch = async () => {
    calls++;
    if (calls === 1) return new Response('{"error":"Server list unavailable"}', { status: 503 });
    return new Promise(resolve => { recover = () => resolve(new Response('{"environments":[],"providers":[]}')); });
  };
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  settings.show();
  await tick();
  assert.match(settings.el.textContent, /Server list unavailable/);
  assert.doesNotMatch(settings.el.textContent, /Loading servers/);
  const retry = settings.el.children.find(n => n.tagName === 'button');
  assert.equal(retry.textContent, 'Try again');
  retry.dispatchEvent(new Event('click'));
  settings.show(); // repeated navigation cannot duplicate an in-flight request
  assert.equal(calls, 2);
  assert.match(settings.el.textContent, /Loading servers/);
  recover();
  await tick();
  assert.match(settings.el.textContent, /No servers yet/);
  assert.equal(settings.dirty(), false);
});

test('removing a server releases its setup visibility listener and retained panel', async () => {
  const host = { id: 'lifecycle', label: 'Build', host: 'build.example.com', project_path: '/srv/projects', mode: 'service' };
  let present = true, modal = [];
  const listeners = new Set();
  const add = document.addEventListener, remove = document.removeEventListener;
  document.addEventListener = function(type, callback, options) {
    if (type === 'visibilitychange') listeners.add(callback);
    return add.call(this, type, callback, options);
  };
  document.removeEventListener = function(type, callback, options) {
    if (type === 'visibilitychange') listeners.delete(callback);
    return remove.call(this, type, callback, options);
  };
  globalThis.fetch = async path => {
    if (path.endsWith('/remove')) { present = false; return new Response('{}'); }
    if (path.endsWith('/setup')) return new Response(JSON.stringify({ environment: host.id, status: 'done', updated: 1, projects: [], steps: [] }));
    return new Response(JSON.stringify({ environments: present ? [host] : [], providers: [] }));
  };
  try {
    const settings = createServerSettings({ changed() {}, toast() {}, modal(_title, ...nodes) { modal = nodes; }, closeModal() {} });
    settings.show(); await tick();
    assert.equal(listeners.size, 1);
    settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
    descendants(settings.el).find(n => n.tagName === 'button' && n.textContent === 'Remove server…').dispatchEvent(new Event('click'));
    modal.flatMap(node => [node, ...descendants(node)]).find(n => n.tagName === 'button' && n.textContent === 'Remove connection').dispatchEvent(new Event('click'));
    await tick();
    assert.equal(settings.count(), 0);
    assert.match(settings.el.textContent, /No servers yet/);
    assert.equal(listeners.size, 0, 'a removed server must not stay reachable from document');
  } finally {
    for (const listener of listeners) remove.call(document, 'visibilitychange', listener);
    document.addEventListener = add; document.removeEventListener = remove;
  }
});

test('A15-02 existing editor cannot turn a removed server into an Add', async () => {
  const host = { id: 'build', label: 'Development', host: 'build.example', project_path: '/srv/projects', mode: 'service' };
  const posts = [];
  globalThis.fetch = async (path, init) => {
    if (init.method === 'POST') {
      posts.push([path, JSON.parse(init.body)]);
      return new Response('{"error":"This server connection was removed. Reopen Servers before saving."}', { status: 400 });
    }
    return new Response(JSON.stringify({ environments: [host], providers: [] }));
  };
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  settings.show(); await tick();
  settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
  const label = descendants(settings.el).find(n => n.tagName === 'input' && n.value === 'Development');
  label.value = 'Unfinished name'; label.dispatchEvent(new Event('input'));
  settings.el.querySelector('.st-save').dispatchEvent(new Event('click'));
  await tick();
  assert.equal(posts.length, 1, 'a rejected Save must not connect or install');
  assert.equal(posts[0][0], '/api/environments');
  assert.equal(posts[0][1].existing, true);
  assert.equal(settings.dirty(), true);
  assert.ok(descendants(settings.el).some(n => n.tagName === 'input' && n.value === 'Unfinished name'));
  assert.match(settings.el.textContent, /was removed/);
});

test('service servers replace the installer and capabilities with setup; SSH-only keeps its UI', async () => {
  const service = { id: 'build', label: 'Build box', host: 'build.example.com', project_path: '/srv/projects', mode: 'service' };
  const ssh = { ...service, id: 'ssh', mode: 'ssh' };
  const requests = [];
  globalThis.fetch = async (path, init) => {
    requests.push([init.method, path]);
    if (path.endsWith('/setup')) return new Response(JSON.stringify({ environment: 'build', status: 'idle', phase: 'requested', updated: null, projects: [], steps: [] }));
    if (path.endsWith('/probe')) return new Response(JSON.stringify({ platform: 'linux', service_installed: false, service_running: false, systemd: true, claude: true }));
    return new Response(JSON.stringify({ environments: [service, ssh], providers: [] }));
  };
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  const click = text => descendants(settings.el).find(n => n.tagName === 'button' && n.textContent === text).dispatchEvent(new Event('click'));
  settings.show(); await tick(); settings.el.querySelector('.server-row').dispatchEvent(new Event('click')); await tick();
  click('Test again'); await tick();
  assert.ok(settings.el.querySelector('.server-setup'));
  assert.equal(settings.el.querySelector('.server-install'), null);
  assert.equal(settings.el.querySelector('.server-capabilities'), null);
  assert.match(settings.el.textContent, /Set up server/);
  assert.match(settings.el.textContent, /build.example.com · Piper service · linux/);
  click('Servers');
  descendants(settings.el).find(n => n.className === 'server-row' && n.textContent.includes('SSH only')).dispatchEvent(new Event('click'));
  click('Test again'); await tick();
  assert.equal(settings.el.querySelector('.server-setup'), null);
  assert.ok(settings.el.querySelector('.server-capabilities'));
  assert.ok(!requests.some(([, path]) => path === '/api/environments/ssh/setup' || path.endsWith('/install')));
});

test('a failed remote revoke refreshes the already revoked local grant without replay', async () => {
  const host = { id: 'build', label: 'Build', host: 'build.example', project_path: '/srv/projects', mode: 'service' };
  let providers = [{ environment: 'build', remote_project: 'repo', local_project: 'repo', enabled: true }];
  const requests = [];
  globalThis.fetch = async (path, init) => {
    requests.push([init.method, path]);
    if (init.method === 'POST') {
      providers = []; // controller revokes locally before SSH delivery
      return new Response('{"error":"Server unavailable"}', { status: 502 });
    }
    return new Response(JSON.stringify({ environments: [host], providers }));
  };
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  settings.show(); await tick();
  settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
  descendants(settings.el).find(n => n.tagName === 'button' && n.textContent === 'Revoke').dispatchEvent(new Event('click'));
  await tick();
  assert.match(settings.el.textContent, /Server unavailable/);
  assert.match(settings.el.textContent, /No projects mapped yet/);
  assert.ok(!descendants(settings.el).some(n => n.textContent === 'Revoke'));
  assert.equal(requests.filter(([method]) => method === 'POST').length, 1);
  assert.equal(requests.filter(([method, path]) => method === 'GET' && path === '/api/environments').length, 2);
  assert.equal(settings.dirty(), false);
});

test('a server with active sessions keeps the Pen removal guard and explains how to proceed', async () => {
  const host = { id: 'busy', label: 'Build box', host: 'build.example', project_path: '/srv/projects', mode: 'service' };
  hosts.set(host.id, { host, online: true, snapshot: { sessions: [{ state: 'working', hidden: false }] } });
  globalThis.fetch = async () => new Response(JSON.stringify({ environments: [host], providers: [] }));
  try {
    const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
    settings.show(); await tick();
    settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
    assert.equal(descendants(settings.el).find(n => n.textContent === 'Remove server…').disabled, true);
    assert.match(settings.el.textContent, /Stop or end its 1 session first/);
    assert.match(settings.el.textContent, /Fixed — 1 session runs here/);
  } finally { hosts.delete(host.id); }
});

test('a failed SSH host-key check exposes the authored terminal instruction and explicit retry', async () => {
  const host={ id:'build',label:'Build box',host:'build.example',project_path:'/srv/projects',mode:'service' };
  let checks=0;
  globalThis.fetch=async (path,init)=>{
    if(init.method==='POST'){checks++;return new Response('{"error":"Host key verification failed."}',{status:502});}
    return new Response(JSON.stringify({environments:[host],providers:[]}));
  };
  const settings=createServerSettings({changed(){},toast(){},modal(){},closeModal(){}});
  settings.show();await tick();settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
  descendants(settings.el).find(n=>n.tagName==='button'&&n.textContent==='Test again').dispatchEvent(new Event('click'));await tick();
  assert.match(settings.el.textContent,/Can't connect over SSH/);
  assert.match(settings.el.textContent,/Connect once from a terminal on this computer/);
  assert.match(settings.el.textContent,/ssh build.example/);
  assert.ok(descendants(settings.el).some(n=>n.tagName==='button'&&n.textContent==='Try again'));
  assert.equal(checks,1,'no automatic retry of a rejected host key');
});

test('service root mismatch remains visible and connecting never changes the server', async () => {
  const host = { id: 'build', label: 'Build box', host: 'build.example.com', project_path: '/srv/projects', mode: 'service' };
  const posts = [];
  globalThis.fetch = async (path, init) => {
    if (init.method === 'POST') {
      posts.push(path);
      return new Response(JSON.stringify({ service_installed: true, service_running: true, project_root_matches: false, requested_project_root: '/srv/projects', service_project_root: '/old/projects', systemd: true }));
    }
    return new Response(JSON.stringify({ environments: [host], providers: [] }));
  };
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  settings.show(); await tick(); settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
  descendants(settings.el).find(n => n.tagName === 'button' && n.textContent === 'Test again').dispatchEvent(new Event('click')); await tick();
  assert.match(settings.el.textContent, /runs in another projects folder/);
  assert.match(settings.el.textContent, /runs in \/old\/projects/);
  assert.deepEqual(posts, ['/api/environments/build/probe']);
  assert.ok(settings.el.querySelector('.server-setup'));
  assert.equal(settings.el.querySelector('.server-install'), null);
});

test('the switch for environment files is off until saved, per service server', async () => {
  let host = { id: 'build', label: 'Build', host: 'build.example.com', project_path: '/srv/projects', mode: 'service' };
  const posts = [];
  globalThis.fetch = async (path, init) => {
    if (path.endsWith('/setup')) return new Response(JSON.stringify({ environment: 'build', status: 'done', updated: 1, projects: [], steps: [] }));
    if (path === '/api/environments' && init.method === 'POST') {
      const { existing, ...saved } = JSON.parse(init.body);
      posts.push(saved); host = saved;
      return new Response(JSON.stringify(saved));
    }
    return new Response(JSON.stringify({ environments: [host], providers: [] }));
  };
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  settings.show(); await tick();
  settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
  const toggle = on => {
    const input = settings.el.querySelector('.switch').children[0];
    assert.equal(!!input.checked, !on);
    input.checked = on; input.dispatchEvent(new Event('change'));
  };
  toggle(true); assert.equal(settings.dirty(), true);
  toggle(false); assert.equal(settings.dirty(), false, 'back to the saved state: nothing to save');
  toggle(true);
  settings.el.querySelector('.st-save').dispatchEvent(new Event('click')); await tick(); await tick();
  assert.equal(posts[0].env_files, true);
  toggle(false);
  settings.el.querySelector('.st-save').dispatchEvent(new Event('click')); await tick(); await tick();
  assert.ok(!posts[1].env_files);
});

test('an SSH-only server has no switch for environment files', async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({ environments: [{ id: 'plain', label: 'Plain', host: 'plain.example.com', project_path: '/srv', mode: 'ssh' }], providers: [] }));
  const settings = createServerSettings({ changed() {}, toast() {}, modal() {}, closeModal() {} });
  settings.show(); await tick();
  settings.el.querySelector('.server-row').dispatchEvent(new Event('click'));
  assert.equal(settings.el.querySelector('.switch'), null);
});
