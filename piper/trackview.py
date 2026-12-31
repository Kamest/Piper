"""Tracks for the GUI: which repositories have questions, what waits for the human, and the rows in Needs you.

Module `tracks`. Questions and tracks are read from the logs (tracks.py); the list adds private explanations
(trackexplain.py). A repository is found by its folder in tracks/ and named by the projects and sessions whose RECORDED root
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


class TrackView:
    """Mixin of sessions.Manager."""

    def _tracks_roots(self) -> dict:
        return self._roots if self._roots is not None else common.read_json(os.path.join(common.PIPER_HOME, "repo-roots.json"), {})

    def _tracks_named(self, found: list[str], every: bool) -> dict[str, list[str]]:
        """{repository: the keys of its projects}, from the recorded roots alone. The project list is read only when the
        sessions do not name all of `found`, or when `every` project counts: /api/state asks all the time."""
        recorded = self._tracks_roots()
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

    def _tracks_shown(self) -> tuple[list[dict], int]:
        """Every repository to show, {id, project, state}, and how many logs could not be read. `state` is shared
        (tracks.look) and must not be changed. A row of a left-out project is hidden. A project can have been renamed
        since: where a left-out one shares the repository, only rows under a key known to be another project's are
        shown."""
        if not features.on(tracks.MODULE):
            return [], 0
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

    @staticmethod
    def _tracks_counts(state: dict) -> dict:
        waiting = [p for p in state["points"].values() if p["state"] == "open"]
        return {"open": len(waiting), "blocking": sum(1 for p in waiting if p["blocking"])}

    def tracks_summary(self) -> dict | None:
        """/api/state `tracks`: None while the module is off. The view reads its list again when `v` changes: with an
        event or a project shown or hidden, a log that cannot be read, the state of Explain, what is said about the search, and settings that
        cannot be read. `skip` and `off` are for a session's menu: the left-out projects (None: a damaged list, off
        everywhere) and the sessions the user keeps out. Not with a reading of the scribe alone, nor with a line that is only damaged."""
        if not features.on(tracks.MODULE):
            return None
        shown, unread = self._tracks_shown()
        counts = [self._tracks_counts(r["state"]) for r in shown]
        scribe = self.scribe_status()
        said = [scribe[k] for k in ("on", "error", "at", "unread", "newest", "until", "lifted", "daily")]
        seen = [[r["id"], r["project"], r["state"]["seq"], len(r["state"]["points"]), len(r["state"]["tracks"])] for r in shown]
        off = [s.id for s in list(self.sessions.values()) if s.tracks_off]
        explained = [self._explain_epoch, self._explain_version]
        return {"skip": tracks.skipped(), "off": off, "open": sum(c["open"] for c in counts), "blocking": sum(c["blocking"] for c in counts),
                "v": hashlib.sha1(json.dumps([seen, unread, said, explained, tracks.skipped() is None]).encode()).hexdigest()[:12]}

    def tracks_list(self, repo: str = "") -> dict:
        """GET /api/tracks: the repositories, and one of them in full (`repo`, else the one that needs the human most)."""
        shown, unread = self._tracks_shown()
        rows = [dict(self._tracks_counts(r["state"]), id=r["id"], project=r["project"]) for r in shown]
        most = max(rows, key=lambda r: (r["blocking"], r["open"]), default={"id": ""})
        picked = repo if any(r["id"] == repo for r in rows) else most["id"]
        state = next((r["state"] for r in shown if r["id"] == picked), tracks.empty())
        points = tracks.by_age(state["points"])
        awaited = [p for p in points if p["state"] in tracks.AWAITED]
        over = sorted((p for p in points if p["state"] == "resolved" and p["answers"]), key=lambda p: p["changed"], reverse=True)
        return {"repos": rows, "repo": picked, "tracks": tracks.by_age(state["tracks"]),
                "points": awaited, "over": over[:OVER_MAX], "over_total": len(over), "explained": self._explain_entries(picked, awaited),
                "damaged": len(state["damaged"]), "unreadable": unread, "scribe": self.scribe_status(),
                "settings_error": tracks.skipped() is None}

    def tracks_queue(self, now: float) -> list[dict]:  # noqa: ARG002 - like lines_queue
        """Needs you (feed._queue_all): blocking questions with a session to answer, and one row for unread replies."""
        out = []
        for r in self._tracks_shown()[0]:
            for p in tracks.by_age(r["state"]["points"]):
                s = self.sessions.get(p["session"])
                if p["state"] != "open" or not p["blocking"] or s is None or s.hidden:
                    continue
                key, label = "%s:%s" % (r["id"], p["id"]), s.title or s.project
                # no `session` in the subject: the session's own rows (a permission, its terminal) stay
                out.append({"key": "track:" + key, "kind": "action", "level": "blocked", "source": "track",
                            "title": p["title"], "body": label, "quote": None, "since": seconds(p["opened"]),
                            "subject": {"type": "track", "key": key, "label": label, "project": s.project},
                            "actions": [{"op": "track", "label": "Answer", "args": {"repo": r["id"], "point": p["id"]}}]})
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
        """POST /api/tracks/answer {repo, id, text, option}, /dismiss {repo, id} or /explain {repo, id, focus}."""
        fields = ("repo", "id", "focus") if op == "explain" else ("repo", "id", "text", "option")
        given = {k: body.get(k, "") for k in fields}
        if not all(isinstance(v, str) for v in given.values()):
            raise ValueError("%s and %s must be texts" % (", ".join(fields[:-1]), fields[-1]))
        repo, ident = given["repo"], given["id"]
        state = self._tracks_shown_repo(repo)["state"]
        point = state["points"][ident]
        if op == "explain":
            return self.track_explain(repo, state, point, given["focus"])
        if op == "dismiss":
            return self.track_dismiss(repo, ident)
        return self.track_answer(repo, ident, given["text"], given["option"])
