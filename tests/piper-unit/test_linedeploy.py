"""Lines, what an ordinary week brings: a merge into the project's test branch behind its own gate (linedeploy.py), an
issue that needs no change here, an agent that asks in the middle of a step, a target branch nobody set, and an issue
kept in another forge project than the code. Over a real repository; the forge's answers have the fields and the words
of the APIs' documentation (GitLab: merge requests API, `detailed_merge_status`; GitHub: REST pulls)."""
import json
import os
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import github
import gitlab
import gitops
import linedeploy
import linerun
import lines
from test_linelap import BRANCH, ISSUE, LineLapTest as _Lap
from test_linerun import KEY, git
from test_piperd import post

SHA = "a" * 40


class Lap(_Lap):
    """The fixture of test_linelap without its tests."""


for _n in [n for n in dir(_Lap) if n.startswith("test_")]:
    setattr(Lap, _n, None)
del _Lap


class DeployTest(Lap):
    def setUp(self):
        super().setUp()
        self.merges = []
        p = mock.patch.object(self.m, "_line_forge", side_effect=lambda run: (self, "client", "acme/shop", ["acme/shop"]))
        p.start()
        self.addCleanup(p.stop)
        self.refuse, self.targets = None, ["main"] * 9

    # the forge module of the line
    def merged_targets(self, *_a):
        return self.targets

    def merge_into(self, _client, _project, _allowed, source, target, sha, title, description, wait, own=None):
        if self.refuse:
            raise gitlab.GitLabError(409, self.refuse)
        self.merges.append((source, target, sha))
        git(self.other, "fetch", "-q")
        git(self.other, "switch", "-q", target)
        git(self.other, "reset", "-q", "--hard", "origin/" + target)
        git(self.other, "merge", "-q", "--no-ff", "-m", "merge", sha)
        git(self.other, "push", "-q", "origin", target)
        return {"iid": 31, "web_url": "https://example.com/mr/31", "state": "merged"}

    def to_g8(self, **project):
        self.colleague("test", "test-only.txt", new=True)
        self.enroll(dict({"target": "main", "deploy": "test"}, **project))
        rid = self.issue_line()
        return rid, self.to_gate(rid, "G8")

    def texts(self, r):
        return " | ".join(row["text"] for b in r["gate"]["evidence"]["boxes"] for row in b["rows"])

    def test_the_test_environment_is_an_address_without_a_login(self):
        for bad in ("test.example.com", "ftp://test.example.com", "https://user" + "@test.example.com", "https://test.example.com/a b", "javascript:alert(1)"):
            with self.assertRaises(lines.LineError, msg=bad):
                lines.check_project({"test_url": bad})
            self.assertEqual(lines.normalise_project({"test_url": bad})["test_url"], "")
        self.assertEqual(lines.check_project({"test_url": "https://test.example.com/shop"})["test_url"], "https://test.example.com/shop")

    def test_the_facts_are_those_of_the_current_part(self):
        run = {"project": KEY, "branch": "b", "part_at": 50, "pushed_head": "new", "deployed": {"to": "test", "sha": "old", "at": 60}, "steps": [
            {"node": "verify", "started": 10, "result": {"ok": True, "host_verified": True}},
            {"node": "verify", "started": 55, "result": {"ok": False, "exit": 1}},
            {"node": "ci", "started": 56, "result": {"ok": True, "skipped": "no pipeline"}}]}
        f = lines.facts(run)
        self.assertEqual((f["build"], f["pipeline"]["skipped"], f["test"]["current"]), ({"ok": False, "exit": 1, "by": "agent"}, "no pipeline", False))
        self.assertNotIn("merge_request", f)

    def test_the_branch_goes_into_the_test_branch_only_after_its_own_gate_and_stays(self):
        rid, r = self.to_g8()
        self.assertEqual((r["mr"]["iid"], self.merges), (7, []))
        head = git(self.top(rid), "rev-parse", "HEAD")
        self.assertEqual(r["gate"]["evidence"]["deploy"], {"head": head, "to": "test"})
        self.assertIn("%s → test" % BRANCH, self.texts(r))
        self.assertIn("1 commit(s) are new for test", self.texts(r))
        self.assertIn("pipeline of the branch: success", self.texts(r))
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], self.merges), ("done", [(BRANCH, "test", head)]))
        self.assertEqual((r["deployed"]["to"], r["deployed"]["mr"]["iid"], r["deployed"]["current"], r["mr"]["iid"]), ("test", 31, True, 7))
        self.assertTrue(git(self.remote, "branch", "--list", BRANCH))          # the change request goes on there
        self.assertEqual({x["state"] for x in r["strip"] if x["node"] in ("G8", "deploy")}, {"done"})
        self.assertTrue(any(e["event"] == "line-deploy" and e["line"] == rid for e in common.audit_tail(300)))
        # two weeks later: the next part goes the same way, and what is on the test branch is said to be of part 1
        self.two_weeks(rid)
        r = self.go_on(rid)
        self.assertNotIn("deployed", r)
        self.assertEqual(r["history"][0]["deployed"]["to"], "test")
        r = self.to_gate(rid, "G8")
        self.assertEqual((r["part"], len(self.mrs)), (2, 1))
        self.decide(rid)
        self.assertEqual(self.settle(rid)["status"], "done")
        self.assertEqual(len(self.merges), 2)

    def test_without_the_setting_there_is_no_such_gate_and_no_level_or_setting_passes_it_with_one(self):
        self.enroll()
        rid = self.issue_line()
        self.finish(rid)
        self.assertEqual([g["gate"] for g in lines.load_run(rid)["gates"] if g["gate"] == "G8"], [])
        self.assertEqual(lines.PROJECT_DEFAULTS["deploy"], "")
        self.assertNotIn("G8", [n["node"] for n in lines.strip(lines.load_run(rid))])
        with self.assertRaises(lines.LineError):
            lines.check_project({"disabled_gates": ["G8"]})
        for bad in ({"deploy": "--x"}, {"deploy": "dev", "target": "dev"}):
            with self.assertRaises(lines.LineError):
                lines.check_project(bad)
        self.assertIn("G8", lines.MANDATORY_GATES)

    def test_a_refusal_of_the_forge_comes_back_to_the_gate_and_a_second_continue_tries_again(self):
        rid, _r = self.to_g8()
        self.refuse = "merge request !31 cannot be merged: conflict"
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], r["gate"]["ctx"]["ok"]), ("gate", "G8", False))
        self.assertIn("conflict", self.texts(r))
        self.assertNotIn("deployed", r)
        self.refuse = None
        self.decide(rid)
        self.assertEqual(self.settle(rid)["deployed"]["to"], "test")

    def test_what_changed_on_the_server_after_the_gate_showed_it_is_not_merged(self):
        rid, _r = self.to_g8()
        self.colleague(BRANCH, "late.txt")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["at"], self.merges), ("G8", []))
        self.assertIn("changed on the server", self.texts(r))

    def test_a_merge_interrupted_by_a_restart_is_not_made_twice(self):
        rid, r = self.to_g8()
        pin = r["gate"]["evidence"]["deploy"]
        self.merge_into(None, None, None, BRANCH, "test", pin["head"], "", "", None)   # piperd ended right after it
        self.decide(rid)
        self.assertEqual(self.settle(rid)["deployed"]["sha"], pin["head"])
        self.assertEqual(len(self.merges), 1)

    def test_a_merge_interrupted_by_a_restart_counts_also_when_the_branch_moved_on(self):
        rid, r = self.to_g8()
        pin = r["gate"]["evidence"]["deploy"]
        self.merge_into(None, None, None, BRANCH, "test", pin["head"], "", "", None)
        self.colleague(BRANCH, "late.txt")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["deployed"]["sha"], pin["head"])
        self.assertEqual(len(self.merges), 1)

    def test_the_lines_own_merge_request_sent_to_the_test_branch_by_hand_is_not_merged_by_the_line(self):
        self.colleague("test", "test-only.txt", new=True)
        self.enroll({"target": "main", "deploy": "test"})
        rid = self.issue_line()
        self.to_gate(rid, "G7")
        self.decide(rid, values={"target": "test"})
        r = self.settle(rid)
        self.assertEqual(r["at"], "G8")
        self.assertIn("own merge request goes to test", self.texts(r))
        self.decide(rid)
        self.assertEqual((self.settle(rid)["at"], self.merges), ("G8", []))

    def test_the_line_can_be_finished_without_it_and_a_branch_that_is_no_test_branch_is_refused(self):
        rid, r = self.to_g8()
        self.assertTrue(r["gate"]["can_finish"])
        r = self.decide(rid, "finish")
        self.assertEqual((r["status"], r["mr"]["iid"], self.merges), ("done", 7, []))
        self.assertEqual({x["node"]: x["state"] for x in r["strip"]}["deploy"], "skipped")
        run = lines.load_run(rid)
        for to, policy in (("main", {}), ("master", {}), (BRANCH, {}), ("test", {"protected_branches": ["test"]}), ("test", {"mr_target_protected": ["test"]})):
            with mock.patch.object(self.m, "_line_settings", return_value=dict(lines.PROJECT_DEFAULTS, target="dev", deploy=to)), \
                    mock.patch.dict(self.m.policy, policy):
                self.assertTrue(self.m._line_deploy_refused(run, self.root, to), to)
        with mock.patch.object(gitops, "main_lines", return_value=tuple(gitops.MAIN_LINES) + ("release",)), \
                mock.patch.object(self.m, "_line_settings", return_value=dict(lines.PROJECT_DEFAULTS, target="dev", deploy="release")):
            self.assertTrue(self.m._line_deploy_refused(run, self.root, "release"))   # an extension's main line
        self.assertEqual(self.m._line_deploy_refused(run, self.root, "test"), "")

    def test_a_merge_of_the_line_into_the_test_branch_does_not_look_like_the_end_of_its_work(self):
        rid, _r = self.to_g8()
        self.decide(rid)
        self.settle(rid)
        self.mrs.append({"iid": 31, "web_url": "https://example.com/mr/31", "title": "t", "target": "test", "state": "merged", "source": BRANCH})
        self.two_weeks(rid)
        self.go_on(rid)
        r = self.settle(rid)
        self.assertEqual((r["branch"], r["mr"]["iid"]), (BRANCH, 7), r.get("stalled"))

    # ------------------------------------------------------------ the target
    def test_a_target_nobody_set_is_said_at_the_first_gate_and_never_guessed_against_the_forge(self):
        self.enroll()
        r = self.to_gate(self.issue_line(), "G1")
        self.assertIn("No target branch is set: the default branch main is used, most", self.start_rows(r))
        self.targets = []                                         # the forge does not say
        r = self.to_gate(self.issue_line(issue=dict(ISSUE, iid=13)), "G1")
        self.assertIn("Set Target branch in the project's Lines settings", self.start_rows(r))
        self.assertEqual([x["chips"] for x in r["start"] if "No target" in x["text"]], [["UNVERIFIED"]])
        self.targets = ["dev"] * 6 + ["main"] * 2                 # merged work goes elsewhere: nothing starts
        n = len(self.started)
        rid = self.issue_line(issue=dict(ISSUE, iid=14))
        r = self.settle(rid)
        self.assertEqual((r["status"], len(self.started)), ("stalled", n))
        self.assertIn("dev 6, main 2", r["stalled"])
        self.colleague("dev", "dev.txt", new=True)
        self.enroll({"target": "dev"})
        self.assertEqual(post("/api/lines/%s/resume" % rid, {}, token=self.gui)[0], 200)
        r = self.settle(rid)
        self.assertEqual(r["status"], "active", r.get("stalled"))
        self.assertIn("Starts from origin/dev", self.start_rows(r))
        self.assertNotIn("No target", self.start_rows(r))

    def test_where_merged_work_goes(self):
        e = linedeploy.elsewhere
        self.assertEqual([e([], "main", ""), e(["dev", "dev"], "main", ""), e(["dev"] * 3 + ["main"] * 3, "main", ""),
                          e(["test"] * 20 + ["main"], "main", "test")], [""] * 4)
        self.assertEqual(e(["a"] * 2 + ["b"] * 2 + ["main"] * 3, "main", ""), "main 3, a 2, b 2")


class NoChangeTest(Lap):
    def at_implement(self):
        self.enroll()
        rid = self.issue_line()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "implement")
        return rid

    def test_an_issue_that_needs_no_change_is_finished_and_not_an_error(self):
        rid = self.at_implement()
        self.agent(rid, report="Nothing has to change: the export is there already.")
        r = self.settle(rid)
        ctx = r["gate"]["ctx"]
        self.assertEqual((r["at"], ctx["ok"], ctx["unchanged"], r["gate"]["can_finish"]), ("G2", True, True, True))
        self.assertIn("Nothing was changed", [b["title"] for b in r["gate"]["evidence"]["boxes"]])
        self.decide(rid, "continue", code=409)                    # there is nothing to build, review or push
        r = self.decide(rid, "finish")
        self.assertEqual((r["status"], self.mrs, git(self.remote, "branch", "--list", BRANCH)), ("done", [], ""))
        states = {x["node"]: x["state"] for x in r["strip"]}
        self.assertEqual((states["implement"], states["push"], states["mr"]), ("done", "skipped", "skipped"))
        self.assertEqual(self.go_on(rid, "Now a change")["part"], 2)

    def test_a_commit_made_by_hand_after_a_step_without_a_change_goes_on(self):
        for way in ("takeover", "at the gate"):
            with self.subTest(way):
                rid = self.at_implement()
                self.agent(rid)
                self.assertTrue(self.settle(rid)["gate"]["ctx"]["unchanged"])
                top = self.m._line_top(lines.load_run(rid))
                if way == "takeover":
                    self.decide(rid, "takeover")
                with open(os.path.join(top, "by-hand.txt"), "w") as f:
                    f.write("x\n")
                git(top, "add", "by-hand.txt")
                git(top, "commit", "-q", "-m", "By hand")
                if way == "takeover":
                    self.assertEqual(post("/api/lines/%s/resume" % rid, {}, token=self.gui)[0], 200)
                    self.assertEqual(self.settle(rid)["at"], "GM")
                    self.decide(rid)
                    r = self.settle(rid)
                    self.assertEqual((r["at"], r["gate"]["ctx"].get("unchanged"), r["gate"]["can_finish"]), ("G2", None, False))
                self.decide(rid, "finish", code=409)              # it would leave the commit behind, unsaid
                self.decide(rid)
                self.assertNotEqual(self.settle(rid)["at"], "G2")
                self.assertEqual(post("/api/lines/%s/stop" % rid, {}, token=self.gui)[0], 200)

    def test_a_later_part_without_a_change_can_take_the_earlier_commits_on(self):
        rid = self.at_implement()
        self.agent(rid, files={"a.txt": "a\n"}, commit="First")
        self.to_gate(rid, "G7")
        self.assertEqual(post("/api/lines/%s/stop" % rid, {}, token=self.gui)[0], 200)
        self.go_on(rid, "Only push it and make the merge request")
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.settle(rid)
        self.agent(rid)
        r = self.settle(rid)
        self.assertEqual((r["at"], r["gate"]["ctx"]["unchanged"], r["gate"]["ctx"]["ahead"]), ("G2", True, 1))
        self.decide(rid)
        self.assertNotEqual(self.settle(rid)["at"], "G2")

    def test_it_can_be_returned_with_a_note_instead(self):
        rid = self.at_implement()
        self.agent(rid)
        self.settle(rid)
        self.decide(rid, "return", note="The export has no header row")
        self.assertEqual(self.settle(rid)["status"], "active")
        self.to_gate(rid, "G3")

    def test_changed_files_without_a_commit_are_still_an_error_and_so_is_a_gate_that_cannot_finish(self):
        rid = self.at_implement()
        self.agent(rid, files={"export.txt": "x\n"})
        r = self.settle(rid)
        self.assertEqual((r["at"], r["gate"]["ctx"]["ok"], r["gate"]["can_finish"]), ("G2", False, False))
        self.assertIn("1 changed file(s) are not committed", r["gate"]["ctx"]["error"])
        self.decide(rid, "finish", code=409)

    def test_a_brief_that_says_nothing_has_to_change_ends_the_line_at_the_first_gate(self):
        self.enroll()
        rid = self.issue_line()
        self.to_gate(rid, "G1")
        r = self.decide(rid, "finish")
        self.assertEqual((r["status"], r["at"]), ("done", "done"))
        self.assertIn("without a change", r["timeline"][-1]["text"])
        # a later part ends as before, with the merge request of the earlier one
        rid = self.issue_line(issue=dict(ISSUE, iid=13))
        self.finish(rid)
        self.go_on(rid, "Deploy it")
        self.to_gate(rid, "G1")
        r = self.decide(rid, "finish")
        self.assertEqual((r["status"], r["mr"]["iid"]), ("done", 7))


class AskTest(Lap):
    def asking(self, state="attention", detail="Claude has a question", ago=0.0):
        """A line whose intake agent stopped `ago` seconds ago."""
        self.enroll()
        rid = self.issue_line()
        self.settle(rid)
        run = lines.load_run(rid)
        run["step"]["started"] -= 1000
        lines.save_run(run)
        s = self.started[-1]
        s.state, s.idle, s.detail, s.since = state, state == "waiting", detail, time.time() - ago
        return rid, s

    def answer(self, s):
        s.state, s.idle, s.since = "working", False, time.time()

    def test_a_question_in_the_middle_of_a_step_is_said_once_and_the_step_goes_on_after_the_answer(self):
        rid, s = self.asking(ago=1)
        r = self.tick(rid, 2)
        self.assertEqual((r["waiting"], self.m.lines_summary()["waiting"]), ("the agent", 0))   # a second is no news
        s.since -= linerun.ASK_DIALOG_S
        r = self.tick(rid, 3)
        self.assertEqual((r["status"], r["waiting"], r["current"]["ask"]), ("active", "you", "Claude has a question"))
        self.assertEqual(self.m.lines_summary()["waiting"], 1)
        self.assertEqual([x["waits"] for x in r["rail"] if x["state"] == "now"], ["you"])
        self.assertEqual(sum(t["kind"] == "blocked" for t in r["timeline"]), 1)
        self.assertEqual([a for a in self.m.queue_summary()["actions"] if a["source"] == "line"], [])   # the session has its own row
        self.answer(s)
        r = self.tick(rid)
        self.assertEqual((r["waiting"], r["current"]["blocked"]), ("the agent", False))
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
        r = self.settle(rid)                                      # answering a dialog is no work by hand, and the gate says it
        self.assertEqual((r["at"], r["gate"]["ctx"].get("answered")), ("G1", True))
        self.assertEqual(sum(t["kind"] == "answered" for t in r["timeline"]), 1)

    def test_a_question_answered_quickly_counts_and_a_quick_permission_does_not(self):
        for detail, said in (("Claude has a question", True), ("Claude needs your permission", None)):
            for looks in (0, 1):       # the result comes before the next look at the session, or after it
                with self.subTest(detail=detail, looks=looks):
                    rid, s = self.asking(detail=detail)
                    self.tick(rid)
                    self.answer(s)
                    for _ in range(looks):
                        self.tick(rid)
                    self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
                    r = self.settle(rid)
                    self.assertEqual((r["at"], r["gate"]["ctx"].get("answered")), ("G1", said))
                    self.assertEqual(post("/api/lines/%s/stop" % rid, {}, token=self.gui)[0], 200)

    def test_a_typed_answer_is_no_work_by_hand_and_the_gate_after_the_step_says_it(self):
        rid, s = self.asking("waiting", ago=linerun.ASK_IDLE_S + 1)
        self.assertIn("may wait for your answer", self.tick(rid)["current"]["ask"])
        self.m._line_human_prompt(s, "Use the semicolon", time.time(), live=True)
        common.audit({"event": "gui-send", "session": s.id})      # the composer's own record of it
        self.answer(s)
        self.assertNotIn("typed", lines.load_run(rid))
        self.tick(rid)
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
        r = self.settle(rid)
        self.assertEqual((r["at"], r["gate"]["ctx"].get("answered")), ("G1", True))
        self.assertIn("You answered the agent", [b["title"] for b in r["gate"]["evidence"]["boxes"]])
        self.assertNotIn("semicolon", json.dumps(lines.load_run(rid)))
        self.assertEqual(lines.gate_skipped("G2", {"answered": True}, dict(lines.PROJECT_DEFAULTS, level="L3", disabled_gates=["G2"])), "")

    def test_an_answer_in_a_fix_is_said_at_the_gate_after_the_build(self):
        run = {"id": "l1", "project": "acme/shop", "status": "active", "at": "fix", "answered": True, "gates": [], "timeline": [], "steps": [],
               "rounds": {"fix": 1, "ci": 0}}
        green = {"ok": True, "host_verified": True}
        with mock.patch.object(self.m, "_line_settings", return_value=dict(lines.PROJECT_DEFAULTS, level="L3")):
            self.m._line_enter(run, "verify", {}, 1.0)
            self.assertEqual((run["at"], run["answered"]), ("verify", True))
            self.m._line_enter(run, "G3", dict(green), 2.0)
            self.assertEqual((run["status"], run["at"], run["gates"][-1]["ctx"].get("answered")), ("gate", "G3", True))
            self.m._line_enter(run, "G3", dict(green), 3.0)       # once
            self.assertNotEqual(run["at"], "G3")

    def test_a_fix_step_the_human_answered_remembers_it_for_the_next_gate(self):
        self.enroll()
        rid = self.issue_line()
        self.settle(rid)
        run = lines.load_run(rid)
        run.update(at="fix", step=dict(run["step"], node="fix", kind="agent"))
        lines.save_run(run)
        self.m._line_step_done(rid, "fix", {"ok": True, "summary": "", "answered": True})
        self.assertTrue(lines.load_run(rid)["answered"])

    def test_a_second_prompt_right_after_the_answer_is_work_by_hand(self):
        rid, s = self.asking("waiting", ago=linerun.ASK_IDLE_S + 1)
        self.tick(rid)
        self.m._line_human_prompt(s, "Use the semicolon", time.time(), live=True)
        run = lines.load_run(rid)                                 # five seconds pass, without a look at the session
        run["step"]["asks"][-1]["to"] -= 5
        lines.save_run(run)
        self.answer(s)
        self.m._line_human_prompt(s, "And rename the class", time.time(), live=True)
        run = lines.load_run(rid)
        self.assertTrue(run["step"]["answered"] and run.get("typed"))

    def test_the_text_of_a_dialog_stays_in_its_session(self):
        rid, _s = self.asking(detail="Allow a mail to jane.doe@example.com?", ago=linerun.ASK_DIALOG_S + 1)
        self.assertEqual(self.tick(rid)["waiting"], "you")
        self.assertNotIn("jane.doe", json.dumps(lines.load_run(rid)))

    def test_a_prompt_into_a_working_step_is_still_work_by_hand(self):
        rid, s = self.asking("waiting", ago=linerun.ASK_IDLE_S + 1)
        self.tick(rid)
        self.answer(s)
        self.tick(rid)
        run = lines.load_run(rid)
        run["step"]["asks"][-1] = {"from": time.time() - 100, "to": time.time() - 50}
        lines.save_run(run)
        self.m._line_human_prompt(s, "And also this", time.time(), live=True)
        self.assertIn("typed", lines.load_run(rid))
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
        self.assertEqual(self.settle(rid)["at"], "GM")

    def test_an_agent_that_gave_up_does_not_stall_the_line_and_its_step_can_be_run_again(self):
        rid, s = self.asking("waiting", ago=3600)
        r = self.tick(rid, 3)
        self.assertEqual((r["status"], r["waiting"]), ("active", "you"))
        self.assertEqual(post("/api/lines/%s/resume" % rid, {}, token=self.gui)[0], 200)
        self.assertIn(s.id, self.stopped)                          # a read-only step gets a new session
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], len(self.started)), ("active", "intake", 2))
        self.assertEqual(post("/api/lines/%s/resume" % rid, {}, token=self.gui)[0], 200)   # a working step too (the client asks first)
        self.assertEqual((self.settle(rid)["at"], len(self.started)), ("intake", 3))


class MergeTest(unittest.TestCase):
    """gitlab.merge_into and github.merge_into against the documented answers."""

    def wait(self, n=9):
        left = [n]

        def f():
            left[0] -= 1
            return left[0] >= 0
        return f

    def gl(self, rows=(), looks=(), merge=None):
        calls, looks = [], list(looks)

        def req(method, path, query=None, body=None):
            calls.append((method, path, body))
            if method == "GET" and path.endswith("/merge_requests"):
                return list(rows)
            if method == "POST":
                return {"iid": 31, "web_url": "https://example.com/31"}
            if path.endswith("/merge"):
                if isinstance(merge, Exception):
                    raise merge
                return dict(self.MR, state="merged")
            return dict(self.MR, **(looks.pop(0) if looks else {}))
        c = mock.Mock()
        c._req.side_effect = req
        return c, calls

    MR = {"iid": 31, "web_url": "https://example.com/31", "state": "opened", "sha": SHA, "source_branch": "12-x", "target_branch": "test",
          "detailed_merge_status": "mergeable"}

    def into(self, mod, c, wait=None):
        return mod.merge_into(c, "acme/shop", ["acme/shop"], "12-x", "test", SHA, "T", "D", wait or self.wait())

    def test_gitlab_makes_a_merge_request_waits_for_the_check_merges_that_commit_and_keeps_the_branch(self):
        c, calls = self.gl(looks=[{"detailed_merge_status": "preparing", "sha": None}, {"detailed_merge_status": "checking"}, {}])
        self.assertEqual(self.into(gitlab, c)["state"], "merged")
        self.assertEqual([x for x in calls if x[0] != "GET"], [
            ("POST", "/projects/acme%2Fshop/merge_requests", {"source_branch": "12-x", "target_branch": "test", "title": "T", "description": "D", "remove_source_branch": False}),
            ("PUT", "/projects/acme%2Fshop/merge_requests/31/merge", {"sha": SHA, "should_remove_source_branch": False})])

    def test_the_lines_own_open_merge_request_is_never_the_one_that_is_merged(self):
        for mod, (c, calls), err in ((gitlab, self.gl(rows=[self.MR]), gitlab.GitLabError), (github, self.gh(rows=[{
                "number": 31, "state": "open", "merged_at": None, "head": {"sha": SHA}, "base": {"ref": "test"}}]), github.GitHubError)):
            with self.assertRaisesRegex(err, "own"):
                mod.merge_into(c, "acme/shop", ["acme/shop"], "12-x", "test", SHA, "T", "D", self.wait(), own=31)
            self.assertEqual([x for x in calls if x[0] != "GET"], [])

    def test_gitlab_somebodys_open_one_is_used_and_does_not_delete_the_branch(self):
        c, calls = self.gl(rows=[self.MR], looks=[{"force_remove_source_branch": True}])
        self.into(gitlab, c)
        self.assertEqual([(m, b) for m, _p, b in calls if m != "GET"], [("PUT", {"remove_source_branch": False}), ("PUT", {"sha": SHA, "should_remove_source_branch": False})])

    def test_gitlab_what_is_merged_already_is_not_merged_again_and_a_no_leaves_the_reason(self):
        c, calls = self.gl(rows=[dict(self.MR, state="merged")])
        self.assertTrue(self.into(gitlab, c)["already"])
        self.assertEqual(len(calls), 1)
        for looks, said in (([{"detailed_merge_status": "conflict"}], "conflict"), ([{"detailed_merge_status": "not_approved"}], "not approved"),
                            ([{"detailed_merge_status": "draft_status"}], "draft"), ([{"state": "closed"}], "closed"), ([{"sha": "b" * 40}] * 20, "another commit"),
                            ([{"detailed_merge_status": "ci_still_running"}] * 20, "ci still running"), ([{"target_branch": "main"}], "to main")):
            c, calls = self.gl(rows=[self.MR], looks=looks)
            with self.assertRaisesRegex(gitlab.GitLabError, said):
                self.into(gitlab, c, self.wait(2))
            self.assertEqual([x for x in calls if x[0] == "PUT"], [], said)
        c, _calls = self.gl(rows=[self.MR], merge=gitlab.GitLabError(405, "405 Method Not Allowed"))
        with self.assertRaisesRegex(gitlab.GitLabError, "31.*405"):
            self.into(gitlab, c)

    def gh(self, rows=(), looks=(), keep=False, merged=True):
        calls, looks = [], list(looks)
        pr = {"number": 31, "html_url": "https://example.com/31", "state": "open", "merged_at": None, "title": "T", "mergeable": True,
              "head": {"ref": "12-x", "sha": SHA}, "base": {"ref": "test"}}

        def req(method, path, query=None, body=None):
            calls.append((method, path, body))
            if path == "/repos/acme/shop":
                return {} if keep is None else {"delete_branch_on_merge": keep}
            if method == "GET" and path.endswith("/pulls"):
                return [dict(pr, **r) for r in rows]
            if path.endswith("/merge"):
                return {"merged": merged, "message": "not today"}
            return dict(pr, **(looks.pop(0) if looks and method == "GET" else {}))
        c = mock.Mock()
        c._req.side_effect = req
        return c, calls

    def test_github_does_the_same_and_never_where_the_repository_deletes_merged_branches(self):
        c, calls = self.gh(looks=[{"mergeable": None}])
        self.assertEqual(self.into(github, c)["state"], "merged")
        self.assertEqual([x for x in calls if x[0] != "GET"], [
            ("POST", "/repos/acme/shop/pulls", {"head": "12-x", "base": "test", "title": "T", "body": "D"}),
            ("PUT", "/repos/acme/shop/pulls/31/merge", {"sha": SHA, "merge_method": "merge"})])
        for kw, said in (({"keep": True}, "deletes a branch"), ({"keep": None}, "deletes a branch"), ({"looks": [{"mergeable": False}]}, "conflict"),
                         ({"looks": [{"mergeable": None}] * 20}, "still checks"), ({"merged": False}, "not today")):
            c, calls = self.gh(**kw)
            with self.assertRaisesRegex(github.GitHubError, said):
                self.into(github, c, self.wait(2))
        c, calls = self.gh(rows=[{"state": "closed", "merged_at": "2026-01-01T00:00:00Z"}])
        self.assertTrue(self.into(github, c)["already"])

    def test_the_targets_of_merged_work(self):
        c = mock.Mock()
        c._req.return_value = [{"target_branch": "dev"}, {"target_branch": "main"}, {}]
        self.assertEqual(gitlab.merged_targets(c, "acme/shop", ["acme/shop"]), ["dev", "main"])
        self.assertEqual(c._req.call_args[0][2]["state"], "merged")
        c._req.return_value = [{"merged_at": "2026-01-01T00:00:00Z", "base": {"ref": "dev"}}, {"merged_at": None, "base": {"ref": "main"}}]
        self.assertEqual(github.merged_targets(c, "acme/shop", ["acme/shop"]), ["dev"])


if __name__ == "__main__":
    unittest.main()
