"""Who watches a session: Tracks, its project's lead, or neither (Manager.track_use). Never both, and nothing that was
asked before is lost."""
import json
import os
import shutil
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import lead
import piperd
import tracks
from test_piperd import get, post
from test_tracks_agent import ASK
from test_tracks_answers import AnswerBase
from test_tracks_scribe import ScribeBase, point

SHOP = "team-x/trackshop"
FOUND = point("May I push?")


class LeadOn:
    def lead_on(self, *keys):
        shutil.rmtree(lead.DIR, ignore_errors=True)
        self.addCleanup(shutil.rmtree, lead.DIR, True)
        _env.set_modules(self, tracks=True, lead=True)
        os.makedirs(lead.DIR, exist_ok=True)
        common.write_json(lead.CONFIG_FILE, {"projects": list(keys)})

    def members(self):
        return [m["id"] for m in (lead.load().get(SHOP) or {"members": []})["members"]]


class UseTest(LeadOn, AnswerBase):
    def test_without_a_lead_a_session_is_in_tracks_or_in_nothing(self):
        self.assertTrue(self.m._tracks_md(self.s))
        self.track(ASK)
        self.m.track_use(self.s.id, "none")
        self.assertEqual(self.m._tracks_md(self.s), "")
        self.assertIn("in your reply", self.refused(ASK))
        self.assertIn("in your reply", self.refused({"op": "open", "title": "Import"}))
        with self.assertRaisesRegex(ValueError, "Lead is switched off"):
            self.m.track_use(self.s.id, "lead")
        self.assertTrue(self.s.tracks_off, "a refused choice changes nothing")
        self.m.track_use(self.s.id, "tracks")
        self.assertEqual(self.track(dict(ASK, title="Which tax?"))["id"], "q2")

    def test_the_lead_and_tracks_never_have_the_same_session(self):
        self.lead_on(SHOP)
        self.track(ASK)
        self.m.track_use(self.s.id, "lead")
        self.assertEqual(self.members(), [self.s.id])
        self.refused(dict(ASK, title="Which tax?"))
        self.m.track_use(self.s.id, "none")
        self.assertEqual((self.members(), self.s.tracks_off), ([], True))
        self.m.track_use(self.s.id, "lead")
        self.m.track_use(self.s.id, "tracks")
        self.assertEqual((self.members(), self.s.tracks_off), ([], False))
        self.track(dict(ASK, title="Which tax?"))

    def test_the_leads_own_switch_counts_too(self):
        self.lead_on(SHOP)
        self.m.lead_member(SHOP, "session", self.s.id, True)
        self.refused(ASK)
        self.m.lead_member(SHOP, "session", self.s.id, False)
        self.track(ASK)

    def test_a_lead_that_is_switched_off_hides_no_question(self):
        self.lead_on(SHOP)
        self.m.track_use(self.s.id, "lead")
        common.write_json(lead.CONFIG_FILE, {"projects": []})
        self.track(ASK)
        common.write_json(lead.CONFIG_FILE, {"projects": [SHOP]})
        self.refused(dict(ASK, title="Which tax?"))
        _env.set_modules(self, tracks=True, lead=False)
        self.track(dict(ASK, title="Which tax?"))

    def test_an_older_question_stays_and_its_answer_arrives(self):
        self.track(dict(ASK, blocking=True, meanwhile=""))
        for use in ("none", "lead"):
            self.lead_on(SHOP)
            self.m.track_use(self.s.id, use)
            self.assertEqual((self.m.tracks_summary()["open"], len(self.m.tracks_queue(0))), (1, 1), use)
        self.m.track_answer(self.repo, "q1", "The euro.")
        self.s.answers_next = 0.0
        self.m._deliver_answers(self.s)
        self.assertEqual(self.files(), ["q1.json"])
        self.assertIn("The euro.", json.dumps(self.track({"op": "read"})))
        self.track({"op": "close", "id": "q1"})
        self.assertEqual(self.state()["points"]["q1"]["state"], "resolved")

    def test_the_sessions_of_a_line_and_the_leads_checks_are_not_in_tracks(self):
        """An answer handed to a line's session by the hook would not reach _line_human_prompt."""
        for origin in tracks.GUIDED:
            for with_lead in (False, True):
                with self.subTest(origin=origin, lead=with_lead):
                    self.lead_on(*([SHOP] if with_lead else []))
                    self.s.origin = origin
                    self.assertEqual((self.m._tracks_on(self.s), self.m._tracks_md(self.s), self.m._scribe_on(self.s)), (False, "", False))
                    self.assertIn("in your reply", self.refused(ASK))
                    for use in self.m.TRACK_USES:
                        with self.assertRaisesRegex(ValueError, "Tracks does not watch it"):
                            self.m.track_use(self.s.id, use)
        self.assertFalse(os.path.exists(os.path.join(tracks.DIR, self.repo, "log.jsonl")))

    def test_a_worktree_belongs_to_the_lead_of_its_project(self):
        self.lead_on(SHOP)
        s = self.session(SHOP + "@fix", self.s.path)
        self.m.track_use(s.id, "lead")
        self.assertTrue(self.m.lead_leads(s))
        self.assertFalse(self.m.lead_leads(self.s))

    def test_the_choice_survives_a_restart(self):
        self.m.track_use(self.s.id, "none")
        again = self.sessions.Session(**json.loads(json.dumps(self.s.to_json())))
        self.assertTrue(again.tracks_off)
        self.assertFalse(self.sessions.Session(**dict(self.s.to_json(), tracks_off="yes")).tracks_off)

    def test_the_gui_chooses_and_the_state_says_what_can_be_chosen(self):
        with mock.patch.object(piperd, "MANAGER", self.m):
            gui, tty = common.own_token("gui"), common.own_token("tty")
            send = lambda tok, **body: post("/api/tracks/use", body, tok)[0]   # noqa: E731
            self.assertEqual(send(gui, id=self.s.id, use="none"), 200)
            state = json.loads(get("/api/state", token=gui)[2])["tracks"]
            self.assertEqual((state["off"], state["skip"]), ([self.s.id], []))
            self.assertEqual([send(tty, id=self.s.id, use="tracks"), send(gui, id="nobody", use="tracks"), send(gui, id=self.s.id, use="both"),
                              send(gui, id=self.s.id, use="lead")], [403, 404, 409, 409])
            self.assertTrue(self.s.tracks_off)

    def test_a_left_out_project_has_no_choice(self):
        os.makedirs(tracks.DIR, exist_ok=True)
        common.write_json(tracks.CONFIG_FILE, {"skip": [SHOP]})
        with self.assertRaisesRegex(ValueError, "off for this project"):
            self.m.track_use(self.s.id, "tracks")
        self.assertEqual(self.m.tracks_summary()["skip"], [SHOP])


class ScribeUseTest(LeadOn, ScribeBase):
    def test_no_reply_is_read_unless_tracks_has_the_session(self):
        self.lead_on(SHOP)
        for use, calls in (("none", 0), ("lead", 0), ("tracks", 1)):
            self.m.track_use(self.s.id, use)
            self.read("May I push? (%s)" % use, FOUND)
            self.assertEqual(len(self.calls), calls, use)
        self.assertEqual(len(self.points()), 1)

    def test_a_choice_made_while_a_reply_waits_or_is_read_holds(self):
        self.stop("May I push?")
        self.m._events(self.s)
        self.m.track_use(self.s.id, "none")
        self.poll()
        self.assertEqual((self.calls, self.s.scribe_queue), ([], []))
        self.m.track_use(self.s.id, "tracks")

        def chosen(*_a, **_kw):
            self.m.track_use(self.s.id, "none")
            return json.dumps({"structured_output": {"points": [FOUND], "settled": []}})
        self.m._claude_p.side_effect = chosen
        self.stop("May I deploy?")
        self.poll()
        self.assertEqual(self.points(), {})
