"""piperd HTTP + WebSocket gates, served over socketpairs (no port is bound)."""
import base64
import io
import json
import os
import re
import socket
import struct
import threading
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import piperd
import ptyhost
import wsproto

PORT = int(os.environ["PIPER_PORT"])
HOST = "127.0.0.1:%d" % PORT


class FakeManager:
    def __init__(self):
        self.pending = {}
        self.created = []
        self.polled = 0

    def gui_polled(self):
        self.polled += 1

    def list(self):
        return [{"id": "s1", "kind": "project", "state": "ready"}]

    def pending_list(self, include_providers=False):
        return []

    def pending_gone_list(self, include_providers=False):   # F17 (9.63): the "cancelled - nothing was sent" rows
        return []

    def inbox_summary(self):
        return {"v": 1, "status": "no-token", "new": 0, "total": 0, "needs": 0}

    def prod_summary(self):
        return {"v": 1, "status": "idle", "new": 0, "on": False}

    def feed_summary(self):
        return {"on": False}

    def queue_summary(self):
        return {"actions": []}

    def start_opts_default(self):
        return []

    rebuild: dict = {}

    def image_rebuild(self):
        return dict(self.rebuild)

    notice = None

    def interrupted_notice(self):   # 9.141
        return self.notice

    def set_image_rebuild(self, on):
        self.rebuild = {"at": 1.0} if on else {}
        self.created.append(("image-rebuild", on))
        return {"image_rebuild": self.image_rebuild()}

    def prod(self):
        return {"status": "idle", "report": None}

    def prod_run_now(self, mode):
        if mode != "check":
            raise ValueError("mode must be check or suggest")
        self.created.append(("prod-run", mode))
        return {"session": "p1", "mode": mode}

    def get(self, sid):
        if sid != "s1":
            raise KeyError(sid)
        return object()

    def create(self, project, task, title, origin, opts=None, agent="claude", image_rebuild=False, runtime=None):
        if project == "nope":
            raise KeyError("unknown project")
        self.created.append((project, task, origin) + ((opts,) if opts else ()) + ((agent,) if agent != "claude" else ())
                            + (("image_rebuild",) if image_rebuild else ()))

        class S:
            def to_json(self):
                return {"id": "new"}
        return S()

    def gitlab_host(self):
        return "gitlab.example"

    def git_status(self, sid):
        self.get(sid)
        return {"branch": "main", "files": []}

    def git_diff(self, sid, file, untracked):
        return "diff for %s untracked=%s" % (file, untracked)

    def git_commit(self, sid, message, files, reviewed=None, amend=False):
        self.created.append(("commit", message, tuple(files)))
        return {"commit": "abc feat", "hooks_disabled": False}

    def fs(self, key, op, args):
        import projectfs
        if key != "team-x/app":
            raise KeyError("unknown project %r" % key)
        if args.get("path") == "secret":
            raise projectfs.FsError("hidden")
        if args.get("path") == "big.log":
            raise projectfs.TooLarge("big.log is larger than 2 MiB - not opened")
        if args.get("path") == "a.png":
            raise projectfs.Binary("a.png looks binary - not opened as text")
        self.created.append(("fs", key, op, args.get("path")))
        return {"op": op}

    def issues(self, key, search, state, gl):
        import gitlab
        raise gitlab.GitLabError(503, "no GitLab token")

    def issue(self, key, iid, gl):
        return {"iid": iid}

    def conversation(self, sid, *, before=0):
        self.get(sid)
        return {"turns": [], "usage": None}

    def search_conversations(self, q):
        if len(q) < 2:
            raise ValueError("short")
        return []

    def board(self):
        return [{"id": "s1", "last": "", "changed": 0}]

    def audit_log(self, sid, limit):
        return [{"event": "x", "session": sid, "limit": limit}]

    def send(self, sid, text):
        self.get(sid)
        if not text:
            raise ValueError("empty")
        self.created.append(("send", sid, text))
        return True

    def retry(self, sid):
        self.get(sid)

    stop = approve = forget = retry

    def allow_domain(self, sid, domain):
        if domain == "gitlab.com":
            raise ValueError("served by piperd only")
        return {"domain": domain, "written": True}

    def drop(self, sid, ctype, data, name=""):
        if name:
            return "/home/.claude/piper-drop/" + name
        if not ctype.startswith("image/"):
            raise ValueError("needs its name")
        return "/home/.claude/piper-drop/x.png"

    # ---- 9.7 (workbench.py)
    def _visible(self, key, path):
        import projectfs
        if key != "team-x/app":
            raise KeyError(key)
        if path.startswith("secret"):
            raise projectfs.FsError("hidden")

    def fs_marks(self, key, path):
        self._visible(key, path)
        return {"path": path, "added": [[1, 2]], "changed": [], "deleted": [], "untracked": False}

    def fs_symbols(self, key, name, q):
        self._visible(key, "")
        if not name and not q:
            raise ValueError("name or q")
        return {"symbols": [{"name": name or q}], "truncated": False, "indexed": 1}

    def fs_raw(self, key, path):
        self._visible(key, path)
        if not path.endswith((".png", ".svg")):
            raise ValueError("not an image")
        return ("image/svg+xml" if path.endswith(".svg") else "image/png"), b"\x89PNG" + b"\0" * 2000

    def fs_write(self, key, path, text, sha):
        self._visible(key, path)
        if sha != "ok":
            raise ValueError("changed since you opened it")
        self.created.append(("write", path, len(text)))
        return {"sha": "new", "total_lines": text.count("\n")}

    # / L8 / L9
    def fs_create(self, key, path, kind, text):
        self._visible(key, path)
        if path == "exists":
            raise ValueError("exists already exists")
        self.created.append(("create", path, kind, text))
        return {"path": path, "sha": "s"} if kind == "file" else {"path": path}

    def fs_scratch(self, key, ext):
        if ext != "sql":
            raise ValueError("unknown scratch type %r" % ext)
        self.created.append(("scratch", ext))
        return {"path": "development/scratch/scratch.sql", "sha": "s"}

    def fs_rename(self, key, src, dst):
        self._visible(key, src)
        self._visible(key, dst)
        self.created.append(("rename", src, dst))
        return {"from": src, "to": dst}

    def fs_delete(self, key, path):
        self._visible(key, path)
        self.created.append(("delete", path))
        return {"trash": "20261006-120000-0123abcd"}

    def fs_restore(self, key, trash):
        self._visible(key, "a")
        if trash != "20261006-120000-0123abcd":
            import projectfs
            raise projectfs.FsError("unknown trash entry")
        return {"path": "a"}

    def turn_file_history(self, sid, path):
        self.get(sid)
        self._visible("team-x/app", path)
        return {"turns": [{"index": 0, "add": 1, "del": 0}], "diff_path": path}

    def git_file_diff(self, key, path):
        self._visible(key, path)
        return "diff --git a/%s b/%s\n" % (path, path)

    def git_log(self, key, path, n):
        self._visible(key, path)
        return {"commits": [{"hash": "h", "n": n}]}

    def git_blame(self, key, path):
        self._visible(key, path)
        return {"lines": []}

    def git_graph(self, key, n):
        return {"lines": ["* x %d" % n]}

    def project_git_status(self, key):
        self._visible(key, "")
        return {"root": "/r", "branch": "main", "upstream": "", "ahead": 0, "behind": 0, "files": []}

    def git_show(self, key, commit):
        import gitops
        if commit != "abcd":
            raise gitops.GitError("not a commit")
        return "commit abcd\n"

    def git_ci(self, key):
        return {"project": key, "branch": "main", "pipeline": None, "mr": None}

    def mr_draft(self, key, target):
        return {"project": key, "source": "f", "target": target or "main", "title": "t", "description": ""}

    def create_mr(self, key, title, description, target, draft):
        import gitlab
        if key == "team-x/other":
            raise gitlab.GitLabError(403, "outside the scope")
        if title == "unpushed":
            raise ValueError("push first")
        self.created.append(("mr", title, draft))
        return {"iid": 1, "title": title}

    def stack_status(self, key):
        return {"stack": None, "services": [], "error": "the dev stack is down"}

    def stack_logs(self, key, service, tail):
        return "log %s %d\n" % (service, tail)

    def stack_restart(self, key, service):
        if service == "bad name":
            raise ValueError("invalid service")
        return {"ok": True, "job": "j1"}

    def stack_view(self, key):
        return self.stack_status(key)

    def stack_action(self, key, verb, service):
        if verb not in ("start", "stop", "restart", "down", "up", "build", "rebuild"):
            raise ValueError("verb not offered")
        return {"ok": True, "job": {"id": "j2", "verb": verb}}

    def stack_mode(self, key, mode):
        if mode not in ("main", "own"):
            raise ValueError("mode must be main or own")
        return {"ok": True, "mode": mode}

    def stack_setup(self, key):
        return {"ok": True, "job": {"id": "j3", "verb": "worktree_adopt"}}

    def stack_job_log(self, key, jid, offset):
        if jid != "abcdef123456":
            raise KeyError("no such job of this stack")
        return {"job": {"id": jid}, "offset": offset + 3, "chunk": "ok\n", "state": "running"}

    def stack_job_cancel(self, key, jid):
        return {"ok": True, "state": "running", "signalled": True}

    def turns(self, sid):
        self.get(sid)
        return {"turns": [{"n": 1}]}

    def turn_files(self, sid, frm, to):
        self.get(sid)
        if frm != "t1":
            raise ValueError("unknown snapshot")
        return {"from": frm, "to": to or "now", "files": []}

    def turn_diff(self, sid, frm, to, path):
        self.get(sid)
        return "turn diff %s\n" % path

    def diagnostics(self, sid):
        self.get(sid)
        return {"at": None, "source": "", "items": []}

    def idea_status(self):
        return {"available": False, "url": "http://127.0.0.1:64342/stream", "note": "x"}

    def idea_problems(self, key, path):
        self._visible(key, path)
        return {"available": False, "problems": []}

    def idea_symbol(self, key, path, line, col):
        self._visible(key, path)
        return {"available": True, "info": "%d:%d" % (line, col)}

    def usage(self):
        return {"days": [], "projects": [], "total": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}}

    # ---- 9.12 E: Mattermost + the half-written prompt
    def presence(self, visible):
        self.created.append(("presence", visible))

    def mm_status(self):
        return {"configured": False, "mode": "webhook"}

    def mm_test(self):
        raise ValueError("Mattermost is not configured")

    def input_clear(self, sid, run, hold):
        self.get(sid)
        self.created.append(("input-clear", sid, run, hold))


def serve(a: socket.socket) -> None:
    """What socketserver does around a handler: run it, then close the connection."""
    try:
        piperd.Handler(a, ("127.0.0.1", 1), None)
    finally:
        a.close()


def request(raw: bytes) -> tuple[int, dict, bytes]:
    a, b = socket.socketpair()
    b.settimeout(10)
    threading.Thread(target=serve, args=(a,), daemon=True).start()
    b.sendall(raw)
    try:
        b.shutdown(socket.SHUT_WR)
    except OSError:
        pass   # the handler may already have answered and closed (413, 421)
    data = b""
    while True:
        chunk = b.recv(65536)
        if not chunk:
            break
        data += chunk
    b.close()
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    code = int(lines[0].split()[1])
    headers = {k.lower(): v for k, v in (l.split(": ", 1) for l in lines[1:] if ": " in l)}
    return code, headers, body


def get(path, host=HOST, token=None, extra=""):
    auth = "Authorization: Bearer %s\r\n" % token if token else ""
    return request(("GET %s HTTP/1.1\r\nHost: %s\r\n%s%sConnection: close\r\n\r\n" % (path, host, auth, extra)).encode())


def post(path, body, token=None, origin=None):
    raw = json.dumps(body).encode()
    hdr = "POST %s HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\n" % (path, HOST, len(raw))
    if token:
        hdr += "Authorization: Bearer %s\r\n" % token
    if origin:
        hdr += "Origin: %s\r\n" % origin
    return request((hdr + "Connection: close\r\n\r\n").encode() + raw)


class PiperdHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        piperd.MANAGER = FakeManager()
        cls.tok = common.mint_token("test")

    def test_write_after_truncation_has_a_distinct_recovery_code(self):
        body = {"project": "team-x/app", "path": "a", "text": "17", "sha": "ok"}
        with mock.patch.object(piperd.MANAGER, "fs_write", side_effect=common.WriteInterference("Inspect recovery.")):
            status, _, reply = post("/api/fs/write", body, common.own_token("gui"))
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(reply), {"error": "Inspect recovery.", "code": "write_interference"})

    def test_mobile_administration_is_local_gui_only_and_never_proxied(self):
        import mobile
        import remotes
        gui = common.own_token("gui")
        with mock.patch.object(mobile, "desktop_status", return_value={"ready": True}), \
                mock.patch.object(mobile, "desktop_invitation", return_value={"url": "fixture-only"}) as invite, \
                mock.patch.object(remotes, "proxy") as proxy:
            self.assertEqual(get('/api/mobile')[0], 401)
            self.assertEqual(post('/api/mobile/invite', {})[0], 401)
            for label in ('mobile-bridge', 'tty', 'test', 'remote-phone'):
                tok = common.own_token(label)
                self.assertEqual(get('/api/mobile', token=tok)[0], 403, label)
                self.assertEqual(post('/api/mobile/invite', {'label': 'Phone'}, token=tok)[0], 403, label)
                for action in ('setup', 'approve', 'reject'):
                    self.assertEqual(post('/api/mobile/' + action, {}, token=tok)[0], 403, action)
            self.assertEqual(get('/api/mobile', token=gui, extra='X-Piper-Environment: dev\r\n')[0], 403)
            self.assertEqual(get('/api/mobile', token=gui, extra='Tailscale-User-Login: fixture\r\n')[0], 403)
            self.assertEqual(post('/api/mobile/invite', {'label': 'Phone'}, token=gui, origin='https://evil.example')[0], 403)
            status, headers, _ = get('/api/mobile', token=gui)
            self.assertEqual(status, 200)
            self.assertEqual(headers['cache-control'], 'no-store')
            status, headers, _ = post('/api/mobile/invite', {'label': 'Phone'}, token=gui)
            self.assertEqual(status, 200)
            self.assertEqual(headers['cache-control'], 'no-store')
            invite.assert_called_once_with('Phone')
            proxy.assert_not_called()

    def test_one_qr_setup_approval_and_rejection_are_exact_local_gui_actions(self):
        import mobile
        gui = common.own_token('gui')
        with mock.patch.object(mobile, 'desktop_setup', return_value={'id': '11' * 32}) as setup, \
                mock.patch.object(mobile, 'approve_pairing', return_value=True) as approve, \
                mock.patch.object(mobile, 'reject_pairing', return_value=True) as reject:
            self.assertEqual(post('/api/mobile/setup', {'label': 'Phone'}, token=gui)[0], 200)
            setup.assert_called_once_with('Phone')
            value = {'id': '11' * 32, 'peer': '22' * 32, 'number': '123456'}
            self.assertEqual(post('/api/mobile/approve', value, token=gui)[0], 200)
            approve.assert_called_once_with(value['id'], value['peer'], value['number'], None)
            self.assertEqual(post('/api/mobile/reject', value, token=gui)[0], 200)
            reject.assert_called_once_with(value['id'], value['peer'])

    def test_mobile_notification_snapshot_is_local_bridge_only_and_never_marks_gui_presence(self):
        import mobilepush
        bridge = common.own_token('mobile-bridge')
        before = piperd.MANAGER.polled
        with mock.patch.object(mobilepush, 'snapshot', return_value={'sessions': [], 'pending': []}) as snapshot:
            for label in ('gui', 'tty', 'test'):
                self.assertEqual(get('/api/mobile/events', token=common.own_token(label))[0], 403)
            self.assertEqual(get('/api/mobile/events')[0], 401)
            self.assertEqual(get('/api/mobile/events', token=bridge, extra='X-Piper-Environment: dev\r\n')[0], 403)
            self.assertEqual(get('/api/mobile/events', token=bridge, extra='Tailscale-User-Login: fixture\r\n')[0], 403)
            self.assertEqual(post('/api/mobile/events', {}, token=bridge)[0], 403)
            self.assertEqual(get('/api/mobile/events', token=bridge)[0], 200)
            snapshot.assert_called_once_with(piperd.MANAGER)
        self.assertEqual(piperd.MANAGER.polled, before)

    def test_mobile_gui_revoke_validates_identity_and_dispatches_cancel_once(self):
        import mobile
        gui = common.own_token('gui')
        with mock.patch.object(mobile, 'revoke', return_value=True) as revoke, \
                mock.patch.object(mobile, 'cancel_invitation', return_value=True) as cancel:
            for bad in ('not-a-key', '', 1, None):
                self.assertEqual(post('/api/mobile/revoke', {'id': bad}, token=gui)[0], 409)
            revoke.assert_not_called()
            self.assertEqual(post('/api/mobile/revoke', {'id': '22' * 32}, token=gui)[0], 200)
            revoke.assert_called_once_with('22' * 32)
            self.assertEqual(post('/api/mobile/cancel', {'id': '33' * 32}, token=gui)[0], 200)
            cancel.assert_called_once_with('33' * 32)

    def test_local_mvp_defends_routes_before_forwarding_or_parsing_an_action(self):
        import extensions
        import remotes
        token = common.own_token("gui")
        with mock.patch.object(extensions, "LOCAL_MVP", True, create=True), \
                mock.patch.object(piperd.MANAGER, "github_hosts", return_value=["example.com"], create=True) as hosts, \
                mock.patch.object(piperd.MANAGER, "lines_summary", return_value=None, create=True) as lines, \
                mock.patch.object(remotes, "proxy") as proxy:
            code, _, data = get("/api/state", token=token)
            self.assertEqual(code, 200)
            state = json.loads(data)
            self.assertEqual(state["github_hosts"], [])
            self.assertNotIn("lines", state)
            hosts.assert_not_called()
            lines.assert_not_called()  # a state poll can wake existing lines
            for path in ("db/all", "http/files", "stack/overview", "environments", "mobile", "lines",
                         "sessions/fixture/git?push=1", "sessions/fixture/move", "%64b/connections"):
                with self.subTest(path=path):
                    self.assertEqual(get("/api/" + path, token=token)[0], 403)
            for path in ("db/execute", "http/run", "git/pull", "git/mr", "sessions/fixture/git/push", "lines/project",
                         "local-provider/fixture", "extensions/trust", "stack/action", "host-terminals"):
                with self.subTest(path=path):
                    self.assertEqual(post("/api/" + path, {}, token=token)[0], 403)
            self.assertEqual(get('/api/fs/read', token=token, extra='X-Piper-Environment: remote\r\n')[0], 403)
            proxy.assert_not_called()

    def test_remote_environment_requires_full_scope_and_forwards_body_once(self):
        import remotes
        token = common.own_token("gui")
        scoped = common.own_token("tty")
        with mock.patch.object(remotes, "proxy", return_value={"status": 200, "ctype": "application/json", "body": base64.b64encode(b'{"ok":true}').decode()}) as proxy:
            self.assertEqual(get('/api/fs/read?project=repo', token=scoped, extra='X-Piper-Environment: dev\r\n')[0],403)
            proxy.assert_not_called()
            raw = b'{"project":"repo","message":"example"}'
            header = f'POST /api/git/push HTTP/1.1\r\nHost: {HOST}\r\nAuthorization: Bearer {token}\r\nX-Piper-Environment: dev\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\nConnection: close\r\n\r\n'
            self.assertEqual(request(header.encode()+raw)[0],200)
            proxy.assert_called_once_with('dev','POST','/api/git/push',raw,'application/json')

    def test_remote_notebook_decision_is_bound_to_the_complete_environment_grant(self):
        import providers
        token=common.own_token("gui")
        grant=dict(id='c'*32,environment='dev-west',enabled=True)
        identity='provider-dev-west-'+grant['id']+'-12345678'
        pending={'abc':dict(session=identity)}
        def decide(eid, approve=True):
            raw=json.dumps({'approve':approve}).encode()
            header=(f'POST /api/pending/local-abc HTTP/1.1\r\nHost: {HOST}\r\nAuthorization: Bearer {token}\r\nX-Piper-Environment: {eid}\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\nConnection: close\r\n\r\n')
            return request(header.encode()+raw)[0]
        with mock.patch.object(providers,'grants',return_value=[grant]), \
                mock.patch.object(piperd.MANAGER,'pending',pending,create=True), \
                mock.patch.object(piperd.MANAGER,'decide',create=True) as call:
            self.assertEqual(decide('dev'),404)
            self.assertEqual(decide('dev-west', 'false'),400)
            call.assert_not_called()
            self.assertEqual(decide('dev-west'),200)
            call.assert_called_once_with('abc',True,False,False)

    def test_setup_routes_are_local_gui_only_and_return_snapshot_without_ssh(self):
        import server_setup
        gui = common.own_token("gui")
        snapshot = {"version": 1, "environment": "dev", "status": "idle", "steps": []}
        with mock.patch.object(server_setup.CURRENT, "state", return_value=snapshot) as state, \
                mock.patch.object(server_setup.CURRENT, "start", return_value=dict(snapshot, status="running")) as start:
            self.assertEqual(get('/api/environments/dev/setup')[0], 401)
            self.assertEqual(post('/api/environments/dev/setup', {})[0], 401)
            for label in ('tty', 'test', 'mobile-bridge', 'remote-phone'):
                token = common.own_token(label)
                self.assertEqual(get('/api/environments/dev/setup', token=token)[0], 403)
                self.assertEqual(post('/api/environments/dev/setup', {}, token=token)[0], 403)
                self.assertEqual(post('/api/environments/dev/setup/git', {}, token=token)[0], 403)
            state.assert_not_called()
            start.assert_not_called()
            code, _, body = get('/api/environments/dev/setup', token=gui, extra='X-Piper-Environment: elsewhere\r\n')
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body), snapshot)
            state.assert_called_once_with('dev')
            code, _, body = post('/api/environments/dev/setup', {'projects': ['acme/shop']}, token=gui)
            self.assertEqual(code, 202)
            start.assert_called_with('dev', {'projects': ['acme/shop']}, None)
            self.assertEqual(json.loads(body)['status'], 'running')
            self.assertEqual(post('/api/environments/dev/setup/git', {'reconcile': True}, token=gui)[0], 202)
            start.assert_called_with('dev', {'reconcile': True}, 'git')
            start.side_effect = ValueError('unknown setup step')
            self.assertEqual(post('/api/environments/dev/setup/phone', {}, token=gui)[0], 400)
            state.side_effect = ValueError('unknown environment')
            self.assertEqual(get('/api/environments/missing/setup', token=gui)[0], 400)

    def test_configuration_and_secret_setup_routes_require_this_computers_gui(self):
        import server_setup
        gui = common.own_token('gui')
        plan = {'plan_id': 'a' * 32, 'added': [], 'changed': [], 'removed_on_server': [],
                'edited_on_server': [], 'left_out': [], 'hashes': {}}
        secret_state = {'secrets': [{'id': 'b' * 24, 'file': '~/.config/tool.env', 'key': 'ACCESS_TOKEN',
                                    'label': 'Access token', 'source': 'tool', 'state': 'unset'}]}
        prefix = '/api/environments/dev/setup'
        with mock.patch.object(server_setup.CURRENT, 'configuration_plan', return_value=plan) as planning, \
                mock.patch.object(server_setup.CURRENT, 'configuration_apply', return_value={'applied': True}) as apply, \
                mock.patch.object(server_setup.CURRENT, 'secrets_state', return_value=secret_state) as state, \
                mock.patch.object(server_setup.CURRENT, 'secrets_write', return_value=secret_state) as write:
            for label in ('tty', 'test', 'mobile-bridge', 'remote-phone'):
                token = common.own_token(label)
                self.assertEqual(post(prefix + '/configuration/plan', {}, token=token)[0], 403)
                self.assertEqual(post(prefix + '/configuration/apply', {'plan_id': 'a' * 32}, token=token)[0], 403)
                self.assertEqual(get(prefix + '/secrets', token=token)[0], 403)
                self.assertEqual(post(prefix + '/secrets', {'values': {'b' * 24: 'fixture'}}, token=token)[0], 403)
            for call in (planning, apply, state, write):
                call.assert_not_called()
            self.assertEqual(json.loads(post(prefix + '/configuration/plan', {}, token=gui)[2]), plan)
            planning.assert_called_once_with('dev', {})
            self.assertEqual(post(prefix + '/configuration/apply', {'plan_id': 'a' * 32}, token=gui)[0], 200)
            apply.assert_called_once_with('dev', {'plan_id': 'a' * 32})
            self.assertEqual(json.loads(get(prefix + '/secrets', token=gui)[2]), secret_state)
            body = {'values': {'b' * 24: 'fixture-private-value'}}
            code, _, raw = post(prefix + '/secrets', body, token=gui)
            self.assertEqual(code, 200)
            self.assertNotIn('fixture-private-value', raw.decode() if isinstance(raw, bytes) else raw)
            write.assert_called_once_with('dev', body)
            apply.side_effect = server_setup.UnknownOutcome()
            self.assertEqual(post(prefix + '/configuration/apply', {'plan_id': 'a' * 32}, token=gui)[0], 502)

    def test_phone_pair_endpoint_is_local_gui_only_uncached_and_does_not_start_setup(self):
        import server_setup
        path = '/api/environments/dev/setup/phone/pair'
        invitation = {'url': 'https://phone.example.com/#iroh=fixture', 'id': 'b' * 64, 'expires': time.time() + 60}
        gui = common.own_token('gui')
        with mock.patch.object(server_setup.CURRENT, 'pair_phone', return_value=invitation) as pair, \
                mock.patch.object(server_setup.CURRENT, 'start') as start, \
                mock.patch.object(common, 'audit') as audit, mock.patch('builtins.print') as output:
            self.assertEqual(post(path, {})[0], 401)
            for label in ('tty', 'test', 'mobile-bridge', 'remote-phone'):
                self.assertEqual(post(path, {}, token=common.own_token(label))[0], 403)
            pair.assert_not_called()
            code, headers, body = post(path, {}, token=gui)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body), invitation)
            self.assertIn('no-store', str(headers))
            pair.assert_called_once_with('dev', {})
            start.assert_not_called()
            audit.assert_not_called(); output.assert_not_called()
            pair.side_effect = ValueError('Phone pairing is unavailable.')
            self.assertEqual(post(path, {}, token=gui)[0], 400)

    def test_environment_management_is_local_and_needs_gui_scope(self):
        import remotes
        token=common.own_token('gui')
        scoped=common.own_token('tty')
        with mock.patch.object(remotes,'entries',return_value=[]):
            self.assertEqual(get('/api/environments',token=scoped)[0],403)
            self.assertEqual(get('/api/environments',token=token,extra='X-Piper-Environment: remote\r\n')[0],200)

    def test_provider_browser_signin_stays_local_and_checks_its_environment_grant(self):
        import providers
        import remotes
        grant = dict(id='c' * 32, environment='dev-west', enabled=True)
        identity = 'provider-dev-west-' + grant['id'] + '-12345678'
        def send(operation, eid, token):
            raw = b'{}'
            header = (f'POST /api/http/auth/local-abc/{operation} HTTP/1.1\r\nHost: {HOST}\r\n'
                      f'Authorization: Bearer {token}\r\nX-Piper-Environment: {eid}\r\n'
                      'Content-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n')
            return request(header.encode() + raw)[0]
        with mock.patch.object(providers, 'grants', return_value=[grant]), \
                mock.patch.object(piperd.MANAGER, 'pending', {'abc': dict(session=identity)}), \
                mock.patch.object(piperd.MANAGER, 'http_auth_open', create=True, return_value={'url':'https://issuer.example/authorize'}) as opened, \
                mock.patch.object(piperd.MANAGER, 'http_auth_browser_closed', create=True, return_value={'ok':True}) as closed, \
                mock.patch.object(remotes, 'proxy') as proxy:
            for operation, method in [('open', opened), ('closed', closed)]:
                self.assertEqual(send(operation, 'dev-west', common.own_token('tty')), 403)
                self.assertEqual(send(operation, 'dev', self.tok), 404)
                method.assert_not_called()
                self.assertEqual(send(operation, 'dev-west', self.tok), 200)
                method.assert_called_once_with('abc')
                method.side_effect = KeyError('abc')
                self.assertEqual(send(operation, 'dev-west', self.tok), 404)
            proxy.assert_not_called()

    def test_provider_request_liveness_is_gui_only_and_bound_to_the_run_and_call(self):
        import sessions
        m = _env.manager(self, background=False)
        s = sessions.Session(project='fixture', state='ready', pid=42)
        m.sessions[s.id] = s
        rid = 'a' * 32
        path = '/api/sessions/' + s.id + '/provider-request/' + rid
        gui = common.own_token('gui')
        with mock.patch.object(piperd, 'MANAGER', m):
            s.provider_requests[rid] = s.request_run
            self.assertEqual(get(path)[0], 401)
            self.assertEqual(get(path, token=common.own_token('tty'))[0], 403)
            self.assertEqual(json.loads(get(path, token=gui)[2]), {'run': s.request_run})
            self.assertEqual(json.loads(get(path + '1', token=gui)[2]), {'run': ''})
            s.state = 'stopping'
            self.assertEqual(json.loads(get(path, token=gui)[2]), {'run': ''})
            s.state, s.request_run = 'ready', 'changed'
            self.assertEqual(json.loads(get(path, token=gui)[2]), {'run': ''})

    def test_local_provider_gateway_uses_its_own_capability_not_gui_auth(self):
        import providers
        with mock.patch.object(providers,'active_grant',return_value={'enabled':True}) as active:
            self.assertEqual(get('/api/local-provider/grant',token='provider-capability')[0],200)
            active.assert_called_once_with('grant','provider-capability')
        with mock.patch.object(providers,'active_grant',side_effect=PermissionError('revoked')):
            self.assertEqual(get('/api/local-provider/grant',token=self.tok)[0],403)
        with mock.patch.object(providers,'invoke',return_value={'ok':True,'result':{}}) as invoke:
            self.assertEqual(post('/api/local-provider/grant',{'id':'request'},token='provider-capability')[0],200)
            self.assertEqual(invoke.call_args.args[2],'provider-capability')
        with mock.patch.object(providers,'invoke',side_effect=PermissionError('revoked')):
            self.assertEqual(post('/api/local-provider/grant',{},token=self.tok)[0],403)

    def test_cross_machine_session_overview_is_read_only_scoped_and_filters_content(self):
        import remotes
        token=common.own_token('gui')
        row=dict(id='same-id',title='Remote task',project='repo',agent='codex',state='working',task='must not expose prompt',secret='not returned')
        reply=dict(status=200,body=base64.b64encode(json.dumps({'sessions':[row]}).encode()).decode())
        with mock.patch.object(remotes,'proxy',return_value=reply) as proxy:
            self.assertEqual(get('/api/environments/dev/sessions',token=common.own_token('tty'))[0],403)
            proxy.assert_not_called()
            code,_,body=get('/api/environments/dev/sessions',token=token)
            self.assertEqual(code,200)
            data=json.loads(body)
            self.assertEqual(data['sessions'][0]['id'],'same-id')
            self.assertNotIn('task',data['sessions'][0])
            self.assertNotIn('secret',data['sessions'][0])
            proxy.assert_called_once_with('dev','GET','/api/state')
        with mock.patch.object(remotes,'proxy',side_effect=remotes.Unavailable('offline')):
            self.assertEqual(get('/api/environments/dev/sessions',token=token)[0],502)
        self.assertEqual(get('/api/environments/local/sessions',token=token)[0],200)

    def test_open_url_selects_chrome_and_validates_before_launch(self):
        token = common.own_token("gui")
        policy = {"open_links_on_host": True, "host_link_browser": "chrome"}
        with mock.patch.object(piperd.MANAGER, "policy", policy, create=True), \
                mock.patch("subprocess.run") as run, mock.patch.object(piperd.sys, "platform", "darwin"):
            run.return_value.returncode = 0
            code, _, _ = post("/api/open-url", {"url": "https://example.test/path?a=1&b=2"}, token)
            self.assertEqual(code, 200)
            self.assertEqual(run.call_args.args[0], ["open", "-a", "Google Chrome", "https://example.test/path?a=1&b=2"])
            policy["host_link_browser"] = "default"
            post("/api/open-url", {"url": "http://localhost:8080"}, token)
            self.assertEqual(run.call_args.args[0], ["open", "http://localhost:8080"])
            run.reset_mock()
            for url in ("file:///tmp/a", "javascript:alert(1)", "https://example.test/\n", "--args"):
                self.assertEqual(post("/api/open-url", {"url": url}, token)[0], 400)
            policy["open_links_on_host"] = False
            self.assertEqual(post("/api/open-url", {"url": "https://example.test"}, token)[0], 403)
            run.assert_not_called()
            policy["open_links_on_host"] = True
            run.return_value.returncode = 1
            self.assertEqual(post("/api/open-url", {"url": "https://example.test"}, token)[0], 502)

    def test_piper_urls_never_launch_an_external_browser(self):
        token = common.own_token("gui")
        policy = {"open_links_on_host": True, "host_link_browser": "chrome"}
        with mock.patch.object(piperd.MANAGER, "policy", policy, create=True), \
                mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": "piper.example"}), \
                mock.patch("subprocess.run") as run, mock.patch("subprocess.Popen") as popen:
            for url in (f"http://localhost:{PORT}/?session=s1", f"http://127.0.0.1:{PORT}/", f"http://[::1]:{PORT}/",
                        "https://piper.example/", "https://piper.example:443/?view=files"):
                self.assertTrue(piperd.is_piper_url(url))
                self.assertEqual(post("/api/open-url", {"url": url}, token)[0], 409)
            run.assert_not_called()
            popen.assert_not_called()
            for url in ("https://piper.example.evil/", "https://piper.example@evil.test/", "http://localhost:8080/"):
                self.assertFalse(piperd.is_piper_url(url))

    def test_artifact_download_is_gui_only_and_always_an_attachment(self):
        token = common.own_token("gui")
        with mock.patch.object(piperd.MANAGER, "fs_download", return_value=b"%PDF-1.7", create=True) as download:
            code, headers, body = get("/api/fs/download?project=demo&path=report.pdf", token=token)
            self.assertEqual((code, body), (200, b"%PDF-1.7"))
            self.assertEqual(headers["content-disposition"], "attachment")
            self.assertEqual(headers["content-type"], "application/octet-stream")
            self.assertIn("sandbox", headers["content-security-policy"])
            download.reset_mock()
            self.assertEqual(get("/api/fs/download?project=demo&path=report.pdf", token=common.mint_token("tty"))[0], 403)
            download.assert_not_called()

    def test_state_says_whether_piperd_runs_its_checkouts_code(self):
        """9.171: code_build (loaded at start), code_disk, code_outdated - for `piper attach`'s tty token too
        (the CLI asks with it); outdated once the checkout's piper/*.py differ from what was loaded."""
        import codebuild
        tty = common.own_token("tty")
        st = json.loads(get("/api/state", token=tty)[2])
        self.assertEqual((st["code_build"], st["code_outdated"]), (codebuild.LOADED, False))
        self.assertEqual(st["service_version"], codebuild.RELEASE)
        self.assertEqual(st["service_instance"], codebuild.INSTANCE)
        self.assertEqual(json.loads(get("/api/ping", token=tty)[2])["service_instance"], codebuild.INSTANCE)
        self.assertEqual(json.loads(get("/api/ping", token=tty)[2])["version"], 1)  # compatibility protocol stays separate
        with mock.patch.object(codebuild, "on_disk", return_value="changed"):
            st = json.loads(get("/api/state", token=common.own_token("gui"))[2])
        self.assertEqual((st["code_disk"], st["code_outdated"]), ("changed", True))

    def test_interrupted_card_routes_are_gui_only_and_reach_the_state(self):
        """9.141: the restore card's seen / dismiss need the GUI token; /api/state carries the notice, never to `piper attach`."""
        t = common.own_token("gui")
        limited = common.mint_token("tty")
        notice = {"id": 5.0, "cause": "reboot", "at": 5.0, "sessions": [{"id": "s1", "was": "working", "resumes": True}]}
        with mock.patch.object(piperd.MANAGER, "notice", notice), \
                mock.patch.object(piperd.MANAGER, "interrupted_seen", create=True, return_value={"ok": True}) as seen, \
                mock.patch.object(piperd.MANAGER, "interrupted_dismiss", create=True, return_value={"dismissed": 2}) as dismiss:
            self.assertEqual(json.loads(get("/api/state", token=t)[2])["interrupted_notice"], notice)
            self.assertIsNone(json.loads(get("/api/state", token=limited)[2])["interrupted_notice"])
            self.assertEqual(post("/api/interrupted", {"seen": 5.0}, token=limited)[0], 403)
            self.assertEqual(post("/api/interrupted", {"seen": 5.0}, token=t)[0], 200)
            seen.assert_called_once_with(5.0)
            code, _, body = post("/api/interrupted", {"dismiss": "all"}, token=t)
            self.assertEqual((code, json.loads(body)), (200, {"dismissed": 2}))
            dismiss.assert_called_once_with("all")
            dismiss.side_effect = ValueError('ids must be a list of session ids or "all"')
            self.assertEqual(post("/api/interrupted", {"dismiss": 3}, token=t)[0], 400)

    def test_history_picker_routes_are_gui_only(self):
        from unittest import mock
        t = common.own_token("gui")
        limited = common.mint_token("tty")
        with mock.patch.object(piperd.MANAGER, "conversations", create=True, return_value={"items": []}) as search, \
                mock.patch.object(piperd.MANAGER, "conversation_preview", create=True, return_value={"available": True}) as preview, \
                mock.patch.object(piperd.MANAGER, "resume_conversation", create=True, return_value={"session": "fork-id"}) as resume, \
                mock.patch.object(piperd.MANAGER, "import_conversation", create=True, return_value={"session": "import-id"}) as imported, \
                mock.patch.object(piperd.MANAGER, "continue_session", create=True, return_value={"session": "s1"}) as cont:
            self.assertEqual(post("/api/conversations/s1/continue", {"task": "next"}, token=limited)[0], 403)   # W8
            self.assertEqual(post("/api/conversations/s1/continue", {"task": "next"}, token=t)[0], 200)
            cont.assert_called_once_with("s1", "next")
            for path in ("/api/conversations", "/api/conversations/s1/preview"):
                self.assertEqual(get(path, token=limited)[0], 403)
                self.assertEqual(get(path, token=t)[0], 200)
            self.assertEqual(get("/api/conversations?q=pdf&project=team-x%2Fapp&agent=codex&period=yesterday&offset=50", token=t)[0], 200)
            search.assert_called_with("pdf", "team-x/app", "codex", "yesterday", 50, False)
            self.assertEqual(get("/api/conversations?external=1", token=t)[0], 200)
            search.assert_called_with("", "", "", "", 0, True)
            self.assertEqual(get("/api/conversations?external=yes", token=t)[0], 400)
            preview.assert_called_once_with("s1")
            self.assertEqual(get("/api/conversations?offset=abc", token=t)[0], 400)
            for kind in ("resume", "fork"):
                self.assertEqual(post("/api/conversations/s1/" + kind, {}, token=limited)[0], 403)
                self.assertEqual(post("/api/conversations/s1/" + kind, {}, token=t)[0], 200)
                resume.assert_called_with("s1", kind == "fork")
            self.assertEqual(resume.call_count, 2)
            self.assertEqual(post("/api/conversations/local-id/import", {"project": "team-x/app"}, token=limited)[0], 403)
            self.assertEqual(post("/api/conversations/local-id/import", {"project": "team-x/app", "confirm_checkout": "true"}, token=t)[0], 200)
            imported.assert_called_once_with("local-id", "team-x/app", False, False)
            # R2: hidden paths in the transcript -> 409 with the names; only a real true confirms
            import sessions
            imported.side_effect = sessions.HiddenInTranscript("hidden: a.pem", ["a.pem"])
            code, _, body = post("/api/conversations/local-id/import", {"project": "team-x/app", "confirm_hidden": "true"}, token=t)
            self.assertEqual((code, json.loads(body)["hidden_paths"]), (409, ["a.pem"]))
            imported.assert_called_with("local-id", "team-x/app", False, False)
            imported.side_effect = None
            self.assertEqual(post("/api/conversations/local-id/import", {"project": "team-x/app", "confirm_hidden": True}, token=t)[0], 200)
            imported.assert_called_with("local-id", "team-x/app", False, True)

    def test_switch_agent_route_is_gui_only_and_asks_about_hidden_files(self):
        """9.140: Continue with Claude / Codex - the GUI token only, R2's 409 with the names as an import"""
        from unittest import mock
        import sessions
        t = common.own_token("gui")
        with mock.patch.object(piperd.MANAGER, "switch_agent", create=True,
                               return_value={"session": "new1", "from": "s1", "agent": "claude"}) as switch:
            self.assertEqual(post("/api/sessions/s1/switch-agent", {}, token=common.mint_token("tty"))[0], 403)
            switch.assert_not_called()
            code, _, body = post("/api/sessions/s1/switch-agent", {}, token=t)
            self.assertEqual((code, json.loads(body)["session"]), (200, "new1"))
            switch.assert_called_with("s1", False)
            switch.side_effect = sessions.HiddenInTranscript("hidden: a.pem", ["a.pem"])
            code, _, body = post("/api/sessions/s1/switch-agent", {"confirm_hidden": "true"}, token=t)
            self.assertEqual((code, json.loads(body)["hidden_paths"]), (409, ["a.pem"]))
            switch.assert_called_with("s1", False)
            switch.side_effect = ValueError("The Codex module is off")
            code, _, body = post("/api/sessions/s1/switch-agent", {"confirm_hidden": True}, token=t)
            self.assertEqual(code, 409)   # a plain refusal, no hidden_paths
            self.assertIn("Codex module is off", json.loads(body)["error"])
            self.assertNotIn("hidden_paths", json.loads(body))
            switch.assert_called_with("s1", True)

    def test_move_routes_are_gui_only_and_never_replay(self):
        """Move to server: start / state / check are the GUI token's; R2 asks about hidden files (409 + names);
        a lost server answer surfaces as 502 from the check, and a session create carries the transfer id."""
        import remotes
        import sessions
        t = common.own_token("gui")
        with mock.patch.object(piperd.MANAGER, "move", create=True, return_value={"id": "a" * 16, "phase": "requested"}) as move, \
                mock.patch.object(piperd.MANAGER, "move_state", create=True, return_value={"transfer": None, "moved": None}), \
                mock.patch.object(piperd.MANAGER, "move_check", create=True, side_effect=remotes.Unavailable("lost")) as check:
            self.assertEqual(post("/api/sessions/s1/move", {"environment": "dev"}, token=common.mint_token("tty"))[0], 403)
            self.assertEqual(post("/api/sessions/s1/move/check", {}, token=common.mint_token("tty"))[0], 403)
            move.assert_not_called()
            code, _, body = post("/api/sessions/s1/move", {"environment": "dev", "mode": "now"}, token=t)
            self.assertEqual((code, json.loads(body)["phase"]), (200, "requested"))
            move.assert_called_with("s1", "dev", "now", confirm_hidden=False, remote_project=None)
            post("/api/sessions/s1/move", {"environment": "dev", "confirm_hidden": True, "remote_project": "acme/shop"}, token=t)
            move.assert_called_with("s1", "dev", "wait", confirm_hidden=True, remote_project="acme/shop")
            move.side_effect = sessions.HiddenInTranscript("hidden: a.pem", ["a.pem"])
            code, _, body = post("/api/sessions/s1/move", {"environment": "dev"}, token=t)
            self.assertEqual((code, json.loads(body)["hidden_paths"]), (409, ["a.pem"]))
            move.side_effect = ValueError("this session is being moved already")
            code, _, body = post("/api/sessions/s1/move", {"environment": "dev"}, token=t)
            self.assertEqual(code, 409)
            self.assertNotIn("hidden_paths", json.loads(body))
            code, _, body = get("/api/sessions/s1/move", token=t)
            self.assertEqual((code, json.loads(body)), (200, {"transfer": None, "moved": None}))
            code, _, _ = post("/api/sessions/s1/move/check", {}, token=t)
            self.assertEqual(code, 502)
            check.assert_called_once_with("s1")
        with mock.patch.object(piperd.MANAGER, "create", create=True) as create:
            create.return_value.to_json.return_value = {"id": "new"}
            self.assertEqual(post("/api/sessions", {"project": "team-x/app", "transfer": 7}, token=t)[0], 400)
            create.assert_not_called()
            self.assertEqual(post("/api/sessions", {"project": "team-x/app", "transfer": "b" * 16}, token=t)[0], 202)
            self.assertEqual(create.call_args.kwargs["transfer_in"], "b" * 16)

    def test_direct_session_links_serve_only_the_unprivileged_shell(self):
        for prefix in ("s", "session", "sessions"):
            for suffix in ("", "/history", "/files?path=README.md"):
                with self.subTest(prefix=prefix, suffix=suffix):
                    code, headers, body = get(f"/{prefix}/abcd1234{suffix}")
                    self.assertEqual(code, 200)
                    self.assertIn("text/html", headers["content-type"])
                    self.assertIn("nonce-", headers["content-security-policy"])
                    self.assertNotIn(self.tok.encode(), body)
        self.assertEqual(get("/api/sessions/abcd1234")[0], 401)
        self.assertEqual(get("/sessions/abcd1234/history/extra")[0], 401)

    def test_shell_csp_nonce(self):
        code, h, body = get("/")
        self.assertEqual(code, 200)
        m = re.search(r"'nonce-([^']+)'", h["content-security-policy"])
        self.assertIsNotNone(m)
        self.assertIn(('<script nonce="%s">window.__PIPER__=' % m.group(1)).encode(), body)
        self.assertIn(('<script type="importmap" nonce="%s">' % m.group(1)).encode(), body)
        self.assertIn("style-src 'self' 'unsafe-inline'", h["content-security-policy"])
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertNotIn(self.tok.encode(), body)

    def test_mattermost_presence_and_input_clear_routes(self):
        t, m = self.tok, piperd.MANAGER
        self.assertEqual(post("/api/presence", {"visible": True})[0], 401)
        self.assertEqual(post("/api/presence", {"visible": True}, token=t)[0], 200)
        self.assertEqual(post("/api/presence", {"visible": "yes"}, token=t)[0], 200)
        self.assertEqual(m.created[-2:], [("presence", True), ("presence", False)])   # only a real true
        code, _, body = get("/api/mattermost", token=t)
        self.assertEqual((code, json.loads(body)["mode"]), (200, "webhook"))
        self.assertEqual(post("/api/mattermost/test", {}, token=t)[0], 409)
        held = {"run": "shown-run", "hold": "shown-prompt"}
        self.assertEqual(post("/api/sessions/s1/input-clear", held, token=t)[0], 200)
        self.assertEqual(m.created[-1], ("input-clear", "s1", "shown-run", "shown-prompt"))
        self.assertEqual(post("/api/sessions/zz/input-clear", held, token=t)[0], 404)
        self.assertEqual(post("/api/sessions/s1/input-clear", {}, token=t)[0], 409)
        self.assertEqual(m.created[-1], ("input-clear", "s1", "shown-run", "shown-prompt"))

    def test_other_methods_and_dropped_connections(self):
        """review 2026-10-05: PUT/DELETE got a 501 HTML page; a reset idle keep-alive connection
        (a reload) printed a traceback"""
        code, _, body = request(("DELETE /api/state HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n" % HOST).encode())
        self.assertEqual((code, json.loads(body)), (405, {"error": "method not allowed"}))
        from http.server import BaseHTTPRequestHandler
        from unittest import mock
        a, b = socket.socketpair()
        self.addCleanup(b.close)
        with mock.patch.object(BaseHTTPRequestHandler, "handle", side_effect=ConnectionResetError(54, "reset")):
            serve(a)   # raised before: socketserver printed it as a traceback
        self.assertEqual(get("/")[0], 200)

    def test_git_of_a_session_without_a_working_tree_is_a_json_409(self):
        """F-N10-7 (GUI pass D, N10-D-7): GET /api/sessions/<prodcheck|advisor>/git - _turn_top raises ValueError,
        the route caught only KeyError / GitError: the GUI got an empty reply (FETCH-FAILED), piperd a traceback."""
        t = common.own_token("gui")
        why = "only a project session has a working tree"
        with mock.patch.object(piperd.MANAGER, "git_status", create=True, side_effect=ValueError(why)), \
                mock.patch.object(piperd.MANAGER, "git_diff", create=True, side_effect=ValueError(why)):
            for path in ("/api/sessions/s1/git", "/api/sessions/s1/git?diff=a.txt"):
                code, _, body = get(path, token=t)
                self.assertEqual((code, json.loads(body)), (409, {"error": why}), path)

    def test_an_unexpected_exception_in_any_route_is_a_json_500_logged_not_sent(self):
        """F-N10-7 (general): an exception no route maps (a bug) left the connection without an answer - the
        client saw an empty reply. Now one JSON 500 for GET and POST, nothing of the exception in the body;
        the traceback (with the route) goes to piperd.log (stderr), never the request headers (the token)."""
        import contextlib
        import io
        t = common.own_token("gui")
        boom = RuntimeError("PLANTED_SECRET boom")
        for method, path, patch in (("GET", "/api/sessions/s1/draft", "session_draft"), ("POST", "/api/sessions/s1/send", "send")):
            err = io.StringIO()
            with mock.patch.object(piperd.MANAGER, patch, create=True, side_effect=boom), contextlib.redirect_stderr(err):
                code, h, body = get(path, token=t) if method == "GET" else post(path, {"text": "x"}, token=t)
            self.assertEqual(code, 500, path)
            self.assertEqual(h["content-type"], "application/json")
            self.assertEqual(json.loads(body), {"error": "internal error - see piperd.log"})
            self.assertNotIn(b"PLANTED_SECRET", body)
            self.assertNotIn(b"Traceback", body)
            log = err.getvalue()
            self.assertIn("PLANTED_SECRET boom", log)
            self.assertIn("Traceback", log)
            self.assertIn("%s %s" % (method, path), log)
            self.assertNotIn(t, log)
        self.assertEqual(get("/api/state", token=t)[0], 200)   # the next request is answered as before

    def test_the_tty_token_cannot_change_settings(self):
        """review 2026-10-05: `piper attach`'s token (label tty) had the GUI's full scope"""
        tty = common.mint_token("tty")
        code, _, body = post("/api/settings", {"section": "terminal", "values": {}}, token=tty)
        self.assertEqual(code, 403)
        self.assertIn("GUI token", json.loads(body)["error"])
        self.assertEqual(get("/api/state", token=tty)[0], 200)   # terminals and the list stay

    def test_only_the_gui_token_starts_all_projects(self):
        """All projects (sessions.WORKSPACE) is a Direct session over every folder: `piper attach`'s tty token
        may start project sessions, not this one - neither directly nor through a queued Quiet start."""
        tty = common.mint_token("tty")
        for path, body in (("/api/sessions", {"project": "workspace", "runtime": "direct"}),
                           ("/api/quiet", {"action": "queue_start", "project": "workspace"})):
            with mock.patch.object(piperd.MANAGER, "create", create=True) as create, \
                    mock.patch.object(piperd.MANAGER, "quiet_queue_start", create=True) as queued:
                code, _, raw = post(path, body, token=tty)
                self.assertEqual(code, 403, path)
                self.assertIn("All projects needs the GUI token" if path == "/api/sessions" else "GUI token", json.loads(raw)["error"])
                create.assert_not_called()
                queued.assert_not_called()

    def test_board_git_selection_is_optional_validated_and_gui_only(self):
        from urllib.parse import urlencode
        with mock.patch.object(piperd.MANAGER, 'board', return_value=[]) as board:
            self.assertEqual(get('/api/board', token=self.tok)[0], 200)
            board.assert_called_once_with()
            for ids in ([], ['s1', 's2', 's1']):
                board.reset_mock()
                path = '/api/board?' + urlencode({'git_sessions': json.dumps(ids)})
                self.assertEqual(get(path, token=self.tok)[0], 200)
                board.assert_called_once_with(git_sessions=set(ids))
                board.reset_mock()
                self.assertEqual(get(path, token=common.mint_token('tty'))[0], 403)
                board.assert_not_called()
            for invalid in ('oops', '{}', '[1]', '[null]', json.dumps(['x' * 129])):
                board.reset_mock()
                path = '/api/board?' + urlencode({'git_sessions': invalid})
                self.assertEqual(get(path, token=self.tok)[0], 400, invalid)
                board.assert_not_called()

    def test_the_tty_token_reads_neither_the_board_nor_the_production_report(self):
        """N3 review (2026-10-09): /api/state gives `piper attach` no prod (L1) and /conversation is CONTENT_SCOPE
        (S6) - but GET /api/board (the last 700 characters of each session's answer, the last prompt) and GET
        /api/prod (the production log report) answered the tty token in full."""
        tty = common.mint_token("tty")
        board = [{"id": "s1", "last": "PLANTED_BOARD answer", "asked": "x", "changed": 0}]
        with mock.patch.object(piperd.MANAGER, "board", lambda: board, create=True):
            for path in ("/api/board", "/api/prod"):
                code, _, body = get(path, token=tty)
                self.assertEqual(code, 403, path)
                self.assertNotIn(b"PLANTED_BOARD", body)
            self.assertEqual(json.loads(get("/api/board", token=self.tok)[2])["cards"], board)   # the GUI keeps both
            self.assertEqual(get("/api/prod", token=self.tok)[0], 200)

    def test_the_tty_token_state_carries_no_prompt_task_or_issue_of_a_session(self):
        """N4 review: /api/board was gated for its last prompt (N3 D1), but /api/state handed `piper attach`
        every session's task, first / last prompt, GitLab issue, edited paths and agent bookkeeping. The tty
        list keeps what ttyattach.py reads (id, kind, project, title, state, detail, blocks, pid, rc, notice...)."""
        tty = common.mint_token("tty")
        row = {"id": "s1", "kind": "project", "project": "shop", "path": "/p/shop", "title": "shop", "state": "ready",
               "phase": "", "detail": "", "blocks": [], "pid": 7, "rc": None, "notice": "", "claude_session": "c1",
               "agent": "claude", "alive": True, "tty": False, "origin": "gui", "created": 1.0, "since": 1.0,
               "task": "PLANTED_TASK", "first_prompt": "PLANTED_FIRST", "last_prompt": "PLANTED_LAST",
               "issue": {"title": "PLANTED_ISSUE"}, "fsedit": {"seq": 1, "paths": ["PLANTED_PATH"]},
               "subagents": {"a": "PLANTED_SUB"}, "background_tasks": {"t": {"label": "PLANTED_BG"}},
               "background_detail": {"t": {"label": "PLANTED_BGD", "since": 1.0}}, "progress": {"step": "PLANTED_STEP"}}
        with mock.patch.object(piperd.MANAGER, "list", lambda: [dict(row)]):
            code, _, body = get("/api/state", token=tty)
            self.assertEqual(code, 200)
            self.assertNotIn(b"PLANTED_", body)
            s = json.loads(body)["sessions"][0]
            for k in ("id", "kind", "project", "title", "state", "detail", "blocks", "pid", "rc", "notice",
                      "claude_session", "agent", "alive", "tty"):
                self.assertIn(k, s)
            self.assertIn(b"PLANTED_LAST", get("/api/state", token=self.tok)[2])   # the GUI keeps them

    def test_the_tty_token_reads_neither_the_audit_log_nor_the_timesheet(self):
        """N4 review: N3 listed /api/audit and /api/timesheet as content-free - the audit log holds the agent's
        git_run argv (commit messages, grep patterns), spawn argv and session titles; the timesheet's notes
        are the prompts. `piper attach` reads neither."""
        tty = common.mint_token("tty")
        audit = [{"event": "git-run", "session": "s1", "args": ["commit", "-m", "PLANTED_MSG"]}]
        sheet = {"days": [{"notes": ["PLANTED_PROMPT"]}]}
        with mock.patch.object(piperd.MANAGER, "audit_log", lambda sid, limit: audit, create=True), \
                mock.patch.object(piperd.MANAGER, "timesheet", lambda week: sheet, create=True):
            for path in ("/api/audit", "/api/timesheet"):
                code, _, body = get(path, token=tty)
                self.assertEqual(code, 403, path)
                self.assertNotIn(b"PLANTED_", body)
                self.assertEqual(get(path, token=self.tok)[0], 200, path)   # the GUI keeps both

    # every POST route piperd has (token-scope audit 2026-10-07); only the two terminal ones are open to
    # `piper attach`'s token and a scoped one - and an unknown route is refused before any dispatch,
    # so a route added later is the GUI's by default
    POST_ROUTES = (
        ["settings"], ["settings", "verify-gitlab"], ["features"], ["fs", "write"], ["fs", "create"],
        ["fs", "rename"], ["fs", "delete"], ["fs", "restore"], ["git", "mr"], ["open-url"], ["presence"],
        ["mattermost", "test"], ["stack", "restart"], ["stack", "action"], ["stack", "cancel"],
        ["projects", "add"], ["projects", "import"], ["pending", "p1"],
        *[["notes", op] for op in ("append", "file", "write", "check")], ["lines"], ["lines", "project"],
        ["tracks", "answer"], ["tracks", "dismiss"],
        *[["lines", "l0123456789", op] for op in ("gate", "resume", "stop")],
        *[["http", op] for op in ("run", "envcfg", "tunnel", "share", "install")],
        *[["db", op] for op in ("query", "fetch", "execute", "cancel", "tx", "save", "delete", "unpin", "tunnel", "install")],
        *[["prod", op] for op in ("run", "mapping", "ignore", "mute", "unmute", "investigate")],
        *[["feed", op] for op in ("seen", "dismiss", "undismiss", "mute", "chat")],
        *[["feed", "chat", op] for op in ("cancel", "retry", "start")],
        *[["inbox", op] for op in ("refresh", "seen", "unseen", "done", "start", "comment", "rules")],
        *[["timesheet", op] for op in ("focus", "edit", "manual", "assign")],
        *[["sessions", "s1", op] for op in ("fix-excludes", "allow-uncovered", "open-terminal", "send", "title", "input-clear", "allow",
                                            "unlock", "start-opt", "issue-state", "stop", "approve", "forget", "drop")],
        ["sessions", "s1", "git", "commit"], ["sessions", "s1", "git", "push"], ["no", "such", "route"])

    def test_allow_uncovered_dispatches_only_with_gui_token(self):
        with mock.patch.object(piperd.MANAGER, "allow_uncovered", return_value={"allowed": ["/project (+1)"]}, create=True) as allow:
            code, _, body = post("/api/sessions/s1/allow-uncovered", {}, self.tok)
            self.assertEqual(code, 200, body)
            self.assertEqual(json.loads(body), {"allowed": ["/project (+1)"]})
            allow.assert_called_once_with("s1")

    def test_retry_runtime_override_requires_gui_and_only_allows_hole(self):
        with mock.patch.object(piperd.MANAGER, "retry", return_value={}) as retry:
            self.assertEqual(post("/api/sessions/s1/retry", {"runtime": "hole"}, self.tok)[0], 200)
            retry.assert_called_once_with("s1", runtime="hole")
            retry.reset_mock()
            self.assertEqual(post("/api/sessions/s1/retry", {"runtime": "hole"}, common.own_token("tty"))[0], 403)
            for invalid in ("direct", "", None, 42):
                self.assertEqual(post("/api/sessions/s1/retry", {"runtime": invalid}, self.tok)[0], 400)
            retry.assert_not_called()
            self.assertEqual(post("/api/sessions/s1/retry", {}, common.own_token("tty"))[0], 200)
            retry.assert_called_once_with("s1")

    def test_only_the_gui_token_changes_anything(self):
        with open(common.TOKENS_FILE, "a") as f:
            f.write("scoped-any\tsession:s1\thook\n")
        n = len(piperd.MANAGER.created)
        for route in self.POST_ROUTES:
            self.assertFalse(piperd.terminal_post(["api"] + route), route)
            for tok in (common.own_token("tty"), "scoped-any"):
                code, _, body = post("/api/" + "/".join(route), {"project": "team-x/app", "files": []}, tok)
                self.assertEqual(code, 403, (route, body))
        self.assertEqual(len(piperd.MANAGER.created), n)
        self.assertEqual(post("/api/no/such/route", {}, self.tok)[0], 404)   # the GUI token still reaches the router
        for route in (["sessions"], ["sessions", "s1", "retry"]):   # what `piper attach` does
            self.assertTrue(piperd.terminal_post(["api"] + route))
        self.assertEqual(post("/api/sessions", {"project": "x", "origin": "tty"}, common.own_token("tty"))[0], 202)
        self.assertEqual(post("/api/sessions/s1/retry", {}, common.own_token("tty"))[0], 200)

    def test_host_header(self):
        self.assertEqual(get("/", host="evil.example:%d" % PORT)[0], 421)
        self.assertEqual(get("/", host="localhost:%d" % PORT)[0], 200)

    def test_remote_hosts_through_tailscale_serve(self):
        """9.56: PIPER_ALLOWED_HOSTS names are a Host only over https, exact names only, fail-closed."""
        ts = "mac.tail-example.ts.net"
        https = "Origin: https://%s\r\n" % ts
        tok = common.own_token("gui")
        self.assertEqual(get("/", host=ts)[0], 421)   # unset: today's behaviour
        self.assertEqual(get("/api/state", host="127.0.0.1:%d" % PORT, token=tok, extra=https)[0], 403)
        with mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": " %s ,other.ts.net" % ts.upper()}):
            code, _, body = get("/", host=ts)
            self.assertEqual(code, 200)
            self.assertIn(b'"dashboardUrl": ""', body)   # a provider's loopback link means nothing remotely
            self.assertEqual(get("/", host=ts + ":443")[0], 200)
            self.assertIn(b"127.0.0.1:", get("/")[2])     # loopback keeps the link
            self.assertEqual(get("/api/state", host=ts, token=tok, extra=https)[0], 200)
            self.assertEqual(get("/api/state", host=ts, extra=https)[0], 401)   # never instead of the token
            self.assertEqual(get("/api/state", host=ts, token=tok, extra="Origin: http://%s\r\n" % ts)[0], 403)
            self.assertEqual(get("/api/state", host=ts, token=tok, extra="Origin: https://evil.ts.net\r\n")[0], 403)
            self.assertEqual(get("/api/state", host=ts, token=tok, extra="Origin: http://127.0.0.1:%d\r\n" % PORT)[0], 403)
            for evil in ("evil.ts.net", ts + ".evil.com", "x." + ts, ts + ":8443"):
                self.assertEqual(get("/", host=evil)[0], 421, evil)
            # serve rewriting Host to loopback: X-Forwarded-Host still marks the request remote
            fwd = "X-Forwarded-Host: %s\r\n" % ts
            self.assertEqual(get("/api/state", token=tok, extra=fwd + https)[0], 200)
            self.assertEqual(get("/api/state", token=tok, extra=fwd + "Origin: http://%s\r\n" % ts)[0], 403)
            self.assertIn(b'"dashboardUrl": ""', get("/", extra=fwd)[2])
            # identity: Tailscale-User-Login on top of the token
            with mock.patch.dict(os.environ, {"PIPER_ALLOWED_TS_USERS": "owner@example.com"}):
                me, other = "Tailscale-User-Login: Owner@example.com\r\n", "Tailscale-User-Login: x@example.com\r\n"
                self.assertEqual(get("/api/state", host=ts, token=tok, extra=https + me)[0], 200)
                self.assertEqual(get("/api/state", host=ts, token=tok, extra=https + other)[0], 403)
                self.assertEqual(get("/api/state", host=ts, token=tok, extra=https)[0], 403)   # a tagged node
                self.assertEqual(get("/api/state", token=tok)[0], 200)   # local requests carry no identity
            raw = json.dumps({}).encode()
            hdr = ("POST /api/no/such/route HTTP/1.1\r\nHost: %s\r\nOrigin: http://%s\r\nAuthorization: Bearer %s\r\n"
                   "Content-Length: %d\r\nConnection: close\r\n\r\n" % (ts, ts, tok, len(raw)))
            self.assertEqual(request(hdr.encode() + raw)[0], 403)
            self.assertEqual(request(hdr.replace("http://", "https://").encode() + raw)[0], 404)
        # Tailscale headers without a configured name: nothing remote
        self.assertEqual(get("/api/state", token=tok, extra="Tailscale-User-Login: owner@example.com\r\n")[0], 403)

    def test_remote_names_are_exact(self):
        for bad in ("*.ts.net", "mac.ts.net:443", "https://mac.ts.net", "mac.ts.net/x", "100.64.0.1",
                    "localhost", "a.localhost", "mac", ".ts.net", "a b.ts.net"):
            with mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": bad}):
                self.assertIsNotNone(piperd.check_remote_names(), bad)
        with mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": "mac.tail-example.ts.net,b.ts.net"}):
            self.assertIsNone(piperd.check_remote_names())
        with mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": ""}):
            self.assertIsNone(piperd.check_remote_names())

    def test_remote_url_has_its_own_revocable_token(self):
        with mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": ""}):
            with self.assertRaises(SystemExit):
                piperd.gui_url(remote=True)
        with mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": "mac.tail-example.ts.net,b.ts.net"}):
            url = piperd.gui_url(remote=True)
            self.assertTrue(url.startswith("https://mac.tail-example.ts.net/#token="), url)
            rtok = url.split("#token=", 1)[1]
            self.assertNotEqual(rtok, common.own_token("gui"))
            self.assertEqual(common.load_tokens()[rtok]["label"], "remote")
            self.assertEqual(piperd.gui_url(remote=True), url)   # stable until revoked
            https = "Origin: https://mac.tail-example.ts.net\r\n"
            self.assertEqual(get("/api/settings", host="mac.tail-example.ts.net", token=rtok, extra=https)[0], 200)
            gui = common.own_token("gui")
            self.assertEqual(common.revoke_token("remote"), 1)
            self.assertEqual(get("/api/state", host="mac.tail-example.ts.net", token=rtok, extra=https)[0], 401)
            self.assertIn(gui, common.load_tokens())   # the host's GUI token stays
            self.assertNotIn(rtok, piperd.gui_url(remote=True))
        self.assertTrue(piperd.gui_url().startswith("http://127.0.0.1:%d/#token=" % PORT))

    def test_listen_backlog_takes_a_burst(self):
        """9.56: behind `tailscale serve` the GUI's module burst opens ~60 connections at once; a
        backlog of 5 reset most of them (502 in the browser). A real listener, 100 simultaneous clients."""
        srv = piperd.Server(("127.0.0.1", 0), piperd.Handler)
        self.assertGreaterEqual(srv.request_queue_size, 128)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port, go, ok, lock = srv.server_address[1], threading.Event(), [], threading.Lock()

        def one():
            go.wait()
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
                    s.sendall(("GET /piper/app.css HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n" % HOST).encode())
                    data = b""
                    while True:
                        c = s.recv(65536)
                        if not c:
                            break
                        data += c
                    if data.startswith(b"HTTP/1.1 200"):
                        with lock:
                            ok.append(1)
            except OSError:
                pass
        ts = [threading.Thread(target=one) for _ in range(100)]
        for t in ts:
            t.start()
        go.set()
        for t in ts:
            t.join()
        self.assertGreaterEqual(len(ok), 95)   # backlog 5: about 10 got through

    def test_api_needs_token(self):
        self.assertEqual(get("/api/state")[0], 401)
        self.assertEqual(get("/api/state", token="wrong")[0], 401)
        code, h, body = get("/api/state", token=self.tok)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["sessions"][0]["id"], "s1")
        self.assertEqual(get("/api/state", token=self.tok, extra="If-None-Match: %s\r\n" % h["etag"])[0], 304)

    def test_browser_signin_open_and_close_require_full_gui_and_never_decide_the_card(self):
        with mock.patch.object(piperd.MANAGER, 'http_auth_open', create=True, return_value={'url':'https://issuer.example/authorize'}) as opened, \
                mock.patch.object(piperd.MANAGER, 'http_auth_browser_closed', create=True, return_value={'ok':True}) as closed, \
                mock.patch.object(piperd.MANAGER, 'decide', create=True) as decide:
            tty = common.own_token('tty')
            for operation, method in [('open',opened),('closed',closed)]:
                self.assertEqual(post('/api/http/auth/a1/' + operation, {}, token=tty)[0], 403)
                method.assert_not_called()
                self.assertEqual(post('/api/http/auth/a1/' + operation, {}, token=self.tok)[0], 200)
                method.assert_called_once_with('a1')
            decide.assert_not_called()

    def test_certificate_secret_requires_gui_and_is_forwarded_only_to_the_waiting_stack(self):
        with mock.patch.object(piperd.MANAGER, 'decide', create=True) as decide:
            tty = common.own_token('tty')
            body = {'approve':True, 'secret':'synthetic-certificate-password'}
            self.assertEqual(post('/api/pending/p1', body, token=tty)[0], 403)
            decide.assert_not_called()
            self.assertEqual(post('/api/pending/p1', body, token=self.tok)[0], 200)
            decide.assert_called_once_with('p1', True, False, secret=body['secret'])

    def test_pending_requires_an_explicit_boolean_and_deny_cannot_grant(self):
        # The web client's api.decide sends a boolean and only adds modifiers to Allow.
        with mock.patch.object(piperd.MANAGER, "decide", create=True) as decide:
            for body in ({"always": True}, {"approve": None}, {"approve": "false"},
                         {"approve": 1}, {"approve": 0}, {"approve": [True]}, {"approve": {"ok": True}}):
                with self.subTest(body=body):
                    self.assertEqual(post("/api/pending/p1", body, token=self.tok)[0], 400)
            decide.assert_not_called()
            body = {"approve": False, "always": True, "session_always": True, "similar_hour": True}
            self.assertEqual(post("/api/pending/p1", body, token=self.tok)[0], 200)
            decide.assert_called_once_with("p1", False, False)

    def test_remote_pending_rejects_ambiguous_decisions_before_forwarding(self):
        import remotes
        token = common.own_token("gui")
        def send(raw):
            header = (f'POST /api/pending/p1 HTTP/1.1\r\nHost: {HOST}\r\nAuthorization: Bearer {token}\r\n'
                      f'X-Piper-Environment: dev\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\n'
                      'Connection: close\r\n\r\n')
            return request(header.encode() + raw)[0]
        with mock.patch.object(remotes, "proxy", return_value={"status": 200, "ctype": "application/json",
                                                               "body": "e30="}) as proxy:
            for raw in (b'{"approve":"false"}', b'{"approve":false,"approve":true}'):
                self.assertEqual(send(raw), 400)
            proxy.assert_not_called()
            self.assertEqual(send(b'{"approve":false,"always":true}'), 200)
            self.assertEqual(json.loads(proxy.call_args.args[3]), {"approve": False})

    def test_pending_session_grant_requires_gui_and_passes_only_a_real_boolean(self):
        with mock.patch.object(piperd.MANAGER, "decide", create=True) as decide:
            for flag in (True, False, "true"):
                self.assertEqual(post("/api/pending/p1", {"approve": True, "session_always": flag}, token=self.tok)[0], 200)
                decide.assert_called_with("p1", True, False, **({"session_always": True} if flag is True else {}))
            decide.reset_mock()
            tty = common.own_token("tty")
            self.assertEqual(post("/api/pending/p1", {"approve": True, "session_always": True}, token=tty)[0], 403)
            decide.assert_not_called()

    def test_state_says_the_theme(self):
        # N1: Settings › Interface › Theme reaches the GUI on the next poll; dark without a policy
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            for policy, want in ((None, "dark"), ({}, "dark"), ({"theme": "light"}, "light"), ({"theme": "indigo"}, "indigo")):
                m.policy = policy
                self.assertEqual(json.loads(get("/api/state", token=self.tok)[2])["gui_flags"]["theme"], want, policy)
        finally:
            m.policy = old

    def test_state_says_the_git_mode(self):
        # the inspector must not show "Full git: locked" when git_mode "hole" runs git_run without an unlock (E11)
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            for policy, want in ((None, True), ({}, True), ({"git_mode": "hole"}, True), ({"git_mode": "guarded"}, False)):
                m.policy = policy
                self.assertIs(json.loads(get("/api/state", token=self.tok)[2])["gui_flags"]["git_hole"], want, policy)
            self.assertEqual(json.loads(get("/api/state", token=self.tok)[2])["pending_gone"], [], "F17: the gone rows ride along")
        finally:
            m.policy = old

    def test_rename_returns_the_canonical_title_for_immediate_gui_refresh(self):
        from types import SimpleNamespace
        from unittest import mock
        renamed = SimpleNamespace(title="Canonical title", title_source="manual")
        with mock.patch.object(piperd.MANAGER, "rename", create=True) as rename, \
                mock.patch.object(piperd.MANAGER, "get", return_value=renamed, create=True):
            code, _, body = post("/api/sessions/s1/title", {"title": "  Canonical   title  "}, token=self.tok)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body), {"ok": True, "title": "Canonical title", "title_source": "manual"})
            rename.assert_called_once_with("s1", "  Canonical   title  ")

    def test_a_looked_at_session_is_told_to_the_manager(self):
        from unittest import mock
        with mock.patch.object(piperd.MANAGER, "saw", create=True) as saw:
            code, _, body = post("/api/sessions/s1/seen", {"since": 12.5}, token=self.tok)
        self.assertEqual((code, json.loads(body)), (200, {"ok": True}))
        saw.assert_called_once_with("s1", 12.5)

    def test_set_aside_for_later_takes_only_a_true_on(self):
        """9.157: POST /api/sessions/<id>/later {on} - anything but JSON true brings it back"""
        from unittest import mock
        with mock.patch.object(piperd.MANAGER, "set_later", return_value=12.5, create=True) as later:
            code, _, body = post("/api/sessions/s1/later", {"on": True}, token=self.tok)
            self.assertEqual((code, json.loads(body)), (200, {"ok": True, "later": 12.5}))
            post("/api/sessions/s1/later", {"on": "yes"}, token=self.tok)
            self.assertEqual(later.call_args_list, [mock.call("s1", True), mock.call("s1", False)])

    def test_state_preserves_known_and_unknown_issue_tracker_availability(self):
        from unittest import mock
        project = {"key": "demo", "title": "demo", "path": "/fixture/demo", "gitlab": [],
                   "github": ["owner/repo"], "exists": True, "source": "projects.json"}
        for availability in (True, False, None):
            with self.subTest(availability=availability), \
                    mock.patch.object(piperd.projects, "load", return_value={"demo": project}), \
                    mock.patch.object(piperd.MANAGER, "issue_tracker", return_value=availability, create=True) as tracker:
                state = json.loads(get("/api/state", token=self.tok)[2])
                self.assertIs(state["projects"][0]["issue_tracker"], availability)
                tracker.assert_called_once_with(project)

    def test_state_names_the_repositories_of_a_project_for_the_links(self):
        from unittest import mock
        rows = {"mapped": {"key": "mapped", "title": "mapped", "path": "/fixture/mapped", "gitlab": [], "github": ["acme/shop"],
                           "exists": True, "source": "projects.json"},
                "found": {"key": "found", "title": "found", "path": "/fixture/found", "gitlab": [], "exists": True, "source": "discovered"}}
        with mock.patch.object(piperd.projects, "load", return_value=rows), \
                mock.patch.object(piperd.MANAGER, "github_hosts", return_value=["github.com"], create=True), \
                mock.patch.object(piperd.MANAGER, "recorded_repo", side_effect=lambda path: "gh:acme/" + path.split("/")[-1], create=True):
            state = json.loads(get("/api/state", token=self.tok)[2])
        self.assertEqual(state["github_hosts"], ["github.com"])
        self.assertEqual([(p["github"], p["repo"]) for p in state["projects"]],
                         [(["acme/shop"], "gh:acme/mapped"), ([], "gh:acme/found")])

    def test_state_skips_repository_links_in_the_local_profile_and_attach(self):
        import extensions
        project = {"key": "shop", "title": "shop", "path": "/fixture/shop", "gitlab": [],
                   "github": ["acme/shop"], "exists": True, "source": "projects.json"}
        for label, local in (("gui", True), ("tty", False)):
            with self.subTest(label=label), mock.patch.object(extensions, "LOCAL_MVP", local), \
                    mock.patch.object(piperd.projects, "load", return_value={"shop": project}), \
                    mock.patch.object(piperd.MANAGER, "recorded_repo", return_value="gh:example.com/acme/shop", create=True) as repo:
                code, _, data = get("/api/state", token=common.own_token(label))
                self.assertEqual(code, 200)
                row = json.loads(data)["projects"][0]
                self.assertEqual((row["github"], row["repo"]), ([], None))
                repo.assert_not_called()

    def test_state_exposes_gitlab_notifications_independently(self):
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            for policy, expected in (({}, True), ({"gitlab_notifications": False}, False),
                                     ({"gitlab_notifications": True}, True)):
                m.policy = policy
                state = json.loads(get("/api/state", token=self.tok)[2])
                self.assertIs(state["gui_flags"]["gitlab_notifications"], expected)
        finally:
            m.policy = old

    def test_state_exposes_files_copy_on_select_on_by_default(self):
        """Files copies a mouse selection like the terminal TUIs unless Settings → Interface turns it off"""
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            for policy, expected in (({}, True), ({"files_copy_on_select": False}, False),
                                     ({"files_copy_on_select": True}, True)):
                m.policy = policy
                state = json.loads(get("/api/state", token=self.tok)[2])
                self.assertIs(state["gui_flags"]["files_copy_on_select"], expected)
        finally:
            m.policy = old

    def test_state_exposes_files_copy_on_select_editor_on_by_default(self):
        """An editable file copies a mouse selection too unless the user makes it a paste target"""
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            for policy, expected in (({}, True), ({"files_copy_on_select_editor": False}, False),
                                     ({"files_copy_on_select_editor": True}, True)):
                m.policy = policy
                state = json.loads(get("/api/state", token=self.tok)[2])
                self.assertIs(state["gui_flags"]["files_copy_on_select_editor"], expected)
        finally:
            m.policy = old

    def test_state_exposes_the_files_keymap_intellij_by_default(self):
        """Files phase 1c: IntelliJ's keys in the Files editor unless Settings → Interface picks Piper classic"""
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            for policy, expected in (({}, "intellij"), ({"files_keymap": "classic"}, "classic"),
                                     ({"files_keymap": "intellij"}, "intellij"), ({"files_keymap": "emacs"}, "intellij")):
                m.policy = policy
                state = json.loads(get("/api/state", token=self.tok)[2])
                self.assertEqual(state["gui_flags"]["files_keymap"], expected)
        finally:
            m.policy = old
        import guard
        import settings
        self.assertEqual(guard.DEFAULT_POLICY["files_keymap"], "intellij")
        field = next(f for f in settings.section("interface").fields if f.key == "files_keymap")
        self.assertEqual([c[0] for c in field.choices], ["intellij", "classic"])

    def test_state_exposes_effective_security_controls(self):
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            m.policy = {"unlocks_required": False, "attestation": False, "l5_action": "off"}
            flags = json.loads(get("/api/state", token=self.tok)[2])["gui_flags"]
            self.assertFalse(flags["commit_requires_review"])   # commit A: Review is optional unless Settings → Git asks
            self.assertFalse(flags["unlocks_required"])
            self.assertFalse(flags["attestation"])
            self.assertFalse(flags["l5_watch"])
        finally:
            m.policy = old

    def test_stack_off_does_not_probe_the_provider(self):
        from unittest import mock
        with mock.patch.object(piperd.features, "on", return_value=False), \
                mock.patch.object(piperd.MANAGER, "_stack_up", return_value=True, create=True) as probe:
            code, _, body = get("/api/state", token=self.tok)
        self.assertEqual(code, 200)
        self.assertFalse(json.loads(body)["stack_up"])
        probe.assert_not_called()
        with mock.patch.object(piperd.features, "on", return_value=True), \
                mock.patch.object(piperd.MANAGER, "_stack_up", return_value=True, create=True):   # an extension's module on
            self.assertTrue(json.loads(get("/api/state", token=self.tok)[2])["stack_up"])

    def test_codex_limits_state_requires_codex_and_usage_features(self):
        original = piperd.features.on
        for usage, codex in ((True, True), (True, False), (False, True), (False, False)):
            switches = {"usage": usage, "codex": codex}
            with mock.patch.object(piperd.features, "on", side_effect=lambda key: switches.get(key, original(key))), \
                    mock.patch.object(piperd.codexlimits, "summary", return_value={"status": "ok"}) as summary:
                code, _, body = get("/api/state", token=self.tok)
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body)["codex_limits"], {"status": "ok"} if usage and codex else None)
                self.assertEqual(summary.call_count, int(usage and codex))

    def test_prod_routes(self):
        t = self.tok
        st = json.loads(get("/api/state", token=t)[2])
        self.assertEqual(st["prod"]["status"], "idle")
        self.assertEqual(st["queue"], {"actions": []})   # the Overview queue (9.16), also with the Feed off
        self.assertEqual(get("/api/prod")[0], 401)
        self.assertEqual(json.loads(get("/api/prod", token=t)[2]), {"status": "idle", "report": None})
        code, _, body = post("/api/prod/run", {}, token=t)
        self.assertEqual((code, json.loads(body)["session"]), (202, "p1"))
        self.assertEqual(post("/api/prod/run", {"mode": "x"}, token=t)[0], 409)
        self.assertEqual(post("/api/prod/nonsense", {}, token=t)[0], 404)

    def test_workbench_routes(self):
        t = self.tok
        self.assertEqual(get("/api/fs/list?project=team-x/app&path=src")[0], 401)
        code, _, body = get("/api/fs/read?project=team-x%2Fapp&path=src%2FA.java", token=t)
        self.assertEqual((code, json.loads(body)), (200, {"op": "read"}))
        self.assertIn(("fs", "team-x/app", "read", "src/A.java"), piperd.MANAGER.created)
        self.assertEqual(get("/api/fs/read?project=team-x%2Fapp&path=secret", token=t)[0], 404)
        # file content (a file hidden from Claude included, 2026-10-07): the full GUI token only, never `piper attach`'s
        tty, pj = common.mint_token("tty"), "project=team-x%2Fapp"
        for path in ("/api/fs/read?project=team-x%2Fapp&path=src%2FA.java", "/api/fs/list?project=team-x%2Fapp&path=src",
                     "/api/fs/grep?project=team-x%2Fapp&q=x", "/api/fs/marks?%s&path=a" % pj, "/api/git/show?%s&commit=abcd" % pj,
                     "/api/git/diff?%s&path=a" % pj, "/api/idea/problems?%s&path=a" % pj, "/api/sessions/s1/git",
                     "/api/sessions/s1/git?diff=a", "/api/sessions/s1/turn?from=t1&to=t2&diff=.", "/api/sessions/s1/turns",
                     "/api/git/status?%s" % pj,
                     # S6: what holds file content too - `piper attach` uses /api/state, POST /api/sessions, /ws only
                     "/api/sessions/s1/conversation", "/api/conversations/search?q=abc", "/api/sessions/s1/diagnostics",
                     "/api/stack/logs?%s&service=app" % pj, "/api/stack/job?%s&id=abcdef123456" % pj,
                     "/api/http/runs?%s&path=a.http" % pj, "/api/http/run?id=x",
                     # review 2026-10-08: raw inbox / GitLab text (L1), the Feed's card bodies, a comment draft
                     "/api/inbox", "/api/inbox/item?key=x", "/api/feed", "/api/feed/chat", "/api/sessions/s1/draft",
                     "/api/gitlab/issues?%s" % pj, "/api/gitlab/issue?%s&iid=1" % pj,
                     "/api/http/envs?%s&path=a.http" % pj, "/api/http/files?%s" % pj):
            self.assertEqual(get(path, token=tty)[0], 403, path)
        self.assertEqual(get("/api/idea/status", token=tty)[0], 200)
        self.assertEqual(get("/api/state", token=tty)[0], 200)
        card = {"id": "c1", "session": "s1", "title": "app", "kind": "db_write", "summary": "UPDATE ...",
                "payload": {"card": {"sample": [["jan@example.com"]]}}}
        with mock.patch.object(piperd.MANAGER, "pending_list", lambda: [card], create=True):
            pend = json.loads(get("/api/state", token=tty)[2])["pending"]
            self.assertEqual(pend, [{"id": "c1", "session": "s1", "title": "app", "kind": "db_write"}])   # attach rings only
            self.assertIn("payload", json.loads(get("/api/state", token=t)[2])["pending"][0])
        st = json.loads(get("/api/state", token=tty)[2])   # no GitLab text / Feed for attach (L1: raw since 2026-10-08)
        self.assertEqual([st[k] for k in ("inbox", "prod", "feed", "queue")], [{}, {}, {}, {}])
        code, _, body = get("/api/fs/list?project=team-x%2Fnope", token=t)
        self.assertEqual((code, json.loads(body)["error"]), (404, "unknown project 'team-x/nope'"))   # not "unknown: unknown"
        code, _, body = get("/api/fs/read?project=team-x%2Fapp&path=a&offset=abc", token=t)
        self.assertEqual((code, json.loads(body)["error"]), (400, "invalid offset"))
        # K13: a file too large or binary exists - 413 / 415, not 404
        self.assertEqual(get("/api/fs/read?project=team-x%2Fapp&path=big.log", token=t)[0], 413)
        self.assertEqual(get("/api/fs/read?project=team-x%2Fapp&path=a.png", token=t)[0], 415)
        # K2: the git status of a project without a session
        code, _, body = get("/api/git/status?project=team-x%2Fapp", token=t)
        self.assertEqual((code, json.loads(body)["branch"]), (200, "main"))
        self.assertEqual(get("/api/git/status?project=team-x%2Fnope", token=t)[0], 404)
        self.assertEqual(get("/api/fs/read?project=team-x%2Fapp&path=a&limit=1.5", token=t)[0], 400)
        self.assertEqual(get("/api/gitlab/issues?project=team-x%2Fapp", token=t)[0], 503)
        self.assertEqual(json.loads(get("/api/gitlab/issue?project=team-x%2Fapp&iid=7", token=t)[2]), {"iid": 7})
        code, _, body = get("/api/gitlab/issue?project=team-x%2Fapp&iid=x", token=t)
        self.assertEqual((code, json.loads(body)["error"]), (400, "invalid iid"))
        self.assertEqual(get("/api/audit?limit=x", token=t)[0], 400)
        self.assertEqual(get("/api/sessions/s1/conversation", token=t)[0], 200)
        self.assertEqual(get("/api/sessions/zz/conversation", token=t)[0], 404)
        self.assertEqual(get("/api/conversations/search?q=a", token=t)[0], 409)
        self.assertEqual(json.loads(get("/api/board", token=t)[2])["cards"][0]["id"], "s1")
        ev = json.loads(get("/api/audit?session=s1&limit=5", token=t)[2])["events"]
        self.assertEqual(ev, [{"event": "x", "session": "s1", "limit": 5}])
        self.assertEqual(post("/api/sessions/s1/send", {"text": "hi"})[0], 401)
        self.assertEqual(post("/api/sessions/s1/send", {"text": "hi"}, token=t)[0], 200)
        self.assertIn(("send", "s1", "hi"), piperd.MANAGER.created)
        with mock.patch.object(piperd.MANAGER, "send", return_value=False) as submit:
            status, _, reply = post("/api/sessions/s1/send", {"text": "later", "run": "selected"}, token=t)
            self.assertEqual(status, 409)
            self.assertIn(b"terminal", reply)
            submit.assert_called_once_with("s1", "later", expected_run="selected")
        self.assertEqual(post("/api/sessions/s1/send", {"text": ""}, token=t)[0], 409)
        self.assertEqual(post("/api/sessions/zz/send", {"text": "hi"}, token=t)[0], 404)
        self.assertEqual(post("/api/sessions/s1/allow", {"domain": "gitlab.com"}, token=t)[0], 409)
        self.assertEqual(post("/api/sessions/s1/allow", {"domain": "x.example"}, token=t)[0], 200)
        self.assertEqual(post("/api/sessions/s1/send", {"text": "hi"}, token=t, origin="http://evil.example")[0], 403)

    def test_blob_requires_gui_and_opt_in(self):
        url = "/api/fs/blob?project=team-x/app&path=src/A.java&tree=HEAD"
        self.assertEqual(get(url)[0], 401)
        self.assertEqual(get(url, token=common.mint_token("tty"))[0], 403)
        from unittest import mock
        with mock.patch.object(piperd.MANAGER, "fs_blob", return_value={"state": "text", "text": "ok"}, create=True) as blob:
            code, _, body = get(url, token=self.tok)
            self.assertEqual((code, json.loads(body)["text"]), (200, "ok"))
            blob.assert_called_once_with("team-x/app", "src/A.java", "HEAD", "")

    def test_review_routes_and_commits_require_gui_and_opt_in(self):
        from unittest import mock
        routes = [("/review?scope=turn&n=2", "review_files", ("s1", "turn", 2)),
                  ("/review/blob?review=r&path=a&side=left", "review_blob", ("s1", "r", "a", "left")),
                  ("/review/check?review=r", "review_check", ("s1", "r", "")),
                  ("/review/check?review=r&path=a", "review_check", ("s1", "r", "a")),
                  ("/review/history?review=r&path=a", "review_history", ("s1", "r", "a"))]
        routes.append(("/review/revert?n=3", "turn_revert_preview", ("s1", 3, "")))
        tty = common.mint_token("tty")
        for suffix, method, args in routes:
            url = "/api/sessions/s1" + suffix
            self.assertEqual(get(url)[0], 401)
            self.assertEqual(get(url, token=tty)[0], 403)
            with mock.patch.object(piperd.MANAGER, method, return_value={"ok": True}, create=True) as call:
                self.assertEqual(get(url, token=self.tok)[0], 200)
                call.assert_called_once_with(*args)
        body = {"message": "reviewed", "files": ["a"], "reviewed": {"review": "r"}}
        with mock.patch.object(piperd.MANAGER, "git_commit", return_value={"commit": "abc"}) as call:
            self.assertEqual(post("/api/sessions/s1/git/commit", body, token=tty)[0], 403)
            call.assert_not_called()
            self.assertEqual(post("/api/sessions/s1/git/commit", body, token=self.tok)[0], 200)
            call.assert_called_once_with("s1", "reviewed", ["a"], body["reviewed"])

    def test_review_action_routes_require_gui_and_opt_in(self):
        from unittest import mock
        import reviewactions
        tty = common.mint_token("tty")
        body = {"review": "r", "path": "a", "text": None, "sha": "version"}
        routes = [("stage", "review_stage", ("s1", "r", "a"), 200),
                  ("unstage", "review_unstage", ("s1", "r", "a"), 200),
                  ("write", "review_write", ("s1", "r", "a", None, "version"), 200),
                  ("dispatch", "review_dispatch", ("s1", body), 202),
                  ("done", "review_done", ("s1",), 200),
                  ("revert", "turn_revert", ("s1", 0, "", ""), 200)]
        for suffix, method, args, success in routes:
            url = "/api/sessions/s1/review/" + suffix
            self.assertEqual(post(url, body)[0], 401)
            with mock.patch.object(piperd.MANAGER, method, return_value={"ok": True}, create=True) as call:
                self.assertEqual(post(url, body, token=tty)[0], 403)
                call.assert_not_called()
                self.assertEqual(post(url, body, token=self.tok)[0], success)
                call.assert_called_once_with(*args)
        with mock.patch.object(piperd.MANAGER, "turn_revert", side_effect=ValueError("Stop the turn first (Esc)"), create=True):
            code, _, content = post("/api/sessions/s1/review/revert", {"n": 3, "current": "snapshot"}, token=self.tok)
            self.assertEqual(code, 409)
            self.assertIn(b"Stop the turn first", content)
        with mock.patch.object(piperd.MANAGER, "review_diff", return_value="example diff", create=True) as diff:
            self.assertEqual(get("/api/sessions/s1/review/diff?review=r", token=tty)[0], 403)
            diff.assert_not_called()
            self.assertEqual(get("/api/sessions/s1/review/diff?review=r", token=self.tok)[0], 200)
            diff.assert_called_once_with("s1", "r")
        url = "/api/sessions/s1/review/config"
        with mock.patch.object(reviewactions, "load", return_value=[{"id": "custom"}]) as config:
            self.assertEqual(get(url, token=tty)[0], 403)
            config.assert_not_called()
            code, _, payload = get(url, token=self.tok)
            self.assertEqual((code, json.loads(payload)), (200, {"actions": [{"id": "custom"}]}))

    def test_workbench97_routes(self):
        t, pj = self.tok, "project=team-x%2Fapp"
        code, _, body = get("/api/fs/marks?%s&path=src/A.java" % pj, token=t)
        self.assertEqual((code, json.loads(body)["added"]), (200, [[1, 2]]))
        self.assertEqual(get("/api/fs/marks?%s&path=secret.txt" % pj, token=t)[0], 404)
        self.assertEqual(get("/api/fs/marks?%s&path=src/A.java" % pj)[0], 401)
        self.assertEqual(json.loads(get("/api/fs/symbols?%s&name=Foo" % pj, token=t)[2])["symbols"], [{"name": "Foo"}])
        self.assertEqual(get("/api/fs/symbols?%s" % pj, token=t)[0], 409)
        code, h, body = get("/api/fs/raw?%s&path=img/a.png" % pj, token=t)
        self.assertEqual((code, h["content-type"], body[:4]), (200, "image/png", b"\x89PNG"))
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertIn("sandbox", h["content-security-policy"])
        self.assertEqual(get("/api/fs/raw?%s&path=a.txt" % pj, token=t)[0], 409)
        self.assertEqual(get("/api/fs/raw?%s&path=secret.png" % pj, token=t)[0], 404)
        self.assertEqual(get("/api/fs/read?%s&path=src" % pj, token=t)[0], 200)        # the generic fs routes stay
        code, h, body = get("/api/git/diff?%s&path=src/A.java" % pj, token=t)
        self.assertEqual((code, h["content-type"], body), (200, "text/plain; charset=utf-8", b"diff --git a/src/A.java b/src/A.java\n"))
        self.assertEqual(get("/api/git/diff?%s&path=secret" % pj, token=t)[0], 404)
        self.assertEqual(json.loads(get("/api/git/log?%s&n=7" % pj, token=t)[2])["commits"][0]["n"], 7)
        self.assertEqual(get("/api/git/log?%s&n=x" % pj, token=t)[0], 400)
        self.assertEqual(get("/api/stack/logs?%s&service=db&tail=x" % pj, token=t)[0], 400)
        self.assertEqual(get("/api/idea/symbol?%s&path=a&line=3&col=c" % pj, token=t)[0], 400)
        self.assertEqual(get("/api/git/blame?%s&path=secret" % pj, token=t)[0], 404)
        self.assertEqual(json.loads(get("/api/git/graph?%s&n=3" % pj, token=t)[2])["lines"], ["* x 3"])
        self.assertEqual(get("/api/git/show?%s&commit=abcd" % pj, token=t)[2], b"commit abcd\n")
        self.assertEqual(get("/api/git/show?%s&commit=0000" % pj, token=t)[0], 409)
        self.assertEqual(json.loads(get("/api/git/ci?%s" % pj, token=t)[2])["branch"], "main")
        self.assertEqual(json.loads(get("/api/git/mr-draft?%s&target=dev" % pj, token=t)[2])["target"], "dev")
        self.assertEqual(get("/api/git/nope?%s" % pj, token=t)[0], 404)
        self.assertIsNone(json.loads(get("/api/stack?%s" % pj, token=t)[2])["stack"])
        self.assertEqual(get("/api/stack/logs?%s&service=db&tail=5" % pj, token=t)[2], b"log db 5\n")
        self.assertEqual(json.loads(get("/api/stack/job?%s&id=abcdef123456&offset=4" % pj, token=t)[2])["offset"], 7)
        self.assertEqual(get("/api/stack/job?%s&id=ffffff000000" % pj, token=t)[0], 404)
        self.assertEqual(get("/api/stack/job?%s&id=abcdef123456&offset=x" % pj, token=t)[0], 400)
        self.assertEqual(json.loads(get("/api/sessions/s1/turns", token=t)[2])["turns"], [{"n": 1}])
        self.assertEqual(get("/api/sessions/zz/turns", token=t)[0], 404)
        self.assertEqual(json.loads(get("/api/sessions/s1/turn?from=t1", token=t)[2])["to"], "now")
        self.assertEqual(get("/api/sessions/s1/turn?from=bad", token=t)[0], 409)
        self.assertEqual(get("/api/sessions/s1/turn?from=t1&to=t2&diff=.", token=t)[2], b"turn diff .\n")
        self.assertEqual(get("/api/sessions/s1/diagnostics", token=t)[0], 200)
        self.assertFalse(json.loads(get("/api/idea/status", token=t)[2])["available"])
        self.assertEqual(get("/api/idea/problems?%s&path=secret" % pj, token=t)[0], 404)
        self.assertEqual(json.loads(get("/api/idea/symbol?%s&path=a&line=3&col=4" % pj, token=t)[2])["info"], "3:4")
        self.assertEqual(json.loads(get("/api/usage", token=t)[2])["total"]["input"], 0)
        self.assertIn("img-src 'self' data: blob:", get("/")[1]["content-security-policy"])

    def test_db_grid_posts_accept_original_and_changed_long_cells(self):
        # Optimistic edits carry both versions. This is the audited 600003-byte
        # cell, plus JSON escapes, through the real HTTP handler rather than a UI stand-in.
        for path, method in (('/api/db/execute', 'db_gui_execute'), ('/api/db/tx', 'db_gui_tx')):
            statements = [{'sql': 'UPDATE t SET value = %s WHERE id = %s AND value = %s',
                           'params': ['x' * 600003, 1, 'y' * 600003], 'expect_rowcount': 1}]
            with self.subTest(path=path), mock.patch.object(piperd.MANAGER, method, create=True,
                                                           return_value={'committed': True}) as call:
                code, _, _ = post(path, {'project': 'team-x/app', 'connection': 'local',
                                         'op': 'execute', 'statements': statements}, self.tok)
                self.assertEqual(code, 200)
                self.assertIn(statements, call.call_args.args)
            header = ('POST %s HTTP/1.1\r\nHost: %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n'
                      % (path, HOST, (14 << 20) + 1))
            self.assertEqual(request(header.encode())[0], 413)

    def test_db_routes_forward_write_acknowledgement_identity(self):
        for path, method in (("/api/db/execute", "db_gui_execute"), ("/api/db/tx", "db_gui_tx")):
            with self.subTest(path=path), mock.patch.object(piperd.MANAGER, method, create=True,
                                                           return_value={"committed": True}) as invoke:
                body = {"project": "team-x/app", "connection": "local", "op": "commit",
                        "statements": ["SELECT 1"], "tx": "console", "operation_id": "ack-id", "retry": True}
                self.assertEqual(post(path, body, self.tok)[0], 200)
                self.assertEqual(invoke.call_args.args[-2:], ("ack-id", True))

    def test_db_connection_test_uses_ephemeral_probe_and_gui_scope(self):
        draft = {'name': 'local', 'host': 'localhost', 'agent_enabled': True}
        with mock.patch.object(piperd.MANAGER, 'db_gui_test', create=True,
                               return_value={'ok': True}) as probe:
            body = {'project': 'team-x/app', 'connection': draft, 'password': 'synthetic-password'}
            self.assertEqual(post('/api/db/test', body, self.tok)[0], 200)
            probe.assert_called_once_with('team-x/app', draft, 'synthetic-password')
            probe.reset_mock()
            self.assertEqual(post('/api/db/test', body)[0], 401)
            self.assertEqual(post('/api/db/test', body, common.own_token('tty'))[0], 403)
            self.assertEqual(post('/api/db/test', {'connection': []}, self.tok)[0], 409)
            probe.assert_not_called()

    def test_stack_overview_routes_require_full_gui_scope(self):
        with mock.patch.object(piperd.MANAGER, 'stack_overview', create=True,
                               return_value={'supported': True, 'stacks': []}) as inventory, \
                mock.patch.object(piperd.MANAGER, 'stack_overview_job', create=True,
                                  return_value={'id': 'abcdef', 'state': 'done'}) as job, \
                mock.patch.object(piperd.MANAGER, 'stack_stop_all', create=True,
                                  return_value={'ok': True, 'results': []}) as stop:
            for token in (common.own_token('tty'),):
                self.assertEqual(get('/api/stack/overview', token=token)[0], 403)
                self.assertEqual(get('/api/stack/overview-job?root=/tmp/example&id=abcdef', token=token)[0], 403)
                self.assertEqual(post('/api/stack/stop-all', {'roots': ['/tmp/example']}, token)[0], 403)
            inventory.assert_not_called()
            job.assert_not_called()
            stop.assert_not_called()
            self.assertEqual(json.loads(get('/api/stack/overview', token=self.tok)[2])['stacks'], [])
            self.assertEqual(get('/api/stack/overview-job?root=/tmp/example&id=abcdef', token=self.tok)[0], 200)
            job.assert_called_once_with('/tmp/example', 'abcdef')
            self.assertEqual(post('/api/stack/stop-all', {'roots': ['/tmp/example']}, self.tok)[0], 200)
            stop.assert_called_once_with(['/tmp/example'])

    def test_external_files_routes_require_full_gui_scope(self):
        with mock.patch.object(piperd.MANAGER, "fs_target", create=True, return_value={"kind": "file", "path": "/tmp/notes.md"}) as target, \
                mock.patch.object(piperd.MANAGER, "fs_external", create=True, return_value={"external": True, "lines": ["1\tHello"]}) as read, \
                mock.patch.object(piperd.MANAGER, "fs_external_download", create=True, return_value=("application/octet-stream", b"\x00artifact")) as download:
            for route in ("target", "external", "external-download"):
                url = "/api/fs/%s?path=%%2Ftmp%%2Fnotes.md" % route
                self.assertEqual(get(url)[0], 401)
                self.assertEqual(get(url, token=common.own_token("tty"))[0], 403)
            target.assert_not_called()
            read.assert_not_called()
            download.assert_not_called()
            self.assertEqual(get("/api/fs/target?path=%2Ftmp%2Fnotes.md", token=self.tok)[0], 200)
            self.assertEqual(get("/api/fs/external?path=%2Ftmp%2Fnotes.md", token=self.tok)[0], 200)
            target.assert_called_once_with("/tmp/notes.md")
            read.assert_called_once_with("/tmp/notes.md", "")
            self.assertEqual(get("/api/fs/external?path=%2Ftmp%2Fnotes.md&root=%2Ftmp", token=self.tok)[0], 200)
            read.assert_called_with("/tmp/notes.md", "/tmp")
            code, headers, data = get("/api/fs/external-download?path=%2Ftmp%2Fnotes.md&root=%2Ftmp", token=self.tok)
            self.assertEqual((code, data), (200, b"\x00artifact"))
            self.assertEqual(headers["content-type"], "application/octet-stream")
            download.assert_called_once_with("/tmp/notes.md", "/tmp")

    def test_external_roots_and_transfer_require_full_gui_scope(self):
        """An external root key in the Files routes goes to workbench.ext_* - behind the full GUI token only;
        the transfer route too. `piper attach`'s token: 403, nothing called."""
        import contextlib
        from urllib.parse import quote
        key = "external:/tmp/acme docs"
        q = "project=" + quote(key, safe="")
        values = {"ext_fs": {"entries": [], "external": True}, "ext_raw": ("image/png", b"\x89PNG"), "ext_download": b"\0bytes",
                  "ext_write": {"sha": "new"}, "ext_create": {"path": "a"}, "ext_rename": {"from": "a", "to": "b"},
                  "ext_delete": {"trash": "t"}, "ext_restore": {"path": "a"}, "fs_transfer": {"path": "a", "files": 1}}
        with contextlib.ExitStack() as stack:
            mocks = {n: stack.enter_context(mock.patch.object(piperd.MANAGER, n, create=True, return_value=v))
                     for n, v in values.items()}
            gets = ["/api/fs/list?" + q, "/api/fs/read?%s&path=a.md" % q, "/api/fs/files?" + q, "/api/fs/grep?%s&q=x" % q,
                    "/api/fs/raw?%s&path=a.png" % q, "/api/fs/download?%s&path=a.bin" % q]
            posts = [("/api/fs/write", {"project": key, "path": "a", "text": "x", "sha": "0" * 64}),
                     ("/api/fs/create", {"project": key, "path": "a", "kind": "file"}),
                     ("/api/fs/rename", {"project": key, "from": "a", "to": "b"}),
                     ("/api/fs/delete", {"project": key, "path": "a"}),
                     ("/api/fs/restore", {"project": key, "trash": "20260101-000000-00000000"}),
                     ("/api/fs/transfer", {"from": {"project": key, "path": "a"}, "to": {"project": "team-x/app", "dir": ""},
                                           "mode": "move", "conflict": "keep-both", "dry": True})]
            tty = common.own_token("tty")
            for url in gets:
                self.assertEqual(get(url)[0], 401, url)
                self.assertEqual(get(url, token=tty)[0], 403, url)
            for path, body in posts:
                self.assertEqual(post(path, body)[0], 401, path)
                self.assertEqual(post(path, body, tty)[0], 403, path)
            for n, mk in mocks.items():
                mk.assert_not_called()
            for url in gets:
                self.assertEqual(get(url, token=self.tok)[0], 200, url)
            for path, body in posts:
                self.assertEqual(post(path, body, self.tok)[0], 200, path)
            self.assertEqual([c.args[1] for c in mocks["ext_fs"].call_args_list], ["list", "read", "files", "grep"])
            self.assertEqual(mocks["ext_fs"].call_args_list[0].args[0], key)
            mocks["ext_raw"].assert_called_once_with(key, "a.png")
            mocks["ext_download"].assert_called_once_with(key, "a.bin")
            mocks["ext_write"].assert_called_once_with(key, "a", "x", "0" * 64)
            mocks["ext_create"].assert_called_once_with(key, "a", "file", None)
            mocks["ext_rename"].assert_called_once_with(key, "a", "b")
            mocks["ext_delete"].assert_called_once_with(key, "a")
            mocks["ext_restore"].assert_called_once_with(key, "20260101-000000-00000000")
            mocks["fs_transfer"].assert_called_once_with({"project": key, "path": "a"}, {"project": "team-x/app", "dir": ""},
                                                         "move", "keep-both", None, True)
            # a project key still goes to the project methods
            self.assertEqual(post("/api/fs/transfer", {"from": {"project": "team-x/app", "path": "a"},
                                                       "to": {"project": key, "dir": "x"}}, self.tok)[0], 200)
            mocks["fs_transfer"].assert_called_with({"project": "team-x/app", "path": "a"}, {"project": key, "dir": "x"},
                                                    "copy", "fail", None, False)

    def test_workbench97_posts(self):
        t = self.tok
        self.assertEqual(post("/api/fs/write", {"project": "team-x/app", "path": "a", "text": "x\n", "sha": "ok"})[0], 401)
        code, _, body = post("/api/fs/write", {"project": "team-x/app", "path": "a", "text": "x\n", "sha": "ok"}, t)
        self.assertEqual((code, json.loads(body)["sha"]), (200, "new"))
        self.assertEqual(post("/api/fs/write", {"project": "team-x/app", "path": "a", "text": "x", "sha": "old"}, t)[0], 409)
        self.assertEqual(post("/api/fs/write", {"project": "team-x/app", "path": "secret", "text": "x", "sha": "ok"}, t)[0], 404)
        self.assertEqual(post("/api/fs/write", {"project": "team-x/nope", "path": "a", "text": "x", "sha": "ok"}, t)[0], 404)
        self.assertEqual(post("/api/fs/write", {"project": "team-x/app", "path": "a", "text": "x\n", "sha": "ok"},
                              common.mint_token("tty"))[0], 403)
        big = "y" * (3 << 20)   # more than the 1 MiB JSON cap of the other routes, the Manager bounds the text
        self.assertEqual(post("/api/fs/write", {"project": "team-x/app", "path": "a", "text": big, "sha": "ok"}, t)[0], 200)
        for path, n in (("/api/sessions/s1/send", 2 << 20), ("/api/fs/write", (6 << 20) + 1)):
            hdr = ("POST %s HTTP/1.1\r\nHost: %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % (path, HOST, n))
            self.assertEqual(request(hdr.encode())[0], 413, path)
        self.assertEqual(post("/api/git/mr", {"project": "team-x/app", "title": "T", "draft": True}, t)[0], 200)
        self.assertIn(("mr", "T", True), piperd.MANAGER.created)
        self.assertEqual(post("/api/git/mr", {"project": "team-x/app", "title": "unpushed"}, t)[0], 409)
        self.assertEqual(post("/api/git/mr", {"project": "team-x/other", "title": "T"}, t)[0], 403)
        self.assertEqual(json.loads(post("/api/stack/restart", {"project": "team-x/app", "service": "db"}, t)[2]),
                         {"ok": True, "job": "j1"})
        self.assertEqual(post("/api/stack/restart", {"project": "team-x/app", "service": "bad name"}, t)[0], 409)
        self.assertEqual(json.loads(post("/api/stack/action", {"project": "team-x/app", "verb": "stop", "service": "db"}, t)[2])["job"]["verb"], "stop")
        self.assertEqual(post("/api/stack/action", {"project": "team-x/app", "verb": "purge"}, t)[0], 409)
        self.assertTrue(json.loads(post("/api/stack/cancel", {"project": "team-x/app", "id": "abcdef123456"}, t)[2])["signalled"])
        # a worktree's own stack - the choice and "Set up and start"
        self.assertEqual(json.loads(post("/api/stack/mode", {"project": "team-x/app", "mode": "own"}, t)[2])["mode"], "own")
        self.assertEqual(post("/api/stack/mode", {"project": "team-x/app", "mode": "x"}, t)[0], 409)
        self.assertEqual(json.loads(post("/api/stack/setup", {"project": "team-x/app"}, t)[2])["job"]["verb"], "worktree_adopt")
        # F-STACK 2026-10-07: `piper attach`'s terminals-only token restarted / downed host containers
        with open(common.TOKENS_FILE, "a") as f:
            f.write("scoped-stack\tsession:s1\thook\n")
        for path, b in (("/api/stack/restart", {"project": "team-x/app", "service": "db"}),
                        ("/api/stack/action", {"project": "team-x/app", "verb": "down"}),
                        ("/api/stack/mode", {"project": "team-x/app", "mode": "own"}),
                        ("/api/stack/setup", {"project": "team-x/app"}),
                        ("/api/stack/cancel", {"project": "team-x/app", "id": "abcdef123456"})):
            self.assertEqual(post(path, b, common.own_token("tty"))[0], 403, path)
            self.assertEqual(post(path, b, "scoped-stack")[0], 403, path)
        self.assertEqual(get("/api/stack?project=team-x%2Fapp", token=common.own_token("tty"))[0], 200)   # reading stays
        self.assertEqual(post("/api/fs/write", {"project": "team-x/app"}, t, origin="http://evil.example")[0], 403)

    def test_fs_upload_takes_raw_bytes_behind_the_gui_token(self):
        """Files drag & drop: POST /api/fs/upload carries the dropped file's raw bytes (query: project, path,
        conflict); 409 + code conflict for a taken name, 413 past 50 MiB unread, 401 / 403 without the GUI token."""
        def raw_post(path, data, token=None):
            hdr = "POST %s HTTP/1.1\r\nHost: %s\r\nContent-Type: application/octet-stream\r\nContent-Length: %d\r\n" % (path, HOST, len(data))
            if token:
                hdr += "Authorization: Bearer %s\r\n" % token
            return request((hdr + "Connection: close\r\n\r\n").encode() + data)
        seen = []
        def upload(key, path, data, conflict="fail"):
            seen.append((key, path, data, conflict))
            if path == "taken.png":
                raise ValueError("taken.png already exists")
            return {"path": path, "sha": "s"}
        url = "/api/fs/upload?project=team-x%2Fapp&path=img%2Flogo.png&conflict=keep-both"
        with mock.patch.object(piperd.MANAGER, "fs_upload", create=True, side_effect=upload):
            code, _, body = raw_post(url, b"\x89PNG\0\xff", self.tok)
            self.assertEqual((code, json.loads(body)), (200, {"path": "img/logo.png", "sha": "s"}))
            self.assertEqual(seen[-1], ("team-x/app", "img/logo.png", b"\x89PNG\0\xff", "keep-both"))
            code, _, body = raw_post("/api/fs/upload?project=team-x%2Fapp&path=taken.png", b"x", self.tok)
            self.assertEqual((code, json.loads(body)["code"]), (409, "conflict"))
            n = len(seen)
            self.assertEqual(raw_post(url, b"x")[0], 401)
            self.assertEqual(raw_post(url, b"x", common.own_token("tty"))[0], 403)
            hdr = "POST %s HTTP/1.1\r\nHost: %s\r\nAuthorization: Bearer %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % (
                url, HOST, self.tok, (50 << 20) + 1)
            self.assertEqual(request(hdr.encode())[0], 413)   # refused before the body is read
            self.assertEqual(len(seen), n)

    def test_file_operations_and_file_turns(self):
        """-L9: the routes, the `*` GUI token, 404 hidden / 409 refused / 400 bad query."""
        t, pj = self.tok, "project=team-x/app"
        code, _, body = post("/api/fs/create", {"project": "team-x/app", "path": "n.txt", "kind": "file", "text": "x"}, t)
        self.assertEqual((code, json.loads(body)), (200, {"path": "n.txt", "sha": "s"}))
        self.assertIn(("create", "n.txt", "file", "x"), piperd.MANAGER.created)
        self.assertEqual(post("/api/fs/create", {"project": "team-x/app", "path": "exists", "kind": "file"}, t)[0], 409)
        self.assertEqual(json.loads(post("/api/fs/scratch", {"project": "team-x/app", "ext": "sql"}, t)[2]),
                         {"path": "development/scratch/scratch.sql", "sha": "s"})
        self.assertEqual(post("/api/fs/scratch", {"project": "team-x/app", "ext": "exe"}, t)[0], 409)
        self.assertEqual(post("/api/fs/create", {"project": "team-x/app", "path": "secret", "kind": "dir"}, t)[0], 404)
        self.assertEqual(json.loads(post("/api/fs/rename", {"project": "team-x/app", "from": "a", "to": "b"}, t)[2]),
                         {"from": "a", "to": "b"})
        self.assertEqual(post("/api/fs/rename", {"project": "team-x/app", "from": "a", "to": "secret/x"}, t)[0], 404)
        self.assertEqual(json.loads(post("/api/fs/delete", {"project": "team-x/app", "path": "a"}, t)[2])["trash"],
                         "20261006-120000-0123abcd")
        self.assertEqual(post("/api/fs/restore", {"project": "team-x/app", "trash": "20261006-120000-0123abcd"}, t)[0], 200)
        self.assertEqual(post("/api/fs/restore", {"project": "team-x/app", "trash": "../x"}, t)[0], 404)
        self.assertEqual(post("/api/fs/delete", {"project": "team-x/nope", "path": "a"}, t)[0], 404)
        big = "y" * (3 << 20)   # create takes 2 MiB of text like write (the 6 MiB JSON cap)
        self.assertEqual(post("/api/fs/create", {"project": "team-x/app", "path": "b", "kind": "file", "text": big}, t)[0], 200)
        # a token without the GUI's full scope (a session's, `piper attach`'s) never writes here
        with open(common.TOKENS_FILE, "a") as f:
            f.write("scoped-ops\tsession:s1\thook\n")
        n = len(piperd.MANAGER.created)
        for path, b in (("/api/fs/create", {"project": "team-x/app", "path": "z", "kind": "file"}),
                        ("/api/fs/scratch", {"project": "team-x/app", "ext": "sql"}),
                        ("/api/fs/rename", {"project": "team-x/app", "from": "a", "to": "z"}),
                        ("/api/fs/delete", {"project": "team-x/app", "path": "a"}),
                        ("/api/fs/restore", {"project": "team-x/app", "trash": "20261006-120000-0123abcd"})):
            self.assertEqual(post(path, b, "scoped-ops")[0], 403, path)
            self.assertEqual(post(path, b, common.own_token("tty"))[0], 403, path)
            self.assertEqual(post(path, b)[0], 401, path)
        self.assertEqual(len(piperd.MANAGER.created), n)
        r = json.loads(get("/api/sessions/s1/turns/file?path=src/A.java", token=t)[2])
        self.assertEqual(r, {"turns": [{"index": 0, "add": 1, "del": 0}], "diff_path": "src/A.java"})
        self.assertEqual(get("/api/sessions/s1/turns/file?path=secret", token=t)[0], 404)
        self.assertEqual(get("/api/sessions/zz/turns/file?path=a", token=t)[0], 404)

    def test_cross_origin_post_refused(self):
        self.assertEqual(post("/api/sessions", {"project": "x"}, self.tok, origin="http://evil.example")[0], 403)
        code, _, body = post("/api/sessions", {"project": "x", "task": "t"}, self.tok, origin="http://" + HOST)
        self.assertEqual(code, 202)
        self.assertEqual(piperd.MANAGER.created[-1], ("x", "t", "gui"))
        self.assertEqual(post("/api/sessions", {"project": "nope"}, self.tok)[0], 404)
        self.assertEqual(post("/api/sessions", {"project": "x", "agent": "codex"}, self.tok)[0], 202)
        self.assertEqual(piperd.MANAGER.created[-1], ("x", "", "gui", "codex"))

    def test_origin_tty_and_gui_polled(self):
        """`piper attach` creates sessions as origin tty, and its polling is not the GUI's."""
        post("/api/sessions", {"project": "x", "origin": "tty"}, self.tok)
        self.assertEqual(piperd.MANAGER.created[-1], ("x", "", "tty"))
        post("/api/sessions", {"project": "x", "origin": "advisor"}, self.tok)   # never chosen by a client
        self.assertEqual(piperd.MANAGER.created[-1], ("x", "", "gui"))
        n = piperd.MANAGER.polled
        get("/api/state", token=self.tok)
        self.assertEqual(piperd.MANAGER.polled, n + 1)
        tty = common.own_token("tty")
        self.assertEqual(common.own_token("tty"), tty)   # minted once, read from $PIPER_HOME/tty-token
        self.assertEqual(oct(os.stat(os.path.join(common.PIPER_HOME, "tty-token")).st_mode & 0o777), "0o600")
        self.assertEqual(get("/api/state", token=tty)[0], 200)
        self.assertEqual(piperd.MANAGER.polled, n + 1)

    def test_start_opts_gui_token_only(self):
        code, _, _ = post("/api/sessions", {"project": "x", "opts": {"docker": True}}, self.tok)
        self.assertEqual(code, 202)
        self.assertEqual(piperd.MANAGER.created[-1], ("x", "", "gui", {"docker": True}))
        for bad in (["docker"], {"docker": 1}, {"docker": "true"}):   # never a silent start without it
            self.assertEqual(post("/api/sessions", {"project": "x", "opts": bad}, self.tok)[0], 409, bad)
        with open(common.TOKENS_FILE, "a") as f:
            f.write("scoped-tok\tsession:s1\thook\n")
        n = len(piperd.MANAGER.created)
        code, _, body = post("/api/sessions", {"project": "x", "opts": {"unrestricted": True}}, "scoped-tok")
        self.assertEqual((code, json.loads(body)["error"]), (403, "start options need the GUI token"))
        self.assertEqual(post("/api/inbox/start", {"key": "k", "opts": {"docker": True}}, "scoped-tok")[0], 403)
        self.assertEqual(len(piperd.MANAGER.created), n)
        self.assertEqual(post("/api/sessions", {"project": "x"}, "scoped-tok")[0], 202)   # without opts as before

    def test_initial_images_forward_atomically_and_need_gui_auth(self):
        images = [{"type": "image/png", "data": base64.b64encode(b"x" * (1 << 20)).decode()}]
        result = mock.Mock()
        result.to_json.return_value = {"id": "image-session"}
        with mock.patch.object(piperd.MANAGER, "create", return_value=result) as create:
            self.assertEqual(post("/api/sessions", {"project": "demo", "task": "Explain", "images": images}, self.tok)[0], 202)
            self.assertEqual(create.call_args.kwargs["images"], images)
            self.assertEqual(create.call_args.args[1], "Explain")
            create.reset_mock()
            tty = common.own_token("tty")
            self.assertEqual(post("/api/sessions", {"project": "demo", "images": images}, tty)[0], 403)
            create.assert_not_called()

    def test_git_routes(self):
        code, _, body = get("/api/sessions/s1/git", token=self.tok)
        self.assertEqual((code, json.loads(body)["branch"]), (200, "main"))
        code, h, body = get("/api/sessions/s1/git?diff=src/a.txt&untracked=1", token=self.tok)
        self.assertEqual(body, b"diff for src/a.txt untracked=True")
        self.assertTrue(h["content-type"].startswith("text/plain"))
        self.assertEqual(get("/api/sessions/zz/git", token=self.tok)[0], 404)
        code, _, body = post("/api/sessions/s1/git/commit", {"message": "m", "files": ["a"]}, self.tok)
        self.assertEqual(code, 200)
        self.assertEqual(post("/api/sessions/s1/git/commit", {"message": "m", "files": "a"}, self.tok)[0], 409)
        self.assertEqual(get("/api/sessions/s1/git")[0], 401)

    def test_git_push_route_forwards_confirmation_snapshot_and_legacy_absence(self):
        with mock.patch.object(piperd.MANAGER, "git_push", create=True,
                               return_value={"branch": "main", "output": "Pushed"}) as push:
            for body, snapshot in (({"snapshot": "a" * 64}, "a" * 64), ({}, None)):
                code, _, raw = post("/api/sessions/s1/git/push", body, self.tok)
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(raw)["branch"], "main")
                push.assert_called_once_with("s1", snapshot, by="gui")   # a line reads it as yours
                push.reset_mock()
            push.side_effect = ValueError("Push scope changed - reopen Push")
            code, _, raw = post("/api/sessions/s1/git/push", {"snapshot": "stale"}, self.tok)
            self.assertEqual(code, 409)
            self.assertIn("scope changed", json.loads(raw)["error"])

    def test_git_window_routes(self):
        """9.25: the Git window's reads are file content (GUI token), its branch / worktree / remote ops,
        amend and the drafted message are the GUI's only."""
        from unittest import mock
        t, tty, pj = self.tok, common.mint_token("tty"), "project=team-x%2Fapp"
        reads = [("/api/git/rows?%s&n=5&ref=main" % pj, "git_graph_rows", ("team-x/app", 5, "main")),
                 ("/api/git/branches?%s" % pj, "git_branches", ("team-x/app",)),
                 ("/api/git/commit?%s&commit=abcd" % pj, "git_commit_detail", ("team-x/app", "abcd")),
                 ("/api/git/blob?%s&commit=abcd&path=a&side=old" % pj, "git_blob", ("team-x/app", "abcd", "a", "old"))]
        for url, method, args in reads:
            with mock.patch.object(piperd.MANAGER, method, return_value={"ok": True}, create=True) as call:
                self.assertEqual(get(url)[0], 401, url)
                self.assertEqual(get(url, token=tty)[0], 403, url)
                self.assertEqual(get(url, token=t)[0], 200, url)
                call.assert_called_once_with(*args)
        with mock.patch.object(piperd.MANAGER, "git_graph_rows", create=True) as call:
            self.assertEqual(get("/api/git/rows?%s&n=x" % pj, token=t)[0], 400)
            call.assert_not_called()
        posts = [("/api/git/branch", {"project": "team-x/app", "action": "switch", "name": "b"}, "git_branch_op"),
                 ("/api/git/worktree", {"project": "team-x/app", "action": "add", "name": "w"}, "git_worktree_op"),
                 ("/api/git/fetch", {"project": "team-x/app"}, "git_remote_op"),
                 ("/api/git/pull", {"project": "team-x/app"}, "git_remote_op")]
        for url, body, method in posts:
            with mock.patch.object(piperd.MANAGER, method, return_value={"ok": True}, create=True) as call:
                self.assertEqual(post(url, body, tty)[0], 403, url)
                call.assert_not_called()
                self.assertEqual(post(url, body, t)[0], 200, url)
                self.assertEqual(call.call_args[0][0], "team-x/app")
                if method == "git_remote_op":
                    self.assertEqual(call.call_args[0][1], url.rsplit("/", 1)[1])
                else:
                    self.assertEqual(call.call_args[0][1], body)
        with mock.patch.object(piperd.MANAGER, "git_remote_op", return_value={"needs_merge": True}, create=True) as call:
            body = {"project": "p_x/app", "mode": "merge", "push_target": True}
            self.assertEqual(post("/api/git/pull", body, tty)[0], 403)
            call.assert_not_called()
            self.assertEqual(post("/api/git/pull", body, t)[0], 200)
            call.assert_called_once_with("p_x/app", "pull", "merge", push_target=True)
        with mock.patch.object(piperd.MANAGER, "git_commit", return_value={"commit": "abc"}) as call:
            body = {"message": "m", "files": [], "amend": True}
            self.assertEqual(post("/api/sessions/s1/git/commit", body, tty)[0], 403)
            call.assert_not_called()
            self.assertEqual(post("/api/sessions/s1/git/commit", body, t)[0], 200)
            call.assert_called_once_with("s1", "m", [], None, amend=True)   # D14: always the reviewed path
        with mock.patch.object(piperd.MANAGER, "git_message", return_value={"message": "fix: x"}, create=True) as call:
            self.assertEqual(post("/api/sessions/s1/git/message", {"files": ["a"]}, tty)[0], 403)
            self.assertEqual(post("/api/sessions/s1/git/message", {"files": "a"}, t)[0], 409)
            call.assert_not_called()
            code, _, out = post("/api/sessions/s1/git/message", {"files": ["a"]}, t)
            self.assertEqual((code, json.loads(out)["message"]), (200, "fix: x"))
            call.assert_called_once_with("s1", ["a"])
            call.reset_mock()
            self.assertEqual(post("/api/sessions/s1/git/message", {"files": ["a"], "staged": True}, t)[0], 200)
            call.assert_called_once_with("s1", ["a"], staged=True)
        with mock.patch.object(piperd.MANAGER, "mr_message", return_value={"title": "t"}, create=True) as call:
            self.assertEqual(post("/api/sessions/s1/git/mr-message", {"target": "main"}, tty)[0], 403)
            call.assert_not_called()
            code, _, out = post("/api/sessions/s1/git/mr-message", {"target": "main"}, t)
            self.assertEqual((code, json.loads(out)["title"]), (200, "t"))
            call.assert_called_once_with("s1", "main")

    def test_drop_route(self):
        raw = b"\x89PNG"
        hdr = ("POST /api/sessions/s1/drop HTTP/1.1\r\nHost: %s\r\nAuthorization: Bearer %s\r\n"
               "Content-Type: image/png\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % (HOST, self.tok, len(raw)))
        code, _, body = request(hdr.encode() + raw)
        self.assertEqual((code, json.loads(body)["path"]), (200, "/home/.claude/piper-drop/x.png"))
        hdr = hdr.replace("image/png", "text/html")
        self.assertEqual(request(hdr.encode() + raw)[0], 409)
        code, _, body = request(hdr.replace("/drop ", "/drop?name=Ums%C3%A4tze%20M%C3%A4rz.xlsx ").encode() + raw)
        self.assertEqual((code, json.loads(body)["path"]), (200, "/home/.claude/piper-drop/Umsätze März.xlsx"))
        import sessions
        self.assertEqual(piperd.FILE_DROP_MAX, sessions.FILE_DROP_MAX)
        big = ("POST /api/sessions/s1/drop HTTP/1.1\r\nHost: %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
               % (HOST, (50 << 20) + 1))
        self.assertEqual(request(big.encode())[0], 413)

    def test_boot_has_dashboard_link(self):
        self.assertIn(b'"dashboardUrl": ""', get("/")[2])   # no stack provider (an extension's)
        with mock.patch.object(piperd.MANAGER, "_stack_dash", return_value="http://127.0.0.1:1/", create=True):
            self.assertIn(b'"dashboardUrl": "http://127.0.0.1:1/"', get("/")[2])

    def test_boot_paints_the_chosen_theme(self):
        # N1: the first frame uses the policy's theme - the poll would otherwise repaint dark -> light
        m = piperd.MANAGER
        old = getattr(m, "policy", None)
        try:
            for policy, want in ((None, b'"theme": "dark"'), ({"theme": "light"}, b'"theme": "light"')):
                m.policy = policy
                self.assertIn(want, get("/")[2], policy)
        finally:
            m.policy = old

    def test_piper_themes_are_independent_of_dashboard(self):
        self.assertEqual(piperd.THEMES, os.path.join(piperd.WEB, "themes.json"))
        code, _, body = get("/piper/themes.json")
        self.assertEqual(code, 200)
        themes = json.loads(body)
        boot = json.loads(re.search(rb"window\.__PIPER__=(.*?)</script>", get("/")[2]).group(1))
        self.assertEqual(boot["themes"], themes)
        self.assertEqual(themes["themes"]["dark"]["tokens"]["page"], "#0c0d0f")
        self.assertEqual(themes["themes"]["light"]["tokens"]["page"], "#f5f5f6")

    def test_static_allowlist(self):
        self.assertEqual(get("/piper/dist/main.js")[0], 200)
        self.assertEqual(get("/piper/vendor/xterm/xterm.mjs")[1]["content-type"], "text/javascript; charset=utf-8")
        self.assertEqual(get("/piper/vendor/codemirror/cm.mjs")[1]["content-type"], "text/javascript; charset=utf-8")
        self.assertEqual(get("/piper/themes.json")[0], 200)
        for bad in ("/piper/src/main.ts", "/piper/../piperd.py", "/piper/%2e%2e/piperd.py", "/piper/tsconfig.json",
                    "/piper/vendor/xterm/typings/xterm.d.ts", "/piper/vendor/codemirror/typings/cm.d.ts",
                    "/piper/dist/../../piperd.py"):
            self.assertEqual(get(bad)[0], 404, bad)

    def test_shell_stylesheets_are_served_by_the_real_http_handler(self):
        code, _, body = get("/")
        self.assertEqual(code, 200)
        stylesheets = re.findall(rb'<link rel="stylesheet" href="([^"]+)"', body)
        self.assertIn(b"/piper/restart.css", stylesheets)
        for asset in stylesheets:
            with self.subTest(asset=asset):
                code, headers, css = get(asset.decode("ascii"))
                self.assertEqual(code, 200)
                self.assertEqual(headers["content-type"], "text/css; charset=utf-8")
                if asset == b"/piper/restart.css":
                    self.assertIn(b".restart-card", css)


def ws_frame(payload: bytes, op=wsproto.OP_TEXT) -> bytes:
    mask = os.urandom(4)
    n = len(payload)
    head = struct.pack("!BB", 0x80 | op, 0x80 | n) if n < 126 else struct.pack("!BBH", 0x80 | op, 0x80 | 126, n)
    return head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload))


def ws_read(sock) -> tuple[int, bytes]:
    def exact(n):
        buf = b""
        while len(buf) < n:
            c = sock.recv(n - len(buf))
            if not c:
                raise EOFError
            buf += c
        return buf
    b1, b2 = exact(2)
    n = b2 & 0x7F
    if n == 126:
        (n,) = struct.unpack("!H", exact(2))
    return b1 & 0x0F, exact(n)


class PiperdWebSocketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        piperd.MANAGER = FakeManager()
        cls.tok = common.mint_token("test")
        cls.ph = _env.InThreadPtyHost()
        piperd.pty_client = lambda on_event: cls.ph.client(on_event=on_event)

    @classmethod
    def tearDownClass(cls):
        cls.ph.stop()

    def open(self, sid="s1", origin="http://" + HOST, host=HOST):
        a, b = socket.socketpair()
        self.addCleanup(b.close)
        b.settimeout(10)
        threading.Thread(target=serve, args=(a,), daemon=True).start()
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /ws/%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n" % (sid, host, key))
        if origin:
            req += "Origin: %s\r\n" % origin
        b.sendall((req + "\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += b.recv(1)
        return b, head.decode(), key

    def add_session(self, s):
        """Rebinds host.sessions instead of resizing it: ptyhost's loop thread iterates it (_reap),
        and a resize under it kills the loop - every later call then times out."""
        h = self.ph.host
        self.assertTrue(self.ph.thread.is_alive(), "ptyhost's loop died in an earlier test")
        h.sessions = dict(h.sessions, **{s.id: s})
        self.addCleanup(lambda: setattr(h, "sessions", {k: v for k, v in h.sessions.items() if k != s.id}))

    @unittest.skipUnless(_env.pty_available(), "PTY unavailable")
    def test_only_accepted_keystrokes_can_take_the_size_from_another_window(self):
        control = self.ph.client()
        self.addCleanup(control.close)
        sid = "input-size"
        self.assertTrue(control.call("spawn", id=sid, argv=["/bin/cat"], env={"PATH": "/usr/bin:/bin"}, locked=False)["ok"])
        self.addCleanup(lambda: control.call("signal", id=sid, sig=15))
        self.addCleanup(piperd._SIZE_HOLDER.pop, sid, None)

        def send(sock, **msg):
            sock.sendall(ws_frame(json.dumps(msg).encode()))

        def read(sock):
            while True:
                op, data = ws_read(sock)
                if op == wsproto.OP_TEXT:
                    return json.loads(data)

        with mock.patch.object(piperd.MANAGER, "get", return_value=object()):
            pc, phone = self.open(sid=sid)[0], self.open(sid=sid)[0]
            for sock in (pc, phone):
                send(sock, auth=self.tok)
                epoch = read(sock)["info"]["input_epoch"]
            send(pc, t="resize", c=128, r=40, used=True)
            for sock in (pc, phone):
                self.assertEqual(read(sock)["c"], 128)
            send(phone, t="in", seq=1, epoch="old", d="x")
            self.assertEqual(read(phone)["t"], "refused")
            send(phone, t="resize", c=36, r=30)
            self.assertEqual(read(phone)["c"], 128)
            # DEC focus reports are not typing, including when sent as base64.
            send(phone, t="in", seq=2, epoch=epoch, binary=True, d=base64.b64encode(b"\x1b[I").decode())
            self.assertEqual(read(phone), {"t": "input-ack", "seq": 2})
            send(phone, t="resize", c=36, r=30)
            self.assertEqual(read(phone)["c"], 128)
            send(phone, t="in", seq=3, epoch=epoch, d="x")
            self.assertEqual(read(phone), {"t": "input-ack", "seq": 3})
            send(phone, t="resize", c=36, r=30)
            for sock in (pc, phone):
                self.assertEqual(read(sock)["c"], 36)

    @unittest.skipUnless(_env.pty_available(), "PTY unavailable")
    def test_input_receipt_rejects_replayed_or_skipped_sequence(self):
        control = self.ph.client()
        self.addCleanup(control.close)
        sid = "input-receipts"
        self.assertTrue(control.call("spawn", id=sid, argv=["/bin/cat"], env={"PATH": "/usr/bin:/bin"}, locked=False)["ok"])
        self.addCleanup(lambda: control.call("signal", id=sid, sig=15))
        with mock.patch.object(piperd.MANAGER, "get", return_value=object()):
            b, _, _ = self.open(sid=sid)
            def send(msg):
                b.sendall(ws_frame(json.dumps(msg).encode()))
            def read():
                while True:
                    op, payload = ws_read(b)
                    if op == wsproto.OP_TEXT:
                        return json.loads(payload)
            send({"auth": self.tok})
            epoch = read()["info"]["input_epoch"]
            msg = {"t": "in", "seq": 1, "epoch": epoch, "d": "mark 4"}
            send(msg)
            self.assertEqual(read(), {"t": "input-ack", "seq": 1})
            send(msg)
            self.assertEqual(read()["t"], "refused")
            self.assertEqual(read()["t"], "input-held")
            send(dict(msg, seq=3, d="\r"))
            self.assertEqual(read()["t"], "refused")
            self.assertTrue(control.call("subscribe", id=sid)["info"]["input_hold"])

    @unittest.skipUnless(_env.pty_available(), "PTY unavailable")
    def test_a_refused_report_of_the_terminal_holds_nothing_a_refused_key_does(self):
        control = self.ph.client()
        self.addCleanup(control.close)
        sid = "input-report"
        self.assertTrue(control.call("spawn", id=sid, argv=["/bin/cat"], env={"PATH": "/usr/bin:/bin"}, locked=True)["ok"])
        self.addCleanup(lambda: control.call("signal", id=sid, sig=15))
        with mock.patch.object(piperd.MANAGER, "get", return_value=object()):
            b, _, _ = self.open(sid=sid)
            def send(**msg):
                b.sendall(ws_frame(json.dumps(msg).encode()))
            def read():
                while True:
                    op, payload = ws_read(b)
                    if op == wsproto.OP_TEXT:
                        return json.loads(payload)
            send(auth=self.tok)
            epoch = read()["info"]["input_epoch"]
            send(t="in", seq=1, epoch=epoch, d="\x1b[?1;2c", report=True)   # xterm's answer to DA1 reaches a locked terminal
            self.assertEqual(read(), {"t": "input-ack", "seq": 1})
            self.assertEqual(control.call("subscribe", id=sid)["info"]["input_hold"], "")
            send(t="in", seq=2, epoch=epoch, d="a")
            self.assertEqual(read(), {"t": "refused", "error": "locked"})
            self.assertEqual(read()["t"], "input-held")

    @unittest.skipUnless(_env.pty_available(), "PTY unavailable")
    def test_acknowledged_draft_is_not_held_by_a_ptyhost_from_before_v12(self):
        """ptyhost v10/v11 remembers who typed last (`input` with an epoch) and holds the input when that client leaves
        a draft. It outlives piperd's updates, so piperd gives the ownership back after every acknowledged input."""
        host, handle, drop = self.ph.host, self.ph.host._handle, self.ph.host._drop
        for version, held in ((11, False), (12, True)):   # 12 here only shows that the emulated host does hold
            owner = {}

            def wait(pred):
                end = time.monotonic() + 5
                while not pred() and time.monotonic() < end:
                    time.sleep(0.01)
                return pred()

            def old_handle(c, req):
                s = host.sessions.get(req.get("id"))
                if req.get("op") == "input" and s and not s.input_hold and not req.get("auto"):
                    owner[s.id] = c if req.get("input_epoch") else None
                return handle(c, req)

            def old_drop(c):
                for sid in [k for k, v in owner.items() if v is c]:
                    if host.sessions[sid].typed.key_at > host.sessions[sid].typed.enter_at:
                        host._hold_input(host.sessions[sid])
                return drop(c)

            sid = "draft-v%d" % version
            control = self.ph.client()
            self.addCleanup(control.close)
            self.assertTrue(control.call("spawn", id=sid, argv=["/bin/cat"], env={"PATH": "/usr/bin:/bin"}, locked=False)["ok"])
            self.addCleanup(lambda sid=sid, control=control: control.call("signal", id=sid, sig=15))
            with self.subTest(version=version), mock.patch.object(ptyhost, "VERSION", version), \
                    mock.patch.object(host, "_handle", old_handle), mock.patch.object(host, "_drop", old_drop), \
                    mock.patch.object(piperd.MANAGER, "get", return_value=object()):
                b, _, _ = self.open(sid=sid)

                def read(want):
                    while True:
                        op, payload = ws_read(b)
                        if op == wsproto.OP_TEXT and json.loads(payload)["t"] == want:
                            return json.loads(payload)
                b.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
                epoch = read("hello")["info"]["input_epoch"]
                for seq in (1, 2):
                    b.sendall(ws_frame(json.dumps({"t": "in", "seq": seq, "epoch": epoch, "d": "1"}).encode()))
                    self.assertEqual(read("input-ack")["seq"], seq)
                self.assertTrue(wait(lambda: len(host.sessions[sid].subscribers) == 1))
                b.close()
                self.assertTrue(wait(lambda: not host.sessions[sid].subscribers))
                time.sleep(0.1)
                self.assertEqual(bool(host.sessions[sid].input_hold), held)

    @unittest.skipUnless(_env.pty_available(), "PTY unavailable")
    def test_two_windows_disconnect_and_reload_keep_other_terminal_and_process_alive(self):
        """Real WS + ptyhost + cat: one renderer may vanish while the other still reads/writes."""
        control = self.ph.client()
        self.addCleanup(control.close)
        ids = ("window-one", "window-two")
        for sid in ids:
            spawned = control.call("spawn", id=sid, argv=["/bin/cat"], env={"PATH": "/usr/bin:/bin"}, locked=False)
            self.assertTrue(spawned["ok"])
            self.addCleanup(lambda sid=sid: control.call("signal", id=sid, sig=15))
        def browser(sid):
            b, head, _ = self.open(sid=sid)
            self.assertIn("101", head)
            b.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
            self.assertEqual(json.loads(ws_read(b)[1])["t"], "hello")
            return b
        def echo(b, word):
            b.sendall(ws_frame((word + "\n").encode(), wsproto.OP_BIN))
            data = b""
            while word.encode() not in data:
                op, payload = ws_read(b)
                if op == wsproto.OP_BIN: data += payload
            self.assertIn(word.encode(), data)
        with mock.patch.object(piperd.MANAGER, "get", side_effect=lambda sid: object() if sid in ids else (_ for _ in ()).throw(KeyError(sid))):
            for other in ids:
                with self.subTest(other=other):
                    first, second = browser(ids[0]), browser(other)
                    echo(first, "before-disconnect-" + other)
                    first.close()
                    echo(second, "other-still-works-" + other)
                    processes = {row["id"]: row for row in control.call("list")["sessions"]}
                    for sid in ids:
                        self.assertIsNone(processes[sid]["rc"])
                        os.kill(processes[sid]["pid"], 0)
                    reloaded = browser(ids[0])
                    echo(reloaded, "after-reload-" + other)
                    echo(second, "other-after-reload-" + other)
                    reloaded.close(); second.close()

    def test_handshake_and_bad_auth(self):
        b, head, key = self.open()
        self.assertIn("101", head.split("\r\n")[0])
        self.assertIn("Sec-WebSocket-Accept: %s" % wsproto.accept_key(key), head)
        b.sendall(ws_frame(json.dumps({"auth": "wrong"}).encode()))
        op, payload = ws_read(b)
        self.assertEqual(op, wsproto.OP_CLOSE)
        self.assertEqual(struct.unpack("!H", payload[:2])[0], 4401)

    def test_remote_host_upgrades_and_still_needs_auth(self):
        """9.56: wss through `tailscale serve` - the upgrade passes, a silent client is closed within 3 s."""
        import time
        ts = "mac.tail-example.ts.net"
        with mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": ts}):
            _, head, _ = self.open(origin="http://" + ts, host=ts)
            self.assertIn("403", head.split("\r\n")[0])
            b, head, _ = self.open(origin="https://" + ts, host=ts)
            self.assertIn("101", head.split("\r\n")[0])
            t0 = time.monotonic()
            op, payload = ws_read(b)
            self.assertEqual((op, struct.unpack("!H", payload[:2])[0]), (wsproto.OP_CLOSE, 4401))
            self.assertLess(time.monotonic() - t0, 5)
            b, _, _ = self.open(origin="https://" + ts, host=ts)
            b.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
            self.assertNotEqual(ws_read(b)[0], wsproto.OP_CLOSE)

    def test_origin_required_and_unknown_session(self):
        _, head, _ = self.open(origin=None)
        self.assertIn("403", head.split("\r\n")[0])
        _, head, _ = self.open(sid="zz")
        self.assertIn("404", head.split("\r\n")[0])

    def revocation_peer(self):
        calls, callbacks = [], []
        entered, closed = threading.Event(), threading.Event()

        class Peer:
            def __init__(self, on_event):
                callbacks.append(on_event)

            def call(self, op, **kwargs):
                calls.append((op, kwargs))
                if op == "input":
                    entered.set()
                return {"ok": True, "info": {}}

            def close(self):
                closed.set()

        return Peer, calls, callbacks, entered, closed

    def test_remote_revocation_blocks_all_live_terminal_controls(self):
        for frame in [ws_frame(b"after-revoke", wsproto.OP_BIN),
                      ws_frame(json.dumps({"t": "take"}).encode()),
                      ws_frame(json.dumps({"t": "resize", "c": 100, "r": 40}).encode())]:
            with self.subTest(frame=frame[0]):
                peer, calls, _, entered, closed = self.revocation_peer()
                token = common.own_token("remote")
                with mock.patch.object(piperd, 'pty_client', peer), mock.patch.dict(os.environ, {
                        "PIPER_ALLOWED_HOSTS": "private.ts.net", "PIPER_ALLOWED_TS_USERS": ""}):
                    sock, _, _ = self.open(origin="https://private.ts.net", host="private.ts.net")
                    sock.sendall(ws_frame(json.dumps({"auth": token}).encode()))
                    self.assertEqual(json.loads(ws_read(sock)[1])["t"], "hello")
                    sock.sendall(ws_frame(b"before-revoke", wsproto.OP_BIN))
                    self.assertTrue(entered.wait(2))
                    before = list(calls)
                    self.assertEqual(common.revoke_token("remote"), 1)
                    self.assertEqual(get("/api/state", token=token)[0], 401)
                    self.assertEqual(get("/api/state", token=self.tok)[0], 200)
                    try:
                        sock.sendall(frame)
                    except BrokenPipeError:
                        pass
                    op, payload = ws_read(sock)
                    self.assertEqual((op, struct.unpack("!H", payload[:2])[0]), (wsproto.OP_CLOSE, 4401))
                    self.assertTrue(closed.wait(2))
                    self.assertEqual(calls, before)

    def test_revocation_closes_idle_terminal_without_disturbing_another_token(self):
        peer, calls, _, _, closed = self.revocation_peer()
        token = common.own_token("idle-revocation")
        with mock.patch.object(piperd, 'pty_client', peer):
            stale, _, _ = self.open()
            stale.sendall(ws_frame(json.dumps({"auth": token}).encode()))
            self.assertEqual(json.loads(ws_read(stale)[1])["t"], "hello")
            active, _, _ = self.open()
            active.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
            self.assertEqual(json.loads(ws_read(active)[1])["t"], "hello")
            start = time.monotonic()
            self.assertEqual(common.revoke_token("idle-revocation"), 1)
            stale.settimeout(3)
            op, payload = ws_read(stale)
            self.assertEqual((op, struct.unpack("!H", payload[:2])[0]), (wsproto.OP_CLOSE, 4401))
            self.assertLess(time.monotonic() - start, 3)
            self.assertTrue(closed.wait(2))
            active.sendall(ws_frame(json.dumps({"t": "resize", "c": 110, "r": 40}).encode()))
            deadline = time.monotonic() + 2
            while not any(op == "resize" for op, _ in calls) and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(any(op == "resize" for op, _ in calls))
            active.close()

    def test_revocation_suppresses_new_terminal_output(self):
        peer, _, callbacks, _, closed = self.revocation_peer()
        token = common.own_token("output-revocation")
        with mock.patch.object(piperd, 'pty_client', peer):
            sock, _, _ = self.open()
            sock.sendall(ws_frame(json.dumps({"auth": token}).encode()))
            self.assertEqual(json.loads(ws_read(sock)[1])["t"], "hello")
            self.assertEqual(common.revoke_token("output-revocation"), 1)
            callbacks[0]({"ev": "data", "data": base64.b64encode(b"private-after-revoke").decode()})
            op, payload = ws_read(sock)
            self.assertEqual((op, struct.unpack("!H", payload[:2])[0]), (wsproto.OP_CLOSE, 4401))
            self.assertTrue(closed.wait(2))

    def test_remote_websocket_requires_gui_scope_and_keeps_environment_identity(self):
        import remotes
        import ptyhost
        self.add_session(ptyhost.Session('s1',0,-1,100,30,None,False))
        with mock.patch.object(remotes,'get',return_value={'id':'dev'}),mock.patch.object(remotes,'terminal',side_effect=lambda eid,sid,callback:self.ph.client(on_event=callback)) as connect:
            b,head,_=self.open(sid='s1?environment=dev')
            self.assertIn('101',head)
            b.sendall(ws_frame(json.dumps({'auth':common.own_token('tty')}).encode()))
            op,payload=ws_read(b)
            self.assertEqual((op,struct.unpack('!H',payload[:2])[0]),(wsproto.OP_CLOSE,4403))
            connect.assert_not_called()
            b,head,_=self.open(sid='s1?environment=dev')
            b.sendall(ws_frame(json.dumps({'auth':self.tok}).encode()))
            self.assertEqual(json.loads(ws_read(b)[1])['t'],'hello')
            self.assertEqual(connect.call_args.args[:2],('dev','s1'))
            b.close()
        with mock.patch.object(remotes,'get',side_effect=ValueError('unknown environment')):
            _,head,_=self.open(sid='s1?environment=missing')
            self.assertIn('404',head)

    def test_ssh_attachment_exit_is_channel_closed_not_remote_process_exit(self):
        frames = []
        class Socket:
            def send_text(self, data): frames.append(json.loads(data))
            def send_binary(self, data): pass
            def recv(self): raise wsproto.WSClosed()
            def close(self, *_args): pass
        class Peer:
            remote_id = "remote-attachment"
            def __init__(self, eid, sid, callback): self.callback = callback
            def call(self, op, **kwargs):
                self.callback(dict(ev="exit", rc=255))
                return dict(ok=True, info=dict(cols=80, rows=24))
            def close(self): pass
        with mock.patch.object(piperd.remotes, "terminal", side_effect=Peer):
            piperd.Handler._terminal(None, Socket(), "synthetic", "ssh-fixture", authorized=lambda: True)
        self.assertEqual([f["t"] for f in frames], ["hello", "channel-closed"])
        self.assertIn("SSH", frames[1]["error"])

    @unittest.skipUnless(hasattr(__import__("signal"), "SIGUSR1"), "no SIGUSR1")
    def test_sigusr1_dumps_every_thread_stack_to_the_log(self):
        import subprocess, sys
        code = ("import sys, threading, os, signal, time; sys.path.insert(0, %r); import piperd\n"
                "piperd.register_stack_dump()\n"
                "def spin():\n    time.sleep(30)\n"
                "threading.Thread(target=spin, name='pty-events', daemon=True).start(); time.sleep(0.2)\n"
                "os.kill(os.getpid(), signal.SIGUSR1); time.sleep(0.2)\n") % os.path.dirname(piperd.__file__)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                             env=dict(os.environ))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("in spin", out.stderr)
        self.assertIn("Current thread", out.stderr)

    def test_terminal_closes_the_websocket_when_the_pty_reader_does_not_stop(self):
        # A starved reader (GIL held elsewhere) must not become an unhandled error in GET /ws/<sid>.
        closed = []
        class Socket:
            def send_text(self, data): pass
            def send_binary(self, data): pass
            def recv(self): raise wsproto.WSClosed()
            def close(self, *_args): closed.append(True)
        class Peer:
            def __init__(self, callback): self.callback = callback
            def call(self, op, **kwargs):
                self.callback(dict(ev='exit', rc=0))
                return dict(ok=True, info=dict(cols=80, rows=24))
            def close(self): raise RuntimeError("PTY client reader did not stop")
        with mock.patch.object(piperd, 'pty_client', side_effect=Peer), \
                mock.patch('sys.stderr', new_callable=io.StringIO) as err:
            piperd.Handler._terminal(None, Socket(), 'synthetic', authorized=lambda: True)
        self.assertTrue(closed)
        self.assertIn("synthetic: PTY client reader did not stop", err.getvalue())

    def test_subscribe_gates_size_lifecycle_and_bytes_until_hello(self):
        frames = []
        class Socket:
            def send_text(self, data): frames.append(json.loads(data))
            def send_binary(self, data): frames.append(data)
            def recv(self): raise wsproto.WSClosed()
            def close(self, *_args): pass
        class Peer:
            def __init__(self, callback): self.callback = callback
            def call(self, op, **kwargs):
                self_test.assertTrue(kwargs['replay_geometry'])
                for event in [dict(ev='size',cols=48,rows=47,replay=True),
                              dict(ev='data',data=base64.b64encode(b'first').decode()),
                              dict(ev='replay-end'),dict(ev='tty',n=1),dict(ev='respawn'),dict(ev='exit',rc=0)]:
                    self.callback(event)
                return dict(ok=True,info=dict(cols=96,rows=47,replay_geometry=True))
            def close(self): pass
        self_test = self
        with mock.patch.object(piperd, 'pty_client', side_effect=Peer):
            piperd.Handler._terminal(None,Socket(),'synthetic',authorized=lambda: True,replay_geometry=True)
        self.assertEqual([f['t'] if isinstance(f,dict) else 'data' for f in frames],
                         ['hello','size','data','replay-end','tty','respawn','exit'])
        self.assertEqual(frames[1],dict(t='size',c=48,r=47,replay=True))
        self.assertEqual(frames[2],b'first')

    def test_geometry_replay_requires_browser_capability(self):
        import ptyhost
        s = ptyhost.Session('s1',0,-1,96,47,None,False)
        s.rc = 0
        self.add_session(s)
        for geometry in (False, True):
            with self.subTest(geometry=geometry):
                sock, _, _ = self.open()
                sock.sendall(ws_frame(json.dumps({'auth':self.tok,'replay_geometry':geometry}).encode()))
                hello = json.loads(ws_read(sock)[1])
                self.assertEqual(hello['t'],'hello')
                self.assertEqual(bool(hello['info'].get('replay_geometry')),geometry)
                next_event = json.loads(ws_read(sock)[1])
                self.assertEqual(next_event['t'],'size' if geometry else 'exit')
                if geometry:
                    self.assertTrue(next_event['replay'])
                    self.assertEqual(json.loads(ws_read(sock)[1])['t'],'replay-end')
                sock.close()

    def test_auth_ok_reaches_ptyhost(self):
        b, _, _ = self.open()
        b.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
        op, payload = ws_read(b)
        self.assertEqual(op, wsproto.OP_TEXT)
        msg = json.loads(payload)
        # the fake manager knows s1, the in-thread ptyhost does not: the relay answers with its error
        self.assertEqual(msg["t"], "error")
        self.assertIn("unknown session", msg["error"])


    def test_tty_size_and_presence_reach_the_browser(self):
        """a native terminal attached with `piper attach` sizes the PTY: the browser hears it."""
        import ptyhost
        s = ptyhost.Session("s1", 0, -1, 100, 30, None, False)   # no child: resize only records the size
        self.add_session(s)
        b, _, _ = self.open()
        b.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
        hello = json.loads(ws_read(b)[1])
        self.assertEqual((hello["t"], hello["info"]["tty"]), ("hello", 0))
        term = self.ph.client()
        self.addCleanup(term.close)
        self.assertTrue(term.call("subscribe", id="s1", tty=True)["ok"])
        term.call("resize", id="s1", cols=180, rows=50)
        got = []
        while len(got) < 2:
            op, payload = ws_read(b)
            if op == wsproto.OP_TEXT:
                got.append(json.loads(payload))
        self.assertEqual(got, [{"t": "tty", "n": 1}, {"t": "size", "c": 180, "r": 50}])
        b.sendall(ws_frame(json.dumps({"t": "resize", "c": 90, "r": 25}).encode()))   # the browser's fit: ignored
        term.call("list")   # a round trip after the browser's request
        self.assertEqual((s.cols, s.rows), (180, 50))
        term.call("unsubscribe", id="s1")
        op, payload = ws_read(b)
        self.assertEqual(json.loads(payload), {"t": "tty", "n": 0})


    def _checkpoint_terminal(self, requested, *, gap=False, epoch=False, legacy=False):
        frames, calls, closed = [], [], []
        class Socket:
            def send_text(self, data): frames.append(json.loads(data))
            def send_binary(self, data): frames.append(data)
            def recv(self): raise wsproto.WSClosed()
            def close(self, *_args): pass
        class Peer:
            def __init__(self, callback): self.callback = callback
            def call(self, op, **kwargs):
                calls.append(kwargs)
                offset = kwargs.get('from', 0)
                if gap and len(calls) == 1: offset += 1
                body = b'abcdefghij'[offset:]
                self.callback(dict(ev='size',cols=80,rows=24,replay=True))
                if body: self.callback(dict(ev='data',off=offset,data=base64.b64encode(body).decode()))
                if not legacy: self.callback(dict(ev='replay-end'))
                return dict(ok=True,info=dict(cols=80,rows=24,pid=222 if epoch else 111,
                    started=10.5,bytes=10,**({} if legacy else {'replay_geometry':True})))
            def close(self): closed.append(True)
        with mock.patch.object(piperd,'pty_client',side_effect=Peer):
            piperd.Handler._terminal(None,Socket(),'synthetic',authorized=lambda:True,
                replay_geometry=True,checkpoint=requested)
        return frames,calls,closed

    def test_terminal_checkpoint_resumes_only_missing_bytes(self):
        frames,calls,_=self._checkpoint_terminal(dict(offset=7,pid=111,started=10.5))
        self.assertEqual(calls[0]['from'],7)
        self.assertTrue(frames[0]['resumed'])
        self.assertTrue(frames[0]['checkpoint'])
        self.assertEqual([f for f in frames if isinstance(f,bytes)],[b'hij'])
        self.assertIn(dict(t='chunk',off=7,bytes=3),frames)

    def test_terminal_checkpoint_epoch_mismatch_gets_one_clean_full_replay(self):
        frames,calls,closed=self._checkpoint_terminal(dict(offset=7,pid=111,started=10.5),epoch=True)
        self.assertEqual([x.get('from',0) for x in calls],[7,0])
        self.assertFalse(frames[0]['resumed'])
        self.assertEqual([f for f in frames if isinstance(f,bytes)],[b'abcdefghij'])
        self.assertEqual(len(closed),2)

    def test_terminal_checkpoint_ring_gap_and_old_host_fall_back_without_partial_bytes(self):
        for flags in ({'gap':True},{'legacy':True}):
            with self.subTest(flags=flags):
                frames,calls,_=self._checkpoint_terminal(dict(offset=7,pid=111,started=10.5),**flags)
                self.assertEqual(len(calls),2)
                self.assertFalse(frames[0]['resumed'])
                self.assertEqual([f for f in frames if isinstance(f,bytes)],[b'abcdefghij'])
                self.assertEqual(frames[0]['checkpoint'],not flags.get('legacy',False))

    def test_checkpoint_upgrade_with_real_pty_channel_and_invalid_query_fallback(self):
        import ptyhost
        session = ptyhost.Session("s1", 111, -1, 80, 24, None, False)
        session.rc = 0
        session.append(b"abcdefghij")
        self.add_session(session)
        for query, resumed, expected in [
                ("from=7&pid=111&started=" + str(session.started), True, b"hij"),
                ("from=10&pid=111&started=" + str(session.started), True, b""),
                ("from=7&pid=222&started=" + str(session.started), False, b"abcdefghij"),
                ("from=7&pid=111&started=nan", False, b"abcdefghij")]:
            with self.subTest(query=query):
                sock, _, _ = self.open(sid="s1?checkpoint=1&" + query)
                sock.sendall(ws_frame(json.dumps({"auth": self.tok, "replay_geometry": True}).encode()))
                frames, body = [], b""
                while True:
                    op, raw = ws_read(sock)
                    if op == wsproto.OP_BIN:
                        body += raw
                    else:
                        frame = json.loads(raw)
                        frames.append(frame)
                        if frame.get('t') == 'replay-end': break
                sock.close()
                self.assertEqual(frames[0]['t'], 'hello')
                self.assertTrue(frames[0]['checkpoint'])
                self.assertEqual(frames[0]['resumed'], resumed)
                self.assertEqual(body, expected)
                self.assertEqual(sum(f.get('bytes', 0) for f in frames if f.get('t') == 'chunk'), len(body))

    def test_use_here_detaches_the_terminal(self):
        """"Use here" in the GUI: the attached terminal gets tty-taken, the browser sizes again."""
        import ptyhost
        s = ptyhost.Session("s1", 0, -1, 100, 30, None, False)
        self.add_session(s)
        got_term, taken = [], threading.Event()

        def on_term(e):
            got_term.append(e)
            if e.get("ev") == "tty-taken":
                taken.set()
        term = self.ph.client(on_event=on_term)
        self.addCleanup(term.close)
        term.call("subscribe", id="s1", tty=True)
        term.call("resize", id="s1", cols=180, rows=50)
        b, _, _ = self.open()
        b.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
        self.assertEqual(json.loads(ws_read(b)[1])["info"]["tty"], 1)
        b.sendall(ws_frame(json.dumps({"t": "take"}).encode()))
        self.assertEqual(json.loads(ws_read(b)[1]), {"t": "tty", "n": 0})
        # N9: the terminal's events arrive on its own reader thread - under load after the browser's reply
        self.assertTrue(taken.wait(10), [e.get("ev") for e in got_term])
        self.assertIsNone(s.tty)
        b.sendall(ws_frame(json.dumps({"t": "resize", "c": 90, "r": 25}).encode()))
        op, payload = ws_read(b)
        self.assertEqual(json.loads(payload), {"t": "size", "c": 90, "r": 25})   # the browser's size applies again


    def test_redraw_claim_marks_the_size_echo_for_every_window(self):
        """9.155 ⋯ Redraw terminal: the claimed size reaches the other windows with claim, so they follow it."""
        import ptyhost
        s = ptyhost.Session("s1", 0, -1, 100, 30, None, False)
        self.add_session(s)
        self.addCleanup(piperd._SIZE_CLAIMS.clear)

        def browser():
            b, _, _ = self.open()
            b.sendall(ws_frame(json.dumps({"auth": self.tok}).encode()))
            self.assertEqual(json.loads(ws_read(b)[1])["t"], "hello")
            return b

        def next_size(b):
            while True:
                op, payload = ws_read(b)
                if op == wsproto.OP_TEXT and json.loads(payload).get("t") == "size":
                    return json.loads(payload)
        pc, phone = browser(), browser()
        # Redraw's bounce: one column narrower, then the pane's size - both echoes carry the claim
        pc.sendall(ws_frame(json.dumps({"t": "resize", "c": 139, "r": 40, "claim": True}).encode()))
        pc.sendall(ws_frame(json.dumps({"t": "resize", "c": 140, "r": 40, "claim": True}).encode()))
        self.assertEqual(next_size(phone), {"t": "size", "c": 139, "r": 40, "claim": True})
        self.assertEqual(next_size(phone), {"t": "size", "c": 140, "r": 40, "claim": True})
        self.assertEqual(next_size(pc), {"t": "size", "c": 139, "r": 40, "claim": True})
        self.assertEqual(next_size(pc), {"t": "size", "c": 140, "r": 40, "claim": True})
        piperd._SIZE_CLAIMS.clear()
        phone.sendall(ws_frame(json.dumps({"t": "resize", "c": 60, "r": 30}).encode()))   # nobody is at that window
        self.assertEqual(next_size(phone), {"t": "size", "c": 140, "r": 40}, "refused: it is told the size to follow")
        phone.sendall(ws_frame(json.dumps({"t": "resize", "c": 50, "r": 30, "used": True}).encode()))   # an ordinary fit
        self.assertEqual(next_size(pc), {"t": "size", "c": 50, "r": 30})
        self.assertEqual(next_size(phone), {"t": "size", "c": 50, "r": 30})
        with mock.patch.object(piperd, "CLAIM_S", 0.0):   # an expired claim is a plain size again
            pc.sendall(ws_frame(json.dumps({"t": "resize", "c": 120, "r": 40, "claim": True}).encode()))
            self.assertEqual(next_size(phone), {"t": "size", "c": 120, "r": 40})
        piperd._SIZE_CLAIMS.clear()
        pc.sendall(ws_frame(json.dumps({"t": "resize", "c": 110, "r": 40, "claim": "yes", "used": True}).encode()))
        self.assertEqual(next_size(phone), {"t": "size", "c": 110, "r": 40}, "only a boolean claim counts")
        self.assertNotIn("s1", piperd._SIZE_CLAIMS)
        pc.close(); phone.close()


    def test_replay_from_a_safe_point_gets_the_modes_set_before_it(self):
        """9.156: Claude Code set mouse tracking / paste / alt screen long before the replay's safe point:
        a fresh view gets them first, else the wheel scrolls xterm's own empty scrollback (2026-11-01)."""
        import ptyhost
        s = ptyhost.Session("s1", 0, -1, 100, 30, None, False)
        s.rc = None
        s.append(b"\x1b[?1049h\x1b[?25l\x1b[?1000h\x1b[?1002;1006h\x1b[?2004h\x1b[?1h" + b"old screen " * 50)
        s.append(b"\x1b[?1h\x1b[?1l\x1b[?47h")   # set and reset again; 47 is another alt-screen switch
        s.append(b"\x1b[2J\x1b[H" + b"the current screen")   # the newest safe point
        self.add_session(s)
        self.addCleanup(piperd._MODE_CACHE.clear)

        def connect():
            b, _, _ = self.open()
            b.sendall(ws_frame(json.dumps({"auth": self.tok, "replay_geometry": True}).encode()))
            texts, body = [], b""
            while True:
                op, payload = ws_read(b)
                if op == wsproto.OP_BIN:
                    body += payload
                    continue
                texts.append(json.loads(payload))
                if texts[-1]["t"] == "replay-end":
                    b.close()
                    return texts, body
        texts, body = connect()
        self.assertEqual([t["t"] for t in texts], ["hello", "size", "modes", "replay-end"])
        self.assertEqual(texts[2]["d"], "\x1b[?1049h\x1b[?47h\x1b[?1l\x1b[?25l\x1b[?1000h\x1b[?1002h\x1b[?1006h\x1b[?2004h")
        self.assertEqual(body, b"the current screen", "the replay itself is unchanged")
        # the next view reads only what came after the cached offset
        with mock.patch.object(piperd, "ring_bytes", wraps=piperd.ring_bytes) as reads:
            texts, _ = connect()
            self.assertTrue(texts[2]["d"].startswith("\x1b[?1049h"))
            self.assertEqual(reads.call_count, 0, "same safe point: nothing to read again")
            s.append(b"\x1b[?1000l\x1b[?2004l" + b"x" * 20 + b"\x1b[?2004h\x1b[2J\x1b[H" + b"after")
            texts, body = connect()
            self.assertNotIn("1000h", texts[2]["d"])
            self.assertIn("1049h", texts[2]["d"])
            self.assertTrue(texts[2]["d"].endswith("\x1b[?2004h"))
            self.assertEqual(body, b"after")
            s.append(b"\x1b[?1000h\x1bc" + b"after a reset")   # ESC c resets every mode
            texts, body = connect()
            self.assertEqual([t["t"] for t in texts], ["hello", "size", "replay-end"])
            self.assertEqual(body, b"after a reset")
            self.assertGreater(reads.call_args.args[1], 0, "read from the cached offset, not the ring start")

    def test_no_modes_message_when_nothing_was_set(self):
        import ptyhost
        s = ptyhost.Session("s1", 0, -1, 100, 30, None, False)
        s.append(b"plain\x1b[2J\x1b[Hshell prompt $ ")
        self.add_session(s)
        self.addCleanup(piperd._MODE_CACHE.clear)
        b, _, _ = self.open()
        b.sendall(ws_frame(json.dumps({"auth": self.tok, "replay_geometry": True}).encode()))
        kinds = []
        while not kinds or kinds[-1] != "replay-end":
            op, payload = ws_read(b)
            if op == wsproto.OP_TEXT:
                kinds.append(json.loads(payload)["t"])
        self.assertNotIn("modes", kinds)
        b.close()


class WsProtoTest(unittest.TestCase):
    def test_rfc_accept_vector(self):
        self.assertEqual(wsproto.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_fragments_ping_and_unmasked(self):
        a, b = socket.socketpair()
        b.settimeout(10)
        ws = wsproto.WebSocket(a)
        mask = b"\x01\x02\x03\x04"
        def masked(fin, op, data):
            return bytes([(0x80 if fin else 0) | op, 0x80 | len(data)]) + mask + bytes(x ^ mask[i & 3] for i, x in enumerate(data))
        b.sendall(masked(False, wsproto.OP_TEXT, b"hel") + masked(True, wsproto.OP_PING, b"p") + masked(True, wsproto.OP_CONT, b"lo"))
        self.assertEqual(ws.recv(), (wsproto.OP_TEXT, b"hello"))
        self.assertEqual(ws_read(b), (wsproto.OP_PONG, b"p"))
        b.sendall(bytes([0x81, 3]) + b"abc")   # unmasked client frame
        with self.assertRaises(wsproto.WSProtocolError):
            ws.recv()


class StampedLogTest(unittest.TestCase):
    def test_every_log_line_starts_with_the_time(self):
        """piperd.log had no times, so a hang could not be placed in time."""
        import io
        raw = io.StringIO()
        log = piperd.StampedStream(raw, clock=lambda: time.struct_time((2026, 10, 16, 15, 4, 5, 0, 0, -1)))
        print("piperd: listening", file=log)
        log.write("Traceback\n  line 1\npart")
        log.write("ial\n")
        log.flush()
        self.assertEqual(raw.getvalue(), "2026-10-16 15:04:05 piperd: listening\n"
                                         "2026-10-16 15:04:05 Traceback\n"
                                         "2026-10-16 15:04:05   line 1\n"
                                         "2026-10-16 15:04:05 partial\n")
        self.assertFalse(log.isatty())   # the rest of the stream is the real one's


if __name__ == "__main__":
    unittest.main()


class CodeBuildTest(unittest.TestCase):
    def test_fingerprint_of_the_python_follows_content_and_names_cached_by_stat(self):
        import codebuild
        import tempfile
        from pathlib import Path
        self.assertEqual(codebuild.LOADED, codebuild.fingerprint())   # this checkout, unchanged since import
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.py").write_text("one")
            (root / "notes.md").write_text("ignored")
            with mock.patch.object(codebuild, "_cache", (None, "", 0.0)):
                first = codebuild.on_disk(folder, ttl=0)
                self.assertEqual(first, codebuild.fingerprint(folder))
                (root / "notes.md").write_text("still ignored")
                self.assertEqual(first, codebuild.on_disk(folder, ttl=0))
                (root / "a.py").write_text("two!")
                self.assertNotEqual(first, codebuild.on_disk(folder, ttl=0))
                (root / "a.py").write_text("one")
                self.assertEqual(first, codebuild.on_disk(folder, ttl=0))
                (root / "b.py").write_text("")
                self.assertNotEqual(first, codebuild.on_disk(folder, ttl=0))   # a new module counts
                (root / "b.py").unlink()
                self.assertEqual(first, codebuild.on_disk(folder, ttl=0))
                (root / "a.py").write_text("three")
                self.assertEqual(first, codebuild.on_disk(folder, ttl=60))   # within the ttl: no stat at all


class GuiBuildTest(unittest.TestCase):
    def test_revision_is_stable_across_copies_and_never_caches_a_mixed_build(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(piperd, "WEB", folder), \
                mock.patch.object(piperd, "_gui_build_cache", (None, "")):
            root = Path(folder)
            (root / "dist").mkdir()
            (root / "vendor/xterm").mkdir(parents=True)
            for name in ("app.css", "dist/main.js", "dist/quiet.js", "vendor/xterm/xterm.mjs"):
                (root / name).write_bytes(b"first")
            before = piperd.gui_build()
            self.assertTrue(before)
            with mock.patch.object(common, "safe_read", side_effect=AssertionError("cache miss")):
                self.assertEqual(piperd.gui_build(), before)
            module = root / "vendor/xterm/xterm.mjs"
            replacement = root / "staged"
            replacement.write_bytes(b"first")
            replacement.replace(module)
            self.assertEqual(piperd.gui_build(), before)
            read = common.safe_read

            def replace_during_read(*args):
                data = read(*args)
                if args[1] == "app.css":
                    replacement.write_bytes(b"third")
                    replacement.replace(module)
                return data

            module.write_bytes(b"other")
            with mock.patch.object(common, "safe_read", side_effect=replace_during_read):
                self.assertEqual(piperd.gui_build(), "")
            current = piperd.gui_build()
            self.assertTrue(current)
            self.assertNotEqual(current, before)
            module.unlink()
            module.symlink_to(root / "app.css")
            self.assertEqual(piperd.gui_build(), "")

    def test_import_only_update_invalidates_the_build_and_cached_response(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(piperd, "WEB", folder), \
                mock.patch.object(piperd, "_gui_build_cache", (None, "")):
            root = Path(folder)
            (root / "dist").mkdir()
            for name in ("app.css", "dist/main.js", "dist/quiet.js"):
                (root / name).write_bytes(b"unchanged")
            target = root / "dist/settings.js"
            target.write_bytes(b"old")
            os.utime(target, ns=(0, 0))  # unpacked release files can have identical timestamps
            before = piperd.gui_build()
            self.assertTrue(before)
            path = "/piper/dist/settings.js"
            code, headers, body = get(path)
            self.assertEqual((code, body), (200, b"old"))
            conditional = "If-None-Match: %s\r\n" % headers["etag"]
            self.assertEqual(get(path, extra=conditional)[0], 304)
            replacement = root / "staged"
            replacement.write_bytes(b"new")
            os.utime(replacement, ns=(0, 0))
            replacement.replace(target)
            with self.subTest("build"):
                self.assertNotEqual(before, piperd.gui_build())
            with self.subTest("cache"):
                code, current, body = get(path, extra=conditional)
                self.assertEqual((code, body), (200, b"new"))
                self.assertNotEqual(headers["etag"], current["etag"])
            updated = piperd.gui_build()
            (root / "dist/settings.js.map").write_bytes(b"source map")
            self.assertEqual(updated, piperd.gui_build())
            target.rename(root / "dist/other.js")
            self.assertNotEqual(updated, piperd.gui_build())

    def test_gui_revision_tracks_assets_and_missing_files_without_reloading_clients(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / "dist").mkdir()
            for name in ("dist/main.js", "dist/quiet.js", "app.css"):
                (root / name).write_text("first")
            with mock.patch.object(piperd, "WEB", folder), mock.patch.object(piperd, "_gui_build_cache", (None, "")):
                before = piperd.gui_build()
                self.assertTrue(before)
                self.assertEqual(before, piperd.gui_build())
                target = root / "dist/quiet.js"; target.write_text("second version")
                self.assertNotEqual(before, piperd.gui_build())
                target.unlink()
                self.assertEqual("", piperd.gui_build())


class SizeHolderTest(unittest.TestCase):
    """The terminal's one size belongs to the window somebody is at (a phone next to a computer left open)."""
    def setUp(self):
        piperd._SIZE_HOLDER.clear()
        self.addCleanup(piperd._SIZE_HOLDER.clear)

    def test_a_window_nobody_is_at_cannot_take_the_size_back(self):
        phone, mac = object(), object()
        ask = lambda conn, cols, used: piperd.size_refused("s1", conn, cols, 40, used)   # noqa: E731
        self.assertIsNone(ask(mac, 128, False))             # nobody holds it: as before
        self.assertIsNone(ask(phone, 36, True))
        self.assertEqual(ask(mac, 128, False), (36, 40))
        self.assertIsNone(ask(phone, 38, False))            # its own later change
        self.assertEqual(ask(mac, 128, False), (38, 40))
        self.assertIsNone(piperd.size_refused("s2", mac, 128, 40, False))   # another session
        self.assertIsNone(ask(mac, 128, True))              # somebody came to it
        self.assertEqual(ask(phone, 36, False), (128, 40))

    def test_only_what_a_person_does_counts_as_input(self):
        for typed in (b"a", b"\xc4\x8d", b"\r", b"\x03", b"\x1b", b"\x1b[A", b"\x1bOB", b"\x1b[1;5C", b"\x1b[<0;3;4M", b"\x1b[200~x", b"\x1bb"):
            self.assertTrue(piperd._TYPED.match(typed), typed)
        for report in (b"\x1b[I", b"\x1b[O", b"\x1b[?1;2c", b"\x1b[>0;276;0c", b"\x1b[3;5R", b"\x1b[?2026;2$y", b"\x1b]11;rgb:0/0/0\x1b\\", b"\x1bP1$r0m\x1b\\"):
            self.assertFalse(piperd._TYPED.match(report), report)
