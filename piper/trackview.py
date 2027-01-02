"""Tracks for the GUI: which repositories have questions, what waits for the human, and the rows in Needs you.

Module `tracks`. Everything here is read from the logs (tracks.py) when it is asked for; nothing is stored and no thread
runs. A repository is found by its folder in tracks/ and named by the projects and sessions whose RECORDED root
(sessions.repo_top) it is: a request for /api/state never waits for git. A project left out in Settings > Tracks is not
shown; what it recorded stays in the log. Every track and question names its project (TrackView._tracks_shown).
"""
from __future__ import annotations

import calendar
import hashlib
import json
import os
import time

import common
import digest
import features
import projects
import tracks

OVER_MAX = 50   # answered questions the view lists, the newest first
_unreadable: set[str] = set()   # repositories whose log could not be read: said once, not with every poll


def seconds(at: str) -> float:
    return float(calendar.timegm(time.strptime(at, "%Y-%m-%dT%H:%M:%SZ")))


def repos() -> list[str]:
    try:
        return sorted(n for n in os.listdir(tracks.DIR) if tracks.REPO_RX.fullmatch(n))
    except OSError:
        return []


def _answered(point: dict) -> bool:
    return point["state"] == "resolved" and bool(point["answers"]) and not point.get("settled")


class TrackView:
    """Mixin of sessions.Manager."""

    def _tracks_named(self, found: list[str], every: bool) -> dict[str, list[str]]:
        """{repository: the keys of its projects}, from the recorded roots alone. The project list is read only when the
        sessions do not name all of `found`, or when `every` project counts: /api/state asks all the time."""
        recorded = self._roots
        if recorded is None:
            recorded = common.read_json(os.path.join(common.PIPER_HOME, "repo-roots.json"), {})
        out: dict[str, list[str]] = {}

        def add(key: str, path: str) -> None:
            real = os.path.realpath(path) if path else ""
            rec = recorded.get(real)
            if isinstance(rec, dict):
                keys = out.setdefault(tracks.repo_id(rec["common"] if rec.get("common") else "dir:" + real), [])
                if key not in keys:
                    keys.append(key)
        for s in list(self.sessions.values()):
            if s.kind == "project":
                add(s.project.partition("@")[0], s.path)
        if every or not all(repo in out for repo in found):
            for p in projects.load(os.environ.get("PROJECT_PATH", "")).values():
                add(p["key"], p["path"])
        return out

    def _tracks_shown(self, *, skip: list[str] | None = None) -> tuple[list[dict], int]:
        """Every repository to show, {id, project, state}, and how many logs could not be read. `state` is shared
        (tracks.look) and must not be changed. A row of a left-out project is hidden. A project can have been renamed
        since: where a left-out one shares the repository, only rows under a key known to be another project's are
        shown."""
        if not features.on(tracks.MODULE):
            return [], 0
        if skip is None:
            skip = tracks.skipped()
        if skip is None:   # a damaged list: off everywhere
            return [], 0
        found = repos()
        if not found:   # before anything is read for the names
            return [], 0
        named, out, unread = self._tracks_named(found, bool(skip)), [], 0
        for repo in found:
            keys = named.get(repo, [])
            kept = [k for k in keys if k not in skip]
            if keys and not kept:
                continue
            try:
                state = tracks.look(repo)
            except OSError as e:   # one log must not take /api/state and Needs you down
                unread += 1
                if repo not in _unreadable:
                    _unreadable.add(repo)
                    print("piperd: tracks: a log cannot be read (%s)" % type(e).__name__, flush=True)
                continue
            _unreadable.discard(repo)
            if skip:
                shared = len(kept) < len(keys)
                state = dict(state, **{part: {k: r for k, r in state[part].items() if
                                              (r["project"] in kept if shared else r["project"] not in skip)}
                                       for part in ("points", "tracks")})
            rows = [*state["points"].values(), *state["tracks"].values()]
            if rows:   # a repository Piper no longer knows has the name its newest row was written under
                out.append({"id": repo, "project": kept[0] if kept else max(rows, key=lambda r: r["opened"])["project"], "state": state})
        return sorted(out, key=lambda r: (r["project"], r["id"])), unread

    def _tracks_shown_repo(self, repo: str) -> dict:
        """KeyError unless the view shows it: a request must not create a log or reach a left-out project."""
        return {r["id"]: r for r in self._tracks_shown()[0]}[repo]

    def _tracks_session(self, sid: str) -> dict:
        s = self.sessions.get(sid)
        return {"session": sid, "title": (s.title or s.project) if s else sid, "agent": s.agent if s else "",
                "state": s.state if s else "", "gone": s is None or s.hidden, "moved": bool(s and s.moved)}

    def _tracks_restorable(self, sid: str) -> bool:
        s = self.sessions.get(sid)
        if s is None or not s.hidden or s.moved or s.kind != "project":
            return False
        try:
            src = self._transcript_src(s)
            return bool(src and digest.validate_conversation(*src, s.agent))
        except (OSError, ValueError):
            return False

    def _tracks_waits(self, points: list[dict], now: float) -> dict[str, dict]:
        """A snapshot of each undelivered point's route and message size in points."""
        sessions, out = {}, {}
        for point in points:
            if point["state"] == "answered":
                sessions.setdefault(point["session"], []).append(point)
        for sid, waiting in sessions.items():
            s = self.sessions.get(sid)
            try:
                names = self._answer_names(s) if s and not s.moved else None
            except OSError:
                out.update(self._tracks_wait_batch(dict.fromkeys(p["id"] for p in waiting), "prompt"))
                continue
            receipts = {name[:-6] for name in names or [] if name.endswith(".taken")}
            if s:
                receipts.update(s.answers_typed.copy())
            parts = tracks.answer_parts([p for p in waiting if p["id"] not in receipts])
            if not parts:
                continue
            route = self._answers_route(s, names)
            batch = {}
            for ident, part in parts.items():
                if batch and len(tracks.answer_message([*batch.values(), part], now)) > tracks.ANSWERS_MAX:
                    out.update(self._tracks_wait_batch(batch, route))
                    batch = {}
                batch[ident] = part
            out.update(self._tracks_wait_batch(batch, route))
        return out

    @staticmethod
    def _tracks_wait_batch(batch: dict, route: str) -> dict[str, dict]:
        waits = route
        if route == "type":
            waits = "next" if all(part["passive"] for part in batch.values()) else "prompt"
        return {ident: {"waits": waits, "waits_count": len(batch)} for ident in batch}

    def tracks_summary(self) -> dict | None:
        """/api/state `tracks`: None while the module is off. The view reads its list again when `v` changes: with an
        event or a project shown or hidden, a log that cannot be read, what is said about the search, and settings that
        cannot be read. `skip` and `off` are for a session's menu: the left-out projects (None: a damaged list, off
        everywhere) and the sessions the user keeps out. A successful reading of the scribe alone need not refresh the view."""
        if not features.on(tracks.MODULE):
            return None
        shown, unread = self._tracks_shown()
        now = time.time()
        questions = tasks = blocking = 0
        by_session, later, sids = {}, [], set()
        for r in shown:
            state = r["state"]
            sids.update(t["session"] for t in state["tracks"].values() if t["state"] == "open")
            for p in state["points"].values():
                if tracks.awaited(p) or _answered(p):
                    sids.add(p["session"])
                if p["state"] != "open":
                    continue
                if tracks.is_later(p, now):
                    later.append((r["id"], p["id"]))
                    continue
                is_question = p["kind"] == "decision"
                questions += is_question
                tasks += not is_question
                blocking += p["blocking"]
                by_session.setdefault(p["session"], [0, 0])[0 if is_question else 1] += 1
        scribe = self.scribe_status()
        said = [scribe[k] for k in ("on", "error", "at", "unread", "newest", "until", "lifted", "daily")]
        seen = [[r["id"], r["project"], r["state"]["seq"], len(r["state"]["points"]), len(r["state"]["tracks"]),
                 len(r["state"]["damaged"])] for r in shown]
        sessions = [self._tracks_session(sid) for sid in sorted(sids)]
        off = [s.id for s in list(self.sessions.values()) if s.tracks_off]
        skip = tracks.skipped()
        return {"skip": skip, "off": off, "open": questions + tasks, "questions": questions, "tasks": tasks, "blocking": blocking,
                "sessions": by_session, "v": hashlib.sha1(json.dumps([seen, sessions, later, unread, said, skip]).encode()).hexdigest()[:12]}

    def tracks_list(self, repo: str = "") -> dict:
        """GET /api/tracks: the repositories, and one of them in full (`repo`, else the one that needs the human most)."""
        shown, unread = self._tracks_shown()
        now = time.time()
        rows = []
        for r in shown:
            waiting = [p for p in r["state"]["points"].values() if p["state"] == "open" and not tracks.is_later(p, now)]
            rows.append({"id": r["id"], "project": r["project"], "open": len(waiting), "blocking": sum(p["blocking"] for p in waiting)})
        most = max(rows, key=lambda r: (r["blocking"], r["open"]), default={"id": ""})
        picked = repo if any(r["id"] == repo for r in rows) else most["id"]
        state = next((r["state"] for r in shown if r["id"] == picked), tracks.empty())
        points = tracks.by_age(state["points"])
        waits = self._tracks_waits(points, now)
        over = sorted((p for p in points if _answered(p)), key=lambda p: p["changed"], reverse=True)
        return {"repos": rows, "repo": picked, "tracks": tracks.by_age(state["tracks"]),
                "points": [dict(p, **waits.get(p["id"], {})) for p in points
                           if tracks.awaited(p) and not p.get("settled") and not tracks.is_later(p, now)],
                "over": over[:OVER_MAX], "over_total": len(over),
                "damaged": len(state["damaged"]), "unreadable": unread, "scribe": self.scribe_status(),
                "settings_error": tracks.skipped() is None}

    def tracks_all(self, session: str = "") -> dict:
        """GET /api/tracks?all=1: points and open work, grouped by repository and session."""
        if session and not tracks.SESSION_RX.fullmatch(session):
            raise ValueError("session must be a session id")
        skip = tracks.skipped()
        shown, unread = self._tracks_shown(skip=skip) if skip is not None else ([], 0)
        now, groups, later, damaged, over_total = time.time(), [], 0, 0, 0
        for r in shown:
            state = r["state"]
            damaged += len(state["damaged"])
            sessions = {}
            for t in tracks.by_age(state["tracks"]):
                if t["state"] == "open" and (not session or session == t["session"]):
                    sessions.setdefault(t["session"], {"points": [], "tracks": []})["tracks"].append(t)
            mine = [p for p in tracks.by_age(state["points"]) if not session or session == p["session"]]
            over = sorted((p for p in mine if _answered(p)), key=lambda p: p["changed"], reverse=True)
            over_total += len(over)
            kept = {p["id"] for p in over[:OVER_MAX]}
            points = [p for p in mine if tracks.awaited(p) or p["id"] in kept]
            waits = self._tracks_waits(points, now)
            points.sort(key=lambda p: not p["blocking"])
            for p in points:
                is_later = tracks.is_later(p, now)
                later += is_later
                sessions.setdefault(p["session"], {"points": [], "tracks": []})["points"].append(
                    dict(p, later=is_later, **waits.get(p["id"], {})))
            if sessions:
                groups.append({"repo": r["id"], "project": r["project"], "sessions": [
                    dict(self._tracks_session(sid), restorable=self._tracks_restorable(sid), **rows) for sid, rows in sessions.items()]})
        return {"groups": groups, "later": later, "over_total": over_total, "scribe": self.scribe_status(), "damaged": damaged,
                "unreadable": unread, "skip": skip, "settings_error": skip is None}

    def tracks_queue(self, now: float) -> list[dict]:
        """Needs you (feed._queue_all): blocking questions with a session to answer, and one row for unread replies."""
        out = []
        for r in self._tracks_shown()[0]:
            for p in tracks.by_age(r["state"]["points"]):
                s = self.sessions.get(p["session"])
                if p["state"] != "open" or not p["blocking"] or s is None or s.hidden or s.moved or tracks.is_later(p, now):
                    continue
                key, label = "%s:%s" % (r["id"], p["id"]), s.title or s.project
                args = {"repo": r["id"], "point": p["id"]}
                actions = [{"op": "track", "label": "Answer", "args": args}] if p["kind"] == "decision" else [
                    {"op": "track", "label": text, "args": dict(args, how=how)}
                    for how, text in (("done", "Done"), ("declined", "Won't do"))]
                # no `session` in the subject: the session's own rows (a permission, its terminal) stay
                out.append({"key": "track:" + key, "kind": "action", "level": "blocked", "source": "track",
                            "title": p["title"], "body": label, "quote": None, "since": seconds(p["opened"]),
                            "subject": {"type": "track", "key": key, "label": label, "project": s.project},
                            "actions": actions})
        if features.on(tracks.MODULE):
            scribe = self.scribe_status()
            n, reason = scribe["unread"], scribe["error"]
            if scribe["on"] and n and reason:
                body = {"limit": "The daily search limit was reached.", "plan": "Claude's plan is at 90% or more."}.get(
                    reason, "The search could not read some replies.") + " Tracks offers to read them."
                if reason == "full":
                    body = "Claude's plan is full. The search reads these replies after the reset."
                out.append({"key": "track-search:%s" % scribe["at"], "kind": "action", "level": "waiting", "source": "track",
                            "title": "Questions may be missing: %d %s unread" % (n, "reply" if n == 1 else "replies"),
                            "body": body, "quote": None, "since": scribe["at"],
                            "subject": {"type": "track", "key": "", "label": "Tracks"},
                            "actions": [{"op": "track", "label": "Open Tracks", "args": {}}]})
        return out

    def tracks_post(self, op: str, body: dict) -> dict:
        fields = {"answer": ("id", "text", "option"), "dismiss": ("id",), "settle": ("id", "how"),
                  "reopen": ("id", "how"), "later": ("id", "until"), "discard": ("session",)}
        given = {k: body.get(k, "") for k in ("repo", *fields[op])}
        if not all(isinstance(v, str) for v in given.values()):
            raise ValueError("%s must be texts" % ", ".join(given))
        repo = given.pop("repo")
        state = self._tracks_shown_repo(repo)["state"]
        if op == "discard":
            if "session" not in body:
                raise ValueError("session is required")
            sid = given["session"]
            mine = [p for p in state["points"].values() if p["session"] == sid]
            if not mine and not any(t["session"] == sid and t["state"] == "open" for t in state["tracks"].values()):
                raise KeyError(sid)
            session = self._tracks_session(sid)
            if not (session["gone"] or session["moved"]):
                raise ValueError("Discard all is only available for a session no longer in Piper.")
            discarded = tracks.discard(repo, sid, {p["id"] for p in mine if p["state"] == "open"})
            for ident in discarded:
                self._tracks_audit("track-dismiss", sid, ident)
            return {"session": sid, "discarded": discarded}
        ident = given["id"]
        point = state["points"][ident]
        sid = point["session"]
        if op == "dismiss":
            return self.track_dismiss(repo, ident)
        if op == "settle":
            return self.track_settle(repo, ident, given["how"], sid)
        if op == "reopen":
            return self.track_reopen(repo, ident, given["how"], sid)
        if op == "later":
            until = given["until"]
            tracks.later(repo, ident, until)
            self._tracks_audit("track-later", sid, ident)
            return {"id": ident, "state": "open", "session": sid, "until": until,
                    "later": tracks.is_later(dict(point, until=until), time.time())}
        session = self._tracks_session(sid)
        if session["moved"]:
            raise ValueError("Moved to another computer. Discard the question here.")
        if session["gone"]:
            raise ValueError("The agent is gone. Discard the question or restore the session.")
        return self.track_answer(repo, ident, given["text"], given["option"])
