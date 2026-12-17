"""Settings › Servers › Environment files: a start on a server gets this computer's values in memory only,
bound to the one session and the one attempt that asked for them."""
import base64
import contextlib
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

import _env
import common
import delegation
import guard
import hostenv
import piperd
import projects
import remotepeer
import remotes
import sessions

NEEDS_PTY = unittest.skipUnless(_env.pty_available(), "needs a pseudo-terminal")
SECRET = "sentinel-value-7f3a91"
HANDED = {"values": {"AGENT_PAT": SECRET, "LIBS": "/opt/handed-libs"}, "environment": {"GH_TOKEN": "$AGENT_PAT"}}
SERVER = {"id": "build", "label": "Build", "host": "build.example.com", "project_path": "/srv/projects", "mode": "service"}


def wait_for(pred, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return False


@contextlib.contextmanager
def handed(raw=HANDED):
    hostenv.receive(json.loads(json.dumps(raw)))
    try:
        yield
    finally:
        hostenv.release()


class OfferTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=_env.ROOT)
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "secrets")
        with open(self.path, "w") as f:
            f.write("export AGENT_PAT=%s\nexport LIBS=/opt/libs\nexport PROJECT_ONLY=x\n" % SECRET)

    def test_references_travel_and_literals_stay(self):
        personal = {"environment": {"GH_TOKEN": "$AGENT_PAT", "LIB_DIR": "${LIBS}", "LITERAL": "literal-secret",
                                    "MIXED": "literal $NOT_LOADED", "OPTS": "-Dtoken=$AGENT_PAT", "RESERVED": "$PROJECT_ONLY"}}
        offered = hostenv.offer([self.path], personal, {"PROJECT_ONLY"})
        self.assertEqual(offered["environment"], {"GH_TOKEN": "$AGENT_PAT", "LIB_DIR": "${LIBS}", "OPTS": "$OPTS"})
        # text around a reference is a value too: the server keeps Hole settings on disk
        self.assertEqual(offered["values"], {"AGENT_PAT": SECRET, "LIBS": "/opt/libs", "OPTS": "-Dtoken=" + SECRET})
        self.assertNotIn("literal", json.dumps(offered))

    def test_an_unreadable_file_refuses_the_start_and_names_no_value(self):
        with self.assertRaisesRegex(ValueError, "missing.*Nothing was started") as e:
            hostenv.offer([self.path, self.dir + "/absent"], {}, set())
        self.assertNotIn(SECRET, str(e.exception))
        self.assertIsNone(hostenv.offer([], {"environment": {"A": "$B"}}, set()))
        with open(self.path, "w") as f:
            f.write("".join("export V%d=%s\n" % (i, "x" * 1000) for i in range(240)))
        with mock.patch.object(hostenv, "MAX_BYTES", 100 << 10), self.assertRaisesRegex(ValueError, "too large"):
            hostenv.offer([self.path], {}, set())

    def test_only_requests_that_start_a_sandbox_carry_values(self):
        for path in ("/api/sessions", "/api/sessions/ab12/retry", "/api/sessions/ab12/approve", "/api/sessions/ab12/fix-excludes",
                     "/api/sessions/ab12/allow-uncovered", "/api/sessions/ab12/switch-agent", "/api/conversations/ab12/resume",
                     "/api/conversations/ab12/fork", "/api/conversations/ab12/continue", "/api/conversations/ab12/import",
                     "/api/inbox/start", "/api/feed/chat/start", "/api/prod/run", "/api/prod/investigate"):
            with self.subTest(path=path):
                self.assertTrue(hostenv.starts_session("POST", path, b""))
                self.assertFalse(hostenv.starts_session("GET", path, b""))
                self.assertFalse(hostenv.starts_session("POST", path, b'{"runtime": "direct"}'))
        for path in ("/api/sessions/ab12/send", "/api/sessions/ab12/stop", "/api/quiet", "/api/pending/x", "/api/settings/sandbox"):
            self.assertFalse(hostenv.starts_session("POST", path, b"{}"), path)
        self.assertTrue(hostenv.starts_session("POST", "/api/sessions/ab12/review/dispatch", b'{"target": "new"}'))
        self.assertFalse(hostenv.starts_session("POST", "/api/sessions/ab12/review/dispatch", b'{"target": "current"}'))


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: os.path.exists(remotes.FILE) and os.unlink(remotes.FILE))

    def entry(self, **kw):
        return remotes.save(dict(SERVER, **kw))

    def ssh(self, capable=True):
        sent = []

        def run(argv, input, **kw):
            payload = json.loads(input)
            sent.append(payload)
            body = {"capabilities": {"host_env": True} if capable else {}} if payload.get("path") == "/api/ping" else {"id": "ab12"}
            reply = {"_peer_identity": "a" * 32, "status": 200, "ctype": "application/json", "session": "ab12",
                     "body": base64.b64encode(json.dumps(body).encode()).decode()}
            self.assertNotIn(SECRET, " ".join(argv))
            return mock.Mock(returncode=0, stdout=json.dumps(reply).encode())
        return sent, mock.patch.object(remotes.subprocess, "run", side_effect=run)

    def test_the_switch_is_kept_per_server_and_only_for_the_service(self):
        self.assertNotIn("env_files", self.entry())
        self.assertIs(self.entry(env_files=True)["env_files"], True)
        self.assertNotIn("env_files", self.entry(env_files=False))
        with self.assertRaises(ValueError):
            self.entry(env_files="yes")
        with self.assertRaisesRegex(ValueError, "service"):
            remotes.save(dict(SERVER, id="plain", mode="ssh", env_files=True))

    def test_the_server_is_verified_before_any_value_leaves(self):
        self.entry()
        sent, ssh = self.ssh()
        with ssh:
            remotes.proxy("build", "POST", "/api/sessions", b'{"project":"shop"}', host_env=HANDED)
        self.assertEqual([p.get("path") for p in sent], ["/api/ping", "/api/sessions"])
        self.assertNotIn(SECRET, json.dumps(sent[0]))
        self.assertEqual((sent[1]["host_env"], sent[1]["expected_identity"]), (HANDED, "a" * 32))
        for call in (lambda: remotes.proxy("build", "POST", "/api/sessions", b"{}", host_env=HANDED),
                     lambda: remotes.transfer("build", {"id": "c" * 16}, host_env=HANDED),
                     lambda: remotes.delegation(remotes.get("build"), {"action": "start"}, host_env=HANDED)):
            sent, ssh = self.ssh(capable=False)
            with ssh, self.assertRaisesRegex(remotes.Rejected, "Update service"):
                call()
            self.assertNotIn(SECRET, json.dumps(sent))

    def test_an_unreachable_server_before_the_hand_over_is_a_refusal_not_an_unknown_outcome(self):
        self.entry()
        with mock.patch.object(remotes.subprocess, "run", side_effect=OSError("down")) as run:
            with self.assertRaisesRegex(remotes.Rejected, "Nothing was started"):
                remotes.proxy("build", "POST", "/api/sessions", b"{}", host_env=HANDED)
        self.assertEqual(run.call_count, 1)

    def peer(self, capable=True):
        info = {"capabilities": dict({"delegation": True, "transfer": True}, **({"host_env": True} if capable else {}))}
        return mock.patch.multiple(remotepeer, service_lock=mock.MagicMock(), require_service_root=mock.Mock(return_value=info),
                                   _service_info=mock.Mock(return_value=info))

    def test_the_peer_puts_the_values_into_the_one_start_request(self):
        req = {"mode": "service", "expected_identity": "a" * 32, "project_path": "/srv/projects", "method": "POST",
               "path": "/api/sessions", "body": base64.b64encode(b'{"project":"shop"}').decode(), "ctype": "application/json",
               "host_env": HANDED}
        with self.peer(), mock.patch.object(remotepeer, "_proxy_http", return_value={}) as forward:
            remotepeer.http(req)
            remotepeer.http({k: v for k, v in req.items() if k != "host_env"})
        bodies = [json.loads(base64.b64decode(c.args[0]["body"])) for c in forward.call_args_list]
        self.assertEqual(bodies, [{"project": "shop", "host_env": HANDED}, {"project": "shop"}])
        with self.peer(capable=False), mock.patch.object(remotepeer, "_proxy_http") as forward:
            with self.assertRaisesRegex(remotepeer.NotExecuted, "Update service"):
                remotepeer.http(req)
            with self.assertRaises(remotepeer.NotExecuted):
                remotepeer.http(dict(req, expected_identity=None))
        forward.assert_not_called()

    def test_the_peer_keeps_the_values_out_of_a_delegation_record(self):
        body = {"action": "start", "id": "b" * 32}
        req = {"mode": "service", "expected_identity": "a" * 32, "project_path": "/srv/projects", "delegation": body, "host_env": HANDED}
        with self.peer(), mock.patch.object(remotepeer, "_service_call", return_value=(200, {"status": "created"})) as call:
            remotepeer.delegation(req)
        self.assertEqual(call.call_args.args[2], dict(body, host_env=HANDED))
        self.assertNotIn("host_env", body)


class HandOverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _env.manager(cls, background=True)

    def setUp(self):
        self.addCleanup(_env.clear_sessions, self.m)
        self.addCleanup(hostenv.release)
        self.addCleanup(setattr, common, "HOST_ENV", {})
        self.policy(attestation=False, settings_review=False, env_files=[])

    def policy(self, **values):
        for k, v in values.items():
            self.addCleanup(self.m.policy.__setitem__, k, self.m.policy.get(k))
            self.m.policy[k] = v

    def project(self, name, settings="{}"):
        root = _env.make_project(name, {"src/a.txt": "a", ".hole/settings.json": settings})
        _env.register(name, root)
        return root

    def spawned(self):
        """Every spawn request's environment, as ptyhost gets it."""
        rows, call = {}, self.m.pty.call

        def spy(op, *a, **k):
            if op == "spawn":
                rows[k["id"]] = k
            return call(op, *a, **k)
        patch = mock.patch.object(self.m.pty, "call", side_effect=spy)
        patch.start()
        self.addCleanup(patch.stop)
        return rows

    def assertNowhere(self, *texts):
        """The value is in no file of this computer's Piper state and in none of these texts."""
        for text in texts:
            self.assertNotIn(SECRET, text)
        for base in (common.PIPER_HOME, _env.HOME):
            for directory, _, files in os.walk(base):
                for name in files:
                    path = os.path.join(directory, name)
                    if os.path.isfile(path) and not os.path.islink(path):
                        with open(path, "rb") as f:
                            self.assertNotIn(SECRET.encode(), f.read(), path)

    @NEEDS_PTY
    def test_the_sandbox_gets_the_values_and_nothing_writes_them(self):
        self.project("handed-start")
        spawned = self.spawned()
        with handed():
            s = self.m.create("handed-start")
        self.assertTrue(wait_for(lambda: s.state == "ready"), (s.state, s.detail))
        self.assertEqual(spawned[s.id]["env"]["AGENT_PAT"], SECRET)
        self.assertNotIn(SECRET, json.dumps(spawned[s.id]["argv"]))
        self.assertEqual(common.read_json(s.hole_settings, {})["environment"]["GH_TOKEN"], "$AGENT_PAT")
        self.assertIsNone(s.handed)   # the start is over
        self.assertEqual(s.handed_env, ["AGENT_PAT", "LIBS"])
        info = self.m.settings_tool(s, "piper_session", {})
        self.assertIn(["AGENT_PAT", "LIBS"], [f["loaded"] for f in info["env_files"]])
        self.assertNowhere(json.dumps(s.to_json()), json.dumps(info), json.dumps(common.HOST_ENV))

    @NEEDS_PTY
    def test_a_blocked_and_a_failed_start_write_nothing_and_the_next_attempt_gets_its_own(self):
        root = _env.make_project("handed-blocked", {"src/a.txt": "a", "config/secrets/p.properties": "pw=1", ".hole/settings.json": "{}"})
        _env.register("handed-blocked", root)
        self.policy(settings_review=True)
        spawned = self.spawned()
        with handed():
            s = self.m.create("handed-blocked")
        self.assertTrue(wait_for(lambda: s.state == "blocked"), (s.state, s.detail))
        self.assertIsNone(s.handed)
        self.assertNowhere(json.dumps(s.to_json()))
        self.m.approve(s.id)   # e.g. from a phone: this request carried nothing
        self.assertTrue(wait_for(lambda: s.state == "ready"), (s.state, s.detail))
        self.assertNotIn("AGENT_PAT", spawned[s.id]["env"])
        self.assertIn("previous start", s.handed_warning)
        self.assertEqual(s.handed_env, [])
        self.m.stop(s.id)
        self.assertTrue(wait_for(lambda: s.state == "exited"))
        with handed(), mock.patch.object(self.m, "_env", side_effect=RuntimeError("spawn refused")):
            self.m.retry(s.id)
            self.assertTrue(wait_for(lambda: s.state == "error"), (s.state, s.detail))
        self.assertEqual(s.handed_warning, "")
        self.assertIsNone(s.handed)
        self.assertNowhere(json.dumps(s.to_json()))

    def test_two_starts_at_once_never_see_each_others_values(self):
        for name in ("handed-a", "plain-b"):
            self.project(name)
        self.policy(env_files=[])
        both, seen = threading.Barrier(2, timeout=10), {}
        real = self.m._base_settings

        def base(s=None):
            both.wait()   # both starts have read their environment; now both build their settings
            out = real(s)
            seen[s.project] = (common.expandvars("$LIBS/x"), guard._dest_raw("$AGENT_PAT", None, "/p"),
                               (out[0].get("environment") or {}).get("GH_TOKEN"), self.m._env(s).get("AGENT_PAT"))
            both.wait()
            raise RuntimeError("enough")
        with mock.patch.object(self.m, "_base_settings", side_effect=base):
            with handed():
                a = self.m.create("handed-a")
            b = self.m.create("plain-b")
            self.assertTrue(wait_for(lambda: a.state == b.state == "error"), (a.detail, b.detail))
        self.assertEqual(seen["handed-a"], ("/opt/handed-libs/x", "/p/" + SECRET, "$AGENT_PAT", SECRET))
        self.assertEqual(seen["plain-b"], ("$LIBS/x", "/p/$AGENT_PAT", None, None))
        self.assertEqual(common.HOST_ENV, {})

    def test_the_servers_own_file_wins_and_its_rules_still_strip(self):
        path = os.path.join(_env.ROOT, "server-env")
        with open(path, "w") as f:
            f.write("export LIBS=/srv/libs\n")
        self.policy(env_files=[path])
        s = sessions.Session(project="q", path="/x/q")
        s.handed = {"values": dict(HANDED["values"]), "environment": {"GH_TOKEN": "$AGENT_PAT", "NPM_TOKEN": "$AGENT_PAT", "GITLAB_TOKEN": "$AGENT_PAT"}}
        env = self.m._env(s)
        self.assertEqual((env["LIBS"], env["AGENT_PAT"]), ("/srv/libs", SECRET))
        mapped = self.m._base_settings(s)[0]["environment"]
        self.assertEqual(mapped["GH_TOKEN"], "$AGENT_PAT")
        self.assertFalse({"NPM_TOKEN", "GITLAB_TOKEN"} & set(mapped))   # a secret name this server does not allow

    def test_a_direct_session_gets_nothing(self):
        self.project("handed-direct")
        with handed(), mock.patch.object(self.m, "_start"):
            s = self.m.create("handed-direct", runtime="direct")
        self.assertIsNone(s.handed)
        self.assertEqual(s.handed_env, [])

    def test_an_interrupted_verification_without_the_values_fails_closed(self):
        self.policy(attestation=True)
        s = sessions.Session(project="q", path="/x/q", state="attesting", handed_env=["AGENT_PAT"])
        with mock.patch.object(self.m, "_fail") as fail, mock.patch.object(self.m, "_preflight") as preflight:
            self.m._attest(s, True)
        preflight.assert_not_called()
        self.assertIn("start the session again", fail.call_args.args[1][0])

    # ---------------------------------------------------------------- the requests that start a session
    def requests(self, *calls, headers=()):
        """POST these (path, body) pairs over one kept connection: the same piperd thread serves them all."""
        server = piperd.ThreadingHTTPServer(("127.0.0.1", 0), piperd.Handler)
        replies = []
        with mock.patch.multiple(piperd, MANAGER=self.m, PORT=server.server_port):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            try:
                for path, body in calls:
                    c.request("POST", path, json.dumps(body), dict(headers, **{
                        "Authorization": "Bearer " + common.mint_token("host-env"), "Content-Type": "application/json"}))
                    r = c.getresponse()
                    replies.append((r.status, r.read().decode()))
                return replies
            finally:
                c.close()
                server.shutdown()
                server.server_close()

    def request(self, path, body, headers=()):
        return self.requests((path, body), headers=headers)[0]

    def test_the_next_request_on_the_same_connection_carries_nothing(self):
        self.project("handed-first")
        self.project("plain-second")
        with mock.patch.object(self.m, "_start"):
            replies = self.requests(("/api/sessions", {"project": "handed-first", "host_env": HANDED}),
                                    ("/api/sessions", {"project": "plain-second"}))
        first, second = (self.m.sessions[json.loads(text)["id"]] for _, text in replies)
        self.assertEqual((first.handed, second.handed), (HANDED, None))

    def test_the_api_takes_the_values_off_the_body_and_binds_them_to_the_new_session(self):
        self.project("handed-api")
        with mock.patch.object(self.m, "_start"):
            status, reply = self.request("/api/sessions", {"project": "handed-api", "host_env": HANDED})
            self.assertEqual(status, 202, reply)
            s = self.m.sessions[json.loads(reply)["id"]]
            self.assertEqual(s.handed, HANDED)
            self.assertNowhere(reply)
            s.state = "blocked"
            self.assertEqual(self.request("/api/sessions/%s/approve" % s.id, {})[0], 200)
            self.assertIsNone(s.handed)
        self.assertIn("handed_warning", sessions.Session.LISTED)
        self.assertNotIn("handed_env", sessions.Session.LISTED)

    def test_a_refused_set_starts_nothing_and_repeats_no_value(self):
        self.project("handed-refused")
        for bad in ({"values": {"A B": SECRET}, "environment": {}}, {"values": {"A": SECRET + "\0"}, "environment": {}},
                    {"values": {"A": [SECRET]}, "environment": {}}, {"values": {"A": "x"}, "environment": {"B": SECRET}}, SECRET, None):
            with self.subTest(bad=type(bad).__name__), mock.patch.object(self.m, "create") as create:
                status, reply = self.request("/api/sessions", {"project": "handed-refused", "host_env": bad})
                self.assertEqual(status, 400)
                create.assert_not_called()
                self.assertNowhere(reply)
        reserved = {"values": {"AGENT_PAT": "x", "PATH": "/evil", "PIPER_HOME": "/evil"}, "environment": {"A": "$AGENT_PAT", "B": "$PATH"}}
        with handed(reserved):
            self.assertEqual(hostenv.current(), {"values": {"AGENT_PAT": "x"}, "environment": {"A": "$AGENT_PAT"}})

    def test_every_other_way_to_start_binds_on_the_requests_own_thread(self):
        self.project("handed-ways")
        started = []
        with mock.patch.object(self.m, "_start"), handed():
            def ended(**kw):
                s = sessions.Session(project="handed-ways", path=projects.find("handed-ways")["path"], state="blocked", **kw)
                self.m.sessions[s.id] = s
                return s
            s = ended()
            self.m.approve(s.id)
            started.append(("approve", s))
            s = ended()
            self.m.retry(s.id)
            started.append(("retry", s))
            s = ended(coverage=[{"root": projects.find("handed-ways")["path"], "kind": "project", "uncovered": ["src/a.txt"]}])
            self.m.fix_excludes(s.id)
            started.append(("fix-excludes", s))
            s = ended(coverage=[{"root": projects.find("handed-ways")["path"], "kind": "project", "uncovered": ["src/b.txt"]}])
            self.m.allow_uncovered(s.id)
            started.append(("allow-uncovered", s))
            started.append(("production check", self.m._prod_create("task")))
        for what, s in started:
            with self.subTest(what=what):
                self.assertEqual((s.handed or {}).get("values", {}).get("AGENT_PAT"), SECRET)

    def test_a_delegation_start_binds_and_its_record_has_no_value(self):
        seen = []

        def receive(body):
            seen.append((body, hostenv.current()))
            return {"status": "created"}
        with mock.patch.object(self.m, "delegation_request", side_effect=receive), \
                mock.patch.object(piperd.Handler, "_local_gui", return_value=True):
            status, _ = self.request("/api/delegation", {"action": "start", "id": "b" * 32, "host_env": HANDED})
        self.assertEqual(status, 200)
        self.assertEqual(seen, [({"action": "start", "id": "b" * 32}, HANDED)])

    # ---------------------------------------------------------------- the computer that asks
    def test_the_proxy_adds_the_values_to_a_start_only(self):
        reply = {"status": 200, "ctype": "application/json", "body": base64.b64encode(b"{}").decode()}
        calls = []
        with mock.patch.object(remotes, "get", return_value=dict(SERVER, env_files=True)), \
                mock.patch.object(self.m, "host_env_offer", return_value=HANDED) as offer, \
                mock.patch.object(remotes, "proxy", side_effect=lambda *a, **k: calls.append((a[2], k)) or reply):
            for path in ("/api/sessions/ab12/send", "/api/sessions/ab12/retry"):
                self.assertEqual(self.request(path, {}, {"X-Piper-Environment": "build"})[0], 200)
            offer.side_effect = ValueError("Environment files could not be read on this computer")
            self.assertEqual(self.request("/api/sessions", {}, {"X-Piper-Environment": "build"})[0], 400)
        self.assertEqual(calls, [("/api/sessions/ab12/send", {}), ("/api/sessions/ab12/retry", {"host_env": HANDED})])

    def test_the_switch_decides_and_the_audit_names_only(self):
        path = os.path.join(_env.ROOT, "client-env")
        with open(path, "w") as f:
            f.write("export AGENT_PAT=%s\n" % SECRET)
        self.addCleanup(os.unlink, path)
        self.policy(env_files=[path])
        open(common.AUDIT_FILE, "w").close()
        self.assertIsNone(self.m.host_env_offer(SERVER))
        self.assertIsNone(self.m.host_env_offer(dict(SERVER, mode="ssh", env_files=True)))
        self.assertEqual(self.m.host_env_offer(dict(SERVER, env_files=True))["values"], {"AGENT_PAT": SECRET})
        with open(common.AUDIT_FILE) as f:
            text = f.read()
        self.assertIn("AGENT_PAT", text)
        self.assertNotIn(SECRET, text)


if __name__ == "__main__":
    unittest.main()
