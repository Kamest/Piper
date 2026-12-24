"""Lines, the scheduler (Settings > Lines > `scheduler`, off by default): when an agent step of a line may start.

It only ever makes a line's step WAIT, and the line says why (its `wait`, shown in the Lines view and once in its
timeline). Nothing here is asked when the human starts a session, and nothing is stopped or started by it:

  queue    at most `scheduler_max` (2) agent steps of lines run at once; the line that waits longest goes first
  slots    a step that needs a session of its own (a fresh or a resumed one) starts only while 2 slots under
           Settings > Sessions > "Concurrent sessions at most" are free besides this line's own sessions - a step
           typed into the line's live session needs none
  budget   no agent step starts while the plan limit of the step's agent (limits.py for Claude, codexlimits.py for
           Codex) is at or over `scheduler_budget` (70 %) in a window that has not reset yet: the line waits for
           the reset and names its time. A limit that is not known - the usage module off, no login, an error, no
           number, a window that already reset - holds nothing
  quiet    a Quiet window also holds a step that would be typed into a live session (a new or resumed session is
           refused by the session limit check anyway)

Off: the mixin answers "" before it reads anything and a step starts as it did without it (linerun._line_begin).
The agent of a step is the project's choice (Settings > Lines > the project: Agent, Review agent); a model per
step is not offered - a session is started with its agent's own default model.
"""
from __future__ import annotations

import time

import lines

WINDOWS = (("session", "session"), ("week", "weekly"))
NAMES = {"claude": "Claude", "codex": "Codex"}


def limit_summary(agent: str) -> dict | None:
    """The cached plan limits of `agent`; None = not known (another agent, or the usage module is off)."""
    if agent == "claude":
        import limits        # noqa: PLC0415 - optional module `usage`
        return limits.summary() if limits.active() else None
    if agent == "codex":
        import codexlimits   # noqa: PLC0415
        return codexlimits.summary() if codexlimits.active() else None
    return None


def budget_hold(summary: dict | None, threshold: int, now: float) -> tuple[str, float | None]:
    """(the window that holds a step, when it resets); ("", None) = start. Unknown never holds."""
    if not isinstance(summary, dict) or summary.get("status") != "ok":
        return "", None
    held: tuple[str, float] | None = None
    for key, label in WINDOWS:
        w = summary.get(key)
        if not isinstance(w, dict):
            continue
        pct, reset = w.get("percent"), w.get("resets_at")
        if isinstance(pct, bool) or not isinstance(pct, (int, float)) or pct < threshold:
            continue
        if isinstance(reset, bool) or not isinstance(reset, (int, float)) or reset <= now:
            continue   # no reset time, or it passed and the number is the old window's: not known
        if held is None or reset > held[1]:
            held = (label, float(reset))
    return held if held else ("", None)


def budget_text(agent: str, window: str, threshold: int, reset: float) -> str:
    """The same words on every try (the line notes a wait once per reason): the reset's time, never the
    number that moves."""
    return "the %s plan limit (%s window) is at or over %d %% - waits for its reset at %s" % (
        NAMES.get(agent, agent), window, threshold, time.strftime("%Y-%m-%d %H:%M", time.localtime(reset)))


class LineScheduler:
    """Manager mixin (before linerun.LineRunner in the bases)."""

    def _line_sched_hold(self, run: dict, node: str, settings: dict) -> str:
        """Why the agent step `node` of `run` must not start now ("" = it may). Asked before every agent step."""
        cfg = lines.config()
        if not cfg["scheduler"]:
            return ""
        quiet = getattr(self, "quiet", None)
        if quiet is not None and (why := quiet.blocked()):
            return str(why)
        cap = cfg["scheduler_max"]
        busy = sum(1 for r in lines.load_runs() if r.get("id") != run["id"] and r.get("status") == "active"
                   and (r.get("step") or {}).get("kind") == "agent")
        if busy >= cap:
            return "%d agent step%s of other lines run - the most at once (Settings > Lines)" % (cap, "" if cap == 1 else "s")
        writer, reviewer, _other = self._line_agents(settings)
        agent = reviewer if node == "review" else writer
        window, reset = budget_hold(limit_summary(agent), cfg["scheduler_budget"], time.time())
        return budget_text(agent, window, cfg["scheduler_budget"], reset) if window else ""

    def _line_sched_slot(self, run: dict) -> str:
        """Why a step that needs a session of its own must not take one now ("" = it may)."""
        if not lines.config()["scheduler"]:
            return ""
        import sessions   # noqa: PLC0415 - sessions imports this module
        own = set(run["sessions"].get("all") or []) | {run["sessions"].get("writer")}
        used = sum(1 for s in list(self.sessions.values()) if s.state in sessions.ACTIVE and s.id not in own)
        if self.max_sessions() - used < 2:
            return "fewer than 2 free session slots (Settings > Sessions)"
        return ""
