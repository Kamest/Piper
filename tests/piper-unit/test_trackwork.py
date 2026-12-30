"""The branch of a track: named once by the agent, everything about it read from git and the forge (trackwork.py)."""
import json
import os
import subprocess
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import github
import gitlab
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
