"""Lines, the project conductor (Settings > Lines > `conductor`, off by default).

No session and no thread of its own: the inbox poll that Piper already runs hands it what is new in the issues of
an enrolled project (an assignment, a mention, a comment by somebody else), and the conductor - plain code, no
model - writes a PROPOSAL to start a line from that issue. A proposal starts nothing, at any level: the human
starts the line or dismisses it, in the Lines view (a row in Needs you leads there).

For those issues the conductor replaces the inbox's "analyze only" automation - step 1 of the line (intake) is the
one analysis: their events are marked as handled in the inbox state, so the automation never starts a session for
them, not even after the conductor is switched off again. News in an issue that already has an open
line, or a finished one, becomes a proposal on that line (lineevents.line_issue_news: hand it over, or dismiss), never a
second line; a finished line goes on with its next part (linelap.py). A shadow project is only told what would be proposed:
its events stay the automation's.

What happens on the forge to a line that already pushed is lineevents.py.

State: $PIPER_HOME/lines/conductor.json, made by the first poll with the switch on: since when it listens, the
proposals and the event ids already answered. Off: nothing is read, written or shown, the inbox works as before.
"""
from __future__ import annotations

import os
import threading
import time

import common
import features
import lines
from common import audit, scrub

FILE = os.path.join(lines.DIR, "conductor.json")
MAX_SEEN = 2000
MAX_PROPOSALS = 200
DECISIONS = ("accept", "dismiss")
TITLE = "Start a line"


def load() -> dict:
    try:
        st = common.read_json(FILE, None)
    except (OSError, ValueError):
        st = None
    st = st if isinstance(st, dict) else {}
    st["seen"] = [e for e in st["seen"] if isinstance(e, str)] if isinstance(st.get("seen"), list) else []
    st["proposals"] = [p for p in st["proposals"] if isinstance(p, dict)] if isinstance(st.get("proposals"), list) else []
    st["n"] = st["n"] if isinstance(st.get("n"), int) else 0
    st["since"] = st["since"] if isinstance(st.get("since"), (int, float)) else None
    return st


def save(st: dict) -> None:
    st["seen"] = st["seen"][-MAX_SEEN:]
    decided = [p for p in st["proposals"] if p.get("decided")]
    st["proposals"] = decided[-MAX_PROPOSALS:] + [p for p in st["proposals"] if not p.get("decided")]
    os.makedirs(lines.DIR, exist_ok=True)
    common.write_json(FILE, st)


def on() -> bool:
    return lines.active() and bool(lines.config()["conductor"])


def open_proposals() -> list[dict]:
    """The undecided proposals of the projects still enrolled; [] while the conductor is off or never ran."""
    if not on() or not os.path.exists(FILE):
        return []
    keys = set(lines.enrolled())
    return [p for p in load()["proposals"] if not p.get("decided") and p.get("project") in keys]


def public(p: dict) -> dict:
    return {k: p.get(k) for k in ("id", "project", "key", "iid", "title", "web_url", "why", "shadow", "opened",
                                  "decided", "decision", "line")}


def open_line(key: str) -> dict | None:
    return next((r for r in lines.load_runs() if r.get("status") in lines.OPEN
                 and ((r.get("source") or {}).get("issue") or {}).get("key") == key), None)


def line_for(key: str) -> dict | None:
    """The line the issue's news belong to: the open one, else the newest finished one."""
    return open_line(key) or next((r for r in reversed(lines.load_runs()) if lines.finished(r)
                                   and ((r.get("source") or {}).get("issue") or {}).get("key") == key), None)


class LineConductor:
    """Manager mixin (before linerun.LineRunner in the bases)."""

    _cond_lock = threading.Lock()
    _cond_busy: set = set()

    def lines_conductor_settings(self) -> None:
        """Settings > Lines was saved (lines_settings_changed). Switched on, it listens from now; switched off, it
        forgets since when, so switching it on later never proposes what happened in between."""
        want = features.on(lines.MODULE) and lines.config()["conductor"]
        if not want and not os.path.exists(FILE):
            return
        with self._cond_lock:
            st = load()
            since = (st["since"] or time.time()) if want else None
            if since != st["since"]:
                st["since"] = since
                save(st)

    def _conductor_project(self, gl: str, scopes: list) -> str:
        import inbox   # noqa: PLC0415 - optional forges; sessions imports both modules
        for key, gls, ghs in scopes:
            if (inbox.gh_entry(gl) in ghs) if inbox.is_gh(gl) else (gl in gls):
                return key
        return ""

    def _lines_conduct(self, note_events: list) -> None:
        """Called by the inbox after a poll that was not its baseline (inbox._ib_absorb), before its automation.
        Off: returns at once."""
        if not on():
            return
        import inbox      # noqa: PLC0415
        import projects   # noqa: PLC0415
        cfg = lines.config()
        scopes = []
        for key in cfg["projects"]:
            p = projects.find(key, self._ib_pp())
            if p is not None:
                scopes.append((key, set(self._gl_projects(p)) if features.on("gitlab") else set(),
                               {r.lower() for r in self._gh_projects(p)} if features.on("github") else set()))
        notes: dict[str, list] = {}
        for k, n in note_events:
            notes.setdefault(k, []).append(n)
        now = time.time()
        since0 = load()["since"]
        heard = int(now if since0 is None else since0)   # older events were never the conductor's: the automation keeps them
        found: dict[str, tuple] = {}   # key -> (item, project, shadow, [(event id, why, created)])
        with self._ib_lock:
            for key, it in self._ib_items.items():
                st = self._ib_state["items"].get(key)
                project = self._conductor_project(it["gl"], scopes) if it.get("type") == "issue" and st is not None else ""
                if not project:
                    continue
                shadow = lines.is_shadow(cfg, project)
                rows = notes.get(key, []) + ([] if shadow else list(st.get("pending_notes") or []))
                # what the inbox already answered (its baseline, a session the human or the automation started)
                handled = set(st.get("handled") or [])
                done = handled | {a.get("event") for a in st.get("auto") or []}
                evs = [("todo:%s" % t["id"], str(t.get("action") or "to-do").replace("_", " ")[:40],
                        inbox._ts(t.get("created_at"))) for t in it.get("todos") or []]
                evs += [("note:%d" % int(n["id"]), "new comment", inbox._ts(n.get("created_at"))) for n in rows]
                evs = [e for e in evs if e[0] not in done]
                if not evs:
                    continue
                found[key] = (it, project, shadow, evs)
        self._conduct_propose(found, now)
        # only now that the proposals are stored: a write that failed above leaves the events to the next poll and
        # to the automation, never answered by nobody
        with self._ib_lock:
            changed = False
            for key, (_it, _project, shadow, evs) in found.items():
                st = self._ib_state["items"].get(key)
                if shadow or st is None:
                    continue
                mine = {e for e, _w, c in evs if c >= heard}   # the conductor answers for this issue
                handled = set(st.get("handled") or [])
                left = [n for n in st.get("pending_notes") or [] if "note:%d" % int(n["id"]) not in mine]
                if mine - handled or left != list(st.get("pending_notes") or []):
                    st["handled"], st["pending_notes"], changed = sorted(handled | mine), left, True
            if changed:
                self._ib_save()

    def _conduct_propose(self, found: dict, now: float) -> None:
        """Store what the news of each issue calls for: a proposal on its open line, else one to start a line."""
        made, seen0, since0 = [], set(load()["seen"]), load()["since"]
        for key, (it, _project, shadow, evs) in sorted(found.items()):
            run = line_for(key)
            new = [(e, why) for e, why, created in evs if e not in seen0 and created >= int(now if since0 is None else since0)]
            if run is not None and new and not shadow:   # a shadow project's news stays with the automation; no lock held: the line's own is taken inside
                self.line_issue_news(run["id"], it.get("iid"), sorted({w for _e, w in new}), str(it.get("web_url") or ""), [e for e, _w in new])
        with self._cond_lock:
            st = load()
            dirty = st["since"] is None
            since = st["since"] = now if st["since"] is None else st["since"]
            seen = set(st["seen"])
            for key, (it, project, shadow, evs) in sorted(found.items()):
                new = [(e, why, created) for e, why, created in evs if e not in seen]
                if not new or shadow and open_line(key) is not None:   # not heard: the line gets it once shadow mode ends
                    continue
                dirty = True
                st["seen"] += [e for e, _w, _c in new]
                seen |= {e for e, _w, _c in new}
                fresh = [why for _e, why, created in new if created >= int(since)]   # forge stamps are whole seconds
                if not fresh or not shadow and line_for(key) is not None or open_line(key) is not None:
                    continue
                p = next((x for x in st["proposals"] if not x.get("decided") and x.get("key") == key), None)
                if p is None:
                    st["n"] += 1
                    url = str(it.get("web_url") or "")
                    p = {"id": "c%d" % st["n"], "project": project, "key": key, "iid": it.get("iid"),
                         "title": " ".join(scrub(common.no_bidi(str(it.get("title") or ""))).split())[:200],
                         "web_url": url[:500] if url.startswith(("https://", "http://")) else "",
                         "why": [], "opened": now, "shadow": shadow}
                    st["proposals"].append(p)
                    made.append(p)
                p["why"] = sorted(set(p["why"]) | set(fresh))
            if dirty:
                save(st)
        feed_note = getattr(self, "feed_note", None)
        for p in made:
            audit({"event": "line-conductor-proposal", "proposal": p["id"], "project": p["project"], "key": p["key"],
                   "shadow": p["shadow"]})
            if feed_note is not None:
                feed_note("line-conductor:%s" % p["id"], "Conductor: start a line?",
                          "%s #%s - %s. Nothing starts until you decide." % (p["project"], p["iid"], ", ".join(p["why"])),
                          {"type": "project", "key": p["project"], "label": p["project"], "project": p["project"]})
        if made:
            self.bump()

    def line_conductor_decide(self, pid: str, decision: str, branch: str = "") -> dict:
        """POST /api/lines/conductor {proposal, decision}: accept starts the line from the issue (in a shadow
        project: records its plan); dismiss only closes the proposal."""
        if not features.on(lines.MODULE):
            raise lines.LineError("Lines are switched off (Settings > Features)")
        if not lines.config()["conductor"]:
            raise lines.LineError("the conductor is switched off (Settings > Lines)")
        if decision not in DECISIONS:
            raise lines.LineError("decision must be one of %s" % ", ".join(DECISIONS))
        with self._cond_lock:
            p = next((x for x in load()["proposals"] if x.get("id") == pid and not x.get("decided")), None)
            if p is None or pid in self._cond_busy:
                raise lines.LineError("this proposal is not open any more")
            self._cond_busy.add(pid)
        line = None
        try:
            if decision == "accept":
                have = open_line(p["key"])
                if have is not None:
                    raise lines.LineError("this issue already has an open line (%s) - dismiss the proposal" % have["title"])
                line = self.line_start(p["project"], issue={"key": p["key"], "iid": p["iid"]}, branch=branch)["id"]
            now = time.time()
            with self._cond_lock:
                st = load()
                for x in st["proposals"]:
                    if x.get("id") == pid:
                        x.update(decided=now, decision=decision, line=line)
                        p = dict(x)
                save(st)
        finally:
            with self._cond_lock:
                self._cond_busy.discard(pid)
        audit({"event": "line-conductor-decided", "proposal": pid, "decision": decision, "line": line})
        self.bump()
        return {"ok": True, "line": line, "proposal": public(p)}

    def _conductor_rows(self) -> list[dict]:
        """Needs-you rows of the open proposals (lines_queue adds them)."""
        return [{"key": "line-conductor:%s" % p["id"], "kind": "action", "level": "confirm", "source": "line",
                 "title": "Proposal · %s" % TITLE,
                 "body": "%s · #%s %s · %s" % (p["project"], p["iid"], p["title"], ", ".join(p["why"])),
                 "quote": None, "since": p["opened"],
                 "subject": {"type": "line", "key": "c:%s" % p["id"], "label": p["project"], "project": p["project"]},
                 "actions": [{"op": "line", "label": "Open", "args": {"line": "c:%s" % p["id"]}}]}
                for p in open_proposals()]
