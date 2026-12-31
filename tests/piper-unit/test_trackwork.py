"""The branch of a track: named once by the agent, everything about it read from git and the forge (trackwork.py)."""
import json
import os
import subprocess
import time
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import github
import gitlab
import gitops
import piperd
import tracks
import trackwork
from test_piperd import get
from test_tracks_agent import TrackToolBase, git

SHOP = "team-x/trackshop"


class LinkTest(TrackToolBase):
    def branch(self, ident="t1"):
        return self.state()["tracks"][ident]["branch"]

    def test_a_track_gets_its_branch_when_opened_or_later(self):
        self.track({"op": "open", "title": "Coupons", "branch": "feat/coupons"})
        self.assertEqual(self.branch(), "feat/coupons")
        self.assertEqual(self.track({"op": "branch", "id": "t1", "branch": "feat/coupons-2"}), {"id": "t1", "branch": "feat/coupons-2"})
        self.assertEqual(self.branch(), "feat/coupons-2")
        self.assertEqual(self.track({"op": "read"})["tracks"][0]["branch"], "feat/coupons-2")

    def test_the_same_work_opened_again_with_its_branch_stays_one_track(self):
        self.track({"op": "open", "title": "Coupons"})
        self.assertEqual(self.track({"op": "open", "title": "Coupons", "branch": "feat/coupons"})["id"], "t1")
        seq = self.state()["seq"]
        for args in ({"op": "open", "title": "Coupons", "branch": "feat/coupons"}, {"op": "open", "title": "Coupons"},
                     {"op": "branch", "id": "t1", "branch": "feat/coupons"}):
            self.track(args)
        self.assertEqual((self.branch(), self.state()["seq"]), ("feat/coupons", seq), "nothing new is not recorded")

    def test_what_is_no_branch_or_not_its_own_track_is_refused(self):
        self.track({"op": "open", "title": "Coupons"})
        for bad in ("--upload-pack=x", "a b", "a:b", "x" * 201, "a\\b"):
            self.assertIn("branch", self.refused({"op": "branch", "id": "t1", "branch": bad}))
        self.assertIn("another session", self.refused({"op": "branch", "id": "t1", "branch": "x"}, self.session()))
        self.refused({"op": "branch", "id": "t9", "branch": "x"})
        self.track({"op": "close", "id": "t1"})
        self.assertIn("closed already", self.refused({"op": "branch", "id": "t1", "branch": "x"}))
        self.assertEqual(self.branch(), "")


class WorkTest(TrackToolBase):
    def setUp(self):
        super().setUp()
        self.root = self.roots["trackshop"]
        self.repo = self.m._tracks_repo(self.s)
        self.wts = os.path.join(self.root, ".claude", "worktrees")
        p = mock.patch.object(trackwork.TrackWork, "_track_forge", {})
        p.start()
        self.addCleanup(p.stop)
        self.track({"op": "open", "title": "Coupons", "branch": "feat/coupons"})

    def tree(self, name, branch):
        path = os.path.join(self.wts, name)
        git(self.root, "worktree", "add", "-q", "-b", branch, path)
        self.addCleanup(git, self.root, "branch", "-D", branch)
        self.addCleanup(git, self.root, "worktree", "remove", "--force", path)
        return path

    def remote(self):
        bare = self.root + "-remote.git"
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
        git(self.root, "remote", "add", "copy", bare)
        git(self.root, "push", "-q", "copy", "main")
        self.addCleanup(subprocess.run, ["rm", "-r", bare], check=True)
        self.addCleanup(git, self.root, "remote", "remove", "copy")

    def commit(self, path, name):
        with open(os.path.join(path, name), "w") as f:
            f.write("x\n")
        git(path, "add", name)
        git(path, "commit", "-q", "-m", "Add " + name)

    def row(self, branch="feat/coupons"):
        return self.m.tracks_work(self.repo)["branches"][branch]

    def test_commits_and_files_that_are_only_here_are_counted(self):
        self.assertEqual((self.row()["found"], self.row()["dirty"]), (False, None))
        path = self.tree("coupons", "feat/coupons")
        self.assertIsNone(self.row()["only_here"], "without a remote every commit would be one")
        self.remote()
        self.commit(path, "a")
        self.commit(path, "b")
        for name in ("c", "d", "e"):
            open(os.path.join(path, name), "w").close()
        row = self.row()
        self.assertEqual((row["found"], row["worktree"], row["dirty"], row["only_here"]), (True, "coupons", 3, 2))
        git(path, "push", "-q", "copy", "feat/coupons")
        self.assertEqual(self.row()["only_here"], 0)

    def test_tracks_checks_exec_config_before_counting_changed_files(self):
        path = self.tree("coupons", "feat/coupons")
        with mock.patch.object(gitops, "refuse_exec_config", side_effect=gitops.GitError("filter driver")) as check, \
                mock.patch.object(gitops, "file_status", wraps=gitops.file_status) as status:
            self.assertIsNone(self.row()["dirty"])
            check.assert_called_once_with(path)
            status.assert_not_called()
            self.m.project_git_status(SHOP + "@coupons")
            check.assert_called_once()
            status.assert_called_once()

    def test_a_reassigned_project_key_cannot_supply_git_or_forge_for_the_old_repo(self):
        self.addCleanup(common.write_json, common.PROJECTS_FILE, common.read_json(common.PROJECTS_FILE, {}))
        _env.register(SHOP, self.roots["trackblog"])
        self.s.subagents = {"worker": "Explore"}
        with mock.patch.object(gitops, "_git", side_effect=AssertionError("unrelated repository")), \
                mock.patch.object(self.m, "_track_forge_of", side_effect=AssertionError("unrelated forge")):
            out = self.m.tracks_work(self.repo)
        self.assertEqual((out["branches"], out["loose"], out["error"], out["forge_error"]), ({}, [], "", ""))
        self.assertEqual([r["session"] for r in out["running"]], [self.s.id])
        self.m.sessions.pop(self.s.id)
        with mock.patch.object(gitops, "_git", side_effect=AssertionError("unrelated repository")):
            self.assertEqual(self.m.tracks_work(self.repo)["branches"], {})

    def test_a_worktree_without_a_track_is_listed_until_a_track_names_it(self):
        self.tree("old", "try/old")
        out = self.m.tracks_work(self.repo)
        self.assertEqual([(w["branch"], w["worktree"], w["dirty"]) for w in out["loose"]], [("try/old", "old", 0)])
        self.track({"op": "open", "title": "Old", "branch": "try/old"})
        self.assertEqual(self.m.tracks_work(self.repo)["loose"], [])
        self.track({"op": "close", "id": "t2"})
        self.assertEqual(len(self.m.tracks_work(self.repo)["loose"]), 1, "the work is over, its worktree is still there")

    def test_a_worktree_on_no_branch_is_listed_too(self):
        git(self.tree("old", "try/old"), "switch", "-q", "--detach")
        self.assertEqual([(w["branch"], w["worktree"], w["found"]) for w in self.m.tracks_work(self.repo)["loose"]], [("", "old", True)])

    def test_not_more_than_the_limit_is_looked_at(self):
        self.tree("old", "try/old")
        with mock.patch.object(trackwork, "BRANCHES_MAX", 0):
            out = self.m.tracks_work(self.repo)
        self.assertEqual((out["branches"], out["loose"], out["more"]), ({}, [], 2))

    def test_the_forge_is_asked_once_a_while_and_not_for_ci_after_the_merge(self):
        pr = {"iid": 7, "title": "Coupons", "state": "opened", "web_url": "https://example.com/7", "source_branch": "feat/coupons"}
        with mock.patch.object(self.m, "_track_forge_of", return_value=(github, "client", "acme/shop", ["acme/shop"])), \
                mock.patch.object(github, "branch_mrs", return_value=[pr, dict(pr, iid=3)]) as mrs, \
                mock.patch.object(github, "latest_pipeline", return_value={"status": "failed", "web_url": "u", "sha": "s", "id": 1}) as ci:
            row = self.row()
            self.assertEqual((row["pr"], row["ci"]), ({"iid": 7, "title": "Coupons", "state": "opened", "web_url": "https://example.com/7", "forge": "github"},
                                                      {"status": "failed", "web_url": "u", "sha": "s"}))
            self.row()
            self.assertEqual((mrs.call_count, ci.call_count), (1, 1))
            trackwork.TrackWork._track_forge.clear()
            mrs.return_value = [dict(pr, state="merged")]
            self.assertIsNone(self.row()["ci"])
            self.assertEqual(ci.call_count, 1)

    def test_the_forge_cache_follows_the_repository_when_its_project_key_is_reused(self):
        other = self.roots["trackblog"]
        self.addCleanup(common.write_json, common.PROJECTS_FILE, common.read_json(common.PROJECTS_FILE, {}))
        pr = {"iid": 7, "title": "Coupons", "state": "merged", "web_url": "https://example.com/7"}
        with mock.patch.object(self.m, "_track_forge_of", return_value=(github, "client", "acme/shop", ["acme/shop"])), \
                mock.patch.object(github, "branch_mrs", side_effect=[[pr], [dict(pr, iid=8)]]) as mrs:
            self.assertEqual(self.row()["pr"]["iid"], 7)
            _env.register(SHOP, other)
            s = self.session(SHOP, other)
            self.track({"op": "open", "title": "Coupons", "branch": "feat/coupons"}, s)
            branch = self.m.tracks_work(self.m._tracks_repo(s))["branches"]["feat/coupons"]
            self.assertEqual(branch["pr"]["iid"], 8)
            self.assertEqual(mrs.call_count, 2)

    def test_a_forge_that_does_not_answer_leaves_what_git_says(self):
        self.tree("coupons", "feat/coupons")
        with mock.patch.object(self.m, "_track_forge_of", side_effect=gitlab.GitLabError(502, "no answer")):
            out = self.m.tracks_work(self.repo)
        self.assertIn("no answer", out["forge_error"])
        self.assertEqual((out["branches"]["feat/coupons"]["found"], out["branches"]["feat/coupons"]["pr"]), (True, None))

    def test_the_gui_alone_reads_it_and_only_for_a_shown_repository(self):
        with mock.patch.object(piperd, "MANAGER", self.m):
            ask = lambda kind, repo: get("/api/tracks/work?repo=" + repo, token=common.own_token(kind))   # noqa: E731
            code, _h, raw = ask("gui", self.repo)
            self.assertEqual((code, list(json.loads(raw)["branches"])), (200, ["feat/coupons"]))
            self.assertEqual((ask("tty", self.repo)[0], ask("gui", "0" * 24)[0]), (403, 404))
            common.write_json(tracks.CONFIG_FILE, {"skip": [SHOP]})
            self.assertEqual(ask("gui", self.repo)[0], 404)

    def transcript(self):
        self.s.claude_session = "track-parent"
        self.s.state = "working"
        folder = os.path.join(self.s.cfg, "projects", "test")
        os.makedirs(folder)
        path = os.path.join(folder, self.s.claude_session + ".jsonl")
        open(path, "w").close()
        return path

    def test_subagent_tag_then_deepest_place_even_when_meta_cannot_be_read(self):
        tree = self.tree("coupons", "feat/coupons")
        self.track({"op": "open", "title": "Payment"})
        self.track({"op": "open", "title": "Other work", "branch": "main"}, self.session())
        self.track({"op": "open", "title": "Main", "branch": "main"})
        folder = self.transcript().removesuffix(".jsonl") + "/subagents"
        os.makedirs(folder)
        for ident, desc, latest in (("tag", "[t2] Review\x1b coupon\u202e lock", tree), ("foreign", "[t3] Review", tree),
                                    ("broken", None, tree), ("linked", None, tree), ("place", "Inspect main", self.root)):
            self.s.subagents[ident] = "Explore"
            meta = os.path.join(folder, "agent-" + ident + ".meta.json")
            if ident == "linked":
                os.symlink("agent-tag.meta.json", meta)
            else:
                with open(meta, "w") as f:
                    f.write(json.dumps({"description": desc, "model": "claude-opus-5-6"}) if desc else "{bad")
            with open(os.path.join(folder, "agent-" + ident + ".jsonl"), "w") as f:
                f.write(json.dumps({"timestamp": "2026-01-01T00:00:00Z", "cwd": self.root}) + "\n")
                f.write(" " * trackwork.AGENT_BYTES + "\n")
                f.write(json.dumps({"timestamp": "2026-01-02T00:00:00Z", "cwd": latest + "/src"}) + "\n")
        rows = self.m.tracks_work(self.repo)["running"]
        self.assertEqual([(r["track"], r["label"], r["model"]) for r in rows], [
            ("t2", "Review[U+001B] coupon[U+202E] lock", "claude-opus-5-6"), ("t1", "[t3] Review", "claude-opus-5-6"),
            ("t1", "Explore", ""), ("t1", "Explore", ""), ("t4", "Inspect main", "claude-opus-5-6")])
        self.assertTrue(all(r["since"] == 1767225600 and r["kind"] == "agent" and r["usual"] is None for r in rows))

    def test_work_survives_git_error_or_an_unnamed_project_and_is_bounded_per_session(self):
        self.s.agent = "codex"
        self.s.subagents = {str(n): "Explore" for n in range(24)}
        other = self.session()
        other.background_tasks = {"bg": "shell", "monitor": "monitor"}
        self.track({"op": "ask", "title": "Currency?", "context": "The export shows one."}, other)
        hidden = self.session()
        hidden.subagents = {"hidden": "Explore"}
        self.track({"op": "open", "title": "Hidden work"}, hidden)
        hidden.hidden = True
        with mock.patch.object(self.m, "_git_branches", side_effect=ValueError("git unavailable")):
            out = self.m.tracks_work(self.repo)
        self.assertEqual((len(out["running"]), out["running_more"], out["error"]), (22, 4, "git unavailable"))
        self.assertEqual([(r["session"], r["kind"], r["label"], r["track"]) for r in out["running"][-2:]],
                         [(other.id, "command", "Background command", ""), (other.id, "monitor", "Background command", "")])
        shown = self.m._tracks_shown_repo(self.repo)
        with mock.patch.object(self.m, "_tracks_shown_repo", return_value=dict(shown, project="")), \
                mock.patch.object(self.m, "_git_branches") as git_read:
            self.assertEqual(self.m.tracks_work(self.repo)["running"], out["running"])
            git_read.assert_not_called()
        _env.set_modules(self, tracks=False)
        with mock.patch.object(self.m, "_track_running") as running:
            with self.assertRaises(KeyError):
                self.m.tracks_work(self.repo)
            running.assert_not_called()

    def test_a_left_out_project_sharing_the_repo_has_no_running_rows(self):
        other = "team-x/alternate"
        self.addCleanup(common.write_json, common.PROJECTS_FILE, common.read_json(common.PROJECTS_FILE, {}))
        _env.register(other, self.root)
        omitted = self.session(other, self.root)
        self.track({"op": "open", "title": "Alternate project"}, omitted)
        self.s.subagents = {"kept": "Kept"}
        omitted.subagents = {"omitted": "Omitted"}
        common.write_json(tracks.CONFIG_FILE, {"skip": [other]})
        self.assertEqual([r["label"] for r in self.m.tracks_work(self.repo)["running"]], ["Kept"])

    def test_running_rows_follow_the_current_session_choice(self):
        self.s.subagents = {"worker": "Explore"}
        self.assertEqual(len(self.m.tracks_work(self.repo)["running"]), 1)
        for field, value in (("tracks_off", True), ("origin", "line"), ("origin", "lead")):
            with self.subTest(field=field, value=value), mock.patch.object(self.s, field, value):
                self.assertEqual(self.m.tracks_work(self.repo)["running"], [])
        with mock.patch.object(self.m, "lead_leads", return_value=True):
            self.assertEqual(self.m.tracks_work(self.repo)["running"], [])

    def test_branch_and_loose_sessions_hide_left_out_projects_and_keep_guided_work(self):
        named = self.tree("coupons", "feat/coupons")
        loose = self.tree("old", "try/old")
        other = "acme/alternate"
        common.write_json(tracks.CONFIG_FILE, {"skip": [other]})
        for path, origin in ((named, "line"), (loose, "lead")):
            self.session(other + "@work", path)
            self.session(SHOP, path).origin = origin
        out = self.m.tracks_work(self.repo)
        for row, origin in ((out["branches"]["feat/coupons"], "line"), (out["loose"][0], "lead")):
            self.assertEqual([self.m.sessions[sid].origin for sid in row["sessions"]], [origin])

    def test_foreground_and_background_reuse_timing_and_place_from_the_same_walk(self):
        tree = self.tree("coupons", "feat/coupons")
        path = self.transcript()
        now = int(time.time())

        def append(at, role, blocks, **extra):
            with open(path, "a") as f:
                f.write(json.dumps(dict(extra, type=role, timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + at)),
                                        sessionId=self.s.claude_session, message={"content": blocks})) + "\n")

        def use(at, ident, command="make test", desc="Run tests", cwd=tree):
            append(at, "assistant", [{"type": "tool_use", "name": "Bash", "id": ident,
                                     "input": {"command": command, "description": desc}}], cwd=cwd)

        def result(at, ident, **extra):
            append(at, "user", [{"type": "tool_result", "tool_use_id": ident, "content": "PLANTED_OUTPUT"}], cwd=self.root, **extra)

        use(-330, "one")
        result(-310, "one")
        use(-300, "two", "make  test")
        result(-299, "two", toolUseResult={"backgroundTaskId": "done"})
        append(-250, "queue-operation", [],
               operation="enqueue", content="<task-notification><task-id>done</task-id><status>completed</status></task-notification>")
        use(-120, "three", desc="")
        result(-119, "three", toolUseResult={"backgroundTaskId": "active"})
        use(-65, "four", desc="Foreground")
        use(-10, "five", command="other --token=PLANTED_COMMAND", desc="Too soon")
        self.m._background(self.s)
        self.assertEqual(self.s.background_detail, {})
        with mock.patch.object(common, "safe_read", wraps=common.safe_read) as read:
            rows = self.m.tracks_work(self.repo)["running"]
            self.assertFalse(any(args[1].endswith("track-parent.jsonl") for args, _ in read.call_args_list))
        self.assertEqual([(r["label"], r["track"], r["since"], r["usual"]) for r in rows],
                         [("Background command", "t1", now - 120, [20, 50]), ("Foreground", "t1", now - 65, [20, 50])])
        self.assertNotIn("PLANTED_", repr(self.m._background_cache[self.s.id]))
        append(-5, "user", [{"type": "text", "text": "[Request interrupted by user for tool use]"}])
        self.m._background(self.s)
        self.assertEqual([r["label"] for r in self.m.tracks_work(self.repo)["running"]], ["Background command"])
        use(-45, "six", desc="Later foreground")
        append(-2, "user", [{"type": "text", "text": "Try shipping next"}])
        self.m._background(self.s)
        self.assertEqual([r["label"] for r in self.m.tracks_work(self.repo)["running"]], ["Background command"])

    def test_loose_branches_are_unmerged_recent_and_share_the_worktree_limit(self):
        self.tree("other", "try/worktree")
        git(self.root, "remote", "add", "origin", "https://example.com/acme/shop")
        self.addCleanup(git, self.root, "remote", "remove", "origin")
        for branch, age in (("old", 32 * 86400), ("recent", 120), ("younger", 60), ("merged", 360), ("release", 240)):
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age))
            env = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="T",
                       GIT_COMMITTER_EMAIL="t@example.com", GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
            parent = "merged" if branch == "release" else "main"
            oid = subprocess.check_output(["git", "-C", self.root, "commit-tree", "main^{tree}", "-p", parent, "-m", branch],
                                          env=env, text=True).strip()
            git(self.root, "branch", branch, oid)
            self.addCleanup(git, self.root, "branch", "-D", branch)
        git(self.root, "update-ref", "refs/remotes/origin/release", "release")
        git(self.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release")
        git(self.root, "update-ref", "refs/remotes/origin/recent", "recent")
        git(self.root, "branch", "--set-upstream-to=origin/recent", "recent")
        git(self.root, "update-ref", "-d", "refs/remotes/origin/recent")
        out = self.m.tracks_work(self.repo)
        self.assertEqual([(r["branch"], r["gone"]) for r in out["loose"]], [("try/worktree", False), ("younger", False), ("recent", True)])
        with mock.patch.object(trackwork, "BRANCHES_MAX", 2):
            out = self.m.tracks_work(self.repo)
        self.assertEqual(([r["branch"] for r in out["loose"]], out["more"]), (["try/worktree", "younger"], 1))
