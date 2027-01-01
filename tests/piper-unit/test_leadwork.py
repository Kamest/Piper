"""Lead over the whole project (leadwork.py): it reads the issues, the sessions and the documents of its own project, keeps a
plan, and starts work only on the user's open message or under a power, never without a sandbox."""
import io
import json
import os
import subprocess
import time
import urllib.parse
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import github
import gitlab
import lead
import leadwork
import lines
from test_lead import KEY, LeadBase as _Lead


class WorkBase(_Lead):
    def setUp(self):
        super().setUp()
        self.enable()
        p = mock.patch.dict(os.environ, {"PIPER_DEFAULT_RUNTIME": "hole"})
        p.start()
        self.addCleanup(p.stop)
        self.qid = self.say("Go through my issues about the job manager and finish them.")
        self.ld = self.lead_session()

    def say(self, text):
        self.api("say", text=text)
        self.m.lead_tick(now=time.time() + 60)
        return lead.load()[KEY]["chat"][-1]["id"]

    def call(self, name, **args):
        return self.tool(self.ld, name, **args)

    def issue(self):
        """The forge as the line's start reads it (test_linelap does the same)."""
        for p in (mock.patch.object(self.m, "issue_head", side_effect=lambda key, iid, gl="": {"gl": gl, "title": "Jobs hang", "web_url": "https://gitlab.example.com/acme/shop/-/issues/%d" % iid}),
                  mock.patch.object(self.m, "_gl_projects", return_value=["acme/shop"])):
            p.start()
            self.addCleanup(p.stop)
        _env.set_modules(self, lead=True, lines=True, gitlab=True)


del _Lead


class ReadTest(WorkBase):
    def test_the_project_s_issues_are_read_from_its_own_repositories_only(self):
        self.issue()
        seen = []

        def call(_gl, tool, args, allowed, _hidden, scrub=True):
            seen.append((tool, args["project"], allowed, scrub))
            if tool == "gitlab_issues":
                return {"issues": [{"iid": 7, "title": "Jobs hang", "mine": ["assigned"]}], "page": 1}
            notes = [{"author": "a", "created_at": "2026-12-0%d" % i, "body": "x" * 7990} for i in range(1, 8)]
            return {"iid": 7, "title": "Jobs hang", "description": "D" * 20000, "notes": notes + [{"author": "b", "created_at": "2026-12-09", "body": "Only the queue."}]}
        with mock.patch.object(gitlab, "call", side_effect=call):
            got = self.call("lead_issues", search="job manager")
            self.assertEqual((got["repo"], got["issues"][0]["iid"]), ("acme/shop", 7))
            one = self.call("lead_issues", iid=7)
            with self.assertRaisesRegex(ValueError, "not a repository of this project"):
                self.call("lead_issues", repo="acme/secret", iid=1)
        self.assertEqual(seen, [("gitlab_issues", "acme/shop", ["acme/shop"], True), ("gitlab_issue", "acme/shop", ["acme/shop"], True)])
        self.assertEqual(one["comments"][-1]["text"], "Only the queue.")             # the newest stay, what is missing is said
        self.assertEqual((one["older_comments_left_out"], one["description_cut"], len(one["description"])), (2, True, leadwork.MAX_ISSUE_TEXT))

    def forge(self, routes):
        sent = []

        def opener(req, timeout=None):
            u = urllib.parse.urlsplit(req.full_url)
            sent.append((req.get_method(), u.path, dict(urllib.parse.parse_qsl(u.query))))
            body = routes.get(u.path, [])
            return io.BytesIO(json.dumps([] if sent[-1][2].get("page", "1") != "1" else body).encode())
        return opener, sent

    def test_gitlab_s_own_client_gives_the_issue_and_its_comments_by_time(self):
        self.issue()
        base = "/api/v4/projects/acme%2Fshop/issues"
        note = lambda n, at, body: {"id": n, "body": body, "created_at": at, "author": {"username": "someone"}, "system": False}   # noqa: E731
        opener, sent = self.forge({base: [{"iid": 7, "title": "Jobs hang", "state": "opened"}], base + "/7": {"iid": 7, "title": "Jobs hang", "description": "The queue stops."},
                                   base + "/7/discussions": [{"id": "a", "notes": [note(1, "2026-12-01", "First."), note(3, "2026-12-09", "Only the queue.")]}, {"id": "b", "notes": [note(2, "2026-12-05", "Second.")]}],
                                   "/api/graphql": {"data": {}}})
        self.m.gitlab_opener = opener
        with mock.patch.object(gitlab, "token", return_value="tok"):
            self.assertEqual(self.call("lead_issues")["issues"][0]["iid"], 7)
            one = self.call("lead_issues", iid=7)
        self.assertEqual([c["text"] for c in one["comments"]], ["First.", "Second.", "Only the queue."])   # the answer in the older thread is the newest
        self.assertTrue(one["comments"][0]["author"])
        self.assertEqual(one["description"], "The queue stops.")
        self.assertEqual({m for m, path, _q in sent if "graphql" not in path}, {"GET"})
        self.assertEqual(next(q for _m, path, q in sent if path == base)["state"], "opened")

    def test_github_s_own_client_gives_the_issue_and_its_comments(self):
        base = "/repos/acme/shop/issues"
        opener, sent = self.forge({base: [{"number": 7, "title": "Jobs hang", "state": "open"}], base + "/7": {"number": 7, "title": "Jobs hang", "body": "The queue stops."},
                                   base + "/7/comments": [{"id": 1, "body": "Only the queue.", "created_at": "2026-12-09", "user": {"login": "someone"}}]})
        gh = github.GitHub("github.com", "tok", opener=opener)
        with mock.patch.object(self.m, "_gl_projects", return_value=[]), mock.patch.object(self.m, "_gh_pick", return_value=(gh, "acme/shop", ["acme/shop"])):
            got = self.call("lead_issues")
            self.assertEqual((got["repo"], got["issues"][0]["iid"]), ("gh:acme/shop", 7))
            one = self.call("lead_issues", iid=7)
        self.assertEqual((one["description"], [(c["author"], c["text"]) for c in one["comments"]]), ("The queue stops.", [("someone", "Only the queue.")]))
        self.assertEqual({m for m, _p, _q in sent}, {"GET"})

    def test_lines_and_files_of_work_that_is_not_led_are_read_and_nothing_else(self):
        self.enroll()
        rid = self.m.line_start(KEY, "Fix the job queue")["id"]
        self.api("member", kind="line", id=rid, on=False)
        for status in ("active", "stopped"):
            self.m._line_update(rid, lambda r, st=status: r.update(status=st))
            self.assertIn(rid, [x["id"] for x in self.call("lead_sessions", search="queue")["work"]])
            self.assertEqual(self.call("lead_read", id=rid)["title"], "Fix the job queue")
        s = self.work(title="Analysis")
        with open(os.path.join(self.root, "plan.md"), "w") as f:
            f.write("Fix the queue.\n")
        self.assertIn("Fix the queue", json.dumps(self.call("lead_read", id=s.id, file="plan.md")))
        with self.assertRaises(ValueError):
            self.call("lead_recommend", key="turn:%s:1" % s.id, verdict="continue", text="Go on.", reason="x")
        self.assertEqual([t for t in self.typed if t[0] == s.id], [])

    def test_earlier_sessions_are_found_also_closed_ones_and_never_another_project_s(self):
        old = self.work(title="Job manager: what to fix", task="Analyse the job manager.", hidden=True)
        self.work(title="Checkout")
        other = self.work(title="Job manager elsewhere", project="team-x/other")
        got = self.call("lead_sessions", search="job manager")["work"]
        self.assertEqual([(x["id"], x.get("closed")) for x in got], [(old.id, True)])
        self.assertEqual(self.call("lead_read", id=old.id)["assignment"], "Analyse the job manager.")
        self.assertNotIn(other.id, json.dumps(self.call("lead_sessions")))
        self.assertNotIn(self.ld.id, json.dumps(self.call("lead_sessions")))

    def test_documents_are_found_by_name_and_content_and_hidden_ones_are_not(self):
        os.makedirs(os.path.join(self.root, "development"))
        for name, text in (("development/jobs-plan.md", "# Job manager\nFix the queue.\n"), ("notes.md", "the job manager is slow\n"), ("other.md", "x\n"), ("secret.md", "job manager key\n"), ("jobs.py", "job manager\n")):
            with open(os.path.join(self.root, name), "w") as f:
                f.write(text)
        os.symlink("secret.md", os.path.join(self.root, "link.md"))
        with mock.patch.object(self.m, "project_hidden", return_value=lambda rel: rel == "secret.md"):
            got = self.call("lead_documents", search="job manager")
            self.assertEqual([d["file"] for d in got["documents"]], ["development/jobs-plan.md", "notes.md"])
            self.assertIn("Fix the queue", json.dumps(self.call("lead_documents", file="development/jobs-plan.md")))
            for bad in ("secret.md", "link.md", "jobs.py", "../x.md"):
                with self.assertRaises(ValueError, msg=bad):
                    self.call("lead_documents", file=bad)


class PlanTest(WorkBase):
    def test_the_plan_outlives_the_lead_s_session_and_nothing_is_lost_by_leaving_it_out(self):
        self.call("lead_plan", title="Job manager", items=[{"text": "List the issues"}, {"text": "Fix the queue", "ref": "#7"}])
        with self.assertRaisesRegex(ValueError, "what shows it"):
            self.call("lead_plan", items=[{"id": "p1", "state": "done"}])
        self.call("lead_plan", items=[{"id": "p1", "state": "done", "note": "12 issues read"}, {"text": "Test it together"}])
        with self.assertRaisesRegex(ValueError, "ref is the id"):
            self.call("lead_plan", items=[{"id": "p2", "ref": "s-nowhere"}])
        with self.assertRaisesRegex(ValueError, "no item"):
            self.call("lead_plan", items=[{"id": "p9", "state": "doing"}])
        self.m._lead_retire(rec := lead.load()[KEY])
        self.assertEqual([(i["id"], i["state"]) for i in rec["plan"]["items"]], [("p1", "done"), ("p2", "todo"), ("p3", "todo")])
        self.assertEqual(self.api()["plan"]["title"], "Job manager")
        self.assertEqual(self.call("lead_overview")["plan"]["items"][1]["ref"], "#7")
        with self.assertRaisesRegex(ValueError, "needs the open message"):           # open items go only on the user's word
            self.call("lead_plan", fresh=True, items=[{"text": "Else"}])
        self.assertEqual(len(self.call("lead_plan", fresh=True, question=self.qid, items=[{"text": "Else"}])["plan"]["items"]), 1)

    def test_a_damaged_plan_falls_back_to_none(self):
        st = lead.load()
        st[KEY]["plan"] = {"items": [{"id": "x"}]}
        lead.save(st)
        self.assertEqual(lead.load()[KEY]["plan"], {})

    def test_a_plan_nothing_works_on_wakes_the_lead_once_and_only_when_it_may_start(self):
        self.call("lead_plan", items=[{"text": "Fix the queue"}])
        self.call("lead_answer", question=self.qid, text="Planned.")
        later = time.time() + leadwork.PLAN_IDLE_S + 60
        notes = lambda: [c for c in lead.load()[KEY]["chat"] if c["kind"] == "note" and c["state"] in ("new", "told")]   # noqa: E731
        self.m.lead_tick(now=later)
        self.assertEqual(notes(), [])
        self.api("powers", powers=["start"])
        self.m.lead_tick(now=later)
        self.assertIn("1 of its items did not start", notes()[0]["why"][0]["text"])
        self.ld.state, self.ld.idle = "waiting", True
        self.m.lead_tick(now=later + 300)
        self.assertIn("on the plan", self.typed[-1][1])
        sig = self.call("lead_overview")["signals"][0]
        self.assertNotIn("line", sig)
        self.call("lead_tell", signal=sig["signal"], text="I start the queue now.")
        self.ld.state, self.ld.idle = "waiting", True
        self.m.lead_tick(now=later + 9000)
        self.assertEqual(notes(), [])


class StartTest(WorkBase):
    def test_the_user_s_open_message_covers_a_start_and_an_answered_one_does_not(self):
        with self.assertRaisesRegex(ValueError, "What it may do"):
            self.call("lead_start", task="List them.", title="List")
        got = self.call("lead_start", task="List them.", title="List", question=self.qid)
        s = self.started[0]
        self.assertEqual((got["started"], s.origin, s.asked["runtime"], s.project), (s.id, "lead", "hole", KEY))
        self.assertEqual(self.api()["tasks"][0]["id"], s.id)
        said = [c for c in self.api()["talk"] if c.get("act")]
        self.assertEqual([c["act"] for c in said], ["order"])                         # the user's word, not an act without them
        self.assertIn("As you told me: a session was started (List).", said[0]["answer"])
        self.assertEqual(self.api()["acts"], [])
        self.call("lead_answer", question=self.qid, text="It runs.")
        with self.assertRaisesRegex(ValueError, "needs the open message"):
            self.call("lead_start", task="More.", title="More", question=self.qid)
        self.assertEqual(len(self.started), 1)

    def test_nothing_starts_without_a_sandbox_whatever_covers_it(self):
        self.api("powers", powers=list(lead.POWERS))
        self.issue()
        self.enroll()
        _env.set_modules(self, lead=True, lines=True)
        with mock.patch.dict(os.environ, {"PIPER_DEFAULT_RUNTIME": "direct"}):
            for name, args in (("lead_start", {"task": "x", "title": "x"}), ("lead_line_start", {"text": "x"})):
                for q in ({}, {"question": self.qid}):
                    with self.assertRaisesRegex(ValueError, "without a sandbox"):
                        self.call(name, **args, **q)
        self.assertEqual((self.started, lines.load_runs()), ([], []))

    def test_a_session_that_writes_gets_its_own_worktree_and_two_never_share_one(self):
        self.issue()
        got = self.call("lead_start", task="Fix it.", title="Queue", worktree="7-queue", issue=7, question=self.qid)
        s = self.started[0]
        self.assertEqual((got["worktree"], s.project, s.issue["iid"], s.issue["title"]), ("7-queue", KEY + "@7-queue", 7, "Jobs hang"))
        wt = os.path.join(self.root, ".claude", "worktrees", "7-queue")
        self.assertEqual(subprocess.run(["git", "-C", wt, "branch", "--show-current"], capture_output=True, text=True).stdout.strip(), "7-queue")
        with self.assertRaisesRegex(ValueError, "works in the worktree"):
            self.call("lead_start", task="Fix it too.", title="Queue 2", worktree="7-queue", question=self.qid)
        with self.assertRaisesRegex(ValueError, "worktree name"):
            self.call("lead_start", task="x", title="x", worktree="../out", question=self.qid)
        self.assertEqual(len(self.started), 1)

    def test_a_line_starts_from_an_issue_and_still_stops_at_its_brief(self):
        self.enroll()
        self.issue()
        with self.assertRaisesRegex(ValueError, "starting a line needs the user"):
            self.call("lead_line_start", issue=7)
        rid = self.call("lead_line_start", issue=7, text="Only the queue.", question=self.qid)["started"]
        run = lines.load_run(rid)
        self.assertEqual((run["by"], run["title"], run["source"]["issue"]["iid"], run["source"]["text"]), ("lead", "Jobs hang", 7, "Only the queue."))
        self.assertEqual([(m["id"], m["by"]) for m in lead.load()[KEY]["members"]], [(rid, "lead")])
        with self.assertRaisesRegex(ValueError, "already has an open line"):
            self.call("lead_line_start", issue=7, question=self.qid)
        with self.assertRaisesRegex(ValueError, "works on this issue already"):
            self.call("lead_start", task="x", title="x", issue=7, question=self.qid)
        self.api("powers", powers=list(lead.POWERS))
        self.to_gate(rid, "G1")
        self.m.lead_tick(now=time.time() + 60)
        self.assertEqual(self.line(rid)["at"], "G1")                                  # the brief waits for the user
        self.api("member", kind="line", id=rid, on=False)
        self.assertEqual(self.m._lead_running(KEY), 1)                                # taken out of the lead it still takes a place

    def test_under_the_power_a_line_starts_without_a_message_and_in_the_sandbox(self):
        self.enroll()
        self.api("powers", powers=["lines"])
        rid = self.call("lead_line_start", text="Fix the queue", title="Queue")["started"]
        self.assertEqual([c["act"] for c in self.api()["talk"] if c.get("act")], ["lines"])
        self.assertIn("a line was started (Queue).", [c for c in self.api()["talk"] if c.get("act")][0]["answer"])
        self.m.lines_tick()
        self.assertTrue([x for x in self.started if x.origin == "line"])
        self.assertNotIn("direct", [x.asked["runtime"] for x in self.started])
        self.assertEqual(lines.load_run(rid)["by"], "lead")
        with self.assertRaisesRegex(ValueError, "starting a session needs the user"):   # one power is not the other
            self.call("lead_start", task="x", title="x")

    def test_the_number_at_once_is_the_user_s_setting_and_a_finished_session_frees_its_place(self):
        common.write_json(lead.CONFIG_FILE, dict(common.read_json(lead.CONFIG_FILE, {}), started_max=1))
        self.api("powers", powers=["start"])
        s = self.m.sessions[self.call("lead_start", task="One.", title="One")["started"]]
        with self.assertRaisesRegex(ValueError, "1 is the most"):
            self.call("lead_start", task="Two.", title="Two")
        with self.assertRaisesRegex(ValueError, "did not judge"):
            self.call("lead_close", id=s.id)
        s.state, s.idle, s.stop_ts = "waiting", True, time.time() - 60
        self.call("lead_recommend", key=self.key(self.ld), verdict="done", reason="All of it is there.")
        with mock.patch.object(self.m, "auto_type_ok", return_value=False), self.assertRaisesRegex(ValueError, "keys were pressed"):
            self.call("lead_close", id=s.id)
        self.assertEqual(self.call("lead_close", id=s.id), {"closed": s.id})
        self.assertEqual((self.stopped, self.api()["history"][0]["outcome"]), ([s.id], "acted"))
        self.call("lead_start", task="Two.", title="Two")
        mine = self.led(title="Yours")
        with self.assertRaisesRegex(ValueError, "only a session you started yourself"):
            self.call("lead_close", id=mine.id)

    def test_work_that_exists_comes_under_the_lead_on_the_user_s_word_only(self):
        self.api("powers", powers=list(lead.POWERS))
        s = self.work(title="Export")
        with self.assertRaisesRegex(ValueError, "needs the user"):
            self.call("lead_take", id=s.id, question="")
        self.assertEqual(self.call("lead_take", id=s.id, question=self.qid), {"led": s.id})
        self.assertIn(s.id, [t["id"] for t in self.api()["tasks"]])
        with self.assertRaisesRegex(ValueError, "no session or line of this project"):
            self.call("lead_take", id=self.work(project="team-x/other").id, question=self.qid)
