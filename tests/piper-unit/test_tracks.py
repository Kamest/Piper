"""Tracks (tracks.py): the format against its schema, the pure state, the append-only log after a crash and
under concurrent writers."""
import copy
import datetime
import json
import os
import re
import shutil
import stat
import threading
import unittest
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import tracks

REPO = "0123456789abcdef01234567"
NOW = 1_800_000_000


def event(type, data, *, seq=1, by="agent", **extra):
    return dict({"v": 1, "origin": "m-0a1b2c", "seq": seq, "at": "2026-12-26T10:00:00Z", "by": by, "type": type,
                 "project": "acme/shop", "data": data}, **extra)


QUESTION = {"point": "q1", "kind": "decision", "title": "Which currency for the invoice?",
            "context": "The order of acme/shop has two currencies.\nThe invoice can hold one.",
            "options": [{"id": "a", "text": "the order's"}, {"id": "b", "text": "the customer's"}], "recommend": "a",
            "blocking": False, "meanwhile": "the export"}
VALID = [
    event("track.opened", {"title": "Invoices"}, track="t1", session="s1"),
    event("track.opened", {"title": "Rounding found on the way", "parent": "t1"}, by="human", track="t2"),
    event("track.closed", {"outcome": "done", "note": "merged"}, track="t1"),
    event("point.opened", QUESTION, track="t1", session="s1"),
    event("point.opened", {"point": "q2", "kind": "action", "title": "Rotate the key", "context": "It expires."}, by="scribe"),
    event("point.opened", {"point": "q3", "kind": "review", "title": "Which draft?", "context": "All are ready.",
                           "options": [{"id": i, "text": "draft " + i} for i in "abcde"]}),
    event("point.message", {"point": "q1", "text": "The order's.\nAlways.", "option": "a"}, by="human"),
    event("point.settled", {"point": "q2", "how": "done"}, by="human"),
    event("point.reopened", {"point": "q2"}, by="human"),
    event("point.later", {"point": "q2", "until": "2026-12-27T00:00:00.000Z"}, by="human"),
    event("point.state", {"point": "q1", "state": "delivered"}, by="host"),
    event("point.state", {"point": "q1", "state": "withdrawn", "note": "not a question"}, by="human"),
]


class Schema:
    """The part of JSON Schema that tracks.schema.json uses; an unknown keyword fails the test instead of passing."""
    NOTES = {"$schema", "$id", "$defs", "title", "description"}
    TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}

    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            self.root = json.load(f)

    def ok(self, v, s=None) -> bool:
        s = self.root if s is None else s
        return all(getattr(self, "k_" + k.strip("$"))(v, arg, s) for k, arg in s.items() if k not in self.NOTES)

    def k_ref(self, v, arg, _s):
        return self.ok(v, self.root["$defs"][arg.rpartition("/")[2]])

    def k_type(self, v, arg, _s):
        return isinstance(v, self.TYPES[arg]) and (arg == "boolean" or not isinstance(v, bool))

    def k_const(self, v, arg, _s):
        return type(v) is type(arg) and v == arg

    def k_enum(self, v, arg, _s):
        return isinstance(v, str) and v in arg

    def k_pattern(self, v, arg, _s):   # `$` is the end of the text in JSON Schema, not "before a last newline"
        return not isinstance(v, str) or bool(re.search(re.sub(r"\$$", r"\\Z", arg), v))

    def k_format(self, v, arg, _s):
        assert arg == "date-time"
        if not isinstance(v, str):
            return True
        try:
            datetime.datetime.fromisoformat(v.removesuffix("Z") + "+00:00")
        except ValueError:
            return False
        return True

    def k_maxLength(self, v, arg, _s):
        return not isinstance(v, str) or len(v) <= arg

    def k_minimum(self, v, arg, _s):
        return not isinstance(v, int) or v >= arg

    def k_minItems(self, v, arg, _s):
        return not isinstance(v, list) or len(v) >= arg

    def k_maxItems(self, v, arg, _s):
        return not isinstance(v, list) or len(v) <= arg

    def k_items(self, v, arg, _s):
        return not isinstance(v, list) or all(self.ok(x, arg) for x in v)

    def k_required(self, v, arg, _s):
        return not isinstance(v, dict) or all(k in v for k in arg)

    def k_properties(self, v, arg, _s):
        return not isinstance(v, dict) or all(self.ok(v[k], sub) for k, sub in arg.items() if k in v)

    def k_additionalProperties(self, v, arg, s):
        assert arg is False
        return not isinstance(v, dict) or not set(v) - set(s["properties"])

    def k_oneOf(self, v, arg, _s):
        return sum(self.ok(v, sub) for sub in arg) == 1


ODD = [None, True, False, 0, -1, 2, 1.5, "", " ", "\n", "x", "a\nb", "a\n", "a\tb", "a\x1b[2Jb",
       *("x" * n for limit in (40, 80, 160, 300, 2000, 4000) for n in (limit, limit + 1)),   # each limit from both sides
       [], [1], {}, {"id": "a"}, "t1", "t0", "t1\n", "t9999999", "t10000000", "q1", "q01", "q9999999", "q10000000", "a", "f",
       "agent", "host", "human", "scribe", "root", "open", "answered", "resolved", "done", "2026-12-26T10:00:00Z",
       "2026-12-26", "2026-02-29T00:00:00Z", "2026-12-26T24:00:00Z", "hold", "none", "declined"]


def paths(v, at=()):
    """Every place inside a JSON value."""
    for k in (v if isinstance(v, dict) else range(len(v)) if isinstance(v, list) else ()):
        yield at + (k,)
        yield from paths(v[k], at + (k,))


def changed(ev):
    """The event with one thing wrong, or at least different: a value replaced or dropped, a key or an item added."""
    for path in list(paths(ev)):
        for how in ["drop", "twice", *ODD]:
            out = copy.deepcopy(ev)
            box = out
            for k in path[:-1]:
                box = box[k]
            if how == "drop":
                del box[path[-1]]
            elif how == "twice":
                if not isinstance(box, list):
                    continue
                box.extend(copy.deepcopy(box) * 2)
            else:
                box[path[-1]] = how
            yield (path, how), out
    for path in [()] + [p for p in paths(ev)]:
        out = copy.deepcopy(ev)
        box = out
        for k in path:
            box = box[k]
        if isinstance(box, dict):
            box["extra"] = "x"
            yield (path, "extra"), out


def accepts(ev) -> bool:
    try:
        tracks.check(ev)
    except tracks.TrackError:
        return False
    return True


class FormatTest(unittest.TestCase):
    def test_the_check_and_the_schema_agree(self):
        schema = Schema(os.path.join(common.PIPER_DIR, "tracks.schema.json"))
        self.assertEqual({v["type"] for v in VALID}, set(tracks.EVENTS), "an example of every type")
        refused = 0
        for ev in VALID:
            self.assertTrue(accepts(ev), ev)
            self.assertTrue(schema.ok(ev), ev)
            for what, bad in changed(ev):
                mine = accepts(bad)
                refused += not mine
                if mine != schema.ok(bad):
                    self.fail("%s %s %r: tracks.check says %s, the schema the opposite" % (ev["type"], *what, mine))
        self.assertGreater(refused, 500)

    def test_an_error_names_the_field_and_never_its_value(self):
        for ev, want in (
                ("text", "the event must be an object"),
                (event("track.renamed", {}), "type"),
                (event("track.opened", {"title": "x"}), "track: missing"),
                (event("track.opened", {"title": "secret-value" * 40}, track="t1"), "data.title: at most 160 characters"),
                (event("point.opened", {k: v for k, v in QUESTION.items() if k != "context"}), "data.context: missing"),
                (event("point.opened", dict(QUESTION, options=[{"id": "a", "text": "x"}])), "data.options"),
                (event("point.opened", dict(QUESTION, **{"secret-value": "yes"})), "data: unknown field"),
                (event("point.message", {"point": "q1", "text": "yes"}, by="agent"), "by")):
            with self.subTest(want=want), self.assertRaises(tracks.TrackError) as cm:
                tracks.check(ev)
            self.assertIn(want, str(cm.exception))
            self.assertNotIn("secret-value", str(cm.exception))

    def test_only_a_human_answers(self):
        for by in ("agent", "host", "scribe"):
            self.assertFalse(accepts(event("point.message", {"point": "q1", "text": "yes"}, by=by)), by)
            self.assertFalse(accepts(event("point.state", {"point": "q1", "state": "answered"}, by=by)), by)


def fold(*events, state=None):
    state = tracks.empty() if state is None else state
    for n, ev in enumerate(events, state["seq"] + 1):
        state = tracks.apply(state, dict(ev, seq=n))
    return state


class ApplyTest(unittest.TestCase):
    OPENED = (event("track.opened", {"title": "Invoices"}, track="t1", session="s1"),
              event("point.opened", QUESTION, track="t1", session="s1"))
    ANSWER = event("point.message", {"point": "q1", "text": "The order's", "option": "a"}, by="human")

    def move(self, state, by):
        return event("point.state", {"point": "q1", "state": state}, by=by)

    def test_apply_is_pure(self):
        state = fold(*self.OPENED)
        before, ev = copy.deepcopy(state), dict(self.ANSWER, seq=3)
        kept = copy.deepcopy(ev)
        after = tracks.apply(state, ev)
        self.assertEqual((state, ev), (before, kept))
        self.assertEqual(after["points"]["q1"]["state"], "answered")
        after["points"]["q1"]["options"].clear()   # the result shares nothing with its input
        self.assertEqual((state, ev), (before, kept))

    def test_a_question_from_open_to_resolved(self):
        state = fold(*self.OPENED)
        q = state["points"]["q1"]
        self.assertEqual((q["state"], q["track"], q["session"], q["by"], q["title"], q["answers"]),
                         ("open", "t1", "s1", "agent", QUESTION["title"], []))
        state = fold(self.ANSWER, state=state)
        q = state["points"]["q1"]
        self.assertEqual((q["state"], [(a["text"], a["option"]) for a in q["answers"]]), ("answered", [("The order's", "a")]))
        state = fold(self.move("delivered", "host"), self.move("resolved", "agent"), state=state)
        self.assertEqual(state["points"]["q1"]["state"], "resolved")

    def test_moves_that_are_not_allowed(self):
        opened, answered = fold(*self.OPENED), fold(*self.OPENED, self.ANSWER)
        for state, ev in ((opened, self.move("delivered", "host")), (opened, self.move("resolved", "agent")),
                          (opened, self.move("withdrawn", "host")), (answered, self.move("withdrawn", "agent")),
                          (answered, self.move("delivered", "agent")), (answered, self.ANSWER),
                          (fold(self.move("withdrawn", "human"), state=opened), self.ANSWER)):
            with self.subTest(ev=ev["data"], by=ev["by"]), self.assertRaises(tracks.TrackError):
                fold(ev, state=state)

    def test_only_undelivered_task_settlements_can_be_undone(self):
        for kind, how in (("action", "done"), ("review", "declined")):
            with self.subTest(kind=kind, how=how):
                settle = event("point.settled", {"point": "q1", "how": how}, by="human")
                reopen = event("point.reopened", {"point": "q1"}, by="human")
                opened = fold(event("point.opened", dict(QUESTION, kind=kind), session="s1"))
                settled = fold(settle, state=opened)
                done = fold(self.move("delivered", "host"), state=settled)
                p = settled["points"]["q1"]
                self.assertEqual((p["state"], p["settled"], p["answers"]), ("answered", how, []))
                self.assertTrue(tracks.awaited(p))
                self.assertFalse(tracks.awaited(done["points"]["q1"]))
                p = fold(reopen, state=settled)["points"]["q1"]
                self.assertEqual(p["state"], "open")
                self.assertNotIn("settled", p)
                for state, ev in ((opened, reopen), (fold(*self.OPENED, self.ANSWER), reopen), (done, reopen),
                                  (settled, settle), (fold(*self.OPENED), settle), (settled, self.move("resolved", "agent")),
                                  (done, self.move("resolved", "agent"))):
                    with self.assertRaises(tracks.TrackError):
                        fold(ev, state=state)

    def test_later_applies_only_to_an_open_point_and_expires_at_read_time(self):
        state = fold(*self.OPENED)
        def later(until):
            return event("point.later", {"point": "q1", "until": until}, by="human")
        for until, early, late in (("hold", True, True), ("none", False, False),
                                  ("2027-01-15T08:00:00Z", True, False)):
            state = fold(later(until), state=state)
            p = state["points"]["q1"]
            self.assertEqual((p["state"], p["until"], tracks.is_later(p, NOW - .01), tracks.is_later(p, NOW)), ("open", until, early, late))
        held = fold(later("hold"), state=state)
        for move in (self.ANSWER, self.move("withdrawn", "human")):
            closed = fold(move, state=held)
            self.assertNotIn("until", closed["points"]["q1"])
            with self.assertRaises(tracks.TrackError):
                fold(later("none"), state=closed)

    def test_what_an_event_names_must_exist(self):
        opened = fold(*self.OPENED)
        for ev in (event("track.opened", {"title": "x"}, track="t1"),                      # taken
                   event("track.opened", {"title": "x", "parent": "t9"}, track="t2"),
                   event("track.closed", {"outcome": "done"}, track="t9"),
                   event("point.opened", QUESTION, track="t1"),                             # taken
                   event("point.opened", dict(QUESTION, point="q2"), track="t9"),
                   event("point.opened", dict(QUESTION, point="q2", recommend="c")),
                   event("point.opened", dict(QUESTION, point="q2", options=[{"id": "a", "text": "x"}] * 2)),
                   event("point.message", {"point": "q9", "text": "x"}, by="human"),
                   event("point.message", {"point": "q1", "text": "x", "option": "e"}, by="human"),
                   event("point.state", {"point": "q9", "state": "withdrawn"})):
            with self.subTest(ev=ev), self.assertRaises(tracks.TrackError):
                fold(ev, state=opened)

    def test_a_track_is_closed_once_and_its_questions_stay(self):
        state = fold(*self.OPENED, event("track.closed", {"outcome": "parked", "note": "later"}, track="t1"))
        self.assertEqual((state["tracks"]["t1"]["state"], state["tracks"]["t1"]["outcome"]), ("closed", "parked"))
        self.assertEqual(state["points"]["q1"]["state"], "open")
        with self.assertRaises(tracks.TrackError):
            fold(event("track.closed", {"outcome": "done"}, track="t1"), state=state)

    def test_a_repeated_event_changes_nothing_and_another_origin_is_refused(self):
        state = fold(*self.OPENED)
        self.assertEqual(tracks.apply(state, dict(self.OPENED[1], seq=2)), state)
        with self.assertRaises(tracks.TrackError):
            tracks.apply(state, dict(self.ANSWER, seq=3, origin="m-other"))


class LogTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(shutil.rmtree, tracks.DIR, True)
        shutil.rmtree(tracks.DIR, ignore_errors=True)
        self.dir = os.path.join(tracks.DIR, REPO)
        self.log, self.state = os.path.join(self.dir, "log.jsonl"), os.path.join(self.dir, "state.json")

    def ask(self, title="Which one?", repo=REPO):
        def make(state):
            return "point.opened", "", {"point": tracks.next_id(state, "q"), "kind": "decision", "title": title, "context": "c"}
        return tracks.record(repo, "agent", make, project="acme/shop", session="s1", now=NOW)

    def lines(self):
        with open(self.log, "rb") as f:
            return f.read().split(b"\n")[:-1]

    def put(self, path, data):
        with open(path, "wb") as f:
            f.write(data)

    def snapshot(self):
        with open(self.state, encoding="utf-8") as f:
            return json.load(f)

    def recomputed(self):
        """The state from the log alone."""
        aside = self.state + ".aside"
        os.rename(self.state, aside)
        try:
            return tracks.load(REPO)
        finally:
            os.rename(aside, self.state)

    def test_reading_creates_nothing(self):
        self.assertEqual(tracks.load(REPO), tracks.empty())
        self.assertFalse(os.path.exists(tracks.DIR))

    def test_piper_fills_in_seq_origin_time_and_author(self):
        a, b = self.ask("one"), self.ask("two")
        self.assertEqual([(e["seq"], e["by"], e["session"], e["at"], e["data"]["point"]) for e in (a, b)],
                         [(1, "agent", "s1", "2027-01-15T08:00:00Z", "q1"), (2, "agent", "s1", "2027-01-15T08:00:00Z", "q2")])
        self.assertEqual(a["origin"], b["origin"])
        self.assertRegex(a["origin"], tracks.ORIGIN_RX)
        self.assertEqual([json.loads(x) for x in self.lines()], [a, b])
        self.assertEqual(self.ask(repo="f" * 24)["origin"], a["origin"], "one name for all logs of this home")
        self.assertEqual(os.stat(self.log).st_mode & 0o777, 0o600)

    def test_every_event_names_the_project_and_a_later_one_takes_it_from_its_question(self):
        self.ask()
        tracks.record(REPO, "agent", lambda _s: ("track.opened", "t1", {"title": "Prices"}), project="acme/blog", session="s2")
        tracks.record(REPO, "agent", lambda _s: ("track.closed", "t1", {"outcome": "done"}), session="s2")
        tracks.answer(REPO, "q1", "The first.")
        tracks.delivered(REPO, "s1", ["q1"])
        self.assertEqual([json.loads(x)["project"] for x in self.lines()], ["acme/shop", "acme/blog", "acme/blog", "acme/shop", "acme/shop"])
        state = tracks.load(REPO)
        self.assertEqual((state["points"]["q1"]["project"], state["tracks"]["t1"]["project"]), ("acme/shop", "acme/blog"))
        with self.assertRaisesRegex(tracks.TrackError, "project"):
            tracks.record(REPO, "agent", lambda _s: ("track.opened", "t2", {"title": "Whose?"}), session="s1")

    def test_the_stored_state_is_what_the_log_gives(self):
        for n in range(12):   # q10 sorts before q2 in the file
            self.ask("question %d" % n)
        self.assertEqual(self.snapshot()["state"], self.recomputed())
        self.assertEqual(tracks.load(REPO), self.recomputed())
        self.assertEqual(tracks.next_id(tracks.load(REPO), "q"), "q13")

    def test_an_old_snapshot_is_rebuilt_from_the_old_log_without_changing_its_points(self):
        self.ask()
        tracks.answer(REPO, "q1", "The first.")
        tracks.delivered(REPO, "s1", ["q1"])
        old = self.snapshot()
        lines = self.lines()
        self.put(self.state, json.dumps(dict(old, v=3, state=dict(old["state"], points={}))).encode())
        self.assertEqual(tracks.load(REPO), old["state"])
        self.assertEqual(self.lines(), lines)
        self.assertEqual(self.snapshot()["v"], 3)
        self.ask("Another question?")
        self.assertEqual(self.snapshot()["v"], tracks.STATE_V)
        self.assertEqual(self.snapshot()["state"]["points"]["q1"], old["state"]["points"]["q1"])

    def test_the_scribe_cannot_reopen_tasks_settled_or_declined_by_the_user(self):
        for kind, how in (("action", "done"), ("review", "declined")):
            qid = tracks.agent(REPO, "acme/shop", "s1", {"op": "ask", "kind": kind, "title": how, "context": "c"})[1]["id"]
            tracks.settle(REPO, qid, how)
            tracks.delivered(REPO, "s1", [qid])
            self.assertEqual(tracks.known(REPO, "s1", 2 * NOW)[-1], {"id": qid, "title": how, "status": how + " by the user"})
            repeated = {"points": [{"same_as": qid, "kind": kind, "title": "Rephrased", "context": "c"},
                                   {"kind": kind, "title": how.upper(), "context": "c"}], "settled": [qid]}
            self.assertEqual(tracks.found(REPO, "acme/shop", "s1", repeated, 2 * NOW, 2 * NOW), ([], []))

    def test_a_refused_event_leaves_the_log_alone(self):
        self.ask()
        before = self.lines()
        for made in (("point.opened", "", {"point": "q2", "kind": "decision", "title": "no context"}),
                     ("point.state", "", {"point": "q7", "state": "withdrawn"}),
                     ("point.message", "", {"point": "q1", "text": "an agent's answer"})):
            with self.subTest(made=made), self.assertRaises(tracks.TrackError):
                tracks.record(REPO, "agent", lambda _state, m=made: m)
        self.assertIsNone(tracks.record(REPO, "agent", lambda _state: None))
        self.assertEqual(self.lines(), before)

    def test_a_line_cut_by_a_crash_is_ignored_and_the_next_write_starts_clean(self):
        self.ask("one")
        self.ask("two")
        whole = self.lines()
        self.put(self.log, whole[0] + b"\n" + whole[1][:40])   # state.json is ahead of the log now, too
        self.assertEqual([p["title"] for p in tracks.load(REPO)["points"].values()], ["one"])
        self.assertEqual(self.ask("three")["seq"], 2)
        self.assertEqual([json.loads(x)["data"]["title"] for x in self.lines()], ["one", "three"])
        self.assertEqual(tracks.load(REPO), self.recomputed())
        self.assertEqual(tracks.load(REPO)["damaged"], [])

    def test_a_write_that_fails_half_way_leaves_no_half_line(self):
        self.ask("one")
        before = self.lines()

        def full_disk(fd, data):
            os.write(fd, data[:20])
            raise OSError(28, "No space left on device")
        with mock.patch.object(tracks.common, "_write_all", side_effect=full_disk), self.assertRaises(OSError):
            self.ask("two")
        with open(self.log, "rb") as f:
            self.assertEqual(f.read(), before[0] + b"\n")
        self.assertEqual(self.ask("two")["data"]["point"], "q2")

    def test_an_unwritable_state_file_loses_nothing(self):
        self.ask("one")
        for error in (OSError(28, "No space left on device"),
                      UnicodeEncodeError("latin-1", "\u20ac", 0, 1, "ordinal not in range(256)")):   # the locale's encoding
            with self.subTest(error=error), mock.patch.object(tracks.common, "write_json", side_effect=error):
                self.assertEqual(self.ask(type(error).__name__)["type"], "point.opened")
        self.assertEqual(self.snapshot()["state"]["seq"], 1)   # behind the log: only the rest is read
        self.assertEqual(tracks.load(REPO)["seq"], 3)
        self.assertEqual(tracks.load(REPO), self.recomputed())

    def test_the_first_event_puts_the_folders_of_the_log_on_the_disk_too(self):
        synced, real = [], os.fsync

        def fsync(fd):
            synced.append(os.fstat(fd).st_ino)
            real(fd)
        with mock.patch.object(tracks.os, "fsync", side_effect=fsync):
            self.ask("one")
            log = os.stat(self.log).st_ino
            self.assertEqual(synced, [log, *(os.stat(d).st_ino for d in (self.dir, tracks.DIR, common.PIPER_HOME))])
            synced.clear()
            self.ask("two")
            self.assertEqual(synced, [log])

    def test_a_folder_that_cannot_be_synced_does_not_report_a_stored_event_as_failed(self):
        real = os.fsync

        def fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(22, "Invalid argument")
            real(fd)
        with mock.patch.object(tracks.os, "fsync", side_effect=fsync):
            self.assertEqual(self.ask("one")["seq"], 1)
        self.assertEqual(tracks.load(REPO)["seq"], 1)

    def test_a_state_that_does_not_belong_to_the_log_is_computed_again(self):
        self.ask("one")
        self.ask("two")
        good, snap = tracks.load(REPO), self.snapshot()
        lie = dict(snap["state"], points={})
        for bad in (dict(snap, v=tracks.STATE_V + 1, state=lie), dict(snap, sha="0" * 64, state=lie),
                    dict(snap, offset=snap["offset"] - 1, state=lie), dict(snap, offset=10 ** 9, state=lie),
                    dict(snap, offset="x", state=lie), dict(snap, state=[]), [], "text"):
            self.put(self.state, json.dumps(bad).encode())
            self.assertEqual(tracks.load(REPO), good, bad)
        self.put(self.state, b"{not json")
        self.assertEqual(tracks.load(REPO), good)
        self.assertEqual(sorted(os.listdir(self.dir)), ["log.jsonl", "state.json"])   # reading wrote nothing

    def test_a_damaged_line_is_reported_and_the_rest_is_read(self):
        self.ask("one")
        self.ask("two")
        one, two = self.lines()
        self.put(self.log, b"\n".join([one, b"\xff{oops", json.dumps(dict(json.loads(two), by="root")).encode(),
                                       b"[" * 100000, two, b""]))
        state = tracks.load(REPO)
        self.assertEqual(sorted(state["points"]), ["q1", "q2"])
        self.assertEqual([d["line"] for d in state["damaged"]], [2, 3, 4])
        self.assertIn("by", state["damaged"][1]["error"])
        self.assertEqual(self.ask("three")["seq"], 3)   # a damaged log takes the next event
        state = tracks.load(REPO)
        self.assertEqual((sorted(state["points"]), [d["line"] for d in state["damaged"]]), (["q1", "q2", "q3"], [2, 3, 4]))
        self.assertEqual(state, self.recomputed())

    def test_concurrent_writers_lose_nothing(self):
        errors = []

        def work(n):
            try:
                for i in range(10):
                    self.ask("question %d-%d" % (n, i))
            except Exception as e:  # noqa: BLE001 - reported below
                errors.append(e)
        threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])
        rows = [json.loads(x) for x in self.lines()]
        self.assertEqual([r["seq"] for r in rows], list(range(1, 61)))
        self.assertEqual(len({r["data"]["point"] for r in rows}), 60)
        self.assertEqual(len({r["data"]["title"] for r in rows}), 60)
        self.assertEqual(tracks.load(REPO), self.recomputed())

    def test_the_repository_is_an_id_never_a_path(self):
        self.assertRegex(tracks.repo_id("/srv/acme/shop/.git"), tracks.REPO_RX)
        self.assertNotEqual(tracks.repo_id("/srv/acme/shop/.git"), tracks.repo_id("/srv/acme/blog/.git"))
        for bad in ("", "..", "../" + REPO, REPO + "/x", REPO + "\n", REPO.upper()):
            with self.subTest(bad=bad), self.assertRaises(tracks.TrackError):
                tracks.load(bad)


if __name__ == "__main__":
    unittest.main()
