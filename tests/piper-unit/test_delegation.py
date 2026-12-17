"""Remote task delegation, with real separate Git checkouts and a simulated SSH boundary."""
import base64
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import threading
import unittest
from unittest import mock

import _env
import common
import delegation
import piperd
import remotes
import remotepeer
import sessions


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=Tester", "-c", "user.email=test@example.com", "-C", root, *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class DelegationTest(unittest.TestCase):
    def patched(self, target, attribute, **kwargs):
        patch = mock.patch.object(target, attribute, **kwargs)
        value = patch.start()
        self.addCleanup(patch.stop)
        return value

    def setUp(self):
        self.local, self.remote = _env.manager(self), _env.manager(self)
        self.addCleanup(_env.clear_sessions, self.local)
        self.addCleanup(_env.clear_sessions, self.remote)
        self.patched(self.remote, "_start")
        name = self._testMethodName.removeprefix("test_")
        self.src = Path(_env.make_project("local-" + name, {"code.txt": "base\n", "old.txt": "gone\n"})).resolve()
        self.dst = self.src.with_name("remote-" + name)
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "--all")
        git(self.src, "commit", "-qm", "base")
        self.base = git(self.src, "rev-parse", "HEAD")
        git(self.src, "clone", "-q", "--", str(self.src), str(self.dst))
        origin = "https://example.com/example/repo.git"
        git(self.src, "remote", "add", "origin", origin)
        git(self.dst, "remote", "set-url", "origin", "git@example.com:example/repo.git")
        self.src_key, self.dst_key = "local-" + name, "remote-" + name
        _env.register(self.src_key, str(self.src))
        _env.register(self.dst_key, str(self.dst))
        self.local.repo_top(str(self.src), record="start")
        self.parent = sessions.Session(project=self.src_key, path=str(self.src), state="working", runtime="direct")
        self.local.sessions[self.parent.id] = self.parent
        self.parent.save()
        os.makedirs(self.parent.box, exist_ok=True)
        self.card = self.patched(self.local, "ask", return_value=True)
        self.entry = dict(id="server", label="Server", host="server-alias", mode="service", identity="a" * 32)
        self.patched(remotes, "entries", return_value=[self.entry])
        self.patched(remotes, "get", return_value=self.entry)
        self.transport = self.patched(remotes, "delegation", side_effect=self.deliver)
        self.last_start = None

    def deliver(self, entry, request, host_env=None):
        self.assertEqual(entry["identity"], "a" * 32)
        if request["action"] == "start":
            self.last_start = request
        return self.remote.delegation_request(json.loads(json.dumps(request)))

    def start(self, **args):
        return self.local.tool(self.parent, "delegate_session", dict({"action": "start", "task": "Work on this change",
                                "user_requested": True, "project": self.dst_key, "base": self.base,
                                "branch": "main", "agent": "codex", "runtime": "hole"}, **args))

    def action(self, action, tid, **args):
        return self.local.tool(self.parent, "delegate_session", {"action": action, "id": tid, **args})

    def test_patch_and_result(self):
        (self.src / "committed.txt").write_text("private commit\n")
        git(self.src, "add", "committed.txt")
        git(self.src, "commit", "-qm", "not published")
        git(self.src, "update-ref", "refs/remotes/origin/main", self.base)
        (self.src / "code.txt").write_text("staged\n")
        git(self.src, "add", "code.txt")
        (self.src / "code.txt").write_text("working\n")
        (self.src / "old.txt").unlink()
        (self.src / "benchmark.dat").write_bytes(b"\xff\0data")
        (self.src / "brief.md").write_text("Design details\n")
        before = git(self.src, "status", "--porcelain=v1")

        def approve(_kind, _session, summary, payload, **_):
            self.transport.assert_not_called()
            self.assertTrue(payload["_force_approval"])
            self.assertIn("1 variables", json.dumps(payload["evidence"]))   # secrets leave with it: the card says so
            self.assertNotIn("handed-value", summary + json.dumps(payload))
            for value in ("server-alias", "Environment files of this computer: 1 variables", "codex (hole)", self.base, "Delete old.txt", "brief.md", "benchmark.dat"):
                self.assertIn(value, summary)
            (self.src / "code.txt").write_text("changed during approval\n")
            return True
        self.card.side_effect = approve
        offer = self.patched(self.local, "host_env_offer", return_value={"values": {"A": "handed-value"}, "environment": {}})
        started = self.start(base=None, files=["brief.md"], new_files=["benchmark.dat"], output="out")
        tid = started["id"]
        child = self.remote.get(started["session"])
        wt = Path(child.path)
        self.assertEqual((started["agent"], started["runtime"], started["base"]), ("codex", "hole", self.base))
        self.assertEqual(self.transport.call_args.args[2], offer.return_value)   # beside the request, never in its record
        self.assertNotIn("handed-value", json.dumps([self.last_start, started]))
        self.assertTrue(started["worktree"].startswith("delegation-"))
        self.assertEqual(git(wt, "rev-parse", "HEAD"), self.base)
        self.assertEqual((wt / "committed.txt").read_text(), "private commit\n")
        self.assertEqual((wt / "code.txt").read_text(), "working\n")
        self.assertEqual((wt / "benchmark.dat").read_bytes(), b"\xff\0data")
        self.assertFalse((wt / "old.txt").exists())
        self.assertEqual((wt / ("piper-inputs-" + tid) / "brief.md").read_text(), "Design details\n")
        self.assertEqual(git(self.src, "status", "--porcelain=v1"), before)
        self.assertEqual(git(self.dst, "status", "--porcelain=v1"), "")
        self.assertEqual(self.parent.state, "working")
        self.assertEqual(self.remote.delegation_request(self.last_start)["session"], child.id)

        self.assertFalse(self.action("result", tid)["reported"])
        (wt / "out").mkdir()
        (wt / "out" / "change.patch").write_bytes(b"representation of patch")
        self.remote.tool(child, "report_result", {"summary": "Changed the code.", "outputs": "out"})
        result = self.action("result", tid)
        self.assertEqual(result["summary_from_other_agent"], "Changed the code.")
        self.assertEqual((Path(result["directory"]) / "change.patch").read_bytes(), b"representation of patch")
        self.assertEqual(self.action("result", tid), result)
        self.card.assert_called_once()

    def test_text_analysis_controls_and_connection_loss(self):
        def lost_reply(entry, request, host_env=None):
            self.deliver(entry, request)
            raise remotes.Unavailable("lost reply")
        self.transport.side_effect = lost_reply
        started = self.start(agent="claude", runtime="direct", task="Analyze the code")
        tid = started["id"]
        self.assertEqual(started["outcome"], "unknown")
        self.transport.side_effect = self.deliver
        # A fresh manager restores the child's association from the saved session metadata.
        child = next(iter(self.remote.sessions.values()))
        saved = common.read_json(os.path.join(child.dir, "meta.json"), {})
        child = sessions.Session(**saved)
        self.remote.sessions[child.id] = child
        self.remote._delegation_init()
        status = self.action("status", tid)
        self.assertEqual((status["session"], status["agent"], status["runtime"]), (child.id, "claude", "direct"))
        outsider = sessions.Session(path=str(self.src), project=self.src_key, runtime="direct")
        with self.assertRaisesRegex(ValueError, "does not belong"):
            self.local.tool(outsider, "delegate_session", {"action": "stop", "id": tid})
        self.remote.tool(child, "report_result", {"summary": "No changes needed."})
        self.assertEqual(self.action("result", tid)["summary_from_other_agent"], "No changes needed.")
        self.assertNotIn("directory", self.action("result", tid))
        child.state = "waiting"
        message = {"message_id": "b" * 32, "text": "Check the second case"}
        with (mock.patch.object(self.remote, "input_pending", return_value=True) as pending,
              mock.patch.object(self.remote, "_istate_at_prompt", return_value=True),
              mock.patch.object(self.remote, "_turn_running", return_value=False),
              mock.patch.object(self.remote, "type_text", return_value=True) as send):
            self.assertEqual(self.action("followup", tid, **message)["delivery"], "waiting")
            send.assert_not_called()
            pending.return_value = False
            self.assertEqual(self.action("followup", tid, **message)["delivery"], "sent")
            self.assertEqual(self.action("followup", tid, **message)["delivery"], "sent")
            send.assert_called_once()
            another = dict(message, message_id="c" * 32)
            send.side_effect = OSError("PTY reply lost")
            self.assertEqual(self.action("followup", tid, **another)["delivery"], "unknown")
            send.reset_mock()
            self.assertEqual(self.action("followup", tid, **another)["delivery"], "unknown")
            send.assert_not_called()
        with mock.patch.object(self.remote, "stop", side_effect=lambda _sid: setattr(child, "state", "stopping")) as stop:
            self.assertEqual(self.action("stop", tid)["status"], "stopping")
            self.assertEqual(self.action("stop", tid)["status"], "stopping")
            stop.assert_called_once_with(child.id)
        self.card.assert_called_once()

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "explicit user request"):
            self.start(user_requested=False)
        self.card.assert_not_called()
        with self.assertRaisesRegex(ValueError, "traversal|invalid delegation path"):
            self.start(files=["../elsewhere"])
        (self.src / ".env").write_text("PRIVATE=example\n")
        with mock.patch.object(self.local, "hidden_for", return_value=lambda name: name == ".env"):
            with self.assertRaisesRegex(ValueError, "hidden or protected"):
                self.start(files=[".env"])
        (self.src / "link").symlink_to(self.src / "code.txt")
        with self.assertRaises(OSError):
            self.start(files=["link"])
        other = self.src / ".claude" / "worktrees" / "other" / "private.txt"
        other.parent.mkdir(parents=True)
        other.write_text("unrelated worktree\n")
        with self.assertRaisesRegex(ValueError, "hidden or protected"):
            self.start(files=[str(other.relative_to(self.src))])
        self.card.assert_not_called()
        self.card.return_value = False
        with self.assertRaisesRegex(ValueError, "declined"):
            self.start()
        self.transport.assert_not_called()
        self.card.reset_mock(return_value=True)
        self.card.return_value = True
        with self.assertRaisesRegex(ValueError, "exact base commit"):
            self.start(branch="different")
        self.assertFalse(self.remote.sessions)
        self.assertFalse((self.dst / ".claude" / "worktrees").exists())

    def test_result_rejects_unapproved_output_and_changed_peer(self):
        started = self.start(output="out")
        child = self.remote.get(started["session"])
        (Path(child.path) / "out").mkdir()
        (Path(child.path) / "out" / "link").symlink_to(self.src / "code.txt")
        with self.assertRaisesRegex(ValueError, "directory approved"):
            self.remote.tool(child, "report_result", {"summary": "result", "outputs": "other"})
        with self.assertRaises(OSError):
            self.remote.tool(child, "report_result", {"summary": "result", "outputs": "out"})
        self.assertFalse(self.action("result", started["id"])["reported"])
        self.entry["identity"] = "d" * 32
        with self.assertRaisesRegex(ValueError, "identity"):
            self.action("stop", started["id"])


class DelegationTransportTest(unittest.TestCase):
    def test_controller_endpoint_is_only_for_its_loopback_peer(self):
        server = piperd.ThreadingHTTPServer(("127.0.0.1", 0), piperd.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        manager = mock.Mock()
        manager.delegation_request.return_value = {"status": "not_found"}
        packet = {"action": "status", "id": "b" * 32}

        def request(token=None, **extra):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            headers = dict(extra, **{"Content-Type": "application/json"})
            if token:
                headers["Authorization"] = "Bearer " + token
            try:
                connection.request("POST", "/api/delegation", json.dumps(packet), headers)
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        with (mock.patch.object(piperd, "MANAGER", manager), mock.patch.object(piperd, "PORT", server.server_port)):
            self.assertEqual(request()[0], 403)
            self.assertEqual(request(common.own_token("remote"))[0], 403)
            token = common.own_token("gui")
            self.assertEqual(request(token, **{"X-Piper-Environment": "server"})[0], 403)
            self.assertEqual(request(token, Origin=f"http://127.0.0.1:{server.server_port}")[0], 403)
            manager.delegation_request.assert_not_called()
            self.assertEqual(request(token), (200, {"status": "not_found"}))
        manager.delegation_request.assert_called_once_with(packet)

    def test_archive_rejects_paths_links_and_digest_mismatch(self):
        for name, kind in (("../outside", tarfile.REGTYPE), ("files/link", tarfile.SYMTYPE), ("a/.git/x", tarfile.REGTYPE)):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w:gz") as tf:
                item = tarfile.TarInfo(name)
                item.type = kind
                tf.addfile(item)
            with self.assertRaises(ValueError):
                delegation._members(data.getvalue())
        with self.assertRaisesRegex(ValueError, "checksum"):
            delegation._decode(base64.b64encode(b"tampered").decode(), "a" * 64)

    def test_peer_gates_the_operation_and_checks_capability(self):
        with self.assertRaises(remotepeer.NotExecuted):
            remotepeer.delegation({"mode": "ssh", "expected_identity": "a" * 32})
        req = {"mode": "service", "expected_identity": "a" * 32, "project_path": "/projects",
               "delegation": {"action": "status", "id": "b" * 32}}
        with (mock.patch.object(remotepeer, "service_lock"),
              mock.patch.object(remotepeer, "require_service_root", return_value={"capabilities": {}}) as check,
              mock.patch.object(remotepeer, "_service_call", return_value=(200, {"status": "not_found"})) as call):
            with self.assertRaisesRegex(remotepeer.NotExecuted, "Update"):
                remotepeer.delegation(req)
            call.assert_not_called()
            check.return_value = {"capabilities": {"delegation": True}}
            self.assertEqual(remotepeer.delegation(req), {"status": "not_found"})
            call.assert_called_once_with("POST", "/api/delegation", req["delegation"], timeout=25)


if __name__ == "__main__":
    unittest.main()
