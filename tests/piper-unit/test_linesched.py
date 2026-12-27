"""Lines, the scheduler (linesched.py): with the switch on an agent step of a line waits for a place in the queue,
for two free session slots and for the plan limit, and says why; a session the human starts is never asked; with
the switch off a step starts as it did before."""
import threading
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import codexlimits
import common
import limits
import lines
import linesched
import sessions
import settings
from test_linerun import KEY, RunBase

HOUR = 3600.0


def plan(session=None, week=None, status="ok", reset=None) -> dict:
    reset = time.time() + HOUR if reset is None else reset
    win = lambda p: None if p is None else {"percent": p, "resets_at": reset, "severity": "normal"}   # noqa: E731
    return {"v": 1, "status": status, "fetched_at": time.time(), "session": win(session), "week": win(week), "scoped": []}


class LineSchedTest(RunBase):
    def setUp(self):
        super().setUp()
        self.usage = plan(session=10, week=10)
        for mod in (limits, codexlimits):
            for name, value in (("active", lambda: True), ("summary", lambda: self.usage)):
                p = mock.patch.object(mod, name, side_effect=value)
                setattr(self, "p_%s_%s" % (mod.__name__, name), p.start())
                self.addCleanup(p.stop)

    def again(self, rid) -> dict:
        """The next try of a waiting step (the worker retries a waiting line every RETRY_S)."""
        run = lines.load_run(rid)
        run["tried"] = 0
        lines.save_run(run)
        return self.settle(rid)

    def foreign(self, n=1) -> list:
        out = []
        for _ in range(n):
            s = sessions.Session(project=KEY, path=self.root, state="working", title="mine")
            self.m.sessions[s.id] = s
            out.append(s)
        return out

    def waits(self, rid) -> list[str]:
        return [t["text"] for t in lines.load_run(rid)["timeline"] if t["kind"] == "queued"]

    def test_with_the_scheduler_off_nothing_is_asked_and_a_step_starts_as_before(self):
        self.enroll()
        self.usage = plan(session=99, week=99)
        self.foreign(3)
        # 3 of 5 slots are taken: neither that nor the 99 % plan usage holds a step, only the session limit would
        with mock.patch.object(self.m, "max_sessions", return_value=5), \
                mock.patch.object(lines, "load_runs", side_effect=lines.load_runs) as loads:
            n = loads.call_count
            run = lines.new_run(KEY, "x", {"kind": "text", "text": "x"}, shadow=False, now=time.time())
            self.assertEqual((self.m._line_sched_hold(run, "intake", {}), self.m._line_sched_slot(run)), ("", ""))
            self.assertEqual(loads.call_count, n)                    # off: it reads no line
            rid, rid2 = self.start(), self.start("Another one")
            r, r2 = self.settle(rid), self.settle(rid2)
        self.assertEqual([(x["status"], x["at"]) for x in (r, r2)], [("active", "intake")] * 2)
        self.assertEqual(self.p_limits_summary.call_count + self.p_codexlimits_summary.call_count, 0)
        self.assertNotIn("waits_since", lines.load_run(rid))

    def test_a_full_queue_makes_the_next_line_wait_and_the_longest_waiting_goes_first(self):
        self.enroll(scheduler=True, scheduler_max=1)
        a = self.start("A")
        self.settle(a)
        b = self.start("B")
        r = self.settle(b)
        self.assertEqual((r["status"], r["at"], len(self.started)), ("queued", "intake", 1))
        self.assertEqual(r["wait"], "at most 1 agent step of lines run at once (Settings > Lines) - it waits for its turn")
        time.sleep(0.02)
        c = self.start("C")
        self.assertEqual(self.settle(c)["status"], "queued")
        self.again(b)
        self.again(b)
        self.assertEqual(len(self.waits(b)), 1, self.waits(b))       # said once, not on every try
        self.m._check_limit()                                        # a start of the human is not the queue's business
        mine = self.fake_create(KEY, task="by hand")
        self.assertEqual(mine.state, "working")
        mine.state = "exited"
        self.agent(a, handoff={"brief.md": "# Summary\nA\n"})      # A's step ends: it waits at G1, a place is free
        self.assertEqual(self.settle(a)["status"], "gate")
        for rid in (c, b):
            run = lines.load_run(rid)
            run["tried"] = 0
            lines.save_run(run)
        self.tick(b)
        self.assertEqual([lines.load_run(x)["status"] for x in (b, c)], ["active", "queued"])   # B waited longer than C
        self.assertNotIn("waits_since", lines.load_run(b))
        self.assertEqual(lines.load_run(b)["wait"], "")

    def test_a_step_that_became_ready_later_does_not_pass_a_line_that_waits_for_a_place(self):
        self.enroll(scheduler=True, scheduler_max=1)
        a = self.start("A")
        self.settle(a)
        b = self.start("B")
        self.assertEqual(self.settle(b)["status"], "queued")       # B waits for the one place (and retries later)
        self.agent(a, handoff={"brief.md": "# Summary\nA\n"})
        self.assertEqual(self.settle(a)["gate"]["gate"], "G1")
        self.decide(a)                                             # A's next step is ready at once, B's retry is not due
        r = self.settle(a)
        self.assertEqual((r["status"], r["at"]), ("queued", "implement"))
        self.assertIn("it waits for its turn", r["wait"])
        self.assertEqual(self.again(b)["status"], "active")        # B takes the place it waited for
        self.assertEqual(self.again(a)["status"], "queued")

    def test_a_step_that_needs_its_own_session_waits_for_two_free_slots_and_a_typed_one_does_not(self):
        self.enroll(scheduler=True)
        rid = self.start()
        self.to_gate(rid, "G2")                                      # the writer's session lives and waits
        writer = self.started[1]
        mine = self.foreign(3)
        with mock.patch.object(self.m, "max_sessions", return_value=4):   # 3 of mine + the writer: no slot is free
            self.decide(rid)
            r = self.settle(rid)
            self.assertEqual((r["status"], r["at"], self.typed[-1][0]), ("active", "verify", writer.id))   # typed: no slot needed
            self.agent(rid, handoff={"verify.txt": "exit: 0\n212 passed\n"})
            self.assertEqual(self.settle(rid)["gate"]["gate"], "G3")
            n = len(self.started)
            self.decide(rid)
            r = self.settle(rid)                                     # the review needs a session of its own
            self.assertEqual((r["status"], r["at"], len(self.started)), ("queued", "review", n))
            self.assertEqual(r["wait"], "fewer than 2 free session slots (Settings > Sessions)")
            self.m._check_limit()                                    # a start of the human passes: the idle writer gives way
            for t in threading.enumerate():
                if t.name == "piper-line-step":
                    t.join(20)
            self.assertIn(writer.id, self.stopped)
            self.assertEqual(self.again(rid)["status"], "queued")    # 1 slot is free: it stays the human's
            mine[0].state = "exited"
            r = self.again(rid)
            self.assertEqual((r["status"], r["at"], len(self.started)), ("active", "review", n + 1))
            self.m._check_limit()                                    # and one slot is still left for the human

    def test_a_line_never_waits_for_the_slot_its_own_idle_writer_holds(self):
        self.enroll(scheduler=True)
        rid = self.start()
        self.to_gate(rid, "G3")
        writer = self.started[1]
        with mock.patch.object(self.m, "max_sessions", return_value=2):   # nobody else runs: only the idle writer
            self.decide(rid)
            r = self.settle(rid)
            self.assertEqual((r["status"], r["wait"]), ("queued", "its own idle session is stopped to free a session slot"))
            self.assertIn(writer.id, self.stopped)
            r = self.again(rid)
            self.assertEqual((r["status"], r["at"]), ("active", "review"))
            self.agent(rid, handoff={"findings.md": "- [high] rows are lost\n"})
            self.assertEqual(self.settle(rid)["gate"]["gate"], "G4")
            self.decide(rid)
            r = self.settle(rid)                                     # the writer's conversation goes on
            self.assertEqual((r["status"], r["at"], self.resumed[-1][0]), ("active", "fix", writer.id))

    def test_a_plan_limit_over_the_threshold_holds_the_step_until_its_reset_and_names_the_time(self):
        self.enroll(scheduler=True)
        reset = time.time() + 2 * HOUR
        self.usage = plan(session=83, week=12, reset=reset)
        rid = self.start()
        r = self.settle(rid)
        at = time.strftime("%Y-%m-%d %H:%M", time.localtime(reset))
        self.assertEqual((r["status"], r["wait"], self.started),
                         ("queued", "the Claude plan limit (session window) is at or over 70 %% - waits for its reset at %s" % at, []))
        self.usage = plan(session=91, week=12, reset=reset)          # the number moves, the reason does not
        self.again(rid)
        self.assertEqual(len(self.waits(rid)), 1, self.waits(rid))
        self.m._check_limit()                                        # the human's start is not held by the budget
        self.assertEqual(self.fake_create(KEY, task="by hand").state, "working")
        self.usage = plan(session=3, week=12)                        # the window reset
        r = self.again(rid)
        self.assertEqual((r["status"], r["at"], self.started[-1].origin), ("active", "intake", "line"))

    def test_the_review_is_held_by_the_limit_of_the_reviewers_agent(self):
        self.enroll({"agent": "claude", "review_agent": "codex"}, scheduler=True, scheduler_budget=50)
        with mock.patch.object(self.m, "_line_agents", return_value=("claude", "codex", True)):
            run = lines.new_run(KEY, "x", {"kind": "text", "text": "x"}, shadow=False, now=time.time())
            self.p_codexlimits_summary.side_effect = lambda: plan(week=55)
            self.assertEqual(self.m._line_sched_hold(run, "implement", {}), "")
            self.assertIn("the Codex plan limit (weekly window) is at or over 50 %", self.m._line_sched_hold(run, "review", {}))

    def test_a_limit_that_is_not_known_holds_nothing(self):
        now = time.time()
        hold = lambda s: linesched.budget_hold(s, 70, now)[0]         # noqa: E731
        self.assertEqual(hold(plan(session=70)), "session")          # at the threshold
        self.assertEqual(hold(plan(session=69, week=69)), "")
        self.assertEqual(hold(plan(session=80, week=95, reset=now + 60)), "session")
        self.assertEqual(linesched.budget_hold({"status": "ok", "session": {"percent": 80, "resets_at": now + 60},
                                                "week": {"percent": 90, "resets_at": now + 600}}, 70, now), ("weekly", now + 600))
        for unknown in (None, {}, plan(session=99, status="error"), plan(session=99, status="no-login"), plan(session=None, week=None),
                        plan(session=99, reset=now - 5), {"status": "ok", "session": {"percent": 99, "resets_at": None}},
                        {"status": "ok", "session": {"percent": True, "resets_at": now + 60}}, {"status": "ok", "session": "x"}):
            self.assertEqual(linesched.budget_hold(unknown, 70, now), ("", None), unknown)
        self.p_limits_active.side_effect = lambda: False             # the usage module is off
        self.assertIsNone(linesched.limit_summary("claude"))
        self.assertIsNone(linesched.limit_summary("some-other-agent"))
        self.enroll(scheduler=True)
        self.usage = plan(session=99)
        rid = self.start()
        self.assertEqual(self.settle(rid)["status"], "active")       # unknown: the step runs

    def test_a_quiet_window_also_holds_a_step_typed_into_a_live_session(self):
        self.enroll(scheduler=True)
        rid = self.start()
        self.to_gate(rid, "G2")
        quiet = mock.Mock()
        quiet.blocked.return_value = "Quiet window until 08:00"
        with mock.patch.object(self.m, "quiet", quiet, create=True):
            n = len(self.typed)
            self.decide(rid)
            r = self.settle(rid)
            self.assertEqual((r["status"], r["wait"], len(self.typed)), ("queued", "Quiet window until 08:00", n))
            quiet.blocked.return_value = ""
            self.assertEqual(self.again(rid)["status"], "active")

    def test_the_schedulers_values_are_the_humans_and_bad_ones_read_as_the_defaults(self):
        for key in ("scheduler", "scheduler_max", "scheduler_budget"):
            self.assertIn(("lines", key), settings.AGENT_DENY)
        self.enroll()
        self.assertEqual([lines.config()[k] for k in ("scheduler", "scheduler_max", "scheduler_budget")], [False, 2, 70])
        self.enroll(scheduler=True, scheduler_max=0, scheduler_budget=5)
        self.assertEqual([lines.config()[k] for k in ("scheduler", "scheduler_max", "scheduler_budget")], [True, 2, 70])
        settings.update("lines", {"scheduler_max": 3, "scheduler_budget": 85}, settings.rev(settings.section("lines")))
        self.assertEqual([lines.config()[k] for k in ("scheduler_max", "scheduler_budget")], [3, 85])
        self.assertEqual(common.read_json(lines.CONFIG_FILE, {})["projects"], [KEY])   # the save kept the rest


if __name__ == "__main__":
    unittest.main()
