"""Tracks in the GUI (module `tracks`): what the view, /api/state and Needs you say about the questions, and that only the
GUI's token answers them."""
import base64
import contextlib
import io
import json
import os
import shutil
import time
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import feed
import linesched
import piperd
import projects
import remotes
import settings
import tracks
import trackscribe
import trackview
import trackview
from test_piperd import HOST, get, post, request
from test_tracks_answers import AnswerBase


class ViewBase(AnswerBase):
    def setUp(self):
        super().setUp()
        self.m._scribe_cached = self.m._scribe_plan_cached = self.m._scribe_rules_cached = None

    def leave_out(self, *keys):
        os.makedirs(tracks.DIR, exist_ok=True)
        common.write_json(tracks.CONFIG_FILE, {"skip": list(keys)})

    def rows(self):
        return [a for a in self.m.queue_summary()["actions"] if a["source"] == "track"]

    def list(self, repo=""):
        return self.m.tracks_list(repo)

    def stop_search_at_daily_limit(self):
        settings.update("tracks", {"scribe": True, "scribe_daily": 1})
        common.write_json(trackscribe.FILE, {"day": trackscribe._today(), "calls": 1})
        self.m._scribe_cached = None
        self.s.ev_live = True
        self.s.track_asked = False
        self.m._scribe_stop(self.s, {"last": "May I push?"}, True)
        self.m._scribe_tick(self.s)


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
        self.assertEqual((out["damaged"], out["settings_error"], out["scribe"]["on"], out["scribe"]["daily"]), (0, False, False, 200))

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
        self.track({"op": "open", "title": "My work"})
        other = self.session("team-x/trackother", path=self.s.path)
        self.live(other)
        self.ask("Hidden?", other, blocking=True)
        self.track({"op": "open", "title": "Hidden work"}, other)
        self.leave_out("team-x/trackother")
        out, summary = self.list(), self.m.tracks_summary()
        self.assertEqual(([p["title"] for p in out["points"]], [t["title"] for t in out["tracks"]]), (["Mine?"], ["My work"]))
        self.assertEqual((self.rows(), summary["open"], summary["blocking"]), ([], 1, 0))
        for op in ("answer", "dismiss"):
            with self.assertRaises(KeyError):
                self.m.tracks_post(op, {"repo": self.repo, "id": "q2", "text": "Yes."})
        self.assertEqual(self.point("q2")["state"], "open")
        self.assertEqual(len(tracks.load(self.repo)["points"]), 2)   # what is shown is a copy

    def test_a_left_out_project_stays_hidden_when_its_session_is_forgotten(self):
        """The log says whose a question is, also once its session is gone."""
        self.ask("Mine?")
        other = self.session("team-x/trackother", path=self.s.path)
        self.live(other)
        self.ask("Hidden?", other)
        self.leave_out("team-x/trackother")
        self.m.sessions.pop(other.id)
        both = dict(projects.load(), **{"team-x/trackother": {"key": "team-x/trackother", "path": self.s.path}})
        for known in (both, projects.load()):   # Piper may have forgotten the project as well
            with self.subTest(projects=len(known)), mock.patch.object(projects, "load", return_value=known):
                self.assertEqual([p["title"] for p in self.list()["points"]], ["Mine?"])
                self.assertEqual(self.m.tracks_summary()["open"], 1)
                for op in ("answer", "dismiss"):
                    with self.assertRaises(KeyError):
                        self.m.tracks_post(op, {"repo": self.repo, "id": "q2", "text": "Yes."})
        self.assertEqual(self.point("q2")["state"], "open")

    def test_a_forgotten_session_of_another_project_stays_in_the_view(self):
        self.ask("Mine?")
        self.leave_out("team-x/trackother")
        self.m.sessions.pop(self.s.id)
        both = dict(projects.load(), **{"team-x/trackother": {"key": "team-x/trackother", "path": self.s.path}})
        with mock.patch.object(projects, "load", return_value=both):
            self.assertEqual([p["title"] for p in self.list()["points"]], ["Mine?"])

    def test_what_was_asked_before_a_left_out_project_was_renamed_stays_hidden(self):
        self.ask()   # under the old key
        self.s.project = "team-x/renamed"
        self.leave_out("team-x/renamed")
        with mock.patch.object(projects, "load", return_value={"team-x/renamed": {"key": "team-x/renamed", "path": self.s.path}}):
            self.assertEqual(self.list()["repos"], [])
            other = self.session("team-x/trackother", path=self.s.path)   # and where another project shares the repository
            self.live(other)
            self.ask("Shown?", other)
            self.assertEqual([p["title"] for p in self.list()["points"]], ["Shown?"])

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
        self.assertEqual([r["project"] for r in self.list()["repos"]], ["team-x/trackshop"])   # from the project list
        self.leave_out("team-x/trackshop")
        self.assertEqual(self.list()["repos"], [])

    def test_an_unknown_repository_has_the_name_its_questions_were_written_under(self):
        self.ask()
        os.rename(os.path.join(tracks.DIR, self.repo), os.path.join(tracks.DIR, "e" * 24))
        self.assertEqual([(r["id"], r["project"]) for r in self.list()["repos"]], [("e" * 24, "team-x/trackshop")])

    def test_a_left_out_project_that_piper_no_longer_knows_stays_hidden(self):
        self.ask()
        self.leave_out("team-x/trackshop")
        self.m.sessions.pop(self.s.id)
        with mock.patch.object(projects, "load", return_value={}):
            self.assertEqual((self.list()["repos"], self.m.tracks_summary()["open"]), ([], 0))
            with self.assertRaises(KeyError):
                self.m.tracks_post("dismiss", {"repo": self.repo, "id": "q1"})
        self.assertEqual(self.point()["state"], "open")

    def test_an_unknown_repository_is_shown_when_it_cannot_be_the_left_out_one(self):
        self.ask()
        os.rename(os.path.join(tracks.DIR, self.repo), os.path.join(tracks.DIR, "e" * 24))
        self.leave_out("team-x/trackblog")   # Piper knows its repository: another one
        self.assertEqual([(r["id"], r["open"]) for r in self.list()["repos"]], [("e" * 24, 1)])

    def test_a_log_that_cannot_be_read_takes_down_neither_the_state_nor_the_queue(self):
        self.ask(blocking=True)
        bad, look = "a" * 24, tracks.look
        os.mkdir(os.path.join(tracks.DIR, bad))

        def broken(repo):
            if repo == bad:
                raise PermissionError(13, "Permission denied", tracks._file(repo, "log.jsonl"))
            return look(repo)
        out = io.StringIO()
        before = self.m.tracks_summary()["v"]
        with mock.patch.object(piperd, "MANAGER", self.m), mock.patch.object(tracks, "look", side_effect=broken), \
                contextlib.redirect_stdout(out):
            code, _, raw = get("/api/state", token=common.own_token("gui"))
            self.assertEqual((code, json.loads(raw)["tracks"]["open"]), (200, 1))
            self.assertEqual([r["title"] for r in self.rows()], ["Which currency?"])
            got = self.list()
            self.assertEqual(([r["id"] for r in got["repos"]], got["unreadable"]), ([self.repo], 1))
            self.assertNotEqual(self.m.tracks_summary()["v"], before)
        said = [line for line in out.getvalue().splitlines() if "tracks" in line]
        self.assertEqual(len(said), 1, said)   # not with every poll
        self.assertIn("PermissionError", said[0])
        self.assertNotIn(tracks.DIR, said[0])
        self.assertEqual((self.list()["unreadable"], self.m.tracks_summary()["v"]), (0, before))

    def test_the_version_changes_with_the_tracks_and_with_what_is_said_about_the_search(self):
        self.ask()
        other = self.session("team-x/trackother", path=self.s.path)
        self.live(other)
        self.track({"op": "open", "title": "Of the other project"}, other)
        settings.update("tracks", {"scribe": True})
        self.s.track_asked = False

        def scribe(**doc):
            common.write_json(trackscribe.FILE, dict({"day": trackscribe._today(), "calls": 3, "error": "", "at": 0.0}, **doc))
            self.m._scribe_cached = None
        scribe()
        was = self.m.tracks_summary()["v"]
        scribe(calls=4)
        self.assertEqual(self.m.tracks_summary()["v"], was, "every reading would load the list again")
        limit = {"calls": 200, "stop": "limit", "stop_at": time.time()}
        for name, change in (("a search failed", lambda: scribe(error="not logged in", at=1.0)),
                             ("it failed again", lambda: scribe(error="not logged in", at=2.0)),
                             ("the limit is used up", lambda: (self.m._scribe_stop(self.s, {"last": "Push?"}, True), scribe(**limit))),
                             ("a new day", lambda: scribe(**dict(limit, day="2020-01-01"))),
                             ("a project is left out", lambda: self.leave_out("team-x/trackother")),
                             ("the search is switched on", lambda: common.write_json(
                                 tracks.CONFIG_FILE, {"skip": ["team-x/trackother"], "scribe": True}))):
            with self.subTest(name):
                change()
                self.m._scribe_rules_cached = None
                now = self.m.tracks_summary()["v"]
                self.assertNotEqual(now, was)
                was = now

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

    def test_a_removed_session_has_no_row(self):
        self.ask(blocking=True)
        self.s.hidden = True
        self.assertEqual(self.rows(), [])

    def test_the_level_is_one_the_queue_can_sort(self):
        self.ask(blocking=True)
        self.assertIn(self.rows()[0]["level"], feed.LEVELS)
        self.assertNotIn("error", self.m.queue_summary())

    def test_one_search_row_even_without_a_repository_and_dismissal_expires_with_the_stop(self):
        self.stop_search_at_daily_limit()
        self.assertEqual(self.list()["repos"], [])
        row, = self.rows()
        self.assertEqual((row["level"], row["title"], row["since"]),
                         ("waiting", "Questions may be missing: 1 reply unread", self.list()["scribe"]["at"]))
        self.assertEqual(row["subject"], {"type": "track", "key": "", "label": "Tracks"})
        self.assertEqual(row["actions"], [{"op": "track", "label": "Open Tracks", "args": {}}])
        self.assertEqual(row["body"], "The daily search limit was reached. Tracks offers to read them.")
        self.assertTrue({"until", "reason"}.isdisjoint(row))
        version = self.m.tracks_summary()["v"]
        other = self.session("team-x/trackblog")
        other.ev_live = True
        self.m._scribe_stop(other, {"last": "May I deploy?"}, True)
        self.m._scribe_tick(other)
        grown, = self.rows()
        self.assertEqual((grown["key"], grown["title"]), (row["key"], "Questions may be missing: 2 replies unread"))
        self.assertNotEqual(self.m.tracks_summary()["v"], version)
        self.assertEqual(self.m.feed_dismiss(row["key"]), {"ok": True})
        self.assertEqual(self.rows(), [])
        self.ask(blocking=True)
        self.m.scribe_search({"do": "go", "why": "limit", "until": self.list()["scribe"]["until"]})
        self.assertEqual([r["level"] for r in self.rows()], ["blocked"])
        self.m.scribe_search({"do": "rest"})
        blocking, restarted = self.rows()
        self.assertEqual((blocking["level"], restarted["level"]), ("blocked", "waiting"))
        self.assertNotEqual(restarted["key"], row["key"])
        settings.update("tracks", {"scribe": False})
        self.m._scribe_rules_cached = None
        self.assertEqual([r["level"] for r in self.rows()], ["blocked"])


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
            self.assertEqual(post("/api/tracks/search", {"do": "read"}, tok)[0], 404)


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

    def test_the_gui_dismisses_a_question(self):
        code, out = self.send("dismiss")
        self.assertEqual((code, out["state"], self.point()["state"]), (200, "withdrawn", "withdrawn"))

    def test_another_token_neither_reads_nor_answers(self):
        tty = common.own_token("tty")
        self.assertNotIn("tracks", json.loads(get("/api/state", token=tty)[2]))
        self.assertEqual((get("/api/tracks", token=tty)[0], self.send("answer", tty, text="Yes.")[0], self.send("dismiss", tty)[0]),
                         (403, 403, 403))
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

    def test_an_error_of_the_file_system_does_not_name_the_file(self):
        wrong = PermissionError(13, "Permission denied", tracks._file(self.repo, "log.jsonl"))
        with mock.patch.object(self.m, "tracks_list", side_effect=wrong):
            code, _, raw = get("/api/tracks", token=self.tok)
        self.assertEqual(code, 409)
        self.assertIn("PermissionError", json.loads(raw)["error"])
        self.assertNotIn(tracks.DIR, json.loads(raw)["error"])

    def test_an_unknown_route_is_not_found(self):
        self.assertEqual((get("/api/tracks/log", token=self.tok)[0], self.send("open")[0]), (404, 404))

    def test_search_routes_validate_bodies_scope_and_the_visible_reason(self):
        route = "/api/tracks/search"
        self.assertEqual(post(route, {"do": "read"}, self.tok)[0], 409)
        self.assertEqual(post(route, {"do": "read"}, common.own_token("tty"))[0], 403)
        self.assertEqual(get(route, token=self.tok)[0], 404)
        self.stop_search_at_daily_limit()
        for body, want in ((None, 400), ([], 400), ({}, 409), ({"do": {}}, 409), ({"do": "start"}, 409),
                           ({"do": "go"}, 409), ({"do": "go", "why": []}, 409), ({"do": "go", "why": "full"}, 409),
                           ({"do": "go", "why": "plan"}, 409), ({"do": "retry", "why": "limit"}, 409),
                           ({"do": "read", "text": "unneeded"}, 409)):
            self.assertEqual(post(route, body, self.tok)[0], want, body)
        self.assertEqual((self.list()["scribe"]["lifted"], self.list()["scribe"]["error"]), ({}, "limit"))
        with mock.patch.object(common, "audit") as audit:
            code, _, raw = post(route, {"do": "go", "why": "limit", "until": self.list()["scribe"]["until"]}, self.tok)
            self.assertEqual((code, json.loads(raw)["ok"]), (200, True))
        audit.assert_any_call({"event": "track-scribe-search", "do": "go", "why": "limit"})
        code, _, raw = get("/api/tracks", token=self.tok)
        scribe = json.loads(raw)["scribe"]
        self.assertEqual(code, 200)
        self.assertEqual(scribe, {"day": trackscribe._today(), "on": True, "calls": 1, "daily": 1, "error": "", "at": 0,
                                  "unread": 0, "newest": 0, "until": None, "lifted": {"limit": trackscribe._midnight(time.time())}})
        self.assertEqual(post(route, {"do": "rest"}, self.tok)[0], 200)
        self.assertEqual(post(route, {"do": "read", "newest": self.list()["scribe"]["newest"]}, self.tok)[0], 200)
        self.assertEqual(post(route, {"do": "retry"}, self.tok)[0], 200)


class TimesheetTest(ViewBase):
    def test_answering_is_not_booked_as_work(self):
        """The human's decision: the time spent answering here does not count."""
        self.ask()
        with mock.patch.object(self.m, "ts_record") as book, \
                mock.patch.object(self.m, "_last_key", return_value={"key_at": 5.0, "enter_at": 5.0}):
            self.m._note_submit(self.s, {"ts": time.time()})   # what the human typed before
            self.m.tracks_post("answer", {"repo": self.repo, "id": "q1", "text": "Yes."})   # the way the GUI takes
            self.s.state, self.s.idle = "waiting", True
            self.poll()
            self.assertEqual(self.pty.enters, 1)
            event = {"ts": time.time(), "prompt": self.pty.typed[0]}   # the prompt's hook comes back
            human = self.m._note_submit(self.s, event)
            self.assertIs(human, False)
            self.m.ts_prompt_event(self.s, event, human=human)
        book.assert_not_called()


class TaskRouteTest(ViewBase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(piperd, "MANAGER", self.m)
        p.start()
        self.addCleanup(p.stop)
        self.tok = common.own_token("gui")

    def send(self, op, **body):
        code, _, raw = post("/api/tracks/" + op, dict({"repo": self.repo}, **body), self.tok)
        return code, json.loads(raw)

    def grouped(self, session=""):
        url = "/api/tracks?all=1" + ("&session=" + session if session else "")
        code, _, raw = get(url, token=self.tok)
        self.assertEqual(code, 200)
        return json.loads(raw)

    def waits(self, session=""):
        return {p["id"]: (p["waits"], p["waits_count"])
                for g in self.grouped(session)["groups"] for s in g["sessions"] for p in s["points"] if "waits" in p}

    def test_waits_is_available_right_after_answering_and_follows_the_delivery_route(self):
        question = self.ask()
        other = self.ask("Which rate?")
        self.assertEqual(self.send("answer", id=question, text="Yes.")[0], 200)
        self.assertEqual(self.waits(), {question: ("step", 1)})
        self.assertEqual(self.send("answer", id=other, text="Daily.")[0], 200)
        self.assertEqual(self.waits(), {question: ("step", 2), other: ("step", 2)})
        self.assertEqual([(p["waits"], p["waits_count"]) for p in self.list()["points"]], [("step", 2)] * 2)
        self.s.agent = "codex"
        self.assertEqual(set(self.waits().values()), {("turn", 2)})
        self.s.agent = "claude"
        with mock.patch.object(self.m.quiet, "blocked", return_value="Quiet window"):
            self.assertEqual(set(self.waits().values()), {("prompt", 2)})
            self.poll()
            self.assertEqual(self.files(), [])
        self.s.screen_wait = True
        self.assertEqual(set(self.waits().values()), {("prompt", 2)})
        self.poll()
        self.assertEqual(self.files(), [])
        self.s.screen_wait = False
        self.live(self.s, "waiting")
        self.pty.keys(self.s.id, b"my draft")
        self.assertEqual(set(self.waits().values()), {("prompt", 2)})
        self.poll()
        self.assertEqual((self.files(), self.pty.typed), ([], []))
        self.s.state, self.s.pid = "exited", None
        self.assertEqual(set(self.waits().values()), {("resume", 2)})
        self.s.hidden = True
        self.assertEqual(set(self.waits().values()), {("gone", 2)})
        self.m.sessions.pop(self.s.id)
        self.assertEqual(set(self.waits().values()), {("gone", 2)})

    def test_waits_counts_the_message_and_omits_points_the_hook_already_took(self):
        first = self.ask()
        second = self.ask("Which rate?")
        task = self.ask("Review the export", kind="review")
        opened = self.ask("Which colour?")
        self.answer(first, "x" * tracks.ANSWER_MAX)
        self.answer(second, "y" * tracks.ANSWER_MAX)
        self.send("settle", id=task, how="done")
        self.assertEqual(self.waits(), {first: ("step", 1), second: ("step", 2), task: ("step", 2)})
        self.poll()
        self.assertIn("id=q1.", self.hook())
        self.assertEqual(self.waits(), {second: ("step", 2), task: ("step", 2)})
        self.poll()
        self.assertEqual([p["id"] for p in self.list()["points"]], [first, second, opened])
        self.assertIn("q2", self.hook())
        self.assertEqual(self.waits(), {})

    def test_passive_tasks_wait_for_another_message_at_an_idle_prompt(self):
        task = self.ask("Review the export", kind="review")
        question = self.ask()
        self.live(self.s, "waiting")
        self.assertEqual(self.send("settle", id=task, how="done")[0], 200)
        self.assertEqual(self.waits(), {task: ("next", 1)})
        self.poll()
        self.assertEqual(self.pty.typed, [])
        self.answer(question)
        self.assertEqual(self.waits(), {task: ("prompt", 2), question: ("prompt", 2)})
        self.poll()
        self.assertEqual((len(self.pty.typed), self.waits()), (1, {}))

    def test_a_working_claude_without_a_mailbox_waits_for_the_turn(self):
        self.ask()
        self.answer()
        shutil.rmtree(self.folder())
        self.assertEqual(self.waits(), {"q1": ("turn", 1)})
        self.poll()
        self.assertEqual(self.pty.typed, [])

    def test_waits_reads_the_mailbox_and_terminal_without_delivery_or_manager_locks(self):
        self.ask()
        self.answer()
        self.live(self.s, "waiting")
        names, pending = self.m._answer_names, self.m.input_pending

        def unlocked(probe, s):
            for lock in (s.answers_lock, s.turn_action_lock, self.m.lock):
                self.assertTrue(lock.acquire(blocking=False))
                lock.release()
            return probe(s)

        with mock.patch.object(self.m, "_answer_names", side_effect=lambda s: unlocked(names, s)) as files, \
                mock.patch.object(self.m, "input_pending", side_effect=lambda s: unlocked(pending, s)) as keys:
            self.assertEqual(self.waits(), {"q1": ("prompt", 1)})
        files.assert_called_once_with(self.s)
        keys.assert_called_once_with(self.s)

    def test_waits_reads_the_current_quiet_gate_without_advancing_it(self):
        self.ask()
        self.answer()
        quiet = self.m.quiet
        active = {"owner": self.s.id, "generation": quiet.generation(self.s), "title": "Export", "phase": "draining", "participants": []}
        with mock.patch.dict(quiet.doc, active=active), mock.patch.object(quiet, "tick", side_effect=AssertionError("quiet state advanced")):
            self.assertEqual(self.waits(), {"q1": ("prompt", 1)})

    def test_grouped_view_and_session_counts_keep_questions_tasks_and_open_work(self):
        first = self.ask("Which colour?")
        task = self.ask("Merge the patch", kind="action", blocking=True)
        other = self.session("team-x/trackother", path=self.s.path)
        self.ask("Check the export", other, kind="review")
        blog = self.session("team-x/trackblog")
        self.ask("When to publish?", blog)
        active = self.track({"op": "open", "title": "Active work"}, other)["id"]
        closed = self.track({"op": "open", "title": "Closed work"}, other)["id"]
        self.track({"op": "close", "id": closed}, other)
        self.assertEqual((self.m.tracks_summary()["questions"], self.m.tracks_summary()["tasks"], self.m.tracks_summary()["open"]), (2, 2, 4))
        self.assertEqual(self.m.tracks_summary()["sessions"], {self.s.id: [1, 1], other.id: [0, 1], blog.id: [1, 0]})
        groups = self.grouped()["groups"]
        self.assertEqual([r["project"] for r in groups], ["team-x/trackblog", "team-x/trackshop"])
        mine = next(s for s in groups[-1]["sessions"] if s["session"] == self.s.id)
        self.assertEqual([p["id"] for p in mine["points"]], [task, first])
        view, = self.grouped(other.id)["groups"]
        session, = view["sessions"]
        self.assertEqual((view["repo"], session["session"], session["points"][0]["kind"]), (self.repo, other.id, "review"))
        self.assertEqual([t["id"] for t in session["tracks"]], [active])

    def test_grouped_history_is_bounded_per_repository_with_the_full_count(self):
        other = self.session("team-x/trackblog")
        for s in (self.s, other):
            repo = self.m._tracks_repo(s)
            for i in range(3):
                ident = self.ask("Which version %d?" % i, s)
                self.m.track_answer(repo, ident, "The current one.")
                tracks.record(repo, "agent", lambda _: ("point.state", "", {"point": ident, "state": "resolved"}),
                              now=time.time() - 3 + i)
            self.ask("Which currency?", s)
        with mock.patch.object(trackview, "OVER_MAX", 2):
            out = self.grouped()
            self.assertEqual(out["over_total"], 6)
            self.assertEqual([[p["id"] for s in g["sessions"] for p in s["points"]] for g in out["groups"]],
                             [["q2", "q3", "q4"], ["q2", "q3", "q4"]])
            self.assertEqual(self.grouped(other.id)["over_total"], 3)

    def test_deferred_blocking_task_returns_with_no_log_write_and_no_agent_message(self):
        ident = self.ask("Merge the patch", kind="action", blocking=True)
        now = time.time()
        until = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + 600))
        self.assertEqual([a["args"]["how"] for a in self.rows()[0]["actions"]], ["done", "declined"])
        self.assertEqual(self.send("later", id=ident, until=until),
                         (200, {"id": ident, "state": "open", "session": self.s.id, "until": until, "later": True}))
        before = self.m.tracks_summary()
        self.assertEqual((before["open"], before["tasks"], before["blocking"], self.rows()), (0, 0, 0, []))
        self.assertEqual(self.grouped()["later"], 1)
        self.assertTrue(self.grouped()["groups"][0]["sessions"][0]["points"][0]["later"])
        seq = tracks.load(self.repo)["seq"]
        self.poll()
        self.assertEqual((self.files(), self.pty.typed), ([], []))
        with mock.patch.object(time, "time", return_value=now + 600):
            after = self.m.tracks_summary()
            self.assertEqual((after["open"], after["blocking"], len(self.rows()), self.grouped()["later"]), (1, 1, 1, 0))
            self.assertNotEqual(before["v"], after["v"])
            self.assertEqual(tracks.load(self.repo)["seq"], seq)
        self.assertEqual(self.send("later", id=ident, until="hold")[0], 200)
        self.assertEqual(self.send("later", id=ident, until="none")[1]["later"], False)

    def test_two_windows_cannot_settle_or_reopen_the_same_task_twice(self):
        ident = self.ask("Merge the patch", kind="action")
        question = self.ask("Which branch?")
        self.answer(question)
        self.track({"op": "close", "id": question})
        self.assertEqual(self.send("settle", id=ident, how="declined"),
                         (200, {"id": ident, "state": "answered", "settled": "declined", "session": self.s.id}))
        self.assertEqual(self.send("settle", id=ident, how="done")[0], 409)
        view = self.grouped()["groups"][0]["sessions"][0]["points"]
        self.assertEqual([(p["id"], p.get("settled"), p["state"]) for p in view],
                         [(ident, "declined", "answered"), (question, None, "resolved")])
        self.assertEqual(self.list()["over_total"], 1)
        self.assertEqual(self.send("reopen", id=ident, how="declined")[0], 200)
        self.assertEqual(self.send("reopen", id=ident, how="declined")[0], 409)
        self.assertEqual(self.send("settle", id=ident, how="done")[0], 200)
        self.poll()
        self.assertEqual(self.send("reopen", id=ident, how="declined"),
                         (409, {"error": "The task update changed in another window."}))
        self.assertEqual(self.send("reopen", id=ident)[0], 409)
        self.assertIn("The user did the task", self.hook())
        code, out = self.send("reopen", id=ident, how="done")
        self.assertEqual((code, out), (409, {"error": "The agent already got the task update."}))
        self.assertEqual([p["id"] for p in self.grouped()["groups"][0]["sessions"][0]["points"]], [question])

    def test_removed_sessions_keep_their_title_and_restore_only_with_a_conversation(self):
        ident = self.ask("Merge the patch", kind="action", blocking=True)
        other = self.session()
        self.live(other)
        self.ask("Do we need the export?", other)
        gone = self.session()
        missing = self.ask("Review the release", gone, kind="review")
        self.m.sessions.pop(gone.id)
        self.s.title = "Checkout follow-up"
        self.s.state, self.s.pid = "exited", None
        self.m.forget(self.s.id)
        other.state, other.hidden = "exited", True
        self.s.claude_session = "12345678-1234-1234-1234-123456789abc"
        path = "projects/-shop/" + self.s.claude_session + ".jsonl"
        os.makedirs(os.path.join(self.s.claude_src, "projects", "-shop"), exist_ok=True)
        line = {"type": "user", "sessionId": self.s.claude_session, "message": {"content": "Continue the export."}}
        common.safe_write(self.s.claude_src, path, (json.dumps(line) + "\n").encode())
        with mock.patch.object(self.m, "_tracks_restorable", side_effect=AssertionError("transcript checked in state poll")):
            state = json.loads(get("/api/state", token=self.tok)[2])
        self.assertNotIn(self.s.id, [s["id"] for s in state["sessions"]])
        groups = {s["session"]: s for s in self.grouped()["groups"][0]["sessions"]}
        self.assertEqual({sid: (s["gone"], s["restorable"]) for sid, s in groups.items()},
                         {self.s.id: (True, True), other.id: (True, False), gone.id: (True, False)})
        self.assertEqual((groups[self.s.id]["title"], groups[self.s.id]["agent"], groups[self.s.id]["state"]),
                         ("Checkout follow-up", "claude", "exited"))
        self.assertEqual(self.send("answer", id="q2", text="Yes")[0], 409)
        self.assertEqual(self.send("settle", id=ident, how="done")[0], 200)
        self.assertEqual(self.send("settle", id=missing, how="declined")[0], 200)
        self.poll()
        self.assertEqual((self.files(), self.pty.typed, self.deliveries()), ([], [], 0))
        with mock.patch.object(self.m, "_start"):
            code, _, raw = post("/api/conversations/" + self.s.id + "/resume", {}, self.tok)
        self.assertEqual((code, json.loads(raw), self.s.hidden), (200, {"session": self.s.id}, False))
        self.live(self.s, "waiting")
        self.poll()
        self.assertEqual((self.deliveries(), self.deliveries(missing), self.point(missing)["settled"]), (1, 0, "declined"))

    def test_discard_all_is_only_for_a_gone_session_and_includes_put_off_points(self):
        self.ask("Which currency?")
        parked = self.ask("Review the export", kind="review")
        answered = self.ask("Which branch?")
        self.answer(answered)
        other = self.session()
        self.ask("Keep this?", other)
        self.send("later", id=parked, until="hold")
        self.assertEqual(self.send("discard", session=self.s.id)[0], 409)
        self.s.hidden = True
        self.assertEqual(self.send("discard", session=self.s.id), (200, {"session": self.s.id, "discarded": ["q1", parked]}))
        self.assertEqual(self.send("discard", session=self.s.id)[1]["discarded"], [])
        self.assertEqual((self.point(answered)["state"], self.point("q4")["state"], self.grouped()["later"]), ("answered", "open", 0))

    def test_moved_session_has_no_delivery_path_and_allows_discard(self):
        answered = self.ask("Which branch?")
        self.answer(answered)
        opened = self.ask("Should I export it?", blocking=True)
        task = self.ask("Merge the patch", kind="action", blocking=True)
        self.s.moved = {"environment": "server", "session": "other", "at": time.time()}
        self.s.state, self.s.pid = "exited", None
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.send("answer", id=opened, text="Yes"),
                         (409, {"error": "Moved to another computer. Discard the question here."}))
        self.assertEqual(self.send("settle", id=task, how="done")[0], 200)
        self.assertEqual(self.waits(), {answered: ("gone", 2), task: ("gone", 2)})
        self.assertEqual(self.send("discard", session=self.s.id)[1]["discarded"], [opened])
        self.s.hidden = True
        with mock.patch.object(self.m, "_transcript_src", side_effect=AssertionError("moved session cannot restore")):
            row, = self.grouped()["groups"][0]["sessions"]
        self.assertEqual((row["moved"], row["restorable"]), (True, False))

    def test_task_operations_use_existing_gui_and_project_scopes(self):
        self.ask("Which currency?")
        other = self.session("team-x/trackother", path=self.s.path)
        ident = self.ask("Merge the patch", other, kind="action")
        other.hidden = True
        bad = (("settle", {"id": "q1", "how": "done"}), ("settle", {"id": ident, "how": "skip"}),
               ("later", {"id": ident, "until": "2026-02-29T00:00:00Z"}), ("later", {"id": ident, "until": []}),
               ("discard", {}))
        for op, body in bad:
            self.assertEqual(self.send(op, **body)[0], 409)
        self.leave_out("team-x/trackother")
        tty = common.own_token("tty")
        self.assertEqual(get("/api/tracks?all=1", token=tty)[0], 403)
        for op, body in (("settle", {"id": ident, "how": "done"}), ("reopen", {"id": ident}),
                         ("later", {"id": ident, "until": "hold"}), ("discard", {"session": other.id})):
            self.assertEqual(post("/api/tracks/" + op, dict(body, repo=self.repo), tty)[0], 403)
            self.assertEqual(self.send(op, **body)[0], 404)
        self.assertEqual((self.grouped(other.id)["groups"], self.point(ident)["state"]), ([], "open"))

    def test_remote_tracks_and_restore_use_the_owning_host_and_the_gui_token(self):
        self.ask("Merge the patch", kind="action")
        calls = []
        entry = {"id": "server", "mode": "service", "identity": "a" * 32}

        def peer(owner, payload, **_kw):
            self.assertEqual(owner, entry)
            method, path, raw = payload["method"], payload["path"], base64.b64decode(payload["body"])
            calls.append((method, path, raw))
            code, headers, body = get(path, token=self.tok) if method == "GET" else post(path, json.loads(raw), self.tok)
            return {"status": code, "ctype": headers["content-type"], "body": base64.b64encode(body).decode()}

        def remote_post(path, doc, token):
            raw = json.dumps(doc).encode()
            hdr = ("POST %s HTTP/1.1\r\nHost: %s\r\nX-Piper-Environment: server\r\nAuthorization: Bearer %s\r\n"
                   "Content-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n") % (path, HOST, token, len(raw))
            return request(hdr.encode() + raw)

        header = "X-Piper-Environment: server\r\n"
        body = {"repo": self.repo, "id": "q1", "how": "done"}
        with mock.patch.object(remotes, "get", return_value=entry), mock.patch.object(remotes, "request", side_effect=peer) as forward:
            path = "/api/tracks?all=1&session=" + self.s.id
            fetched = json.loads(get(path, token=self.tok, extra=header)[2])
            self.assertEqual(fetched["groups"][0]["sessions"][0]["points"][0]["title"], "Merge the patch")
            route = "/api/tracks/settle"
            self.assertEqual(json.loads(remote_post(route, body, self.tok)[2])["settled"], "done")
            restore = "/api/conversations/" + self.s.id + "/resume"
            self.assertEqual(remote_post(restore, {}, self.tok)[0], 200)
            tty = common.own_token("tty")
            self.assertEqual(get(path, token=tty, extra=header)[0], 403)
            self.assertEqual(remote_post(route, body, tty)[0], 403)
            self.assertEqual(calls, [("GET", path, b""), ("POST", route, json.dumps(body).encode()), ("POST", restore, b"{}")])
            forward.side_effect = None
            forward.return_value = {"status": 404, "ctype": "application/json", "body": base64.b64encode(b'{"error":"not found"}')}
            self.assertEqual(get(path, token=self.tok, extra=header)[0], 404)
            forward.side_effect = remotes.Unavailable("SSH unavailable")
            self.assertEqual(get(path, token=self.tok, extra=header)[0], 502)
            self.assertEqual(forward.call_count, 5)
        self.assertEqual(self.point()["state"], "answered")


if __name__ == "__main__":
    unittest.main()
