"""The user's answer to a question of `track` reaches the session that asked: once, during its work through the hook, at
its prompt through the terminal, and also when piperd or the session was restarted in between."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import settings
import tracks
from test_input import FakePty
from test_tracks_agent import ASK, TrackToolBase

HOOK = os.path.join(common.PIPER_DIR, "sandbox", "piper-event.py")


class TypingPty(FakePty):
    def __init__(self):
        super().__init__()
        self.typed = []
        self.enters = 0

    def call(self, op, **kw):
        if op == "input":
            import base64
            data = base64.b64decode(kw["data"])
            if data == b"\r":
                self.enters += 1
            else:
                self.typed.append(data.decode().replace("\x1b[200~", "").replace("\x1b[201~", ""))
        return super().call(op, **kw)


class AnswerBase(TrackToolBase):
    def setUp(self):
        super().setUp()
        self.pty = TypingPty()
        p = mock.patch.object(self.m, "pty", self.pty)
        p.start()
        self.addCleanup(p.stop)
        self.live(self.s)
        self.repo = self.m._tracks_repo(self.s)

    def live(self, s, state="working"):
        """The session runs: its box exists and it has a terminal."""
        s.pid, s.state, s.idle = 4242, state, state == "waiting"
        os.makedirs(self.folder(s), exist_ok=True)

    def folder(self, s=None):
        s = s or self.s
        return os.path.join(s.box, "piper-mailbox", "answers")

    def files(self, s=None):
        return sorted(os.listdir(self.folder(s)))

    def poll(self, s=None):
        s = s or self.s
        s.answers_next = 0.0
        self.m._deliver_answers(s)

    def hook(self, s=None, data=None):
        """What Claude gets from the hook after a tool."""
        s = s or self.s
        r = subprocess.run([sys.executable, HOOK, "TrackAnswers", os.path.join(s.box, "piper-events.jsonl")],
                           input=json.dumps(data or {"tool_name": "Bash"}), capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        if not r.stdout:
            return ""
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        return out["additionalContext"]

    def ask(self, title="Which currency?", s=None, **more):
        return self.track(dict(ASK, title=title, **more), s)["id"]

    def answer(self, ident="q1", text="The second one.", option=""):
        return self.m.track_answer(self.repo, ident, text, option)

    def point(self, ident="q1"):
        return tracks.load(self.repo)["points"][ident]

    def deliveries(self, ident="q1"):
        with open(tracks._file(self.repo, "log.jsonl"), encoding="utf-8") as f:
            events = [json.loads(line) for line in f]
        return sum(e["data"].get("point") == ident and e["data"].get("state") == "delivered" for e in events)

    def restart(self):
        """A new piperd: nothing of the delivery is left in memory."""
        self.s.answers, self.s.answers_offered, self.s.answers_next, self.s.answers_off = None, set(), 0.0, False


class HookTest(AnswerBase):
    def test_a_working_session_gets_the_answer_after_the_next_tool_and_only_once(self):
        self.ask(options=["EUR", "CZK"])
        self.poll()
        self.assertEqual((self.files(), self.hook()), ([], ""))
        self.assertEqual(self.answer(option="b"), {"id": "q1", "state": "answered", "session": self.s.id})
        self.poll()
        self.assertEqual(self.files(), ["q1.json"])
        self.assertEqual(self.point()["state"], "answered")   # lying there is not delivered
        told = self.hook()
        for part in ('q1 "Which currency?"', "Option b: CZK", "The second one.", "op=close"):
            self.assertIn(part, told)
        self.assertEqual(self.hook(), "")
        self.poll()
        self.poll()
        self.assertEqual((self.point()["state"], self.deliveries(), self.files()), ("delivered", 1, []))
        self.assertEqual(self.pty.typed, [])
        self.assertEqual(self.track({"op": "close", "id": "q1"})["state"], "resolved")

    def test_an_option_alone_is_an_answer(self):
        self.ask(options=["EUR", "CZK"])
        self.answer(text="", option="a")
        self.poll()
        self.assertEqual(self.hook().count("EUR"), 1)
        with self.assertRaises(ValueError):
            self.answer(self.ask("another"), text=" ")

    def test_a_subagent_does_not_take_the_answer_of_the_main_agent(self):
        self.ask()
        self.answer()
        self.poll()
        self.assertEqual(self.hook(data={"tool_name": "Bash", "agent_id": "a1"}), "")
        self.assertEqual(self.files(), ["q1.json"])
        self.assertIn("The second one.", self.hook())

    def test_hooks_of_parallel_tools_give_an_answer_once(self):
        self.ask()
        self.answer()
        self.poll()
        told, start = [], threading.Barrier(6)

        def run():
            start.wait()
            told.append(self.hook())
        threads = [threading.Thread(target=run) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(map(bool, told)), [False] * 5 + [True])

    def test_long_answers_come_in_parts_that_claude_does_not_cut(self):
        for n in range(3):
            self.ask("question %d" % n)
            self.answer("q%d" % (n + 1), "x" * tracks.ANSWER_MAX)
        self.poll()
        parts = [self.hook(), self.hook(), self.hook(), self.hook()]
        self.assertEqual("".join(parts).count("x" * tracks.ANSWER_MAX), 3)
        self.assertLess(max(map(len, parts)), 10000)
        self.assertEqual(parts[-1], "")

    def test_a_file_that_is_not_piperds_breaks_nothing(self):
        for name, text in (("q1.json", "{"), ("q2.json", "[]"), ("notes.txt", "x")):
            with open(os.path.join(self.folder(), name), "w") as f:
                f.write(text)
        with open(os.path.join(self.folder(), "q3.json"), "w") as f:
            f.write('{"text": "kept"}')
        self.assertEqual((self.hook(), self.hook()), ("kept", ""))
        self.assertEqual(self.files(), ["notes.txt", "q1.json", "q2.json", "q3.taken"])

    def test_a_session_cannot_mark_what_is_not_its_own_answer(self):
        other = self.session()
        self.live(other)
        self.ask()
        self.ask("of the other", other)
        self.ask("answered, but not handed over")
        self.answer("q2")
        self.answer("q3")
        self.poll()
        self.assertEqual(self.files(), ["q3.json"])
        for name in ("q1.taken", "q2.taken"):
            open(os.path.join(self.folder(), name), "w").close()
        self.poll()
        self.assertEqual([self.point(q)["state"] for q in ("q1", "q2", "q3")], ["open", "answered", "answered"])
        self.assertEqual(tracks.delivered(self.repo, self.s.id, ["q1", "q2", "q9"]), [])
        self.assertEqual(tracks.delivered(self.repo, other.id, ["q2", "q2"]), ["q2"])


class PromptTest(AnswerBase):
    def test_an_idle_session_gets_the_answer_typed_and_two_stops_do_not_repeat_it(self):
        self.ask()
        self.live(self.s, "waiting")
        self.answer()
        self.poll()
        self.assertEqual((len(self.pty.typed), self.pty.enters), (1, 1))
        self.assertIn('q1 "Which currency?"', self.pty.typed[0])
        self.assertEqual(self.s.gui_sent_at, 0.0)   # quotes the agent: not a prompt of the human
        for _ in range(2):
            self.live(self.s, "waiting")
            self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"], self.deliveries()), (1, "delivered", 1))
        self.assertEqual(self.files(), [])

    def test_an_answer_offered_during_the_work_is_typed_when_the_work_ends(self):
        self.ask()
        self.answer()
        self.poll()
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.hook(), self.deliveries()), (1, "", 1))

    def test_short_answers_are_typed_together(self):
        self.ask()
        self.ask("Which rate?")
        self.answer("q1")
        self.answer("q2")
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.deliveries("q1"), self.deliveries("q2")), (1, 1, 1))
        for title in ("Which currency?", "Which rate?"):
            self.assertIn(title, self.pty.typed[0])

    def test_long_answers_are_typed_one_after_the_other_and_each_once(self):
        idents = [self.ask("question %d" % n) for n in range(3)]
        for ident in idents:
            self.answer(ident, "x" * tracks.ANSWER_MAX)
        self.poll()
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual("".join(self.pty.typed).count("x" * tracks.ANSWER_MAX), 1)
        for _ in range(3):
            self.live(self.s, "waiting")
            self.poll()
        typed = "".join(self.pty.typed)
        self.assertEqual([typed.count('"question %d"' % n) for n in range(3)], [1, 1, 1])
        self.assertEqual(([self.deliveries(i) for i in idents], self.hook()), ([1, 1, 1], ""))

    def test_an_answer_that_could_not_be_typed_is_offered_to_the_hook_again(self):
        self.ask()
        self.answer()
        self.poll()
        self.live(self.s, "waiting")
        with mock.patch.object(self.m, "type_text", return_value=False):   # a key of the human at the last moment
            self.poll()
        self.assertEqual((self.point()["state"], self.deliveries()), ("answered", 0))
        self.live(self.s, "working")
        self.poll()
        self.assertIn("The second one.", self.hook())

    def test_a_session_without_the_folder_gets_it_only_at_its_prompt(self):
        shutil.rmtree(self.folder())   # started before the module was on
        self.ask()
        self.answer()
        self.poll()
        self.assertEqual((os.path.exists(self.folder()), self.pty.typed), (False, []))
        self.s.state, self.s.idle = "waiting", True
        self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"]), (1, "delivered"))

    def test_a_line_that_waits_for_the_human_hears_of_the_answer(self):
        self.ask()
        self.answer()
        self.live(self.s, "waiting")
        with mock.patch.object(self.m, "_line_human_prompt", side_effect=RuntimeError("line")) as line:
            self.poll()
        line.assert_called_once_with(self.s, self.pty.typed[0], mock.ANY, live=True)
        self.poll()
        self.assertEqual((len(self.pty.typed), self.deliveries()), (1, 1))

    def test_what_the_hook_took_at_the_last_moment_is_not_typed(self):
        self.ask()
        self.answer()
        self.poll()
        listed = common.safe_listdir(self.s.box, "piper-mailbox/answers")
        self.live(self.s, "waiting")
        self.assertIn("The second one.", self.hook())
        with mock.patch.object(common, "safe_listdir", return_value=listed):   # read just before the hook ran
            self.poll()
        self.assertEqual(self.pty.typed, [])
        self.poll()
        self.assertEqual((self.pty.typed, self.point()["state"], self.deliveries()), ([], "delivered", 1))

    def test_a_half_written_prompt_is_left_alone(self):
        self.ask()
        self.live(self.s, "waiting")
        self.pty.keys(self.s.id, b"my own")
        self.answer()
        self.poll()
        self.assertEqual((self.pty.typed, self.point()["state"]), ([], "answered"))
        self.s.clear_at = time.time() + 1
        self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"]), (1, "delivered"))

    def test_a_refused_terminal_loses_nothing(self):
        self.ask()
        self.live(self.s, "waiting")
        self.answer()
        with mock.patch.object(self.m, "type_text", side_effect=ValueError("refused")):
            self.poll()
        self.assertEqual(self.point()["state"], "answered")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"]), (1, "delivered"))

    def test_after_an_error_it_waits_unless_a_new_answer_comes(self):
        self.ask()
        self.ask("Which rate?")
        self.live(self.s, "waiting")
        self.answer("q1")
        with mock.patch.object(self.m, "type_text", side_effect=ValueError("refused")):
            self.m._deliver_answers(self.s)
        self.m._deliver_answers(self.s)
        self.assertEqual(self.pty.typed, [])
        self.answer("q2")
        self.m._deliver_answers(self.s)
        self.assertEqual((len(self.pty.typed), self.deliveries("q1"), self.deliveries("q2")), (1, 1, 1))

    def test_codex_gets_it_only_at_its_prompt(self):
        self.s.agent = "codex"
        self.ask()
        self.answer()
        self.poll()
        self.assertEqual((self.files(), self.pty.typed), ([], []))
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"]), (1, "delivered"))

    def test_a_turn_snapshot_or_a_revert_under_way_does_not_hold_up_the_poll_loop(self):
        self.ask()
        self.answer()
        self.poll()
        self.live(self.s, "waiting")
        held, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def hold():
            with self.s.turn_action_lock:
                held.set()
                go.wait(10)
        holder, poll = threading.Thread(target=hold), threading.Thread(target=self.poll)
        holder.start()
        held.wait(10)
        poll.start()
        poll.join(1)
        blocked = poll.is_alive()
        seen = (list(self.pty.typed), self.files())
        go.set()
        holder.join(10)
        poll.join(10)
        self.assertFalse(blocked)
        self.assertEqual(seen, ([], ["q1.json"]))   # still there for the hook
        self.poll()
        self.assertEqual((len(self.pty.typed), self.deliveries(), self.files()), (1, 1, []))

    def test_a_permission_dialog_gets_no_text(self):
        self.ask()
        self.live(self.s, "attention")
        self.answer()
        self.poll()
        self.assertEqual((self.pty.typed, self.point()["state"]), ([], "answered"))


class RestartTest(AnswerBase):
    def test_a_restart_before_the_delivery_loses_nothing(self):
        self.ask()
        self.answer()
        self.poll()
        self.restart()   # the offer lies in the box, nobody remembers it
        self.poll()
        self.assertIn("The second one.", self.hook())
        self.poll()
        self.assertEqual((self.point()["state"], self.deliveries(), self.files()), ("delivered", 1, []))

    def test_a_restart_after_the_hook_took_it_does_not_repeat_it(self):
        self.ask()
        self.answer()
        self.poll()
        self.hook()
        self.restart()
        self.poll()
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((self.hook(), self.pty.typed, self.deliveries(), self.files()), ("", [], 1, []))

    def test_a_crash_between_the_claim_and_the_typing_brings_it_again(self):
        self.ask()
        self.answer()
        self.poll()
        self.assertTrue(self.m._claim_answer(self.s, "q1"))
        self.restart()
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.deliveries()), (1, 1))

    def test_an_offer_left_from_before_the_question_was_closed_is_removed(self):
        self.ask()
        self.answer()
        self.poll()
        tracks.agent(self.repo, "team-x/trackshop", self.s.id, {"op": "close", "id": "q1"})   # and piperd died before it cleaned up
        self.restart()
        self.poll()
        self.assertEqual((self.files(), self.hook()), ([], ""))

    def test_an_answer_to_an_ended_session_waits_until_it_runs_again(self):
        self.ask()
        self.s.state = "exited"
        self.answer()
        self.poll()
        self.assertEqual((self.files(), self.pty.typed, self.point()["state"]), ([], [], "answered"))
        self.live(self.s, "ready")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"]), (1, "delivered"))


class HandoverTest(AnswerBase):
    def test_the_poll_loop_delivers(self):
        self.ask()
        self.live(self.s, "waiting")
        self.answer()
        stop = mock.Mock()
        stop.is_set.side_effect = [False, True]
        with mock.patch.object(self.m, "_stop_event", stop):
            self.m._poll_loop()
        self.assertEqual((len(self.pty.typed), self.point()["state"]), (1, "delivered"))

    def test_read_and_close_hand_the_answer_over_and_no_hook_repeats_it(self):
        self.ask()
        self.ask("Which rate?")
        self.answer("q1")
        self.answer("q2")
        self.poll()
        self.assertEqual(self.track({"op": "close", "id": "q2"})["answer"]["text"], "The second one.")
        self.assertEqual(self.files(), ["q1.json"])
        self.assertEqual(self.track({"op": "read"})["questions"][0]["answer"]["text"], "The second one.")
        self.assertEqual((self.hook(), self.files(), self.point("q1")["state"]), ("", [], "delivered"))
        again = self.track({"op": "read"})["questions"]   # after a compaction it is still there
        self.assertEqual([(q["id"], q["state"], q["answer"]["text"]) for q in again], [("q1", "delivered", "The second one.")])
        self.assertEqual(self.deliveries("q1"), 1)

    def test_during_a_quiet_window_nothing_is_handed_over(self):
        self.ask()
        self.answer()
        self.poll()
        with mock.patch.object(self.m.quiet, "blocked", return_value="Quiet window"):
            self.poll()
            self.assertEqual((self.files(), self.hook()), ([], ""))
            self.live(self.s, "waiting")
            self.poll()
            self.assertEqual((self.pty.typed, self.point()["state"]), ([], "answered"))
        self.poll()
        self.assertEqual(self.point()["state"], "delivered")

    def test_switched_off_or_left_out_nothing_is_handed_over_and_the_offer_is_withdrawn(self):
        self.ask()
        self.answer()
        self.poll()
        settings.update("tracks", {"skip": ["team-x/trackshop"]})
        self.poll()
        self.assertEqual(self.files(), [])
        settings.update("tracks", {"skip": []})
        self.poll()
        self.assertEqual(self.files(), ["q1.json"])
        _env.set_modules(self, tracks=False)
        self.poll()
        self.assertEqual(self.files(), [])
        with self.assertRaisesRegex(ValueError, "module is off"):
            self.answer()
        self.assertEqual(self.point()["state"], "answered")

    def test_an_offer_is_withdrawn_also_when_another_answer_or_a_restart_came_before_the_switch(self):
        self.ask()
        self.ask("Which rate?")
        for way in (lambda: self.answer("q2"), self.restart):
            settings.update("tracks", {"skip": []})
            if self.point()["state"] == "open":
                self.answer()
            self.poll()
            self.assertIn("q1.json", self.files())
            way()
            settings.update("tracks", {"skip": ["team-x/trackshop"]})
            self.poll()
            self.assertEqual((self.files(), self.hook()), ([], ""))
        with mock.patch.object(common, "safe_listdir", side_effect=AssertionError("looked again")):
            self.poll()   # off, the box is looked at only once

    def test_without_an_answer_the_poll_does_not_read_the_log_again(self):
        self.ask()
        self.poll()
        with mock.patch.object(tracks, "load", side_effect=AssertionError("read again")):
            self.poll()

    def test_a_session_without_a_repository_is_looked_at_rarely(self):
        with mock.patch.object(self.m, "_tracks_repo", side_effect=ValueError("no trusted repository")) as repo:
            self.poll()
            self.m._deliver_answers(self.s)
        self.assertEqual(repo.call_count, 1)
        self.assertGreater(self.s.answers_next, time.monotonic() + 2 * self.m.ANSWERS_RETRY_S)

    def test_a_failed_repository_check_loses_no_answer(self):
        for n, offered in enumerate((False, True), 1):
            with self.subTest(offered=offered):
                ident = self.ask("question %d" % n)
                self.live(self.s, "working")
                self.answer(ident)
                if offered:
                    self.poll()
                    self.assertEqual(self.files(), [ident + ".json"])
                with mock.patch.object(self.m, "_git_ids", return_value=None):
                    self.poll()
                self.live(self.s, "waiting")
                self.poll()
                self.assertEqual((len(self.pty.typed), self.point(ident)["state"], self.files()), (n, "delivered", []))

    def test_an_answer_is_stored_and_delivered_when_the_audit_log_cannot_be_written(self):
        self.ask()
        self.live(self.s, "waiting")
        with mock.patch.object(self.sessions, "audit", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.answer()["state"], "answered")
            self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"]), (1, "delivered"))

    def test_the_audit_log_names_the_way_never_the_text(self):
        for ident, state in (("q1", "waiting"), ("q2", "working")):
            self.ask("planted-title " + ident, context="planted-context")
            self.answer(ident, "planted-answer")
            self.live(self.s, state)
            self.poll()
        self.hook()
        self.poll()
        self.m.track_dismiss(self.repo, self.ask("planted-title q3"))
        rows = [e for e in reversed(common.audit_tail(50)) if str(e.get("event")).startswith("track-")][-5:]
        self.assertEqual([(e["event"], e["id"], e.get("way")) for e in rows],
                         [("track-answer", "q1", None), ("track-delivered", "q1", "prompt"), ("track-answer", "q2", None),
                          ("track-delivered", "q2", "hook"), ("track-dismiss", "q3", None)])
        self.assertNotIn("planted-", json.dumps(rows))

    def test_an_unwritable_log_does_not_repeat_the_answer(self):
        self.ask()
        self.live(self.s, "waiting")
        self.answer()
        with mock.patch.object(tracks, "delivered", side_effect=OSError(28, "No space left on device")):
            self.poll()
        self.poll()
        self.assertEqual(len(self.pty.typed), 1)


if __name__ == "__main__":
    unittest.main()
