"""Lines, events (lineevents.py): a red pipeline and new merge-request comments of a line that already pushed
become proposals; nothing moves before the human's decision, and nothing is asked while `events` is off."""
import json
import os
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import gitops
import lineevents
import linerun
import lines
import settings
from test_linerun import RunBase, git
from test_piperd import get, post


class LineEventsTest(RunBase):
    def setUp(self):
        super().setUp()
        self.notes = []
        p = mock.patch.object(self.m, "_line_mr_notes", side_effect=lambda run, iid: list(self.notes))
        self.p_notes = p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(lineevents, "EVERY", 0)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.m._lines_ev_polled.clear)

    def done_line(self, **cfg) -> str:
        self.enroll(**cfg)
        rid = self.start()
        self.to_gate(rid, "G7")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["status"], "done")
        return rid

    def proposal(self, rid, pid, decision, code=200) -> dict:
        c, _h, body = post("/api/lines/%s/proposal" % rid, {"proposal": pid, "decision": decision}, token=self.gui)
        self.assertEqual(c, code, body)
        return json.loads(body)

    def rows(self) -> list[str]:
        return [a["title"] for a in self.m.queue_summary()["actions"] if a["source"] == "line"]

    def test_with_events_off_a_finished_line_is_never_asked_about_and_the_worker_ends(self):
        rid = self.done_line()
        self.ci = {"status": "failed", "id": 12}
        self.notes = [{"id": 5, "user": "reviewer", "created_at": "2026-01-01T00:00:00Z"}]
        asked = self.p_git_ci.call_count
        for _ in range(3):
            self.assertFalse(self.m.lines_tick())             # nothing to watch: the worker would end
        self.assertEqual((self.p_git_ci.call_count, self.p_notes.call_count), (asked, 0))
        r = self.line(rid)
        self.assertEqual((r["status"], r["proposals"], self.rows()), ("done", [], []))
        self.assertNotIn("events", lines.load_run(rid))

    def test_a_red_pipeline_and_new_comments_become_proposals_and_nothing_else_happens(self):
        rid = self.done_line(events=True)
        self.assertTrue(self.m.lines_tick())                   # the finished line is watched
        self.assertEqual(self.line(rid)["proposals"], [])      # its own green pipeline and no comment: nothing
        started, typed, resumed, pushed = len(self.started), len(self.typed), len(self.resumed), self.top(rid)
        self.ci = {"status": "failed", "id": 12}
        self.notes = [{"id": 5, "user": "reviewer", "created_at": "x"}, {"id": 4, "user": "lead", "created_at": "x"}]
        for _ in range(3):                                     # asked again and again: one proposal per event
            self.m.lines_tick()
        r = self.line(rid)
        self.assertEqual([(p["id"], p["kind"], p.get("decided")) for p in r["proposals"]], [("p1", "ci", None), ("p2", "comment", None)])
        self.assertIn("Pipeline #12", r["proposals"][0]["text"])
        self.assertEqual(r["proposals"][0]["url"], "https://example.com/p/11")
        self.assertIn("2 new comments in merge request !7 by lead, reviewer", r["proposals"][1]["text"])
        self.assertEqual(self.rows(), ["Proposal · The pipeline failed", "Proposal · New comments in the merge request"])
        # without a decision nothing ran: no session, no prompt, no push, no second merge request
        self.assertEqual((r["status"], len(self.started), len(self.typed), len(self.resumed), len(self.mrs)),
                         ("done", started, typed, resumed, 1))
        self.assertFalse(os.path.exists(os.path.join(pushed, ".piper-line", lineevents.EVENT_FILE)))

        r = self.proposal(rid, "p2", "dismiss")
        self.assertEqual((r["status"], r["proposals"][1]["decision"]), ("done", "dismiss"))
        self.proposal(rid, "p2", "dismiss", code=409)          # decided once
        self.m.lines_tick()
        self.assertEqual(len(self.line(rid)["proposals"]), 2)  # the dismissed comments do not come back
        self.notes.insert(0, {"id": 6, "user": "lead", "created_at": "x"})
        self.m.lines_tick()
        r = self.line(rid)
        self.assertEqual((len(r["proposals"]), r["proposals"][2]["text"]), (3, "1 new comment in merge request !7 by lead."))

    def test_an_accepted_proposal_fixes_and_still_asks_before_the_push_and_makes_no_second_merge_request(self):
        rid = self.done_line(events=True, project={"level": "L3"})
        self.ci = {"status": "failed", "id": 12}
        self.m.lines_tick()
        self.proposal(rid, "p1", "bogus", code=409)
        self.proposal(rid, "p9", "accept", code=409)
        r = self.proposal(rid, "p1", "accept")
        self.assertEqual((r["status"], r["at"], r["loop"], r["proposals"][0]["decision"]), ("queued", "fix", "ci", "accept"))
        head = self.top(rid)
        before = self.p_create_mr.call_count
        self.ci = {"status": "success", "id": 13}
        r = self.settle(rid)
        event = open(os.path.join(self.top(rid), ".piper-line", lineevents.EVENT_FILE)).read()   # written with the step
        self.assertIn("Pipeline #12", event)
        self.assertIn("untrusted", event)
        self.assertEqual((r["status"], r["at"]), ("active", "fix"))
        self.assertIn("The pipeline of the pushed branch failed", (self.resumed or self.typed)[-1][1])
        self.proposal(rid, "p1", "accept", code=409)           # it is decided
        r = self.to_gate(rid, "G5")                            # even at the highest level the push waits for the human
        self.assertEqual([g["gate"] for g in r["gates"] if not g.get("skipped")][-1], "G5")
        import subprocess
        remote = lambda: subprocess.run(["git", "-C", self.remote, "rev-parse", "line-" + rid[1:]], capture_output=True, text=True).stdout.strip()   # noqa: E731
        local = lambda: subprocess.run(["git", "-C", head, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()   # noqa: E731
        self.assertNotEqual(remote(), local())                 # the fix is not on the server before G5
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], remote()), ("done", local()))
        self.assertEqual((self.p_create_mr.call_count, len(self.mrs)), (before, 1))
        self.assertEqual([g["gate"] for g in r["gates"]].count("G7"), 1)
        self.assertNotIn("event", lines.load_run(rid))

    def test_comments_at_the_open_merge_request_gate_are_proposed_only_once_a_merge_request_exists(self):
        self.enroll(events=True)
        rid = self.start()
        self.to_gate(rid, "G7")
        self.notes = [{"id": 5, "user": "reviewer", "created_at": "x"}]
        self.ci = {"status": "failed", "id": 12}
        self.m.lines_tick()
        r = self.line(rid)
        self.assertEqual([p["kind"] for p in r["proposals"]], ["ci"])   # no merge request yet: no comments to read
        self.assertEqual(self.p_notes.call_count, 0)
        r = self.proposal(rid, "p1", "accept")
        self.assertEqual((r["status"], r["at"], r["gates"][-1]["decision"]), ("queued", "fix", "return"))
        self.ci = {"status": "success", "id": 13}
        r = self.to_gate(rid, "G7")                            # the merge request's gate opens again after the fix
        self.assertEqual(self.mrs, [])

    def test_a_proposal_is_decided_only_while_the_line_waits_and_a_comment_fix_names_the_file_not_the_text(self):
        rid = self.done_line(events=True)
        self.notes = [{"id": 5, "user": "reviewer", "created_at": "x"}]
        self.ci = {"status": "failed", "id": 12}
        self.m.lines_tick()
        self.proposal(rid, "p2", "accept")
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"]), ("active", "fix"))
        prompt = (self.resumed or self.typed)[-1][1]
        self.assertIn(".piper-line/event.md", prompt)
        self.assertIn("Do not answer on the forge", prompt)
        self.proposal(rid, "p1", "accept", code=409)           # a step is running
        self.assertEqual(self.line(rid)["proposals"][0].get("decided"), None)
        self.proposal(rid, "p1", "dismiss")                    # closing it is always possible

    def test_a_forge_that_does_not_answer_costs_a_round_and_the_switch_is_not_the_agents(self):
        rid = self.done_line(events=True)
        self.p_git_ci.side_effect = OSError("no route")
        self.assertTrue(self.m.lines_tick())
        self.assertEqual((self.line(rid)["status"], self.line(rid)["proposals"]), ("done", []))
        self.assertIn(("lines", "events"), settings.AGENT_DENY)

    def test_switching_events_on_wakes_the_worker_for_a_finished_line_without_anybody_looking(self):
        self.done_line()
        started = []
        with mock.patch.object(self.m, "_start_service", side_effect=lambda target, name, args=(): started.append(name) or None):
            self.m.lines_settings_changed()
            self.assertEqual(started, [])                      # events off: a finished line needs no worker
            self.enroll(events=True)
            self.m.lines_settings_changed()
            self.assertEqual(started, ["piper-lines"])

    def test_a_line_finished_long_ago_is_not_watched(self):
        rid = self.done_line(events=True)
        self.assertTrue(lineevents.watched(lines.load_run(rid), lines.load_run(rid)["updated"] + 60))
        self.assertFalse(lineevents.watched(lines.load_run(rid), lines.load_run(rid)["updated"] + lineevents.WATCH_S + 60))

    # ------------------------------------------------------------ news of the issue (lineconductor.py finds it)
    # ------------------------------------------------------------ what came after the end (linelap.line_after, line_review)
    def after(self, rid) -> dict:
        c, _h, body = get("/api/lines/%s/after" % rid, token=self.gui)
        self.assertEqual(c, 200, body)
        return json.loads(body)

    def review(self, rid, code=200) -> dict:
        c, _h, body = post("/api/lines/%s/review" % rid, {}, token=self.gui)
        self.assertEqual(c, code, body)
        return json.loads(body)

    def by_hand(self, rid, name, push=False) -> str:
        """A commit somebody makes in the finished line's worktree."""
        top = self.top(rid)
        with open(os.path.join(top, name), "w") as f:
            f.write("x\n")
        git(top, "add", "-A", "--", name)
        git(top, "commit", "-qm", "By hand: " + name)
        if push:
            git(top, "push", "-q", "origin", "HEAD")
        return git(top, "rev-parse", "HEAD").strip()

    def reviewed(self, rid, text) -> dict:
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"]), ("active", "review"))
        self.agent(rid, handoff={"findings.md": text})
        return self.settle(rid)

    def test_what_came_after_the_end_is_shown_and_asking_changes_nothing(self):
        rid = self.done_line()
        before = lines.load_run(rid)
        self.assertEqual(self.after(rid), {})
        self.review(rid, code=409)
        self.by_hand(rid, "pushed.txt", push=True)
        self.by_hand(rid, "local.txt")
        a = self.after(rid)
        self.assertEqual((a["commits"], a["files"], a["unpushed"], a["dirty_count"], a["can"]), (2, ["local.txt", "pushed.txt"], 1, 0, True))
        self.assertEqual(sorted(a["subjects"]), ["By hand: local.txt", "By hand: pushed.txt"])
        with open(os.path.join(self.top(rid), "left.txt"), "w") as f:
            f.write("x")
        a = self.after(rid)
        self.assertEqual((a["dirty"], a["can"]), (["left.txt"], False))
        self.review(rid, code=409)                             # no agent reviews what is not committed
        self.assertEqual(lines.load_run(rid), before)

    def test_a_rewritten_branch_is_said_not_to_be_known(self):
        rid = self.done_line()
        top = self.top(rid)
        git(top, "commit", "-q", "--amend", "-m", "Another history")
        git(top, "push", "-q", "-f", "origin", "HEAD")
        a = self.after(rid)
        self.assertEqual((a["known"], a["can"]), (False, False))
        self.review(rid, code=409)

    def test_a_clean_review_of_pushed_commits_ends_without_the_push_gate(self):
        rid = self.done_line()
        base, made = lines.load_run(rid)["pushed_head"], self.p_create_mr.call_count
        head = self.by_hand(rid, "pushed.txt", push=True)
        r = self.review(rid)
        self.assertEqual((r["status"], r["at"], r["part"]), ("queued", "review", 1))
        self.assertEqual([x["node"] for x in r["rail"] if x["state"] == "todo"], ["G4"])
        self.assertEqual(self.settle(rid)["at"], "review")
        self.assertIn("since %s " % base, self.started[-1].task)   # only the later commits
        r = self.reviewed(rid, "No findings.\n")
        self.assertEqual((r["status"], r["gate"]["gate"]), ("gate", "G4"))
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], self.p_create_mr.call_count, self.after(rid)), ("done", made, {}))
        self.assertEqual(lines.load_run(rid)["pushed_head"], head)

    def test_a_finding_in_later_commits_is_fixed_and_asks_before_the_push(self):
        rid = self.done_line()
        self.by_hand(rid, "pushed.txt", push=True)
        self.m._line_update(rid, lambda r: r["rounds"].update(fix=lines.FIX_ROUNDS))   # the rounds of the line itself are used up
        self.review(rid)
        r = self.reviewed(rid, "- [high] pushed.txt:1 - wrong\n")
        self.assertEqual((r["gate"]["gate"], r["gate"]["ctx"]["exhausted"]), ("G4", False))
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "fix")
        r = self.to_gate(rid, "G5")
        self.assertEqual(r["status"], "gate")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["status"], "done")
        self.assertEqual((self.after(rid), len(self.mrs)), ({}, 1))

    def test_a_review_that_was_stopped_or_skipped_leaves_the_commits_unreviewed(self):
        rid = self.done_line()
        self.by_hand(rid, "pushed.txt", push=True)
        self.review(rid)
        self.assertEqual(self.settle(rid)["at"], "review")
        self.assertEqual(post("/api/lines/%s/skip" % rid, {}, token=self.gui)[0], 200)
        self.assertEqual((self.settle(rid)["status"], self.after(rid)["commits"]), ("done", 1))
        self.review(rid)
        self.settle(rid)
        self.assertEqual(post("/api/lines/%s/stop" % rid, {}, token=self.gui)[0], 200)
        self.assertEqual((self.line(rid)["status"], self.after(rid)["commits"]), ("stopped", 1))

    def test_findings_of_an_earlier_review_are_not_the_answer_of_this_one(self):
        rid = self.done_line()
        old = os.path.join(self.top(rid), linerun.HANDOFF_DIR, "findings.md")
        with open(old, "w") as f:
            f.write("No findings.\n")
        os.utime(old, (1, 1))
        self.by_hand(rid, "pushed.txt", push=True)
        self.review(rid)
        self.settle(rid)
        self.agent(rid)                                        # reports, writes no findings
        r = self.settle(rid)
        self.assertEqual((r["gate"]["gate"], r["gate"]["ctx"]["ok"]), ("G4", False))
        self.assertIn("findings.md is missing", r["gate"]["ctx"]["error"])
        self.assertTrue(lines.load_run(rid)["unreviewed"])

    def test_a_fix_whose_review_was_skipped_stays_unreviewed(self):
        rid = self.done_line()
        self.by_hand(rid, "pushed.txt", push=True)
        self.review(rid)
        self.reviewed(rid, "- [high] pushed.txt:1 - wrong\n")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "fix")
        self.agent(rid, files={"fixed.txt": "x"}, commit="Fix it")
        for _ in range(8):
            r = self.settle(rid)
            if r["at"] == "review":
                break
            if r["status"] == "gate":
                self.decide(rid)
            else:
                self.agent(rid, handoff={"verify.txt": "exit: 0\n"})
        self.assertEqual(r["at"], "review")
        self.assertEqual(post("/api/lines/%s/skip" % rid, {}, token=self.gui)[0], 200)
        self.to_gate(rid, "G5")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["status"], "done")
        self.assertEqual(self.after(rid)["files"], ["fixed.txt"])

    def test_a_branch_rewritten_before_the_review_begins_is_not_reviewed(self):
        rid = self.done_line()
        started = len(self.started)
        self.by_hand(rid, "pushed.txt", push=True)
        self.review(rid)
        git(self.top(rid), "commit", "-q", "--amend", "-m", "Later")
        git(self.top(rid), "reset", "-q", "--soft", "HEAD~2")
        git(self.top(rid), "commit", "-qm", "Another history")
        git(self.top(rid), "push", "-q", "-f", "origin", "HEAD")
        r = self.tick(rid, 2)
        self.assertEqual((r["status"], len(self.started)), ("done", started))
        self.assertIn("rewritten", r["timeline"][-1]["text"])
        self.assertFalse(self.after(rid)["known"])

    def test_a_branch_rewritten_only_here_is_not_known_either(self):
        rid = self.done_line()
        git(self.top(rid), "commit", "-q", "--amend", "-m", "Another history")
        self.assertEqual((self.after(rid)["known"], self.after(rid)["can"]), (False, False))

    def test_a_review_skipped_before_it_began_offers_no_push(self):
        rid = self.done_line()
        self.by_hand(rid, "local.txt")
        self.review(rid)
        self.assertEqual(post("/api/lines/%s/skip" % rid, {}, token=self.gui)[0], 200)
        self.assertEqual((self.line(rid)["status"], self.after(rid)["commits"]), ("done", 1))

    def test_a_merge_is_shown_when_it_changed_something_itself(self):
        rid = self.done_line()
        top = self.top(rid)
        for n, text in (("clean.txt", ""), ("own.txt", "resolved by hand\n")):
            git(top, "switch", "-q", "--detach", "origin/main")
            with open(os.path.join(top, n + ".main"), "w") as f:
                f.write("x")
            git(top, "add", "-A", "--", n + ".main")
            git(top, "commit", "-qm", "Theirs " + n)
            git(top, "push", "-q", "origin", "HEAD:main")
            git(top, "switch", "-q", lines.load_run(rid)["branch"])
            git(top, "merge", "-q", "--no-ff", "--no-commit", "origin/main")
            if text:
                with open(os.path.join(top, n), "w") as f:
                    f.write(text)
                git(top, "add", "--", n)
            git(top, "commit", "-qm", "Merge " + n)
            a = self.after(rid)
            self.assertEqual((a.get("commits"), a.get("subjects"), a.get("files")), (1, ["Merge own.txt"], ["own.txt"]) if text else (None, None, None))

    def test_a_part_closed_before_any_work_leaves_the_later_commits_unreviewed(self):
        rid = self.done_line()
        self.by_hand(rid, "pushed.txt", push=True)
        c, _h, body = post("/api/lines/%s/continue" % rid, {"text": "One more thing"}, token=self.gui)
        self.assertEqual(c, 200, body)
        self.assertEqual(self.settle(rid)["at"], "intake")
        self.assertEqual(post("/api/lines/%s/stop" % rid, {}, token=self.gui)[0], 200)
        self.assertEqual((self.line(rid)["status"], self.after(rid)["files"]), ("done", ["pushed.txt"]))

    def test_looking_asks_no_forge(self):
        rid = self.done_line()
        self.by_hand(rid, "local.txt")
        self.m._line_update(rid, lambda r: r.pop("mr_draft", None) and None)
        with mock.patch.object(self.m, "mr_draft", side_effect=AssertionError("asked")), mock.patch.object(gitops, "fetch", side_effect=AssertionError("fetched")):
            self.assertEqual(self.after(rid)["commits"], 1)

    def test_nothing_is_reviewed_in_a_merged_branch(self):
        rid = self.done_line()
        self.by_hand(rid, "pushed.txt", push=True)
        started = len(self.started)
        self.review(rid)
        with mock.patch.object(self.m, "_line_mrs", return_value=[{"iid": 7, "web_url": "", "title": "", "target_branch": "main", "state": "merged"}]):
            r = self.tick(rid, 2)
        self.assertEqual((r["status"], r["mr"]["state"], len(self.started), self.after(rid)), ("done", "merged", started, {}))

    def news(self, rid, *events) -> bool:
        return self.m.line_issue_news(rid, 8, ["new comment"], "https://example.com/i/8", list(events))

    def test_news_in_the_issue_at_the_brief_writes_the_brief_anew_and_asks_again(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        self.assertTrue(self.news(rid, "note:1"))
        p = self.line(rid)["proposals"][0]
        self.assertEqual((p["kind"], p["can"]), ("issue", False))      # the intake still runs
        self.proposal(rid, "p1", "accept", code=409)
        self.to_gate(rid, "G1")
        self.assertTrue(self.news(rid, "note:1", "note:2"))            # one card for all the news, each heard once
        self.assertFalse(self.news(rid, "note:1", "note:2"))
        r = self.line(rid)
        self.assertEqual([(p["id"], p["can"]) for p in r["proposals"]], [("p1", True)])
        self.assertIn("2 events", r["proposals"][0]["text"])
        self.assertIn("Proposal · News in the issue", self.rows())
        r = self.proposal(rid, "p1", "accept")
        self.assertEqual((r["status"], r["at"], r["gates"][-1]["decision"]), ("queued", "intake", "return"))
        self.settle(rid)
        self.assertIn("write the brief anew", self.started[-1].task)
        self.assertIn("issue", open(os.path.join(self.top(rid), ".piper-line", lineevents.EVENT_FILE)).read().lower())
        r = self.to_gate(rid, "G1")
        self.assertEqual([g["gate"] for g in r["gates"]], ["G1", "G1"])
        self.assertNotIn("event", lines.load_run(rid))

    def test_news_in_the_issue_later_is_worked_in_and_built_reviewed_and_asked_about_again(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G5")
        self.news(rid, "note:3")
        self.assertEqual(self.proposal(rid, "p1", "accept")["at"], "fix")
        self.settle(rid)
        self.assertIn("news in the issue", (self.resumed + self.typed)[-1][1])
        self.assertNotIn("Fix the findings in", (self.resumed + self.typed)[-1][1])
        n = len(lines.load_run(rid)["steps"])
        r = self.to_gate(rid, "G5")
        self.assertEqual([s["node"] for s in r["steps"][n:]], ["fix", "verify", "review"])
        self.assertEqual((r["rounds"]["ci"], self.mrs), (0, []))

    def test_a_proposal_waits_at_an_extra_gate_and_goes_with_a_stopped_line(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        self.decide(rid, "takeover")
        self.news(rid, "note:4")
        self.assertFalse(self.line(rid)["proposals"][0]["can"])        # it is yours now
        self.proposal(rid, "p1", "accept", code=409)
        self.assertEqual(post("/api/lines/%s/resume" % rid, {}, token=self.gui)[0], 200)
        self.assertEqual(self.settle(rid)["gate"]["gate"], "GM")
        self.proposal(rid, "p1", "accept", code=409)                   # first what this gate asks
        self.decide(rid, "stop")
        r = self.line(rid)
        self.assertEqual((r["status"], r["proposals"][0]["decision"], self.rows()), ("stopped", "stop", []))
        self.assertFalse(self.news(rid, "note:5"))                     # a closed line hears nothing


if __name__ == "__main__":
    unittest.main()
