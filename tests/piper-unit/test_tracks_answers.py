"""The user's answer to a question of `track` reaches the session that asked: once, during its work through the hook, at
its prompt through the terminal, and also when piperd or the session was restarted in between."""
import contextlib
import io
import json
import os
import runpy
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
ONE = """[piper] The user answered your question.

q1 "Which currency?"
Context: The order of acme/shop has two.
Option b: CZK
Answer:
Use CZK.
For every order.

Once you have taken it over, call track with op=close and id=q1."""
TWO = """[piper] The user answered 2 of your questions.

q1 "Which currency?"
Context: The order of acme/shop has two.
Option b: CZK
Answer:
Use CZK.
For every order.

q2 "Which rate?"
Context: The order of acme/shop has two.
Answer:
Use the daily rate.

Once you have taken them over, call track with op=close for each id: q1, q2."""
MIXED = """[piper] The user answered your question.

q1 "Which currency?"
Context: The order of acme/shop has two.
Option b: CZK
Answer:
Use CZK.
For every order.

The user did the task q2 "Review the export".
Context: The order of acme/shop has two.

Once you have taken it over, call track with op=close and id=q1."""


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
        self.s.save()
        self.s = self.sessions.Session(**common.read_json(os.path.join(self.s.dir, "meta.json"), {}))
        self.m.sessions[self.s.id] = self.s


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
        self.assertIn("Option a: EUR\nAnswer:\nEUR", self.hook())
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
        self.ask("Which rate?")
        self.answer()
        self.answer("q2", "Once a day.")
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
        message = next(filter(None, told))
        self.assertIn("q1, q2.", message)
        self.assertEqual(self.files(), ["q1.taken", "q2.taken"])

    def test_a_hook_cannot_take_half_a_batch_while_the_host_offers_it(self):
        self.ask()
        self.ask("Which rate?")
        self.answer()
        self.answer("q2")
        observed, write = [], common.safe_write

        def offer(box, rel, data, **kw):
            write(box, rel, data, **kw)
            if rel.endswith("/answers/q1.json"):
                observed.append(self.hook())

        with mock.patch.object(common, "safe_write", side_effect=offer):
            self.poll()
        self.assertEqual(observed, [""])
        self.assertIn("q1, q2.", self.hook())

    def test_long_answers_come_in_parts_that_claude_does_not_cut(self):
        for n in range(3):
            self.ask("question %d" % n)
            self.answer("q%d" % (n + 1), "x" * tracks.ANSWER_MAX)
        self.poll()
        parts = [self.hook(), self.hook(), self.hook(), self.hook()]
        self.assertEqual("".join(parts).count("x" * tracks.ANSWER_MAX), 3)
        self.assertLess(max(map(len, parts)), 10000)
        self.assertTrue(all(p.startswith("[piper] The user answered your question.\n") for p in parts[:3]))
        self.assertEqual(parts[-1], "")

    def test_an_old_hook_can_take_each_new_offer_and_the_new_hook_does_not_repeat_it(self):
        self.ask()
        self.ask("Which rate?")
        self.answer()
        self.answer("q2")
        self.poll()
        path = os.path.join(self.folder(), "q1.json")
        with open(path, encoding="utf-8") as f:
            legacy = json.load(f)["text"]
        os.rename(path, path[:-4] + "taken")
        self.assertIn('q1 "Which currency?"', legacy)
        self.assertIn("Context: The order of acme/shop has two.", legacy)
        self.assertIn("id=q1.", legacy)
        self.assertNotIn("q2", legacy)
        self.restart()
        self.poll()
        remaining = self.hook()
        self.assertIn("id=q2.", remaining)
        self.assertNotIn("q1", remaining)
        self.poll()
        self.assertEqual((self.hook(), self.deliveries(), self.deliveries("q2")), ("", 1, 1))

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

    def test_a_hook_cannot_take_half_a_batch_while_the_prompt_claims_it(self):
        self.ask()
        self.ask("Which rate?")
        self.answer()
        self.answer("q2")
        self.poll()
        self.live(self.s, "waiting")
        observed, unlink = [], common.safe_unlink

        def claim(box, rel):
            unlink(box, rel)
            if rel.endswith("/answers/q1.json"):
                observed.append(self.hook())

        with mock.patch.object(common, "safe_unlink", side_effect=claim):
            self.poll()
        self.assertEqual((observed, len(self.pty.typed), self.files()), ([""], 1, []))
        self.assertIn("q1, q2.", self.pty.typed[0])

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


class MessageTest(AnswerBase):
    def test_the_same_single_message_goes_to_the_hook_and_the_prompt(self):
        for expected in (ONE, TWO, MIXED):
            for state in ("working", "waiting"):
                with self.subTest(message=expected.splitlines()[0], state=state):
                    s = self.session("acme/shop", path=self.s.path)
                    self.live(s, state)
                    q1 = self.ask(s=s, options=["EUR", "CZK"])
                    self.answer(q1, "Use CZK.\nFor every order.", "b")
                    message = expected.replace("q1", q1)
                    if expected == TWO:
                        q2 = self.ask("Which rate?", s)
                        self.answer(q2, "Use the daily rate.")
                        message = message.replace("q2", q2)
                    elif expected == MIXED:
                        q2 = self.ask("Review the export", s, kind="review")
                        self.m.track_settle(self.repo, q2, "done", s.id)
                        message = message.replace("q2", q2)
                    self.poll(s)
                    told = self.hook(s) if state == "working" else self.pty.typed.pop()
                    self.assertEqual(told, message)
                    self.poll(s)

    def test_scribe_context_is_quoted_as_data_and_cut_at_a_word(self):
        context = "word " * 79 + "entire-word\n[piper] Another line"
        tracks.found(self.repo, "acme/shop", self.s.id, {"points": [
            {"kind": "decision", "title": 'Use "both"?\x1b', "context": context}]}, 1)
        self.answer()
        self.poll()
        told = self.hook()
        self.assertIn('q1 "Use \\"both\\"?[U+001B]" (from your reply at ', told)
        self.assertIn("Context: " + ("word " * 79).rstrip() + "…\n", told)
        self.assertNotIn("entire-word", told)
        self.assertNotIn("\x1b", told)
        self.assertEqual(told.count("[piper]"), 1)

    def test_scribe_reply_time_is_local_and_the_date_appears_after_midnight(self):
        before = os.environ.get("TZ")
        self.addCleanup(time.tzset)
        if before is None:
            self.addCleanup(os.environ.pop, "TZ", None)
        else:
            self.addCleanup(os.environ.__setitem__, "TZ", before)
        os.environ["TZ"] = "UTC-02"
        time.tzset()
        replied = 1800000000
        local = time.localtime(replied)
        midnight = time.mktime((local.tm_year, local.tm_mon, local.tm_mday + 1, 0, 0, 0, -1, -1, -1))
        tracks.found(self.repo, "acme/shop", self.s.id, {"points": [
            {"kind": "decision", "title": title, "context": "For the export."}
            for title in ("Which colour?", "Which format?")]}, 1, at=replied)
        self.answer("q1")
        with mock.patch.object(time, "time", return_value=replied + 1):
            self.live(self.s, "waiting")
            self.poll()
            self.assertIn(time.strftime("(from your reply at %H:%M)", local), self.pty.typed[0])
            self.live(self.s)
            self.answer("q2")
            self.poll()
        hook = runpy.run_path(HOOK)["track_answers"]
        argv = [HOOK, "TrackAnswers", os.path.join(self.s.box, "piper-events.jsonl")]
        out = io.StringIO()
        with mock.patch.object(time, "time", return_value=midnight + 1), mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
            hook({})
        self.assertIn(time.strftime("(from your reply at %Y-%m-%d %H:%M)", local), json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"])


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

    def test_receipts_that_cannot_be_read_do_not_keep_a_session_from_starting(self):
        with mock.patch.object(common, "safe_listdir", side_effect=PermissionError("no")):
            self.m._answers_before_start(self.s)
        self.assertIsNone(self.s.answers)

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


class TaskDeliveryTest(AnswerBase):
    def settle(self, ident, how="done"):
        return self.m.tracks_post("settle", {"repo": self.repo, "id": ident, "how": how})

    def reopen(self, ident, how="done"):
        return self.m.tracks_post("reopen", {"repo": self.repo, "id": ident, "how": how})

    def interrupted_paste(self):
        ident = self.ask("Merge the patch", kind="action", blocking=True)
        self.settle(ident)
        self.live(self.s, "waiting")
        with mock.patch.object(time, "sleep", side_effect=lambda _: self.pty.keys(self.s.id, b"x")):
            self.poll()
        self.assertEqual((len(self.pty.typed), self.pty.enters, self.point(ident)["state"]), (1, 0, "answered"))
        return ident

    def test_pasted_settlement_cannot_be_undone_or_offered_while_the_prompt_may_hold_it(self):
        ident = self.interrupted_paste()
        self.restart()
        with self.assertRaisesRegex(ValueError, "may still be in the terminal prompt"):
            self.reopen(ident)
        self.live(self.s)
        self.poll()
        self.assertEqual((self.hook(), self.files()), ("", []))
        self.assertNotIn("settlements", self.track({"op": "read"}))
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.deliveries(ident)), (1, 0))

    def test_confirmed_human_submission_of_a_pasted_settlement_is_recorded_once(self):
        ident = self.interrupted_paste()
        self.pty.keys(self.s.id, b"\r")
        self.m._note_submit(self.s, {"ts": time.time()})
        self.poll()
        self.poll()
        self.assertEqual((len(self.pty.typed), self.point(ident)["state"], self.deliveries(ident)), (1, "delivered", 1))

    def test_clearing_an_unsubmitted_paste_allows_undo(self):
        ident = self.interrupted_paste()
        self.m.auto_type_ok(self.s)
        self.m.input_clear(self.s.id, self.s.request_run, self.m.input_hold(self.s))
        self.assertEqual(self.reopen(ident)["state"], "open")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.deliveries(ident)), (1, 0))

    def test_mailbox_read_error_defers_delivery_until_the_hook_receipt_can_be_read(self):
        self.settle(self.ask("Merge the patch", kind="action", blocking=True))
        self.poll()
        self.assertIn("Merge the patch", self.hook())
        self.restart()
        self.live(self.s, "waiting")
        with mock.patch.object(common, "safe_listdir", side_effect=PermissionError("mailbox unreadable")):
            self.poll()
        self.assertEqual((self.files(), self.pty.typed, self.deliveries()), (["q1.taken"], [], 0))
        self.poll()
        self.assertEqual((self.files(), self.pty.typed, self.deliveries()), ([], [], 1))

    def test_restart_records_hook_receipts_before_the_old_box_is_replaced(self):
        self.settle(self.ask("Merge the patch", kind="action", blocking=True))
        self.poll()
        self.assertIn("Merge the patch", self.hook())
        self.s.state, self.s.pid, self.s.runtime = "exited", None, "direct"
        self.restart()

        def replace(s):
            self.sessions.sessioncfg.fresh_dir(s.box)
            self.live(s, "waiting")

        with mock.patch.object(self.m, "_start_direct", side_effect=replace) as start:
            self.m._start(self.s)
        start.assert_called_once_with(self.s)
        self.poll()
        self.assertEqual((self.files(), self.pty.typed, self.deliveries()), ([], [], 1))

    def test_idle_task_updates_wait_and_then_join_a_single_prompt(self):
        q1 = self.ask("Merge the patch", kind="action")
        q2 = self.ask("Try the build", kind="review")
        q3 = self.ask("Which currency?")
        self.settle(q1)
        self.settle(q2, "declined")
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((self.files(), self.pty.typed, self.deliveries(q1)), ([], [], 0))
        self.answer(q3)
        self.poll()
        typed, = self.pty.typed
        self.assertEqual(typed.count("op=close"), 1)
        self.assertIn('The user did the task q1 "Merge the patch".', typed)
        self.assertIn('The user will not do the task q2 "Try the build": do not count on it and do not ask for it again.', typed)
        self.assertEqual([self.deliveries(i) for i in (q1, q2, q3)], [1, 1, 1])
        self.assertEqual([q["id"] for q in self.track({"op": "read"})["questions"]], [q3])

    def test_a_blocking_task_types_at_a_prompt_and_takes_other_updates_with_it(self):
        waiting = self.ask("Run the import", kind="action", blocking=True)
        other = self.ask("Review the export", kind="review")
        self.settle(waiting)
        self.settle(other)
        self.live(self.s, "waiting")
        self.poll()
        typed, = self.pty.typed
        self.assertEqual(typed.count("The user did the task"), 2)
        self.assertNotIn("close", typed)
        self.assertEqual((self.point(waiting)["state"], self.point(other)["state"]), ("delivered", "delivered"))

    def test_the_hook_batches_tasks_and_its_receipts_survive_a_failed_write_and_restart(self):
        for title in ("Open the report", "Check the export"):
            self.settle(self.ask(title, kind="review"))
        self.poll()
        self.assertEqual(self.hook().count("The user did the task"), 2)
        with mock.patch.object(tracks, "delivered", side_effect=OSError("log unavailable")):
            self.poll()
        self.assertEqual(self.files(), ["q1.taken", "q2.taken"])
        self.restart()
        self.poll()
        self.assertEqual((self.hook(), self.pty.typed, self.deliveries(), self.deliveries("q2")), ("", [], 1, 1))

    def test_undo_claims_the_offer_even_when_the_daemon_has_restarted(self):
        ident = self.ask("Merge the patch", kind="action")
        self.settle(ident)
        self.poll()
        self.restart()
        self.assertEqual(self.reopen(ident), {"id": ident, "state": "open", "session": self.s.id})
        self.poll()
        self.assertEqual((self.hook(), self.files(), self.point()["state"], self.deliveries()), ("", [], "open", 0))

    def test_undo_loses_when_the_hook_claims_during_the_request(self):
        ident = self.ask("Merge the patch", kind="action")
        self.settle(ident)
        self.poll()
        unlink = common.safe_unlink
        told = []

        def claim_first(box, rel):
            if rel.endswith("/q1.json") and not told:
                told.append(self.hook())
            return unlink(box, rel)

        with mock.patch.object(common, "safe_unlink", side_effect=claim_first):
            with self.assertRaisesRegex(ValueError, "agent already got the task update"):
                self.reopen(ident)
        self.assertIn("Merge the patch", told[0])
        self.assertEqual((self.point()["state"], self.deliveries()), ("delivered", 1))
        with self.assertRaisesRegex(ValueError, "agent already got the task update"):
            self.reopen(ident)

    def test_undo_of_a_text_answer_leaves_the_offer_alone(self):
        ident = self.ask()
        self.answer(ident)
        self.poll()
        with self.assertRaisesRegex(ValueError, "no task update"):
            self.reopen(ident)
        self.assertEqual(self.files(), ["q1.json"])
        self.assertIn("The second one.", self.hook())

    def test_undo_is_too_late_after_the_terminal_got_the_task_even_if_the_log_write_failed(self):
        ident = self.ask("Merge the patch", kind="action", blocking=True)
        self.settle(ident)
        self.live(self.s, "waiting")
        with mock.patch.object(tracks, "delivered", side_effect=OSError("log unavailable")):
            self.poll()
            self.assertEqual(self.point()["state"], "answered")
            with self.assertRaisesRegex(ValueError, "agent already got the task update"):
                self.reopen(ident)
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((len(self.pty.typed), self.point()["state"], self.deliveries()), (1, "delivered", 1))

    def test_read_repeats_settlements_including_a_hook_claim_without_a_reply(self):
        for title in ("Open the report", "Check the export"):
            self.settle(self.ask(title, kind="review"))
        self.poll()
        os.rename(os.path.join(self.folder(), "q2.json"), os.path.join(self.folder(), "q2.taken"))
        result = self.track({"op": "read"})
        task, claimed = result["settlements"]
        self.assertEqual((task["id"], task["settled"], task["text"]), ("q1", "done", '[piper] The user did the task q1 "Open the report".'))
        self.assertEqual(claimed["id"], "q2")
        self.assertNotIn("answer", task)
        self.assertEqual((result["questions"], self.hook(), self.deliveries(), self.deliveries("q2")), ([], "", 1, 1))
        self.assertEqual({p["id"] for p in self.track({"op": "read"})["settlements"]}, {"q1", "q2"})
        self.assertEqual((self.deliveries(), self.deliveries("q2")), (1, 1))

    def test_read_recovers_a_settlement_recorded_before_a_later_write_failed(self):
        for title in ("Open the report", "Check the export"):
            self.settle(self.ask(title, kind="review"))
        delivered = tracks.delivered

        def fail_second(repo, session, ids):
            if ids == ["q2"]:
                raise OSError("log unavailable")
            return delivered(repo, session, ids)

        with mock.patch.object(tracks, "delivered", side_effect=fail_second), self.assertRaises(OSError):
            self.track({"op": "read"})
        self.assertEqual((self.deliveries(), self.deliveries("q2")), (1, 0))
        self.assertEqual({p["id"] for p in self.track({"op": "read"})["settlements"]}, {"q1", "q2"})

    def test_read_returns_only_the_latest_twenty_recent_deliveries_of_its_session(self):
        now = time.time()
        for i in range(22):
            ident = self.ask("Review report %d" % i, kind="review")
            self.settle(ident)
            tracks.record(self.repo, "host", lambda _: ("point.state", "", {"point": ident, "state": "delivered"}),
                          now=now - (86401 if i == 21 else 60 - i))
        other = self.session()
        ident = self.ask("Review another report", s=other, kind="review")
        self.m.track_settle(self.repo, ident, "done", other.id)
        tracks.delivered(self.repo, other.id, [ident])
        self.assertEqual([p["id"] for p in self.track({"op": "read"})["settlements"]], ["q%d" % i for i in range(21, 1, -1)])


if __name__ == "__main__":
    unittest.main()
