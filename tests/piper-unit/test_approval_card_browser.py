"""Compact approvals keep their facts and real decision controls reachable in the client."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import unittest
import uuid
from unittest import mock

import _env
import common
import evidence
import features
import piperd
import sessions
import settings


@unittest.skipUnless(os.environ.get('PIPER_BROWSER_TESTS') == '1' and shutil.which('agent-browser'),
                     'set PIPER_BROWSER_TESTS=1 for headless approval card checks')
class ApprovalCardBrowserTest(unittest.TestCase):
    def setUp(self):
        self.manager = _env.manager(self, background=True)
        self.addCleanup(_env.clear_sessions, self.manager)
        settings.update('interface', {'ui_font_size': '13'})
        self.manager.reload_policy()
        self.addCleanup(common.write_json, common.PROJECTS_FILE, common.read_json(common.PROJECTS_FILE, {"projects": {}}))
        root = _env.make_project('approval-layout', {'README.md': 'Synthetic approval fixture\n'})
        _env.register('acme/shop', root)
        self.session = sessions.Session(project='acme/shop', path=root, title='Release checks', state='ready')
        self.manager.sessions[self.session.id] = self.session
        self.session.save()
        # Inline-card checks require these modules regardless of a fresh install's preset.
        features.save({'composer': True, 'http': True, 'db': True}, onboarded=True)
        self.server = piperd.ThreadingHTTPServer(('127.0.0.1', 0), piperd.Handler)
        self.enterContext(mock.patch.object(piperd, 'MANAGER', self.manager))
        self.enterContext(mock.patch.object(piperd, 'PORT', self.server.server_port))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        # Give each test fresh resources so rapid starts never reuse a closing session/profile.
        self.browser = 'piper-card-' + uuid.uuid4().hex[:12]
        self.browser_env = dict(os.environ, AGENT_BROWSER_PROFILE=str(
            Path(os.environ['TEST_SANDBOX_WORK']) / self.browser))
        self.addCleanup(self.cli, 'close')
        self.answers = []
        self.threads = []
        self.addCleanup(self.finish_requests)
        self.cli('open', piperd.gui_url())
        self.ready('!!document.querySelector("#actbar")')

    def cli(self, *args):
        result = subprocess.run(['agent-browser', '--session', self.browser, '--json', *args],
                                capture_output=True, text=True, timeout=40, env=self.browser_env)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).replace(common.own_token('gui'), '[token]'))
        value = json.loads(result.stdout)
        self.assertTrue(value['success'], 'agent-browser action failed')
        return value.get('data', {}).get('result')

    def ready(self, expr):
        self.cli('wait', '--fn', expr)

    def shot(self, name):
        path = Path(os.environ['TEST_SANDBOX_WORK'], name + '.png')
        self.cli('screenshot', str(path))
        print('APPROVAL_PNG ' + name + ' ' + base64.b64encode(path.read_bytes()).decode(), flush=True)

    def finish_requests(self):
        for item in self.manager.pending_list():
            if item['session'] == self.session.id:
                self.manager.decide(item['id'], False)
        for thread in self.threads:
            thread.join(3)

    def ask(self, *, rows=None, state='ready', suffix='', kind='http_host', extra=None, summary=None, show=True, always='', timeout=180):
        previous = {item['id'] for item in self.manager.pending_list()}
        requests = [{'method': 'GET', 'url': 'https://example.com/' + path} for path in
                    ('health', 'assets/nativefiles.js', 'assets/references.js', 'api/ping')]
        if rows is None:
            rows = [row for _ in requests for row in (
                {'text': 'example.com', 'chips': ['UNKNOWN HOST']},
                {'text': 'GET · 0 B body · 0 declared headers'})]
        payload = {'project': 'acme/shop', 'file': 'http-client/smoke.http', 'env': '', 'hosts': ['example.com'],
                   'request_line': '\n'.join(r['method'] + ' ' + r['url'] for r in requests),
                   'requests': requests, '_force_approval': True,
                   'evidence': {'title': 'What it sends', 'state': state, 'checked_at': time.time(), 'rows': rows}}
        payload.update(extra or {})
        answer = {}
        thread = threading.Thread(target=lambda: self.answers.append((suffix, self.manager.ask(
            kind, self.session, summary or payload['request_line'], payload, timeout=timeout, result=answer, always=always))), daemon=True)
        thread.start()
        self.threads.append(thread)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            pending = [p for p in self.manager.pending_list() if p['session'] == self.session.id and p['id'] not in previous]
            if pending:
                item = pending[-1]
                if show:
                    self.ready('document.querySelector("#pending")?.dataset.ids.split(" ")[0].replace(/!$/, "")===%s' % json.dumps(item['id']))
                return item
            time.sleep(.02)
        self.fail('approval was not created')

    def geometry(self):
        return self.cli('eval', '''(()=>{
            const card=document.querySelector('#pending .pending'),pending=document.querySelector('#pending');
            const box=e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,width:r.width,height:r.height,bottom:r.bottom,right:r.right}};
            const controls=[...card.querySelectorAll('.pbtns button')].map(e=>{const r=e.getBoundingClientRect();
                return{text:e.textContent,visible:e.checkVisibility({checkOpacity:true})&&r.top>=0&&r.bottom<=innerHeight&&
                    e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
            return{card:box(card),pending:box(pending),main:box(document.querySelector('#main')),controls,
                screenWidth:innerWidth,screenHeight:innerHeight,bodyOverflow:document.documentElement.scrollWidth>innerWidth};
        })()''')

    def settled(self):
        # the card's entrance animation runs again when a rotation changes its layout
        self.ready('!document.querySelector("#pending .pending").getAnimations().length')

    def visible_toast(self, animation_duration=''):
        # A synthetic toast bypasses toast(); resize schedules the same layout callback.
        # Keep its real entrance animation and wait for visibility/geometry rather than just an inline style.
        self.cli('eval', '''(()=>{
            let box=document.getElementById('toasts');if(!box){box=document.createElement('div');box.id='toasts';document.body.append(box)}
            const note=document.createElement('div');note.className='toast';note.dataset.approvalCardFixture='1';
            note.style.animationDuration=%s;
            note.textContent='Synthetic notification remains above the approval';box.append(note);window.dispatchEvent(new Event('resize'));return true;
        })()''' % json.dumps(animation_duration))
        self.manager.bump()
        self.ready('!!document.querySelector("#toasts")?.style.getPropertyValue("--toast-inline-bottom")')
        self.ready('''(()=>{
            const t=document.querySelector('[data-approval-card-fixture]'),p=document.querySelector('#pending');
            return !t.getAnimations().length&&t.checkVisibility({checkOpacity:true})&&
                t.getBoundingClientRect().bottom<=p.getBoundingClientRect().top-7.5;
        })()''')
        self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))

    def clear_toast(self):
        self.cli('eval', 'document.querySelectorAll("[data-approval-card-fixture]").forEach(e=>e.remove());true')

    def test_project_build_card_shows_checkout_and_scope_before_approval(self):
        self.cli('set', 'viewport', '1280', '900')
        path = '/workspace/projects/acme/shop/.worktrees/build-check/web'
        build = {'text': 'next build --turbopack', 'chips': ['BUILD']}
        scenarios = [
            ('npm', 'npm run build', False, [
                {'text': 'node prepare.js', 'chips': ['PREBUILD']}, build,
                {'text': 'node verify.js', 'chips': ['POSTBUILD']},
                {'text': '3 GiB', 'chips': ['BUILD MEMORY LIMIT']},
            ]),
            ('pnpm', 'corepack pnpm@11.9.0 run build', True, [
                build, {'text': '6 GiB', 'chips': ['BUILD MEMORY LIMIT']},
                {'text': 'https://packages.example.com/npm/', 'chips': ['USES PROVIDER TOKEN']},
                {'text': 'https://mirror.example.com/npm/', 'chips': ['NO PROVIDER TOKEN']},
            ]),
        ]
        for variant, command, credential, rows in scenarios:
            with self.subTest(variant=variant):
                extra = {'command': command, 'cwd': path, 'reason': 'Verify Turbopack', 'private_registry': credential,
                         'evidence': {'title': 'Build scope', 'state': 'ready', 'checked_at': time.time(), 'rows': rows}}
                self.ask(kind='project_build', extra=extra, summary='Build the project in an isolated container', suffix=variant)
                content = self.cli('eval', 'document.querySelector("#pending").innerText')
                self.assertIn(path, content)
                self.assertIn(command, content)
                self.assertIn('local loopback only', content)
                if credential:
                    self.assertIn('registry credentials only for downloads', content)
                for row in rows:
                    self.assertIn(row['text'], content)
                    self.assertIn(row['chips'][0], content)
                self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
                self.shot('project-build-card-' + variant)
                if variant == 'pnpm':
                    self.cli('set', 'viewport', '390', '844')
                    self.assertIn('6 GiB', self.cli('eval', 'document.querySelector("#pending").innerText'))
                    self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
                    self.shot('project-build-card-pnpm-mobile')
                self.cli('click', '#pending .pbtns button:first-child')
                self.threads[-1].join(3)
        self.assertEqual(self.answers, [('npm', False), ('pnpm', False)])

    def test_remote_delegation_uses_one_card_with_the_full_manifest(self):
        summary = ("Delegate on Example server (server-alias)\nProject: acme/shop\nBranch: main\n"
                   "Agent: codex (hole)\nOutput: out\n\nTask:\nAnalyze the checkout\n\n"
                   "Worktree changes:\nWrite src/example.txt\n\nAttachments:\nnotes.txt")
        self.ask(kind='delegate_session', summary=summary, suffix='delegation',
                 rows=[{'text': 'acme/shop · main · codex (hole)'}, {'text': '1 write · 1 attachment'}],
                 extra={'_approval_reason': {'label': 'Approve this remote delegation once', 'rule': None}})
        for width, height in ((1440, 900), (390, 844)):
            self.cli('set', 'viewport', str(width), str(height))
            if not self.cli('eval', 'document.querySelector("#pending .pdetails").open'):
                self.cli('click', '#pending .pdetails summary')
            self.assertTrue(self.cli('eval', '''(()=>{
                const details=document.querySelector('#pending .pdetails');
                return details.open && ['server-alias','Analyze the checkout','src/example.txt','notes.txt']
                    .every(value=>details.innerText.includes(value));
            })()'''))
            controls = self.geometry()['controls']
            self.assertEqual(len(controls), 2)
            self.assertTrue(all(c['visible'] for c in controls))
            self.shot('approval-delegation-%d' % width)
        self.cli('click', '#pending .pbtns button.primary')
        self.ready('!document.querySelector("#pending")')
        self.threads[-1].join(3)
        self.assertIn(('delegation', True), self.answers)

    def test_production_read_has_only_one_shot_decisions(self):
        self.manager.policy.update(ask=[], security_scoped=False, security_strict=False)
        menus = []
        for width, height, sql, allow in ((1440, 1000, 'SELECT 1', True), (390, 844, 'SELECT 2', False)):
            self.cli('set', 'viewport', str(width), str(height))
            self.ask(kind='db_read_prod', summary='Production read\n' + sql, suffix=sql, extra={
                'cls': 'prod', 'connection': 'acme/shop/prod', 'sql': sql, '_force_approval': False,
                'evidence': {'title': 'What it reads', 'state': 'ready', 'rows': []}})
            self.assertIn(sql, self.cli('eval', 'document.querySelector("#pending").textContent'))
            self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
            menus.append(self.cli('eval', '!!document.querySelector("#pending .pcaret")'))
            self.shot('prod-read-%s' % width)
            if allow:
                self.cli('find', 'role', 'button', 'click', '--name', 'Allow on PROD', '--exact')
            else:
                self.cli('click', '#pending .pbtns > button:first-child')
            self.ready('!document.querySelector("#pending .pending")')
        for thread in self.threads:
            thread.join(3)
        self.assertEqual(self.answers, [('SELECT 1', True), ('SELECT 2', False)])
        self.assertEqual(menus, [False, False])

    def test_required_approval_help_matches_the_available_decisions(self):
        # The production read card above has no session option. The four locked
        # controls correspond to the required approvals in the Security schema.
        self.cli('set', 'viewport', '1440', '1000')
        self.cli('click', '#actbar [aria-label="Settings"]')
        self.ready('!!document.querySelector(\'nav.st-side button[data-nav="security"]\')?.checkVisibility()')
        self.cli('click', '[data-nav="security"]')
        for area, required in (('db', {'ask.db_read_prod', 'ask.db_write_prod'}),
                               ('http', {'ask.http_prod', 'ask.http_host'})):
            button = '[data-area="%s"] > .sc-area button' % area
            self.ready('!!document.querySelector(%s)' % json.dumps(button))
            self.cli('eval', '''(() => {
                const button = document.querySelector(%s);
                if (button.getAttribute("aria-expanded") !== "true") button.click();
            })()''' % json.dumps(button))
            self.ready('!!document.querySelector("[data-area=%s] [data-sec] input:disabled")' % area)
            self.cli('eval', 'document.querySelector("[data-area=%s] [data-sec] input:disabled")'
                     '.closest("[data-sec]").scrollIntoView({block:"center"});true' % area)
            hints = self.cli('eval', '''Object.fromEntries([...document.querySelectorAll(
                "[data-area=%s] [data-sec] input:disabled")].map(input => {
                    const row = input.closest("[data-sec]");
                    return [row.dataset.sec, row.querySelector(".st-help").innerText];
                }))''' % area)
            self.shot('required-approval-' + area)
            self.assertEqual(set(hints), required)
            for key, hint in hints.items():
                with self.subTest(key=key):
                    self.assertNotIn('for one session', hint)
                    if key == 'ask.db_read_prod':
                        self.assertIn('each production database read', hint.lower())
                    else:
                        self.assertIn('cannot be disabled globally', hint)

    def test_production_metadata_card_shows_exact_target_before_approval(self):
        connection = {
            'cls': 'prod', 'name': 'acme/shop/prod',
            'project': self.session.project, 'engine': 'mysql', 'reach': 'stack',
            'database': 'shop', 'user': 'reader',
        }
        meta = self.enterContext(mock.patch.object(self.manager, '_db_meta_tool', return_value={}))
        self.enterContext(mock.patch.object(self.manager, '_db_session_defs', return_value=[connection]))
        snapshots = []
        for width, height in ((1440, 1000), (390, 844)):
            self.cli('set', 'viewport', str(width), str(height))
            args = {'connection': connection['name'], 'schema': 'fulfillment', 'name': 'ORDER_ITEMS'}
            thread = threading.Thread(target=self.manager.db_tool, args=(self.session, 'db_describe', args), daemon=True)
            thread.start()
            self.threads.append(thread)
            self.ready('!!document.querySelector("#pending .pending")')
            self.assertEqual(meta.call_count, len(snapshots))
            self.shot('prod-metadata-%s' % width)
            snapshots.append(self.cli('eval', 'document.querySelector("#pending .pbody").innerText'))
            self.assertFalse(self.cli('eval', '!!document.querySelector("#pending .pcaret")'))
            self.assertFalse(self.cli('eval', '!!document.querySelector("#pending .pevidence")'))
            self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
            self.cli('find', 'role', 'button', 'click', '--name', 'Allow on PROD', '--exact')
            self.ready('!document.querySelector("#pending .pending")')
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(meta.call_count, 2)
        for shown in snapshots:
            self.assertIn('Describe ORDER_ITEMS', shown)
            self.assertIn('Schema: fulfillment', shown)
            self.assertIn(connection['name'], shown)
            self.assertIn('Allow covers this request only.', shown)
            self.assertIn('Does not read table rows.', shown)
            self.assertNotIn('metadata: db_describe', shown)

    def test_follow_up_cards_show_decision_facts_with_details_closed(self):
        paths = (('POST', 'status'), ('GET', 'items'), ('GET', 'discounts'), ('GET', 'documents'), ('GET', 'events'))
        requests = '\n'.join(method + ' https://example.com/api/orders/' + part for method, part in paths)
        http_evidence = evidence.box('What it sends', [row for method, _ in paths for row in (
            {'text': 'example.com', 'chips': ['UNKNOWN HOST']},
            {'text': method + ' · 0 B body · 0 declared headers'},
        )])
        unavailable = evidence.unavailable('no collector for this action')
        changes = ['Tightening settings pass the preflight: false → true', 'Unfiltered network: false → true']
        examples = (
            ('db_unmask', {
                'cls': 'prod', 'connection': 'acme/shop/prod', 'evidence': unavailable,
                'sql': 'SELECT email FROM ORDERS WHERE id = ?',
                'db_read': {'action': 'unmask', 'target': 'Unmask query result\nConnection: acme/shop/prod\nSchema: "fulfillment"',
                            'scope': 'Allow covers this query result and its later pages.'},
            }, 'Allow unmasked values on acme/shop/prod.\n⚠ Unmasked production data goes to the model provider.',
             ('SELECT email FROM ORDERS WHERE id = ?', 'Schema: "fulfillment"', 'this query result and its later pages.', 'model provider.')),
            ('http_host', {
                'cls': 'prod', 'env': 'prod', 'request_line': requests, 'request_count': 5,
                'response_bodies': True, 'evidence': http_evidence,
            }, 'HTTP requests on PROD\n⚠ 1 of them change data (POST)\n' + requests + '\nResponse bodies to the agent: YES',
             ('5 requests', 'https://example.com/api/orders/events', 'Response bodies to the agent: YES',
              '⚠ 1 of them change data (POST)')),
            ('settings_change', {
                'section': 'sandbox', 'weakens': True, 'setting_changes': changes, 'evidence': unavailable,
            }, 'Change Settings\n' + '\n'.join(changes) + '\n⚠ Sessions will run without the outbound network filter',
             tuple(changes)),
        )
        recorded = []
        for width, height in ((1440, 1000), (390, 844)):
            self.cli('set', 'viewport', str(width), str(height))
            for kind, payload, summary, expected in examples:
                self.ask(kind=kind, extra=payload, summary=summary)
                self.assertFalse(self.cli('eval', 'document.querySelector("#pending .pdetails").open'))
                self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
                self.shot('decision-facts-%s-%s' % (kind, width))
                recorded.append((kind, width, expected, self.cli('eval', 'document.querySelector("#pending .pbody").innerText')))
                self.cli('click', '#pending .pbtns button:first-child')
                self.ready('!document.querySelector("#pending .pending")')
        for kind, width, expected, shown in recorded:
            with self.subTest(kind=kind, width=width):
                for value in expected:
                    self.assertIn(value, shown)
                if kind == 'http_host':
                    self.assertLess(shown.index('change data (POST)'), shown.index('1. POST'))

    def test_phone_card_is_a_sheet_with_pinned_buttons_allow_options_and_paging(self):
        # Claude board A: at phone width with the mobile stylesheet the card is a bottom sheet, Deny / Allow pinned at
        # its foot; Allow ▾ opens its ways to allow as a sheet (S5), and ‹ 1 of N › pages through the waiting cards.
        self.enterContext(mock.patch.object(piperd, 'PUBLIC', (*piperd.PUBLIC, 'mobile.css')))
        self.cli('set', 'viewport', '390', '844')
        self.cli('eval', '''(async()=>{const link=document.createElement('link');link.rel='stylesheet';link.href='/piper/mobile.css';
          await new Promise((resolve,reject)=>{link.onload=resolve;link.onerror=reject;document.head.append(link)});
          const {installMobileViewport}=await import('/piper/dist/mobileui.js');installMobileViewport();return true})()''')
        self.ready('document.body.classList.contains("phone-shell")')
        first = self.ask(always='Allow these hosts for this project')
        self.ask(suffix='second', show=False)
        self.ready('!!document.querySelector("#pending .ppager")')
        sheet = self.cli('eval', '''(()=>{const p=document.querySelector('#pending'),r=p.getBoundingClientRect(),b=p.querySelector('.pbtns').getBoundingClientRect();
          return {box:[r.left,r.width,r.bottom],buttons:[Math.round(b.bottom),b.height>=60],page:p.querySelector('.ppager-n').textContent,
            small:[...p.querySelectorAll('.pbtns button, .ppager button')].filter(x=>x.getBoundingClientRect().height<44).length,
            kbd:[...p.querySelectorAll('.pbtns kbd')].filter(k=>k.checkVisibility()).length}})()''')
        self.assertEqual(sheet['box'], [0, 390, 844])
        self.assertEqual(sheet['buttons'], [844, True])
        self.assertRegex(sheet['page'], r'^[12] of 2$')
        self.assertEqual((sheet['small'], sheet['kbd']), (0, 0))
        self.shot('phone-approval-sheet')
        # paging shows the other card, and back
        before = self.cli('eval', 'document.querySelector("#pending").dataset.ids.split(" ")[0]')
        self.cli('eval', 'document.querySelector("#pending .ppager button[aria-label=\'next card\']").click();true')
        self.ready('document.querySelector("#pending").dataset.ids.split(" ")[0]!==%s' % json.dumps(before))
        self.cli('eval', 'document.querySelector("#pending .ppager button[aria-label=\'previous card\']").click();true')
        self.ready('document.querySelector("#pending").dataset.ids.split(" ")[0]===%s' % json.dumps(before))
        if before.rstrip('!') != first['id']:
            self.cli('eval', 'document.querySelector("#pending .ppager button[aria-label=\'next card\']").click();true')
            self.ready('document.querySelector("#pending").dataset.ids.split(" ")[0].replace(/!$/,"")===%s' % json.dumps(first['id']))
        # Allow ▾: a sheet, not a popover menu; Cancel decides nothing
        self.cli('eval', 'document.querySelector("#pending .pcaret").click();true')
        self.ready('!!document.querySelector(".sheet .sheet-row")')
        rows = self.cli('eval', '[...document.querySelectorAll(".sheet .sheet-label")].map(x=>x.textContent)')
        self.assertEqual(rows[0], 'Allow once')
        self.assertIn('Allow these hosts for this project', rows)
        self.assertFalse(self.cli('eval', '!!document.querySelector(".pe-allow-menu")'))
        self.shot('phone-approval-allow-sheet')
        self.cli('eval', 'document.querySelector(".sheet .sheet-cancel").click();true')
        self.ready('!document.querySelector(".sheet")')
        self.assertEqual(len([p for p in self.manager.pending_list() if p['session'] == self.session.id]), 2)
        # a row decides: Allow once answers this card only
        self.cli('eval', 'document.querySelector("#pending .pcaret").click();true')
        self.ready('!!document.querySelector(".sheet .sheet-row")')
        self.cli('eval', '[...document.querySelectorAll(".sheet .sheet-row")].find(b=>b.textContent.includes("Allow once")).click();true')
        self.ready('!document.querySelector("#pending .ppager") && !!document.querySelector("#pending .pending")')
        self.assertNotIn(first['id'], [p['id'] for p in self.manager.pending_list()])

        # sessions.py surfaces a terminal permission prompt separately from approval cards.
        other = sessions.Session(project=self.session.project, path=self.session.path,
                                 title='Second project', state='attention', detail='permission')
        self.manager.sessions[other.id] = other
        other.save()
        self.manager.bump()
        self.ready('document.querySelector("#pending .ppager-n")?.textContent==="1 of 2"')
        request = self.cli('eval', 'document.querySelector("#pending").dataset.request')
        self.cli('click', '#pending [aria-label="next card"]')
        self.assertEqual(self.cli('eval', 'document.querySelector("#pending").dataset.request'), 's:' + other.id)
        self.shot('phone-permission-question')
        self.cli('click', '#pending [aria-label="previous card"]')
        self.assertEqual(self.cli('eval', 'document.querySelector("#pending").dataset.request'), request)

    def test_phone_card_stays_tappable_after_rotation_in_a_session_and_over_the_agent(self):
        # Rotating to landscape and back: in a session the card is a sheet again; over the Agent, which makes the covered
        # detail inert at phone width, the card was drawn on top but every tap went through it to the Agent.
        self.enterContext(mock.patch.object(piperd, 'PUBLIC', (*piperd.PUBLIC, 'mobile.css')))
        self.cli('set', 'viewport', '390', '844')
        self.cli('eval', '''(async()=>{const link=document.createElement('link');link.rel='stylesheet';link.href='/piper/mobile.css';
          await new Promise((resolve,reject)=>{link.onload=resolve;link.onerror=reject;document.head.append(link)});
          const {installMobileViewport}=await import('/piper/dist/mobileui.js');installMobileViewport();return true})()''')
        self.ready('document.body.classList.contains("phone-detail")')

        def tappable(where):
            self.settled()
            g = self.geometry()
            self.assertEqual(len(g['controls']), 2, where)
            self.assertTrue(all(c['visible'] for c in g['controls']), (where, g))
            return g

        def rotate(where):
            tappable(where)
            self.cli('set', 'viewport', '844', '390')
            self.ready('!document.body.classList.contains("phone-shell")')
            tappable(where + ' landscape')
            self.cli('set', 'viewport', '390', '844')
            self.ready('document.body.classList.contains("phone-shell")')
            g = tappable(where + ' back in portrait')
            self.assertEqual([g['pending']['x'], g['pending']['width'], g['pending']['bottom']], [0, 390, 844], where)

        self.ask(suffix='session')
        rotate('session')
        self.cli('click', '#pending .pbtns > button:first-child')
        self.ready('!document.querySelector("#pending")')

        # the Agent opened beside the session in landscape covers it once the phone is upright again
        self.cli('set', 'viewport', '844', '390')
        self.ready('!document.body.classList.contains("phone-shell")')
        self.cli('click', '#actbar [aria-label="Agent"]')
        self.ready('document.querySelector("#drawer").checkVisibility()')
        self.ask(suffix='agent')
        self.cli('set', 'viewport', '390', '844')
        self.ready('document.querySelector("#main").inert && document.body.classList.contains("phone-shell")')
        rotate('agent')
        self.assertTrue(self.cli('eval', 'document.querySelector("#main").inert'), 'the covered detail stays out of reach')
        # focus on the card survives its move between the two places
        self.cli('eval', 'document.querySelector("#pending .pending").focus();true')
        self.cli('set', 'viewport', '844', '390')
        self.ready('!document.querySelector("#main").inert')
        self.assertTrue(self.cli('eval', 'document.querySelector("#main > #pending .pending")===document.activeElement'))
        self.cli('set', 'viewport', '390', '844')
        self.ready('document.querySelector("#main").inert')
        self.assertTrue(self.cli('eval', 'document.querySelector("#app > #pending .pending")===document.activeElement'))
        self.settled()
        self.shot('phone-approval-over-agent-rotated')
        self.cli('click', '#pending .pbtns > button:first-child')
        self.ready('!document.querySelector("#pending")')

        # the Agent tab opened from the Sessions list, where the detail is not displayed at all
        self.cli('click', '#actbar .ab-tab[aria-label=Sessions]')
        self.ready('document.querySelector("#queue").checkVisibility() && !document.querySelector("#main").inert')
        self.cli('click', '#actbar .ab-tab[aria-label=Agent]')
        self.ready('document.querySelector("#main").inert')
        self.ask(suffix='tab')
        tappable('agent tab')
        self.cli('click', '#pending .pbtns > button:first-child')
        self.ready('!document.querySelector("#pending")')
        for thread in self.threads:
            thread.join(3)
        self.assertEqual(self.answers, [('session', False), ('agent', False), ('tab', False)])

    def test_narrow_window_card_over_the_agent_keeps_off_the_rail(self):
        self.cli('set', 'viewport', '1024', '800')
        self.cli('click', '#actbar [aria-label="Agent"]')
        self.ready('document.querySelector("#drawer").checkVisibility()')
        self.ask(suffix='narrow')
        for width in (640, 390):
            self.cli('set', 'viewport', str(width), '800')
            self.ready('document.querySelector("#main").inert && innerWidth===%d' % width)
            self.settled()
            g = self.geometry()
            self.assertTrue(all(c['visible'] for c in g['controls']), (width, g))
            rail = self.cli('eval', 'document.querySelector("#drawer").getBoundingClientRect().left')
            self.assertGreaterEqual(g['pending']['x'], rail, (width, g))
            self.shot('narrow-approval-over-agent-%d' % width)

    def test_mobile_overview_keeps_long_approval_actions_below_facts(self):
        self.cli('set', 'viewport', '390', '844')
        self.ask(extra={'cls': 'prod', 'danger': True, '_force_approval': False}, always='Allow these hosts for this project', show=False)
        self.cli('click', '#actbar [aria-label="Overview"]')
        self.ready('document.querySelector("#queue .qi.confirm")?.checkVisibility()')
        self.shot('mobile-overview-390')
        for width in (320, 390, 430, 1024):
            self.cli('set', 'viewport', str(width), '844')
            layout = self.cli('eval', "(()=>{\n              const row=document.querySelector('#queue .qi.confirm'), title=row.querySelector('.qi-title'),\n                sub=row.querySelector('.qi-sub'), ops=row.querySelector('.qi-ops');\n              const r=row.getBoundingClientRect(),t=title.getBoundingClientRect(),o=ops.getBoundingClientRect();\n              return {text:title.textContent,visible:row.checkVisibility(),height:r.height,titleBottom:t.bottom,opsTop:o.top,\n                overflow:row.scrollWidth>row.clientWidth,\n                controls:[...ops.querySelectorAll('button')].map(b=>{const q=b.getBoundingClientRect();\n                  return q.left>=r.left&&q.right<=r.right&&q.bottom<=r.bottom&&q.top>=t.bottom})};\n            })()")
            self.assertTrue(layout['text'])
            self.assertTrue(layout['visible'])
            self.assertGreater(layout['height'], 0)
            self.assertGreaterEqual(layout['opsTop'], layout['titleBottom'], layout)
            self.assertFalse(layout['overflow'], layout)
            self.assertTrue(all(layout['controls']), layout)
        self.cli('set', 'viewport', '390', '844')
        self.shot('mobile-overview-long-approval')

    def test_push_card_scans_the_requested_branch_and_deny_sends_nothing(self):
        from test_workbench97 import git
        root = os.path.realpath(self.session.path)
        git(root, 'init', '-qb', 'main')
        git(root, 'config', 'user.name', 'Test')
        git(root, 'config', 'user.email', 'test@example.com')
        git(root, 'add', 'README.md')
        git(root, 'commit', '-qm', 'initial')
        git(root, 'remote', 'add', 'origin', 'https://example.com/acme/shop.git')
        git(root, 'update-ref', 'refs/remotes/origin/topic', 'HEAD')
        Path(root, 'README.md').write_text('17 units\n')
        git(root, 'add', 'README.md')
        future = git(root, 'commit-tree', git(root, 'write-tree').strip(), '-p', 'HEAD', '-m', 'Adjust units').strip()
        git(root, 'branch', 'future', future)
        self.manager.repo_top(root, record='start')
        self.enterContext(mock.patch.dict(self.manager.policy, ask=['git_push'], security_scoped=True))
        send = self.enterContext(mock.patch.object(sessions.gitops, 'session_push'))
        results = []

        def request():
            try:
                self.manager._git_run(self.session, root, lambda _: False,
                                      ['push', 'origin', 'future:refs/heads/topic'], card=True)
            except ValueError as exc:
                results.append(str(exc))
        thread = threading.Thread(target=request, daemon=True)
        self.threads.append(thread)
        thread.start()
        self.ready('document.querySelector("#pending")?.innerText.includes("Adjust units")')
        shown = self.cli('eval', 'document.querySelector("#pending").innerText')
        self.assertIn('topic', shown)
        self.assertIn(future[:7], shown)
        self.assertNotIn('No outgoing file changes', shown)
        item, = self.manager.pending_list()
        self.assertNotIn('_push_inputs', item['payload'])
        self.assertNotIn('_push_top', item['payload'])
        self.assertIn('+17 units', item['payload']['evidence']['diff'])
        self.shot('approved-source-before-deny')
        self.cli('click', '#pending .pbtns > button:first-child')
        thread.join(3)
        self.assertTrue(results and 'declined' in results[0], results)
        send.assert_not_called()

    def test_git_guard_explains_approvals_off_and_links_to_the_actual_rule(self):
        import guard
        from test_gitrun_exposed import build, HIDDEN

        root = build('approval-reason-' + self.browser)
        self.manager.repo_top(root, record='start')
        self.session.path, self.session.excludes = root, [HIDDEN]
        self.session.coverage = [guard.coverage(root, [HIDDEN], {'candidates': []})]
        self.session.save()
        _env.register('acme/shop', root)
        features.save({'composer': True})
        self.manager.bump()
        self.cli('reload')
        self.cli('set', 'viewport', '1440', '1000')
        self.cli('click', '.qm[data-sid="%s"]' % self.session.id)
        self.cli('press', 'Meta+e' if self.cli('eval', '/Mac/i.test(navigator.platform)') else 'Alt+e')
        self.ready('!document.querySelector(".composer").classList.contains("hidden")')
        self.cli('fill', '.composer textarea', 'Keep this draft while reviewing requests')
        self.cli('mouse', 'move', '380', '10')
        self.enterContext(mock.patch.dict(self.manager.policy, ask=[], danger_cards=False,
                                          security_scoped=False, git_mode='hole'))
        os.rename(os.path.join(root, 'config'), os.path.join(root, 'cfgx'))
        results = []

        def request():
            try:
                self.manager.tool(self.session, 'git_run', {'args': ['show', 'HEAD', '--', 'src/a.txt']})
            except ValueError as error:
                results.append(str(error))
        thread = threading.Thread(target=request, daemon=True)
        self.threads.append(thread)
        thread.start()
        self.ready('document.querySelector("#pending .pwhy")?.textContent.includes("always on")')
        pending = [p for p in self.manager.pending_list() if p['session'] == self.session.id][0]
        self.assertIsNone(pending['why']['rule'])
        for width, height in ((1440, 1000), (390, 800)):
            self.cli('set', 'viewport', str(width), str(height))
            self.assertEqual(self.cli('eval', 'document.querySelectorAll("#pending .pwhy a").length'), 0)
            text = self.cli('eval', 'document.querySelector("#pending").textContent')
            self.assertIn('Security or Git approvals are off', text)
            self.assertIn('Sandbox-hidden path moved', text)
            self.assertNotIn('Full git on the host', text)
            self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
            self.shot('approval-reason-mandatory-%s-%s' % (width, height))
        self.cli('click', '#pending .pbtns > button:first-child')
        self.ready('!document.querySelector("#pending")')
        thread.join(3)
        self.assertTrue(results and 'declined' in results[0], results)
        self.assertEqual(self.cli('eval', 'document.querySelector(".composer textarea").value'),
                         'Keep this draft while reviewing requests')

        self.manager.policy['danger_cards'] = True
        hidden_item = self.ask(kind='git_run', summary='git add config/secrets', extra={
            'danger': True, 'args': ['add', 'config/secrets'],
            'evidence': {'title': 'What it changes', 'state': 'ready', 'rows': []}})
        self.assertEqual(hidden_item['why']['rule'], 'hidden_files', hidden_item['why'])
        self.ready('document.querySelector("#pending .pwhy a")?.textContent.includes("Hidden files protection")')
        self.assertIn('separate from Git approvals', self.cli('eval', 'document.querySelector("#pending").textContent'))
        self.shot('approval-reason-hidden-390-800')
        self.cli('set', 'viewport', '1440', '1000')
        self.cli('click', '#pending .pwhy a')
        self.ready('!!document.querySelector("[data-sec=hidden_files]")')
        self.assertTrue(self.cli('eval', 'document.querySelector("[data-sec=hidden_files]").checkVisibility({checkOpacity:true})'))
        self.shot('approval-reason-settings-target')

    def test_a_card_nobody_answered_stays_and_its_late_allow_covers_one_repeated_call(self):
        # Log audit 2026-11-11: an unanswered card vanished after 10-13 min. It stays, says why, offers no
        # standing grant, and Allow lets exactly the repeated call through once.
        self.cli('click', '.qm[data-sid="%s"]' % self.session.id)
        sql = "UPDATE customer SET name = 'Changed' WHERE id = 1"
        payload = {'project': 'acme/shop', 'connection': 'acme/shop/test', 'cls': 'test',
                   'evidence': {'title': 'What it changes', 'state': 'ready', 'checked_at': 1.0,
                                'rows': [{'text': '1 of 2 rows change', 'chips': ['TEST']}]}}
        call = lambda: self.manager.ask('db_write_test', self.session, sql, dict(payload), timeout=0, late=True)  # noqa: E731
        self.enterContext(mock.patch.dict(self.manager.policy, ask=['db_write_test'], security_scoped=False))
        self.assertFalse(call())                                   # the tool gave up waiting
        self.ready('document.querySelector("#pending .pwhy")?.textContent.includes("stopped waiting")')
        card, = [p for p in self.manager.pending_list() if p['session'] == self.session.id]
        self.assertTrue(card['late'])
        for width, height in ((1440, 1000), (390, 800)):
            self.cli('set', 'viewport', str(width), str(height))
            text = self.cli('eval', 'document.querySelector("#pending").textContent')
            self.assertIn('next identical call through once', text)
            self.assertEqual(self.cli('eval', 'document.querySelectorAll("#pending .pcaret, #pending .pwhy a").length'), 0)
            controls = self.geometry()['controls']
            self.assertEqual(len(controls), 2, controls)           # Deny and Allow, nothing broader
            self.assertTrue(all(c['visible'] for c in controls), controls)
            self.assertFalse(self.geometry()['bodyOverflow'])
            self.shot('approval-late-%s-%s' % (width, height))
        self.cli('eval', '[...document.querySelectorAll("#pending .pbtns button")].find(b=>/^Allow/.test(b.textContent.trim())).click()')
        self.ready('!document.querySelector("#pending .pending")')
        self.assertEqual([p for p in self.manager.pending_list() if p['session'] == self.session.id], [])
        self.assertTrue(call())                                    # the repeated identical call: no card
        self.assertFalse(call())                                   # once
        self.ready('document.querySelector("#pending .pwhy")?.textContent.includes("stopped waiting")')

    def test_floating_card_does_not_reserve_a_cut_off_workspace_strip(self):
        self.cli('set', 'viewport', '1440', '1000')
        self.cli('click', '.qm[data-sid="%s"]' % self.session.id)
        self.cli('press', 'Meta+e' if self.cli('eval', '/Mac/i.test(navigator.platform)') else 'Alt+e')
        self.ready('!document.querySelector(".composer").classList.contains("hidden")')
        self.cli('fill', '.composer textarea', 'Keep this draft while reviewing requests')
        self.cli('mouse', 'move', '600', '100')
        before = self.cli('eval', 'document.querySelector("#main > .body").getBoundingClientRect().height')
        requests = [{'method': 'GET', 'url': 'https://example.com/' + p} for p in ('health', 'assets/client.js')]
        summary = '\n'.join(r['method'] + ' ' + r['url'] for r in requests)
        rows = [row for _ in requests for row in ({'text': 'example.com', 'chips': ['UNKNOWN HOST']},
                                                  {'text': 'GET · 0 B body · 0 declared headers'})]
        self.ask(rows=rows, summary=summary, extra={'requests': requests, 'request_line': summary},
                 always='Allow fixture requests')
        self.cli('wait', '--fn', 'document.querySelector("#pending").getBoundingClientRect().bottom<=document.querySelector(".composer").getBoundingClientRect().top-7.5')
        self.assertAlmostEqual(before, self.cli('eval', 'document.querySelector("#main > .body").getBoundingClientRect().height'), delta=1,
                               msg='approval must float without carving a strip out of the terminal workspace')
        self.shot('approval-design-desktop')
        self.cli('set', 'viewport', '390', '800')
        self.shot('approval-design-narrow')
        self.cli('click', '#pending .pbtns > button:first-child')
        self.ready('!document.querySelector("#pending")')
        self.cli('set', 'viewport', '1440', '1000')
        self.ask(rows=[{'text': 'Request fact %s' % i} for i in range(60)])
        self.ready('!!document.querySelector("#pending .pbtns button")')
        self.shot('approval-floating-regression')
        after = self.cli('eval', 'document.querySelector("#main > .body").getBoundingClientRect().height')
        self.assertAlmostEqual(before, after, delta=1,
                               msg='approval must float without carving a strip out of the terminal workspace')
        for width, height in ((1440, 1000), (390, 800), (390, 568), (320, 568)):
            with self.subTest(width=width, height=height):
                if width < 500:
                    settings.update('interface', {'ui_font_size': '16'})
                    self.manager.reload_policy()
                    self.manager.bump()
                    self.ready('getComputedStyle(document.body).fontSize==="16px"')
                self.cli('set', 'viewport', str(width), str(height))
                self.ready('document.querySelector("#pending").getBoundingClientRect().bottom<=document.querySelector(".composer").getBoundingClientRect().top-7.5')
                metrics = self.cli('eval', """(()=>{
                    const card=document.querySelector('#pending .pending'),scroll=card.querySelector('.pscroll');
                    const head=card.querySelector('.phead'),footer=card.querySelector('.pbtns');
                    const controls=[head,...footer.querySelectorAll('button'),document.querySelector('.composer button.primary')];
                    const hit=e=>{const r=e.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight&&
                        e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
                    const first=head.getBoundingClientRect().top,last=footer.getBoundingClientRect().bottom;
                    scroll.scrollTop=scroll.scrollHeight;
                    return{controls:controls.map(hit),scrolls:scroll.scrollHeight>scroll.clientHeight,
                        belowHeader:head.getBoundingClientRect().top>=document.querySelector('#main').firstElementChild.getBoundingClientRect().bottom,
                        overflow:document.documentElement.scrollWidth>innerWidth,
                        fixed:head.getBoundingClientRect().top===first&&footer.getBoundingClientRect().bottom===last,
                        draft:document.querySelector('.composer textarea').value};
                })()""")
                self.assertTrue(all(metrics['controls']), metrics)
                self.assertTrue(metrics['scrolls'], metrics)
                self.assertTrue(metrics['fixed'], metrics)
                self.assertTrue(metrics['belowHeader'], metrics)
                self.assertFalse(metrics['overflow'], metrics)
                self.assertEqual(metrics['draft'], 'Keep this draft while reviewing requests')
                self.shot('approval-floating-composer-%s-%s' % (width, height))
        self.cli('click', '#pending .pbtns > button:first-child')
        self.ready('!document.querySelector("#pending")')
        self.assertEqual(self.cli('eval', 'document.querySelector(".composer textarea").value'),
                         'Keep this draft while reviewing requests')

    def test_toast_enter_animation_keeps_approval_controls_reachable(self):
        self.cli('set', 'viewport', '1920', '900')
        self.ask()
        # A longer entrance deterministically exposes checks made before the animation settles.
        self.visible_toast(animation_duration='3s')
        self.shot('approval-toast-settled')

    def test_http_facts_and_decision_controls_remain_compact_at_default_and_large_font(self):
        item = self.ask()
        self.cli('set', 'viewport', '1920', '900')
        self.ready('!!document.querySelector("#pending .pbtns button")')
        self.visible_toast()
        wide = self.geometry()
        self.shot('approval-http-wide')
        print('APPROVAL_GEOMETRY wide ' + json.dumps(wide), flush=True)
        self.assertLess(wide['card']['width'], wide['main']['width'] * .9,
                        'an approval must not stretch across the whole wide workspace')
        self.assertTrue(all(c['visible'] for c in wide['controls']), wide)
        self.clear_toast()
        self.cli('set', 'viewport', '1024', '800')
        self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
        self.shot('approval-http-desktop-1024')
        text = self.cli('eval', 'document.querySelector("#pending .pending").textContent')
        for value in ('UNKNOWN HOST', 'example.com', 'GET', '0 B body', '0 declared headers', 'Asks because'):
            self.assertIn(value, text)
        settings.update('interface', {'ui_font_size': '16'})
        self.manager.reload_policy()
        self.cli('reload')
        self.cli('set', 'viewport', '390', '800')
        self.ready('!!document.querySelector("#pending .pbtns button")')
        self.ready('getComputedStyle(document.body).fontSize==="16px"')
        self.visible_toast()
        narrow = self.geometry()
        self.shot('approval-http-narrow-large-font')
        print('APPROVAL_GEOMETRY narrow ' + json.dumps(narrow), flush=True)
        self.assertFalse(narrow['bodyOverflow'], narrow)
        self.assertGreaterEqual(narrow['card']['x'], 0, narrow)
        self.assertLessEqual(narrow['card']['right'], 390, narrow)
        self.assertTrue(all(c['visible'] for c in narrow['controls']), narrow)
        self.clear_toast()
        self.cli('focus', '#actbar [aria-label="Overview"]')
        self.assertTrue(self.cli('eval', '!document.activeElement.closest("#pending")'))
        self.cli('press', 'y')
        self.assertTrue(any(p['id'] == item['id'] for p in self.manager.pending_list()), 'terminal/body y cannot approve')
        self.cli('focus', '#pending .pending')
        self.cli('press', 'y')
        self.assertTrue(any(p['id'] == item['id'] for p in self.manager.pending_list()), 'dangerous cards require a deliberate click')
        self.cli('press', 'n')
        self.ready('!document.querySelector("#pending .pending")')
        self.threads[-1].join(3)
        self.assertEqual(self.answers, [('', False)])

    def test_shared_container_keeps_git_diff_db_preview_and_nonready_facts_reachable(self):
        settings.update('interface', {'ui_font_size': '16'})
        self.manager.reload_policy()
        self.manager.bump()
        self.ready('getComputedStyle(document.body).fontSize==="16px"')
        self.cli('set', 'viewport', '390', '800')
        cases = (
            ('git_run', {'args': ['diff', '--cached'], 'evidence': {
                'title': 'What it changes', 'state': 'ready', 'rows': [{'text': 'Branch main · staged changes'}],
                'diff': '+' + 'long-unbroken-fixture-' * 100 + '\n' + '\n'.join('+changed line %s' % i for i in range(40)),
                'inline_diff': True}}, 'Staged changes', ('Branch main', 'changed line 39')),
            ('db_write_test', {'card': {'type': 'db_write', 'cls': 'test', 'project': 'acme/shop',
                'connection': 'fixture', 'lead': 'Write test rows', 'sql': "UPDATE ledger SET note = '" + 'x' * 500 + "'",
                'preview': '3 rows', 'preview_ok': True, 'warnings': ['NO WHERE · all rows'],
                'reason': 'Synthetic approval layout check'}, 'evidence': {
                'title': 'What it changes', 'state': 'ready', 'rows': [{'text': 'fixture', 'chips': ['TEST']}],
                'preview': {'columns': ['wide_column_' + str(i) for i in range(12)],
                            'rows': [[{'v': 'before', 'to': 'after'} for _ in range(12)]]}}},
                'Update test database', ('NO WHERE', 'Synthetic approval layout check', 'before', 'after')),
            ('http_host', {'evidence': {'title': 'What it sends', 'state': 'checking', 'rows': []}},
                'Checking request', ('checking',)),
            ('http_host', {'evidence': {'title': 'What it sends', 'state': 'unavailable',
                'rows': [{'text': 'Could not check: earlier host history unavailable'},
                         {'text': 'Secret variables: apiKey'},
                         {'text': 'Could not check: scripts can change the request, body and headers'}]}},
                'Uncertain request', ('earlier host history unavailable', 'apiKey', 'scripts can change')),
            ('http_host', {'evidence': {'title': 'What it sends', 'state': 'error',
                'rows': [{'text': 'Could not check: fixture collector failed'}]}},
                'Unavailable request facts', ('fixture collector failed',)),
        )
        for kind, extra, summary, expected in cases:
            with self.subTest(kind=kind, summary=summary):
                self.ask(kind=kind, extra=extra, summary=summary, suffix=summary)
                bounds = self.geometry()
                self.assertFalse(bounds['bodyOverflow'], bounds)
                self.assertTrue(all(c['visible'] for c in bounds['controls']), bounds)
                self.assertLessEqual(bounds['pending']['right'], 390, bounds)
                text = self.cli('eval', 'document.querySelector("#pending .pending").textContent')
                for value in expected:
                    self.assertIn(value, text)
                self.cli('eval', '(()=>{const p=document.querySelector("#pending .pscroll");p.scrollTop=p.scrollHeight;return true;})()')
                self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
                self.shot('approval-common-' + kind + '-' + extra['evidence']['state'])
                self.cli('click', '#pending .pbtns > button:first-child')
                self.ready('!document.querySelector("#pending .pending")')
        self.assertTrue(all(answer is False for _, answer in self.answers))

    def test_disappearing_request_never_passes_keys_to_another_card(self):
        self.cli('set', 'viewport', '1440', '960')
        for surface, key in [('card', 'n'), ('queue', 'y')]:
            with self.subTest(surface=surface):
                first = self.ask(kind='edit_file', extra={'path': 'a.txt'}, suffix='first')
                second = self.ask(kind='edit_file', extra={'path': 'b.txt'}, suffix='second', show=False)
                try:
                    self.ready('!!document.querySelector("#pending .pmore")')
                    if surface == 'queue':
                        self.cli('press', 'Meta+Shift+l' if self.cli('eval', 'navigator.platform.includes("Mac")') else 'Control+Shift+l')
                        selector = '.qi[data-key="a:p:' + first['id'] + '"]'
                    else:
                        selector = '#pending .pending'
                    self.ready('!!document.querySelector(%s)?.offsetWidth' % json.dumps(selector))
                    self.cli('focus', selector)
                    self.ready('document.activeElement===document.querySelector(%s)' % json.dumps(selector))
                    self.manager.decide(first['id'], False)
                    self.ready('document.querySelector("#pending")?.dataset.ids.split(" ")[0]===%s'
                               % json.dumps(second['id']))
                    self.cli('press', key)
                    self.cli('wait', '350')
                    self.assertEqual([p['id'] for p in self.manager.pending_list()], [second['id']])
                    self.cli('focus', '#pending .pending')
                    self.cli('press', 'y')
                    self.ready('!document.querySelector("#pending .pending")')
                    self.assertIn(('second', True), self.answers)
                finally:
                    self.finish_requests()
                    self.ready('!document.querySelector("#pending .pending")')

    def test_expired_focused_request_cannot_authorize_its_successor(self):
        first = self.ask(kind='edit_file', extra={'path': 'a.txt'}, suffix='expired', timeout=5)
        second = self.ask(kind='edit_file', extra={'path': 'b.txt'}, suffix='next', show=False)
        self.ready('!!document.querySelector("#pending .pmore")')
        self.cli('focus', '#pending .pending')
        self.assertEqual(self.cli('eval', 'document.activeElement.parentElement.dataset.request'), first['id'])
        self.ready('document.querySelector("#pending").dataset.request===%s' % json.dumps(second['id']))
        self.cli('press', 'y')
        self.cli('wait', '350')
        self.assertEqual([p['id'] for p in self.manager.pending_list()], [second['id']])
        self.assertIn(('expired', False), self.answers)

    def test_opening_a_queue_request_overrides_the_prior_card_cycle(self):
        self.cli('set', 'viewport', '1440', '960')
        first = self.ask(kind='edit_file', extra={'path': 'a.txt'}, suffix='first')
        second = self.ask(kind='edit_file', extra={'path': 'b.txt'}, suffix='second', show=False)
        self.ready('!!document.querySelector("#pending .pmore")')
        self.cli('click', '#pending .pmore')
        self.ready('document.querySelector("#pending").dataset.request===%s' % json.dumps(second['id']))
        modifier = 'Meta' if self.cli('eval', 'navigator.platform.includes("Mac")') else 'Control'
        self.cli('press', modifier + '+Shift+l')
        selector = '.qi[data-key="a:p:' + first['id'] + '"]'
        self.ready('!!document.querySelector(%s)?.offsetWidth' % json.dumps(selector))
        self.cli('click', selector + ' .qi-title')
        self.cli('wait', '300')
        self.cli('press', modifier + '+j')
        self.cli('press', 'y')
        self.cli('wait', '350')
        self.assertEqual([p['id'] for p in self.manager.pending_list()], [second['id']])
        self.assertIn(('first', True), self.answers)

    def test_feed_button_never_restores_a_different_cards_shortcuts(self):
        # Exercise the full Feed component, including the nested buttons in its tab order.
        self.cli('eval', """(async()=>{
          const {createFeed,feedApi}=await import('/piper/dist/feed.js');
          window.decisions=[];
          window.cards=['first','second'].map(id=>({
            key:'p:'+id,title:id,level:'confirm',since:1,body:'',subject:{kind:'session',key:'test',label:'test'},
            actions:[{op:'decide',args:{id,ok:true},label:'Allow'}]}));
          feedApi.feed=async()=>({data:{on:true,actions:cards,events:[]}});
          window.panel=createFeed({shown:()=>true,decide:async id=>decisions.push(id),title:()=>''});
          document.body.replaceChildren(panel.el);
          panel.reload();
          return true;
        })()""")
        self.ready('document.querySelectorAll(".feed-card").length===2')
        self.cli('focus', '.feed-card[data-key="p:second"]')
        self.cli('press', 'Shift+Tab')
        self.ready('document.activeElement.closest(".feed-card")?.dataset.key==="p:first"')
        self.cli('eval', 'cards.shift();panel.reload();true')
        self.ready('document.querySelectorAll(".feed-card").length===1')
        self.cli('press', 'y')
        self.assertEqual(self.cli('eval', 'decisions'), [])
        self.cli('focus', '.feed-card')
        self.cli('press', 'y')
        self.assertEqual(self.cli('eval', 'decisions'), ['second'])

    def test_runtime_code_preserves_entry_and_import_digests_only(self):
        import hashlib
        entry, dep = [hashlib.sha256(body).hexdigest() for body in (b'entry', b'import')]
        card = self.ask(kind='http_runtime_code', extra={
            'entry': {'file': 'main.js', 'sha256': entry},
            'deps': [{'file': 'lib.js', 'sha256': dep}], 'preview': entry}, show=False)
        self.assertEqual(card['payload']['entry']['sha256'], entry)
        self.assertEqual(card['payload']['deps'][0]['sha256'], dep)
        self.assertNotIn(entry, card['payload']['preview'])

    def test_runtime_file_card_shows_only_its_exact_digest(self):
        import hashlib
        fingerprints = [hashlib.sha256(body).hexdigest() for body in (b'first', b'second')]
        for i, digest in enumerate(fingerprints):
            card = self.ask(kind='http_runtime_file', extra={'file': 'body.json', 'sha256': digest,
                            'bytes': 5+i, 'preview': fingerprints[1-i]}, show=i == 0)
            self.assertEqual(card['payload']['sha256'], digest)
            self.assertIn(digest, card['summary'])   # Queue / Feed use the summary for the same decision
            self.assertNotIn(fingerprints[1-i], card['payload']['preview'])
        self.ready('!!document.querySelector("#pending .pmore")')
        for i, digest in enumerate(fingerprints):
            self.assertIn(digest, self.cli('eval', 'document.querySelector("#pending .pfact").textContent'))
            if not i:
                self.cli('click', '#pending .pmore')

    def test_more_cards_evidence_refresh_and_actual_allow_payload_keep_the_same_buttons(self):
        self.cli('set', 'viewport', '1024', '800')
        first = self.ask(suffix='denied')
        second = self.ask(kind='git_commit', summary='Commit on branch main (1 file)\nCommit fixture change',
                          rows=[{'text': 'One staged fixture file'}], suffix='allowed', show=False,
                          always='Allow fixture commits')
        self.ready('!!document.querySelector("#pending .pmore")')
        self.cli('click', '#pending .pmore')
        self.ready('document.querySelector("#pending")?.dataset.ids.split(" ")[0]===%s' % json.dumps(second['id']))
        self.cli('click', '#pending .pmore')
        self.ready('document.querySelector("#pending")?.dataset.ids.split(" ")[0]===%s' % json.dumps(first['id'] + '!'))
        self.cli('eval', '''(()=>{
            window.approvalAllow=document.querySelector('#pending .pbtns button.danger');
            window.approvalDecisions=[];const fetch=window.fetch.bind(window);
            window.fetch=(url,opts)=>{if(String(url).includes('/api/pending/'))approvalDecisions.push(JSON.parse(opts.body));return fetch(url,opts)};
            return true;
        })()''')
        with self.manager.lock:
            self.manager.pending[first['id']]['payload']['evidence']['rows'].append({'text': 'Late collector fact'})
        self.manager.bump()
        self.ready('document.querySelector("#pending .pevidence").textContent.includes("Late collector fact")')
        self.assertTrue(self.cli('eval', 'approvalAllow===document.querySelector("#pending .pbtns button.danger")'))
        self.visible_toast()
        self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
        self.shot('approval-more-cards-and-toast')
        self.clear_toast()
        self.cli('click', '#pending .pbtns > button:first-child')
        self.ready('document.querySelector("#pending")?.dataset.ids.split(" ")[0]===%s' % json.dumps(second['id']))
        settings.update('interface', {'ui_font_size': '16'})
        self.manager.reload_policy()
        self.manager.bump()
        self.ready('getComputedStyle(document.body).fontSize==="16px"')
        self.cli('set', 'viewport', '390', '800')
        self.cli('click', '#pending .pcaret')
        self.ready('!!document.querySelector(".pe-allow-menu")')
        self.assertTrue(self.cli('eval', '(()=>{const r=document.querySelector(".pe-allow-menu").getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight})()'))
        self.shot('approval-allow-menu-narrow')
        self.cli('press', 'Escape')
        self.assertTrue(self.cli('eval', '!!document.activeElement.closest("#pending .pending")'))
        self.assertTrue(all(c['visible'] for c in self.geometry()['controls']))
        self.cli('click', '#pending .psplit > button:first-child')
        self.ready('!document.querySelector("#pending .pending")')
        for thread in self.threads:
            thread.join(3)
        self.assertEqual(dict(self.answers), {'denied': False, 'allowed': True})
        self.assertEqual(self.cli('eval', 'approvalDecisions'), [{'approve': False}, {'approve': True}])
