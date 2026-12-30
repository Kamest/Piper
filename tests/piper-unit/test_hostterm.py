"""W2 host terminal: opt-in, the GUI's only, audited, a clean environment."""
import base64
import json
import os
import socket
import threading
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import hostterm
import piperd
import settings
import wsproto
from test_piperd import HOST, FakeManager, get, post, serve, ws_frame, ws_read
from test_ptyhost import NEEDS_PTY, wait_for


class FakePty:
    def __init__(self):
        self.calls, self.alive = [], {}
        self.details = {}

    def call(self, op, **kw):
        self.calls.append((op, kw))
        if op == "spawn":
            self.alive[kw["id"]] = True
            self.details[kw["id"]] = dict(pid=4242, started=time.time(), input_epoch="first",
                                          spawn_id=kw.get("spawn_id", ""))
            return {"ok": True, "pid": 4242}
        if op == "list":
            return {"sessions": [{"id": k, "alive": v, **self.details[k]} for k, v in self.alive.items()]}
        if op == "subscribe":
            return {"ok": True, "info": dict(id=kw["id"], alive=True, **self.details[kw["id"]])}
        return {"ok": True}


def make(policy=None, pty=None):
    pty = pty or FakePty()
    bumps = []
    pol = {"host": True} if policy is None else policy
    path = os.path.join(common.PIPER_HOME, "host-terminals-%s.json" % os.urandom(3).hex())
    return hostterm.HostTerminals(lambda: pty, lambda: bumps.append(1), lambda: pol.get("host"), path), pty, bumps


def project(tmp=None):
    path = tmp or common.PIPER_HOME
    return {"key": "team-x/app", "title": "app", "path": path}


def audits(event):
    """Newest first."""
    return [a for a in common.audit_tail(400) if a.get("event") == event]


class HostTermUnitTest(unittest.TestCase):
    def test_off_by_default_and_refused_while_off(self):
        import features
        self.assertIn("host", features.IDS)
        for name, mods in features.PRESETS.items():
            self.assertNotIn("host", mods, name)   # D10: no preset (not even Everything) opens a host shell
        ht, pty, _ = make(policy={})
        with self.assertRaises(PermissionError):
            ht.open(project())
        self.assertEqual(pty.calls, [])
        self.assertEqual(ht.summary(), {"on": False, "user": hostterm._user(), "items": []})
        self.assertTrue(hostterm._user())   # the GUI's HOST strip says who the shell runs as

    def test_open_spawns_a_login_shell_with_a_clean_environment(self):
        ht, pty, bumps = make()
        secret_env = {"GITLAB_TOKEN": "glpat-x", "GH_TOKEN": "ghp-x", "PIPER_TOKEN": "t", "SHELL": "/bin/sh",
                      "AWS_SECRET_ACCESS_KEY": "a", "USER": "me", "SSH_AUTH_SOCK": "/tmp/agent"}
        with mock.patch.dict(os.environ, secret_env):
            item = ht.open(project(), cols=90, rows=20)
        op, kw = pty.calls[0]
        self.assertEqual(op, "spawn")
        self.assertTrue(kw["id"].startswith("host-") and kw["id"] == item["id"])
        self.assertEqual(kw["argv"], ["/bin/sh", "-l"])
        self.assertEqual(kw["cwd"], os.path.realpath(common.PIPER_HOME))
        self.assertIs(kw["locked"], False)
        self.assertNotIn("log", kw)   # the output never lands on disk
        self.assertEqual((kw["cols"], kw["rows"]), (90, 20))
        env = kw["env"]
        for k in ("GITLAB_TOKEN", "GH_TOKEN", "PIPER_TOKEN", "AWS_SECRET_ACCESS_KEY"):
            self.assertNotIn(k, env)
        self.assertEqual((env["HOME"], env["PIPER_HOST_TERMINAL"], env["USER"], env["SSH_AUTH_SOCK"]),
                         (common.REAL_HOME, "1", "me", "/tmp/agent"))
        self.assertEqual(pty.calls[1], ("subscribe", {"id": item["id"], "data": False}))
        self.assertEqual(bumps, [1])
        a = audits("host-terminal-open")[0]
        self.assertEqual((a["terminal"], a["project"], a["cwd"]), (item["id"], "team-x/app", kw["cwd"]))
        self.assertEqual([r["id"] for r in ht.summary()["items"]], [item["id"]])
        # persisted: a restarted piperd lists it again
        again = hostterm.HostTerminals(lambda: pty, lambda: None, lambda: True, ht.file)
        self.assertEqual(again.get(item["id"])["project"], "team-x/app")

    def test_second_shell_of_a_project_is_numbered_and_the_limit_holds(self):
        ht, _, _ = make()
        a, b = ht.open(project()), ht.open(project())
        self.assertEqual((a["title"], b["title"]), ("app", "app 2"))
        for _ in range(hostterm.MAX_OPEN - 2):
            ht.open(project())
        with self.assertRaises(ValueError):
            ht.open(project())

    def test_exit_on_the_reader_thread_cannot_block_a_pending_pty_reply(self):
        # ptyhost sends an exit before the subscribe reply for an already-ended shell.
        # Old exit events can arrive before any other RPC reply on that same client too.
        for phase in ("spawn", "subscribe", "forget", "reconcile"):
            with self.subTest(phase=phase):
                hosts, pty, _ = make()
                old = hosts.open(project())
                if phase == "forget":
                    hosts.on_event({"ev": "exit", "id": old["id"], "rc": 1})
                call = pty.call
                replies, threads = [], []

                def deliver(op, **kwargs):
                    response = call(op, **kwargs)
                    if op == ("subscribe" if phase == "reconcile" else phase):
                        tid = kwargs["id"] if op == "subscribe" else old["id"]
                        done = threading.Event()

                        def reader():
                            hosts.on_event({"ev": "exit", "id": tid, "rc": 8})
                            done.set()

                        thread = threading.Thread(target=reader)
                        threads.append(thread)
                        thread.start()
                        replies.append(done.wait(1))
                    return response

                with mock.patch.object(pty, "call", side_effect=deliver), mock.patch.object(hostterm, "KEEP_EXITED", 0):
                    if phase == "reconcile":
                        hosts.reconcile({old["id"]: {"alive": True}})
                    else:
                        new = hosts.open(project())
                for thread in threads:
                    thread.join(3)
                    self.assertFalse(thread.is_alive())
                self.assertEqual(replies, [True], "the reader must handle exit before delivering the reply")
                if phase == "subscribe":
                    self.assertFalse(new["alive"])
                    self.assertEqual(new["rc"], 8)
                if phase == "reconcile":
                    self.assertFalse(hosts.get(old["id"])["alive"])
                if phase == "forget":
                    self.assertIsNone(hosts.get(old["id"]))

    def test_lost_spawn_reply_reconciles_only_the_orphan_after_reconnect(self):
        hosts, pty, _ = make()
        other = hosts.open(project())
        call = pty.call
        def disconnect(op, **kwargs):
            if op == "spawn":
                call(op, **kwargs)
            raise OSError("connection lost")
        with mock.patch.object(pty, "call", side_effect=disconnect), self.assertRaises(OSError):
            hosts.open(project())
        orphan, = set(pty.alive) - {other["id"]}
        with mock.patch.object(threading.Thread, "start"):
            hosts.reconcile({info["id"]: info for info in pty.call("list")["sessions"]})
        self.assertEqual([kw["id"] for op, kw in pty.calls if op == "signal"], [orphan])
        self.assertEqual([x["id"] for x in hosts.items], [other["id"]])

    def test_refused_spawn_never_hangs_up_an_existing_shell(self):
        hosts, pty, _ = make()
        with mock.patch.object(pty, "call", return_value={"ok": False, "error": "session already running"}) as call, \
                self.assertRaisesRegex(RuntimeError, "already running"):
            hosts.open(project())
        self.assertEqual(call.call_count, 1)
        self.assertFalse(hosts._opening)

    def test_uncertain_spawn_survives_a_manager_restart_and_does_not_target_older_shells(self):
        for older in (False, True):
            with self.subTest(older=older):
                hosts, pty, _ = make()
                with mock.patch.object(pty, "call", side_effect=OSError("lost")), self.assertRaises(OSError):
                    hosts.open(project())
                tid, = hosts._opening
                again = hostterm.HostTerminals(lambda: pty, lambda: None, lambda: True, hosts.file)
                self.assertEqual(again.summary()["items"], [])
                with mock.patch.object(hostterm, "MAX_OPEN", 1), self.assertRaisesRegex(ValueError, "host shells are open"):
                    again.open(project())
                started = hosts._opening[tid]["created"] + (-1 if older else 1)
                with mock.patch.object(threading.Thread, "start"):
                    again.reconcile({tid: {"alive": True, "started": started, "input_epoch": "first",
                                            "spawn_id": hosts._opening[tid].get("spawn_id")}})
                self.assertEqual([kw["id"] for op, kw in pty.calls if op == "signal"], [] if older else [tid])
                if not older:
                    self.assertIn(tid, again._opening)
                    again.reconcile({tid: {"alive": False}})
                self.assertFalse(again._opening)
                self.assertEqual(common.read_json(hosts.file, None), [])

    def test_failed_subscription_never_leaves_an_untracked_new_shell(self):
        hosts, pty, _ = make()
        call = pty.call

        def refused(op, **kwargs):
            if op == "subscribe":
                self.assertEqual(hosts.summary()["items"], [])
                with self.assertRaisesRegex(ValueError, "host shells are open"):
                    hosts.open(project())
                return {"ok": False, "error": "lost"}
            return call(op, **kwargs)

        with mock.patch.object(hostterm, "MAX_OPEN", 1), mock.patch.object(threading.Thread, "start") as start:
            with mock.patch.object(pty, "call", side_effect=refused), self.assertRaisesRegex(ValueError, "subscribe"):
                hosts.open(project())
            tid = next(kw["id"] for op, kw in pty.calls if op == "spawn")
            self.assertIn(("signal", {"id": tid, "sig": "HUP", "input_epoch": "first"}), pty.calls)
            start.assert_called_once()
            self.assertFalse(hosts.items)
            with self.assertRaisesRegex(ValueError, "host shells are open"):
                hosts.open(project())
            hosts.reconcile({tid: {"alive": False}})
            self.assertTrue(hosts.open(project())["alive"])

    def test_lost_hangup_and_kill_keep_the_reservation_until_exit(self):
        for phase in ("spawn", "subscribe", "close"):
            with self.subTest(phase=phase), mock.patch.object(threading.Thread, "start"):
                hosts, pty, _ = make()
                call = pty.call
                def disconnect(op, **kwargs):
                    if op == "signal" or op == phase:
                        if op == "spawn":
                            call(op, **kwargs)
                        raise OSError("connection lost")
                    return call(op, **kwargs)
                with mock.patch.object(pty, "call", side_effect=disconnect):
                    if phase == "close":
                        hosts.close(hosts.open(project())["id"])
                    else:
                        with self.assertRaises(OSError):
                            hosts.open(project())
                    tid, = pty.alive
                    hosts._kill_later(hosts._opening[tid], wait=0)
                again = hostterm.HostTerminals(lambda: pty, lambda: None, lambda: True, hosts.file)
                self.assertEqual(again.summary()["items"], [])
                with mock.patch.object(hostterm, "MAX_OPEN", 1), self.assertRaisesRegex(ValueError, "host shells"):
                    again.open(project())
                again.reconcile({tid: call("list")["sessions"][0]})
                self.assertIn(("signal", {"id": tid, "sig": "HUP", "input_epoch": "first"}), pty.calls)
                self.assertIn(tid, again._opening)
                pty.alive[tid] = False
                again._kill_later(again._opening[tid], wait=0)
                self.assertFalse(again._opening)
                self.assertEqual(common.read_json(again.file, None), [])

    def test_crash_before_spawn_reply_leaves_an_unusable_reservation_on_disk(self):
        hosts, pty, _ = make()
        call = pty.call
        def crash(op, **kwargs):
            call(op, **kwargs)
            raise SystemExit()
        with mock.patch.object(pty, "call", side_effect=crash), self.assertRaises(SystemExit):
            hosts.open(project())
        tid, = pty.alive
        again = hostterm.HostTerminals(lambda: pty, lambda: None, lambda: True, hosts.file)
        self.assertIn(tid, again._opening)
        self.assertIsNone(again.get(tid))
        pty.details[tid]["spawn_id"] = "different-request"
        again.reconcile({tid: call("list")["sessions"][0]})
        self.assertFalse(any(op == "signal" for op, _ in pty.calls))

    def test_reservation_must_be_saved_before_spawn_and_survive_failed_publication(self):
        for fail_at in (1, 2):
            hosts, pty, _ = make()
            write, attempts = hosts._save, []
            def fail():
                attempts.append(1)
                if len(attempts) >= fail_at:
                    raise OSError("disk full")
                write()
            with self.subTest(fail_at=fail_at), mock.patch.object(hosts, "_save", side_effect=fail), \
                    mock.patch.object(threading.Thread, "start"), self.assertRaisesRegex(OSError, "disk full"):
                hosts.open(project())
            self.assertFalse(hosts.items)
            self.assertEqual(len(pty.alive), fail_at - 1)
            self.assertEqual(set(hosts._opening), set(pty.alive))
            if fail_at == 2:
                self.assertTrue(common.read_json(hosts.file, None)[0]["uncertain"])

    def test_reconnect_inventory_predating_a_spawn_cannot_retire_its_slot(self):
        hosts, pty, _ = make()
        snapshot = hosts.reconcile_targets()
        item = hosts.open(project())
        hosts.reconcile({}, targets=snapshot, client=pty)
        self.assertTrue(hosts.get(item["id"])["alive"])
        snapshot = hosts.reconcile_targets()
        with mock.patch.object(threading.Thread, "start"):
            hosts.close(item["id"])
        hosts.reconcile({}, targets=snapshot, client=pty)
        hosts.reconcile({}, targets=hosts.reconcile_targets(), client=FakePty())
        self.assertIn(item["id"], hosts._opening)
        pty.details[item["id"]]["input_epoch"] = "replacement"
        hosts._kill_later(hosts._opening[item["id"]], wait=0)
        self.assertEqual([kw["sig"] for op, kw in pty.calls if op == "signal"], ["HUP"])
        self.assertFalse(any(op == "forget" for op, _ in pty.calls))

    def test_delayed_kill_is_bound_to_the_closed_shell_even_if_an_id_is_reused(self):
        hosts, pty, _ = make()
        with mock.patch.object(threading.Thread, "start"):
            tid = hosts.open(project())["id"]
            with mock.patch.object(hostterm.threading, "Thread") as scheduled:
                hosts.close(tid)
                deferred = scheduled.call_args.kwargs
            hosts.reconcile({})
            with mock.patch.object(hostterm, "secrets") as random:
                random.token_hex.side_effect = [tid.removeprefix(hostterm.PREFIX), "second"]
                second = hosts.open(project())
            self.assertEqual(second["id"], tid)
            hosts.close(tid)
            deferred["target"](*deferred["args"], wait=0)
            self.assertEqual([kw["sig"] for op, kw in pty.calls if op == "signal"], ["HUP", "HUP"])
            self.assertIn(tid, hosts._opening)

    def test_missing_folder_is_refused(self):
        ht, pty, _ = make()
        with self.assertRaises(ValueError):
            ht.open(project(os.path.join(common.PIPER_HOME, "no-such-dir")))
        self.assertEqual(pty.calls, [])

    def test_exit_event_and_close(self):
        ht, pty, _ = make()
        item = ht.open(project())
        ht.on_event({"ev": "exit", "id": item["id"], "rc": 3})
        row = ht.summary()["items"][0]
        self.assertEqual((row["alive"], row["rc"]), (False, 3))
        self.assertEqual(audits("host-terminal-exit")[0]["rc"], 3)
        ht.on_event({"ev": "exit", "id": "s-other", "rc": 1})   # not a host id: ignored
        self.assertTrue(ht.close(item["id"]))
        self.assertEqual(pty.calls[-1], ("forget", {"id": item["id"], "input_epoch": "first"}))
        self.assertEqual(ht.summary()["items"], [])
        self.assertFalse(ht.close(item["id"]))
        self.assertEqual(audits("host-terminal-close")[0]["terminal"], item["id"])

    def test_an_ended_shell_carries_when_it_ended(self):
        """D5: the GUI closes an ended shell outside the grid 10 minutes after `ended`."""
        ht, _, _ = make()
        a, b = ht.open(project()), ht.open(project())
        self.assertIsNone(ht.summary()["items"][0]["ended"])
        with mock.patch.object(time, "time", return_value=1000.0):
            ht.on_event({"ev": "exit", "id": a["id"], "rc": 0})
        with mock.patch.object(time, "time", return_value=2000.0):
            ht.reconcile({a["id"]: {"id": a["id"], "alive": False, "rc": 0}})   # b gone with ptyhost, a stays
        rows = {r["id"]: r for r in ht.summary()["items"]}
        self.assertEqual(rows[a["id"]]["ended"], 1000.0)   # an already-ended one keeps its time
        self.assertEqual(rows[b["id"]]["ended"], 2000.0)

    def test_close_of_a_running_shell_hangs_it_up(self):
        ht, pty, _ = make()
        item = ht.open(project())
        with mock.patch.object(threading.Thread, "start"):   # the later KILL check
            ht.close(item["id"])
        self.assertIn(("signal", {"id": item["id"], "sig": "HUP", "input_epoch": "first"}), pty.calls)

    def test_reconcile_after_a_ptyhost_restart(self):
        ht, pty, _ = make()
        a, b = ht.open(project()), ht.open(project())
        pty.calls.clear()
        ht.reconcile({a["id"]: {"id": a["id"], "alive": True}})   # b is gone with the old ptyhost
        rows = {r["id"]: r for r in ht.summary()["items"]}
        self.assertTrue(rows[a["id"]]["alive"])
        self.assertFalse(rows[b["id"]]["alive"])
        self.assertEqual(pty.calls, [("subscribe", {"id": a["id"], "data": False})])

    def test_an_agent_can_neither_see_nor_propose_it(self):
        self.assertIn(("features", "host"), settings.AGENT_DENY)   # 9.40: Integrations folded into Features
        keys = {(s["section"], f["key"]) for s in settings.agent_describe() for f in s["fields"]}
        self.assertNotIn(("features", "host"), keys)
        self.assertIn(("features", "grid"), keys)   # the other modules stay proposable (each a card)
        self.assertIn(("features", "gitlab"), keys)
        with self.assertRaises(settings.SettingsError):
            settings.agent_preview("features", {"host": True})
        f = next(f for f in settings.section("features").fields if f.key == "host")
        self.assertTrue(f.weakens(False, True))   # turning it on asks for a confirmation
        self.assertIsNone(f.weakens(True, False))
        mcp = open(os.path.join(os.path.dirname(hostterm.__file__), "sandbox", "piper-mcp.py")).read()
        self.assertNotIn("host-terminal", mcp)
        self.assertNotIn("hostterm", mcp)


@NEEDS_PTY
class HostTermPtyTest(unittest.TestCase):
    """A real shell through the in-thread ptyhost: typed input runs on the host, the exit is seen."""

    def test_disconnect_at_hangup_then_recover_real_fork_without_touching_a_neighbour(self):
        ph = _env.InThreadPtyHost()
        self.addCleanup(ph.stop)
        first = ph.client()
        hosts, _, _ = make(pty=first)
        original = first.call

        def drop(op, **kwargs):
            if op == "signal":
                first.close()
                raise OSError("disconnected before signal")
            answer = original(op, **kwargs)
            if op == "spawn":
                self.assertTrue(answer["ok"])
                raise OSError("reply lost")
            return answer

        with mock.patch.dict(os.environ, {"SHELL": "/bin/sh"}):
            other = hosts.open(project())["id"]
            with mock.patch.object(first, "call", side_effect=drop), mock.patch.object(threading.Thread, "start"), \
                    self.assertRaisesRegex(OSError, "reply lost"):
                hosts.open(project())
        tid, = hosts._opening
        hosts._kill_later(hosts._opening[tid], wait=0)   # still disconnected
        second = ph.client()
        again = hostterm.HostTerminals(lambda: second, lambda: None, lambda: True, hosts.file)
        def inventory():
            return {r["id"]: r for r in second.call("list")["sessions"]}
        live = inventory()
        self.assertTrue(live[other]["alive"] and live[tid]["alive"])
        self.assertEqual(live[tid]["spawn_id"], again._opening[tid]["spawn_id"])
        with mock.patch.object(threading.Thread, "start"):
            again.reconcile(live)
        self.assertTrue(wait_for(lambda: not inventory()[tid]["alive"]))
        again._kill_later(again._opening[tid], wait=0)
        self.assertNotIn(tid, inventory())
        self.assertEqual(inventory()[other]["input_epoch"], live[other]["input_epoch"])
        self.assertTrue(inventory()[other]["alive"])
        self.assertEqual([x["id"] for x in common.read_json(hosts.file, [])], [other])

    def test_shell_runs_and_its_exit_reaches_the_list(self):
        ph = _env.InThreadPtyHost()
        self.addCleanup(ph.stop)
        events, got = [], threading.Event()
        ht = None

        def on_event(ev):
            events.append(ev)
            if ht is not None:
                ht.on_event(ev)
            if ev.get("ev") == "exit":
                got.set()
        pc = ph.client(on_event=on_event)
        self.addCleanup(pc.close)
        ht = hostterm.HostTerminals(lambda: pc, lambda: None, lambda: True,
                                    os.path.join(common.PIPER_HOME, "host-terminals-pty.json"))
        with mock.patch.dict(os.environ, {"SHELL": "/bin/sh"}):
            item = ht.open(project())
        viewer = ph.client()
        self.addCleanup(viewer.close)
        self.assertTrue(viewer.call("input", id=item["id"], data=base64.b64encode(
            b"echo hi-$PIPER_HOST_TERMINAL-$GITLAB_TOKEN; exit 3\n").decode())["ok"])   # unlocked
        self.assertTrue(got.wait(10))
        self.assertFalse(ht.get(item["id"])["alive"])
        self.assertEqual(ht.get(item["id"])["rc"], 3)


class HostTermFakeManager(FakeManager):
    def __init__(self, on):
        super().__init__()
        self.pol = {"host": on}
        self.pty = FakePty()
        self.hosts = hostterm.HostTerminals(lambda: self.pty, lambda: None, lambda: self.pol.get("host"),
                                            os.path.join(common.PIPER_HOME, "host-terminals-api-%s.json" % os.urandom(3).hex()))


class HostTermApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui = common.own_token("gui")
        cls.tty = common.own_token("tty")
        with open(common.TOKENS_FILE, "a") as f:
            f.write("scoped-host\tsession:s1\thook\n")
        cls.proj = _env.make_project("hostterm-app", {"README": "x"})

    def setUp(self):
        self.old = piperd.MANAGER
        piperd.MANAGER = self.m = HostTermFakeManager(on=False)
        self.addCleanup(lambda: setattr(piperd, "MANAGER", self.old))
        known = {"team-x/hostterm-app": {"key": "team-x/hostterm-app", "title": "app", "path": self.proj}}
        patcher = mock.patch.object(piperd.projects, "find", lambda key, pp=None: known.get(key))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_open_is_403_while_off_and_for_any_other_token(self):
        self.assertEqual(post("/api/host-terminals", {"project": "team-x/hostterm-app"}, self.gui)[0], 403)
        self.m.pol["host"] = True
        for tok in (self.tty, "scoped-host"):
            self.assertEqual(post("/api/host-terminals", {"project": "team-x/hostterm-app"}, tok)[0], 403, tok)
        self.assertFalse(piperd.terminal_post(["api", "host-terminals"]))
        self.assertEqual(self.m.pty.calls, [])
        self.assertEqual(post("/api/host-terminals", {"project": "nope/nope"}, self.gui)[0], 404)
        code, _, body = post("/api/host-terminals", {"project": "team-x/hostterm-app"}, self.gui)
        self.assertEqual(code, 200, body)
        tid = json.loads(body)["id"]
        self.assertEqual(self.m.pty.calls[0][1]["cwd"], os.path.realpath(self.proj))
        self.assertEqual(post("/api/host-terminals/%s/close" % tid, {}, self.tty)[0], 403)
        self.assertEqual(post("/api/host-terminals/%s/close" % tid, {}, self.gui)[0], 200)
        self.assertEqual(post("/api/host-terminals/%s/close" % tid, {}, self.gui)[0], 404)

    def test_session_terminal_uses_registered_checkout_and_preserves_owner(self):
        from types import SimpleNamespace
        self.m.pol["host"] = True
        session = SimpleNamespace(project="team-x/hostterm-app@topic", path=self.proj, title="Topic", kind="project")
        with mock.patch.object(self.m, "get", return_value=session), mock.patch.object(self.m, "gui_project", create=True,
                return_value={"key": session.project, "path": self.proj, "title": "Worktree"}):
            code, _, body = post("/api/host-terminals", {"session": "s1", "project": "ignored/base"}, self.gui)
            self.assertEqual(code, 200, body)
            item = json.loads(body)
            self.assertEqual((item["session"], item["project"], item["path"]), ("s1", session.project, os.path.realpath(self.proj)))
            self.assertEqual(self.m.pty.calls[0][1]["cwd"], os.path.realpath(self.proj))
            self.assertEqual(self.m.hosts.summary()["items"][0]["session"], "s1")
            session.path = os.path.join(self.proj, "different")
            self.assertEqual(post("/api/host-terminals", {"session": "s1"}, self.gui)[0], 409)

    def test_state_lists_them_for_the_gui_only(self):
        self.m.pol["host"] = True
        item = self.m.hosts.open({"key": "team-x/hostterm-app", "title": "app", "path": self.proj})
        st = json.loads(get("/api/state", token=self.gui)[2])
        self.assertEqual((st["host_terms"]["on"], [r["id"] for r in st["host_terms"]["items"]]), (True, [item["id"]]))
        self.assertEqual(json.loads(get("/api/state", token=self.tty)[2])["host_terms"], {})

    def ws(self, sid, tok):
        a, b = socket.socketpair()
        self.addCleanup(b.close)
        b.settimeout(10)
        threading.Thread(target=serve, args=(a,), daemon=True).start()
        key = base64.b64encode(os.urandom(16)).decode()
        b.sendall(("GET /ws/%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nOrigin: http://%s\r\n\r\n"
                   % (sid, HOST, key, HOST)).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += b.recv(1)
        status = int(head.split()[1])
        if status != 101 or tok is None:
            return status, None
        b.sendall(ws_frame(json.dumps({"auth": tok}).encode()))
        return status, ws_read(b)

    def test_websocket_needs_the_policy_and_the_gui_token(self):
        self.m.pol["host"] = True
        item = self.m.hosts.open({"key": "team-x/hostterm-app", "title": "app", "path": self.proj})
        self.assertEqual(self.ws("host-unknown", None)[0], 404)
        for tok in (self.tty, "scoped-host"):
            status, (op, payload) = self.ws(item["id"], tok)
            self.assertEqual((status, op), (101, wsproto.OP_CLOSE))
            self.assertEqual(int.from_bytes(payload[:2], "big"), 4403, tok)
        self.assertEqual(audits("host-terminal-refused")[0]["terminal"], item["id"])
        class Relay:   # what the GUI token reaches: ptyhost's subscribe (the relay itself: test_piperd)
            def call(self, op, **kw):
                return {"ok": True, "info": {"id": kw.get("id")}} if op == "subscribe" else {"ok": True}

            def close(self):
                pass
        with mock.patch.object(piperd, "pty_client", lambda on_event: Relay()):
            status, (op, payload) = self.ws(item["id"], self.gui)
        self.assertEqual((status, op, json.loads(payload)), (101, wsproto.OP_TEXT, {"t": "hello", "info": {"id": item["id"]}}))
        self.m.pol["host"] = False
        self.assertEqual(self.ws(item["id"], None)[0], 403)


if __name__ == "__main__":
    unittest.main()
