"""Tracks for the GUI: which repositories have questions, what waits for the human, and the rows in Needs you.

Module `tracks`. Everything here is read from the logs (tracks.py) when it is asked for; nothing is stored and no thread
runs. A repository is found by its folder in tracks/ and named by the projects and sessions whose RECORDED root
(sessions.repo_top) it is: a request for /api/state never waits for git. A project left out in Settings > Tracks is not
shown; what it recorded stays in the log.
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


def seconds(at: str) -> float:
    return float(calendar.timegm(time.strptime(at, "%Y-%m-%dT%H:%M:%SZ")))


def repos() -> list[str]:
    try:
        return sorted(n for n in os.listdir(tracks.DIR) if tracks.REPO_RX.fullmatch(n))
    except OSError:
        return []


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

    def _tracks_shown(self) -> list[dict]:
        """Every repository to show: {id, project, state}. `state` is shared (tracks.look) and must not be changed."""
        skip = tracks.skipped() if features.on(tracks.MODULE) else None
        found = repos() if skip is not None else []
        if not found:   # off, or a damaged list: off everywhere
            return []
        named, out = self._tracks_named(found, bool(skip)), []
        hidden = {s.id for s in list(self.sessions.values()) if s.project.partition("@")[0] in skip}
        for repo in found:
            keys = named.get(repo, [])
            kept = [k for k in keys if k not in skip]
            if keys and not kept:
                continue
            state = tracks.look(repo)
            if not state["points"] and not state["tracks"]:
                continue
            if hidden:   # a second project of the same repository
                state = dict(state, points={k: p for k, p in state["points"].items() if p["session"] not in hidden},
                             tracks={k: t for k, t in state["tracks"].items() if t["session"] not in hidden})
            out.append({"id": repo, "project": kept[0] if kept else "", "state": state})
        return sorted(out, key=lambda r: (not r["project"], r["project"], r["id"]))

    def _tracks_shown_repo(self, repo: str) -> dict:
        """KeyError unless the view shows it: a request must not create a log or reach a left-out project."""
        return {r["id"]: r for r in self._tracks_shown()}[repo]

    @staticmethod
    def _tracks_counts(state: dict) -> dict:
        waiting = [p for p in state["points"].values() if p["state"] == "open"]
        return {"open": len(waiting), "blocking": sum(1 for p in waiting if p["blocking"])}

    def tracks_summary(self) -> dict | None:
        """/api/state `tracks`: None while the module is off. `v` changes with everything the view reads."""
        if not features.on(tracks.MODULE):
            return None
        shown = self._tracks_shown()
        counts = [self._tracks_counts(r["state"]) for r in shown]
        error = self.scribe_status()["error"]
        seen = [[r["id"], r["project"], r["state"]["seq"], len(r["state"]["points"])] for r in shown]
        return {"open": sum(c["open"] for c in counts), "blocking": sum(c["blocking"] for c in counts),
                "v": hashlib.sha1(json.dumps([seen, error, tracks.skipped() is None]).encode()).hexdigest()[:12]}

    def tracks_list(self, repo: str = "") -> dict:
        """GET /api/tracks: the repositories, and one of them in full (`repo`, else the one that needs the human most)."""
        shown = self._tracks_shown()
        rows = [dict(self._tracks_counts(r["state"]), id=r["id"], project=r["project"]) for r in shown]
        picked = next((r["id"] for r in rows if r["id"] == repo), "") or \
            max(rows, key=lambda r: (r["blocking"], r["open"]), default={"id": ""})["id"]
        state = next((r["state"] for r in shown if r["id"] == picked), tracks.empty())
        points = tracks.by_age(state["points"])
        over = sorted((p for p in points if p["state"] == "resolved" and p["answers"]), key=lambda p: p["changed"], reverse=True)
        return {"repos": rows, "repo": picked, "tracks": tracks.by_age(state["tracks"]),
                "points": [p for p in points if p["state"] in tracks.AWAITED], "over": over[:OVER_MAX], "over_total": len(over),
                "damaged": len(state["damaged"]), "scribe": self.scribe_status(),
                "settings_error": tracks.skipped() is None}

    def tracks_queue(self, now: float) -> list[dict]:  # noqa: ARG002 - like lines_queue
        """The Needs-you rows (feed._queue_all): the open questions an agent cannot go on without. Not for a session that
        is gone - its answer would reach nobody; the view still lists the question."""
        out = []
        for r in self._tracks_shown():
            for p in tracks.by_age(r["state"]["points"]):
                s = self.sessions.get(p["session"])
                if p["state"] != "open" or not p["blocking"] or s is None or s.hidden:
                    continue
                # no `session` in the subject: the session's own rows (a permission, its terminal) stay
                out.append({"key": "track:%s:%s" % (r["id"], p["id"]), "kind": "action", "level": "blocked", "source": "track",
                            "title": p["title"], "body": s.title or s.project, "quote": None, "since": seconds(p["opened"]),
                            "subject": {"type": "track", "key": "%s:%s" % (r["id"], p["id"]), "label": s.title or s.project,
                                        "project": s.project},
                            "actions": [{"op": "track", "label": "Answer", "args": {"repo": r["id"], "point": p["id"]}}]})
        return out

    def tracks_post(self, op: str, body: dict) -> dict:
        """POST /api/tracks/answer {repo, id, text, option} and /dismiss {repo, id}."""
        given = {k: body.get(k, "") for k in ("repo", "id", "text", "option")}
        if not all(isinstance(v, str) for v in given.values()):
            raise ValueError("repo, id, text and option must be texts")
        points = self._tracks_shown_repo(given["repo"])["state"]["points"]
        points[given["id"]]   # noqa: B018 - KeyError
        if op == "dismiss":
            return self.track_dismiss(given["repo"], given["id"])
        return self.track_answer(given["repo"], given["id"], given["text"], given["option"])
