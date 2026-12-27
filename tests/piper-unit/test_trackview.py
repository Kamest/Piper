"""Tracks in the GUI (module `tracks`): what the view, /api/state and Needs you say about the questions, and that only the
GUI's token answers them."""
import json
import os
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import feed
import piperd
import tracks
import trackview
from test_piperd import get, post
from test_tracks_answers import AnswerBase


class ViewBase(AnswerBase):
    def leave_out(self, *keys):
        os.makedirs(tracks.DIR, exist_ok=True)
        common.write_json(tracks.CONFIG_FILE, {"skip": list(keys)})

    def rows(self):
        return [a for a in self.m.queue_summary()["actions"] if a["source"] == "track"]

    def list(self, repo=""):
        return self.m.tracks_list(repo)


class ListTest(ViewBase):
    def test_the_view_names_the_repository_and_lists_what_is_open_and_what_was_answered(self):
        self.track({"op": "open", "title": "Checkout"})
        self.ask("Which currency?", track="t1", options=["EUR", "CZK"])
        self.ask("Which colour?")
        self.ask("Which font?")
        self.answer("q2")
        self.track({"op": "close", "id": "q2"})
        self.track({"op": "close", "id": "q3"})   # withdrawn: no answer to show
        out = self.list()
        self.assertEqual(out["repos"], [{"id": self.repo, "project": "team-x/trackshop", "open": 1, "blocking": 0}])
        self.assertEqual((out["repo"], [t["title"] for t in out["tracks"]]), (self.repo, ["Checkout"]))
        self.assertEqual([p["id"] for p in out["points"]], ["q1"])
        self.assertEqual(([p["id"] for p in out["over"]], out["over_total"]), (["q2"], 1))
        self.assertEqual((out["damaged"], out["settings_error"], out["scribe"]["on"], out["scribe"]["daily"]), (0, False, True, 200))

    def test_an_answer_that_was_not_taken_over_yet_stays_in_the_list(self):
        self.ask()
        self.answer()
        self.assertEqual([(p["id"], p["state"]) for p in self.list()["points"]], [("q1", "answered")])
        self.assertEqual(self.m.tracks_summary()["open"], 0)

    def test_the_repository_that_needs_the_human_most_is_picked_unless_one_is_asked_for(self):
        self.ask()
        other = self.session("team-x/trackblog")
        self.live(other)
        self.ask("Stop here?", other, blocking=True)
        blog = self.m._tracks_repo(other)
        self.assertEqual(self.list()["repo"], blog)
        self.assertEqual(self.list(self.repo)["repo"], self.repo)
        self.assertEqual(self.list("f" * 24)["repo"], blog)
        self.assertEqual([r["project"] for r in self.list()["repos"]], ["team-x/trackblog", "team-x/trackshop"])

    def test_the_newest_answers_come_first_and_not_all_of_them(self):
        for n in range(3):
            self.ask("Question %d?" % n)
            tracks.record(self.repo, "human", lambda _s, n=n: ("point.message", "", {"point": "q%d" % (n + 1), "text": "Yes."}))
            tracks.record(self.repo, "agent", lambda _s, n=n: ("point.state", "", {"point": "q%d" % (n + 1), "state": "resolved"}),
                          now=1_800_000_000 + n)
        with mock.patch.object(trackview, "OVER_MAX", 2):
            out = self.list()
        self.assertEqual(([p["id"] for p in out["over"]], out["over_total"]), (["q3", "q2"], 3))

    def test_a_left_out_project_is_not_shown_and_cannot_be_answered(self):
        self.ask(blocking=True)
        self.leave_out("team-x/trackshop")
        self.assertEqual((self.list()["repos"], self.rows(), self.m.tracks_summary()["open"]), ([], [], 0))
        with self.assertRaises(KeyError):
            self.m.tracks_post("answer", {"repo": self.repo, "id": "q1", "text": "Yes."})
        self.assertEqual(self.point()["state"], "open")

    def test_a_left_out_worktree_project_hides_only_its_sessions(self):
        """Two projects of one repository: the questions of the one that is left out disappear."""
        self.ask("Mine?")
        other = self.session("team-x/trackother", path=self.s.path)
        self.live(other)
        self.ask("Hidden?", other)
        self.leave_out("team-x/trackother")
        self.assertEqual([p["title"] for p in self.list()["points"]], ["Mine?"])
        self.assertEqual(len(tracks.load(self.repo)["points"]), 2)   # what is shown is a copy

    def test_a_damaged_list_of_exceptions_shows_nothing_and_says_why(self):
        self.ask()
        with open(tracks.CONFIG_FILE, "w") as f:
            f.write("{")
        self.assertEqual((self.list()["repos"], self.list()["settings_error"]), ([], True))

    def test_a_forgotten_session_leaves_its_questions_in_the_view(self):
        self.ask(blocking=True)
        self.m.sessions.pop(self.s.id)
        self.assertEqual([p["id"] for p in self.list()["points"]], ["q1"])
        self.assertEqual(self.rows(), [])   # an answer would reach nobody

    def test_an_unknown_repository_has_no_name(self):
        self.ask()
        os.rename(os.path.join(tracks.DIR, self.repo), os.path.join(tracks.DIR, "e" * 24))
        self.assertEqual([(r["id"], r["project"]) for r in self.list()["repos"]], [("e" * 24, "")])

    def test_neither_the_list_nor_the_state_runs_git(self):
        self.ask(blocking=True)
        with mock.patch.object(self.m, "repo_top", side_effect=AssertionError("git")):
            self.assertEqual(self.list()["repo"], self.repo)
            self.assertEqual((self.m.tracks_summary()["blocking"], len(self.rows())), (1, 1))

    def test_the_log_is_read_again_only_after_a_change(self):
        self.ask()
        first = self.m.tracks_summary()["v"]
        with mock.patch.object(tracks, "load", side_effect=AssertionError("read again")):
            self.assertEqual(self.m.tracks_summary()["v"], first)
        self.answer()
        self.assertNotEqual(self.m.tracks_summary()["v"], first)
        self.assertEqual(self.list()["points"][0]["state"], "answered")


class NeedsYouTest(ViewBase):
    def test_only_a_blocking_question_is_there_and_it_leaves_with_the_answer(self):
        self.ask("Which colour?")
        self.ask("Which currency?", blocking=True)
        row, = self.rows()
        self.assertEqual((row["title"], row["level"], row["body"]), ("Which currency?", "blocked", self.s.title))
        self.assertEqual(row["actions"], [{"op": "track", "label": "Answer", "args": {"repo": self.repo, "point": "q2"}}])
        self.assertNotIn("session", row["subject"])   # it would hide the session's own rows
        self.assertAlmostEqual(row["since"], time.time(), delta=60)
        self.answer("q2")
        self.assertEqual(self.rows(), [])

    def test_a_dismissed_question_leaves_too(self):
        self.ask(blocking=True)
        self.assertEqual(self.m.tracks_post("dismiss", {"repo": self.repo, "id": "q1"}), {"id": "q1", "state": "withdrawn"})
        self.assertEqual((self.rows(), self.list()["points"]), ([], []))

    def test_the_level_is_one_the_queue_can_sort(self):
        self.ask(blocking=True)
        self.assertIn(self.rows()[0]["level"], feed.LEVELS)
        self.assertNotIn("error", self.m.queue_summary())


class OffTest(ViewBase):
    def test_off_there_is_no_field_no_row_and_no_route(self):
        self.ask(blocking=True)
        _env.set_modules(self, tracks=False)
        self.assertEqual((self.m.tracks_summary(), self.rows(), self.list()["repos"]), (None, [], []))
        with mock.patch.object(piperd, "MANAGER", self.m):
            tok = common.own_token("gui")
            self.assertNotIn("tracks", json.loads(get("/api/state", token=tok)[2]))
            self.assertEqual(get("/api/tracks", token=tok)[0], 404)
            self.assertEqual(post("/api/tracks/answer", {"repo": self.repo, "id": "q1", "text": "x"}, tok)[0], 404)


class RouteTest(ViewBase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(piperd, "MANAGER", self.m)
        p.start()
        self.addCleanup(p.stop)
        self.tok = common.own_token("gui")
        self.ask(options=["EUR", "CZK"], blocking=True)

    def send(self, op, tok=None, **body):
        code, _, raw = post("/api/tracks/" + op, dict({"repo": self.repo, "id": "q1"}, **body), tok or self.tok)
        return code, json.loads(raw)

    def test_the_gui_reads_and_answers(self):
        self.assertEqual(json.loads(get("/api/state", token=self.tok)[2])["tracks"]["blocking"], 1)
        self.assertEqual(json.loads(get("/api/tracks?repo=" + self.repo, token=self.tok)[2])["points"][0]["title"], "Which currency?")
        self.assertEqual(self.send("answer", option="b")[0], 200)
        self.assertEqual(self.point()["answers"][0]["text"], "CZK")
        self.poll()
        self.assertEqual(self.files(), ["q1.json"])   # on its way to the session

    def test_another_token_neither_reads_nor_answers(self):
        tty = common.own_token("tty")
        self.assertNotIn("tracks", json.loads(get("/api/state", token=tty)[2]))
        for code, body in ((get("/api/tracks", token=tty)[0], b""), (self.send("answer", tty, text="Yes.")[0], b""),
                           (self.send("dismiss", tty)[0], b"")):
            self.assertEqual((code, body), (403, b""))
        self.assertEqual(self.point()["state"], "open")

    def test_what_cannot_be_answered_is_refused_and_leaves_no_trace(self):
        for body, want in (({"text": ""}, 409), ({"text": 7}, 409), ({"text": ["x"]}, 409), ({"option": "e"}, 409),
                           ({"text": "x" * (tracks.ANSWER_MAX + 1)}, 409), ({"text": "x", "id": "q9"}, 404),
                           ({"text": "x", "repo": "f" * 24}, 404), ({"text": "x", "repo": "../.."}, 404)):
            self.assertEqual(self.send("answer", **body)[0], want, body)
        self.assertEqual((self.point()["state"], trackview.repos()), ("open", [self.repo]))
        self.send("answer", text="Yes.")
        self.assertEqual(self.send("answer", text="No.")[0], 409)   # answered meanwhile in another window
        self.assertEqual([a["text"] for a in self.point()["answers"]], ["Yes."])

    def test_an_unknown_route_is_not_found(self):
        self.assertEqual((get("/api/tracks/log", token=self.tok)[0], self.send("open")[0]), (404, 404))


class TimesheetTest(ViewBase):
    def test_answering_is_not_booked_as_work(self):
        """The human's decision: the time spent answering here does not count."""
        self.ask()
        with mock.patch.object(self.m, "ts_record") as book, \
                mock.patch.object(self.m, "_last_key", return_value={"key_at": 5.0, "enter_at": 5.0}):
            self.m._note_submit(self.s, {"ts": time.time()})   # what the human typed before
            self.answer()
            self.s.state, self.s.idle = "waiting", True
            self.poll()
            self.assertEqual(self.pty.enters, 1)
            event = {"ts": time.time(), "prompt": self.pty.typed[0]}   # the prompt's hook comes back
            human = self.m._note_submit(self.s, event)
            self.assertIs(human, False)
            self.m.ts_prompt_event(self.s, event, human=human)
        book.assert_not_called()


if __name__ == "__main__":
    unittest.main()
