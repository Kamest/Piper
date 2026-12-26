"""The tool `track` (module `tracks`): nothing while the module is off, only the session's own repository, only what an
agent may say, and its text bounded and made safe before it is stored."""
import json
import os
import shutil
import subprocess
import unittest

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import features
import piperd
import settings
import tracks
from test_lines import home_files, thread_names
from test_piperd import get

ASK = {"op": "ask", "title": "Which currency?", "context": "The order of acme/shop has two."}


def git(cwd, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e",
               GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@e")
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, env=env, stdin=subprocess.DEVNULL)


class TrackToolBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import sessions
        cls.sessions = sessions
        cls.m = _env.manager(cls)
        cls.roots = {}
        for name in ("trackshop", "trackblog"):
            root = cls.roots[name] = os.path.realpath(_env.make_project(name, {"README.md": "x\n"}))
            if not os.path.exists(os.path.join(root, ".git")):   # the classes of this module share the projects
                git(root, "init", "-q", "-b", "main")
                git(root, "add", "-A")
                git(root, "commit", "-q", "-m", "init")
            _env.register("team-x/" + name, root)
            assert cls.m.repo_top(root, record="start") == root

    def setUp(self):
        self.addCleanup(shutil.rmtree, tracks.DIR, True)
        shutil.rmtree(tracks.DIR, ignore_errors=True)
        _env.set_modules(self, tracks=True)
        self.s = self.session()

    def session(self, project="team-x/trackshop", path=None, kind="project"):
        path = path or self.roots.get(project.rpartition("/")[2], "")
        s = self.sessions.Session(kind=kind, project=project, path=path, state="ready")
        self.m.sessions[s.id] = s
        self.addCleanup(self.m.sessions.pop, s.id, None)
        return s

    def track(self, args, s=None):
        return self.m.tool(s or self.s, "track", dict(args))

    def refused(self, args, s=None) -> str:
        with self.assertRaises(ValueError) as cm:
            self.track(args, s)
        return str(cm.exception)

    def state(self, s=None):
        return tracks.load(self.m._tracks_repo(s or self.s))

    def move(self, kind, data, by):
        """What the host or the human writes; no agent's way leads here."""
        return tracks.record(self.m._tracks_repo(self.s), by, lambda _state: (kind, "", data))


class ModuleTest(TrackToolBase):
    def test_off_there_is_no_tool_no_text_no_thread_no_file_and_no_field(self):
        saved = getattr(piperd, "MANAGER", None)
        piperd.MANAGER = self.m
        self.addCleanup(setattr, piperd, "MANAGER", saved)
        _env.set_modules(self, tracks=False)
        gui = common.own_token("gui")
        get("/api/state", token=gui)   # what the first request writes is not Tracks'
        before = (thread_names(), home_files())
        self.assertIn("module is off", self.refused(ASK))
        self.assertIn("module is off", self.refused({"op": "read"}))
        self.assertEqual(self.m._tracks_md(self.s), "")
        self.assertNotIn("`track`", self.m._extra_md(self.s))
        code, _h, body = get("/api/state", token=gui)
        self.assertEqual(code, 200)
        self.assertNotIn("tracks", json.loads(body))
        self.assertEqual(get("/api/tracks", token=gui)[0], 404)
        self.assertEqual((thread_names(), home_files()), before)
        self.assertFalse(os.path.exists(tracks.DIR))

    def test_reading_with_the_module_on_creates_no_file(self):
        self.assertEqual(self.track({"op": "read"}), {"questions": [], "other_questions": [], "tracks": [], "not_listed": 0})
        self.assertFalse(os.path.exists(tracks.DIR))

    def test_an_agent_can_neither_see_nor_propose_the_switch(self):
        self.assertIn(("features", "tracks"), settings.AGENT_DENY)
        feats = next(s for s in settings.agent_describe() if s["section"] == "features")
        self.assertNotIn("tracks", [f["key"] for f in feats["fields"]])
        with self.assertRaises(settings.SettingsError):
            settings.agent_preview("features", {"tracks": True})
        self.assertIn("tracks", features.NO_PRESET)

    def test_the_instruction_is_short_and_only_for_a_project_session(self):
        md = self.m._tracks_md(self.s)
        self.assertIn("`track`", md)
        self.assertLessEqual(len(md.strip().splitlines()), 5)
        self.assertLessEqual(max(map(len, md.splitlines())), 125)
        self.assertIn(md, self.m._extra_md(self.s))
        for kind in ("advisor", "workspace", "prodcheck"):
            self.assertEqual(self.m._tracks_md(self.session(kind=kind)), "", kind)


class LeftOutProjectsTest(TrackToolBase):
    """Settings > Tracks: the module works everywhere except in the projects the human left out."""

    def test_the_module_alone_is_enough(self):
        self.assertEqual(tracks.skipped(), [])
        for key in ("team-x/trackshop", "team-x/trackshop@feat", "team-x/trackblog"):
            self.assertTrue(tracks.enabled(key), key)
        self.assertIn("`track`", self.m._extra_md(self.s))
        self.assertFalse(os.path.exists(tracks.DIR))   # asking creates no file

    def test_a_left_out_project_and_its_worktrees_have_no_tool(self):
        self.assertEqual(self.track(ASK)["id"], "q1")
        settings.update("tracks", {"skip": ["team-x/trackshop"]})
        self.assertFalse(tracks.enabled("team-x/trackshop@feat"))
        self.assertTrue(tracks.enabled("team-x/trackshop2"))
        self.assertEqual(self.m._tracks_md(self.s), "")
        for args in (ASK, {"op": "read"}):   # a session that got the tool before
            self.assertIn("Settings › Tracks", self.refused(args))
        self.assertEqual(self.state()["points"]["q1"]["state"], "open")   # what it recorded stays
        self.assertEqual(self.track(ASK, self.session("team-x/trackblog"))["id"], "q1")
        settings.update("tracks", {"skip": []})
        self.assertEqual([q["id"] for q in self.track({"op": "read"})["questions"]], ["q1"])

    def test_the_list_takes_only_known_projects(self):
        with self.assertRaises(settings.SettingsError) as cm:
            settings.update("tracks", {"skip": ["team-x/nope"]})
        self.assertIn("unknown project", cm.exception.errors["skip"])
        self.assertEqual(tracks.skipped(), [])

    def test_a_damaged_list_switches_every_project_off(self):
        os.makedirs(tracks.DIR)
        for text in ("{", "[]", '{"skip": "team-x/trackshop"}', '{"skip": [7]}', '{"skip": null}'):
            with self.subTest(text=text):
                with open(tracks.CONFIG_FILE, "w") as f:
                    f.write(text)
                self.assertFalse(tracks.enabled("team-x/trackblog"))

    def test_the_section_shows_only_with_the_module_on_and_never_to_an_agent(self):
        sec = next(s for s in settings.describe()["sections"] if s["id"] == "tracks")
        self.assertEqual({f["key"]: f["value"] for f in sec["fields"]}, {"skip": []})
        self.assertFalse(os.path.exists(tracks.DIR))   # reading Settings creates no file
        for f in settings.section("tracks").fields:   # every field, whatever is added later
            self.assertIn(("tracks", f.key), settings.AGENT_DENY, f.key)
        self.assertNotIn("tracks", [s["section"] for s in settings.agent_describe()])
        with self.assertRaises(settings.SettingsError):
            settings.agent_preview("tracks", {"skip": ["team-x/trackshop"]})
        _env.set_modules(self, tracks=False)
        self.assertNotIn("tracks", [s["id"] for s in settings.describe()["sections"]])


class ScopeTest(TrackToolBase):
    def test_another_repository_is_out_of_reach(self):
        mine = self.track(ASK)["id"]
        track = self.track({"op": "open", "title": "Invoices"})["id"]
        other = self.session("team-x/trackblog")
        self.assertEqual(self.track({"op": "read"}, other),
                         {"questions": [], "other_questions": [], "tracks": [], "not_listed": 0})
        for args in ({"op": "close", "id": mine}, {"op": "close", "id": track}, dict(ASK, track=track),
                     {"op": "open", "title": "x", "parent": track}):
            with self.subTest(args=args):
                self.assertIn("there is no", self.refused(args, other))
        for extra in ({"project": "team-x/trackshop"}, {"repo": self.m._tracks_repo(self.s)}, {"path": self.roots["trackshop"]}):
            with self.subTest(extra=extra):
                self.assertIn("takes only", self.refused({"op": "read", **extra}, other))
        self.assertEqual(self.state()["points"][mine]["state"], "open")
        self.assertEqual(self.state()["seq"], 2)

    def test_the_worktrees_of_a_repository_share_its_tracks_but_not_the_right_to_close(self):
        mine = self.track(ASK)["id"]
        r = self.m.git_worktree_op("team-x/trackshop", {"action": "add", "name": "feat", "branch": "feat/x", "new": True})
        self.addCleanup(git, self.roots["trackshop"], "worktree", "remove", "--force", r["path"])
        other = self.session(r["key"], r["path"])
        self.assertEqual(self.m._tracks_repo(other), self.m._tracks_repo(self.s))
        self.assertEqual(self.track({"op": "read"}, other)["other_questions"],
                         [{"id": mine, "title": ASK["title"], "state": "open", "yours": False}])
        self.assertIn("another session", self.refused({"op": "close", "id": mine}, other))

    def test_a_link_planted_in_place_of_a_worktree_leads_nowhere(self):
        wts = os.path.join(self.roots["trackshop"], ".claude", "worktrees")
        os.makedirs(wts, exist_ok=True)
        link = os.path.join(wts, "planted")
        os.symlink(self.roots["trackblog"], link)
        self.addCleanup(os.unlink, link)
        self.assertIn("not proven", self.refused(ASK, self.session("team-x/trackshop@planted", link)))
        self.assertFalse(os.path.exists(tracks.DIR))

    def test_a_folder_without_a_repository_has_tracks_of_its_own(self):
        root = os.path.realpath(_env.make_project("trackplain", {"a.txt": "x\n"}))
        _env.register("team-x/trackplain", root)
        self.m.repo_top(root, record="start")
        s = self.session("team-x/trackplain", root)
        self.track(ASK, s)
        self.assertNotEqual(self.m._tracks_repo(s), self.m._tracks_repo(self.s))
        self.assertEqual(self.track({"op": "read"})["other_questions"], [])

    def test_only_a_project_session_has_tracks(self):
        for kind in ("advisor", "workspace"):
            self.assertIn("project session", self.refused({"op": "read"}, self.session(kind=kind)))


class OperationTest(TrackToolBase):
    def test_a_question_is_stored_with_everything_the_human_needs(self):
        track = self.track({"op": "open", "title": "Invoices"})
        self.assertEqual(track, {"id": "t1", "state": "open"})
        side = self.track({"op": "open", "title": "Rounding", "parent": "t1"})["id"]
        out = self.track(dict(ASK, track=side, options=["the order's", "the customer's"], recommend="b", blocking=True,
                              meanwhile="the export", kind="decision"))
        self.assertEqual((out["id"], out["state"]), ("q1", "open"))
        q = self.state()["points"]["q1"]
        self.assertEqual({k: q[k] for k in ("track", "title", "context", "options", "recommend", "blocking", "meanwhile", "by",
                                            "session")},
                         {"track": "t2", "title": ASK["title"], "context": ASK["context"], "recommend": "b", "blocking": True,
                          "options": [{"id": "a", "text": "the order's"}, {"id": "b", "text": "the customer's"}],
                          "meanwhile": "the export", "by": "agent", "session": self.s.id})
        seen = self.track({"op": "read"})
        self.assertEqual([(x["id"], x["context"]) for x in seen["questions"]], [("q1", ASK["context"])])
        self.assertEqual(seen["tracks"], [{"id": "t1", "title": "Invoices", "yours": True},
                                          {"id": "t2", "title": "Rounding", "yours": True, "parent": "t1"}])

    def test_a_question_without_context_is_refused(self):
        for bad in ({}, {"context": ""}, {"context": " \n "}, {"context": None}):
            with self.subTest(bad=bad):
                self.assertIn("context", self.refused({"op": "ask", "title": "Which one?", **bad}))
        self.assertFalse(os.path.exists(tracks.DIR))

    def test_an_agent_cannot_answer_nor_sign_as_somebody_else(self):
        qid = self.track(ASK)["id"]
        for args in ({"op": "answer", "id": qid, "text": "yes"}, {"op": "message", "point": qid, "text": "yes"},
                     dict(ASK, title="another", state="answered"), dict(ASK, title="another", answers=[{"text": "yes"}]),
                     {"op": "close", "id": qid, "state": "answered"}, {"op": "close", "id": qid, "outcome": "done"},
                     dict(ASK, title="another", seq=99), dict(ASK, title="another", by="human"),
                     dict(ASK, title="another", at="2020-01-01T00:00:00Z"), dict(ASK, title="another", origin="m-x"),
                     dict(ASK, title="another", session="other"), {"op": ["ask"]}, {}):
            with self.subTest(args=args):
                self.refused(args)
        state = self.state()
        self.assertEqual((state["seq"], state["points"][qid]["state"], state["points"][qid]["answers"]), (1, "open", []))

    def test_read_gives_the_answer_until_the_agent_takes_it_over(self):
        qid = self.track(dict(ASK, options=["one", "two"]))["id"]
        gone = self.track(dict(ASK, title="No longer needed"))["id"]
        self.assertEqual(self.track({"op": "close", "id": gone, "note": "found it"}), {"id": gone, "state": "withdrawn"})
        self.move("point.message", {"point": qid, "text": "The second one.", "option": "b"}, "human")
        for _ in range(2):   # reading changes nothing
            seen = self.track({"op": "read"})["questions"]
            self.assertEqual([(q["id"], q["state"], q["answer"]) for q in seen],
                             [(qid, "answered", {"text": "The second one.", "option": "b"})])
        self.assertEqual(self.track({"op": "close", "id": qid}), {"id": qid, "state": "resolved"})
        self.assertEqual(self.track({"op": "read"})["questions"], [])
        self.assertIn("cannot become", self.refused({"op": "close", "id": qid}))

    def test_a_track_is_closed_with_its_outcome(self):
        self.track({"op": "open", "title": "Invoices"})
        self.assertIn("outcome", self.refused({"op": "close", "id": "t1", "outcome": "merged"}))
        self.assertEqual(self.track({"op": "close", "id": "t1", "outcome": "parked"}),
                         {"id": "t1", "state": "closed", "outcome": "parked"})
        self.assertIn("closed already", self.refused({"op": "close", "id": "t1"}))
        self.assertIn("id:", self.refused({"op": "close", "id": "../t1"}))

    def test_a_repeated_call_makes_no_second_question_or_track(self):
        self.assertEqual(self.track(ASK)["id"], self.track(ASK)["id"])
        self.assertEqual(self.track({"op": "open", "title": "x"}), self.track({"op": "open", "title": "x"}))
        self.assertEqual(self.state()["seq"], 2)

    def test_a_session_has_a_limit_of_open_questions(self):
        for n in range(tracks.OPEN_MAX):
            self.track(dict(ASK, title="question %d" % n))
        self.assertIn("close some first", self.refused(dict(ASK, title="one more")))
        seen = self.track({"op": "read"})
        self.assertEqual((len(seen["questions"]), len(seen["other_questions"])),
                         (tracks.READ_MAX, tracks.OPEN_MAX - tracks.READ_MAX))
        self.track({"op": "close", "id": "q1"})
        self.track(dict(ASK, title="one more"))


class TextTest(TrackToolBase):
    def test_hidden_characters_are_made_visible_and_secrets_removed(self):
        token = "glpat-" + "x" * 20
        self.track({"op": "ask", "title": "Pay\u202e\x1b[2J\nnow\ud800", "context": "first\r\nsecond\x00\nkey %s" % token,
                    "options": ["a\u200bb", "password=hunter2"]})
        q = self.state()["points"]["q1"]
        self.assertEqual(q["title"], "Pay[U+202E][U+001B][2J now[U+D800]")
        self.assertEqual(q["context"], "first\nsecond[U+0000]\nkey glpat-[scrubbed]")
        self.assertEqual([o["text"] for o in q["options"]], ["a[U+200B]b", "password=[scrubbed]"])
        with open(tracks._file(self.m._tracks_repo(self.s), "log.jsonl"), encoding="utf-8") as f:
            raw = f.read()
        self.assertEqual(raw.count("\n"), 1)
        self.assertNotIn(token, raw)

    def test_too_long_or_of_another_type_is_refused_and_not_cut(self):
        for bad in ({"title": "x" * 161}, {"title": "\x00" * 100}, {"context": "x" * 2001}, {"title": 7}, {"context": ["x"]},
                    {"options": ["one"]}, {"options": ["x"] * 6}, {"options": "ab"}, {"options": ["x", "y" * 301]},
                    {"options": ["x", {"id": "a"}]}, {"options": ["x", " "]}, {"meanwhile": "x" * 161}, {"blocking": "yes"},
                    {"kind": "other"}, {"recommend": "a"}, {"options": ["x", "y"], "recommend": "c"}, {"track": "t7"},
                    {"track": ["t1"]}):
            with self.subTest(bad=str(bad)[:60]):
                self.refused(dict(ASK, **bad))
        self.assertEqual(self.state()["seq"], 0)

    def test_the_audit_log_names_the_operation_never_the_text(self):
        self.track(dict(ASK, title="planted-title-qz", context="planted-context-qz"))
        rows = [e for e in common.audit_tail(50) if e.get("event") == "track" and e.get("session") == self.s.id]
        self.assertEqual([(e["op"], e["id"]) for e in rows], [("ask", "q1")])
        self.assertNotIn("planted-", json.dumps(rows))


if __name__ == "__main__":
    unittest.main()
