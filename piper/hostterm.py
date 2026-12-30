"""Host terminals: a login shell on the host, without a sandbox, in the GUI's
Terminal view - what IDEA's ⌥F12 is next to its editor.

Opt-in (feature module `host`, off by default and in no preset, never proposable by an agent: settings.AGENT_DENY) and the
GUI's own: piperd opens, reads and types into one only for the GUI's full-scope token, never for `piper
attach`'s tty token, a scoped token or a session's MCP (piper-mcp.py has no tool for it). Every open, close
and exit is audited with the project and the folder - never what is typed or printed (no pty.log either).
The one exception is hostrun.py (module `host_run`, also opt-in): a session may ASK for one command; piperd
opens or reuses that session's shell and types the command only after the human allowed it on a card.

The shell runs in ptyhost like a session (it survives a piperd restart) under the id `host-<hex>`;
piperd keeps only the list (host-terminals.json in $PIPER_HOME) and the exit codes. It does not count
towards max_sessions, has no Session object and no state machine: a shell is either running or exited.
"""
from __future__ import annotations

import base64
import os
import pwd
import secrets
import threading
import time

import common

PREFIX = "host-"
MAX_OPEN = 12          # running host shells at once
KEEP_EXITED = 8        # exited ones kept in the list (their output stays in ptyhost until closed)
# the shell's environment: piperd's own (tokens, PIPER_*, the GitLab token...) never leaks into it
ENV_PASS = ("USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "SSH_AUTH_SOCK")
DEFAULT_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def is_host_id(tid: str) -> bool:
    return isinstance(tid, str) and tid.startswith(PREFIX)


def login_shell() -> str:
    """$SHELL when it is an absolute executable, else the passwd entry's, else /bin/zsh."""
    for sh in (os.environ.get("SHELL", ""), _pw_shell()):
        if sh and os.path.isabs(sh) and os.access(sh, os.X_OK):
            return sh
    return "/bin/zsh"


def _pw_shell() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_shell
    except (KeyError, OSError):
        return ""


def _user() -> str:
    """who the shell runs as (the GUI's HOST banner)"""
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, OSError):
        return os.environ.get("USER", "")


def shell_env(shell: str) -> dict:
    env = {k: os.environ[k] for k in ENV_PASS if os.environ.get(k)}
    env.update({"HOME": common.REAL_HOME, "SHELL": shell, "PATH": os.environ.get("PATH") or DEFAULT_PATH,
                "TERM": "xterm-256color", "COLORTERM": "truecolor", "TERM_PROGRAM": "Piper",
                "PIPER_HOST_TERMINAL": "1"})
    env.setdefault("LANG", "en_US.UTF-8")
    return env


class HostTerminals:
    """The host shells of one piperd. `pty()` returns the Manager's current PtyClient (it reconnects)."""

    def __init__(self, pty, bump, enabled, state_file: str | None = None):
        self._pty, self._bump, self._enabled = pty, bump, enabled
        self.file = state_file or os.path.join(common.PIPER_HOME, "host-terminals.json")
        self.lock = threading.Lock()
        saved = self._load()
        self.items: list[dict] = [item for item in saved if not item.get("uncertain")]
        # A lost spawn reply can outlive the daemon. Hold its slot privately
        # until ptyhost confirms the outcome, never expose it as usable.
        self._opening = {item["id"]: item for item in saved if item.get("uncertain")}

    # ------------------------------------------------------------ state
    def _load(self) -> list[dict]:
        data = common.read_json(self.file, [])
        return [x for x in data if isinstance(x, dict) and is_host_id(x.get("id"))] if isinstance(data, list) else []

    def _save(self) -> None:
        # A daemon crash makes even an in-flight call uncertain. Keep pending
        # calls out of reconciliation in this process, but record them on disk.
        common.write_json(self.file, self.items + [dict(x, uncertain=True) for x in self._opening.values()])

    def enabled(self) -> bool:
        return bool(self._enabled())

    def get(self, tid: str) -> dict | None:
        return next((x for x in self.items if x["id"] == tid), None)

    def summary(self) -> dict:
        """/api/state `host_terms`: the flag and the list (no output, no environment)."""
        with self.lock:
            rows = [{k: x.get(k) for k in ("id", "project", "path", "title", "created", "rc", "alive", "ended", "session",
                                           "run_at")}
                    for x in self.items]
        return {"on": self.enabled(), "user": _user(), "items": rows}

    # ------------------------------------------------------------ actions
    def open(self, project: dict, cols: int = 120, rows: int = 32, *, session: str = "") -> dict:
        """A login shell in the project's folder. `project` = projects.find()'s dict (key, path, title)."""
        if not self.enabled():
            raise PermissionError("the host terminal is off (Settings → Terminal → Host terminal)")
        path = os.path.realpath(project["path"])
        if not os.path.isdir(path):
            raise ValueError("project checkout %s does not exist" % path)
        shell = login_shell()
        pty = self._pty()
        if pty is None:
            raise RuntimeError("host terminal unavailable")
        cols = max(10, min(int(cols or 120), 1000))
        rows = max(3, min(int(rows or 32), 500))
        with self.lock:
            if len(self._opening) + sum(1 for x in self.items if x.get("alive")) >= MAX_OPEN:
                raise ValueError("%d host shells are open - close one first" % MAX_OPEN)
            tid = PREFIX + secrets.token_hex(16)
            if tid in self._opening or self.get(tid):
                raise ValueError("host terminal id is already in use")
            item = {"id": tid, "project": project["key"], "path": path, "created": time.time(), "rc": None,
                    "alive": True, "shell": shell, "spawn_id": secrets.token_hex(16)}
            if session:
                item["session"] = session
            self._opening[tid] = item
            try:
                self._save()   # before the request can reach ptyhost
            except Exception:
                self._opening.pop(tid)
                raise
        # The same reader delivers exit events and RPC replies. It must be able to
        # acquire self.lock even when the new shell exits before subscribe returns.
        try:
            r = pty.call("spawn", id=tid, spawn_id=item["spawn_id"], argv=[shell, "-l"], env=shell_env(shell),
                         cwd=path, cols=cols, rows=rows, locked=False)   # no log: a host shell's output stays in memory
            if not r.get("ok"):
                with self.lock:
                    self._opening.pop(tid)   # definite refusal, never signal an existing shell
                    self._save()
                raise RuntimeError("spawn failed: %s" % r.get("error"))
            with self.lock:
                item["pid"] = r.get("pid")
            reply = pty.call("subscribe", id=tid, data=False)
            if not reply.get("ok"):
                raise ValueError("could not subscribe to the new host shell")
            info = reply.get("info") or {}
            with self.lock:
                if self._pty() is not pty or self._different(item, info):
                    raise ValueError("host shell changed before subscription")
                if info.get("input_epoch"):
                    item["input_epoch"] = info["input_epoch"]
                n = 1 + sum(1 for x in self.items if x.get("project") == project["key"])
                item["title"] = "%s%s" % (project.get("title") or project["key"], " %d" % n if n > 1 else "")
                self._opening.pop(tid)
                previous = self.items[:]
                self.items.append(item)
                trimmed = self._trim()
                try:
                    self._save()
                except Exception:
                    self.items[:] = previous
                    self._opening[tid] = item
                    raise
        except Exception:
            with self.lock:
                if tid not in self._opening:
                    raise
                item["uncertain"] = True
            self._inspect(item, "HUP")
            raise
        for expired in trimmed:
            try:
                pty.call("forget", id=expired["id"], **self._bound(expired))
            except Exception:  # noqa: BLE001 - the shell has already exited
                pass
        common.audit({"event": "host-terminal-open", "terminal": tid, "project": project["key"], "cwd": path,
                      "shell": shell, "pid": r.get("pid")})
        self._bump()
        return {k: v for k, v in item.items() if k not in ("pid", "input_epoch", "spawn_id")}

    def close(self, tid: str) -> bool:
        """Close = HUP the shell (as closing a terminal window does) and drop it from the list."""
        with self.lock:
            item = self.get(tid)
            if item is None:
                return False
            index = self.items.index(item)
            self.items.remove(item)
            if item.get("alive"):
                closing = self._opening[tid] = dict(item, uncertain=True)
            try:
                self._save()
            except Exception:
                self._opening.pop(tid, None)
                self.items.insert(index, item)
                raise
        if item.get("alive"):
            self._inspect(closing, "HUP")
        else:
            try:
                self._pty().call("forget", id=tid, **self._bound(item))
            except (OSError, RuntimeError, AttributeError):
                pass   # already exited
        common.audit({"event": "host-terminal-close", "terminal": tid, "project": item.get("project"),
                      "cwd": item.get("path")})
        self._bump()
        return True

    def _kill_later(self, item: dict, wait: float = 3.0) -> None:
        """Only escalate a still-live, identified shell. A signal reply is not an exit."""
        time.sleep(wait)
        if self._inspect(item, "KILL"):
            time.sleep(0.3)
            self._inspect(item, "")

    def _inspect(self, item: dict, sig: str) -> bool:
        tid = item["id"]
        client = self._pty()
        if client is None:
            return False
        try:
            reply = client.call("list")
            if reply.get("ok") is False or not isinstance(reply.get("sessions"), list):
                return False
            live = {x["id"]: x for x in reply["sessions"]}
            return self._resolve_spawn(client, item, live.get(tid), sig)
        except (KeyError, TypeError, OSError, RuntimeError):
            return False   # keep the persisted reservation for reconnect

    # ------------------------------------------------------------ host_run (hostrun.py)
    def mark_run(self, tid: str) -> None:
        """An allowed host_run is about to type here: `run_at` tells the GUI to show the shell beside its session."""
        with self.lock:
            item = self.get(tid)
            if item is None:
                return
            item["run_at"] = time.time()
            self._save()
        self._bump()

    def shell_of(self, tid: str) -> str:
        item = self.get(tid)
        return (item or {}).get("shell") or login_shell()

    def capture(self, tid: str, feed, on_exit=None) -> None:
        """While a host_run waits for its marker: the shell's output (ptyhost `data` events) goes to `feed`.
        feed=None ends it. Nothing is stored here or on disk."""
        caps = self.__dict__.setdefault("_captures", {})
        with self.lock:
            if feed is None:
                caps.pop(tid, None)
            else:
                caps[tid] = (feed, on_exit)

    # ------------------------------------------------------------ ptyhost
    def on_event(self, ev: dict) -> None:
        """Manager._on_pty_event for an id that is not a session's."""
        cap = self.__dict__.get("_captures", {}).get(ev.get("id", ""))
        if cap and ev.get("ev") == "data":
            try:
                cap[0](base64.b64decode(ev.get("data") or ""))
            except (ValueError, TypeError):
                pass
            return
        if cap and ev.get("ev") == "exit" and cap[1]:
            cap[1]()
        if ev.get("ev") != "exit" or not is_host_id(ev.get("id", "")):
            return
        with self.lock:
            item = self.get(ev["id"]) or self._opening.get(ev["id"])
            if item is None or not item.get("alive"):
                return
            item["alive"], item["rc"], item["ended"] = False, ev.get("rc"), time.time()   # D5: the GUI's auto-close
            self._save()
        common.audit({"event": "host-terminal-exit", "terminal": item["id"], "project": item.get("project"),
                      "rc": ev.get("rc")})
        self._bump()

    @staticmethod
    def _different(item: dict, info: dict) -> bool:
        return (any(item.get(k) and info.get(k) and item[k] != info[k]
                    for k in ("id", "spawn_id", "pid", "input_epoch"))
                or isinstance(info.get("started"), (int, float)) and info["started"] < item["created"])

    @staticmethod
    def _bound(info: dict) -> dict:
        return {"input_epoch": info["input_epoch"]} if info.get("input_epoch") else {}

    def _resolve_spawn(self, client, item: dict, info: dict | None, sig: str = "HUP") -> bool:
        """A missing or dead process releases the slot. Neither HUP nor KILL proves death."""
        tid = item["id"]
        with self.lock:
            if self._opening.get(tid) is not item or not item.get("uncertain") or client is not self._pty():
                return False
            replaced = info is not None and self._different(item, info)
            if info is None or replaced or info.get("alive") is False:
                self._opening.pop(tid)
                self._save()
                if not info or replaced or not info.get("input_epoch"):
                    return False
            else:
                if (not sig or info.get("alive") is not True or not isinstance(info.get("started"), (int, float))
                        or not info["started"] >= item["created"] or not info.get("input_epoch")
                        or item.get("spawn_id") and not info.get("spawn_id") and not item.get("pid")):
                    return False   # no proof of ownership
                if not item.get("input_epoch"):
                    item.update(self._bound(info))
                    self._save()
        try:
            if not info["alive"]:
                client.call("forget", id=tid, **self._bound(info))
            else:
                client.call("signal", id=tid, sig=sig, **self._bound(info))
        except (OSError, RuntimeError):
            pass   # a disconnected peer may have received the signal
        if info["alive"] and sig == "HUP":
            threading.Thread(target=self._kill_later, args=(item,), daemon=True).start()
        return bool(info["alive"])

    def reconcile_targets(self) -> dict:
        """Snapshot before list(), excluding calls which can still create a shell."""
        with self.lock:
            return {x["id"]: (x, x.get("alive"))
                    for x in self.items + [v for v in self._opening.values() if v.get("uncertain")]}

    def reconcile(self, alive: dict, *, targets=None, client=None) -> None:
        """After (re)connecting to ptyhost: `alive` = id -> list() info. A shell ptyhost no longer has is gone
        (ptyhost restarted); a running one gets its exit subscription again."""
        changed = False
        subscriptions = []
        if client is None:
            client = self._pty()
        if targets is None:
            targets = self.reconcile_targets()
        with self.lock:
            if client is None or client is not self._pty():
                return
            for item in self.items:
                before, running = targets.get(item["id"], (None, None))
                if before is not item or running != item.get("alive"):
                    continue
                info = alive.get(item["id"])
                if info and info.get("alive") and not self._different(item, info):
                    subscriptions.append(item["id"])
                    if not item.get("alive"):
                        item["alive"], changed = True, True
                        item.pop("ended", None)
                elif item.get("alive"):
                    item["alive"], changed = False, True
                    item["rc"] = info.get("rc") if info else None
                    item["ended"] = time.time()
            # an exited one ptyhost dropped (restart) is only a dead row
            if changed:
                self._save()
        for tid, (target, _) in targets.items():
            if target.get("uncertain"):
                self._resolve_spawn(client, target, alive.get(tid))
        for tid in subscriptions:
            try:
                client.call("subscribe", id=tid, data=False)
            except Exception:  # noqa: BLE001 - the next reconnect reconciles again
                pass
        if changed:
            self._bump()

    def _trim(self) -> list[dict]:
        dead = [x for x in self.items if not x.get("alive")]
        expired = dead[:max(0, len(dead) - KEEP_EXITED)]
        for x in expired:
            self.items.remove(x)
        return expired
