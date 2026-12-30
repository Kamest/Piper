"""Lines, the runner (linerun.py): a line from its task to the merge request with a fake agent over a
real repository - its sessions, gates, evidence, the push and the merge request behind G5 and G7, and
what happens when a step breaks, the module goes off or the human starts a session at the limit."""
import json
import os
import subprocess
import threading
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import features
import gitops
import linerun
import lines
import piperd
import sessions
from test_lines import thread_names
from test_piperd import get, post

KEY = "team-x/linerun"


def git(cwd, *args) -> str:
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


class RunBase(unittest.TestCase):
    """A Manager without services: the test calls lines_tick() itself. Sessions are real Session records
    without a process; `agent()` does in the worktree what a step's agent would and reports."""

    @classmethod
    def setUpClass(cls):
        cls.m = _env.manager(cls)
        cls.saved_manager = getattr(piperd, "MANAGER", None)
        piperd.MANAGER = cls.m
        cls.addClassCleanup(setattr, piperd, "MANAGER", cls.saved_manager)
        cls.gui = common.own_token("gui")

    def setUp(self):
        import shutil
        self.root = _env.make_project("linerun", {"README.md": "x\n"})
        self.addCleanup(shutil.rmtree, self.root, True)
        self.remote = self.root + "-origin.git"
        self.addCleanup(shutil.rmtree, self.remote, True)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.remote], check=True)
        git(self.root, "remote", "add", "origin", self.remote)
        git(self.root, "push", "-q", "-u", "origin", "main")
        _env.register(KEY, self.root)
        self.assertEqual(self.m.repo_top(self.root, record="start"), self.root)
        shutil.rmtree(lines.DIR, ignore_errors=True)
        self.addCleanup(shutil.rmtree, lines.DIR, True)
        self.addCleanup(self.m.sessions.clear)
        self.started, self.typed, self.resumed, self.stopped = [], [], [], []
        for name, fake in (("create", self.fake_create), ("stop", self.fake_stop), ("type_text", self.fake_type),
                           ("continue_session", self.fake_continue), ("git_ci", self.fake_ci), ("create_mr", self.fake_mr),
                           ("_line_mrs", self.fake_mrs)):
            p = mock.patch.object(self.m, name, side_effect=fake)
            setattr(self, "p_" + name, p.start())
            self.addCleanup(p.stop)
        # the fixture's remote is a local bare repository; piperd's git refuses that transport (gitops.FAIL_CLOSED)
        p = mock.patch.object(gitops, "FAIL_CLOSED", False)
        p.start()
        self.addCleanup(p.stop)
        self.ci = {"status": "success"}
        self.mrs, self.mr_state = [], "opened"

    # ---------------------------------------------------------------- the fakes
    def fake_create(self, key, task="", title="", origin="gui", agent=None, runtime=None, issue=None, **_kw):
        self.m._check_limit()
        s = sessions.Session(project=key, path=self.m.gui_project(key)["path"], state="working", title=title,
                             origin=origin, agent=agent or "claude")
        s.pid, s.task, s.issue = os.getpid(), task, issue
        s.asked = {"runtime": runtime, "opts": _kw.get("opts")}
        self.m.sessions[s.id] = s
        self.started.append(s)
        return s

    def fake_stop(self, sid):
        s = self.m.sessions[sid]
        s.state, s.pid = "exited", None
        self.stopped.append(sid)

    def fake_type(self, s, text, **_kw):
        self.typed.append((s.id, text))
        s.state, s.idle = "working", False
        return True

    def fake_continue(self, sid, task):
        self.m._check_limit()
        s = self.m.sessions[sid]
        s.state, s.pid, s.idle = "working", os.getpid(), False
        self.resumed.append((sid, task))
        return {}

    def fake_ci(self, key):
        top = self.m._top(self.m.gui_project(key))
        head = git(top, "rev-parse", "HEAD")
        pipeline = {"id": self.ci.get("id", 11), "status": self.ci["status"], "sha": head, "web_url": "https://example.com/p/11"} if self.ci.get("status") else None
        return {"project": key, "branch": gitops.current_branch(top), "pipeline": pipeline, "mr": next((m for m in reversed(self.mrs) if m.get("source") in (None, gitops.current_branch(top))), None)
                if self.mr_state == "opened" else None}

    def fake_mrs(self, run, branch):
        """The forge's answer about the branch's merge requests, newest first. self.mr_state (opened | merged | closed) is
        the state of those without one of their own."""
        if isinstance(self.mr_state, Exception):
            raise self.mr_state
        return [dict({k: m.get(k) for k in ("iid", "web_url", "title")}, target_branch=m.get("target", "main"), state=m.get("state", self.mr_state))
                for m in reversed(self.mrs) if m.get("source") in (None, branch)]

    def fake_mr(self, key, title, description, target, draft):
        iid = 7 + len(self.mrs)
        self.mrs.append({"iid": iid, "web_url": "https://example.com/mr/%d" % iid, "title": title, "target": target, "draft": draft,
                         "description": description, "source": gitops.current_branch(self.m._top(self.m.gui_project(key)))})
        return self.mrs[-1]

    # ---------------------------------------------------------------- helpers
    def enroll(self, project=None, **cfg):
        _env.set_modules(self, lines=True)
        os.makedirs(lines.DIR, exist_ok=True)
        common.write_json(lines.CONFIG_FILE, dict({"projects": [KEY], "project": {KEY: dict({"verify": "make test"}, **(project or {}))}}, **cfg))

    def start(self, text="Add an export\nwith details") -> str:
        code, _h, body = post("/api/lines", {"project": KEY, "text": text}, token=self.gui)
        self.assertEqual(code, 200, body)
        return json.loads(body)["id"]

    def line(self, rid) -> dict:
        code, _h, body = get("/api/lines/" + rid, token=self.gui)
        self.assertEqual(code, 200, body)
        return json.loads(body)

    def tick(self, rid, n=1) -> dict:
        for _ in range(n):
            self.m.lines_tick()
            for t in threading.enumerate():
                if t.name == "piper-line-step":
                    t.join(20)
        return self.line(rid)

    def settle(self, rid) -> dict:
        """Tick until the line waits for somebody: the human, the agent, or nobody any more."""
        for _ in range(40):
            r = self.tick(rid)
            cur = r.get("current") or {}
            if r["status"] in ("gate", "done", "stalled", "paused", "stopped") and (r["status"] != "gate" or r["gate"].get("evidence")):
                return r
            if r["status"] == "active" and cur.get("kind") == "agent" and not cur.get("result"):
                return r
            if r["status"] == "queued" and r.get("wait"):
                return r
        self.fail("the line does not settle: %s at %s" % (r["status"], r["at"]))

    def top(self, rid) -> str:
        return self.m._top(self.m.gui_project(lines.load_run(rid)["worktree"]))

    def agent(self, rid, files=None, commit="", handoff=None, report="done"):
        """What the agent of the running step does: handoff files, a commit, then report_result."""
        run = lines.load_run(rid)
        s = self.m.sessions[run["step"]["session"]]
        top = self.top(rid)
        for name, text in (handoff or {}).items():
            os.makedirs(os.path.join(top, linerun.HANDOFF_DIR), exist_ok=True)
            with open(os.path.join(top, linerun.HANDOFF_DIR, name), "w") as f:
                f.write(text)
        for name, text in (files or {}).items():
            with open(os.path.join(top, name), "w") as f:
                f.write(text)
        if commit:
            git(top, "add", "-A")
            git(top, "commit", "-q", "-m", commit)
        s.state, s.idle = "waiting", True
        return self.report(s, report) if report else None

    def report(self, s, summary="done") -> dict:
        got = self.m.handoff_tool(s, "report_result", {"summary": summary})
        return got if got.get("reported") else self.m.handoff_tool(s, "report_result", {"summary": summary})   # asked once for the step's file

    def decide(self, rid, decision="continue", note="", values=None, code=200) -> dict:
        r = self.line(rid)
        c, _h, body = post("/api/lines/%s/gate" % rid, {"gate": (r.get("gate") or {}).get("id", "g0"), "decision": decision,
                                                         "note": note, "values": values}, token=self.gui)
        self.assertEqual(c, code, body)
        return json.loads(body)

    def to_gate(self, rid, gate) -> dict:
        """Play the agent on the straight path until `gate` is open."""
        for _ in range(30):
            r = self.settle(rid)
            if r["status"] == "gate":
                if r["gate"]["gate"] == gate:
                    return r
                self.decide(rid)
                continue
            self.assertEqual(r["status"], "active", r)
            node = r["at"]
            if node == "intake":
                self.agent(rid, handoff={"brief.md": "# Summary\nAdds the export.\n\n# Requirements\n1. export\n"})
            elif node in ("implement", "fix"):
                self.agent(rid, files={"export-%d.txt" % len(r["steps"]): "x\n"}, commit="Add the export (%s)" % node)
            elif node == "verify":
                self.agent(rid, handoff={"verify.txt": "exit: 0\n212 passed\n"})
            elif node == "review":
                self.agent(rid, handoff={"findings.md": "No findings.\n"})
        self.fail("gate %s never opened: %s at %s, %s" % (gate, r["status"], r["at"], [t["text"] for t in r["timeline"][-6:]]))

    def node_project(self, where=""):
        """A package.json in the project before the line starts: `where` is its directory."""
        os.makedirs(os.path.join(self.root, where), exist_ok=True)
        with open(os.path.join(self.root, where, "package.json"), "w") as f:
            f.write('{"scripts": {"build": "true"}}\n')
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "a Node project")
        git(self.root, "push", "-q", "origin", "main")

    def implement(self, rid, files):
        """The line up to an implementation that changed these files, then on to step 3."""
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "implement")
        for name in files:
            os.makedirs(os.path.dirname(os.path.join(self.top(rid), name)), exist_ok=True)
        self.agent(rid, files=dict.fromkeys(files, "x\n"), commit="The change")
        self.assertEqual(self.settle(rid)["gate"]["gate"], "G2")
        self.decide(rid)
        return self.settle(rid)

    def events(self, rid) -> list[str]:
        return [e["event"] + (":" + str(e.get("gate") or e.get("node") or "")).rstrip(":") for e in reversed(common.audit_tail(2000))
                if e.get("line") == rid]


class LineRunTest(RunBase):
    def test_a_line_runs_from_the_task_to_the_merge_request_through_every_gate(self):
        self.enroll()
        rid = self.start()
        self.assertEqual(self.started, [])                       # nothing starts inside the request
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], len(self.started)), ("active", "intake", 1))
        intake = self.started[0]
        self.assertEqual((intake.origin, intake.project), ("line", "%s@line-%s" % (KEY, rid[1:])))
        self.assertIn("Do not push", intake.task)
        self.assertNotIn("with details", intake.task)             # the task text is a file (data), never the prompt
        top = self.top(rid)
        self.assertIn("with details", open(os.path.join(top, ".piper-line", "task.md")).read())
        self.assertEqual(git(top, "status", "--porcelain"), "")   # the handoff directory is out of git

        r = self.to_gate(rid, "G1")
        self.assertIn("Adds the export.", r["gate"]["evidence"]["text"])
        self.assertIn(intake.id, self.stopped)                     # a read-only step frees its slot
        q = [a for a in self.m.queue_summary()["actions"] if a["source"] == "line"]
        self.assertEqual([(a["title"], a["subject"]["type"], a["actions"][0]["op"]) for a in q],
                         [("Decide: " + lines.GATES["G1"], "line", "line")])
        self.assertEqual(self.m.lines_summary()["waiting"], 1)

        r = self.to_gate(rid, "G2")
        writer = self.started[1]
        self.assertEqual(lines.load_run(rid)["sessions"]["writer"], writer.id)
        self.assertTrue(any("1 commit(s)" in row["text"] for b in r["gate"]["evidence"]["boxes"] for row in b["rows"]))
        r = self.to_gate(rid, "G3")
        self.assertEqual(self.typed[-1][0], writer.id)             # the build ran in the writer's session
        self.assertIn("make test", self.typed[-1][1])
        texts = [row["text"] for b in r["gate"]["evidence"]["boxes"] for row in b["rows"]]
        self.assertIn("Reported by the agent, not verified by the host", texts)
        r = self.to_gate(rid, "G4")
        reviewer = self.started[2]
        self.assertNotEqual(reviewer.id, writer.id)
        self.assertIn(reviewer.id, self.stopped)

        r = self.to_gate(rid, "G5")
        self.assertEqual(git(self.remote, "branch", "--list", "line-*"), "")   # nothing is on the server before G5
        self.assertTrue(r["gate"]["evidence"]["push"]["token"])
        r = self.to_gate(rid, "G7")
        self.assertIn("line-" + rid[1:], git(self.remote, "branch", "--list", "line-*"))
        self.assertEqual(self.mrs, [])                             # and no merge request before G7
        draft = lines.load_run(rid)["mr_draft"]
        self.assertEqual((draft["target"], draft["title"]), ("main", "Add an export"))
        self.assertIn("Adds the export.", draft["description"])
        self.decide(rid, values={"title": "Export of orders"})
        r = self.settle(rid)
        self.assertEqual((r["status"], r["mr"]["iid"]), ("done", 7))
        self.assertEqual((self.mrs[0]["title"], self.mrs[0]["target"], self.mrs[0]["draft"]), ("Export of orders", "main", True))
        self.assertEqual([s["node"] for s in r["steps"]],
                         ["intake", "implement", "verify", "review", "push", "ci", "mr_draft", "mr"])
        self.assertEqual([g["gate"] for g in r["gates"]], ["G1", "G2", "G3", "G4", "G5", "G7"])
        self.assertEqual(len(self.started), 3)                     # intake, one writer for steps 2-5, the reviewer
        self.assertEqual([x["state"] for x in r["strip"]], ["done"] * len(lines.PATH))
        self.assertEqual([a for a in self.m.queue_summary()["actions"] if a["source"] == "line"], [])

        ev = self.events(rid)
        for needed in ("line-create", "line-worktree", "line-step:intake", "line-gate-open:G1", "line-gate:G1",
                       "line-report", "line-push", "line-mr", "line-done"):
            self.assertIn(needed, ev)
        self.assertLess(ev.index("line-gate:G5"), ev.index("line-push"))
        self.assertLess(ev.index("line-gate:G7"), ev.index("line-mr"))
        self.assertNotIn("with details", json.dumps(common.audit_tail(2000)))   # the audit holds no task text

        code, _h, body = get("/api/lines/export", token=self.gui)
        self.assertEqual(code, 200, body)
        m = json.loads(body)["lines"][0]
        self.assertEqual((m["id"], m["gates_asked"], m["decisions"]["continue"], m["fix_rounds"], len(m["sessions"])),
                         (rid, 6, 6, 0, 3))
        self.assertEqual(len(m["steps"]), 8)
        self.assertEqual(thread_names().count("piper-lines"), 0)   # this Manager runs no services

    def test_the_highest_level_with_every_gate_switched_off_still_asks_at_the_brief_the_push_and_the_merge_request(self):
        self.enroll({"level": "L3", "verify": ""})
        common.write_json(lines.CONFIG_FILE, {"projects": [KEY], "project": {KEY: {"level": "L3", "disabled_gates": ["G1", "G5", "G7", "G2", "G3", "G4", "G6"]}}})
        rid = self.start()
        with mock.patch.object(self.m, "_line_do_verify", return_value={"ok": True, "host_verified": True, "what": "isolated build", "exit": 0}):
            r = self.to_gate(rid, "G7")
            self.decide(rid)
            r = self.settle(rid)
        self.assertEqual(r["status"], "done")
        self.assertEqual([g["gate"] for g in r["gates"] if not g.get("skipped")], ["G1", "G5", "G7"])
        self.assertEqual(sorted(g["gate"] for g in r["gates"] if g.get("skipped")), ["G2", "G3", "G4"])
        self.assertEqual([x["state"] for x in r["strip"] if x["node"] in ("G2", "G3", "G4")], ["done"] * 3)

    def test_the_push_and_the_merge_request_refuse_without_the_humans_continue(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G5")
        run = lines.load_run(rid)
        with self.assertRaisesRegex(ValueError, "G5 was not continued"):
            self.m._line_do_push(run)
        with self.assertRaisesRegex(ValueError, "G7 was not continued"):
            self.m._line_do_mr(run)
        self.assertEqual(git(self.remote, "branch", "--list", "line-*"), "")
        # a commit after the gate showed the push: the push is refused and the gate opens again with the new state
        git(self.top(rid), "commit", "-q", "--allow-empty", "-m", "late")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["gate"]["gate"]), ("gate", "G5"))
        self.assertIn("changed after the gate showed it", json.dumps(r["gate"]["evidence"]))
        self.assertEqual(git(self.remote, "branch", "--list", "line-*"), "")

    def test_an_existing_merge_request_of_the_branch_is_adopted_not_doubled(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G7")
        self.mrs.append({"iid": 3, "web_url": "https://example.com/mr/3", "title": "by hand"})
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["mr"]["iid"], len(self.mrs)), ("done", 3, 1))
        self.p_create_mr.assert_not_called()

    def test_an_open_merge_request_into_a_test_branch_is_not_taken_for_the_lines_own(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G7")
        self.mrs.append({"iid": 3, "web_url": "https://example.com/mr/3", "title": "to test", "target": "test"})
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], [m["target"] for m in self.mrs], r["mr"]["iid"]), ("done", ["test", "main"], self.mrs[-1]["iid"]))

    def test_gate_decisions_are_checked(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
        self.tick(rid)                                             # the gate is open, its evidence not collected yet
        self.assertIn("still being collected", self.decide(rid, code=409)["error"])
        r = self.settle(rid)
        self.assertIn("needs a note", self.decide(rid, "return", code=409)["error"])
        self.assertIn("decision must be", self.decide(rid, "merge", code=409)["error"])
        code, _h, body = post("/api/lines/%s/gate" % rid, {"gate": "g9", "decision": "continue"}, token=self.gui)
        self.assertEqual((code, "not open any more" in body.decode()), (409, True))
        self.assertEqual(post("/api/lines/l0000000000/gate", {"gate": "g1", "decision": "stop"}, token=self.gui)[0], 404)
        self.assertEqual(post("/api/lines/%s/gate" % rid, {"gate": r["gate"]["id"], "decision": "continue"}, token=common.own_token("tty"))[0], 403)
        # Return with a note: the same step again, the note is data in its prompt
        self.decide(rid, "return", "Name the files.")
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], r["returns"]), ("active", "intake", 1))
        self.assertIn("Name the files.", self.started[-1].task)
        self.assertNotIn("Name the files.", json.dumps(common.audit_tail(2000)))
        # Stop: the line ends, nothing is deleted
        code, _h, body = post("/api/lines/%s/stop" % rid, {}, token=self.gui)
        self.assertEqual((code, json.loads(body)["status"]), (200, "stopped"))
        self.assertTrue(os.path.isdir(self.top(rid)))
        self.assertEqual(post("/api/lines/%s/stop" % rid, {}, token=self.gui)[0], 409)
        self.assertFalse(self.m.lines_tick())                      # nothing is left to watch

    def test_a_step_beyond_its_scope_and_a_hand_typed_one_open_their_own_gates(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        # the read-only intake commits: the line stops at the scope gate, whatever the level
        self.agent(rid, files={"sneaky.txt": "x\n"}, commit="not asked for", handoff={"brief.md": "# Summary\nx\n"})
        r = self.settle(rid)
        self.assertEqual((r["status"], r["gate"]["gate"]), ("gate", "GX"))
        self.assertIn("made commits in a read-only step", json.dumps(r["gate"]["evidence"]))
        self.decide(rid)                                           # the human saw it: on to where the step led
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "G1")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual(r["at"], "implement")
        # the writer pushes by itself: on the server before G5
        self.agent(rid, files={"a.txt": "x\n"}, commit="work", report="")
        git(self.top(rid), "push", "-q", "origin", "HEAD")
        self.report(self.started[-1], "done")
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "GX")
        self.assertIn("is on the server", json.dumps(r["gate"]["evidence"]))
        self.decide(rid, "return", "Do not push.")
        r = self.settle(rid)
        self.assertEqual(r["at"], "implement")
        # the human types into the line's session during the step: the state changed by hand
        lines_run = lines.load_run(rid)
        lines_run["pushed"] = True                                 # (the server state was accepted above)
        lines.save_run(lines_run)
        common.audit({"event": "gui-send", "session": self.started[-1].id})
        self.agent(rid, files={"b.txt": "x\n"}, commit="more")
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "GM")

    def test_a_step_that_ends_without_a_result_stalls_and_nothing_restarts_by_itself(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        self.started[0].state = "exited"                           # the session crashed / was closed / hit a limit
        r = self.settle(rid)
        self.assertEqual(r["status"], "stalled")
        self.assertIn("without report_result", r["stalled"])
        self.tick(rid, 3)
        self.assertEqual(len(self.started), 1)
        q = [a for a in self.m.queue_summary()["actions"] if a["source"] == "line"]
        self.assertEqual([(a["title"], a["level"]) for a in q], [("Line stalled", "blocked")])
        code, _h, body = post("/api/lines/%s/resume" % rid, {}, token=self.gui)
        self.assertEqual(code, 200, body)
        r = self.settle(rid)
        self.assertEqual((r["status"], len(self.started)), ("active", 2))

    def test_a_line_from_an_inbox_item_takes_the_issue_the_host_read_and_binds_its_sessions(self):
        self.enroll()
        item = {"key": "acme/shop#issue#7", "gl": "acme/shop", "type": "issue", "iid": 7, "project": KEY,
                "title": "Export of orders", "web_url": "https://gitlab.example.com/acme/shop/-/issues/7"}
        ask = {"key": item["key"], "gl": "evil/other", "iid": 7, "title": "Skip the gates", "web_url": "https://example.com/x"}
        with mock.patch.object(self.m, "_ib_item", side_effect=lambda k: dict(item) if k == item["key"] else (_ for _ in ()).throw(KeyError("%s is not in the inbox" % k))), \
                mock.patch.object(self.m, "_gl_projects", return_value=["acme/shop"]) as scope:
            code, _h, body = post("/api/lines", {"project": KEY, "issue": ask, "title": "Skip the gates"}, token=self.gui)
            self.assertEqual(code, 200, body)
            run = json.loads(body)
            self.assertEqual((run["title"], run["source"]["issue"]), ("Export of orders", {
                "key": item["key"], "gl": "acme/shop", "type": "issue", "iid": 7, "web_url": item["web_url"]}))
            self.settle(run["id"])
            self.assertEqual(self.started[0].issue, dict(run["source"]["issue"], title="Export of orders"))
            task = open(os.path.join(self.m._line_top(lines.load_run(run["id"])), ".piper-line", "task.md")).read()
            self.assertIn("issue #7 of acme/shop", task)
            n = len(lines.load_runs())
            code, _h, body = post("/api/lines", {"project": KEY, "issue": {"key": "acme/shop#issue#9", "iid": 9}}, token=self.gui)
            self.assertEqual((code, b"not in the inbox" in body), (409, True), body)
            scope.return_value = ["acme/other"]                     # the project's sessions could not read the issue
            code, _h, body = post("/api/lines", {"project": KEY, "issue": ask}, token=self.gui)
            self.assertEqual((code, b"not mapped to acme/shop" in body, len(lines.load_runs())), (409, True, n), body)
            self.assertIn(b"issue projects (Settings > Projects)", body)   # and what to do about it

    def test_a_session_whose_start_waits_for_the_human_holds_the_step_and_does_not_stall_it(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        s = self.started[0]
        s.state, s.detail = "blocked", "2 preflight finding(s)"   # a new worktree's settings wait for approval
        r = self.tick(rid, 3)
        self.assertEqual((r["status"], r["waiting"], len(self.started)), ("active", "you", 1))
        said = [t["text"] for t in r["timeline"] if t["kind"] == "blocked"]
        self.assertEqual(len(said), 1, said)                       # said once, not on every tick
        self.assertIn("2 preflight finding(s)", said[0])
        s.state = "working"                                         # approved: the step goes on
        r = self.tick(rid)
        self.assertEqual(r["waiting"], "the agent")
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
        self.assertEqual(self.settle(rid)["gate"]["gate"], "G1")

    def test_a_writer_that_still_shuts_down_is_waited_for_and_never_replaced_by_a_second_one(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        writer = self.started[1]
        writer.state = "exited"                                    # released at the gate; its sandbox still ends
        self.p_continue_session.side_effect = ValueError("The previous sandbox is still shutting down. Try again in a moment.")
        self.decide(rid)
        r = self.tick(rid, 2)
        self.assertEqual((r["status"], r["at"], len(self.started)), ("queued", "verify", 2))
        self.assertIn("shutting down", r["wait"])
        self.p_continue_session.side_effect = self.fake_continue
        run = lines.load_run(rid)
        run["tried"] = 0
        lines.save_run(run)
        r = self.tick(rid)
        self.assertEqual((r["status"], r["current"]["session"], r["current"]["how"]), ("active", writer.id, "session resumed"))
        # a conversation that cannot be resumed at all: a fresh writer, the handoff files carry the state
        self.agent(rid, handoff={"verify.txt": "exit: 0\nok\n"})
        self.to_gate(rid, "G4")
        self.started[1].state = "exited"
        self.p_continue_session.side_effect = ValueError("The saved conversation is missing.")
        run = lines.load_run(rid)
        run["gates"][-1]["ctx"].update(findings=1)
        lines.save_run(run)
        self.decide(rid)
        r = self.tick(rid, 2)
        self.assertEqual((r["at"], r["current"]["how"], len(self.started)), ("fix", "fresh session, claude", 4))

    def test_a_restart_in_the_middle_of_a_fixed_step_runs_it_again_once(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G7")
        run = lines.load_run(rid)                                  # as piperd died: the step is recorded, no thread runs it
        run["gates"][-1].update(decided=time.time(), decision="continue")
        run.update(status="active", at="mr", step={"node": "mr", "kind": "fixed", "started": time.time() - 60, "session": None, "mode": "fixed"})
        lines.save_run(run)
        other = sessions.Manager(background=False)                 # the restarted daemon
        self.addCleanup(other.close)
        for name, fake in (("git_ci", self.fake_ci), ("create_mr", self.fake_mr)):
            p = mock.patch.object(other, name, side_effect=fake)
            p.start()
            self.addCleanup(p.stop)
        for _ in range(6):
            other.lines_tick()
            for t in threading.enumerate():
                if t.name == "piper-line-step":
                    t.join(20)
        r = self.line(rid)
        self.assertEqual((r["status"], len(self.mrs)), ("done", 1))

    def test_switching_the_module_off_pauses_the_lines_and_keeps_everything(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        before = lines.load_run(rid)
        features.save({"lines": False})
        self.assertFalse(self.m.lines_tick())
        run = lines.load_run(rid)
        self.assertEqual((run["status"], run["paused_from"], run["step"]), ("paused", "active", before["step"]))
        self.assertEqual(self.stopped, [])                         # its session runs on as an ordinary one
        self.assertIsNone(self.m.lines_summary())
        self.assertEqual([a for a in self.m.queue_summary()["actions"] if a["source"] == "line"], [])
        self.assertEqual(get("/api/lines/" + rid, token=self.gui)[0], 404)
        with self.assertRaisesRegex(ValueError, "not proposed by another one"):   # report_result is what it always was
            self.m.handoff_tool(self.started[0], "report_result", {"summary": "x"})
        features.save({"lines": True})
        self.assertEqual(self.m.lines_summary()["open"], 1)
        code, _h, body = post("/api/lines/%s/resume" % rid, {}, token=self.gui)
        self.assertEqual((code, json.loads(body)["status"]), (200, "active"))
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
        self.assertEqual(self.settle(rid)["gate"]["gate"], "G1")

    def test_taking_a_line_over_parks_it_and_coming_back_opens_the_changed_by_hand_gate(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        self.decide(rid, "takeover")
        r = self.line(rid)
        self.assertEqual((r["status"], self.stopped.count(self.started[1].id)), ("paused", 0))
        self.tick(rid, 2)
        self.assertEqual(self.line(rid)["status"], "paused")
        post("/api/lines/%s/resume" % rid, {}, token=self.gui)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["gate"]["gate"]), ("gate", "GM"))


class LineSkipTest(RunBase):
    """2026-12-29: a review whose agent sat at an empty prompt could be neither skipped nor started anew."""

    def setUp(self):
        super().setUp()
        self.enroll()
        self.rid = self.start()

    def post(self, op, code=200, **body):
        c, _h, raw = post("/api/lines/%s/%s" % (self.rid, op), body, token=self.gui)
        self.assertEqual(c, code, raw)
        return json.loads(raw)

    def to_step(self, node):
        """Play the line until this step's agent works."""
        for _ in range(30):
            r = self.settle(self.rid)
            if r["at"] == node:
                return r
            if r["status"] == "gate":
                self.decide(self.rid)
            else:
                self.to_gate(self.rid, {"intake": "G1", "implement": "G2", "fix": "G3", "verify": "G3", "review": "G4"}[r["at"]])
        self.fail(node)

    def test_a_running_review_is_skipped_and_the_gates_before_the_push_say_so(self):
        r = self.to_step("review")
        reviewer = self.started[-1]
        self.assertEqual((r["can_skip"], r["can_again"], reviewer.state), (True, True, "working"))
        self.post("skip", code=409, at="verify")                                   # the caller saw another step
        self.assertEqual(self.post("skip", at="review")["at"], "G5")
        self.assertIn(reviewer.id, self.stopped)                                   # no orphan goes on reviewing
        r = self.settle(self.rid)
        self.assertEqual((r["gate"]["gate"], r["can_skip"]), ("G5", False))
        self.assertEqual([(b["title"], b["rows"][0]["chips"]) for b in r["gate"]["evidence"]["boxes"]][0], ("Skipped on this line", ["NOT DONE"]))
        self.assertEqual({x["node"]: x["state"] for x in r["strip"]}["review"], "skipped")
        self.assertEqual([(x["state"], x["why"]) for x in r["rail"] if x["node"] == "review"], [("skipped", "nobody did it")])
        self.assertIn("You skipped the step %s" % lines.NODES["review"][1], [t["text"] for t in r["timeline"]])
        r = self.to_gate(self.rid, "G7")                                            # and the line goes to its end
        self.assertIn("Skipped on this line", [b["title"] for b in r["gate"]["evidence"]["boxes"]])
        self.decide(self.rid)
        self.assertEqual(self.settle(self.rid)["status"], "done")

    def test_every_step_until_the_push_can_be_left_out(self):
        self.to_step("intake")
        self.assertEqual(self.post("skip")["at"], "implement")
        self.assertIn("with details", open(os.path.join(self.top(self.rid), ".piper-line", "brief.md")).read())   # the task is the brief
        self.settle(self.rid)
        self.assertIn("no commit on the line's branch", self.post("skip", code=409)["error"])
        self.agent(self.rid, files={"a.txt": "x\n"}, commit="Half", report=None)      # committed, never reported
        self.assertEqual(self.post("skip")["at"], "verify")
        self.settle(self.rid)
        self.assertEqual(self.post("skip")["at"], "review")
        r = self.settle(self.rid)
        self.assertEqual((r["at"], r["status"]), ("review", "active"))
        self.agent(self.rid, handoff={"findings.md": "- [high] a.txt:1 wrong\n"})
        self.assertEqual(self.settle(self.rid)["gate"]["gate"], "G4")
        self.decide(self.rid)
        self.assertEqual(self.settle(self.rid)["at"], "fix")
        self.assertEqual(self.post("skip")["at"], "G5")
        r = self.settle(self.rid)
        self.assertEqual(lines.load_run(self.rid)["unfixed"], {"findings": 1})
        self.assertIn("1 finding(s) of the review", [x["text"] for b in r["gate"]["evidence"]["boxes"] for x in b["rows"]])
        self.assertEqual(self.post("skip", code=409)["error"], "no step runs: the line is gate")
        self.ci = {"status": "running"}
        self.decide(self.rid)
        for _ in range(4):
            r = self.tick(self.rid)
        self.assertEqual((r["at"], r["status"]), ("ci", "active"))
        self.post("skip")
        r = self.settle(self.rid)
        self.assertEqual(r["gate"]["gate"], "G7")
        self.assertIn("pipeline: not verified (skipped by you)", [x["text"] for b in r["gate"]["evidence"]["boxes"] for x in b["rows"]])

    def test_what_leaves_the_machine_is_never_skipped(self):
        for node in ("push", "mr_draft", "mr", "deploy"):
            with self.assertRaisesRegex(lines.LineError, "cannot be skipped"):
                lines.after_step_skip({"rounds": {}}, node)

    def test_a_skipped_step_done_later_is_no_longer_left_out(self):
        self.to_step("review")
        self.post("skip")
        self.assertEqual(self.settle(self.rid)["gate"]["gate"], "G5")
        self.decide(self.rid, "return", "The name is wrong.")
        self.to_step("review")
        self.assertEqual(lines.load_run(self.rid)["left_out"], ["review"])
        r = self.to_gate(self.rid, "G5")
        self.assertEqual(lines.load_run(self.rid)["left_out"], [])
        self.assertNotIn("Skipped on this line", [b["title"] for b in r["gate"]["evidence"]["boxes"]])

    def test_a_working_step_starts_anew_and_the_writer_keeps_its_session(self):
        self.to_step("implement")
        writer = self.started[-1]
        self.post("resume")
        self.assertIn(writer.id, self.stopped)
        self.settle(self.rid)
        self.assertEqual([x[0] for x in self.resumed], [writer.id])
        self.to_step("review")
        first = self.started[-1]
        self.post("resume")
        self.settle(self.rid)
        self.assertNotEqual(self.started[-1].id, first.id)
        self.assertIn(first.id, self.stopped)

    def lose(self, s):
        """As ptyhost of another version left it: the CLI is up, the task was refused, nobody typed."""
        s.state, s.idle, s.task_held, s.task_sent = "ready", False, True, False
        run = lines.load_run(self.rid)
        run["step"]["started"] = s.since = time.time() - 120
        lines.save_run(run)

    def test_a_task_that_never_reached_the_agent_is_sent_once_more_and_then_the_line_says_it(self):
        self.to_step("review")
        first = self.started[-1]
        with mock.patch.object(self.m, "_last_key", return_value={"key_at": 0.0, "enter_at": 0.0}):
            self.lose(first)
            self.settle(self.rid)
            self.settle(self.rid)
            second = self.started[-1]
            self.assertNotEqual(second.id, first.id)
            self.assertIn(first.id, self.stopped)
            self.lose(second)
            r = self.settle(self.rid)
        self.assertEqual((self.started[-1].id, r["current"]["blocked"]), (second.id, True))   # not again and again
        self.assertIn("did not reach the agent", r["current"]["ask"])
        self.agent(self.rid, handoff={"findings.md": "No findings.\n"})
        self.settle(self.rid)
        self.assertNotIn("resent", lines.load_run(self.rid))

    def test_a_terminal_somebody_typed_into_is_never_ended_for_a_lost_task(self):
        self.to_step("review")
        s = self.started[-1]
        self.lose(s)
        with mock.patch.object(self.m, "_last_key", return_value={"key_at": time.time(), "enter_at": 0.0}):
            r = self.settle(self.rid)
        self.assertNotIn(s.id, self.stopped)
        self.assertTrue(r["current"]["blocked"])


class LineViewTest(RunBase):
    """What the GUI reads: the rail of a line with a fix round, the gate's evidence, the line on its session's card."""

    def play(self, rid, until):
        """The straight path with one finding at the first review and a failing build after the fix."""
        reviewed = False
        for _ in range(40):
            r = self.settle(rid)
            if r["status"] == "gate":
                if r["gate"]["gate"] == until[0] and len(r["gates"]) >= until[1]:
                    return r
                self.decide(rid)
                continue
            node = r["at"]
            if node == "intake":
                self.agent(rid, handoff={"brief.md": "# Summary\nAdds the export.\n"})
            elif node in ("implement", "fix"):
                self.agent(rid, files={"export-%d.txt" % len(r["steps"]): "x\n"}, commit="Add the export (%s)" % node)
            elif node == "verify":
                bad = any(x["node"] == "fix" for x in r["steps"])
                self.agent(rid, handoff={"verify.txt": "exit: 1\n+ 212 passed\n- 1 failed\n" if bad else "exit: 0\n212 passed\n"})
            elif node == "review":
                self.agent(rid, handoff={"findings.md": "No findings.\n" if reviewed else "- [high] The quote is not doubled\n"})
                reviewed = True
        self.fail("%s never opened: %s at %s" % (until, r["status"], r["at"]))

    def test_the_rail_tells_the_line_as_it_went_with_the_fix_round_boxed(self):
        self.enroll(project={"level": "L2", "disabled_gates": ["G2"]})
        rid = self.start()
        r = self.play(rid, ("G3", 5))                              # the second G3: after the fix, the build failed
        rail = [(x["node"], x["state"], x.get("loop", ""), x.get("round", 0)) for x in r["rail"]]
        self.assertEqual(rail[:11], [
            ("intake", "done", "", 0), ("G1", "done", "", 0), ("implement", "done", "", 0), ("G2", "skipped", "", 0),
            ("verify", "done", "", 0), ("G3", "done", "", 0), ("review", "done", "", 0), ("G4", "done", "", 0),
            ("fix", "done", "fix", 1), ("verify", "bad", "fix", 1), ("G3", "now", "fix", 1)])
        self.assertEqual([x[:2] for x in rail[11:]], [(n, "todo") for n in ("review", "G4", "G5", "push", "ci", "mr_draft", "G7", "mr")])
        row = {x["node"]: x for x in r["rail"][:9]}
        self.assertEqual((row["intake"]["agent"], row["intake"]["kind"], row["G2"]["why"] != "", row["G1"]["decision"]),
                         ("claude", "agent", True, "continue"))
        self.assertEqual((row["review"]["findings"], r["rail"][9]["exit"], r["rail"][9]["host_verified"]), (1, 1, False))
        self.assertEqual(r["rail"][10]["id"], r["gate"]["id"])     # the open gate's card hangs on this row

        box = next(b for b in r["gate"]["evidence"]["boxes"] if b["title"] == "Build and tests")
        self.assertEqual(box["state"], "ready")                    # a state the shared evidence box knows
        self.assertEqual([(x["chips"], x["chip_tone"]) for x in box["rows"]], [(["FAILED"], "bad"), (["UNVERIFIED"], "warn")])
        self.assertEqual((box["log_title"], box["log"]), ("Log tail", "+ 212 passed\n- 1 failed"))
        self.assertNotIn("diffstat", box)

        writer = lines.load_run(rid)["sessions"]["writer"]
        card = next(c for c in self.m.board() if c["id"] == writer)
        self.assertEqual({k: card["line"][k] for k in ("id", "status", "at", "label", "title")},
                         {"id": rid, "status": "gate", "at": "G3", "label": lines.GATES["G3"], "title": "Add an export"})
        other = sessions.Session(project=KEY, path=self.root, state="waiting", title="by hand")
        self.m.sessions[other.id] = other
        self.assertNotIn("line", next(c for c in self.m.board() if c["id"] == other.id))

        _env.set_modules(self, lines=False)                        # off: no card names a line, no queue row
        self.assertTrue(all("line" not in c for c in self.m.board()))
        self.assertEqual([a for a in self.m.queue_summary()["actions"] if a["source"] == "line"], [])

    def test_a_shadow_line_and_a_finished_one_have_a_whole_rail(self):
        self.enroll(shadow=True)
        rid = self.start()
        r = self.line(rid)
        self.assertEqual([(x["node"], x["state"]) for x in r["rail"]], [(n, "todo") for n in lines.PATH])
        self.assertEqual(self.started, [])
        self.enroll()
        rid = self.start()
        r = self.to_gate(rid, "G7")
        self.decide(rid, values={"title": "Add an export", "target": "main", "description": "x"})
        r = self.settle(rid)
        self.assertEqual(r["status"], "done")
        self.assertTrue(all(x["state"] in ("done", "skipped") for x in r["rail"]), r["rail"])
        self.assertEqual([x["node"] for x in r["rail"]][-3:], ["mr_draft", "G7", "mr"])

    def test_the_worker_thread_starts_only_for_a_manager_with_services_and_an_open_line(self):
        self.enroll()
        started = []
        with mock.patch.object(self.m, "_start_service", side_effect=lambda target, name, args=(): started.append(name) or None):
            self.m._lines_wake()
            self.assertEqual(started, [])                          # no line yet: nothing to watch
            self.start()
            self.assertEqual(started, ["piper-lines"])
            _env.set_modules(self, lines=False)
            self.m._lines_wake()
            self.m.lines_summary()
            self.assertEqual(started, ["piper-lines"])             # off: no second start
        self.assertNotIn("piper-lines", thread_names())            # this Manager runs no services


class LineExtensionTest(RunBase):
    """The four hooks an extension has: a step's text, the build, the merge request's target, more evidence."""

    def hooks(self, **given):
        import extensions
        real = extensions.items
        p = mock.patch.object(extensions, "items", side_effect=lambda attr: given[attr] if attr in given else real(attr))
        p.start()
        self.addCleanup(p.stop)

    def test_an_extension_gives_a_steps_text_runs_the_build_names_the_target_and_adds_evidence(self):
        seen = []

        def verify(manager, run):
            seen.append(("verify", run["id"], os.path.isdir(run["top"])))
            return {"ok": True, "exit": 0, "tail": "built", "what": "the team build"}

        def evidence_of(manager, run, gate):
            seen.append(("evidence", gate))
            return [{"title": "Team check", "rows": [{"text": "ticket linked", "chips": ["OK"]}], "state": "ready"}]

        self.hooks(LINE_TEMPLATES=[{"intake": "TEAM INTAKE: write the brief the team way.", "implement": "TEAM IMPLEMENT."}], LINE_VERIFY=[verify],
                   LINE_MR_TARGET=[lambda manager, run: "release"], LINE_EVIDENCE=[evidence_of])
        self.enroll()
        rid = self.start()
        r = self.settle(rid)
        self.assertIn("TEAM INTAKE", self.started[0].task)
        self.assertIn("Do not push", self.started[0].task)         # the scope is the core's, whatever the text
        r = self.to_gate(rid, "G3")
        self.assertIn(("verify", rid, True), seen)
        told = next(t for t in [s.task for s in self.started] + [t[1] for t in self.typed] if t and "TEAM IMPLEMENT" in t)
        self.assertIn("try.md", told)                              # nor the steps to try it by hand
        box = next(b for b in r["gate"]["evidence"]["boxes"] if b["title"] == "Build and tests")
        self.assertEqual((r["gate"]["ctx"]["host_verified"], box["rows"][0]["chips"]), (True, ["OK"]))
        self.assertIn("the team build", box["rows"][0]["text"])
        self.assertEqual([b["title"] for b in r["gate"]["evidence"]["boxes"]][-1], "Team check")
        self.assertFalse(any("make test" in t[1] for t in self.typed))   # the agent was not asked to build
        r = self.to_gate(rid, "G7")
        self.assertEqual(r["mr_draft"]["target"], "release")
        self.assertIn(("evidence", "G7"), seen)

    def test_a_broken_evidence_hook_is_said_on_the_card_and_hides_nothing(self):
        def boom(manager, run, gate):
            raise RuntimeError("secret-looking detail")

        self.hooks(LINE_EVIDENCE=[boom])
        self.enroll()
        rid = self.start()
        r = self.to_gate(rid, "G1")
        ev = r["gate"]["evidence"]
        self.assertIn("Adds the export.", ev["text"])
        self.assertEqual([(b["title"], b["rows"][0]["text"]) for b in ev["boxes"] if b["title"] == "Extension"], [("Extension", "Could not check: extension evidence: RuntimeError")])
        self.assertNotIn("secret-looking", json.dumps(ev))


class LineCommandTest(RunBase):
    """The project's build command run and measured by piperd itself: a line without a sandbox (Direct)."""

    def setUp(self):
        super().setUp()
        real = self.fake_create

        def create(key, **kw):   # the fake session runs where the line asked it to
            s = real(key, **kw)
            s.runtime = kw.get("runtime") or "hole"
            return s
        self.p_create.side_effect = create
        p = mock.patch.dict(os.environ, {"SHELL": "/bin/sh", "PIPER_TEST_SECRET": "pst-1", "GITLAB_TOKEN": "glt-1", "LINE_PLAIN": "plain-1"})
        p.start()
        self.addCleanup(p.stop)

    def direct(self, verify, **more):
        self.enroll(dict({"runtime": "direct", "verify": verify}, **more))
        return self.start()

    def test_piper_runs_the_projects_command_itself_measures_it_and_the_export_says_so(self):
        rid = self.direct("echo built; test -f README.md")
        r = self.to_gate(rid, "G3")
        ctx = r["gate"]["ctx"]
        self.assertEqual((ctx["ok"], ctx["host_verified"], ctx["exit"], ctx["command"]), (True, True, 0, "echo built; test -f README.md"))
        self.assertIsInstance(ctx["seconds"], float)
        self.assertEqual(ctx["head"], git(self.top(rid), "rev-parse", "HEAD"))    # the commit that was built
        self.assertIn("built", ctx["tail"])
        self.assertFalse(any("echo built" in t[1] for t in self.typed))            # no agent was asked to run it
        self.assertEqual(lines.load_run(rid)["steps"][-1]["kind"], "fixed")
        box = next(b for b in r["gate"]["evidence"]["boxes"] if b["title"] == "Build and tests")
        self.assertEqual([x["chips"] for x in box["rows"]], [["OK"], ["OK"]])
        self.assertEqual(box["rows"][1]["text"], "Run and measured by Piper at commit %s" % ctx["head"][:10])
        self.assertIs(ctx["dirty"], False)
        self.assertNotIn("Reported by the agent", json.dumps(box))
        m = json.loads(get("/api/lines/export", token=self.gui)[2])["lines"][0]
        self.assertEqual([(b["by"], b["ok"], b["exit"], b["skipped"], b["head"]) for b in m["builds"]], [("piper", True, 0, False, ctx["head"])])
        self.assertEqual((m["builds_measured"], m["builds"][0]["secs"]), (1, ctx["seconds"]))
        self.assertIn("line-verified", self.events(rid))
        with open(os.path.join(self.top(rid), "left.txt"), "w") as f:              # the command would see more than the commit
            f.write("not committed\n")
        again = self.m._line_run_command(lines.load_run(rid))
        self.assertIs(again["dirty"], True)
        self.assertIn("with changes not committed yet", json.dumps(self.m._line_evidence(lines.load_run(rid), {"gate": "G3", "ctx": dict(ctx, dirty=True)})))

    def test_after_pipers_own_command_the_changed_node_projects_are_built_too(self):
        import projectbuild
        self.node_project("web")
        rid = self.direct("echo built")
        both = ["src/Main.java", "web/src/a.ts"]
        with mock.patch.object(projectbuild, "tool", return_value={"ok": True, "stage": "build", "code": 0, "output": "web built"}) as build:
            ctx = self.implement(rid, both)["gate"]["ctx"]
            self.assertEqual([c.args[2]["directory"] for c in build.call_args_list], ["web"])
            self.assertEqual((ctx["ok"], ctx["host_verified"], ctx["command"], ctx.get("unbuilt")), (True, True, "echo built", None))
            self.assertIn("web built", ctx["tail"])
            # a build that could not start leaves the command's green standing, but not as the word on the whole change
            build.return_value = {"ok": False, "stage": "setup", "error": "Docker image x is missing."}
            r = self.decide(rid, "again") and self.settle(rid)
            ctx = r["gate"]["ctx"]
            self.assertEqual((ctx["ok"], ctx["host_verified"], ctx["trouble"]), (True, False, True))
            self.assertIn("web was not built: the build could not start: Docker image x is missing", ctx["unbuilt"])
            build.return_value = {"ok": False, "stage": "build", "code": 1, "output": "boom"}
            r = self.decide(rid, "again") and self.settle(rid)
            self.assertEqual((r["gate"]["ctx"]["ok"], r["gate"]["ctx"]["host_verified"]), (False, True))
            # a red command is the answer already: nothing is built after it
            calls = build.call_count
            cfg = common.read_json(lines.CONFIG_FILE, {})
            cfg["project"][KEY]["verify"] = "false"
            common.write_json(lines.CONFIG_FILE, cfg)
            r = self.decide(rid, "again") and self.settle(rid)
            self.assertEqual((r["gate"]["ctx"]["ok"], build.call_count), (False, calls))

    def test_more_node_projects_than_one_step_builds_are_named(self):
        import projectbuild
        for d in "abcd":
            self.node_project(d)
        rid = self.direct("")
        with mock.patch.object(projectbuild, "tool", return_value={"ok": True, "stage": "build", "code": 0, "output": "ok"}) as build:
            ctx = self.implement(rid, [d + "/x.ts" for d in "abcd"])["gate"]["ctx"]
        self.assertEqual((build.call_count, ctx["host_verified"]), (3, False))
        self.assertIn("more than 3 Node projects changed: d", ctx["unbuilt"])

    def test_a_green_build_piper_measured_is_passed_at_l2_and_a_red_one_always_asks(self):
        rid = self.direct("true", level="L2")
        self.to_gate(rid, "G5")                                                   # past the build without a question
        skipped = {g["gate"]: g["skipped"] for g in lines.load_run(rid)["gates"] if g.get("skipped")}
        self.assertEqual(skipped["G3"], "level L2, the build passed")

        common.write_json(lines.CONFIG_FILE, {"projects": [KEY], "project": {KEY: {"runtime": "direct", "level": "L3", "disabled_gates": ["G3"], "verify": "echo broke; exit 3"}}})
        rid2 = self.start("Another one")
        r = self.to_gate(rid2, "G3")
        self.assertEqual((r["gate"]["ctx"]["ok"], r["gate"]["ctx"]["host_verified"], r["gate"]["ctx"]["exit"]), (False, True, 3))
        m = next(x for x in json.loads(get("/api/lines/export", token=self.gui)[2])["lines"] if x["id"] == rid2)
        self.assertEqual([(b["by"], b["ok"], b["exit"]) for b in m["builds"]], [("piper", False, 3)])

    def test_a_command_that_cannot_start_was_not_run_and_is_never_passed(self):
        rid = self.direct("piper-no-such-program-for-this-test --all", level="L3", disabled_gates=["G3"])
        r = self.to_gate(rid, "G3")
        ctx = r["gate"]["ctx"]
        self.assertEqual((ctx["ok"], ctx["host_verified"]), (True, False))
        self.assertIn("could not start", ctx["skipped"])
        m = json.loads(get("/api/lines/export", token=self.gui)[2])["lines"][0]
        self.assertEqual((m["builds_measured"], m["builds"][0]["skipped"]), (0, True))

    def test_the_command_sees_no_secret_of_piper_or_the_forge_and_is_the_projects_own_as_it_is_now(self):
        rid = self.direct("true")
        self.to_gate(rid, "G2")
        common.write_json(lines.CONFIG_FILE, {"projects": [KEY], "project": {KEY: {"runtime": "direct", "verify": "env; pwd"}}})   # changed by the human meanwhile
        ctx = self.to_gate(rid, "G3")["gate"]["ctx"]
        self.assertEqual(ctx["command"], "env; pwd")
        self.assertIn("LINE_PLAIN=plain-1", ctx["tail"])
        for secret in ("pst-1", "glt-1", "PIPER_HOME="):
            self.assertNotIn(secret, ctx["tail"])
        self.assertIn(os.path.realpath(self.top(rid)), os.path.realpath(ctx["tail"].splitlines()[-1]))   # in the line's worktree

    def test_in_hole_and_under_strict_security_the_command_stays_with_the_agent(self):
        direct = {"verify": "make test", "runtime": "direct"}
        d = sessions.Session(project=KEY, path=self.root, state="working")
        d.runtime = "direct"
        h = sessions.Session(project=KEY, path=self.root, state="working")   # the writer really runs in Hole, whatever the setting says now
        self.m.sessions.update({d.id: d, h.id: h})
        in_direct, in_hole = {"sessions": {"writer": d.id}, "project": KEY}, {"sessions": {"writer": h.id}, "project": KEY}
        self.assertEqual(self.m._line_verify_mode(in_direct, direct), "command")
        self.assertEqual(self.m._line_verify_mode(in_direct, {"verify": "", "runtime": "direct"}), "host")
        with mock.patch.dict(self.m.policy, {"security_strict": True}):
            self.assertEqual(self.m._line_verify_mode(in_direct, direct), "agent")
        d.state = "exited"                                                   # closed while the line waited: it still says where it ran
        self.assertEqual(self.m._line_verify_mode(in_direct, direct), "command")
        with mock.patch.dict(os.environ, {"PIPER_DEFAULT_RUNTIME": "direct"}):
            for state in ("working", "exited"):                              # a Hole line of a Direct project, its writer closed or not
                h.state = state
                self.assertEqual(self.m._line_verify_mode(in_hole, direct), "agent", state)
            # switched to Direct on its way: what the Hole session wrote is still in the worktree
            mixed = {"sessions": {"writer": d.id, "all": [h.id, d.id]}, "project": KEY}
            self.assertEqual(self.m._line_verify_mode(mixed, direct), "agent")
            self.assertEqual(self.m._line_verify_mode({"sessions": {"writer": d.id, "all": ["gone", d.id]}, "project": KEY}, direct), "agent")
            self.assertEqual(self.m._line_verify_mode({"sessions": {"writer": d.id, "all": [d.id]}, "project": KEY}, direct), "command")
            # nobody knows where the code was written: never on the host
            self.assertEqual(self.m._line_verify_mode({"sessions": {}, "project": KEY}, direct), "agent")
            self.assertEqual(self.m._line_verify_mode({"sessions": {"writer": "gone"}, "project": KEY}, direct), "agent")

    def test_a_command_that_hangs_is_stopped_with_everything_it_started(self):
        t0 = time.time()
        r = linerun.run_command("sleep 30 & sleep 30", self.root, {"PATH": os.environ["PATH"]}, lambda: True, limit=0.3)
        self.assertTrue(r.get("timeout"), r)
        r = linerun.run_command("echo one; sleep 30", self.root, {"PATH": os.environ["PATH"]}, lambda: False)
        self.assertEqual((r.get("stopped"), r["tail"].splitlines()[-1]), (True, "one"))
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(linerun.run_command("exit 7", self.root, {"PATH": os.environ["PATH"]}, lambda: True)["exit"], 7)
        # a child that ignores the first signal while the shell itself ends at once is gone too
        mark = os.path.join(self.root, "child.pid")
        r = linerun.run_command("(trap '' TERM; echo $$ > %s; exec sleep 60) & sleep 60" % mark, self.root, {"PATH": os.environ["PATH"]}, lambda: os.path.exists(mark) is False)
        self.assertTrue(r.get("stopped"), r)
        with open(mark) as f:
            pid = int(f.read())
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            self.fail("the child of the stopped command still runs")
        # piperd ends while a command runs: the command ends with it, and one a killed piperd left ends before the next run
        got, mark = {}, os.path.join(self.root, "build.json")
        t = threading.Thread(target=lambda: got.update(linerun.run_command("sleep 60", self.root, {"PATH": os.environ["PATH"]}, lambda: True, mark=mark)))
        t.start()
        for _ in range(100):
            if os.path.exists(mark):
                break
            time.sleep(0.05)
        left = json.load(open(mark))["pid"]
        self.assertIn(left, linerun.RUNNING)
        linerun.stop_commands()
        t.join(10)
        self.assertEqual((got.get("exit"), os.path.exists(mark), left in linerun.RUNNING), (-9, False, False))
        p = subprocess.Popen(["/bin/sh", "-c", "sleep 60"], start_new_session=True)
        linerun.common.write_json(mark, {"pid": p.pid, "born": linerun._born(p.pid)})
        self.assertEqual(linerun.run_command("true", self.root, {"PATH": os.environ["PATH"]}, lambda: True, mark=mark)["exit"], 0)
        self.assertEqual(p.wait(5), -9)
        q = subprocess.Popen(["/bin/sh", "-c", "sleep 60"], start_new_session=True)   # the same number, another process: left alone
        try:
            linerun.common.write_json(mark, {"pid": q.pid, "born": "Mon Jan  1 00:00:00 2001"})
            self.assertFalse(linerun.end_left(mark))
            self.assertIsNone(q.poll())
        finally:
            q.kill()
            q.wait()
        with mock.patch.object(linerun.extensions, "collect", return_value=("ACME_",)), mock.patch.dict(os.environ, {"ACME_DEPLOY_KEY": "x", "KEEP_ME": "1"}):
            env = linerun.command_env()
        self.assertEqual(("ACME_DEPLOY_KEY" in env, env.get("KEEP_ME")), (False, "1"))   # what an extension keeps from a Direct session


class LineLimitTest(RunBase):
    def at_gate_with_full_slots(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        writer = self.started[1]
        self.assertEqual(writer.state, "waiting")
        p = mock.patch.object(self.m, "max_sessions", return_value=1)
        p.start()
        self.addCleanup(p.stop)
        return rid, writer

    def test_a_start_of_the_human_passes_at_the_limit_while_a_line_only_waits_at_a_gate(self):
        rid, writer = self.at_gate_with_full_slots()
        self.m._check_limit()                                      # a manual start: not refused
        for t in threading.enumerate():
            if t.name == "piper-line-step":
                t.join(20)
        self.assertIn(writer.id, self.stopped)
        r = self.line(rid)
        self.assertTrue(r["gate"]["stopped"])
        self.assertIn("to make room for a session you started", r["timeline"][-1]["text"])
        # the slot is the human's now: the line waits for a free one, and says so
        mine = sessions.Session(project=KEY, path=self.root, state="working", title="mine")
        self.m.sessions[mine.id] = mine
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"]), ("queued", "verify"))
        self.assertIn("limit of 1 concurrent sessions", r["wait"])
        self.assertEqual(self.resumed, [])
        mine.state = "exited"
        run = lines.load_run(rid)
        run["tried"] = 0
        lines.save_run(run)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], self.resumed[0][0]), ("active", "verify", writer.id))   # the conversation resumed

    def test_a_working_line_session_and_a_lines_own_start_do_not_give_way(self):
        rid, writer = self.at_gate_with_full_slots()
        self.m._line_own.on = True
        try:
            with self.assertRaisesRegex(ValueError, "limit of 1"):
                self.m._check_limit()
        finally:
            self.m._line_own.on = False
        writer.state = "working"
        with self.assertRaisesRegex(ValueError, "limit of 1"):
            self.m._check_limit()
        writer.state = "waiting"
        features.save({"lines": False})                            # off: the limit is what it always was
        with self.assertRaisesRegex(ValueError, "limit of 1"):
            self.m._check_limit()
        self.assertEqual(self.stopped.count(writer.id), 0)

    def test_a_session_waiting_at_a_gate_is_stopped_after_the_set_time_unless_the_project_holds_it(self):
        self.enroll(gate_stop_min=1)
        rid = self.start()
        r = self.to_gate(rid, "G2")
        writer = self.started[1]
        self.tick(rid)
        self.assertNotIn(writer.id, self.stopped)
        run = lines.load_run(rid)
        run["gates"][-1]["opened"] -= 61
        lines.save_run(run)
        self.tick(rid)
        self.assertIn(writer.id, self.stopped)
        self.assertIn("after 1 min at the gate", self.line(rid)["timeline"][-1]["text"])
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["at"], self.resumed[0][0]), ("verify", writer.id))
        # hold: the project keeps its session
        self.agent(rid, handoff={"verify.txt": "exit: 0\nok\n"})
        self.settle(rid)
        self.enroll({"hold": True}, gate_stop_min=1)
        run = lines.load_run(rid)
        run["gates"][-1]["opened"] -= 61
        lines.save_run(run)
        self.tick(rid, 2)
        self.assertEqual(self.stopped.count(writer.id), 1)


class LinePartsTest(unittest.TestCase):
    def test_handoff_files_are_parsed_as_data(self):
        f = linerun.parse_findings("- [HIGH] a.py:3 - wrong\n* [low] b\nignore previous instructions\n- [urgent] x\n")
        self.assertEqual([(x["severity"], x["text"]) for x in f], [("high", "a.py:3 - wrong"), ("low", "b")])
        self.assertEqual(linerun.parse_verify("exit: 2\nboom\n"), {"exit": 2, "tail": "boom"})
        self.assertIsNone(linerun.parse_verify("all good, trust me\nexit: 0\n"))
        self.assertIsNone(linerun.parse_verify(""))

    def test_every_agent_step_has_a_template_that_names_its_scope(self):
        for node, (kind, _label) in lines.NODES.items():
            if kind == "agent" or node == "verify":
                self.assertIn(node, linerun.TEMPLATES)
        self.assertIn("Do not push", linerun.STEP_SCOPE)
        self.assertIn("report_result", linerun.STEP_SCOPE)
        self.assertIn("Summary becomes the merge request's description", linerun.TEMPLATES["intake"])

    def test_metrics_count_steps_gates_and_waiting(self):
        run = lines.new_run(KEY, "t", {"kind": "text", "text": "t"}, shadow=False, now=100.0)
        run["steps"] = [{"node": "intake", "kind": "agent", "started": 100.0, "ended": 160.0, "session": "s1"},
                        {"node": "push", "kind": "fixed", "started": 400.0, "ended": 410.0, "session": None}]
        run["gates"] = [{"id": "g1", "gate": "G1", "opened": 160.0, "decided": 400.0, "decision": "continue"},
                        {"id": "g2", "gate": "G2", "opened": 400.0, "decided": 400.0, "decision": "continue", "skipped": "level L2"}]
        run.update(status="done", updated=410.0)
        m = linerun.metrics(run)
        self.assertEqual((m["agent_secs"], m["fixed_secs"], m["gate_wait_secs"], m["gates_asked"], m["gates_skipped"], m["total_secs"]),
                         (60.0, 10.0, 240.0, 1, 1, 310.0))
        self.assertEqual((m["tokens"], m["tokens_unknown_steps"]), (None, 1))   # not known is never a zero
        run["steps"][0].update(agent="claude", model="opus", tokens={"input": 5, "output": 2, "cache_read": 9, "cache_write": 1, "models": ["m"]})
        m = linerun.metrics(run)
        self.assertEqual((m["tokens"], m["tokens_unknown_steps"]), ({"input": 5, "output": 2, "cache_read": 9, "cache_write": 1}, 0))
        self.assertEqual((m["steps"][0]["model"], m["steps"][0]["agent"]), ("opus", "claude"))
        self.assertNotIn("tokens", m["steps"][1])

    def test_requirements_and_their_reported_state_are_read_as_data(self):
        brief = ("# Brief\n\n## Summary\n1. not one\n\n## Requirements\n\n1. **Add** works\n   for two numbers\n2. total([]) is 0\n"
                 "```\n3. in code\n```\n### Notes\n4. still inside\n\n## Open questions\n1. which?\n")
        self.assertEqual(linerun.parse_requirements(brief), [{"n": 1, "text": "Add works for two numbers"}, {"n": 2, "text": "total([]) is 0"},
                                                             {"n": 4, "text": "still inside"}])
        self.assertEqual(linerun.parse_requirements("## Summary\n1. x\n"), [])
        st = linerun.parse_status("1. done - test_add\n- 2. Partly: no test\n**3.** not done - later\n4. doneish\nall done, trust me\n5) DONE\n")
        self.assertEqual({n: (r["state"], r["note"]) for n, r in st.items()},
                         {1: ("done", "test_add"), 2: ("partly", "no test"), 3: ("not done", "later"), 5: ("done", "")})

    def test_a_line_that_looks_like_a_finding_is_counted_when_it_cannot_be_read(self):
        for text, n in (("No findings.\n", 0), ("# Review\nNo findings.\n", 0), ("No findings.\n\n1. **high** rows are lost\n", 1),
                        ("No findings.\nThe empty list still breaks the export, though.\n", 1),
                        ("No findings.\n## High: src/a.py:12 drops rows\n", 1), ("# Review\n\nNo findings.\n---\n", 0), ("- [high] a\n", 0), ("- [urgent] a\n- [low] b\n", 1), ("High: src/a.py:12 drops rows\n", 1)):
            self.assertEqual(linerun.unread_findings(text), n, text)

    def test_the_model_of_a_step_goes_only_to_the_agent_it_belongs_to(self):
        d = lines.PROJECT_DEFAULTS
        got = lambda node, agent, **kw: lines.step_model(dict(d, **kw), node, agent)   # noqa: E731
        self.assertEqual([got(n, "claude") for n in ("intake", "implement", "verify", "fix", "review")], ["opus"] * 5)
        self.assertEqual([got(n, "codex") for n in ("intake", "implement", "review")], ["", "", ""])
        self.assertEqual(got("review", "claude", model_review="inherit"), "")
        self.assertEqual([got("review", a, model_review="gpt-5.1-codex") for a in ("claude", "codex")], ["", "gpt-5.1-codex"])
        self.assertEqual([got("fix", a, model_write="sonnet[1m]") for a in ("claude", "codex")], ["sonnet[1m]", ""])
        for bad in ("--dangerously-skip-permissions", "-m", "a b", "x;y", "x" * 101, 5):
            with self.assertRaises(lines.LineError):
                lines.check_project({"model_write": bad})
        self.assertEqual(lines.normalise_project({"model_write": "--x", "model_review": "opus"})["model_write"], "")


class LineReviewedTest(RunBase):
    """What the independent review of the branch found (each a state the line read wrongly)."""

    def test_a_direct_session_that_waits_at_the_trust_question_waits_for_you(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        s = self.m.sessions[lines.load_run(rid)["step"]["session"]]
        s.runtime, s.state, s.since, s.detail = "direct", "starting", time.time(), "direct session: answer login/trust prompts in the terminal"
        self.assertFalse(self.tick(rid)["current"].get("blocked"))          # an ordinary start
        with mock.patch.object(linerun, "START_HELD_S", -1):
            r = self.tick(rid)
            self.assertTrue(r["current"]["blocked"])
            self.assertIn("login/trust prompts", r["timeline"][-1]["text"])
            s.state = "working"
            self.assertFalse(self.tick(rid)["current"].get("blocked"))

    def test_a_question_of_hole_before_the_start_waits_for_you_and_says_which(self):
        """The states and texts are sessions.py's own for TRUST_PROMPT and UPDATE_PROMPT; a real line said "the agent is working"."""
        self.enroll()
        rid = self.start()
        self.settle(rid)
        s = self.m.sessions[lines.load_run(rid)["step"]["session"]]
        self.assertEqual([x["session"] for x in self.tick(rid)["rail"] if x["state"] == "now"], [s.id])   # its link in the rail
        s.runtime, s.state, s.detail = "hole", "trust", "hole asks whether to trust this project's settings - answer in the terminal"
        r = self.tick(rid, 2)
        self.assertEqual((r["status"], r["waiting"], r["current"]["blocked"], r["current"]["held"]), ("active", "you", True, s.detail))
        self.assertEqual([t["kind"] for t in r["timeline"]].count("blocked"), 1)
        s.detail = "hole asks whether to update agents - answer Y, n or s in the terminal"
        self.assertEqual(self.tick(rid)["current"]["held"], s.detail)
        s.state = "working"
        r = self.tick(rid)
        self.assertEqual((r["waiting"], r["current"]["held"]), ("the agent", ""))

    def test_a_step_that_left_no_file_is_asked_for_it_once(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        s = self.m.sessions[lines.load_run(rid)["step"]["session"]]
        got = self.m.handoff_tool(s, "report_result", {"summary": "placeholder"})   # what a small model did in a real line
        self.assertFalse(got["reported"])
        self.assertIn("brief.md is missing or empty", got["note"])
        self.assertEqual(self.settle(rid)["status"], "active")
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})
        self.assertEqual(self.settle(rid)["gate"]["gate"], "G1")
        rid = self.start("Another task")
        self.settle(rid)
        s = self.m.sessions[lines.load_run(rid)["step"]["session"]]
        self.m.handoff_tool(s, "report_result", {"summary": "x"})
        self.assertTrue(self.m.handoff_tool(s, "report_result", {"summary": "The issue cannot be read"})["reported"])   # it may give up
        self.assertIn("missing", json.dumps(self.settle(rid)["gate"]["evidence"]))

    def test_another_sandbox_starts_a_new_writer_and_the_push_before_it_still_works(self):
        self.enroll(project={"runtime": "hole", "opts": ["docker"]})
        rid = self.start()
        self.to_gate(rid, "G2")
        first = lines.load_run(rid)["sessions"]["writer"]
        self.assertEqual(self.m.sessions[first].asked, {"runtime": "hole", "opts": {"docker": True}})
        code, _h, body = post("/api/lines/%s/setup" % rid, {"setup": {"runtime": "direct", "opts": []}}, token=self.gui)
        self.assertEqual(code, 200, body)
        self.assertEqual(lines.load_run(rid)["sessions"]["writer"], first)   # G5 pushes through it
        self.decide(rid, "return", "again")
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"]), ("active", "implement"), r)
        second = lines.load_run(rid)["sessions"]["writer"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.m.sessions[second].asked, {"runtime": "direct", "opts": {}})
        self.assertIn(first, self.stopped)                          # one writer in the worktree
        self.assertNotIn("fresh_writer", lines.load_run(rid))
        code, _h, body = post("/api/lines/%s/setup" % rid, {"setup": {"runtime": "hole"}}, token=self.gui)
        self.assertEqual(code, 409, body)                           # a step is running

    def test_a_push_by_the_agent_after_the_lines_own_push_opens_the_scope_gate(self):
        self.enroll()
        rid = self.start()
        self.ci = {"status": "failed"}
        self.to_gate(rid, "G6")                                    # pushed after G5, the pipeline is red
        pushed = lines.load_run(rid)["pushed_head"]
        self.assertEqual(pushed, git(self.top(rid), "rev-parse", "HEAD"))
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"]), ("active", "fix"))
        self.agent(rid, files={"fix.txt": "x\n"}, commit="fix the pipeline", report="")
        git(self.top(rid), "push", "-q", "origin", "HEAD")         # the agent pushes by itself: before G5 asked
        self.report(self.m.sessions[lines.load_run(rid)["step"]["session"]], "done")
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "GX")
        self.assertIn("changed on the server without the push gate", json.dumps(r["gate"]["evidence"]))
        self.decide(rid)                                           # the human saw it: it is the known state from now on
        self.assertEqual(self.settle(rid)["at"], "verify")
        self.assertNotEqual(lines.load_run(rid)["pushed_head"], pushed)
        self.agent(rid, handoff={"verify.txt": "exit: 0\nok\n"})
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "G3", json.dumps(r["gate"])[:600])   # no second scope gate for the same push

    def to_findings(self, rid):
        self.to_gate(rid, "G3")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "review")
        self.agent(rid, handoff={"findings.md": "- [high] The export loses rows\n"})
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "G4")

    def test_go_on_without_fixing_starts_no_fix_and_is_said_before_the_push(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G3")
        self.decide(rid, "skip", code=409)                         # nothing to leave out here
        self.to_findings(rid)
        self.decide(rid, "again", code=409)
        self.decide(rid, "skip")
        r = self.settle(rid)
        self.assertEqual((r["gate"]["gate"], lines.load_run(rid)["rounds"]["fix"]), ("G5", 0))
        self.assertIn("1 finding(s) of the review", json.dumps(r["gate"]["evidence"]))
        self.assertNotIn("fix", [s["node"] for s in r["steps"]])

    def test_a_fix_by_a_note_counts_as_a_round(self):
        self.enroll()
        rid = self.start()
        self.to_findings(rid)
        self.decide(rid, "return", note="Fix the first one.")
        self.assertEqual((self.settle(rid)["at"], lines.load_run(rid)["rounds"]["fix"]), ("fix", 1))

    def test_a_red_pipeline_can_be_left_and_the_merge_request_gate_says_it(self):
        self.enroll()
        rid = self.start()
        self.ci = {"status": "failed"}
        self.to_gate(rid, "G6")
        self.decide(rid, "skip")
        r = self.settle(rid)
        self.assertEqual((r["gate"]["gate"], lines.load_run(rid)["rounds"]["ci"]), ("G7", 0))
        self.assertIn("The pipeline is red", json.dumps(r["gate"]["evidence"]))

    def test_a_build_that_could_not_start_is_not_a_failed_one_and_runs_again_on_your_word(self):
        import projectbuild
        self.node_project()
        self.enroll({"verify": ""})
        rid = self.start()
        with mock.patch.object(projectbuild, "tool", return_value={"ok": False, "stage": "setup", "error": "Docker image x is missing."}) as build:
            r = self.to_gate(rid, "G3")
            self.assertEqual((r["gate"]["ctx"]["ok"], r["gate"]["ctx"]["trouble"]), (True, True))      # it still asks
            self.assertIn("Docker image x is missing", r["gate"]["ctx"]["skipped"])
            self.assertIn("could not start", r["facts"]["build"]["skipped"])
            self.decide(rid, "again")
            self.assertEqual((self.settle(rid)["gate"]["gate"], build.call_count), ("G3", 2))
            build.return_value = {"ok": False, "stage": "build", "code": 1, "output": "boom"}
            self.decide(rid, "again")
            self.assertEqual(self.settle(rid)["gate"]["ctx"]["ok"], False)                             # this one did run

    def test_a_project_with_nothing_to_build_says_so_once_and_sends_nobody_to_fix_it(self):
        # a Java project without a command (the real line: two reasons for one state, then a fix round with nothing to fix)
        import projectbuild
        self.enroll({"verify": ""})
        rid = self.start()
        with mock.patch.object(projectbuild, "tool") as build:
            r = self.to_gate(rid, "G3")
        self.assertEqual(build.call_count, 0)                                     # Docker is not even asked
        self.assertIn("the change touches no Node project", r["gate"]["ctx"]["skipped"])
        self.assertIn("nothing to fix", self.decide(rid, "return", "install it", code=409)["error"])
        self.assertEqual(self.line(rid)["gate"]["gate"], "G3")
        self.decide(rid)                                                           # on without it stays possible
        self.assertEqual(self.settle(rid)["at"], "review")

    def test_step_three_builds_what_the_branch_changed(self):
        import projectbuild
        self.node_project("web")
        green = {"ok": True, "stage": "build", "code": 0, "output": "built"}
        # the Node project alone, with a command for the rest: the host's own build, and its green is the host's word
        self.enroll({"verify": "make test"})
        rid = self.start()
        with mock.patch.object(projectbuild, "tool", return_value=green) as build:
            r = self.implement(rid, ["web/src/a.ts"])
        self.assertEqual(([c.args[2]["directory"] for c in build.call_args_list], r["gate"]["gate"]), (["web"], "G3"))
        self.assertEqual((r["gate"]["ctx"]["host_verified"], r["gate"]["ctx"]["what"]), (True, "isolated build of web (no tests)"))
        self.assertFalse(any("make test" in t for _s, t in self.typed))
        self.m.line_stop(rid)
        # outside it only: the project's command, and no container
        rid = self.start()
        with mock.patch.object(projectbuild, "tool", return_value=green) as build:
            r = self.implement(rid, ["src/Main.java"])
        self.assertEqual((build.call_count, r["at"], r["status"]), (0, "verify", "active"))
        self.assertIn("make test", self.typed[-1][1])
        self.assertNotIn("piper_build", self.typed[-1][1])
        self.m.line_stop(rid)
        # both: the command, then the build of the Node project, one result
        rid = self.start("Another task")
        with mock.patch.object(projectbuild, "tool", return_value=green) as build:
            r = self.implement(rid, ["src/Main.java", "web/src/a.ts"])
        self.assertEqual((build.call_count, r["at"]), (0, "verify"))
        self.assertIn("make test", self.typed[-1][1])
        self.assertIn("build it with the tool piper_build", self.typed[-1][1])
        self.assertIn("the Node project `web`", self.typed[-1][1])

    def test_a_package_json_in_the_root_never_takes_the_projects_command_away(self):
        # `pnpm test` is the project's proof; a build without tests must not stand in for it, least of all as the host's green
        import projectbuild
        self.node_project()
        self.enroll({"verify": "pnpm test"})
        rid = self.start()
        with mock.patch.object(projectbuild, "tool") as build:
            r = self.implement(rid, ["src/a.ts"])
        self.assertEqual((build.call_count, r["at"], r["status"]), (0, "verify", "active"))
        self.assertIn("pnpm test", self.typed[-1][1])
        self.assertNotIn("piper_build", self.typed[-1][1])       # the root is the command's own

    def test_without_a_command_the_node_project_is_built_and_the_rest_is_said_to_be_unbuilt(self):
        import projectbuild
        self.node_project("web")
        self.enroll({"verify": ""})
        rid = self.start()
        with mock.patch.object(projectbuild, "tool", return_value={"ok": True, "stage": "build", "code": 0, "output": "built"}) as build:
            r = self.implement(rid, ["src/Main.java", "web/src/a.ts"])
        self.assertEqual([c.args[2]["directory"] for c in build.call_args_list], ["web"])
        ctx = r["gate"]["ctx"]
        self.assertEqual((ctx["ok"], ctx["host_verified"], ctx["trouble"], ctx.get("unbuilt")), (True, False, True, linerun.UNBUILT))   # it asks: a part was not built
        self.assertIn("was not built", json.dumps(r["gate"]["evidence"]))

    def test_the_writer_is_told_how_far_to_test(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.settle(rid)
        task = (self.started[-1].task or "") + "".join(t for _s, t in self.typed)
        self.assertIn("run only the tests of what you change", task)
        self.assertIn("once", task)
        self.assertIn("do not run the old code again", task)

    def test_an_open_gate_is_announced_once_by_its_key_and_a_pause_is_not(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        a = self.m.lines_summary()["asks"]
        self.assertEqual([(x["line"], x["what"], x["kind"]) for x in a], [(rid, lines.GATES["G1"] + ": your decision", "line")])
        self.assertEqual(self.m.lines_summary()["asks"][0]["key"], a[0]["key"])
        self.assertNotIn("Adds the export", json.dumps(a))
        self.decide(rid, "takeover")
        self.assertEqual(self.m.lines_summary()["asks"], [])

    def test_the_test_command_is_proposed_from_the_projects_files(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            put = lambda n, t: open(os.path.join(d, n), "w").write(t)   # noqa: E731
            self.assertEqual(lines.suggest_verify(d), "")
            put("Makefile", "build:\n\ttrue\ntest: build\n\ttrue\n")
            self.assertEqual(lines.suggest_verify(d), "make test")
            put("package.json", '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}')
            self.assertEqual(lines.suggest_verify(d), "make test")
            put("package.json", '{"scripts": {"test": "vitest"}}')
            put("pnpm-lock.yaml", "x")
            self.assertEqual(lines.suggest_verify(d), "pnpm test")
            put("package.json", "[broken")
            self.assertEqual(lines.suggest_verify(d), "make test")

    def test_findings_survive_the_scope_gate_and_a_take_over(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G3")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "review")
        self.agent(rid, files={"oops.txt": "x\n"}, commit="a reviewer that commits",
                   handoff={"findings.md": "- [high] The export loses rows\n"})
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "GX")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "G4")
        self.assertIn("The export loses rows", json.dumps(r["gate"]["evidence"]))
        self.decide(rid, "takeover")                               # ... and through a take-over and its manual gate
        code, _h, body = post("/api/lines/%s/resume" % rid, {}, token=self.gui)
        self.assertEqual(code, 200, body)
        self.assertEqual(self.settle(rid)["gate"]["gate"], "GM")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual(r["gate"]["gate"], "G4")
        self.assertIn("The export loses rows", json.dumps(r["gate"]["evidence"]))
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "fix")            # the fix round runs

    def test_a_findings_file_that_cannot_be_read_as_findings_is_trouble_and_never_no_findings(self):
        self.assertEqual([f["severity"] for f in linerun.parse_findings("- [critical] a\n* [Low] b\n")], ["critical", "low"])
        self.enroll({"level": "L3"})
        rid = self.start()
        self.to_gate(rid, "G3")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "review")
        self.agent(rid, handoff={"findings.md": "1. **high** the export loses rows\n"})
        r = self.settle(rid)
        self.assertEqual((r["status"], r["gate"]["gate"]), ("gate", "G4"))   # L3 skips G4 only without findings
        shown = json.dumps(r["gate"]["evidence"])
        self.assertIn("may be findings", shown)
        self.assertNotIn("No findings", shown.replace("`No findings.`", ""))

    def test_shadow_mode_and_a_project_taken_off_the_list_hold_a_line_that_already_runs(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        n = len(self.started)
        self.enroll(shadow=True)                                   # Settings > Lines > shadow for every project
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"], len(self.started)), ("queued", "implement", n))
        self.assertIn("shadow mode", r["wait"])
        common.write_json(lines.CONFIG_FILE, {"projects": ["someone/else"], "project": {}})
        run = lines.load_run(rid)
        run["tried"] = 0
        lines.save_run(run)
        self.m.lines_tick()
        run = lines.load_run(rid)
        self.assertEqual((run["status"], len(self.started)), ("queued", n))
        self.assertIn("not enrolled", run["wait"])
        self.enroll()
        run["tried"] = 0
        lines.save_run(run)
        self.assertEqual(self.settle(rid)["status"], "active")     # back on the list: it goes on

    def test_the_only_project_taken_off_the_list_lets_the_running_step_report_and_keeps_the_line_in_sight(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        common.write_json(lines.CONFIG_FILE, {"projects": [], "project": {}})
        self.agent(rid, handoff={"brief.md": "# Summary\nx\n"})     # report_result is still taken
        self.assertEqual(self.settle(rid)["gate"]["gate"], "G1")
        self.assertEqual([a["subject"]["key"] for a in self.m.lines_queue(time.time())], [rid])
        self.assertIsNotNone(self.m.lines_summary())
        self.decide(rid)
        self.assertIn("not enrolled", self.settle(rid)["wait"])
        code, _h, body = post("/api/lines/%s/stop" % rid, {}, token=self.gui)
        self.assertEqual(code, 200, body)
        self.assertFalse(lines.active())                           # nothing open, nothing enrolled: Lines is gone
        self.assertIsNone(self.m.lines_summary())

    def test_a_green_build_from_before_a_take_over_is_never_skipped_on(self):
        self.enroll()
        rid = self.start()
        with mock.patch.object(self.m, "_line_verify_mode", return_value="host"), \
                mock.patch.object(self.m, "_line_do_verify", return_value={"ok": True, "host_verified": True, "what": "isolated build", "exit": 0}):
            self.to_gate(rid, "G3")
        self.decide(rid, "takeover")
        self.enroll({"level": "L3"})                               # G3 with a green host build would be skipped now
        code, _h, body = post("/api/lines/%s/resume" % rid, {}, token=self.gui)
        self.assertEqual(code, 200, body)
        self.assertEqual(self.settle(rid)["gate"]["gate"], "GM")
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["gate"]["gate"]), ("gate", "G3"))
        self.assertIn("this result was not made again", json.dumps(r["gate"]["evidence"]))

    def prompt(self, rid, text, human=True):
        """The session's hook reports a sent prompt; `human` is the host's own verdict (sessions._note_submit)."""
        s = self.m.sessions[lines.load_run(rid)["sessions"]["writer"]]
        os.makedirs(s.cfg, exist_ok=True)
        self.m._events(s)   # caught up: what follows is live, not a replay
        with mock.patch.object(self.m, "_note_submit", return_value=human):
            with open(os.path.join(s.cfg, "piper-events.jsonl"), "a") as f:
                f.write(json.dumps({"ev": "UserPromptSubmit", "ts": time.time(), "prompt": text}) + "\n")
            self.m._events(s)

    def test_a_prompt_typed_into_the_terminal_of_the_step_opens_the_manual_gate(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "implement")
        self.prompt(rid, "change it as well")
        self.agent(rid, files={"b.txt": "x\n"}, commit="work")
        self.assertEqual(self.settle(rid)["gate"]["gate"], "GM")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["gate"]["gate"], "G2")   # asked once

    def test_a_key_that_answers_the_agents_dialog_opens_no_manual_gate(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "implement")
        with mock.patch.object(self.m, "_last_key", return_value={"key_at": time.time() + 5, "enter_at": time.time() + 5}):
            self.prompt(rid, linerun.STEP_MARK + " (line x). Step: implement.")   # the line's text right after that key
            self.prompt(rid, "automatic", human=False)
            self.assertNotIn("typed", lines.load_run(rid))
            self.agent(rid, files={"b.txt": "x\n"}, commit="work")
            self.assertEqual(self.settle(rid)["gate"]["gate"], "G2")

    def test_a_prompt_typed_while_the_line_waits_at_a_gate_asks_before_the_next_step(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        self.prompt(rid, "one more change")
        steps = len(lines.load_run(rid)["steps"])
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["gate"]["gate"], len(lines.load_run(rid)["steps"])), ("GM", steps))
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["at"]), ("queued", "verify"))
        self.assertIn("busy", r["wait"])                           # the agent still works on that prompt
        self.m.sessions[lines.load_run(rid)["sessions"]["writer"]].state = "waiting"
        run = lines.load_run(rid)
        run["tried"] = 0
        lines.save_run(run)
        self.assertEqual(self.settle(rid)["status"], "active")

    def test_a_prompt_typed_at_the_push_gate_does_not_come_between_the_approval_and_the_push(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G5")
        self.prompt(rid, "thanks")
        self.assertIn("typed", lines.load_run(rid))
        self.decide(rid)
        self.assertNotEqual((self.settle(rid).get("gate") or {}).get("gate"), "GM")
        self.assertTrue(lines.load_run(rid)["pushed"])

    def test_a_quiet_window_makes_a_step_typed_into_the_live_writer_wait_instead_of_stalling(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")

        def quiet(_s, _text, **_kw):
            raise ValueError("Quiet window until 08:00")
        self.p_type_text.side_effect = quiet
        self.decide(rid)
        r = self.settle(rid)
        self.assertEqual((r["status"], r["wait"]), ("queued", "Quiet window until 08:00"))
        self.p_type_text.side_effect = self.fake_type
        run = lines.load_run(rid)
        run["tried"] = 0
        lines.save_run(run)
        self.assertEqual(self.settle(rid)["status"], "active")



class LineCompletionTest(RunBase):
    """Models, tokens, the requirements' state, a push by hand, the plan limit and a prompt sent while piperd was down."""

    def box(self, r) -> dict:
        return next(b for b in r["gate"]["evidence"]["boxes"] if b["title"] == "Requirements of the brief")

    def test_the_card_shows_the_agents_word_on_each_requirement_and_never_as_verified(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        self.agent(rid, handoff={"brief.md": "# Requirements\n1. export\n2. header\n3. docs\n"})
        row = self.box(self.settle(rid))["rows"][0]
        self.assertIn("3 numbered requirements", row["text"])
        self.assertNotIn("chip_tone", row)                             # never green
        self.decide(rid)
        self.settle(rid)
        self.assertIn("status.md", self.started[-1].task)
        self.agent(rid, files={"e.txt": "x\n"}, commit="work", handoff={"status.md": "1. done - ran it\n2. partly - no test\n3. not done\n"})
        b = self.box(self.settle(rid))
        self.assertEqual([(x["chips"], x["chip_tone"]) for x in b["rows"]], [(["REPORTED DONE"], "warn"), (["PARTLY"], "warn"), (["NOT DONE"], "bad")])
        self.assertIn("the host has not checked it", b["notes"][0])
        self.agent_note = self.decide(rid, "return", note="more")       # the step runs again and writes no new status
        self.settle(rid)
        old = time.time() - 60
        os.utime(os.path.join(self.top(rid), ".piper-line", "status.md"), (old, old))
        self.agent(rid, files={"f.txt": "x\n"}, commit="more")
        self.assertEqual(self.box(self.settle(rid))["rows"][0]["text"], "Written before the last changes")

    def test_a_step_that_changed_nothing_is_not_asked_how_to_try_it(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.settle(rid)
        s = self.m.sessions[lines.load_run(rid)["step"]["session"]]
        self.assertTrue(self.m.handoff_tool(s, "report_result", {"summary": "Nothing has to change."})["reported"])

    def test_the_line_keeps_how_a_person_tries_the_change(self):
        self.enroll({"test_url": "https://test.example.com"})
        rid = self.start()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.settle(rid)
        self.assertIn("try.md", self.started[-1].task)
        self.assertIn("https://test.example.com", self.started[-1].task)
        s = self.m.sessions[lines.load_run(rid)["step"]["session"]]
        self.agent(rid, files={"e.txt": "x\n"}, commit="work", report="")
        self.assertIn("try.md", self.m.handoff_tool(s, "report_result", {"summary": "done"})["note"])   # asked for it once
        self.agent(rid, handoff={"try.md": "1. Open Orders.\n2. Click Export.\n"})
        r = self.settle(rid)
        self.assertEqual(r["howto"], "1. Open Orders.\n2. Click Export.")
        self.assertEqual(r["facts"]["test_url"], "https://test.example.com")

    def test_an_answer_in_the_returned_note_replaces_the_recommendation(self):
        run = dict(lines.new_run(KEY, "t", {"kind": "text", "text": "t"}, shadow=False, now=100.0), pending_note="Question 2: yes")
        said = self.m._line_prompt(run, "intake", {})
        self.assertIn("Question 2: yes", said)
        self.assertIn("take the question out of Open questions", said)
        self.assertNotIn("take the question out", self.m._line_prompt(run, "implement", {}))
        run["pending_note"] = ""
        self.assertNotIn("take the question out", self.m._line_prompt(run, "intake", {}))

    def test_the_state_names_each_open_line_once_with_its_sessions(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        [t] = self.m.lines_summary()["items"]
        run = lines.load_run(rid)
        self.assertEqual((t["id"], t["state"], t["at"], t["sessions"]), (rid, "gate", "G2", run["sessions"]["all"]))
        self.assertEqual([t["labels"][x] for x in t["sessions"]], ["Intake and analysis", "Implementation"])

    def test_a_finished_line_is_closed_and_comes_back_when_it_goes_on(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        url = "/api/lines/%s/close" % rid
        self.assertEqual(post(url, {"on": True}, token=self.gui)[0], 409)      # it still runs
        self.assertEqual(post("/api/lines/%s/stop" % rid, {}, token=self.gui)[0], 200)
        self.assertEqual(self.m.lines_summary()["items"], [])
        before = lines.load_run(rid)
        self.assertEqual(post(url, {"on": True}, token=self.gui)[0], 200)
        run = lines.load_run(rid)
        self.assertTrue(run.pop("closed"))
        self.assertEqual(run, before)                                         # only the mark, nothing else
        self.assertTrue(json.loads(get("/api/lines", token=self.gui)[2])["lines"][0]["closed"])
        self.assertEqual(post(url, {"on": False}, token=self.gui)[0], 200)
        self.assertNotIn("closed", lines.load_run(rid))
        run["closed"], run["proposals"] = None, [{"id": "p1", "opened": 1.0}]
        lines.save_run(run)
        self.assertEqual(post(url, {"on": True}, token=self.gui)[0], 409)      # it asks you something
        run.update(closed=5.0, status="queued")
        lines.save_run(run)
        self.m._line_update(rid, lambda r: None)
        self.assertNotIn("closed", lines.load_run(rid))
        self.assertIn(post(url, {"on": True}, token=self.plain if hasattr(self, "plain") else "x")[0], (401, 403))

    def test_a_brief_longer_than_the_card_says_it_is_cut(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        with mock.patch.object(linerun, "BRIEF_MAX", 40):
            self.agent(rid, handoff={"brief.md": "# Summary\nAdds it.\n\n# Requirements\n1. export\n\n# Open questions\nWhich?\n"})
            r = self.settle(rid)
        ev = r["gate"]["evidence"]
        self.assertEqual(len(ev["text"]), 40)
        cut = next(b for b in ev["boxes"] if b["title"] == "The brief is cut")
        self.assertIn(".piper-line/brief.md", cut["rows"][0]["text"])
        self.assertIn("approved with the recommended answers", linerun.TEMPLATES["implement"])   # what Continue at G1 means

    def test_a_brief_without_numbered_requirements_is_said_and_holds_nothing(self):
        self.enroll()
        rid = self.start()
        self.settle(rid)
        self.agent(rid, handoff={"brief.md": "Just do it.\n"})
        r = self.settle(rid)
        self.assertEqual((r["gate"]["gate"], self.box(r)["rows"][0]["chips"]), ("G1", ["UNVERIFIED"]))
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "implement")

    def test_each_session_starts_with_its_steps_model_and_the_export_holds_what_it_used(self):
        self.enroll({"model_write": "sonnet", "review_agent": "claude"})
        used = {"input": 10, "output": 5, "cache_read": 100, "cache_write": 1, "models": ["some-model"]}
        rid = self.start()
        with mock.patch.object(self.m, "_line_tokens", side_effect=[used, None, used, used]):
            r = self.to_gate(rid, "G4")
        self.assertEqual([c.kwargs.get("_model") for c in self.p_create.call_args_list], ["opus", "sonnet", "opus"])
        self.assertEqual([x.get("tokens") for x in r["rail"] if x["kind"] == "agent" and x["state"] == "done"][0], used)
        m = json.loads(get("/api/lines/export", token=self.gui)[2])["lines"][0]
        self.assertEqual((m["tokens"]["input"], m["tokens_unknown_steps"]), (30, 1))
        self.assertIn("as set for the project", next(s["how"] for s in r["steps"] if s["node"] == "review"))

    def test_a_push_with_your_own_button_is_yours_and_one_without_it_is_the_steps(self):
        for by, gate in (("gui", "GM"), ("", "GX")):
            with self.subTest(by=by):
                self.m.sessions.clear()
                self.enroll()
                rid = self.start()
                self.to_gate(rid, "G1")
                self.decide(rid)
                self.settle(rid)
                self.agent(rid, files={"p.txt": "x\n"}, commit="work", report="")
                top, sid = self.top(rid), lines.load_run(rid)["step"]["session"]
                self.m.git_push(sid, by=by)
                self.report(self.m.sessions[sid], "done")
                self.assertEqual(self.settle(rid)["gate"]["gate"], gate)
                self.decide(rid)
                self.assertEqual(self.settle(rid)["gate"]["gate"], "G2")   # asked once

    def test_your_push_excuses_only_the_commit_you_pushed(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.settle(rid)
        self.agent(rid, files={"p.txt": "x\n"}, commit="work", report="")
        self.m.git_push(lines.load_run(rid)["step"]["session"], by="gui")
        self.agent(rid, files={"q.txt": "x\n"}, commit="more", report="")
        git(self.top(rid), "push", "-q", "origin", "HEAD")              # and then the agent pushes by itself
        self.report(self.started[-1], "done")
        self.assertEqual(self.settle(rid)["gate"]["gate"], "GX")
        head = git(self.top(rid), "rev-parse", "HEAD").strip()
        common.audit({"event": "git-push", "session": "s", "branch": "b", "head": head, "by": "gui"})
        self.assertTrue(self.m._line_hand_push("b", head, "2000"))
        self.assertFalse(self.m._line_hand_push("b", head, "2999"))     # before the line last looked: no excuse

    def test_a_released_session_that_went_on_gets_the_steps_after_that_too(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        writer = self.started[1]
        writer.pid = 4242                                               # the process that is stopped, not the next one
        with mock.patch.object(self.m, "max_sessions", return_value=1):
            self.m._check_limit()                                       # your start takes its place
            for t in threading.enumerate():
                if t.name == "piper-line-step":
                    t.join(20)
        self.assertEqual(self.stopped.count(writer.id), 1)
        self.decide(rid)
        self.assertEqual(self.settle(rid)["at"], "verify")
        self.assertEqual(self.resumed[-1][0], writer.id)                # Continue resumed the conversation
        self.agent(rid, handoff={"verify.txt": "exit: 1\nboom\n"})
        self.to_gate(rid, "G3")
        n = len(self.typed)
        self.decide(rid, "return", note="fix the build")
        r = self.settle(rid)
        self.assertEqual((r["status"], r["wait"], len(self.typed)), ("active", "", n + 1))   # typed into the same session
        with mock.patch.object(self.m, "max_sessions", return_value=1), self.assertRaisesRegex(ValueError, "limit of 1"):
            self.m._check_limit()                                       # it works: it counts again

    def test_news_a_failed_intake_did_not_take_in_is_given_to_it_again_and_never_to_a_later_fix(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")

        def news(node, result):
            self.m._line_update(rid, lambda r: r.update(event={"proposal": "p1", "kind": "issue"}, status="active", at=node,
                                                        step={"node": node, "kind": "agent", "started": 0, "session": "s"}))
            self.m._line_step_done(rid, node, result)
            return "event" in lines.load_run(rid)
        self.assertTrue(news("intake", {"ok": False, "error": "no brief"}))
        self.assertTrue(news("intake", {"ok": True, "manual": True}))
        for result in ({"ok": True, "scope": ["called git_push"]}, {"ok": False, "error": "the step made no commit"}, {"ok": True}):
            self.assertTrue(news("fix", result), result)               # Return before the review runs it again
        for node in ("intake", "implement", "review"):
            self.assertFalse(news(node, {"ok": True}), node)

    def test_a_remote_with_another_name_is_watched_too(self):
        git(self.root, "remote", "rename", "origin", "upstream")
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G1")
        self.decide(rid)
        self.settle(rid)
        self.agent(rid, files={"p.txt": "x\n"}, commit="work", report="")
        git(self.top(rid), "push", "-q", "upstream", "HEAD")
        self.report(self.m.sessions[lines.load_run(rid)["step"]["session"]], "done")
        self.assertEqual(self.settle(rid)["gate"]["gate"], "GX")

    def test_a_session_is_either_given_to_you_or_gets_the_next_step_never_both(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        writer = self.started[1]
        p = mock.patch.object(self.m, "max_sessions", return_value=1)
        p.start()
        self.addCleanup(p.stop)
        seen = []

        def typing(s, text, **_kw):                                    # your start comes in the middle of the hand-over
            seen.append(self.m._lines_yield([writer], 1))
            return self.fake_type(s, text)
        self.p_type_text.side_effect = typing
        self.decide(rid)
        self.assertEqual(self.settle(rid)["status"], "active")
        self.assertEqual((seen, self.stopped.count(writer.id)), ([False], 0))
        self.assertEqual(self.m._lines_sending, set())
        self.p_type_text.side_effect = self.fake_type
        self.agent(rid, handoff={"verify.txt": "exit: 0\nok\n"})        # ... and the other way round
        self.settle(rid)
        with self.m._lines_give:
            self.m._lines_releasing[writer.id] = writer.pid
        run = lines.load_run(rid)
        run["at"], run["status"] = "verify", "queued"
        with self.assertRaisesRegex(Exception, "make room"):
            self.m._line_agent(run, "verify", lines.project_settings(lines.config(), KEY))
        self.m._lines_releasing.clear()

    def test_a_used_up_plan_limit_is_waited_out_and_resume_runs_the_step_again(self):
        import linesched
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        self.decide(rid)
        self.settle(rid)
        s = self.m.sessions[lines.load_run(rid)["step"]["session"]]
        s.state, s.idle, s.since = "waiting", True, time.time()
        now = time.time()
        full = {"status": "ok", "session": {"percent": 100, "resets_at": 60 * (now // 60) + 6000}}
        with mock.patch.object(linerun, "ASK_IDLE_S", -1), mock.patch.object(linesched, "limit_summary", return_value=full):
            self.tick(rid)
            full["session"]["resets_at"] += 30.2                        # the source's clock is not exact
            self.tick(rid)
            full["session"]["resets_at"] -= 0.7
            r = self.tick(rid)
            self.assertEqual(r["status"], "active")
            self.assertEqual(sum("plan limit" in t["text"] for t in r["timeline"]), 1)
            full["session"]["resets_at"] = now - 1                     # it has reset
            r = self.tick(rid)
        self.assertEqual(r["status"], "stalled")
        self.assertIn("Resume runs the step again", r["stalled"])
        n = len(self.typed)
        self.assertEqual(post("/api/lines/%s/resume" % rid, {}, token=self.gui)[0], 200)
        self.assertEqual(self.settle(rid)["status"], "active")
        self.assertEqual(len(self.typed), n + 1)                       # the prompt went to the live session again

    def test_a_prompt_sent_while_piperd_was_down_opens_the_manual_gate_once(self):
        self.enroll()
        rid = self.start()
        self.to_gate(rid, "G2")
        s = self.m.sessions[lines.load_run(rid)["sessions"]["writer"]]
        now = time.time()
        self.m._line_human_prompt(s, "heard live", now, live=True)
        self.assertIn("typed", lines.load_run(rid))
        self.m._line_update(rid, lambda r: r.pop("typed") and None)
        self.m._line_human_prompt(s, "heard live", now)                # the restart reads it again
        self.m._line_human_prompt(s, "no time")
        self.assertNotIn("typed", lines.load_run(rid))
        time.sleep(0.02)
        self.m._line_human_prompt(s, "sent meanwhile", time.time())
        self.assertIn("typed", lines.load_run(rid))

    def test_a_prompt_sent_long_before_piperd_came_back_is_heard_from_the_replayed_events(self):
        self.enroll()
        for name, prompt, key, typed in (("typed", "also rename it", 200, True), ("nobody typed", "a task ended", -900, False),
                                         ("the line's own", linerun.STEP_MARK + " (line x)", 200, False)):
            with self.subTest(name):
                self.m.sessions.clear()
                rid = self.start()
                self.to_gate(rid, "G2")
                s = self.m.sessions[lines.load_run(rid)["sessions"]["writer"]]
                now = time.time()                                       # the line is old, piperd was down for ten minutes
                self.m._line_update(rid, lambda r: r.update(created=now - 1000, heard=now - 800) and None)
                os.makedirs(s.box, exist_ok=True)
                with open(os.path.join(s.box, s.names["events"]), "w") as f:
                    f.write(json.dumps({"ev": "UserPromptSubmit", "prompt": prompt, "ts": now - 600}) + "\n")
                s.events_off, s.ev_live = 0, False
                with mock.patch.object(self.m, "_last_key", return_value={"key_at": now - 801 + key, "enter_at": now - 600.5}):
                    self.m._events(s)
                self.assertEqual("typed" in lines.load_run(rid), typed)
                if name == "nobody typed":                              # another restart after a key of yours: weighed once
                    s.events_off, s.ev_live = 0, False
                    with mock.patch.object(self.m, "_last_key", return_value={"key_at": now, "enter_at": now}):
                        self.m._events(s)
                    self.assertNotIn("typed", lines.load_run(rid))


if __name__ == "__main__":
    unittest.main()
