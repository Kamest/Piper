"""Lines, a line continued weeks later (linelap.py): its next part over a real repository whose server moved on - the
merge request open, squash-merged or closed, the worktree removed, the branch diverged, the forge silent - and where a
line starts from: the target branch as the server has it, an issue's branch name, a branch made before the line."""
import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import github
import gitlab
import gitops
import lineevents
import linelap
import lines
from test_linerun import KEY, RunBase, git
from test_piperd import get, post

ISSUE = {"gl": "acme/shop", "iid": 12, "type": "issue", "title": "Export objednávek: CSV & filtr", "web_url": "https://example.com/i/12"}
BRANCH = "12-export-objednavek-csv-filtr"   # GitLab's own rule for that title


class LineLapTest(RunBase):
    def setUp(self):
        super().setUp()
        self.other = self.root + "-colleague"      # somebody else's clone: what happens on the server meanwhile
        self.addCleanup(shutil.rmtree, self.other, True)
        forge = mock.patch.object(self.m, "issue_head", side_effect=lambda key, iid, gl="": {"gl": gl, "title": ISSUE["title"], "web_url": ISSUE["web_url"]})
        forge.start()                              # a picked issue is read on the host
        self.addCleanup(forge.stop)

    # ---------------------------------------------------------------- helpers
    def colleague(self, branch, name, text="theirs\n", new=False):
        if not os.path.isdir(self.other):
            subprocess.run(["git", "clone", "-q", self.remote, self.other], check=True, capture_output=True)
        git(self.other, "fetch", "-q")
        git(self.other, "switch", "-q", *(["-c", branch] if new else [branch]))
        if not new:
            git(self.other, "reset", "-q", "--hard", "origin/" + branch)
        with open(os.path.join(self.other, name), "w") as f:
            f.write(text)
        git(self.other, "add", "-A")
        git(self.other, "commit", "-q", "-m", "colleague: " + name)
        git(self.other, "push", "-q", "origin", branch)
        return git(self.other, "rev-parse", "HEAD")

    def squash(self, branch):
        """The forge merges the branch as one new commit: the branch is no ancestor of main."""
        self.colleague("main", "other.txt")
        git(self.other, "merge", "-q", "--squash", "origin/" + branch)
        git(self.other, "commit", "-q", "-m", "squashed")
        git(self.other, "push", "-q", "origin", "main")

    def issue_line(self, branch="", code=200, issue=ISSUE):
        c, _h, body = post("/api/lines", {"project": KEY, "issue": issue, "branch": branch}, token=self.gui)
        self.assertEqual(c, code, body)
        return json.loads(body).get("id")

    def finish(self, rid):
        self.to_gate(rid, "G7")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual(r["status"], "done")
        return r

    def two_weeks(self, rid):
        """The record as it is 14 days later, its sessions gone."""
        run = lines.load_run(rid)

        def back(v, k=""):
            if isinstance(v, dict):
                return {kk: back(vv, kk) for kk, vv in v.items()}
            if isinstance(v, list):
                return [back(x, k) for x in v]
            return v - 14 * 86400 if isinstance(v, float) and v > 1e9 else v
        lines.save_run(back(run))
        self.m.sessions.clear()

    def go_on(self, rid, text="The export needs a header row", code=200):
        c, _h, body = post("/api/lines/%s/continue" % rid, {"text": text}, token=self.gui)
        self.assertEqual(c, code, body)
        return json.loads(body)

    def rm_worktree(self, rid):
        git(self.root, "worktree", "remove", "--force", self.top(rid))

    def handoff(self, rid, name):
        with open(os.path.join(self.top(rid), ".piper-line", name)) as f:
            return f.read()

    def start_rows(self, r):
        return " | ".join(x["text"] for x in r["start"])

    # ---------------------------------------------------------------- where a line starts
    def test_an_issue_line_starts_from_the_servers_target_branch_and_is_named_like_the_forge_names_it(self):
        theirs = self.colleague("main", "new.txt")               # the project's checkout does not have it
        self.enroll()
        rid = self.issue_line()
        r = self.settle(rid)
        self.assertEqual((r["branch"], r["worktree"]), (BRANCH, "%s@line-%s" % (KEY, rid[1:])))
        self.assertEqual(git(self.top(rid), "rev-parse", "HEAD"), theirs)
        self.assertNotEqual(git(self.root, "rev-parse", "main"), theirs)   # and the checkout itself was left alone
        r = self.to_gate(rid, "G1")
        self.assertIn("Where the line works", [b["title"] for b in r["gate"]["evidence"]["boxes"]])
        self.assertIn("Starts from origin/main", self.start_rows(r))
        self.issue_line(code=409)                               # one open line for an issue

    def test_the_projects_target_setting_is_the_base_and_the_merge_requests_target(self):
        base = self.colleague("dev", "dev.txt", new=True)
        self.enroll({"target": "dev"})
        rid = self.issue_line()
        self.settle(rid)
        self.assertEqual(git(self.top(rid), "rev-parse", "HEAD"), base)
        self.finish(rid)
        self.assertEqual(self.mrs[0]["target"], "dev")
        with self.assertRaises(lines.LineError):
            lines.check_project({"target": "--upload-pack=x"})
        common.write_json(lines.CONFIG_FILE, {"projects": [KEY], "project": {KEY: {"target": "gone"}}})
        self.issue_line(code=409, issue=dict(ISSUE, iid=13))
        with mock.patch.object(self.m, "_line_target_check"):     # the branch went away after the start's own check
            rid = self.issue_line(issue=dict(ISSUE, iid=13))
        r = self.settle(rid)
        self.assertEqual(r["status"], "stalled")
        self.assertIn("gone", r["stalled"])                       # never silently another branch

    def test_a_target_the_server_does_not_have_is_refused_at_the_start(self):
        self.enroll()
        ask = {"project": KEY, "issue": ISSUE, "setup": {"target": "staging"}}
        code, _h, body = post("/api/lines", ask, token=self.gui)
        self.assertEqual((code, b"staging chosen for this line is not on the server" in body, lines.load_runs()), (409, True, []), body)
        self.enroll(project={"target": "release"})
        code, _h, body = post("/api/lines", {"project": KEY, "issue": ISSUE}, token=self.gui)
        self.assertEqual((code, b"release of this project's Lines settings is not on the server" in body), (409, True), body)
        self.colleague("staging", "s.txt", new=True)               # made on the server since: the check asks it
        code, _h, body = post("/api/lines", ask, token=self.gui)
        self.assertEqual(code, 200, body)
        os.rename(self.remote, self.remote + ".away")
        self.addCleanup(shutil.rmtree, self.remote + ".away", True)
        code, _h, body = post("/api/lines", {"project": KEY, "text": "x", "setup": {"target": "other"}}, token=self.gui)
        self.assertEqual((code, b"the server did not answer" in body), (409, True), body)

    def test_the_target_of_a_line_that_did_not_start_can_be_corrected(self):
        self.enroll(project={"deploy": "test"})
        self.colleague("staging", "s.txt", new=True)
        self.colleague("test", "t.txt", new=True)
        rid = self.issue_line()
        url = "/api/lines/%s/setup" % rid
        run = lines.load_run(rid)
        run.update(status="stalled", setup={"target": "gone"}, stalled="the target branch gone chosen for this line is not on the server")
        lines.save_run(run)
        code, _h, body = post(url, {"setup": {"target": "nowhere"}}, token=self.gui)
        self.assertEqual((code, lines.load_run(rid)["setup"]), (409, {"target": "gone"}), body)
        self.assertEqual(post(url, {"setup": {"target": "test"}}, token=self.gui)[0], 200)
        self.assertNotIn("deploy_to", lines.load_run(rid))         # its merge request goes there already
        self.assertEqual(post(url, {"setup": {"target": ""}}, token=self.gui)[0], 200)
        run = lines.load_run(rid)
        self.assertEqual((run["setup"], run["deploy_to"]), ({}, "test"))   # the project's again
        self.assertEqual(post(url, {"setup": {"target": "staging"}}, token=self.gui)[0], 200)
        self.assertEqual(post("/api/lines/%s/resume" % rid, {}, token=self.gui)[0], 200)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"]), ("active", "intake"), r)
        self.assertIn("Starts from origin/staging", self.start_rows(r))
        run = lines.load_run(rid)
        run["status"] = "stalled"
        lines.save_run(run)
        code, _h, body = post(url, {"setup": {"target": "test"}}, token=self.gui)
        self.assertEqual((code, b"already works from its target branch" in body), (409, True), body)

    def test_a_server_that_does_not_answer_is_said_at_the_first_gate(self):
        self.enroll()
        rid = self.issue_line()
        with mock.patch.object(gitops, "fetch", side_effect=gitops.GitError("could not read from remote")):
            r = self.settle(rid)
        self.assertEqual(r["status"], "active")
        self.assertIn("The server did not answer", self.start_rows(r))

    def test_a_branch_from_before_the_line_is_never_taken_silently_and_goes_on_when_the_human_says_so(self):
        head = self.colleague(BRANCH, "begun.txt", new=True)
        self.enroll()
        git(self.root, "fetch", "-q")
        c, _h, body = get("/api/lines/branches?project=%s&iid=12" % KEY, token=self.gui)
        self.assertEqual([b["name"] for b in json.loads(body)["branches"]], [BRANCH])
        rid = self.issue_line()
        r = self.settle(rid)
        self.assertEqual(r["branch"], BRANCH + "-2")
        self.assertIn("already has a branch the line does not use: " + BRANCH, self.start_rows(r))
        post("/api/lines/%s/stop" % rid, {}, token=self.gui)

        self.issue_line(branch="main", code=409)                # not a branch of this issue
        rid = self.issue_line(branch=BRANCH)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["branch"], git(self.top(rid), "rev-parse", "HEAD")), ("active", BRANCH, head))
        self.assertIn("started before this line", self.started[-1].task)
        self.assertIn("Goes on in the branch", self.handoff(rid, "request.md"))
        self.finish(rid)
        self.assertEqual(self.mrs[-1]["source"], BRANCH)

    # ---------------------------------------------------------------- the return
    def test_a_change_request_after_two_weeks_with_the_merge_request_open_goes_on_in_it(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        writer = lines.load_run(rid)["sessions"]["writer"]
        self.two_weeks(rid)
        self.rm_worktree(rid)
        head = self.colleague(BRANCH, "review-fix.txt")           # a colleague pushed to it meanwhile
        self.colleague("main", "moved.txt")
        r = self.go_on(rid)
        self.assertEqual((r["status"], r["at"], r["part"], r["history"][0]["mr"]["iid"]), ("queued", "intake", 2, 7))
        self.assertEqual({x["state"] for x in r["strip"]} & {"done"}, set())   # nothing of part 1 counts as done
        self.go_on(rid, code=409)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["branch"], r["mr"]["iid"]), ("active", BRANCH, 7), r.get("stalled"))
        self.assertEqual(git(self.top(rid), "rev-parse", "HEAD"), head)
        rows = self.start_rows(r)
        self.assertIn("made again from the branch", rows)
        self.assertIn("1 commit(s) came from the server", rows)
        self.assertIn("origin/main is 1 commit(s) ahead", rows)
        self.assertIn("The export needs a header row", self.handoff(rid, "request.md"))
        self.assertNotIn("header row", self.started[-1].task)     # data, not a prompt
        self.assertIn("Adds the export.", self.handoff(rid, "part-1/brief.md"))   # though the worktree was gone
        self.assertFalse(os.path.exists(os.path.join(self.top(rid), ".piper-line", "brief.md")))
        r = self.to_gate(rid, "G2")
        self.assertNotIn("GX", [g["gate"] for g in r["gates"]])   # the colleague's push is no step's doing
        self.assertNotEqual(lines.load_run(rid)["sessions"]["writer"], writer)
        r = self.to_gate(rid, "G5")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], len(self.mrs)), ("done", 1))
        self.assertEqual(git(self.remote, "rev-parse", BRANCH), git(self.top(rid), "rev-parse", "HEAD"))
        self.assertEqual([g["gate"] for g in r["gates"]].count("G1"), 2)
        self.assertIn("Part 2", [x["label"] for x in r["rail"]])
        _c, _h, body = get("/api/lines/export", token=self.gui)
        m = json.loads(body)["lines"][0]
        self.assertEqual(m["parts"], 2)
        self.assertLess(m["total_secs"], 86400)                   # two weeks of nobody's work are not the line's

    def squash_merged(self, removed):
        self.mr_state = "opened"
        self.enroll()
        rid = self.issue_line(issue=dict(ISSUE, iid=20))
        old = self.finish(rid)["branch"]
        n = len(self.mrs)
        self.two_weeks(rid)
        self.squash(old)
        self.mr_state = "merged"
        if removed:
            self.rm_worktree(rid)
        tip = git(self.root, "rev-parse", old)
        self.go_on(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["branch"], r["mr"]), ("active", old + "-2", None), r.get("stalled"))
        self.assertEqual(git(self.top(rid), "rev-parse", "HEAD"), git(self.remote, "rev-parse", "main"))
        self.assertEqual(git(self.root, "rev-parse", old), tip)   # the old branch stays as it was
        self.assertEqual(r["history"][0]["mr"]["state"], "merged")
        self.finish(rid)
        self.assertEqual((len(self.mrs), self.mrs[-1]["source"]), (n + 1, old + "-2"))

    def test_after_a_squash_merge_the_line_goes_on_on_a_new_branch_with_a_new_merge_request(self):
        self.squash_merged(False)

    def test_and_so_it_does_when_its_worktree_was_removed(self):
        self.squash_merged(True)

    def test_a_closed_merge_request_gets_a_new_one_from_the_same_branch(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.mr_state = "closed"
        self.go_on(rid)
        r = self.settle(rid)
        self.assertEqual((r["branch"], r["mr"]), (BRANCH, None))
        self.assertIn("closed without a merge", self.start_rows(r))
        self.finish(rid)
        self.assertEqual([m["source"] for m in self.mrs], [BRANCH, BRANCH])

    def test_what_cannot_be_settled_stalls_with_the_reason_loses_nothing_and_resume_goes_on(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        top = self.top(rid)

        def stalled(word):
            r = self.settle(rid)
            self.assertEqual(r["status"], "stalled")
            self.assertIn(word, r["stalled"])

        def resume():
            c, _h, body = post("/api/lines/%s/resume" % rid, {}, token=self.gui)
            self.assertEqual(c, 200, body)
        started = len(self.started)
        self.mr_state = gitlab.GitLabError("502", 502)
        self.go_on(rid)
        stalled("the forge did not say")                           # never a guess whether it was merged
        self.mr_state = "opened"
        self.colleague(BRANCH, "theirs.txt")
        with open(os.path.join(top, "mine.txt"), "w") as f:
            f.write("mine\n")
        resume()
        stalled("uncommitted")
        self.assertTrue(os.path.exists(os.path.join(top, "mine.txt")))
        git(top, "add", "-A")
        git(top, "commit", "-q", "-m", "mine")
        mine = git(top, "rev-parse", "HEAD")
        resume()
        stalled("diverged")
        self.assertEqual(git(top, "rev-parse", "HEAD"), mine)
        git(top, "switch", "-q", "-c", "aside")
        resume()
        stalled("on aside")
        git(top, "switch", "-q", BRANCH)
        git(top, "merge", "-q", "--no-edit", "origin/" + BRANCH)
        self.assertEqual(len(self.started), started)               # no agent ran while it was unclear
        resume()
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], len(self.started)), ("active", "intake", started + 1), r.get("stalled"))

    def test_an_instruction_with_nothing_to_change_closes_the_part_and_the_line_can_be_continued_again(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.squash(BRANCH)
        self.mr_state = "merged"
        self.go_on(rid, "Deploy it")
        self.to_gate(rid, "G1")
        r = self.decide(rid, "stop")
        self.assertEqual((r["status"], r["mr"]["iid"]), ("done", 7))
        r = self.go_on(rid, "Now a change")
        self.assertEqual(r["part"], 3)
        r = self.settle(rid)
        self.assertEqual(r["status"], "active", r.get("stalled"))
        self.finish(rid)
        self.assertEqual(len(self.mrs), 2)

    def test_a_restart_between_the_new_branch_and_the_record_does_not_make_a_second_one(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.squash(BRANCH)
        self.mr_state = "merged"
        self.go_on(rid)
        with mock.patch.object(self.m, "_line_handoff", side_effect=OSError("cut")):
            self.assertEqual(self.settle(rid)["status"], "stalled")
        post("/api/lines/%s/resume" % rid, {}, token=self.gui)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["branch"]), ("active", BRANCH + "-2"), r.get("stalled"))
        self.assertNotIn(BRANCH + "-3", git(self.root, "branch", "--list"))

    def test_continue_wants_a_finished_line_and_for_a_text_task_what_to_do(self):
        self.enroll()
        rid = self.start()
        self.go_on(rid, code=409)
        self.finish(rid)
        self.go_on(rid, "", code=409)
        self.go_on(rid, "x" * (lines.MAX_TEXT + 1), code=409)
        self.go_on("l0123456789", code=404)
        self.assertEqual(self.go_on(rid, "more")["part"], 2)

    # ---------------------------------------------------------------- what the independent review found
    def resume(self, rid):
        c, _h, body = post("/api/lines/%s/resume" % rid, {}, token=self.gui)
        self.assertEqual(c, 200, body)
        return self.settle(rid)

    def test_commits_of_a_stopped_part_that_were_never_pushed_are_shown_before_the_push(self):
        self.enroll()
        rid = self.issue_line()
        self.to_gate(rid, "G2")
        self.decide(rid, "stop")
        refused = git(self.top(rid), "log", "--format=%s", "origin/main..HEAD").splitlines()
        self.go_on(rid, "Do it differently")
        r = self.settle(rid)
        self.assertIn("1 commit(s) of the branch are not on the server", self.start_rows(r))
        self.assertEqual(r["base"] if "base" in r else lines.load_run(rid)["base"], git(self.root, "rev-parse", "origin/main"))
        r = self.to_gate(rid, "G5")
        rows = next(b for b in r["gate"]["evidence"]["boxes"] if b["title"] == "Changes")["rows"]
        sent = git(self.top(rid), "log", "--format=%s", "origin/main..HEAD").splitlines()
        self.assertEqual([x["text"] for x in rows if x["chips"] == ["COMMIT"]], sent)
        self.assertEqual((len(sent), sent[-1:]), (2, refused))

    def test_commits_not_pushed_since_the_last_push_are_shown_too(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        top = self.top(rid)
        pushed = git(top, "rev-parse", "HEAD")
        git(top, "commit", "-q", "--allow-empty", "-m", "by hand")
        self.go_on(rid)
        r = self.settle(rid)
        self.assertIn("1 commit(s) of the branch are not pushed yet", self.start_rows(r))
        self.assertEqual(lines.load_run(rid)["base"], pushed)

    def test_a_merged_line_that_stalled_and_was_closed_can_still_be_continued(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.squash(BRANCH)
        self.mr_state = "merged"
        wip = os.path.join(self.top(rid), "wip.txt")
        with open(wip, "w") as f:
            f.write("x")
        self.go_on(rid)
        self.assertIn("uncommitted", self.settle(rid)["stalled"])
        os.remove(wip)
        self.resume(rid)
        self.to_gate(rid, "G1")
        r = self.decide(rid, "stop")
        self.assertEqual((r["status"], r["mr"]["state"]), ("done", "merged"))
        self.go_on(rid, "Now a change")
        r = self.settle(rid)
        self.assertEqual((r["status"], r["branch"]), ("active", BRANCH + "-2"), r.get("stalled"))

    def test_a_stop_while_the_server_is_asked_holds(self):
        self.enroll(events=True)
        for merged in (False, True):
            with self.subTest(merged=merged):
                rid = self.issue_line(issue=dict(ISSUE, iid=30 + merged))
                self.mr_state = "opened"
                branch = self.finish(rid)["branch"]
                if merged:
                    with mock.patch.object(self.m, "_line_mr_notes", return_value=[{"id": 5, "user": "client", "created_at": "x"}]):
                        self.m._line_events_poll(lines.load_run(rid))
                    self.squash(branch)
                    self.mr_state = "merged"
                    post("/api/lines/%s/proposal" % rid, {"proposal": "p1", "decision": "accept"}, token=self.gui)
                else:
                    self.go_on(rid)
                real, started = self.m._line_fetch, len(self.started)

                def fetch(top, rid=rid, real=real):
                    c, _h, body = post("/api/lines/%s/stop" % rid, {}, token=self.gui)
                    self.assertEqual(c, 200, body)
                    return real(top)
                with mock.patch.object(self.m, "_line_fetch", side_effect=fetch):
                    self.tick(rid)
                was = lines.load_run(rid)["status"]
                self.assertIn(was, ("stopped", "done"))
                r = self.settle(rid)
                self.assertEqual((r["status"], len(self.started)), (was, started))

    def test_uncommitted_files_stall_the_line_also_when_nothing_came_from_the_server(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        wip = os.path.join(self.top(rid), "wip.txt")
        with open(wip, "w") as f:
            f.write("x")
        started = len(self.started)
        self.go_on(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], len(self.started)), ("stalled", started))
        self.assertIn("wip.txt", r["stalled"])
        os.remove(wip)
        self.assertEqual(self.resume(rid)["status"], "active")

    def test_a_commit_pushed_to_the_branch_after_the_merge_is_named(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.squash(BRANCH)
        self.mr_state = "merged"
        self.colleague(BRANCH, "after-merge.txt")
        self.go_on(rid)
        self.assertIn("1 commit(s) came to %s after the line's last push" % BRANCH, self.start_rows(self.settle(rid)))

    def test_results_of_an_earlier_part_go_aside_also_when_their_folder_is_there_already(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        d = os.path.join(self.top(rid), ".piper-line")
        os.mkdir(os.path.join(d, "part-1"))
        with open(os.path.join(d, "part-1", "findings.md"), "w") as f:
            f.write("an agent's own\n")
        with open(os.path.join(d, "findings.md"), "w") as f:
            f.write("No findings.\n")
        self.go_on(rid)
        self.settle(rid)
        self.assertEqual(sorted(os.listdir(d)), ["part-1", "request.md", "task.md"])
        self.assertEqual(self.handoff(rid, "part-1/findings.md~"), "No findings.\n")

    def test_the_next_part_is_pointed_at_the_last_brief_that_was_approved(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.go_on(rid, "Deploy it")
        self.to_gate(rid, "G1")
        self.decide(rid, "stop")
        self.rm_worktree(rid)
        self.go_on(rid, "Now a change")
        self.settle(rid)
        self.assertIn(".piper-line/part-1/brief.md the last brief that was approved", self.started[-1].task)
        self.assertNotIn("part-2/brief.md", self.started[-1].task)
        self.assertIn("Adds the export.", self.handoff(rid, "part-1/brief.md"))

    # ---------------------------------------------------------------- what the forge says later
    def test_news_after_two_weeks_come_to_the_finished_line_and_open_its_next_part(self):
        self.enroll(events=True)
        rid = self.issue_line()
        self.finish(rid)
        self.two_weeks(rid)
        self.rm_worktree(rid)
        now = time.time()
        self.assertIn(rid, [r["id"] for r in self.m._lines_watched()])
        self.assertEqual(lineevents.every(lines.load_run(rid), now), 3600.0)
        with mock.patch.object(self.m, "_line_mr_notes", return_value=[{"id": 5, "user": "client", "created_at": "x"}]):
            self.m._line_events_poll(lines.load_run(rid))          # the worktree is gone: still read
        self.assertEqual([p["kind"] for p in self.line(rid)["proposals"]], ["comment"])
        self.assertTrue(self.m.line_issue_news(rid, 12, ["new note"], "https://example.com/i/12", ["note:9"]))
        self.assertGreater(now - lines.ended(lines.load_run(rid)), 13 * 86400)   # the news did not make it look younger
        self.mr_state = "merged"
        self.squash(BRANCH)
        # a comment on a merged request has no merge request to fix: it becomes a part of its own
        c, _h, body = post("/api/lines/%s/proposal" % rid, {"proposal": "p1", "decision": "accept"}, token=self.gui)
        self.assertEqual((c, json.loads(body)["at"]), (200, "fix"), body)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], r["part"], r["branch"]), ("active", "intake", 2, BRANCH + "-2"), r.get("stalled"))
        self.assertIn("1 new comment", self.handoff(rid, "request.md"))
        self.assertIn("since " + time.strftime("%Y-%m-%d", time.localtime(now - 14 * 86400)), self.handoff(rid, "request.md"))

    def deployed_to_test(self, rid, state="merged"):
        """What a deployment to a test server looks like on the forge: the same branch, a second merge request, already merged."""
        self.mrs.append({"iid": 90, "web_url": "https://example.com/mr/90", "title": "to test", "target": "test", "state": state,
                         "source": self.line(rid)["branch"]})

    def test_a_merge_into_a_test_branch_is_not_the_end_of_the_work(self):
        self.enroll()
        rid = self.issue_line()
        r = self.finish(rid)
        head, own = git(self.top(rid), "rev-parse", "HEAD"), r["mr"]["iid"]
        self.deployed_to_test(rid)
        self.two_weeks(rid)
        self.go_on(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["branch"], r["mr"]["iid"]), ("active", BRANCH, own), r.get("stalled"))
        self.assertEqual(git(self.top(rid), "rev-parse", "HEAD"), head)
        self.assertIn("!90 into test is merged", self.start_rows(r))
        self.to_gate(rid, "G5")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["mr"]["iid"]), ("done", own), r.get("stalled"))
        self.assertEqual(len(self.mrs), 2)      # none made for the second part

    def test_a_line_whose_branch_was_only_merged_into_the_test_branch_keeps_its_work(self):
        self.enroll()
        rid = self.issue_line()
        self.to_gate(rid, "G7")
        self.decide(rid, "stop")                # no merge request into the target was wanted yet
        self.assertEqual(self.line(rid)["status"], "stopped")
        head = git(self.top(rid), "rev-parse", "HEAD")
        self.deployed_to_test(rid)
        self.go_on(rid)
        r = self.settle(rid)
        self.assertEqual((r["branch"], r["mr"], git(self.top(rid), "rev-parse", "HEAD")), (BRANCH, None, head), r.get("stalled"))
        self.finish(rid)
        self.assertEqual([m["target"] for m in self.mrs], ["test", "main"])

    def test_a_target_changed_since_the_merge_keeps_the_branch_with_the_work(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.colleague("dev", "dev.txt", new=True)
        self.mr_state = "merged"
        self.enroll(project={"target": "dev"})
        self.go_on(rid)
        r = self.settle(rid)
        self.assertEqual((r["branch"], r["mr"]), (BRANCH, None), r.get("stalled"))
        self.assertIn("into main is merged", self.start_rows(r))

    def test_the_watch_goes_on_after_a_merge_into_a_test_branch(self):
        self.enroll(events=True)
        rid = self.issue_line()
        self.finish(rid)
        self.deployed_to_test(rid)
        self.m._line_events_poll(lines.load_run(rid))
        self.assertNotEqual((self.line(rid)["mr"] or {}).get("state"), "merged")
        self.assertEqual([x["id"] for x in self.m._lines_watched()], [rid])

    def test_a_merged_merge_request_ends_the_watch(self):
        self.enroll(events=True)
        rid = self.issue_line()
        self.finish(rid)
        self.mr_state = "merged"
        self.m._line_events_poll(lines.load_run(rid))
        self.assertEqual(self.line(rid)["mr"]["state"], "merged")
        self.assertEqual(self.m._lines_watched(), [])

    def test_a_record_written_before_parts_existed_is_shown_and_continued(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        run = lines.load_run(rid)
        for k in ("brief", "start", "part", "part_at", "history", "adopted"):
            run.pop(k, None)
        run["mr"].pop("state", None)
        lines.save_run(run)
        r = self.line(rid)
        self.assertEqual((r["part"], r["history"], {x["state"] for x in r["strip"]}), (1, [], {"done"}))
        self.go_on(rid)
        self.assertEqual(self.settle(rid)["status"], "active")
        self.assertIn("Adds the export.", self.handoff(rid, "part-1/brief.md"))   # from the worktree's own file


class ForgeStateTest(unittest.TestCase):
    """The state words come from the forges' API documentation: GitLab `state`, GitHub `state` + `merged_at`."""

    def test_a_branchs_merge_requests_in_any_state_and_to_any_target(self):
        gl = mock.Mock()
        gl._req.return_value = [{"iid": 7, "state": "merged", "title": "t", "web_url": "https://example.com/7"}]
        self.assertEqual([m["state"] for m in gitlab.branch_mrs(gl, "acme/shop", "12-x", ["acme/shop"])], ["merged"])
        self.assertNotIn("state", gl._req.call_args[0][2])         # asked for every state
        gl._req.return_value = []
        self.assertEqual(gitlab.branch_mrs(gl, "acme/shop", "12-x", ["acme/shop"]), [])
        gh = mock.Mock()
        for raw, want in (({"state": "open", "merged_at": None}, "opened"), ({"state": "closed", "merged_at": None}, "closed"),
                          ({"state": "closed", "merged_at": "2026-01-01T00:00:00Z"}, "merged")):
            gh._req.return_value = [dict(raw, number=7, title="t", html_url="https://example.com/7", head={"ref": "12-x"}, base={"ref": "main"})]
            got = github.branch_mrs(gh, "acme/shop", "12-x", ["acme/shop"])[0]
            self.assertEqual((got["iid"], got["state"], got["target_branch"]), (7, want, "main"))

    def test_a_branch_name_keeps_the_issue_number_first_and_fits(self):
        self.assertEqual(linelap.branch_name(12, ISSUE["title"]), BRANCH)
        self.assertEqual(linelap.branch_name(12, "请求"), "12-issue")
        self.assertLessEqual(len(linelap.branch_name(12, "a b " * 90)), 100)
        self.assertTrue(linelap.is_issue_branch("feat/12-x", 12))
        self.assertFalse(linelap.is_issue_branch("112-x", 12))


if __name__ == "__main__":
    unittest.main()
