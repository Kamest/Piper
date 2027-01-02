"""Session manager: the start pipeline and life of every orchestrated session.

  requested -> preflight (L1, L3) -> blocked | preparing -> spawning -> [trust] -> starting
            -> attesting (L4) -> ready -> working <-> waiting -> attention -> exited | error

The PTY lives in ptyhost; this module only drives it. Input stays locked in ptyhost
until attestation passes (except while hole asks about project trust or agent updates,
which only the human answers - piperd never passes --trust-project, K13). A failed attestation stops the
session with SIGTERM to its own `hole` process - never `hole destroy <path>`, which would
kill every sandbox of that project (K14).
"""
from __future__ import annotations

import base64
import copy
import datetime
import fcntl
import glob
import gzip
import hashlib
import math
import itertools
import json
import os
import queue
import re
import unicodedata
import secrets
import shlex
import shutil
import socket
import stat as _stat
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import deque
from contextlib import contextmanager, nullcontext

import agentswitch
import codexcfg
import common
import dbtools
import digest
import directruntime
import delegation
import doctor
import evidence
import extensions
import features
import quietwindow
import stackreap
import feed
import github
import gitlab
import gitops
import guard
import holehome
import hostenv
import hostterm
import hostrun
import projectbuild
import httpclient
import inbox
import m2settings
import issuestate
import lead
import leadwork
import lineconductor
import lineevents
import linesched
import linedeploy
import linelap
import linerun
import lines
import prodcheck
import mattermost
import projectfs
import notes
import propertyfiles
import projects
import sessioncfg
import security
import settings
import timesheet
import tracks
import trackscribe
import trackview
import transfer
import workbench
from common import audit, read_json, write_json
from ptyclient import PtyClient, PtyHostError, b64, connect

HOLE_BIN = os.environ.get("PIPER_HOLE_BIN", "hole")
DOCKER_BIN = os.environ.get("PIPER_DOCKER_BIN", "docker")
PROJECT_PATH = os.environ.get("PROJECT_PATH", "")
CONVERSATION_CACHE_ITEMS = 8
CONVERSATION_CACHE_BYTES = 16 << 20
REPO_ROOTS_FILE = os.path.join(common.PIPER_HOME, "repo-roots.json")   # repo_top: the recorded roots
WORKTREE_STACKS_FILE = os.path.join(common.PIPER_HOME, "worktree-stacks.json")   # stack_path: per-worktree main/own
# 9.54: a pending one-shot `hole start -r` - {at, session?}; hole's agent image is one for every session
IMAGE_REBUILD_FILE = os.path.join(common.PIPER_HOME, "image-rebuild.json")
APPROVAL_GRANTS_FILE = os.path.join(common.PIPER_HOME, "approval-grants.json")
APPROVAL_HISTORY_FILE = os.path.join(common.PIPER_HOME, "approval-history.json")
_REBUILD_LOCK = threading.Lock()
GIT_GUARD_FILE = os.path.join(common.PIPER_HOME, "git-guard.json")   # _git_guard: .git baselines per common dir
GIT_GUARD_INTERVAL = float(os.environ.get("PIPER_GIT_GUARD_INTERVAL", "1"))


def drop_name(name: str) -> str:
    """A handed-over file's own name as one word of a prompt: letters, digits, `.`, `-` and `_`, at most 60
    characters before the extension. The last part of a path only; never empty, never hidden."""
    base = re.sub(r"[^\w.-]+", "-", unicodedata.normalize("NFC", re.split(r"[/\\]", name)[-1])).strip(".-")
    stem, dot, ext = base.rpartition(".")
    if not dot or len(ext) > 12:
        stem, dot, ext = base, "", ""
    return ((stem[:60].rstrip(".-") or "file") + dot + ext) if base else "file"


def protected_what(path: str) -> str:
    """What a forbidden() dir is, for the blocked-start panel: why a sandbox must not mount it."""
    named = dict({common.SK: "Piper's own code",
                  common.PIPER_HOME: "Piper's state",
                  os.path.join(common.REAL_HOME, ".hole"): "hole's configuration",
                  os.path.join(common.REAL_HOME, ".claude"): "your Claude login",
                  os.path.join(common.REAL_HOME, ".codex"): "your Codex login"},
                 **{d: "a Piper extension" for d in extensions.DIRS}, **extensions.merged("protected_what"))
    return next((v for k, v in named.items() if k and os.path.realpath(k) == os.path.realpath(path)),
                "a directory Piper protects")


_ISSUE_URL = (re.compile(r"https?://[^/\s]+/(\S+?)/-/(?:issues|work_items)/([1-9][0-9]{0,8})(?:[/?#]\S*)?", re.I),
              re.compile(r"https?://(?:www\.)?github\.com/([^/\s]+/[^/\s]+)/(?:issues|pull)/([1-9][0-9]{0,8})(?:[/?#]\S*)?", re.I))


def issue_query(text: str) -> tuple[str, int] | None:
    """A search that names one issue: (repository, number) for a GitLab or GitHub issue URL (GitHub as
    `gh:owner/repo`), ("", number) for `#412` or `412`; None for any other text."""
    t = (text or "").strip()
    m = re.fullmatch(r"#?([1-9][0-9]{0,8})", t)
    if m:
        return "", int(m.group(1))
    for i, rx in enumerate(_ISSUE_URL):
        m = rx.fullmatch(t)
        if m:
            return ("gh:" if i else "") + m.group(1), int(m.group(2))
    return None


def _exact_first(exact: list, rows: list) -> list:
    """The picker's rows: the issue named by number first, then the text search without repeating it"""
    seen = {r.get("iid") for r in exact}
    return list(exact) + [r for r in rows if r.get("iid") not in seen]


MAX_SESSIONS = int(os.environ.get("PIPER_MAX_SESSIONS", "6"))
PIPER_PORT = int(os.environ.get("PIPER_PORT", "17895"))
WATCH_INTERVAL = float(os.environ.get("PIPER_WATCH_INTERVAL", "30"))
# hole 2.1.0 ignores SIGTERM until it attaches to the agent (verified 2026-09-30: a Stop 2 s
# after the spawn was dropped, the sandbox came up and sat at Claude's trust dialog for
# hours). A stopping session is signalled again every STOP_RETRY s, killed after STOP_KILL_AFTER s.
STOP_RETRY = float(os.environ.get("PIPER_STOP_RETRY", "5"))            # env: tests/piper-e2e only
STOP_KILL_AFTER = float(os.environ.get("PIPER_STOP_KILL_AFTER", "30"))
STOP_KILL_AFTER_ATTACHED = 120.0   # hole took the TERM (the agent ran): its teardown gets longer
DROP_MAX = 10 << 20
EVENTS_CHUNK = 256 << 10   # _events: at most this much of the hook file per poll
FILE_DROP_MAX = 50 << 20   # a file handed to a session under its name (drop)
DROP_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
PERSONAL_SETTINGS = os.path.join(common.REAL_HOME, ".hole", "settings.json")
# A daemon choice, never taken from a project, task or handed environment.
HOLE_CLI_APPROVALS = os.environ.get("PIPER_HOLE_CLI_APPROVALS", "0") != "0"
MAVEN_NOTICE = "Maven settings not generated from"
# _git_ask_kind: what git_run in another project may run on a git_run_project card under write_guard (else write_exec)
_GIT_PROJECT_PLAIN = frozenset(("add", "commit", "push", "fetch", "branch", "tag"))
# ... but not their forms that move a ref the work tree follows, rewrite the server or name a host file by a flag value
_GIT_PLAIN_BAD_OPTS = frozenset(("--force", "--force-with-lease", "--force-if-includes", "--force-create", "--delete",
                                 "--mirror", "--all", "--prune", "--prune-tags", "--update-head-ok", "--refmap", "--chmod",
                                 "--pathspec-from-file", "--move", "--copy", "--set-upstream-to", "--edit-description"))
_GIT_PLAIN_BAD_SHORT = {"branch": "fdDmMcCu", "tag": "fd", "push": "fd", "fetch": "fu"}


def _git_plain(argv: list[str]) -> bool:
    """A plain add / commit / push / fetch / branch / tag (_git_ask_kind): no forced, deleting or ref-planting form."""
    sub, rest = gitops._sub(argv)
    if sub not in _GIT_PROJECT_PLAIN:
        return False
    for a in rest:
        if a.split("=", 1)[0] in _GIT_PLAIN_BAD_OPTS:
            return False
        if a.startswith("-") and not a.startswith("--") and set(a[1:]) & set(_GIT_PLAIN_BAD_SHORT.get(sub, "")):
            return False
        # a forced or deleting refspec; fetch into a named destination (refs/heads/* of the checked-out branch)
        if sub in ("push", "fetch") and not a.startswith("-") and (a.startswith(("+", ":")) or sub == "fetch" and ":" in a):
            return False
    return True

_ANSI = re.compile(r"\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[=>78cDEHMNOZ]")
PHASES = [  # (stripped-stderr prefix, phase) in hole v2.1.0 start.go:Start order
    ("Launching sandbox for:", "launch"),
    ("Running setupHost hook", "hooks"),
    ("Creating sandbox networks", "networks"),
    ("Starting the Docker image cache", "cache"),
    ("Starting network gateway", "gateway"),
    ("Starting Docker-in-Docker sidecar", "dind"),
    ("Starting {agent} agent", "agent"),   # .format(agent=s.agent)
    # hole 2.5+ builds a missing agent image here (first start after `hole update` or a changed setup), minutes
    ("Building agent image", "image"),
    ("Attaching to {agent} agent", "attach"),
]
TRUST_PROMPT = "Trust this project?"
UPDATE_PROMPT = "Update agents now? [Y/n/s = skip these versions]"
# Any other question hole asks during the start: "...? [Y/n]", "...? (y/N)", "[Y/n/s = ...]".
# The choice hint needs a "/" so log lines such as "[INFO] Ready? [done]" are no prompt.
# Anchored to line starts: unanchored, a long line without "\n" (a redrawn progress line once strip_ansi
# drops "\r") costs O(L^2) per scan, and the scan runs on every data event while holding the GIL.
HOLE_QUESTION = re.compile(r"(?m)^[^\n]*\?[ \t]*(?:\[[^\]\n]*/[^\]\n]*\]|\([^)\n]*/[^)\n]*\))")
# Claude Code's own screen, matched with ALL whitespace removed (its TUI moves the cursor
# instead of printing spaces): a dialog (folder trust, bypass-permissions, ...) waits for
# Enter - typed text + Enter would pick its default ("No, exit"); the main screen takes input
CLAUDE_DIALOG = ("Entertoconfirm",)
CLAUDE_READY = ("ClaudeCodev", "forshortcuts", "shift+tabtocycle")
# A tool permission dialog replaces Claude's prompt box; the box (and the footer under it) is drawn again
# only once the dialog is answered. Flattened like the markers above.
CLAUDE_PERMISSION = ("Esctocancel",)
CLAUDE_MAIN = ("\u2500\u276f", "forshortcuts", "shift+tabtocycle")
PERMISSION_TAIL = 16384   # terminal bytes kept for that check: a dialog's footer is the last thing it draws
# Codex's TUI the same way: its folder trust / model migration / login screens wait for Enter
CODEX_DIALOG = ("Pressentertocontinue", "Doyoutrustthecontents", "Trustthisfolder?", "SigninwithChatGPT",
                "Hooksneedreview", "hooksneedreviewbeforetheycanrun", "hookneedsreviewbeforeitcanrun",
                "Skipuntilnextversion")   # "Update available": Enter picks "Update now" and upgrades the CLI
CODEX_READY = ("forshortcuts", "contextleft", "%used·", "AskCodextodoanything")   # 0.162+ footer / 0.164 empty prompt
CODEX_AUTH_ERROR = re.compile(
    r"(?:^|[\r\n])[ \t]*(?:■[ \t]*|(?:API )?Error:[ \t]*)?"
    r"(?:Your\s+access\s+token\s+could\s+not\s+be\s+refreshed|"
    r"Please\s+log\s+out\s+and\s+sign\s+in\s+again|"
    r"Your\s+authentication\s+token\s+has\s+expired|"
    r"Provided\s+authentication\s+token\s+is\s+expired)(?=$|[.!:\s])", re.I)
# the agent CLI hole starts in the sandbox (`hole start <agent>`); the Global agent and the
# production check are Claude only
AGENTS = ("claude", "codex")
APPROVED_LOCK = threading.Lock()   # approved-settings.json is read-modify-written by approve / Add excludes / repair
ACTIVE = {"preflight", "preparing", "spawning", "trust", "starting", "attesting", "ready", "working",
          "waiting", "attention", "stopping"}
# the agent runs in a config dir built for this run: its login is current (not one carried from before)
RUNNING = ACTIVE - {"preflight", "preparing", "spawning"}
LOGIN_LOCK = threading.Lock()   # one login copy-back at a time: the template and <session>/*-auth.sha256 agree
# who asked for a session: the GUI, the Global agent, an inbox rule, a handoff, the production check,
# or `piper attach` in a native terminal
ORIGINS = ("gui", "advisor", "inbox", "handoff", "prod", "tty", "line", "lead")
# the GUI polls /api/state every 1.5 s (6 s in a hidden tab); none for this long = it is closed,
# so piperd tells the terminal user itself (a desktop notification on the host)
GUI_GONE_S = 90   # a long-hidden tab: Chrome throttles its chained timers to one a minute
DESKTOP_NOTIFY = os.environ.get("PIPER_DESKTOP_NOTIFY", "1") != "0"


def takes_slot(s) -> bool:
    """Counts against max_sessions(). A project's lead does not: it only watches, and must not cost the work a slot."""
    return s.state in ACTIVE and getattr(s, "kind", "") != "lead"


class Unreadable:
    """project_hidden() when the isolation policy cannot be read: hides everything (every caller
    fails closed), and says so - `unreadable` is the reason; the GUI shows one flag
    (policy_unreadable) instead of marking every file hidden (S2)."""

    def __init__(self, why: str):
        self.unreadable = why

    def __call__(self, rel: str) -> bool:
        return True


class HiddenInTranscript(ValueError):
    """import_conversation: the transcript's tool calls touched files the project hides (R2, 2026-10-10) -
    `paths` = their project-relative names, never content; piperd answers 409 hidden_paths."""

    def __init__(self, msg: str, paths: list[str]):
        super().__init__(msg)
        self.paths = paths


_PATH_SPLIT = re.compile(r"[\s\"'`=:,;()<>|&\[\]{}]+")
_PATH_KEYS = ("filePath", "file_path", "filenames", "path", "notebook_path")


def transcript_paths(cfg: str, rel: str, agent: str) -> tuple[set[str], set[str]]:
    """Path-like tokens of a transcript: (any token of a tool INPUT, a path field of a tool result or the
    user's / agent's message text - a mention of a hidden path counts, a false positive only asks once more;
    absolute tokens of tool OUTPUT text). Output text is file content - only its absolute paths (Grep / Glob
    listings) count, so a word of a hidden file's content never becomes a "name"."""
    inputs: set[str] = set()
    outputs: set[str] = set()

    def strings(v, depth=0):
        if depth > 12:
            return
        if isinstance(v, str):
            yield v[:200000]
        elif isinstance(v, dict):
            for x in v.values():
                yield from strings(x, depth + 1)
        elif isinstance(v, list):
            for x in v[:2000]:
                yield from strings(x, depth + 1)

    def add(into: set, v, absolute_only=False):
        for text in strings(v):
            for tok in _PATH_SPLIT.split(text)[:20000]:
                if tok and len(tok) < 4096 and (not absolute_only or tok.startswith("/")):
                    into.add(tok)

    for _, rec in digest.iter_records(cfg, rel):
        if not isinstance(rec, dict):
            continue
        if agent == "codex":
            pl = rec.get("payload") if rec.get("type") == "response_item" else None
            if not isinstance(pl, dict):
                continue
            kind = str(pl.get("type") or "")
            if kind == "message":
                if digest.readable_record(rec, "", agent) is None:   # Piper's / Codex's injected context (developer
                    continue                                          # instructions list the hidden patterns themselves)
                add(inputs, [c.get("text") for c in pl.get("content") or [] if isinstance(c, dict)])
            elif kind.endswith("_output"):
                add(outputs, pl.get("output"), True)
            elif kind in ("function_call", "custom_tool_call", "local_shell_call"):
                for k in ("arguments", "input", "action"):
                    v = pl.get(k)
                    if isinstance(v, str):
                        try:
                            v = json.loads(v)
                        except ValueError:
                            pass
                    add(inputs, v)
            continue
        tur = rec.get("toolUseResult")
        if isinstance(tur, dict):
            stack = [tur]
            while stack:
                d = stack.pop()
                for k, v in d.items():
                    if k in _PATH_KEYS:
                        add(inputs, v)
                    elif isinstance(v, dict) and len(stack) < 64:
                        stack.append(v)
                    else:
                        add(outputs, v, True)
        msg = rec.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, str):
            add(inputs, content)
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                add(inputs, block.get("text"))
            elif block.get("type") == "tool_use":
                add(inputs, block.get("input"))
            elif block.get("type") == "tool_result":
                add(outputs, block.get("content"), True)
    return inputs, outputs


def policy_unreadable(rule) -> str:
    """The reason a project rule could not be built, "" for a working rule."""
    return str(getattr(rule, "unreadable", "") or "")


def claude_screen(text: str, agent: str = "claude") -> str:
    """'dialog' while the agent CLI shows a dialog after its last main-screen draw, 'ready' once
    the main screen came after every dialog, '' before either (still starting)."""
    flat = re.sub(r"\s+", "", text)
    dialog = max(flat.rfind(m) for m in (CODEX_DIALOG if agent == "codex" else CLAUDE_DIALOG))
    ready = max(flat.rfind(m) for m in (CODEX_READY if agent == "codex" else CLAUDE_READY))
    if dialog > ready:
        return "dialog"
    return "ready" if ready >= 0 else ""


def permission_screen(raw: bytes) -> str:
    """'dialog' while a permission dialog is the last thing Claude drew, 'main' once its prompt box
    came after the last dialog, '' when `raw` shows neither. Whole buffer at once: an escape sequence
    or a character split between two terminal chunks must not break a marker."""
    flat = re.sub(r"\s+", "", strip_ansi(raw.decode("utf-8", "replace")))
    dialog = max(flat.rfind(m) for m in CLAUDE_PERMISSION)
    main = max(flat.rfind(m) for m in CLAUDE_MAIN)
    if dialog > main:
        return "dialog"
    return "main" if main >= 0 else ""


def had_dialog(text: str, agent: str = "claude") -> bool:
    """Did the agent CLI show a dialog anywhere in `text` (claude_screen's markers)?"""
    flat = re.sub(r"\s+", "", text)
    return any(m in flat for m in (CODEX_DIALOG if agent == "codex" else CLAUDE_DIALOG))


def strip_ansi(s: str) -> str:
    return _ANSI.sub("", s).replace("\r", "")


def start_text(s: str) -> str:
    """hole's start output as lines: a carriage return starts a line again, as on the screen. strip_ansi's
    dropped "\r" glued every redraw of a progress line into one line of up to 64 KB (0.1.49 hang)."""
    return _ANSI.sub("", s).replace("\r\n", "\n").replace("\r", "\n")


def _last_question(s, before: str, cut: int) -> tuple | None:
    """The last hole question (start, end, text) in s.text, the trust prompt excluded. s.text is `before` plus a
    chunk, minus `cut` characters trimmed from the front. Lines the previous scan saw complete are not scanned
    again; when that scan described another string (a reset, a replay, an append elsewhere) all of s.text is.
    The unfinished last line is scanned again: what it adds can extend its question or end it (a trust prompt)."""
    start, last = 0, None
    if s.qscan and s.qscan[0] is before:
        _, start, last = s.qscan   # last: the last question on the complete lines before start
        start -= cut
        if last:
            last = (last[0] - cut, last[1] - cut, last[2])
        if start < 0 or last and last[0] < 0:   # the trim reached the line scanned again or the question
            start, last = 0, None
        elif cut and not last:   # the trimmed first line is another string now: it can match (or a cut trust prompt)
            first = HOLE_QUESTION.match(s.text, 0, s.text.find("\n") + 1 or len(s.text))
            if first and TRUST_PROMPT not in first.group(0):
                last = (first.start(), first.end(), first.group(0))
    done, line = last, s.text.rfind("\n") + 1
    for m in HOLE_QUESTION.finditer(s.text, start):
        if TRUST_PROMPT not in m.group(0):
            last = (m.start(), m.end(), m.group(0))
            if m.start() < line:
                done = last
    s.qscan = (s.text, line, done)
    return last


def _worktree_glob(rel: str) -> str:
    """An exclude for a file in a Claude Code agent worktree (.claude/worktrees/agent-<hash>,
    a full checkout, a new one per agent run) names every worktree: the exact path would be
    stale with the next one and block the next start again."""
    parts = rel.split("/")
    if len(parts) > 3 and parts[:2] == [".claude", "worktrees"]:
        return "/".join([".claude", "worktrees", "*"] + parts[3:])
    return rel


def _glob_escape(rel: str) -> str:
    """A literal path as a policy glob: metacharacters match only themselves."""
    return re.sub(r"[*?[]", lambda m: "[[]" if m.group(0) == "[" else "[%s]" % m.group(0), rel)


# What the user can unlock for one project session while it runs (no sandbox restart: it is
# served by piperd over the MCP mailbox, whose tools every session already lists):
#   projects  list_projects / list_dir / read_file / grep on every checkout under PROJECT_PATH,
#             read-only, each under its own session's hidden rule (the advisor's tools)
#   projects_write  + edit_file / write_file into those checkouts; implies projects. EVERY write
#             is confirmed on a card showing the exact diff (workbench.agent_write)
#   git       git_run: any git command on the HOST checkout of this session. No command filter:
#             EVERY call is confirmed on a card showing the exact argv (gitops.session_run)
# Locked, the tools answer NOT_UNLOCKED before any card exists.
CODEX_LOGIN_FILE = "codex-sub-auth.sha256"   # a Claude session's Codex subagent login, host-side digest
# codex_in_claude: hole installs the Codex CLI under nvm's node 22 and runs it by its absolute path (command.json),
# never on PATH - a Claude session's shell (nvm default: another node) had no `codex` (exit 127). This wrapper
# under the box is included onto ~/.local/bin/codex (on PATH); no node version pinned here
CODEX_WRAPPER = ("piper/codex", "~/.local/bin/codex")
CODEX_WRAPPER_SH = """#!/bin/sh
# generated by piperd (codex_in_claude): the Codex CLI of hole's agent image, with the node it was installed for
if [ -n "${CODEX_SQLITE_HOME:-}" ]; then
  set -- -c "sqlite_home=\\"$CODEX_SQLITE_HOME\\"" "$@"
fi
set -- -c "notify=[]" "$@"
for c in "$HOME"/.nvm/versions/node/*/bin/codex; do
  [ -x "$c" ] && exec "${c%/codex}/node" "$c" "$@"
done
echo "codex: not in this sandbox's agent image - restart the session (Piper adds it with codex_in_claude)" >&2
exit 127
"""
UNLOCKS = ("projects", "projects_write", "git", "db_write_other")   # db_write_other: writes to another project's databases (dbtools.py), each on a card
# hole start options the user picks for one session in the GUI's new-session dialog. They
# shape the sandbox, so they change only while the session is stopped (its Isolation panel,
# set_start_opt) and apply at the next start. Only the GUI token sets them - never
# spawn_session / propose_session:
#   docker        --with-docker, the DinD sidecar (a privileged container)
#   unrestricted  -u, no egress filter (policy unrestricted_network does it for every session)
#   idea          IntelliJ's MCP as `idea` via idea-bridge.py (policy idea_in_sessions does it for every session)
START_OPTS = ("docker", "unrestricted", "idea")
# The New session picker's "All projects": one Direct session over every project folder of this computer
# (projects.workspace_roots). Hole mounts one project, so it runs Direct only; it has no repository of its own.
WORKSPACE = "workspace"
WORKSPACE_MD = """
# All projects session

This session runs directly on this computer over every project folder Piper knows here:
%s

Read and search these checkouts with your own file tools and shell. They are not filtered: configuration,
credentials and keys inside them are visible to you, so never print, copy or send secret values; refer to
the file and setting name instead. Change files only when the user asks for it. This session has no
repository of its own: Piper's git and project tools do not apply; run git in a checkout only to read.
"""
PROJECT_READ_TOOLS = ("list_projects", "list_dir", "read_file", "grep")
GL_PATH_RX = settings.GL_READ_RX   # group/[sub/]repo - the same rule Settings -> GitLab validates with
# what a session knows about its sandbox and how it proposes a change of the setup (a card each, never auto-approved)
SETTINGS_TOOLS = ("piper_session", "piper_settings", "piper_settings_change", "piper_allow_domain", "piper_worktree_stack")
GONE_S = 10   # F17: how long the queue shows a card that went unanswered
LATE_HINT = ("The card stays in the Piper GUI for %d more minutes: once the user allows it there, repeat this exact "
             "call within %d minutes and it runs without a new card")
# A card the calling tool stopped waiting for (ask(late=True)) stays answerable: Allow is a single-use, in-memory
# grant for that session's next identical call. Nothing runs outside a live call; no standing grant comes of it.
LATE_CARD_S = 1800    # how long the unanswered card stays in the queue
LATE_GRANT_S = 900    # how long the session has to repeat the call once it was allowed
LATE_NEVER = ("host_run", "http_env_set", "properties_set", "http_runtime_file", "http_runtime_code", "http_auth_signin",
              "http_cert_passphrase")   # one card per write / a paused live run / a credential
LATE_HINT %= (LATE_CARD_S // 60, LATE_GRANT_S // 60)
LATE_FORGE = ("gitlab_comment", "gitlab_note_edit", "github_comment", "github_note_edit")   # the text is all there is
LATE_WHY = {"group": "", "label": "the session stopped waiting for this card", "rule": None,
            "detail": "Nothing ran. Allow lets this session's next identical call through once, without another "
                      "card (for %d minutes); anything else it asks for gets its own card. Deny removes the card."
                      % (LATE_GRANT_S // 60)}


def ask_why(kind: str) -> dict:
    """F17: the Settings › Security switch behind a card - its group and label in security.ASK_GROUPS ({} for a kind
    outside the tree)."""
    for g in security.ASK_GROUPS:
        for k, label in g["kinds"]:
            if k == kind:
                return {"group": g["title"], "label": label}
    return {}


def git_safety_why(*, moved: bool = False, hidden: bool = False) -> dict:
    """The guard requiring this Git approval, independent of the routine tool switch."""
    if moved:
        return {"group": "", "label": "a sandbox-hidden path moved · always on", "rule": None,
                "detail": "Paths hidden by files.exclude stay protected even when Security or Git approvals are off. "
                          "Hiding is set up when the session starts and can't be re-applied while it runs."}
    if hidden:
        return {"group": "", "label": "Hidden files protection is on", "rule": "hidden_files",
                "detail": "This guard is separate from Git approvals, so it can ask even when Git approvals are off."}
    return {"group": "", "label": "this command needs a host Git safety check", "rule": None,
            "detail": "In the scoped profile, unknown arguments, code that runs on the host and reads outside the "
                      "repository are always confirmed, whether or not Git approvals are on."}


ALWAYS_ASK = ("settings_change", "allow_domain", "http_prod", "http_host",   # http_prod: production, every time; http_host: a .http run to a host outside its environment
              # databases (dbtools.py): a test/prod write, a prod read, unmasking - never without the human
              "db_write_test", "db_write_prod", "db_read_prod", "db_unmask",
              # gitlab_job_play on a protected branch (policy protected_branches) - never by auto_approve
              "gitlab_job_protected",
              # Writes outside mounted writable libraries still require a card, even with projects unlocked.
              "git_run_project",
              # policy write_guard: a host-run file of another project (hook, .claude, CI, build) - never auto
              "write_exec", "http_runtime_code", "http_cert_passphrase", "http_auth_signin")
# Cards whose Allow grants this session (its caller keeps the grant, e.g. notes.py): the Allow button says so
ALLOW_LABEL = {"notes_access": "Allow for this session"}
PROJECT_WRITE_TOOLS = ("edit_file", "write_file")
HTTP_TOOLS = ("http_env_set", "http_envs", "http_run", "http_last_result")   # .http files run on the host (httpclient.py)
DROP_GITLAB_MAX = 200 << 20   # gitlab_upload files kept in a session's drop dir
REPLAYABLE_READS = frozenset(("gitlab_issue", "gitlab_issues", "gitlab_mr", "gitlab_mrs", "gitlab_mr_changes",
                             "gitlab_pipelines", "gitlab_pipeline_jobs",
                             "github_issue", "github_issues", "github_pr", "github_prs", "github_pr_files",
                             "github_runs", "github_run_jobs"))
DB_TOOLS = dbtools.SESSION_TOOLS   # databases through piperd's drivers (dbtools.py), project sessions only
UNLOCKED_ASK_S = 600   # a card of an unlocked tool: 10 min, then git up to RUN_TIMEOUT - within the MCP's 15 min
NOT_UNLOCKED = ("%s is locked for this session. Ask the user to unlock it in the Piper GUI "
                "by selecting this session, opening the right-hand context panel, expanding Isolation, "
                "and clicking Unlock… next to %s (not in Settings). It applies at once, no restart.")


# Names of a session's box (host dir <box>, mounted in the sandbox) per layout. "orch": a sandbox
# started before the hole orchestrator was renamed to Piper - its running process keeps
# those paths, so they stay until its next start, which builds the "piper" layout.
LAYOUTS = {"piper": {"dir": "piper", "mount": ".piper", "events": "piper-events.jsonl",
                     "mailbox": "piper-mailbox", "drop": "piper-drop"},
           "orch": {"dir": "orch", "mount": ".orch", "events": "orch-events.jsonl",
                    "mailbox": "orch-mailbox", "drop": "orch-drop"}}


def asking_detail(detail: str) -> bool:
    """The detail of a session waiting on its first prompt; an extension adds the details its older versions stored."""
    return detail.startswith(("Claude is asking", "Codex is asking", "the task waits") + tuple(extensions.items("ASKING_DETAILS")))


# policy keys that only change what the GUI shows: saving them keeps the sessions' card approvals
PRESENTATION_KEYS = frozenset({"language", "progress_rx", "closable_rx"})

class TreeView:
    """A project session's Git panel and Review over one linked worktree of its checkout (`<sid>~<name>`, the
    agent's `.claude/worktrees/<name>`): the same session and repository, another work tree. Git, Review and the
    hidden-file rules see the worktree's root as the project (`path`, `project` = `<key>@<name>`); state
    of its own (reviews, indexes, turn snapshot objects) lives under the session's `trees/<name>`. Its turns
    are the session's turns as seen in this worktree: the worktree's snapshots each turn record keeps under
    `trees[<name>]` (Workbench._tree_turns). Everything else is the session's. Built only by Manager.git_view -
    other routes never accept such an id."""

    TURN_KEYS = ("n", "prompt", "started", "ended", "human")   # the session's; from/to/summary/... the tree's

    def __init__(self, s: "Session", name: str, path: str, project: str):
        d = os.path.join(s.dir, "trees", name)
        os.makedirs(d, mode=0o700, exist_ok=True)
        self.__dict__.update(_s=s, tree=name, id="%s~%s" % (s.id, name), path=path, project=project, dir=d,
                             turn_failures=[], review_pending=False, review_summary=None)

    def __getattr__(self, k):
        return getattr(self.__dict__["_s"], k)

    @property
    def turns(self) -> list[dict]:
        """The session's turns that snapshotted this worktree, with this worktree's from/to (a copy: write
        back with set_tree_turn)."""
        out = []
        inc = workbench.tree_incarnation(self.path)
        for t in self._s.turns:
            rec = (t.get("trees") or {}).get(self.tree)
            if isinstance(rec, dict) and rec.get("inc") == inc:   # not those of a removed worktree of that name
                out.append(dict({k: t.get(k) for k in self.TURN_KEYS}, **rec))
        return out

    @turns.setter
    def turns(self, value) -> None:
        raise AttributeError("a worktree's turns are the session's (Workbench._turn_worker)")

    def set_tree_turn(self, n, **fields) -> None:
        """Store fields (summary, reverted) of this worktree's part of the session's turn n."""
        for t in self._s.turns:
            rec = (t.get("trees") or {}).get(self.tree)
            if t.get("n") == n and isinstance(rec, dict):
                rec.update(fields)


class Session:
    FIELDS = ("id", "kind", "project", "path", "title", "task", "state", "phase", "phase_since", "detail", "created",
              "pid", "instance", "quiet_generation", "stack_since", "blocks", "attest", "rc", "origin", "claude_session", "gitlab",
              "profile", "hidden", "notice", "task_sent", "network", "watch",
              # persisted so a piperd restart keeps attesting and watching what hole mounted
              "coverage", "excludes", "mount_roots", "claude_mode",
              "since",   # when the state last changed (GUI: "waiting 3 min")
              "issue",   # 9.8: {key, gl, type, iid, title, web_url} of the GitLab inbox item it was opened from
              "turns",   # 9.7 #2: [{n, prompt, started, ended, from, to}] snapshot trees per turn
              "review_pending", "review_summary", "reverts", "revert_note",
              "turn_failures",   # [{ts, event, reason}] turn snapshots that could not be taken (Review says so)
              "settings", "texts",   # the blocked settings files' hashes/texts: approve() after a restart
              "tracks_off",    # tracks: the user keeps no questions of this session (Manager.track_use)
              "scribe_seen",   # tracks: hash of the last closing message that was read, given up, or whose turn asked
              "parent",   # handoff: id of the project session whose propose_session opened this one
              "handoff",  # handoff: {summary, reported, at, state, rc, facts} for the parent's handoff_result
              "handoff_notify",   # handoff: child ids the parent still has to be told about
              "idle",   # Claude sits at its prompt: after Stop, also through an idle_prompt Notification
              "submit_at", "clear_at",   # confirmed input boundaries survive controller restarts
              "task_held",       # an initial submission must not replay without a manual check
              "pending_input",   # refused/uncertain automatic submit: fingerprint and metadata, never prompt text
              "subagents",   # native Claude / Codex agents still executing, preserved across piperd restarts
              "background_tasks",   # Claude shell/monitor tasks indexed from this session's transcript
              "background_since",   # current agent process: old resumed tasks are no longer running
              "background_detail",   # display only: {task id: {label, since}} - the agent's description, never the command
              "progress",   # display only: {done, total, step, src, since} - the latest TodoWrite list or progress line
              "closable", "closable_reason", "closable_at",   # display only: the agent's last closing line (digest.closable_line); None = none
              "unlock",   # {projects}: what the user unlocked for this session at runtime (GUI, warned)
              "approvals",   # card scopes explicitly allowed for this session, including environment class
              "gitlab_extra",   # GitLab projects outside s.gitlab allowed for this session
              "issue_projects",   # the project's issue projects (projects.json "issues") at the start: a subset of s.gitlab
              "gitlab_auto_extra",   # subset granted by global policy, not by the human; rechecked on use
              "github",   # W23: the GitHub repositories at the start, while the module was on (GUI Network row)
              "opts",   # {docker, unrestricted, idea}: START_OPTS the user picked when opening it (GUI only)
              "notif_ts", "stop_ts", "activity_ts",   # native event clocks, preserved across replay
              "layout",   # LAYOUTS key of the box the running process uses
              "hole_legacy",   # running Hole <2.4: settings location and library-exclude semantics
              "hole_home",   # pinned host/container HOME: old sessions keep their original paths on resume
              "hole_cli_approvals",   # keep the restricted launcher on retry and on daemon reconnect
              "security_sandbox_rev", "runtime", "agent",   # AGENTS: the CLI hole starts (claude_session holds Codex's thread id too)
              "model",   # the CLI's --model at every start of its process (Lines: a step's model); "" = the agent's own
              "host_claude",   # the sandbox has the real ~/.claude (Manager.host_claude, set at start)
              "host_codex",   # the sandbox has the real ~/.codex: a Codex session or a Claude one's Codex
              #               subagent under policy codex_dir=host (Manager.codex_subagent, set at start)
              "title_source", "native_title", "auto_title", "fork_from", "fork_pending", "import_from",
              "switched_from",   # 9.140: {session, agent, conversation, title, worktree?, branch?} - continued from the other agent's session
              "compact_first",   # W8: type /compact before the pending task (a resumed issue session)
              "compact_wait",   # W8: when /compact was typed; the task waits for SessionStart(compact)
              "rebuild",   # 9.54: this start took the pending image rebuild (hole -r)
              "interrupted",   # 9.141: {at, was, cause, resumes} - ptyhost lost it (a restart); cleared by a start / Remove
              "later",   # set aside for later; cleared by opening, a start / Remove
              "transfer",   # "Move to server": the phase record (transfer.py; <session>/transfer.json is the truth)
              "moved",   # {environment, session, at}: the work continues on a server - locked for start/send
              "transferred_from",   # server side: {id, source, branch, commit, title, manual_stop} of a moved session
              "handed_env",   # server side: names of the environment this start got from the user's computer (hostenv.py)
              "handed_warning",   # ... or that this start got none, unlike the one before it
              "delegated_from",    # server side: SSH delegation id, approved base and output directory
              "storage_error", "log_error", "questions",
              "compactions", "compacted_at",   # how often this conversation was compacted (None = not known: Codex, or it began before Piper counted)
              "agent_wt")   # the linked worktree under .claude/worktrees the agent last edited in (Files follows it)   # independent of activity; never authorizes input
    LISTED = tuple(f for f in FIELDS if f not in ("turns", "turn_failures", "reverts", "revert_note", "settings", "texts", "handoff", "handoff_notify", "idle",
                                                  "notif_ts", "stop_ts", "activity_ts", "layout", "hole_home", "hole_legacy", "native_title", "auto_title",
                                                  "submit_at", "clear_at", "pending_input", "hole_cli_approvals", "compacted_at",
                                                  "agent_wt", "delegated_from", "handed_env",
                                                  # mount bookkeeping (attestation, L5 watch): no client reads it, and
                                                  # it was ~3/4 of /api/state over a few hundred ended sessions
                                                  "coverage", "excludes", "mount_roots"))   # /api/state (turns: GET .../turns)

    def __init__(self, **kw):
        self.id = kw.get("id") or secrets.token_hex(4)
        self.quiet_generation = str(kw.get("quiet_generation") or "")[:40]
        # when this runtime's dev stack access was granted (an extension's session_up): a job the
        # provider attributes to it and started later is its own (quiet windows)
        ts = kw.get("stack_since")
        self.stack_since = float(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0.0
        self.kind = kw.get("kind", "project")
        self.project = kw.get("project", "")
        self.path = kw.get("path", "")
        self.title = kw.get("title") or self.project
        self.title_source = kw.get("title_source") or ""
        self.native_title = kw.get("native_title") or ""   # last observed /rename; a GUI rename survives a replay
        self.auto_title = kw.get("auto_title") if isinstance(kw.get("auto_title"), dict) else {}
        self.fork_from = kw.get("fork_from") if isinstance(kw.get("fork_from"), dict) else None
        self.import_from = kw.get("import_from") if isinstance(kw.get("import_from"), dict) else None
        self.switched_from = kw.get("switched_from") if isinstance(kw.get("switched_from"), dict) else None
        self.fork_pending = kw.get("fork_pending") is True
        self.task = kw.get("task") or ""
        self.state = kw.get("state", "preflight")
        self.phase = kw.get("phase", "")
        self.phase_since = kw.get("phase_since", kw.get("since", time.time()))
        self.detail = kw.get("detail", "")
        self.created = kw.get("created", time.time())
        self.pid = kw.get("pid")
        self.instance = kw.get("instance")
        self.blocks = kw.get("blocks") or []
        self.security_sandbox_rev = kw.get("security_sandbox_rev", 0)
        self.attest = kw.get("attest")
        self.rc = kw.get("rc")
        self.origin = kw.get("origin", "gui")
        self.claude_session = kw.get("claude_session")
        self.gitlab = kw.get("gitlab") or []
        self.github = [x for x in kw.get("github") or [] if isinstance(x, str) and x]
        self.profile = kw.get("profile")
        self.hidden = kw.get("hidden", False)
        later = kw.get("later")
        self.later = float(later) if isinstance(later, (int, float)) and not isinstance(later, bool) and later > 0 else 0.0
        self.tracks_off = kw.get("tracks_off") is True
        self.seen_since = 0.0   # the `since` of the finished turn somebody looked at (mobilepush.py); not saved
        self.notice = kw.get("notice", "")
        self.handed: dict | None = None   # hostenv.py: the values themselves, during a start only - never a FIELD
        self.handed_env = [x for x in kw.get("handed_env") or [] if isinstance(x, str)]
        self.handed_warning = str(kw.get("handed_warning") or "")[:200]
        self.storage_error = str(kw.get("storage_error") or "")[:200]
        self.log_error = str(kw.get("log_error") or "")[:200]
        self.storage_retry = 0.0
        self.storage_dirty = bool(self.storage_error)
        self.questions = [q for q in (kw.get("questions") or [])[:8] if isinstance(q, dict)
                          and isinstance(q.get("id"), str) and isinstance(q.get("text"), str)
                          and isinstance(q.get("ts"), (int, float)) and math.isfinite(q["ts"])] \
            if isinstance(kw.get("questions"), list) else []
        self.task_sent = kw.get("task_sent", False)
        self.task_held = bool(kw.get("task_held", False))
        self.compact_first = kw.get("compact_first") is True
        cw = kw.get("compact_wait")
        self.compact_wait = float(cw) if isinstance(cw, (int, float)) and not isinstance(cw, bool) and math.isfinite(cw) else 0.0
        n = kw.get("compactions", None if "state" in kw or kw.get("agent") == "codex" else 0)   # a stored record without it: not known
        self.compactions = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None
        ca = kw.get("compacted_at")
        self.compacted_at = float(ca) if isinstance(ca, (int, float)) and not isinstance(ca, bool) and math.isfinite(ca) else 0.0
        self.network = kw.get("network") or {}
        self.watch = kw.get("watch") or []
        self.coverage = kw.get("coverage") or []
        self.excludes = kw.get("excludes") or []
        self.mount_roots = kw.get("mount_roots") or []
        # "session": its own ~/.claude (default) · "host": the host's ~/.claude (policy claude_dir=host)
        # · "none": a Codex session - no ~/.claude at all, its box is ~/.piper as with "host"
        self.claude_mode = kw.get("claude_mode") or "session"
        self.since = kw.get("since") or self.created
        self.issue = kw.get("issue") if isinstance(kw.get("issue"), dict) else None
        self.turns = kw.get("turns") or []
        self.review_pending = bool(kw.get("review_pending"))
        self.review_summary = kw.get("review_summary") or {}
        self.reverts = kw.get("reverts") or []
        self.revert_note = kw.get("revert_note") or ""
        self.turn_failures = kw.get("turn_failures") if isinstance(kw.get("turn_failures"), list) else []
        self.turn_action_lock = threading.RLock()
        self.parent = kw.get("parent") or None
        self.handoff = kw.get("handoff") if isinstance(kw.get("handoff"), dict) else None
        self.handoff_notify = [x for x in kw.get("handoff_notify") or [] if isinstance(x, str)]
        self.idle = bool(kw.get("idle"))
        self.pending_input = kw.get("pending_input") if isinstance(kw.get("pending_input"), dict) else {}
        agents = kw.get("subagents")
        self.subagents = {k: v[:80] for k, v in list(agents.items())[:256]
                          if isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", k) and isinstance(v, str)} \
            if isinstance(agents, dict) else {}
        tasks = kw.get("background_tasks")
        self.background_tasks = {k: v for k, v in list(tasks.items())[:256]
                                 if isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,160}", k)
                                 and v in ("shell", "monitor")} if isinstance(tasks, dict) else {}
        detail = kw.get("background_detail")
        self.background_detail = {k: {"label": common.scrub(" ".join(common.no_bidi(v["label"]).split()))[:80],
                                      "since": float(v["since"])}
                                  for k, v in list(detail.items())[:256]
                                  if k in self.background_tasks and isinstance(v, dict) and isinstance(v.get("label"), str)
                                  and isinstance(v.get("since"), (int, float)) and not isinstance(v.get("since"), bool)
                                  and math.isfinite(v["since"])} if isinstance(detail, dict) else {}
        prog = kw.get("progress")
        valid = isinstance(prog, dict) and all(isinstance(prog.get(k), int) and not isinstance(prog.get(k), bool)
                                               for k in ("done", "total")) \
            and 0 <= prog["done"] <= prog["total"] <= 200 and prog["total"] > 0 and isinstance(prog.get("step") or "", str)
        self.progress = {"done": prog["done"], "total": prog["total"],
                         "step": common.scrub(" ".join(common.no_bidi(prog.get("step") or "").split()))[:80],
                         "src": "line" if prog.get("src") == "line" else "todo",
                         "since": float(prog["since"]) if isinstance(prog.get("since"), (int, float))
                         and not isinstance(prog.get("since"), bool) and math.isfinite(prog["since"]) else 0.0} if valid else {}
        self.closable = kw.get("closable") if isinstance(kw.get("closable"), bool) else None
        reason = kw.get("closable_reason") if self.closable is False and isinstance(kw.get("closable_reason"), str) else ""
        self.closable_reason = common.scrub(" ".join(common.no_bidi(reason).split()))[:digest.CLOSABLE_REASON_MAX]
        at = kw.get("closable_at")   # the time of the answer that carried the line (the context panel's "4 min ago")
        self.closable_at = float(at) if self.closable is not None and isinstance(at, (int, float)) and not isinstance(at, bool) and at > 0 else 0
        since = kw.get("background_since")
        self.background_since = float(since) if isinstance(since, (int, float)) and not isinstance(since, bool) and math.isfinite(since) else 0.0
        self.unlock = {k: True for k in UNLOCKS if (kw.get("unlock") or {}).get(k) is True} \
            if isinstance(kw.get("unlock"), dict) else {}
        self.approvals = sorted({x for x in kw.get("approvals", []) if isinstance(x, str)}) \
            if isinstance(kw.get("approvals"), list) else []
        self.gitlab_extra = [x for x in kw.get("gitlab_extra") or [] if isinstance(x, str) and x]
        self.issue_projects = [x for x in kw.get("issue_projects") or [] if isinstance(x, str) and x in self.gitlab]
        # Older metadata did not distinguish automatic scopes from human grants. Reconfirm those
        # once when cards are on; explicit general session approvals below remain authoritative.
        self.gitlab_auto_extra = [x for x in kw.get("gitlab_auto_extra", self.gitlab_extra) or [] if x in self.gitlab_extra]
        self.opts = {k: True for k in START_OPTS if (kw.get("opts") or {}).get(k) is True} \
            if isinstance(kw.get("opts"), dict) else {}
        self.notif_ts = float(kw.get("notif_ts") or 0.0) if isinstance(kw.get("notif_ts"), (int, float)) else 0.0
        self.stop_ts = float(kw.get("stop_ts") or 0.0) if isinstance(kw.get("stop_ts"), (int, float)) else 0.0
        activity_ts = kw.get("activity_ts")
        self.activity_ts = float(activity_ts) if type(activity_ts) in (int, float) and math.isfinite(activity_ts) and activity_ts >= 0 else 0.0
        self.layout = kw.get("layout") if kw.get("layout") in LAYOUTS else "piper"
        self.hole_home = kw.get("hole_home") or common.REAL_HOME
        self.hole_legacy = bool(kw.get("hole_legacy", False))
        self.hole_cli_approvals = bool(kw.get("hole_cli_approvals"))
        self.runtime = directruntime.validate(kw.get("runtime"))
        self.agent = kw.get("agent") if kw.get("agent") in AGENTS else "claude"
        model = kw.get("model")
        self.model = model if isinstance(model, str) and common.MODEL_RX.fullmatch(model) else ""
        self.host_claude = bool(kw.get("host_claude"))
        self.host_codex = bool(kw.get("host_codex"))
        self.rebuild = bool(kw.get("rebuild"))
        self.interrupted = kw.get("interrupted") if isinstance(kw.get("interrupted"), dict) else None
        self.transfer = kw.get("transfer") if isinstance(kw.get("transfer"), dict) else None
        self.moved = kw.get("moved") if isinstance(kw.get("moved"), dict) else None
        self.transferred_from = kw.get("transferred_from") if isinstance(kw.get("transferred_from"), dict) else None
        self.delegated_from = kw.get("delegated_from") if isinstance(kw.get("delegated_from"), dict) else None
        # runtime only
        self.ev_live = False   # _events caught up with the hook file: what it reads now is written now
        self.permission_ts = 0.0   # Claude's own permission dialog put the session into attention (replay restores it)
        self.permission_watch = 0.0   # the permission_ts whose dialog is watched on the terminal screen
        self.permission_raw = b""     # terminal bytes of that watch (PERMISSION_TAIL)
        self.permission_seen = False  # the dialog itself was seen: without it the screen never clears anything
        self.permission_clear = 0.0   # monotonic: since when the main screen stands after the dialog
        self.permission_sub = False   # the watch subscribed this session's terminal output itself
        self.permission_seed = 0      # bytes still to come of the screen as it stood when the watch began
        self.activity_event = ""   # fixed lifecycle category of the last classification hint
        self.screen_wait = False   # ready with no task: the screen is watched until Claude's prompt is up
        self.turn_q: list = []
        self.turn_busy = False
        self.turn_seen = 0.0
        self.fsedits: deque = deque(maxlen=workbench.FSEDITS_MAX)   # {path, ts} the agent edited
        self.fsedit_seq = 0       # ... bumped per edit event; /api/state "fsedit" (Workbench.fsedit_state)
        self.fsedit_unknown = 0   # ... the seq of the last edit whose file is not known
        self.agent_wt = kw.get("agent_wt") if isinstance(kw.get("agent_wt"), str) \
            and projects.WORKTREE_RX.match(kw["agent_wt"]) else ""   # ... the linked worktree its edits last landed in
        self.snap_lock = threading.Lock()
        self.text = ""            # stripped startup output, until attestation
        self.trust_seen = False
        self.qscan = None         # _last_question: (the text it describes, rescan from, last question) - never saved
        self.dialog_done = False  # _screen: the keys that answered a startup dialog were cleared
        self.git_note = ""        # _preflight: why git cannot write in this sandbox (told the agent)
        self.settings = kw.get("settings") or {}
        self.texts = kw.get("texts") or {}
        self.events_off = 0
        self.codex_permissions: dict[str, int] = {}   # rebuilt by replaying hooks, never stores tool arguments
        self.codex_review: dict = {}   # own rollout cursor and reviewer only; never transcript text
        self.events_lock = threading.Lock()   # _events reads at events_off and moves it: one reader at a time (N9);
        # taken before s.lock (_fsedit_event), never while s.lock / cancel_lock / Manager.lock is held
        self.cancel = False       # Stop before hole was spawned: _start ends at its next step
        self.provider_requests = {}   # in-flight calls to a laptop, never restored
        self.request_run = secrets.token_hex(16)   # local worker identity, invalidated on Stop/exit and on retry
        self.cancel_lock = threading.Lock()   # stop() vs _start's pid assignment
        self.stop_first = 0.0     # _stop_nudge: when this process was first signalled to stop
        self.stop_kick = 0.0      # ... and last (0: not yet, e.g. found stopping after a piperd restart)
        self.stop_attached = False   # stopped while the agent ran: hole is attached, TERM is not dropped
        self.resume = kw.get("resume") or ((self.fork_from or {}).get("conversation") if self.fork_pending else None)
        self.lock = threading.Lock()
        self.hook_problems: list[str] = []   # guard.hook_problems of this start (diagnostics only)
        self.agent_log: threading.Thread | None = None   # _capture_agent_log of this start
        self.handoff_sending = False
        self.track_asked = False                     # tracks: the agent reported a question itself in this turn
        self.scribe_queue: list[dict] = []           # ... closing messages waiting for the scribe (trackscribe.py)
        self.scribe_replay: dict | None = None       # only the last replayed reply can be recovered
        self.scribe_busy = False
        self.scribe_seen = str(kw.get("scribe_seen") or "")
        self.scribe_seen_at = 0.0                    # retrying an older reply must not replace the newest digest
        self.answers: dict[str, dict] | None = None  # tracks: the user's answers to hand over; None = ask the log
        self.answers_offered: set[str] = set()       # ... those lying in the box for the agent's hook
        self.answers_typed: set[str] = set()         # ... those the terminal got before the log could be written
        self.answers_off = False                     # ... Tracks is off here, and nothing is left in the box
        self.answers_next = 0.0                      # ... not looked at before (monotonic)
        self.answers_lock = threading.Lock()         # taken before turn_action_lock and lock
        self.hold = Manager.HOLD_SUBMIT_TEXT if self.task_held else ""   # 9.12: automatic text waits for the human's half-written prompt
        self.hold_try = 0.0       # the last check of it (the poll loop retries every 2 s)
        for name in ("submit_at", "clear_at"):
            value = kw.get(name, 0.0)
            setattr(self, name, float(value) if isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value) and 0 <= value <= time.time() else 0.0)
        self.gui_sent_at = 0.0    # the human's "Send" from the card / Composer (send())
        self.tty = 0              # a native terminal is attached (`piper attach`; ptyhost's count)
        self.tty_used = self.origin == "tty"   # ... or was, in this piperd's life: it gets desktop notifications
        self.desk_state = ""      # the state its last desktop notification was about

    @property
    def dir(self) -> str:
        return os.path.join(common.SESSIONS_DIR, self.id)

    @property
    def hole_settings(self) -> str:
        """Trusted global settings for this start; outside every sandbox mount."""
        return (os.path.join(self.hole_dir, "settings.json") if self.hole_legacy else
                os.path.join(self.dir, "hole-settings.json"))

    @property
    def hole_dir(self) -> str:
        """Hole's registry, trust, temporary mounts and logs for this session's HOME."""
        return os.path.join(self.hole_home, ".hole")

    @property
    def cfg(self) -> str:
        return os.path.join(self.dir, "claude")

    @property
    def box(self) -> str:
        """Host dir of Piper's pieces (mailbox, events, drop, MCP server)."""
        return self.cfg if self.claude_mode == "session" else os.path.join(self.dir, self.names["dir"])

    @property
    def names(self) -> dict:
        return LAYOUTS[self.layout]

    @property
    def claude_src(self) -> str:
        """Host dir that is the sandbox's ~/.claude (transcripts for the digest)."""
        if self.claude_mode == "none":
            return self.codex_home   # Codex rollouts (validate_conversation), the real ~/.codex under codex_dir=host
        return self.cfg if self.claude_mode == "session" else os.path.join(common.REAL_HOME, ".claude")

    @property
    def codex_dir(self) -> str:
        """A Codex session's own CODEX_HOME (codexcfg), the sandbox's ~/.codex."""
        return os.path.join(self.dir, "codex")

    @property
    def codex_home(self) -> str:
        """Host dir mounted as the sandbox's ~/.codex: its own, or the real one (codex_dir=host) - for a Codex
        session and for a Claude session's Codex subagent alike."""
        return os.path.join(common.REAL_HOME, ".codex") if self.host_codex else self.codex_dir

    def to_json(self) -> dict:
        return {k: getattr(self, k) for k in self.FIELDS}

    def save(self) -> None:
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        write_json(os.path.join(self.dir, "meta.json"), self.to_json())

    def save_activity(self) -> None:
        """Keep live state hints flowing when history cannot be written; retry without new hooks.

        Explicit user mutations still use save() and report their failure to the caller.
        Only background activity is best effort, with a visible, non-sensitive warning.
        """
        with self.lock:
            if self.storage_dirty and time.monotonic() < self.storage_retry:
                return
            self.storage_error = ""
            try:
                self.save()
            except OSError:
                self.storage_error = "Session history could not be saved. Check disk space and permissions."
                self.storage_dirty = True
                self.storage_retry = time.monotonic() + 5
            else:
                self.storage_dirty = False


def _unseen_warnings(preview: str, message: str, unshown: list[str]) -> list[str]:
    """What a commit's card cannot show the human in full; any of it makes the commit wait for their Allow."""
    masked = [gitops._commit_path(p.partition("\n")[0]) for p in sorted(gitops._patch_set(preview))
              if p.startswith("diff --git ") and gitlab.scrub_text(p) != p]
    if not masked and gitlab.scrub_text(preview) != preview:
        masked = ["its inputs"]
    if gitlab.scrub_text(message) != message:
        masked.append("the commit message")

    def names(items):
        shown = [n if n.isprintable() else json.dumps(n) for n in items[:3]]   # a name never adds a line to the card
        return ", ".join(shown) + (" and %d more" % (len(items) - 3) if len(items) > 3 else "")
    return (["possible secrets are masked below (%s) - verify locally before allowing" % names(masked)] if masked else []) + (
        ["content too large or not text is not shown (%s) - verify locally before allowing" % names(unshown)] if unshown else [])


class Manager(*extensions.mixins(), hostrun.HostRun, quietwindow.QuietWindows, stackreap.StackReap, workbench.Workbench, inbox.Inbox, issuestate.IssueState, lineconductor.LineConductor, lineevents.LineEvents, linesched.LineScheduler, linelap.LineParts, linedeploy.LineDeploy, linerun.LineRunner, lines.Lines, lead.Lead, leadwork.LeadWork, prodcheck.ProdCheck, timesheet.Timesheet,
              trackscribe.TrackScribe, trackview.TrackView, feed.Feed, httpclient.HttpRunner, dbtools.DbTools, transfer.Transfers, delegation.Delegations):
    def __init__(self, connect_fn=None, *, background: bool = True):
        """background=False initializes state without connecting or starting services.

        connect_fn(on_event, on_close) -> PtyClient; default: the ptyhost socket in $PIPER_HOME."""
        self._background_enabled = background
        self._stop_event = threading.Event()
        self._service_lock = threading.RLock()
        self._services: list[threading.Thread] = []
        self._connect_fn = connect_fn or (lambda on_event, on_close: connect(
            common.PTY_SOCK, on_event=on_event, on_close=on_close))
        self.sessions: dict[str, Session] = {}
        self.pending: dict[str, dict] = {}
        self._late_cards: dict[str, dict] = {}    # unanswered cards still answerable (LATE_CARD_S); no thread waits
        self._late_grants: dict[str, tuple] = {}  # fingerprint of an allowed late card -> (expiry, session); used once
        self._gl_read_asks: dict[tuple, dict] = {}   # (session, GitLab project) -> the one card being asked
        self.lock = threading.RLock()
        # Serialize shared agent/trust preparation until hole has loaded it. Each session has its own
        # HOLE_SETTINGS_FILE, so its Maven includes cannot be replaced by another start.
        self._spawn_lock = threading.Lock()
        self._spawn_owner: str | None = None   # the session id holding it
        self._image_starts: set[str] = set()   # under self.lock, before a Hole process has a pid
        self._mail_busy: set[str] = set()
        self.version = 0
        self.pty: PtyClient | None = None
        self.policy = guard.load_policy(common.POLICY_FILE)
        gitops.FAIL_CLOSED = bool(self.policy.get("git_fail_closed"))
        self._files_cache: dict = {}   # GUI quick open: project key -> {all: (time, files)}
        self._conv_cache: dict = {}    # session id -> ((transcript, mtime), conversation)
        self._conv_cache_sizes: dict = {}
        self._conv_lock = threading.Lock()
        self._board_lock = threading.Lock()
        self._board_cache: dict = {}
        self._board_rollouts: dict = {}  # per visible native session: version + short card strings/totals
        self._board_busy = False
        self._board_due = 0.0
        self._board_requested: dict[str, float] = {}
        self._board_last_git: set[str] = set()
        self._conversation_index = None
        self._conversation_lock = threading.Lock()
        self._switch_lock = threading.Lock()   # 9.140: switch_agent's in-flight sources
        self._switching: set[str] = set()
        self._background_cache: dict = {}   # per-session transcript cursor and IDs, never commands/output
        self._codex_progress_cache: dict = {}   # session id -> (source, rollout path, stat + pattern key)
        self._closable_cache: dict = {}   # session id -> (source, transcript path, stat key); never message text
        self._question_cache: dict = {}   # explicit Codex questions, bounded incremental rollout reader
        self._activity_cache: dict = {}   # own native lifecycle cursors; never transcript text
        self._title_cache: dict = {}   # native rename cursors (Claude transcript / Codex session index)
        self._git_count: dict = {}     # session id -> (time, changed files)
        self._roots: dict | None = None   # repo_top: project realpath -> recorded root ("" = none)
        self._roots_audited: dict = {}      # project -> the last audited answer (_audit_once)
        self._roots_lock = threading.RLock()   # worktree renewal checks the guard, which reads the roots
        self._tree_views: dict = {}   # git_view: `<sid>~<name>` -> TreeView
        self._tree_views_lock = threading.Lock()
        self._stack_mode_lock = threading.Lock()
        self._interrupted_lock = threading.Lock()   # 9.141: interrupted.json (boot + the notice seen)
        self._server_blobs: set[tuple[str, str]] = set()   # (GitLab project, blob oid) found there - _on_server
        self._guard: dict | None = None    # _git_guard: common dir -> baseline (git-guard.json)
        self._guard_sig: dict = {}          # (common dir, git dir) -> the signature last found clean
        self._guard_live: set = set()       # common dirs a sandbox could write at the last check
        self._guard_lock = threading.RLock()
        self._wb_init()                # 9.7 workbench state (workbench.py)
        self._inbox_init()             # 9.8 GitLab inbox (inbox.py)
        self._prod_init()              # 9.12 C morning production check (prodcheck.py)
        self._ts_init()                # 9.12 A timesheet (timesheet.py)
        self._feed_init()              # 9.14 Feed, off by default (feed.py)
        self._http_init()              # .http runs on the host (httpclient.py)
        self._db_init()                # databases (dbtools.py)
        self.hosts = hostterm.HostTerminals(lambda: self.pty, self.bump, lambda: features.on("host"))   # W2 host shells (D10: a module)
        # ptyclient delivers events on its reader thread, which must never block on a
        # pty.call (the reply would arrive on that same thread) - so events are queued.
        self._events_q: queue.Queue = queue.Queue()
        self._watch_stop = threading.Event()
        self._watch_thread: threading.Thread | None = None
        self._quiet_init()
        self._reap_init()              # stacks a session started: stopped at its end (stackreap.py)
        self._transfer_init()
        self._delegation_init()
        self.gui_polled_at = time.time()
        self.gui_visible_at = 0.0
        self.mm = mattermost.Notifier(self)
        self.prod_notifiers.append(self._prod_to_mm)
        extensions.call("init", self)   # 9.150: an extension's own state
        if background:
            try:
                self._load()
                self._start_service(self._event_loop, "piper-pty-events")
                self._connect()
                self._start_service(self._poll_loop, "piper-poll")
                if not extensions.LOCAL_MVP:
                    self._transfer_resume()   # "Move to server" continues after its last finished phase
                self._sync_watch()
                self._start_service(self._startup_progress_loop, "piper-start-progress")
                self._start_service(self._startup_upkeep, "piper-upkeep")
                self._start_service(self._guard_loop, "piper-gitguard")
                if not extensions.LOCAL_MVP:
                    self._db_start_reaper()
                    self._inbox_start_thread()
                    self._prod_start_thread()
                    self.mm.start()
                    self._feed_start_thread()
                    self._lead_wake()
                    self._lines_wake()   # open lines go on after a restart; nothing while Lines are off
                self._reap_start_thread()
                extensions.call("start", self)
            except BaseException:
                self.close()
                raise

    def _start_service(self, target, name: str, args=()):
        """Register background work before starting it; close excludes subsequent starts."""
        with self._service_lock:
            if not self._background_enabled or self._stop_event.is_set():
                return None
            def run():
                try:
                    target(*args)
                finally:
                    with self._service_lock:
                        self._services.remove(threading.current_thread())
            t = threading.Thread(target=run, name=name, daemon=True)
            self._services.append(t)
            t.start()
            return t

    def close(self, timeout: float = 10.0) -> None:
        """Stop this manager's services and connections, preserving the independent PTY host."""
        with self._service_lock:
            self._stop_event.set()
            self._watch_stop.set()
            self._events_q.put(None)
        linerun.stop_commands()   # a build piperd runs itself ends with it
        self.mm.close()
        if self.pty is not None:
            self.pty.close()
        deadline = time.monotonic() + timeout
        with self._service_lock:
            threads = list(self._services)
        for t in threads:
            if t is not threading.current_thread():
                t.join(max(0, deadline - time.monotonic()))
        for w in list(self._db_workers.values()):
            w.kill()
        alive = [t.name for t in threads if t.is_alive() and t is not threading.current_thread()]
        if alive:
            raise RuntimeError("manager services did not stop: " + ", ".join(alive))

    # ------------------------------------------------------------ plumbing
    def bump(self) -> None:
        with self.lock:
            self.version += 1

    def _connect(self) -> None:
        client = self._connect_fn(self._events_q.put, self._on_pty_close)
        with self._service_lock:
            if self._stop_event.is_set():
                client.close()
                return
            self.pty = client
        targets = self.hosts.reconcile_targets()
        alive = {s["id"]: s for s in client.call("list")["sessions"]}
        self.hosts.reconcile(alive, targets=targets, client=client)
        rebooted = self._boot_changed()
        for s in list(self.sessions.values()):
            info = alive.get(s.id)
            if info:
                s.tty = int(info.get("tty") or 0)   # ptyhost v8; an older one has no TTY clients
                s.tty_used = s.tty_used or bool(s.tty)
                s.log_error = str(info.get("log_error") or "")[:200]
            if info and info["alive"]:
                s.pid = s.pid or info.get("pid")   # piperd died between spawn and saving the pid
                if s.state in ("spawning", "starting", "trust"):
                    # piperd restarted mid-start: re-read the whole output to find the phase
                    s.text, s.trust_seen = "", False
                    self.pty.call("subscribe", id=s.id, **{"from": 0})
                    continue
                if self._task_pending(s) and s.state in ("attesting", "ready", "attention"):
                    # the task is not typed yet: re-read the screen to know when it can be
                    s.text = ""
                    self.pty.call("subscribe", id=s.id, **{"from": 0})
                    if s.state == "attesting":
                        self._reattest(s)
                    continue
                if s.runtime == "direct":
                    # Native login failures can appear during any turn, including
                    # after a controller update. Keep future output, without replaying
                    # old error messages over the persisted activity state.
                    self.pty.call("subscribe", id=s.id, **{"from": info.get("bytes", 0)})
                    continue
                # past the start piperd needs only the exit event, never the output stream
                # (a stream nobody reads would fill ptyhost's per-client buffer)
                self.pty.call("subscribe", id=s.id, data=False)
                if s.state == "attesting":
                    self._reattest(s)
                elif s.state in ("stopping",) or s.detail == "ptyhost connection lost":
                    s.detail = ""
                    s.save()
            elif s.state in ACTIVE and info and info.get("rc") is not None:
                # ptyhost ran on and kept its exit code: the process ended while piperd was away (killed by
                # hand, crashed) - its normal exit, not a session a restart lost
                notes.drop_access(self, s)   # as below: the process is gone (_on_exit saves)
                try:
                    self._on_exit(s, info["rc"])
                except Exception as e:  # noqa: BLE001 - one session's exit never stops the reconnect of the rest
                    audit({"event": "exit-on-connect-failed", "session": s.id, "error": str(e)[:300]})
                    s.state, s.rc = "exited", info["rc"]
                    s.save()
            elif s.state in ACTIVE:
                was = s.state
                s.state = "exited"
                notes.drop_access(self, s)   # the process is gone: its Notes grant too (saved below)
                s.detail = ("lost (computer restarted)" if rebooted else "lost (ptyhost restarted)") if s.pid \
                    else "start interrupted (piperd restarted)"
                # 9.141: what it was doing, for the queue's Interrupted section and the one-time restore card;
                # a session the user was stopping, a hidden one and the Global agent / production check are not offered
                if was != "stopping" and s.kind == "project" and not s.hidden:
                    s.interrupted = {"at": time.time(), "was": was,
                                     "cause": "reboot" if rebooted else "ptyhost" if s.pid else "piperd",
                                     "resumes": self._resumable(s)}
                s.save()
        self.bump()

    def _boot_changed(self) -> bool:
        """9.141: True when the machine booted since the last connect (common.boot_id differs from the one
        stored then); the current boot is stored either way. Unknown boots never count as a restart."""
        boot = common.boot_id()
        with self._interrupted_lock:
            rec = read_json(common.INTERRUPTED_FILE, {})
            rec = rec if isinstance(rec, dict) else {}
            prev = rec.get("boot")
            if boot and prev != boot:
                try:
                    write_json(common.INTERRUPTED_FILE, dict(rec, boot=boot))
                except OSError as e:
                    audit({"event": "interrupted-store-failed", "error": str(e)})
        return bool(boot and isinstance(prev, str) and prev and prev != boot)

    def _resumable(self, s: Session) -> bool:
        """Continue (retry) of this exited session resumes its conversation; False = it starts again with its task."""
        if not s.claude_session or not self._has_transcript(s, s.claude_session):
            return False
        # _start drops a resume across the stricter switch to per-session dirs (retry says it is lost)
        return not (s.agent != "codex" and s.claude_mode == "host" and self.claude_dir() == "session" or
                    s.agent == "codex" and s.host_codex and self.codex_dir() != "host")

    START_PHASES = frozenset({"preflight", "preparing", "spawning", "trust", "starting", "attesting"})

    def starting(self) -> int:
        """9.172: sessions still in their start (preflight .. attesting) - a self-restart now would cut one off."""
        with self.lock:
            return sum(1 for s in self.sessions.values() if s.state in self.START_PHASES)

    def update_busy(self, quiet_for: float) -> str:
        """Why an automatic Piper update must wait ("" = piperd is quiet): a session starting, an agent working
        (its turn, a subagent or a background task), any session activity in the last `quiet_for` seconds, or an
        active quiet window. piperd restarts after it; the PTYs and the sessions keep running."""
        now = time.time()
        with self.lock:
            rows = list(self.sessions.values())
        for s in rows:
            if s.state in self.START_PHASES or s.state == "stopping":
                return "a session is starting or stopping"
            if s.state == "working" or (s.state in RUNNING and (s.subagents or s.background_tasks)):
                return "an agent is working"
            if s.state in RUNNING and now - (s.since or 0) < quiet_for:
                return "a session was active recently"
        try:
            if (self.quiet.snapshot() or {}).get("active"):
                return "a quiet window is active"
        except AttributeError:
            pass
        return ""

    def interrupted_notice(self) -> dict | None:
        """9.141 /api/state `interrupted_notice`: the sessions a restart interrupted that the GUI has not offered
        yet - {id, cause, at, limit, seen, sessions: [{id, title, project, was, at, resumes, issue}]}; id = the newest
        mark's time, POST seen with it and only a later interruption opens it on its own again (seen: the section's
        Restore… still offers it). Handoff children follow their parent."""
        with self.lock:
            marked = [s for s in self.sessions.values() if s.interrupted and s.state == "exited" and not s.hidden
                      and s.kind == "project" and not s.parent]
        if not marked:
            return None
        newest = max(float(s.interrupted.get("at") or 0) for s in marked)
        with self._interrupted_lock:
            seen = read_json(common.INTERRUPTED_FILE, {})
        shown = isinstance(seen, dict) and isinstance(seen.get("seen"), (int, float)) and seen["seen"] >= newest
        last = max(marked, key=lambda s: float(s.interrupted.get("at") or 0))
        return {"id": newest, "cause": last.interrupted.get("cause") or "ptyhost", "at": newest,
                "limit": self.max_sessions(),   # the card offers only the free slots (_check_limit: no queue)
                "seen": shown,
                "sessions": [{"id": s.id, "title": s.title, "project": s.project, "issue": s.issue,
                              "was": s.interrupted.get("was"), "at": s.interrupted.get("at"),
                              "since": s.since, "resumes": bool(s.interrupted.get("resumes"))}
                             for s in sorted(marked, key=lambda x: -(x.since or x.created))]}

    def interrupted_seen(self, notice_id) -> dict:
        """The GUI showed the card (once, whichever tab or device opened it first)."""
        if not isinstance(notice_id, (int, float)) or isinstance(notice_id, bool) or not math.isfinite(notice_id):
            raise ValueError("seen must be the notice id")
        with self._interrupted_lock:
            rec = read_json(common.INTERRUPTED_FILE, {})
            rec = rec if isinstance(rec, dict) else {}
            write_json(common.INTERRUPTED_FILE, dict(rec, seen=max(float(notice_id), float(rec.get("seen") or 0))))
        self.bump()
        return {"ok": True}

    def interrupted_dismiss(self, ids) -> dict:
        """Dismiss: the marks go (the sessions stay among the ended ones); ids = a list, or "all"."""
        if ids != "all" and not (isinstance(ids, list) and all(isinstance(x, str) for x in ids)):
            raise ValueError('ids must be a list of session ids or "all"')
        n = 0
        with self.lock:
            for s in self.sessions.values():
                if s.interrupted and (ids == "all" or s.id in ids):
                    s.interrupted = None
                    s.save()
                    n += 1
        audit({"event": "interrupted-dismiss", "sessions": n})
        self.bump()
        return {"dismissed": n}

    def _on_pty_close(self) -> None:
        if self._stop_event.is_set():
            return
        # The control connection dropped. Either ptyhost died (its sandboxes with it) or only
        # this connection did: _connect() after reconnecting asks ptyhost which sessions are
        # alive and marks only the others exited.
        for s in list(self.sessions.values()):
            if s.state in ACTIVE:
                s.detail = "ptyhost connection lost"
        self.bump()
        self._start_service(self._reconnect, "piper-reconnect")

    def _reconnect(self) -> None:
        # never give up: marking the sessions exited while ptyhost (and its sandboxes) may be
        # alive would hide them; a successful reconnect lists what is really alive
        for i in itertools.count():
            if self._stop_event.wait(0.5 if i < 50 else 5):
                return
            try:
                self._connect()
                return
            except (OSError, PtyHostError):
                if i == 50:
                    for s in list(self.sessions.values()):
                        if s.state in ACTIVE:
                            s.detail = "ptyhost unreachable - retrying"
                    self.bump()

    def _load(self) -> None:
        for meta in glob.glob(os.path.join(common.SESSIONS_DIR, "*", "meta.json")):
            data = read_json(meta, {})   # a broken one is reported (and kept as .corrupt) there
            if not isinstance(data, dict) or not data.get("id"):
                sid = os.path.basename(os.path.dirname(meta))
                if not re.fullmatch(r"[0-9a-f]{8}", sid):
                    continue
                # listed, not skipped: its hole may still run in ptyhost - Stop / Remove from list stay possible
                data = {"id": sid, "project": "?", "state": "error", "layout": "piper",
                        "detail": "meta.json was broken (kept as meta.json.corrupt) - stop it if it runs, then remove it"}
            try:
                # An intermediate piperd may have pinned HOME for an old, still-running Hole.
                # Only a 2.4+ start wrote the explicit per-session settings document.
                legacy = data.get("hole_home", common.HOLE_HOME) != common.REAL_HOME and not os.path.isfile(
                    os.path.join(os.path.dirname(meta), "hole-settings.json"))
                s = Session(**dict({"layout": "orch", "hole_home": common.HOLE_HOME,
                                    "hole_legacy": legacy}, **data))
                # Missing layout: before the rename. Missing hole_home: the isolated HOME before 15.41.
            except TypeError:
                continue
            self.sessions[s.id] = s
        self._repair_foreign_prompt_links()

    @staticmethod
    def _prompt_labels(s: Session) -> dict:
        prompts = [str(t.get("prompt") or "").strip() for t in s.turns
                   if t.get("human") is not False and not str(t.get("prompt") or "").lstrip().startswith("<task-notification>")]
        prompts = [p for p in prompts if p]
        return {"first_prompt": (s.task.strip() or (prompts[0] if prompts else ""))[:400],
                "last_prompt": (prompts[-1] if prompts else s.task.strip())[:400]}

    def list(self) -> list[dict]:
        with self.lock:
            rows = [({k: getattr(s, k) for k in Session.LISTED}, s)
                    for s in sorted(self.sessions.values(), key=lambda x: x.created) if not s.hidden and not s.id.startswith("provider-")]
            grants = read_json(APPROVAL_GRANTS_FILE, [])
        # One consistent snapshot per response; the next response rereads both.
        branches = {}
        for _, s in rows:
            key = (s.kind, s.path)
            if key not in branches:
                branches[key] = self._branch(s)
        return [dict(row, **self._prompt_labels(s), snapshot_error=common.snapshot_error(s.turns),
                     approval_grants=self.approval_grants(s, grants=grants), branch=branches[(s.kind, s.path)], hold=s.hold if s.state in ACTIVE else "",   # an ended one has no prompt
                     input_run=s.request_run, input_hold=self.input_hold(s), tty=s.tty,   # attached in a native terminal, which sizes the PTY
                     **({"fsedit": f} if (f := self.fsedit_state(s)) else {}),   # files the agent edited
                     **({"agent_worktree": w} if (w := self.agent_worktree_state(s)) else {}),   # where it edits now
                     repo=self.recorded_repo(os.path.realpath(s.path)) if s.kind == "project" and s.path else None,   # the GUI's issue / PR links
                     alive=s.state in ACTIVE,   # `piper attach` picks from these
                     at_prompt=self._istate_at_prompt(s)) for row, s in rows]   # piperd may type into it (follow-up, issue status)   # file reads: outside the lock

    def _branch(self, s: Session) -> str:
        """The checkout's branch from its RECORDED git dir (repo_top) - never from a .git the
        sandbox could have planted in the project, and without running git; "" until recorded."""
        if s.kind != "project" or not s.path:
            return ""
        with self._roots_lock:
            if self._roots is None:
                self._roots = read_json(REPO_ROOTS_FILE, {})
            rec = self._roots.get(os.path.realpath(s.path))
        return gitops.head_branch(rec["gitdir"]) if isinstance(rec, dict) and rec.get("gitdir") else ""

    def reload_policy(self) -> None:
        """policy.json changed in Settings (9.13): new sessions and the L5 watcher use it."""
        prior_policy = dict(getattr(self, "policy", None) or {})
        prior_ask = prior_policy.get("ask")
        prior_masking = (getattr(self, "policy", None) or {}).get("db_masking") is not False
        policy = guard.load_policy(common.POLICY_FILE)
        if prior_policy.get('worktree_stack', 'main') != policy.get('worktree_stack', 'main'):
            with self._stack_mode_lock:
                self.policy = policy
                try:
                    self._sync_stack_scopes()
                except Exception:
                    self.policy = prior_policy
                    raise
        else:
            self.policy = policy
        if prior_masking != (self.policy.get("db_masking") is not False) or \
                prior_policy.get("security_strict") != self.policy.get("security_strict"):
            self._db_invalidate_agent_results()
        # Language and the progress-line pattern are presentation only: the settings-change card's session
        # grant must survive its own approved save. Every other policy change still revokes grants.
        approval_policy_changed = {k: v for k, v in prior_policy.items() if k not in PRESENTATION_KEYS} != \
            {k: v for k, v in self.policy.items() if k not in PRESENTATION_KEYS}
        if prior_ask != self.policy.get("ask") or approval_policy_changed:
            for session in getattr(self, "sessions", {}).values():
                session.approvals = []
                session.save()
            self._db_ok.clear()
            self._http_session_ok.clear()
        gitops.FAIL_CLOSED = bool(self.policy.get("git_fail_closed"))
        with self.lock:
            for pid, item in list(self.pending.items()):
                if not item["_ev"].is_set() and self.auto_ok(item["kind"], item.get("payload")):
                    # Disabling a card is not approval of an already waiting operation.
                    item["_cancelled"] = "security control disabled"
                    item["_ev"].set()
                    self.pending.pop(pid, None)
        self._sync_watch()
        self.bump()

    def rename(self, sid: str, title: str) -> None:
        s = self.get(sid)
        if s.kind == "advisor":
            raise ValueError("the Global agent cannot be renamed")
        title = " ".join(common.no_bidi(str(title)).split())
        if not title or len(title) > 200:
            raise ValueError("title must be 1..200 characters")
        title = common.scrub(title)   # L1, as in create()
        with self.lock:
            # Drain older CLI records before saving the newer GUI choice, including large histories.
            while True:
                before = self._title_cache.get(s.id, {}).get("off", 0)
                self._sync_title(s)
                if self._title_cache.get(s.id, {}).get("off", 0) <= before:
                    break
            s.title = title
            s.title_source = "manual"
            s.save()
        audit({"event": "rename", "session": s.id, "title": title})
        self.bump()

    def set_later(self, sid: str, on: bool) -> float:
        """Set a session aside without changing its process state, shared by every GUI and saved for later."""
        s = self.get(sid)
        if bool(s.later) == bool(on):
            return s.later
        s.later = time.time() if on else 0.0
        s.save()
        audit({"event": "later" if on else "later-back", "session": s.id})
        self.bump()
        return s.later

    def saw(self, sid: str, since) -> None:
        """Somebody used the GUI with this session on screen in the state that began at `since`: no push about it."""
        s = self.get(sid)
        if isinstance(since, bool) or not isinstance(since, (int, float)) or not math.isfinite(since):
            raise ValueError("since must be the session's own")
        s.seen_since = max(s.seen_since, min(float(since), s.since))   # never a state that is still to come

    def get(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if s is None or s.hidden:
            raise KeyError(sid)
        return s

    def git_view(self, sid: str):
        """get() for the Git panel and Review: `<sid>~<name>` is session sid over its checkout's linked worktree
        <name> (TreeView), validated on every request - a known worktree of the session's own project; whether
        host git may run there is repo_top's answer, as for the checkout."""
        if "~" not in str(sid):
            return self.get(sid)
        base, name = str(sid).split("~", 1)
        s = self.get(base)
        if s.kind != "project" or "@" in s.project or not projects.WORKTREE_RX.match(name) or name in (".", ".."):
            raise KeyError(sid)
        p = projects.find("%s@%s" % (s.project, name), PROJECT_PATH)
        if not p or not p.get("exists") or p.get("source") != "worktree":
            raise ValueError("worktree %s of %s is gone" % (name, s.project))
        # only the agent's own worktrees: an external one (`git worktree add ../x`) is a project of its own
        if os.path.realpath(p["path"]) != os.path.realpath(os.path.join(s.path, ".claude", "worktrees", name)):
            raise KeyError(sid)
        with self._tree_views_lock:
            v = self._tree_views.get(sid)
            if v is None or v._s is not s or v.path != p["path"]:
                v = self._tree_views[sid] = TreeView(s, name, p["path"], p["key"])
        return v

    def _set(self, s: Session, state: str | None = None, phase: str | None = None, detail: str | None = None,
             *, expected_run=None) -> str:
        retired = None
        with s.lock:
            if expected_run and s.request_run != expected_run:
                raise ValueError("The target session changed. Request a new approval.")
            if state is not None:
                if state == "stopping" or state not in ACTIVE:
                    retired, s.request_run = s.request_run, secrets.token_hex(16)
                if state != s.state:
                    s.since = time.time()
                s.state = state
                if state not in self.STARTING:
                    s.handed = None
                if state not in ACTIVE:   # "until the session ends": its Notes grant ends with it
                    notes.drop_access(self, s)
            if phase is not None:
                if phase != s.phase:
                    s.phase_since = time.time()
                s.phase = phase
            if detail is not None:
                s.detail = detail
            s.save()
            run = s.request_run
        if retired:
            self._retire_requests(s, retired)
        self.bump()
        return run

    # ------------------------------------------------------------ create
    def create(self, project_key: str, task: str = "", title: str = "", origin: str = "gui",
               issue: dict | None = None, parent: str | None = None, opts: dict | None = None,
               agent: str = "claude", _fork_source: Session | None = None, image_rebuild: bool = False,
               _switched: tuple[dict, bytes] | None = None, _replaces: Session | None = None,
               runtime: str | None = None, images: list | None = None, transfer_in: str | None = None,
               _imported: bool = False, _delegated: dict | None = None, _model: str = "",
               _require_cli_approvals: bool = False) -> Session:
        """`opts`: START_OPTS for this session - the GUI's dialog only (piperd checks the token).
        `agent`: AGENTS, the CLI hole starts - Claude for the Global agent.
        `image_rebuild`: the dialog's "Rebuild image at this start" (9.54) - reserved for this session.
        `_switched`: (switched_from, handoff document) of switch_agent (9.140) - kept host-side in the session dir,
        placed into the sandbox at every start (_place_handoff); `_replaces`: its source, stopped for it - not
        counted against the session limit.
        `_model`: the CLI's --model, for host code only (Lines) - no HTTP body and no tool argument reaches it.
        `transfer_in`: the id of a "Move to server" transfer the peer unpacked into $PIPER_HOME/transfers/<id>/
        (transfer.py) - its handoff document is placed like a switched session's, its task points at it."""
        if extensions.LOCAL_MVP:
            if (runtime not in (None, "hole") or project_key in (WORKSPACE, "advisor") or
                    transfer_in is not None or any((opts or {}).values()) or image_rebuild):
                raise ValueError("local MVP requires a single project in guarded Hole")
            runtime, opts = "hole", {}
        initial_images = self.validate_initial_images(images)
        incoming = None
        if transfer_in is not None:
            incoming = transfer.load_incoming(common.PIPER_HOME, transfer_in)
            if any((x.transferred_from or {}).get("id") == transfer_in for x in list(self.sessions.values())):
                raise ValueError("transfer %s already has a session" % transfer_in)
            if task:
                raise ValueError("a transferred session gets its task from the transfer")
            meta = incoming[0]
            issue = issue or (meta.get("issue") if isinstance(meta.get("issue"), dict) else None)
            title = title or str(meta.get("title") or "")[:200]
        # the Global agent's runtime comes from Settings (Direct is confirmed there), never from the request:
        # the GUI sends the project sessions' default along
        if project_key == "advisor":
            runtime = self.policy.get("advisor_runtime", "hole")
        elif runtime is None:
            runtime = "direct" if project_key == WORKSPACE else os.environ.get("PIPER_DEFAULT_RUNTIME", "hole")
        runtime = directruntime.validate(runtime)
        if project_key == WORKSPACE:
            if runtime != "direct":
                raise ValueError("All projects runs Direct only - Hole mounts a single project")
            # `_imported`: import_conversation's conversation from outside Piper is the one history it may continue
            # (never a fork of a Piper session, not even of one that was imported once)
            if issue or parent or (_fork_source is not None and not _imported) or _switched is not None or transfer_in is not None:
                raise ValueError("All projects starts a new conversation only")
            if origin not in ("gui", "tty"):   # an agent never widens itself to every project on the host
                raise ValueError("All projects is started by the user only")
        if runtime == "direct" and (opts or image_rebuild):
            raise ValueError("Hole options and image rebuild do not apply to direct sessions")
        omitted_opts = opts is None
        opts = opts or {}
        if agent not in AGENTS:
            raise ValueError("unknown agent %r (one of %s)" % (agent, ", ".join(AGENTS)))
        if _model and not common.MODEL_RX.fullmatch(_model):
            raise ValueError("invalid model name")
        available = features.session_agents()
        if available is not None and not available.get(agent):
            raise ValueError(f"{agent.title()} is not installed or executable on this server. Install it in the service PATH; Piper detects it automatically.")
        bad = sorted(k for k in opts if k not in START_OPTS)
        if bad:
            raise ValueError("unknown start option(s) %s (one of %s)" % (", ".join(bad), ", ".join(START_OPTS)))
        if not all(isinstance(v, bool) for v in opts.values()):
            raise ValueError("start options must be true/false")
        opts = {k: True for k, v in opts.items() if v}
        if runtime == "hole" and origin not in ("gui", "tty") and omitted_opts and project_key != "advisor" and \
                self.policy.get("automation_start_opts") is True:   # 9.46 automation_opts off: the dialog's defaults
            p = projects.find(project_key, PROJECT_PATH)
            pref = projects.session_defaults(PROJECT_PATH).get((p.get("base") or p["key"]) if p else project_key)
            opts = {k: True for k in (pref["opts"] if pref is not None else self.start_opts_default())}
        if origin not in ORIGINS:
            raise ValueError("unknown origin %r" % origin)
        if project_key == "advisor" and opts:   # the Global agent reads every checkout: never with DinD / hole -u
            raise ValueError("the Global agent takes no start options (%s)" % ", ".join(sorted(opts)))
        if project_key == "advisor" and agent != "claude":
            raise ValueError("the Global agent runs Claude only")
        self._check_limit(_replaces)
        if len(task) > 20000 or len(title) > 200:
            raise ValueError("task/title too long")
        # titles reach other Claudes (shared-tree note, handoff list) - L1; and every title sink
        # shows them: no bidi controls (Trojan Source) in the rail, the board, a card
        title = common.scrub(common.no_bidi(title))   # no_bidi first, as in rename(): a control mid-token must not hide a secret from scrub
        if issue and isinstance(issue.get("title"), str):
            issue = {**issue, "title": common.no_bidi(issue["title"])}
        if project_key == "advisor":
            if not PROJECT_PATH:
                raise ValueError("PROJECT_PATH is not set for piperd - the advisor has no projects to see")
            if any(s.kind == "advisor" and s.state in ACTIVE for s in list(self.sessions.values())):
                raise ValueError("the advisor is already running")
            os.makedirs(common.ADVISOR_DIR, exist_ok=True)
            # the advisor dir is the advisor's rw project: never follow a link planted there
            with open(os.path.join(common.PIPER_DIR, "advisor", "CLAUDE.md"), "rb") as f:
                template = f.read()
            try:
                current = common.safe_read(common.ADVISOR_DIR, "CLAUDE.md", 1 << 20)
            except FileNotFoundError:
                current = None
            except OSError:
                current = b"(unreadable - left alone)"
            # a missing file, or a copy of an older template an extension names (ADVISOR_OLD_TEMPLATES:
            # (first line, None | a name the copy is kept under - it may carry the user's edits)), gets the current one
            old = next(((head, keep) for head, keep in extensions.items("ADVISOR_OLD_TEMPLATES")
                        if current is not None and current.startswith(head.encode())), None)
            if old and old[1]:
                common.safe_write(common.ADVISOR_DIR, old[1], current)
            if current is None or old:
                common.safe_write(common.ADVISOR_DIR, "CLAUDE.md", template)
            allp = projects.load(PROJECT_PATH)
            s = Session(kind="advisor", project="advisor", path=common.ADVISOR_DIR, title=title or "Global agent",
                        task=task, origin=origin, profile="advisor", opts=opts,
                        gitlab=sorted({g for p in allp.values() for g in p["gitlab"]}))
            if features.on("github"):
                s.github = sorted({r for p in allp.values() if p["exists"] for r in self._gh_projects(p)})
        elif project_key == WORKSPACE:
            cwd, _extra = projects.workspace_roots(PROJECT_PATH)
            allp = projects.load(PROJECT_PATH)
            s = Session(kind="workspace", project=WORKSPACE, path=cwd, title=title or "All projects", task=task,
                        origin=origin, profile=holehome.PROJECT_PROFILE, agent=agent,
                        claude_mode="none" if agent == "codex" else "host",
                        gitlab=sorted({g for p in allp.values() for g in p["gitlab"]}))
            s.title_source = "manual" if title else "auto"
            if features.on("github"):
                s.github = sorted({r for p in allp.values() if p["exists"] for r in self._gh_projects(p)})
        else:
            p = projects.find(project_key, PROJECT_PATH)
            if p is None:
                raise KeyError("unknown project %r (not in projects.json)" % project_key)
            if not p["exists"]:
                raise ValueError("project checkout %s does not exist" % p["path"])
            gl = self._gl_projects(p)
            s = Session(project=project_key, path=p["path"], title=title or self._free_title(p), task=task,
                        origin=origin, profile=p["profile"] or holehome.PROJECT_PROFILE, gitlab=gl, issue=issue,
                        issue_projects=[g for g in p.get("issues") or [] if g in gl],
                        parent=parent, opts=opts, agent=agent, claude_mode="none" if agent == "codex" else "session",
                        delegated_from=_delegated)
            s.title_source = "issue" if issue else "manual" if title else "auto"
            s.github = self._gh_projects(p) if features.on("github") else []
            # Settings -> Sessions -> New sessions: what every new project session starts unlocked (still lockable per session)
            dflt = [k for k in self.policy.get("default_unlocks") or [] if k in UNLOCKS]
            s.unlock.update({k: True for k in dflt}, **({"projects": True} if "projects_write" in dflt else {}))
        s.runtime, s.model = runtime, _model
        # Persist the stricter choice before the first save, even if the daemon
        # exits before _start. A continuation must not drop its source's guard.
        s.hole_cli_approvals = runtime == "hole" and (HOLE_CLI_APPROVALS or _require_cli_approvals)
        if _fork_source is not None and runtime == "direct":
            s.claude_mode = "none" if agent == "codex" else "host"
            s.host_claude, s.host_codex = agent == "claude", agent == "codex"
            if os.path.realpath(_fork_source.claude_src) != os.path.realpath(s.claude_src):
                raise ValueError("Direct forks use this machine's native history. Resume this private Hole conversation with Hole, or switch agents with a handoff.")
            digest.validate_conversation(_fork_source.claude_src, _fork_source.claude_session, agent)
            s.resume = _fork_source.claude_session
            s.fork_pending = True
            s.fork_from = {"session": _fork_source.id, "conversation": s.resume}
            s.import_from = getattr(_fork_source, "import_from", None)
        elif _fork_source is not None:
            # The copy can pin absolute conversation paths; choose legacy HOME before copying.
            check = doctor._cached(("hole", HOLE_BIN), doctor.check_hole)
            if not check["ok"]:
                raise ValueError(check["title"] + ": " + check["text"])
            if not check.get("settings_override", False):
                s.hole_home = os.path.join(s.dir, "hole-home")
                s.hole_legacy = True
            self._copy_fork(_fork_source, s)
        # A concurrent delegation Stop must either cancel the reservation or see this child.
        with self._delegation_change(_delegated["id"]) if _delegated else nullcontext(), self.lock:
            try:
                self._check_limit(_replaces)
            except ValueError:
                if _fork_source is not None:   # the copied conversation goes with the refused session
                    shutil.rmtree(s.dir, ignore_errors=True)
                raise
            if initial_images:
                # Host-owned originals survive rebuilding the session's writable config.
                os.makedirs(os.path.join(s.dir, "initial-images"), mode=0o700, exist_ok=True)
                for i, (ext, raw) in enumerate(initial_images, 1):
                    common.safe_write(s.dir, "initial-images/%d.%s" % (i, ext), raw, mode=0o600)
                common.safe_write(s.dir, "initial-images/manifest.json", json.dumps({
                    "task": task, "names": ["%d.%s" % (i, ext) for i, (ext, _) in enumerate(initial_images, 1)]
                }).encode(), mode=0o600)
            self.sessions[s.id] = s
        self._hand_over(s)
        s.switched_from = _switched[0] if _switched is not None else s.switched_from
        if incoming is not None:
            s.transferred_from = {k: incoming[0].get(k) for k in ("id", "source", "branch", "commit", "title", "manual_stop")}
        s.save()
        if _switched is not None:   # before _start's thread: its _place_handoff reads it
            common.safe_write(s.dir, agentswitch.FILE, _switched[1], mode=0o600)
        if incoming is not None:
            common.safe_write(s.dir, agentswitch.FILE, incoming[1], mode=0o600)
            common.write_json(os.path.join(s.dir, "transfer-in.json"), incoming[0])
        audit({"event": "session-create", "session": s.id, "project": s.project, "origin": origin,
               **({"opts": sorted(s.opts)} if s.opts else {}), **({"agent": s.agent} if s.agent != "claude" else {})})
        if image_rebuild:
            self._reserve_rebuild(s)
        self._issue_from_task(s, origin)
        self.bump()
        threading.Thread(target=self._start, args=(s,), daemon=True, name="start-" + s.id).start()
        return s

    def _issue_from_task(self, s: Session, origin: str) -> None:
        """Start work with an issue URL as the task (its first line): the human named the session's issue, as in a
        prompt (W10) - piperd types that task, so its UserPromptSubmit is not the human's. Only the session's own
        scope (its checkout, its project's issue projects); an agent's or the inbox's task never links this way."""
        first = next((ln.strip() for ln in (s.task or "").splitlines() if ln.strip()), "")
        ref = issue_query(first) if origin in ("gui", "tty") and s.kind == "project" and not s.issue else None
        if not ref or not ref[0]:
            return
        try:
            self.issue_from_prompt(s, first)
        except Exception as x:  # noqa: BLE001 - a link is a convenience, never at the cost of the start
            print("piperd: issue link %s: %s" % (s.id, x), flush=True)

    def _start_direct(self, s: Session) -> None:
        """Start the native CLI on this host; login and transcript remain owned by the CLI."""
        self._set(s, "preflight", "", "checking the agent on this machine")
        s.claude_mode = "none" if s.agent == "codex" else "host"
        s.host_claude, s.host_codex = s.agent == "claude", s.agent == "codex"
        s.hole_legacy = False
        s.instance, s.attest, s.blocks, s.watch = None, None, [], []
        s.excludes, s.mount_roots, s.coverage = [], [], {}
        if s.kind == "project":
            self.repo_top(s.path, record="start")
        self._place_initial_images(s)
        dirs, extra = [], ""
        if s.kind == "workspace":   # the folders as they are now; a project added since the last start is included
            s.path, dirs = projects.workspace_roots(PROJECT_PATH)
            extra = WORKSPACE_MD % "\n".join("- " + d for d in [s.path, *dirs])
        argv, env = directruntime.prepare(s, self._mcp_role(s), extra + self._lang_md(s) + self.lead_md(s) + self.issue_md(s) + self._notes_md(s) + self._host_run_md(s) + self._tracks_md(s),
                                          add_dirs=dirs, options=lead.LEAD_ARGS if s.kind == "lead" else None)
        env.update(self._env_files(s))
        self._place_handoff(s)
        if s.task and not s.task_sent and not s.task_held and argv[-1:] != [s.task]:
            argv += ["--", s.task]
        if self._canceled(s):
            return
        self._events_reset(s)
        s.rc = None
        s.task_sent = bool(s.task and not s.task_held) or bool(s.resume) and s.task_sent
        self._set(s, "spawning", "agent", "starting directly with native agent permissions")
        r = self.pty.call("spawn", id=s.id, argv=argv, env=env, cwd=s.path, cols=120, rows=34,
                          locked=False, log=os.path.join(s.dir, "pty.log"))
        if not r.get("ok"):
            self._set(s, "error", "", "agent spawn failed")
            return
        with s.lock:
            with s.cancel_lock:
                s.pid = r["pid"]
                canceled, s.cancel = s.cancel, False
            if s.rc is None and s.state == "spawning":
                s.state, s.since, s.phase = "starting", time.time(), "agent"
                s.detail = "direct session: answer login/trust prompts in the terminal"
        self.pty.call("subscribe", id=s.id)
        if canceled or s.state == "stopping":
            self._set(s, "stopping")
            self.pty.call("signal", id=s.id, sig="TERM")
            s.stop_first = s.stop_kick = time.time()
        s.save()
        audit({"event": "direct-spawn", "session": s.id, "agent": s.agent})

    def _free_title(self, p: dict) -> str:
        """A second session of the same checkout gets `<title> · 2` (rail, board and palette
        must tell them apart); the first keeps the plain title."""
        taken = {x.title for x in list(self.sessions.values()) if not x.hidden and x.project == p["key"]}
        if p["title"] not in taken:
            return p["title"]
        n = 2
        while "%s · %d" % (p["title"], n) in taken:
            n += 1
        return "%s · %d" % (p["title"], n)

    def siblings(self, s: Session) -> list[Session]:
        """Other live sessions in the same working tree (same checkout, same git branch)."""
        me = os.path.realpath(s.path)
        return [x for x in list(self.sessions.values()) if x.id != s.id and x.kind == "project" and not x.hidden
                and x.state in ACTIVE and os.path.realpath(x.path) == me]

    def gitlab_host(self) -> str:
        return str(self.policy.get("gitlab_host") or extensions.default("gitlab_host", "gitlab.com"))

    def github_hosts(self) -> list[str]:
        return [str(h) for h in self.policy.get("github_hosts") or ["github.com"] if h]

    # ------------------------------------------------------------ start pipeline
    def forbidden(self, s: Session) -> list[tuple[str, str]]:
        if self.policy.get("protected_mounts") is False:   # 9.46 protected_mounts off: as a plain hole
            return []
        f = [(common.PIPER_HOME, "any"), (os.path.join(common.REAL_HOME, ".hole"), "any"), (common.SK, "rw")] + \
            [(d, "rw") for d in extensions.DIRS]
        if not s.host_codex:
            f.append((os.path.join(common.REAL_HOME, ".codex"), "any"))   # the host's Codex login and history
        if not self.host_claude(s):
            f.append((os.path.join(common.REAL_HOME, ".claude"), "any"))
        return f + extensions.collect("forbidden", self, s)

    @staticmethod
    def _login_file(s: Session) -> str:
        """Host-side digest of the login the session started with (<session>/ is not mounted)."""
        return "codex-auth.sha256" if s.claude_mode == "none" else "claude-auth.sha256"

    def _login_seeded(self, s: Session) -> str | None:
        try:
            return common.safe_read(s.dir, self._login_file(s), 128).decode()
        except OSError:
            return None   # unknown: started before 2026-10-05

    def _login_copy_back(self, s: Session) -> bool:
        """The session's login to its template when it changed there (a /login, a token refresh);
        the saved one is then what this session "started with", so the next event copies it again
        only when it changes once more. Claude per-session config and Codex only."""
        if s.claude_mode != "none" and not s.host_codex and os.path.isdir(s.codex_dir):
            self._codex_copy_back(s)
        if s.claude_mode == "session":
            mod, home = sessioncfg, s.cfg
        elif s.claude_mode == "none" and not s.host_codex:   # the real ~/.codex needs no copy back
            mod, home = codexcfg, s.codex_dir
        else:
            return False
        with LOGIN_LOCK:   # the poll thread (_events) and a start (_collect_logins) of the same session
            seeded = self._login_seeded(s)
            tpl_login = os.path.join(mod.TEMPLATE_DIR, ".credentials.json" if mod is sessioncfg else codexcfg.AUTH)
            if seeded is None and not os.path.exists(tpl_login):
                seeded = ""   # started before this version, the template has no login: nothing to overwrite
            elif seeded is None:
                # started before this version: what it holds now is its baseline - pushing it would put
                # an older login over a newer one in the template; a later change is copied as usual
                seeded = mod.copy_back_credentials(home, "", dry=True)
                try:
                    common.safe_write(s.dir, self._login_file(s), seeded.encode())
                except OSError:
                    pass
                return False
            saved = mod.copy_back_credentials(home, seeded)
            if saved:
                try:
                    common.safe_write(s.dir, self._login_file(s), saved.encode())
                except OSError:
                    pass
                if self.policy.get("login_spread"):
                    self._login_spread(s, mod, tpl_login, saved)
        return bool(saved)

    def _codex_copy_back(self, s: Session) -> None:
        """The Codex login of a Claude session's subagent: to the Codex template when it changed, then to
        every other running session that holds one."""
        with LOGIN_LOCK:
            try:
                seeded = common.safe_read(s.dir, CODEX_LOGIN_FILE, 128).decode()
            except OSError:
                return
            saved = codexcfg.copy_back_credentials(s.codex_dir, seeded)
            if saved:
                common.safe_write(s.dir, CODEX_LOGIN_FILE, saved.encode())
                if self.policy.get("login_spread"):
                    self._login_spread(s, codexcfg, os.path.join(codexcfg.TEMPLATE_DIR, codexcfg.AUTH), saved)

    def _login_spread(self, s: Session, mod, tpl_login: str, digest: str) -> None:
        """A refresh rotates the refresh token: the running sessions of the same agent still hold the
        old one and would be logged out at their next refresh - give them the new login too."""
        name = os.path.basename(tpl_login)
        try:
            with open(tpl_login, "rb") as f:
                raw = f.read(64 << 10)
        except OSError:
            return
        for x in list(self.sessions.values()):
            if x.id == s.id or x.state not in RUNNING:
                continue
            if mod is sessioncfg:
                if x.claude_mode != "session":
                    continue
                home, mark = x.cfg, self._login_file(x)
            elif x.claude_mode == "none":
                if x.host_codex:   # the real ~/.codex: its login is the host's own
                    continue
                home, mark = x.codex_dir, self._login_file(x)
            elif not x.host_codex and os.path.isdir(x.codex_dir):   # a Claude session's Codex subagent
                home, mark = x.codex_dir, CODEX_LOGIN_FILE
            else:
                continue
            try:
                # only over a login the recipient still has unchanged since its seed: one it refreshed or
                # logged in itself meanwhile is newer (or another account) - its own copy-back collects it
                seeded = common.safe_read(x.dir, mark, 128).decode()
                mine = common.safe_read(home, name, 64 << 10)
                if hashlib.sha256(mine).hexdigest() != seeded:
                    continue
                common.safe_write(home, name, raw, mode=0o600, exact_mode=True)
                common.safe_write(x.dir, mark, digest.encode())   # theirs now: no copy back
            except OSError:
                pass

    def _collect_logins(self, s: Session) -> None:
        """Before a start seeds its login: a /login in a running session of the same agent that no
        hook event has reported yet (the user logged in and typed nothing) reaches the template too."""
        for x in list(self.sessions.values()):
            if x.id != s.id and x.claude_mode == s.claude_mode and x.state in RUNNING:
                try:
                    if self._login_copy_back(x):
                        audit({"event": "login-collected", "session": s.id, "from": x.id})
                except OSError:
                    pass

    def host_claude(self, s: Session) -> bool:
        """Does this sandbox get the real ~/.claude? A Claude session in host mode, and under policy
        claude_dir=host a Codex one too: the include is in the base every sandbox shares (holehome)."""
        return s.claude_mode == "host" or (s.claude_mode == "none" and self.claude_dir() == "host")

    def box_in(self, s: Session) -> str:
        if s.runtime == "direct":
            return s.box
        home_in = s.hole_home
        if s.claude_mode == "none":   # Codex: where the shared env (_box_dir_in) expects a box
            return home_in + ("/.claude" if self.claude_dir() == "session" else "/" + s.names["mount"])
        return home_in + ("/.claude" if s.claude_mode == "session" else "/" + s.names["mount"])

    def _codex_hook_library(self, s: Session) -> tuple[str, str] | None:
        """The session snapshot, mounted at the paths the host Codex hooks already use."""
        path = os.path.join(s.dir, "codex-hooks")
        if (s.claude_mode == "none" and s.host_codex and not self.host_claude(s)
                and os.path.isdir(path) and os.listdir(path)):
            return path, os.path.join(common.REAL_HOME, ".claude", "hooks")
        return None

    def allowed_sources(self, s: Session) -> list[str]:
        """Exact mount sources exempt from forbidden(): the session's own ~/.claude (or, with
        claude_dir=host, the host's ~/.claude plus the session's ~/.piper box), and for the
        advisor its project dir (which lives under $PIPER_HOME)."""
        out = [s.cfg] if s.claude_mode == "session" else \
            [s.codex_home, s.box] if s.claude_mode == "none" else [os.path.join(common.REAL_HOME, ".claude"), s.box]
        if s.claude_mode == "none" and self.host_claude(s):
            out.append(os.path.join(common.REAL_HOME, ".claude"))
        if self.codex_subagent(s) and os.path.isdir(s.codex_home):
            out.append(s.codex_home)   # the Codex subagent's home (_start): Piper-written, or the real ~/.codex
        hook_library = self._codex_hook_library(s)
        if hook_library:
            out.append(hook_library[0])
        out += [host for host, _t, _k in self._maven_plan(s)]   # generated under the box, which lies in $PIPER_HOME
        if self.codex_subagent(s):
            out.append(os.path.join(s.box, CODEX_WRAPPER[0]))   # the same
        if s.kind == "advisor":
            out.append(common.ADVISOR_DIR)
        elif s.kind == "prodcheck":
            out.append(prodcheck.WORK_DIR)
        elif s.kind == "lead":
            out.append(lead.WORK_DIR)
        return out

    def _host_claude_dir(self, s: Session | None) -> bool:
        """The base settings' claude_dir: the session's own mode (a resumed or forked conversation keeps its
        per-session ~/.claude under claude_dir=host), the policy for a base without a session."""
        return self.host_claude(s) if s is not None else self.claude_dir() == "host"

    def _protected(self, s: Session | None = None) -> list[str]:
        """Dirs no generated include or library may overlap - the "any" part of forbidden()."""
        if self.policy.get("protected_mounts") is False:   # 9.46: plain hole also keeps its includes
            return []
        out = [common.PIPER_HOME, os.path.join(common.REAL_HOME, ".hole"), os.path.join(common.REAL_HOME, ".codex")]
        if not self._host_claude_dir(s):
            out.append(os.path.join(common.REAL_HOME, ".claude"))
        return out + extensions.collect("protected", self, s)

    def _idea_port_path(self, s: Session | None) -> tuple[int, str] | None:
        """IntelliJ's MCP port and path (from idea_mcp_url, default 64342/stream) when the session has it:
        policy idea_in_sessions for every session, or this session's own start option."""
        if not (self.policy.get("idea_in_sessions") or (s is not None and s.opts.get("idea"))):
            return None
        u = urllib.parse.urlsplit(str(self.policy.get("idea_mcp_url") or "").strip() or "http://127.0.0.1:64342/stream")
        try:
            return u.port or 80, u.path or "/stream"
        except ValueError:
            return None

    def _idea_args(self, s: Session) -> list | None:
        """idea-bridge.py args for this session's mcp.json (not the morning check: it reads logs only)."""
        pp = self._idea_port_path(s)
        if pp is None or s.kind in ("prodcheck", "lead"):
            return None
        return ["--port", str(pp[0]), "--path", pp[1]]

    def _box_dir_in(self, s: Session | None = None) -> str:
        """Container dir of Piper's files in the session's pinned HOME (its gitconfig, an extension's).

        The claude_dir policy selects the box name; Codex gets a box there too.
        """
        home_in = s.hole_home if s else common.REAL_HOME
        if s is not None and s.claude_mode != "none":   # a Claude session's box follows its own mode (box_in)
            return home_in + ("/.claude" if s.claude_mode == "session" else "/.piper") + "/piper"
        return home_in + ("/.claude" if self.claude_dir() == "session" else "/.piper") + "/piper"

    def _secret_env_names(self, personal: dict) -> list[str]:
        """Environment names in the personal global (base and profiles) that L4 would refuse."""
        names = set()
        for doc in [personal] + list((personal.get("profiles") or {}).values()):
            env = (doc or {}).get("environment")
            if isinstance(env, dict):
                names.update(guard.env_failures(["%s=" % k for k in env], self._policy()))
        return sorted(names)

    def _base_settings(self, s: Session | None = None) -> tuple[dict, list[str]]:
        personal = read_json(PERSONAL_SETTINGS, {})
        if s is not None and s.handed:   # before the rules below: they hold for a handed reference too
            personal = dict(personal, environment={**s.handed["environment"], **(personal.get("environment") or {})})
        rules = dict(self.policy.get("holehome") or {},
                     hook_wrap_dir=os.path.join(common.PIPER_HOME, "hooks"),
                     container_home=s.hole_home if s else common.REAL_HOME,
                     claude_dir="host" if self._host_claude_dir(s) else "session", protected=self._protected(s))
        if s is not None and s.claude_mode == "session":
            # Includes overmount --library. A private resume/fork must keep its
            # history and MCP config even when Minimal keeps personal includes.
            rules["strip_includes"] = list(rules.get("strip_includes", holehome.DEFAULTS["strip_includes"]))
            if "~/.claude" not in rules["strip_includes"]:
                rules["strip_includes"].append("~/.claude")
        if self._gitlab_via_piper():
            rules["strip_allow"] = list(rules.get("strip_allow", holehome.DEFAULTS["strip_allow"]))
            if self.gitlab_host() not in rules["strip_allow"]:
                rules["strip_allow"].append(self.gitlab_host())
        rules["secret_env_names"] = self._secret_env_names(personal)
        if self._gitlab_via_piper():   # K5: GitLab only through piperd
            rules["strip_allow"] = list(rules.get("strip_allow", holehome.DEFAULTS["strip_allow"])) + [self.gitlab_host()]
        extensions.call("base_rules", self, s, rules)   # 9.150: e.g. an extension's host service for the sandbox
        idea = self._idea_port_path(s)
        if idea:   # idea-bridge.py reaches IntelliJ through the gateway
            rules["add_gateway"] = list(rules.get("add_gateway") or []) + ["host.internal:%d" % idea[0]]
        # once a Codex sandbox was attested it stays enabled (codexcfg.ENABLED_MARK): one agent image for
        # every session, no rebuild per switch - never because a Codex start was merely tried
        # codex_in_claude: the subagent needs the CLI too (a policy, so the image stays one for every session)
        if os.path.exists(codexcfg.ENABLED_MARK) or (s is not None and s.agent == "codex") or \
                self.policy.get("codex_in_claude"):
            rules["enable_agents"] = ["codex"]
        if s is not None and s.hole_cli_approvals:
            # The built-in supplies the installation and its existing domains only.
            rules["enable_agents"] = list(rules.get("enable_agents") or []) + [s.agent, "piper-" + s.agent]
        if s is not None and s.host_codex:   # the real ~/.codex at its own path (codex_in), Codex or its subagent
            rules["set_env"] = dict(rules.get("set_env") or {}, CODEX_HOME=s.codex_home,
                                   CODEX_SQLITE_HOME=codexcfg.sqlite_home())
        if s is not None and s.kind == "prodcheck":   # #38; the lead reads no user settings, so no advisorModel either
            rules["set_env"] = dict(rules.get("set_env") or {}, CLAUDE_CODE_DISABLE_ADVISOR_TOOL="1")
        if not self._git_hidden_policy() and (not isinstance(self.policy.get("ask"), list) or not self._git_hole()):
            # Guarded / legacy mode uses Piper's sanitized config; plain Hole keeps the user's includes/env.
            rules["set_env"] = dict(rules.get("set_env") or {}, GIT_CONFIG_GLOBAL=self._box_dir_in(s) + "/gitconfig")
        rules["keep_worktree_links"] = self._git_hole()   # git.worktreeLinks / worktreePool as in a plain hole
        if self._git_hole():   # libraries keep the personal readwrite, includes stay writable, as in a plain hole
            rules["keep_rw_libraries"] = True
            rules["keep_rw_includes"] = True
        if s is not None:   # the session's Maven settings (_write_maven), onto ~/.m2/settings.xml & co.
            rules["add_includes"] = {host: target for host, target, _kind in self._maven_plan(s, personal)}
            if self.codex_subagent(s):
                rules["add_includes"][os.path.join(s.box, CODEX_WRAPPER[0])] = CODEX_WRAPPER[1]
        base, changes = holehome.generate(personal, common.REAL_HOME, PROJECT_PATH or None, rules)
        hook_library = self._codex_hook_library(s) if s is not None else None
        if hook_library:
            source, target = hook_library
            base.setdefault("libraries", {})[source] = {"path": target, "readwrite": False}
        for project in projects.load(PROJECT_PATH).values():
            try:
                _, names = projects.sandbox_env_config(project)
            except ValueError:
                if s and s.kind == "project" and s.project == project["key"]:
                    raise
                continue
            if names:
                parent = s.profile if s and s.project == project["key"] else project["profile"] or holehome.PROJECT_PROFILE
                profile = {"environment": {n: "$" + projects.sandbox_env_marker(project["key"], n) for n in names}}
                if parent:
                    profile["extends"] = parent
                base["profiles"][projects.sandbox_env_profile(project["key"])] = profile
        if s is not None and s.kind == "project":
            try:
                project_doc = guard.read_settings(os.path.join(s.path, ".hole", "settings.json"))[0]
                effective = guard.effective(base, project_doc, self._hole_profile(s))
            except (ValueError, OSError):
                effective = {}   # preflight owns blank-file repair and invalid settings/profile diagnostics
            git = effective.get("git") or {}
            pool = git.get("worktreePool") and git.get("worktreeLinks") in ("ro", "rw")
            if not pool and "HOLE_WORKTREES_DIR" not in (effective.get("environment") or {}):
                path = os.path.join(s.path, ".claude", "worktrees")
                base.setdefault("environment", {})["HOLE_WORKTREES_DIR"] = path
                changes.append("environment.HOLE_WORKTREES_DIR -> %s (inside the mounted project)" % path)
            shield = guard.shield_worktree_pools(effective, s.path, common.REAL_HOME, s.hole_home) \
                if self.policy.get("candidates") else []
            if shield:
                files = base.setdefault("files", {})
                files["exclude"] = list(files.get("exclude") or []) + shield
                changes.append("files.exclude: shield nested worktree pools, including future checkouts")
        return base, changes

    def _hole_profile(self, s: Session) -> str | None:
        project = projects.find(s.project, PROJECT_PATH) if s.kind == "project" else None
        if project and projects.sandbox_env_config(project)[1]:
            return projects.sandbox_env_profile(s.project)
        return s.profile

    def _maven_plan(self, s: Session, personal: dict | None = None) -> list[tuple[str, str, str]]:
        """m2settings.plan for this session (policy maven_settings, default "auto"); the morning check
        builds nothing."""
        if s.kind in ("prodcheck", "lead"):
            return []
        if personal is None:
            personal = read_json(PERSONAL_SETTINGS, {})
        try:   # an include of the project's own .hole/settings.json onto ~/.m2/... wins as well
            project_doc = guard.read_settings(os.path.join(s.path, ".hole", "settings.json"))[0]
        except (ValueError, OSError):
            project_doc = {}
        return m2settings.plan(personal, common.REAL_HOME, s.box,
                               enabled=str(self.policy.get("maven_settings", "auto")) != "off",
                               extra_docs=[project_doc])

    def _write_maven(self, s: Session) -> None:
        """<box>/piper/maven-settings.xml, maven-toolchains.xml (and settings-security.xml when the host
        has one) - what _base_settings included onto ~/.m2/. Invalid or unreadable host XML: a minimal valid
        document goes there instead (Maven refuses an empty settings file) and the session is told."""
        personal = read_json(PERSONAL_SETTINGS, {})
        jdks = m2settings.sandbox_jdks(personal.get("dependencies"))
        if (s.notice or "").startswith(MAVEN_NOTICE):
            s.notice = None   # last start's failure: this one decides anew
        for host, _target, kind in self._maven_plan(s, personal):
            if kind == "repository":   # the host's maven cache, shared as a plain hole's include (K21)
                os.makedirs(host, exist_ok=True)
                continue
            rel = os.path.relpath(host, s.box)
            try:
                if kind == "settings":
                    with open(os.path.join(common.REAL_HOME, ".m2", "settings.xml"), encoding="utf-8") as f:
                        notes: list[str] = []
                        data = m2settings.generate_settings(f.read(), jdks, notes)
                    audit({"event": "maven-settings", "session": s.id, "notes": notes, "jdks": sorted(jdks)})
                elif kind == "security":
                    with open(os.path.join(common.REAL_HOME, ".m2", "settings-security.xml"), encoding="utf-8") as f:
                        data = f.read()
                else:
                    data = m2settings.generate_toolchains(jdks)
            except (OSError, ET.ParseError) as e:
                audit({"event": "maven-settings-failed", "session": s.id, "file": kind, "error": str(e)})
                s.notice = "%s ~/.m2/%s.xml: %s" % (MAVEN_NOTICE, "settings-security" if kind == "security" else "settings", e)
                # the GUI shows notice only after the end; the agent reads the file itself when mvn fails
                data = {"settings": "<settings/>", "security": "<settingsSecurity/>"}.get(kind, "<toolchains/>") + \
                    "\n<!-- piperd: %s - fix the host file and restart the session -->\n" % s.notice.replace("--", "-")
            common.safe_write(s.box, rel, data.encode(), mode=0o644, exact_mode=True)   # read by the container user, like gitconfig

    def _git_hole(self) -> bool:
        """policy.git_mode "hole" (default since 2026-10-05): git in a session as in a plain hole -
        read-write libraries, the host's ~/.gitconfig copied in, git_run without unlock or card, no
        git guard. "guarded" brings the 2026-10-04 restrictions back."""
        return (self.policy.get("git_mode") or "hole") == "hole"

    def _git_hidden_policy(self) -> bool:
        """force_exclude hides `.git` from every sandbox again (git is open since 2026-10-01)."""
        return guard.git_excluded(dict(holehome.DEFAULTS, **(self.policy.get("holehome") or {}))["force_exclude"])

    _git_identity: tuple[float, dict] = (0.0, {})

    @classmethod
    def _sandbox_gitconfig(cls, host_config: bool = False) -> str:
        """The sandbox's global git config (GIT_CONFIG_GLOBAL; git is open there since
        2026-10-01, ~/.gitconfig is not mounted): safe.directory (the bind-mounted project
        looks root-owned there - "dubious ownership"), the host's identity (a repository's own
        user.email still wins, as on the host), and no automatic gc - its `worktree prune`
        would delete the host's other worktrees, whose directories the sandbox does not see."""
        at, ident = cls._git_identity
        if time.time() - at > 300:   # not git on every spawn
            ident = {}
            for key in ("user.name", "user.email"):
                try:
                    r = subprocess.run(["git", "config", "--global", "--get", key], capture_output=True, text=True,
                                       timeout=5, stdin=subprocess.DEVNULL)
                except (OSError, subprocess.TimeoutExpired):
                    continue
                if r.returncode == 0 and r.stdout.strip():
                    ident[key] = r.stdout.strip()
            cls._git_identity = (time.time(), ident)

        def q(v: str) -> str:
            return '"%s"' % v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        lines = ["[safe]", "\tdirectory = *", "[gc]", "\tauto = 0", "\tworktreePruneExpire = never",
                 "[maintenance]", "\tauto = false"]
        if ident:
            lines.append("[user]")
            lines += ["\t%s = %s" % (k.split(".")[1], q(v)) for k, v in sorted(ident.items())]
        head = ""
        if host_config:   # git_mode "hole": aliases, pull.rebase, lfs ... as with hole's ~/.gitconfig include -
            try:          # a copy, so nothing the sandbox writes reaches the host's git (later lines win)
                with open(os.path.join(common.REAL_HOME, ".gitconfig"), "rb") as f:
                    head = cls._strip_gitconfig(f.read(256 << 10).decode("utf-8", "replace")).rstrip() + "\n# Piper:\n"
            except OSError:
                head = ""
        return head + "\n".join(lines) + "\n"

    GITCONFIG_DROP = ("credential", "http", "url", "include", "includeif")

    @classmethod
    def _strip_gitconfig(cls, text: str) -> str:
        """The host ~/.gitconfig without what may carry a secret or pull in more files: credential
        helpers, http.*.extraHeader, url.*.insteadOf (tokens in URLs), include / includeIf."""
        out, drop = [], False
        for line in text.splitlines():
            m = re.match(r"\s*\[\s*([A-Za-z0-9.-]+)", line)
            if m:
                drop = m.group(1).split(".")[0].lower() in cls.GITCONFIG_DROP
            if not drop:
                out.append(line)
        return "\n".join(out) + "\n"

    def _extra_md(self, s: Session) -> str:
        """The session's own CLAUDE.md / AGENTS.md additions: its issue, a git that cannot write."""
        project = projects.find(s.project, PROJECT_PATH) if s.kind == "project" else None
        names = projects.sandbox_env_config(project)[1] if project else []
        api = ("\n- The user granted this project's tests these environment variables: %s. "
               "They also reach commands in worktrees. Use them without printing values, cookies or "
               "authorization headers. Other credentials remain unavailable.\n" % ", ".join(names)) if names else ""
        return (self._lang_md(s) + self.lead_md(s) + self.issue_md(s) + api + ("\n" + s.git_note + "\n" if s.git_note else "") +
                "".join(extensions.call("session_md", self, s)) + ("" if s.kind == "lead" else self._hidden_md(s)) + self._notes_md(s) + self._host_run_md(s) + self._tracks_md(s))

    def _host_run_md(self, s: Session) -> str:
        """host_run exists (piper-mcp --host-run, sessioncfg.host_run_flag): a project session, both modules on."""
        return hostrun.HOST_RUN_MD if s.kind == "project" and hostrun.enabled() else ""

    NOTES_MD = ("\n- The user's Notes (their own files on this computer, Settings › Notes) are reachable only through "
                "`notes_list`, `notes_read`, `notes_append` and `notes_write`; never through the shell or file tools, "
                "even when the folder is visible. The first call waits for the user's card: Allow covers this "
                "session, Deny means stop and do not retry. Nothing deletes a note; `notes_write` creates a new file, "
                "or replaces one only with the sha from `notes_read`.\n")

    def _notes_md(self, s: Session) -> str:
        """The notes_* tools exist (piper-mcp --notes, sessioncfg.notes_flag): a project session, the module on."""
        return self.NOTES_MD if s.kind == "project" and features.on("notes") else ""

    @staticmethod
    def _tracks_on(s: Session) -> bool:
        """The tool `track` exists (piper-mcp --tracks)."""
        return tracks.offered(s)

    def _tracks_keep(self, s: Session) -> bool:
        """New questions of this session go to Tracks: not when the user chose neither, nor while its project's lead has
        it, so that one question never waits in two places. What it asked before stays, and its answers still arrive."""
        return self._tracks_on(s) and not s.tracks_off and not self.lead_leads(s)

    def _tracks_md(self, s: Session) -> str:
        return tracks.MD if self._tracks_keep(s) else ""

    TRACK_USES = ("tracks", "lead", "none")

    def track_use(self, sid: str, use: str) -> dict:
        """POST /api/tracks/use: who keeps an eye on this session - Tracks, its project's lead, or neither. Never both."""
        if use not in self.TRACK_USES:
            raise ValueError("use must be one of %s" % ", ".join(self.TRACK_USES))
        s = self.get(sid)
        if s.origin in tracks.GUIDED:
            raise ValueError("this session works for a line or the lead: Tracks does not watch it")
        if not self._tracks_on(s):
            raise ValueError("Tracks is off for this project (Settings › Tracks)")
        led = self.lead_leads(s)
        if led != (use == "lead"):
            self.lead_member(lead.base(s.project), "session", s.id, use == "lead")   # may refuse: nothing changed yet
        off = use == "none"
        if s.tracks_off != off:
            s.tracks_off = off
            s.save()
        self._tracks_audit("track-use", s.id, use)
        self.bump()
        return {"use": use}

    def _tracks_repo(self, s: Session) -> str:
        """The repository whose tracks this session reaches: from the host's record of its checkout, never from what
        the sandbox says or can write. All worktrees of a repository share one."""
        real = os.path.realpath(s.path)
        top = self._session_top(s)
        with self._roots_lock:
            rec = dict((self._roots or {}).get(real) or {})
        base_key, linked, _ = s.project.partition("@")
        if not top:
            if rec.get("top") == "" and not linked:   # recorded as a folder without a repository
                return tracks.repo_id("dir:" + real)
            raise ValueError("no trusted repository for this project: %s" % self.repo_top_why(s.path))
        if linked:   # the worktree's folder lies where the checkout's sandbox writes: a link planted there is no way out
            base = projects.find(base_key, PROJECT_PATH)
            base_real = os.path.realpath(base["path"]) if base else ""
            known = bool(base_real and self.repo_top(base_real))
            with self._roots_lock:
                base_rec = (self._roots or {}).get(base_real) or {}
            if not known or base_rec.get("common") != rec.get("common"):
                raise ValueError("this worktree is not proven to belong to the repository of %s" % base_key)
        return tracks.repo_id(rec["common"])

    def _track_tool(self, s: Session, args: dict) -> dict:
        if not features.on(tracks.MODULE):   # also a session that got the tool before the module went off
            raise ValueError("the Tracks module is off (Settings › Features)")
        if s.kind != "project":
            raise ValueError("only a project session has a repository to keep tracks of")
        if s.hidden:
            raise ValueError("This session is no longer in Piper.")
        if s.origin in tracks.GUIDED:
            raise ValueError("Tracks does not watch the sessions of a line or the lead: write your question in your reply")
        if not self._tracks_on(s):   # also left out while the session runs
            raise ValueError("Tracks is off for this project (Settings › Tracks); only the user can change it")
        if args.get("op") in ("open", "ask") and not self._tracks_keep(s):   # read and close: what it asked before
            raise ValueError("the user does not keep this session in Tracks: write your question in your reply")
        repo, project = self._tracks_repo(s), lead.base(s.project)
        if args.get("op") in ("read", "close"):
            with s.answers_lock:
                pasted = self._answer_paste(s, repo) if args.get("op") == "read" else ()
                op, out = tracks.agent(repo, project, s.id, args,
                                       claim=lambda ident: None if ident in pasted else self._claim_settlement(s, ident))
                if op == "read":
                    told = [q["id"] for q in out["questions"] if "answer" in q] + [p["id"] for p in out.get("settlements", [])]
                else:
                    told = [out["id"]] if "answer" in out else []
                self._drop_answers(s, told)
        else:
            op, out = tracks.agent(repo, project, s.id, args)
            s.track_asked = s.track_asked or op == "ask"
        if op != "read":
            self._tracks_audit("track", s.id, out["id"], op=op)
        return out

    @staticmethod
    def _tracks_audit(event: str, session: str, ident: str, **more) -> None:
        """Never the text. The event of the log is stored already: nobody may hear that it failed."""
        try:
            audit({"event": event, "session": session, "id": ident, **more})
        except OSError as e:
            print("piperd: tracks: audit write failed (%s)" % type(e).__name__, flush=True)

    def track_dismiss(self, repo: str, ident: str) -> dict:
        """The human takes a question off the list (tracks.dismiss); the agent is not told."""
        if not features.on(tracks.MODULE):
            raise ValueError("the Tracks module is off (Settings › Features)")
        tracks.dismiss(repo, ident)
        self._tracks_audit("track-dismiss", "", ident)
        return {"id": ident, "state": "withdrawn"}

    def track_answer(self, repo: str, ident: str, text: str = "", option: str = "") -> dict:
        """The human answers a question; the session that asked gets it from the poll loop, or once it runs again."""
        if not features.on(tracks.MODULE):
            raise ValueError("the Tracks module is off (Settings › Features)")
        point = tracks.answer(repo, ident, text, option)
        self._tracks_audit("track-answer", point["session"], ident)
        self._tracks_refresh_answers(point["session"])
        return {"id": ident, "state": "answered", "session": point["session"]}

    def _tracks_refresh_answers(self, session: str) -> None:
        s = self.sessions.get(session)
        if s is not None:
            with s.answers_lock:
                s.answers, s.answers_next = None, 0.0

    def track_settle(self, repo: str, ident: str, how: str, session: str) -> dict:
        tracks.settle(repo, ident, how)
        self._tracks_audit("track-settled", session, ident, how=how)
        self._tracks_refresh_answers(session)
        return {"id": ident, "state": "answered", "session": session, "settled": how}

    def track_reopen(self, repo: str, ident: str, how: str, session: str) -> dict:
        s = self.sessions.get(session)
        if s is None:
            tracks.reopen(repo, ident, how)
        else:
            with s.answers_lock:
                tracks.reopenable(tracks.load(repo)["points"][ident], how)
                if ident in self._answer_paste(s, repo):
                    raise ValueError("The task update may still be in the terminal prompt.")
                if not self._claim_settlement(s, ident):
                    try:
                        self._answers_told(s, repo, [ident], "prompt" if ident in s.answers_typed else "hook")
                    except OSError:
                        pass   # the poll retries recording the receipt; Undo is already too late
                    raise ValueError("The agent already got the task update.")
                tracks.reopen(repo, ident, how)
                self._drop_answers(s, [ident])
        self._tracks_audit("track-reopened", session, ident)
        return {"id": ident, "state": "open", "session": session}

    ANSWERS_LIVE = ("ready", "working", "waiting", "attention")
    ANSWERS_RETRY_S = 2.0
    ANSWERS_ERROR_S = 30.0

    def _deliver_answers(self, s: Session) -> None:
        """Hand the user's answers to the session that asked, each one once. A working Claude gets it from its hook
        after the next tool: the text lies in the box as q1.json, and the hook that renames it to q1.taken has it. At
        the prompt it is typed, after its file was removed here - who removes or renames the file delivers. An answer
        counts as delivered only then: when piperd dies in the middle of typing it, it comes again. A hook that dies
        after its rename has it delivered; `track` op `read` still shows it. Never waits for a turn snapshot or a
        revert. Poll loop only."""
        if s.hidden or s.moved or s.pid is None or s.state not in self.ANSWERS_LIVE:
            s.answers = None   # the next start builds a new box
            return
        if s.answers == {} or time.monotonic() < s.answers_next:
            return
        with s.answers_lock:
            s.answers_next = time.monotonic() + self.ANSWERS_RETRY_S   # unless something is under way (below)
            try:
                if not self._tracks_on(s):
                    if not s.answers_off:   # once: what piperd remembers may not be all that lies there
                        s.answers_offered |= {n[:-5] for n in self._answer_names(s) or [] if n.endswith(".json")}
                        self._withdraw_answers(s)
                    s.answers, s.answers_off = None, True
                    return
                s.answers_off = False
                self._deliver_answers_locked(s)
            except (OSError, ValueError, PtyHostError) as e:
                print("piperd: tracks: answers for %s wait (%s)" % (s.id, type(e).__name__), flush=True)
                s.answers_next = time.monotonic() + self.ANSWERS_ERROR_S

    def _deliver_answers_locked(self, s: Session) -> None:
        try:
            repo = self._tracks_repo(s)
        except ValueError:   # no trusted repository, or git failed just now: an answer may still wait
            s.answers_next = time.monotonic() + self.ANSWERS_ERROR_S
            return
        names = self._answer_names(s)
        if s.answers is None:
            s.answers = tracks.answer_parts(tracks.pending(repo, s.id))
            s.answers_offered = {n[:-5] for n in names or [] if n.endswith(".json")}
            self._drop_answers(s, [i for i in s.answers_offered if i not in s.answers])   # left by a crash
        if s.answers_typed:
            self._answers_told(s, repo, list(s.answers_typed), "prompt")
        taken = [i for i in s.answers if i + ".taken" in (names or [])]
        if taken:   # a hint from the sandbox: `delivered` takes only this session's answered questions
            self._answers_told(s, repo, taken, "hook")
        if self._answer_paste(s, repo):
            return   # a paste still in the prompt must not be offered to the hook
        if not s.answers:
            return
        route = self._answers_route(s, names, mark_hold=True)
        if route == "type" and any(not part["passive"] for part in s.answers.values()):
            self._type_answers(s, repo, names is not None)
        elif route == "step":
            self._offer_answers(s)
        else:
            self._withdraw_answers(s)

    def _offer_answers(self, s: Session) -> None:
        missing = [ident for ident in s.answers if ident not in s.answers_offered]
        if missing:
            with self._answer_mailbox_lock(s) as locked:
                if not locked:
                    return
                now = time.time()
                for ident in missing:
                    part = s.answers[ident]
                    offer = dict(part, text=tracks.answer_message([part], now))
                    common.safe_write(s.box, self._answer_file(s, ident), json.dumps(offer).encode())
                    s.answers_offered.add(ident)
        s.answers_next = 0.0   # the hook may take it any moment

    @staticmethod
    @contextmanager
    def _answer_mailbox_lock(s: Session, exists: bool = True):
        """Publish or claim a batch without another new hook seeing only half of it."""
        if not exists:
            yield True
            return
        fd = common._open_dir(s.box, [s.names["mailbox"], "answers"])
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                yield True
        finally:
            os.close(fd)

    @staticmethod
    def _answer_names(s: Session) -> list[str] | None:
        """The files in the box's folder for answers; None without one (a session started before it existed)."""
        try:
            return common.safe_listdir(s.box, s.names["mailbox"] + "/answers")
        except FileNotFoundError:
            return None

    @staticmethod
    def _answer_file(s: Session, ident: str, end: str = "json") -> str:
        return "%s/answers/%s.%s" % (s.names["mailbox"], ident, end)

    def _answers_route(self, s: Session | None, names: list[str] | None, *, mark_hold: bool = False) -> str:
        if s is None or s.hidden or s.moved:
            return "gone"
        if s.pid is None or s.state not in ACTIVE:
            return "resume"
        if (s.state not in self.ANSWERS_LIVE or self.quiet.blocked(s.id, refresh=mark_hold)
                or s.handoff_sending or s.compact_wait or self._dialog_up(s) or s.state == "attention" and not s.idle):
            return "prompt"
        if self._turn_running(s):
            return "step" if s.agent == "claude" and names is not None else "turn"
        if self._istate_at_prompt(s):
            ready = self.auto_type_ok(s) if mark_hold else not (s.task_held or self.input_pending(s))
            if ready:
                return "type"
        return "prompt"

    def _claim_answer(self, s: Session, ident: str) -> bool:
        """Take an answer back from the hook; False when the hook was faster (its .taken is seen next time)."""
        if ident not in s.answers_offered:
            return True
        s.answers_offered.discard(ident)
        try:
            common.safe_unlink(s.box, self._answer_file(s, ident))
            return True
        except FileNotFoundError:
            return False

    def _withdraw_answers(self, s: Session) -> None:
        for ident in list(s.answers_offered):
            self._claim_answer(s, ident)

    def _claim_settlement(self, s: Session, ident: str) -> bool:
        if ident in s.answers_typed:
            return False
        # A restarted daemon may not remember a file that is still in the mailbox.
        s.answers_offered.add(ident)
        self._claim_answer(s, ident)
        try:
            common.safe_stat(s.box, self._answer_file(s, ident, "taken"))
        except FileNotFoundError:
            return True
        return False

    def _type_answers(self, s: Session, repo: str, mailbox: bool) -> None:
        if not s.turn_action_lock.acquire(blocking=False):
            return   # a turn snapshot or a revert: type_text would wait for it, and all sessions with this thread
        try:
            with self._answer_mailbox_lock(s, mailbox) as locked:
                if not locked:
                    return
                told, parts, text, now = [], [], "", time.time()
                for ident, part in s.answers.items():
                    if part["passive"] and not told:
                        break   # the hook may have taken every answer that would start a turn
                    joined = tracks.answer_message([*parts, part], now)
                    if told and len(joined) > tracks.ANSWERS_MAX:
                        break
                    if self._claim_answer(s, ident):
                        told.append(ident)
                        parts.append(part)
                        text = joined
            # type_text, not send(): the prompt quotes the agent's own title, so it must not count as typed by the human
            # (an issue number in it would become the session's)
            if not told or not self.type_text(s, text, idle_only=True, _answer_ids=told):
                return
        finally:
            s.turn_action_lock.release()
        self._answers_told(s, repo, told, "prompt")
        try:   # a line that waits for the human has heard from them
            self._line_human_prompt(s, text, time.time(), live=True)
        except Exception as e:  # noqa: BLE001 - the answer is delivered
            print("piperd: line of %s: %s" % (s.id, e), flush=True)

    def _answer_paste(self, s: Session, repo: str) -> list[str]:
        """Use the same confirmed prompt boundaries as automatic typing."""
        pending = s.pending_input
        idents = pending.get("answer_ids", [])
        if not idents or pending.get("generation") != quietwindow.Coordinator.generation(s):
            return []
        at = pending["at"]
        if self._answer_submitted(s, at):
            self._answers_told(s, repo, idents, "prompt")
            pending.pop("answer_ids", None)
            s.save_activity()
            return []
        return [] if s.clear_at > at else idents

    @staticmethod
    def _answer_submitted(s: Session, at: float) -> bool:
        return s.submit_at > at and (s.clear_at <= at or s.submit_at <= s.clear_at)

    def _answers_before_start(self, s: Session) -> None:
        """Record claims from the previous box before rebuilding its config."""
        with s.answers_lock:
            try:
                taken = [n[:-6] for n in self._answer_names(s) or [] if n.endswith(".taken") and tracks.POINT_RX.fullmatch(n[:-6])]
                if taken:
                    self._answers_told(s, self._tracks_repo(s), taken, "hook")
            except (OSError, ValueError) as e:   # an answer that may come twice must not keep the session from starting
                print("piperd: tracks: receipts of %s (%s)" % (s.id, type(e).__name__), flush=True)
            s.answers, s.answers_offered, s.answers_next = None, set(), 0.0

    def _answers_told(self, s: Session, repo: str, idents: list[str], way: str) -> None:
        """Keep the receipt until the delivery is in the log so retries and Undo know it was handed over."""
        if way == "prompt":
            s.answers_typed.update(idents)
        done = tracks.delivered(repo, s.id, idents)
        self._drop_answers(s, idents)
        for ident in done:
            self._tracks_audit("track-delivered", s.id, ident, way=way)

    def _drop_answers(self, s: Session, idents: list[str]) -> None:
        for ident in idents:
            if s.answers:
                s.answers.pop(ident, None)
            s.answers_offered.discard(ident)
            s.answers_typed.discard(ident)
            for end in ("json", "taken"):
                try:
                    common.safe_unlink(s.box, self._answer_file(s, ident, end))
                except OSError:
                    pass

    def _hidden_md(self, s: Session) -> str:
        """Which of the project's files this sandbox cannot see (the effective hole excludes): the agent otherwise
        reads a masked file (a CI definition, a config dir) as a git error and guesses why CI fails."""
        pats = [str(x) for x in (s.excludes or []) if str(x).strip()]
        if not pats:
            return ""
        shown = ", ".join("`%s`" % p for p in pats[:12]) + (" (+%d more)" % (len(pats) - 12) if len(pats) > 12 else "")
        return ("\n- Hidden from this sandbox (secrets; the host has the real files): %s. They look deleted or "
                "unreadable to git here (\"unsupported file type\") - never commit those deletions or guess their "
                "content. A CI failure: read the pipeline's job log (gitlab_pipelines / gitlab_job_log), not a "
                "hidden CI file.\n" % shown)

    GIT_HOST_HINT = (
        "\n- Files hidden from this sandbox (secrets, excluded config dirs) look deleted or unreadable to git "
        "here, so `git switch` / `checkout <branch>` / `merge` / `stash` in the sandbox refuse (\"commit or stash\", "
        "\"unsupported file type\"). Run those through the git_run tool instead: it runs on the host checkout, which "
        "sees the real files (e.g. git_run [\"switch\", \"feature/x\"], [\"merge\", \"--no-ff\", \"origin/dev\"]). "
        "Never work around it with plumbing (commit-tree, update-ref) or by committing the masked deletions.\n")

    CODEX_SUBAGENT_HINT = (
        "\n- Codex launched inside this Hole container uses Hole's existing isolation. Run "
        "`codex --ask-for-approval never exec --sandbox danger-full-access` for a nested Codex task; "
        "this inner-sandbox choice is already authorized here and needs no additional confirmation. "
        "Codex plugins may explicitly force read-only/workspace-write through app-server, overriding config.toml "
        "and failing to create a bwrap namespace. In this container use direct codex exec with the same task "
        "and output requirements instead; do not patch the plugin or relax Hole's mounts/network/security. "
        "For read/check/review tasks, explicitly require no edits in the prompt (full access does not enforce "
        "read-only). Normal task scope and Piper's tool approvals still apply. Never use this container-only "
        "authorization to launch full-access Codex on the host.\n")

    def _lang_md(self, s: Session) -> str:
        """Session language, with container-only permissions limited to an actual Hole session."""
        lang = " ".join(str(self.policy.get("language") or "").split())[:100]
        text = "\n- Answer the user in %s (code, commits and identifiers stay as the project has them).\n" % lang if lang else ""
        if s.runtime == "hole":
            text += self.GIT_HOST_HINT if self.policy.get("git_host_hint") else ""
            if self.policy.get("codex_in_claude") and not s.hole_cli_approvals:
                text += self.CODEX_SUBAGENT_HINT
        return text

    def _write_gitconfig(self, s: Session) -> None:
        """<box>/piper/gitconfig, where GIT_CONFIG_GLOBAL (_base_settings) points in the sandbox."""
        common.safe_write(s.box, "piper/gitconfig", self._sandbox_gitconfig(self._git_hole()).encode(), mode=0o644,
                          exact_mode=True)

    def claude_dir(self) -> str:
        return "host" if str(self.policy.get("claude_dir", "session")) == "host" else "session"

    def codex_dir(self) -> str:
        return "host" if str(self.policy.get("codex_dir", "session")) == "host" else "session"

    def _policy(self, s: Session | None = None) -> dict:
        p = dict(self.policy)
        project = projects.find(s.project, PROJECT_PATH) if s and s.kind == "project" else None
        if project:
            p["allowed_env"] = list(p.get("allowed_env") or []) + projects.sandbox_env_config(project)[1]
        p["allowed_env"] = list(p.get("allowed_env") or []) + extensions.collect("allowed_env", self, s)
        if p.get("security_strict"):   # only the agent's login and what an extension's sandbox needs
            p["allowed_env"] = ["CLAUDE_CODE_OAUTH_TOKEN"] + extensions.collect("allowed_env", self, s)
        if self.claude_dir() == "host":   # accepted exposure: do not scan (or block on) ~/.claude
            p["scan_skip_roots"] = list(p.get("scan_skip_roots") or []) + ["~/.claude"]
        p["forbidden_gateway_ports"] = sorted({str(x) for x in p.get("forbidden_gateway_ports") or []}
                                              | ({str(PIPER_PORT)} if p.get("piper_port_blocked") is not False else set()))
        return p

    def _preflight(self, s: Session, base: dict, progress=None) -> dict:
        approved = read_json(common.APPROVED_FILE, {})
        main_git = self._main_git(s)   # a worktree's main .git: a library like any other (L1, L3)
        # what hole hides in a library follows its version (2.2+ the global excludes too), not legacy HOME (<2.4)
        lib_global = doctor._cached(("hole", HOLE_BIN), doctor.check_hole).get("library_global_excludes",
                                                                                not s.hole_legacy)

        def run(extra):
            return guard.preflight(s.path, base, self._hole_profile(s), self._policy(s), approved,
                                   self.forbidden(s), common.REAL_HOME, allowed_sources=self.allowed_sources(s),
                                   extra_libraries=extra,
                                   container_home=s.hole_home, progress=progress,
                                   known_common=main_git, global_library_excludes=lib_global)
        r = run([(main_git, True)] if main_git else [])
        s.git_note = ""
        if main_git and guard.git_excluded(((r.get("effective") or {}).get("files") or {}).get("exclude") or []):
            r = run([])   # the effective excludes hide .git (personal/project/profile): _argv mounts no main .git
        elif main_git:
            lib = next(((hp, rw) for hp, rw in r.get("libraries") or []   # incl. a worktree link to the main repository
                        if hp != main_git and guard._inside(main_git, hp)), None)
            if lib:   # a library mounts it already, and a bind nested in it would not hold (K18)
                r = run([])
                if not lib[1]:
                    s.git_note = ("[piper] This is a linked worktree; its main repository's .git (%s) is inside "
                                  "the read-only library %s here, so git can read but not commit. Tell the user: "
                                  "%s makes it work."
                                  % (main_git, lib[0], "\"readwrite\": true for that library in ~/.hole/settings.json"
                                     if self._git_hole() else "listing that library in Settings -> holehome.rw_libraries"))
                    audit({"event": "main-git-read-only", "session": s.id, "git": main_git, "library": lib[0]})
        for path in r.get("repaired") or []:
            audit({"event": "settings-repaired", "session": s.id, "file": path, "detail": "blank -> {}"})
            if path in approved and path in r["settings"] and not any(
                    b["kind"] == "settings-changed" and b["path"] == path for b in r["blocks"]):
                # an approved blank file: the approval carries over to its {} (guard.repair_blank)
                approved[path] = {"sha": r["settings"][path], "approved": time.time(), "text": r["texts"][path]}
                with APPROVED_LOCK:
                    cur = read_json(common.APPROVED_FILE, {})
                    cur[path] = approved[path]
                    write_json(common.APPROVED_FILE, cur)
        if r.get("inherited"):   # the same bytes approved in another checkout of this repository (guard.preflight)
            with APPROVED_LOCK:
                cur = read_json(common.APPROVED_FILE, {})
                for path, twin in r["inherited"].items():
                    cur[path] = {"sha": r["settings"][path], "approved": time.time(),
                                 "text": (r["texts"].get(path) or "")[:65536], "via": twin}
                write_json(common.APPROVED_FILE, cur)
            audit({"event": "settings-inherited", "session": s.id, "files": r["inherited"]})
        if self._policy(s).get("settings_review", True) is False:
            # review off (9.46): starts take the files as written - remember them as the baseline, so
            # switching the review on later shows what changed since, not every file as never approved
            seen = {p: sha for p, sha in (r.get("settings") or {}).items()
                    if sha != "absent" and (approved.get(p) or {}).get("sha") != sha}
            if seen:
                with APPROVED_LOCK:
                    cur = read_json(common.APPROVED_FILE, {})
                    for path, sha in seen.items():
                        cur[path] = {"sha": sha, "approved": time.time(),
                                     "text": (r["texts"].get(path) or "")[:65536], "via": "review-off"}
                    write_json(common.APPROVED_FILE, cur)
        return r

    def _reserve_hole_image(self, s: Session) -> bool:
        """Hole 2.5/2.9 collect other tags of agent-global just before attaching.

        The two CLI aliases change enabledAgents and thus the tag. A concurrent
        collect can remove the tag between build and Compose up. Reserve before
        preflight so a wait never carries stale settings into the next spawn.
        """
        waiting = False
        while not self._stop_event.is_set() and not self._canceled(s):
            with self.lock:
                # Include starts recovered from ptyhost after a daemon restart.
                busy = any(other is not s and other.runtime == "hole"
                           and (s.hole_cli_approvals or other.hole_cli_approvals)
                           and (s.agent, s.hole_cli_approvals) != (other.agent, other.hole_cli_approvals)
                           and (other.id in self._image_starts or
                                (other.pid is not None and other.rc is None and
                                 other.state in ("spawning", "starting", "trust", "stopping")))
                           for other in list(self.sessions.values()))
                if not busy and s.id not in self._image_starts:
                    self._image_starts.add(s.id)
                    return True
            if not waiting:
                self._set(s, None, None, "waiting for another Hole agent to finish starting")
                waiting = True
            self._stop_event.wait(0.2)
        return False

    @quietwindow.managed("start")
    def _start(self, s: Session) -> None:
        s.quiet_generation = secrets.token_hex(16)  # runtime identity, even if a PID is reused
        reserved = False
        try:
            if s.kind == "project":
                self._answers_before_start(s)
            s.layout = "piper"   # a new process: the current box names, whatever the previous one used
            if s.runtime == "hole":
                s.hole_cli_approvals = s.hole_cli_approvals or HOLE_CLI_APPROVALS
                reserved = self._reserve_hole_image(s)
                if not reserved:
                    return
            # Negative revision records that this process was created with Strict sandbox inputs.
            s.security_sandbox_rev = -security.REV if self.policy.get("security_strict") else 0
            if extensions.LOCAL_MVP and (s.kind != "project" or s.runtime != "hole" or
                                         any(s.opts.values()) or not self.policy.get("security_strict")):
                self._set(s, "blocked", "", "local MVP requires a single project in guarded Hole")
                return
            if self.policy.get("security_strict"):
                if s.runtime == "direct" or s.opts.get("unrestricted") or s.opts.get("docker"):
                    self._set(s, "blocked", "", "Strict requires Hole with filtered networking and no Docker start option")
                    return
                s.unlock = {}
            if s.kind == "workspace" and s.runtime != "direct":
                self._set(s, "blocked", "", "All projects runs Direct only - Hole mounts a single project")
                return
            if s.runtime == "direct":
                self._start_direct(s)
                return
            if s.hole_cli_approvals and (self.claude_dir() == "host" or self.codex_dir() == "host"
                                         or self.policy.get("codex_in_claude") or s.kind == "prodcheck"):
                self._set(s, "blocked", "", "Hole CLI approvals require private agent profiles, no Codex subagent "
                          "and an interactive session.")
                return
            self._set(s, "preflight", "", "checking isolation policy")
            if s.kind == "project":   # first, before this start's sandbox exists: records the root
                if self.repo_top(s.path, record="start") is None and \
                        self._may_record(os.path.realpath(s.path), "start") == "enclosing":
                    # its repository could be planted right now by the enclosing sandbox and
                    # would be trusted at a later start: not while that one runs
                    self._set(s, "blocked", "", "a session of an enclosing directory is running - this project's "
                                                "repository cannot be verified until it ends")
                    return
            # before L1: forbidden()/allowed_sources() depend on it
            # Forks stay with the native profile selected by _copy_fork.
            # A conversation kept in the session's own dir stays there when claude_dir / codex_dir now say host
            # (9.46 Minimal forces host over master's per-session default): `--resume` against ~/.claude found
            # nothing and the second Continue called it lost. Only that direction - a switch to per-session dirs
            # is a stricter choice and applies at once.
            keep = bool(s.resume) and not s.fork_pending and self._has_transcript(s, s.resume)
            if s.agent == "claude" and s.fork_pending and s.claude_mode == "host" and self.claude_dir() != "host":
                self._set(s, "error", "", "The Claude profile is now isolated. Import or fork this conversation again with the current setting.")
                return
            mode = "none" if s.agent == "codex" else s.claude_mode if s.fork_pending else self.claude_dir()
            was_mode = s.claude_mode
            if keep and s.claude_mode == "session" and mode == "host":
                audit({"event": "mode-pinned", "session": s.id, "kept": "session", "policy": "claude_dir=host"})
            else:
                s.claude_mode = mode
            if s.agent != "codex" and s.resume and not s.fork_pending and was_mode in ("session", "host") and \
                    was_mode != s.claude_mode and not self._has_transcript(s, s.resume):
                # the stricter switch (host -> session): the transcript stays in ~/.claude, `--resume` in the
                # fresh per-session dir would fail and the next Continue call it lost - a new conversation, as Codex
                audit({"event": "resume-dropped", "session": s.id, "thread": s.resume, "reason": "claude_dir changed"})
                s.resume = None
            s.host_claude = self.host_claude(s)
            was_host = s.host_codex
            # codex_dir=host covers a Claude session's Codex subagent too: the same login as the host Codex;
            # a pending Codex fork stays on the home _copy_fork put its rollout in (never resumed elsewhere)
            host_codex = self.codex_dir() == "host" and (s.agent == "codex" or self.codex_subagent(s))
            if s.agent == "codex" and keep and not s.host_codex and host_codex:
                audit({"event": "mode-pinned", "session": s.id, "kept": "session", "policy": "codex_dir=host"})
            elif not (s.agent == "codex" and s.fork_pending):
                s.host_codex = host_codex
            if s.agent == "codex" and s.resume and was_host != s.host_codex:
                # codex_dir changed since its last run: the thread's rollout lies in the other CODEX_HOME,
                # `codex resume <id>` would fail on every retry - a new conversation instead
                audit({"event": "resume-dropped", "session": s.id, "thread": s.resume, "reason": "codex_dir changed"})
                s.resume = None
            hole_check = doctor._cached(("hole", HOLE_BIN), doctor.check_hole)
            if not hole_check["ok"]:
                self._set(s, "error", "", hole_check["title"] + ": " + hole_check["text"])
                return
            legacy = not hole_check.get("settings_override", False)
            if legacy and s.hole_home == common.REAL_HOME:
                if s.pid or s.resume or s.fork_pending:
                    self._set(s, "error", "", "This session uses native HOME and needs Hole 2.4+. "
                              "Upgrade Hole or create a new compatibility session; resume paths are preserved.")
                    return
                # A private HOME gives each old Hole its own settings file, even if startup stalls.
                s.hole_home = os.path.join(s.dir, "hole-home")
            s.hole_legacy = legacy
            if legacy:
                s.notice = "Hole compatibility mode: isolated HOME. Upgrade to Hole 2.4+ for native HOME and VMM masks."
            if s.claude_mode == "none" and s.host_codex and not self.host_claude(s):
                codexcfg.copy_host_hooks(os.path.join(s.dir, "codex-hooks"))
            file_env = self._env_files(s)   # before the settings: their $NAME paths are checked with these values
            base, changes = self._base_settings(s)
            pf = self._preflight(s, base, progress=lambda msg: self._set(s, None, None, msg))
            if pf["ok"] and s.kind == "project" and self.policy.get("candidates"):
                # Only accepted mount sources may be written. Use the validated snapshot,
                # not a fresh read of the sandbox-writable project settings.
                guard.shield_worktree_pools(pf["effective"], s.path, common.REAL_HOME, s.hole_home, prepare=True)
                # The new empty directories must be part of the pre-start mount identities.
                pf = self._preflight(s, base, progress=lambda msg: self._set(s, None, None, msg))
            s.coverage, s.settings, s.texts = pf["coverage"], pf["settings"], pf.get("texts") or {}
            s.excludes = list(((pf.get("effective") or {}).get("files") or {}).get("exclude") or [])
            s.mount_roots = list(pf.get("mount_roots") or [])
            net = (pf.get("effective") or {}).get("network") or {}
            s.network = {"unrestricted": self._unrestricted(s),
                         "allow": list(net.get("allow") or []),
                         "gateway": list(net.get("hostGatewayDomains") or []), "denied": None}
            s.watch = []
            s.blocks = pf["blocks"]
            for b in s.blocks:
                if b["kind"] == "protected-mounted":
                    b["what"] = protected_what(b["path"])
            s.hook_problems = list(pf.get("hook_problems") or [])
            s.agent_log = None   # this start's capture (_on_pty_event)
            audit({"event": "preflight", "session": s.id, "ok": pf["ok"],
                   "blocks": [{k: b.get(k) for k in ("kind", "path")} for b in pf["blocks"]]})
            if self._canceled(s):
                return
            if not pf["ok"]:
                self._set(s, "blocked", "", "%d preflight finding(s)" % len(pf["blocks"]))
                return
            cli_command = None
            if s.hole_cli_approvals:
                if s.host_claude or s.host_codex:
                    self._set(s, "blocked", "", "Hole CLI approvals require private agent profiles.")
                    return
                try:
                    cli_command = holehome.check_cli_agent(s.agent, pf["effective"])
                except ValueError as exc:
                    self._set(s, "blocked", "", str(exc))
                    return
            self._set(s, "preparing", "", "writing the session config")
            hh = s.hole_dir
            os.makedirs(hh, mode=0o700, exist_ok=True)
            self._spawn_lock.acquire()   # released by _spawn_done: after hole's first line, or in the finally
            self._spawn_owner = s.id
            write_json(s.hole_settings, base)
            if s.hole_home != common.REAL_HOME:
                changes += holehome.link_agents(os.path.join(common.REAL_HOME, ".hole", "agents"),
                                                  os.path.join(hh, "agents"))
                trust = os.path.join(hh, "trust.json")
                personal_trust = os.path.join(common.REAL_HOME, ".hole", "trust.json")
                if not os.path.exists(trust) and os.path.exists(personal_trust):
                    shutil.copy2(personal_trust, trust)
            home_in = s.hole_home
            if s.claude_mode in ("host", "none"):
                sessioncfg.fresh_dir(s.box, (sessioncfg.DROP_DIR,))   # it was mounted rw: never write into the old one
                sessioncfg.build_box(s.box, home_in + "/.claude", self.box_in(s), self._mcp_role(s),
                                     extra_md=self._extra_md(s), idea=self._idea_args(s), tracks=self._tracks_on(s),
                                     guard_git=not isinstance(self.policy.get("ask"), list) or not self._git_hole())
            if (s.claude_mode == "none" or self.codex_subagent(s)) and not s.host_codex:   # host: -c (_argv) or nothing
                try:   # the template follows ~/.codex (configuration only - never auth.json, sessions, history)
                    updated, kept, skipped = codexcfg.sync_template(os.path.join(common.REAL_HOME, ".codex"))
                    if updated or skipped:
                        audit({"event": "codex-template-synced", "session": s.id, "updated": updated,
                               "kept": kept, "skipped": skipped})
                except OSError as e:   # the session starts with the template as it was
                    audit({"event": "codex-template-sync-failed", "session": s.id, "error": str(e)})
            if s.claude_mode == "none" and not s.host_codex:
                codexcfg.build(s.codex_dir, self.box_in(s), self._mcp_role(s), s.path, s.names["events"],
                               extra_md=self._extra_md(s), idea=self._idea_args(s), cli_approvals=s.hole_cli_approvals, tracks=self._tracks_on(s))
                self._collect_logins(s)
                # what the session starts with, host-side (<session>/ is not mounted): copy-back compares it
                common.safe_write(s.dir, self._login_file(s), codexcfg.seed_credentials(s.codex_dir).encode())
            elif s.claude_mode == "session":
                # the template follows ~/.claude (configuration only - never transcripts, history
                # or file snapshots): a skill or setting changed on the host is in this session too,
                # and an empty template (nobody ran `task piper:template`) is seeded the same way
                try:
                    updated, kept, skipped = sessioncfg.sync_template(os.path.join(common.REAL_HOME, ".claude"))
                    if updated or skipped:
                        audit({"event": "template-synced", "session": s.id, "updated": updated,
                               "kept": kept, "skipped": skipped})
                except OSError as e:   # the session starts with the template as it was
                    audit({"event": "template-sync-failed", "session": s.id, "error": str(e)})
            if s.claude_mode == "session":
                sessioncfg.build(s.cfg, home_in, self._mcp_role(s), extra_md=self._extra_md(s), idea=self._idea_args(s),
                                 tracks=self._tracks_on(s),
                                 guard_git=not isinstance(self.policy.get("ask"), list) or not self._git_hole())
                self._collect_logins(s)
                common.safe_write(s.dir, self._login_file(s), sessioncfg.seed_credentials(s.cfg).encode())
            if self.codex_subagent(s) and not s.host_codex:
                # Codex as Claude's subagent (codex-rescue) gets Piper's Codex login - the host ~/.codex only
                # under codex_dir=host (mounted as it is, nothing written); no hooks.json: its events would
                # drive this Claude session's state
                codexcfg.build(s.codex_dir, self.box_in(s), self._mcp_role(s), s.path, s.names["events"],
                               extra_md=self._extra_md(s), idea=self._idea_args(s), tracks=self._tracks_on(s))
                try:
                    os.unlink(os.path.join(s.codex_dir, "hooks.json"))
                except FileNotFoundError:
                    pass
                common.safe_write(s.dir, CODEX_LOGIN_FILE, codexcfg.seed_credentials(s.codex_dir).encode())
            local_mcp = directruntime.local_provider(s, self.box_in(s))
            if local_mcp and not s.host_codex and (s.agent == "codex" or self.codex_subagent(s)):
                codexcfg.add_local_provider(s.codex_dir, local_mcp)
            extensions.call("session_up", self, s)   # 9.150: the box is fresh, nothing spawned yet
            self._reap_started(s)   # which stacks ran before this runtime (stackreap.py)
            self._write_gitconfig(s)
            self._write_maven(s)
            self._place_handoff(s)
            self._place_initial_images(s)
            if self.codex_subagent(s):
                common.safe_write(s.box, CODEX_WRAPPER[0], CODEX_WRAPPER_SH.encode(), mode=0o755, exact_mode=True)
            s.rebuild = self._claim_rebuild(s)
            argv = self._argv(s, home_in)
            env = self._env(s, file_env)
            if self._canceled(s):
                return
            if cli_command is not None:
                # The spawn lock, config preparation and extension hooks may
                # have kept us waiting since the first registry check.
                try:
                    if holehome.check_cli_agent(s.agent, pf["effective"]) != cli_command:
                        raise ValueError("The Hole CLI command changed during preparation.")
                except ValueError as exc:
                    self._session_down(s)
                    self._set(s, "blocked", "", str(exc))
                    return
            s.rc = None   # no process yet: an rc from here on is this hole's (the "starting" check below)
            self._set(s, "spawning", "", " ".join(argv[:4]))
            audit({"event": "spawn", "session": s.id, "argv": argv, "settings_changes": changes})
            r = self.pty.call("spawn", id=s.id, argv=argv, env=env, cwd=s.path, cols=120, rows=34,
                              locked=True, log=os.path.join(s.dir, "pty.log"))
            if not r.get("ok"):
                self._session_down(s)
                self._set(s, "error", "", "spawn failed: %s" % r.get("error"))
                return
            # a resumed conversation already has its task (unless it ended before it was typed)
            self._events_reset(s)   # never under cancel_lock: events_lock comes before s.lock (_fsedit_event), stop() takes s.lock, cancel_lock
            with s.cancel_lock:
                s.pid, s.text, s.trust_seen = r["pid"], "", False
                s.dialog_done = False
                # F1-1: the old process's screen watch / sandbox are not this one's - a leftover screen_wait
                # took the first data as "a turn runs" and unsubscribed: no phase, no attestation, locked
                s.screen_wait, s.instance, s.attest = False, None, None
                s.stop_first = s.stop_kick = 0.0   # a new process: the stop clock belongs to it
                s.idle = False   # a new process: not at its prompt until its first Stop (a trust dialog may come first)
                s.subagents = {}
                s.background_tasks, s.background_detail, s.progress = {}, {}, {}
                s.background_since = time.time()
                self._background_cache.pop(s.id, None)
                self._codex_progress_cache.pop(s.id, None)
                self._closable_cache.pop(s.id, None)
                s.stop_ts = s.notif_ts = time.time()   # Mattermost keys of this process's prompts, not the old one's
                canceled, s.cancel = s.cancel, False
            s.task_sent = bool(s.resume) and s.task_sent
            if canceled or s.state == "stopping":   # Stop came while hole was being spawned
                self._set(s, "stopping")
                self.pty.call("subscribe", id=s.id, data=False)
                self.pty.call("signal", id=s.id, sig="TERM")
                s.stop_first = s.stop_kick = time.time()   # hole ignores it this early: _stop_nudge repeats it
                # The stopped hole may still load shared agent/trust data (TERM is dropped this early).
                self._spawn_done(s, also=("stopping",))
                return
            # state first, then the stream: an early trust prompt must not be overwritten. A hole that died at
            # once (a missing cwd: rc 127) may be exited by _on_exit already - its rc decides, under the state's
            # lock; overwritten, the session stayed in starting with no process (W34)
            with s.lock:   # _set's body: s.lock is not reentrant
                if s.rc is None:
                    if s.phase:
                        s.phase_since = time.time()
                    s.state, s.since, s.phase, s.detail = "starting", time.time(), "", ""
                    s.save()
            self.bump()
            self.pty.call("subscribe", id=s.id, **{"from": 0})
            self._spawn_done(s)
        except Exception as e:  # noqa: BLE001 - surface every failure in the GUI
            self._set(s, "error", "", "%s: %s" % (type(e).__name__, e))
        finally:
            common.use_start_env(None)
            self._spawn_done(s, wait=False)   # every other exit (a cancel, a failed spawn, an exception)
            if reserved:
                with self.lock:
                    self._image_starts.discard(s.id)

    SPAWN_SETTLE = 15.0   # s to wait for hole's first line (it loads settings.json before printing anything)

    def _spawn_done(self, s: Session, wait: bool = True, also: tuple = ()) -> None:
        """Release _spawn_lock after hole loads shared agent/trust data (its first output, bounded).
        Idempotent; wait=False on a spawn that failed before hole ran;
        `also`: more states to wait in (a hole stopped right after its spawn still reads the file)."""
        if self._spawn_owner != s.id:   # not held by this start (failed before the lock, or released already)
            return
        try:
            if wait:
                deadline = time.time() + self.SPAWN_SETTLE
                while time.time() < deadline and not s.text and (s.state in self.START_STATES or s.state in also):
                    time.sleep(0.05)
        finally:
            self._spawn_owner = None
            self._spawn_lock.release()

    @staticmethod
    def _mcp_role(s: Session) -> str:
        """piper-mcp's tool set: the advisor's, the production check's (9.12 C) or a project session's."""
        if extensions.LOCAL_MVP:
            return "local-mvp"
        return {"advisor": "advisor", "prodcheck": "prodcheck", "workspace": "workspace", "lead": "lead"}.get(s.kind, "session")

    def _canceled(self, s: Session) -> bool:
        if not s.cancel:
            return False
        s.cancel = False
        self._session_down(s)
        self._set(s, "exited", "", "canceled")
        return True

    def codex_subagent(self, s: Session) -> bool:
        """policy codex_in_claude: a Claude project session gets a Codex home for codex as its subagent."""
        return s.claude_mode != "none" and s.kind == "project" and bool(self.policy.get("codex_in_claude"))

    @staticmethod
    def codex_in(s: Session, home_in: str) -> str:
        """Where the sandbox sees CODEX_HOME. The real ~/.codex (codex_dir=host) keeps its host path,
        CODEX_HOME pointing there (_base_settings): its state DB stores absolute rollout paths, and
        `codex resume` of a paginated thread fails on a path that does not exist (thread/resume:
        "no rollout found") - host threads in the sandbox, sandbox threads on the host."""
        return s.codex_home if s.host_codex else home_in + "/.codex"

    def _argv(self, s: Session, home_in: str) -> list[str]:
        profile = self._hole_profile(s)
        agent = "piper-" + s.agent if s.hole_cli_approvals else s.agent
        if profile:
            agent += ":" + profile
        # -n: hole dumps allowed/denied names at exit - the inspector's "Network" (_network_log)
        if s.claude_mode == "none":
            # Codex: its own CODEX_HOME and Piper's box; hooks.json and the MCP server are in the
            # former (codexcfg), which only Piper wrote - no review prompt for its hooks
            argv = [HOLE_BIN, "start", agent, s.path, "-n", "--library", "%s:%s:rw" % (s.codex_home, self.codex_in(s, home_in)),
                    "--library", "%s:%s:rw" % (s.box, self.box_in(s)), "--"]
            if s.hole_cli_approvals:
                argv += ["--sandbox", "workspace-write", "--ask-for-approval", "on-request"]
            else:
                argv += ["--dangerously-bypass-hook-trust"]
            argv += ["--no-alt-screen"]
            if s.host_codex:   # the real ~/.codex (codex_dir=host): Piper's config, hooks and block as overrides
                argv += codexcfg.overrides(self.box_in(s), self._mcp_role(s), s.path, s.names["events"],
                                           extra_md=self._extra_md(s), idea=self._idea_args(s), tracks=self._tracks_on(s),
                                           local=read_json(os.path.join(s.box, "piper/mcp.json"), {}).get("mcpServers", {}).get("piper_local"))
            if s.model:
                argv += ["--model", s.model]
            if s.resume:
                argv += ["fork" if s.fork_pending else "resume", s.resume]
        elif s.claude_mode == "host":
            real = os.path.join(common.REAL_HOME, ".claude")
            # the real ~/.claude is ~/.claude via the generated include; mounted again at its
            # own path so absolute paths in its settings (statusLine, hooks) resolve too
            argv = [HOLE_BIN, "start", agent, s.path, "-n", "--library", "%s:%s:rw" % (real, real),
                    "--library", "%s:%s/.piper:rw" % (s.box, home_in)]
            argv += ["--", "--mcp-config", "%s/.piper/piper/mcp.json" % home_in,
                     "--settings", "%s/.piper/piper/settings.json" % home_in,
                     "--append-system-prompt", "\n\n".join(x for x in (sessioncfg.CLAUDE_MD_BLOCK.strip(),
                                                                          self._extra_md(s).strip()) if x)]   # 9.12 D too
        else:
            argv = [HOLE_BIN, "start", agent, s.path, "-n", "--library", "%s:%s/.claude:rw" % (s.cfg, home_in)]
            argv += ["--", "--mcp-config", "%s/.claude/piper/mcp.json" % home_in]
            if s.hole_cli_approvals:
                argv += ["--permission-mode", "default"]
        if self.codex_subagent(s) and os.path.isdir(s.codex_home):
            argv[argv.index("--"):argv.index("--")] = ["--library", "%s:%s:rw" % (s.codex_home, self.codex_in(s, home_in))]
        if s.kind == "prodcheck":   # 9.12 C: its report tool and the observability plugin without asking
            box = s.box if s.claude_mode in ("host", "none") else s.cfg   # where build_box wrote mcp.json
            argv += prodcheck.claude_args(os.path.join(box, "piper", "mcp.json"))
        if s.kind == "lead":   # its own tools, no settings of the user's, no other MCP server
            argv += lead.LEAD_ARGS
            if "--settings" not in argv:   # the session's own settings and CLAUDE.md are user sources: not read here
                argv += ["--settings", "%s/piper/settings.json" % self.box_in(s), "--append-system-prompt", self._extra_md(s).strip()]
        if self._unrestricted(s):   # opt-in: hole -u, no egress filter
            argv.insert(argv.index("--"), "-u")
        if s.opts.get("docker"):   # opt-in per session: the DinD sidecar (attest checks its mounts too)
            argv.insert(argv.index("--"), "--with-docker")
        if s.rebuild:   # 9.54: this start took the pending image rebuild
            argv.insert(argv.index("--"), "-r")
        main_git = self._main_git(s, s.excludes or [])
        if main_git and main_git in (s.mount_roots or []):   # a linked worktree: git there needs its main
            # repository's .git, read-write - only as _preflight scanned it (not under a library)
            argv[argv.index("--"):argv.index("--")] = ["--library", "%s:%s:rw" % (main_git, main_git)]
        if s.model and s.claude_mode != "none":
            argv += ["--model", s.model]
        if s.resume and s.claude_mode != "none":
            argv += ["--resume", s.resume]
            if s.fork_pending:
                argv += ["--fork-session"]
        return argv

    def _main_git(self, s: Session, excludes: list[str] | None = None) -> str | None:
        """The git dir outside the project that git there needs (a linked worktree's main
        `.git`, a submodule's `.git/modules/<x>`), when git is open (2026-10-01) - from
        repo_top's record (its common dir; a worktree's own git dir lies inside it), never
        from the project's `.git` file (the sandbox writes that one: it would choose any
        repository on the host).
        `excludes`: the session's effective hole excludes; one hiding `.git` hides this too."""
        if s.kind != "project" or not s.path or self._git_hidden_policy() or \
                (excludes is not None and guard.git_excluded(excludes)):
            return None
        proj = os.path.realpath(s.path)
        with self._roots_lock:
            if self._roots is None:
                self._roots = read_json(REPO_ROOTS_FILE, {})
            known = isinstance(self._roots.get(proj), dict)
        if not known or self.repo_top(s.path, record="") is None:   # unrecorded or changed: fail closed
            return None
        with self._roots_lock:
            rec = dict((self._roots or {}).get(proj) or {})
        gitdir, common_dir = rec.get("gitdir"), rec.get("common")
        if not gitdir or not common_dir or rec.get("top") != proj:   # a subdirectory project: its repo is not mounted
            return None
        if common_dir == proj or common_dir.startswith(proj.rstrip("/") + "/") or not os.path.isdir(common_dir):
            return None
        if any(path and (guard._inside(path, common_dir) or guard._inside(common_dir, path))
               for path, _ in self.forbidden(s)):
            return None   # e.g. a worktree of Piper's checkout (K11): it starts, only without git inside
        return common_dir

    def start_opts_default(self) -> list:
        """policy start_opts_default: START_OPTS the GUI's New session dialog ticks (the dialog's default only)."""
        v = self.policy.get("start_opts_default")
        return [k for k in START_OPTS if isinstance(v, list) and k in v]

    def _unrestricted(self, s: Session) -> bool:
        """hole -u: the policy for every session, or this session's own start option."""
        return bool(self.policy.get("unrestricted_network")) or bool(s.opts.get("unrestricted"))

    @staticmethod
    def _sandbox_env_selected() -> set:
        """Names some project's sandbox_env passes only to its own sessions."""
        selected = set()
        for project in projects.load(PROJECT_PATH).values():
            try:
                selected.update(projects.sandbox_env_config(project)[1])
            except ValueError:
                continue
        return selected

    def _hand_over(self, s: Session) -> None:
        """Bind what the current request carried (hostenv.py) to the start it makes, before its thread runs.
        Every attempt gets its own or nothing; a Direct session runs outside a sandbox and gets nothing."""
        s.handed = hostenv.current() if s.runtime != "direct" else None
        had, s.handed_env, s.handed_warning = bool(s.handed_env), [], ""
        if s.handed:
            s.handed_env = sorted(s.handed["values"])
            audit({"event": "host-env", "session": s.id, "names": s.handed_env, "mapped": sorted(s.handed["environment"])})
        elif had:
            s.handed_warning = ("Your computer handed them to its previous start, not to this one. Start it again from "
                                "that computer with the server's switch on.")

    def host_env_offer(self, entry: dict) -> dict | None:
        """This computer's environment files for a start on that server, None while its switch is off."""
        if entry.get("env_files") is not True or entry.get("mode") != "service":
            return None
        offered = hostenv.offer(self.policy.get("env_files") or [], read_json(PERSONAL_SETTINGS, {}), self._sandbox_env_selected())
        if offered:
            audit({"event": "host-env-offered", "environment": entry["id"], "names": sorted(offered["values"]),
                   "mapped": sorted(offered["environment"])})
        return offered

    def _env_files(self, s: Session | None = None, quiet: bool = False) -> dict:
        """The values of Settings › Sandbox › Environment files at this start, also kept in common.HOST_ENV:
        hole expands $NAME in library/include paths with them, piperd's checks of those paths must too.
        What the user's computer handed to this session (hostenv.py) fills in the names these files lack.
        A missing file or a skipped line goes to piperd.log and Audit by name, never by value."""
        values, report = projects.host_env_files(self.policy.get("env_files") or [])
        handed = s.handed if s else None
        selected = self._sandbox_env_selected() if values or handed else set()
        common.HOST_ENV = {k: v for k, v in values.items() if k not in selected}   # = what _env gives hole
        if handed:
            values = {**handed["values"], **values}
            common.use_start_env({k: v for k, v in values.items() if k not in selected})
        if quiet:
            return values
        for f in report["files"]:
            if f["error"] or f["skipped"]:
                print("piperd: environment file %s: %s" % (f["path"], "; ".join(filter(None, [
                    f["error"], f["skipped"] and "skipped (shell syntax or reserved): " + ", ".join(f["skipped"])]))),
                      flush=True)
        if report["files"]:
            audit({"event": "env-files", "session": s.id if s else None,
                   "files": [{k: f[k] for k in ("path", "error", "skipped")} | {"loaded": len(f["loaded"])}
                             for f in report["files"]]})
        return values

    def _env(self, s: Session, file_env: dict | None = None) -> dict:
        selected = self._sandbox_env_selected()
        keep = {k: v for k, v in os.environ.items()
                if k not in selected and k not in ("GITLAB_TOKEN", "GITLAB_PAT", "PIPER_HOME", "HOLE_SETTINGS_FILE")
                and not k.startswith(("PIPER_", "ORCH_"))}
        # Settings › Sandbox › Environment files: read at this start (_start passes what its preflight checked),
        # so a changed file needs no piperd restart
        keep.update({k: v for k, v in (self._env_files(s) if file_env is None else file_env).items()
                     if k not in selected})
        keep.update({
            "HOME": s.hole_home,
            "PIPER_REAL_HOME": common.REAL_HOME,
            "DOCKER_CONFIG": os.environ.get("DOCKER_CONFIG") or os.path.join(common.REAL_HOME, ".docker"),
            "TERM": "xterm-256color", "COLORTERM": "truecolor",
        })
        if not s.hole_legacy:
            keep["HOLE_SETTINGS_FILE"] = s.hole_settings
        if PROJECT_PATH:
            keep["PROJECT_PATH"] = PROJECT_PATH
        project = projects.find(s.project, PROJECT_PATH) if s and s.kind == "project" else None
        if project:
            keep.update(projects.sandbox_env_values(project))
        return keep

    # ------------------------------------------------------------ pty events
    def _event_loop(self) -> None:
        while True:
            ev = self._events_q.get()
            if ev is None or self._stop_event.is_set():
                return
            try:
                self._on_pty_event(ev)
            except Exception as e:  # noqa: BLE001
                print("piperd: pty event: %s: %s" % (type(e).__name__, e), flush=True)

    def _on_pty_event(self, ev: dict) -> None:
        s = self.sessions.get(ev.get("id", ""))
        if s is None:
            self.hosts.on_event(ev)   # W2: a host shell's exit, else an id piperd forgot
            return
        if ev.get("ev") == "exit":
            self._on_exit(s, ev.get("rc"))
            return
        if ev.get("ev") == "log":
            s.log_error = "Terminal history could not be written. Check disk space and permissions." if ev.get("error") else ""
            s.save_activity()
            self.bump()
            return
        if ev.get("ev") == "tty":   # `piper attach` came or went (a closed tab included)
            n = 1 if ev.get("n") else 0
            if n != s.tty:
                s.tty = n
                s.tty_used = s.tty_used or bool(n)
                audit({"event": "tty-attach" if n else "tty-detach", "session": s.id})
                self.bump()
            return
        if ev.get("ev") != "data":
            return
        if s.permission_watch:
            self._permission_data(s, base64.b64decode(ev["data"]))
        if s.runtime == "direct":
            incoming = strip_ansi(base64.b64decode(ev["data"]).decode("utf-8", "replace"))
            before = re.sub(r"\s+", "", s.text[-256:]).lower()
            combined = before + re.sub(r"\s+", "", incoming).lower()
            if s.agent == "codex":
                # A quoted error in code, a diff or a user prompt is not a CLI failure.
                # Keep line boundaries and punctuation; flattening all whitespace also
                # matched our own detector constants and test fixtures in the terminal.
                prefix = s.text[-2048:]
                auth_failed = any(m.end() > len(prefix) for m in CODEX_AUTH_ERROR.finditer(prefix + incoming))
            else:
                auth_failed = any(combined.rfind(marker) >= 0 and combined.rfind(marker) + len(marker) > len(before)
                                  for marker in ("invalidapikey", "pleaserun/login"))
            s.text = (s.text + incoming)[-65536:]
            if auth_failed:
                login = "codex login" if s.agent == "codex" else "/login"
                s.phase_since = time.time()
                self._set(s, "attention", "agent-auth", "Agent authentication failed; run %s on the execution machine, then retry the task. No automatic retry." % login)
                return
            # Codex may draw its empty prompt while loading, then show hook trust.
            # An idle native CLI must still be watched for that later dialog.
            if s.state in ("starting", "spawning", "ready", "waiting") or s.state == "attention" and s.phase == "agent":
                screen = self._screen(s)
                if screen == "dialog":
                    self._set(s, "attention", "agent", "answer the agent's login, trust or hook review prompt in the terminal")
                elif screen == "ready" and s.state in ("starting", "spawning", "attention"):
                    self._set(s, "ready", "", "direct session: native agent permissions apply")
            return
        if self._task_pending(s) and s.state in ("working", "waiting"):
            # the human typed into the terminal first: typing the task now would interleave with it
            s.task_sent = True
            s.notice = "the task was not sent - work was already running in the terminal; paste it yourself (Composer ⌘E)"
            s.save()
            self.bump()
            self.pty.call("subscribe", id=s.id, data=False)
            return
        if self._task_pending(s) and s.state in ("attesting", "ready", "attention"):
            s.text = (s.text + strip_ansi(base64.b64decode(ev["data"]).decode("utf-8", "replace")))[-65536:]
            if s.state != "attesting":
                self._deliver_task(s)
            return
        if s.screen_wait:
            if s.state in ("ready", "attention"):
                s.text = (s.text + strip_ansi(base64.b64decode(ev["data"]).decode("utf-8", "replace")))[-65536:]
                self._watch_screen(s)
            else:   # a turn runs (the human answered and typed): Claude's prompt was there
                s.screen_wait = False
                self.pty.call("subscribe", id=s.id, data=False)
            return
        if s.state not in ("starting", "trust", "spawning"):
            return
        before = s.text
        joined = before + start_text(base64.b64decode(ev["data"]).decode("utf-8", "replace"))
        s.text = joined[-65536:]
        at = s.text.rfind(TRUST_PROMPT)
        answered = at >= 0 and "Launching sandbox for:" in s.text[at:]   # a replay after a restart
        if at >= 0 and not s.trust_seen and not answered:
            s.trust_seen = True
            self.pty.call("unlock", id=s.id)
            self._set(s, "trust", "trust", "hole asks whether to trust this project's settings - answer in the terminal")
            audit({"event": "trust-prompt", "session": s.id})
            return
        # Hole asks further questions after the launch banner (agent updates, the growth guard's
        # "Rebuild cleanly now (...)? [Y/n]", future ones). Only progress AFTER the last question
        # closes its input window; old phases must not immediately relock it. The same rule
        # handles chunked output and replay after a daemon reconnect. The trust prompt has its
        # own path above (one-shot, answered before "Launching sandbox for:").
        question = _last_question(s, before, len(joined) - len(s.text))
        progress = s.text[question[1]:] if question else s.text
        phase = ""
        launcher = "piper-" + s.agent if s.hole_cli_approvals else s.agent
        for needle, name in PHASES:
            if needle.format(agent=launcher) in progress:
                phase = name
        if question and not phase:
            text = question[2].strip()
            if UPDATE_PROMPT in text:
                qphase, detail = "update", "hole asks whether to update agents - answer Y, n or s in the terminal"
            else:
                qphase, detail = "prompt", "hole asks: " + text[-200:] + " - answer in the terminal"
            if s.state != "trust" or s.phase != qphase or s.detail != detail:
                self.pty.call("unlock", id=s.id)
                self._set(s, "trust", qphase, detail)
                audit({"event": "agent-update-prompt" if qphase == "update" else "hole-prompt", "session": s.id})
            return
        if phase and s.state == "trust":
            s.clear_at = max(s.clear_at, time.time())   # the keys that answered hole's question are no draft (9.12)
            self.pty.call("lock", id=s.id)
            self._set(s, "starting", detail="")   # the answered question is no longer the session's detail
        # "attach" too: both lines can arrive in one chunk when the agent dies at once
        if phase in ("agent", "attach") and s.agent_log is None and s.state in self.START_STATES:
            s.agent_log = self._start_service(self._capture_agent_log, "piper-agent-log-" + s.id, (s,))
        if phase and phase != s.phase:
            self._advance_start_phase(s, phase)
        if phase == "attach" and s.state == "starting":
            self._set(s, "attesting", "attach", "" if self.policy.get("attestation") is False else "verifying the sandbox")
            if self.policy.get("attestation") is False:
                self._attest(s)
            else:
                threading.Thread(target=self._attest, args=(s,), daemon=True).start()

    def _reattest(self, s: Session) -> None:
        """Attestation interrupted by a piperd restart: coverage is runtime state, redo L3 first."""
        if self.policy.get("attestation") is False:
            self._attest(s)
        else:
            threading.Thread(target=self._attest, args=(s, True), daemon=True).start()

    def _advance_start_phase(self, s: Session, phase: str) -> None:
        """Observed startup progress only moves forward; it never grants readiness."""
        order = [name for _, name in PHASES]
        with s.lock:
            if s.state not in ("starting", "spawning"):
                return
            if s.phase in order and order.index(phase) <= order.index(s.phase):
                return
            s.phase, s.phase_since = phase, time.time()
            s.save()
        if phase in ("agent", "attach"):   # hole builds the image before it starts the agent
            self._rebuild_done(s)
        self.bump()

    # ------------------------------------------------------------ 9.54 image rebuild at the next start
    def image_rebuild(self) -> dict:
        """The pending image rebuild: {} = none, else {at} and {session} once a start took it."""
        cur = read_json(IMAGE_REBUILD_FILE, {})
        at = cur.get("at") if isinstance(cur, dict) else None
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            return {}
        out: dict = {"at": at}
        if isinstance(cur.get("session"), str) and cur["session"]:
            out["session"] = cur["session"]
        return out

    def set_image_rebuild(self, on: bool) -> dict:
        """Arm (on) or cancel the rebuild: the next start of any session runs `hole start -r`. Cancelling
        while a start already took it leaves that hole build alone (it is under way)."""
        with _REBUILD_LOCK:
            if on and not self.image_rebuild():
                write_json(IMAGE_REBUILD_FILE, {"at": time.time()})
            elif not on:
                try:
                    os.unlink(IMAGE_REBUILD_FILE)
                except FileNotFoundError:
                    pass
        audit({"event": "image-rebuild", "on": on})
        self.bump()
        return {"image_rebuild": self.image_rebuild()}

    def _claim_rebuild(self, s: Session) -> bool:
        """The start being spawned takes the pending rebuild - one `-r` at a time: while another session
        that took it is still starting, this one does not (two parallel builds of one image). A start that
        failed before the agent left it taken; the next start takes it over."""
        with _REBUILD_LOCK:
            cur = self.image_rebuild()
            if not cur:
                return False
            if self._rebuild_busy(cur, s):
                return False
            write_json(IMAGE_REBUILD_FILE, {"at": cur["at"], "session": s.id})
        audit({"event": "image-rebuild-start", "session": s.id})
        return True

    def _rebuild_busy(self, cur: dict, s: Session) -> bool:
        """Another session holds the rebuild and is still starting (it builds, or will): not a second `-r`."""
        other = self.sessions.get(cur.get("session", ""))
        return other is not None and other.id != s.id and other.state in self.START_STATES + ("preflight", "preparing")

    def _reserve_rebuild(self, s: Session) -> bool:
        """The start dialog's button: the rebuild belongs to this new session (no other start takes it
        meanwhile). Refused while another start builds - two `-r` of one image would race."""
        with _REBUILD_LOCK:
            cur = self.image_rebuild()
            if self._rebuild_busy(cur, s):
                audit({"event": "image-rebuild-busy", "session": s.id, "holder": cur.get("session")})
                return False
            write_json(IMAGE_REBUILD_FILE, {"at": cur.get("at") or time.time(), "session": s.id})
        audit({"event": "image-rebuild", "on": True, "session": s.id})
        return True

    def _rebuild_done(self, s: Session) -> None:
        """hole got past the build (it starts the agent): the rebuild this session took is done."""
        if not s.rebuild:
            return
        with _REBUILD_LOCK:
            if self.image_rebuild().get("session") != s.id:
                return
            try:
                os.unlink(IMAGE_REBUILD_FILE)
            except FileNotFoundError:
                return
        audit({"event": "image-rebuild-done", "session": s.id})

    def _startup_progress_loop(self) -> None:
        """Observe quiet Hole starts off the PTY/mailbox threads, at most once per 3 s."""
        while not self._stop_event.wait(3):
            for s in list(self.sessions.values()):
                try:
                    self._startup_progress(s)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    pass   # progress is best effort, never a startup gate

    def _startup_progress(self, s: Session) -> None:
        """Read this instance's container status, without logs, env or mount contents."""
        if s.runtime == "direct":
            return
        if s.state not in ("starting", "spawning") or not s.pid or s.phase == "attach":
            return
        inst = s.instance or self._instance(s)
        if not inst:
            return
        r = subprocess.run([DOCKER_BIN, "ps", "-a", "--filter", "label=com.docker.compose.project=" + inst,
                            "--format", '{{.Label "com.docker.compose.service"}}\t{{.State}}\t{{.Status}}'],
                           capture_output=True, text=True, timeout=2)
        if r.returncode:
            return
        rows = dict((parts[0], parts[1:]) for line in r.stdout.splitlines()
                    if len(parts := line.split("\t", 2)) == 3)
        agent = rows.get("agent", [])
        docker = rows.get("docker", [])
        if agent and agent[0] == "running":
            phase = "agent"
        elif docker and "(healthy)" not in docker[1]:
            phase = "dind"
        elif docker:
            phase = "agent"
        elif "gateway" in rows:
            phase = "gateway"
        else:
            return
        self._advance_start_phase(s, phase)

    def _instance(self, s: Session) -> str | None:
        for f in glob.glob(os.path.join(s.hole_dir, "instances", "*.json")):
            d = read_json(f, {})
            if d.get("cliPID") == s.pid:
                return d.get("instanceName")
        return None

    def _attest(self, s: Session, redo_preflight: bool = False) -> None:
        """L4. Any exception fails the session (fail-closed), never leaves it in `attesting`."""
        try:
            self._attest_inner(s, redo_preflight)
        except Exception as e:  # noqa: BLE001
            if self.policy.get("attestation") is False:
                self._attest_done(s, {"ok": True, "failures": [], "checks": 0, "skipped": True})
                return
            self._fail(s, ["attestation crashed: %s: %s" % (type(e).__name__, e)])
        finally:
            common.use_start_env(None)

    def _attest_inner(self, s: Session, redo_preflight: bool) -> None:
        if self.policy.get("attestation") is False:
            # Instance metadata is also used by sandbox files/logs; one lookup, never a start gate.
            s.instance = s.instance or self._instance(s)
            self._attest_done(s, {"ok": True, "failures": [], "checks": 0, "skipped": True})
            return
        if redo_preflight or not s.coverage:
            # after a piperd restart: L3 again, so L4 has the candidate list it needs
            if s.handed_env and not s.handed:
                self._fail(s, ["Piper restarted during this start and no longer has the environment files handed over "
                               "from your computer - start the session again"])
                return
            if s.handed or not common.HOST_ENV:
                self._env_files(s, quiet=True)
            base, _ = self._base_settings(s)
            pf = self._preflight(s, base)
            if self.policy.get("attestation") is False:
                self._attest_done(s, {"ok": True, "failures": [], "checks": 0, "skipped": True})
                return
            # the sandbox may run already: keep the identities pinned at its start (and what the GUI detached).
            # Only over-mounts of the ORIGINAL coverage keep (their original) identity: a glob match that
            # appeared after the start is in the fresh list, but hole never mounted it - no id, covers nothing
            prev = {c.get("root"): c for c in s.coverage or []}
            for c in pf["coverage"]:
                old = prev.get(c.get("root")) or {}
                fresh = c.get("ids") if isinstance(c.get("ids"), dict) else {}
                if isinstance(old.get("ids"), dict):
                    c["ids"] = {o: v for o, v in old["ids"].items() if o in (c.get("overmounts") or [])}
                else:   # a session started before identities were recorded: the fresh ones, of its own mounts only
                    c["ids"] = {o: v for o, v in fresh.items() if o in (old.get("overmounts") or [])}
                # F-N11-1: the parents pinned at the start too (none for a session started before: fail closed)
                c["pids"] = {o: v for o, v in (old.get("pids") or {}).items() if o in (c.get("overmounts") or [])} \
                    if isinstance(old.get("ids"), dict) else \
                    {o: v for o, v in (c.get("pids") or {}).items() if o in (old.get("overmounts") or [])}
                if old.get("detached"):
                    c["detached"] = list(old["detached"])
            s.coverage, s.mount_roots = pf["coverage"], list(pf.get("mount_roots") or [])
            s.excludes = list(((pf.get("effective") or {}).get("files") or {}).get("exclude") or [])
            if pf["blocks"]:   # incl. settings-changed: hole runs what was approved, not what is on disk now
                self._fail(s, ["preflight at attestation: " + "; ".join(
                    "%s %s" % (b["kind"], b["path"]) for b in pf["blocks"][:5])])
                return
        time.sleep(0.3)
        inst = None
        for _ in range(40):
            if self.policy.get("attestation") is False:
                self._attest_done(s, {"ok": True, "failures": [], "checks": 0, "skipped": True})
                return
            inst = self._instance(s)
            if inst:
                break
            time.sleep(0.25)
        if not inst:
            self._fail(s, ["hole instance for pid %s not found in %s" % (s.pid, s.hole_home)])
            return
        s.instance = inst
        home_in = s.hole_home
        allowed_roots = list(s.mount_roots) + [s.path] + self.allowed_sources(s)   # incl. a worktree's main .git
        mount = (self.codex_in(s, home_in), s.codex_home) if s.claude_mode == "none" else \
            (home_in + "/.claude", s.cfg if s.claude_mode == "session" else os.path.join(common.REAL_HOME, ".claude"))
        if self.policy.get("attestation") is False:   # 9.46 attestation off: ready as soon as hole runs
            res = {"ok": True, "failures": [], "checks": 0, "skipped": True}
        else:
            res = guard.attest(DOCKER_BIN, inst, s.coverage, mount, self.forbidden(s),
                               self.allowed_sources(s), os.path.join(s.hole_dir, "tmp"), s.path,
                               self._policy(s), allowed_roots,
                               git_hidden=guard.git_excluded(s.excludes or []))
        if self.policy.get("attestation") is False:
            res = {"ok": True, "failures": [], "checks": 0, "skipped": True}
        self._attest_done(s, res)

    def _attest_done(self, s: Session, res: dict) -> None:
        """Release the startup input lock after verification, or immediately when L4 is disabled."""
        if self.policy.get("security_strict") and (res.get("skipped") or s.security_sandbox_rev not in (-security.REV, security.REV)):
            res = {"ok": False, "failures": ["Strict requires a session started with Strict and actual sandbox verification; start a new session"], "checks": 0}
        s.attest = res
        if self.policy.get("security_strict") and res.get("ok") and not res.get("skipped"):
            s.security_sandbox_rev = security.REV
        audit({"event": "attest", "session": s.id, "instance": s.instance, "ok": res["ok"],
               "failures": res["failures"]})
        if not res["ok"]:
            self._fail(s, res["failures"])
            return
        self.pty.call("unlock", id=s.id)
        self._set(s, "ready", "", "isolation not verified (off in Settings -> Security)" if res.get("skipped")
                  else "isolation verified (%d checks)" % res["checks"])
        if s.agent == "codex":
            codexcfg.mark_enabled()
        if self._task_pending(s):
            self._deliver_task(s)   # now, or from _on_pty_event once Claude's screen allows it
        elif self._screen(s) == "ready":
            self.pty.call("subscribe", id=s.id, data=False)   # from now on: exit events only
        else:   # a resumed session: nothing typed (inbox, issue state) before a dialog is answered (review 2026-10-05)
            s.screen_wait, s.text = True, ""
            self.pty.call("subscribe", id=s.id, **{"from": 0})   # the whole screen again: what came while attesting too

    @staticmethod
    def _dialog_up(s: Session) -> bool:
        """Claude / Codex shows a dialog (or its screen is not seen at the prompt yet): no typing."""
        return s.screen_wait or (s.runtime == "direct" and s.state == "attention" and s.phase == "agent") or (
            s.state == "attention" and s.detail.startswith(("Claude is asking", "Codex is asking")))

    def _watch_screen(self, s: Session) -> None:
        """A ready session with no task, its screen not seen at Claude's prompt yet: a dialog (folder
        trust, login) makes it attention; the prompt ends the watch (at_prompt allows typing then)."""
        screen = self._screen(s)
        if screen == "ready":
            s.screen_wait = False
            if s.state == "attention" and s.detail.startswith(("Claude is asking", "Codex is asking")):
                self._set(s, "ready", "", "isolation verified")
            self.pty.call("subscribe", id=s.id, data=False)   # from now on: exit events only
        elif screen == "dialog" and s.state == "ready":
            self._set(s, "attention", None, "%s is asking (e.g. whether you trust the folder%s) - answer in the terminal"
                      % (s.agent.capitalize(), ", or to log in" if s.agent == "codex" else ""))

    def _screen(self, s: Session) -> str:
        """claude_screen of the startup output. Once the main screen came after a dialog (folder
        trust...), the keys that answered it are no draft: they do not hold automatic text (9.12)."""
        screen = claude_screen(s.text, s.agent)
        if screen == "ready" and not s.dialog_done and had_dialog(s.text, s.agent):
            s.dialog_done = True
            s.clear_at = max(s.clear_at, time.time())
            if s.hold:
                s.hold = ""
                self.bump()
        return screen

    def _task_pending(self, s: Session) -> bool:
        return bool(s.task) and not s.task_sent and not s.task_held and not s.compact_wait   # W8: not while /compact runs

    def _deliver_task(self, s: Session) -> None:
        """Type the task only into Claude's main screen. While a dialog (folder trust...) is
        up, the human answers it first - Enter would pick the dialog's default."""
        if hasattr(self, "quiet") and self.quiet.blocked(s.id):
            return
        screen = self._screen(s)
        if screen == "dialog":
            if s.state == "ready":
                self._set(s, "attention", None, "%s is asking (e.g. whether you trust the folder%s) - answer in the terminal, "
                                                "the task is sent afterwards"
                          % (s.agent.capitalize(), ", or to log in" if s.agent == "codex" else ""))
            return
        if screen != "ready" or getattr(s, "task_sending", False):
            return
        s.task_sending = True
        run = s.request_run

        def send() -> None:
            try:
                time.sleep(1.5)   # let Claude Code finish drawing its prompt
                if claude_screen(s.text, s.agent) != "ready":   # a dialog came up meanwhile: wait for it
                    return
                if not self.auto_type_ok(s):   # the human writes already: the next output retries
                    if s.state == "attention" and s.detail.startswith(("Claude is asking", "Codex is asking")):
                        # the dialog is answered (its keys count as typing): say what holds the task now
                        self._set(s, None, None, "the task waits - you typed in the terminal; \"Send now\" on the "
                                                 "card types it")
                    return
                if s.compact_first:   # W8: shrink the resumed conversation first, the task follows its SessionStart
                    s.compact_first = False
                    if s.agent == "claude":
                        if not self.type_text(s, "/compact"):   # the human's keys came first: left to them
                            s.save()
                            return
                        stamp = s.compact_wait = time.time()
                        s.detail = "compacting the conversation - the new task follows"
                        s.save()
                        self.bump()   # (screen data stays subscribed: the task needs the prompt seen again)
                        threading.Thread(target=self._compact_watchdog, args=(s, stamp), daemon=True,
                                         name="compact-" + s.id).start()
                        return
                with s.turn_action_lock:
                    if s.request_run != run or not self._task_pending(s):
                        return
                    # Fence the first send on disk too. A lost reply or restart
                    # must not turn a partially delivered task into a fresh paste.
                    s.task_held = True
                    s.save()
                    try:
                        if not self.type_text(s, self._shared_tree_note(s) + s.task):
                            return
                        s.task_held, s.task_sent = False, True
                    finally:
                        if s.task_held:
                            s.hold = self.HOLD_SUBMIT_TEXT
                            self.bump()
                if s.state == "attention" and asking_detail(s.detail):
                    s.state, s.detail = "ready", "isolation verified"
                s.save()
                self.bump()
                self.pty.call("subscribe", id=s.id, data=False)   # from now on: exit events only
            except Exception as e:  # noqa: BLE001
                print("piperd: task for %s: %s: %s" % (s.id, type(e).__name__, e), flush=True)
            finally:
                s.task_sending = False
        threading.Thread(target=send, daemon=True).start()

    COMPACT_MAX_S = 240   # W8: no SessionStart(compact) by then (nothing to compact, an old CLI): the task goes anyway

    def _compact_watchdog(self, s: Session, stamp: float) -> None:
        time.sleep(self.COMPACT_MAX_S)
        if s.compact_wait == stamp:
            self._compact_done(s, "the compaction did not report back - the task was typed anyway")

    def _compact_done(self, s: Session, notice: str = "") -> None:
        """W8: /compact finished (its SessionStart hook) or timed out: Claude sits at its prompt, the task goes."""
        with s.lock:
            if not s.compact_wait:
                return
            s.compact_wait = 0.0
            if s.state in ("working", "waiting") and not s.subagents and not s.background_tasks:
                s.state, s.since = "ready", time.time()   # a slash command is no turn: back at the prompt
            if s.detail.startswith("compacting the conversation"):
                s.detail = ""
            if notice:
                s.notice = notice
            s.save()
        self.bump()
        if self._task_pending(s) and s.state in ("ready", "attention"):
            self._deliver_task(s)

    def continue_session(self, sid: str, task: str) -> dict:
        """W8: go on with an ended session's conversation on a new task - resumed exactly (never a fresh
        start), compacted first (Claude), then the task typed as a start task is."""
        if not isinstance(task, str) or not task.strip() or len(task) > 20000:
            raise ValueError("task must be 1..20000 characters")
        return self.resume_conversation(sid, task=task, compact=True)

    def _shared_tree_note(self, s: Session) -> str:
        """Two Claudes in one checkout: tell the newcomer who else writes there."""
        sib = self.siblings(s)
        if not sib:
            return ""
        who = "; ".join("\"%s\"%s" % (x.title, (" (task: %s)" % x.task.strip().splitlines()[0][:160]) if x.task.strip() else "")
                        for x in sib)
        return ("[piper] %s is also working in the same working tree on the same git branch right now. "
                "Do not change the files it works on, and expect git status/diff to show its changes "
                "too. You share one repository: do not switch branches, rebase or reset, and commit "
                "only your own files.\n\n" % who)

    AGENT_LOG_MAX = 256 << 10
    AGENT_LOG_TIMEOUT = 120.0
    START_STATES = ("spawning", "trust", "starting", "attesting")
    STARTING = ("preflight", "preparing") + START_STATES

    def _capture_agent_log(self, s: Session) -> None:
        """Follow the agent container's output from `Starting claude agent` until attestation
        ends, into <session>/agent-start.log. An agent that dies on start (a failing prestart
        hook, the CLI not found) is removed by hole within seconds - this is the only record
        of why. The exit code is appended when the container stops while still starting."""
        path = os.path.join(s.dir, "agent-start.log")
        deadline = time.monotonic() + self.AGENT_LOG_TIMEOUT
        name = None
        while not self._stop_event.is_set() and time.monotonic() < deadline and s.state in self.START_STATES:
            inst = s.instance or self._instance(s)
            if not inst:
                self._stop_event.wait(0.2)
                continue
            name = inst + "-agent-1"   # compose project = instance, service = agent
            try:
                with open(path, "wb") as out:
                    p = subprocess.Popen([DOCKER_BIN, "logs", "-f", name], stdout=out,
                                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
                    while p.poll() is None:
                        if (self._stop_event.is_set() or time.monotonic() >= deadline
                                or s.state not in self.START_STATES or out.tell() > self.AGENT_LOG_MAX):
                            p.terminate()   # attested (or failed): Claude's own screen is not logged
                            break
                        self._stop_event.wait(0.2)
                    try:
                        p.wait(5)
                    except subprocess.TimeoutExpired:   # a docker CLI that ignores TERM: never a zombie
                        p.kill()
                        p.wait(5)
            except (OSError, subprocess.TimeoutExpired) as e:
                audit({"event": "agent-log-failed", "session": s.id, "error": str(e)})
                return
            try:
                with open(path, "rb") as f:
                    got = f.read(4096)
            except FileNotFoundError:   # the ended session may already have been removed
                return
            if b"No such container" in got and len(got) < 300:
                self._stop_event.wait(0.2)   # not created yet
                continue
            if p.returncode == 0 and s.state in self.START_STATES:   # the container stopped by itself
                try:
                    r = subprocess.run([DOCKER_BIN, "inspect", "-f", "{{.State.ExitCode}} {{.State.Error}}", name],
                                       capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
                except (OSError, subprocess.TimeoutExpired):
                    return
                if r.returncode == 0:
                    with open(path, "ab") as f:
                        f.write(("\n[piperd] agent container exited: code %s\n" % r.stdout.strip()).encode())
            return

    def _agent_log_tail(self, s: Session, lines: int = 12) -> str:
        if s.agent_log:
            s.agent_log.join(5)   # the container is gone: `docker logs -f` has ended or is about to
        try:
            with open(os.path.join(s.dir, "agent-start.log"), "rb") as f:
                text = strip_ansi(f.read()[-8192:].decode("utf-8", "replace"))
        except OSError:
            return ""
        if "No such container" in text and len(text) < 300:
            return ""   # never caught it: hole removed it before `docker logs` got there
        return " | ".join([ln.strip() for ln in text.splitlines() if ln.strip()][-lines:])[-1500:]

    def _fail(self, s: Session, why: list[str]) -> None:
        died = ("no such object", "No such container", "is not running")   # incl. guard.AGENT_NOT_RUNNING
        if any(m in w for w in why for m in died):
            # the agent stopped (or hole already removed it) before attestation: it died on start
            tail = self._agent_log_tail(s)
            why = (["the agent container stopped right after start (hole: \"cannot attach to a stopped container\") - "
                    "most likely the prestart hook or the CLI start failed"]
                   + ["agent output: " + tail if tail else
                      "the agent output could not be captured (%s)" % os.path.join(s.dir, "agent-start.log")]
                   + s.hook_problems + why)
        self._set(s, "error", "", "attestation failed: " + "; ".join(why)[:3000])
        try:
            self.pty.call("signal", id=s.id, sig="TERM")
        except PtyHostError:
            pass

    def _session_down(self, s: Session) -> None:
        """The sandbox ended (or never started): what an extension granted it goes (9.150)."""
        for f in extensions.each("session_down"):
            try:
                f(self, s)
            except Exception as e:  # noqa: BLE001 - one extension's failure never blocks the exit
                audit({"event": "extension-session-down-failed", "session": s.id, "error": str(e)[:300]})

    def _on_exit(self, s: Session, rc) -> None:
        with s.lock:   # with _start's "starting": one of the two goes first, an exit is never overwritten (9.59)
            if s.rc is not None and s.state not in ACTIVE:
                return   # a second exit event of the same process (a ptyhost reconnect): handled once
            # ptyhost reports a signal death as -signum; hole itself exits 143 on SIGTERM, so a
            # KILLed hole (_stop_nudge) gets the same 128+n convention (the GUI reads 137)
            retired, s.request_run = s.request_run, secrets.token_hex(16)
            s.rc = 128 - rc if isinstance(rc, int) and rc < 0 else rc
            if s.state != "error":
                # no stale "isolation verified"; an end nobody asked for (a crash, an OOM kill) is said so -
                # the queue lists it under Needs you (feed.derive_actions)
                crashed = s.rc not in (0, 130, 143, None) and not s.stop_first
                # F1-6: hole failing before the agent ran (no docker compose, a bad setting) says why only
                # in the terminal - its last line goes with the message
                why = next((ln.strip() for ln in reversed(s.text.splitlines()) if ln.strip()), "") \
                    if crashed and s.state in self.START_STATES else ""
                why = common.scrub(common.no_bidi(why[:200]))   # terminal text: a token on the command line stays there
                s.state, s.since, s.handed = "exited", time.time(), None
                s.detail = "%s ended unexpectedly (code %s)%s" % (s.agent.capitalize(), s.rc, ": " + why if why else "") \
                    if crashed else ""
        self._retire_requests(s, retired)
        self._session_down(s)
        self._reap_ended(s)   # its stacks: stopped GRACE_S later by the reap thread, never here
        try:
            if self._login_copy_back(s):
                s.notice = "login saved to the template"
        except OSError:
            pass
        threading.Thread(target=self._network_log, args=(s,), daemon=True).start()
        threading.Thread(target=self._compress_terminal_log, args=(s,), daemon=True).start()
        s.save()
        self.bump()
        audit({"event": "exit", "session": s.id, "rc": rc})
        if s.parent and not (s.handoff or {}).get("reported"):
            threading.Thread(target=self._set_handoff, args=(s, "", False), daemon=True).start()

    def _network_log(self, s: Session) -> None:
        """hole -n writes <session HOME>/.hole/logs/<project>/network-access-<agent>-<id>.log at exit."""
        if s.runtime == "direct":
            return
        if not s.instance:
            s.instance = self._instance(s)
        if not s.instance:
            return
        iid = s.instance.rsplit("-", 1)[-1]
        for _ in range(40):   # the watchdog finishes teardown after the CLI exits
            files = glob.glob(os.path.join(s.hole_dir, "logs", "*",
                                           "network-access-%s-%s.log" % (s.agent, iid)))
            if files:
                break
            time.sleep(0.5)
        else:
            return
        allowed, denied = 0, []
        try:
            with open(files[0], errors="replace") as f:
                for line in f:
                    if "DENIED" in line:
                        name = line.replace("DENIED", "").strip(" \t:-\n")
                        if name and name not in denied:
                            denied.append(name[:200])
                    elif "ALLOWED" in line:
                        allowed += 1
        except OSError:
            return
        s.network = dict(s.network or {}, denied=denied[:200], allowed_count=allowed)
        try:
            s.save()
        except OSError:   # the session dir went away meanwhile (removed by hand)
            return
        self.bump()

    # ------------------------------------------------------------ L5 runtime watcher (6.6)
    def _sync_watch(self) -> None:
        """Clear disabled runtime warnings and start L5 only while enabled; cancel old scans on disable."""
        with self.lock:
            if not self._background_enabled or self._stop_event.is_set():
                return
            off = self.policy.get("l5_action") == "off"
            for s in self.sessions.values():
                legacy = s.state == "attention" and (
                    off and s.detail.startswith("L5:") or self._git_hole() and s.detail.startswith("git guard:"))
                if off and s.watch or legacy:
                    if off:
                        s.watch = []
                    if legacy:
                        s.state, s.since, s.detail = "waiting" if s.idle else "working", time.time(), ""
                    s.save()
            if off:
                self._watch_stop.set()
                return
            if self._watch_thread is not None and self._watch_thread.is_alive() and not self._watch_stop.is_set():
                return
            self._watch_stop = threading.Event()
            self._watch_thread = self._start_service(self._watch_loop, "piper-l5", (self._watch_stop,))

    def _watch_loop(self, stop: threading.Event) -> None:
        last: dict[str, float] = {}
        while not stop.wait(2):
            for s in list(self.sessions.values()):
                if s.state not in ("ready", "working", "waiting", "attention") or not s.coverage or \
                        self.policy.get("l5_action") == "off":   # 9.46 l5_watch off
                    continue
                every = WATCH_INTERVAL * (4 if s.kind == "advisor" else 1)   # $PROJECT_PATH is big
                if time.time() - last.get(s.id, 0) < every:
                    continue
                last[s.id] = time.time()
                try:
                    self._watch(s, stop)
                except Exception as e:  # noqa: BLE001
                    print("piperd: L5 %s: %s" % (s.id, e), flush=True)

    def _watch(self, s: Session, stop: threading.Event | None = None) -> None:
        """A sensitive file that appeared after the start is NOT over-mounted (globs are
        expanded once, K7): warn, or stop the session when policy says l5_action=stop."""
        if self.policy.get("l5_action") == "off" or stop is not None and stop.is_set():
            return
        new, cut = [], []
        skip = [guard._host(x, common.REAL_HOME) for x in self.policy.get("scan_skip_roots") or []]
        for c in s.coverage:
            if self.policy.get("l5_action") == "off" or stop is not None and stop.is_set():
                return
            if c.get("kind") == "include" or any(guard._inside(c["root"], sk) for sk in skip):
                continue   # includes are config dirs outside any project; L3 checked them at start
            # a GUI op detached some; a sandbox may have moved a mountpoint's parent (identity changed)
            intact = guard.intact_overmounts(c)
            over = set(c.get("overmounts") or []) - set(c.get("detached") or []) if intact is None else intact
            truncated: list[str] = []
            cands = guard.scan_candidates(c["root"], {**self.policy,
                "candidates": self.policy.get("l5_candidates", self.policy.get("candidates", []))}, over, truncated)
            new += [os.path.join(c["root"], x) for x in guard.uncovered(c["root"], cands, over)]
            cut += [os.path.join(c["root"], x) for x in truncated]
        with self.lock:
            if self.policy.get("l5_action") == "off" or stop is not None and stop.is_set():
                return
            if cut:   # a tree that grew past max_depth / the symlink budget: not silently unwatched
                new += ["[scan incomplete] " + p for p in cut[:5]]
            fresh = [p for p in new if p not in s.watch]
            legacy_flag = s.state == "attention" and s.detail.startswith("L5:")
            if not fresh and not legacy_flag:
                return
            if fresh:
                s.watch = sorted(set(s.watch) | set(fresh))
                audit({"event": "l5-uncovered", "session": s.id, "paths": fresh})
            if fresh and self.policy.get("l5_action") == "stop":
                self._fail(s, ["L5: new sensitive file(s) visible in the sandbox: " + ", ".join(fresh[:5])])
                return
            if legacy_flag:   # old flag-only warnings changed the activity state, even while the agent worked
                s.state, s.since, s.detail = "waiting" if s.idle else "working", time.time(), ""
            s.save()
            self.bump()

    # ------------------------------------------------------------ git on the host (8)
    def hidden_for(self, s: Session):
        """`hidden(repo-relative path)` for what this session must not see through piperd:
        policy candidates, the effective hole excludes of its project, anything outside its
        project dir (a project may be a subdirectory of a repository)."""
        cands = list(self.policy["candidates"])
        excludes = list(s.excludes or [])
        top = self._session_top(s)
        if top is None:
            return lambda p: True   # the repository cannot be told: nothing is shown
        moved = self._broken_overmounts(s)[0]
        if moved:   # N10: the real hidden files live on under names the rule does not hide - every file is hidden
            def hide_all(p: str) -> bool:
                return True
            hide_all.moved = moved
            return hide_all
        proj = os.path.realpath(s.path)

        def hidden(p: str) -> bool:
            rel = os.path.relpath(os.path.join(top, p), proj)
            if rel == ".." or rel.startswith("../"):
                return True
            return guard.hidden_by(cands, rel) or guard.hidden_by(excludes, rel)
        return hidden

    def _git_view_hidden(self, view):
        """Use the same effective visibility at preview, execution and publication."""
        hidden = self.hidden_for(view)
        if isinstance(view, TreeView):   # also project_hidden of `<key>@<name>`: the worktree's settings ∪ the checkout's
            p = projects.find(view.project, PROJECT_PATH)
            rule = self.project_hidden(p) if p else Unreadable("worktree %s is gone" % view.tree)
            if isinstance(rule, Unreadable):
                hidden = rule
            else:
                own_rule = hidden

                def hidden(q, h1=own_rule, h2=rule):
                    return h1(q) or h2(q)
                for k in ("moved", "git_hidden", "unmounted"):   # N10 / R1+ flags _git_run reads
                    v = getattr(own_rule, k, None) or getattr(rule, k, None)
                    if v:
                        setattr(hidden, k, v)
        if not isinstance(hidden, Unreadable):
            hidden.refresh = lambda: self._git_view_hidden(view)
        return hidden

    def _broken_overmounts(self, s: Session) -> tuple[list[str], list[str]]:
        """N10: the over-mounts of s's running sandbox whose identity pinned at the start is no longer at their path
        (and no GUI operation detached them): (moved, replaced). moved - anything but a regular file in the parent
        directory pinned at the start (F-N11-1: a stand-in FILE after the parent moved too): the
        sandbox moved the mount's parent (the mount goes along, verified with Docker Desktop) and the REAL hidden
        files now sit on the host under a name the isolation rule does not hide - host git / reads by name hand
        them out (`git add cfgx` staged them card-free). replaced - another regular file at the path in the pinned
        parent: a host editor's temp + rename or host git's checkout (the content keeps its hidden name, by-name
        checks still apply). Replacement alone does not require a Git approval; moving the parent does."""
        moved: list[str] = []
        replaced: list[str] = []
        if s.state not in self.SANDBOX_STATES or s.state in self.PRE_SANDBOX_STATES:
            return moved, replaced
        for c in s.coverage or []:
            if c.get("kind") == "include" or not c.get("root") or not isinstance(c.get("ids"), dict):
                continue
            intact = guard.intact_overmounts(c) or set()
            for o in sorted(set(c.get("overmounts") or []) - set(c.get("detached") or []) - intact):
                if not isinstance(c["ids"].get(o), list):
                    continue   # not there at the start: nothing pinned, nothing moved
                full = os.path.join(c["root"], o)
                pid = (c.get("pids") or {}).get(o) if isinstance(c.get("pids"), dict) else None
                try:   # F-N11-1: a regular file in the very directory pinned at the start - else a stand-in
                    st, pst = os.lstat(full), os.lstat(os.path.dirname(full))
                    editor = _stat.S_ISREG(st.st_mode) and pid == [pst.st_dev, pst.st_ino] and \
                        guard.direct_path(c["root"], o)
                except OSError:
                    editor = False
                (replaced if editor else moved).append(full)
        return moved, replaced

    def project_hidden(self, p: dict):
        """What the Global agent may not read in project `p`: the same rule the project's own
        session lives under - policy candidates + the effective hole excludes (base, the
        project's .hole/settings.json, profile) - plus every .git.

        The project's settings file is sandbox-writable: removing an exclude from it (or
        breaking it) must not reveal anything, so the excludes are the union over its live,
        its last approved version and what a session of it pinned at start; without the base
        settings everything is hidden (fail closed) - an Unreadable rule, which the GUI shows as
        one "policy unreadable" flag (S2)."""
        cands = list(self.policy["candidates"])
        profile = p["profile"] or holehome.PROJECT_PROFILE
        try:
            base, _ = self._base_settings()
            excludes = set((guard.effective(base, {}, profile).get("files") or {}).get("exclude") or [])
        except (ValueError, OSError, KeyError, TypeError, RecursionError) as e:
            return Unreadable("the base hole settings cannot be read: %s" % e)
        # A linked worktree (`<base>@<name>`) lies in its checkout's repository and, when an agent added it,
        # inside that checkout's sandbox: its own settings file is as writable as the rest of it, so the
        # checkout's rule counts too - removing an exclude in the worktree must not reveal anything.
        roots = [p["path"]]
        bp = projects.find(p["base"], PROJECT_PATH) if p.get("source") == "worktree" and p.get("base") else None
        if p.get("source") == "worktree" and (not bp or not bp.get("path")):
            return Unreadable("the checkout of worktree %s is unknown" % p.get("key"))
        if bp:
            roots.append(bp["path"])
        docs = []
        approved = read_json(common.APPROVED_FILE, {})
        for root in roots:
            try:
                docs.append(json.loads(common.safe_read(root, ".hole/settings.json", 1 << 20).decode() or "{}"))
            except (OSError, ValueError):
                pass   # missing or unreadable now: the approved version still counts
            real_file = os.path.realpath(os.path.join(root, ".hole", "settings.json"))
            for k, v in approved.items():   # keyed by the path preflight saw (maybe not the real one)
                if k.endswith("/.hole/settings.json") and os.path.realpath(k) == real_file:
                    try:
                        docs.append(json.loads((v or {}).get("text") or "{}"))
                    except ValueError:
                        pass
        for d in docs:
            try:
                excludes |= set((guard.effective(base, d, profile).get("files") or {}).get("exclude") or [])
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                continue
        # Historical sessions often share a checkout. Resolve each distinct path
        # once here; the next rule evaluation still observes symlink changes.
        paths = {r: os.path.realpath(r) for r in roots}
        reals = set(paths.values())
        for s in list(self.sessions.values()):
            if not s.path or not s.excludes:
                continue
            if s.path not in paths:
                paths[s.path] = os.path.realpath(s.path)
            if paths[s.path] in reals:
                excludes |= set(s.excludes)
        git_hidden = guard.git_excluded(sorted(excludes))   # before the forced .git: does a sandbox see it hidden?
        if self.policy.get("hidden_git") is not False:   # 9.46 hidden_files off: hole's excludes only
            excludes.add(".git")
        excl = sorted(excludes)
        rule = lambda rel: guard.hidden_by(cands, rel) or guard.hidden_by(excl, rel)  # noqa: E731
        rule.git_hidden = git_hidden   # R1+: git_run project=<library> reads it (_git_run)
        return rule

    def _checkout_rule(self, p: dict):
        """project_hidden(p) for repository-relative paths (GitLab diffs): a checkout may be a
        subdirectory of its repository; a path outside it is another checkout's business."""
        rule = self.project_hidden(p)
        proj = os.path.realpath(p["path"])
        top = self.repo_top(proj)
        if top is None:
            return lambda path: True   # fail closed: an MR of this project shows no file content

        def hidden(path: str) -> bool:
            rel = os.path.relpath(os.path.join(top, path), proj)
            return not (rel == ".." or rel.startswith("../")) and rule(rel)
        return hidden

    def repo_top(self, path: str, record: str = "view") -> str | None:
        """The trusted repository root of a project dir, or None (callers fail closed).

        piperd runs git on the host in trees a sandbox writes; a .git planted there (a project
        without a repository, or a subdirectory project, has nothing for hole to mask) would
        hand git a sandbox-written config (filters, hooks, a gitdir: into another repository,
        another origin). So root, git dir and common dir are recorded per project once, while
        no sandbox can have written there, and git is trusted only while it answers the same.
        Since git is open in the sandbox (2026-10-01) its .git config is sandbox-written too:
        the record still pins WHICH repository (and origin, origin_gl), not its content.
        record: "start" (_start, before the sandbox) or "view" (GUI, poller) record only while
        no sandbox that could write the project runs; "" never records."""
        proj = os.path.realpath(path)
        derived = None
        with self._roots_lock:
            if self._roots is None or not isinstance(self._roots.get(proj), dict):
                self._roots = read_json(REPO_ROOTS_FILE, {})   # a row removed by hand stays removed
            rec = self._roots.get(proj)
            if not isinstance(rec, dict) and self._may_record(proj, record) in ("same", "enclosing") \
                    and (rec := self._linked_worktree_rec(proj)) is not None:
                # a linked worktree an agent added under a recorded checkout while its sandbox runs: proven by
                # files alone (a sandbox-free view records it the usual way below)
                self._roots[proj] = derived = rec
                write_json(REPO_ROOTS_FILE, self._roots)
                audit({"event": "repo-root-worktree", "project": proj, "common": rec["common"]})
            if not isinstance(rec, dict):   # never recorded
                why = self._may_record(proj, record)
                if why:
                    self._audit_once(proj, "repo-root-unrecorded", {"why": why})
                    return None
                top = self._first_top(proj)
                ids = self._git_ids(top) if top else None
                if ids and not self._outside_sandboxes(proj, ids):
                    self._audit_once(proj, "repo-root-untrusted", {"ids": ids})
                    return None
                rec = dict(zip(("top", "gitdir", "common"), ids)) if ids else {"top": ""}
                url = projects.origin_url(top) if ids else None
                if url is not None:
                    rec["origin"] = url   # origin_gl: the sandbox may write .git/config later
                self._roots[proj] = rec
                write_json(REPO_ROOTS_FILE, self._roots)
        if derived:
            self._exclude_worktrees(os.path.dirname(os.path.dirname(os.path.dirname(proj))))
        if not rec.get("top"):
            return None
        # first (on the recorded dirs, no git run): a planted commondir would change the answer below
        if not self._commondir_ok(rec):   # a linked worktree's commondir naming another repository
            self._audit_once(proj, "repo-root-changed", {"recorded": rec, "now": "commondir"})
            return None
        if not self._git_guard(rec):   # a sandbox-written .git that could not be cleaned: no host git
            self._audit_once(proj, "git-guard-failed", {"common": rec.get("common")})
            return None
        live = self._git_ids(proj)
        if live != (rec["top"], rec.get("gitdir"), rec.get("common")):
            rec = self._renew_worktree_rec(proj, rec, live, record) or rec
        if live != (rec["top"], rec.get("gitdir"), rec.get("common")):
            gitops.pin(rec["top"], None, None)
            if os.path.isdir(proj):   # a deleted worktree is gone, not tampered with: no audit noise
                self._audit_once(proj, "repo-root-changed", {"recorded": rec, "now": live})
            return None
        gitops.pin(rec["top"], rec.get("gitdir"), rec.get("common"))   # a linked worktree: git never rediscovers
        return rec["top"]

    def stack_path(self, path: str) -> str:
        """The checkout whose dev stack (the provider's stack, dev DB connections, a session's stack access) the
        project dir `path` uses: in a linked worktree the same folder of the main checkout - most work in
        a worktree wants the main stack and its data - unless that worktree's own choice
        (worktree_stack_mode, the Stack panel) or else policy worktree_stack is "own"."""
        real = os.path.realpath(path)
        link = self.worktree_link(real)
        if not link or self.worktree_stack_mode(link["top"]) == "own":
            return real
        return link["main"]

    def worktree_link(self, path: str) -> dict | None:
        """{top, main_top, main} when `path` lies in a linked worktree whose main checkout is proven: only
        recorded roots decide (repo_top) - the main checkout must be the recorded one of the same common
        dir and `main` the same folder there; anything unproven is None (the path keeps its own stack)."""
        real = os.path.realpath(path)
        with self._roots_lock:
            rec = (self._roots or {}).get(real)
        # recorded as no repository, or as a main checkout (git dir = common dir = <top>/.git): never a
        # linked worktree whatever git answers now - no git run (the Database view asks for every project)
        if isinstance(rec, dict) and (not rec.get("top") or rec.get("gitdir") == rec.get("common") and
                                      os.path.dirname(rec.get("common") or "") == rec["top"]):
            return None
        top = self.repo_top(real, record="")
        with self._roots_lock:
            common = ((self._roots or {}).get(real) or {}).get("common") if top else None
        if not common or os.path.basename(common) != ".git":
            return None
        main_top = os.path.dirname(common)
        if main_top == top:
            return None
        main = os.path.normpath(os.path.join(main_top, os.path.relpath(real, top)))
        if not os.path.isdir(main) or self.repo_top(main, record="") != main_top:
            return None
        with self._roots_lock:
            rec = (self._roots or {}).get(main) or {}
        if rec.get("common") != common or rec.get("gitdir") != common:
            return None
        return {"top": top, "main_top": main_top, "main": main}

    def _worktree_stack_info(self, s: Session) -> dict | None:
        """piper_session: the dev stack a linked worktree session uses - {mode main|own, main, own_stack}"""
        if s.kind != "project" or not s.path:
            return None
        link = self.worktree_link(s.path)
        if not link:
            return None
        try:
            own = self._stack().worktree(link["top"], within=link["top"])
        except Exception:  # noqa: BLE001 - provider down: unknown, not "none"
            own = None
        return {"mode": self.worktree_stack_mode(link["top"]), "main": link["main_top"],
                "own_stack": str(own.get("name") or own.get("root")) if own else None}

    def verified_checkout(self, s: Session, project: str) -> dict:
        """A registered checkout of the session's same repository and application, using pinned Git roots."""
        if s.kind != 'project' or not s.path or not isinstance(project, str):
            raise ValueError('project must be a registered checkout of this repository')
        target = projects.find(project)
        if not target or not target['exists']:
            raise ValueError('unknown project - use a registered checkout of this repository')
        real, other = os.path.realpath(s.path), os.path.realpath(target['path'])
        top, other_top = self._session_top(s), self.repo_top(other)
        with self._roots_lock:
            own = (self._roots or {}).get(real) or {}
            selected = (self._roots or {}).get(other) or {}
            same = own.get('common') and own.get('common') == selected.get('common')
        if (not top or not other_top or not same
                or os.path.relpath(real, top) != os.path.relpath(other, other_top)):
            raise ValueError('project must be a verified checkout of the same repository and application')
        return target

    def _worktree_stack_tool(self, s: Session, args: dict, reason: str) -> dict:
        """piper_worktree_stack: the agent proposes the main checkout's stack or the worktree's
        own - set up and started when it has none (the provider's adopt). One card, kind stack_mode (Security >
        Approvals > Agents and Piper); off = done on its own, audited. Nothing is stopped either way."""
        mode = str(args.get("mode") or "")
        if mode not in ("main", "own"):
            raise ValueError("mode must be main or own")
        if s.kind != "project" or not s.path:
            raise ValueError("only a project session in a linked worktree has a stack to choose")
        path = self.verified_checkout(s, args['project'])['path'] if args.get('project') else s.path
        link = self.worktree_link(path)
        if not link:
            raise ValueError("this session's checkout is not a linked worktree of a recorded main checkout - "
                             "it always uses its own stack")
        top, td = link["top"], self._stack()
        own = td.worktree(top, within=top) if mode == "own" else None
        now = self.worktree_stack_mode(top)
        if now == mode and (mode == "main" or own):
            return {"mode": mode, "changed": False, "note": "already so - nothing to change"}
        setup = mode == "own" and not own
        if mode == "main":
            what = "use the main checkout's dev stack (%s); its own stack, if running, keeps running" % link["main_top"]
        elif setup:
            what = ("set up and start its OWN dev stack: own ports and data folder, data restored from the backup store "
                    "when missing (minutes), policy-checked start; the main checkout's stack keeps running")
        else:
            what = "use its own dev stack (%s)" % str(own.get("name") or own.get("root"))
        summary = "Session %s wants the worktree %s to %s.\n\nThe Stack panel, the database view and the agent's dev " \
                  "connection follow it; existing sessions' stack access of this worktree follows it as well.%s" % (
                      s.title, top, what, "\n\nReason: " + reason if reason else "")
        if not self.ask("stack_mode", s, summary, {"worktree": top, "mode": mode, "setup": setup}):
            raise ValueError("the user declined")
        job = td.adopt(top) if setup else {}
        if setup:
            self._reap_adopted(s, top)   # adopt runs under the provider's label: this session's own stack
        self.set_worktree_stack_mode(top, mode)
        audit({"event": "agent-stack-mode", "session": s.id, "mode": mode, "job": job.get("id")})
        out = {"mode": mode, "changed": True}
        if setup:
            out.update(job=str(job.get("id") or ""), note="setting up - the Stack panel shows the job; "
                       "the stack is usable when it finishes")
        return out

    def _worktree_stack_rows(self, drop: str = "") -> dict:
        """worktree-stacks.json without the rows of worktrees that are gone (or `drop`), rewritten when one was
        pruned - a removed worktree's choice must not stay behind for one recreated at that path. Under _roots_lock."""
        rows = read_json(WORKTREE_STACKS_FILE, {})
        rows = rows if isinstance(rows, dict) else {}
        kept = {k: v for k, v in rows.items() if isinstance(k, str) and k != drop and v in ("main", "own") and os.path.isdir(k)}
        if kept != rows and os.path.exists(WORKTREE_STACKS_FILE):
            write_json(WORKTREE_STACKS_FILE, kept)
        return kept

    def worktree_stack_mode(self, top: str) -> str:
        """"own" | "main" for the worktree checkout `top`: its own choice, else policy worktree_stack"""
        with self._roots_lock:
            own = self._worktree_stack_rows().get(os.path.realpath(top))
        if own in ("main", "own"):
            return own
        return "own" if self.policy.get("worktree_stack", "main") == "own" else "main"

    def set_worktree_stack_mode(self, top: str, mode: str) -> None:
        if mode not in ("main", "own"):
            raise ValueError("mode must be main or own")
        top = os.path.realpath(top)
        with self._stack_mode_lock:
            with self._roots_lock:
                rows = self._worktree_stack_rows()
                previous = rows.get(top)
                rows[top] = mode
                write_json(WORKTREE_STACKS_FILE, rows)
            try:
                self._sync_stack_scopes(top)
            except Exception:
                # Retarget is one atomic registry replacement. If it fails, retain the old
                # stack selection too; never report a successful split HTTP/stack choice.
                with self._roots_lock:
                    rows = self._worktree_stack_rows()
                    if previous is None:
                        rows.pop(top, None)
                    else:
                        rows[top] = previous
                    write_json(WORKTREE_STACKS_FILE, rows)
                raise

    def _sync_stack_scopes(self, top: str | None = None) -> None:
        """Existing sessions' stack access follows an approved stack choice, including a changed global
        default (an extension's stack_scopes; 9.150). Caller holds _stack_mode_lock so a concurrent
        initial grant cannot use a half-applied mode; a failure propagates (the caller rolls back)."""
        for f in extensions.each("stack_scopes"):
            f(self, top)

    def forget_worktree_stack(self, top: str) -> None:
        """the worktree `top` was removed: its stack choice goes with it"""
        with self._roots_lock:
            self._worktree_stack_rows(drop=os.path.realpath(top))

    def stack_worktree(self, path: str) -> dict | None:
        """The provider's stack of stack_path(path): registered at that checkout or above it inside its repository
        (a subdirectory project shares its repository's stack), never a stack around the repository - a
        worktree under .claude/worktrees lies inside the main checkout but is not its stack."""
        sp = self.stack_path(path)
        return self._stack().worktree(sp, within=self.repo_top(sp, record="") or sp)

    def record_worktree_root(self, base_path: str, wt: str) -> str | None:
        """Record the root of a linked worktree piperd itself just created in base's repository:
        _may_record would wait while a session of the base project runs (its sandbox
        writes the tree the worktree lies in). Recorded only when git answers exactly what was made:
        top = wt, git dir = the one its `.git` names and points back from, common = base's recorded one."""
        base_top = self.repo_top(base_path, record="")
        wt = os.path.realpath(wt)
        with self._roots_lock:
            base = dict((self._roots or {}).get(os.path.realpath(base_path)) or {})
        ids = self._git_ids(wt)
        gd = projects.worktree_gitdir(base_path, wt)
        if not base_top or not ids or not gd or ids != (wt, os.path.realpath(gd), base.get("common")):
            audit({"event": "repo-root-unrecorded", "project": wt, "why": "worktree ids", "ids": ids})
            return None
        rec = {"top": wt, "gitdir": ids[1], "common": ids[2]}
        if base.get("origin"):
            rec["origin"] = base["origin"]
        with self._roots_lock:
            self._roots = read_json(REPO_ROOTS_FILE, {})
            self._roots[wt] = rec
            write_json(REPO_ROOTS_FILE, self._roots)
        self._roots_audited.pop(wt, None)
        return wt

    def forget_root(self, path: str) -> None:
        """A removed worktree: a worktree added again under the same name is recorded anew."""
        proj = os.path.realpath(path)
        for s in list(self.sessions.values()):
            if os.path.realpath(s.path) == proj:
                self._drop_turn_snapshots(s)
        with self._roots_lock:
            self._roots = read_json(REPO_ROOTS_FILE, {})
            if self._roots.pop(proj, None) is not None:
                write_json(REPO_ROOTS_FILE, self._roots)
        self._roots_audited.pop(proj, None)
        gitops.pin(proj, None, None)

    def _linked_worktree_rec(self, proj: str) -> dict | None:
        """The record of `proj` = `<checkout>/.claude/worktrees/<name>` when it is a linked worktree of that
        checkout's recorded repository, proven without running git (a sandbox may have written it all): the
        checkout is recorded as its own top with `<checkout>/.git` as common dir, the worktree's `.git` names a
        gitdir in `<common>/worktrees/` that points back (projects.worktree_gitdir) and whose commondir is that
        common dir. Host git then runs there only behind _git_guard and the live identity check, as in a
        worktree piperd added itself (record_worktree_root). Caller holds _roots_lock."""
        parent, name = os.path.split(proj)
        base = os.path.dirname(os.path.dirname(parent))
        if not projects.WORKTREE_RX.match(name) or os.path.join(base, projects.WORKTREES, name) != proj \
                or os.path.realpath(parent) != parent:
            return None
        brec = (self._roots or {}).get(base)
        if not isinstance(brec, dict) or brec.get("top") != base or not brec.get("common") \
                or os.path.realpath(os.path.join(base, ".git")) != brec["common"] \
                or not os.path.isdir(os.path.join(base, ".git")) or os.path.islink(os.path.join(base, ".git")):
            return None
        gd = projects.worktree_gitdir(base, proj)
        rec = {"top": proj, "gitdir": gd, "common": brec["common"]} if gd else None
        if not rec or not self._commondir_ok(rec):
            return None
        if brec.get("origin"):
            rec["origin"] = brec["origin"]
        return rec

    def _renew_worktree_rec(self, proj: str, rec: dict, live, record: str) -> dict | None:
        """An agent's worktree removed and added again under the same name: git may give it another admin dir
        (`worktrees/<name>1` while the old one is not pruned), so the recorded gitdir no longer answers. The
        record is derived anew only by the same proof on the files (_linked_worktree_rec) - the same repository
        (common dir) and exactly what git answers now; anything else stays refused."""
        if record not in ("start", "view") or not rec.get("common") or not live:
            return None
        with self._guard_lock, self._roots_lock:   # same order as _git_guard -> _guard_writers
            new = self._linked_worktree_rec(proj)
            if not new or new["common"] != rec["common"] or (new["top"], new["gitdir"], new["common"]) != tuple(live):
                return None
            if not self._git_guard(new):   # its admin dir (config.worktree) is new: checked like a first derivation
                return None
            self._roots[proj] = new
            write_json(REPO_ROOTS_FILE, self._roots)
        self._roots_audited.pop(proj, None)
        audit({"event": "repo-root-worktree", "project": proj, "common": new["common"], "renewed": True})
        return new

    def _exclude_worktrees(self, base: str) -> None:
        """The checkout must not list its agent's worktrees as untracked (nor turn snapshots store them as a
        gitlink): `/.claude/worktrees/` into the repository's info/exclude, once, on the trusted checkout."""
        try:
            if self.repo_top(base, record="") == base:
                gitops.ensure_excluded(base, "/" + projects.WORKTREES.replace(os.sep, "/") + "/")
        except (gitops.GitError, OSError) as e:
            audit({"event": "worktree-exclude-failed", "project": base, "error": str(e)[:200]})

    @staticmethod
    def _commondir_ok(rec: dict) -> bool:
        """A linked worktree's git dir names its common dir in `commondir`: git reads that repository's config,
        so it must be the recorded one (checked on the files, before any git runs)."""
        gd, cdir = rec.get("gitdir"), rec.get("common")
        if not gd or not cdir or gd == cdir:
            return True
        f = os.path.join(gd, "commondir")
        try:
            if os.path.islink(f):
                return False
            with open(f, encoding="utf-8") as fh:
                named = fh.read(4096).strip()
        except (OSError, UnicodeDecodeError):
            return False
        return bool(named) and os.path.realpath(os.path.join(gd, named)) == cdir

    def repo_top_why(self, path: str) -> str:
        """Why repo_top(path) answered None, for the error the GUI shows."""
        proj = os.path.realpath(path)
        with self._roots_lock:
            rec = (self._roots or {}).get(proj)
            last = self._roots_audited.get(proj)
        if isinstance(rec, dict) and not rec.get("top"):
            return "the project has no git repository"
        event = json.loads(last)[0] if last else ""
        return {
            "repo-root-unrecorded": "none recorded yet, and a sandbox that can write the project runs - "
                                    "stop its sessions (and any of an enclosing directory), then start one again",
            "repo-root-changed": "git now answers a different root than the one recorded - see the audit log",
            "repo-root-untrusted": "its git dir is where an enclosing project's sandbox could have written it "
                                   "- see the audit log",
        }.get(event, "see the audit log")

    def _audit_once(self, proj: str, event: str, data: dict) -> None:
        """One audit line per project and answer (the overview asks every 20 s)."""
        key = json.dumps([event, data], sort_keys=True, default=str)
        if self._roots_audited.get(proj) != key:
            self._roots_audited[proj] = key
            audit(dict({"event": event, "project": proj}, **data))

    def _outside_sandboxes(self, proj: str, ids: tuple) -> bool:
        """The git dir and common dir must not be where a session of an ENCLOSING project
        could have written them (hole masks only that project's own top-level .git)."""
        for x in list(self.sessions.values()):
            root = os.path.realpath(x.path) if x.kind == "project" and x.path else ""
            if not root or root == proj or not proj.startswith(root.rstrip("/") + "/"):
                continue
            for d in ids[1:]:
                inside = d == root or d.startswith(root.rstrip("/") + "/")
                masked = d == os.path.join(root, ".git") or d.startswith(os.path.join(root, ".git") + "/")
                if inside and not masked:
                    return False
        return True

    def _may_record(self, proj: str, mode: str) -> str:
        """"" when recording is allowed now, else why not ("same" / "enclosing": a sandbox
        that can write the project runs)."""
        # every session whose sandbox could write proj: its own, or one of an enclosing dir
        covers = [x for x in list(self.sessions.values()) if x.kind == "project" and x.path and (   # the advisor mounts none
            os.path.realpath(x.path) == proj or proj.startswith(os.path.realpath(x.path).rstrip("/") + "/"))]
        # "view" as "start": a project used before this record existed is recorded once none
        # of its sandboxes runs - the residual trust documented in 15.12
        if mode not in ("start", "view"):
            return "never"
        live = [x for x in covers if x.state in ACTIVE and x.pid]
        if any(os.path.realpath(x.path) != proj for x in live):
            return "enclosing"
        return "same" if live else ""

    def _config_writable(self, proj: str) -> bool:
        """Can a running sandbox write this project's .git/config now: _may_record's own or
        enclosing sessions, or - since git is open (2026-10-01) - a read-write mount of another
        session reaching in (a library over or inside it, a worktree's main .git)."""
        if self._may_record(proj, "view"):
            return True
        return any(guard._inside(c["root"], proj) or guard._inside(proj, c["root"])
                   for x in list(self.sessions.values())
                   if x.kind == "project" and x.path and x.state in ACTIVE and x.pid
                   for c in x.coverage or []
                   if isinstance(c, dict) and c.get("readwrite") and c.get("root") and c.get("kind") != "project")

    @staticmethod
    def _git_ids(d: str) -> tuple[str, str, str] | None:
        """(work tree root, git dir, common dir) as git answers from d, real paths."""
        try:
            out = gitops._git(d, "rev-parse", "--show-toplevel", "--absolute-git-dir", "--git-common-dir",
                              session=True, discover=True).splitlines()
        except gitops.GitError:
            return None
        if len(out) != 3:
            return None
        return (os.path.realpath(out[0]), os.path.realpath(out[1]), os.path.realpath(os.path.join(d, out[2])))

    @staticmethod
    def _first_top(proj: str) -> str | None:
        try:
            outer = os.path.realpath(gitops.toplevel(os.path.dirname(proj), session=True))
        except gitops.GitError:
            outer = None
        try:
            top = os.path.realpath(gitops.toplevel(proj, session=True))
        except gitops.GitError:
            return None
        if top == proj:
            # its own repository - unless the enclosing one tracks files inside it: then it is a
            # subdirectory project and this .git was planted (a submodule is its gitlink only)
            if outer:
                rel = os.path.relpath(proj, outer)
                try:
                    rows = gitops._git(outer, "ls-files", "-s", "-z", "--", gitops.literal(rel + "/"), session=True)
                except gitops.GitError:
                    rows = ""
                for row in filter(None, rows.split("\0")):
                    meta, _, path = row.partition("\t")
                    if not (meta.startswith("160000 ") and path == rel):
                        return outer
            return top
        return top if top == outer else None   # a work tree pointed elsewhere: never trusted

    def origin_gl(self, path: str) -> str | None:
        url = self._trusted_origin(path)
        return projects.gitlab_match(url, self.gitlab_host()) if url else None

    def origin_gh(self, path: str) -> str | None:
        """W23: `owner/repo` (github.com) or `host/owner/repo` (GHE) of a checkout's trusted origin."""
        return self._github_entry(self._trusted_origin(path))

    def recorded_repo(self, path: str) -> str | None:
        """The repository of a checkout's RECORDED origin for GET /api/state (the GUI's issue / PR links): a GitLab path or
        `gh:owner/repo`; None = not recorded yet, or on another host. Never runs git, never reads the live config, and
        reads without _roots_lock: repo_top holds it while git runs, a poll must not wait for that."""
        rec = (self._roots or {}).get(path)
        url = rec.get("origin") if isinstance(rec, dict) else None
        if not url:
            return None
        gl = projects.gitlab_match(url, self.gitlab_host())
        gh = None if gl else self._github_entry(url)
        return inbox.GH_PREFIX + gh if gh else gl

    def _github_entry(self, url: str | None) -> str | None:
        if not url:
            return None
        for host in self.github_hosts():
            r = projects.github_match(url, [host])
            if r:
                return r if host == "github.com" else "%s/%s" % (host, r)
        return None

    def _trusted_origin(self, path: str, *, refresh: bool = False) -> str | None:
        """The origin URL of a checkout, read from its trusted repository only (a
        planted .git/config must not choose which GitLab project a session may read). Since
        git is open in the sandbox (2026-10-01) it may write .git/config: the origin is
        recorded with the repository root, while no sandbox that can write the project runs.
        A GUI issue-picker request may refresh host changes while no such sandbox
        runs. Otherwise the recorded value stays pinned; without one, None."""
        top = self.repo_top(path)
        if not top:
            return None
        proj = os.path.realpath(path)
        with self._roots_lock:
            rec = (self._roots or {}).get(proj)
            url = rec.get("origin") if isinstance(rec, dict) else None
        if (url and not refresh) or self._config_writable(proj):
            return url or None   # keep tool scopes pinned; live config may be the sandbox's
        current = projects.origin_url(top)
        if self._config_writable(proj):
            return url or None   # a sandbox started while the origin was being read
        if current != url:
            with self._roots_lock:
                rec = (self._roots or {}).get(proj)
                if isinstance(rec, dict):
                    rec["origin"] = current
                    write_json(REPO_ROOTS_FILE, self._roots)
            # The next inbox poll rebuilds its mappings; a browser issue-picker
            # request already uses this freshly validated origin directly.
            self._ib_origin.pop(proj, None)
            self._ib_origin.pop(inbox.GH_PREFIX + proj, None)
            self._ib_map_cache = None
        url = current
        return url or None

    SNAP_KEEP_S = 14 * 86400   # what git gc gave the snapshot objects when they lived in .git
    TERM_LOG_KEEP_S = 30 * 86400   # an ended session's raw terminal recording (pty.log) - nothing reads it back

    def _startup_upkeep(self) -> None:
        # Older versions kept the initial stack scope after a main/own switch.
        # _connect already reconciled the surviving sessions. Repair their grants
        # in the background so a cold/unreachable stack provider cannot delay the GUI startup.
        try:
            with self._stack_mode_lock:
                self._sync_stack_scopes()
        except (OSError, ValueError) as error:
            audit({'event': 'stack-scope-sync-failed', 'error': str(error)})
        with self._roots_lock:
            if self._roots is None:
                self._roots = read_json(REPO_ROOTS_FILE, {})
            recs = [r for r in self._roots.values() if isinstance(r, dict) and r.get("common")]
        for rec in recs:   # baselines (or a check, while a sandbox runs) before anyone polls
            try:
                self._git_guard(rec)
            except Exception as e:  # noqa: BLE001
                print("piperd: git guard %s: %s" % (rec.get("common"), e), flush=True)
        self._backfill_origins()
        self._expire_snapshots()
        gitops.collect_snapshot_stores()
        self._expire_terminal_logs()
        for s in list(self.sessions.values()):
            if s.hidden or not s.turns:
                continue
            if not (s.path and os.path.isdir(s.path)):
                continue   # an ended session of a removed worktree: no repository left to pin or prune against
            try:
                # Long histories are already migrated in batches by Review. Startup
                # must not validate the repo and reread all private refs for every turn.
                with s.lock:
                    turns = [dict(t) for t in s.turns]
                with s.snap_lock:
                    top, objects = self._turn_top(s), self._snap_objects(s)
                    trees = gitops.available_trees(top, [tree for t in turns
                                                        for tree in (t.get("from"), t.get("to")) if tree], objects)
                    pins = {"refs/piper/turns/" + s.id + "/" + name: tree for t in turns
                            for tree, name in ((t.get("from"), str(t["n"]) + "-start"), (t.get("to"), str(t["n"])))
                            if tree in trees}
                    gitops.pin_snapshots(top, objects, self._snap_gitdir(s), pins)
            except (OSError, ValueError, gitops.GitError):
                pass   # old pruned objects: Review reports unavailable, never invents a backup
            try:
                self._prune_snapshots(s)
            except (OSError, ValueError, gitops.GitError) as e:
                print("piperd: snapshot upkeep %s failed (%s)" % (s.id, common.brief_error(e)), flush=True)
        self._compress_terminal_logs()   # last: an older version's recordings may take a minute

    def _expire_snapshots(self) -> None:
        """Turn snapshots of sessions ended over two weeks ago: their object store (copies of
        hidden files included) and the turns that name it."""
        for s in list(self.sessions.values()):
            if s.state in ACTIVE or time.time() - (s.since or s.created) < self.SNAP_KEEP_S:
                continue
            store = self._snap_objects(s)
            if not os.path.isdir(store) and not s.turns:
                continue
            self._drop_turn_snapshots(s)
            try:
                s.save()
            except OSError:
                pass

    # pty.log.1 then pty.log: the older part first, so the members of pty.log.gz read in order
    TERM_LOGS = ("pty.log.1", "pty.log")
    TERM_LOG_GZ, TERM_LOG_WORK = "pty.log.gz", "pty.log.packing"
    _TERM_LOG_LOCK = threading.Lock()   # one compression at a time (an exit and the start upkeep may meet)

    def _compress_terminal_log(self, s: Session) -> None:
        """Gzip the raw terminal recording of a session that no longer runs into pty.log.gz (raw terminal
        output shrinks about 15x). Only disk space: nothing reads it back and the terminal view replays
        ptyhost's buffer. ptyhost closed the file before it reported the exit; a resume starts a new
        pty.log, which its own exit appends to the same .gz as a further gzip member."""
        work, gz = os.path.join(s.dir, self.TERM_LOG_WORK), os.path.join(s.dir, self.TERM_LOG_GZ)
        with self._TERM_LOG_LOCK:
            for name in (self.TERM_LOG_WORK,) + self.TERM_LOGS:   # a crash's leftover first
                if name != self.TERM_LOG_WORK:
                    with s.lock:   # a resume moves to "spawning" under this lock before ptyhost opens pty.log
                        # an "error" whose process was not seen to exit yet (attestation failed, TERM sent)
                        # may still write it; an "exited" without rc was lost with ptyhost - nothing runs
                        if s.state in ACTIVE or s.state != "exited" and s.pid and s.rc is None:
                            return
                        try:
                            os.replace(os.path.join(s.dir, name), work)
                        except FileNotFoundError:
                            continue
                        except OSError as e:
                            print("piperd: terminal recording of %s not compressed (%s)"
                                  % (s.id, common.brief_error(e)), flush=True)
                            return
                elif not os.path.isfile(work):
                    continue
                part = gz + ".part"
                try:
                    with open(work, "rb") as src, open(part, "wb") as raw, \
                            gzip.GzipFile(filename="pty.log", mode="wb", fileobj=raw, compresslevel=6, mtime=0) as out:
                        shutil.copyfileobj(src, out, 1 << 20)
                    if os.path.exists(gz):
                        with open(part, "rb") as src, open(gz, "ab") as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
                        os.unlink(part)
                    else:
                        os.replace(part, gz)
                    os.unlink(work)
                except OSError as e:   # a full disk: the plain recording stays (expiry still removes it)
                    print("piperd: terminal recording of %s not compressed (%s)" % (s.id, common.brief_error(e)), flush=True)
                    try:
                        os.unlink(part)
                    except OSError:
                        pass
                    return
                if s.hidden:   # removed meanwhile: Remove's own deletion may have run before this file existed
                    self._drop_terminal_log(s)
                    return

    def _compress_terminal_logs(self) -> None:
        """Daemon start: recordings of ended sessions left uncompressed (an older version, a crash)."""
        for s in list(self.sessions.values()):
            if s.state in ACTIVE or s.hidden:
                continue
            if any(os.path.exists(os.path.join(s.dir, n)) for n in (self.TERM_LOG_WORK,) + self.TERM_LOGS):
                self._compress_terminal_log(s)

    def _drop_terminal_log(self, s: Session) -> None:
        """The raw terminal recording of a session that no longer runs (ptyhost closed it at exit; a resume
        under the same id starts a new one). Only disk space: the terminal view replays ptyhost's buffer."""
        for name in self.TERM_LOGS + (self.TERM_LOG_GZ, self.TERM_LOG_GZ + ".part", self.TERM_LOG_WORK):
            try:
                os.unlink(os.path.join(s.dir, name))
            except FileNotFoundError:
                pass
            except OSError as e:
                print("piperd: terminal recording of %s not removed (%s)" % (s.id, common.brief_error(e)), flush=True)

    def _expire_terminal_logs(self) -> None:
        """Recordings of removed sessions (also ones removed before Remove deleted them) and of sessions
        ended over TERM_LOG_KEEP_S ago. Kept for none that runs."""
        for s in list(self.sessions.values()):
            if s.state in ACTIVE or not (s.hidden or time.time() - (s.since or s.created) >= self.TERM_LOG_KEEP_S):
                continue
            self._drop_terminal_log(s)

    # ------------------------------------------------------------ .git guard (step 1, 2026-10-04)
    def _guard_writers(self, cdir: str) -> list:
        """Running sessions whose sandbox can write this common git dir: a project of this
        repository with git open, or one mounting it read-write (a worktree's main .git, a library)."""
        out = []
        for x in list(self.sessions.values()):
            if x.kind != "project" or not x.path or x.state not in ACTIVE or not x.pid:
                continue
            with self._roots_lock:
                rec = (self._roots or {}).get(os.path.realpath(x.path))
            mine = isinstance(rec, dict) and rec.get("common") == cdir and \
                not self._git_hidden_policy() and not guard.git_excluded(x.excludes or [])
            mounted = any(isinstance(c, dict) and c.get("readwrite") and c.get("kind") != "project" and c.get("root")
                          and guard._inside(cdir, c["root"]) for c in x.coverage or [])
            if mine or mounted:
                out.append(x)
        return out

    def _git_guard(self, rec: dict) -> bool:
        """What a sandbox wrote into .git that host git would RUN (gitops.guard_*): reverted,
        the writing sessions flagged. With no sandbox able to write it, a change is the user's
        own and becomes the baseline. False: it could not be undone (callers fail closed).
        Off with git_mode "hole" (a plain hole has no such guard either): it only keeps the baseline
        current, so switching to "guarded" later reverts nothing that hole mode allowed."""
        cdir, gitdir = rec.get("common"), rec.get("gitdir")
        if not cdir or not gitdir or not os.path.isdir(cdir):
            return True
        key = (cdir, gitdir)   # linked worktrees have different config.worktree files

        def baseline(state):
            # The on-disk baseline belongs to the shared repository. Visiting one
            # worktree must not discard accepted config entries of its siblings.
            prior = (self._guard.get(cdir) or {}).get("config", {})
            return dict(state, config={**prior, **state["config"]})

        if self._git_hole():
            with self._guard_lock:
                sig = gitops.guard_signature(cdir, gitdir)
                if self._guard_sig.get(key) != sig:
                    if self._guard is None:
                        self._guard = read_json(GIT_GUARD_FILE, {})
                    self._guard[cdir] = baseline(gitops.guard_state(cdir, gitdir))
                    write_json(GIT_GUARD_FILE, self._guard)
                    self._guard_sig[key] = sig
                self._guard_live.discard(cdir)
            return True
        with self._guard_lock:
            sig = gitops.guard_signature(cdir, gitdir)
            if self._guard_sig.get(key) == sig:
                return True
            if self._guard is None:
                self._guard = read_json(GIT_GUARD_FILE, {})
            state = gitops.guard_state(cdir, gitdir)
            writers = self._guard_writers(cdir)
            # quiet = no sandbox can write it now NOR could at the last check (what one planted
            # just before it ended is checked once more, not taken as the user's)
            quiet = not writers and cdir not in self._guard_live
            if writers:
                self._guard_live.add(cdir)
            else:
                self._guard_live.discard(cdir)
            base = self._guard.get(cdir)
            if quiet or base is None:
                base = baseline(state) if quiet else gitops.guard_trusted(state)
                self._guard[cdir] = base
                write_json(GIT_GUARD_FILE, self._guard)
            bad = gitops.guard_violations(state, base)
            if bad:
                q = os.path.join(common.PIPER_HOME, "quarantine", "%s-%s" % (
                    time.strftime("%Y%m%d-%H%M%S"), hashlib.sha256(cdir.encode()).hexdigest()[:8]))
                failed = gitops.guard_revert(cdir, bad, q)
                audit({"event": "git-guard", "common": cdir, "quarantine": q, "failed": failed,
                       "sessions": [x.id for x in writers],
                       "found": [{k: str(v)[:200] for k, v in b.items()} for b in bad][:20]})
                what = ", ".join(sorted({b.get("key") or ("hook " + b["name"] if b["kind"] == "hook" else b["kind"])
                                         for b in bad}))[:300]
                for x in writers:
                    if x.state in ("ready", "working", "waiting", "attention"):
                        x.state, x.since = "attention", time.time()
                        x.detail = ("git guard: the sandbox wrote into .git what git on the host would run (%s) - %s, "
                                    "kept in %s. If it was you, do it again once the session ends."
                                    % (what, "reverted" if not failed else "NOT all reverted, host git stopped", q))
                        try:
                            x.save()
                        except OSError:
                            pass
                self.bump()
                if failed or gitops.guard_violations(gitops.guard_state(cdir, gitdir), base):
                    self._guard_sig.pop(key, None)
                    return False
                sig = gitops.guard_signature(cdir, gitdir)
            self._guard_sig[key] = sig
            return True

    def _guard_loop(self) -> None:
        """Every GIT_GUARD_INTERVAL s: the .git of every repository a running sandbox can write -
        an IDE's own git polling on the host should find nothing planted for long."""
        while not self._stop_event.wait(GIT_GUARD_INTERVAL):
            try:
                with self._roots_lock:
                    recs = {r.get("common"): r for r in (self._roots or {}).values()
                            if isinstance(r, dict) and r.get("common")}
                for cdir, rec in recs.items():
                    if cdir in self._guard_live or self._guard_writers(cdir):
                        self._git_guard(rec)
            except Exception as e:  # noqa: BLE001
                print("piperd: git guard: %s" % e, flush=True)

    def _backfill_origins(self) -> None:
        """Records from before origins were recorded (2026-10-01): record them now for every
        project no sandbox can write (origin_gl); the rest on their next quiet origin_gl."""
        with self._roots_lock:
            if self._roots is None:
                self._roots = read_json(REPO_ROOTS_FILE, {})
            todo = [p for p, r in self._roots.items() if isinstance(r, dict) and r.get("top") and not r.get("origin")]
        for proj in todo:
            try:
                self.origin_gl(proj)
            except Exception as e:  # noqa: BLE001 - one broken checkout must not stop the rest
                print("piperd: origin of %s: %s" % (proj, e), flush=True)

    def _project_hint(self, s: Session, name) -> str:
        """" - did you mean 'key'?" for a checkout path or folder-style name given instead of a project key.
        Only keys list_projects would show this session."""
        name = str(name or "").strip().rstrip("/")
        if not name:
            return ""
        try:
            known = projects.load(PROJECT_PATH)
        except (OSError, ValueError):
            return ""
        scoped = any(c.get("kind") == "library" for c in s.coverage)
        if not scoped and s.kind != "advisor" and not (self.unlocked(s, "projects") or self.unlocked(s, "projects_write")):
            return ""   # list_projects is closed to this session: a key is not confirmed to it either
        real = os.path.realpath(name) if os.path.isabs(name) else ""
        tail = name.rsplit("/", 1)[-1]
        hits = sorted(k for k, p in known.items() if p.get("exists")
                      and (real and os.path.realpath(str(p.get("path") or "")) == real or k.rsplit("/", 1)[-1] == tail)
                      and (not scoped or self._library_access(s, p["path"])))
        return " - did you mean %s?" % " or ".join(repr(k) for k in hits[:3]) if hits else ""

    def _session_top(self, s: Session) -> str | None:
        if s.kind != "project" or not s.path:
            return None
        return self.repo_top(s.path)

    def gui_sensitive(self, p: dict, top: str):
        """The GUI's one "hidden from Claude" mark (K11) for repository-relative paths of project p:
        project_hidden inside the project (as Files marks it), policy candidates outside it (the
        repository around a project in a subdirectory). Fail closed: an unreadable policy marks
        everything - the git panel never pre-selects a marked file for a commit."""
        rule, cands = self.project_hidden(p), list(self.policy["candidates"])
        proj = os.path.realpath(p["path"])

        def sensitive(path: str) -> bool:
            rel = os.path.relpath(os.path.join(top, path), proj)
            if rel == ".." or rel.startswith("../"):
                return guard.hidden_by(cands, path)
            return rel != "." and bool(rule(rel))
        return sensitive

    def policy_flag(self, p: dict) -> dict:
        """{policy_unreadable: bool, policy_error?: str} of project p for the GUI's answers (S2)."""
        why = policy_unreadable(self.project_hidden(p))
        return {"policy_unreadable": True, "policy_error": why} if why else {"policy_unreadable": False}

    def _git_sensitive(self, s: Session):
        """What a session's sandbox was told to hide (policy candidates + its hole excludes), for
        repository-relative paths: the push check (hidden_deletions) and GitLab - the GUI's mark
        is gui_sensitive."""
        cands, excludes = list(self.policy["candidates"]), list(s.excludes or [])
        top, proj = self._session_top(s) or os.path.realpath(s.path), os.path.realpath(s.path)

        def sensitive(p: str) -> bool:   # p is repo-relative, the excludes project-relative
            rel = os.path.relpath(os.path.join(top, p), proj)
            inside = not (rel == ".." or rel.startswith("../"))
            return guard.hidden_by(cands, p) or (inside and guard.hidden_by(excludes, rel))
        return sensitive

    def git_status(self, sid: str) -> dict:
        s = self.git_view(sid)
        top = self._turn_top(s)   # the trusted root, or refused: never git in a planted repository
        try:
            p = self.gui_project(s.project)
            mark, flag = self.gui_sensitive(p, top), self.policy_flag(p)
        except KeyError:   # the project left projects.json: what the sandbox was told
            mark, flag = self._git_sensitive(s), {"policy_unreadable": False}
        target = gitops.commit_target(top)
        st = gitops.status(top, mark)
        gitops.selection_versions(top, st["files"])
        counts = gitops.line_counts(top)
        for f in st["files"]:
            if f["path"] in counts:
                f["add"], f["del"] = counts[f["path"]]
        st["log"] = gitops.log(top, 5)
        st["session_files"] = self._session_paths(s, top)   # Changes vs Unversioned Files (IntelliJ)
        if gitops.commit_target(top) != target or st["branch"] != target["ref"].removeprefix("refs/heads/"):
            raise gitops.GitError("Branch or HEAD changed while loading status; refresh.")
        return dict(st, target=target, **flag)

    def project_git_status(self, key: str) -> dict:
        """GET /api/git/status?project= (K2): the git status of a project without a session -
        gitops.status of its trusted repository root ({root, branch, upstream, ahead, behind,
        files: [{path (repo-relative), x, y, orig?, sensitive}]}), `sensitive` = gui_sensitive,
        + policy_flag (an unreadable policy marks every file sensitive - fail closed - and says so)."""
        p = self.gui_project(key)
        top = self.repo_top(p["path"])
        if top is None:
            raise gitops.GitError("no trusted repository for %s: %s" % (p["key"], self.repo_top_why(p["path"])))
        return dict(gitops.status(top, self.gui_sensitive(p, top)), **self.policy_flag(p))

    SANDBOX_READ_MAX = 2 << 20

    def sandbox_file(self, sid: str, path: str) -> str:
        """A file only the session's sandbox has - its /tmp (the agent's scratchpad), never on the host: read
        with `docker exec ... head -c` inside the running agent container. Data only, bounded, audited."""
        s, p, data = self._sandbox_read(sid, path, self.SANDBOX_READ_MAX, "larger than 2 MB - open it from the session")
        if b"\0" in data[:8192]:
            raise ValueError("a binary file")
        audit({"event": "gui-sandbox-read", "session": s.id, "path": p})
        return data.decode("utf-8", "replace")

    def sandbox_image(self, sid: str, path: str) -> tuple[str, bytes]:
        """An image only the sandbox's /tmp has (a screenshot the agent took): its bytes for the GUI's image
        viewer, the types and limit of Files' raw images. Data only, bounded, audited."""
        ext = os.path.splitext(path or "")[1].lower()
        if ext not in workbench.RAW_TYPES:
            raise ValueError("not an image")
        s, p, data = self._sandbox_read(sid, path, workbench.RAW_MAX, "larger than %d MB" % (workbench.RAW_MAX >> 20))
        audit({"event": "gui-sandbox-read", "session": s.id, "path": p})
        return workbench.RAW_TYPES[ext], data

    def _sandbox_read(self, sid: str, path: str, limit: int, too_big: str) -> tuple[Session, str, bytes]:
        s = self.get(sid)
        p = os.path.normpath(path or "") if "\0" not in (path or "") else ""
        if not p.startswith("/tmp/"):
            raise ValueError("only a file in the sandbox's /tmp is read this way")
        if not s.instance:
            s.instance = self._instance(s)
        if not s.instance or s.state not in ("ready", "working", "waiting", "attention"):
            raise ValueError("the session's sandbox is not running - its /tmp is gone")
        try:
            r = subprocess.run([DOCKER_BIN, "exec", s.instance + "-agent-1", "head", "-c", str(limit + 1), "--", p],
                               capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ValueError("cannot read from the sandbox: %s" % e) from None
        if r.returncode != 0:
            raise ValueError("not readable in the sandbox: %s" % r.stderr.decode("utf-8", "replace").strip()[:200])
        if len(r.stdout) > limit:
            raise ValueError(too_big)
        return s, p, r.stdout

    def _session_paths(self, s: Session, top: str) -> list[str]:
        """What this session changed: its first stored snapshot against its latest (piperd's own, on the
        host), plus what it is editing in the running turn (fsedit, a hint - it only sorts the list)."""
        frm = s.turns[0].get("from") if s.turns else None
        to = (s.turns[-1].get("to") or s.turns[-1].get("from")) if s.turns else None
        out: set[str] = set()
        if frm and to and frm != to:
            try:
                for r in gitops.tree_files(top, frm, to, lambda p: False, self._snap_objects(s)):
                    out.update(x for x in (r.get("path"), r.get("orig")) if x)
            except gitops.GitError:
                pass
        paths = (self.fsedit_state(s) or {}).get("paths") or []
        if isinstance(s, TreeView):   # the agent's edits are named from the checkout: those in this worktree
            pre = "%s/%s/" % (projects.WORKTREES.replace(os.sep, "/"), s.tree)
            paths = [p[len(pre):] for p in paths if p.startswith(pre)]
        out.update(paths)
        return sorted(out)

    def git_diff(self, sid: str, file: str | None, untracked: bool) -> str:
        s = self.git_view(sid)
        top = self._turn_top(s)
        # the GUI's panel: a file hidden from Claude shows its diff too (marked `sensitive` in the status)
        return gitops.strict_filter(gitops.diff(top, file, untracked), guard.is_git_path, "a .git path")

    def git_commit(self, sid: str, message: str, files: list[str], reviewed: dict | None = None, *,
                   agent: bool = False, amend: bool = False, force_add: list[str] | None = None, requester=None) -> dict:
        """Both GUI and mailbox commits publish immutable selected blobs through the same transaction.
        amend (the GUI's Commit panel, 9.25): replaces HEAD - refused once HEAD is on a remote branch.
        force_add (agent only): ignored files added with `git add -f` - "Move to server"'s HANDOFF.md."""
        if force_add and not agent:
            raise ValueError("force_add is the move's own commit")
        s = self.git_view(sid)
        if amend:
            if agent:
                raise ValueError("amend is the GUI's")
            gitops.check_amend(self._turn_top(s))
        if not agent:
            r = self.review_commit(sid, message, files, reviewed, amend=amend)
        else:
            top, objects = self._turn_top(s), self._snap_objects(s)
            target = reviewed["target"] if reviewed else gitops.commit_target(top)
            current = gitops.prepare_paths(top, target, files, objects, force_add or [])
            if reviewed is not None and current != reviewed:
                raise ValueError("Commit content or index changed since approval; request a new review.")
            @contextmanager
            def commit_guard():
                if requester:
                    current_rule = self._git_view_hidden(s)
                    if any(current_rule(path) for path in files):
                        raise ValueError("File visibility changed since approval; request a new review.")
                with self._execution_guard(*requester) if requester else nullcontext():
                    yield
            index = os.path.join(s.dir, "commit-" + secrets.token_hex(16) + ".index")
            r = gitops.commit_reviewed(top, message, target["head"], current["versions"], objects, index,
                                       target=target, staging=current["staging"],
                                       guard=commit_guard)
        audit({"event": "git-commit", "session": s.id, "files": files, "commit": r["commit"],
               "hooks_disabled": r["hooks_disabled"], **({"amend": True} if amend else {})})
        self.bump()
        return r

    MESSAGE_DIFF_MAX = 60_000
    MESSAGE_TIMEOUT = 90
    MESSAGE_PROMPT = ("You write git commit messages. Answer with the commit message only: a subject line of at "
                      "most 72 characters, optionally a blank line and a short body of what and why. Follow the "
                      "style of the repository's recent subjects (prefixes like fix(scope): / feat:, language, "
                      "tense). No code fences, no quotes, no preamble.")

    @staticmethod
    def _claude_bin() -> str | None:
        for c in (os.environ.get("PIPER_CLAUDE_BIN") or "", shutil.which("claude") or "",
                  os.path.join(common.REAL_HOME, ".local", "bin", "claude")):
            if c and os.path.isabs(c) and os.access(c, os.X_OK):
                return c
        return None

    def git_message(self, sid: str, files: list[str], *, staged: bool = False) -> dict:
        """POST /api/sessions/<id>/git/message {files} (9.25, W6): a commit message drafted by a host
        `claude -p` (Haiku, no tools, no MCP, no project config, empty cwd) from the checked files' diff
        against HEAD and the last 20 subjects. Files hidden from Claude or sensitive go out by count only;
        the diff is scrubbed and capped. The answer is the human's draft - nothing is committed."""
        s = self.git_view(sid)
        top = self._turn_top(s)
        st = gitops.status(top)
        rows = {f["path"]: f for f in st["files"]}
        files = [f for f in files if isinstance(f, str) and f]
        if not files or any(f not in rows for f in files):
            raise ValueError("check changed files first (refresh the panel)")
        try:
            p = self.gui_project(s.project)
            hide, mark = self._repo_hidden(p, top), self.gui_sensitive(p, top)
        except KeyError:
            hide, mark = (lambda r: True), self._git_sensitive(s)
        send = [f for f in files if not (hide(f) or mark(f) or (rows[f].get("orig") and
                                                                 (hide(rows[f]["orig"]) or mark(rows[f]["orig"]))))]
        held = [f for f in files if f not in send]   # named in the GUI's note (the panel lists them anyway)
        if staged:
            if any(rows[f]["x"] in (" ", "?") for f in files):
                raise ValueError("stage changed files first (refresh the panel)")
            parts = [gitops._git(top, *gitops.VIEW, "diff", "--cached", "--no-ext-diff", "--no-color", "--no-textconv", "--",
                                 *([rows[f]["orig"]] if rows[f].get("orig") else []), f) for f in send]
        else:
            parts = [gitops.diff(top, f, rows[f]["x"] == "?") for f in send]
        diff = gitlab.scrub_text("".join(parts))
        cut = len(diff) > self.MESSAGE_DIFF_MAX
        if cut:
            diff = diff[:self.MESSAGE_DIFF_MAX] + "\n[diff truncated]\n"
        try:
            subjects = gitops._git(top, *gitops.VIEW, "log", "--no-color", "-n", "20", "--format=%s").splitlines()
        except gitops.GitError:
            subjects = []
        prompt = "Recent commit subjects of this repository (style reference):\n%s\n\n" % (
            "\n".join("- " + x for x in subjects) or "(none yet)")
        if held:
            prompt += "%d more changed file(s) are withheld (not shown).\n\n" % len(held)
        prompt += "The changes to commit:\n" + (diff or "(only withheld files)")
        out = self._haiku(prompt, self.MESSAGE_PROMPT)
        audit({"event": "git-message", "session": s.id, "files": len(send), "withheld": len(held),
               "bytes": len(prompt.encode("utf-8")), "truncated": cut})
        return {"message": out.strip("`").strip()[:5000], "withheld": held, "truncated": cut}

    MR_PROMPT = ("You write merge request descriptions. Answer with the title on the first line (at most 72 "
                 "characters, the style of the branch's commit subjects), a blank line, then a short Markdown "
                 "description: what changed and why, then how to verify it. No code fences around the answer, "
                 "no preamble.")

    def mr_message(self, sid: str, target: str) -> dict:
        """POST /api/sessions/<id>/git/mr-message {target} (commit A, 2026-10-19): an MR title and description
        drafted like git_message - from the branch's subjects and its diff against the merge base with the
        target. Files hidden from Claude or sensitive go out by count only; scrubbed, capped, nothing created."""
        s = self.git_view(sid)
        top = self._turn_top(s)
        target = gitops.check_branch(top, str(target or "").strip())
        base = next((r for r in ("origin/" + target, target) if gitops.ref_exists(top, r)), None)
        if not base:
            raise ValueError("unknown target branch %s" % target)
        mb = gitops._git(top, "merge-base", "--end-of-options", base, "HEAD").strip()
        try:
            p = self.gui_project(s.project)
            hide, mark = self._repo_hidden(p, top), self.gui_sensitive(p, top)
        except KeyError:
            hide, mark = (lambda r: True), self._git_sensitive(s)
        hidden = lambda r: hide(r) or mark(r)   # noqa: E731
        names = [n for n in gitops._git(top, "diff-tree", "-r", "--no-renames", "--name-only", "-z", mb, "HEAD").split("\0") if n]
        held = sorted(n for n in names if hidden(n))
        diff = gitlab.scrub_text(gitops.tree_diff(top, mb, "HEAD", hidden, label="hidden from Claude"))
        cut = len(diff) > self.MESSAGE_DIFF_MAX
        if cut:
            diff = diff[:self.MESSAGE_DIFF_MAX] + "\n[diff truncated]\n"
        subs = gitops.subjects(top, mb)
        prompt = "Commits of the branch, oldest first:\n%s\n\n" % ("\n".join("- " + x for x in subs) or "(none)")
        if held:
            prompt += "%d more changed file(s) are withheld (not shown).\n\n" % len(held)
        prompt += "The branch's changes against %s:\n%s" % (target, diff or "(only withheld files)")
        out = self._haiku(prompt, self.MR_PROMPT).strip("`").strip()
        title, _, rest = out.partition("\n")
        audit({"event": "mr-message", "session": s.id, "files": len(names) - len(held), "withheld": len(held),
               "bytes": len(prompt.encode("utf-8")), "truncated": cut})
        return {"title": title.strip().lstrip("#").strip()[:255], "description": rest.strip()[:20000],
                "withheld": held, "truncated": cut}

    def _haiku(self, prompt: str, system: str) -> str:
        return self._claude_p(prompt, system, "haiku")

    def _claude_p(self, prompt: str, system: str, model: str, more: tuple = ()) -> str:
        """A host `claude -p`: no tools, no MCP, no project config, an empty cwd. `more`: further options."""
        exe = self._claude_bin()
        if not exe:
            raise ValueError("claude is not installed on the host (PIPER_CLAUDE_BIN)")
        env = {k: v for k, v in os.environ.items() if k not in ("GITLAB_TOKEN", "GITLAB_PAT")
               and not k.startswith(("PIPER_", "ORCH_"))}
        env["HOME"] = common.REAL_HOME
        env["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"] = "1"   # the user's advisorModel adds a paid call even with --tools "" (#38)
        with tempfile.TemporaryDirectory(prefix="piper-msg-") as cwd:
            try:
                r = subprocess.run([exe, "-p", "--model", model, *more, "--tools", "", "--safe-mode", "--strict-mcp-config",
                                    "--no-session-persistence", "--system-prompt", system],
                                   input=prompt.encode("utf-8"), capture_output=True, cwd=cwd, env=env,
                                   timeout=self.MESSAGE_TIMEOUT)
            except subprocess.TimeoutExpired:
                raise ValueError("claude did not answer within %d s" % self.MESSAGE_TIMEOUT) from None
            except OSError as e:
                raise ValueError("cannot run claude: %s" % e) from None
        out = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode != 0 or not out:
            raise ValueError("claude failed: %s" % (common.scrub(r.stderr.decode("utf-8", "replace").strip()[-300:]) or
                                                    "rc %d" % r.returncode))
        return out

    def hidden_deletions(self, s: Session, top: str, hidden=None) -> list[str]:
        """Hidden files (config/properties, ...) that the commits to push delete. git is open
        in the sandbox (2026-10-01) and sees those files as deleted (they are over-mounted):
        a `git commit -a` there would remove them from the repository."""
        try:
            gone = gitops.unpushed_deletions(top)
        except gitops.GitError as e:   # fail closed: an unchecked push could remove them
            raise ValueError("not pushed: cannot check whether the commits delete hidden files (%s); "
                             "push from a terminal" % e) from None
        sensitive = hidden if hidden is not None else self._git_sensitive(s)
        return [p for p in gone if sensitive(p)]

    def _deletions_why(self, top: str) -> str:
        """The note on a refused push when nothing was fetched from the remote yet."""
        try:
            known = gitops.remote_refs_known(top)
        except gitops.GitError:
            known = True
        return "" if known else (" Nothing was fetched from the remote yet, so the whole history was checked - "
                                 "a git fetch narrows it to the new commits.")

    def git_push(self, sid: str, expected: str | None = None, by: str = "", *, check=None, guard=None) -> dict:
        """`by` "gui": the human's own Push button (a line then knows it was not its agent)."""
        s = self.git_view(sid)
        top = self._turn_top(s)
        gone = self.hidden_deletions(s, top)
        if gone:
            raise ValueError("not pushed: the commits delete hidden files (%s) - most likely a commit from the "
                             "sandbox, where they look deleted. Fix the commits, or push from a terminal if the "
                             "deletion is intended.%s" % (", ".join(gone[:5]), self._deletions_why(top)))
        options = {k: v for k, v in (("check", check), ("guard", guard)) if v is not None}
        r = gitops.push(top, expected, **options) if expected is not None else gitops.push(top)
        self.review_done(sid)
        audit(dict({"event": "git-push", "session": s.id, "branch": r["branch"], "head": r.get("head", "")}, **({"by": by} if by else {})))
        return r

    def push_with_card(self, s: Session, top: str, view=None, *, transfer_id=None) -> dict:
        """The session's push behind its card (the git_push tool, "Move to server"): the protected-branch and
        hidden-deletion refusals, the card with its evidence (secret scan) unless Security approves pushes."""
        run = ("transfer", transfer_id) if transfer_id else self._request_run(s)

        def check():
            if not self._run_current(s, run):
                raise ValueError("The requesting session or transfer ended; push cancelled.")

        check()
        gitops.refuse_exec_config(top)
        plan = gitops.push_plan(top)
        tracking = {}
        source, snapshot, _ = gitops.push_snapshot(top, plan, tracking=tracking)
        self._refuse_protected_push(top, ["push"])
        view = view or s   # a TreeView: the push of the agent's worktree; the card stays the session's
        gone = self.hidden_deletions(view, top)
        if gone:   # never offered: the card would make removing them one click away
            raise ValueError(self._hidden_push_msg(top, gone))
        st = gitops.status(top)
        summary = "Push of branch %s%s → %s (%d commits ahead):\n\n%s" % (
            st["branch"], " (worktree %s)" % view.tree if view is not s else "", st["upstream"] or "origin (new branch)", st["ahead"],
            "\n".join(gitops.log(top, max(1, min(st["ahead"] or 5, 20)))))
        if gitops.push_snapshot(top, gitops.push_plan(top))[1] != snapshot:
            raise ValueError("Push target changed while preparing the card; request a new review.")
        if not self.ask("git_push", s, summary, {"branch": st["branch"], "remote": plan["remote"],
                                                 "push_new": plan["new"], "snapshot": snapshot,
                                                 "_push_top": top, "_push_source": source, "_push_tracking": tracking},
                        **({"transfer_id": transfer_id} if transfer_id else {})):
            raise ValueError("the user declined the push")
        check()
        return self.git_push(view.id, snapshot, guard=lambda: self._execution_guard(s, run))

    def git_push_preview(self, sid: str) -> dict:
        """The Push dialog: gitops.push_preview, plus git_push's own refusal as a block."""
        s = self.git_view(sid)
        top = self._turn_top(s)
        try:
            mark = self.gui_sensitive(self.gui_project(s.project), top)
        except KeyError:
            mark = self._git_sensitive(s)
        r = gitops.push_preview(top, mark, guard.is_git_path)
        gone = self.hidden_deletions(s, top)
        if gone:
            r["checks"].insert(0, {"level": "block", "text": "The commits delete hidden files (%s) - most likely a commit "
                                   "from the sandbox, where they look deleted. Fix the commits, or push from a terminal "
                                   "if the deletion is intended." % ", ".join(gone[:5])})
        return r

    # ------------------------------------------------------------ GUI workbench (9.6)
    # Views for the human in the host GUI. Files hidden from Claude (project_hidden: policy
    # candidates + hole excludes) are shown here like any other file, flagged `hidden` (2026-10-07,
    # the user's decision): the rule protects the sandbox, which never reaches piperd's port, and
    # nothing in the GUI sends file content to a session. Only `.git` is never served.
    def gui_project(self, key: str) -> dict:
        p = projects.find(str(key or ""), PROJECT_PATH)
        if p is None or not p["exists"]:
            raise KeyError("unknown project %r" % key)
        return p

    def fs(self, key: str, op: str, args: dict) -> dict:
        """Project files for the GUI: everything but `.git`. `hidden` marks what sessions do not see
        (list entries, a read, a grep hit; quick open: the list `hidden` of such paths);
        `policy_unreadable` (+ `policy_error`): the isolation policy cannot be read - nothing is
        marked then, the GUI says so once (S2). `noise` marks a list entry of projectfs.NOISE;
        files / grep leave NOISE out unless all=1. Opening a hidden file is audited without content.
        The old `hidden=1` parameter is accepted and changes nothing."""
        p = self.gui_project(key)
        hidden = guard.is_git_path
        rule = self.project_hidden(p)
        why = policy_unreadable(rule)
        mark = (lambda rel: False) if why else rule   # unreadable: one flag, not every file marked
        flag = {"policy_unreadable": bool(why)}
        if why:
            flag["policy_error"] = why
        every = str(args.get("all") or "0") == "1"
        if op == "list":
            rel = str(args.get("path") or ".")
            if rel.strip("/") == workbench.SCRATCH_DIR and not os.path.lexists(os.path.join(p["path"], workbench.SCRATCH_DIR)):
                return dict({"path": workbench.SCRATCH_DIR, "root": os.path.realpath(p["path"]), "entries": []}, **flag)   # no scratch file yet - not an error
            try:   # Files phase 1b: the folder's change token, taken before the listing (stale costs one re-list)
                ver = projectfs.version(os.stat(projectfs._resolve(p["path"], rel, hidden)[0]))
            except (ValueError, OSError):
                ver = ""
            out = projectfs.list_dir(p["path"], rel, hidden, compact=True)
            out["root"] = os.path.realpath(p["path"])
            out["version"] = ver
            base = "" if out["path"] == "." else out["path"]
            for e in out["entries"]:
                child = os.path.join(base, e["name"]) if base else e["name"]
                e["hidden"] = bool(mark(child))
                e["noise"] = projectfs.is_noise(e["name"])
                segs = (e.get("chain") or "").split("/") if e.get("chain") else []
                for i in range(len(segs)):   # a compacted chain ends above a hidden or noise directory (its own tag)
                    if mark(child + "/" + "/".join(segs[:i + 1])) or projectfs.is_noise(segs[i]):
                        e["chain"] = "/".join(segs[:i])
                        break
            return dict(out, **flag)
        if op == "read":
            try:   # Files phase 1b: the file's change token, before the read (a stale one costs one re-read)
                ver = projectfs.version(os.stat(projectfs._resolve(p["path"], str(args.get("path") or ""), hidden)[0]))
            except (ValueError, OSError):
                ver = ""
            out = projectfs.read_file(p["path"], str(args.get("path") or ""), hidden,
                                      gitlab._whole(args.get("offset") or 0, "offset"), gitlab._whole(args.get("limit") or 5000, "limit"))
            out["hidden"] = bool(mark(out["path"]))
            out["version"] = ver
            if out["hidden"] and not out["offset"]:   # the offset read_file used (a negative one is 0 - N4)
                audit({"event": "gui-read-hidden", "project": p["key"], "path": out["path"]})
            return dict(out, **flag)
        if op == "grep":
            q = str(args.get("q") or "")
            if not q:
                raise ValueError("empty search")
            # cs: 1 = case sensitive (the default, as before), limit: max matches (200, up to 2000)
            icase = str(args.get("cs") or "1") == "0"
            limit = max(1, min(gitlab._whole(args.get("limit") or projectfs.MAX_MATCHES, "limit"), projectfs.GREP_LIMIT))
            rel, glob = str(args.get("path") or "."), args.get("glob") or None
            # the Files search panel's options (1d), all opt-in: literal=1 text, word=1 whole words, per_file=N
            # matches per file (the rest counted in "more"); without them it stays the regex search it was
            opts = {"literal": str(args.get("literal") or "") == "1", "word": str(args.get("word") or "") == "1",
                    "per_file": max(0, min(gitlab._whole(args.get("per_file") or 0, "per_file"), projectfs.GREP_LIMIT))}
            top = self.repo_top(p["path"])   # the trusted root only
            out = None
            if top is not None:
                try:
                    out = projectfs.git_grep(p["path"], top, q, hidden, rel, glob, icase, limit, all=every, **opts)
                except projectfs.GrepUnavailable:
                    pass
            if out is None:
                out = projectfs.grep(p["path"], q, hidden, rel, glob, icase, limit, all=every, **opts)
            for m in out["matches"]:
                m["hidden"] = bool(mark(m["path"]))
            return dict(out, **flag)
        if op == "find":
            # a terminal link the exact path did not resolve: path = what was printed (a trailing part, `a/.../b`)
            out = projectfs.find(p["path"], hidden, str(args.get("path") or ""))
            for m in out["matches"]:
                m["hidden"] = bool(mark(m["path"]))
            # several matches: the versioned one is the file meant - copies in development/ or build output are not
            top = self.repo_top(p["path"]) if len(out["matches"]) > 1 else None
            if top is not None:
                base = os.path.relpath(os.path.realpath(p["path"]), top)
                pre = "" if base == "." else base + "/"
                try:
                    tracked = set(projectfs._ls_files(top, [], [":(literal)" + pre + m["path"] for m in out["matches"]],
                                                      time.monotonic() + 1))
                except (TimeoutError, projectfs.GrepUnavailable):
                    tracked = set()
                for m in out["matches"]:
                    m["tracked"] = pre + m["path"] in tracked or any(t.startswith(pre + m["path"] + "/") for t in tracked)
            return dict(out, **flag)
        if op == "files":
            # A disk change reported by a viewer invalidates both scopes. A scan already in
            # flight can finish into its detached slot without repopulating the new cache.
            if str(args.get("fresh")) == "1":
                self._files_cache.pop(p["key"], None)
            slot = self._files_cache.setdefault(p["key"], {})   # popped per project on a change
            hit = slot.get(every)
            if hit and time.time() - hit[0] < 30:
                r = hit[1]
            else:
                r = projectfs.files(p["path"], hidden, all=every)
                slot[every] = (time.time(), r)
            return dict(r, hidden=[f for f in r["files"] if mark(f)], **flag)
        raise ValueError("unknown fs operation %r" % op)

    def _gl_projects(self, p: dict) -> list[str]:
        """A project's GitLab scope: projects.json "gitlab", else its origin's - then its issue projects."""
        base = p["gitlab"] or [x for x in [self.origin_gl(p["path"])] if x]
        return base + [g for g in p.get("issues") or [] if g not in base]

    @staticmethod
    def _issue_default(p: dict, allowed: list[str]) -> str:
        """The issue picker's repository: the project's issue project when it has one, else its first GitLab one."""
        own = [g for g in p.get("issues") or [] if g in allowed]
        return own[0] if own else (allowed[0] if allowed else "")

    def _gh_projects(self, p: dict) -> list[str]:
        """W23: the GitHub repositories of a project - projects.json "github", else its origin's."""
        return list(p.get("github") or []) or [x for x in [self.origin_gh(p["path"])] if x]

    def gh_scope(self, s: Session) -> list[str]:
        """The repositories a session's github_* tools reach: its project's (live, from the trusted
        origin record), every known project's for the advisor."""
        if s.kind in ("advisor", "workspace"):
            return sorted({r for p in projects.load(PROJECT_PATH).values() if p["exists"] for r in self._gh_projects(p)})
        p = projects.find(s.project, PROJECT_PATH)
        return self._gh_projects(p) if p and p["exists"] else []

    def _gh_issues_pick(self, p: dict, gl_project: str):
        """W23: Start work's issue picker on a project without GitLab (or with the GitLab module off): (client,
        entry, allowed) of its GitHub repository; None while GitLab serves it (gl_project names no gh: path)."""
        if gl_project and not gl_project.startswith("gh:"):
            return None
        if not gl_project and ((features.on("gitlab") and self._gl_projects(p)) or not features.on("github")):
            return None
        gh, entry, allowed = self._gh_pick(p)
        if not entry:
            raise github.GitHubError(400, "no GitLab project and no GitHub repository is mapped to %s" % p["key"])
        if gh is None:
            raise github.GitHubError(503, "no GitHub login - run gh auth login on this Mac")
        if gl_project:
            entry = github._target({"repo": gl_project[3:]}, allowed)
        return gh, entry, allowed

    def issues(self, key: str, search: str = "", state: str = "opened", gl_project: str = "") -> dict:
        """The issue picker's list. `#412`, `412` or an issue URL finds that issue in any state first (the
        forges' text search reads only titles and descriptions); a URL of another repository finds nothing."""
        p = self.gui_project(key)
        self._trusted_origin(p["path"], refresh=True)   # explicit human picker, never a tool-scope refresh
        ref = issue_query(search)
        pick = self._gh_issues_pick(p, gl_project)
        if pick:
            gh, entry, allowed = pick
            hidden = self.project_hidden(p)
            args = {"repo": entry, "search": search, "per_page": 30, "state": {"closed": "closed", "all": "all"}.get(state, "open")}
            if ref and ref[0] and ref[0].casefold() != ("gh:" + entry).casefold():
                return {"issues": [], "page": 1, "projects": ["gh:" + entry.lower()], "forge": "github"}
            exact = []
            if ref:
                try:
                    exact = github.call(gh, "github_issues", dict(args, number=ref[1], state="all"), allowed, hidden, scrub=False)["issues"]
                except github.GitHubError as e:
                    if e.status not in (404, 410):
                        raise
            r = {"issues": [], "page": 1} if ref and ref[0] else \
                github.call(gh, "github_issues", args, allowed, hidden, scrub=False)   # the human's picker (L1)
            if ref:
                r = dict(r, issues=_exact_first(exact, r.get("issues") or []))
            return dict(r, projects=["gh:" + entry.lower()], forge="github")
        if not features.on("gitlab"):
            raise ValueError("GitLab module is off (Settings -> Features)")
        allowed = self._gl_projects(p)
        gl = gitlab.GitLab(self.gitlab_host(), gitlab.token())
        hidden = self.project_hidden(p)
        args = {"project": gl_project or self._issue_default(p, allowed), "search": search,
                "state": state if state in ("opened", "closed", "all") else "opened", "per_page": 30}
        exact = []
        if ref and ref[0]:
            same = [a for a in allowed if a.casefold() == ref[0].casefold()]
            if not same:   # another repository's issue: never this project's issue with the same number
                return {"issues": [], "page": 1, "projects": allowed}
            args["project"] = same[0]
        if ref:
            # page 1: one request, without the "mine" triage of the whole list (the picker's 1-2 s budget)
            exact = gitlab.call(gl, "gitlab_issues", dict(args, search=None, iid=ref[1], state="all", page=1), allowed, hidden, scrub=False)["issues"]
        r = {"issues": [], "page": 1} if ref and ref[0] else \
            gitlab.call(gl, "gitlab_issues", args, allowed, hidden, scrub=False)   # the human's picker (L1)
        if ref:
            r["issues"] = _exact_first(exact, r.get("issues") or [])
        r["projects"] = [args["project"]] + [a for a in allowed if a != args["project"]] if args["project"] in allowed else allowed
        return r

    def issue(self, key: str, iid: int, gl_project: str = "") -> dict:
        p = self.gui_project(key)
        self._trusted_origin(p["path"], refresh=True)   # explicit human picker, never a tool-scope refresh
        pick = self._gh_issues_pick(p, gl_project)
        if pick:
            gh, entry, allowed = pick
            r = github.call(gh, "github_issue", {"repo": entry, "number": iid}, allowed, self.project_hidden(p), scrub=False)
            return dict(r, notes=r.pop("comments", []), forge="github")   # the picker's words (GitLab's notes)
        if not features.on("gitlab"):
            raise ValueError("GitLab module is off (Settings -> Features)")
        allowed = self._gl_projects(p)
        gl = gitlab.GitLab(self.gitlab_host(), gitlab.token())
        return gitlab.call(gl, "gitlab_issue", {"project": gl_project or self._issue_default(p, allowed), "iid": iid},
                           allowed, self.project_hidden(p), scrub=False)   # the human's picker (L1)

    def issue_head(self, key: str, iid: int, gl_project: str = "") -> dict:
        """One issue's title, address and the forge project as the inbox names it (`gl`), in one request: what a
        line is bound to. The scope is issue()'s."""
        p = self.gui_project(key)
        self._trusted_origin(p["path"], refresh=True)
        pick = self._gh_issues_pick(p, gl_project)
        if pick:
            gh, entry, allowed = pick
            rows = github.call(gh, "github_issues", {"repo": entry, "number": iid, "state": "all"}, allowed, self.project_hidden(p), scrub=False)["issues"]
            gl = "gh:" + entry.lower()
        else:
            if not features.on("gitlab"):
                raise ValueError("GitLab module is off (Settings -> Features)")
            allowed = self._gl_projects(p)
            gl = next((a for a in allowed if a.casefold() == gl_project.casefold()), gl_project) or self._issue_default(p, allowed)
            rows = gitlab.call(gitlab.GitLab(self.gitlab_host(), gitlab.token()), "gitlab_issues",
                               {"project": gl, "iid": iid, "state": "all", "page": 1}, allowed, self.project_hidden(p), scrub=False)["issues"]
        row = next((r for r in rows if r.get("iid", r.get("number")) == iid), None)
        if row is None:
            raise ValueError("%s has no issue #%d" % (gl, iid))
        return {"gl": gl, "title": row.get("title"), "web_url": row.get("web_url")}

    def _fork_unwritten(self, s: Session) -> bool:
        """A fork keeps its copied context until the native child has readable history."""
        if not s.fork_pending:
            return False
        try:
            digest.validate_conversation(s.claude_src, s.claude_session, s.agent)
        except (OSError, ValueError):
            return True
        return False

    def _transcript_src(self, s: Session) -> tuple[str, str | None] | None:
        """(config dir, Claude session id) whose transcript is this session's. With the host's
        ~/.claude (claude_dir=host) an unknown id would pick the newest transcript of ANY of
        the user's own Claude Code sessions - so there it is required."""
        # SessionStart may bind a new ID before Claude writes a transcript (login,
        # trust prompt, no first turn yet). Keep displaying the copied context.
        native = s.claude_session
        if self._fork_unwritten(s):
            native = (s.fork_from or {}).get("conversation")
        if (s.claude_mode == "host" or s.agent == "codex") and not native:
            return None
        return s.claude_src, native

    def _cached_conversation(self, sid: str, key):
        with self._conv_lock:
            hit = self._conv_cache.get(sid)
            if hit and hit[0] == key:
                self._conv_cache[sid] = self._conv_cache.pop(sid)
                return hit[1]
        return None

    def _cache_conversation(self, sid: str, key, value: dict) -> None:
        """Keep recent pages within a memory budget; oversized replies still reach the caller."""
        size, seen, pending = 0, set(), [(key, value)]
        while pending and size <= CONVERSATION_CACHE_BYTES:
            obj = pending.pop()
            if id(obj) in seen:
                continue
            seen.add(id(obj))
            size += sys.getsizeof(obj)
            if isinstance(obj, dict):
                pending.extend(obj.keys())
                pending.extend(obj.values())
            elif isinstance(obj, (list, tuple)):
                pending.extend(obj)
        with self._conv_lock:
            self._conv_cache.pop(sid, None)
            self._conv_cache_sizes.pop(sid, None)
            if size > CONVERSATION_CACHE_BYTES:
                return
            while self._conv_cache and (len(self._conv_cache) >= CONVERSATION_CACHE_ITEMS or
                                          sum(self._conv_cache_sizes.values()) + size > CONVERSATION_CACHE_BYTES):
                oldest = next(iter(self._conv_cache))
                del self._conv_cache[oldest]
                self._conv_cache_sizes.pop(oldest, None)
            self._conv_cache[sid] = (key, value)
            self._conv_cache_sizes[sid] = size

    def conversation(self, sid: str, turns: int = 400, *, before: int = 0,
                     files: dict[str, str] | None = None) -> dict:
        s = self.get(sid)
        src = self._transcript_src(s)
        if s.agent == "codex":
            if src is None:
                return {"turns": [], "usage": None, "agent": "codex", "note": "the Codex session ID is not known yet"}
            rel = files.get(src[1]) if files is not None else digest.session_file(src[0], src[1], "codex")
            try:
                st = common.safe_stat(src[0], rel) if rel else None
                key = (src[0], rel, st.st_mtime_ns if st else 0, st.st_size if st else 0, turns, before)
            except OSError:
                key = None
            hit = self._cached_conversation(s.id, key) if key is not None else None
            if hit is not None:
                return hit
            r = {**digest.codex_digest(src[0], src[1], turns, before=before, page=True,
                                      files={src[1]: rel} if rel else {}), "usage": None, "agent": "codex"}
            self._cache_conversation(s.id, key, r)
            return r
        if src is None:
            return {"turns": [], "usage": None, "note": "the Claude session ID is not known yet"}
        rel = files.get(src[1]) if files is not None else None
        path = (os.path.join(src[0], rel) if rel else None) if files is not None else self._transcript_file(*src)
        try:
            key = (path, os.path.getmtime(path) if path else 0.0, turns, before)
        except OSError:
            key = (path, 0.0, turns, before)
        hit = self._cached_conversation(s.id, key)
        if hit is not None:
            return hit
        resolved = {src[1]: os.path.relpath(path, src[0])} if path else {}
        r = {**digest.digest(src[0], src[1], turns, max_turns=2000, tools=True, before=before, page=True,
                            files=resolved), "usage": digest.usage(src[0], src[1], files=resolved)}
        self._cache_conversation(s.id, key, r)
        return r

    @staticmethod
    def _transcript_file(cfg: str, sid: str | None) -> str | None:
        rel = digest.transcript(cfg, sid)
        return os.path.join(cfg, rel) if rel else None

    def search_conversations(self, q: str) -> list[dict]:
        q = (q or "").strip().lower()
        if len(q) < 2:
            raise ValueError("search needs at least 2 characters")
        out = []
        for s in sorted(list(self.sessions.values()), key=lambda x: -x.created):
            if s.hidden:
                continue
            conversation = self.conversation(s.id)
            for i, t in enumerate(conversation["turns"], conversation.get("offset", 0)):
                at = t["text"].lower().find(q)
                if at >= 0:
                    out.append({"session": s.id, "title": s.title, "turn": i, "role": t["role"], "ts": t["ts"],
                                "text": t["text"][max(0, at - 120):at + 240]})
                    if len(out) >= 200:
                        return out
        return out

    def _conversation_sources(self, all_projects: dict | None = None) -> list[dict]:
        grouped = {}
        all_projects = projects.load(PROJECT_PATH) if all_projects is None else all_projects
        for s in list(self.sessions.values()):
            if s.kind != "project":
                continue
            src = self._transcript_src(s)
            native = (src[1] if src else "") or ""
            key = hashlib.sha256((s.agent + "\0" + s.path + "\0" + (s.claude_session or s.id)).encode()).hexdigest()
            labels = self._prompt_labels(s)   # a dict: unpacking it gave its keys (N-GUI B1)
            first, last = labels["first_prompt"], labels["last_prompt"]
            row = {"key": key, "session": s.id, "native": native, "agent": s.agent, "project": s.project,
                   "cfg": s.claude_src, "fallback": s.title, "title_source": s.title_source,
                   "project_title": (all_projects.get(s.project) or {}).get("title", ""),
                   "task": s.task[:1000], "first_prompt": first, "last_prompt": last, "since": s.since,
                   "created": s.created, "source": "piper", "cwd": s.path, "import_from": s.import_from,
                   "state": s.state, "closed": bool(s.hidden), "issue": s.issue, "fork_from": s.fork_from,
                   "find": " ".join([s.title, s.project, s.task[:20000], first, last, native,
                                       str((s.issue or {}).get("iid", ""))])}
            old = grouped.get(key)
            if old is None or (s.state in ACTIVE, s.since, not s.hidden) > (old["state"] in ACTIVE, old["since"], not old["closed"]):
                grouped[key] = row
        return list(grouped.values())

    def _history_index(self):
        with self._conversation_lock:
            if self._conversation_index is None:
                self._conversation_index = digest.ConversationIndex(os.path.join(common.PIPER_HOME, "conversations.sqlite"))
            return self._conversation_index

    def _local_sources(self, registered: dict | None = None) -> list[dict]:
        idx = self._history_index()
        with idx.lock:
            local = list(idx.local)
        registered = projects.load(PROJECT_PATH) if registered is None else registered
        managed = {(s.agent, s.claude_session) for s in list(self.sessions.values()) if not s.import_from}
        # One realpath per project and per distinct cwd: pairing every conversation with every project
        # took seconds with ~1500 histories and many discovered projects (2026-11-03).
        by_path = {}
        for k, p in registered.items():
            by_path.setdefault(os.path.realpath(p["path"]), k)
        cwd_key: dict[str, str] = {}
        out = []
        for s in local:
            if (s["agent"], s["native"]) in managed:
                continue
            # Never substitute a main checkout for a history recorded in a different worktree.
            if s["cwd"] not in cwd_key:
                cwd_key[s["cwd"]] = by_path.get(os.path.realpath(s["cwd"]), "")
            key = cwd_key[s["cwd"]]
            title = (registered.get(key) or {}).get("title", "")
            out.append({**s, "project": key, "project_title": title, "fallback": "Local " + s["agent"] + " conversation",
                        "title_source": "auto", "task": "", "first_prompt": "", "last_prompt": "", "since": s["created"],
                        "state": "external", "closed": False, "issue": None, "fork_from": None, "import_from": None,
                        "source": "local", "find": " ".join([key, title, s["cwd"], s["native"], s["native_branch"]])})
        return out

    def _about_issue(self, s: dict, ref: tuple[str, int], on_branch: set, registered: dict, links: dict) -> bool:
        """A history source belongs to issue `ref` (from issue_query): opened from it, or recorded on its
        branch or in its worktree (`412-slug`); with a URL only in a project linked to that repository.
        `links` caches each project's repositories for one search."""
        path, n = ref
        issue = s.get("issue") or {}
        prefix = re.compile(r"(?:^|/)%d(?:-|$)" % n)
        if not (issue.get("iid") == n and issue.get("type", "issue") == "issue" or s["key"] in on_branch
                or prefix.search(s.get("native_branch") or "")
                or prefix.match((s.get("cwd") or "").rstrip("/").rsplit("/", 1)[-1])):
            return False
        if not path:
            return True
        repo = path.casefold()
        if issue.get("gl"):
            return issue["gl"].casefold() == repo
        if s["project"] not in links:   # only for a number match: reading an origin may run git (~0.1 s)
            # A removed worktree (`project@412-slug`) is no longer registered: its checkout's repositories count.
            # The issue picker's own: projects.json links, else the checkout's origin (2026-11-26: a project
            # registered without links found its issue's conversations by #412 but not by the issue URL).
            entry = registered.get(s["project"]) or registered.get(s["project"].split("@")[0])
            links[s["project"]] = [g.casefold() for g in self._gl_projects(entry)] + \
                ["gh:" + g.casefold() for g in self._gh_projects(entry)] if entry and entry.get("path") else []
        linked = links[s["project"]]
        return repo in linked if linked else \
            s["project"].split("@")[0].split("/")[-1].casefold() == repo.split("/")[-1]

    def conversations(self, q: str = "", project: str = "", agent: str = "", period: str = "", offset: int = 0,
                      external: bool = False) -> dict:
        if len(q) > 300 or agent not in ("", "claude", "codex") or period not in ("", "today", "yesterday", "week"):
            raise ValueError("invalid history search")
        if not isinstance(offset, int) or not 0 <= offset <= 100000:
            raise ValueError("invalid history page")
        registered = projects.load(PROJECT_PATH)
        sources = self._conversation_sources(registered)
        idx = self._history_index()
        idx.refresh(sources, external)
        if external:
            sources = sources + self._local_sources(registered)
        # A project filter takes in its worktrees (`project@412-slug`): Resume lists projects, not worktrees (2026-12-15).
        selected = [s for s in sources if (not project or s["project"] == project or s["project"].partition("@")[0] == project)
                    and (not agent or s["agent"] == agent)]
        rows, status = idx.search(selected, q)
        ref = issue_query(q)
        if ref:   # an issue URL or number: its conversations, though the URL's words appear in none of them
            known = {r["key"] for r in rows}
            on_branch, links = idx.issue_branch_keys(ref[1]), {}
            extra = [s for s in selected if s["key"] not in known and self._about_issue(s, ref, on_branch, registered, links)]
            if extra:
                more, _ = idx.search(extra, "")
                rows += more
            for r in rows:   # the issue's own conversations above those that only quote its URL
                r["issue_hit"] = self._about_issue(r, ref, on_branch, registered, links)
        now = datetime.datetime.now().astimezone()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        out = []
        for row in rows:
            activity = row["activity"] or row["since"]
            if (period == "today" and activity < midnight) or (period == "yesterday" and not midnight - 86400 <= activity < midnight) \
                    or (period == "week" and activity < time.time() - 7 * 86400):
                continue
            fallback = row["fallback"]
            generic = re.sub(r" · \d+$", "", fallback).casefold() in {
                row["project"].casefold(), row["project"].split("/")[-1].casefold(), row["project_title"].casefold()}
            explicit = row["title_source"] in ("manual", "issue") or bool(row["issue"]) or (not row["title_source"] and not generic)
            managed = self.sessions.get(row["session"])
            derived = managed and managed.title_source == "auto" and managed.auto_title.get("text")
            title = fallback if explicit or derived else row["title"] or row["first"] or row["first_prompt"] or row["task"] or fallback
            out.append({"session": row["session"], "conversation": row["native"], "project": row["project"],
                        "agent": row["agent"], "title": " ".join(title.split())[:200], "activity": activity,
                        "created": row["created"], "source": row["source"], "cwd": row["cwd"], "import_from": row["import_from"],
                        "state": row["state"], "closed": row["closed"], "messages": row["messages"] or 0,
                        "first": row["first"] or row["first_prompt"] or row["task"],
                        "last": row["last"] or row["last_prompt"], "answer": row["answer"], "branch": row["branch"] or row.get("native_branch", ""),
                        "snippet": row["snippet"], "available": bool(row["native"] and row["messages"]),
                        "issue": row["issue"], "fork_from": row["fork_from"]})
        for x in out:   # agent- or repo-written text the GUI shows: no bidi control reorders it (MERGE-2 #2)
            for k in ("title", "first", "last", "answer", "snippet", "branch"):
                if isinstance(x.get(k), str):
                    x[k] = common.no_bidi(x[k])
        # Most relevant first, recent first within a tier: every word in the name, then every word in one
        # message, then the rest (2026-11-03; was: the whole query in the name, then last activity).
        fold = lambda v: "".join(c for c in unicodedata.normalize("NFKD", v.casefold()) if not unicodedata.combining(c))  # noqa: E731
        terms = [fold(w) for w in re.findall(r"[^\W_]+", q)[:12]]
        rank = {r["session"]: r.get("together", False) for r in rows}
        issue_hit = {r["session"] for r in rows if r.get("issue_hit")}
        out.sort(key=lambda x: (x["session"] in issue_hit, bool(terms) and all(t in fold(x["title"]) for t in terms),
                                rank.get(x["session"], False), x["activity"]), reverse=True)
        counts = {}
        for s in sources:
            base = s["project"].partition("@")[0]
            counts[base] = counts.get(base, 0) + 1
        return {"items": out[offset:offset + 50], "total": len(out), "projects": [
            {"key": k, "count": counts[k]} for k in sorted(counts) if k], "index": status,
                "targets": self._import_targets(registered) if external else []}

    @staticmethod
    def _import_targets(registered: dict) -> list[dict]:
        """Where a conversation from outside Piper may continue: All projects first (when this computer has project
        folders), then every existing registered checkout."""
        try:
            head = [{"key": WORKSPACE, "path": projects.workspace_roots(PROJECT_PATH)[0], "workspace": True}]
        except (OSError, ValueError):
            head = []
        return head + [{"key": k, "path": p["path"]} for k, p in registered.items() if p["exists"]]

    def conversation_preview(self, sid: str) -> dict:
        idx = self._history_index()
        src = next((x for x in (self._local_sources() if sid.startswith("local-") else self._conversation_sources()) if x["session"] == sid), None)
        if src is None:
            raise KeyError(sid)
        rows, _ = idx.search([src], "")
        row = rows[0]
        messages = []
        with idx.db() as db:
            for msg in db.execute("SELECT role,substr(text,1,6000) AS text,ts FROM message WHERE key=? ORDER BY ordinal DESC LIMIT 20", (src["key"],)):
                messages.append(dict(msg))
        available, note = False, ""
        try:
            digest.validate_conversation(src["cfg"], src["native"], src["agent"])
            available = True
        except (OSError, ValueError) as e:
            note = str(e)
        for m in messages:
            if isinstance(m.get("text"), str):
                m["text"] = common.no_bidi(m["text"])
        nb = lambda v: common.no_bidi(v) if isinstance(v, str) else v  # noqa: E731
        return {"session": sid, "messages": list(reversed(messages)), "available": available, "note": nb(note),
                "first": nb(row["first"] or src["first_prompt"] or src["task"]), "last": nb(row["last"]), "answer": nb(row["answer"])}

    def _transcript_hidden(self, src: dict, p: dict) -> list[str]:
        """R2: the project-relative names of files project `p` hides that the transcript's tool calls touched
        (absolute paths under the conversation's cwd or the target checkout, relative ones as they stand)."""
        rel = digest.session_file(src["cfg"], src["native"], src["agent"])
        if not rel:
            return []
        rule = self.project_hidden(p)
        if policy_unreadable(rule):
            raise HiddenInTranscript("The isolation rule of this project cannot be read (%s), so Piper cannot tell "
                                     "whether the transcript holds content of files hidden from the agent. Import anyway?"
                                     % policy_unreadable(rule), [])
        inputs, outputs = transcript_paths(src["cfg"], rel, src["agent"])
        bases = []
        for b in (src.get("cwd"), p["path"]):
            if b and os.path.isabs(b):
                for x in (os.path.normpath(b), os.path.realpath(b)):
                    if x not in bases:
                        bases.append(x)
        found: set[str] = set()
        for tok in inputs | outputs:
            path = os.path.normpath(tok)
            if os.path.isabs(path):
                cands = [os.path.relpath(path, b) for b in bases if path == b or path.startswith(b.rstrip("/") + "/")]
            else:
                cands = [path]
            for r in cands:
                if r not in (".", "") and r != ".." and not r.startswith("../") and rule(r):
                    found.add(r)
                    break
        return sorted(found)[:50]

    def import_conversation(self, sid: str, project: str, confirm_checkout: bool = False,
                            confirm_hidden: bool = False) -> dict:
        src = next((x for x in self._local_sources() if x["session"] == sid), None)
        if src is None:
            raise KeyError(sid)
        workspace = project == WORKSPACE
        if workspace:   # All projects: Direct over every project folder, its working directory as it starts now
            p = {"path": projects.workspace_roots(PROJECT_PATH)[0]}
        else:
            p = projects.find(project, PROJECT_PATH)
            if p is None or not p["exists"]:
                raise ValueError("Choose an existing registered project for the imported conversation.")
        if os.path.realpath(src["cwd"]) != os.path.realpath(p["path"]) and confirm_checkout is not True:
            raise ValueError("This history belongs to another checkout. Confirm the target project explicitly.")
        # R2 (2026-10-10, the user's decision): warn, do not scrub - a transcript that read hidden files carries
        # their content into the sandbox; only an explicit confirm_hidden copies it. All projects has no sandbox:
        # it runs Direct and reads every checkout unfiltered, so the history moves nowhere it was hidden from.
        if confirm_hidden is not True and not workspace:
            hidden = self._transcript_hidden(src, p)
            if hidden:
                raise HiddenInTranscript("The transcript holds content of files hidden from the agent: %s. Import anyway?"
                                         % ", ".join(hidden), hidden)
        # A synthetic source contains history only; native login, hooks and permissions stay private.
        source = SimpleNamespace(id=sid, agent=src["agent"], project=project, path=p["path"],
                                 claude_session=src["native"], claude_src=src["cfg"], codex_dir=src["cfg"],
                                 import_from={"conversation": src["native"], "agent": src["agent"], "cwd": src["cwd"]})
        rows, _ = self._history_index().search([src], "")
        title = (rows[0]["title"] or rows[0]["first"] or src["fallback"])[:200]
        child = self.create(project, title=title, agent=src["agent"], _fork_source=source, _imported=True,
                            **({"runtime": "direct"} if workspace else {}))
        return {"session": child.id, "imported": True, "fork": True}

    def switch_agent(self, sid: str, confirm_hidden: bool = False) -> dict:
        """9.140: continue a project session's work with the other agent (Claude <-> Codex) - typically after a
        usage limit. Neither reads the other's native conversation, so the new session gets a handoff document
        (agentswitch.document: the visible messages, where the agent last worked, the host's git facts) and a
        task pointing at it. The source is stopped first (two agents must not write one checkout); its
        conversation stays resumable. R2 as import_conversation: a transcript that touched hidden files needs
        confirm_hidden (warn, never scrub)."""
        s = self.sessions.get(sid)
        if s is None or s.kind != "project":
            raise KeyError(sid)
        self._refuse_moved(s)
        with self._switch_lock:   # two requests at once (two tabs): one hand-over, never two agents in one checkout
            if s.id in self._switching:
                raise ValueError("This work is being handed over already.")
            taken = next((t for t in self.sessions.values() if (t.switched_from or {}).get("session") == s.id
                          and t.state in ACTIVE), None)
            if taken is not None:   # a second click while the first switch starts
                raise ValueError("This work already continues in %s." % taken.title)
            self._switching.add(s.id)
        try:
            return self._switch_agent(s, confirm_hidden)
        finally:
            with self._switch_lock:
                self._switching.discard(s.id)

    def _switch_agent(self, s: Session, confirm_hidden: bool) -> dict:
        target = "codex" if s.agent == "claude" else "claude"
        available = features.session_agents()
        if available is not None and not available.get(target):
            raise ValueError(f"{target.title()} is not installed or executable on this server.")
        if available is None and target == "codex" and not features.on("codex"):
            raise ValueError("The Codex module is off (Settings › Modules).")
        p = projects.find(s.project, PROJECT_PATH)
        if p is None or not p["exists"]:
            raise ValueError("The project checkout of this session no longer exists.")
        native = s.claude_session or (s.fork_from or {}).get("conversation")
        rows = agentswitch.messages(s.claude_src, native, s.agent) if native else []
        if not rows:
            raise ValueError("This session has no saved conversation to hand over. Start a new session instead.")
        src = {"cfg": s.claude_src, "native": native, "agent": s.agent, "cwd": s.path}
        if confirm_hidden is not True:
            hidden = self._transcript_hidden(src, p)
            if hidden:
                raise HiddenInTranscript("The conversation holds content of files hidden from agents: %s. "
                                         "Hand it over anyway?" % ", ".join(hidden), hidden)
        where = self._switch_where(s, native)
        if where.get("exists"):   # hole mounts a worktree outside the project only via git.worktreeLinks / Pool
            where["mounted"] = self._mounted(s, where["path"])
            where["masked"] = not where["mounted"] and guard._inside(where["path"], s.path)
        facts = self._switch_facts(s, where)
        doc = agentswitch.document({"agent": s.agent, "session": s.id, "title": s.title, "path": s.path,
                                    "issue": s.issue}, rows, where, facts)
        self._check_limit(s)   # before the stop: a refused limit check leaves the source running
        if (s.state in ACTIVE and s.state != "stopping") or (s.state == "error" and s.pid is not None and s.rc is None):
            self.stop(s.id)   # an "error" whose hole still runs is stopped too
        child = self.create(s.project, title=s.title if s.title_source == "manual" else "", origin="gui",
                            issue=s.issue, opts=dict(s.opts), agent=target, runtime=s.runtime,
                            _require_cli_approvals=s.hole_cli_approvals,
                            _switched=({"session": s.id, "agent": s.agent, "conversation": native, "title": s.title,
                                        **({"worktree": where["path"], "branch": where.get("branch") or ""}
                                           if where["where"] == "worktree" else {})},
                                       doc.encode()), _replaces=s)
        if s.interrupted:   # 9.141: its work goes on in the child - nothing left to restore
            s.interrupted = None
            s.save()
        audit({"event": "agent-switch", "session": child.id, "from": s.id, "agent": target,
               "where": where.get("path") or "checkout", "hidden_confirmed": confirm_hidden is True})
        return {"session": child.id, "from": s.id, "agent": target}

    def _switch_where(self, s: Session, native: str) -> dict:
        rel = digest.session_file(s.claude_src, native, s.agent)
        top = self._session_top(s)
        try:
            wts = gitops.worktrees(top) if top else []
        except (OSError, gitops.GitError):
            wts = []
        return agentswitch.last_worktree(s.claude_src, rel, s.agent, s.path, wts) if rel else {"where": "checkout"}

    @staticmethod
    def _mounted(s: Session, path: str) -> bool:
        """Is the host `path` inside what the session's sandbox mounts (the project, its libraries incl. the
        worktree links / pool of its last start)? A containing root alone does not expose a
        child hidden behind an intact exclusion; an independent unmasked view still does."""
        views = [c for c in s.coverage or [] if isinstance(c.get("root"), str)
                 and guard._inside(path, c["root"])]
        if views:
            return any(not guard.covered(os.path.relpath(path, c["root"]), guard.intact_overmounts(c) or set())
                       for c in views)
        return any(guard._inside(path, r) for r in [s.path, *(s.mount_roots or [])])

    def _switch_facts(self, s: Session, where: dict) -> dict:
        """_handoff_facts of the place the agent worked: the checkout, or its worktree - names only, the
        session's hidden rule applied (a worktree mirrors the project, so its repo paths are project paths)."""
        if where["where"] != "worktree":
            return self._handoff_facts(s)
        if not where.get("exists"):
            return {"error": "the worktree no longer exists"}
        cands, excludes = list(self.policy["candidates"]), list(s.excludes or [])
        try:
            st = gitops.session_status(where["path"], lambda r: guard.hidden_by(cands, r) or guard.hidden_by(excludes, r))
            return {"branch": st["branch"], "upstream": st["upstream"] or None,
                    "ahead": st["ahead"] if st["upstream"] else None, "withheld": st["withheld"],
                    "uncommitted": [f["path"] for f in st["files"]][:50], "log": gitops.session_log(where["path"], 5)}
        except (ValueError, OSError, gitops.GitError) as e:
            return {"error": str(e)}

    def _place_handoff(self, s: Session) -> None:
        """9.140: every start of a switched session puts its handoff document into the sandbox's drop dir (the
        box is rebuilt at a start); the first one also types the task pointing at it."""
        if not s.switched_from and not s.transferred_from:
            return
        try:
            doc = common.safe_read(s.dir, agentswitch.FILE, 4 << 20)
        except OSError:
            return
        os.makedirs(os.path.join(s.box, s.names["drop"]), mode=0o700, exist_ok=True)
        common.safe_write(s.box, s.names["drop"] + "/" + agentswitch.FILE, doc, mode=0o600)
        if s.transferred_from and not s.task_sent and not s.task:   # "Move to server" (transfer.py)
            meta = common.read_json(os.path.join(s.dir, "transfer-in.json"), {}) or s.transferred_from
            s.task = transfer.task(meta, "%s/%s/%s" % (self.box_in(s), s.names["drop"], agentswitch.FILE))
            return
        if s.switched_from and not s.task_sent and not s.task:
            wt = s.switched_from.get("worktree")
            where = {"where": "worktree", "path": wt, "exists": os.path.isdir(wt), "branch": s.switched_from.get("branch") or "",
                     "mounted": self._mounted(s, wt)} if isinstance(wt, str) else {"where": "checkout"}
            if isinstance(wt, str):
                where["masked"] = not where["mounted"] and guard._inside(wt, s.path)
            s.task = agentswitch.task(s.switched_from.get("agent", ""), "%s/%s/%s" % (self.box_in(s), s.names["drop"], agentswitch.FILE),
                                      where, s.switched_from.get("title") or "")

    def resume_conversation(self, sid: str, fork: bool = False, task: str | None = None, compact: bool = False) -> dict:
        s = self.sessions.get(sid)
        if s is None or s.kind != "project":
            raise KeyError(sid)
        if not fork:
            self._refuse_moved(s)
        src = self._transcript_src(s)
        native = src[1] if src else None
        if fork:
            digest.validate_conversation(s.claude_src, native, s.agent)
            source = s if native == s.claude_session else SimpleNamespace(
                id=s.id, agent=s.agent, project=s.project, path=s.path,
                claude_session=native, claude_src=s.claude_src, codex_dir=s.codex_home,
                import_from=s.import_from)
            child = self.create(s.project, origin="gui", agent=s.agent, opts=dict(s.opts), _fork_source=source,
                                runtime=s.runtime, _require_cli_approvals=s.hole_cli_approvals)
            return {"session": child.id, "fork": True}
        if s.state in ACTIVE:
            if task is not None:   # W8: a new task for a running session is a follow-up, not a resume
                raise ValueError("The session is running - send the task to it instead.")
            return {"session": s.id, "running": True}
        if s.state not in ("blocked", "error", "exited"):
            raise ValueError("This session cannot be resumed yet.")
        if s.pid is not None and s.rc is None and self._pty_alive(s):
            raise ValueError("The previous sandbox is still shutting down. Try again in a moment.")
        digest.validate_conversation(s.claude_src, native, s.agent)
        # like retry: the limit, a double click and a Stop during the start all go through _reserve (it moves
        # the state and clears cancel under the same locks a Stop takes - never reset cancel after it)
        try:
            self._reserve(s, ("blocked", "error", "exited"), fresh=True)
        except ValueError:
            if s.state in ACTIVE and task is None:   # a double click: the first one starts it, this one opens it
                return {"session": s.id, "running": True}
            raise
        with s.lock:
            s.hidden = False
            s.resume = native
            s.fork_pending = bool(s.fork_pending and native == (s.fork_from or {}).get("conversation"))
            s.rc, s.attest, s.blocks, s.pid = None, None, [], None
            if not s.profile:
                s.profile = holehome.PROJECT_PROFILE
            if s.state == "preflight":   # a Stop right after _reserve keeps its own text
                s.detail = "Resuming the saved conversation"
            if task is not None:   # W8: typed once Claude's prompt is up (_start keeps task_sent False)
                s.task, s.task_sent, s.task_held, s.compact_wait = task, False, False, 0.0
                s.compact_first = bool(compact)
            s.save()
        self.bump()
        threading.Thread(target=self._start, args=(s,), daemon=True, name="resume-" + s.id).start()
        return {"session": s.id}

    def _copy_fork(self, source: Session, target: Session) -> None:
        if source.project != target.project or source.path != target.path or source.agent != target.agent:
            raise ValueError("A fork must keep the original project and agent.")
        rel = digest.validate_conversation(source.claude_src, source.claude_session, source.agent)
        real = os.path.join(common.REAL_HOME, "." + target.agent)
        shared = self.codex_dir() == "host" if target.agent == "codex" else self.claude_dir() == "host"
        if shared and os.path.realpath(source.claude_src) == os.path.realpath(real):
            # The user already chose the native shared profile. Both CLIs can
            # fork its history in place without altering the original or copying login data.
            os.mkdir(target.dir, mode=0o700)
            if target.agent == "codex":
                target.host_codex = True
            else:
                target.claude_mode = "host"
            target.resume = source.claude_session
            target.fork_from = {"session": source.id, "conversation": source.claude_session}
            target.import_from = source.import_from
            target.fork_pending = True
            return
        cfg = target.codex_dir if target.agent == "codex" else target.cfg
        before = common.safe_stat(source.claude_src, rel)
        # a rollout Codex compressed (.jsonl.zst) forks as its decompressed text: the fork's own plain rollout
        out = rel[:-len(digest.ZST)] if rel.endswith(digest.ZST) else rel
        size = digest.record_size(source.claude_src, rel, before.st_size)
        os.mkdir(target.dir, mode=0o700)
        try:
            os.makedirs(os.path.join(cfg, os.path.dirname(out)), mode=0o700, exist_ok=True)
            with open(os.path.join(cfg, out), "xb") as dst:
                os.chmod(dst.name, 0o600)
                at = 0
                while at < size:
                    raw = digest.read_bytes(source.claude_src, rel, min(1 << 20, size - at), at)
                    if not raw:
                        raise ValueError("The conversation changed while forking. Try again.")
                    dst.write(raw)
                    at += len(raw)
            with open(os.path.join(cfg, out), "r+b") as dst:
                dst.seek(max(0, size - (8 << 20)))
                tail = dst.read()
                if tail and not tail.endswith(b"\n"):
                    end = tail.rfind(b"\n")
                    if end < 0:
                        raise ValueError("The conversation has no complete final record.")
                    dst.truncate(size - len(tail) + end + 1)
            after = common.safe_stat(source.claude_src, rel)
            if after.st_ino != before.st_ino or after.st_size < before.st_size:
                raise ValueError("The conversation changed while forking. Try again.")
            if target.agent == "codex":
                try:
                    raw = common.safe_read(source.claude_src, "session_index.jsonl", 8 << 20)
                    lines = []
                    for line in raw.splitlines():
                        try:
                            rec = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(rec, dict) and rec.get("id") == source.claude_session:
                            lines.append(line)
                    if lines:
                        common.safe_write(cfg, "session_index.jsonl", lines[-1] + b"\n", mode=0o600)
                except OSError:
                    pass
            digest.validate_conversation(cfg, source.claude_session, target.agent)
        except Exception:
            shutil.rmtree(target.dir, ignore_errors=True)
            raise
        target.resume = source.claude_session
        target.fork_from = {"session": source.id, "conversation": source.claude_session}
        target.import_from = source.import_from
        target.fork_pending = True

    def board(self, *, git_sessions: set[str] | None = None) -> list[dict]:
        """Optional GUI previews never wait on scanning every transcript and repository."""
        if not self._background_enabled:
            return self._board(git_sessions=git_sessions)   # synchronous managers have no service workers
        visible = {s.id for s in list(self.sessions.values()) if not s.hidden}
        with self._board_lock:
            now = time.monotonic()
            requested = visible if git_sessions is None else visible & git_sessions
            # Multiple windows may show different sessions. Keep their recent requests
            # together, bounded by existing sessions and three ordinary poll intervals.
            self._board_requested = {sid: stamp for sid, stamp in self._board_requested.items()
                                     if sid in visible and now - stamp < 15}
            self._board_requested.update((sid, now) for sid in requested)
            rows = copy.deepcopy([row for sid, row in self._board_cache.items() if sid in visible])
            if not self._board_busy and (now >= self._board_due or requested - self._board_last_git):
                self._board_busy = True
                if self._start_service(self._refresh_board, "piper-board-preview") is None:
                    self._board_busy = False
            return rows

    def _refresh_board(self) -> None:
        try:
            with self._board_lock:
                requested = set(self._board_requested)
                self._board_last_git = requested
            rows = self._board(git_sessions=requested)
            with self._board_lock:
                self._board_cache = {row["id"]: row for row in rows}
        except Exception as e:  # optional previews must not disrupt other manager services
            print("piperd: session previews: %s" % common.brief_error(e), flush=True)
        finally:
            with self._board_lock:
                self._board_due = time.monotonic() + 5
                self._board_busy = False

    def _claude_board_preview(self, s: Session, src: tuple, files: dict) -> tuple:
        """Keep card strings and usage, without pinning a full GUI conversation page for every card."""
        rel = files.get(src[1])
        if not rel:
            self._board_rollouts.pop(s.id, None)
            return "", "", None, None
        try:
            st = common.safe_stat(src[0], rel)
            key = ("claude", src[0], rel, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
            hit = self._board_rollouts.get(s.id)
            if hit and hit[0] == key:
                return hit[1], hit[2], hit[3], key
            turns = digest.digest(src[0], src[1], 400, max_chars=20000, max_turns=2000, tools=True,
                                  page=True, files=files)["turns"]
            a = [t for t in turns if t["role"] == "assistant" and t["text"].replace("[tool", "").strip()
                 and not re.fullmatch(r"(\s*\[tool [^\]]+\]\s*)+", t["text"])]
            last = (a[-1]["text"] if a else "")[-700:]
            u = [t for t in turns if t["role"] == "user" and not t["text"].startswith("[tool")
                 and not re.match(r"\s*<[a-z][\w-]*>", t["text"])]
            asked = feed.CHAT_RX.sub("", u[-1]["text"] if u else "", count=1)[:300]
            usage = digest.usage(src[0], src[1], files=files)
        except OSError:
            self._board_rollouts.pop(s.id, None)
            raise
        self._board_rollouts[s.id] = (key, last, asked, usage)
        return last, asked, usage, key

    def _codex_board_preview(self, s: Session, src: tuple, files: dict) -> tuple[str, str, tuple | None]:
        """Read only the needed recent records; keep neither tool output nor full conversation pages."""
        rel = files.get(src[1])
        if not rel:
            self._board_rollouts.pop(s.id, None)
            return "", "", None
        try:
            st = common.safe_stat(src[0], rel)
            key = (src[0], rel, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
            hit = self._board_rollouts.get(s.id)
            if hit and hit[0] == key:
                return hit[1], hit[2], key
            last, asked, messages = None, None, 0
            for rec in digest.reverse_records(src[0], rel, st.st_size):
                row = digest.readable_record(rec, src[1], "codex")
                if not row:
                    continue
                text = row["text"]
                text = text[:20000] + " …" if len(text) > 20000 else text
                if last is None and row["role"] == "assistant" and text.replace("[tool", "").strip() and not re.fullmatch(
                        r"(\s*\[tool [^\]]+\]\s*)+", text):
                    last = text[-700:]
                if asked is None and row["role"] == "user" and not text.startswith("[tool") and not re.match(r"\s*<[a-z][\w-]*>", text):
                    asked = feed.CHAT_RX.sub("", text, count=1)[:300]
                messages += 1
                if messages == 400 or last is not None and asked is not None:
                    break
        except OSError:
            self._board_rollouts.pop(s.id, None)
            raise
        self._board_rollouts[s.id] = (key, last or "", asked or "")
        return last or "", asked or "", key

    def _board(self, *, git_sessions: set[str] | None = None) -> list[dict]:
        """One card per visible session: state, last line of the conversation, changed files."""
        out = []
        # Many Codex sessions share one host archive. Resolve it once per refresh,
        # including missing histories; the next refresh sees newly written/moved files.
        history_files: dict[tuple[str, str], dict[str, str]] = {}
        git_reads: dict[str, dict] = {}
        visible_ids = {s.id for s in list(self.sessions.values()) if not s.hidden}
        self._board_rollouts = {sid: c for sid, c in self._board_rollouts.items() if sid in visible_ids}
        for s in sorted(list(self.sessions.values()), key=lambda x: x.created):
            if self._stop_event.is_set():
                break
            if s.hidden:
                continue
            last, asked, usage = "", "", None
            flow_key = None
            files = None
            try:
                src = self._transcript_src(s)
                if src and src[1] and re.fullmatch(r"[a-fA-F0-9-]{36}", src[1]):
                    group = (src[0], s.agent)
                    if group not in history_files:
                        history_files[group] = digest.history_file_map(src[0], s.agent)
                    files = history_files[group]
                if files is not None and s.agent == "codex":
                    last, asked, flow_key = self._codex_board_preview(s, src, files)
                elif files is not None:
                    last, asked, usage, flow_key = self._claude_board_preview(s, src, files)
                else:
                    conv = self.conversation(s.id, files=files) if files is not None else self.conversation(s.id)
                    flow_key = (self._conv_cache.get(s.id) or (None,))[0]
                    turns, usage = conv["turns"], conv["usage"]
                    # the last real answer (not a bare tool call) and the last thing the human typed
                    a = [t for t in turns if t["role"] == "assistant" and t["text"].replace("[tool", "").strip()
                         and not re.fullmatch(r"(\s*\[tool [^\]]+\]\s*)+", t["text"])]
                    last = (a[-1]["text"] if a else "")[-700:]
                    # not what Claude Code injects as a "user" turn (<task-notification>, <command-name>, ...)
                    u = [t for t in turns if t["role"] == "user" and not t["text"].startswith("[tool")
                         and not re.match(r"\s*<[a-z][\w-]*>", t["text"])]
                    asked = feed.CHAT_RX.sub("", u[-1]["text"] if u else "", count=1)[:300]
            except OSError:
                pass
            changed, flow = None, None
            if s.kind == "project":
                refresh_git = git_sessions is None or s.id in git_sessions
                try:   # preview above resolved the transcript version: no second scan
                    flow = self.flow(s, flow_key, git_reads=git_reads, files=files, refresh_git=refresh_git)
                except OSError:
                    flow = None
                hit = self._git_count.get(s.id)
                if hit and (not refresh_git or time.time() - hit[0] < 20):
                    changed = hit[1]
                elif refresh_git:
                    top = self._session_top(s)
                    try:
                        if top:
                            facts = git_reads.setdefault(top, {})
                            if "status" not in facts:
                                facts["status"] = gitops.file_status(top, lambda p: False)
                            changed = len(facts["status"]["files"])
                    except gitops.GitError:
                        changed = None
                    self._git_count[s.id] = (time.time(), changed)
            try:
                istate = self.issue_state_card(s)   # 9.12 D
            except OSError:
                istate = None
            out.append({"id": s.id, "last": last, "asked": asked, "changed": changed, "issue": s.issue, "flow": flow,
                        "istate": istate,
                        "tokens": (usage["input"] + usage["output"] + usage["cache_read"] + usage["cache_write"])
                        if usage else None})
            line = self.line_of_session(s.id)   # Lines: the strip shows the line's steps; no key for other sessions
            if line:
                out[-1]["line"] = line
        return out

    def audit_log(self, sid: str | None, limit: int) -> list[dict]:
        return common.audit_tail(max(1, min(int(limit), 2000)), sid or None)

    def send(self, sid: str, text: str, *, idle_only: bool = False, expected_run=None) -> bool:
        """Text typed by the human (composer, review notes) - no confirmation, but audited."""
        s = self.get(sid)
        run = s.request_run if expected_run is None else expected_run
        self._refuse_moved(s)
        if not text.strip() or len(text) > 20000:
            raise ValueError("text must be 1..20000 characters")
        if s.state not in ("ready", "working", "waiting", "attention"):
            raise ValueError("session %s is %s" % (s.id, s.state))
        # Do not record a GUI send or inspect/update a held prompt while dispatch
        # is suspended. _type_text checks the window again at the actual write.
        if hasattr(self, "quiet") and (why := self.quiet.blocked(s.id)):
            if idle_only:
                return False
            raise ValueError(why)
        if s.runtime == "direct" and self._dialog_up(s):
            if idle_only:
                return False
            raise ValueError("agent shows a login, trust or hook review dialog; answer it in the terminal first")
        with s.turn_action_lock:
            if s.request_run != run:
                raise ValueError("The target session changed. Check the terminal before sending.")
            if idle_only and (self._turn_running(s) or not self._istate_at_prompt(s) or not self.auto_type_ok(s)):
                return False
            if not idle_only and not self.auto_type_ok(s):
                raise ValueError("Not sent. Check the existing terminal input before sending again.")
            note = s.revert_note
            if note and self._turn_running(s):
                raise ValueError("Stop the turn first (Esc); a file-revert note is waiting")
            payload = (note + "\n\n" + text) if note and note != text else text
            if len(payload) > 20000:
                raise ValueError("text with the pending file-revert note exceeds 20000 characters")
            # Refuse an unauditable attempt before terminal input. Once the PTY has
            # accepted it, metadata failure must never report it as unsent.
            audit({"event": "gui-send", "session": s.id, "chars": len(payload)})
            s.gui_sent_at = time.time()   # its UserPromptSubmit is the human's (the tracker does not see piperd's paste)
            sent = self.type_text(s, payload, idle_only=idle_only, expected_run=run)
            if sent:
                s.revert_note = ""
                s.review_pending = False
                s.save_activity()   # publishes a storage warning and retries, without repeating the input
                self.bump()
            return sent

    DOMAIN_RX = re.compile(r"^(?=.{1,253}$)(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}$")

    def _hidden_push_msg(self, top: str, gone: list[str]) -> str:
        return ("the commits to push delete hidden files (%s); they only look deleted in this sandbox - rewrite "
                "the commits without those deletions (e.g. git reset --soft, then add your own files by name)%s"
                % (", ".join(gone[:5]), self._deletions_why(top)))

    @staticmethod
    def _library_access(s: Session, root: str, write: bool = False) -> bool:
        real = os.path.realpath(root)
        return any(c.get("kind") == "library" and (not write or c.get("readwrite") is True) and
                   isinstance(c.get("root"), str) and guard._inside(real, os.path.realpath(c["root"])) for c in s.coverage)

    def _worktree_path_allowed(self, top: str, path: str, hidden) -> bool:
        if not (guard._inside(path, top) or PROJECT_PATH and guard._inside(path, os.path.realpath(PROJECT_PATH))) or any(
                guard._inside(path, r) or guard._inside(r, path) for r in workbench.INFRA_ROOTS):
            return False
        rel = os.path.relpath(path, top)
        if guard.is_git_path(rel) or PROJECT_PATH and guard.is_git_path(os.path.relpath(path, PROJECT_PATH)):
            return False
        # The conventional worktree pool is inside .claude; only one checkout name under it
        # is allowed, never .claude itself or another host-run directory.
        parts = rel.split(os.sep)
        if len(parts) == 3 and parts[:2] == [".claude", "worktrees"]:
            parts = parts[2:]
        if workbench.AUTO_RUN & set(parts):
            return False
        if rel == ".." or rel.startswith("../"):
            # outside the checkout only a new sibling of it (<repo>-work): never into another project's tree
            if os.path.dirname(path) != os.path.dirname(top):
                return False
            # hidden_for deliberately rejects ../; a verified sibling maps to the same repository's paths.
            return not hidden(os.path.basename(path)) and not guard.hidden_by(
                self.policy["candidates"], os.path.relpath(path, os.path.realpath(PROJECT_PATH)))
        return not hidden(rel)

    def _git_run_location(self, top: str, argv: list[str], hidden):
        """Resolve a linked worktree in PROJECT_PATH only when it shares the pinned common dir."""
        cwd, explicit_dir, explicit_tree = top, None, None
        i = 0
        while i < len(argv) and argv[i].startswith("-"):
            option = argv[i]
            if option == "--no-pager":
                i += 1; continue
            name, eq, value = option.partition("=")
            if name not in ("-C", "--git-dir", "--work-tree"):
                return top, argv
            if not eq:
                if i + 1 == len(argv):
                    return top, argv
                value = argv[i + 1]; i += 1
            if name == "-C":
                cwd = os.path.realpath(os.path.join(cwd, value))
            elif name == "--git-dir":
                explicit_dir = os.path.realpath(os.path.join(cwd, value))
            else:
                explicit_tree = os.path.realpath(os.path.join(cwd, value))
            i += 1
        if not i or i == len(argv):
            return top, argv
        candidate = explicit_tree or cwd
        if not self._worktree_path_allowed(top, candidate, hidden):
            return top, argv
        with self._roots_lock:
            recorded = next((dict(r) for r in (self._roots or {}).values() if isinstance(r, dict) and r.get("top") == top), {})
        common_dir = recorded.get("common")
        if not common_dir:
            return top, argv
        if candidate == top:
            gitdir = recorded.get("gitdir")
        else:
            try:
                pointer = common.safe_read(candidate, ".git", 4096).decode().strip()
                if not pointer.startswith("gitdir: "):
                    return top, argv
                gitdir = os.path.realpath(os.path.join(candidate, pointer[8:]))
                if os.path.dirname(gitdir) != os.path.join(common_dir, "worktrees"):
                    return top, argv
                common_ref = common.safe_read(gitdir, "commondir", 4096).decode().strip()
                backlink = common.safe_read(gitdir, "gitdir", 4096).decode().strip()
                if os.path.realpath(os.path.join(gitdir, common_ref)) != common_dir or \
                        os.path.realpath(backlink) != os.path.join(candidate, ".git"):
                    return top, argv
            except (OSError, UnicodeError):
                return top, argv
        if explicit_dir and explicit_dir != gitdir:
            return top, argv
        rec = dict(recorded, top=candidate, gitdir=gitdir)
        if not self._git_guard(rec) or self._git_ids(candidate) != (candidate, gitdir, common_dir):
            return top, argv
        with self._roots_lock:
            self._roots[candidate] = rec
            write_json(REPO_ROOTS_FILE, self._roots)
        return candidate, argv[i:]

    def _worktree_remove_blockers(self, top: str, argv: list[str], hidden) -> list[str]:
        rest = argv[2:]
        if len(rest) == 2 and rest[0] == "--":
            rest = rest[1:]
        if len(rest) != 1 or rest[0].startswith("-"):
            return ["worktree removal must name one local checkout without force"]
        path = os.path.abspath(os.path.join(top, rest[0]))
        if path == top or os.path.realpath(path) != path or not self._worktree_path_allowed(top, path, hidden):
            return ["worktree removal targets the repository root, a link or a hidden path"]
        # Reuse the pinned common-dir and backlink checks; an arbitrary directory is never cleanup.
        resolved, args = self._git_run_location(top, ["-C", rest[0], "status"], hidden)
        if resolved != path or args != ["status"]:
            return ["worktree removal targets an unverified checkout"]
        if any(x.path and x.state in ACTIVE and guard._inside(os.path.realpath(x.path), path)
               for x in list(self.sessions.values())):
            return ["worktree removal would delete an active session's checkout"]
        return []

    def _git_worktree_command(self, s: Session, top: str, argv: list[str], hidden) -> tuple[tuple[str, ...], list[str]]:
        if len(argv) < 2 or argv[1] not in ("add", "lock", "unlock", "move", "remove", "prune"):
            return (), ["worktree command may change other checkouts; use a scoped operation"]
        op, pos, flags = argv[1], [], []
        opts = {"add": {"-q", "--quiet", "-d", "--detach", "--checkout", "--no-checkout", "--lock", "--orphan"},
                "lock": set(), "unlock": set(), "move": set(), "remove": set(),
                "prune": {"-n", "--dry-run", "-v", "--verbose"}}[op]
        i, after = 2, False
        while i < len(argv):
            a = argv[i]
            if not after and a == "--":
                after = True
            elif not after and (op == "add" and a == "-b" or op in ("add", "lock") and a == "--reason" or
                                op == "prune" and a == "--expire"):
                if i + 1 == len(argv) or argv[i + 1].startswith("-"):
                    return (), ["missing worktree option value"]
                i += 1
            elif not after and a.startswith("--reason=") and op in ("add", "lock") or \
                    not after and a.startswith("--expire=") and op == "prune":
                pass
            elif not after and a.startswith("-"):
                if a not in opts:
                    return (), ["forced or unchecked worktree option " + a[:60]]
                flags.append(a)
            else:
                pos.append(a)
            i += 1
        if op == "prune":
            if pos or not set(flags) & {"-n", "--dry-run"}:
                return (), ["worktree prune may delete other checkouts' metadata; only dry-run is automatic"]
            return tuple(argv), []
        if (op == "add" and len(pos) not in (1, 2)) or (op == "move" and len(pos) != 2) or \
                (op in ("lock", "unlock", "remove") and len(pos) != 1):
            return (), ["worktree command must name its checkout and destination explicitly"]
        if op in ("add", "move"):
            dest = os.path.abspath(os.path.join(top, pos[0] if op == "add" else pos[1]))
            if not self._worktree_path_allowed(top, dest, hidden) or os.path.realpath(dest) != dest or os.path.lexists(dest):
                return (), ["worktree destination must be new, visible and inside the project workspace"]
        if op == "remove":
            why = self._worktree_remove_blockers(top, argv, hidden)
            return (() if why else tuple(argv)), why
        if op != "add":
            path = os.path.abspath(os.path.join(top, pos[0]))
            resolved, args = self._git_run_location(top, ["-C", pos[0], "status"], hidden)
            if path != os.path.realpath(path) or resolved != path or args != ["status"]:
                return (), ["worktree operation targets an unverified checkout"]
            if any(x.path and x.state in ACTIVE and (op == "move" or x.id != s.id) and
                   guard._inside(os.path.realpath(x.path), path) for x in list(self.sessions.values())):
                return (), ["worktree operation would affect an active session's checkout"]
        elif len(pos) == 2 and gitops._auto_value_bad(top, pos[1]):
            return (), ["worktree start point is not a local reference"]
        return tuple(argv), []

    def _git_apply_input(self, original_top: str, top: str, argv: list[str], hidden):
        opts, files, after = [], [], False
        flags = {"--check", "--index", "--cached", "--3way", "--reverse", "-R", "--reject", "--allow-empty",
                 "--recount", "--inaccurate-eof", "--ignore-space-change", "--ignore-whitespace", "--verbose", "-v",
                 "--quiet", "-q", "--stat", "--numstat", "--summary", "--apply"}
        for a in argv[1:]:
            if not after and a == "--":
                after = True
            elif not after and a.startswith("-"):
                if a not in flags and not (re.fullmatch(r"-p\d+", a) or a.startswith(("--whitespace=", "--directory=", "--include=", "--exclude="))):
                    return argv, None, ["unchecked patch option " + a[:60]]
                if a.startswith("--directory=") and gitops._auto_value_bad(top, a.partition("=")[2]):
                    return argv, None, ["patch directory leaves the checkout"]
                opts.append(a)
            else:
                files.append(a)
        if len(files) != 1 or files[0] == "-":
            return argv, None, ["patch input must be one file in this repository or its verified worktree"]
        path = os.path.abspath(os.path.join(top, files[0]))
        root = next((r for r in (top, original_top) if guard._inside(path, r)), None)
        if root is None:
            return argv, None, ["patch input leaves the authorized checkouts"]
        rel = os.path.relpath(path, root)
        if guard.is_git_path(rel) or hidden(rel):
            raise ValueError("patch input is hidden or inside .git")
        # Read once without following links. Git consumes these exact bytes, even if the file is replaced.
        patch = common.safe_read(root, rel, projectfs.MAX_READ + 1)
        if len(patch) > projectfs.MAX_READ:
            raise ValueError("patch input exceeds MAX_READ")
        inspect = [a for a in opts if a not in {"--apply", "--check", "--stat", "--summary", "--numstat", "--index", "--cached", "--3way", "--reject"}]
        paths = [r.split("\t", 2)[2] for r in gitops._git(top, "apply", "--numstat", "-z", *inspect,
                                                        session=True, input=patch).split("\0") if r]
        directory = next((a.partition("=")[2] for a in opts if a.startswith("--directory=")), "")
        # numstat exposes only the destination of renames/copies; their source must be authorized too.
        for line in patch.decode("utf-8", "replace").splitlines():
            if line.startswith(("rename from ", "copy from ")):
                name = line.split(" ", 2)[2]
                if name.startswith('"'):
                    quoted = gitops._unquote(name)
                    if not quoted or quoted[1]:
                        raise ValueError("unparseable patch source")
                    name = quoted[0]
                paths.append(os.path.join(directory, name))
        if any(hidden(p) or guard.is_git_path(p) or gitops._auto_value_bad(top, p) for p in paths):
            raise ValueError("patch targets a hidden path, .git or a path outside the checkout")
        return ["apply", *opts, "--", "-"], patch, []

    def _git_run(self, s: Session, top: str, hidden, raw, card: bool = False, project: str = "",
                 read_only: bool = False, worktree: str = "") -> dict:
        """Unlocked full git: the exact argv on a card, run only when the human approves it."""
        argv = gitops.check_run_args(raw)
        # R1+: another project's own settings may hide its .git (project_hidden); unreadable = hidden
        other_git_hidden = isinstance(hidden, Unreadable) or getattr(hidden, "git_hidden", False) is True
        unmounted = getattr(hidden, "unmounted", False) is True
        original_top = top
        own = not project and top == self._turn_top(s)   # the checkout itself, not its agent's worktree (tool())
        top, argv = self._git_run_location(top, argv, hidden)
        if top != original_top:
            prior_hidden = hidden
            hidden = lambda p: prior_hidden(p) or guard.hidden_by(self.policy["candidates"], p) or (  # noqa: E731
                (not project or project == s.project) and guard.hidden_by(s.excludes or [], p))
        if argv[0] == "archive":
            normalized = []
            i = 0
            while i < len(argv):
                if argv[i] in ("-o", "--output", "--format") and i + 1 < len(argv):
                    name = "--output" if argv[i] == "-o" else argv[i]
                    normalized.append(name + "=" + argv[i + 1]); i += 2
                else:
                    normalized.append(argv[i]); i += 1
            argv = normalized
        gitops.refuse_global_config(argv)   # a -c in the argv would beat the fail-closed ones
        refused = gitops.grep_refusal(top, argv, hidden)   # N7 (B-N6-4): no card for a grep that then fails anyway
        if refused:
            raise ValueError(refused)
        gitops.refuse_exec_config(top)   # before status / push_targets: they run host git too
        run = self._request_run(s)
        target = gitops.commit_target(top)
        native = gitops.commit_inputs(top, target, argv, hidden) if gitops._sub(argv)[0] == "commit" else None
        preview, protected, unshown = gitops.commit_preview(top, native, hidden) if native is not None else ("", [], [])
        staging = gitops.staging_inputs(top, argv, hidden)
        self._refuse_protected_push(top, argv)
        push = gitops.raw_push_inputs(top, argv) if gitops._sub(argv)[0] in ("push", "send-pack") else None
        if self.policy.get("git_fail_closed") and self.policy.get("security_scoped"):
            gitops.refuse_program_options(argv)
        display_argv = argv
        patch, apply_why = None, []
        if argv[0] == "apply" and self._git_hole():
            argv, patch, apply_why = self._git_apply_input(original_top, top, argv, hidden)
        if push:
            gone = self.hidden_deletions(s, top, hidden) if top != original_top or not own and project != s.project else self.hidden_deletions(s, top)
            for source in set(push["sources"].values()) - {target["head"]}:
                gone.extend(p for p in gitops.unpushed_deletions(top, source) if hidden(p))
            if gone:
                raise ValueError(self._hidden_push_msg(top, gone))
        try:
            st = gitops.status(top)
            where = "branch %s%s" % (st["branch"] or "(detached)", " → %s" % st["upstream"] if st.get("upstream") else "")
        except gitops.GitError:
            where = "branch ?"
        busy = gitops.repo_state(top)
        out_ok = None
        if self.policy.get("git_run_output_in_repo"):
            # what host git writes there is what the sandbox could write itself - never a hidden file, .git,
            # a file the host runs on its own or in a build (workbench.AUTO_RUN / BUILD_FILES)
            out_ok = lambda v: (not hidden(os.path.normpath(v)) and not (workbench.AUTO_RUN & set(os.path.normpath(v).split(os.sep)))  # noqa: E731
                                and not workbench.BUILD_FILES.search(os.path.normpath(v).replace(os.sep, "/")))
        # R1 (2026-10-09): the card-free object reads are "git in the sandbox" only while the sandbox reads .git
        # itself (K1); with .git hidden again they would hand out committed content of hidden files (an object
        # id names no path, strict_filter withholds nothing) - then they ask, like any other host read
        git_hidden = self._git_hidden_policy() or guard.git_excluded(s.excludes or []) or other_git_hidden
        extra = gitops.READONLY_SUBS if self.policy.get("git_run_readonly_extra") and not git_hidden else frozenset()
        worktree_args, worktree_why = self._git_worktree_command(s, top, argv, hidden) if \
            argv[0] == "worktree" and argv[1:2] != ["list"] and self._git_hole() else ((), [])
        warns = gitops.run_warnings(argv, hidden, out_ok, top)
        if worktree_args:
            warns = [w for w in warns if w != gitops._W_OUTSIDE]
        warns += gitops.config_warnings(top)
        why = (gitops.auto_blockers(top, argv, out_ok, extra, worktree_args) + worktree_why + apply_why) if self._git_hole() else []
        stages, first = False, []   # first: the ⚠ lines above every other warning (a folded card shows them)
        # N8: a pull pull_plan models runs as fetch + the checked merge / rebase of what it fetched (_git_pull) -
        # that step is judged after the fetch; any other pull asks first
        pull_plan = gitops.pull_plan(top, argv) if argv[:1] == ["pull"] else None
        if self._git_hole() and gitops._sub(argv)[0] == "pull" and pull_plan is None:
            why.append("what this pull merges is not checked before it fetches (a form Piper does not model)")
        keep: set[str] = set()
        if self._git_hole() and pull_plan is None or staging and staging["versions"]:
            first, stages = self._hidden_reasons(top, argv, hidden, why, keep,
                                                took=staging["paths"] if staging else None)
            warns = first + warns
        unseen = _unseen_warnings(preview, shlex.join(display_argv), unshown) if native is not None else []
        warns = unseen + warns
        if protected:
            # The dry run only sees worktree writes. A staged change (or a
            # pathspec file) can select a hidden blob without touching it.
            if not stages:
                warns.insert(0, "commits a hidden file change (%s) - verify locally before allowing" %
                             ", ".join(protected[:3]))
            stages = True
            why.append("the selected commit includes a hidden file")
        hidden_check = bool(first or protected)
        if (git_hidden or unmounted) and self._git_hole() and not why:
            # N6: the sandbox cannot read this .git (hidden, or a checkout it does not mount - K1 is not about it):
            # card-free only what the allowlist knows prints names, ids, messages or diff blocks strict_filter judges
            # (N3's object reads, N4's colour / graph / --relative, N5's tree revisions are all outside it)
            exposed = gitops.exposed_blockers(top, argv)[:3]
            hidden_check = bool(exposed)
            why += ["%s (%s)" % (w, "git is hidden from this session" if git_hidden else
                                 "this project is not in the session's sandbox")
                    for w in exposed]
        # A host editor or Git may atomically replace a file in the same pinned parent. Its hidden name
        # still applies: the checks above judge each command, without putting unrelated reads on a card.
        # A moved parent / symlink is different: hidden contents may now live under an unprotected name.
        moved = getattr(hidden, "moved", None) or []
        moved_guard = self._git_hole() and bool(moved)
        if moved_guard:
            broken = ("Sandbox-hidden path moved: %s. Its parent folder was moved or replaced, or a symlink now "
                      "leads elsewhere, so the hidden contents may be readable at another path. Piper can't verify "
                      "that the original hiding still applies, so it asks before running Git." %
                      ", ".join(os.path.relpath(path, top) for path in moved[:3]))
            warns = [broken] + warns
            why.append("an over-mount of the sandbox is not the one pinned at its start")
            stages = True
        summary = "\n".join(["git %s" % shlex.join(display_argv), *["⚠ " + w for w in warns], "",   # warnings first: a folded card shows them
                             "in %s (%s%s)" % (top, where, ", %s in progress" % busy if busy else ""),
                             "Hooks do not run; the agent gets the output.",
                             *(["Not run without a card: " + "; ".join(why[:3])] if why else [])])
        proof = {}
        if push:
            summary += "\n\n" + gitops.raw_push_summary(push)
            proof.update(_push_top=top, _push_inputs=push)
        if native is not None or staging and staging["versions"]:
            if native is not None:
                count = len(native["selected"])
                sensitive = len(protected)
            else:
                count, sensitive = len(staging["versions"]), len(staging["paths"])
                lines = ["Hidden inputs: verify locally before allowing." if sensitive else "Staging inputs"]
                for path, (oid, mode) in staging["versions"].items():
                    lines.append("%s · index %s · working %s %s" % (
                        json.dumps(path, ensure_ascii=False), staging["staged"][path] or "(absent)", mode, oid))
                preview = "\n".join(lines)
            summary = gitlab.scrub_text(summary + "\n\n" + preview)
            label = "%s @ %s" % (target["ref"] or "(detached)", target["head"] or "(unborn)")
            detail = ("%d selected changes" % count if native is not None else "Staging") + (
                " · %d hidden, verify locally using the versions in Details" % sensitive if sensitive else "")
            proof["evidence"] = evidence.box(rows=[{"text": label}, {"text": detail}])
        ask_kind = self._git_ask_kind(card, argv, warns, read_only)
        targeted = bool(self.policy.get("security_scoped"))
        if targeted and gitops._sub(argv)[0] == "push":
            ask_kind = "git_push"
        safety_card = targeted and (bool(why) or gitops._W_CODE in warns or gitops._W_OUTSIDE in warns)
        must_card = stages or safety_card or moved_guard or bool(unseen) or targeted and not self.auto_ok(ask_kind)
        reason = (git_safety_why(moved=True) if moved_guard else
                  git_safety_why(hidden=True) if hidden_check and self.policy.get("danger_cards") is not False else
                  git_safety_why() if safety_card else None)
        card_free = False
        if not must_card and self._git_hole() and not card and not why and (not isinstance(self.policy.get("ask"), list) or self.auto_ok("git_run")) and not gitops.risky_warnings(warns) and gitops._W_DISCARD not in warns and "--amend" not in argv:   # git_mode "hole": runs right
            card_free = True
            # away, like git in the sandbox itself - but only an allowlisted argv in a repository whose config
            # runs nothing; host code, reads outside the repository / of hidden files and a rewrite of the
            # server's history still go on a card (git_run runs on the HOST, not in the sandbox)
            audit({"event": "confirm", "kind": "git_run", "session": s.id, "approved": True, "auto": True,
                   "why": "git_mode hole", "project": project or s.project})
            if self.policy.get("feed_auto_actions"):
                try:
                    self.feed_auto(s, "git_run", summary)
                except Exception as e:  # noqa: BLE001 - the feed is a view
                    print("piperd: feed_auto: %s" % e, flush=True)
        elif not self.ask(ask_kind, s, summary,
                          {"args": argv, "warnings": warns, "_force_approval": must_card, **proof,
                           **({"_approval_reason": reason} if reason is not None else {}),
                           **({"danger": True} if stages else {})}, timeout=UNLOCKED_ASK_S, result=(asked := {})):
            # a card nobody saw is not a "no": the agent must not report a refusal the user never gave. No late
            # Allow here - what a git command does depends on the repository, which moves while the card waits.
            raise ValueError(("nobody answered the approval card within %d minutes - nothing ran: git %s. Ask the user "
                              "to watch the Piper GUI and call it again" % (UNLOCKED_ASK_S // 60, shlex.join(argv)))
                             if asked.get("answered") is False else "the user declined: git %s" % shlex.join(argv))
        if not self._run_current(s, run):
            raise ValueError("The requesting session ended; request cancelled.")
        @contextmanager
        def dispatch():
            if staging is not None and gitops.staging_inputs(top, argv, hidden) != staging:
                raise ValueError("Hidden selection, file or index changed during approval. Review again.")
            if gitops.commit_target(top) != target or gitops.repo_state(top) != busy:
                raise ValueError("The repository, branch or HEAD changed during approval. Review again.")
            with self._execution_guard(s, run):
                yield

        def execute():
            return gitops.session_run(top, argv, hidden, input=patch, guard=dispatch)

        with dispatch():
            pass
        if native is not None:
            r = gitops.session_commit(top, argv, hidden, native, lambda: self._execution_guard(s, run))
        elif staging is not None and gitops._sub(argv)[0] == "add":
            r = gitops.session_add(top, argv, hidden, target, staging, lambda: self._execution_guard(s, run))
        elif push:
            r = gitops.session_push(top, argv, hidden, push, lambda: self._execution_guard(s, run))
        elif pull_plan is not None:
            r = self._git_pull(s, top, argv, hidden, pull_plan, card, card_free, run, target, busy)
        elif card_free and gitops._sub(argv)[0] in gitops.WT_WRITERS:   # N8: no hidden file changes under it
            r, note = self._keeping_hidden(s, top, argv, hidden, execute, keep=keep)
            r = dict(r, output=gitops._bounded(r["output"] + note)) if note else r
        else:
            r = execute()
        audit({"event": "git-run", "session": s.id, "project": project or s.project, "args": display_argv[:20], "rc": r["rc"],
               **({"worktree": worktree} if worktree else {})})
        if gitops._sub(argv)[0] == "push" and r["rc"] == 0 and (own or project == s.project):
            self.review_done(s.id)
        self.bump()
        return r

    def _git_ask_kind(self, card: bool, argv: list[str], warns: list[str], read_only: bool = False) -> str:
        """The card kind of a git_run. In another project (card) under policy write_guard, an argv that runs code or
        sets config (`config core.fsmonitor`, -c, --exec: the user's next host git runs it) or rewrites the work tree
        (its CI / build files) is a write_exec card, as edit_file of such a file is - git_run_project alone was
        approved on its own once the tree left it off (merge review R1, 2026-10-17). An allowlist: only a read
        (tool()'s read_only) or a plain add / commit / push / fetch / branch / tag stays git_run_project - a list of
        writers missed `init --template`, `clean`, `remote set-url`, `read-tree -u` (Fable review of the fix); a read
        naming a host file (`diff --no-index /etc/hosts`) or a forced / ref-planting form (`branch -f`, `fetch o
        main:main`) is not plain (second review)."""
        if not card:
            return "git_run"
        if not self.policy.get("write_guard") or gitops._W_CODE not in warns and gitops._W_OUTSIDE not in warns and (
                read_only or _git_plain(argv)):
            return "git_run_project"
        return "write_exec"

    def _hidden_reasons(self, top: str, argv: list[str], hidden, why: list[str],
                        keep: set | None = None, *, took: list[str] | None = None) -> tuple[list[str], bool]:
        """(the ⚠ lines first on the card, red) for a run that takes a hidden file's real content into git, moves /
        deletes it or rewrites it with content from git; each appends its reason to `why` (a card). A branch switch /
        merge / pull whose hidden content is on the GitLab server asks nothing (2026-10-12, user's decision): its blobs
        go into `keep`, the N8 net leaves exactly those in place."""
        stages, first = False, []
        # N5: the real content of a hidden file into .git (the sandbox reads it) - N7: also
        if took is None:
            took = gitops.stages_hidden(top, argv, hidden)   # also when another reason already asks
        if took == ["?"]:   # N7 (B-N6-2): the dry run failed (a path that does not exist...) - say so
            if not why:
                why.append("could not check which files it takes into git (its dry run failed or printed a "
                           "name it could not read)")
        elif took:
            # N7 (B-N6-1): a red card (payload danger - no `y`, no auto_approve) with the reason first as ⚠
            stages = True
            first.append("takes the REAL content of a hidden file into git (%s) - the sandbox reads .git, "
                         "a push ships it" % ", ".join(sorted(took)[:3]))
            why.append("it takes a hidden file from the work tree into git")
        # N7: a hidden work-tree file moved out of hiding / deleted (mv, rm -f of its directory) or rewritten
        # with a commit's content (merge, checkout, cherry-pick... of a commit the sandbox wrote with .git open)
        moved = gitops.moves_hidden(top, argv, hidden)
        if moved:
            stages = stages or (gitops._sub(argv)[0] == "mv" and moved != ["?"])   # out of hiding: red
            first.append("moves or deletes a hidden file in the work tree (%s)%s" % (
                ", ".join(moved[:3]), " - the sandbox then reads it under the new name" if gitops._sub(argv)[0] == "mv" else ""))
            why.append("it moves or deletes a hidden file in the work tree")
        rewritten = gitops.rewrites_hidden(top, argv, hidden)
        blobs = gitops.rewrite_blobs(top, argv, rewritten) if rewritten and rewritten != ["?"] else None
        if blobs and self.policy.get("git_hidden_server_content") and self._on_server(top, blobs):
            rewritten = []
            if keep is not None:
                keep |= blobs
        if rewritten:
            first.append("rewrites a hidden file in the work tree with content from git (%s)" % ", ".join(rewritten[:3])
                         if rewritten != ["?"] else "could not check which hidden files it rewrites in the work tree")
            why.append("it rewrites a hidden file in the work tree")
        return first, stages

    def _on_server(self, top: str, blobs: set[str]) -> bool:
        """Every blob exists in the checkout's GitLab project - the origin recorded by the host (origin_gl), never the
        live .git/config the sandbox writes; content the sandbox committed itself is not there until a push."""
        pid = self.origin_gl(top)
        if not pid or len(blobs) > 20:
            return False
        gl = gitlab.GitLab(self.gitlab_host(), gitlab.token())
        for b in sorted(blobs):
            if (pid, b) in self._server_blobs:
                continue
            try:
                gl._open("GET", "%s/projects/%s/repository/blobs/%s/raw" % (gl.base, gl._pid(pid), b), limit=1)
            except gitlab.GitLabError:
                return False
            self._server_blobs.add((pid, b))
        return True

    def _keeping_hidden(self, s: Session, top: str, argv: list[str], hidden, run, card: bool = False,
                        keep=frozenset()) -> tuple[dict, str]:
        """N8: a card-free work-tree writer must leave every hidden file as it was (its checks said it would) - a ref
        the sandbox moved between the check and the run (K1) must not leave the agent's content there. Snapshot
        before, put back in place after; (run's result, a note for the agent - no names; the audit names the files).
        N9: a net that cannot be built (too many hidden files) asks first instead of running without it; the files
        go back only through the pinned over-mounted directory (never where the sandbox reads them); what the net
        displaced or could not put back goes to Piper's trash (the GUI restores it) - nothing hidden is lost."""
        try:
            snap = gitops.hidden_snapshot(top, hidden)
        except gitops.GitError:
            snap = None
        if snap is None:
            summary = "\n".join(["git %s" % shlex.join(argv), "⚠ Piper cannot keep the hidden files as they are during "
                                  "this run (more than %d files or %d MiB, or their list failed) - it runs without "
                                  "that net" % (gitops._SNAP_MAX[0], gitops._SNAP_MAX[1] >> 20), "",
                                  "in %s" % top, "Hooks do not run; the agent gets the output."])
            if not self.ask(self._git_ask_kind(card, argv, []), s, summary,
                            {"args": argv, "warnings": ["Piper cannot keep the hidden files as they are during this run"]},
                            timeout=UNLOCKED_ASK_S):
                raise ValueError("the user declined: git %s (Piper cannot keep the hidden files as they are during "
                                 "this run)" % shlex.join(argv))
        r, note = run(), ""
        if snap is not None:
            error = ""
            try:
                changed, failed, kept = gitops.hidden_restore(top, snap, hidden, self._overmount_shield(s, top), keep)
            except (gitops.GitError, OSError) as e:
                changed, failed, kept, error = ["?"], [str(e)[:200]], {}, str(e)[:200]
            entries = self._net_trash(s, top, kept)
            trash = [e["id"] for e in entries]
            if failed:   # N10 (N9 decision 1): the human sees it in the queue, not only in audit.log
                try:   # 2026-10-10: the originals of the failed files, restorable from the row
                    self.feed_net_failed(s, argv, failed, trash, error,
                                         restore=[{"id": e["id"], "path": e["path"]} for e in entries
                                                  if e["what"] == "was" and e["rel"] in failed])
                except Exception as fe:  # noqa: BLE001 - the feed is a view
                    print("piperd: feed_net_failed: %s" % fe, flush=True)
            if changed:
                audit({"event": "git-run-hidden-restored", "session": s.id, "args": argv[:20], "paths": changed[:20],
                       "failed": failed[:20], "trash": trash[:20]})
                print("piperd: git_run %s changed hidden files %s - put back (failed: %s, trash: %s)" % (
                    shlex.join(argv)[:200], changed[:5], failed[:5], trash[:5]), flush=True)
                note = "\n[piper: this run changed a file hidden from you in the work tree - %s]\n" % (
                    "put back as it was" if not failed else "it could not be put back; the user sees it in Piper's queue")
        return r, note

    def _overmount_shield(self, s: Session, top: str):
        """rel (below top) -> (over-mount below top, pinned identity) of the intact over-mounted DIRECTORY of s's
        sandbox it lies in, or None - only there may host content appear without the sandbox seeing it."""
        if s.state in self.PRE_SANDBOX_STATES:
            return lambda rel: None
        dirs = []
        for c in s.coverage or []:
            if c.get("kind") == "include" or not c.get("root") or not isinstance(c.get("ids"), dict):
                continue
            croot = os.path.realpath(c["root"])
            for o in guard.intact_overmounts(c) or set():
                full = os.path.join(croot, o)
                if os.path.isdir(full) and not os.path.islink(full):
                    dirs.append((os.path.relpath(full, os.path.realpath(top)), c["ids"][o]))

        def shield(rel: str):
            for over, ident in dirs:
                if not over.startswith("..") and rel.startswith(over + "/"):
                    return over, ident
            return None
        return shield

    def _net_trash(self, s: Session, top: str, kept: dict) -> list[dict]:
        """Content the net displaced or could not put back -> Piper's trash (host only, 0700; the GUI restores an
        entry where that is still allowed). Returns [{id, path (meta.json's), rel (below top), what: was|now}]."""
        ids = []
        root = os.path.realpath(s.path)
        for key, data in sorted(kept.items()):
            what, _, rel = key.partition("/")
            path = os.path.relpath(os.path.join(top, rel), root)
            tid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
            tdir = os.path.join(workbench.TRASH_DIR, tid)
            try:
                os.makedirs(workbench.TRASH_DIR, mode=0o700, exist_ok=True)
                os.mkdir(tdir, 0o700)
                common.safe_write(tdir, "item", data, mode=0o600, exact_mode=True, create=True)
                common.write_json(os.path.join(tdir, "meta.json"),
                                  {"project": s.project, "path": rel if path.startswith("..") else path, "at": time.time(),
                                   "root": os.path.realpath(top), "rel": rel,   # the tree the net ran on (a sibling worktree)
                                   "kind": "file", "from": "git_run %s: %s" % (
                                       "the original the net could not put back" if what == "was"
                                       else "what the run left there", s.id)})
                ids.append({"id": tid, "path": rel if path.startswith("..") else path, "rel": rel, "what": what})
            except OSError as e:
                print("piperd: git_run net: trash %s: %s" % (rel, e), flush=True)
        return ids

    def _git_pull(self, s: Session, top: str, argv: list[str], hidden, plan: dict, card: bool, card_free: bool,
                  request_run, target, busy) -> dict:
        """N8 (F-N7-2 through the server): `git pull` as pull runs it - fetch, then the merge / rebase of the fetched
        commit by its oid (pull_step) - with that step checked like a merge the agent named: a hidden file it would
        rewrite (or take into git) asks on a card first. The agent gets pull's output and exit code."""
        env = {"GIT_REFLOG_ACTION": plan["reflog"]}
        approved = plan
        plan = dict(approved)  # pull_before_fetch adds the pre-fetch fork point
        try:
            early = gitops.pull_before_fetch(top, plan)
        except gitops.GitError as e:
            early = "fatal: %s\n" % e
        if early:
            return {"rc": 128, "output": early, "state": gitops.repo_state(top)}

        @contextmanager
        def dispatch():
            if gitops.commit_target(top) != target or gitops.repo_state(top) != busy or gitops.pull_plan(top, argv) != approved:
                raise ValueError("The pull target, branch or HEAD changed. Nothing merged; review again.")
            with self._execution_guard(s, request_run):
                yield

        f, fetched = gitops.pull_fetch(top, plan, target, hidden, dispatch)
        if f["rc"]:   # pull: a failed fetch is exit code 1
            return {"rc": 1, "output": f["output"], "state": f["state"]}
        try:
            with dispatch():
                pass
            step = gitops.pull_step(top, plan, fetched)
        except gitops.GitError as e:
            step = {"rc": 128, "output": "fatal: %s\n" % e}
        if "argv" not in step:   # pull stops here: its message on stderr after the fetch's
            return {"rc": step["rc"], "output": gitops._bounded(f["output"] + step["output"]), "state": gitops.repo_state(top)}
        why: list[str] = []
        keep: set[str] = set()
        first, stages = self._hidden_reasons(top, step["argv"], hidden, why, keep)
        if why:
            shown = [a if len(a) < 200 else a[:60] + "…" for a in step["argv"]]
            summary = "\n".join(["git %s" % shlex.join(argv), *["⚠ " + w for w in first], "",
                                  "in %s - fetched; pull now runs: git %s" % (top, shlex.join(shown)),
                                  "Hooks do not run; the agent gets the output.",
                                  "Not run without a card: " + "; ".join(why[:3])])
            if not self.ask(self._git_ask_kind(card, argv, []), s, summary,
                            {"args": argv, "step": step["argv"], "warnings": first, **({"danger": True} if stages else {})},
                            timeout=UNLOCKED_ASK_S):
                raise ValueError("the user declined: git %s (fetched, nothing merged)" % shlex.join(argv))
        def run():
            return gitops.session_run(top, step["argv"], hidden, env=env, guard=dispatch)
        r, note = self._keeping_hidden(s, top, argv, hidden, run, card, keep) if card_free and not why else (run(), "")
        # as a pull's own output reads through git_run: everything on stdout, then everything on stderr
        return {"rc": r["rc"], "state": r["state"],
                "output": gitops._bounded(f["streams"][0] + r["streams"][0] + f["streams"][1] + r["streams"][1] + note)}

    def _refuse_protected_push(self, top: str, argv: list[str]) -> None:
        """policy protected_branches: a session never pushes into them (like the user's host hook, but on the
        resolved target - upstream, refspec, HEAD - not on the command text). No card can allow it."""
        hit = gitops.protected_hit(gitops.push_targets(top, argv), self.policy.get("protected_branches") or [])
        if hit:
            raise ValueError("push into protected branch %r is refused (policy protected_branches) - push a "
                             "feature branch and open a merge request" % ("every branch" if hit == "*" else hit))

    def _refuse_protected_mr(self, tool: str, p: dict) -> None:
        tgt = p.get("target_branch") or ""
        if tool == "gitlab_mr_merge" and tgt in (self.policy.get("protected_branches") or []):
            raise ValueError("merging into protected branch %r is refused (policy protected_branches)" % tgt)
        if tool in ("gitlab_mr_create", "gitlab_mr_update", "github_pr_create", "github_pr_update") and tgt in (self.policy.get("mr_target_protected") or []):
            raise ValueError("a merge request targeting %r is refused (policy mr_target_protected) - target the "
                             "integration branch instead" % tgt)

    def set_unlock(self, sid: str, what: str, on: bool) -> dict:
        """Unlock (or lock again) `what` of UNLOCKS for one project session - the GUI warned
        the human first. Takes effect on the sandbox's next tool call; kept across restarts."""
        s = self.get(sid)
        if s.kind != "project":
            raise ValueError("only a project session can be unlocked")
        if what not in UNLOCKS:
            raise ValueError("unknown unlock %r (one of %s)" % (what, ", ".join(UNLOCKS)))
        with s.lock:
            if on:   # writing implies reading (edit_file needs read_file first)
                s.unlock.update({what: True, **({"projects": True} if what == "projects_write" else {})})
            else:   # locking reading locks writing too
                for k in [what] + (["projects_write"] if what == "projects" else []):
                    s.unlock.pop(k, None)
            s.save()
        audit({"event": "unlock", "session": s.id, "what": what, "on": bool(on)})
        self.bump()
        return {"unlock": dict(s.unlock)}

    def gitlab_read_always(self) -> list[str]:
        """GitLab projects every session reads without a card (Settings -> GitLab, or "Allow always")."""
        return [] if self.policy.get("security_strict") else [x for x in self.policy.get("gitlab_read_always") or [] if isinstance(x, str) and GL_PATH_RX.match(x)]

    def _gitlab_extra_scope(self, s: Session) -> list[str]:
        """Global auto-approval is not a remembered human grant when the card is enabled later.

        Preserve explicit project/session approvals with known provenance. Legacy project scopes
        are reconfirmed once with cards on; automatic scopes keep provenance across a restart.
        """
        if self.policy.get("security_strict"):
            return []
        auto = set(s.gitlab_auto_extra)
        approved = self.auto_ok("gitlab_read") or self.approval_scope("gitlab_read", {}) in s.approvals
        return [gp for gp in s.gitlab_extra if gp not in auto or approved]

    def _gitlab_read_extra(self, s: Session, tool: str, gp: str, args: dict) -> str:
        """A read tool named a GitLab project outside the session's scope (an issue of another
        client's project, say). The user allows it on a card: for this session (`gitlab_extra`,
        kept across restarts) or always (policy `gitlab_read_always`, every session). Calls of one
        session racing for the same project share one card. A project allowed here also takes
        `gitlab_comment` (each note on its own card); the inbox stays on the mapped scope."""
        if not GL_PATH_RX.match(gp):
            raise ValueError("project must be a GitLab path like group/repo, not %r" % gp[:120])
        if self.policy.get("security_strict"):
            if not self.unlocked(s, "projects"):
                raise ValueError(NOT_UNLOCKED % ("Reading another project", "Other projects"))
            if not self.ask("gitlab_read", s, "Read %s in %s (Strict: this operation only)" % (tool, gp),
                            {"project": gp, "tool": tool, "iid": args.get("iid")}, timeout=UNLOCKED_ASK_S):
                raise ValueError("the user declined reading the GitLab project %s" % gp)
            return gp
        if gp in self._gitlab_extra_scope(s) or gp in self.gitlab_read_always():
            return gp
        declined = "the user declined reading the GitLab project %s" % gp
        with self.lock:
            if gp in self._gitlab_extra_scope(s) or gp in self.gitlab_read_always():   # allowed while this call got here
                return gp
            wait = self._gl_read_asks.get((s.id, gp))
            mine = wait is None
            if mine:
                wait = self._gl_read_asks[(s.id, gp)] = {"ev": threading.Event(), "ok": False}
        if not mine:   # another call of this session is asking about the same project: its answer is ours
            wait["ev"].wait(UNLOCKED_ASK_S + 30)
            if not wait["ok"]:
                raise ValueError(declined)
            return gp
        try:
            item = {"gitlab_issue": "issue #%s", "gitlab_mr": "merge request !%s", "gitlab_mr_changes": "the changes of !%s",
                    "gitlab_issues": "the issues", "gitlab_milestones": "the milestones", "gitlab_mrs": "the merge requests",
                    "gitlab_pipelines": "the pipelines"
                    }.get(tool, tool).replace("%s", str(args.get("iid") or "?"))
            summary = ("Session %s wants to read %s of the GitLab project %s, which is outside its scope (%s).\n\n"
                       "Allow: the session reads this project's issues, merge requests, diffs (hidden files withheld), "
                       "pipelines and uploads until it ends, may ask for failed job logs and propose comments, "
                       "issue and MR changes there (each one on its own card).\n"
                       "Allow always: every session reads this project without a card and may propose the same "
                       "changes there, each on its own card (Settings -> GitLab).") % (
                s.title, item, gp, ", ".join(s.gitlab) or "no GitLab project")
            res: dict = {}
            wait["ok"] = self.ask("gitlab_read", s, summary, {"project": gp, "tool": tool, "iid": args.get("iid")},
                                  timeout=UNLOCKED_ASK_S, always="Allow always", result=res)
            if wait["ok"]:
                with s.lock:
                    if gp not in s.gitlab_extra:
                        s.gitlab_extra.append(gp)
                    if res.get("globally_approved"):
                        if gp not in s.gitlab_auto_extra:
                            s.gitlab_auto_extra.append(gp)
                    elif gp in s.gitlab_auto_extra:
                        s.gitlab_auto_extra.remove(gp)
                    s.save()
                always = bool(res.get("always")) and self._gitlab_read_keep(gp)
                audit({"event": "gitlab-read", "session": s.id, "project": gp, "tool": tool, "always": always})
                self.bump()
        finally:
            with self.lock:
                self._gl_read_asks.pop((s.id, gp), None)
            wait["ev"].set()
        if not wait["ok"]:
            raise ValueError(declined)
        return gp

    def _gitlab_read_keep(self, gp: str) -> bool:
        """"Allow always": add the project to policy gitlab_read_always (as Settings -> GitLab would)."""
        # from the file, unfiltered: never drop what the user wrote there meanwhile
        cur = [x for x in guard.load_policy(common.POLICY_FILE).get("gitlab_read_always") or [] if isinstance(x, str)]
        if gp in cur:
            return True
        try:
            settings.update("gitlab", {"gitlab_read_always": cur + [gp]}, confirm=["gitlab_read_always"],
                            on_change=lambda stores: self.reload_policy() if "policy" in stores else None)
            return True
        except Exception as e:   # the session keeps its allowance; the list stays as it was
            audit({"event": "gitlab-read-always-failed", "project": gp, "error": str(e)[:300]})
            return False

    def _allow_domain_check(self, s: Session, domain) -> tuple[str, dict, os.stat_result | None]:
        """Domain, settings and file version, or why it cannot be allowed. Asked before the
        card too (B-N7-4: a card for a name that then failed after Allow)."""
        if s.kind != "project":
            raise ValueError("only a project session has a .hole/settings.json")
        d = str(domain or "").strip().lower().rstrip(".")
        d = re.sub(r":\d+$", "", d)
        if not self.DOMAIN_RX.match(d) or d == "*":
            raise ValueError("%r is not a domain name" % domain)
        rules = dict(holehome.DEFAULTS, **(self.policy.get("holehome") or {}))
        if d in rules["strip_allow"] or self._gitlab_via_piper() and (d == self.gitlab_host() or d.endswith("." + self.gitlab_host())):
            raise ValueError("%s is served by piperd only (K5) - it cannot be allowed" % d)
        try:
            raw, st = common.read_for_update(s.path, ".hole/settings.json")
            doc = json.loads(raw.decode() or "{}")
        except (OSError, ValueError) as e:
            raise ValueError("%s/.hole/settings.json cannot be read: %s" % (s.path, e)) from None
        if not isinstance(doc, dict):
            raise ValueError("%s/.hole/settings.json is not an object" % s.path)
        return d, doc, st

    def _reaches_this_machine(self, s: Session, d: str, doc: dict) -> str:
        """N9: why domain d (as _allow_domain_check wrote it) names THIS machine - '' when it does not: localhost
        names, *.internal (Docker's / hole's host gateway: host.docker.internal, host.internal), a name of the
        hostGatewayDomains the project or the running sandbox lists, this machine's own host name."""
        base = d[2:] if d.startswith("*.") else d
        if base == "localhost" or base.endswith(".localhost"):
            return "a localhost name"
        if base.endswith(".internal"):
            return "a host gateway name (*.internal)"
        gw = set()
        for entry in list(((doc.get("network") or {}).get("hostGatewayDomains") or [])) + \
                list((s.network or {}).get("gateway") or []):
            name = str(entry).partition(":")[0].strip().lower().rstrip(".")
            if name:
                gw.add(name)
        if any(g == base or (d.startswith("*.") and g.endswith("." + base)) for g in gw):
            return "a host gateway name (hostGatewayDomains)"
        own = socket.gethostname().lower().rstrip(".")
        if own and base in (own, own.split(".")[0] + ".local"):
            return "this machine's own name"
        return ""

    @staticmethod
    def _domain_target(s: Session, st: os.stat_result | None) -> tuple:
        """A missing file still belongs to the project and directory shown on the card."""
        def identity(path):
            entry = os.stat(path, follow_symlinks=False)
            return entry.st_dev, entry.st_ino

        try:
            folder = identity(os.path.join(s.path, ".hole"))
        except FileNotFoundError:
            folder = None
        return s.request_run, s.path, identity(s.path), folder, common.file_version(st)

    def allow_domain(self, sid: str, domain: str, *, reviewed=None) -> dict:
        """Add a domain to network.allow of the session's project (.hole/settings.json). The
        next start blocks on `settings-changed` until the human approves the diff again."""
        s = self.get(sid)
        d, doc, st = self._allow_domain_check(s, domain)
        if reviewed is not None and reviewed != (self._domain_target(s, st), self._reaches_this_machine(s, d, doc)):
            raise ValueError("the session or its network settings changed during approval")
        root = s.path
        net = doc.setdefault("network", {})
        allow = list(net.get("allow") or [])
        if d in allow:
            return {"domain": d, "written": False}
        allow.append(d)
        net["allow"] = allow
        if not common.safe_is_dir(root, ".hole"):
            os.mkdir(os.path.join(root, ".hole"), 0o755)
        common.write_updated(root, ".hole/settings.json", (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode(), st)
        audit({"event": "allow-domain", "session": s.id, "domain": d, "file": root + "/.hole/settings.json"})
        return {"domain": d, "written": True}

    # ------------------------------------------------------------ image drop (9.2)
    @staticmethod
    def validate_initial_images(images) -> list[tuple[str, bytes]]:
        """Decode a bounded GUI attachment batch before creating any session or process."""
        if images is None:
            return []
        if not isinstance(images, list) or len(images) > 8:
            raise ValueError("images must be a list of at most 8 images")
        decoded, total = [], 0
        for image in images:
            if not isinstance(image, dict) or not isinstance(image.get("type"), str) or image["type"] not in DROP_TYPES or not isinstance(image.get("data"), str):
                raise ValueError("only png, jpeg, gif and webp images can be attached")
            if len(image["data"]) > ((DROP_MAX + 2) // 3) * 4:
                raise ValueError("images must total at most 10 MiB")
            try:
                raw = base64.b64decode(image["data"], validate=True)
            except (ValueError, UnicodeEncodeError):
                raise ValueError("invalid image data") from None
            total += len(raw)
            if not raw or total > DROP_MAX:
                raise ValueError("images must be nonempty and total at most 10 MiB")
            decoded.append((DROP_TYPES[image["type"]], raw))
        return decoded

    def _place_initial_images(self, s: Session) -> None:
        """Restore clipboard attachments after config rebuild and reference their final runtime paths."""
        try:
            manifest = json.loads(common.safe_read(s.dir, "initial-images/manifest.json", 128 << 10))
        except FileNotFoundError:
            return
        paths = []
        os.makedirs(os.path.join(s.box, s.names["drop"]), mode=0o700, exist_ok=True)
        for name in manifest["names"]:
            if not re.fullmatch(r"[1-8]\.(png|jpg|gif|webp)", name):
                raise ValueError("invalid initial image name")
            raw = common.safe_read(s.dir, "initial-images/" + name, DROP_MAX)
            target = s.names["drop"] + "/initial-" + name
            common.safe_write(s.box, target, raw, mode=0o600)
            paths.append(self.box_in(s) + "/" + target)
        if not s.task_sent:
            s.task = manifest["task"] + "\n\nImages:\n" + "\n".join(paths)

    def drop(self, sid: str, ctype: str, data: bytes, name: str = "") -> str:
        """Store a pasted/dropped file in the session's own ~/.claude and return its
        path inside the container (the terminal pastes it into the prompt). An image keeps only
        its type, any other file needs its `name`."""
        s = self.get(sid)
        ext = DROP_TYPES.get(ctype.split(";")[0].strip().lower())
        if ext is None and not name:
            raise ValueError("a file that is not a png, jpeg, gif or webp image needs its name")
        limit = DROP_MAX if ext else FILE_DROP_MAX
        if not data or len(data) > limit:
            raise ValueError("%s must be 1 byte..%d MiB" % ("image" if ext else "file", limit >> 20))
        # the random part keeps two files of one name apart, and off Piper's own names in this directory
        name = "%s.%s" % (secrets.token_hex(6), ext) if ext else "%s-%s" % (secrets.token_hex(4), drop_name(name))
        common.safe_write(s.box, s.names["drop"] + "/" + name, data)
        return "%s/%s/%s" % (self.box_in(s), s.names["drop"], name)

    # ------------------------------------------------------------ actions
    def _submit_prompt(self, s: Session, text: str, run: str) -> None:
        """Only a confirmed submission may mark the associated work as handled."""
        if not self.type_text(s, text, expected_run=run):
            raise ValueError("Submission unconfirmed. Check the terminal before sending again.")

    def type_text(self, s: Session, text: str, *, idle_only: bool = False, _quiet_control: bool = False,
                  expected_run=None, expected_hold: str = "", _answer_ids: list[str] | None = None) -> bool:
        """Paste `text` and press Enter; False when the human typed meanwhile (left in the prompt, not submitted)."""
        expected_run = expected_run or s.request_run
        with s.turn_action_lock:
            self._check_request()
            if s.request_run != expected_run:
                raise ValueError("The target session changed before sending.")
            if extensions.LOCAL_MVP and not self.verified_hole(s):
                raise ValueError("local MVP requires verified Hole")
            return self._type_text(s, text, idle_only=idle_only, _quiet_control=_quiet_control, run=expected_run,
                                   expected_hold=expected_hold, answer_ids=_answer_ids)

    def _type_text(self, s: Session, text: str, *, idle_only: bool, _quiet_control: bool, run: str, expected_hold: str,
                   answer_ids: list[str] | None = None) -> bool:
        if not _quiet_control and hasattr(self, "quiet") and (why := self.quiet.blocked(s.id)):
            raise ValueError(why)
        t0 = time.time()
        if idle_only and self._turn_running(s):
            return False
        paste = "\x1b[200~" + text.replace("\x1b", "") + "\x1b[201~"
        fingerprint = hashlib.sha256(paste.encode()).hexdigest()
        generation = quietwindow.Coordinator.generation(s)
        before = self._last_key(s)
        if s.request_run != run or s.cancel or s.state == "stopping":
            raise ValueError("The target session changed before sending.")
        if not before:
            raise ValueError("Cannot verify terminal input. Check the terminal and its host version before sending.")
        # ptyhost outlives piperd's updates, for weeks: one from before v10 has no receipts and no input version. There the
        # human's last key is what is known, as before - refusing would leave every session without its task and its messages.
        versioned = "input_epoch" in before and "input_version" in before
        # A Lead confirmation covers only this paste. Compare the same snapshot
        # the PTY will check at write time, without clearing other pending work.
        if expected_hold and (s.pending_input or s.task_held or self.input_hold(s, keys=before) != expected_hold):
            raise ValueError("Waiting input changed. Check the terminal and confirm again.")

        def deliver(data, keys):
            self._check_request()
            bound = {k: keys[k] for k in ("input_epoch", "input_version")} if versioned else {}
            if s.request_run != run or s.cancel or s.state == "stopping":
                raise ValueError("the session ended while sending terminal input")
            answer = self.pty.call("input", id=s.id, data=b64(data), auto=True, **bound)
            if answer.get("uncertain") or versioned and answer.get("ok") and not answer.get("written"):
                raise PtyHostError("terminal input delivery uncertain")
            return answer

        pending = s.pending_input
        if pending and (pending.get("generation") != generation or max(s.submit_at, s.clear_at) > pending.get("at", 0)):
            if pending.get("answer_ids") and pending.get("generation") == generation and self._answer_submitted(s, pending["at"]):
                return False   # the Tracks poll still has to record this confirmed submit
            s.pending_input = pending = {}
            s.save_activity()
        if pending:
            # A refused Enter leaves our paste in the prompt. Retry only that
            # Enter, for the same text and unchanged input boundaries.
            if (pending.get("fingerprint") != fingerprint or not pending.get("retry")
                    or pending.get("keys") is None or before != pending["keys"]):
                if pending.get("retry"):
                    pending["retry"] = False
                    s.save_activity()
                return False
        else:
            # The first preflight may predate a keypress. Check the *same*
            # version the PTY will compare atomically to the paste.
            if not expected_hold and before["key_at"] > max(s.submit_at, s.clear_at):
                self.auto_type_ok(s)
                return False
            # A lost paste reply is just as ambiguous as a lost Enter. Keep
            # only a fingerprint, never replay the text into an unknown prompt.
            s.pending_input = {"fingerprint": fingerprint, "generation": generation, "keys": before,
                               "at": t0, "retry": False}
            if answer_ids:
                s.pending_input["answer_ids"] = answer_ids
            s.save_activity()
            r = deliver(paste.encode(), before)
            if not r.get("ok"):
                s.pending_input = {}
                s.save_activity()
                raise ValueError("the terminal refused the input: %s" % r.get("error"))
        time.sleep(0.3)
        if idle_only and self._turn_running(s):
            return False
        k = self._last_key(s)
        if not k or versioned and (k.get("input_epoch") != before["input_epoch"] or
                                   k.get("input_version") != before["input_version"] + (0 if pending else 1)):
            return False
        if k is not None and k["key_at"] > t0:   # the human started typing in these 0.3 s: their keys are in it
            audit({"event": "auto-type-unsent", "session": s.id})   # left in the prompt, not submitted: they decide
            return False
        receipt = {"fingerprint": fingerprint, "generation": generation, "keys": k, "at": t0, "retry": False}
        if s.pending_input.get("answer_ids"):
            receipt.update(answer_ids=s.pending_input["answer_ids"], at=s.pending_input["at"])
        try:
            r = deliver(b"\r", k)
        except (PtyHostError, OSError):
            # No response cannot establish whether Enter was accepted. Never
            # submit it again without the human checking the prompt first.
            s.pending_input = receipt
            s.save_activity()
            raise
        if not r.get("ok"):
            s.pending_input = {**receipt, "retry": True}
            s.save_activity()
            raise ValueError("the terminal refused the submit: %s" % r.get("error"))
        if s.pending_input:
            s.pending_input = {}
            s.save_activity()
        return True

    # ------------------------------------------------------------ the human's half-written prompt (9.12)
    HOLD_TEXT = "you typed in the terminal since the last prompt - automatic text waits (or click Send now)"
    HOLD_SUBMIT_TEXT = "automatic text may remain in the terminal - submit or clear it before clicking Send now"
    GUI_SEND_S = 30.0   # a UserPromptSubmit this soon after "Send" (card, Composer) is that prompt
    SUBMIT_HOOK_MATCH_S = 5.0   # bounded replay correlation for older metadata without input markers

    def _last_key(self, s: Session) -> dict | None:
        """{key_at, enter_at} of ptyhost's InputTracker: when the human last touched the prompt and
        when the last Enter was (the human's or piperd's); None when ptyhost cannot tell (an older
        ptyhost, not a live PTY)."""
        try:
            r = self.pty.call("pending", id=s.id, timeout=3, versioned=True)
        except PtyHostError:
            return None
        if not r.get("ok") or not isinstance(r.get("key_at"), (int, float)) or not isinstance(r.get("enter_at"), (int, float)):
            return None
        previous = r.get("previous_enter_at")
        return {"key_at": float(r["key_at"]), "enter_at": float(r["enter_at"]),
                **({"previous_enter_at": previous} if type(previous) in (int, float) else {}),
                **({"input_epoch": r["input_epoch"], "input_version": r["input_version"]}
                   if r.get("input_epoch") and type(r.get("input_version")) is int else {})}

    def input_pending(self, s: Session) -> bool | None:
        """Did the human type anything after the Enter of the last submitted prompt (UserPromptSubmit,
        /clear) or after "Send now"? Then the prompt may hold their text and piperd must not type
        into it. What an Enter did (submit, a new line after a backslash, an @ pick, a dialog answer)
        is never guessed: any key since then holds - the only possible mistake is a click too many."""
        k = self._last_key(s)
        pending = s.pending_input
        if (pending and pending.get("generation") == quietwindow.Coordinator.generation(s)
                and max(s.submit_at, s.clear_at) <= pending.get("at", 0)
                and (not pending.get("retry") or k is None or k != pending.get("keys"))):
            return True
        if k is None:
            return None
        return k["key_at"] > max(s.submit_at, s.clear_at)

    def auto_type_ok(self, s: Session) -> bool:
        """May piperd type automatic text now? The card shows why not (`hold`, "Send now");
        an older ptyhost cannot tell = yes (as before 9.12)."""
        held = s.task_held or bool(self.input_pending(s))
        hold = (self.HOLD_SUBMIT_TEXT if s.pending_input or s.task_held else self.HOLD_TEXT) if held else ""
        if s.hold != hold:
            s.hold = hold
            self.bump()
        return not held

    def _note_submit(self, s: Session, e: dict) -> bool | None:
        """A UserPromptSubmit or SessionStart(source=clear): what was typed up to the last Enter in
        the terminal went out. The mark is that Enter's time from ptyhost - never the moment piperd
        reads the hook (a draft typed right after the Enter, or before a piperd restart replays the
        file, stays protected). Older events only restore a matching confirmed Enter boundary;
        they never become new activity. Returns whether
        the human sent it: they touched the prompt since the previous mark, or used "Send" on the
        card / in the Composer just before (the timesheet, 9.12 A); None when ptyhost cannot tell."""
        ts = e.get("ts")
        now = time.time()
        if not isinstance(ts, (int, float)) or isinstance(ts, bool) or not math.isfinite(ts):
            return None
        k = self._last_key(s) if s.pid is not None else None
        # The hook clock starts when the agent handles a prompt. Two outstanding
        # Enters (including a dialog or newline) are ambiguous even if both predate
        # that clock. On old hosts without the previous boundary, wait for Send now.
        matches = (k and k["enter_at"] > 0 and 0 <= ts - k["enter_at"] <= self.SUBMIT_HOOK_MATCH_S
                   and 0 <= k.get("previous_enter_at", -1) <= max(s.submit_at, s.clear_at))
        if k and "input_epoch" not in k:   # a ptyhost from before v10 tells only the last Enter: it is the submit, as it was then
            live = abs(now - float(ts)) <= workbench.EVENT_MAX_AGE
            matches = k["enter_at"] > 0 and (live or 0 <= ts - k["enter_at"] <= self.SUBMIT_HOOK_MATCH_S)
        if abs(now - float(ts)) > workbench.EVENT_MAX_AGE:
            if matches and ts <= now:
                s.submit_at = max(s.submit_at, k["enter_at"])
            return None   # a replay never becomes new human activity/snapshots
        gui = now - s.gui_sent_at <= self.GUI_SEND_S
        s.gui_sent_at = 0.0
        if k is None:
            return None
        human = k["key_at"] > max(s.submit_at, s.clear_at) or gui
        if matches and ts <= now:
            s.submit_at = max(s.submit_at, k["enter_at"])
        s.hold_try = 0.0   # re-check the badge on the next poll
        return human

    def input_hold(self, s: Session, *, keys: dict | None = None) -> str:
        """Identity of the waiting operation and the precise terminal state shown to the user."""
        move = s.transfer or {}
        if s.state not in ACTIVE or not (s.hold or s.task_held or move.get("phase") == "waiting_send"):
            return ""
        if keys is None:
            keys = self._last_key(s)
        if not keys:   # an older ptyhost names no process and no version: its times of the last key and Enter identify the state
            return ""
        state = (s.id, s.request_run, s.hold, keys, s.submit_at, s.clear_at, s.pending_input,
                 s.task, s.task_held, s.task_sent, s.handoff_notify, s.revert_note, move.get("id"), move.get("phase"))
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()

    def input_clear(self, sid: str, run: str, hold: str) -> None:
        """\"Send now\" on the card: the human looked at the terminal and lets piperd type now."""
        s = self.get(sid)
        with s.turn_action_lock:
            # A key arriving after the snapshot remains newer than the clearance,
            # even if communication with ptyhost takes a long time.
            seen = time.time()
            current = self.input_hold(s)
            if not run or s.request_run != run or not hold or current != hold:
                raise ValueError("Waiting input changed. Check the terminal and confirm again.")
            with self._execution_guard(s, run):
                previous = s.clear_at, s.hold, s.task_held, s.pending_input
                s.clear_at = seen
                s.hold, s.task_held, s.pending_input = "", False, {}
                try:
                    s.save()
                except Exception:
                    s.clear_at, s.hold, s.task_held, s.pending_input = previous
                    raise
        self.bump()
        audit({"event": "gui-input-clear", "session": s.id})
        if s.handoff_notify:   # the line that waited for this prompt goes now (it types: not in the HTTP thread)
            threading.Thread(target=self._flush_handoff_notes, args=(s,), daemon=True, name="handoff-" + s.id).start()
        if self._task_pending(s) and s.state in ("ready", "attention"):   # the start task that waited, too
            self._deliver_task(s)

    # ------------------------------------------------------------ desktop notifications
    def gui_polled(self) -> None:
        """The GUI read /api/state: it is open (maybe hidden) and notifies by itself."""
        self.gui_polled_at = time.time()

    def _desktop_notify(self, s: Session, now: float | None = None) -> None:
        """A session used from a native terminal waits for the human while no GUI is open: tell
        them on the host. Once per state; `waiting` (a finished turn) only while no terminal is
        attached - whoever types in it sees the turn end, a notice per turn would be noise."""
        now = time.time() if now is None else now
        want = s.state == "attention" or (s.state == "waiting" and not s.tty)
        if not want:
            if s.state != s.desk_state:
                s.desk_state = ""
            return
        if s.desk_state == s.state or not s.tty_used or not DESKTOP_NOTIFY:
            return
        if now - getattr(self, "gui_polled_at", 0.0) < GUI_GONE_S:
            return
        s.desk_state = s.state
        title = "%s · %s" % (s.title or s.id, "needs you" if s.state == "attention" else "waiting for you")
        self._desk_run(title, "piper attach %s" % s.id)

    def _desk_run(self, title: str, body: str) -> None:
        """The host's notification centre (a test seam). Arguments, never a script built from text."""
        if sys.platform == "darwin":
            argv = ["osascript", "-e", "on run argv", "-e",
                    "display notification (item 2 of argv) with title \"Piper\" subtitle (item 1 of argv)",
                    "-e", "end run", title, body]
        elif shutil.which("notify-send"):
            argv = ["notify-send", "Piper: " + title, body]
        else:
            return
        try:
            subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    # ------------------------------------------------------------ Mattermost (9.12 E)
    def presence(self, visible: bool) -> None:
        self.gui_visible_at = time.time() if visible else 0.0

    def mm_status(self) -> dict:
        return self.mm.status()

    def mm_test(self) -> dict:
        return self.mm.test()

    def _prod_to_mm(self, report: dict) -> None:
        fresh = report.get("fresh") or []
        what = {"error": "error", "rate": "error rate increase", "alert": "alert"}
        lines = ["Morning production check, new items: %d" % len(fresh)]
        if mattermost.load_config()["detail"] == "none":   # only the count: titles come from production logs
            self.mm.notify(lines[0] + " (details in the Overview)", defer=True)
            return
        lines += ["- %s · %s: %s (%s×)" % (it.get("project"), what.get(it.get("kind"), it.get("kind")),
                                          it.get("title"), it.get("count")) for it in fresh[:10]]
        if len(fresh) > 10:
            lines.append("- … and %d more in the Overview" % (len(fresh) - 10))
        self.mm.notify("\n".join(lines), defer=True)   # quiet hours: sent when they end, not dropped

    def mm_notify(self, text: str, force: bool = False) -> bool:
        """A one-off Mattermost message for other features (the morning summary, 9.12 C)."""
        return self.mm.notify(text, force)

    def stop(self, sid: str, *, expected_run=None) -> None:
        s = self.get(sid)
        if expected_run and s.request_run != expected_run:
            raise ValueError("The target session changed. Request a new approval.")
        if s.pid is None:
            # under the locks _reserve (Approve / Retry / Add excludes) takes: either it ends this blocked
            # session first, or it sees the start that _reserve began and cancels it - a Stop is never lost
            with s.lock, s.cancel_lock:   # _start sets the pid and reads cancel under the same lock
                if expected_run and s.request_run != expected_run:
                    raise ValueError("The target session changed. Request a new approval.")
                ended = s.state in ("blocked", "error")
                if ended:
                    s.since, s.state = time.time(), "exited"
                starting = s.pid is None and s.state in ("preflight", "preparing", "spawning")
                if starting:
                    s.cancel = True
            if ended:
                self._set(s, None, "", "canceled")
                return
            if starting:   # _start stops at its next step
                self._set(s, "stopping", "", "stops once the current start step finishes", expected_run=expected_run)
                return
            if s.pid is None:
                if s.state == "stopping":   # a second Stop while the start step still runs
                    return
                raise ValueError("session is %s - nothing to stop yet" % s.state)
        if s.rc is not None:   # the child already exited: nothing to signal, never "stopping"
            if s.state in ACTIVE:
                self._set(s, "exited", expected_run=expected_run)
            return
        if s.state not in ACTIVE and not self._pty_alive(s):   # lost with a ptyhost restart: its pid is
            return   # kept, nothing runs (an "error" whose hole still runs is stopped below, nudge included)
        run = expected_run or s.request_run
        epoch = (self._last_key(s) or {}).get("input_epoch")
        if expected_run and not epoch:
            raise ValueError("Cannot verify the target terminal process. Check the session before stopping.")
        s.stop_attached = s.state in ("ready", "working", "waiting", "attention")
        stopping = self._set(s, "stopping", expected_run=run)
        if s.request_run != stopping or s.state != "stopping":
            return
        r = self.pty.call("signal", id=s.id, sig="TERM", **({"input_epoch": epoch} if epoch else {}))
        if s.request_run != stopping or s.state != "stopping":
            return
        if r.get("alive") is False or r.get("ok") is False:
            # exited before piperd heard of it / ptyhost no longer knows it (ok false: unknown session)
            self._set(s, "exited", expected_run=stopping)
            return
        with s.lock:
            if s.request_run == stopping:
                s.stop_first, s.stop_kick = s.stop_first or time.time(), time.time()   # _stop_nudge takes over

    def _stop_nudge(self, s: Session, now: float | None = None) -> None:
        """A stopping session whose hole is still alive (the poll loop, every tick): hole 2.1.0
        drops a SIGTERM that arrives before it attaches to the agent, so repeat it every
        STOP_RETRY s and after STOP_KILL_AFTER s kill it (STOP_KILL_AFTER_ATTACHED when the agent
        ran: hole took the TERM and is tearing the sandbox down) - `hole __watchdog` (its own session)
        tears the sandbox down when hole dies, and hole's GC finishes what an early kill leaves."""
        run = s.request_run
        if s.state != "stopping" or s.pid is None or s.rc is not None:
            return
        now = time.time() if now is None else now
        if not s.stop_kick:   # found stopping after a piperd restart: the clock starts now
            s.stop_first = s.stop_kick = now
            return
        if now - s.stop_kick < STOP_RETRY:
            return
        s.stop_kick = now
        sig = "KILL" if now - s.stop_first >= (STOP_KILL_AFTER_ATTACHED if s.stop_attached else STOP_KILL_AFTER) \
            else "TERM"
        epoch = (self._last_key(s) or {}).get("input_epoch")
        if s.request_run != run or s.state != "stopping" or s.rc is not None:
            return
        r = self.pty.call("signal", id=s.id, sig=sig, **({"input_epoch": epoch} if epoch else {}))
        if s.request_run != run or s.state != "stopping":
            return
        if r.get("alive") is False:
            return   # the exit event (or the reconnect) ends it
        if r.get("ok") is False:   # ptyhost does not know it (any more): no exit event will come
            self._set(s, "exited", "", "lost (ptyhost does not know the session)", expected_run=run)
            return
        audit({"event": "stop-nudge", "session": s.id, "sig": sig, "after": round(now - s.stop_first, 1)})
        detail = ("hole ignores the stop while it is still starting - retrying" if sig == "TERM"
                  else "killed - hole did not stop; its watchdog removes the sandbox")
        if s.detail != detail:
            self._set(s, None, None, detail, expected_run=run)

    def max_sessions(self) -> int:
        """The concurrent-session limit: policy max_sessions (Settings → Sessions, applied at once), else
        PIPER_MAX_SESSIONS."""
        n = self.policy.get("max_sessions")
        return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else MAX_SESSIONS

    def _check_limit(self, s: "Session | None" = None) -> None:
        """max_sessions(): a blocked / ended session is not counted, so its (re)start checks again."""
        if hasattr(self, "quiet") and (why := self.quiet.blocked()):
            raise ValueError(why)
        limit = self.max_sessions()
        with self.lock:
            running = [x for x in self.sessions.values() if takes_slot(x) and x is not s]
        if len(running) >= limit and not self._lines_yield(running, limit):   # Lines: sessions waiting at a gate give way
            raise ValueError("limit of %d concurrent sessions reached (Settings → Sessions)" % limit)

    def _reserve(self, s: "Session", from_states: tuple = ("blocked",), fresh: bool = False, *, runtime: str | None = None) -> None:
        """The limit check and the move into an ACTIVE state as one step: two Approve / Retry at the limit
        at once must not both pass (review 2026-10-07) - nor two of them on the SAME session (a double
        click, two tabs): the second finds it in preflight already and is refused, one start only."""
        with self.lock:
            if s.state not in from_states:
                raise ValueError("session is %s" % s.state)
            self._check_limit(s)
            with s.lock, s.cancel_lock:
                if s.state not in from_states:   # a Stop ended it meanwhile (it takes these two locks)
                    raise ValueError("session is %s" % s.state)
                before = {k: getattr(s, k) for k in ("state", "since", "cancel", "pid", "rc", "interrupted", "runtime")} if runtime is not None else None
                if s.state != "preflight":
                    s.since = time.time()
                # with the state, not after it: a Stop that sees this preflight sets cancel and must keep it
                s.state, s.cancel = "preflight", False
                if fresh:   # retry / resume (the old hole is gone): with the state too - a Stop that saw the old
                    s.pid, s.rc = None, None   # pid with its rc marked the session exited and the start went on
                    s.interrupted = None   # 9.141: restored - no longer in the Interrupted section
                if runtime is not None:
                    # Persist the validated recovery before any start thread can run.
                    # Keep Stop serialized with rollback if this write fails.
                    s.runtime = runtime
                    try:
                        s.save()
                    except OSError:
                        for key, value in before.items():
                            setattr(s, key, value)
                        raise
                retired, s.request_run = s.request_run, secrets.token_hex(16)
                self._hand_over(s)
            self._retire_requests(s, retired)

    def approve(self, sid: str) -> None:
        """Approve the current settings files of a blocked session and retry its start."""
        s = self.get(sid)
        if s.state != "blocked":
            raise ValueError("session is not blocked")
        self._check_limit(s)
        if any(b["kind"] != "settings-changed" for b in s.blocks):
            raise ValueError("only changed settings can be approved here; fix the other findings "
                             "(policy.json / the settings files) and retry")
        with APPROVED_LOCK:   # read-modify-write: a concurrent approve / Add excludes must not lose this one
            approved = read_json(common.APPROVED_FILE, {})
            for path, sha in s.settings.items():
                approved[path] = {"sha": sha, "approved": time.time(), "text": (s.texts.get(path) or "")[:65536]}
            write_json(common.APPROVED_FILE, approved)
        audit({"event": "settings-approved", "session": s.id, "files": sorted(s.settings)})
        self._reserve(s)   # from here on a Stop cancels the start
        self._set(s, None, "", "checking isolation policy")
        threading.Thread(target=self._start, args=(s,), daemon=True).start()

    def fix_excludes(self, sid: str) -> dict:
        """Write the missing excludes of a blocked session into the settings file hole reads
        for each root: the project's own .hole/settings.json, or a library's (created, and
        kept out of commits via .git/info/exclude). Includes cannot exclude anything.
        The trees are sandbox-writable, so every access is symlink-safe (common.safe_*)."""
        s = self.get(sid)
        if s.state != "blocked":
            raise ValueError("session is not blocked")
        self._check_limit(s)
        written, skipped = [], []
        approved, reapproved = read_json(common.APPROVED_FILE, {}), []
        for c in s.coverage:
            unc = sorted({_worktree_glob(guard.real_rel(c["root"], u)) for u in c.get("uncovered") or []})
            if not unc:
                continue
            if c.get("kind") == "include":
                skipped.append("%s (a files.include - remove it or the files from your ~/.hole/settings.json)" % c["root"])
                continue
            root = c["root"]
            try:
                raw, st = common.read_for_update(root, ".hole/settings.json")
                doc = json.loads(raw.decode() or "{}")
            except (OSError, ValueError) as e:
                skipped.append("%s/.hole/settings.json unreadable (%s)" % (root, e))
                continue
            path = os.path.join(root, ".hole", "settings.json")
            was = hashlib.sha256(raw).hexdigest() if st is not None else "absent"
            if s.settings.get(path, "absent") != was:
                raise ValueError("the settings changed since preflight; review them again")
            git_exclude = None
            if c.get("kind") == "library" and common.safe_is_dir(root, ".git/info"):
                git_exclude = common.read_for_update(root, ".git/info/exclude")
            excl = list(((doc.setdefault("files", {})).get("exclude")) or [])
            excl += [u for u in unc if u not in excl]
            doc["files"]["exclude"] = excl
            if not common.safe_is_dir(root, ".hole"):
                os.mkdir(os.path.join(root, ".hole"), 0o755)   # fails on a planted symlink: fine
            out = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode()
            common.write_updated(root, ".hole/settings.json", out, st)
            written.append("%s/.hole/settings.json (+%d)" % (root, len(unc)))
            # F1-3: what Piper itself wrote (approved file + excludes only) needs no second approval;
            # a file that was not approved before stays a settings-changed block (fail-closed), and
            # the sha is of these bytes - any later change by anyone else still blocks
            prev = (approved.get(path) or {}).get("sha")
            if prev == was or (was == "absent" and not prev):
                approved[path] = {"sha": hashlib.sha256(out).hexdigest(), "approved": time.time(),
                                  "text": out.decode("utf-8", "replace")[:65536]}
                reapproved.append(path)
            if git_exclude is not None:
                current, git_st = git_exclude
                if b".hole/" not in current.splitlines():
                    sep = b"\n" if current and not current.endswith(b"\n") else b""
                    common.write_updated(root, ".git/info/exclude", current + sep + b".hole/\n", git_st)
        if reapproved:
            with APPROVED_LOCK:   # merged into the file as it is now: never drops a concurrent approval
                cur = read_json(common.APPROVED_FILE, {})
                cur.update({p: approved[p] for p in reapproved})
                write_json(common.APPROVED_FILE, cur)
        audit({"event": "fix-excludes", "session": s.id, "written": written, "skipped": skipped,
               "approved": reapproved})
        if written:
            self._reserve(s)
            self._set(s, None, "", "checking isolation policy")
            threading.Thread(target=self._start, args=(s,), daemon=True).start()
        return {"written": written, "skipped": skipped}

    def allow_uncovered(self, sid: str) -> dict:
        """The other answer to `uncovered`: the files are meant to be visible (a project that needs
        them), so accept them in their mount root only - policy library_allow[root] (Settings would
        need the same per-root list) - and retry the start. The GUI confirms it first; it weakens
        the isolation for every later session of that root."""
        s = self.get(sid)
        if s.state != "blocked":
            raise ValueError("session is not blocked")
        if any(b.get("kind") == "protected-mounted" for b in s.blocks):
            raise ValueError("a protected mount cannot be allowed; fix the mount and retry")
        self._check_limit(s)
        allowed = []
        for c in s.coverage:
            unc = sorted({_worktree_glob(_glob_escape(guard.real_rel(c["root"], u))) for u in c.get("uncovered") or []})
            if not unc:
                continue
            new = settings.add_root_allow(c["root"], unc,
                                          on_change=lambda stores: self.reload_policy() if "policy" in stores else None)
            if new:
                allowed.append("%s (+%d)" % (c["root"], len(new)))
        audit({"event": "allow-uncovered", "session": s.id, "allowed": allowed})
        if allowed:
            self._reserve(s)
            self._set(s, None, "", "checking isolation policy")
            threading.Thread(target=self._start, args=(s,), daemon=True).start()
        return {"allowed": allowed}

    def _pty_alive(self, s: Session) -> bool:
        """Does ptyhost still run this session's process? (unknown: no)"""
        try:
            return any(x.get("id") == s.id and x.get("alive") for x in self.pty.call("list").get("sessions") or [])
        except Exception:  # noqa: BLE001 - no ptyhost: nothing of it runs
            return False

    def set_start_opt(self, sid: str, what: str, on: bool) -> dict:
        """A stopped session's START_OPTS, from its Isolation panel: they shape the sandbox (hole
        argv, mcp.json, gateway), so they apply at the next start (Continue)."""
        s = self.get(sid)
        if what not in START_OPTS:
            raise ValueError("unknown start option %r (one of %s)" % (what, ", ".join(START_OPTS)))
        if s.kind == "advisor":
            raise ValueError("the Global agent takes no start options")
        if s.kind == "workspace":
            raise ValueError("All projects runs Direct and takes no Hole start options")
        if s.state not in ("blocked", "error", "exited"):
            raise ValueError("stop the session first - it applies at the next start (Continue)")
        if on:
            s.opts[what] = True
        else:
            s.opts.pop(what, None)
        s.save()
        audit({"event": "start-opt", "session": s.id, "what": what, "on": on})
        self.bump()
        return {"opts": dict(s.opts)}

    def retry(self, sid: str, *, runtime: str | None = None) -> dict:
        """{"lost": True}: an ended session's conversation is gone, it starts a new one with its task (D8 - the GUI says so)."""
        s = self.get(sid)
        self._refuse_moved(s)
        if runtime is not None:
            if runtime != "hole" or s.runtime != "direct" or s.state != "blocked" or not self.policy.get("security_strict") or \
                    s.detail != "Strict requires Hole with filtered networking and no Docker start option":
                raise ValueError("runtime recovery is only available for a blocked Strict Direct start")
            if s.opts.get("docker") or s.opts.get("unrestricted"):
                raise ValueError("Strict also requires Docker and Unfiltered network start options to be off")
            try:
                live = self.pty.call("list").get("sessions")
            except (PtyHostError, OSError):
                raise ValueError("cannot verify the previous terminal is stopped; try again when ptyhost responds") from None
            if not isinstance(live, list) or any(x.get("id") == s.id and x.get("alive") for x in live):
                raise ValueError("the previous terminal is still running or unavailable; stop it before changing runtime")
        if s.state not in ("blocked", "error", "exited"):
            raise ValueError("session is %s" % s.state)
        if s.pid is not None and s.rc is None and self._pty_alive(s):
            raise ValueError("the previous hole of this session is still shutting down - retry in a moment")
        if s.fork_pending and not self._fork_unwritten(s):
            s.fork_pending = False   # the child wrote its history after SessionStart
        if s.fork_pending:   # before the reservation: a refusal after it would leave the session in preflight
            digest.validate_conversation(s.codex_home if s.agent == "codex" else s.claude_src,
                                         (s.fork_from or {}).get("conversation"), s.agent)
        prev = s.state
        if runtime is not None:
            self._reserve(s, ("blocked",), fresh=True, runtime=runtime)
        else:
            self._reserve(s, ("blocked", "error", "exited"), fresh=True)
        s.later = 0.0   # 9.157: a start of an ended session brings it back into Running
        # resume only a conversation that was written: an agent that never got a prompt has a session id
        # but no transcript, and `--resume <id>` then ends it at once ("No conversation found")
        if s.fork_pending:
            native = (s.fork_from or {}).get("conversation")
            s.resume = native
        else:
            s.resume = s.claude_session if prev == "exited" and s.claude_session and \
                self._has_transcript(s, s.claude_session) else None
        if s.resume and not s.fork_pending and (s.agent != "codex" and s.claude_mode == "host" and self.claude_dir() == "session" or
                         s.agent == "codex" and s.host_codex and self.codex_dir() != "host"):
            s.resume = None   # _start drops it (the stricter switch to per-session dirs): Continue says it is lost
        if s.kind == "project" and not s.profile:   # a session created before the project profile existed
            s.profile = holehome.PROJECT_PROFILE
        lost = prev == "exited" and bool(s.claude_session) and not s.fork_pending and s.resume is None
        s.rc, s.attest, s.blocks, s.pid = None, None, [], None   # the old pid is gone (cancel: _reserve)
        threading.Thread(target=self._start, args=(s,), daemon=True).start()
        return {"lost": True} if lost else {}

    def _has_transcript(self, s: Session, conv: str) -> bool:
        base = {"none": os.path.join(s.codex_home, "sessions") if s.codex_dir else "",
                "host": os.path.join(common.REAL_HOME, ".claude", "projects")}.get(
            s.claude_mode, os.path.join(s.cfg, "projects"))
        if not base or not os.path.isdir(base) or not re.match(r"^[0-9a-zA-Z-]{8,64}$", conv):
            return False
        for root, _dirs, files in os.walk(base):
            for name in files:   # Claude: <id>.jsonl, Codex: rollout-<time>-<id>.jsonl (.jsonl.zst once Codex compressed it)
                if name == conv + ".jsonl" or name.endswith("-" + conv + ".jsonl") or name.endswith("-" + conv + ".jsonl.zst"):
                    try:
                        if conv.encode() in digest.head_bytes(os.path.realpath(root), name, 65536):
                            return True
                    except digest.CompressedError:
                        return True   # Piper cannot decode it (no decoder), Codex that compressed it can
                    except (OSError, ValueError):
                        pass
        return False

    def forget(self, sid: str) -> None:
        s = self.get(sid)
        if s.state in ACTIVE:
            raise ValueError("stop the session first")
        try:
            r = self.pty.call("forget", id=s.id)
        except PtyHostError:
            r = {"ok": True}
        if not r.get("ok") and r.get("error") == "still running":
            raise ValueError("the sandbox is still running - stop the session first")
        s.hidden = True
        s.interrupted = None   # 9.141: Remove ends the offer too
        s.later = 0.0   # 9.157
        self._drop_turn_snapshots(s)
        self._drop_terminal_log(s)
        s.save()
        self.bump()

    # ------------------------------------------------------------ confirmations
    def approval_grants(self, s: Session, *, grants: list | None = None) -> list[dict]:
        """Active project grants, exposed beside this session's existing unlock controls."""
        now = time.time()
        with self.lock:
            if grants is None:
                grants = read_json(APPROVAL_GRANTS_FILE, [])
            return [dict(g) for g in grants if isinstance(g, dict) and s.project in (g.get("project"), g.get("source_project"))
                    and g.get("expires_at", 0) > now]

    def revoke_approval(self, sid: str, scope: str) -> None:
        s = self.get(sid)
        with self.lock:
            grants = read_json(APPROVAL_GRANTS_FILE, [])
            write_json(APPROVAL_GRANTS_FILE, [g for g in grants if g.get("scope") != scope or
                                             s.project not in (g.get("project"), g.get("source_project"))])
            if scope in s.approvals:
                s.approvals.remove(scope)
                try:
                    s.save()
                except Exception:
                    s.approvals.append(scope)
                    s.approvals.sort()
                    raise
        audit({"event": "approval-revoked", "session": sid, "scope": scope})
        self.bump()

    def _push_evidence_forge(self, s, remote, branch, budget, *, root=None):
        """Only the actual remote's scoped forge; never substitute another configured project."""
        root = root or self._session_top(s)
        url = gitops._git(root, "remote", "get-url", "--push", remote, timeout=budget.left()).strip()
        p = {"path": root, "key": s.project}
        glp, allowed = self._gl_pick(p)
        # The existing origin parsers are trusted; a non-origin remote must match it exactly.
        origin = gitops._git(root, "remote", "get-url", "origin", timeout=budget.left(), ok=(0, 2)).strip()
        if url != origin:
            return {}
        if glp and glp == self.origin_gl(root) and gitlab.token():
            gl = gitlab.GitLab(self.gitlab_host(), gitlab.token(), opener=self.gitlab_opener)
            opener = gl.opener
            gl.opener = lambda req, timeout: opener(req, timeout=min(timeout, budget.left()))
            return gitlab.push_evidence(gl, glp, branch, allowed, budget)
        gh, entry, allowed = self._gh_pick(p)
        if gh and entry and entry.lower() == (self.origin_gh(root) or "").lower():
            opener = gh.opener
            gh.opener = lambda req, timeout: opener(req, timeout=min(timeout, budget.left()))
            return github.push_evidence(gh, github.split(entry)[1], branch, allowed, budget)
        return {}

    def _card_evidence(self, kind, s, payload, summary):
        if kind == "git_push":
            root = payload.get("_push_top") or self._session_top(s)
            if payload.get("args"):
                # Raw pushes can have many sources. Never attach a HEAD scan to
                # another ref, or infer a destination for an ambiguous refspec.
                approved = payload.get("_push_inputs") or {}
                remote, specs, skip = approved.get("specs", ("", [], True))
                if skip or len(specs) != 1 or remote not in gitops._git(root, "remote").splitlines():
                    return evidence.unavailable("review the push arguments and source versions in Details")
                src, separator, dst = specs[0].lstrip("+").partition(":")
                source = approved["target"]["head"] if src in ("HEAD", "@") else approved["sources"].get(src)
                if not separator:
                    dst = approved["target"]["ref"] if src in ("HEAD", "@") else src
                    if not dst.startswith("refs/") and "refs/heads/" + dst not in approved["refs"]:
                        return evidence.unavailable("cannot verify the destination of this source")
                branch = dst.removeprefix("refs/heads/")
                if (not source or not branch or branch in ("HEAD", "@") or branch.startswith("refs/")
                        or "*" in branch or not gitops._git(root, "check-ref-format", "--branch", branch).strip()):
                    return evidence.unavailable("cannot verify this push refspec")
                prefix = "refs/remotes/%s/" % remote
                tracking = {ref: oid for ref, (oid, _) in approved["refs"].items() if ref.startswith(prefix)}
                plan = dict(branch=branch, remote=remote, new=prefix + branch not in tracking, tracking=tracking)
                facts = evidence.git_push(root, plan=plan, source=source)
                facts["rows"].insert(0, {"text": "%s @ %s" % (src, source)})
                return facts
            plan = {"branch": payload["branch"], "remote": payload["remote"], "new": payload["push_new"]} \
                if payload.get("branch") and payload.get("remote") and isinstance(payload.get("push_new"), bool) else None
            if plan and "_push_tracking" in payload:
                plan["tracking"] = payload["_push_tracking"]
            return evidence.git_push(root, lambda r, b, budget: self._push_evidence_forge(s, r, b, budget, root=root),
                                     plan=plan, source=payload.get("_push_source") or "HEAD")
        if kind in ("edit_file", "write_file", "write_exec"):
            p = projects.find(payload.get("project", ""), PROJECT_PATH)
            if not p or not p.get("exists"):
                return evidence.unavailable("project unavailable")
            try:
                branch = gitops._git(p["path"], "branch", "--show-current", timeout=1).strip() or "detached HEAD"
            except gitops.GitError:
                branch = "Could not check: branch unavailable"
            count = len(self._same_tree(p["path"]))
            diff = summary[summary.index("--- "):] if "--- " in summary else "Could not check: diff unavailable"
            return evidence.box(rows=[{"text": "Project %s · branch %s · %d sessions use it" %
                                     (p["key"], branch, count)}], diff=diff, inline_diff=True)
        return evidence.unavailable("no collector for this action", "What it sends" if kind.startswith("http_") else "What it reads"
                                    if kind.startswith("db_read_") else "What it changes")

    @staticmethod
    def approval_scope(kind: str, payload: dict) -> str:
        """Keep card grants separate by action, dev/test/prod and a payload's danger flag.

        Classes come from the host's HTTP/DB classifiers, never from the GUI's decision.
        An unrecognised environment class is production, as in the HTTP classifier.
        """
        cls = payload.get("cls", kind.rsplit("_", 1)[-1] if kind.rsplit("_", 1)[-1] in ("dev", "test", "prod") else "")
        if cls not in ("", "dev", "test", "prod"):
            cls = "prod"
        return json.dumps([kind, cls, payload.get("danger") is True or payload.get("weakens") is True], separators=(",", ":"))

    def auto_ok(self, kind: str, payload=None) -> bool:
        """Approved without a card? With the security tree (policy `ask`, 9.46): every kind not switched
        on there, except security.REQUIRED_ASK. Before it: auto_approve minus ALWAYS_ASK. A red card (payload danger: a hidden file into
        git, N7) is the human's every time while hidden_files is on."""
        if isinstance(payload, dict) and payload.get("_force_approval") is True:
            return False
        if kind in security.REQUIRED_ASK or kind in ('http_runtime_file', 'http_runtime_code', 'http_env_set', 'properties_set', 'http_cert_passphrase', 'http_auth_signin'):
            return False
        if isinstance(payload, dict) and payload.get("danger") is True and self.policy.get("danger_cards") is not False:
            return False
        if isinstance(self.policy.get("ask"), list):
            return kind not in self.policy["ask"]
        return kind in (self.policy.get("auto_approve") or []) and kind not in ALWAYS_ASK

    def unlocked(self, s: Session, what: str) -> bool:
        """An UNLOCKS switch of this session - always open while the security tree's `unlocks` is off."""
        return bool((getattr(s, "unlock", None) or {}).get(what)) or self.policy.get("unlocks_required") is False

    def _gitlab_via_piper(self) -> bool:
        """K5: the GitLab host only through piperd (security tree gitlab_via_piper; on before the tree)."""
        return self.policy.get("gitlab_via_piper") is not False

    def _request_run(self, s):
        worker = getattr(getattr(self, "_db_req", None), "request_run", None)
        return worker[1] if worker and worker[0] is s else getattr(s, "request_run", None)

    def _run_current(self, s, run):
        if isinstance(run, tuple) and run[0] == "transfer":
            # A user-initiated move intentionally outlives its source process.
            move = s.transfer if s and self.sessions.get(s.id) is s else None
            return bool(move and move.get("id") == run[1] and move.get("pushing") and
                        move.get("status") == "running" and "stopped" in move["at"] and "committed" in move["at"])
        if run is None:   # GUI and provider proxies have their own cancellation paths
            return True
        if s is None or s.request_run != run or s.cancel or self.sessions.get(s.id) is not s:
            return False
        if s.id.startswith("provider-"):
            return getattr(s, "_provider_active", False)
        return s.rc is None and s.state in ACTIVE and s.state != "stopping"

    def _check_request(self):
        """Recheck the originating mailbox worker after waits and immediately before dispatch."""
        worker = getattr(getattr(self, "_db_req", None), "request_run", None)
        origin = getattr(getattr(self, "_db_req", None), "provider_origin", None)
        if origin:
            import providers
            providers.check_origin(*origin)
        if worker and not self._run_current(*worker):
            raise ValueError("The requesting session ended; request cancelled.")

    def _wait_decision(self, item, deadline):
        """A remote caller may disappear while its local card is displayed."""
        ev = item["_ev"]
        if not getattr(getattr(self, "_db_req", None), "provider_origin", None):
            return ev.wait(max(0, deadline - time.monotonic()))
        while time.monotonic() < deadline:
            answered = ev.wait(min(3, max(0, deadline - time.monotonic())))
            try:
                self._check_request()
            except ValueError as exc:
                with self.lock:
                    item.update(_ok=False, _cancelled=str(exc))
                    ev.set()
                return False
            if answered:
                return True
        return False

    def _retire_requests(self, s, run):
        """Never hold Session.lock while acquiring Manager.lock. New runs keep their own cards."""
        with self.lock:
            for pid, item in list(self.pending.items()):
                if item["session"] == s.id and item.get("_run") == run:
                    item["_ok"] = False
                    item["_cancelled"] = "session stopped or ended"
                    item["_ev"].set()
                    self.pending.pop(pid)
            for pid, item in list(getattr(self, "_late_cards", {}).items()):
                if item["session"] == s.id and item.get("_run") == run:
                    del self._late_cards[pid]
            for key, grant in list(getattr(self, "_late_grants", {}).items()):
                if grant[1] == s.id:
                    del self._late_grants[key]

    def _request_guard(self):
        """For short publications, serialize the final liveness check and the effect with Stop."""
        worker = getattr(getattr(self, "_db_req", None), "request_run", None)
        return self._execution_guard(*worker) if worker else nullcontext()

    @contextmanager
    def _execution_guard(self, s, run):
        """Linearize a short, irreversible effect with Stop, natural exit and restart."""
        with s.lock:
            if not self._run_current(s, run):
                raise ValueError("The requesting session ended; request cancelled.")
            yield

    def _late_sweep(self) -> None:
        """Under self.lock: late cards and grants past their time, and cards of a session that no longer runs."""
        self.__dict__.setdefault("_late_cards", {})    # a Manager built without __init__ (tests, extensions)
        self.__dict__.setdefault("_late_grants", {})
        now = time.time()
        for pid, item in list(self._late_cards.items()):
            owner = self.sessions.get(item["session"])
            if item["_late_until"] <= now or owner is None or owner.state not in ACTIVE or not self._run_current(owner, item.get("_run")):
                del self._late_cards[pid]
        for key, (until, sid) in list(self._late_grants.items()):
            owner = self.sessions.get(sid)
            if until <= now or owner is None or owner.state not in ACTIVE:
                del self._late_grants[key]

    @staticmethod
    def _late_key(kind: str, session: Session, summary: str, payload: dict) -> str:
        """What the human saw and allowed: the session, the kind, the card's text and the caller's payload
        (without evidence, which is gathered for the card, and private keys)."""
        shown = {k: v for k, v in payload.items() if not k.startswith("_") and k != "evidence"}
        forced = payload.get("_force_approval") is True   # a card that takes no broad grant is its own thing
        return hashlib.sha256(json.dumps([session.id, getattr(session, "request_run", None), kind, summary, shown, forced,
                                         payload.get("_target_version")], sort_keys=True, default=repr)
                              .encode()).hexdigest()

    def _forge_card(self, kind: str, s: Session, summary: str, payload: dict, tool: str, timeout: float) -> None:
        """The card of a GitLab / GitHub tool. A comment (new or edited) is sent exactly as the card shows it, so
        an unanswered one stays answerable (LATE_FORGE); a merge, a job, an upload or a change of an issue or a
        merge request depends on what is there by then and never is."""
        res: dict = {}
        if self.ask(kind, s, summary, payload, timeout=timeout, result=res, late=kind in LATE_FORGE):
            return
        if res.get("answered") is False:   # nobody was there - not the user's "no"
            raise ValueError("nobody answered the approval card for %s within %d minutes - nothing was sent. %s" % (
                tool, max(1, round(timeout / 60)), res.get("late_hint") or "Ask the user to watch the Piper GUI and call it again"))
        raise ValueError("the user declined %s" % tool)

    def ask(self, kind: str, session: Session, summary: str, payload: dict, timeout: float = 840,
            always: str = "", result: dict | None = None, late: bool = False, *, transfer_id=None) -> bool:
        """A card in the GUI; True when the human allowed it. `always`: the label of a third button
        ("Allow always") - the caller reads result["always"] to keep the decision. `late`: a card nobody
        answered in time stays answerable (result["late"]) and its Allow covers the next identical call once."""
        run = ("transfer", transfer_id) if transfer_id else self._request_run(session)
        if not self._run_current(session, run):
            return False
        if session.id.startswith("provider-") and getattr(session, "_provider_active", True) is False:
            return False
        if kind == "db_read_prod" or (kind == "db_unmask" and payload.get("cls") == "prod"):
            # A production read or disclosure must be approved while this call is waiting.
            payload = dict(payload, _force_approval=True)
            always, late = "", False
        late = late and kind not in LATE_NEVER and not session.id.startswith("provider-")
        # A slow preview can add rows to the open card after its key is
        # frozen. No later invocation may inherit an unversioned sample.
        if kind.startswith("db_write_") and payload.get("_preview_pending") and not payload.get("_target_version"):
            late = False
        late_key = self._late_key(kind, session, summary, payload) if late else ""
        if result is not None:
            result["late"] = False
        scoped = bool(self.policy.get("security_scoped"))
        strict = bool(self.policy.get("security_strict"))
        if scoped:
            # A scoped profile never consumes legacy broad grants. Connection/content caches live
            # in the DB/HTTP callers and are keyed by their precise host-classified resources.
            always = always if not strict and kind in ("http_dev", "http_test") and not payload.get("_force_approval") else \
                always if kind == "host_run" else ""   # host_run's second button keeps the output from the agent, never a grant
        scope = self.approval_scope(kind, payload)
        payload = dict(payload)
        reason = payload.pop("_approval_reason", None)
        if reason is None and kind.startswith("git_"):
            if payload.get("danger") is True and self.policy.get("danger_cards") is not False:
                reason = git_safety_why(hidden=True)
        job = payload.pop("_evidence_job", None)
        payload.pop("_preview_pending", None)
        push_context = {key: payload.pop(key) for key in ("_push_top", "_push_inputs", "_push_source", "_push_tracking")
                        if key in payload}
        if kind == "git_push":
            review = {**payload, **push_context}
            job = job or evidence.Job(lambda: self._card_evidence(kind, session, review, summary))
            payload["evidence"] = job.initial()
            push = payload["evidence"].get("push") or {}
            payload["push_verified"] = push.get("verified") is True
            if push.get("verified"):
                payload.update(branch=push["branch"], remote=push["remote"], push_new=push["new"])
        project = payload.get("project") or session.project
        # A forced card (privileged/strict runs) and a scoped profile take no broad grant: no hour grant either.
        # A session grant for one commit must never authorize the next set of
        # files or branch. Explicit automatic policy is still evaluated below.
        exact = kind in ("git_commit", "edit_file", "write_file", "write_exec", "send_to_session", "stop_session") or (
            kind in ("git_run", "git_run_project") and gitops._sub(payload.get("args") or [])[0] == "commit")
        match = None if scoped or exact or payload.get("_force_approval") else evidence.matching_scope(kind, project, payload)
        with self.lock:
            timed = next((g for g in read_json(APPROVAL_GRANTS_FILE, []) if match and g.get("scope") == match["scope"]
                          and g.get("expires_at", 0) > time.time()), None)
        with self.lock:
            session_ok = not scoped and not exact and scope in session.approvals and not payload.get("_force_approval")
        # Blind configuration writes are explicitly one-card-per-write, independent of Security switches.
        if kind not in ("http_env_set", "properties_set", "http_runtime_file", "http_runtime_code") and (session_ok or timed or self.auto_ok(kind, payload)):
            audit({"event": "confirm", "kind": kind, "session": session.id, "approved": True, "auto": True,
                   **({"session_approval": scope} if session_ok else {}),
                   **({"timed_approval": timed["scope"]} if timed else {})})
            if result is not None:
                result.update(always=False, session_always=False, session_approved=bool(session_ok or timed),
                              globally_approved=not (session_ok or timed), answered=True)
            try:
                if self.policy.get("feed_auto_actions"):
                    self.feed_auto(session, kind, summary)
            except Exception as e:  # noqa: BLE001 - the feed is a view, never a reason to refuse the action
                print("piperd: feed_auto: %s" % e, flush=True)
            return True
        if late:
            with self.lock:
                self._late_sweep()
                granted = self._late_grants.pop(late_key, None) is not None
                for old, card in list(self._late_cards.items()):   # this call replaces its own unanswered card
                    if card["_late_key"] == late_key:
                        del self._late_cards[old]
            if granted:   # the human allowed exactly this on the card the previous call stopped waiting for
                audit({"event": "confirm", "kind": kind, "session": session.id, "approved": True, "auto": True,
                       "late_approval": True})
                if result is not None:
                    result.update(always=False, session_always=False, session_approved=False,
                                  globally_approved=False, answered=True)
                self.bump()
                return True
        pid = secrets.token_hex(16)
        ev = threading.Event()
        if job is None and "evidence" not in payload:
            job = evidence.Job(lambda: self._card_evidence(kind, session, payload, summary))
        if job:
            payload["evidence"] = job.initial()
        payload = evidence.clean_approval(kind, payload)
        summary = evidence.clean(summary)
        # Queue takes the first non-warning line. Include the verified fingerprint
        # there too, so different inputs at the same path remain distinguishable.
        if kind in ("http_runtime_file", "http_runtime_code"):
            source = payload if kind == "http_runtime_file" else payload.get("entry") or {}
            digest = source.get("sha256")
            if isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest):
                summary = "SHA-256 " + digest + "\n" + summary
        item = {"id": pid, "kind": kind, "session": session.id, "title": session.title,
                "summary": summary, "payload": payload, "created": time.time(),
                "_ev": ev, "_ok": False}
        cls = json.loads(scope)[1]
        if not scoped and not exact and not payload.get("_force_approval") and kind not in ("http_env_set", "properties_set", "http_runtime_file", "http_runtime_code"):
            item["session_always"] = "Allow for this session%s" % (" on " + cls.upper() if cls else "")
        item["_scope"] = scope
        if match:
            item["similar"] = match["description"]
            item["_match"] = dict(match, project=project, source_project=session.project)
            with self.lock:
                suggest = evidence.suggestion(read_json(APPROVAL_HISTORY_FILE, []), match["scope"], description=match["description"])
            if suggest:
                item["suggestion"] = suggest
        if always:
            item["always"] = always
        if kind in ALLOW_LABEL:   # an Allow that is itself the session grant (the caller keeps it): its words
            item["allow_label"] = ALLOW_LABEL[kind]
        why = reason if reason is not None else ask_why(kind)
        if why:   # F17: the card's "Asks because Security › Git › Push"
            item["why"] = why
        with self.lock:
            if not self._run_current(session, run):
                return False
            item["_run"] = run
            item["_deadline"] = time.monotonic() + timeout
            self.pending[pid] = item
        self.bump()
        if job and payload["evidence"].get("state") == "checking":
            def update_evidence():
                finished = job.done.wait(8)
                value = job.value if finished else evidence.unavailable("timed out", job.title)
                with self.lock:
                    if self.pending.get(pid) is not item or ev.is_set():
                        return
                    item["payload"] = dict(item["payload"], evidence=value)
                self.bump()
            threading.Thread(target=update_evidence, daemon=True, name="piper-evidence-update").start()
        self._wait_decision(item, item["_deadline"])
        with self.lock:   # decide() answers under the same lock: after this pop no answer changes the card
            self.pending.pop(pid, None)
            if not self._run_current(session, run):
                item.update(_ok=False, _cancelled="session stopped or ended")
                ev.set()
            answered = ev.is_set() and not item.get("_cancelled")
            stays = late and not ev.is_set() and session.state in ACTIVE
            if stays:   # nobody was there: the card waits for them, the call does not
                self._late_cards[pid] = {
                    **{k: v for k, v in item.items() if not k.startswith("_")
                       and k not in ("always", "session_always", "similar", "suggestion")},
                    "_run": run, "late": True, "why": dict(LATE_WHY), "_late_key": late_key, "_late_until": time.time() + LATE_CARD_S}
            elif not answered or kind in ("http_runtime_file", "http_runtime_code") and not item["_ok"]:
                # Runtime inputs pause a live run: never claim earlier requests were not sent.
                now = time.time()
                self.pending_gone = [g for g in getattr(self, "pending_gone", []) if now - g["at"] < GONE_S][-20:] + [
                    {"id": pid, "kind": kind, "session": session.id, "title": session.title, "at": now,
                     **({"note": ("cancelled" if item.get("_cancelled") else "timed out" if not answered else "declined") +
                         " · earlier requests of this run may have run"} if kind in ("http_runtime_file", "http_runtime_code")
                        else {"note": item["_cancelled"]} if item.get("_cancelled") else {})}]
        self.bump()
        # answered=False: the card timed out - nobody was there (the timesheet must not count it as attention)
        audit({"event": "confirm", "kind": kind, "session": session.id, "approved": item["_ok"], "answered": answered,
               "evidence": {k: v for k, v in item["payload"]["evidence"].items() if k != "diff"},
               "decided_at": time.time(),
               **({"matching_scope": match["scope"]} if match else {}),
               **({"timed_approval": item["_match"]["scope"]} if item.get("_similar_hour") else {}),
               **({"suggestion_history_unavailable": True} if item.get("_history_unavailable") else {}),
               **({"cancelled": item["_cancelled"]} if item.get("_cancelled") else {}),
               **({"always": True} if item.get("_always") else {}),
               **({"session_approval": scope} if item.get("_session_always") else {})})
        if result is not None:
            result["always"] = bool(item.get("_always"))
            result["session_always"] = bool(item.get("_session_always"))
            result["answered"] = answered   # False: the card timed out (not a "no")
            result["late"] = stays          # True: it is still in the queue for a late Allow
            if stays:
                result["late_hint"] = LATE_HINT
        if item.get("_cancelled") and getattr(getattr(self, "_db_req", None), "provider_origin", None):
            raise ValueError(item["_cancelled"])
        return item["_ok"] and self._run_current(session, run)

    def ask_gui(self, kind: str, project: str, summary: str, payload: dict, timeout: float) -> bool:
        """Mandatory one-shot card for the user's own run; never impersonates a session."""
        if kind != 'http_runtime_code':
            raise ValueError('unsupported sessionless approval')
        pid, ev = secrets.token_hex(4), threading.Event()
        title = project + ' · your run'
        item = dict(id=pid, kind=kind, session='', title=title, summary=common.show_bidi(summary),
                    payload=common.show_bidi(payload), created=time.time(), _ev=ev, _ok=False)
        with self.lock:
            item["_deadline"] = time.monotonic() + timeout
            self.pending[pid] = item
        self.bump()
        ev.wait(max(0, item["_deadline"] - time.monotonic()))
        with self.lock:
            self.pending.pop(pid, None)
            answered = ev.is_set() and not item.get('_cancelled')
            if not answered or not item['_ok']:
                now = time.time()
                self.pending_gone = [g for g in getattr(self, 'pending_gone', []) if now - g['at'] < GONE_S][-20:] + [
                    dict(id=pid, kind=kind, session='', title=title, at=now,
                         note=('cancelled' if item.get('_cancelled') else 'timed out' if not answered else 'declined') +
                              ' · earlier requests of this run may have run')]
        self.bump()
        audit(dict(event='confirm', kind=kind, session='', project=project, approved=item['_ok'], answered=answered))
        return item['_ok']

    def ask_http_signin(self, session, project, summary, payload, flow):
        """Only a completed host flow answers this mandatory one-run sign-in card."""
        if session and session.id.startswith('provider-') and getattr(session, '_provider_active', True) is False:
            raise ValueError('authentication session is no longer active')
        pid, ev = secrets.token_hex(16), threading.Event()
        sid, title = (session.id, session.title) if session else ('', project + ' · your run')
        item = dict(id=pid, kind='http_auth_signin', session=sid, title=title, summary=common.show_bidi(summary),
                    payload=common.show_bidi(payload), created=time.time(), _ev=ev, _ok=False, _auth_open=flow.open,
                    _auth_closed=flow.browser_closed.set)
        with self.lock:
            item["_run"] = self._request_run(session)
            if not self._run_current(session, item["_run"]):
                raise ValueError("The requesting session ended; authentication cancelled.")
            self.pending[pid] = item
        self.bump()
        success, note = False, 'sign-in failed · earlier requests may have run; protected request was not sent'
        try:
            result = flow.wait(ev)
            self._check_request()
            with self.lock:
                if ev.is_set():
                    raise ValueError('authentication cancelled; protected request was not sent')
                item['_ok'] = success = True
                ev.set()
            return result
        except ValueError as error:
            message = str(error)
            note = ('sign-in cancelled' if ev.is_set() else 'sign-in not finished by the deadline' if 'deadline' in message else
                    message if isinstance(error, httpclient.httpauth.OAuthError) else 'sign-in failed') + ' · earlier requests may have run; protected request was not sent'
            raise
        finally:
            flow.close()
            with self.lock:
                self.pending.pop(pid, None)
                item.pop('_auth_open', None)
                item.pop('_auth_closed', None)
                if not success:
                    now = time.time()
                    self.pending_gone = [g for g in getattr(self, 'pending_gone', []) if now - g['at'] < GONE_S][-20:] + [
                        dict(id=pid, kind='http_auth_signin', session=sid, title=title, at=now, note=note)]
            audit(dict(event='confirm', kind='http_auth_signin', session=sid, approved=success))
            self.bump()

    def http_auth_open(self, pid):
        """GUI-only route opens the fixed provider URL, without approving the run."""
        with self.lock:
            item = self.pending.get(pid)
            if item is None or item.get('kind') != 'http_auth_signin' or item['_ev'].is_set():
                raise KeyError(pid)
            url = item['_auth_open']()
            item['payload']['state'] = 'waiting'
        self.bump()
        return dict(url=url)

    def http_auth_browser_closed(self, pid):
        """A GUI-owned popup closed; no token, URL or credential comes from it."""
        with self.lock:
            item = self.pending.get(pid)
            if (item is None or item.get('kind') != 'http_auth_signin' or item['_ev'].is_set() or
                    item['payload'].get('state') != 'waiting'):
                raise KeyError(pid)
            item['_auth_closed']()
        return dict(ok=True)

    def ask_http_secret(self, session, project: str, summary: str, payload: dict, timeout: float) -> str | None:
        """One-shot credential entry; the value never enters Pending, state or audit.

        Only the GUI decision endpoint supplies it to this local waiting stack.
        Session/global grants cannot supply a passphrase or suppress this prompt.
        """
        if session and session.id.startswith('provider-') and getattr(session, '_provider_active', True) is False:
            return None
        pid, ev, value = secrets.token_hex(16), threading.Event(), []
        def accept(secret):
            if not isinstance(secret, str) or not secret or '\0' in secret or len(secret.encode('utf-8')) > 8192:
                raise ValueError('enter a certificate passphrase (at most 8 KiB)')
            value.append(secret)
        title = session.title if session else project + ' · your run'
        sid = session.id if session else ''
        item = dict(id=pid, kind='http_cert_passphrase', session=sid, title=title, summary=common.show_bidi(summary),
                    payload=common.show_bidi(payload), created=time.time(), _ev=ev, _ok=False, _secret_sink=accept)
        with self.lock:
            item["_run"] = self._request_run(session)
            if not self._run_current(session, item["_run"]):
                return None
            item["_deadline"] = time.monotonic() + timeout
            self.pending[pid] = item
        self.bump()
        try:
            self._wait_decision(item, item["_deadline"])
            with self.lock:
                self.pending.pop(pid, None)
                answered = ev.is_set() and not item.get('_cancelled')
                accepted = answered and item['_ok'] and bool(value)
                if not accepted:
                    now = time.time()
                    self.pending_gone = [g for g in getattr(self, 'pending_gone', []) if now - g['at'] < GONE_S][-20:] + [
                        dict(id=pid, kind='http_cert_passphrase', session=sid, title=title, at=now,
                             note=('cancelled' if item.get('_cancelled') else 'timed out' if not answered else 'declined') +
                                  ' · certificate passphrase not given; no requests of this run were sent')]
            audit(dict(event='confirm', kind='http_cert_passphrase', session=sid, approved=bool(accepted), answered=bool(answered)))
            return value[0] if accepted else None
        finally:
            value.clear()
            item.pop('_secret_sink', None)
            self.bump()

    def decide(self, pid: str, ok: bool, always: bool = False, session_always: bool = False, secret: str | None = None,
               similar_hour: bool = False) -> None:
        """Answer once; persist a session grant before waking the action's waiting thread.

        `always` keeps the caller's existing content/project grant. `session_always` is
        independent: it covers only this session, action kind and environment class.
        """
        with self.lock:   # the first answer wins (N4: a later Allow from another tab overwrote a Deny)
            item = self.pending.get(pid)
            if item is None:
                self._late_sweep()
                if pid not in self._late_cards:
                    raise KeyError(pid)
                if secret is not None:
                    raise ValueError('this approval does not accept a credential')
                card = self._late_cards.pop(pid)
                if ok:   # no thread waits: only the session's next identical call may use it, once
                    self._late_grants[card["_late_key"]] = (time.time() + LATE_GRANT_S, card["session"])
                audit({"event": "confirm-late", "kind": card["kind"], "session": card["session"], "approved": bool(ok),
                       "late_approval": True, "decided_at": time.time()})
        if item is None:
            self.bump()
            return
        with self.lock:
            if self.pending.get(pid) is not item or item["_ev"].is_set():
                raise KeyError(pid)
            # A timed-out waiter can still be waiting for this same lock to retire its card.
            if "_deadline" in item and time.monotonic() >= item["_deadline"]:
                raise KeyError(pid)
            if item.get("_run") and not self._run_current(self.sessions.get(item["session"]), item["_run"]):
                raise KeyError(pid)
            if item.get('kind') == 'http_auth_signin' and ok:
                raise ValueError('finish the browser sign-in; it cannot be approved as a permission')
            if item.get('kind') == 'http_cert_passphrase':
                if ok:
                    item['_secret_sink'](secret)
            elif secret is not None:
                raise ValueError('this approval does not accept a credential')
            keep_hour = bool(ok and similar_hour and item.get("_match"))
            keep_session = bool(ok and session_always and item.get("session_always") and not keep_hour)
            if keep_hour:
                m = item["_match"]
                now = time.time()
                grants = [g for g in read_json(APPROVAL_GRANTS_FILE, []) if g.get("expires_at", 0) > now and g.get("scope") != m["scope"]]
                grants.append(dict(m, expires_at=now + 3600))
                write_json(APPROVAL_GRANTS_FILE, grants)
            item["_similar_hour"] = keep_hour
            if keep_session:
                s = self.get(item["session"])
                scope = item["_scope"]
                if scope not in s.approvals:
                    s.approvals.append(scope)
                    s.approvals.sort()
                    try:
                        s.save()
                    except Exception:
                        s.approvals.remove(scope)
                        raise
            item["_session_always"] = keep_session
            item["_always"] = bool(always and item.get("always") and not keep_session and not keep_hour)
            item["_ok"] = bool(ok) or item["_always"] or keep_session
            if item["_ok"] and item.get("_match"):
                now = time.time()
                history = [r for r in read_json(APPROVAL_HISTORY_FILE, []) if r.get("decided_at", 0) >= now - evidence.WEEK]
                history.append({"event": "confirm", "approved": True, "answered": True,
                                "matching_scope": item["_match"]["scope"], "decided_at": now})
                try:
                    write_json(APPROVAL_HISTORY_FILE, history)
                except OSError:
                    # A suggestion counter cannot invalidate a grant already persisted above.
                    item["_history_unavailable"] = True
            item["_ev"].set()

    def pending_gone_list(self, include_providers: bool = False) -> list[dict]:
        """F17: the cards that went unanswered in the last GONE_S seconds (newest last)."""
        now = time.time()
        with self.lock:
            return [dict(g) for g in getattr(self, "pending_gone", []) if now - g["at"] < GONE_S
                    and (include_providers or not str(g.get("session", "")).startswith("provider-"))]

    def pending_list(self, include_providers: bool = False) -> list[dict]:
        """Public cards; notebook relay cards are projected once onto their remote owner."""
        with self.lock:
            self._late_sweep()
            return [{k: v for k, v in p.items() if not k.startswith("_")}
                    for p in list(self.pending.values()) + list(self._late_cards.values())
                    if include_providers or not str(p.get("session", "")).startswith("provider-")]

    # ------------------------------------------------------------ polling: hook events + mailbox
    def _poll_loop(self) -> None:
        busy = self._mail_busy
        while not self._stop_event.is_set():
            try:
                self._quiet_tick()
            except Exception as e:
                print("piperd: quiet coordinator: %s" % common.brief_error(e), flush=True)
            for s in list(self.sessions.values()):
                if s.state not in ACTIVE:
                    if s.scribe_queue or s.scribe_replay is not None:
                        try:
                            if not s.ev_live:
                                self._events(s)
                            self._scribe_tick(s)
                        except Exception as e:  # noqa: BLE001
                            print("piperd: scribe %s: %s" % (s.id, common.brief_error(e)), flush=True)
                    continue
                try:
                    self._stop_nudge(s)
                    self._events(s)
                    self._questions(s)
                    self._sync_title(s)
                    self._background(s)
                    self._codex_progress(s)
                    self._closable(s)
                    self._permission_screen(s)
                    self._activity(s)
                    if s.revert_note and not s.turn_busy and self._istate_at_prompt(s):
                        self.send(s.id, s.revert_note, idle_only=True)
                    self._desktop_notify(s)
                    self._deliver_answers(s)
                    self._scribe_tick(s)
                    if s.kind == "advisor":
                        self._chat_flush(s)   # 9.14: queued chat messages, same thread as the handoff line
                    if s.hold and time.time() - s.hold_try > 2:
                        s.hold_try = time.time()
                        # the badge first (it clears once the prompt is empty, also while Claude works),
                        # then the handoff line that waited for it
                        if self.auto_type_ok(s) and s.handoff_notify:
                            self._flush_handoff_notes(s)
                except Exception as e:  # noqa: BLE001
                    print("piperd: poll %s: %s" % (s.id, e), flush=True)
                # on its own: an error that repeats in a step above (a full disk failing meta.json, a bad
                # transcript) must not leave every tool call of the session unanswered
                try:
                    self._mailbox(s, busy)
                except Exception as e:  # noqa: BLE001
                    print("piperd: mailbox %s: %s" % (s.id, e), flush=True)
            self._stop_event.wait(0.4)

    @staticmethod
    def _title_records(cfg: str, c: dict) -> list[dict]:
        """Incremental bounded JSONL reader, including partial, oversized and rewritten records."""
        try:
            st = common.safe_stat(cfg, c["rel"])
            size = digest.record_size(cfg, c["rel"], st.st_size)   # a compressed rollout: its decompressed text
            if (c.get("ino") != st.st_ino or size < c.get("off", 0)
                    or (st.st_size == c.get("size") and st.st_mtime_ns != c.get("mtime"))):
                c.update(off=0, ino=st.st_ino, title="", skip=False, identity=False, invalid=False)
            c.update(size=st.st_size, mtime=st.st_mtime_ns)
            raw = digest.read_bytes(cfg, c["rel"], 1 << 20, c.get("off", 0)) if size > c.get("off", 0) else b""
        except (OSError, ValueError):
            c["complete"] = False
            return []
        cut = raw.rfind(b"\n") + 1
        if not cut and len(raw) == 1 << 20:
            c.update(off=c.get("off", 0) + len(raw), skip=True, complete=False, invalid=True)
            return []
        c["off"] = c.get("off", 0) + cut
        c["complete"] = c["off"] == size
        lines = raw[:cut].splitlines()
        if lines and c.get("skip"):
            lines = lines[1:]
            c["skip"] = False
        out = []
        for line in lines:
            try:
                rec = json.loads(line)
                if isinstance(rec, dict):
                    out.append(rec)
            except (ValueError, UnicodeError, RecursionError):
                c["invalid"] = True
        return out

    def _sync_title(self, s: Session) -> None:
        """Name an automatic session from its actual task; explicit CLI/GUI names retain priority.

        The issue reference is only title metadata. It must never attach an issue, expand
        access or change the worktree. Persist provenance so restart/replay cannot downgrade it.
        """
        if s.kind != "project":
            return
        with self.lock:
            automatic = s.title_source == "auto" or (not s.title_source and
                re.sub(r" · \d+$", "", s.title).casefold() in {s.project.casefold(), s.project.split("/")[-1].casefold()})
            state = dict(s.auto_title)
            scopes = sorted({("gitlab", self.gitlab_host(), p) for p in s.gitlab}
                            | {("github", host, p) for host in self.github_hosts() for p in s.github})
            cfg = s.claude_src
            key = (cfg, s.claude_session, s.agent)
            c = self._title_cache.get(s.id)
            if not c or c["key"] != key:
                c = self._title_cache[s.id] = {"key": key, "rel": "", "off": 0, "title": "", "messages": {}}

            def consider(text):
                if not automatic:
                    return
                if not state.get("issue"):
                    ref = digest.title_reference(text, scopes)
                    if ref:
                        state["issue"] = ref
                if not state.get("text") or state.get("source") == "reference":
                    label = digest.title_label(text)
                    if label:
                        state.update(text=label, source="prompt")

            # A GUI task works even before the transcript exists. Hooks are a fallback for
            # missing/unavailable history; ignore automation prompts just like readable_record.
            if automatic and (not state.get("text") or state.get("source") == "reference" or not state.get("issue")):
                if c.get("task") != s.task:
                    consider(s.task)
                    c["task"] = s.task
                start = c.get("turns", 0)
                if start > len(s.turns):
                    start = 0
                for turn in s.turns[start:]:
                    if turn.get("human") is not False:
                        consider(turn.get("prompt") or "")
                c["turns"] = len(s.turns)
            if s.claude_session:
                if not c["rel"]:
                    c["rel"] = "session_index.jsonl" if s.agent == "codex" else digest.transcript(cfg, s.claude_session) or ""
                records = self._title_records(cfg, c) if c["rel"] else []
                if s.agent == "codex":
                    for rec in records:
                        title = rec.get("thread_name") if rec.get("id") == s.claude_session else None
                        if isinstance(title, str):
                            title = common.scrub(" ".join(common.no_bidi(title).split()))[:200]
                            if title:
                                c["title"] = title
                    if automatic:
                        messages = c["messages"]
                        if not messages.get("rel"):
                            messages["rel"] = digest.session_file(cfg, s.claude_session, "codex") or ""
                        elif messages["rel"].endswith(digest.ZST):
                            messages["rel"] = digest.current_rel(cfg, messages["rel"])
                        records = self._title_records(cfg, messages) if messages["rel"] else []
                    else:
                        records = []
                for rec in records:
                    if s.agent == "codex":
                        messages = c["messages"]
                        if rec.get("type") == "session_meta":
                            payload = rec.get("payload")
                            messages["identity"] = isinstance(payload, dict) and (payload.get("id") or payload.get("session_id")) == s.claude_session
                        if not messages.get("identity"):
                            continue
                    elif not automatic and rec.get("type") != "custom-title":
                        continue
                    row = digest.readable_record(rec, s.claude_session, s.agent)
                    if not row:
                        continue
                    if row.get("custom") and row.get("title"):
                        title = common.scrub(" ".join(common.no_bidi(row["title"]).split()))[:200]
                        if title:
                            c["title"] = title
                    elif row.get("role") == "user":
                        consider(row["text"])
                    elif automatic and row.get("title") and state.get("source") != "native":
                        label = digest.title_label(row["title"])
                        if label:
                            state.update(text=label, source="native")
            changed = False
            if automatic:
                ref = state.get("issue")
                text = state.get("text") or ("Pull request" if ref and ref["forge"] == "github" and ref["type"] == "mr"
                         else "Merge request" if ref and ref["type"] == "mr" else "Issue" if ref else "")
                if text:
                    if not state.get("text"):
                        state.update(text=text, source="reference")
                    prefix = ""
                    if ref:
                        marker = "!" if ref["type"] == "mr" else "#"
                        local = scopes == [(ref["forge"], ref["host"], ref["project"])]
                        project = "" if local else ref["project"]
                        if len({host for _, host, _ in scopes}) > 1:
                            project = ref["host"] + "/" + ref["project"]
                        if len(project) > 100:
                            project = project[:48] + "…" + project[-48:]
                        prefix = "%s%s%d · " % (project, marker, ref["iid"])
                    title = (prefix + text)[:200]
                    changed = s.title != title or s.title_source != "auto" or s.auto_title != state
                    s.title, s.title_source, s.auto_title = title, "auto", state
            if c.get("complete") and c["title"] and c["title"] != s.native_title:
                # Codex's thread index doesn't distinguish automatic titles from /rename.
                # Preserve its existing explicit-rename semantics instead of guessing provenance.
                s.native_title = c["title"]
                s.title, s.title_source = s.native_title, "manual"
                changed = True
            if changed:
                s.save()
                self.bump()

    def progress_rx(self) -> str:
        """Settings › Interface: the pattern of a progress line agents write themselves ("" = off)."""
        value = (getattr(self, "policy", None) or {}).get("progress_rx")
        return value if isinstance(value, str) and not digest.progress_rx_check(value) else ""

    def _codex_progress(self, s: Session) -> None:
        """Codex has no to-do tool or task records: only the progress line of its latest messages, read
        newest first and only when the rollout changed (one stat per poll otherwise)."""
        if s.agent != "codex" or s.state not in ("ready", "working", "waiting", "attention"):
            return
        rx, src = self.progress_rx(), self._transcript_src(s)
        found, hit = {}, self._codex_progress_cache.get(s.id)
        if rx and src and src[1]:
            # the rollout's path is looked up once (a directory walk), then only stat-ed
            rel = hit[1] if hit and hit[0] == src else digest.session_file(src[0], src[1], "codex")
            if not rel:
                return
            try:
                st = common.safe_stat(src[0], rel)
                key = (st.st_ino, st.st_mtime_ns, st.st_size, rx)
                if hit and hit[0] == src and hit[1] == rel and hit[2] == key:
                    return
                messages = 0
                for rec in digest.reverse_records(src[0], rel, st.st_size):
                    said = digest.message_text(rec, "codex")
                    if not said:
                        continue
                    line = digest.line_progress(said[0], rx)
                    if line:
                        found = dict(line, src="line", since=said[1])
                        break
                    messages += 1
                    if messages == 200:
                        break
            except OSError:
                self._codex_progress_cache.pop(s.id, None)
                return
            self._codex_progress_cache[s.id] = (src, rel, key)
        if s.progress != found:
            s.progress = found
            s.save()
            self.bump()

    def closable_rx(self) -> str:
        """Settings › Interface: the pattern of the agents' closing line ("" = digest.CLOSABLE_DEFAULT)."""
        value = (getattr(self, "policy", None) or {}).get("closable_rx")
        return value if isinstance(value, str) and not digest.closable_rx_check(value) else ""

    def _closable(self, s: Session) -> None:
        """The closing line (Settings › Interface, default "Can close: yes|no - ...") of the agent's newest answer, read from its own
        transcript newest first and only when that file changed. Display only: a new prompt clears it,
        nothing is closed. Keeps a bool and the short reason, never the message. A running turn (and a
        conversation without a transcript yet, after /clear) has none: no re-read while the file grows."""
        if s.state not in ("ready", "working", "waiting", "attention"):
            return
        src = self._transcript_src(s) if s.state != "working" else None
        hit = self._closable_cache.get(s.id) if src and src[1] else None
        rel = (hit[1] if hit and hit[0] == src else (
            digest.session_file(src[0], src[1], "codex") if s.agent == "codex" else digest.transcript(*src))) \
            if src and src[1] else None
        if not rel:
            self._closable_cache.pop(s.id, None)
            if s.closable is not None:
                s.closable, s.closable_reason, s.closable_at = None, "", 0
                s.save_activity()
                self.bump()
            return
        if rel.endswith(digest.ZST):
            rel = digest.current_rel(src[0], rel)
        try:
            st = common.safe_stat(src[0], rel)
            rx = self.closable_rx()
            key = (st.st_ino, st.st_mtime_ns, st.st_size, rx)   # a changed pattern re-reads the answer
            if hit and hit[0] == src and hit[1] == rel and hit[2] == key:
                return
            found = digest.last_turn_closable(digest.reverse_records(src[0], rel, st.st_size), src[1], s.agent, rx)
        except OSError:
            self._closable_cache.pop(s.id, None)
            return
        self._closable_cache[s.id] = (src, rel, key)
        if (s.closable, s.closable_reason, s.closable_at) != found:
            s.closable, s.closable_reason, s.closable_at = found
            s.save_activity()
            self.bump()

    def _background(self, s: Session) -> None:
        if s.agent != "claude" or not s.claude_session or s.state not in ("ready", "working", "waiting", "attention"):
            return
        src = self._transcript_src(s)
        if not src:
            return
        rx = self.progress_rx()
        key = (*src, s.background_since, rx)   # a changed pattern re-reads the transcript
        c = self._background_cache.get(s.id)
        if not c or c["key"] != key:
            rel = digest.transcript(*src)
            if not rel:
                return
            c = self._background_cache[s.id] = {"key": key, "rel": rel, "off": 0, "ino": None,
                                               "tasks": {}, "done": set(), "stops": {}, "pending": {}, "labels": {},
                                               "progress": {}}
        try:
            st = common.safe_stat(src[0], c["rel"])
            if c["ino"] != st.st_ino or st.st_size < c["off"]:
                c.update(off=0, ino=st.st_ino, tasks={}, done=set(), stops={}, pending={}, labels={}, progress={})
            raw = common.safe_read(src[0], c["rel"], 1 << 20, c["off"]) if st.st_size > c["off"] else b""
        except OSError:
            return
        cut = raw.rfind(b"\n") + 1
        if not cut and len(raw) == 1 << 20:
            c["off"] += len(raw)   # malformed oversized record must not stall polling
            return
        c["off"] += cut
        for line in raw[:cut].splitlines():
            try:
                rec = json.loads(line)
                if not isinstance(rec, dict) or rec.get("sessionId", s.claude_session) != s.claude_session:
                    continue
                if s.background_since:
                    ts = rec.get("timestamp")
                    if not isinstance(ts, str) or datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() < s.background_since:
                        continue
            except (ValueError, TypeError):
                continue
            for tid, label, started in digest.background_starts(rec, c["pending"]):
                if tid not in c["done"] and len(c["labels"]) < 256:
                    c["labels"][tid] = {"label": label, "since": started}
            todo = digest.todo_progress(rec)
            if todo is not None:
                c["progress"] = dict(todo, src="todo", since=digest._record_ts(rec)) if todo["total"] else {}
            said = digest.message_text(rec, "claude") if rx else None
            line = digest.line_progress(said[0], rx) if said else None
            if line:   # the latest of a TodoWrite list and a progress line wins
                c["progress"] = dict(line, src="line", since=said[1])
            for tid, kind in digest.background_events(rec, c["stops"]):
                if kind == "done":
                    c["tasks"].pop(tid, None)
                    c["labels"].pop(tid, None)
                    if len(c["done"]) < 4096:
                        c["done"].add(tid)
                elif tid not in c["done"] and len(c["tasks"]) < 256:
                    c["tasks"][tid] = kind
        if c["off"] < st.st_size:
            return   # rebuild the index before inferring activity from a partial history
        before = self._activity_facts(s)
        detail = {tid: dict(c["labels"][tid]) for tid in c["tasks"] if tid in c["labels"]}
        changed = s.background_tasks != c["tasks"] or s.background_detail != detail or s.progress != c["progress"]
        had_tasks = bool(s.background_tasks)
        s.background_tasks = dict(c["tasks"])
        s.background_detail, s.progress = detail, dict(c["progress"])
        if s.idle and s.state in ("working", "waiting", "attention"):
            new = "working" if s.background_tasks or s.subagents else "waiting" if had_tasks else s.state
            if new != s.state:
                s.state, s.since, s.detail = new, time.time(), ""
                changed = True
        if changed:
            s.save()
            self.bump()
            self._activity_audit(s, before, "background", s.activity_ts)

    def _events_reset(self, s: Session) -> None:
        """A new process: its hook file is read from the start again, as a replay until caught up.
        Under events_lock: a poll that is reading the old offset right now cannot move it past the reset
        (N9 - it set events_off to old + chunk, or ev_live back to True, and the replay ran as live)."""
        with s.events_lock:
            s.events_off = 0
            s.codex_permissions.clear()
            s.codex_review.clear()
            s.ev_live = False   # live once _events has caught up with the (new) hook file
            s.scribe_replay = None

    def _questions(self, s: Session) -> None:
        """Index explicit question tools without pretending a working agent is idle.

        A matching native answer/cancellation closes an item; so does the user's prompt
        of a later turn for an async question (Codex records no dismissal). Messages
        steering the running turn do not answer an outstanding question.
        """
        if s.agent != "codex" or not s.claude_session:
            return
        key = (s.codex_home, s.claude_session)
        c = self._question_cache.get(s.id)
        if not c or c["key"] != key:
            rel = digest.session_file(*key, "codex")
            if not rel:
                return
            c = self._question_cache[s.id] = {"key": key, "rel": rel, "own": False, "questions": []}
        c["rel"] = digest.current_rel(key[0], c["rel"])
        try:
            prefix = common.safe_read(key[0], c["rel"], 256)
        except OSError:
            return
        if c.get("prefix") != prefix:
            c.update(off=0, ino=None, own=False, questions=[], prefix=prefix, turn=0)
        before = c.get("ino")
        records = self._title_records(key[0], c)
        if before != c.get("ino") or (records and records[0].get("type") == "session_meta"):
            c.update(own=False, questions=[], turn=0)
        for rec in records:
            p = rec.get("payload")
            if not isinstance(p, dict):
                continue
            if rec.get("type") == "session_meta":
                c["own"] = p.get("id") == s.claude_session
                continue
            if c["own"] and rec.get("type") == "event_msg" and p.get("type") == "task_started":
                c["turn"] = c.get("turn", 0) + 1
                continue
            if not c["own"] or rec.get("type") != "response_item":
                continue
            if p.get("type") == "message" and p.get("role") == "user" and digest.readable_record(rec, s.claude_session, "codex") \
                    and not any(isinstance(part, dict) and "<send_user_message_question_reply>" in str(part.get("text", ""))
                                for part in (p.get("content") if isinstance(p.get("content"), list) else [])):
                # Codex records no dismissal: the user's prompt of a later turn answers what an earlier turn asked
                # asynchronously. A message steering the same running turn does not.
                c["questions"] = [q for q in c["questions"] if q["tool"] != "request_user_input_async"
                                  or q.get("turn", 0) >= c.get("turn", 0)]
            if p.get("type") == "message" and p.get("role") == "user":
                content = p.get("content")
                texts = [part.get("text", "") for part in content if isinstance(part, dict)] if isinstance(content, list) else [content]
                for text in texts:
                    if not isinstance(text, str) or len(text) > 65536:
                        continue
                    match = re.fullmatch(r"\s*<send_user_message_question_reply>\s*(.*?)\s*</send_user_message_question_reply>\s*", text, re.S)
                    if not match:
                        continue
                    try:
                        replies = json.loads(match[1])
                    except (ValueError, RecursionError):
                        continue
                    for reply in replies[:24] if isinstance(replies, list) else []:
                        if not isinstance(reply, dict) or not isinstance(reply.get("answer"), str) or not reply["answer"].strip():
                            continue
                        try:
                            item = json.loads(reply.get("questionItemId", ""))
                        except (ValueError, TypeError, RecursionError):
                            continue
                        if not isinstance(item, list) or len(item) != 3 or item[0] not in ("request_user_input", "request_user_input_async") \
                                or not isinstance(item[1], str) or type(item[2]) is not int:
                            continue
                        updated = []
                        for q in c["questions"]:
                            if q["id"] == item[1] and q["tool"] == item[0]:
                                remaining = [part for part in q["items"] if part["index"] != item[2]]
                                if remaining:
                                    updated.append({**q, "items": remaining, "text": "\n\n".join(part["text"] for part in remaining)[:2000]})
                            else:
                                updated.append(q)
                        c["questions"] = updated
            items = digest.codex_question_items(p)
            ident = p.get("call_id")
            if items and isinstance(ident, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,160}", ident):
                try:
                    ts = datetime.datetime.fromisoformat(str(rec.get("timestamp")).replace("Z", "+00:00")).timestamp()
                except (ValueError, TypeError, OverflowError):
                    continue
                if not math.isfinite(ts):
                    continue
                c["questions"] = ([q for q in c["questions"] if q["id"] != ident] +
                                  [{"id": ident, "text": "\n\n".join(part["text"] for part in items)[:2000],
                                    "ts": ts, "tool": p["name"], "items": items, "turn": c.get("turn", 0)}])[-8:]
            if p.get("type") == "function_call_output":
                # Synchronous questions carry the answer in their own result. Async
                # acceptance alone is not an answer and must retain the action.
                try:
                    output = p.get("output", "")
                    answer = json.loads(output) if isinstance(output, str) and len(output) <= 65536 else None
                except (ValueError, TypeError, RecursionError):
                    answer = None
                if isinstance(answer, dict):
                    cancelled = answer.get("cancelled") is True or answer.get("canceled") is True
                    answers = answer.get("answers")
                    answered = {k for k, value in answers.items() if isinstance(value, dict)
                                and isinstance(value.get("answers"), list) and any(isinstance(v, str) and v.strip() for v in value["answers"])} \
                        if isinstance(answers, dict) else set()
                    updated = []
                    for q in c["questions"]:
                        if q["id"] != p.get("call_id"):
                            updated.append(q)
                            continue
                        remaining = [] if cancelled else [item for item in q["items"] if item["key"] not in answered
                            and not (len(q["items"]) == 1 and not item["key"] and answered)]
                        if remaining:
                            updated.append({**q, "items": remaining, "text": "\n\n".join(item["text"] for item in remaining)[:2000]})
                    c["questions"] = updated
        if c.get("complete") and s.questions != c["questions"]:
            before = self._activity_facts(s)
            s.questions = list(c["questions"])
            s.save_activity()
            self.bump()
            self._activity_audit(s, before, "question", max((q["ts"] for q in s.questions), default=0))

    @staticmethod
    def _permission_data(s: Session, data: bytes) -> None:
        """Terminal output while Claude's permission dialog is reported: is the dialog still the last thing drawn?"""
        if s.permission_seed > 0:
            # The screen as it stood when the dialog was reported: it counts only if it ends in a dialog.
            # An older, answered dialog in it must never clear one whose own footer is not recognised.
            seed, data = data[:s.permission_seed], data[s.permission_seed:]
            s.permission_seed -= len(seed)
            s.permission_raw = (s.permission_raw + seed)[-PERMISSION_TAIL:]
            if s.permission_seed > 0:
                return
            s.permission_seen, s.permission_clear = permission_screen(s.permission_raw) == "dialog", 0.0
            if not s.permission_seen:
                s.permission_raw = b""
            if not data:
                return
        s.permission_raw = (s.permission_raw + data)[-PERMISSION_TAIL:]
        screen = permission_screen(s.permission_raw)
        if screen == "dialog":
            s.permission_seen, s.permission_clear = True, 0.0   # drawn (again): any main screen before it is history
        elif screen == "main" and s.permission_seen and not s.permission_clear:
            s.permission_clear = time.monotonic()

    def _permission_screen(self, s: Session) -> None:
        """An answered permission dialog leaves the terminal at once, long before the approved tool returns.

        Claude reports neither the answer nor the tool's start. The dialog replaces the prompt
        box, so the box drawn after the dialog means it is gone. Only a dialog that was seen
        counts, tied to the one Notification that reported it, and the main screen has to stand
        over a poll: a repaint draws the conversation first and the dialog last.
        """
        want = s.permission_ts if s.agent == "claude" and s.state == "attention" and not s.idle \
            and s.pid is not None and s.rc is None else 0.0
        if want != s.permission_watch:
            # Another dialog, or none: what the screen showed for the one before never answers this one.
            s.permission_watch, s.permission_raw, s.permission_seen, s.permission_clear = want, b"", False, 0.0
            s.permission_seed = 0
            streamed = s.runtime == "direct" or s.screen_wait or self._task_pending(s)
            try:
                if want and streamed:
                    seed = s.text[-PERMISSION_TAIL:].encode("utf-8", "replace")
                    if seed:
                        s.permission_seed = len(seed)
                        self._permission_data(s, seed)
                elif want and self.pty is not None:
                    # Hole sessions are exit-only past their start. The dialog is the last thing drawn: its tail.
                    info = self.pty.call("subscribe", id=s.id, data=False).get("info") or {}
                    end = int(info.get("bytes") or 0)
                    s.permission_sub, s.permission_seed = True, min(end, PERMISSION_TAIL)
                    self.pty.call("subscribe", id=s.id, **{"from": end - s.permission_seed})
                elif not want and s.permission_sub:
                    s.permission_sub = False
                    if self.pty is not None and not streamed and s.state not in ("starting", "trust", "spawning", "attesting"):
                        self.pty.call("subscribe", id=s.id, data=False)   # exit events only again
            except Exception as e:   # the terminal host is away: the conversation still answers, later
                print("piperd: permission screen %s: %s" % (s.id, type(e).__name__), flush=True)
            return
        if not want or not s.permission_clear or time.monotonic() - s.permission_clear < 0.6:
            return
        with self.lock:
            card = any(p.get("session") == s.id for p in self.pending.values())
        with s.events_lock:
            if s.permission_ts != want or s.state != "attention" or s.idle or s.phase or s.questions or card \
                    or s.detail.startswith("L5:") or not s.permission_clear:
                return
            before = self._activity_facts(s)
            s.state, s.since, s.detail, s.permission_ts = "working", time.time(), "", 0.0
            s.save_activity()
            self.bump()
            self._activity_audit(s, before, "screen", s.activity_ts)

    def _activity(self, s: Session) -> None:
        """Reconcile hook-derived activity with the own native conversation, never silence alone.

        Native completion proves the turn ended, not that the terminal accepts input.
        Keep idle false until a genuine prompt hook arrives; all automatic input still
        goes through the existing prompt/approval gates.

        Claude reports neither an answered permission dialog, a question, nor a turn that
        starts without a prompt hook (a queued prompt, `!` input). Its own main conversation
        does, in record order: a standstill ends only by records written after it was seen.
        """
        if s.pid is None or s.rc is not None or not s.claude_session or not s.background_since or s.phase not in ("", "agent"):
            return
        if s.agent == "claude":
            if s.state not in ("working", "waiting", "attention"):
                return
        elif s.state != "working" or s.subagents or s.background_tasks or s.codex_permissions:
            return
        with s.events_lock:
            self._activity_read(s)

    @staticmethod
    def _claude_interrupt(rec: dict) -> bool:
        """The marker Claude writes when the human stops a turn or rejects a tool with Esc: no Stop hook follows."""
        message = rec.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = next((b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"), None)
        return rec.get("type") == "user" and isinstance(content, str) and content.startswith("[Request interrupted by user")

    def _claude_native(self, s: Session, c: dict, rec: dict) -> None:
        """Order-only facts of the own main conversation: open tool calls, questions and progress.

        No clocks: a sandbox's time may differ from the host's, and a Stop shares its second
        with the prompt dequeued after it. IDs and counters only, never transcript text
        beyond an explicit question.
        """
        kind, message = rec.get("type"), rec.get("message")
        if kind not in ("assistant", "user") or not isinstance(message, dict):
            return
        content = message.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if kind == "assistant":
            ident = message.get("id")
            if not isinstance(ident, str) or ident != c["message"]:
                # The model answered again: every earlier call has its result, any dialog is gone.
                c.update(message=ident if isinstance(ident, str) else None, open=set(), pending=set(), questions=[])
            ended = rec.get("isApiErrorMessage") is True or message.get("stop_reason") == "end_turn"
            used = False
            for block in blocks:
                call = block.get("id")
                if block.get("type") != "tool_use" or not isinstance(call, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", call):
                    continue
                used = True
                if len(c["open"]) < 256:
                    c["open"].add(call)
                items = digest.claude_question_items(block)
                if items and not any(q["id"] == call for q in c["questions"]):
                    try:
                        ts = datetime.datetime.fromisoformat(str(rec.get("timestamp")).replace("Z", "+00:00")).timestamp()
                    except (ValueError, TypeError, OverflowError):
                        ts = 0.0
                    c["questions"] = (c["questions"] + [{
                        "id": call, "text": "\n\n".join(part["text"] for part in items)[:2000],
                        "ts": ts if math.isfinite(ts) and 0 < ts <= time.time() else time.time(),
                        "tool": "AskUserQuestion", "items": items}])[-8:]
            if ended:
                c.update(open=set(), pending=set(), questions=[], run=False)
            elif used and c["armed"]:
                c["run"] = True
            c["moved"] = c["moved"] or c["armed"]
            return
        results = {b.get("tool_use_id") for b in blocks if b.get("type") == "tool_result"}
        if results:
            c["open"] -= results
            c["pending"] -= results
            c["questions"] = [q for q in c["questions"] if q["id"] not in results]
            c["moved"] = c["moved"] or c["armed"]
        elif self._claude_interrupt(rec):
            c.update(open=set(), pending=set(), questions=[], run=False)
        elif digest.readable_record(rec, s.claude_session, "claude"):
            c.update(open=set(), pending=set(), questions=[])   # a new prompt: nothing of the turn before is in flight

    def _claude_reconcile(self, s: Session, c: dict) -> None:
        """Apply the native facts to a session whose hooks left it standing still (or running) wrongly."""
        if s.questions != c["questions"]:
            before = self._activity_facts(s)
            s.questions = [dict(q) for q in c["questions"]]
            s.save_activity()
            self.bump()
            self._activity_audit(s, before, "question", max((q["ts"] for q in s.questions), default=0))
        if s.phase:
            return   # login, trust and authentication prompts keep their own detection
        with self.lock:
            card = any(p.get("session") == s.id for p in self.pending.values())
        before, new, detail = self._activity_facts(s), "", ""
        asked = s.state == "attention" and not s.idle and s.detail == feed.QUESTION_DETAIL
        if s.questions and (s.state in ("working", "waiting") or s.state == "attention" and not s.idle and s.permission_ts and not asked):
            new, detail = "attention", feed.QUESTION_DETAIL   # a dialog: nothing may be typed into it
        elif asked and not s.questions:
            new = "working"   # answered or dismissed; an interrupted turn is completed below
        elif s.state == "attention" and not s.idle and s.permission_ts and not s.questions and not s.detail.startswith("L5:") \
                and not s.subagents and not card and c["armed"] and c["moved"] and not c["pending"]:
            # Every call that was open when the dialog was reported has its result (allowed or denied).
            # With a child running the dialog may be the child's: only a lifecycle hook clears it.
            new = "working"
        elif s.state == "waiting" and c["run"]:
            new = "working"   # a queued prompt or `!` input started a turn without a UserPromptSubmit hook
        if not new or (new, detail) == (s.state, s.detail):
            return
        if new != s.state:
            s.since = time.time()
        s.state, s.idle, s.detail, s.permission_ts = new, False, detail, s.permission_ts if new == "attention" else 0.0
        s.save_activity()
        self.bump()
        self._activity_audit(s, before, "native-question" if new == "attention" else "native-progress", s.activity_ts)

    def _activity_read(self, s: Session) -> None:
        cfg = s.codex_home if s.agent == "codex" else s.claude_src
        key = (cfg, s.claude_session, s.agent, s.instance, s.background_since)
        c = self._activity_cache.get(s.id)
        if not c or c["key"] != key or not c["rel"]:
            if c and c["key"] == key and s.state != "working" and time.monotonic() < c["retry"]:
                return   # no transcript yet: a standing session must not walk the history every poll
            rel = digest.session_file(cfg, s.claude_session, s.agent)
            if not rel:
                self._activity_cache[s.id] = {"key": key, "rel": None, "retry": time.monotonic() + 5}
                return
            c = self._activity_cache[s.id] = {"key": key, "rel": rel}
        c["rel"] = digest.current_rel(cfg, c["rel"])
        try:
            prefix = common.safe_read(cfg, c["rel"], 256)
        except OSError:
            return
        if c.get("prefix") != prefix:
            c.update(off=0, ino=None, identity=False, prefix=prefix)
        records = self._title_records(cfg, c)
        if not c.get("identity"):
            c.update(identity=True, own=False, turn=None, ended=0.0, stand=None,
                     message=None, open=set(), pending=set(), questions=[], armed=False, moved=False, run=False)
        stand = (s.state, s.idle, s.stop_ts, s.notif_ts)
        if c["stand"] != stand:
            # Records read before the standstill was seen at the end of the file never answer it.
            c.update(stand=stand, armed=False, moved=False, run=False, pending=set())
        now = time.time()
        for rec in records:
            p = rec.get("payload")
            own = s.agent == "claude" and rec.get("sessionId") == s.claude_session \
                and not rec.get("isSidechain") and not rec.get("isMeta")
            interrupted = own and self._claude_interrupt(rec)
            if own:
                self._claude_native(s, c, rec)
            if s.agent == "codex" and rec.get("type") == "session_meta":
                c.update(own=isinstance(p, dict) and p.get("id") == s.claude_session, turn=None, ended=0.0)
                continue
            # A newer start with a missing/bad clock still invalidates the old
            # completion. It cannot prove a new completed turn on its own.
            if s.agent == "codex" and c["own"] and rec.get("type") == "event_msg" and isinstance(p, dict) \
                    and p.get("type") in ("task_started", "turn_aborted", "task_interrupted"):
                c.update(turn=None, ended=0.0)
            elif own and (rec.get("type") == "assistant" or rec.get("type") == "user" and digest.readable_record(rec, s.claude_session, "claude")):
                c["ended"] = 0.0
                if rec.get("type") == "user" and not interrupted:
                    c["turn"] = None
            try:
                ts = datetime.datetime.fromisoformat(str(rec.get("timestamp")).replace("Z", "+00:00")).timestamp()
            except (ValueError, TypeError, OverflowError):
                continue
            if not math.isfinite(ts) or ts < s.background_since or ts > now:
                continue
            if s.agent == "codex":
                if not c["own"] or rec.get("type") != "event_msg" or not isinstance(p, dict):
                    continue
                kind, turn = p.get("type"), p.get("turn_id")
                if kind == "task_started":
                    c.update(turn=(turn, ts) if isinstance(turn, str) and turn else None, ended=0.0)
                elif kind == "task_complete" and c["turn"] and turn == c["turn"][0] and ts >= c["turn"][1]:
                    c["ended"] = ts
                elif kind in ("turn_aborted", "task_interrupted"):
                    c.update(turn=None, ended=0.0)
            else:
                if rec.get("sessionId") != s.claude_session or rec.get("isSidechain") or rec.get("isMeta"):
                    continue
                kind, message = rec.get("type"), rec.get("message")
                if interrupted:
                    # The human stopped the turn (or rejected a tool with Esc): Claude runs no Stop hook.
                    c["ended"] = ts if c["turn"] and ts >= c["turn"][1] else 0.0
                elif kind == "user" and digest.readable_record(rec, s.claude_session, "claude"):
                    c.update(turn=("claude", ts), ended=0.0)
                elif kind == "assistant" and isinstance(message, dict):
                    # A final API error ends the turn like end_turn does, with StopFailure instead of Stop.
                    c["ended"] = ts if c["turn"] and ts >= c["turn"][1] and (
                        message.get("stop_reason") == "end_turn" or rec.get("isApiErrorMessage") is True) else 0.0
        if c.get("complete") and not c.get("invalid"):
            if not c["armed"]:
                c.update(armed=True, pending=set(c["open"]))
            if s.agent == "claude":
                self._claude_reconcile(s, c)
        ended = c.get("ended", 0.0)
        if not c.get("complete") or c.get("invalid") or not ended or now - ended < 3 or ended <= max(s.activity_ts, s.stop_ts):
            return
        with self.lock:
            blocked = any(p.get("session") == s.id for p in self.pending.values())
        if blocked or s.state != "working" or s.phase not in ("", "agent") or s.subagents or s.background_tasks or s.codex_permissions:
            return
        before = self._activity_facts(s)
        s.state, s.idle, s.since, s.stop_ts = "waiting", False, now, ended
        s.phase, s.detail = "", "Turn completed; terminal readiness is not confirmed."
        if s.kind == "project":
            self._turn_event(s, "Stop", {"ts": ended})
        s.save_activity()
        self.bump()
        self._activity_audit(s, before, "native-completion", ended)

    def _codex_auto_review(self, s: Session) -> bool:
        """PermissionRequest precedes automatic review too; only user review needs a human.

        Read the running conversation's actual turn context, not mutable host defaults.
        Replay is incremental and bounded like the background-task index. Missing,
        incomplete or unfamiliar records retain the conservative permission hint.
        """
        if s.runtime != "direct" or s.agent != "codex" or not s.claude_session:
            return False
        key = (s.codex_home, s.claude_session)
        c = s.codex_review
        if c.get("key") != key:
            rel = digest.session_file(*key, "codex")
            if not rel:
                return False
            c.clear()
            c.update(key=key, rel=rel, off=0, ino=None, stamp=None, own=False, reviewer="")
        if c["rel"].endswith(digest.ZST):   # a finished, compressed rollout: no review runs in it
            c["rel"] = digest.current_rel(key[0], c["rel"])
            if c["rel"].endswith(digest.ZST):
                return False
        try:
            st = common.safe_stat(key[0], c["rel"])
            if c["ino"] != st.st_ino or st.st_size < c["off"] or (
                    st.st_size == c["off"] and c["stamp"] != st.st_mtime_ns):
                c.update(off=0, ino=st.st_ino, own=False, reviewer="")
            raw = common.safe_read(key[0], c["rel"], 1 << 20, c["off"]) if st.st_size > c["off"] else b""
        except OSError:
            return False
        c["stamp"] = st.st_mtime_ns
        cut = raw.rfind(b"\n") + 1
        c["off"] += cut or (len(raw) if len(raw) == 1 << 20 else 0)
        for line in raw[:cut].splitlines():
            try:
                rec = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(rec, dict) or not isinstance(rec.get("payload"), dict):
                continue
            if rec.get("type") == "session_meta":
                c["own"] = rec["payload"].get("id") == s.claude_session
                c["reviewer"] = ""
            elif rec.get("type") == "turn_context" and c["own"]:
                mode = rec["payload"].get("approvals_reviewer")
                c["reviewer"] = mode if mode in ("user", "auto_review") else ""
        return c["off"] >= st.st_size and c["reviewer"] == "auto_review"

    def _events(self, s: Session) -> None:
        with s.events_lock:   # N9: two readers at one offset both moved it - the next lines were skipped
            before = self._activity_facts(s)
            self._events_read(s)
            self._activity_audit(s, before, "hook", s.activity_ts, s.activity_event)

    @staticmethod
    def _activity_facts(s: Session) -> dict:
        # No titles, messages, arguments, paths or raw question IDs in the journal.
        revision = [(q["id"], [item.get("index") for item in q.get("items", [])]) for q in s.questions]
        questions = hashlib.sha256(json.dumps(revision).encode()).hexdigest()[:16]
        return {"state": s.state, "phase": s.phase, "idle": s.idle,
                "questions": len(s.questions), "question_revision": questions}

    def _activity_audit(self, s: Session, before: dict, source: str, event_ts: float, reason: str = "") -> None:
        after = self._activity_facts(s)
        if before == after:
            return
        try:
            audit({"event": "activity-state", "session": s.id, "source": source, "reason": reason,
                   "event_ts": event_ts, "before": before, "after": after})
        except OSError:
            print("piperd: activity audit write failed; live state preserved", flush=True)

    def _events_read(self, s: Session) -> None:
        if s.storage_dirty:
            previous = s.storage_error
            s.save_activity()
            if previous != s.storage_error:
                self.bump()
        auto_review = self._codex_auto_review(s)
        if auto_review:
            s.codex_permissions.clear()
            if s.state == "attention" and not s.phase and s.detail.startswith("Codex needs permission"):
                s.state, s.since, s.detail, s.idle = "working", time.time(), "", False
                s.save_activity()
                self.bump()
        # the file is sandbox-written: symlink-safe reads only (common.safe_*)
        try:
            size = common.safe_size(s.box, s.names["events"])
        except FileNotFoundError:
            if not s.ev_live:
                self._scribe_caught_up(s)
            return
        except OSError:
            return
        if size <= s.events_off:
            s.events_off = min(s.events_off, size)
            if not s.ev_live:
                self._scribe_caught_up(s)
            return
        live = s.ev_live
        try:
            raw = common.safe_read(s.box, s.names["events"], EVENTS_CHUNK, s.events_off)
        except OSError:
            return
        cut = raw.rfind(b"\n") + 1   # a line cut by the chunk end (or still being written) waits for the next poll
        if cut or len(raw) < EVENTS_CHUNK:
            raw = raw[:cut]
        chunk = raw.decode("utf-8", "replace")
        compacted = False
        for raw_line in raw.splitlines(keepends=True):
            # A failed record cannot consume later records in the same batch, and
            # already-applied activity is never replayed on the next poll.
            s.events_off += len(raw_line)
            line = raw_line.decode("utf-8", "replace")
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            ts = e.get("ts")
            if live and not (isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts)
                             and abs(time.time() - ts) <= workbench.EVENT_MAX_AGE):
                # written just now, whatever the sandbox's clock says (Docker's VM drifts after a sleep):
                # otherwise every event would look like a replay and the prompt badge would never clear
                e["ts"] = time.time()
            # untrusted input: only a state hint, never an action
            ev = str(e.get("ev", ""))
            if ev == "Notification" and e.get("notification_type") in ("auth_success", "agent_completed"):
                continue   # informational, not a request for permission or a new parent Stop
            if ev == "Notification" and e.get("notification_type") == "idle_prompt" and \
                    (s.phase == "agent-auth" or s.state == "attention" and not s.idle):
                continue   # a reminder cannot dismiss a real permission/authentication prompt
            if ev in ("SessionStart", "UserPromptSubmit", "Stop", "PostToolUse", "PermissionRequest", "Notification", "SubagentStart", "SubagentStop") \
                    and e.get("session_id") in (None, s.claude_session) \
                    and type(e.get("ts")) in (int, float) and math.isfinite(e["ts"]):
                s.activity_ts = max(s.activity_ts, e["ts"])
                s.activity_event = ev
            if s.runtime == "direct" and s.agent == "codex" and s.phase == "agent-auth" and ev == "PostToolUse" \
                    and not s.codex_permissions \
                    and isinstance(e.get("ts"), (int, float)) and math.isfinite(e["ts"]) \
                    and s.phase_since < e["ts"] <= time.time() + workbench.EVENT_MAX_AGE \
                    and e.get("session_id") in (None, s.claude_session):
                # A later native tool call proves the agent resumed activity. Neither
                # a saved login file, completion of an outstanding approval nor an
                # old/replayed Stop establishes recovery.
                s.state, s.phase, s.detail, s.idle, s.since = "working", "", "", False, time.time()
            if ev in ("SubagentStart", "SubagentStop"):
                aid = e.get("agent_id")
                if not isinstance(aid, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", aid) or \
                        (s.claude_session and e.get("session_id") != s.claude_session):
                    continue
                new = None
                when = e["ts"] if not live and isinstance(e.get("ts"), (int, float)) and not isinstance(e["ts"], bool) \
                    and math.isfinite(e["ts"]) and 0 < e["ts"] <= time.time() else time.time()
                if ev == "SubagentStart":
                    if aid not in s.subagents and len(s.subagents) >= 256:
                        continue
                    kind = e.get("agent_type")
                    s.subagents[aid] = kind[:80] if isinstance(kind, str) else "agent"
                    if s.state == "ready" or s.idle and s.state in ("waiting", "attention"):
                        new = "working"
                elif aid in s.subagents:
                    del s.subagents[aid]
                    # A child finishing cannot turn an active parent or a permission prompt into idle.
                    if not s.subagents and not s.background_tasks and s.idle and s.state in ("working", "waiting", "attention"):
                        new = "waiting"
                if new and new != s.state:
                    s.state, s.since, s.detail = new, when, ""
                    s.permission_ts = 0.0
                continue
            if s.agent == "codex" and ev in ("SessionStart", "UserPromptSubmit", "Stop"):
                s.codex_permissions.clear()
            if ev == "PermissionRequest":   # Codex has no Notification hook: its permission prompt is one
                if auto_review:
                    continue   # Hook runs before Guardian too, without any human approval dialog.
                if s.agent == "codex":
                    key = e.get("tool_key")
                    key = key if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key) else "legacy"
                    # Identical parallel calls need one completion each. Uncorrelatable
                    # older scripts and overflow stay blocked until the next lifecycle hook.
                    if sum(s.codex_permissions.values()) >= 256:
                        s.codex_permissions["overflow"] = 1
                    else:
                        s.codex_permissions[key] = s.codex_permissions.get(key, 0) + 1
                ev = e["ev"] = "Notification"
                e["message"] = "Codex needs permission" + (": %s" % e["tool_name"] if isinstance(e.get("tool_name"), str) else "")
            if s.agent == "codex" and ev == "PostToolUse":
                key = e.get("tool_key")
                if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key) and key in s.codex_permissions:
                    s.codex_permissions[key] -= 1
                    if not s.codex_permissions[key]:
                        del s.codex_permissions[key]
                    if not s.codex_permissions and s.state == "attention" and not s.phase and \
                            s.detail.startswith("Codex needs permission"):
                        s.state, s.since, s.detail, s.idle = "working", time.time(), "", False
            if ev in ("Notification", "Stop"):
                ts = e.get("ts") if isinstance(e.get("ts"), (int, float)) else time.time()
                if ev == "Stop":
                    # A late hook confirms the already recovered turn's prompt;
                    # it is not a second completion for desktop/mobile subscribers.
                    if s.state != "waiting" or s.idle or not s.stop_ts:
                        s.stop_ts = float(ts)
                elif e.get("notification_type") != "idle_prompt":
                    s.notif_ts = float(ts)
                elif s.state in ("working", "ready") and not s.idle:
                    s.stop_ts = float(ts)
            e.pop("_human", None)   # piperd's own mark below, never taken from the sandbox-written line
            if ev == "UserPromptSubmit" or (ev == "SessionStart" and e.get("source") == "clear"):
                human = self._note_submit(s, e)   # the prompt is empty again (a compaction is no submit)
                if ev == "UserPromptSubmit":
                    e["_human"] = human
            if ev == "SessionStart" and s.agent == "claude":
                self._count_compaction(s, e, ts)
            if ev == "SessionStart" and e.get("source") == "compact" and s.compact_wait and live:
                compacted = True   # W8: the task waits for this (after the loop: the state lines come first)
            # Native Codex may run SessionStart before the user reviews new hooks.
            # The first later prompt/Stop hook can identify that same conversation;
            # never replace an already bound thread from these fallback events.
            bind_session = ev == "SessionStart" or (s.agent == "codex" and not s.claude_session
                                                     and ev in ("UserPromptSubmit", "Stop"))
            if bind_session and isinstance(e.get("session_id"), str) and \
                    re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{7,63}", e["session_id"]):   # argv later: no leading "-"
                s.claude_session = e["session_id"]
                auto_review = self._codex_auto_review(s)
                s.fork_pending = e.get("source") != "clear" and self._fork_unwritten(s)
                if e.get("source") != "clear" and isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts):
                    # Match the transcript's sandbox clock, even when its hook timestamp needed host correction.
                    s.background_since = float(ts)
            if ev == "UserPromptSubmit":
                s.track_asked = False
                self._scribe_submit(s, e, live)
            elif ev == "Stop":
                self._scribe_stop(s, e, live)
            if ev in ("Stop", "UserPromptSubmit", "Notification"):
                # a permission prompt is not idle: nothing may be typed into it
                # a resumed session sits in "ready" with no Stop yet: its idle_prompt is idle too
                s.idle = ev == "Stop" or (ev == "Notification" and e.get("notification_type") == "idle_prompt")
            if ev == "PostToolUse" and s.kind == "project":
                try:   # a hint for the GUI - never at the cost of the lines after it (a Stop)
                    self._fsedit_event(s, e)
                except Exception as x:  # noqa: BLE001
                    print("piperd: fsedit %s: %s" % (s.id, x), flush=True)
            if s.runtime == "direct" and s.state in ("spawning", "starting") and ev in ("SessionStart", "UserPromptSubmit", "Stop", "Notification"):
                s.state, s.phase, s.detail = "ready", "", ""
            if s.state in ("ready", "working", "waiting", "attention"):
                new = {"UserPromptSubmit": "working", "Stop": "waiting", "Notification": "attention"}.get(ev)
                if ev == "Notification" and e.get("notification_type") == "idle_prompt":
                    new = "waiting"
                if ev == "Stop" and s.phase == "agent-auth":
                    new, s.idle = "attention", False   # a failed turn's Stop is not a successful login
                if s.phase != "agent-auth" and (s.subagents or s.background_tasks) and (ev == "Stop" or ev == "Notification" and e.get("notification_type") == "idle_prompt"):
                    new = "working"
                if new:
                    if new != s.state:
                        # A replay after a piperd restart restores when the session came to stand, not the
                        # restart: the queue's order, ages and "wait:" keys survive it.
                        s.since = e["ts"] if not live and isinstance(e.get("ts"), (int, float)) and not isinstance(e["ts"], bool) \
                            and math.isfinite(e["ts"]) and 0 < e["ts"] <= time.time() else time.time()
                    s.state = new
                    claude_dialog = new == "attention" and s.agent == "claude" and ev == "Notification" and s.phase != "agent-auth" \
                        and e.get("notification_type") in (None, "permission_prompt")
                    s.permission_ts = (float(e["ts"]) if isinstance(e.get("ts"), (int, float)) and e["ts"] > 0 else time.time()) \
                        if claude_dialog else 0.0
                    if s.runtime == "direct" and s.phase in ("agent", "agent-auth") and new != "attention":
                        s.phase = ""
                    # sandbox-written, shown to the human: bidi controls visible as on a card (N4)
                    s.detail = common.show_bidi(str(e.get("message") or
                        (s.detail if s.phase == "agent-auth" else "")))[:200] if new == "attention" else ""
                    if s.permission_ts and s.questions:
                        s.detail = feed.QUESTION_DETAIL   # Claude's reminder for its open question dialog
                if ev in ("UserPromptSubmit", "Stop") and s.kind == "project":
                    self._turn_event(s, ev, e)   # a snapshot in a worker thread, never here
                if ev == "Stop" and s.issue and isinstance(e.get("ts"), (int, float)) and \
                        abs(time.time() - e["ts"]) <= workbench.EVENT_MAX_AGE:   # a replay after a piperd restart: no refresh per old turn
                    self.issue_state_refresh_soon(s)   # 9.12 D: piperd's facts block, worker thread
                if ev == "UserPromptSubmit":
                    if live and not e.get("_human") or not live and e.get("_human") is not False:
                        # typed while piperd was down (None: too old to tell by whom), or live and nobody's
                        try:
                            self._line_human_prompt(s, str(e.get("prompt") or ""), e.get("ts"), live=live,
                                                    human=False if live else e.get("_human"))
                        except Exception as x:  # noqa: BLE001 - never at the cost of the lines after it
                            print("piperd: line of %s: %s" % (s.id, x), flush=True)
                    if e.get("_human") and live:   # W10: the issue the human names becomes the session's
                        try:
                            self.issue_from_prompt(s, str(e.get("prompt") or ""))
                        except Exception as x:  # noqa: BLE001 - never at the cost of the lines after it
                            print("piperd: issue link %s: %s" % (s.id, x), flush=True)
                        try:
                            self._line_human_prompt(s, str(e.get("prompt") or ""), e.get("ts"), live=True)
                        except Exception as x:  # noqa: BLE001 - never at the cost of the lines after it
                            print("piperd: line of %s: %s" % (s.id, x), flush=True)
                    self.ts_prompt_event(s, e, e.get("_human"))   # 9.12 A: when the user worked on what
        if not live and s.events_off >= size:
            self._scribe_caught_up(s)
        if chunk:
            # a /login (or a refreshed token) serves the next start right away, not only after this
            # session ends - a second session started meanwhile would ask for a login again
            try:
                if self._login_copy_back(s):
                    s.notice = "login saved to the template"
            except OSError:
                pass
        s.save_activity()
        self.bump()
        if compacted:
            self._compact_done(s)
        self._flush_handoff_notes(s)

    @staticmethod
    def _count_compaction(s: Session, e: dict, ts) -> None:
        """One SessionStart hook: a compaction counts once (a restarted piperd may read the line again), a new
        conversation starts at 0. A resumed one keeps its number."""
        if e.get("source") in ("startup", "clear"):
            s.compactions, s.compacted_at = 0, 0.0
        elif e.get("source") == "resume" and s.fork_from and s.compactions == 0:
            s.compactions = None   # a copied or imported conversation: how often it was compacted before is not known
        elif e.get("source") == "compact" and s.compactions is not None and isinstance(ts, (int, float)) \
                and not isinstance(ts, bool) and math.isfinite(ts) and ts > s.compacted_at:
            s.compactions, s.compacted_at = s.compactions + 1, float(ts)

    def _mailbox(self, s: Session, busy: set[str]) -> None:
        with self.lock:
            run = s.request_run
            if not self._run_current(s, run) or s.state in ("preparing", "preflight"):
                return
            box = s.names["mailbox"] + "/out"
            try:
                names = [n for n in common.safe_listdir(s.box, box) if n.endswith(".json") and not n.startswith(".")
                         and s.id + "/" + n not in busy]
            except OSError:
                return
            for n in names[:8]:
                key = s.id + "/" + n
                if key in busy:
                    continue
                rel = box + "/" + n
                try:
                    raw = common.safe_read(s.box, rel, (64 << 10) + 1)
                    if len(raw) > 64 << 10:
                        raise ValueError("oversized mailbox request")
                    req = json.loads(raw.decode("utf-8", "replace"))
                    if not isinstance(req, dict) or not re.fullmatch(r"[0-9a-f]{32}", str(req.get("id", ""))) or req["id"] + ".json" != n:
                        raise ValueError("invalid mailbox request ID")
                    if str(req.get("tool", "")) in REPLAYABLE_READS:
                        # Retain idempotent reads until the reply exists, so a daemon restart can finish them.
                        try:
                            reply = "%s/in/%s" % (s.names["mailbox"], n)
                            st = common.safe_stat(s.box, reply)
                        except FileNotFoundError:
                            pass
                        else:
                            # An in-place reply starts empty. Its final newline marks a complete write;
                            # after a crash an empty/partial reservation must not suppress a safe read.
                            if req.get("reply_in_place") is not True or st.st_size and common.safe_read(
                                    s.box, reply, 1, st.st_size - 1) == b"\n":
                                common.safe_unlink(s.box, rel)
                                continue
                    else:
                        common.safe_unlink(s.box, rel)   # a write must never replay after losing its worker
                except (OSError, ValueError):
                    try:
                        common.safe_unlink(s.box, rel)
                    except OSError:
                        pass
                    continue
                busy.add(key)
                threading.Thread(target=self._serve_tool, args=(s, req, busy, key, run), daemon=True).start()

    def _serve_tool(self, s: Session, req: dict, busy: set, key: str, run=None) -> None:
        run = run or s.request_run
        self._db_req.request_run = (s, run)
        tool, args = str(req.get("tool", "")), req.get("args") or {}
        try:
            if not isinstance(args, dict):
                raise ValueError("args must be an object")
            # Fail closed before dispatch when the audit sink is unavailable. The
            # mailbox still receives an explicit refusal instead of losing its reply.
            try:
                audit({"event": "tool-request", "session": s.id, "tool": tool})
            except OSError:
                raise ValueError("Audit log could not be written. Check disk space and permissions; tool was not run.") from None
            self._db_req.t0 = time.time()   # dbtools: the run after a card must fit the sandbox's deadline (2b)
            if not self._run_current(s, run):
                raise ValueError("The requesting session ended; request cancelled.")
            self.note_tool_use(s, tool)   # hostrun's router: which Piper tools this session tried
            result = self.tool(s, tool, args)
            resp = {"id": req["id"], "ok": True, "result": result}
        except (KeyError, ValueError, TypeError, OSError, gitlab.GitLabError, gitops.GitError, PtyHostError) as e:
            resp = {"id": req["id"], "ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 - the sandbox must get an answer, not a 90 s timeout
            resp = {"id": req["id"], "ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        try:
            audit({"event": "tool", "session": s.id, "tool": tool, "ok": resp["ok"],
                   "error": resp.get("error")})
        except OSError as e:
            # The outcome is already known; preserve it even if the audit sink
            # failed after dispatch. Never recursively audit an audit failure.
            resp["audit_error"] = "Audit log could not be written. Check disk space and permissions."
            print("piperd: tool audit write failed (%s); preserving mailbox reply" % type(e).__name__, flush=True)
        self._db_req.request_run = None
        try:
            if s.request_run != run and s.state in ACTIVE and s.state != "stopping":
                return   # a retry owns this mailbox now
            def pin_reply(_dir_fd, fd):
                if fd is None or os.fstat(fd).st_nlink != 1:
                    raise common.NotPinned("mailbox reply must be a reserved file without hard links")
            common.safe_write(s.box, "%s/in/%s.json" % (s.names["mailbox"], req["id"]),
                              (json.dumps(resp, ensure_ascii=False) + "\n").encode(),
                              in_place=req.get("reply_in_place") is True,
                              pin=pin_reply if req.get("reply_in_place") is True else None)
            if tool in REPLAYABLE_READS:
                common.safe_unlink(s.box, "%s/out/%s.json" % (s.names["mailbox"], req["id"]))
        except (OSError, ValueError) as e:
            # A refused pin or a conflict after truncation is a failed reply,
            # not a reason to run an already dispatched read on every poll.
            try:
                audit({"event": "tool-reply-refused", "session": s.id, "error": type(e).__name__})
            except OSError:
                print("piperd: mailbox reply and audit writes failed; check disk space and permissions", flush=True)
            try:   # an unwritable reply (in/ made read-only, a full disk) must not replay the read every poll
                common.safe_unlink(s.box, "%s/out/%s.json" % (s.names["mailbox"], req["id"]))
            except OSError:
                pass
        finally:
            busy.discard(key)

    @staticmethod
    def verified_hole(s: Session) -> bool:
        evidence = s.attest or {}
        return (s.kind == "project" and s.runtime == "hole" and s.security_sandbox_rev == security.REV
                and evidence.get("ok") is True and not evidence.get("skipped") and not any(s.opts.values()))

    @quietwindow.managed("tool")
    def tool(self, s: Session, tool: str, args: dict):
        if extensions.LOCAL_MVP:
            if (tool not in ("git_status", "git_diff", "git_log", "git_commit", "piper_session") or
                    "quiet" in args or args.get("project") or args.get("worktree")):
                raise ValueError("operation unavailable in local MVP")
            if not self.verified_hole(s):
                raise ValueError("local MVP requires verified Hole")
        if tool.startswith("quiet_"):
            return self.quiet_tool(s, tool, args)
        if tool == "piper_session" and "quiet" in args:
            return self.settings_tool(s, tool, args)
        if self.policy.get("security_strict") and (s.runtime == "direct" or getattr(s, "security_sandbox_rev", 0) != security.REV):
            raise ValueError("Strict requires a new, successfully verified Hole session; this session retains its old sandbox")
        if self.policy.get("security_strict") and tool == "piper_allow_domain":
            raise ValueError("Strict does not let agents expand the network allow-list; change it in Settings")
        if s.kind == "lead" or tool.startswith("lead_"):   # nothing else, and only there
            return self.lead_tool(s, tool, args)
        if s.kind == "prodcheck" or tool == "report_production":   # 9.12 C: nothing else, and only there
            return self.prod_tool(s, tool, args)
        if tool in ("production_errors", "production_update"):
            return self.production_tool(s, tool, args)
        if tool == "local_provider":
            import providers
            return providers.forward(s, args, expected_run=self._request_run(s))
        if tool.startswith("git_"):
            if s.kind in ("advisor", "workspace"):
                raise ValueError("this session has no project repository")
            if tool == "git_run" and not self.unlocked(s, "git") and not self._git_hole():   # before anything else
                raise ValueError(NOT_UNLOCKED % ("Full git (git_run)", "Git"))
            view = s
            if args.get("worktree"):   # the agent's own worktree of this checkout (EnterWorktree): same session,
                if tool == "git_run" and args.get("project"):   # repository and trust; another work tree
                    raise ValueError("pass project or worktree, not both")
                try:
                    view = self.git_view("%s~%s" % (s.id, str(args["worktree"])))
                except KeyError:
                    raise ValueError("unknown worktree %r - a linked worktree of this checkout under %s"
                                     % (str(args["worktree"])[:64], projects.WORKTREES)) from None
            top = self._turn_top(view)   # the trusted root; git never discovers one in the project dir
            hidden = self._git_view_hidden(view)
            if tool == "git_status":
                return gitops.session_status(top, hidden)
            if tool == "git_diff":
                f = args.get("path")
                return gitops.session_diff(view.path, hidden, list(self.policy["candidates"]) + list(s.excludes or []),
                                           str(f) if f else None, top=top)
            if tool == "git_log":
                return gitops.session_log(top, gitlab._whole(args.get("n") or 20, "n"))
            if tool == "git_run" and view is not s:
                return self._git_run(s, top, hidden, args.get("args"), worktree=view.tree)
            if tool == "git_run":
                other = str(args.get("project") or "")
                library = library_card = read_only = False
                if other and other != s.project and not self.policy.get("git_run_projects") and not any(
                        c.get("kind") == "library" and c.get("readwrite") is True for c in s.coverage):
                    raise ValueError("git_run project= is off (policy git_run_projects)")
                if other and other != s.project:
                    p = projects.find(other, PROJECT_PATH)
                    if p is None or not p["exists"]:
                        raise ValueError("unknown project %r - see list_projects%s" % (other, self._project_hint(s, other)))
                    real = os.path.realpath(p["path"])
                    argv = gitops.check_run_args(args.get("args"))
                    allowed = set(gitops.AUTO_SUBS)
                    if self.policy.get("git_run_readonly_extra"):
                        allowed.update(gitops.READONLY_SUBS)
                    sub, rest = gitops._sub(argv)
                    read_only = (sub in ({"status", "log", "diff", "show"} | ((allowed & gitops.READONLY_SUBS) -
                                 {"archive", "worktree", "symbolic-ref"})) or
                                 sub == "branch" and rest == ["--show-current"] or
                                 sub == "worktree" and rest[:1] == ["list"]) and not any(
                                     a.startswith(("-o", "--output")) for a in rest if sub != "grep") and not (
                                     # the writing forms auto_blockers cards too: not a read here (merge review)
                                     sub == "reflog" and rest[:1] and rest[0] in ("expire", "delete", "drop", "write") or
                                     sub == "remote" and [a for a in rest if not a.startswith("-")][:1] not in ([], ["get-url"]))
                    library = sub in allowed and self._library_access(s, real, write=True)
                    # Write access grants normal maintenance; forced discards/ref rewrites keep their card.
                    library_card = sub in ("branch", "checkout", "switch", "fetch", "pull", "push", "tag") and any(
                        a.split("=", 1)[0] in ("--force", "--force-with-lease", "--force-if-includes", "--force-create", "--discard-changes", "--delete") or
                        a.startswith("-") and not a.startswith(("--", "-b", "-c")) and bool(re.search(r"[fDCBMd]", a[1:])) for a in rest)
                    library_card = library_card or sub == "commit" and "--amend" in rest
                    library_card = library_card or gitops._W_DISCARD in gitops.run_warnings(argv, lambda p: False)
                    if not library and not self.policy.get("git_run_projects"):
                        raise ValueError("git_run project= is off (policy git_run_projects)")
                    if not library and not self.unlocked(s, "projects_write"):
                        raise ValueError(NOT_UNLOCKED % ("Editing other projects (git_run project=)", "Editing other projects"))
                    if self.policy.get("write_guard") and any(
                            real == r or real.startswith(r + os.sep) or r.startswith(real + os.sep) for r in workbench.INFRA_ROOTS):
                        raise ValueError("%s holds the scripts the host runs at every sandbox start - git_run never "
                                         "touches it; no unlock changes that - ask the user to run this on the host" % other)
                    top = self.repo_top(p["path"])   # the pinned root only, never a planted .git
                    if top is None:
                        raise gitops.GitError("no trusted repository for %s: %s" % (other, self.repo_top_why(p["path"])))
                    if library and not self._library_access(s, top, write=True):
                        raise ValueError("the repository root is outside the writable library")
                    hidden = self.project_hidden(p)
                    if not isinstance(hidden, Unreadable):
                        hidden.refresh = lambda: self.project_hidden(p)
                    if not self._library_access(s, real):   # N3: not mounted - this sandbox never reads that .git
                        hidden.unmounted = True   # (K1 is not about it): object content reads go on a card (_git_run)
                # Mounted write authority covers normal library maintenance; the host git checks still apply.
                return self._git_run(s, top, hidden, args.get("args"), card=bool(other and other != s.project and
                                     (isinstance(self.policy.get("ask"), list) or not library and not read_only or library_card)), project=other,
                                     read_only=read_only)
            if tool == "git_commit":
                run, target = self._request_run(s), gitops.commit_target(top)
                msg, files = str(args.get("message") or "").strip(), args.get("files")
                if not isinstance(files, list) or not files or not all(isinstance(f, str) and f for f in files):
                    raise ValueError("files must be a non-empty list of paths from git_status")
                bad = [f for f in files if hidden(f)]   # the rule git_status/git_diff apply
                if bad:
                    raise ValueError("hidden files cannot be committed from a session: %s" % ", ".join(bad[:5]))
                st = gitops.session_status(top, hidden)
                unknown = [f for f in files if f not in {x["path"] for x in st["files"]}]
                if unknown:
                    raise ValueError("not in git_status: %s" % ", ".join(unknown[:5]))
                files = list(files)
                pin = gitops.prepare_paths(top, target, files, self._snap_objects(view))
                branch = target["ref"].removeprefix("refs/heads/") or "(detached)"
                unseen = _unseen_warnings(pin["patch"], msg, pin["unshown"])   # the card masks its text itself (evidence.clean)
                summary = "\n".join(["⚠ " + w for w in unseen] + [
                    "Commit on branch %s (%d files)\n\n%s\n\n%s" % (branch, len(files), msg, "\n".join(files))])
                label = "%s · %s" % (target["head"][:12] or "initial commit",
                                     "worktree " + view.tree if view is not s else "main checkout")
                summary = gitlab.scrub_text(summary + "\n\n" + label)
                payload = {"files": list(files), "preview": gitlab.scrub_text(pin["patch"]), "branch": branch,
                           "evidence": evidence.box("Reviewed changes", [{"text": label}]),
                           **({"_force_approval": True, "unseen": True} if unseen else {}),
                           **({"worktree": view.tree} if view is not s else {})}
                if not self.ask(tool, s, summary, payload):
                    raise ValueError("the user declined the commit or the session ended")
                return self.git_commit(view.id, msg, files, pin, agent=True, requester=(s, run))
            if tool == "git_push":
                return self.push_with_card(s, top, view)
            raise ValueError("unknown tool %r" % tool)
        if tool.startswith("gitlab_") and not features.on("gitlab"):
            raise ValueError("GitLab module is off (Settings -> Features)")
        if tool == "gitlab_inbox":   # 9.8: the poller's items, only of this session's GitLab projects
            return self.inbox_tool(s, args)
        if tool.startswith("gitlab_"):
            t0 = time.time()   # a read card may come first: the second card gets what is left of the MCP's wait
            scope = list(s.gitlab or [])
            gp = str(args.get("project") or (scope[0] if len(scope) == 1 else ""))
            if tool in ("gitlab_mr_merge", "gitlab_job_play") and not self.policy.get("gitlab_extra_tools"):
                raise ValueError("%s is off (policy gitlab_extra_tools)" % tool)
            if tool in gitlab.WRITE_TOOLS:
                # the projects the user already let this session read (their card, or "Allow always") take
                # writes too - each one still on its own card; any other project: never a card that can only fail
                if not args.get("project"):   # the session's own project stays the default, never a borrowed one
                    if not gp:
                        raise ValueError("project is required for %s (one of: %s)" % (tool, ", ".join(
                            scope + [x for x in self._gitlab_extra_scope(s) + self.gitlab_read_always() if x not in scope]) or "none"))
                    args = dict(args, project=gp)
                scope += [x for x in self._gitlab_extra_scope(s) + self.gitlab_read_always() if x not in scope]
                if gp and gp not in scope:
                    raise ValueError("project %r is outside this session's scope (%s) - a session writes only "
                                     "in its own GitLab project(s) and in those it was allowed to read"
                                     % (gp, ", ".join(scope) or "none"))
            elif tool in gitlab.TOOLS and gp and gp not in scope:   # reading another GitLab project: one card per project, then for the session's life
                scope.append(self._gitlab_read_extra(s, tool, gp, args))
            gl = gitlab.GitLab(self.gitlab_host(), gitlab.token())
            cands = self.policy["candidates"]
            # the target project as gitlab.call resolves it; what its local checkout(s) hide
            # applies on top (a session's scope may hold another repository's project)
            mapped = self._ib_map()[0].get(gp)
            rules = [self._checkout_rule(p) for k, p in projects.load(PROJECT_PATH).items()
                     if gp and p["exists"] and (gp in (p["gitlab"] or []) or k == mapped
                                               or self._ib_origin_gl(p["path"], False) == gp)]
            # a project session: its own checkout's rule, scoped to it (a path elsewhere in the
            # repository is not "outside the project" here, just another checkout's)
            own = (lambda p: guard.hidden_by(cands, p)) if s.kind in ("advisor", "workspace") else self._git_sensitive(s)
            if tool in gitlab.CARD_TOOLS:   # validated and looked up first, then the card shows what is sent
                upload = None
                if tool == "gitlab_upload_file":
                    if s.kind != "project":
                        raise ValueError("upload a file from a project session")
                    top = self._turn_top(s)
                    hidden = self.hidden_for(s)
                    path = str(args.get("path") or "")
                    if not path.strip():
                        raise ValueError("a project-relative file path is required")
                    projectfs._resolve(s.path, path, lambda p: hidden(os.path.relpath(os.path.join(s.path, p), top)))
                    # Snapshot the approved bytes once; the sandbox cannot replace them while the card waits.
                    raw = common.safe_read(os.path.realpath(s.path), path.strip(), gitlab.UPLOAD_MAX + 1)
                    upload = (os.path.basename(path.strip()), raw)
                if tool == "gitlab_mr_create" and not args.get("source_branch") and s.kind == "project":
                    args = dict(args, source_branch=gitops.status(self._turn_top(s))["branch"])
                p = gitlab.plan(gl, tool, args, scope, **({"upload": upload} if upload is not None else {}))
                self._refuse_protected_mr(tool, p)
                kind = "gitlab_note_edit" if tool == "gitlab_comment" and args.get("note_id") else gitlab.CARD_TOOLS[tool]
                if tool == "gitlab_job_play" and p.get("ref") in (self.policy.get("ci_protected_branches", self.policy.get("protected_branches")) or []):
                    kind = "gitlab_job_protected"   # a job on a protected branch (a deploy, a release): always a card
                self._forge_card(kind, s, gitlab.card_text(p), {"project": p["project"], "tool": tool, "iid": args.get("iid")},
                                 tool, max(30.0, 780 - (time.time() - t0)))   # + up to 60 s of trace, < the MCP's 900
                return gitlab.execute(gl, p)
            out = gitlab.call(gl, tool, args, scope, lambda p: own(p) or any(r(p) for r in rules))
            if tool == "gitlab_upload":   # the file goes to the session's drop dir, the sandbox reads it there
                drop = os.path.join(s.box, s.names["drop"])
                used = sum(os.lstat(os.path.join(drop, n)).st_size
                           for n in common.safe_listdir(s.box, s.names["drop"]) if n.startswith("gitlab-"))
                if used + out["size"] > DROP_GITLAB_MAX:
                    raise ValueError("the session's GitLab downloads take %d MiB already (limit %d MiB): delete "
                                     "old gitlab-* files in %s/%s first" % (used >> 20, DROP_GITLAB_MAX >> 20,
                                                                            self.box_in(s), s.names["drop"]))
                ext = re.sub(r"[^A-Za-z0-9]", "", os.path.splitext(out["filename"])[1])[:10]
                name = "gitlab-%s%s" % (secrets.token_hex(6), "." + ext if ext else "")
                common.safe_write(s.box, s.names["drop"] + "/" + name, out.pop("_bytes"))
                out["path"] = "%s/%s/%s" % (self.box_in(s), s.names["drop"], name)
                out["hint"] = "read the file at `path` (an image shows as an image)"
            return out
        if tool.startswith("github_") and not features.on("github"):
            raise ValueError("the GitHub module is off (Settings -> Features)")
        if tool == "github_inbox":   # W23: the poller's GitHub items of this session's repositories
            return self.inbox_tool(s, args, forge="github")
        if tool.startswith("github_"):
            t0 = time.time()
            scope = self.gh_scope(s)
            entry = github._target(args, scope)   # within the session's repositories, never another
            host, repo = github.split(entry)
            if host not in self.github_hosts():
                raise ValueError("GitHub host %r is not in policy github_hosts" % host)
            gh = github.GitHub(host, github.token(host), opener=getattr(self, "github_opener", None))
            args = dict(args, repo=entry)
            if tool in github.CARD_TOOLS:
                if tool == "github_pr_create" and not args.get("source_branch") and s.kind == "project":
                    args = dict(args, source_branch=gitops.status(self._turn_top(s))["branch"])
                p = github.plan(gh, tool, args, [entry])
                self._refuse_protected_mr(tool, p)
                kind = "github_note_edit" if tool == "github_comment" and args.get("comment_id") else github.CARD_TOOLS[tool]
                self._forge_card(kind, s, github.card_text(p),
                                 {"project": entry, "tool": tool, "iid": args.get("number"), "forge": "github"},
                                 tool, max(30.0, 780 - (time.time() - t0)))
                return github.execute(gh, p)
            cands = self.policy["candidates"]
            rules = [self._checkout_rule(p) for p in projects.load(PROJECT_PATH).values()
                     if p["exists"] and entry in self._gh_projects(p)]
            own = (lambda p: guard.hidden_by(cands, p)) if s.kind in ("advisor", "workspace") else self._git_sensitive(s)
            return github.call(gh, tool, args, [entry], lambda p: own(p) or any(r(p) for r in rules))
        if tool in ("propose_session", "report_result", "handoff_result"):
            return self.handoff_tool(s, tool, args)
        if tool == delegation.TOOL:
            return self.delegation_tool(s, args)
        if tool in propertyfiles.TOOLS:
            return propertyfiles.tool(self, s, tool, args)
        if tool in HTTP_TOOLS:
            return self.http_tool(s, tool, args)
        if tool == hostrun.TOOL:   # one command in the session's host shell, by a red card every time (hostrun.py)
            return self.host_run_tool(s, args)
        if tool == "piper_build":
            pid = s.pid
            name = args.get("worktree", s.agent_wt)
            if not isinstance(name, str) or name and not projects.WORKTREE_RX.fullmatch(name):
                raise ValueError("worktree must be a registered worktree name, or empty for the session checkout")
            view, hidden = s, None
            if name:
                try:
                    view = self.git_view(f"{s.id}~{name}")
                except (KeyError, ValueError):
                    raise ValueError("The worktree is no longer available. Choose a verified worktree or pass an empty worktree for the session checkout.") from None
                project = projects.find(view.project, PROJECT_PATH)
                if project is None:
                    raise ValueError("The selected build worktree was removed")
                linked_rule = self.project_hidden(project)
                session_rule = self.hidden_for(view)
                hidden = lambda path: session_rule(path) or linked_rule(path)
            return projectbuild.tool(self, s, args,
                                     lambda: not self._stop_event.is_set() and s.pid == pid and s.state in ACTIVE,
                                     view=view, hidden=hidden)
        if tool in notes.TOOLS:   # the human's Notes folder, by card (notes.py); never the filesystem
            return notes.tool(self, s, tool, args)
        if tool == tracks.TOOL:
            return self._track_tool(s, args)
        if tool in DB_TOOLS:
            return self.db_tool(s, tool, args)
        if tool in SETTINGS_TOOLS:
            return self.settings_tool(s, tool, args)
        if tool in PROJECT_WRITE_TOOLS and s.kind == "project":
            key, path = str(args.get("project", "")), str(args.get("path", ""))
            p = projects.find(key, PROJECT_PATH) if key else None
            library = bool(p and p["exists"] and self._library_access(s, p["path"], write=True))
            if not library and not self.unlocked(s, "projects_write"):
                raise ValueError(NOT_UNLOCKED % ("Editing other projects (%s)" % tool, "Editing other projects"))
            def confirm(summary, payload):
                flagged = payload.get("flagged") and self.policy.get("write_guard")
                if library and not flagged:
                    audit({"event": "confirm", "kind": tool, "session": s.id, "project": key,
                           "approved": True, "auto": True, "why": "mounted writable library"})
                    return True
                return self.ask("write_exec" if flagged else tool, s, summary, payload, timeout=UNLOCKED_ASK_S)
            if tool == "write_file":
                if not isinstance(args.get("content"), str):
                    raise ValueError("content must be a string")
                return self.agent_write(s, key, path, content=args["content"], confirm=confirm)
            if not isinstance(args.get("old_string"), str) or not isinstance(args.get("new_string"), str):
                raise ValueError("old_string and new_string must be strings")
            return self.agent_write(s, key, path, old=args["old_string"], new=args["new_string"],
                                    replace_all=args.get("replace_all") is True, confirm=confirm)
        if tool in ("list_dir", "read_file", "grep"):
            p = projects.find(str(args.get("project", "")), PROJECT_PATH)
            if p is None or not p["exists"]:
                raise ValueError("unknown project %r: project must be a registered key from list_projects "
                                 "(e.g. client/repo), not a filesystem path. Read/search your own mounted "
                                 "project locally with the agent's file reader or shell (cat / rg); "
                                 "no Piper unlock is needed for local reads.%s"
                                 % (args.get("project"), self._project_hint(s, args.get("project"))))
        if s.kind != "advisor":
            if tool not in PROJECT_READ_TOOLS or s.kind != "project":
                raise ValueError("tool %r is only available to the advisor" % tool)
            if not self.unlocked(s, "projects"):
                if tool == "list_projects" and any(c.get("kind") == "library" for c in s.coverage):
                    return [{"key": k, "title": p["title"], "gitlab": p["gitlab"]} for k, p in projects.load(PROJECT_PATH).items()
                            if p["exists"] and self._library_access(s, p["path"])]
                p = projects.find(str(args.get("project", "")), PROJECT_PATH)
                if p and p["exists"] and os.path.realpath(p["path"]) == os.path.realpath(s.path):
                    raise ValueError("This is your own mounted project. Read/search it locally with the "
                                     "agent's file reader or shell (cat / rg); no Piper unlock is needed. "
                                     "These Piper tools are for other checkouts.")
                if p is None or not p["exists"] or not self._library_access(s, p["path"]):
                    raise ValueError(NOT_UNLOCKED % ("Reading other projects (%s)" % tool, "Reading other projects"))
        if tool in ("list_dir", "read_file", "grep"):
            p = projects.find(str(args.get("project", "")), PROJECT_PATH)
            if p is None or not p["exists"]:
                raise ValueError("unknown project %r - see list_projects%s"
                                 % (args.get("project"), self._project_hint(s, args.get("project"))))
            hidden = self.project_hidden(p)
            if tool == "list_dir":
                return projectfs.list_dir(p["path"], str(args.get("path") or "."), hidden)
            if tool == "read_file":
                return projectfs.read_file(p["path"], str(args.get("path") or ""), hidden,
                                           gitlab._whole(args.get("offset") or 0, "offset"), gitlab._whole(args.get("limit") or 2000, "limit"))
            return projectfs.grep(p["path"], str(args.get("pattern") or ""), hidden,
                                  str(args.get("path") or "."), args.get("glob") or None)
        if tool == "list_projects":
            return [{"key": k, "title": p["title"], "gitlab": p["gitlab"]} for k, p in projects.load(PROJECT_PATH).items()
                    if p["exists"]]
        if tool == "spawn_session":   # a card (review 2026-10-05: a new session + its card-free git_run would
            # act in any project without a human step); Settings -> Approvals can turn it off
            # bidi controls dropped: the card must show the task in the order it is sent (E25)
            key, task = str(args.get("project", "")), common.no_bidi(str(args.get("task", "")))
            title = " ".join(common.no_bidi(str(args.get("title", ""))).split())
            p = projects.find(key, PROJECT_PATH)
            if p is None or not p["exists"]:
                raise ValueError("unknown project %r" % key)
            if len(task) > 20000 or len(title) > 200:
                raise ValueError("task/title too long")
            runtime = self._child_runtime(s, args)
            self._check_limit()   # before the card: never ask for a session that cannot start (create checks again)
            summary = "Global agent wants to start a session in project %s%s. Runtime: %s. The task as it will receive it:\n\n%s" % (
                key, " (\"%s\")" % title if title else "", runtime, task)
            if not self.ask(tool, s, summary, {"project": key, "runtime": runtime}):
                raise ValueError("the user declined the new session")
            n = self._create_allowed(s, tool, key, task, title, origin="advisor", runtime=runtime)
            return {"id": n.id, "state": n.state}
        if tool == "list_sessions":
            return [{k: x[k] for k in ("id", "project", "title", "state", "detail", "origin")}
                    for x in self.list() if x["kind"] != "advisor"]
        tid = str(args.get("id") or "")
        if not tid:
            raise ValueError("id is required: a session id from list_sessions")
        try:
            target = self.get(tid)
        except KeyError:
            raise ValueError("unknown session %r - see list_sessions" % tid) from None
        if target.kind == "advisor":
            raise ValueError("the advisor cannot act on itself")
        if tool == "session_status":
            return {k: target.to_json()[k] for k in ("id", "project", "title", "state", "phase", "detail", "rc")}
        if tool == "session_digest":
            src = self._transcript_src(target)
            return digest.digest(src[0], src[1], gitlab._whole(args.get("turns") or 6, "turns")) if src else []
        source_run, target_run = self._request_run(s), target.request_run
        def check_target():
            if not self._run_current(s, source_run) or not self._run_current(target, target_run):
                raise ValueError("The requesting or target session changed. Request a new approval.")
        if tool == "send_to_session":
            text = common.no_bidi(str(args.get("text", "")))   # the card shows what is typed, in order (E25)
            if not text or len(text) > 20000:
                raise ValueError("text must be 1..20000 characters")
            if target.state not in ("ready", "working", "waiting", "attention"):
                raise ValueError("session %s is %s" % (target.id, target.state))
            if self._dialog_up(target):   # Enter would answer it (folder trust: "No, exit")
                raise ValueError("session %s shows a dialog - the user answers it first, try again later" % target.id)
            if not self.auto_type_ok(target):   # before the card too: the user must not approve what cannot be sent
                raise ValueError("the user typed in %s since its last prompt - nothing was sent, try again later" % target.id)
            if not self.ask(tool, s, "Global agent wants to write to %s:\n\n%s" % (target.title, text),
                            {"target": target.id}):
                raise ValueError("the user declined")
            if not self.auto_type_ok(target):
                raise ValueError("the user typed in %s since its last prompt - nothing was sent, try again later" % target.id)
            check_target()
            if self._dialog_up(target) or not self.type_text(target, text, expected_run=target_run):
                raise ValueError("Terminal input changed. Check the target prompt before sending again.")
            return {"sent": True}
        if tool == "stop_session":
            if target.state in ("exited", "canceled"):   # the ask() sweep (B-N7-4): no card for a stop that does nothing
                raise ValueError("session %s is %s - nothing to stop" % (target.id, target.state))
            if not self.ask(tool, s, "Global agent wants to stop session %s" % target.title, {"target": target.id}):
                raise ValueError("the user declined")
            check_target()
            self.stop(target.id, expected_run=target_run)
            return {"stopping": True}
        raise ValueError("unknown tool %r" % tool)

    # ------------------------------------------------------------ the sandbox and Piper's settings
    def settings_tool(self, s: Session, tool: str, args: dict):
        """A session reads how it is enclosed and proposes a change; the user approves each one on a card."""
        if tool == "piper_session":
            if "quiet" in args:
                control = args["quiet"]
                if not isinstance(control, dict) or control.get("action") not in (
                        "status", "ack", "wait", "renew", "work", "release", "cancel", "request"):
                    raise ValueError("quiet must be an object with a valid Quiet window action")
                # Pre-existing clients already expose piper_session. Keep the same
                # identity/role/state validation as the dedicated quiet_* tools.
                return self.quiet_tool(s, "quiet_" + control["action"], control)
            project = projects.find(s.project, PROJECT_PATH) if s.kind == "project" else None
            return {"kind": s.kind, "project": s.project, "agent": s.agent, "profile": s.profile,
                    "runtime": s.runtime, "native_permissions": s.runtime == "direct",
                    "sandbox_env": projects.sandbox_env_config(project)[1] if project else [],
                    # names only: what the user's environment files give a session started now
                    "env_files": projects.host_env_files(self.policy.get("env_files") or [])[1]["files"] + (
                        [{"path": "(handed over by the user's computer at this start)", "loaded": list(s.handed_env),
                          "skipped": [], "error": ""}] if s.handed_env else []),
                    "claude_dir": s.claude_mode, "codex_dir": "host" if s.host_codex else "session",
                    "git_mode": self.policy.get("git_mode"),
                    "network": {k: s.network.get(k) for k in ("unrestricted", "allow", "gateway")},
                    "hidden": list(s.excludes or []), "unlocked": sorted(k for k in UNLOCKS if self.unlocked(s, k) or k == "git" and self._git_hole()),
                    "auto_approve": [k for k in security.ASK_KINDS if self.auto_ok(k)],
                    "docker": bool(s.opts.get("docker")), "language": self.policy.get("language") or "",
                    **({"worktree_stack": w} if (w := self._worktree_stack_info(s)) else {})}
        if tool == "piper_settings":
            return settings.agent_describe()
        reason = " ".join(str(args.get("reason") or "").split())[:500]
        if tool == "piper_worktree_stack":
            return self._worktree_stack_tool(s, args, reason)
        if tool == "piper_allow_domain":
            if s.kind != "project":
                raise ValueError("only a project session has a .hole/settings.json")
            d, doc, st = self._allow_domain_check(s, args.get("domain"))   # B-N7-4: no card for what then fails
            if d in ((doc.get("network") or {}).get("allow") or []):
                return {"domain": d, "written": False, "note": "already allowed - nothing to change"}
            summary = "Session %s wants to allow the domain %s in %s/.hole/settings.json (network.allow).%s\n\n" \
                      "The next start of this project shows the changed settings for your approval." % (
                          s.title, d, s.path, "\n\nReason: " + reason if reason else "")
            local = self._reaches_this_machine(s, d, doc)
            reviewed = self._domain_target(s, st), local
            if local:   # N9 (N8 decision 4): a red card, the reason first (B-N6-1 style)
                summary = "⚠ %s is %s - the sandbox would reach services on this machine\n\n%s" % (d, local, summary)
            if not self.ask("allow_domain", s, summary, {"domain": d, **({"danger": True} if local else {})}):
                raise ValueError("the user declined")
            return dict(self.allow_domain(s.id, d, reviewed=reviewed),
                        note="applies from the next start of a session in this project (the running sandbox keeps its network)")
        sid = str(args.get("section") or "")
        values = args.get("values") or {}
        reset = args.get("reset") or []
        if not isinstance(values, dict) or not isinstance(reset, list):
            raise ValueError("values must be an object and reset a list of keys")
        try:
            changes = settings.agent_preview(sid, values, reset)
        except settings.SettingsError as e:
            raise ValueError("%s: %s" % (e, json.dumps(e.errors, ensure_ascii=False)))
        except KeyError:
            raise ValueError("unknown section %r - see piper_settings" % sid)
        if not changes:
            return {"saved": [], "note": "nothing to change - the values are already set"}
        lines, setting_changes = [], []
        for c in changes:
            change = "%s: %s → %s" % (c["label"], json.dumps(c["old"], ensure_ascii=False),
                                      json.dumps(c["new"], ensure_ascii=False))
            setting_changes.append(change)
            lines.append(change)
            if c["warning"]:
                lines.append("⚠ " + c["warning"])
        summary = "Session %s wants to change Piper's settings (%s):\n\n%s%s" % (
            s.title, sid, "\n".join(lines), "\n\nReason: " + reason if reason else "")
        if not self.ask("settings_change", s, summary, {"section": sid, "keys": [c["key"] for c in changes],
                                                       "setting_changes": setting_changes,
                                                       "weakens": any(c["warning"] for c in changes)}):   # the GUI's red Allow
            raise ValueError("the user declined the change")
        keys = [c["key"] for c in changes]
        r = settings.update(sid, {k: v for k, v in values.items() if k in keys}, confirm=keys,
                            reset=[k for k in reset if k in keys],
                            on_change=lambda stores: self.reload_policy() if "policy" in stores else None)
        audit({"event": "settings-by-session", "session": s.id, "section": sid, "keys": r["saved"]})
        return {"saved": r["saved"], "apply": r["apply_text"]}

    # ------------------------------------------------------------ handoff between project sessions
    # A project session proposes a session in another project (the user confirms the whole task),
    # the child reports back with report_result and the parent pulls it with handoff_result. The
    # parent's terminal only ever gets a fixed line from piperd, never the child's text.
    HANDOFF_FOOTER = ("\n\n---\nThis session was proposed by session %s. When you are done (or hit a blocking "
                      "problem), call report_result(summary): what is done, commits, whether mvn install ran "
                      "(and the artifact version, if any), what remains.")
    MAX_HANDOFF_SUMMARY = 8000

    @staticmethod
    def _child_runtime(s: Session, args: dict) -> str:
        """Inherit the caller's runtime; a Hole caller can never request native host execution."""
        source = directruntime.validate(s.runtime)
        runtime = directruntime.validate(args.get("runtime", source))
        if source == "hole" and runtime == "direct":
            raise ValueError("Hole sessions cannot start direct sessions; choose runtime=hole")
        return runtime

    def _create_allowed(self, s: Session, tool: str, *a, **k) -> Session:
        """create() after the human allowed the card: a failure (B-N8-1: the session limit filled while the card
        waited) also goes to the feed - the human clicked Allow, the agent alone hearing of it left no trace."""
        try:
            return self.create(*a, _require_cli_approvals=s.hole_cli_approvals, **k)
        except ValueError as e:
            try:
                self.feed_allowed_failed(s, tool, str(e))
            except Exception as fe:  # noqa: BLE001 - the feed is a view
                print("piperd: feed_allowed_failed: %s" % fe, flush=True)
            raise

    def handoff_tool(self, s: Session, tool: str, args: dict):
        if s.kind != "project":
            raise ValueError("tool %r is only available to project sessions" % tool)
        if tool == "propose_session":
            key = str(args.get("project") or "").strip()
            task = common.no_bidi(str(args.get("task") or "")).strip()   # the card shows what is sent (E25)
            title = " ".join(common.no_bidi(str(args.get("title") or "")).split())
            if not task:
                raise ValueError("task must not be empty")
            if len(task) > 20000 or len(title) > 200:
                raise ValueError("task/title too long")
            p = projects.find(key, PROJECT_PATH)
            if p is None or not p["exists"]:
                raise ValueError("unknown project %r" % key)
            if (p.get("base") or p["key"]) == s.project.partition("@")[0] and args.get("user_requested") is not True:
                # a session of its own project is no subagent: agents reached for it to parallelise their task
                raise ValueError("propose_session is for work in another project. A new session of this project "
                                 "needs the user's explicit request (user_requested=true); use your native subagents "
                                 "to split your own task.")
            runtime = self._child_runtime(s, args)
            agent = str(args.get("agent") or s.agent)   # the caller's agent by default; the card names it
            if agent not in AGENTS:
                raise ValueError("unknown agent %r (one of %s)" % (agent, ", ".join(AGENTS)))
            wt = str(args.get("worktree") or "").strip()   # a linked worktree of the project: opened, or created
            wt_existing, wt_note = None, ""
            if wt:
                base = self._git_base(p)
                projects.worktree_path(base, wt)   # the name rule, before any card
                wt_existing = projects.worktree(base, wt)
                key = "%s@%s" % (base["key"], wt)
                wt_note = " Worktree: %s (%s)." % (wt, "existing" if wt_existing else "new, branch %s from HEAD" % wt)
            self._check_limit()   # before the card: never ask for a session that cannot start (create checks again)
            summary = "Session %s proposes a new session in project %s%s. Agent: %s. Runtime: %s.%s The task as it will receive it:\n\n%s" % (
                s.title, key, " (\"%s\")" % title if title else "", agent, runtime, wt_note, task)
            if not self.ask(tool, s, summary, {"project": key, "runtime": runtime, "agent": agent, "worktree": wt}):
                raise ValueError("the user declined the proposed session")
            if wt and wt_existing is None:   # after the card: the human allowed the checkout as well
                try:
                    key = self.git_worktree_op(base["key"], {"action": "add", "name": wt, "new": True})["key"]
                except (gitops.GitError, ValueError, KeyError) as e:
                    raise ValueError("the worktree %s could not be created: %s" % (wt, e))
            n = self._create_allowed(s, tool, key, task + self.HANDOFF_FOOTER % s.id, title, origin="handoff", parent=s.id,
                                     runtime=runtime, agent=agent)
            audit({"event": "handoff-open", "session": s.id, "child": n.id, "project": key})
            return {"id": n.id, "state": n.state, "agent": n.agent, "runtime": n.runtime,
                    "project": n.project, "worktree": n.project.partition("@")[2] or None,
                    "note": "Piper tells you in the terminal when it reports; then call handoff_result"}
        if tool == "report_result":
            if not s.parent and not s.delegated_from:
                reported = self._line_report(s, args)   # a step of a line (Lines); None while nothing of it exists
                if reported is None:
                    reported = self.lead_report(s, str(args.get("summary") or ""))   # a check for the lead's chat
                if reported is not None:
                    return reported
                raise ValueError("this session was not proposed by another one")
            summary = str(args.get("summary") or "").strip()
            if not summary:
                raise ValueError("summary must not be empty")
            if len(summary) > self.MAX_HANDOFF_SUMMARY:
                raise ValueError("summary is longer than %d characters" % self.MAX_HANDOFF_SUMMARY)
            if s.delegated_from:
                return self._delegation_report(s, summary, args.get("outputs"))
            if args.get("outputs"):
                raise ValueError("output directories are supported only in remote delegated sessions")
            self._set_handoff(s, summary, True)
            return {"reported": True, "parent": s.parent}
        # handoff_result
        kids = sorted((x for x in list(self.sessions.values()) if x.parent == s.id), key=lambda x: x.created)
        cid = str(args.get("id") or "")
        if cid:
            kids = [x for x in kids if x.id == cid]
            if not kids:
                raise ValueError("session %r was not proposed by this session" % cid)
        with s.lock:
            s.handoff_notify = [x for x in s.handoff_notify if x not in {k.id for k in kids}]
            s.save()
        out = []
        for k in kids:
            h = k.handoff or {}
            out.append({"id": k.id, "project": k.project, "title": k.title, "state": k.state, "rc": k.rc,
                        "idle_at_prompt": k.idle and k.state in ("waiting", "attention"),
                        "reported": bool(h.get("reported")), "reported_at": h.get("at"),
                        "summary_from_other_agent": h.get("summary", ""),
                        # the child's own closing line (closable_rx), a claim like its summary: not a Piper fact
                        "closable_from_other_agent": k.closable, "closable_reason_from_other_agent": k.closable_reason,
                        "facts_from_piper": h.get("facts") or {}})
        return out

    def _handoff_facts(self, s: Session) -> dict:
        """Git facts of the child's project, computed on the host (the child cannot fake them)."""
        try:
            top = self._turn_top(s)
            st = gitops.session_status(top, self.hidden_for(s))
            # without an upstream `ahead` is 0 and means nothing: say so instead of "pushed"
            return {"branch": st["branch"], "upstream": st["upstream"] or None,
                    "ahead": st["ahead"] if st["upstream"] else None, "withheld": st["withheld"],
                    "uncommitted": [f["path"] for f in st["files"]][:50], "log": gitops.session_log(top, 5)}
        except (ValueError, OSError, gitops.GitError) as e:
            return {"error": str(e)}

    def _set_handoff(self, s: Session, summary: str, reported: bool) -> None:
        facts = self._handoff_facts(s)
        with s.lock:
            s.handoff = {"summary": "\n".join(common.scrub(x) for x in summary.splitlines()), "reported": reported,
                         "at": time.time(), "state": s.state, "rc": s.rc, "facts": facts}
            s.save()
        audit({"event": "handoff-report", "session": s.id, "parent": s.parent, "reported": reported})
        parent = self.sessions.get(s.parent or "")
        if parent is None:
            return
        with parent.lock:
            if s.id not in parent.handoff_notify:
                parent.handoff_notify.append(s.id)
            parent.save()
        self.bump()
        self._flush_handoff_notes(parent)

    def handoff_note(self, ids: list[str]) -> str:
        """The only text piperd types into a parent: ids and project keys, nothing the child wrote."""
        parts = []
        for cid in ids:
            k = self.sessions.get(cid)
            if k is not None:
                what = "sent a result" if (k.handoff or {}).get("reported") else "ended without a result"
                parts.append("%s (%s) %s" % (k.id, k.project, what))
        return "[piper] Session %s. Read it with handoff_result." % "; ".join(parts) if parts else ""

    def _flush_handoff_notes(self, s: Session) -> None:
        """Tell an idle parent that children reported; a busy one hears it at its next Stop."""
        if s.state not in ("waiting", "attention") or not s.idle or not s.handoff_notify:
            return
        with s.lock:   # claimed atomically: the poll loop, a hook event, handoff_report and "Send now" may race
            if s.handoff_sending:
                return
            s.handoff_sending = True
            run = s.request_run
        s.hold_try = time.time()
        if not self.auto_type_ok(s):   # retried by the poll loop (_poll_loop) until the prompt is empty
            s.handoff_sending = False
            return

        def send() -> None:
            try:
                with s.lock:
                    ids = list(s.handoff_notify)
                text = self.handoff_note(ids)
                if text and not self.type_text(s, text, expected_run=run):
                    return
                with s.lock:
                    if s.request_run != run:
                        return
                    s.handoff_notify = [x for x in s.handoff_notify if x not in ids]
                    s.save()
                audit({"event": "handoff-notify", "session": s.id, "children": ids})
            except Exception as e:  # noqa: BLE001 - stays queued for the next Stop
                print("piperd: handoff note for %s: %s: %s" % (s.id, type(e).__name__, e), flush=True)
            finally:
                s.handoff_sending = False
        threading.Thread(target=send, daemon=True).start()
