"""Feature modules: which optional parts of Piper a user sees.

$PIPER_HOME/features.json = {"base": "basic"|"all", "onboarded": bool, "modules": {id: bool}, "seen": [notice]}.
A module that is off is gone, not empty: the GUI hides its icon, tab, panel section, palette
commands, shortcuts and Settings section, and its background work stops (the inbox poll, the
Mattermost thread, the morning check, the Feed). Data and configuration stay; turning it back
on loses nothing.

The core is never a module: sessions, the terminal, the Overview queue, approvals, Changes,
Files, Conversation/History and everything of the isolation (guard, preflight, attestation,
watcher). A module only hides, with one exception: `host` (W2's host shells, no sandbox) is the
one module that gives you more than a sandbox - it is in no preset, its switch carries the
security warning (settings.py) and an agent can never propose it (settings.AGENT_DENY).

One switch per function: a module on = the function runs. The Feed follows
`agent`, the timesheet records under `timesheet`, the morning check runs under `prod` - their old
`enabled` keys are read once by the migration (MIGRATION) and ignored after it.

The file is created on first use: a new install (no sessions yet, no policy.json) starts
with the Basic preset and the setup card; an existing one gets every module on, so nothing an
existing user relies on disappears, and sees the setup card once too. A module missing in the
file (one added later) takes its value from `base`.
"""
from __future__ import annotations

import json
import os
import shutil
import threading

import common
import extensions
import quietwindow

# one-time screens after an update (`seen` in the file): finishing the setup card marks them all, a new
# user never needs the news of an update
NOTICES = ("security-2", "whats-new-1")
# the "What's new" screen (piperd._whats_new_notice): what arrived since 2026-10-13, only for a home that was in
# use before the first open-source release (WHATS_NEW_SINCE); a home created later already has all of it
WHATS_NEW = "whats-new-1"
WHATS_NEW_SINCE = "2026-10-23"

# id, label, what it hides / stops (shown in Settings and on the setup card)
# the grid's pane cap, the same number as GRID_MAX in web/src/gridlayout.ts (a node test keeps them equal)
GRID_MAX = 9

MODULES: list[tuple[str, str, str]] = [
    ("gitlab", "GitLab inbox", "Issues, MRs and comments assigned to you, the "
                               "GitLab automation; the inbox poll."),
    ("quiet", "Quiet window", "Time for heavy work while other sessions finish and wait. Release active windows before switching off."),
    ("stack_overview", "Stack overview", "All running stacks in one place, with Stop all. Needs Dev stacks."),
    ("workflow", "Session workflow", "Session progress: analysis, implementation, review, comment, commit and push."),
    ("github", "GitHub", "Issues and pull requests of your GitHub repositories in the same inbox, Actions in the CI "
                         "badge, and sessions reading them - through your own gh login."),
    ("agent", "Global agent & Feed", "The agent that plans work and starts sessions (⌘0), the Feed with its chat "
                                     "and the Recently list."),
    ("grid", "Grid", f"Up to {GRID_MAX} panes side by side - sessions, host shells, Files, databases "
     "(⌘G; ⌘\\ split, ⌘O Files, ⌘D Database)."),
    ("http", "HTTP requests", "The HTTP tab: .http files run on the host with ijhttp."),
    ("db", "Databases", "The Database view, a session's Database section and the list of Claude's database queries."),
    ("diag", "Diagnostics", "Maven / TypeScript / Java errors of a session's checkout, sent to Claude in one click."),
    ("prod", "Production check", "The morning check of production logs and the Production view."),
    ("timesheet", "Timesheet", "Your time by issue and day (the Time view)."),
    ("notes", "Notes", "Your own notes in one folder: a quick line into notes.md, snippets as files. Sessions only by card."),
    ("composer", "Composer", "A multi-line prompt box with templates (⌘E). Off: Reply and → Claude go to the terminal."),
    ("usage", "Usage & limits", "Tokens per day and project, and plan limits under the sessions (Codex when enabled)."),
    ("mattermost", "Mattermost", "Notifications into a Mattermost channel."),
    ("codex", "Codex", "OpenAI Codex as a second agent in the New session dialog."),
    ("host", "Host shells", "Login shells on your Mac in a project's folder (⌥F12), with no sandbox: everything typed "
                            "there runs as you. Only you open one, never a session."),
    ("host_run", "Agent host commands", "A session may ask to run one command in its host shell, beside it, with no "
                                        "sandbox - a red card for every command, and only after Piper's own tools (git, "
                                        "databases, HTTP) could not do it. Needs Host shells."),
    ("lines", "Lines", "One task from an issue to a merge request in fixed steps with gates. Only for projects in Settings › Lines."),
    ("lead", "Lead", "Watches the sessions and lines you put under it and recommends the next step. You decide."),
    ("tracks", "Tracks", "The questions your sessions have for you, kept in one place and answered there. In development."),
] + extensions.items("MODULES")   # an extension's modules
IDS = [m[0] for m in MODULES]
# Settings › Features in two groups (D10): what Piper itself does, and what talks to a service or your host
INTEGRATIONS = ["gitlab", "github", "mattermost", "codex", "prod", "host", "host_run"] + extensions.items("INTEGRATIONS")
CORE = [m for m in IDS if m not in INTEGRATIONS]
# never in a preset, not even "all": off until switched on by itself. host - the setup card's Everything must not
# open an unsandboxed shell (host_run: nor let a session ask for one); composer (9.44) - the terminal is the default way to type; stack_overview
# adds global controls separately from a provider's per-session Stack inspector; notes - your own folder,
# switched on by you, never by a preset or an update; lines - automation that starts sessions: your own
# switch and a project list, never a preset's or an agent's (settings.AGENT_DENY); lead - the same;
# tracks - gives sessions one more tool and instruction: your own switch as well.
NO_PRESET = {"host", "host_run", "composer", "stack_overview", "notes", "lines", "lead", "tracks"}

PRESETS: dict[str, list[str]] = {
    "basic": ["diag", "quiet"] + [m for p in extensions.each("PRESETS") for m in p.get("basic", [])],
    "dev": ["diag", "quiet", "gitlab", "grid", "http", "db"] + [m for p in extensions.each("PRESETS") for m in p.get("dev", [])],
    "all": [m for m in IDS if m not in NO_PRESET],
}
# what you gain, not what is hidden
PRESET_LABELS = [["basic", "Basic", "Just the work: sessions, files, changes. Plus the tools that need nothing from you."],
                 ["dev", "Developer", "The daily toolbox: your GitLab inbox, a grid of sessions side by side, .http requests "
                                      "and your databases."],
                 ["all", "Everything", f"All {len(IDS) - len(NO_PRESET)} modules, including the Global agent that plans work for you. Switch any "
                                       "off later."]]

FILE = os.path.join(common.PIPER_HOME, "features.json")
# features.json `v`: 2 = the D10 migration ran (one switch per function, the host module)
MIGRATION = 2
_LOCK = threading.Lock()
_CACHE: dict = {}


def _existing_install() -> bool:
    """A Piper home in use before modules existed: a session dir or a policy.json."""
    if os.path.isfile(common.POLICY_FILE):
        return True
    try:
        return any(not n.startswith(".") for n in os.listdir(common.SESSIONS_DIR))
    except OSError:
        return False


_SINCE: dict = {}


def home_since() -> str | None:
    """The day this Piper home was first used (YYYY-MM-DD): the `ts` of the first audit record (the log is
    append-only). None without a readable first record. Cached per log file (device, inode)."""
    try:
        st = os.stat(common.AUDIT_FILE)
    except OSError:
        return None
    key = (st.st_dev, st.st_ino)
    if key in _SINCE:
        return _SINCE[key]
    try:
        with open(common.AUDIT_FILE, encoding="utf-8", errors="replace") as f:
            first = json.loads(f.readline(65536))
    except (OSError, ValueError):
        return None   # not cached: a log being written is read again
    day = str(first.get("ts") or "")[:10] if isinstance(first, dict) else ""
    if len(day) != 10:
        return None
    _SINCE.clear()
    _SINCE[key] = day
    return day


def preset(name: str) -> dict:
    on = set(PRESETS[name])
    return {m: m in on for m in IDS}


def _cfg(path: str) -> dict:
    """A feature's own config.json read raw (not through its module: they import this one)."""
    try:
        d = common.read_json(path, {})
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _migrate(mods: dict) -> dict:
    """D10: the second switches become the module's. The timesheet recorded only with
    `enabled` true, the morning check stopped with `enabled` false - such a module goes off so nothing
    starts that did not run. The host shells were policy host_terminal. The Feed is not migrated: it
    follows the Global agent module from now on. Returns the changed ids -> new value."""
    out: dict = {}
    if mods.get("timesheet") and _cfg(os.path.join(common.PIPER_HOME, "timesheet", "config.json")).get("enabled") is not True:
        out["timesheet"] = False
    if mods.get("prod") and _cfg(os.path.join(common.PIPER_HOME, "obs", "config.json")).get("enabled") is False:
        out["prod"] = False
    host = _cfg(common.POLICY_FILE).get("host_terminal") is True
    if mods.get("host") is not host:
        out["host"] = host
    return out


def _normalise(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    base = raw.get("base") if raw.get("base") in PRESETS else "all"
    mods = raw.get("modules") if isinstance(raw.get("modules"), dict) else {}
    out = preset(base)
    if "quiet" not in mods:
        out["quiet"] = True
    if "workflow" not in mods:
        out["workflow"] = True   # existing installs keep the previously unconditional workflow
    out.update({k: v for k, v in mods.items() if k in out and isinstance(v, bool)})
    seen = raw.get("seen") if isinstance(raw.get("seen"), list) else []
    return {"base": base, "onboarded": raw.get("onboarded") is not False, "modules": out,
            "seen": [n for n in NOTICES if n in seen]}


def load() -> dict:
    """{base, onboarded, modules: {id: bool}} - every id present. Creates the file on first use.
    Cached on the file's mtime: the loops ask every tick."""
    if extensions.LOCAL_MVP:
        # Never migrate, persist or use the overlay as a replacement for the user's preferences.
        return {"base": "basic", "onboarded": True, "seen": list(NOTICES),
                "modules": {k: k in ("codex", "grid") for k in IDS}}
    with _LOCK:
        try:
            st = os.stat(FILE)
        except FileNotFoundError:
            st = None
        if st is None:
            # an existing home keeps every module but sees the setup card once (the checks, and where to choose less)
            base = "all" if _existing_install() else "basic"
            mods = preset(base)
            mods.update(_migrate(mods))   # an old home's timesheet / morning check / host shells keep their state
            doc = {"base": base, "onboarded": False, "modules": mods, "v": MIGRATION}
            try:
                common.write_json(FILE, doc)
                common.audit({"event": "features-init", "base": base})
            except OSError:
                pass   # a read-only home: defaults in memory, asked again next time
            return _normalise(doc)
        sig = (st.st_mtime_ns, st.st_size)
        if _CACHE.get("sig") == sig:
            return _CACHE["doc"]
        raw = common.read_json(FILE, {})   # hand-broken: {} = everything on, never a 500 of /api/state
        if isinstance(raw, dict) and isinstance(raw.get("modules"), dict) and raw.get("v") != MIGRATION:
            # D10 once: the module takes over the feature's own switch (a module added later stays base-valued)
            mods0 = _normalise(raw)["modules"]   # host is in no preset: off here, on from the policy below
            changed = _migrate(mods0)
            raw = dict(raw, modules=dict(mods0, **changed), v=MIGRATION)
            try:
                common.write_json(FILE, raw)
                common.audit({"event": "features-migrate", "v": MIGRATION, "changed": changed})
                st = os.stat(FILE)
                sig = (st.st_mtime_ns, st.st_size)
            except OSError:
                pass   # a read-only home: migrated in memory, again next time
        doc = _normalise(raw)
        mods = raw.get("modules") if isinstance(raw, dict) else None
        if isinstance(mods, dict) and any(m not in mods for m in IDS):
            # a module added later, or one Settings reset: written out with its base value, so the
            # Settings page (which reads the file) and the GUI never disagree
            try:
                common.write_json(FILE, dict(raw, modules=doc["modules"]))
                st = os.stat(FILE)
                sig = (st.st_mtime_ns, st.st_size)
            except OSError:
                pass
        _CACHE.update(sig=sig, doc=doc)
        return doc


def session_agents() -> dict[str, bool] | None:
    """Fresh server launch capabilities; local Piper retains its explicit module settings.

    Use the daemon's launch PATH, without invoking CLIs, authentication or shell profiles.
    Never cache this: a binary installed/removed while Piper runs changes the next snapshot.
    """
    if os.environ.get("PIPER_SERVICE_LABEL") != "piper-server":
        return None
    return {name: bool(shutil.which(os.environ.get("PIPER_%s_BIN" % name.upper(), name)))
            for name in ("claude", "codex")}


def on(module: str) -> bool:
    return module in IDS and bool(load()["modules"].get(module, True))   # an extension's module without it: off


def matching_preset(mods: dict) -> str:
    for name in PRESETS:
        if all(preset(name)[m] == bool(mods.get(m)) for m in IDS if m not in NO_PRESET):
            return name
    return "custom"


def summary() -> dict:
    """/api/state `features`: the GUI's one source of what to show."""
    d = load()
    if extensions.LOCAL_MVP:
        return {"local_mvp": True, "modules": d["modules"], "onboarded": True, "preset": "custom",
                "list": [], "presets": [], "preset_modules": {}}
    return {"modules": d["modules"], "onboarded": d["onboarded"], "preset": matching_preset(d["modules"]),
            "list": [list(m) for m in MODULES], "presets": PRESET_LABELS,
            "preset_modules": {k: list(v) for k, v in PRESETS.items()}}   # the chips on a preset card


def save(modules: dict | None = None, onboarded: bool | None = None, preset_name: str | None = None,
         seen: str | None = None) -> dict:
    """POST /api/features: a preset, single modules on top, the setup card's Done (marks every notice
    seen) and/or one notice dismissed. Unknown ids or non-bool values raise ValueError. Audited."""
    if extensions.LOCAL_MVP:
        raise ValueError("the local MVP module set is fixed")
    if preset_name is not None and preset_name not in PRESETS:
        raise ValueError("unknown preset %r" % preset_name)
    if seen is not None and seen not in NOTICES:
        raise ValueError("unknown notice %r" % seen)
    modules = modules or {}
    if not isinstance(modules, dict) or any(k not in IDS or not isinstance(v, bool) for k, v in modules.items()):
        raise ValueError("modules must be {%s: true/false}" % "|".join(IDS))
    cur = load()
    with quietwindow.CONFIG_LOCK, _LOCK:
        try:
            raw = common.read_json(FILE, {})
        except (OSError, ValueError):
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        mods = preset(preset_name) if preset_name else dict(cur["modules"])
        mods.update({m: cur["modules"][m] for m in NO_PRESET})   # a preset never turns the host shells / Composer on or off
        mods.update(modules)
        quietwindow.check_feature_change(mods)
        raw["base"] = preset_name or cur["base"]   # a preset also decides modules added later
        raw["modules"] = mods
        if onboarded is not None:
            raw["onboarded"] = bool(onboarded)
        marks = set(cur["seen"]) | ({seen} if seen else set()) | (set(NOTICES) if onboarded else set())
        if marks:
            raw["seen"] = [n for n in NOTICES if n in marks]
        common.write_json(FILE, raw)
        _CACHE.clear()
    changed = sorted(m for m in IDS if mods[m] != cur["modules"][m])
    common.audit({"event": "features-change", "on": [m for m in changed if mods[m]],
                  "off": [m for m in changed if not mods[m]], "onboarded": raw.get("onboarded"),
                  **({"seen": seen} if seen else {})})
    return summary()
