"""Tracks: the work of a repository's sessions and the questions they wait on, so that none is lost.

Module `tracks` (features.py): off by default and in no preset. Off = nothing: no thread, no file, no field of
/api/state, no route, no tool. On, the sessions of every project get the tool `track`, except the projects listed in
Settings > Tracks and the sessions Lines and the lead start (GUIDED). The GUI's view and its rows in Needs you are trackview.py.

$PIPER_HOME/tracks/<repository>/log.jsonl is the record: one event a line, only ever appended, written only by
piperd. state.json next to it is the state computed from the log, a cache: with another version or a hash that
does not fit the log it is ignored and computed again. tracks.schema.json documents a line (nothing reads it at
run time; test_tracks.py compares it with `check`).

A track is one piece of work: a title and the track it was found in. A point is a question or task for the human:

  open > answered (point.message, only the human) > delivered (the host) > resolved (the agent took it over)
  open > answered > resolved (taken over before it was delivered)
  open > withdrawn (the agent no longer asks, the human takes it off the list, or the scribe sees that it is settled)
  open > answered (point.settled) > delivered (the task is over), or back to open (point.reopened) before delivery

The scribe is a model that reads the questions an agent only wrote in its reply (trackscribe.py).

An answer goes to the session that asked (sessions._deliver_answers): during its work through a hook, at its prompt
through the terminal, or with `read`. Only answers to questions need `close` after delivery.

The core here is pure: `check` says whether an event is well formed, `apply` what it does to the state. Only
`record` writes; it alone gives an event its seq, origin and time, and the caller - never the text of an agent -
its author, session and project. An event about a track or a question has the project of that track or question.
"""
from __future__ import annotations

import copy
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets
import time

import common
import features

MODULE = "tracks"
DIR = os.path.join(common.PIPER_HOME, "tracks")
ORIGIN_FILE = os.path.join(DIR, "origin")   # this home's random name in its events
STORE = "json:tracks/config"   # settings.py: created by the first save
CONFIG_FILE = os.path.join(DIR, "config.json")
V = 1         # the format of a line
STATE_V = 4   # how the state is computed: raise it whenever `apply` gives another result for the same log

REPO_RX = re.compile(r"[0-9a-f]{24}")
ORIGIN_RX = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
SESSION_RX = re.compile(r"[A-Za-z0-9_-]{1,80}")
PROJECT_RX = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}(/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}){0,2}")   # projects.KEY_RX
TIME_RX = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
UNTIL_RX = re.compile(TIME_RX.pattern[:-1] + r"(?:\.[0-9]{1,6})?Z")
TRACK_RX = re.compile(r"t[1-9][0-9]{0,6}")
POINT_RX = re.compile(r"q[1-9][0-9]{0,6}")
OPTION_IDS = "abcde"
OPTION_RX = re.compile(r"[a-e]")
# not blank, no control characters; a text may have line breaks and tabs
LINE_RX = re.compile(r"(?=[\s\S]*\S)[^\x00-\x1f\x7f-\x9f]+")
TEXT_RX = re.compile(r"(?=[\s\S]*\S)[^\x00-\x08\x0b-\x1f\x7f-\x9f]+")
LINE_MAX, OPTION_MAX, CONTEXT_MAX, ANSWER_MAX = 160, 300, 2000, 4000
LOG_MAX = 16 << 20   # a session writes no further than this; the human, the host and the scribe still do
SCRIBE_DAILY = 200   # replies read a day, unless Settings say otherwise
DAMAGED_MAX = 20     # damaged lines the state names

OUTCOMES = ("done", "parked", "dropped")
KINDS = ("decision", "action", "review")
SETTLEMENTS = ("done", "declined")
GUIDED = ("line", "lead")   # origins of the sessions Lines and the lead start and guide: never in Tracks
# (from, to) -> who may do it
MOVES = {
    ("open", "answered"): ("human",),
    ("open", "withdrawn"): ("agent", "human", "scribe"),
    ("answered", "delivered"): ("host",),
    ("answered", "resolved"): ("agent",),
    ("delivered", "resolved"): ("agent",),
}


class TrackError(ValueError):
    pass


def _config() -> dict | None:
    """Settings > Tracks as stored. Reading creates no file; None when the file is damaged."""
    try:   # not common.read_json: it gives the default for a broken file as well
        with open(CONFIG_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def skipped() -> list[str] | None:
    """The project keys left out in Settings > Tracks; None when the file is damaged."""
    raw = _config()
    keys = None if raw is None else raw.get("skip", [])
    return keys if isinstance(keys, list) and all(isinstance(k, str) for k in keys) else None


def enabled(project: str) -> bool:
    """The module is on and the project is not left out; a worktree (key@name) belongs to its project. With a damaged
    list it is off everywhere: a project the human left out must not be recorded."""
    if not features.on(MODULE):
        return False
    skip = skipped()
    return skip is not None and project.partition("@")[0] not in skip


def offered(s) -> bool:
    """A session of a project not left out in Settings > Tracks. Not the sessions Lines and the lead start: a line must
    hear of every word of the human (_line_human_prompt), and an answer from Tracks would pass it by."""
    return s.kind == "project" and s.origin not in GUIDED and enabled(s.project)


def scribe_wanted() -> bool:
    return (_config() or {}).get("scribe") is True   # it costs something: only once the human turned it on


def scribe_daily() -> int:
    n = (_config() or {}).get("scribe_daily", SCRIBE_DAILY)
    return n if type(n) is int else SCRIBE_DAILY


def follow_renames(renames: dict) -> None:
    """A left-out project stays left out under its new key ({old key: new key}). The old key stays in the list:
    sessions that run still carry it. Without a list, or with a damaged one (off everywhere), nothing is written."""
    skip = skipped() or []
    new = [key for old, key in renames.items() if old in skip and key not in skip]
    if new:
        common.write_json(CONFIG_FILE, dict(common.read_json(CONFIG_FILE, {}), skip=skip + new))


# ------------------------------------------------------------------ the format of an event
def _matching(rx, what: str, limit: int = 0):
    def test(v, at: str) -> None:
        if not isinstance(v, str):
            raise TrackError("%s: must be %s" % (at, what))
        if limit and len(v) > limit:
            raise TrackError("%s: at most %d characters, not %d" % (at, limit, len(v)))
        if not rx.fullmatch(v):
            raise TrackError("%s: must be %s" % (at, what))
    return test


def _one_of(values):
    def test(v, at: str) -> None:
        if not isinstance(v, str) or v not in values:
            raise TrackError("%s: must be one of %s" % (at, ", ".join(values)))
    return test


def _flag(v, at: str) -> None:
    if not isinstance(v, bool):
        raise TrackError("%s: must be true or false" % at)


def _options(v, at: str) -> None:
    if not isinstance(v, list) or not 2 <= len(v) <= len(OPTION_IDS):
        raise TrackError("%s: must be a list of 2 to %d options" % (at, len(OPTION_IDS)))
    for n, o in enumerate(v):
        _fields(o, {"id": _option, "text": _matching(LINE_RX, "one line of text", OPTION_MAX)}, (), "%s[%d]" % (at, n))


def _version(v, at: str) -> None:
    if type(v) is not int or v != V:
        raise TrackError("%s: this Piper reads version %d" % (at, V))


def _seq(v, at: str) -> None:
    if type(v) is not int or v < 1:
        raise TrackError("%s: must be a whole number from 1" % at)


def _fields(v, spec: dict, optional: tuple, at: str) -> None:
    """`v` is an object with exactly the fields of `spec`, each one well formed."""
    if not isinstance(v, dict):
        raise TrackError("%s must be an object" % at)
    if set(v) - set(spec):   # an unknown name is the writer's text and not repeated
        raise TrackError("%s: unknown field (known: %s)" % (at, ", ".join(spec)))
    prefix = "" if at == "the event" else at + "."
    for k, test in spec.items():
        if k in v:
            test(v[k], prefix + k)
        elif k not in optional:
            raise TrackError("%s%s: missing" % (prefix, k))


_track, _point = _matching(TRACK_RX, "a track id (t1)"), _matching(POINT_RX, "a question id (q1)")
_option = _matching(OPTION_RX, "the letter of an option")
_line = _matching(LINE_RX, "one line of text", LINE_MAX)


def _later_time(until: str) -> float:
    return datetime.datetime.fromisoformat(until[:-1] + "+00:00").timestamp()


def _until(v, at: str) -> None:
    what = "a UTC time, hold or none"
    if v in ("hold", "none"):
        return
    _matching(UNTIL_RX, what)(v, at)
    try:
        _later_time(v)
    except ValueError:
        raise TrackError("%s: must be %s" % (at, what)) from None


# type -> (who may write it, the fields of `data`, which of them are optional)
EVENTS = {
    "track.opened": (("agent", "human"), {"title": _line, "parent": _track}, ("parent",)),
    "track.closed": (("agent", "human"), {"outcome": _one_of(OUTCOMES), "note": _line}, ("note",)),
    "point.opened": (("agent", "host", "scribe"),
                     {"point": _point, "kind": _one_of(KINDS), "title": _line,
                      "context": _matching(TEXT_RX, "a text", CONTEXT_MAX), "options": _options, "recommend": _option,
                      "blocking": _flag, "meanwhile": _line},
                     ("options", "recommend", "blocking", "meanwhile")),
    "point.message": (("human",), {"point": _point, "text": _matching(TEXT_RX, "a text", ANSWER_MAX), "option": _option},
                      ("option",)),
    "point.settled": (("human",), {"point": _point, "how": _one_of(SETTLEMENTS)}, ()),
    "point.reopened": (("human",), {"point": _point}, ()),
    "point.later": (("human",), {"point": _point, "until": _until}, ()),
    "point.state": (("agent", "host", "human", "scribe"),
                    {"point": _point, "state": _one_of(("delivered", "resolved", "withdrawn")), "note": _line}, ("note",)),
}


def check(event) -> None:
    """Raises TrackError with the field that is wrong. Never repeats a value: it is somebody else's text."""
    if not isinstance(event, dict):
        raise TrackError("the event must be an object")
    kind = event.get("type")
    _one_of(EVENTS)(kind, "type")
    writers, spec, optional = EVENTS[kind]
    _fields(event, {"v": _version, "origin": _matching(ORIGIN_RX, "the name of a Piper home"), "seq": _seq,
                    "at": _matching(TIME_RX, "a UTC time"), "by": _one_of(writers), "type": _one_of((kind,)),
                    "project": _matching(PROJECT_RX, "a project key"), "session": _matching(SESSION_RX, "a session id"),
                    "track": _track,
                    "data": lambda v, at: _fields(v, spec, optional, at)},
            ("session",) if kind.startswith("track.") else ("session", "track"), "the event")


# ------------------------------------------------------------------ the state (pure)
def empty() -> dict:
    """lines: how many the log has; last: the highest track and point number given out."""
    return {"origin": "", "seq": 0, "lines": 0, "last": {"t": 0, "q": 0}, "tracks": {}, "points": {}, "damaged": []}


def next_id(state: dict, letter: str) -> str:
    return "%s%d" % (letter, state["last"][letter] + 1)


def by_age(rows: dict) -> list[dict]:
    """The tracks or points of a state, the oldest first (the file sorts q10 before q2)."""
    return sorted(rows.values(), key=lambda r: int(r["id"][1:]))


def is_later(point: dict, now: float) -> bool:
    until = point.get("until", "none")
    return point["state"] == "open" and (until == "hold" or until != "none" and _later_time(until) > now)


def _known(rows: dict, ident: str, what: str) -> dict:
    if ident not in rows:
        raise TrackError("there is no %s %s" % (what, ident))
    return rows[ident]


def _free(rows: dict, ident: str) -> None:
    if ident in rows:
        raise TrackError("%s exists already" % ident)


def _movable(point: dict, to: str, by: str) -> None:
    if by not in MOVES.get((point["state"], to), ()):
        raise TrackError("%s is %s: it cannot become %s this way" % (point["id"], point["state"], to))


def _has_option(options: list, ident: str) -> None:
    if ident and ident not in [o["id"] for o in options]:
        raise TrackError("there is no option %s" % ident)


def reopenable(point: dict, how: str | None = None) -> None:
    if not point.get("settled"):
        raise TrackError("%s has no task update to undo" % point["id"])
    if how is not None and point["settled"] != how:
        raise TrackError("The task update changed in another window.")
    if point["state"] != "answered":
        raise TrackError("%s: The agent already got the task update." % point["id"])


def _change_point(point: dict, kind: str, data: dict, by: str, at: str) -> None:
    if kind == "point.later":
        if point["state"] != "open":
            raise TrackError("%s must be open to put it off or bring it back" % point["id"])
        point["until"] = data["until"]
        return
    if kind == "point.reopened":
        reopenable(point)
        point.pop("settled")
        to = "open"
    else:
        to = data["state"] if kind == "point.state" else "answered"
        _movable(point, to, by)
        if kind == "point.settled":
            if point["kind"] == "decision":
                raise TrackError("%s is a question: answer or dismiss it" % point["id"])
            point["settled"] = data["how"]
        elif kind == "point.message":
            _has_option(point["options"], data.get("option", ""))
            point["answers"].append({"text": data["text"], "option": data.get("option", ""), "at": at})
        elif to == "resolved" and point.get("settled"):
            raise TrackError("%s was settled by the user and needs no close" % point["id"])
    point.pop("until", None)
    point.update(state=to, changed=at, moved_by=by, note=data.get("note", ""))


def _fold(state: dict, event: dict) -> None:
    """`event` into `state`, in place. Everything that can be refused is refused before the first change."""
    check(event)
    if state["origin"] and event["origin"] != state["origin"]:
        raise TrackError("origin: the event belongs to another log")
    if event["seq"] <= state["seq"]:
        return   # read twice
    kind, data, by, at = event["type"], event["data"], event["by"], event["at"]
    tracks, points = state["tracks"], state["points"]
    made = {"by": by, "project": event["project"], "session": event.get("session", ""), "opened": at}
    if kind == "track.opened":
        ident, parent = event["track"], data.get("parent", "")
        _free(tracks, ident)
        if parent:
            _known(tracks, parent, "track")
        tracks[ident] = dict(made, id=ident, title=data["title"], parent=parent, state="open")
        state["last"]["t"] = max(state["last"]["t"], int(ident[1:]))
    elif kind == "track.closed":
        track = _known(tracks, event["track"], "track")
        if track["state"] != "open":
            raise TrackError("%s is closed already" % track["id"])
        track.update(state="closed", outcome=data["outcome"], note=data.get("note", ""), changed=at)
    elif kind == "point.opened":
        ident, track, options = data["point"], event.get("track", ""), data.get("options", [])
        _free(points, ident)
        if track:
            _known(tracks, track, "track")
        if len({o["id"] for o in options}) != len(options):
            raise TrackError("data.options: every option needs its own letter")
        _has_option(options, data.get("recommend", ""))
        points[ident] = dict(made, id=ident, track=track, kind=data["kind"], title=data["title"], context=data["context"],
                             options=copy.deepcopy(options), recommend=data.get("recommend", ""),
                             blocking=data.get("blocking", False), meanwhile=data.get("meanwhile", ""), state="open",
                             note="", changed=at, moved_by=by, answers=[])
        state["last"]["q"] = max(state["last"]["q"], int(ident[1:]))
    else:
        point = _known(points, data["point"], "question")
        _change_point(point, kind, data, by, at)
    state["origin"], state["seq"] = event["origin"], event["seq"]


def apply(state: dict, event: dict) -> dict:
    """The state after the event; the given one is not touched. TrackError when the event does not fit."""
    out = copy.deepcopy(state)
    _fold(out, event)
    return out


# ------------------------------------------------------------------ the log
def repo_id(identity: str) -> str:
    """The directory name for a repository. `identity` is the host's own record of it, never a session's word."""
    return hashlib.sha256(identity.encode("utf-8", "surrogateescape")).hexdigest()[:24]


def _file(repo: str, name: str) -> str:
    if not isinstance(repo, str) or not REPO_RX.fullmatch(repo):
        raise TrackError("not a repository id")
    return os.path.join(DIR, repo, name)


def _snapshot(repo: str) -> dict:
    """state.json as it is; {} when it is missing, unreadable or of another version."""
    try:
        with open(_file(repo, "state.json"), encoding="utf-8") as f:
            snap = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(snap, dict) or snap.get("v") != STATE_V or type(snap.get("offset")) is not int or \
            not isinstance(snap.get("state"), dict) or set(snap["state"]) != set(empty()):
        return {}
    return snap


def _replay(state: dict, lines: list[bytes]) -> None:
    for raw in lines:
        state["lines"] += 1
        try:
            _fold(state, json.loads(raw.decode("utf-8")))
        except (ValueError, RecursionError) as e:   # never written by `record`: a hand edit or a broken disk
            if len(state["damaged"]) < DAMAGED_MAX:
                state["damaged"].append({"line": state["lines"], "error": str(e)[:200]})


def _read(repo: str) -> tuple[dict, bytes]:
    """The state and the whole lines of the log. What follows the last line break was cut by a crash; nobody was
    told that it is stored."""
    snap = _snapshot(repo)   # before the log: it is never ahead of what is read next
    try:
        with open(_file(repo, "log.jsonl"), "rb") as f:
            log = f.read()
    except FileNotFoundError:
        return empty(), b""
    log = log[:log.rfind(b"\n") + 1]
    state, start = empty(), 0
    if snap and 0 <= snap["offset"] <= len(log) and hashlib.sha256(log[:snap["offset"]]).hexdigest() == snap.get("sha"):
        state, start = snap["state"], snap["offset"]
    _replay(state, log[start:].split(b"\n")[:-1])
    return state, log


def load(repo: str) -> dict:
    """The current state of a repository; the empty one without a log. Writes nothing."""
    return _read(repo)[0]


_looked: dict[str, tuple[tuple, dict]] = {}   # repository -> (what its log was, the state)


def look(repo: str) -> dict:
    """load(), read again only when the log changed: for /api/state, which asks all the time. The state is shared with
    the next caller, who must not find it changed."""
    try:
        st = os.stat(_file(repo, "log.jsonl"))   # before reading: a line added meanwhile is read next time
    except FileNotFoundError:
        _looked.pop(repo, None)
        return empty()
    is_now = (st.st_ino, st.st_size, st.st_mtime_ns)
    was, state = _looked.get(repo, ((), {}))
    if was != is_now:
        state = load(repo)
        _looked[repo] = (is_now, state)
    return state


def _locked(path: str, flags: int = 0) -> int:
    """The file, created when missing, open under an exclusive lock that closing it releases."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
    except OSError:
        os.close(fd)
        raise
    return fd


def _origin() -> str:
    """This Piper home's name in its events: random, so it says nothing about the machine or its user."""
    fd = _locked(ORIGIN_FILE)
    try:
        name = os.read(fd, 64).decode("ascii", "replace").strip()
        if not ORIGIN_RX.fullmatch(name):
            name = "m-" + secrets.token_hex(6)
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            common._write_all(fd, name.encode() + b"\n")
        return name
    finally:
        os.close(fd)


def _append(fd: int, line: bytes, size: int) -> None:
    """The line after the first `size` bytes, on the disk when this returns: all of it or nothing."""
    if os.fstat(fd).st_size != size:   # the rest of a line cut by a crash
        os.ftruncate(fd, size)
    try:
        common._write_all(fd, line)
        os.fsync(fd)
    except OSError:
        os.ftruncate(fd, size)
        raise


def _sync_folders(repo: str) -> None:
    """The directory entries of a new log on the disk too. The event is stored already: an error is not the caller's."""
    for folder in (os.path.join(DIR, repo), DIR, os.path.dirname(DIR)):
        try:
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as e:
            print("piperd: tracks: a folder could not be synced (%s)" % type(e).__name__, flush=True)


def _project_of(state: dict, kind: str, track: str, data: dict) -> str:
    """The project of the track or question an event is about; "" when it opens a new one."""
    row = state["tracks"].get(track) if kind.startswith("track.") else state["points"].get(data.get("point"))
    return row["project"] if row else ""


def record(repo: str, by: str, make, *, project: str = "", session: str = "", now: float | None = None) -> dict | None:
    """Append one event. `make(state)` returns (type, track or "", data), or None to write nothing; it runs under
    the log's lock, so an id or a decision taken from the state still holds when the event is written. `project`:
    whose new track or question it is; without it the one of the row the event is about. The event is returned once
    it is on the disk."""
    path = _file(repo, "log.jsonl")
    for folder in (DIR, os.path.dirname(path)):
        os.makedirs(folder, mode=0o700, exist_ok=True)
    fd = _locked(path, os.O_APPEND)
    try:
        state, log = _read(repo)
        made = make(state)
        if made is None:
            return None
        kind, track, data = made
        project = project or _project_of(state, kind, track, data)
        event = {"v": V, "origin": state["origin"] or _origin(), "seq": state["seq"] + 1,
                 "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "by": by, "type": kind, "data": data,
                 **{k: v for k, v in (("project", project), ("session", session), ("track", track)) if v}}
        _fold(state, event)
        state["lines"] += 1
        line = json.dumps(event, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
        if by == "agent" and len(log) + len(line) > LOG_MAX:
            raise TrackError("the log of this repository is full (%d MiB); tell the user" % (LOG_MAX >> 20))
        _append(fd, line, len(log))
        if not log:
            _sync_folders(repo)
        log += line
        try:
            common.write_json(_file(repo, "state.json"), {"v": STATE_V, "offset": len(log), "state": state,
                                                          "sha": hashlib.sha256(log).hexdigest()})
        except (OSError, ValueError) as e:   # ValueError: a text the locale cannot encode. The next reader computes it
            print("piperd: tracks: the state could not be stored (%s)" % type(e).__name__, flush=True)
        return event
    finally:
        os.close(fd)


# ------------------------------------------------------------------ the tool `track` of a session
TOOL = "track"
OPS = {   # op -> (required, optional) arguments; anything else is refused, not ignored
    "open": (("title",), ("parent",)),
    "ask": (("title", "context"), ("track", "kind", "options", "recommend", "blocking", "meanwhile")),
    "close": (("id",), ("outcome", "note")),
    "read": ((), ()),
}
OPEN_MAX = 50   # open tracks, and open questions, of one session
READ_MAX = 20   # questions `read` gives in full
REST_MAX = 50   # questions it only names, and open tracks
AWAITED = ("open", "answered", "delivered")   # a question that is not over yet
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
MD = """
- `track` keeps your questions for the user, so that none is lost in a long conversation. Need a decision? Call op `ask`
  with a title and a context that is clear without this conversation, go on with what does not depend on the answer, and
  still write the question in your reply. Use `kind=action` for something the user must do. Once the answer comes and
  you have taken it over, op `close`. After a compaction, op `read` lists what is open. To track side work, op `open`.
  For finished work or a question you no longer have, op `close`.
"""


def _clean(v, name: str, limit: int, *, one_line: bool = True) -> str:
    """A text of the agent as it is stored: bounded, hidden characters made visible, secrets out."""
    if not isinstance(v, str):
        raise TrackError("%s: must be a text" % name)
    if len(v) <= limit:
        v = common.show_bidi(v.replace("\r\n", "\n"))
        v = common.scrub(CONTROL.sub(lambda m: "[U+%04X]" % ord(m.group()), v))
        joined = one_line and "\n" in v
        v = " ".join(v.split()) if one_line else v.strip()
        if joined:   # one line now, they can show a secret that none of them did
            v = common.scrub(v)
    if len(v) > limit:   # as sent, or by the marks put in for hidden characters
        raise TrackError("%s: at most %d characters, not %d" % (name, limit, len(v)))
    if not v:
        raise TrackError("%s: must not be empty" % name)
    return v


def _arguments(args: dict) -> tuple[str, dict]:
    """The op and its arguments; one sent as null or empty counts as not sent."""
    given = {k: v for k, v in args.items() if v not in (None, "", [])}
    op = given.pop("op", None)
    if not isinstance(op, str) or op not in OPS:
        raise TrackError("op: must be one of %s" % ", ".join(OPS))
    required, optional = OPS[op]
    if set(given) - set(required + optional):
        raise TrackError("track %s takes only: %s" % (op, ", ".join(required + optional) or "no arguments"))
    for k in required:
        if k not in given:
            raise TrackError("track %s needs %s" % (op, k))
    return op, given


def _own_open(rows: dict, session: str) -> list[dict]:
    return [r for r in by_age(rows) if r["session"] == session and r["state"] == "open"]


def _room(rows: list[dict], what: str) -> None:
    if len(rows) >= OPEN_MAX:
        raise TrackError("this session has %d open %s already: close some first" % (len(rows), what))


def _open_track(repo: str, project: str, session: str, args: dict) -> dict:
    data = {"title": _clean(args["title"], "title", LINE_MAX)}
    if "parent" in args:
        _track(args["parent"], "parent")
        data["parent"] = args["parent"]
    out = {}

    def make(state):
        mine = _own_open(state["tracks"], session)
        same = next((t for t in mine if t["title"] == data["title"] and t["parent"] == data.get("parent", "")), None)
        out["id"] = same["id"] if same else next_id(state, "t")
        if same:   # a call repeated after a timeout
            return None
        _room(mine, "tracks")
        return "track.opened", out["id"], data
    record(repo, "agent", make, project=project, session=session)
    return dict(out, state="open")


def _question(args: dict) -> dict:
    """The `data` of point.opened from the agent's arguments, still without its id."""
    data = {"kind": args.get("kind", KINDS[0]), "title": _clean(args["title"], "title", LINE_MAX),
            "context": _clean(args["context"], "context", CONTEXT_MAX, one_line=False)}
    if "options" in args:
        options = args["options"]
        if not isinstance(options, list) or not 2 <= len(options) <= len(OPTION_IDS):
            raise TrackError("options: must be a list of 2 to %d texts" % len(OPTION_IDS))
        data["options"] = [{"id": letter, "text": _clean(text, "options", OPTION_MAX)}
                           for letter, text in zip(OPTION_IDS, options)]
    if "recommend" in args:
        data["recommend"] = args["recommend"]
    if "blocking" in args:
        _flag(args["blocking"], "blocking")   # before _ask compares it: 1 == True
        data["blocking"] = args["blocking"]
    if "meanwhile" in args:
        data["meanwhile"] = _clean(args["meanwhile"], "meanwhile", LINE_MAX)
    return data


def _ask(repo: str, project: str, session: str, args: dict) -> dict:
    data, track = _question(args), args.get("track", "")
    if "track" in args:
        _track(track, "track")
    # as the state has it, so that a corrected question is a new one and not taken for a repeated call
    asked = {"options": [], "recommend": "", "blocking": False, "meanwhile": "", **data, "track": track}
    out = {}

    def make(state):
        mine = _own_open(state["points"], session)
        same = next((p for p in mine if all(p[k] == v for k, v in asked.items())), None)
        out["id"] = same["id"] if same else next_id(state, "q")
        if same:   # a call repeated after a timeout
            return None
        _room(mine, "questions")
        return "point.opened", track, dict(data, point=out["id"])
    record(repo, "agent", make, project=project, session=session)
    stored = "The question is stored and the answer will come to you by itself." if data["kind"] == "decision" else "The task is stored."
    return dict(out, state="open", next=stored + " Go on with what does not depend on it.")


def _answer(point: dict) -> dict:
    """{"answer": ...} for an answered question, else {}."""
    last = point["answers"][-1] if point["answers"] and not point.get("settled") else None
    return {"answer": {k: last[k] for k in ("text", "option") if last[k]}} if last else {}


def _close(repo: str, session: str, args: dict) -> dict:
    """A track with its outcome, or a question: withdrawn while it is open, resolved once it was answered - then with
    the answer, which the agent may not have read yet. Only what this session opened: another one must not make a
    question to the user disappear."""
    ident = args["id"]
    is_point = isinstance(ident, str) and bool(POINT_RX.fullmatch(ident))
    if not is_point:
        _matching(TRACK_RX, "the id of a track (t1) or a question (q1)")(ident, "id")
    elif "outcome" in args:
        raise TrackError("outcome: only a track has one; say it in the note")
    note = {"note": _clean(args["note"], "note", LINE_MAX)} if "note" in args else {}
    out = {"id": ident}

    def make(state):
        row = _known(state["points" if is_point else "tracks"], ident, "question" if is_point else "track")
        if row["session"] != session:
            raise TrackError("%s belongs to another session: leave it to that session or to the user" % ident)
        if not is_point:
            out.update(state="closed", outcome=args.get("outcome", OUTCOMES[0]))
            return "track.closed", ident, dict(note, outcome=out["outcome"])
        out.update(_answer(row), state="withdrawn" if row["state"] == "open" else "resolved")
        return "point.state", "", dict(note, point=ident, state=out["state"])
    record(repo, "agent", make, session=session)
    return out


def answer(repo: str, ident: str, text: str = "", option: str = "") -> dict:
    """The human's answer: a text, an option, or both. Returns the answered question."""
    out = {}

    def make(state):
        point = _known(state["points"], ident, "question")
        said = text.replace("\r\n", "\n").strip() or \
            next((o["text"] for o in point["options"] if o["id"] == option), "")
        out.update(point)
        return "point.message", "", dict({"point": ident, "text": said}, **({"option": option} if option else {}))
    record(repo, "human", make)
    return dict(out, state="answered")


ANSWERS_MAX = 8000   # characters, including the envelope; Claude cuts hook context at 10,000
TOLD_CONTEXT_MAX = 400


def _settlement(how: str, subject: str) -> str:
    if how == "done":
        return "The user did the task %s." % subject
    return "The user will not do the task %s: do not count on it and do not ask for it again." % subject


def _answer_part(point: dict) -> dict:
    """The host's words for one point, with the envelope pieces its batch may need."""
    ident = point["id"]
    subject = "%s %s" % (ident, json.dumps(point["title"], ensure_ascii=False))
    context = " ".join(point["context"].split())
    if len(context) > TOLD_CONTEXT_MAX:
        end = context.rfind(" ", 0, TOLD_CONTEXT_MAX)
        context = context[:max(0, end)] + "…"
    details = ["Context: " + context]
    how = point.get("settled")
    if how:
        head = ("[piper] The user updated your task.", "[piper] The user updated {} of your tasks.")
        tail, close = (), ""
    else:
        head = ("[piper] The user answered your question.", "[piper] The user answered {} of your questions.")
        tail = ("Once you have taken it over, call track with op=close and id={}.",
                "Once you have taken them over, call track with op=close for each id: {}.")
        close = ident
        last = point["answers"][-1]
        picked = next((o["text"] for o in point["options"] if o["id"] == last["option"]), "")
        if picked:
            details.append("Option %s: %s" % (last["option"], picked))
        details.extend(["Answer:", last["text"]])

    def body(reply: str = "") -> str:
        title = subject + reply
        return "\n".join([_settlement(how, title) if how else title, *details])

    part = {"head": head, "body": body(), "tail": tail, "close": close, "passive": bool(how and not point["blocking"])}
    if point["by"] == "scribe":
        try:
            local = datetime.datetime.fromisoformat(point["opened"][:-1] + "+00:00").astimezone()
            start = datetime.datetime.combine(local.date(), datetime.time())
            end = start + datetime.timedelta(days=1)
        except (ValueError, OverflowError):
            return part   # a damaged timestamp need not hold up the answer
        part["body"] = body(local.strftime(" (from your reply at %Y-%m-%d %H:%M)"))
        # A tool may pick up the offer after the host's midnight, even in a box with a different time zone.
        part["today"] = [start.timestamp(), end.timestamp(), body(local.strftime(" (from your reply at %H:%M)"))]
    return part


def answer_parts(points: list[dict]) -> dict[str, dict]:
    parts = {p["id"]: _answer_part(p) for p in points}
    return dict(sorted(parts.items(), key=lambda item: (item[1]["passive"], int(item[0][1:]))))


def answer_message(parts: list[dict], now: float) -> str:
    if not parts:
        return ""
    closing = [p for p in parts if p["close"]]
    first = (closing or parts)[0]
    count = len(closing or parts)
    lines = [first["head"][count != 1].format(count)]
    for part in parts:
        start, end, today = part.get("today", (0, 0, ""))
        lines.append(today if start <= now < end else part["body"])
    if closing:
        lines.append(first["tail"][count != 1].format(", ".join(p["close"] for p in closing)))
    return "\n\n".join(lines)


def pending(repo: str, session: str) -> list[dict]:
    return [p for p in by_age(load(repo)["points"]) if p["session"] == session and p["state"] == "answered"]


def delivered(repo: str, session: str, idents) -> list[str]:
    """The answers were handed over. Returns those this is news for: one can be read or closed at the same moment."""
    done = []
    for ident in idents:
        def make(state, ident=ident):
            point = state["points"].get(ident)
            if not point or point["session"] != session or point["state"] != "answered":
                return None
            return "point.state", "", {"point": ident, "state": "delivered"}
        if record(repo, "host", make):
            done.append(ident)
    return done


def dismiss(repo: str, ident: str) -> None:
    """The human takes it off the list: no question, no longer needed, or its session is gone. It stays in the log, so
    that the scribe does not bring it back."""
    record(repo, "human", lambda _state: ("point.state", "", {"point": ident, "state": "withdrawn"}))


def discard(repo: str, session: str, visible: set[str]) -> list[str]:
    """Withdraw only open points of this session in the human's view, including those put off."""
    done = []
    for ident in visible:
        def make(state):
            p = state["points"].get(ident)
            if p and p["state"] == "open" and p["session"] == session:
                return "point.state", "", {"point": ident, "state": "withdrawn"}
        if record(repo, "human", make):
            done.append(ident)
    return sorted(done, key=lambda ident: int(ident[1:]))


def settle(repo: str, ident: str, how: str) -> None:
    record(repo, "human", lambda _state: ("point.settled", "", {"point": ident, "how": how}))


def reopen(repo: str, ident: str, how: str) -> None:
    def make(state):
        reopenable(_known(state["points"], ident, "task"), how)
        return "point.reopened", "", {"point": ident}
    record(repo, "human", make)


def later(repo: str, ident: str, until: str) -> None:
    record(repo, "human", lambda _state: ("point.later", "", {"point": ident, "until": until}))


def awaited(point: dict) -> bool:
    return point["state"] in AWAITED and not (point["state"] == "delivered" and point.get("settled"))


# ------------------------------------------------------------------ what the scribe found
FOUND_MAX = 8        # new points of one message
KNOWN_MAX = 60       # points the scribe is told about
PROMPT_MAX = 300     # piper-event.py clips prompt strings at this length
DISMISSED = "not a question"


def known(repo: str, session: str, at: float | None = None) -> list[dict]:
    """What the scribe is told about _scribe_points; `yours` = it found the point itself."""
    out = []
    for p in _scribe_points(load(repo)["points"], session, at):
        if p.get("settled"):
            status = "done by the user" if p["settled"] == "done" else "declined by the user"
        elif _dismissed(p):
            status = DISMISSED if p["kind"] == "decision" else "not a task"
        else:
            status = p["state"] + (", yours" if p["by"] == "scribe" else "")
        out.append({"id": p["id"], "title": p["title"], "status": status})
    return out[-KNOWN_MAX:]


def _dismissed(point: dict) -> bool:
    return point["state"] == "withdrawn" and point["moved_by"] == "human"


def _scribe_points(points: dict, session: str, at: float | None) -> list[dict]:
    """Include points that were still relevant when the reply arrived. Log times have second precision."""
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)) if at is not None else ""
    return [p for p in by_age(points) if p["session"] == session and
            (awaited(p) or p.get("settled") or _dismissed(p) or since and p["changed"] >= since)]


def _cut(v, limit: int):
    return v[:limit - 1] + "\u2026" if isinstance(v, str) and len(v) > limit else v


def _found_question(item: dict) -> dict:
    """The `data` of point.opened from the model's words, cleaned like an agent's. Texts that are too long are cut;
    anything else that does not fit (too many options, no text) raises TrackError."""
    args = {"kind": item.get("kind"), "blocking": item.get("blocking") is True}
    for name, limit in (("title", LINE_MAX), ("context", CONTEXT_MAX)):
        args[name] = _cut(item.get(name), limit)
    options = item.get("options")
    if isinstance(options, list) and len(options) > 1:
        args["options"] = [_cut(o, OPTION_MAX) for o in options]
        if item.get("recommend"):
            args["recommend"] = item["recommend"]
    return _question(args)


def found(repo: str, project: str, session: str, doc: dict, spoke: float, at: float | None = None,
          known_since: float | None = None) -> tuple[list[str], list[str]]:
    """Store what the scribe read in a reply: (new points, settled ones). A point it cannot say properly is left out.
    `spoke`: when the human last wrote to the session; only an older point of the scribe can be settled.
    `at`: when the reply came, by the host's clock - the human may have answered it before it was read; None = now.
    `known_since`: a question settled after it is not asked again; None = `at`."""
    points, settled = (doc.get(k) if isinstance(doc.get(k), list) else [] for k in ("points", "settled"))
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(spoke))
    new, over = [], []
    for ident in dict.fromkeys(i for i in settled if isinstance(i, str)):
        def settle(state, ident=ident):
            p = state["points"].get(ident)
            if not p or p["session"] != session or p["by"] != "scribe" or p["state"] != "open" or p["opened"] >= since:
                return None
            return "point.state", "", {"point": ident, "state": "withdrawn", "note": "settled in the conversation"}
        if record(repo, "scribe", settle):
            over.append(ident)
    for item in points[:FOUND_MAX]:
        def add(state, item=item):
            mine = _scribe_points(state["points"], session, at if known_since is None else known_since)
            if item.get("same_as") in [p["id"] for p in mine]:
                return None
            data = _found_question(item)
            if data["title"].casefold() in [p["title"].casefold() for p in mine]:
                return None
            _room(_own_open(state["points"], session), "questions")
            return "point.opened", "", dict(data, point=next_id(state, "q"))
        try:
            event = record(repo, "scribe", add, project=project, session=session, now=at) if isinstance(item, dict) else None
        except TrackError:   # not well formed, or no room: the others may still be
            continue
        if event:
            new.append(event["data"]["point"])
    return new, over


def _in_full(point: dict) -> dict:
    """A question as its session reads it back, without the fields that are empty."""
    out = {k: point[k] for k in ("id", "state", "title", "context", "track", "options", "recommend", "blocking", "meanwhile")
           if point[k]}
    if point.get("settled"):
        subject = '%s "%s"' % (point["id"], point["title"])
        return dict(out, kind=point["kind"], settled=point["settled"], text="[piper] " + _settlement(point["settled"], subject))
    return dict(out, **_answer(point))


def _overview(state: dict, session: str) -> dict:
    waiting = [p for p in by_age(state["points"]) if awaited(p) and not p.get("settled")]
    mine = [p for p in waiting if p["session"] == session]
    mine.sort(key=lambda p: p["state"] == "open")   # the answered ones first
    others = [p for p in waiting if p["session"] != session and p["state"] == "open"]
    rest = mine[READ_MAX:] + others
    tracks = [t for t in by_age(state["tracks"]) if t["state"] == "open"]
    tracks.sort(key=lambda t: t["session"] != session)
    return {"questions": [_in_full(p) for p in mine[:READ_MAX]],
            "other_questions": [{"id": p["id"], "title": p["title"], "state": p["state"], "yours": p["session"] == session}
                                for p in rest[:REST_MAX]],
            "tracks": [dict({"id": t["id"], "title": t["title"], "yours": t["session"] == session},
                            **({"parent": t["parent"]} if t["parent"] else {})) for t in tracks[:REST_MAX]],
            "not_listed": max(0, len(rest) - REST_MAX) + max(0, len(tracks) - REST_MAX)}


def agent(repo: str, project: str, session: str, args: dict, *, claim=None) -> tuple[str, dict]:
    """One call of `track`: (op, what the agent gets). `repo`, `project` and `session` come from the host."""
    op, given = _arguments(args)
    if op == "read":
        state = load(repo)
        out = _overview(state, session)
        recorded = []
        for point in by_age(state["points"]):
            if point["session"] != session or point["state"] != "answered" or not point.get("settled"):
                continue
            if claim is not None and claim(point["id"]) is None:   # the update may still be in the prompt
                continue
            if delivered(repo, session, [point["id"]]):
                recorded.append(dict(point, state="delivered"))
                if len(recorded) == READ_MAX:
                    break
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 86400))
        settled = [p for p in by_age(state["points"]) if p["session"] == session and p.get("settled")
                   and p["state"] == "delivered" and p["changed"] >= since]
        settled.sort(key=lambda p: (p["changed"], int(p["id"][1:])), reverse=True)
        if recorded or settled:
            out["settlements"] = [_in_full(p) for p in recorded + settled[:READ_MAX]]
        delivered(repo, session, [q["id"] for q in out["questions"] if q["state"] == "answered"])
        return op, out
    if op == "close":
        return op, _close(repo, session, given)
    return op, {"open": _open_track, "ask": _ask}[op](repo, project, session, given)
