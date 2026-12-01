"""coreupdate: the update prompt is offered only where `piper update` (git pull --ff-only) can take it - a branch
with an upstream, nothing ahead, no modified tracked file. A checkout detached at a release tag (an extension's
wrapper pins it) is never offered one and never asks the network. The newest release comes from `git ls-remote`
of the upstream remote, not the GitHub API; /api/update is the local GUI's only."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first)
import common
import coreupdate
import piperd
from test_extapi import REMOTE_HOST, call
from test_piperd import FakeManager

GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GIT_ENV.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


class Repo:
    """A bare 'origin' with release tags and a clone of it (the Piper checkout under test)."""

    def __init__(self, root: Path):
        self.origin, self.seed, self.work = root / "origin.git", root / "seed", root / "work"
        git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(root, "init", "-q", "-b", "main", str(self.seed))
        self.commit(self.seed, "one")
        git(self.seed, "tag", "-a", "v0.1.0", "-m", "Piper 0.1.0")
        git(self.seed, "remote", "add", "origin", str(self.origin))
        git(self.seed, "push", "-q", "origin", "main", "--tags")
        git(root, "clone", "-q", str(self.origin), str(self.work))

    @staticmethod
    def commit(cwd, name):
        (Path(cwd) / "piper").mkdir(exist_ok=True)
        (Path(cwd) / "piper" / (name + ".py")).write_text("# " + name + "\n")
        git(cwd, "add", "-A")
        git(cwd, "commit", "-q", "-m", name)

    def release(self, tag, piperd=None, apis=None):
        if piperd is not None:   # what `piperd.py --print-url` does in that release (coreupdate's smoke test)
            (self.seed / "piper" / "piperd.py").write_text(piperd)
        if apis is not None:
            (self.seed / "piper" / "extensions.py").write_text("APIS = %r\n" % (apis,))
        self.commit(self.seed, tag)
        git(self.seed, "tag", "-a", tag, "-m", tag)
        git(self.seed, "push", "-q", "origin", "main", "--tags")


class CoreUpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_env.ROOT))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = Repo(self.tmp)
        self.enterContext(mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}))
        self.addCleanup(coreupdate._cached.clear)
        self.addCleanup(coreupdate._undeliverable.clear)

    def check(self):
        coreupdate.check(str(self.repo.work), str(self.repo.work / "piper"))
        return coreupdate.state(False, True)

    def test_a_branch_checkout_is_offered_a_newer_release_tag(self):
        self.assertEqual(self.check()["available"], "")          # up to date: nothing to offer
        self.repo.release("v0.2.0")
        st = self.check()
        self.assertEqual((st["available"], st["current"], st["updatable"]), ("0.2.0", "0.1.0", True))
        # a pending restart (piperd runs older code than its checkout) comes first
        self.assertEqual(coreupdate.state(True, True)["available"], "")
        ok, message = coreupdate.update(str(self.repo.work))
        self.assertTrue(ok, message)
        self.assertEqual(git(self.repo.work, "describe", "--tags"), "v0.2.0")
        self.assertEqual(coreupdate.state(False, True)["available"], "")   # until the restarted piperd checks

    def test_a_checkout_pinned_to_a_tag_is_never_offered_and_never_asks_the_network(self):
        git(self.repo.work, "-c", "advice.detachedHead=false", "checkout", "-q", "v0.1.0")
        self.repo.release("v0.2.0")
        with mock.patch.object(coreupdate, "remote_latest", side_effect=AssertionError("network")):
            st = self.check()
        self.assertEqual((st["available"], st["updatable"], st["reason"]), ("", False, "pinned"))
        ok, message = coreupdate.update(str(self.repo.work))
        self.assertFalse(ok)
        self.assertIn("pinned", message)
        self.assertEqual(git(self.repo.work, "describe", "--tags"), "v0.1.0")

    def test_modified_ahead_or_upstream_less_checkouts_are_not_offered(self):
        self.repo.release("v0.2.0")
        (self.repo.work / "piper" / "one.py").write_text("changed\n")
        self.assertEqual(self.check()["reason"], "modified")
        git(self.repo.work, "checkout", "-q", "--", ".")
        (self.repo.work / "untracked.txt").write_text("x")      # an untracked file does not block a fast-forward
        self.assertEqual(self.check()["available"], "0.2.0")
        Repo.commit(self.repo.work, "mine")
        st = self.check()
        self.assertEqual((st["available"], st["reason"]), ("", "ahead"))
        git(self.repo.work, "checkout", "-q", "-b", "own")
        self.assertEqual(self.check()["reason"], "no-upstream")
        self.assertFalse(coreupdate.update(str(self.repo.work))[0])

    def test_only_release_tags_count_and_an_unreachable_remote_offers_nothing(self):
        self.repo.release("v0.10.0")
        for tag in ("v0.9.0", "v1.0.0-rc1", "desktop-v9.0.0", "x9.0.0"):
            git(self.repo.seed, "tag", tag)
        git(self.repo.seed, "push", "-q", "origin", "--tags")
        self.assertEqual(coreupdate.remote_latest(str(self.repo.work), "origin"), "0.10.0")
        git(self.repo.work, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        self.assertEqual(self.check()["available"], "")


    def test_a_branch_without_the_release_tag_is_not_offered_it_again_after_a_pull(self):
        git(self.repo.seed, "push", "-q", "origin", "main:feature")
        git(self.repo.work, "fetch", "-q")
        git(self.repo.work, "checkout", "-q", "-b", "feature", "--track", "origin/feature")
        self.repo.release("v0.2.0")                                   # tagged on main only
        self.assertEqual(self.check()["available"], "0.2.0")
        ok, message = coreupdate.update(str(self.repo.work))
        self.assertFalse(ok)
        self.assertIn("does not have Piper 0.2.0", message)
        self.assertEqual(self.check()["available"], "")              # a later check does not bring it back

    def test_piper_inside_another_repository_is_never_offered_its_tags(self):
        inner = self.repo.work / "bundled"
        inner.mkdir()
        Repo.commit(inner, "core")                                   # bundled/piper/core.py in the outer repository
        self.repo.release("v0.2.0")
        with mock.patch.object(coreupdate, "remote_latest", side_effect=AssertionError("network")):
            coreupdate.check(str(inner), str(inner / "piper"))
        st = coreupdate.state(False, True)
        self.assertEqual((st["available"], st["reason"]), ("", "embedded"))
        ok, message = coreupdate.update(str(inner))
        self.assertFalse(ok)
        self.assertIn("another repository", message)

    def test_git_never_prompts_over_ssh(self):
        with mock.patch.object(coreupdate.subprocess, "run", wraps=subprocess.run) as run:
            coreupdate._git(str(self.repo.work), "status")
        self.assertEqual(run.call_args.kwargs["env"]["GIT_SSH_COMMAND"], "ssh -oBatchMode=yes")


class UpdateRouteTest(unittest.TestCase):
    def setUp(self):
        piperd.MANAGER = FakeManager()
        self.enterContext(mock.patch.dict(os.environ, {"PIPER_ALLOWED_HOSTS": REMOTE_HOST}))
        self.audit = []
        self.enterContext(mock.patch.object(common, "audit", self.audit.append))
        self.gui = common.own_token("gui")
        piperd.RESTART.clear()
        self.addCleanup(piperd.RESTART.clear)

    def test_only_the_local_gui_updates_and_never_restarts_by_itself(self):
        with mock.patch.object(coreupdate, "update", return_value=(True, "")) as update, \
                mock.patch.object(piperd, "schedule_restart") as restart:
            for tok, host, extra in ((common.own_token("remote"), REMOTE_HOST, ""), (common.own_token("tty"), None, ""),
                                     (self.gui, None, "X-Piper-Environment: dev\r\n")):
                kw = {"host": host} if host else {}
                self.assertEqual(call("POST", "/api/update", tok, {}, extra=extra, **kw)[0], 403)
            update.assert_not_called()
            update.return_value = (False, "This Piper is pinned to a release by whoever installed it; update it there.")
            status, data = call("POST", "/api/update", self.gui, {})
            self.assertEqual(status, 409)
            self.assertIn("pinned", data["error"])
            update.return_value = (True, "")
            self.assertEqual(call("POST", "/api/update", self.gui, {}), (200, {"ok": True}))
            restart.assert_not_called()   # the GUI asks POST /api/restart and shows its status screen
        self.assertEqual([e["ok"] for e in self.audit if e.get("event") == "piper-update"], [False, True])

    def test_state_reports_the_cached_offer_and_who_may_take_it(self):
        self.addCleanup(coreupdate._cached.clear)
        coreupdate._cached.update(updatable=True, reason="", current="0.1.0", latest="0.2.0")
        with mock.patch.object(piperd.codebuild, "on_disk", return_value=piperd.codebuild.LOADED), \
                mock.patch.object(coreupdate, "_git", side_effect=AssertionError("state never runs git")):
            st = call("GET", "/api/state", self.gui)[1]["core_update"]
            self.assertEqual((st["available"], st["can_update"]), ("0.2.0", True))
            st = call("GET", "/api/state", common.own_token("remote"), host=REMOTE_HOST)[1]["core_update"]
            self.assertEqual((st["available"], st["can_update"]), ("0.2.0", False))
            self.assertIsNone(call("GET", "/api/state", common.own_token("tty"))[1]["core_update"])

    def test_a_test_process_never_starts_the_network_check(self):
        with mock.patch.object(coreupdate.threading, "Thread") as thread:
            coreupdate.start_thread(True)
            thread.assert_not_called()


STARTS = "import sys\nsys.exit(0)\n"


class ReleaseFollowTest(unittest.TestCase):
    """A checkout its installer lets follow releases (git config piper.follow releases; an extension's wrapper
    clones it shallow at a release tag) is offered the newest release and moved to its tag - or back on failure."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_env.ROOT))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = Repo(self.tmp)
        self.enterContext(mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}))
        self.addCleanup(coreupdate._cached.clear)
        self.addCleanup(coreupdate._undeliverable.clear)
        self.enterContext(mock.patch.object(coreupdate.extensions, "_DONE", True))
        self.enterContext(mock.patch.object(coreupdate.extensions, "DIRS", []))
        self.work = self.tmp / "shallow"
        git(self.tmp, "-c", "advice.detachedHead=false", "clone", "-q", "--depth", "1", "--branch", "v0.1.0",
            "file://" + str(self.repo.origin), str(self.work))
        git(self.work, "config", "piper.follow", "releases")

    def check(self):
        coreupdate.check(str(self.work), str(self.work / "piper"))
        return coreupdate.state(False, True)

    def tag(self):
        return git(self.work, "describe", "--tags", "--exact-match", "HEAD")

    def test_it_is_offered_the_newest_release_and_moved_to_its_tag(self):
        self.assertEqual(self.check()["available"], "")
        self.repo.release("v0.2.0", piperd=STARTS)
        self.repo.release("v0.3.0", piperd=STARTS)
        st = self.check()
        self.assertEqual((st["available"], st["current"], st["mode"], st["updatable"]),
                         ("0.3.0", "0.1.0", "release", True))
        ok, message = coreupdate.update(str(self.work))
        self.assertTrue(ok, message)
        self.assertEqual(self.tag(), "v0.3.0")
        self.assertEqual(coreupdate.state(False, True)["available"], "")   # until the restarted piperd checks
        self.assertEqual(self.check()["available"], "")                    # and then it is current

    def test_without_the_setting_on_a_commit_between_releases_or_modified_it_stays_pinned(self):
        self.repo.release("v0.2.0", piperd=STARTS)
        git(self.work, "config", "--unset", "piper.follow")   # an installer freezing a version
        with mock.patch.object(coreupdate, "remote_latest", side_effect=AssertionError("network")):
            st = self.check()
        self.assertEqual((st["available"], st["reason"]), ("", "pinned"))
        self.assertFalse(coreupdate.update(str(self.work))[0])
        self.assertEqual(self.tag(), "v0.1.0")
        git(self.work, "config", "piper.follow", "releases")
        (self.work / "piper" / "one.py").write_text("changed\n")
        self.assertEqual(self.check()["reason"], "modified")
        git(self.work, "checkout", "-q", "--", ".")
        Repo.commit(self.work, "mine")                        # a commit of one's own: chosen by hand
        self.assertEqual(self.check()["reason"], "pinned")

    def test_a_release_that_cannot_load_the_extensions_or_does_not_start_is_not_installed(self):
        ext = self.tmp / "ext"
        ext.mkdir()
        (ext / "piper-extension.json").write_text('{"name": "acme", "api": 2}')
        self.repo.release("v0.2.0", piperd=STARTS, apis=(3,))
        self.check()
        with mock.patch.object(coreupdate.extensions, "DIRS", [str(ext)]):
            ok, message = coreupdate.update(str(self.work))
        self.assertFalse(ok)
        self.assertIn("cannot load the extension acme (API 2)", message)
        self.assertEqual(self.tag(), "v0.1.0")
        self.assertEqual(self.check()["available"], "")       # not offered again by this piperd
        coreupdate._undeliverable.clear()
        self.repo.release("v0.3.0", piperd="import sys\nsys.exit(1)\n", apis=(1, 2))
        self.assertEqual(self.check()["available"], "0.3.0")
        with mock.patch.object(coreupdate.extensions, "DIRS", [str(ext)]):
            ok, message = coreupdate.update(str(self.work))
        self.assertFalse(ok)
        self.assertIn("did not start", message)
        self.assertIn("went back", message)
        self.assertEqual(self.tag(), "v0.1.0")
        self.assertEqual(git(self.work, "status", "--porcelain", "--untracked-files=no"), "")

    def test_it_installs_by_itself_only_when_enabled_and_quiet(self):
        self.repo.release("v0.2.0", piperd=STARTS)
        self.check()
        restart, enabled = mock.Mock(), mock.Mock(return_value=True)
        busy = mock.Mock(return_value="an agent is working")
        self.addCleanup(setattr, coreupdate, "_hooks", None)
        coreupdate._hooks = {"enabled": enabled, "busy": busy, "restart": restart}
        with mock.patch.object(coreupdate, "CHECKOUT", str(self.work)):
            self.assertTrue(coreupdate.state(False, True)["auto"])
            self.assertEqual(coreupdate.auto_step(False), "waiting: an agent is working")
            enabled.return_value = False
            self.assertEqual(coreupdate.auto_step(False), "")
            self.assertFalse(coreupdate.state(False, True)["auto"])
            enabled.return_value, busy.return_value = True, ""
            self.assertEqual(coreupdate.auto_step(True), "")    # piperd already waits for a restart
            restart.assert_not_called()
            self.assertEqual(self.tag(), "v0.1.0")
            self.assertEqual(coreupdate.auto_step(False), "installed 0.2.0")
        restart.assert_called_once()
        self.assertEqual(self.tag(), "v0.2.0")
        with open(common.AUDIT_FILE) as f:
            self.assertIn('"who": "automatic"', f.read())

    def test_a_branch_checkout_is_never_updated_by_itself(self):
        self.repo.release("v0.2.0")
        coreupdate.check(str(self.repo.work), str(self.repo.work / "piper"))
        restart = mock.Mock()
        self.addCleanup(setattr, coreupdate, "_hooks", None)
        coreupdate._hooks = {"enabled": lambda: True, "busy": lambda: "", "restart": restart}
        self.assertEqual(coreupdate.state(False, True)["available"], "0.2.0")
        self.assertEqual(coreupdate.auto_step(False), "")
        restart.assert_not_called()

    def test_piper_update_in_a_terminal_moves_it(self):
        self.repo.release("v0.2.0", piperd=STARTS)
        r = subprocess.run([sys.executable, coreupdate.__file__, "update", str(self.work)], capture_output=True,
                           text=True, env=dict(os.environ, PIPER_NO_EXTENSIONS="1"), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tag(), "v0.2.0")


class UpdateQuietTest(unittest.TestCase):
    """Manager.update_busy: an automatic update waits for a quiet piperd."""

    @classmethod
    def setUpClass(cls):
        cls.m = _env.manager(cls)

    def busy(self, **kw):
        import sessions
        s = sessions.Session(project="q", path="/x/q")
        for k, v in kw.items():
            setattr(s, k, v)
        with mock.patch.dict(self.m.sessions, {s.id: s}, clear=True):
            return self.m.update_busy(900)

    def test_starting_working_recent_or_a_quiet_window_waits(self):
        old = time.time() - 3600
        self.assertEqual(self.busy(state="spawning", since=old), "a session is starting or stopping")
        self.assertEqual(self.busy(state="working", since=old), "an agent is working")
        self.assertEqual(self.busy(state="waiting", since=old, subagents={"a": "x"}), "an agent is working")
        self.assertEqual(self.busy(state="waiting", since=time.time() - 60), "a session was active recently")
        self.assertEqual(self.busy(state="waiting", since=old), "")
        self.assertEqual(self.busy(state="stopped", since=time.time()), "")
        with mock.patch.object(self.m.quiet, "snapshot", return_value={"active": {"id": "w"}}):
            self.assertEqual(self.busy(state="waiting", since=old), "a quiet window is active")

    def test_the_setting_is_on_by_default_and_never_an_agents_proposal(self):
        import settings
        field = next(f for sec in settings.describe()["sections"] if sec["id"] == "interface"
                     for f in sec["fields"] if f["key"] == "core_auto_update")
        self.assertEqual((field["value"], field["type"]), (True, "bool"))
        self.assertFalse(any(f["key"] == "core_auto_update" for sec in settings.agent_describe()
                             for f in sec["fields"]))
        with self.assertRaises(settings.SettingsError):
            settings.agent_preview("interface", {"core_auto_update": False})


if __name__ == "__main__":
    unittest.main()
