"""The tool `track` (module `tracks`): nothing while the module is off, only the session's own repository, only what an
agent may say, and its text bounded and made safe before it is stored."""
import json
import os
import shutil
import subprocess
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import directruntime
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
        self.assertIn("[t3]", md)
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

    def rename(self, keys):
        """Settings > Projects with some keys changed: {old: new}."""
        with open(common.PROJECTS_FILE, encoding="utf-8") as f:
            saved = f.read()

        def back():
            with open(common.PROJECTS_FILE, "w", encoding="utf-8") as f:
                f.write(saved)
        self.addCleanup(back)
        sec, field = next((s, f) for s in settings.REGISTRY for f in s.fields if f.type == "projects")
        rows = settings._projects_rows(settings._load(common.PROJECTS_FILE))
        settings.update(sec.id, {field.key: [dict(r, key=keys.get(r["key"], r["key"])) for r in rows]})

    def test_a_renamed_project_stays_left_out(self):
        settings.update("tracks", {"skip": ["team-x/trackshop"]})
        self.rename({"team-x/trackshop": "team-x/renamed"})
        self.assertFalse(tracks.enabled("team-x/renamed"))
        self.assertFalse(tracks.enabled("team-x/renamed@feat"))
        self.assertFalse(tracks.enabled("team-x/trackshop"))   # a session that still runs under the old key
        self.assertTrue(tracks.enabled("team-x/trackblog"))
        settings.update("tracks", {"skip": [*tracks.skipped(), "team-x/trackblog"]})   # the old key does not block a save
        self.assertFalse(tracks.enabled("team-x/trackblog"))
        with self.assertRaises(settings.SettingsError) as cm:
            settings.update("tracks", {"skip": [*tracks.skipped(), "team-x/nope"]})
        self.assertEqual(cm.exception.errors["skip"], "unknown project: team-x/nope")

    def test_two_projects_that_swap_their_keys_leave_nothing_recorded_that_was_left_out(self):
        settings.update("tracks", {"skip": ["team-x/trackshop"]})
        self.rename({"team-x/trackshop": "team-x/trackblog", "team-x/trackblog": "team-x/trackshop"})
        self.assertFalse(tracks.enabled("team-x/trackblog"))
        self.assertFalse(tracks.enabled("team-x/trackshop"))

    def test_a_rename_neither_creates_nor_repairs_the_list(self):
        self.rename({"team-x/trackshop": "team-x/renamed"})
        self.assertFalse(os.path.exists(tracks.DIR))
        os.makedirs(tracks.DIR)
        with open(tracks.CONFIG_FILE, "w") as f:
            f.write("{")
        self.rename({"team-x/renamed": "team-x/trackshop"})
        with open(tracks.CONFIG_FILE) as f:
            self.assertEqual(f.read(), "{")

    def test_a_damaged_list_switches_every_project_off(self):
        os.makedirs(tracks.DIR)
        for text in ("{", "[]", '{"skip": "team-x/trackshop"}', '{"skip": [7]}', '{"skip": null}'):
            with self.subTest(text=text):
                with open(tracks.CONFIG_FILE, "w") as f:
                    f.write(text)
                self.assertFalse(tracks.enabled("team-x/trackblog"))
        os.unlink(tracks.CONFIG_FILE)
        os.mkdir(tracks.CONFIG_FILE)   # there, but unreadable
        self.assertFalse(tracks.enabled("team-x/trackblog"))

    def test_settings_show_a_damaged_list_and_never_replace_it(self):
        os.makedirs(tracks.DIR)
        with open(tracks.CONFIG_FILE, "w") as f:
            f.write("{")
        sec = next(s for s in settings.describe()["sections"] if s["id"] == "tracks")
        self.assertIn("not valid JSON", sec["error"])
        with self.assertRaises(settings.SettingsError):
            settings.update("tracks", {"skip": []})
        with open(tracks.CONFIG_FILE) as f:
            self.assertEqual(f.read(), "{")

    def test_the_section_shows_only_with_the_module_on_and_never_to_an_agent(self):
        sec = next(s for s in settings.describe()["sections"] if s["id"] == "tracks")
        self.assertEqual({f["key"]: f["value"] for f in sec["fields"]},
                         {"skip": [], "scribe": False, "scribe_daily": tracks.SCRIBE_DAILY})
        self.assertFalse(os.path.exists(tracks.DIR))   # reading Settings creates no file
        for f in settings.section("tracks").fields:   # every field, whatever is added later
            self.assertIn(("tracks", f.key), settings.AGENT_DENY, f.key)
        self.assertNotIn("tracks", [s["section"] for s in settings.agent_describe()])
        with self.assertRaises(settings.SettingsError):
            settings.agent_preview("tracks", {"skip": ["team-x/trackshop"]})
        _env.set_modules(self, tracks=False)
        self.assertNotIn("tracks", [s["id"] for s in settings.describe()["sections"]])


class LaunchTest(TrackToolBase):
    """Every way a session starts hands the tool and its instruction over, unless its project is left out."""

    def start(self, agent, runtime, project="team-x/trackshop", origin="gui", **policy):
        """Manager._start up to the spawn: (session, the arguments of the agent)."""
        s = self.sessions.Session(project=project, path=self.roots["trackshop"], runtime=runtime, agent=agent, origin=origin)
        self.addCleanup(shutil.rmtree, s.dir, True)
        m, pty = self.m, mock.Mock()
        pty.call.return_value = {"ok": True, "pid": 1, "sessions": []}
        with mock.patch.dict(m.policy, policy), mock.patch.object(m, "pty", pty), \
                mock.patch.object(directruntime.shutil, "which", return_value="/usr/bin/fake-agent"), \
                mock.patch.object(m, "_base_settings", return_value=({}, [])), mock.patch.object(m, "_collect_logins"), \
                mock.patch.object(m, "_preflight", return_value={"ok": True, "coverage": [], "settings": {}, "effective": {},
                                                                 "blocks": []}):
            if runtime == "direct":
                m._start(s)
                return s, pty.call.call_args_list[0].kwargs["argv"]
            with mock.patch.object(m, "_argv", side_effect=RuntimeError("stop before spawning")):
                m._start(s)
            self.assertIn("stop before spawning", s.detail)
            with mock.patch.object(m, "_hole_profile", return_value=""):
                return s, m._argv(s, _env.HOME)

    def hooks(self, s) -> dict:
        """place -> how many hooks there bring the user's answers, and whether each one names the box's own files."""
        out = {}
        for place, path in (("box", os.path.join(s.box, "piper", "settings.json")), ("cfg", os.path.join(s.cfg, "settings.json"))):
            doc = common.read_json(path, None)
            if doc:
                found = [(e.get("matcher"), h["command"]) for e in doc["hooks"]["PostToolUse"] for h in e["hooks"]]
                self.assertEqual(sum("PostToolUse" in c for _, c in found), 1, place)   # the edit hook stays as it was
                answers = [(m, c) for m, c in found if "TrackAnswers" in c]
                self.assertTrue(all(m is None and "piper-events.jsonl" in c for m, c in answers), place)
                out[place] = len(answers)
                stop = [h["command"] for e in doc["hooks"]["Stop"] for h in e["hooks"]]
                self.assertEqual([c.endswith("piper-events.jsonl --last-message") for c in stop], [bool(answers)], place)
        self.assertEqual(os.path.isdir(os.path.join(s.box, "piper-mailbox", "answers")), bool(out["box"]))   # where they lie
        return out

    def flags(self, s, argv) -> dict:
        """place -> whether piper-mcp gets --tracks there."""
        out = {"argv": any("--tracks" in a for a in argv)} if s.host_codex else {}
        for place, folder in (("box", s.box), ("cfg", s.cfg)):
            doc = common.read_json(os.path.join(folder, "piper", "mcp.json"), None)
            if doc:
                out[place] = "--tracks" in doc["mcpServers"]["piper"]["args"]
        config = os.path.join(s.codex_dir, "config.toml")
        if os.path.exists(config):
            with open(config, encoding="utf-8") as f:
                out["codex"] = "--tracks" in f.read()
        return out

    def test_every_way_of_starting_gives_the_tool_except_in_a_left_out_project(self):
        host, own = {"claude_dir": "host", "codex_dir": "host"}, {"claude_dir": "session", "codex_dir": "session"}
        for left_out in (False, True):
            settings.update("tracks", {"skip": ["team-x/trackshop"] if left_out else []})
            for agent, policy, places in (
                    ("claude", dict(host, codex_in_claude=False), {"box"}),
                    ("claude", dict(own, codex_in_claude=False), {"box", "cfg"}),
                    ("claude", dict(own, codex_in_claude=True), {"box", "cfg", "codex"}),
                    ("codex", dict(own, codex_in_claude=False), {"box", "codex"}),
                    ("codex", dict(host, codex_in_claude=False), {"box", "argv"})):
                with self.subTest(agent=agent, policy=policy, left_out=left_out):
                    s, argv = self.start(agent, "hole", **policy)
                    self.assertEqual(self.flags(s, argv), dict.fromkeys(places, not left_out))
                    if agent == "claude":
                        self.assertEqual(self.hooks(s), dict.fromkeys(places - {"codex"}, int(not left_out)))
            for agent, places in (("claude", {"box"}), ("codex", {"box", "argv"})):
                for project in ("team-x/trackshop", "team-x/trackshop@feat"):
                    with self.subTest(agent=agent, project=project, left_out=left_out):
                        s, argv = self.start(agent, "direct", project)
                        self.assertEqual(self.flags(s, argv), dict.fromkeys(places, not left_out))
                        self.assertEqual("`track`" in "".join(argv), not left_out)
                        if agent == "claude":
                            self.assertEqual(self.hooks(s), {"box": int(not left_out)})

    def test_a_session_of_a_line_or_the_lead_gets_no_tool_in_either_runtime(self):
        for origin in tracks.GUIDED:
            for agent in ("claude", "codex"):
                for runtime in ("direct", "hole"):
                    with self.subTest(origin=origin, agent=agent, runtime=runtime):
                        s, argv = self.start(agent, runtime, origin=origin)
                        flags = self.flags(s, argv)
                        self.assertTrue(flags)
                        self.assertFalse(any(flags.values()), flags)
                        self.assertNotIn("`track`", "".join(argv))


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
        track = self.track({"op": "open", "title": "Invoices"})["id"]
        for ident in (mine, track):
            self.assertIn("another session", self.refused({"op": "close", "id": ident}, other))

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
        for state in ("answered", "delivered"):   # the first read hands it over; it stays readable until it is closed
            seen = self.track({"op": "read"})["questions"]
            self.assertEqual([(q["id"], q["state"], q["answer"]) for q in seen],
                             [(qid, state, {"text": "The second one.", "option": "b"})])
        self.assertEqual(self.track({"op": "close", "id": qid}),   # the answer may be news to it
                         {"id": qid, "state": "resolved", "answer": {"text": "The second one.", "option": "b"}})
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

    def test_a_corrected_question_is_a_new_one(self):
        full = dict(ASK, options=["one", "two"], recommend="a", blocking=True, meanwhile="the export")
        self.assertEqual(self.track(full), self.track(dict(full, kind="decision")))   # the default, sent or not
        for change in ({"options": ["one", "three"]}, {"recommend": "b"}, {"blocking": False}, {"meanwhile": "the tests"},
                       {"kind": "review"}):
            with self.subTest(change=change):
                before = self.state()["seq"]
                ident = self.track(dict(full, **change))["id"]
                self.assertEqual(self.state()["seq"], before + 1)
                q = self.state()["points"][ident]
                self.assertEqual([o["text"] for o in q["options"]] if "options" in change else q[next(iter(change))],
                                 next(iter(change.values())))
        seq = self.state()["seq"]
        for bad in ({"kind": "other"}, {"recommend": "e"}, {"blocking": 1}):
            with self.subTest(bad=bad):
                self.refused(dict(full, **bad))
        self.assertEqual(self.state()["seq"], seq)

    def test_a_stored_event_is_reported_as_stored_when_the_audit_log_cannot_be_written(self):
        with mock.patch.object(self.sessions, "audit", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.track(ASK)["id"], "q1")
            self.assertEqual(self.track({"op": "close", "id": "q1"}), {"id": "q1", "state": "withdrawn"})
        self.assertEqual(self.state()["points"]["q1"]["state"], "withdrawn")

    def test_a_session_has_a_limit_of_open_questions(self):
        for n in range(tracks.OPEN_MAX):
            self.track(dict(ASK, title="question %d" % n))
        self.assertIn("close some first", self.refused(dict(ASK, title="one more")))
        seen = self.track({"op": "read"})
        self.assertEqual((len(seen["questions"]), len(seen["other_questions"])),
                         (tracks.READ_MAX, tracks.OPEN_MAX - tracks.READ_MAX))
        self.track({"op": "close", "id": "q1"})
        self.track(dict(ASK, title="one more"))

    def test_a_full_log_takes_nothing_more_from_a_session_but_still_from_the_human_and_the_host(self):
        self.track(ASK)
        path = tracks._file(self.m._tracks_repo(self.s), "log.jsonl")

        def log():
            with open(path, "rb") as f:
                return f.read()
        before = log()
        with mock.patch.object(tracks, "LOG_MAX", len(before)):
            for args in (dict(ASK, title="another"), {"op": "close", "id": "q1"}):
                self.assertIn("full", self.refused(args))
            self.assertEqual(log(), before)
            self.move("point.message", {"point": "q1", "text": "The first one."}, "human")
            self.move("point.state", {"point": "q1", "state": "delivered"}, "host")
        self.assertEqual(self.state()["points"]["q1"]["state"], "delivered")

    def test_read_puts_answered_questions_first_and_keeps_an_answer_to_its_session(self):
        for n in range(tracks.READ_MAX + 1):
            last = self.track(dict(ASK, title="question %d" % n))["id"]
        self.move("point.message", {"point": last, "text": "planted-answer-qz"}, "human")
        seen = self.track({"op": "read"})
        self.assertEqual((seen["questions"][0]["id"], seen["questions"][0]["answer"]), (last, {"text": "planted-answer-qz"}))
        other = self.track({"op": "read"}, self.session())
        self.assertEqual((other["questions"], len(other["other_questions"])), ([], tracks.READ_MAX))
        self.assertNotIn(last, [q["id"] for q in other["other_questions"]])
        self.assertNotIn("planted-answer", json.dumps(other))

    def test_read_names_open_tracks_its_own_first_and_counts_what_it_leaves_out(self):
        other = self.session()
        for n in range(4):
            self.track({"op": "open", "title": "track %d" % n}, other)
        for n in range(5):
            self.track(dict(ASK, title="question %d" % n), other)
        self.track({"op": "open", "title": "mine"})
        self.track({"op": "close", "id": "t1"}, other)
        with mock.patch.object(tracks, "REST_MAX", 3):
            seen = self.track({"op": "read"})
        self.assertEqual([(t["id"], t["yours"]) for t in seen["tracks"]], [("t5", True), ("t2", False), ("t3", False)])
        self.assertEqual([q["id"] for q in seen["other_questions"]], ["q1", "q2", "q3"])
        self.assertEqual(seen["not_listed"], 1 + 2)   # a track and two questions

    def test_an_optional_argument_sent_empty_counts_as_not_sent(self):
        self.track(dict(ASK, options=[], track="", recommend=None, meanwhile=""))
        q = self.state()["points"]["q1"]
        self.assertEqual((q["options"], q["track"], q["recommend"], q["meanwhile"]), ([], "", "", ""))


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

    def test_every_text_of_the_agent_is_cleaned(self):
        token = "glpat-" + "y" * 20
        text, stored = "the \u202e export %s" % token, "the [U+202E] export glpat-[scrubbed]"
        self.track({"op": "open", "title": text})
        self.track(dict(ASK, meanwhile=text))
        self.track({"op": "close", "id": "q1", "note": text})
        self.track({"op": "close", "id": "t1", "note": text})
        state = self.state()
        track, question = state["tracks"]["t1"], state["points"]["q1"]
        self.assertEqual([track["title"], track["note"], question["meanwhile"], question["note"]], [stored] * 4)
        with open(tracks._file(self.m._tracks_repo(self.s), "log.jsonl"), encoding="utf-8") as f:
            self.assertNotIn(token, f.read())

    def test_a_secret_split_over_two_lines_is_removed_when_they_are_joined(self):
        self.track({"op": "open", "title": "Import"})
        self.track({"op": "close", "id": "t1", "note": "mysql -u root \\\n -pS3cretPw"})
        self.assertEqual(self.state()["tracks"]["t1"]["note"], "mysql -u root \\ -p[scrubbed]")
        with open(tracks._file(self.m._tracks_repo(self.s), "log.jsonl"), encoding="utf-8") as f:
            self.assertNotIn("S3cretPw", f.read())

    def test_too_long_or_of_another_type_is_refused_and_not_cut(self):
        for bad in ({"title": "x" * 161}, {"title": "\x00" * 100}, {"context": "x" * 2001}, {"title": 7}, {"context": ["x"]},
                    {"options": ["one"]}, {"options": ["x"] * 6}, {"options": "ab"}, {"options": ["x", "y" * 301]},
                    {"options": ["x", {"id": "a"}]}, {"options": ["x", " "]}, {"meanwhile": "x" * 161}, {"blocking": "yes"},
                    {"kind": "other"}, {"recommend": "a"}, {"options": ["x", "y"], "recommend": "c"}, {"track": "t7"},
                    {"track": ["t1"]}, {"track": 0}, {"track": False}, {"track": {}}):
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
