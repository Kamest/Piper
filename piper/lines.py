"""Lines: one task from an issue to a merge request as fixed steps with human gates.

Module `lines` (features.py): off by default and in no preset. Off = nothing: no thread, no file,
no field of /api/state, no route. On with no enrolled project = still nothing; a project joins by
being listed in Settings > Lines.

A line (run) is a state machine over one task - an issue or a free text. Its steps are `agent`
(a session), `fixed` (piperd does it, no agent) and gates (a human decides). The graph of the
default line:

  intake > G1 > implement > G2 > verify > G3 > review > G4 > [fix > verify > G3 > review ...]
         > G5 > push > ci > G6 (red: fix > verify > G3 > G5 > push > ci, at most CI_ROUNDS)
         > mr_draft > G7 > mr [> G8 > deploy] > done

G8 and the merge into the test branch exist only for a project that names one (`deploy`, linedeploy.py); then the line
asks there after every push whose work goes on to the merge request.

Gates G1 (the brief), G5 (push), G7 (the merge request) and G8 (the test branch) are mandatory: no level, no project
setting and no agent can switch them off. A gate that reports trouble (a failed or unverified
build, exhausted rounds, a step that exceeded its scope, a manual change) is never skipped either.
Levels per project: L0 shadow (only says what it would do), L1 every gate (the default after
enrolling), L2 without G2, a green host-verified G3 and a G4 with no findings, L3 also without G6
in the first CI round.

State: $PIPER_HOME/lines/config.json (Settings > Lines and the per-project table, written only by
the human through the GUI token; every field is in settings.AGENT_DENY) and one file per line in
$PIPER_HOME/lines/runs/ (atomic writes): steps, times, results, session ids, round counters, who
decided what. Never conversation text or secrets. The automaton below is pure (dict in, dict out):
the Manager mixin `Lines` persists it, audits every transition and - from F1 - runs the steps.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time

import common
import features
from common import audit, scrub

MODULE = "lines"
DIR = os.path.join(common.PIPER_HOME, "lines")
CONFIG_FILE = os.path.join(DIR, "config.json")
RUNS_DIR = os.path.join(DIR, "runs")
STORE = "json:lines/config"   # settings.py: $PIPER_HOME/lines/config.json, created by the first save

LEVELS = ("L0", "L1", "L2", "L3")
DEFAULT_LEVEL = "L1"
MANDATORY_GATES = ("G1", "G5", "G7", "G8")       # never switched off, by anything
SKIPPABLE_GATES = ("G2", "G3", "G4", "G6")
OUT_GATES = ("G5", "G7", "G8")   # Continue sends something out: only with a click beside what it shows
GATES = {
    "G1": "Approve the brief",
    "G2": "Implementation done",
    "G3": "Build and tests",
    "G4": "Review findings",
    "G5": "Push the branch",
    "G6": "Pipeline failed",
    "G7": "Create the merge request",
    "G8": "Merge into the test branch",
}
# gates the automaton raises by itself; never skippable
GATE_SCOPE = "GX"    # a step did more than its scope
GATE_MANUAL = "GM"   # the human typed into the line's session
EXTRA_GATES = {GATE_SCOPE: "A step exceeded its scope", GATE_MANUAL: "The state changed by hand"}
FIX_ROUNDS = 2
CI_ROUNDS = 2
DECISIONS = ("continue", "return", "takeover", "stop", "finish", "skip", "again")
# finish: the line is done without what the gate asks for; skip: on without the fix that Continue would start; again: the build once more

# node id -> (kind, label). kind: agent | fixed | gate | end
NODES: dict[str, tuple[str, str]] = {
    "intake": ("agent", "Intake and analysis"),
    "G1": ("gate", GATES["G1"]),
    "implement": ("agent", "Implementation"),
    "G2": ("gate", GATES["G2"]),
    "verify": ("fixed", "Build and tests"),
    "G3": ("gate", GATES["G3"]),
    "review": ("agent", "Review by another agent"),
    "G4": ("gate", GATES["G4"]),
    "fix": ("agent", "Fix the findings"),
    "G5": ("gate", GATES["G5"]),
    "push": ("fixed", "Push"),
    "ci": ("fixed", "Watch the pipeline"),
    "G6": ("gate", GATES["G6"]),
    "mr_draft": ("fixed", "Draft the merge request"),
    "G7": ("gate", GATES["G7"]),
    "mr": ("fixed", "Create the merge request"),
    "G8": ("gate", GATES["G8"]),
    "deploy": ("fixed", "Merge into the test branch"),
    "done": ("end", "Done"),
}
# the straight path, for the plan and the progress strip
PATH = ("intake", "G1", "implement", "G2", "verify", "G3", "review", "G4", "G5", "push", "ci", "mr_draft", "G7", "mr")
DEPLOY_PATH = ("G8", "deploy")   # after it, for a project with a test branch
# line statuses. active: a step runs; gate: waits for the human; queued: waits for a slot / budget;
# stalled: a step ended without a result (crash, limit, closed) - continue is offered, nothing restarts by itself;
# paused: taken over by hand or the module went off; shadow: a plan only
STATUSES = ("shadow", "active", "gate", "queued", "stalled", "paused", "stopped", "done")
OPEN = ("active", "gate", "queued", "stalled", "paused")
MAX_TEXT = 20000
MAX_TIMELINE = 400
ID_RX = re.compile(r"^l[0-9a-f]{10}$")
PROJECT_RX = re.compile(r"^[^\x00-\x1f/\\][^\x00-\x1f]{0,200}$")

DEFAULTS = {"projects": [], "project": {}, "shadow": False, "events": False, "conductor": False,
            "scheduler": False, "scheduler_max": 2, "scheduler_budget": 70, "gate_stop_min": 45}
PROJECT_DEFAULTS = {"level": DEFAULT_LEVEL, "shadow": False, "disabled_gates": [], "hold": False,
                    "agent": "", "review_agent": "", "runtime": "", "opts": [], "verify": "", "target": "", "deploy": "", "test_url": "",
                    "model_intake": "", "model_write": "", "model_review": ""}
URL_RX = re.compile(r"^https?://[^\s/@?#\\\"<>]{1,200}(/[^\s@\\\"<>]{0,300})?$")   # shown as a link and told to the lead: no login
HOLE_OPTS = ("docker", "unrestricted", "idea")   # sessions.START_OPTS: what a line's Hole sessions start with
# what one line may have otherwise than its project (run["setup"]): chosen by the human in Start a line, never by a proposal
SETUP_KEYS = ("agent", "review_agent", "runtime", "opts", "target")
# a step's model: "" is the default below, INHERIT the agent's own choice. The writer session (implement, fix,
# an agent-run verify) is one process, so its three steps share one model.
MODEL_KEYS = ("model_intake", "model_write", "model_review")
MODEL_OF = {"intake": "model_intake", "review": "model_review"}
MODEL_DEFAULTS = {(k, "claude"): "opus" for k in MODEL_KEYS}   # an alias: always the newest one
INHERIT = "inherit"
_CLAUDE_MODEL = re.compile(r"claude|^(opus|sonnet|haiku|fable|opusplan|best|default)(\[|$)", re.I)
TARGET_RX = re.compile(r"^(?!-)[A-Za-z0-9._/-]{1,200}$")
_CODEX_MODEL = re.compile(r"^(gpt|codex|o\d)", re.I)


def step_model(settings: dict, node: str, agent: str) -> str:
    """The model a step's new process gets ("" = the agent's own default). A name that plainly belongs to the
    other agent is not passed on: the reviewer may be either one, whatever is installed."""
    key = MODEL_OF.get(node, "model_write")
    v = settings.get(key) or MODEL_DEFAULTS.get((key, agent), "")
    if v == INHERIT or not common.MODEL_RX.fullmatch(v):
        return ""
    foreign = _CODEX_MODEL.search(v) if agent == "claude" else _CLAUDE_MODEL.search(v)
    return "" if foreign else v


class LineError(ValueError):
    pass


# ------------------------------------------------------------------ configuration (read-only here)
def config() -> dict:
    """Settings > Lines with defaults. Reading never creates the file; a broken one reads as defaults (off)."""
    try:
        raw = common.read_json(CONFIG_FILE, {})
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    for k in ("shadow", "events", "conductor", "scheduler"):
        if isinstance(raw.get(k), bool):
            out[k] = raw[k]
    for k, lo, hi in (("gate_stop_min", 1, 1440), ("scheduler_max", 1, 8), ("scheduler_budget", 10, 100)):
        n = raw.get(k)
        if isinstance(n, int) and not isinstance(n, bool) and lo <= n <= hi:
            out[k] = n
    keys = raw.get("projects")
    out["projects"] = [k for k in keys if isinstance(k, str) and PROJECT_RX.match(k)] if isinstance(keys, list) else []
    per = raw.get("project")
    out["project"] = {k: normalise_project(v) for k, v in per.items() if k in out["projects"]} if isinstance(per, dict) else {}
    return out


def normalise_project(raw) -> dict:
    """One project's line settings; anything invalid falls back to the stricter default."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(PROJECT_DEFAULTS)
    if raw.get("level") in LEVELS:
        out["level"] = raw["level"]
    for k in ("shadow", "hold"):
        if isinstance(raw.get(k), bool):
            out[k] = raw[k]
    gates = raw.get("disabled_gates")
    if isinstance(gates, list):   # a mandatory gate in the file is ignored, never honoured
        out["disabled_gates"] = sorted({g for g in gates if g in SKIPPABLE_GATES})
    for k in ("agent", "review_agent"):
        if raw.get(k) in ("claude", "codex"):
            out[k] = raw[k]
    if raw.get("runtime") in ("hole", "direct"):
        out["runtime"] = raw["runtime"]
    if isinstance(raw.get("opts"), list) and out["runtime"] != "direct":
        out["opts"] = [k for k in HOLE_OPTS if k in raw["opts"]]
    v = raw.get("verify")
    if isinstance(v, str) and len(v) <= 500 and v.isprintable():
        out["verify"] = v.strip()
    if isinstance(raw.get("target"), str) and TARGET_RX.match(raw["target"]):
        out["target"] = raw["target"]
    if isinstance(raw.get("deploy"), str) and TARGET_RX.match(raw["deploy"]) and raw["deploy"] != out["target"]:
        out["deploy"] = raw["deploy"]
    if isinstance(raw.get("test_url"), str) and URL_RX.match(raw["test_url"]):
        out["test_url"] = raw["test_url"]
    for k in MODEL_KEYS:
        if isinstance(raw.get(k), str) and common.MODEL_RX.fullmatch(raw[k]):
            out[k] = raw[k]
    return out


def check_project(raw: dict) -> dict:
    """The GUI's change of one project's settings, validated: unlike normalise_project it refuses."""
    if not isinstance(raw, dict) or set(raw) - set(PROJECT_DEFAULTS):
        raise LineError("unknown line setting")
    gates = raw.get("disabled_gates", [])
    if not isinstance(gates, list) or any(not isinstance(g, str) for g in gates):
        raise LineError("disabled_gates must be a list of gate ids")
    locked = [g for g in gates if g not in SKIPPABLE_GATES]
    if locked:
        raise LineError("gate %s cannot be switched off (only %s can)" % (", ".join(sorted(set(locked))), ", ".join(SKIPPABLE_GATES)))
    if "level" in raw and raw["level"] not in LEVELS:
        raise LineError("level must be one of %s" % ", ".join(LEVELS))
    for k in ("shadow", "hold"):
        if k in raw and not isinstance(raw[k], bool):
            raise LineError("%s must be true or false" % k)
    for k in ("agent", "review_agent"):
        if raw.get(k, "") not in ("", "claude", "codex"):
            raise LineError("%s must be claude or codex" % k)
    if raw.get("runtime", "") not in ("", "hole", "direct"):
        raise LineError("runtime must be hole or direct")
    o = raw.get("opts", [])
    if not isinstance(o, list) or any(k not in HOLE_OPTS for k in o):
        raise LineError("opts must be a list of %s" % ", ".join(HOLE_OPTS))
    if o and raw.get("runtime") == "direct":
        raise LineError("Docker, the unfiltered network and IntelliJ MCP are options of Hole; Direct has none")
    v = raw.get("verify", "")
    if not isinstance(v, str) or len(v) > 500 or not v.isprintable():
        raise LineError("the verify command must be one printable line of at most 500 characters")
    t = raw.get("target", "")
    if not isinstance(t, str) or t and not TARGET_RX.match(t):
        raise LineError("the target branch must be a branch name (letters, digits and . _ / -), or empty")
    d = raw.get("deploy", "")
    if not isinstance(d, str) or d and not TARGET_RX.match(d):
        raise LineError("the test branch must be a branch name (letters, digits and . _ / -), or empty")
    if d and d == t:
        raise LineError("the test branch must be another one than the target branch")
    u = raw.get("test_url", "")
    if not isinstance(u, str) or u and not URL_RX.match(u):
        raise LineError("the test environment must be an http(s) address without a login in it, or empty")
    for k in MODEL_KEYS:
        m = raw.get(k, "")
        if not isinstance(m, str) or (m and not common.MODEL_RX.fullmatch(m)):
            raise LineError("a model must be a model name or alias (letters, digits and . _ : / @ [ ] -), or empty")
    return normalise_project(dict(PROJECT_DEFAULTS, **raw))


def check_setting_projects(keys) -> str | None:
    """Settings > Lines > Projects: every entry names a known project (settings.Field.check)."""
    import projects   # noqa: PLC0415 - projects is not needed by the pure part
    known = projects.load(os.environ.get("PROJECT_PATH", ""))
    bad = [k for k in keys or [] if k not in known]
    return "unknown project: %s" % ", ".join(bad[:5]) if bad else None


def enrolled() -> list[str]:
    return config()["projects"] if features.on(MODULE) else []


def active() -> bool:
    """The module is on AND a project is enrolled or a line is still open (its project was taken off the list
    meanwhile: the line waits, but its running step may report and its rows stay). Only then Lines exists."""
    return features.on(MODULE) and (bool(config()["projects"]) or any(r.get("status") in OPEN for r in load_runs()))


def project_settings(cfg: dict, project: str) -> dict:
    return dict(PROJECT_DEFAULTS, **cfg["project"].get(project, {}))


def run_settings(cfg: dict, run: dict) -> dict:
    """The settings one line works with: its project's, and over them what the human chose when starting it."""
    out = project_settings(cfg, run["project"])
    out.update({k: v for k, v in (run.get("setup") or {}).items() if k in SETUP_KEYS})
    if out["runtime"] == "direct":
        out["opts"] = []
    if out["deploy"] == out["target"]:   # the merge request goes there already
        out["deploy"] = ""
    return out


def is_shadow(cfg: dict, project: str) -> bool:
    p = project_settings(cfg, project)
    return bool(cfg["shadow"] or p["shadow"] or p["level"] == "L0")


# ------------------------------------------------------------------ the automaton (pure)
def new_run(project: str, title: str, source: dict, *, shadow: bool, now: float) -> dict:
    return {"v": 1, "id": "l" + secrets.token_hex(5), "project": project, "title": title, "source": source,
            "status": "shadow" if shadow else "queued", "at": "intake", "created": now, "updated": now,
            "rounds": {"fix": 0, "ci": 0}, "loop": "", "steps": [], "gates": [], "timeline": [],
            "sessions": {}, "branch": "", "worktree": "", "returns": 0}


def note(run: dict, kind: str, text: str, now: float, **extra) -> None:
    """One timeline entry (the line's own record; the Feed gets a copy when it is on)."""
    run["timeline"].append(dict({"ts": now, "kind": kind, "text": scrub(text)[:2000]}, **extra))
    del run["timeline"][:-MAX_TIMELINE]
    run["updated"] = now


def part(run: dict) -> int:
    """Which part of the line runs, or ran last: 1, and one more each time the human continues it (linelap.py)."""
    return run.get("part") or 1


def finished(run: dict) -> bool:
    """Over for now, with work on the forge or the human's Done: what comes to its issue later belongs to it."""
    return run.get("status") == "done" or run.get("status") == "stopped" and bool(run.get("mr"))


def ended(run: dict) -> float:
    """When the last part was over. Not `updated`: news and decisions about them come later and change that."""
    return run.get("ended") or max((t["ts"] for t in run.get("timeline") or [] if t.get("kind") == "done"), default=0) or run.get("updated") or 0


def issue_key(issue: dict) -> str:
    """The inbox's key of a line's issue."""
    return issue.get("key") or "%s#%s#%s" % (issue.get("gl"), issue.get("type") or "issue", issue.get("iid"))


def has_issue(key: str) -> bool:
    """A line of the user was started from this issue."""
    return active() and any((r.get("source") or {}).get("issue") and issue_key(r["source"]["issue"]) == key for r in load_runs())


def tried(run: dict) -> dict | None:
    """What the user said after trying the finished part by hand (None: nothing about this part)."""
    t = run.get("tried") or {}
    return t if run.get("status") == "done" and t.get("at", 0) >= ended(run) else None


def same_issue(run: dict, issue: dict | None) -> bool:
    mine = (run.get("source") or {}).get("issue") or {}
    if not issue or not mine:
        return False
    if mine.get("key") and mine.get("key") == issue.get("key"):
        return True
    return bool(mine.get("gl")) and all(mine.get(k) == issue.get(k) for k in ("gl", "type", "iid"))


def open_line(issue: dict | None, project: str) -> dict | None:
    """The line of this project that works on the issue now."""
    return next((r for r in load_runs() if r.get("status") in OPEN and r.get("project") == project and same_issue(r, issue)), None)


def gate_skipped(gate: str, settings: dict, ctx: dict) -> str:
    """Why this gate is passed without the human ("" = it is shown). ctx: the facts of the step before it -
    {ok, host_verified, findings, round, trouble, stale}. Mandatory and extra gates and any trouble are never skipped."""
    # held: it stopped what the human had agreed to at the push; stale: the work may have changed since; answered: the human talked to the agent during the step
    if gate not in SKIPPABLE_GATES or ctx.get("held") or ctx.get("trouble") or ctx.get("stale") or ctx.get("answered"):
        return ""
    level = settings.get("level", DEFAULT_LEVEL)
    disabled = gate in (settings.get("disabled_gates") or [])
    if gate == "G2":
        return "level %s" % level if level in ("L2", "L3") else "switched off for the project" if disabled else ""
    if gate == "G3":   # only a green build the host saw itself
        if not (ctx.get("ok") and ctx.get("host_verified")):
            return ""
        return "level %s, the build passed" % level if level in ("L2", "L3") else "switched off for the project" if disabled else ""
    if gate == "G4":
        if ctx.get("findings") or ctx.get("trouble"):   # trouble: the findings file could not be read as findings
            return ""
        return "level %s, no findings" % level if level in ("L2", "L3") else "switched off for the project" if disabled else ""
    if gate == "G6":   # the first red pipeline only
        if ctx.get("round", 0) > 0:
            return ""
        return "level %s, first pipeline failure" % level if level == "L3" else "switched off for the project" if disabled else ""
    return ""


def end(run: dict) -> str:
    """Where a line whose merge request exists goes: to the gate of the test branch when its project has one."""
    return "G8" if run.get("deploy_to") else "done"


def path(deploy: str) -> tuple:
    return PATH + DEPLOY_PATH if deploy else PATH


def past_ci(run: dict) -> str:
    """After the pipeline: the merge request's draft, or the end for a line whose merge request already exists
    (a fix its human accepted from an event, lineevents.py)."""
    return end(run) if run.get("mr") else "mr_draft"


def past_review(run: dict) -> str:
    """After the review: the push - or, when only what is on the server already was reviewed and nothing was changed
    (linelap.line_review), the end."""
    return end(run) if (run.get("recheck") or {}).get("sent") and run.get("mr") else "G5"


def after_step(run: dict, node: str, result: dict) -> tuple[str, dict]:
    """The node after a finished step and the context of the gate it may open.
    result: {ok, host_verified?, findings?, status?, scope?: [what the step did beyond its scope], manual?}"""
    if result.get("scope"):
        return GATE_SCOPE, {"trouble": True, "from": node, "scope": list(result["scope"])[:20]}
    if result.get("manual"):
        return GATE_MANUAL, {"trouble": True, "from": node}
    ok = bool(result.get("ok"))
    if node == "intake":
        return "G1", {"ok": ok, "trouble": not ok}
    if node == "implement":
        same = bool(result.get("unchanged"))   # the agent says nothing has to change: the human's to confirm
        return "G2", {"ok": ok, "trouble": not ok or same, **({"unchanged": True} if same else {})}
    if node == "verify":
        hv = bool(result.get("host_verified"))
        return "G3", {"ok": ok, "host_verified": hv, "trouble": not ok or not hv}
    if node == "review":
        n = int(result.get("findings") or 0)
        exhausted = n > 0 and run["rounds"]["fix"] >= FIX_ROUNDS
        return "G4", {"ok": ok, "findings": n, "exhausted": exhausted, "trouble": not ok or exhausted}
    if node == "fix":
        return "verify", {}
    if node == "push":
        return ("ci", {}) if ok else ("G5", {"ok": False, "trouble": True, "failed": True})
    if node == "ci":
        status = result.get("status") or ""
        if status == "success":
            run["loop"] = ""
            run.pop("event", None)
            return past_ci(run), {}
        if status in ("failed", "canceled"):
            run["loop"] = "ci"   # the fix of a red pipeline goes verify > G3 > G5, not through the review again
            exhausted = run["rounds"]["ci"] >= CI_ROUNDS
            return "G6", {"ok": False, "round": run["rounds"]["ci"], "exhausted": exhausted, "trouble": exhausted}
        if run.get("mr"):
            run["loop"] = ""
            run.pop("event", None)
            return end(run), {}
        return "mr_draft", {"unverified": "pipeline"}   # no pipeline for the branch: said on G7, not hidden
    if node == "mr_draft":
        return "G7", {"ok": ok, "trouble": not ok}
    if node == "mr":
        return (end(run), {}) if ok else ("G7", {"ok": False, "trouble": True, "failed": True})
    if node == "deploy":
        return ("done", {}) if ok else ("G8", {"ok": False, "trouble": True, "failed": True})
    raise LineError("no step %r" % node)


def after_gate(run: dict, gate: str, decision: str, ctx: dict) -> str:
    """The node a decision at a gate leads to. `continue` only; return / takeover / stop are the caller's.
    A step into a fix counts its round here (run["rounds"]), so the caps hold whoever drives the automaton."""
    if decision != "continue":
        raise LineError("only continue moves the line on")
    nxt = _after_gate(run, gate, ctx)
    if nxt == "fix":
        run.pop("unfixed", None)
        run["rounds"]["ci" if run.get("loop") == "ci" else "fix"] += 1
    return nxt


def _after_gate(run: dict, gate: str, ctx: dict) -> str:
    if gate == "G1":
        return "implement"
    if gate == "G2":
        return "verify"
    if gate == "G3":
        return "G5" if run.get("loop") == "ci" else "review"
    if gate == "G4":
        if ctx.get("findings") and not ctx.get("exhausted"):
            return "fix"
        return past_review(run)
    if gate == "G5":
        return "push"
    if gate == "G6":
        return past_ci(run) if ctx.get("exhausted") else "fix"
    if gate == "G7":
        return "mr"
    if gate == "G8":
        return "deploy"
    if gate in EXTRA_GATES:   # the human saw what happened: on from where the step would have gone
        then = ctx.get("then") or {}
        if then.get("node") in NODES or then.get("node") in GATES:
            return then["node"]
        nxt, _ = after_step(run, ctx.get("from") or "implement", {"ok": True, "host_verified": False,
                                                                  "findings": ctx.get("findings", 0)})
        return nxt
    raise LineError("no gate %r" % gate)


def return_target(gate: str, ctx: dict) -> str:
    """Where "Return with a note" sends the work: the agent step that produced what the gate shows."""
    if gate == "G1":
        return "intake"
    if gate in EXTRA_GATES:
        return ctx.get("from") if NODES.get(ctx.get("from") or "", ("",))[0] == "agent" else "implement"
    return "implement" if gate == "G2" else "fix"


def fixes(gate: str, ctx: dict) -> bool:
    """Continue at this gate starts a fix: findings of a review or a red pipeline while there are rounds left."""
    return gate == "G4" and bool(ctx.get("findings")) and not ctx.get("exhausted") or gate == "G6" and not ctx.get("exhausted")


def meant(gate: str, ctx: dict, decision: str) -> str:
    """What a decision does: at a gate where Continue fixes, Continue and Return are the same answer."""
    if gate in ("G4", "G6"):
        if decision == "return" or decision == "continue" and fixes(gate, ctx):
            return "fix"
        if decision == "skip":
            return "continue"
    return decision


def after_skip(run: dict, gate: str, ctx: dict) -> str:
    """The node after "Go on without fixing"; what stays unfixed is kept for the gates before the push and the merge request."""
    if gate == "G4" and ctx.get("findings"):
        run["unfixed"] = dict(run.get("unfixed") or {}, findings=int(ctx["findings"]))
        return past_review(run)
    if gate == "G6":
        run["unfixed"], run["loop"] = dict(run.get("unfixed") or {}, pipeline=True), ""
        return past_ci(run)
    raise LineError("there is no fix to leave out at this gate")


STEP_SKIPS = ("intake", "implement", "verify", "review", "fix", "ci")   # the human may leave these out; what leaves the machine is never skipped


def after_step_skip(run: dict, node: str) -> str:
    """The node after a step the human leaves out (linerun.line_skip). What was left out stands on the gates before the
    push and the merge request (`left_out`, `unfixed`): left out is never the same as done."""
    if node not in STEP_SKIPS:
        raise LineError("%s cannot be skipped: it is what the line is for. Stop the line, or decide at its gate"
                        % NODES.get(node, ("", node))[1])
    if node == "intake":
        return "implement"
    if node == "implement":
        return "verify"
    if node == "verify":
        return "G5" if run.get("loop") == "ci" else "review"
    if node == "review":
        return past_review(run)
    if node == "fix" and run.get("loop") != "ci":
        last = next((s for s in reversed(run.get("steps") or []) if s.get("node") == "review"), None)
        run["unfixed"] = dict(run.get("unfixed") or {}, findings=int(((last or {}).get("result") or {}).get("findings") or 0))
        return past_review(run)
    if node == "fix":
        run["unfixed"] = dict(run.get("unfixed") or {}, pipeline=True)
    run["loop"] = ""
    run.pop("event", None)
    return past_ci(run)


# "Finish the line": at the push the human may agree at once to the merge request and to the test branch as well. Their
# gates stay on the path; one that stands exactly on what was agreed is passed as the human's own word (`by` AGREED),
# anything else opens it as ever. Only the human agrees (linerun.line_decide), no level, no setting and no lead.
AGREED = "agreed"
NO_PIPELINE = "no pipeline for the pushed commit"   # the forge was asked and has none; any other reason is "not known"


def agree(run: dict, gate: dict, values: dict | None, now: float) -> dict | None:
    """What the human agreed to beyond the push at this G5 (None: the push alone). Only what its card offered."""
    then = (values or {}).get("then")
    if not then:
        return None
    if not isinstance(then, list) or any(x not in ("mr", "deploy") for x in then):
        raise LineError("then must be a list of mr, deploy")
    ev = gate.get("evidence") or {}
    offer, head = ev.get("then") or {}, (ev.get("push") or {}).get("head") or ""
    if not head or not offer:
        raise LineError("the gate did not show what comes after the push: push first")
    out: dict = {"at": now, "head": head, "ci": bool(offer.get("ci")), "mr": None, "deploy": ""}
    if "mr" in then:
        if run.get("mr") or not (offer.get("mr") or {}).get("draft") or offer["mr"].get("refused"):
            raise LineError("the merge request cannot be agreed to here")
        shown = offer["mr"]["draft"]   # all of what the card showed, not only what was changed on it: the target may be set anew meanwhile
        # a description the human emptied stays empty; a merge request without a title or a target is none
        out["mr"] = {k: values[k] if isinstance(values.get(k), str) and (values[k].strip() or k == "description") else str(shown.get(k) or "")
                     for k in ("title", "target", "description")}
    if "deploy" in then:
        to = offer.get("deploy") or {}
        if not to.get("to") or to.get("refused") or not (run.get("mr") or out["mr"] is not None):
            raise LineError("the merge into the test branch cannot be agreed to here")
        out["deploy"] = to["to"]
    return out


def _ci_result(run: dict) -> dict:
    return next((s.get("result") or {} for s in reversed(run.get("steps") or []) if s.get("node") == "ci"), {})


def _not_green(agreed: dict, ci: dict) -> str:
    """"" = green, or a repository that has no pipeline, as its card said."""
    if ci.get("status") == "success" or not agreed.get("ci") and not ci.get("status") and ci.get("skipped") == NO_PIPELINE:
        return ""
    return "the pipeline is not green: %s" % (ci.get("status") or ci.get("skipped") or "no result")


def agreed_lost(run: dict, gate: dict) -> str:
    """Why the agreement cannot hold at this gate whatever the forge says now ("" = it still may): nothing is waited for then."""
    ctx = gate.get("ctx") or {}
    if ctx.get("ok") is False or ctx.get("trouble") or ctx.get("stale") or ctx.get("answered"):
        return "the step before it did not finish: %s" % (ctx.get("error") or "see below")
    if any(not p.get("decided") for p in run.get("proposals") or []):
        return "there is news about the line you have not decided about"
    return _not_green(run.get("agreed") or {}, _ci_result(run))


def agreed_why(run: dict, gate: dict, head: str, ci_now: dict | None = None) -> str | None:
    """None: nothing was agreed for this gate. "" : it stands on what the human agreed to. Else why it asks after all.
    ci_now: the commit's pipeline as the forge has it at this moment, in the shape of the step's result."""
    a, g, ev = run.get("agreed"), gate.get("gate"), gate.get("evidence") or {}
    if not isinstance(a, dict) or g not in ("G7", "G8") or (a.get("mr") is None if g == "G7" else not a.get("deploy")):
        return None
    if (why := agreed_lost(run, gate)):
        return why
    if not head or head != a.get("head") or run.get("pushed_head") != a["head"]:
        return "the branch is not at the commit you agreed to (%s) any more" % str(a.get("head"))[:10]
    if ci_now is not None and (why := ci_lost(run, ci_now)):
        return why
    if any(set(r.get("chips") or []) & {"REFUSED", "ERROR", "NOT COMMITTED"} for b in ev.get("boxes") or [] for r in b.get("rows") or []) \
            or any(b.get("state") in ("unavailable", "error") for b in ev.get("boxes") or []):
        return "something here needs a look"
    if g == "G8":
        pin = ev.get("deploy") or {}
        if pin.get("to") != a["deploy"] or run.get("deploy_to") != a["deploy"]:
            return "the test branch is another one than you agreed to (%s)" % a["deploy"]
        if pin.get("head") != a["head"]:
            return "the server has another commit of the branch than you agreed to"
    return ""


def ci_lost(run: dict, now: dict) -> str:
    """Why the pipeline as it is at this moment ends the agreement: it may have run again, failed late, or be gone from the
    list although it was seen."""
    a = run.get("agreed") or {}
    return _not_green(dict(a, ci=a.get("ci") or bool(_ci_result(run).get("status"))), now)


def passing(run: dict) -> bool:
    """The open gate was agreed to at the push and the host still looks whether that holds: it does not ask (yet)."""
    gate = next((g for g in reversed(run.get("gates") or []) if not g.get("decided")), None)
    return run.get("status") == "gate" and gate is not None and gate.get("evidence") is None \
        and (run.get("agreed") or {}).get({"G7": "mr", "G8": "deploy"}.get(gate["gate"], "")) not in (None, "") \
        and not agreed_lost(run, gate)


def can_finish(run: dict, gate: dict | None) -> bool:
    """May the line be done here, without the rest of its path: nothing was changed (G1, or G2 when the part has no
    commit), or everything is on the forge and only the test branch is asked about (G8)."""
    if run.get("status") != "gate" or not gate:
        return False
    g, ctx = gate.get("gate"), gate.get("ctx") or {}
    return g in ("G1", "G8") or g == "G2" and bool(ctx.get("unchanged"))


def strip(run: dict) -> list[dict]:
    """The line's progress for a strip: the straight path with each node's state -
    done | skipped | failed | now | todo - and the fix loop's round when one runs."""
    done: dict[str, str] = {}
    since = run.get("part_at") or 0   # an earlier part's steps say nothing about this one
    for s in run.get("steps") or []:
        if (s.get("started") or 0) < since:
            continue
        res = s.get("result") or {}
        done[s.get("node")] = "skipped" if res.get("left_out") else "done" if res.get("ok", True) else "failed"
    for g in run.get("gates") or []:
        if g.get("decided") and (g.get("opened") or 0) >= since:
            done[g["gate"]] = "skipped" if g.get("skipped") else "done"
    at, out = run.get("at"), []
    closed = run.get("status") in ("done",)
    way = path(run.get("deploy_to") or "")
    for node in way:
        kind, label = NODES[node]
        # finished before its end (nothing to change, not merged into the test branch): what never ran is not done
        state = ("done" if node in done else "skipped") if closed else "now" if node == at else done.get(node, "todo")
        out.append({"node": node, "kind": kind, "label": label, "state": state})
    if at not in way and not closed:   # a fix round or a trouble gate: said next to the path, not hidden
        kind, label = NODES.get(at) or ("gate", EXTRA_GATES.get(at, at))
        out.append({"node": at, "kind": kind, "label": label, "state": "now", "extra": True})
    return out


def rail(run: dict) -> list[dict]:
    """The line as it really went, top to bottom, then what is left of the straight path:
    [{node, kind: agent|fixed|gate, label, state: done|bad|skipped|now|todo, ...}].
    A finished step carries secs, agent, how and its result's short facts; a gate its decision and the time
    it waited; the rows of a fix round carry loop (fix | ci) and round, so the view can box them."""
    rows: list[tuple[float, int, dict]] = []
    for was in run.get("history") or []:   # where a later part begins
        rows.append((was.get("next") or 0, -1, {"node": "part", "kind": "part", "label": "Part %d" % ((was.get("part") or 1) + 1),
                                               "state": "done", "since": was.get("next")}))
    for s in run.get("steps") or []:
        node = s.get("node")
        if node not in NODES:
            continue
        res = s.get("result") or {}
        row = {"node": node, "kind": NODES[node][0], "label": NODES[node][1], "state": "skipped" if res.get("left_out") else "done" if res.get("ok", True) else "bad",
               "secs": round(max(0.0, (s.get("ended") or 0) - (s.get("started") or 0))), "agent": s.get("agent") or "",
               "how": s.get("how") or "", "session": s.get("session")}
        if s.get("model"):
            row["model"] = s["model"]
        if s.get("tokens"):
            row["tokens"] = s["tokens"]
        if res.get("left_out"):
            row["why"] = "nobody did it"
        for k in ("exit", "status", "findings", "skipped", "host_verified"):
            if res.get(k) is not None:
                row[k] = res[k]
        rows.append((s.get("started") or 0, 0, row))
    for g in run.get("gates") or []:
        node = g.get("gate")
        label = GATES.get(node) or EXTRA_GATES.get(node)
        if not label:
            continue
        row = {"node": node, "kind": "gate", "label": label, "id": g.get("id")}
        if g.get("skipped"):
            row.update(state="skipped", why=str(g["skipped"]))
        elif g.get("decided"):
            row.update(state="bad" if g.get("decision") == "stop" else "done", decision=g.get("decision") or "",
                       secs=round(max(0.0, g["decided"] - g.get("opened", g["decided"]))), **({"by": g["by"]} if g.get("by") else {}))
        else:
            row.update(state="now", since=g.get("opened"))
        rows.append((g.get("opened") or 0, 1, row))
    out = [r for _, _, r in sorted(rows, key=lambda x: (x[0], x[1]))]
    step = run.get("step") or {}
    at = run.get("at")
    if run.get("status") in ("active", "queued", "stalled", "paused") and at in NODES and NODES[at][0] != "end":
        out.append({"node": at, "kind": NODES[at][0], "label": NODES[at][1], "since": step.get("started"),
                    "state": "bad" if run.get("status") == "stalled" else "now", "agent": step.get("agent") or "",
                    "session": step.get("session"), "waits": run.get("status") if run.get("status") != "active" else "you" if (run.get("step") or {}).get("blocked") else ""})
    # the fix rounds: fix, then the build and its gate, boxed with their number
    loops, kind, n, prev = {"fix": 0, "ci": 0}, "", 0, ""
    for r in out:
        if r["node"] == "part":
            loops, kind, prev = {"fix": 0, "ci": 0}, "", ""
        elif r["node"] == "fix":
            kind = "ci" if prev == "G6" else "fix"
            loops[kind] += 1
            n = loops[kind]
        elif r["node"] not in ("verify", "G3"):
            kind = ""
        if kind:
            r["loop"], r["round"] = kind, n
        if r["kind"] == "gate" or r["node"] == "fix":
            prev = r["node"]
    todo = lambda nodes: [{"node": x, "kind": NODES[x][0], "label": NODES[x][1], "state": "todo"} for x in nodes]   # noqa: E731
    way = path(run.get("deploy_to") or "")
    if run.get("status") == "shadow":
        return todo(way)
    if run.get("status") in ("done", "stopped"):
        return out
    after = lambda x: list(way[way.index(x):])   # noqa: E731
    if at == "fix":
        out += todo(["verify", "G3"] + after("G5" if run.get("loop") == "ci" else "review"))
    elif at == "G6":
        out += todo(after("mr_draft"))
    elif run.get("loop") == "ci" and at in ("verify", "G3"):
        out += todo((["G3"] if at == "verify" else []) + after("G5"))
    elif at in ("review", "G4") and past_review(run) != "G5":
        out += todo((["G4"] if at == "review" else []) + ([x for x in DEPLOY_PATH] if run.get("deploy_to") else []))
    elif at in way:
        out += todo(after(at)[1:])
    return out


def plan(settings: dict) -> list[dict]:
    """The straight path as the project's settings would run it: [{node, kind, label, gate: shown|skipped|mandatory}]."""
    out = []
    for node in path(settings.get("deploy") or ""):
        kind, label = NODES[node]
        row = {"node": node, "kind": kind, "label": label}
        if kind == "gate":
            best = {"ok": True, "host_verified": True, "findings": 0, "round": 0}   # the case where nothing goes wrong
            row["gate"] = "mandatory" if node in MANDATORY_GATES else "skipped" if gate_skipped(node, settings, best) else "shown"
        out.append(row)
    return out


def plan_text(settings: dict) -> str:
    rows = []
    for r in plan(settings):
        if r["kind"] == "gate":
            rows.append("  %s %s - %s" % (r["node"], r["label"], {"mandatory": "always asks", "shown": "asks",
                                                                 "skipped": "passed at this level when nothing is wrong"}[r["gate"]]))
        else:
            rows.append("%s (%s)" % (r["label"], r["kind"]))
    return "\n".join(rows)


# ------------------------------------------------------------------ storage
def run_file(rid: str) -> str:
    if not ID_RX.match(rid or ""):
        raise KeyError("no such line")
    return os.path.join(RUNS_DIR, rid + ".json")


def save_run(run: dict) -> None:
    os.makedirs(RUNS_DIR, mode=0o700, exist_ok=True)
    os.chmod(DIR, 0o700)
    common.write_json(run_file(run["id"]), run)


def load_run(rid: str) -> dict:
    try:
        run = common.read_json(run_file(rid), None)
    except (OSError, ValueError):
        run = None
    if not isinstance(run, dict) or run.get("id") != rid:
        raise KeyError("no such line")
    return run


_CACHE: dict[str, tuple[tuple, dict]] = {}   # path -> ((mtime_ns, size), run): a poll never parses an unchanged file
_CACHE_LOCK = threading.Lock()


def load_runs() -> list[dict]:
    """Every stored line, oldest first. READ-ONLY records (shared with the cache): a change goes through
    load_run + save_run. Takes no lock a caller could hold, so the session limit check may ask it."""
    try:
        names = sorted(os.listdir(RUNS_DIR))
    except OSError:
        return []
    out, seen = [], set()
    for n in names:
        if not (n.endswith(".json") and ID_RX.match(n[:-5])):
            continue
        path = os.path.join(RUNS_DIR, n)
        try:
            st = os.stat(path)
        except OSError:
            continue
        key = (st.st_mtime_ns, st.st_size)
        seen.add(path)
        with _CACHE_LOCK:
            hit = _CACHE.get(path)
        if hit is None or hit[0] != key:
            try:
                hit = (key, load_run(n[:-5]))
            except KeyError:
                continue
            with _CACHE_LOCK:
                _CACHE[path] = hit
        out.append(hit[1])
    with _CACHE_LOCK:
        for path in [p for p in _CACHE if p not in seen and os.path.dirname(p) == RUNS_DIR]:
            del _CACHE[path]
    return sorted(out, key=lambda r: r.get("created") or 0)


def suggest_verify(top: str) -> str:
    """The test command the files in the project's root point at ("" = none). A proposal for the settings, never run by itself."""
    def read(name: str) -> str:
        p = os.path.join(top, name)
        try:
            if os.path.islink(p) or not os.path.isfile(p) or os.path.getsize(p) > 400_000:
                return ""
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""
    try:
        scripts = json.loads(read("package.json") or "{}").get("scripts") or {}
        test = scripts.get("test") if isinstance(scripts, dict) else ""
    except (ValueError, AttributeError):
        test = ""
    if isinstance(test, str) and test.strip() and "no test specified" not in test:
        return "pnpm test" if read("pnpm-lock.yaml") else "yarn test" if read("yarn.lock") else "npm test"
    if read("pom.xml"):
        return "./mvnw test" if read("mvnw") else "mvn test"
    if read("build.gradle") or read("build.gradle.kts"):
        return "./gradlew test" if read("gradlew") else "gradle test"
    if re.search(r"^test\s*:", read("Makefile"), re.M):
        return "make test"
    return "python3 -m pytest" if read("pytest.ini") or "[tool.pytest" in read("pyproject.toml") else ""


def facts(run: dict) -> dict:
    """What came out of the line, for the head of its view and for the lead: only what the line recorded."""
    steps = [s for s in run.get("steps") or [] if (s.get("started") or 0) >= (run.get("part_at") or 0)]   # of this part
    last = {s.get("node"): s.get("result") or {} for s in steps}
    issue, mr, on = (run.get("source") or {}).get("issue") or {}, run.get("mr") or {}, run.get("deployed") or {}
    out: dict = {"branch": run.get("branch") or "", "test_url": project_settings(config(), run["project"]).get("test_url") or ""}
    if issue.get("iid"):
        out["issue"] = {"iid": issue["iid"], "web_url": issue.get("web_url") or ""}
    if mr.get("iid"):
        out["merge_request"] = {k: mr.get(k) for k in ("iid", "web_url", "title") if mr.get(k)}
    if "verify" in last:
        v = last["verify"]
        out["build"] = {"ok": bool(v.get("ok")), "exit": v.get("exit"), "by": "host" if v.get("host_verified") else "agent"}
        if v.get("seconds") is not None:
            out["build"]["seconds"] = v["seconds"]
        if v.get("skipped"):
            out["build"]["skipped"] = str(v["skipped"])[:200]
    if "ci" in last:
        c = last["ci"]
        out["pipeline"] = {"ok": bool(c.get("ok")), "status": str(c.get("status") or "")[:40], "skipped": str(c.get("skipped") or "")[:200]}
    if on.get("to"):
        out["test"] = {"branch": on["to"], "at": on.get("at"), "current": on.get("sha") == run.get("pushed_head")}
    if tried(run):
        out["user_tried_it"] = {"at": tried(run)["at"], "says": tried(run)["text"] or "it works"}
    return out


def public(run: dict) -> dict:
    """A line as the GUI gets it: the stored record without the task text (the brief file holds it)."""
    out = {k: run.get(k) for k in ("id", "project", "title", "status", "at", "created", "updated", "rounds", "loop",
                                   "steps", "gates", "timeline", "sessions", "branch", "worktree", "returns",
                                   "wait", "stalled", "mr", "mr_draft", "paused_from", "event", "start", "deploy_to", "closed", "howto", "agreed")}
    out["part"] = part(run)
    s = run_settings(config(), run)
    out["setup"] = {"agent": s["agent"] or "claude", "review_agent": s["review_agent"], "opts": s["opts"], "target": s["target"], "deploy": s["deploy"],
                    "runtime": s["runtime"] or os.environ.get("PIPER_DEFAULT_RUNTIME", "hole"), "own": sorted(run.get("setup") or {})}
    out["history"] = [{k: h.get(k) for k in ("part", "status", "branch", "mr", "ended", "next", "deployed")} for h in run.get("history") or []]
    import lineevents   # noqa: PLC0415 - it imports this module
    out["proposals"] = [dict({k: p.get(k) for k in ("id", "kind", "title", "text", "url", "opened", "decided", "decision")},
                             can=not p.get("decided") and lineevents.takes(run, p))
                        for p in (run.get("proposals") or [])[-50:]]
    out["facts"] = facts(run)
    if run.get("status") == "done":
        out["ended"] = ended(run)
        out["tried"] = tried(run)
    out["strip"] = strip(run)
    out["rail"] = rail(run)
    out["current"] = run.get("step")
    out["can_skip"] = run.get("status") in ("active", "queued", "stalled") and run.get("at") in STEP_SKIPS
    out["can_again"] = run.get("status") == "stalled" or run.get("status") == "active" and (run.get("step") or {}).get("kind") == "agent"
    if run.get("deployed"):   # current: nothing was pushed since
        out["deployed"] = dict(run["deployed"], current=run["deployed"].get("sha") == run.get("pushed_head"))
    src = run.get("source") or {}
    out["source"] = {k: src.get(k) for k in ("kind", "issue") if src.get(k) is not None}
    kind, label = NODES.get(run.get("at") or "", ("", ""))
    out["step"] = {"node": run.get("at"), "kind": kind, "label": label}
    gate = next((g for g in reversed(run.get("gates") or []) if not g.get("decided")), None)
    out["waiting"] = "" if passing(run) else "you" if run.get("status") in ("gate", "stalled", "paused") or (run.get("step") or {}).get("blocked") else \
        "a free slot" if run.get("status") == "queued" else "the agent" if kind == "agent" and run.get("status") == "active" else ""
    out["gate"] = dict(gate, can_finish=can_finish(run, gate), **({"passing": True} if passing(run) else {})) if gate else None
    return out


class Lines:
    """Manager mixin (sessions.Manager)."""

    _lines_lock = threading.RLock()

    # ------------------------------------------------------------ reading
    def lines_summary(self) -> dict | None:
        """/api/state `lines`: None while nothing of Lines exists (module off, or no enrolled project)."""
        if not active():
            return None
        runs = load_runs()
        self._lines_wake()   # after a restart: the first poll (or the daemon's start) picks the open lines up
        import lineconductor   # noqa: PLC0415 - it imports this module
        cfg = config()
        return {"projects": cfg["projects"], "open": sum(1 for r in runs if r.get("status") in OPEN),
                "waiting": sum(1 for r in runs if r.get("status") in ("gate", "stalled") and not passing(r) or r.get("status") == "active" and (r.get("step") or {}).get("blocked")
                               or any(not p.get("decided") for p in r.get("proposals") or []))
                + len(lineconductor.open_proposals()),
                "shadow": cfg["shadow"], "asks": self.line_asks(), "items": [self._line_task(r) for r in runs if r.get("status") in OPEN]}

    def _line_task(self, r: dict) -> dict:
        """An open line as one row of the session queue and of its lead, with the sessions that stand under it."""
        step = r.get("step") or {}
        asks = r.get("status") == "active" and bool(step.get("blocked"))
        sid = step.get("session") or (r.get("sessions") or {}).get("writer") or ""
        s = self.sessions.get(sid)
        src = (r.get("source") or {}).get("issue") or {}
        every = list(dict.fromkeys([*((r.get("sessions") or {}).get("all") or []), *([sid] if sid else [])]))
        labels: dict = {}
        for x in [*(r.get("steps") or []), step]:
            if x.get("session"):
                labels.setdefault(x["session"], NODES.get(x.get("node"), ("", ""))[1])
        return {"kind": "line", "id": r["id"], "project": r["project"], "title": r["title"], "state": "asks" if asks else r["status"],
                "session": sid if s is not None and not s.hidden else "", "since": r.get("updated") or r.get("created"), "at": r["at"],
                "step": NODES.get(r["at"], ("", EXTRA_GATES.get(r["at"], r["at"])))[1], "issue": src.get("iid"),
                "compactions": s.compactions if s is not None else None, "fix": (r.get("rounds") or {}).get("fix") or 0,
                "sessions": every, "labels": labels}

    def line_close(self, rid: str, on: bool) -> dict:
        """POST /api/lines/<id>/close {on}: a finished line leaves the list, or comes back to it. Only the mark changes: the
        record, the worktree and the sessions stay, and a line that goes on is in the list again (_line_update)."""
        with self._lines_lock:
            run = load_run(rid)
            if run.get("status") not in ("done", "stopped"):
                raise LineError("the line is %s: only a finished one can be closed" % run.get("status"))
            if on and any(not p.get("decided") for p in run.get("proposals") or []):
                raise LineError("the line has a proposal that waits for you: decide it first")
            if on:
                run["closed"] = time.time()
            else:
                run.pop("closed", None)
            save_run(run)
        audit({"event": "line-close", "line": rid, "on": bool(on)})
        self.bump()
        return public(run)

    def line_tried(self, rid: str, text: str) -> dict:
        """POST /api/lines/<id>/tried {text}: the user tried the finished line by hand and it works. The project's lead then
        writes the comment for the issue; nothing is sent - the user reads, changes and sends it (inbox_comment)."""
        import lead   # noqa: PLC0415 - it imports this module
        text = scrub(common.no_bidi(str(text or ""))).strip()[:2000]
        now = time.time()
        with self._lines_lock:
            run = load_run(rid)
            if run.get("status") != "done":
                raise LineError("the line is %s: you try a finished one" % run.get("status"))
            run["tried"] = {"at": now, "text": text}
            note(run, "tried", "You tried it by hand: %s" % (text or "it works"), now)
            save_run(run)
        audit({"event": "line-tried", "line": rid})
        asked = bool((run.get("source") or {}).get("issue")) and self.lead_message(run)
        self.bump()
        return dict(public(run), asked=asked)

    def lines_list(self, project: str = "") -> dict:
        """GET /api/lines: every line (of one project), newest first, with the enrolled projects' settings."""
        import lead            # noqa: PLC0415 - it imports this module
        import lineconductor   # noqa: PLC0415 - it imports this module
        cfg, notes, chats, drafts, hows = config(), lead.line_notes(), lead.line_chats(), lead.line_messages(), lead.line_hows()
        with self._lines_lock:
            runs = [dict(public(r), lead_note=notes.get(r["id"]), lead_chat=chats.get(r["id"], []), lead_howto=hows.get(r["id"])) for r in load_runs() if not project or r.get("project") == project]
        for r in runs:
            issue = r["source"].get("issue") or {}
            if r.get("status") == "done" and issue.get("iid"):   # a comment written before this part ended says nothing about it
                m, at = drafts.get(r["id"]), self._ib_sent_at(issue_key(issue))
                r["message"] = m if m and r["tried"] and m["at"] >= r["tried"]["at"] else None
                r["commented"] = at if at >= r["ended"] else 0
        return {"lines": runs[::-1],
                "conductor": [lineconductor.public(p) for p in lineconductor.open_proposals()
                              if not project or p.get("project") == project],
                "projects": [dict(project_settings(cfg, k), key=k, shadow_effective=is_shadow(cfg, k), verify_hint=self._line_verify_hint(cfg, k),
                                  plan=plan(project_settings(cfg, k))) for k in cfg["projects"]],
                "shadow": cfg["shadow"], "gates": dict(GATES, **EXTRA_GATES), "mandatory": list(MANDATORY_GATES),
                "skippable": list(SKIPPABLE_GATES), "levels": list(LEVELS)}

    def _line_verify_hint(self, cfg: dict, key: str) -> str:
        if project_settings(cfg, key).get("verify"):
            return ""
        try:
            return suggest_verify(self.gui_project(key)["path"])
        except (KeyError, ValueError, TypeError):
            return ""

    def line_get(self, rid: str) -> dict:
        with self._lines_lock:
            return public(load_run(rid))

    # ------------------------------------------------------------ per-project settings (the GUI token only)
    def line_project_set(self, project: str, values: dict) -> dict:
        """POST /api/lines/project: one enrolled project's level, gates and agents. The human's only - this is
        never a settings field a session can propose, and the file is outside every project and sandbox."""
        if project not in enrolled():
            raise LineError("project %s is not enrolled in Lines (Settings > Lines)" % project)
        new = check_project(values)
        import quietwindow   # noqa: PLC0415 - the lock every config writer shares
        with quietwindow.CONFIG_LOCK, self._lines_lock:
            try:
                raw = common.read_json(CONFIG_FILE, {})
            except (OSError, ValueError):
                raw = {}
            raw = raw if isinstance(raw, dict) else {}
            per = raw.get("project") if isinstance(raw.get("project"), dict) else {}
            old = normalise_project(per.get(project))
            per[project] = new
            raw["project"] = per
            os.makedirs(DIR, mode=0o700, exist_ok=True)
            common.write_json(CONFIG_FILE, raw)
        changed = sorted(k for k in new if new[k] != old[k])
        audit({"event": "line-project-change", "project": project, "changed": changed,
               "level": new["level"], "disabled_gates": new["disabled_gates"]})
        self.bump()
        return dict(new, key=project)

    def lines_settings_changed(self) -> None:
        """Settings > Lines was saved. The worker is asked whether it has something to watch now (`events`
        switched on with a finished line: nobody may be looking at the GUI to wake it)."""
        self._lines_prune_projects()
        self.lines_conductor_settings()   # lineconductor.py: since when it listens
        self._lines_wake()

    def _lines_prune_projects(self) -> None:
        """A project taken off the list loses its level and gates, so enrolling it
        again starts at the default (L1, every gate) and not at what it once had."""
        import quietwindow   # noqa: PLC0415
        with quietwindow.CONFIG_LOCK, self._lines_lock:
            try:
                raw = common.read_json(CONFIG_FILE, None)
            except (OSError, ValueError):
                return
            if not isinstance(raw, dict) or not isinstance(raw.get("project"), dict):
                return
            keep = raw.get("projects") if isinstance(raw.get("projects"), list) else []
            gone = sorted(k for k in raw["project"] if k not in keep)
            if not gone:
                return
            for k in gone:
                del raw["project"][k]
            common.write_json(CONFIG_FILE, raw)
        for k in gone:
            audit({"event": "line-project-change", "project": k, "changed": ["removed"], "level": DEFAULT_LEVEL,
                   "disabled_gates": []})
        self.bump()

    # ------------------------------------------------------------ starting a line
    def line_start(self, project: str, text: str = "", issue: dict | None = None, title: str = "", branch: str = "",
                   setup: dict | None = None) -> dict:
        """POST /api/lines: a new line for a task of an enrolled project. In shadow it only records its plan.
        text: the task, or with an issue what the human adds to it.
        branch: one the issue already has (linelap.line_branches) - the line goes on there.
        setup: SETUP_KEYS of this line - the GUI's dialog only, for all its sessions."""
        if not features.on(MODULE):
            raise LineError("Lines are switched off (Settings > Features)")
        cfg = config()
        if project not in cfg["projects"]:
            raise LineError("project %s is not enrolled in Lines (Settings > Lines)" % project)
        text = text if isinstance(text, str) else ""
        if len(text) > MAX_TEXT:
            raise LineError("the task is longer than %d characters" % MAX_TEXT)
        source: dict
        if issue is not None:
            if not isinstance(issue, dict) or not isinstance(issue.get("iid"), int) or isinstance(issue.get("iid"), bool):
                raise LineError("issue must be {gl, type, iid}")
            source = {"kind": "issue", "issue": {"gl": str(issue.get("gl") or "")[:300], "iid": issue["iid"],
                                                 "type": "mr" if issue.get("type") == "mr" else "issue",
                                                 "web_url": str(issue.get("web_url") or "")[:500]}}
            if issue.get("key"):   # an inbox item: what the host read from the forge, not what the caller says
                source["issue"], title = self._line_inbox_issue(project, issue["key"])
            else:   # the dialog's list or a pasted address
                source["issue"], title = self._line_picked_issue(project, source["issue"])
            if text.strip():
                source["text"] = text.strip()
        elif text.strip():
            source = {"kind": "text", "text": text.strip()}
            title = title or text.strip().splitlines()[0]
        else:
            raise LineError("give a task: a text or an issue")
        title = " ".join(common.no_bidi(scrub(str(title))).split())[:200]
        now = time.time()
        shadow = is_shadow(cfg, project)
        settings = project_settings(cfg, project)
        run = new_run(project, title, source, shadow=shadow, now=now)
        if setup:
            run["setup"] = self._line_setup(setup)
            settings = run_settings(cfg, run)
        if not shadow:
            self._line_can_start(settings)
            self._line_target_check(run)   # linelap.py
        if settings["deploy"]:
            run["deploy_to"] = settings["deploy"]
        if branch:
            if source["kind"] != "issue" or branch not in {b["name"] for b in self.line_branches(project, source["issue"]["iid"])["branches"]}:
                raise LineError("%s is not a branch of this issue" % branch[:100])
            if not shadow:
                run["branch"], run["adopted"], run["reopen"] = branch, True, {"kind": "adopt", "at": now, "text": ""}
        if shadow:
            note(run, "shadow", "Shadow: this line would run these steps and start nothing now.\n" + plan_text(settings), now)
        else:
            note(run, "created", "Line created at level %s" % settings["level"], now)
        with self._lines_lock:
            have = None if shadow else open_line(source.get("issue"), project)
            if have is not None:
                raise LineError("this issue already has an open line (%s)" % have["title"])
            save_run(run)
        audit({"event": "line-create", "line": run["id"], "project": project, "source": source["kind"],
               "shadow": shadow, "level": settings["level"]})
        self._line_feed(run, "Line%s: %s" % (" (shadow)" if shadow else "", title), run["timeline"][-1]["text"])
        self.bump()
        self._lines_wake()
        return public(run)

    @staticmethod
    def _line_setup(raw: dict) -> dict:
        """What the human chose for this one line, checked as the project's own settings are."""
        if not isinstance(raw, dict) or set(raw) - set(SETUP_KEYS):
            raise LineError("unknown setting of a line")
        checked = check_project(dict(raw))
        return {k: checked[k] for k in raw}

    def line_setup_set(self, rid: str, raw: dict) -> dict:
        """POST /api/lines/<id>/setup: who writes and reviews this line and where its sessions run, from the next
        step on. Not while a step works. Another agent or sandbox needs a new writer session; the handoff files
        carry the work, the old session stays. The target branch only until the line has its worktree, which starts
        from it; empty: the project's again."""
        new = self._line_setup(raw)

        def with_new(run):
            own = dict(run.get("setup") or {}, **new)
            if not own.get("target"):
                own.pop("target", None)
            return dict(run, setup=own)

        def fixed(run):
            if "target" in new and run.get("worktree"):
                raise LineError("the line already works from its target branch; its merge request's target can be changed at G7")
        then = with_new(load_run(rid))
        fixed(then)
        self._line_can_start(run_settings(config(), then))
        if "target" in new:
            self._line_target_check(then)

        def fn(run):
            if run.get("status") == "active":
                raise LineError("a step is running: change it when the step ends")
            fixed(run)
            was = run_settings(config(), run)
            run["setup"] = with_new(run)["setup"]
            now = run_settings(config(), run)
            if "target" in new:
                run.pop("deploy_to", None)
                if now["deploy"]:
                    run["deploy_to"] = now["deploy"]
            dflt = {"agent": "claude", "runtime": os.environ.get("PIPER_DEFAULT_RUNTIME", "hole")}
            if any((was[k] or dflt.get(k)) != (now[k] or dflt.get(k)) for k in ("agent", "runtime", "opts")):
                run["fresh_writer"] = True   # the old one stays on record until then: the push goes through it
            note(run, "setup", "You changed how the line works: %s, %s%s%s" % (
                (now["agent"] or "claude").capitalize(), (now["runtime"] or "the default sandbox").capitalize(),
                " with " + ", ".join(now["opts"]) if now["opts"] else "",
                ", from %s" % (now["target"] or "the default branch") if now["target"] != was["target"] else ""), time.time())
        run = self._line_update(rid, fn)
        if run is None:
            raise KeyError(rid)
        audit({"event": "line-setup", "line": rid, "project": run["project"], "changed": sorted(new)})
        return public(run)

    def _line_can_start(self, settings: dict) -> None:
        """What would only stall the first step, said at the start instead."""
        avail = features.session_agents()
        for k in ("agent", "review_agent"):
            a = settings.get(k) or ("claude" if k == "agent" else "")
            if a == "codex" and not features.on("codex"):
                raise LineError("Codex is switched off (Settings > Features)")
            if a and avail is not None and not avail.get(a):
                raise LineError("%s is not installed on this computer" % a.capitalize())
        runtime = settings.get("runtime") or os.environ.get("PIPER_DEFAULT_RUNTIME", "hole")
        if runtime == "direct" and getattr(self, "policy", {}).get("security_strict"):
            raise LineError("Strict security blocks Direct: choose Hole (Settings > Security)")

    def _line_picked_issue(self, project: str, ref: dict) -> tuple[dict, str]:
        """An issue chosen in the dialog, read on the host from a forge project this checkout is mapped to: its
        title and address come from there, not from the caller. The key is the one the inbox gives the same issue."""
        if ref["type"] != "issue" or ref["iid"] < 1:
            raise LineError("choose an issue")
        try:
            got = self.issue_head(project, ref["iid"], ref["gl"])
        except Exception as e:  # noqa: BLE001 - a forge refusal, no login, an unmapped project: the reason is the answer
            raise LineError("issue #%d could not be read: %s" % (ref["iid"], str(e)[:300])) from None
        gl = got["gl"]
        out = {"key": "%s#issue#%d" % (gl, ref["iid"]), "gl": gl, "type": "issue", "iid": ref["iid"], "web_url": str(got.get("web_url") or "")[:500]}
        if gl.startswith("gh:"):
            out["forge"] = "github"
        return out, str(got.get("title") or "") or "#%d" % ref["iid"]

    def _line_inbox_issue(self, project: str, key) -> tuple[dict, str]:
        """The issue of an inbox item for a line of `project`: read on the host, and only where the project's
        sessions may read that forge project - the line's sessions are then bound to it like an inbox session."""
        import inbox      # noqa: PLC0415 - optional forges; sessions imports both modules
        import projects   # noqa: PLC0415
        if not isinstance(key, str) or not hasattr(self, "_ib_item"):
            raise LineError("issue.key must name an inbox item")
        try:
            it = self._ib_item(key)
        except (KeyError, ValueError) as e:
            raise LineError(str(e).strip("'\"")) from None
        p = projects.find(project, self._ib_pp())
        if p is None:
            raise LineError("unknown project %s" % project)
        if inbox.is_gh(it["gl"]):
            ok = inbox.gh_entry(it["gl"]) in {r.lower() for r in self._gh_projects(p)}
        else:
            ok = it["gl"] in self._gl_projects(p)
        if not ok:
            raise LineError("project %s is not mapped to %s: when that is where its issues are kept, add it to the "
                            "project's issue projects (Settings > Projects)" % (project, it["gl"]))
        ref = inbox.session_issue(it)
        return {k: ref[k] for k in ("key", "gl", "type", "iid", "web_url", "forge") if k in ref}, ref["title"]

    def _line_feed(self, run: dict, title: str, body: str) -> None:
        """A copy into the Feed while the Feed is on (module `agent`); the line's own timeline is the record."""
        feed_note = getattr(self, "feed_note", None)
        if feed_note is not None:
            feed_note("line:%s:%d" % (run["id"], len(run["timeline"])), title, body,
                      {"type": "line", "key": run["id"], "label": run["project"], "project": run["project"]})

    def _lines_wake(self) -> None:
        """Start the line worker once something of Lines exists (never while the module is off). F1 fills it."""
