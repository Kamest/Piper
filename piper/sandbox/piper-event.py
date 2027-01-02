#!/usr/bin/env python3
"""piper-event - Claude Code hook inside an orchestrated sandbox.

Appends one JSON line per hook event to ~/.claude/piper-events.jsonl (the session's own
config dir, read by piperd on the host), or to the file given as the 2nd argument.
Direct Codex uses PIPER_EVENT_FILE when no path argument is supplied, keeping the
hook definition stable across sessions for native hook trust.
Usage in settings.json: `python3 <this> <Event> [events-file] [--last-message]`; QuietCheckpoint and TrackAnswers are
no events of Claude Code but tasks of this script.
The hook input arrives on stdin as JSON; only a few fields are kept. Never fails the hook.

As the PreToolUse hook of Bash it logs nothing: a git command that would drop the host's other
worktrees or objects (gc, prune, repack, worktree prune/remove - after global options, behind
env / sudo / xargs / sh -c too) gets "ask", which the permissions.ask prefix rules miss
(`git -C x gc`). Best effort, not a boundary: the sandbox can edit its own settings.

As PostToolUse (Claude: Edit|Write|MultiEdit|NotebookEdit; Codex: every tool) it keeps the edited
file's PATH only - tool_input.file_path / notebook_path, or the `*** Add|Update|Delete File:` /
`*** Move to:` names of an apply_patch - never the content, the patch or the tool's answer
(the GUI re-reads the open file).

As Stop with --last-message (Claude, module `tracks`) it also keeps the end of the agent's closing message: piperd looks
there for questions the agent did not report.

As TrackAnswers (Claude, after every tool; only with the module `tracks`) it hands over the user's answers that piperd
left in piper-mailbox/answers next to the events file, and logs nothing.
"""
import fcntl
import hashlib
import json
import os
import re
import shlex
import sys
import time

KEEP = ("session_id", "hook_event_name", "notification_type", "message", "tool_name", "stop_hook_active", "source",
        "agent_id", "agent_type", "prompt")   # UserPromptSubmit: the turn label in the GUI (9.7 #2), cut to 300 chars below


GIT_VALUE_OPTS = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix")
GIT_ASK_SUBS = ("gc", "prune", "repack", "prune-packed")


def _words(command: str) -> list[str]:
    try:
        lx = shlex.shlex(command.replace("`", " ; ").replace("$(", " ; "), posix=True, punctuation_chars=";&|()<>")
        lx.whitespace_split = True
        return list(lx)
    except ValueError:   # an unclosed quote: words as they stand
        return re.split(r"[\s;&|()<>`]+", command)


def risky_git(command: str, depth: int = 0) -> str:
    """The first git invocation in a shell command line that GIT_ASK_SUBS / worktree prune|remove names."""
    toks = _words(command)
    for i, t in enumerate(toks):
        if depth < 3 and re.search(r"\s", t):   # sh -c "git -C x gc"
            hit = risky_git(t, depth + 1)
            if hit:
                return hit
        if os.path.basename(t) != "git":
            continue
        j = i + 1
        while j < len(toks) and toks[j].startswith("-"):
            j += 2 if toks[j] in GIT_VALUE_OPTS else 1
        sub = toks[j] if j < len(toks) else ""
        if sub in GIT_ASK_SUBS or (sub == "worktree" and j + 1 < len(toks) and toks[j + 1] in ("prune", "remove")):
            return " ".join(toks[i:j + 2])
    return ""


def pre_tool_use(data) -> int:
    cmd = (data.get("tool_input") or {}).get("command") if isinstance(data, dict) else None
    hit = risky_git(cmd) if isinstance(cmd, str) else ""
    if hit:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask",
            "permissionDecisionReason": "Piper: `%s` can drop the host's other worktrees or git objects "
                                        "this sandbox does not see - the user decides." % hit[:120]}}))
    return 0


PATCH_NAMES = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+?)\s*$", re.M)


def tool_key(data) -> str:
    """Correlate approval/completion without retaining commands or tool arguments.

    Codex PermissionRequest does not supply tool_use_id. Bash requests can add
    a description absent from PostToolUse, so their command is the shared input.
    Session/turn IDs keep identical calls in other conversations separate.
    """
    if not isinstance(data.get("tool_name"), str) or "tool_input" not in data:
        return ""
    ti = data["tool_input"]
    if data["tool_name"] in ("Bash", "apply_patch") and isinstance(ti, dict) and "command" in ti:
        ti = ti["command"]
    raw = json.dumps([data.get("session_id"), data.get("turn_id"), data["tool_name"], ti], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def edited_paths(data) -> list:
    ti = data.get("tool_input") if isinstance(data, dict) else None
    if isinstance(ti, dict):
        for k in ("file_path", "notebook_path"):
            if isinstance(ti.get(k), str) and ti[k]:
                return [ti[k]]
        texts = [v for v in ti.values() if isinstance(v, str)]
        for v in ti.values():
            if isinstance(v, list):
                texts += [x for x in v if isinstance(x, str)]
    elif isinstance(ti, str):
        texts = [ti]
    else:
        texts = []
    out = []
    for t in texts:
        if "*** Begin Patch" in t:
            out += PATCH_NAMES.findall(t)
    return [x[:1024] for x in out[:50]]


def quiet_checkpoint(data):
    """Local cooperative gate; no commands, tool inputs or terminal content are retained.

    A missing hint means this runtime predates the coordinator. Never claim full process
    coverage from this hook: users may change their hooks, and existing tools keep running.
    """
    name = data.get("tool_name", "") if isinstance(data, dict) else ""
    if name in ("TaskOutput", "TaskStop", "wait", "wait_agent"):
        return 0
    if name in ("write_stdin", "functions.write_stdin") and isinstance(data.get("tool_input"), dict) and data["tool_input"].get("chars", "") in ("", "\x03"):
        return 0
    if re.search(r"(?:^|__)quiet_(?:request|status|ack|wait|renew|work|release|cancel)$", name):
        return 0   # control must stay reachable during hold
    if re.search(r"(?:^|__)piper_session$", name):
        arguments = data.get("tool_input")
        control = arguments.get("quiet") if isinstance(arguments, dict) else None
        if isinstance(control, dict) and control.get("action") in (
                "status", "ack", "wait", "renew", "work", "release", "cancel", "request"):
            return 0   # the pre-existing tool's controls receive the same server validation
    events = (sys.argv[2] if len(sys.argv) > 2 else os.environ.get("PIPER_EVENT_FILE", ""))
    if not events:
        return 0
    hint = os.path.join(os.path.dirname(events), "piper", "quiet.json")
    try:
        with open(hint) as f:
            raw = f.read(4097)
        if len(raw) > 4096:
            raise ValueError("oversized quiet state")
        state = json.loads(raw)
        if not isinstance(state, dict) or not isinstance(state.get("blocked"), str):
            raise ValueError("invalid quiet state")
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        state = {"blocked": "Quiet window state cannot be read. Check Piper before starting work."}
    if state.get("blocked"):
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                         "permissionDecisionReason": state["blocked"]}}))
    return 0


LAST_MAX = 12000      # characters of the closing message
ANSWERS_MAX = 8000   # characters in one go: Claude Code cuts what a hook adds at 10,000


def join_answers(parts, now):
    """Join the envelope and bodies written by the host."""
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


def take_answers(fd):
    queued = []
    names = [n for n in os.listdir(fd) if re.fullmatch(r"q[0-9]{1,7}\.json", n)]
    for name in sorted(names, key=lambda n: int(n[1:-5])):
        try:
            with open(name, encoding="utf-8", opener=lambda path, flags: os.open(path, flags, dir_fd=fd)) as f:
                part = json.load(f)
            if isinstance(part.get("text"), str):
                queued.append((name, part))
        except (OSError, ValueError, AttributeError, RecursionError):
            continue
    queued.sort(key=lambda item: item[1].get("passive") is True)
    told, text, now = [], "", time.time()
    for name, part in queued:
        legacy = "head" not in part
        if told and legacy:
            break   # an offer that predates batches already has its own envelope
        try:
            joined = part["text"] if legacy else join_answers([*told, part], now)
            if told and len(joined) > ANSWERS_MAX:
                break
            os.rename(name, name[:-len("json")] + "taken", src_dir_fd=fd, dst_dir_fd=fd)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            continue
        text = joined
        if legacy:
            break
        told.append(part)
    return text


def track_answers(data):
    """The user's answers into the running turn. Hooks of parallel tools and piperd race for each one: the rename
    to .taken has one winner, and tells piperd that the answer was handed over."""
    events = sys.argv[2] if len(sys.argv) > 2 else ""
    if not events or not isinstance(data, dict) or data.get("agent_id"):   # a subagent did not ask
        return 0
    folder = os.path.join(os.path.dirname(events), "piper-mailbox", "answers")
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # Parallel hooks must not split a batch into separate messages.
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            text = take_answers(fd)
        finally:
            os.close(fd)
    except OSError:
        return 0
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))
    return 0


def main():
    ev = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    try:
        data = json.load(sys.stdin)
    except ValueError:
        data = {}
    if ev == "QuietCheckpoint":
        return quiet_checkpoint(data)
    if ev == "TrackAnswers":
        return track_answers(data)
    if ev == "PreToolUse":
        return pre_tool_use(data)
    rec = {"ev": ev, "ts": time.time()}
    if isinstance(data, dict):
        for k in KEEP:
            if k in data:
                rec[k] = data[k] if not isinstance(data[k], str) else data[k][:300]
        if ev == "Stop" and "--last-message" in sys.argv[3:] and isinstance(data.get("last_assistant_message"), str):
            # half of a surrogate pair cannot be written, and without its Stop the turn would never end
            rec["last"] = data["last_assistant_message"][-LAST_MAX:].encode("utf-8", "replace").decode("utf-8")
        if ev == "PostToolUse":
            rec["file_paths"] = edited_paths(data)
        if ev in ("PermissionRequest", "PostToolUse"):
            key = tool_key(data)
            if key:
                rec["tool_key"] = key
    path = sys.argv[2] if len(sys.argv) > 2 else (
        os.environ.get("PIPER_EVENT_FILE") or os.path.join(os.path.expanduser("~"), ".claude", "piper-events.jsonl"))
    try:
        with open(path, "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        print("Piper could not record this hook. Check disk space and permissions on the execution machine.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
