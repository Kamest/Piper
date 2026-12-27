"""Lines, the project conductor (lineconductor.py): what the inbox poll finds new in an issue of an enrolled project
becomes a proposal to start a line; nothing starts without the human, the inbox automation does not analyse the
same issue a second time, and with the switch off everything is as before. And the levels: switching one changes
only the gates that can be skipped."""
import json
import os
import shutil
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import gitlab
import inbox
import lineconductor
import lines
import piperd
import projects
import settings
import test_inbox as TI
import test_linerun as TR
from test_piperd import get, post

KEY = "condapp"


class LineConductorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _env.manager(cls, pty=True)
        cls.saved_manager = getattr(piperd, "MANAGER", None)
        piperd.MANAGER = cls.m
        cls.addClassCleanup(setattr, piperd, "MANAGER", cls.saved_manager)
        cls.gui = common.own_token("gui")
        cls.app = TI.checkout(KEY, "grp/app")
        _env.register(KEY, cls.app, gitlab=["grp/app"])
        projects._DISCOVERED["at"] = 0.0

    def setUp(self):
        gitlab._ME.clear()
        for f in (inbox.INBOX_FILE, inbox.RULES_FILE):
            try:
                os.unlink(f)
            except FileNotFoundError:
                pass
        shutil.rmtree(lines.DIR, ignore_errors=True)
        self.addCleanup(shutil.rmtree, lines.DIR, True)
        self.m._inbox_init()
        self.gl = TI.FakeGitLab()
        self.m.gitlab_opener = self.gl
        self.addCleanup(setattr, self.m, "gitlab_opener", None)
        for p in (mock.patch.object(gitlab, "token", return_value="tok"),
                  mock.patch.object(self.m, "_start", lambda s: None)):   # no sandbox: a session stays "preflight"
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.hide_sessions)

    def hide_sessions(self):
        for s in list(self.m.sessions.values()):
            s.state, s.hidden = "exited", True
            s.save()

    def enroll(self, project=None, **cfg):
        _env.set_modules(self, lines=True)
        os.makedirs(lines.DIR, exist_ok=True)
        common.write_json(lines.CONFIG_FILE, dict({"projects": [KEY], "project": {KEY: project or {}}}, **cfg))
        self.m.lines_settings_changed()   # what a save in Settings > Lines does

    def rule(self, on=("mentioned", "new_note", "assigned")):
        self.m.inbox_rules([{"id": "r", "gl": "*", "on": list(on), "enabled": True}])
        self.m._ib_rules[0]["since"] -= 100   # the fake's events are "now": after the rule's `since`

    def poll(self):
        self.m._inbox_poll()

    def auto(self) -> list:
        return sorted(s.issue["key"] for s in self.m.sessions.values() if s.origin == "inbox" and not s.hidden)

    def proposals(self) -> list[dict]:
        code, _h, body = get("/api/lines", token=self.gui)
        self.assertEqual(code, 200, body)
        return json.loads(body)["conductor"]

    def decide(self, pid, decision, code=200) -> dict:
        c, _h, body = post("/api/lines/conductor", {"proposal": pid, "decision": decision}, token=self.gui)
        self.assertEqual(c, code, body)
        return json.loads(body)

    def rows(self) -> list[str]:
        return [a["title"] for a in self.m.queue_summary()["actions"] if a["source"] == "line"]

    def test_with_the_conductor_off_the_inbox_automation_works_as_before_and_nothing_is_written(self):
        self.enroll()
        self.rule()
        self.gl.todo("grp/app", "issue", 7, "mentioned")
        self.poll()                                            # the baseline
        self.gl.todo("grp/app", "issue", 8, "mentioned")
        with mock.patch.object(self.m, "_gl_projects", side_effect=self.m._gl_projects) as scope:
            self.m._lines_conduct([("grp/app#issue#8", {"id": 1})])
            self.assertEqual(scope.call_count, 0)              # off: it does not even look
        self.poll()
        self.assertEqual(self.auto(), ["grp/app#issue#8"])     # "analyze only", as without Lines
        self.assertFalse(os.path.exists(lineconductor.FILE))
        self.assertEqual((self.proposals(), self.rows(), lines.load_runs()), ([], [], []))

    def test_what_is_older_than_the_conductor_listens_stays_with_the_inbox_automation(self):
        self.enroll(conductor=True)
        self.rule()
        self.gl.todo("grp/app", "issue", 7, "mentioned")
        self.poll()                                            # the baseline
        st = lineconductor.load()
        st["since"] += 100                                     # the next event is older than what the conductor hears
        lineconductor.save(st)
        self.gl.todo("grp/app", "issue", 8, "mentioned")
        self.poll()
        self.assertEqual(self.proposals(), [])
        self.assertEqual(self.auto(), ["grp/app#issue#8"])     # not swallowed: "analyze only", as without the conductor

    def test_news_in_an_issue_of_an_enrolled_project_become_one_proposal_and_no_second_analysis(self):
        self.enroll(conductor=True)
        self.rule()
        self.gl.todo("grp/app", "issue", 7, "mentioned")
        self.poll()                                            # the baseline: what was there before proposes nothing
        self.poll()
        self.assertEqual((self.proposals(), self.auto()), ([], []))
        self.gl.todo("grp/app", "issue", 8, "assigned", title="Export of orders password=hunter2")
        self.gl.todo("grp/app", "mr", 3, "mentioned")          # a merge request stays the inbox automation's
        self.gl.todo("grp/none", "issue", 4, "mentioned")      # not a project of Lines (and not mapped at all)
        self.poll()
        ps = self.proposals()
        self.assertEqual([(p["id"], p["project"], p["key"], p["iid"], p["why"], p["shadow"]) for p in ps],
                         [("c1", KEY, "grp/app#issue#8", 8, ["assigned"], False)])
        self.assertNotIn("hunter2", json.dumps(ps))            # the title is scrubbed like any forge text
        self.assertEqual(self.rows(), ["Proposal · Start a line"])
        self.assertEqual(self.m.lines_summary()["waiting"], 1)
        self.assertEqual(self.auto(), ["grp/app#mr#3"])        # the issue got no "analyze only": step 1 is the analysis
        self.assertEqual(lines.load_runs(), [])                # and nothing was started
        self.gl.note("grp/app", "issue", 8)
        self.poll()
        self.poll()
        ps = self.proposals()
        self.assertEqual([(p["id"], p["why"]) for p in ps], [("c1", ["assigned", "new comment"])])   # one card per issue
        self.assertEqual(self.auto(), ["grp/app#mr#3"])
        ev = [e for e in common.audit_tail(300) if e.get("event") == "line-conductor-proposal"]
        self.assertEqual((ev[0]["proposal"], ev[0]["key"], ev[0]["shadow"]), ("c1", "grp/app#issue#8", False))   # newest first

    def test_switched_off_again_it_hides_its_proposals_and_the_automation_does_not_catch_up_on_them(self):
        self.enroll(conductor=True)
        self.rule()
        self.poll()
        self.gl.todo("grp/app", "issue", 8, "assigned")
        self.poll()
        self.assertEqual([p["id"] for p in self.proposals()], ["c1"])
        self.enroll(conductor=False)
        self.assertEqual((self.proposals(), self.rows(), self.m.lines_summary()["waiting"]), ([], [], 0))
        self.assertIn(b"conductor is switched off", post("/api/lines/conductor", {"proposal": "c1", "decision": "accept"}, token=self.gui)[2])
        self.decide("c1", "accept", code=409)
        self.poll()
        self.assertEqual((self.auto(), lines.load_runs()), ([], []))   # the event it answered stays answered
        self.gl.todo("grp/app", "issue", 9, "assigned")
        self.poll()
        self.assertEqual(self.auto(), ["grp/app#issue#9"])     # and what comes now is the automation's again
        self.enroll(conductor=True)                            # on again: it listens from now
        self.gl.todo("grp/app", "issue", 10, "assigned")
        self.poll()
        self.assertEqual(sorted(p["key"] for p in self.proposals()), ["grp/app#issue#10", "grp/app#issue#8"])

    def test_accepting_starts_the_line_from_the_issue_once_and_an_open_line_gets_the_news_itself(self):
        self.enroll(conductor=True)
        self.poll()
        self.gl.todo("grp/app", "issue", 8, "assigned", title="Export of orders")
        self.gl.todo("grp/app", "issue", 9, "mentioned", title="Second")
        self.poll()
        self.assertEqual([p["id"] for p in self.proposals()], ["c1", "c2"])
        self.decide("c1", "nope", code=409)
        self.decide("c9", "accept", code=409)
        out = self.decide("c1", "accept")
        run = lines.load_run(out["line"])
        self.assertEqual((run["status"], run["source"]["issue"]["key"], run["title"]), ("queued", "grp/app#issue#8", "Export of orders"))
        self.assertEqual([s for s in self.m.sessions.values() if s.origin == "line"], [])   # the worker starts step 1, not the request
        self.decide("c1", "accept", code=409)                  # decided once: no second line
        self.assertEqual((len(lines.load_runs()), [p["id"] for p in self.proposals()]), (1, ["c2"]))

        self.gl.note("grp/app", "issue", 8)
        self.poll()
        self.assertEqual([p["id"] for p in self.proposals()], ["c2"])   # no second line: the open one is asked about it
        news = [p for p in lines.load_run(run["id"])["proposals"] if p["kind"] == "issue"]
        self.assertEqual([("new comment" in p["text"], len(p["event"])) for p in news], [(True, 1)])
        self.poll()
        self.assertEqual(len(lines.load_run(run["id"])["proposals"]), 1)
        self.assertEqual(self.auto(), [])

        self.m.line_start(KEY, issue={"key": "grp/app#issue#9", "iid": 9})    # the human was faster, from the inbox
        code, _h, body = post("/api/lines/conductor", {"proposal": "c2", "decision": "accept"}, token=self.gui)
        self.assertEqual((code, b"already has an open line" in body, len(lines.load_runs())), (409, True, 2), body)
        self.assertEqual(self.decide("c2", "dismiss")["line"], None)
        self.assertEqual((self.proposals(), self.rows()), ([], ["Proposal · News in the issue"]))

        self.m.line_stop(run["id"])
        self.gl.note("grp/app", "issue", 8)
        self.poll()
        self.assertEqual([(p["id"], p["key"]) for p in self.proposals()], [("c3", "grp/app#issue#8")])   # the line is over
        ev = [(e["proposal"], e["decision"]) for e in common.audit_tail(300) if e.get("event") == "line-conductor-decided"]
        self.assertEqual(ev[:2], [("c2", "dismiss"), ("c1", "accept")])   # newest first; a refused decision leaves no record

    def test_a_shadow_project_is_only_told_and_keeps_its_inbox_automation(self):
        self.enroll(conductor=True, project={"shadow": True})
        self.rule()
        self.poll()
        self.gl.todo("grp/app", "issue", 8, "mentioned")
        self.poll()
        self.assertEqual([(p["id"], p["shadow"]) for p in self.proposals()], [("c1", True)])
        self.assertEqual(self.auto(), ["grp/app#issue#8"])
        out = self.decide("c1", "accept")
        self.assertEqual(lines.load_run(out["line"])["status"], "shadow")
        self.assertEqual([s for s in self.m.sessions.values() if s.origin == "line"], [])

    def test_news_of_a_shadow_projects_open_line_stays_with_the_automation(self):
        self.enroll(conductor=True)
        self.rule()
        self.poll()
        with mock.patch.object(lineconductor, "open_line", return_value={"id": "l0"}), \
                mock.patch.object(self.m, "line_issue_news") as news:
            self.gl.todo("grp/app", "issue", 8, "mentioned")
            self.enroll(conductor=True, project={"shadow": True})
            self.poll()
            self.assertEqual((news.call_count, self.auto()), (0, ["grp/app#issue#8"]))   # one of the two, never both
            self.assertNotIn("grp/app#issue#8", json.dumps(self.proposals()))
        self.assertFalse(any(e.startswith("todo:") for e in lineconductor.load()["seen"]))   # not swallowed

    def test_a_failing_conductor_never_breaks_the_inbox_poll_and_the_switch_is_the_humans(self):
        self.assertIn(("lines", "conductor"), settings.AGENT_DENY)
        self.enroll(conductor=True)
        self.poll()
        self.gl.todo("grp/app", "issue", 8, "assigned")
        with mock.patch.object(lineconductor, "load", side_effect=RuntimeError("boom")):
            self.poll()
        self.assertIn("grp/app#issue#8", {v["key"] for v in self.m.inbox()["items"]})

    def test_a_proposal_that_could_not_be_stored_leaves_the_event_unanswered(self):
        self.enroll(conductor=True)
        self.poll()
        self.gl.todo("grp/app", "issue", 8, "assigned")
        with mock.patch.object(lineconductor, "save", side_effect=OSError("disk full")):
            self.poll()
        self.assertFalse(any(e.startswith("todo:") for e in self.m._ib_state["items"]["grp/app#issue#8"].get("handled") or []))
        self.poll()
        self.assertEqual([p["key"] for p in self.proposals()], ["grp/app#issue#8"])   # the next poll proposes it


class LineLevelTest(TR.RunBase):
    """R: switching the level changes only the gates that can be skipped - on a line that is already running."""

    def level(self, level):
        common.write_json(lines.CONFIG_FILE, {"projects": [TR.KEY], "project": {TR.KEY: {"level": level}}})

    def asked(self, rid) -> list:
        return [g["gate"] for g in lines.load_run(rid)["gates"] if not g.get("skipped")]

    def test_a_level_switched_in_the_middle_of_a_line_changes_only_the_gates_that_can_be_skipped(self):
        self.enroll()
        self.level("L1")
        rid = self.start()
        with mock.patch.object(self.m, "_line_do_verify", return_value={"ok": True, "host_verified": True, "what": "isolated build", "exit": 0}):
            self.to_gate(rid, "G2")                            # L1 asks at every gate
            self.assertEqual(self.asked(rid), ["G1", "G2"])
            self.level("L3")
            r = self.to_gate(rid, "G5")                        # G3 and G4 pass by themselves, the push still asks
            self.assertEqual(self.asked(rid), ["G1", "G2", "G5"])
            self.assertEqual([g["gate"] for g in lines.load_run(rid)["gates"] if g.get("skipped")], ["G3", "G4"])
            self.assertEqual(r["gate"]["gate"], "G5")
            self.level("L2")
            r = self.to_gate(rid, "G7")
            self.assertEqual(self.mrs, [])                     # no merge request without G7, at any level
            self.level("L3")
            self.decide(rid)
            r = self.settle(rid)
        self.assertEqual((r["status"], self.asked(rid)), ("done", ["G1", "G2", "G5", "G7"]))


if __name__ == "__main__":
    unittest.main()
