"""Git on the host. Since 2026-10-01 git is open in the sandbox too (K1
accepted); these tools remain for the GUI, for push (no GitLab access in a sandbox) and for
sessions whose `.git` is hidden again (force_exclude [".git"]).

Two audiences:

  the GUI (the human)   full status, diffs, commit of chosen files, push after a confirm
  a session (MCP)       status and diff with every policy path removed - by pathspec AND
                        by dropping diff blocks whose header names such a path - plus a
                        one-line log. Never `show <rev>:<path>` or `log -p`: history
                        can rename a secret past a pathspec.

The working tree is agent-writable, so nothing in it may run on the host through git:
diffs use --no-ext-diff --no-textconv, core.fsmonitor is forced off, and when
core.hooksPath points INTO the working tree (husky & co.) a commit from the GUI runs with
hooks disabled and says so. Calls a SESSION triggers (MCP) additionally ignore the global
and system git config (GIT_CONFIG_GLOBAL=/dev/null): only the human's own clicks use it
(identity, credential helpers for push).

Since 2026-10-01 the sandbox can write `.git` itself (git is open there, K1 accepted): the
repository's own config and hooks are then sandbox-written too, and every host git call
here - including automatic ones (the GUI's status poll, snapshot() on every turn) - reads
that config (filter drivers run on `status`/`add`). Accepted with the decision; see
Settings → Security for the options to narrow it.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import hashlib
import itertools
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import zlib

import common
import extensions


TIMEOUT = 30
MAX_DIFF = 1 << 20
ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"}
# for calls a sandbox can trigger: no global/system config at all
SESSION_ENV = dict(ENV, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
SAFE = ["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false"]
NO_COLOR = [x for k in ("ui", "diff", "grep", "branch", "status", "showBranch", "interactive", "decorate")
            for x in ("-c", "color.%s=never" % k)]
# policy git_fail_closed (Manager sets it, on by default): host git runs no hooks at all (a sandbox writes
# .git/hooks and core.hooksPath in git_mode "hole"), no local-path / file:// transport (a push into a
# sandbox-built repository runs ITS hooks on the host, whatever core.hooksPath says here) and refuses a
# repository whose config names a program (refuse_exec_config)
FAIL_CLOSED = False


def _closed() -> list[str]:
    return ["-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never"] if FAIL_CLOSED else []


def _closed_env(env: dict) -> dict:
    """piperd's own environment must not re-open what _closed() shuts: GIT_ALLOW_PROTOCOL overrides every
    protocol.*.allow, GIT_CONFIG_PARAMETERS / GIT_CONFIG_COUNT add config after the -c options."""
    # Git and its helpers run with cwd set to the checkout. Relative or empty
    # search entries would let the checkout supply an executable.
    search = [p for p in os.get_exec_path(env) if os.path.isabs(p)]
    if not search:
        raise GitError("Git needs an absolute directory in PATH.")
    env["PATH"] = os.pathsep.join(search)
    if FAIL_CLOSED:
        for k in ("GIT_ALLOW_PROTOCOL", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"):
            env.pop(k, None)
    return env


# git-lfs exactly as `git lfs install --local [--skip-smudge]` writes it: the host's own git-lfs, nothing a
# sandbox chose - such a repository stays usable under git_fail_closed
LFS_FILTER = {"filter.lfs.clean": ("git-lfs clean -- %f",),
              "filter.lfs.smudge": ("git-lfs smudge -- %f", "git-lfs smudge --skip -- %f"),
              "filter.lfs.process": ("git-lfs filter-process", "git-lfs filter-process --skip"),
              "filter.lfs.required": ("true",)}
# git-lfs keys that name a program (custom transfer agents, extensions): refused like the git ones
_LFS_EXEC_RX = re.compile(r"^lfs\.(customtransfer\.|extension\.|standalonetransferagent$)")


class GitError(Exception):
    pass


# Linked worktrees' trusted git dirs, by work tree root (Manager.repo_top): their `.git` file and
# `<gitdir>/commondir` lie in a sandbox-writable tree, and git reads them on every run - a swap between the check
# and the run would hand git another repository's config (its filters, aliases). Git in such a root runs with
# GIT_DIR / GIT_COMMON_DIR / GIT_WORK_TREE from the record instead of discovering them.
PINS: dict[str, dict] = {}


def pin(top: str, gitdir: str | None, common: str | None) -> None:
    """Record the verified git dirs of work tree `top` (a linked worktree: gitdir != common)."""
    if top and gitdir and common and gitdir != common:
        PINS[top] = {"GIT_DIR": gitdir, "GIT_COMMON_DIR": common, "GIT_WORK_TREE": top}
    else:
        PINS.pop(top, None)


def _pins(cwd: str, env: dict | None = None) -> dict:
    """The pinned git dirs of `cwd` - none when the caller names its own GIT_DIR (a snapshot store, a scratch
    repository): the pin must not mix that repository with this one's objects and config."""
    if env and "GIT_DIR" in env:
        return {}
    return PINS.get(cwd) or PINS.get(cwd.rstrip("/")) or {}


def _git(cwd: str, *args: str, timeout: int = TIMEOUT, ok=(0,), session: bool = False,
         env: dict | None = None, input: bytes | None = None, discover: bool = False, prepared=None, guard=None,
         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) -> str:
    """discover: git finds the repository from cwd itself, even in a pinned linked worktree (the identity
    check that compares what git answers with the record)."""
    env = _closed_env({**os.environ, **(SESSION_ENV if session else ENV), **({} if discover else _pins(cwd, env)),
                       **(env or {})})
    if prepared is not None:
        return _ref_transaction(cwd, args, env, input, prepared, timeout)
    try:
        cmd = ["git", *SAFE, *_closed(), *args]
        r = (_session_process(cmd, env, input, guard, cwd=cwd, timeout=timeout) if guard else
             subprocess.run(cmd, cwd=cwd, stdout=stdout, stderr=subprocess.PIPE, timeout=timeout, env=env,
                            stdin=stdin if input is None else None, input=input))
    except subprocess.TimeoutExpired:
        raise GitError("git %s timed out" % args[0]) from None
    except OSError as e:
        raise GitError("git not available: %s" % e) from None
    if r.returncode not in ok:
        raise GitError((r.stderr or r.stdout).decode("utf-8", "replace").strip()[:2000] or
                       "git %s failed (rc %d)" % (args[0], r.returncode))
    return (r.stdout or b"").decode("utf-8", "replace")


def _git_head(cwd: str, *args: str, limit: int, timeout: int = TIMEOUT, session: bool = False,
              env: dict | None = None) -> tuple[str, bool]:
    """_git for a possibly huge output that is cut anyway: at most `limit` bytes, ending at a whole line,
    and whether git had more (it is stopped then instead of producing the rest)."""
    env = _closed_env({**os.environ, **(SESSION_ENV if session else ENV), **_pins(cwd, env), **(env or {})})
    with tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(["git", *SAFE, *_closed(), *args], cwd=cwd, stdout=subprocess.PIPE, stderr=err,
                                    stdin=subprocess.DEVNULL, env=env)
        except OSError as e:
            raise GitError("git not available: %s" % e) from None
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            raw = proc.stdout.read(limit + 1)
            more = len(raw) > limit
            if more:
                proc.kill()
            rc = proc.wait()
        finally:
            timer.cancel()
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if not more and rc != 0:
            err.seek(0)
            raise GitError(err.read(2000).decode("utf-8", "replace").strip() or
                           ("git %s timed out" % args[0] if rc < 0 else "git %s failed (rc %d)" % (args[0], rc)))
    if more:   # never parse a cut line (a cut header could name another path)
        raw = raw[:raw.rfind(b"\n", 0, limit) + 1]
    return raw.decode("utf-8", "replace"), more


def read_blob(top: str, oid: str, env: dict | None = None, limit: int = 2 << 20) -> bytes:
    """Read a validated, size-checked blob with a hard output cap; no revision:path parsing."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
        raise GitError("invalid blob id")
    child_env = _closed_env({**os.environ, **ENV, **_pins(top, env), **(env or {})})
    with subprocess.Popen(["git", *SAFE, *_closed(), "cat-file", "blob", oid], cwd=top,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          stdin=subprocess.DEVNULL, env=child_env) as proc:
        try:
            raw = proc.stdout.read(limit + 1)
            if len(raw) > limit:
                raise GitError("blob exceeds read limit")
            if proc.wait(timeout=TIMEOUT):
                raise GitError("cannot read blob")
            return raw
        finally:
            if proc.poll() is None:
                proc.kill()


def toplevel(path: str, session: bool = False) -> str:
    return _git(path, "rev-parse", "--show-toplevel", session=session).strip()


def status(path: str, hidden=None, session: bool = False) -> dict:
    """{root, branch, upstream, ahead, behind, files: [{path, x, y, orig?, sensitive}]}.
    `hidden(path_relative_to_the_repo_root) -> bool` marks files the sandbox must not see."""
    root = toplevel(path, session)
    info = file_status(root, hidden, session)
    state = repo_state(root)
    if state:
        info["operation"] = state
        info["conflicts"] = [f["path"] for f in info["files"] if f["x"] == "U" or f["y"] == "U" or f["x"] + f["y"] in ("AA", "DD")]
    return info


def file_status(root: str, hidden=None, session: bool = False) -> dict:
    """Porcelain file/branch status of an already resolved repository root.

    Callers validate the root before using it. Operation metadata is separate:
    card previews need paths/counts, while the full status above keeps merge controls.
    """
    out = _git(root, "status", "--porcelain=v1", "-z", "-b", "--renames", "--untracked-files=all", session=session)
    parts = out.split("\0")
    info = {"root": root, "branch": "", "upstream": "", "ahead": 0, "behind": 0, "files": []}
    i = 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if not rec:
            continue
        if rec.startswith("## "):
            head = rec[3:]
            branch, _, rest = head.partition("...")
            info["branch"] = "" if branch == "HEAD (no branch)" else branch.removeprefix("No commits yet on ")
            up, _, track = rest.partition(" [")
            info["upstream"] = up.strip()
            for item in track.rstrip("]").split(", "):
                if item.startswith("ahead "):
                    info["ahead"] = int(item[6:])
                elif item.startswith("behind "):
                    info["behind"] = int(item[7:])
            continue
        x, y, p = rec[0], rec[1], rec[3:]
        f = {"path": p, "x": x, "y": y}
        if x in "RC" or y in "RC":
            f["orig"] = parts[i]
            i += 1
        f["sensitive"] = bool(hidden and (hidden(p) or ("orig" in f and hidden(f["orig"]))))
        info["files"].append(f)
    if not session:
        info["files"] = _unstaged_renames(root, info["files"])
    return info


def _unstaged_renames(root: str, files: list[dict]) -> list[dict]:
    """Pair missing index files with untracked destinations using Git's own rename detection.

    Git status does not compare untracked files. A disposable index containing just the
    candidates, with intent-to-add destinations, makes that comparison without staging
    anything. Even the empty intent-to-add blob goes to a private object directory.
    Agent status and filtered patches keep their existing, separate paths.
    """
    deleted = {f["path"]: f for f in files if f["x"] == " " and f["y"] == "D"}
    added = {f["path"]: f for f in files if f["x"] == "?" and f["y"] == "?"}
    if not deleted or not added or len(deleted) + len(added) > 256:
        return files
    try:
        # Directories, devices and symlinks outside the repository are never read here.
        for path in added:
            _check_rel(root, path)
            mode = os.lstat(os.path.join(root, path)).st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                return files
        entries = _git(root, "ls-files", "--stage", "-z", "--", *map(literal, deleted))
        with tempfile.TemporaryDirectory(prefix="piper-renames-") as scratch:
            env = dict(snap_env(root, os.path.join(scratch, "objects")), GIT_INDEX_FILE=os.path.join(scratch, "index"))
            _git(root, "update-index", "-z", "--index-info", input=entries.encode("utf-8"), env=env)
            _git(root, "add", "--intent-to-add", "--", *map(literal, added), env=env, timeout=1)
            parts = _git(root, "diff", "--name-status", "-z", "-M", "-l256", "--no-ext-diff", "--no-textconv",
                         env=env, timeout=1).split("\0")
        renames, removed, i = {}, set(), 0
        while i < len(parts) and parts[i]:
            code = parts[i]
            if code.startswith("R") and i + 2 < len(parts):
                old, new = parts[i + 1:i + 3]
                if old in deleted and new in added:
                    renames[new] = dict(added[new], x=" ", y="R", orig=old,
                                        sensitive=deleted[old]["sensitive"] or added[new]["sensitive"])
                    removed.add(old)
                i += 3
            else:
                i += 2
        return [renames.get(f["path"], f) for f in files if f["path"] not in removed]
    except (GitError, OSError):
        # A concurrently edited file or unsupported index must not break the status panel.
        return files


def _hooks_in_worktree(root: str) -> bool:
    try:
        hp = _git(root, "config", "--get", "core.hooksPath", ok=(0, 1)).strip()
    except GitError:
        return False
    if not hp:
        return False
    full = os.path.realpath(hp if os.path.isabs(hp) else os.path.join(root, hp))
    return full == os.path.realpath(root) or full.startswith(os.path.realpath(root) + os.sep)


def _git_dir_hooks(root: str) -> bool:
    """Hooks in .git/hooks (not the shipped *.sample) - what fail-closed host git skips."""
    try:
        d = os.path.join(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", session=True).strip(), "hooks")
        return any(not n.endswith(".sample") for n in os.listdir(d))
    except (GitError, OSError):
        return False


def diff(path: str, file: str | None = None, untracked: bool = False) -> str:
    root = toplevel(path)
    if file is not None:
        _check_rel(root, file)
    if untracked and file:
        try:   # --no-index would read a FIFO / device until the timeout
            mode = os.lstat(os.path.join(root, file)).st_mode
        except OSError:
            mode = stat.S_IFREG
        if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
            return "%s is not a regular file - no diff\n" % file
        out = _git(root, "diff", "--no-index", "--no-color", "--no-ext-diff", "--no-textconv", "--",
                   "/dev/null", file, ok=(0, 1))
    else:
        base = ["diff", "HEAD", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames"]   # strict_filter parses a/X b/X only
        spec = [literal(file)] if file else []
        try:
            out = _git(root, *base, "--", *spec)
        except GitError:   # no HEAD yet (fresh repository)
            out = _git(root, "diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv", "--", *spec)
    return out[:MAX_DIFF] + ("\n[diff truncated at 1 MiB]\n" if len(out) > MAX_DIFF else "")


def _check_rel(root: str, rel: str) -> None:
    if not rel or rel.startswith("/") or ".." in rel.split("/") or "\0" in rel:
        raise GitError("invalid path %r" % rel)
    full = os.path.realpath(os.path.join(root, rel))
    if not (full == root or full.startswith(os.path.realpath(root) + os.sep)):
        raise GitError("path %r leaves the repository" % rel)


def refuse_exec_config(top: str) -> None:
    """Fail closed: host git never runs in a repository whose own config names a program (filter
    drivers, fsmonitor, hooksPath, sshCommand, aliases, credential helpers ... - a sandbox can write
    .git/config in git_mode "hole"). Checked BEFORE any git that could start one (status, add, push)."""
    if not FAIL_CLOSED:
        return
    keys = [k for k, v in _exec_config_entries(top) if k not in ("core.fsmonitor", "core.hookspath")   # _git neutralizes these
            and k != "core.pager"                                               # every host git runs with GIT_PAGER=cat
            and not k.startswith("http.")                                       # TLS / proxy settings run nothing
            and not (k.startswith("filter.") and not k.endswith((".clean", ".smudge", ".process")))
            and v.strip() not in LFS_FILTER.get(k, ())                          # the standard git-lfs filter
            and not any(extensions.call("git_trusted_config", k, v))]           # an extension's own host-run filter
    if keys:
        raise GitError("host git refused: the repository config names programs host git would run (%s) - remove "
                       "them from .git/config (or ask the user) first" % ", ".join(sorted(set(keys))[:5]))


def check_amend(top: str) -> None:
    """Amend only a commit no remote branch has: rewriting a pushed one is the terminal's job."""
    if not has_head(top):
        raise GitError("nothing to amend - no commit yet")
    if _git(top, "branch", "-r", "--format=%(refname)", "--contains", "HEAD").strip():
        raise GitError("HEAD is already pushed - amend it from a terminal if you really mean to rewrite it")


def commit(path: str, message: str, files: list[str], amend: bool = False, force: list[str] | None = None) -> dict:
    """Commit exactly `files` (they must be in the current status) with `message`; amend: replace HEAD
    with them (no files: its message only). `force`: existing files added with `git add -f` even when
    ignored (they are not in the status then)."""
    refuse_exec_config(toplevel(path))
    message = message.strip()
    if not message or len(message) > 10000:
        raise GitError("commit message must be 1..10000 characters")
    st = status(path)
    root = st["root"]
    known = {f["path"] for f in st["files"]} | {f.get("orig") for f in st["files"] if f.get("orig")}
    files = [f for f in files if f]
    force = [f for f in force or [] if f and f not in files]
    if not files and not force and not amend:
        raise GitError("no files selected")
    unknown = [f for f in files if f not in known]
    if unknown:
        raise GitError("not changed (refresh the panel): %s" % ", ".join(unknown[:5]))
    for f in files + force:
        _check_rel(root, f)
        if f in force and not os.path.isfile(os.path.join(root, f)):
            raise GitError("not a file: %s" % f)
    spec = [":(literal)" + f for f in files]
    # Only what the worktree still changes: `git add` of a deletion already staged matches no file and fails.
    worktree = {f["path"] for f in st["files"] if f["y"] != " "}
    pending = [":(literal)" + f for f in files if f in worktree or f not in {x["path"] for x in st["files"]}]
    if pending:
        _git(root, "add", "-A", "--", *pending)
    if force:
        _git(root, "add", "-f", "--", *[":(literal)" + f for f in force])
        spec += [":(literal)" + f for f in force]
    hooks_off = _hooks_in_worktree(root) or (FAIL_CLOSED and _git_dir_hooks(root))
    extra = ["-c", "core.hooksPath=/dev/null"] if hooks_off and not FAIL_CLOSED else []
    _git(root, *extra, "commit", *(["--amend", "--only"] if amend else []), "-m", message, *(["--", *spec] if spec else []),
         timeout=120)
    head = _git(root, "log", "-1", "--format=%h %s").strip()
    return {"commit": head, "hooks_disabled": hooks_off}


class _TreeMemo:
    """LRU of results computed from tree ids alone. A tree id is the hash of its content, so a result
    never goes stale; only the cost of keeping it is bounded. Ids that are not full hashes are not kept."""

    def __init__(self, size: int):
        self.size, self.items, self.lock = size, {}, threading.Lock()

    def get(self, key: tuple, trees: tuple, compute):
        if not all(_TREE.fullmatch(t or "") for t in trees):
            return compute()
        with self.lock:
            if key in self.items:
                self.items[key] = self.items.pop(key)
                return self.items[key]
        value = compute()
        with self.lock:
            self.items[key] = value
            while len(self.items) > self.size:
                self.items.pop(next(iter(self.items)))
        return value

    def clear(self) -> None:
        with self.lock:
            self.items.clear()


_TREE_MEMO = _TreeMemo(256)    # file lists, numstat and versions of compared trees (4 per comparison)
_DIFF_MEMO = _TreeMemo(16)     # bounded patch texts (up to 1 MiB each)


def tree_versions(top: str, tree: str, paths: list[str], objects: str | None = None, *, env: dict | None = None) -> dict:
    """Object and mode of exact paths in a pinned tree, including explicit absences."""
    out = {p: {"oid": None, "mode": None} for p in paths}
    if not paths:
        return out
    raw = _TREE_MEMO.get(("ls-tree", top, objects, tree, tuple(paths)), (tree,), lambda: _git(
        top, "ls-tree", "-z", tree, "--", *(literal(p) for p in paths), env=snap_env(top, objects) if env is None else env))
    for rec in raw.split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, kind, oid = meta.split()
        if path in out:
            out[path] = {"oid": oid, "mode": mode}
    return out


def tree_numstat(top: str, a: str, b: str, objects: str | None = None, *, env: dict | None = None) -> dict:
    """Numstat by destination, retaining a rename as one entry and binary counts as None."""
    parts = _TREE_MEMO.get(("numstat", top, objects, a, b), (a, b), lambda: _git(
        top, "diff-tree", "-r", "-M", "--numstat", "-z", "--no-commit-id", a, b,
        env=snap_env(top, objects) if env is None else env)).split("\0")
    out, i = {}, 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if not rec:
            continue
        added, deleted, path = rec.split("\t", 2)
        if not path:
            i += 1  # numstat -z rename: empty name, old path, new path
            path = parts[i]
            i += 1
        out[path] = {"add": int(added) if added.isdigit() else None,
                     "del": int(deleted) if deleted.isdigit() else None}
    return out


def tree_blob(top: str, tree: str, path: str, env: dict | None = None, limit: int = 2 << 20) -> dict:
    """An already-authorized tree path: resolve literally, check size, then read the blob id."""
    entry = _git(top, "ls-tree", "-z", tree, "--", literal(path), env=env)
    if not entry:
        return {"path": path, "tree": tree, "state": "missing"}
    meta, name = entry.rstrip("\0").split("\t", 1)
    mode, kind, oid = meta.split()
    if name != path:
        raise GitError("path does not identify one tree entry")
    out = {"path": path, "tree": tree, "oid": oid, "mode": mode}
    if kind != "blob":
        return dict(out, state="unsupported")
    size = int(_git(top, "cat-file", "-s", oid, env=env).strip())
    out["size"] = size
    if size > limit:
        return dict(out, state="too_large")
    raw = read_blob(top, oid, env, limit)
    if b"\0" in raw[:8192]:
        return dict(out, state="binary")
    return dict(out, state="text", text=raw.decode("utf-8", "replace"), final_newline=raw.endswith(b"\n"))


def stage_reviewed(top: str, path: str, version: dict, objects: str, staging: dict, target: dict) -> None:
    """Stage a pinned blob rather than running filters on a possibly changed working file."""
    stage_versions(top, {path: version}, objects, staging, target)


def stage_versions(top: str, versions: dict, objects: str | None, staging: dict, target: dict) -> None:
    """Update selected index entries atomically, including deletions and both sides of a rename."""
    refuse_exec_config(top)
    env = snap_env(top, objects)
    records = []
    for path, version in versions.items():
        _check_rel(top, path)
        oid, mode = version.get("oid"), version.get("mode")
        if oid is None:
            null_oid = "0" * len(_git(top, "hash-object", "--stdin", input=b"").strip())
            records.append("0 %s\t%s\0" % (null_oid, path))
            continue
        if mode not in ("100644", "100755", "120000") or not isinstance(oid, str) or not _TREE.fullmatch(oid):
            raise GitError("unsupported reviewed file mode or blob id")
        if int(_git(top, "cat-file", "-s", oid, env=env).strip()) > (2 << 20):
            raise GitError("file is too large to review (2 MiB)")
        copied = _git(top, "hash-object", "-w", "--stdin", input=read_blob(top, oid, env)).strip()
        if copied != oid:
            raise GitError("reviewed blob did not retain its object id")
        records.append("%s %s\t%s\0" % (mode, oid, path))
    if not staging or not all(path in staging for path in versions) or not target:
        raise GitError("Review has no index or checkout identity; refresh.")
    expected = {p: staging[p] for p in versions}
    raw = "".join(records).encode("utf-8", "surrogateescape")
    actual = pinned_env(top)

    @contextmanager
    def publish():
        # Prepare locks HEAD and its referent. Replace the selected index entries
        # while those locks and Git's index.lock still protect the approved state.
        with _locked_index(top, actual, expected, raw):
            if commit_target(top) != target:
                raise GitError("Checkout, branch or HEAD changed since review; refresh.")
        yield

    _verify_head_transaction(top, actual, target, publish)


def _verify_head_transaction(top, actual, target, publish):
    """Keep HEAD and its referent locked until the index replacement has finished."""
    old = target["head"] or "0" * len(_git(top, "hash-object", "--stdin", input=b"").strip())
    _git(top, "update-ref", "--stdin", input=("verify HEAD %s\n" % old).encode(), env=actual, prepared=publish)


def commit_target(top: str) -> dict:
    """Identity of the checkout, its private and shared Git dirs, and HEAD (including unborn/detached)."""
    def identity(path):
        st = os.stat(path)
        return os.path.realpath(path), st.st_dev, st.st_ino

    checkout = toplevel(top, session=True)
    if not os.path.isabs(checkout) or os.path.realpath(top) != os.path.realpath(checkout):
        raise GitError("Expected the checkout root. Refresh and review again.")
    dirs = (identity(checkout), identity(pinned_env(top)["GIT_DIR"]), identity(_common_dir(top)))
    ref = _git(top, "symbolic-ref", "-q", "--no-recurse", "HEAD", ok=(0, 1)).rstrip("\n")
    head = _git(top, "rev-parse", "--verify", "--quiet", "HEAD", ok=(0, 1)).strip()
    if ref and _git(top, "symbolic-ref", "-q", "HEAD").rstrip("\n") != ref:
        raise GitError("Indirect branch reference in HEAD; select a direct branch and review again.")
    if not ref and not head or ref and not ref.startswith("refs/heads/"):
        raise GitError("Cannot identify HEAD; refresh the checkout.")
    return {"checkout": hashlib.sha256(os.fsencode(repr(dirs))).hexdigest(), "ref": ref, "head": head}


def prepare_paths(top: str, target: dict, files: list[str], objects: str, force=()) -> dict:
    """Build the exact selected tree off HEAD in a private object store. No change to the user's index."""
    refuse_exec_config(top)
    paths = list(dict.fromkeys([*files, *force]))
    for path in paths:
        _check_rel(top, path)
    if not paths or commit_target(top) != target:
        raise GitError("Checkout, branch or HEAD changed; review again.")
    staging = index_entries(top, paths)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(objects)) as tmp:
        env = dict(snap_env(top, objects), GIT_INDEX_FILE=os.path.join(tmp, "index"))
        head = target["head"]
        _git(top, "read-tree", *([head] if head else ["--empty"]), session=True, env=env)
        for group, flags in ((files, []), (force, ["-f"])):
            if group:
                _git(top, "-c", "core.hooksPath=/dev/null", "add", "-A", *flags, "--",
                     *map(literal, group), session=True, env=env)
        tree = _git(top, "write-tree", session=True, env=env).strip()
        names = _git(top, "diff", "--cached", "--no-renames", "--name-only", "-z",
                     *([head] if head else []), "--", session=True, env=env).split("\0")
        if set(filter(None, names)) != set(paths):
            raise GitError("Selected paths changed or include an unreviewed directory; refresh git_status.")
        versions = tree_versions(top, tree, paths, objects, env=env)
        patch, more = _git_head(top, "diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv",
                                "--no-renames", "--binary", "--full-index", *([head] if head else []), "--",
                                limit=COMMIT_DIFF_MAX, session=True, env=env)
        if more or not patch.strip():
            raise GitError("Exact diff unavailable or larger than %d MB; commit smaller changes." % (COMMIT_DIFF_MAX >> 20))
        # `versions` bind the exact blobs; `patch` is what the card can show of them
        patch, unshown = card_patches(sorted(_patch_set(patch)))
        if commit_target(top) != target or staging != index_entries(top, paths):
            raise GitError("Checkout, HEAD or index changed while preparing the commit; review again.")
        return {"target": target, "versions": versions, "staging": staging, "patch": patch, "unshown": unshown}


def index_stamp(top: str) -> tuple | None:
    """Detect an index replacement while computing a read-only review. Git publishes
    through index.lock. A later write also verifies the selected entries under lock."""
    try:
        return common.file_version(common.safe_stat(pinned_env(top)["GIT_DIR"], "index"))
    except FileNotFoundError:
        return None


def index_entries(top: str, paths: list[str]) -> dict:
    """Compare selected entries, not stat cache timestamps or another user's unrelated staging."""
    entries = dict.fromkeys(paths)
    if paths:
        raw = _git(top, "ls-files", "--stage", "-z", "--", *map(literal, paths), session=True)
        for record in raw.split("\0"):
            if record:
                meta, name = record.split("\t", 1)
                if name in entries:
                    entries[name] = meta if meta.endswith(" 0") else "unmerged"
    return entries


def selection_versions(top, rows, staging=None):
    """Attach per-path index and working-copy identities to the panel and its comparison."""
    if staging is None:
        staging = index_entries(top, [p for f in rows for p in (f["path"], f.get("orig")) if p])

    def digest(value):
        return hashlib.sha256(repr(value).encode("utf-8", "surrogateescape")).hexdigest()

    for f in rows:
        if f.get("withheld"):
            continue
        for path, prefix in ((f["path"], ""), (f.get("orig"), "orig_")):
            if not path:
                continue
            try:
                file = common.file_version(os.lstat(os.path.join(top, path)))
            except FileNotFoundError:
                file = None
            stage = staging.get(path)
            f[prefix + "index_version"] = digest(stage)
            f[prefix + "work_version"] = digest((stage, file))


def _ref_transaction(top, args, env, request, prepared, timeout):
    """Check symbolic identity *after* Git locks HEAD and its referent. EOF aborts a prepared transaction."""
    with tempfile.TemporaryFile() as err, subprocess.Popen(
            ["git", *SAFE, *_closed(), *args], cwd=top, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err) as process:
        timer = threading.Timer(timeout, process.kill)
        timer.start()
        try:
            def command(data, expected):
                process.stdin.write(data)
                process.stdin.flush()
                if process.stdout.readline() != expected:
                    err.seek(0)
                    raise GitError(err.read(2000).decode("utf-8", "replace").strip() or
                                   "Git ref transaction failed; refresh HEAD before retrying.")
            command(b"start\n", b"start: ok\n")
            command(request + b"prepare\n", b"prepare: ok\n")
            with prepared():
                command(b"commit\n", b"commit: ok\n")
            return ""
        finally:
            process.stdin.close()
            process.wait()
            timer.cancel()


@contextmanager
def _locked_index(top, env, expected, raw, replacement=None):
    """Use Git's exclusive index lock, preparing the replacement before advancing any ref."""
    path = os.path.join(env["GIT_DIR"], "index")
    lock = path + ".lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except FileExistsError:
        raise GitError("Git index locked by another operation; refresh before retrying.") from None
    try:
        with os.fdopen(fd, "wb") as out:
            if "unmerged" in expected.values():
                raise GitError("Resolve index conflicts before committing.")
            # With an index-only review the new commit consumes pinned blobs and
            # never writes the user's index, including staging after validation.
            if expected and expected != index_entries(top, list(expected)):
                raise GitError("Selected index entries changed since review; refresh.")
            if raw or replacement:
                if os.path.islink(path):
                    raise GitError("Cannot replace a linked index.")
                if replacement or os.path.exists(path):
                    with open(replacement or path, "rb") as src:
                        shutil.copyfileobj(src, out)
                        # Git treats files at least as new as the index as potentially dirty.
                        # Copying must not move that boundary past a concurrent same-size edit.
                        out.flush()
                        st = os.fstat(src.fileno())
                        os.utime(out.fileno(), ns=(st.st_atime_ns, st.st_mtime_ns))
                else:
                    # An empty file is not a valid Git index.
                    _git(top, "read-tree", "--empty", env=dict(env, GIT_INDEX_FILE=lock))
        if raw:
            _git(top, "update-index", "-z", "--index-info", env=dict(env, GIT_INDEX_FILE=lock), input=raw)
        yield
        if raw or replacement:
            os.replace(lock, path)
            lock = None
    finally:
        if lock:
            os.unlink(lock)


def commit_reviewed(top: str, message: str, head: str, versions: dict, objects: str, index: str,
                    amend: bool = False, keep_index: bool = False, *, target: dict | None = None,
                    staging: dict | None = None, guard=nullcontext) -> dict:
    """Commit pinned blobs under Git's ref and index locks.

    A private index leaves unrelated staging intact. commit-tree bypasses hooks which could
    rewrite reviewed content. An agent writing after validation keeps its edit uncommitted.
    """
    message = message.strip()
    if not message or len(message) > 10000:
        raise GitError("commit message must be 1..10000 characters")
    refuse_exec_config(top)
    operation = repo_state(top)
    if operation:
        raise GitError("A %s is in progress - finish it in Git before committing reviewed files." % operation)
    target = target if target is not None else commit_target(top)
    if target["head"] != head or commit_target(top) != target:
        raise GitError("Checkout, branch or HEAD changed since review; refresh.")
    if staging is None:
        staging = index_entries(top, list(versions))
    env = dict(pinned_env(top), GIT_INDEX_FILE=index)
    records = []
    try:
        _git(top, "read-tree", *([head] if head else ["--empty"]), env=env)
        source = snap_env(top, objects)
        for path, version in versions.items():
            _check_rel(top, path)
            oid, mode = version["oid"], version["mode"]
            if oid is None:
                records.append("0 %s\t%s\0" % ("0" * (len(head) or 40), path))
                continue
            if mode not in ("100644", "100755", "120000") or not _TREE.fullmatch(oid):
                raise GitError("unsupported reviewed file mode or blob id")
            size = int(_git(top, "cat-file", "-s", oid, env=source).strip())
            if size > (2 << 20):
                raise GitError("file is too large to review (2 MiB)")
            data = read_blob(top, oid, source)
            copied = _git(top, "hash-object", "-w", "--stdin", input=data).strip()
            if copied != oid:
                raise GitError("reviewed blob did not retain its object id")
            records.append("%s %s\t%s\0" % (mode, oid, path))
        raw = "".join(records).encode("utf-8", "surrogateescape")
        # A checked-file commit takes the working version, not a third version
        # that only exists in the index. Advance clean entries, preserve partial
        # staging (including a staged deletion) and never rewrite an index review.
        update = b""
        if not keep_index:
            base = tree_versions(top, head, list(versions)) if head else {}
            for path, record in zip(versions, records):
                prior = base.get(path)
                clean = "%s %s 0" % (prior["mode"], prior["oid"]) if prior and prior["oid"] else None
                if staging.get(path) == clean:
                    update += record.encode("utf-8", "surrogateescape")
        _git(top, "update-index", "-z", "--index-info", env=env, input=raw)
        tree = _git(top, "write-tree", env=env).strip()
        if amend:   # HEAD's own parents (check_amend: HEAD is on no remote branch)
            if not head:
                raise GitError("nothing to amend - no commit yet")
            parents = _git(top, "show", "-s", "--format=%P", head).split()
            who = _git(top, "show", "-s", "--format=%an%x00%ae%x00%aI", head).rstrip("\n").split("\0")
            author = dict(zip(("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE"), who))
        elif head and tree == _git(top, "rev-parse", head + "^{tree}").strip():
            raise GitError("reviewed files have no changes against HEAD")
        else:
            parents, author = [head] if head else [], {}
        commit_id = _git(top, "commit-tree", tree, *[x for p in parents for x in ("-p", p)], "-m", message,
                         env=author).strip()

        @contextmanager
        def prepared():
            if commit_target(top) != target or repo_state(top):
                raise GitError("Checkout, branch or HEAD changed since review; refresh.")
            if amend:
                check_amend(top)
            with guard():
                yield

        warning = ""
        advanced = False
        try:
            with _locked_index(top, env, {} if keep_index else staging, update):
                request = "update HEAD %s %s\n" % (commit_id, head or "0" * len(commit_id))
                _git(top, "update-ref", "-m", "commit: " + message.splitlines()[0], "--stdin",
                     input=request.encode("ascii"), env=env, prepared=prepared)
                advanced = True
        except OSError:
            if not advanced:
                raise
            warning = "Committed, but the selected index entries could not be updated; refresh the index."
        result = {"commit": _git(top, "show", "-s", "--format=%h %s", commit_id).strip(), "hooks_disabled": True}
        if warning:
            result["index_warning"] = warning
        return result
    finally:
        for name in (index, index + ".lock"):
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass


def unpushed_deletions(path: str, source: str = "HEAD") -> list[str]:
    """Repo-relative paths that commits on HEAD no remote branch has yet delete, that HEAD
    does not have, and that still exist in the host's working tree - a deletion the host
    did itself (rm, a rename) is gone from the disk too; one committed in a sandbox, where
    the file was hidden, is not. `-c`: a merge counts with what differs from ALL its parents
    (a conflict resolved by `git rm`), not with what a merged branch already deleted.
    --no-renames: a copy of a hidden file's old content elsewhere does not turn its deletion
    into a rename."""
    root = toplevel(path)
    if not _git(root, "remote").strip():
        return []   # nowhere to push to: nothing to check (and no walk through the whole history)
    out = _git(root, "log", "-z", "--format=", "--name-only", "--no-renames", "--diff-filter=D", "-c", source,
               "--not", "--remotes")
    gone = {p.strip("\n") for p in out.split("\0")} - {""}
    if not gone:
        return []
    have = set(_git(root, "ls-tree", "-r", "-z", "--name-only", "--full-tree", source).split("\0"))
    return sorted(p for p in gone if p not in have and os.path.lexists(os.path.join(root, p)))


def remote_refs_known(path: str) -> bool:
    """Whether anything was fetched from (or pushed to) a remote: without it every commit
    is unpushed, so unpushed_deletions checks the whole history."""
    return bool(_git(toplevel(path), "for-each-ref", "--count=1", "--format=%(refname)", "refs/remotes").strip())


MAIN_LINES = ("main", "master", "develop", "dev")   # a direct push warns; an extension adds its own (MAIN_LINES)
FIXUP_RE = re.compile(r"^(fixup!|squash!|amend!|wip\b|WIP\b|tmp\b|temp\b)", re.I)
PUSH_COMMITS_MAX = 200


def main_lines() -> tuple:
    return MAIN_LINES + tuple(extensions.items("MAIN_LINES"))


def _cfg(root: str, key: str) -> str:
    try:
        return _git(root, "config", "--get", "--end-of-options", key).strip()
    except GitError:
        return ""


def branch_remote(root: str, branch: str) -> str:
    """The remote a push of `branch` goes to: its own, else origin, else the first one; "" = there is none."""
    remotes = [r for r in _git(root, "remote").split() if r]
    remote = _cfg(root, "branch.%s.remote" % branch) if branch != "HEAD" else ""
    return remote if remote in remotes else "origin" if "origin" in remotes else (remotes[0] if remotes else "")


def push_plan(root: str) -> dict:
    """Where a push of HEAD goes: {branch, remote, target (the remote's branch), upstream, args, new (no such
    remote branch yet), ref (refs/remotes/... or "")}. The upstream when it has the branch's name; otherwise
    (none, or another name: plain `git push` refuses that with push.default=simple) <remote>/<branch>, set as
    the upstream by the push."""
    branch = current_branch(root)
    up = upstream(root)
    merge = _cfg(root, "branch.%s.merge" % branch) if branch != "HEAD" else ""
    remotes = [r for r in _git(root, "remote").split() if r]
    remote = branch_remote(root, branch)
    same = bool(up) and merge == "refs/heads/" + branch
    args = ["push"] if same else ["push", "-u", remote, "HEAD"]
    ref = "refs/remotes/%s/%s" % (remote, branch)
    exists = bool(remote) and branch != "HEAD" and ref_exists(root, ref)
    return {"branch": branch, "remote": remote, "target": branch, "upstream": up, "args": args,
            "new": not exists, "ref": ref if exists else "", "remotes": remotes}


def push_preview(path: str, hidden=None, withheld=None) -> dict:
    """What a push would send (the GUI's Push dialog, IntelliJ's Push Commits): the plan, the commits not on the
    remote branch yet (all remotes for a new one), the files they change together, and checks
    [{level: block|warn|info, text}] - a block disables Push. hidden(path) = hidden from Claude."""
    root = toplevel(path)
    plan = push_plan(root)
    head, snapshot, _urls = push_snapshot(root, plan)
    st = status(root)
    checks: list[dict] = []

    def add(level: str, text: str, **details) -> None:
        checks.append({"level": level, "text": text, **details})
    state = repo_state(root)
    if state:
        add("block", "A %s is in progress. Ask the agent to finish it, then reopen Push." % state, code="operation")
    branch, remote = plan["branch"], plan["remote"]
    commits: list[dict] = []
    files: list[dict] = []
    base, behind, more = "", 0, False
    if branch == "HEAD":
        add("block", "HEAD is detached - switch to a branch to push.")
    elif not remote:
        add("block", "The repository has no remote to push to.")
    elif head:
        rng = [plan["ref"] + ".." + head] if plan["ref"] else [head, "--not", "--remotes"]
        out = _git(root, *VIEW, "log", "--no-color", "-n", str(PUSH_COMMITS_MAX + 1),
                   "--format=%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1f%P%x1e", *rng, "--", timeout=60)
        for rec in out.split("\x1e"):
            f = rec.strip("\n").split("\x1f")
            if len(f) < 6:
                continue
            more = len(commits) >= PUSH_COMMITS_MAX
            if more:
                break
            commits.append({"hash": f[0], "short": f[1], "author": f[2], "date": f[3], "subject": f[4],
                            "merge": len(f[5].split()) > 1})
        if plan["ref"]:
            behind = int(_git(root, "rev-list", "--count", head + ".." + plan["ref"]).strip() or 0)
            base = _git(root, "merge-base", head, plan["ref"]).strip() if commits else ""
        elif commits:
            oldest = _git(root, "rev-list", "--parents", "-n", "1", commits[-1]["hash"]).split()
            base = oldest[1] if len(oldest) > 1 else ""
        if commits:
            head = commits[0]["hash"]
            empty = "4b825dc642cb6eb9a060e54bf8d69288fbee4904" if len(head) == 40 else \
                "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321"
            files = _tree_files(root, [base or empty, head], withheld or (lambda _p: False))
        if plan["upstream"] and plan["args"] != ["push"]:
            add("warn", "The upstream is %s, a different name: git would refuse the push. It goes to %s/%s and "
                "becomes the upstream." % (plan["upstream"], remote, branch))
        if behind:
            add("block", "%s/%s has %d commit%s that %s not here: the push would be rejected. Pull first." % (
                remote, branch, behind, "" if behind == 1 else "s", "is" if behind == 1 else "are"), code="behind")
        if not commits:
            if plan["new"]:
                add("info", "No new commits: the push only creates %s/%s." % (remote, branch))
            else:
                add("block", "Nothing to push: %s/%s already has every commit." % (remote, branch))
        if branch in main_lines() and commits:
            add("warn", "This pushes straight to %s/%s - normally a change goes there through a merge request." % (remote, branch))
        fix = [c["subject"] for c in commits if FIXUP_RE.match(c["subject"])]
        if fix:
            add("warn", "%s a fixup / WIP (%s) - squash before pushing?" % (
                "1 commit is" if len(fix) == 1 else "%d commits are" % len(fix), fix[0][:80]))
        merges = sum(1 for c in commits if c["merge"])
        if merges:
            add("info", "%d merge commit%s in the push." % (merges, "" if merges == 1 else "s"))
        if hidden:
            secret = [f["path"] for f in files if hidden(f["path"]) and f["status"][:1] != "D"]
            if secret:
                add("warn", "The push contains %d file%s hidden from Claude (%s) - meant for the server?" % (
                    len(secret), "" if len(secret) == 1 else "s", ", ".join(secret[:3])))
    if st["files"]:
        n = len(st["files"])
        add("info", "%d changed file%s not committed - not part of this push." % (n, "" if n == 1 else "s"))
    return {"snapshot": snapshot, "branch": branch, "remote": remote, "target": plan["target"], "upstream": plan["upstream"],
            "new": plan["new"], "command": "git " + " ".join(plan["args"]), "base": base, "behind": behind, "state": state, "conflicts": st.get("conflicts", []),
            "commits": commits, "more": more, "files": files[:COMMIT_FILES_MAX],
            "truncated": len(files) > COMMIT_FILES_MAX, "checks": checks}


def _transport_version(top, env=None):
    """Include push/fetch defaults, URL rewrites, upstream and transport settings. Never log their values."""
    config = _git(top, "config", "--includes", "--null", "--get-regexp",
                  r"^(remote|branch|push|fetch|url|lfs|http|protocol|merge|pull|rebase)\.", ok=(0, 1), env=env)
    return hashlib.sha256(config.encode()).hexdigest()


def _push_refs(top, env=None):
    rows = _git(top, "for-each-ref", "--sort=refname", "--format=%(refname) %(objectname) %(symref)", env=env)
    if "\ufffd" in rows:
        raise GitError("Cannot identify a push ref; review locally in Git.")
    return {name: (oid, sym) for name, oid, sym in (row.split(" ", 2) for row in rows.splitlines())}


def _push_specs(top, args):
    """Share destination and source selection between review and LFS."""
    _, rest = _sub(args)
    pos, repo, skip, dry, delete = [], "", False, False, False
    for i, a in enumerate(rest):
        if skip:
            skip = False
        elif a in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
            if a == "--repo" and i + 1 < len(rest):
                repo = rest[i + 1]
            skip = True
        elif a.startswith("--repo="):
            repo = a.partition("=")[2]
        elif a.startswith("--dr") and "--dry-run".startswith(a):
            dry = True
        elif a == "--no-dry-run":
            dry = False
        elif a.startswith("--de") and "--delete".startswith(a):
            delete = True
        elif re.fullmatch(r"-[qvfund46]+", a):
            dry |= "n" in a
            delete |= "d" in a
        elif not a.startswith("-"):
            pos.append(a)
    remote = repo or (pos.pop(0) if pos else "")
    remotes = _git(top, "remote").splitlines()
    if not remote:
        branch = current_branch(top)
        remote = (_cfg(top, "branch.%s.pushRemote" % branch) or _cfg(top, "remote.pushDefault")
                  or _cfg(top, "branch.%s.remote" % branch) or (remotes[0] if len(remotes) == 1 else "origin"))
    if not pos and remote in remotes and not any(a in rest for a in ("--mirror", "--all", "--branches", "--tags")):
        pos = _git(top, "config", "--get-all", "--end-of-options", "remote.%s.push" % remote, ok=(0, 1)).splitlines()
    if delete:
        return remote, [], True
    if "--mirror" in rest:
        pos.append("refs/*")
    if any(a in rest for a in ("--all", "--branches")):
        pos.append("refs/heads/*")
    elif not pos and "--tags" not in rest and _cfg(top, "push.default").lower() == "matching":
        pos.append(":")
    if "--tags" in rest:
        pos.append("refs/tags/*")
    if not pos:
        branch = current_branch(top)
        default = _cfg(top, "push.default").lower() or "simple"
        merge = _cfg(top, "branch.%s.merge" % branch)
        if default == "current" or default == "simple" and (not merge or merge == "refs/heads/" + branch):
            merge = "refs/heads/" + branch
        elif default not in ("upstream", "tracking") or remote != _cfg(top, "branch.%s.remote" % branch):
            merge = ""
        if branch != "HEAD" and merge.startswith("refs/heads/"):
            pos = ["HEAD:" + merge]
    return remote, pos, dry


def _push_selection(top, pos, refs):
    """The sources to check for hidden deletions, including a non-current refspec."""
    sources = {}
    for arg in pos:
        ref = arg.lstrip("+").split(":", 1)[0]
        if arg.lstrip("+") == ":":
            ref = "refs/heads/*"
        if "*" in ref:
            pat = re.compile(re.escape(ref).replace(r"\*", ".*"))
            sources.update({name: oid for name, (oid, _) in refs.items() if pat.fullmatch(name)})
        elif ref and ref not in ("HEAD", "@", "tag"):
            oid = _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}", ok=(0, 1, 128)).strip()
            if oid:
                sources[ref] = oid
    return sources


def raw_push_inputs(top, args):
    """A refspec may select a non-current branch, a tag or many refs. Bind all of them,
    including the tracking refs that supply implicit --force-with-lease expectations."""
    refs = _push_refs(top)
    specs = _push_specs(top, args)
    return dict(target=commit_target(top), refs=refs, config=_transport_version(top),
                specs=specs, sources=_push_selection(top, specs[1], refs))


def raw_push_summary(approved):
    lines = ["Checkout HEAD @ " + (approved["target"]["head"] or "(unborn)")]
    for name, oid in approved["sources"].items():
        lines.append(name + " @ " + oid)
    lines.append("Destination configuration version: " + approved["config"])
    return "\n".join(lines)


def _publish_metadata(root, name, data, expected):
    """Use Git's lock convention and refuse to replace a different file version."""
    lock = os.path.join(root, name + ".lock")
    with open(lock, "xb") as pending:
        try:
            common.safe_write(root, name, data, expected=expected, create=expected is None,
                              mode=stat.S_IMODE(expected.st_mode) if expected is not None else 0o644,
                              exact_mode=expected is not None)
        finally:
            try:
                if os.path.samestat(os.fstat(pending.fileno()), os.lstat(lock)):
                    os.unlink(lock)
            except FileNotFoundError:
                pass


def _sync_push_tracking(top, private, env, approved, config):
    """Publish only Git's tracking updates. A concurrent fetch or config edit wins."""
    if _transport_version(top) != approved["config"] or commit_target(top) != approved["target"]:
        return False
    before, after = approved["refs"], _push_refs(top, env)
    edits = []
    for name in before.keys() | after.keys():
        if not name.startswith("refs/remotes/") or before.get(name) == after.get(name):
            continue
        old, new = before.get(name), after.get(name)
        if old and old[1] or new and new[1]:
            return False
        if new:
            edits.append("update %s %s %s" % (name, new[0], old[0] if old else "0" * len(new[0])))
        else:
            edits.append("delete %s %s" % (name, old[0]))
    if edits:
        _git(top, "update-ref", "--no-deref", "--stdin", input=("\n".join(edits) + "\n").encode())
    updated = common.safe_read(private, "config", 8 << 20)
    if updated != config:  # -u / push.autoSetupRemote
        root = _common_dir(top)
        current = common.safe_stat(root, "config")
        if common.safe_read(root, "config", 8 << 20) != config:
            return False
        _publish_metadata(root, "config", updated, current)
    return True


def session_push(top, args, hidden, approved, guard):
    """Run Git's own refspec, lease, multi-URL and upstream logic against a private
    snapshot. No mutable source name or local remote URL is re-read by the transport."""
    def verify():
        if raw_push_inputs(top, args) != approved:
            raise GitError("Push source or destination changed. Review the current refs and remote again.")

    verify()
    with tempfile.TemporaryDirectory() as private:
        shared = _common_dir(top)
        original = pinned_env(top)["GIT_DIR"]
        env = dict(GIT_DIR=private, GIT_COMMON_DIR=private, GIT_WORK_TREE=top,
                   GIT_OBJECT_DIRECTORY=os.path.join(shared, "objects"))
        os.mkdir(os.path.join(private, "refs"))
        target = approved["target"]
        head = "ref: " + target["ref"] if target["ref"] else target["head"]
        common.safe_write(private, "HEAD", (head + "\n").encode())
        packed = []
        for name, (oid, sym) in approved["refs"].items():
            if sym:
                os.makedirs(os.path.join(private, *common._parts(name)[:-1]), exist_ok=True)
                common.safe_write(private, name, ("ref: " + sym + "\n").encode())
            else:
                packed.append(oid + " " + name + "\n")
        common.safe_write(private, "packed-refs", "".join(packed).encode())
        config = common.safe_read(shared, "config", 8 << 20)
        common.safe_write(private, "config", config, mode=0o600)
        for root, name in ((original, "config.worktree"), (shared, "shallow")):
            if os.path.exists(os.path.join(root, name)):
                common.safe_write(private, name, common.safe_read(root, name, 8 << 20), mode=0o600)
        if _transport_version(top, env) != approved["config"] or _push_refs(top, env) != approved["refs"]:
            raise GitError("Cannot reproduce the reviewed Git refs or destination; review locally in Git.")

        @contextmanager
        def dispatch():
            verify()
            with guard():
                yield

        with dispatch():
            pass
        result = session_run(top, args, hidden, env=env, guard=dispatch, push=approved)
        if result["rc"] == 0:
            try:
                tracked = _sync_push_tracking(top, private, env, approved, config)
            except (OSError, ValueError, GitError):
                tracked = False
            if not tracked:
                result["output"] += "\nPushed, but tracking changed concurrently; refresh Git."
        return result


def push_snapshot(root: str, plan: dict, *, tracking=None) -> tuple[str, str, list[str]]:
    """Bind the confirmation to the exact source commit and configured destination."""
    head = _git(root, "rev-parse", "--verify", "HEAD").strip() if has_head(root) else ""
    urls = _git(root, "remote", "get-url", "--push", "--all", plan["remote"]).splitlines() if plan["remote"] else []
    if tracking is not None:
        prefix = "refs/remotes/%s/" % plan["remote"]
        tracking.update({ref: oid for ref, (oid, _) in _push_refs(root).items() if ref.startswith(prefix)})
        tip = tracking.get(plan["ref"], "")
    else:
        tip = _git(root, "rev-parse", plan["ref"]).strip() if plan["ref"] else ""
    value = json.dumps([commit_target(root), head, plan, urls, tip], sort_keys=True).encode()
    return head, hashlib.sha256(value).hexdigest(), urls


def _push_url_config(root: str, remote: str, destination: str) -> list[str]:
    """Keep named-remote transport/LFS settings when the confirmed push uses its immutable URL."""
    prefix = "remote." + remote + "."
    values = _git(root, "config", "--null", "--get-regexp", "^remote\\." + re.escape(remote) + r"\.", ok=(0, 1))
    args = []
    for record in values.split("\0"):
        key, sep, value = record.partition("\n")
        if not sep or not key.startswith(prefix):
            continue
        setting = key[len(prefix):]
        if setting in ("url", "pushurl", "fetch", "push", "mirror"):
            continue   # the reviewed URL, source and destination ref are explicit
        args += ["-c", "remote." + destination + "." + setting + "=" + value]
    return args


def push(path: str, expected: str | None = None, *, check=None, guard=None) -> dict:
    root = toplevel(path)
    refuse_exec_config(root)
    plan = push_plan(root)
    if plan["branch"] == "HEAD" or not plan["remote"]:
        raise GitError("nothing to push to: %s" % ("HEAD is detached" if plan["branch"] == "HEAD" else "no remote"))
    source = "HEAD"
    pushed = _git(root, "rev-parse", "--verify", "HEAD").strip() if has_head(root) else ""
    args = plan["args"]
    tracking_updated = False
    if expected is not None:
        source, actual, urls = push_snapshot(root, plan)
        pushed = source
        if not isinstance(expected, str) or expected != actual or not source:
            raise GitError("Push scope changed - reopen Push to review the current commits and destination.")
        operation = repo_state(root)
        if operation:
            raise GitError("A %s is in progress - finish it, then reopen Push." % operation)
        # Both endpoints and the source stay pinned while LFS or Git takes time.
        # Passing the mutable remote name would reopen a set-url race after this check.
        configs = [_push_url_config(root, plan["remote"], url) for url in urls]
        fetch = _git(root, "config", "--get-all", "remote." + plan["remote"] + ".fetch", ok=(0, 1)).splitlines()
        target_ref = "refs/remotes/" + plan["remote"] + "/" + plan["target"]
        old_tip = _git(root, "rev-parse", "--verify", target_ref, ok=(0, 128)).strip()
        mapped = not any(spec.startswith("^") for spec in fetch) and any(
            spec.lstrip("+") in ("refs/heads/*:refs/remotes/" + plan["remote"] + "/*",
                                "refs/heads/" + plan["target"] + ":" + target_ref) for spec in fetch)
        branch_config = [_cfg(root, "branch." + plan["branch"] + "." + key) for key in ("remote", "merge")]
        def same_destination():
            return current_branch(root) == plan["branch"] and \
                _git(root, "remote", "get-url", "--push", "--all", plan["remote"]).splitlines() == urls and \
                _git(root, "config", "--get-all", "remote." + plan["remote"] + ".fetch", ok=(0, 1)).splitlines() == fetch and \
                [_cfg(root, "branch." + plan["branch"] + "." + key) for key in ("remote", "merge")] == branch_config
        lfs, out = "", ""
        options = {"guard": guard} if guard else {}
        for url, config in zip(urls, configs):
            if check:
                check()
            lfs += lfs_prepush(root, url, [source], config=config, **options)
            if check:
                check()
            out += _git(root, *config, "push", url, source + ":refs/heads/" + plan["target"], timeout=180, **options)
        # Git 2.56 can update matching named remotes even for a URL push; older Git does not.
        # Accept the exact pushed tip, otherwise advance a still-matching mapping with CAS.
        try:
            if mapped and same_destination():
                current_tip = _git(root, "rev-parse", "--verify", target_ref, ok=(0, 128)).strip()
                if current_tip != source:
                    _git(root, "update-ref", target_ref, source, old_tip or "0" * len(source))
                tracking_updated = True
            else:
                out += "\nPushed to the reviewed destination; tracking was not changed because its configuration changed."
        except GitError:
            out += "\nPushed, but tracking changed concurrently; refresh Git."
    else:
        lfs = lfs_prepush(root, plan["remote"], [source])
        out = _git(root, *args, timeout=180)
    if expected is not None and tracking_updated and plan["args"] != ["push"]:
        try:
            if same_destination():
                _git(root, "branch", "--set-upstream-to=" + plan["remote"] + "/" + plan["target"], plan["branch"])
        except GitError:
            out += "\nPushed, but tracking could not be set; refresh Git and set the upstream."
    return {"branch": plan["branch"], "head": pushed, "output": (lfs + out)[-2000:]}


def _lfs_repo(root: str) -> bool:
    """Does the repository keep files in Git LFS (its .gitattributes, or an LFS object store)?"""
    try:
        gitdir = _git(root, "rev-parse", "--absolute-git-dir", session=True).strip()
    except GitError:
        return False
    if os.path.isdir(os.path.join(gitdir, "lfs", "objects")):
        return True
    for f in (os.path.join(root, ".gitattributes"), os.path.join(gitdir, "info", "attributes")):
        try:
            with open(f, "rb") as fh:
                if b"filter=lfs" in fh.read(1 << 20):
                    return True
        except OSError:
            pass
    return False


def lfs_prepush(root: str, remote: str, refs: list[str], *, config: list[str] | None = None, env=None, guard=None) -> str:
    """git_fail_closed runs no hooks, so not git-lfs's pre-push either: upload the LFS objects of `refs`
    with the host's own git-lfs first (what that hook does), or the push leaves pointers without their
    objects on the server. A failed upload stops the push."""
    if not FAIL_CLOSED or not refs or not _lfs_repo(root):
        return ""
    if not shutil.which("git-lfs"):
        raise GitError("this repository uses Git LFS but git-lfs is not installed on the host - the push would "
                       "leave the LFS objects behind (brew install git-lfs)")
    return _git(root, *(config or []), "lfs", "push", remote, *refs, timeout=900, env=env, guard=guard)


def head_branch(gitdir: str) -> str:
    """Branch of a TRUSTED git dir (Manager.repo_top's record) read from its HEAD - no git
    process, the GUI lists it on every state poll. Never follows a link and never blocks
    (O_NONBLOCK: a FIFO is refused, not waited on); a detached HEAD gives its short sha,
    anything unreadable gives ""."""
    try:
        fd = os.open(os.path.join(gitdir, "HEAD"), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return ""
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return ""
        head = os.read(fd, 512).decode("utf-8", "replace").strip()
    except OSError:
        return ""
    finally:
        os.close(fd)
    return head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else head[:8]


def head_is_plain(path: str) -> bool:
    """False when `path/.git` is a directory whose HEAD is not a regular file (a FIFO or a
    link planted by a sandbox would make every git call there wait for its timeout). A
    `.git` file (worktree, submodule) or no `.git` (a subdirectory project) is left to
    Manager.repo_top."""
    gd = os.path.join(path, ".git")
    try:
        if not stat.S_ISDIR(os.lstat(gd).st_mode):
            return True
        return stat.S_ISREG(os.lstat(os.path.join(gd, "HEAD")).st_mode)
    except FileNotFoundError:
        return True
    except OSError:
        return False


def log(path: str, n: int = 20) -> list[str]:
    root = toplevel(path)
    if not has_head(root):
        return []
    return _git(root, "log", "--oneline", "--no-decorate", "-n", str(max(1, min(n, 100)))).splitlines()


# ------------------------------------------------------------------ the session's (filtered) view
def pathspec_excludes(patterns: list[str]) -> list[str]:
    out = []
    for c in patterns:
        c = c.strip("/")
        if c:
            out += [":(exclude,glob)" + c, ":(exclude,glob)" + c + "/**"]
    return out


def filter_diff(text: str, hidden) -> str:
    """Drop every diff block whose paths the sandbox must not see - the fail-closed
    strict_filter (an unparseable header is withheld too). The sandbox's diffs; the GUI's
    views call strict_filter with `.git` only."""
    return strict_filter(text, hidden)


def session_status(path: str, hidden) -> dict:
    """What a session may know: `hidden(repo-relative path)` decides (policy candidates, the
    effective hole excludes, and anything outside the session's project dir)."""
    st = status(path, hidden, session=True)
    shown = [{k: f[k] for k in ("path", "x", "y") if k in f} for f in st["files"] if not f["sensitive"]]
    return {"branch": st["branch"], "upstream": st["upstream"], "ahead": st["ahead"], "behind": st["behind"], "files": shown,
            "withheld": len(st["files"]) - len(shown)}


def pinned_env(top: str) -> dict:
    """GIT_DIR / GIT_WORK_TREE of a trusted root: git run in a subdirectory then never
    discovers a .git a sandbox planted in between."""
    if _pins(top):
        return dict(_pins(top))
    return {"GIT_DIR": _git(top, "rev-parse", "--absolute-git-dir", session=True).strip(), "GIT_WORK_TREE": top}


def session_diff(path: str, hidden, patterns: list[str], file: str | None = None, top: str | None = None) -> str:
    """Runs in the PROJECT dir: `.` and the exclude pathspecs (hole patterns, relative to the
    project) apply there; output paths are repo-relative, as `hidden` expects. `top`: the
    trusted root (the repository is taken from it, not discovered from `path`)."""
    env = pinned_env(top) if top else None
    root = top or toplevel(path, session=True)
    if file:
        _check_rel(path, file)
        if hidden(os.path.relpath(os.path.realpath(os.path.join(path, file)), os.path.realpath(root))):
            raise GitError("%s is hidden from this sandbox" % file)
    spec = ([file] if file else ["."]) + pathspec_excludes(patterns)
    base = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--"]   # strict_filter parses a/X b/X only
    try:
        out = _git(path, "diff", "HEAD", *base, *spec, session=True, env=env)
    except GitError:
        out = _git(path, "diff", "--cached", *base, *spec, session=True, env=env)
    out = filter_diff(out, hidden)
    return out[:MAX_DIFF] + ("\n[diff truncated at 1 MiB]\n" if len(out) > MAX_DIFF else "")


def session_log(path: str, n: int = 20) -> list[str]:
    root = toplevel(path, session=True)
    return _git(root, "log", "--oneline", "--no-decorate", "-n", str(max(1, min(n, 100))),
                session=True).splitlines()


# ------------------------------------------------------------------ 9.7: the GUI's project-keyed views
# Everything below serves the human's GUI keyed by PROJECT (not by session), and still never
# returns the content of a file the project's session may not see: callers pass
# `hidden(repo-relative path)`, paths from the client are pathspec-literal, diffs run
# --no-renames (a rename pairs a hidden source with a visible target) and every patch goes
# through strict_filter(). A user's global config must not change the output format we parse.
VIEW = ["-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false", "-c", "diff.relative=false",
        "-c", "core.quotePath=false", "-c", "log.showSignature=false", "-c", "color.ui=never"]
PATCH = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-renames"]
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_HEX = re.compile(r"^[0-9a-f]{4,40}$")
_TREE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
MAX_EXCLUDES = 500


def literal(rel: str) -> str:
    return ":(literal)" + rel


def parse_u0(text: str) -> dict:
    """Changed-line marks from a `diff -U0` (new-file line numbers, IntelliJ-style gutter):
    a pure insertion is `added`, a pure deletion a `deleted` marker after that line (0 = top),
    a replaced run `changed` (its surplus new lines `added`, surplus old ones a `deleted`)."""
    added, changed, deleted = [], [], []
    for line in text.splitlines():
        m = _HUNK.match(line)
        if not m:
            continue
        b = 1 if m.group(2) is None else int(m.group(2))
        c = int(m.group(3))
        d = 1 if m.group(4) is None else int(m.group(4))
        if b == 0 and d > 0:
            added.append([c, c + d - 1])
        elif d == 0:
            deleted.append(c)
        else:
            k = min(b, d)
            changed.append([c, c + k - 1])
            if d > b:
                added.append([c + b, c + d - 1])
            elif b > d:
                deleted.append(c + d - 1)
    return {"added": added, "changed": changed, "deleted": deleted}


def file_marks(top: str, rel: str, nlines) -> dict:
    """Marks of one working-tree file vs HEAD; `nlines()` counts the lines of an untracked file."""
    st = _git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", literal(rel))
    if st.startswith("?? ") or (st[:1] == "A" and not has_head(top)):
        n = nlines()
        return {"added": [[1, n]] if n else [], "changed": [], "deleted": [], "untracked": True}
    try:
        out = _git(top, *VIEW, "diff", "HEAD", "-U0", *PATCH, "--", literal(rel))
    except GitError:
        out = ""
    return dict(parse_u0(out), untracked=False)


def has_head(top: str) -> bool:
    try:
        _git(top, "rev-parse", "--verify", "--quiet", "HEAD")
        return True
    except GitError:
        return False


def _unquote(s: str) -> tuple[str, str] | None:
    """One C-quoted git path at the start of `s` -> (path, rest), None when malformed."""
    if not s.startswith('"'):
        return None
    out, i = bytearray(), 1
    esc = {"n": 10, "t": 9, '"': 34, "\\": 92, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}
    while i < len(s):
        ch = s[i]
        if ch == '"':
            return out.decode("utf-8", "replace"), s[i + 1:]
        if ch == "\\" and i + 1 < len(s):
            nx = s[i + 1]
            if nx in esc:
                out.append(esc[nx])
                i += 2
                continue
            if re.match(r"[0-7]{3}", s[i + 1:i + 4]):
                out.append(int(s[i + 1:i + 4], 8))
                i += 4
                continue
            return None
        out += ch.encode()
        i += 1
    return None


def header_paths(line: str) -> list[str] | None:
    """The paths of a `diff --git a/X b/X` header (no renames: X twice), None when unparseable."""
    rest = line[len("diff --git "):].rstrip("\n")
    if rest.startswith('"'):
        a = _unquote(rest)
        if a is None:
            return None
        rest2 = a[1].lstrip(" ")
        b = _unquote(rest2) if rest2.startswith('"') else (rest2, "")
        if b is None or not a[0].startswith("a/") or not b[0].startswith("b/"):
            return None
        return [a[0][2:], b[0][2:]]
    n = len(rest) - 5
    if n <= 0 or n % 2 or not rest.startswith("a/"):
        return None
    k = n // 2
    if rest[2 + k:5 + k] != " b/" or rest[2:2 + k] != rest[5 + k:]:
        return None
    return [rest[2:2 + k]]


def combined_path(line: str) -> list[str] | None:
    """The path of a combined-diff header (`diff --cc X` / `diff --combined X`: a merge in
    progress or a merge commit), None when unparseable. X is the whole rest, maybe C-quoted."""
    rest = line.split(" ", 2)[2].rstrip("\n") if line.count(" ") >= 2 else ""
    if rest.startswith('"'):
        q = _unquote(rest)
        return [q[0]] if q and not q[1] and q[0] else None
    return [rest] if rest else None


# a block header behind colour codes (--color-words: whatever color.ui says) or, from `log --graph`, behind
# graph lines ("| diff --git ...", "  diff --git ..." under the root commit) - N4
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_HEADER = re.compile(r"^(diff --.*)", re.S)
_GRAPH_HEADER = re.compile(r"^[|*/\\_ ]*(diff --.*)", re.S)
_LINES = re.compile(r"[^\n]*\n|[^\n]+\Z")


def strict_filter(text: str, hidden, label: str = "a path hidden from Claude", graph: bool = False,
                  limit: int | None = None) -> str:
    """filter_diff that fails closed: a block whose header cannot be parsed exactly (odd
    quoting, an unknown diff format) is withheld like a hidden one. `label` says why a block
    with a parsed header is withheld (the GUI's views: "a .git path", L9). A header behind colour
    codes is a header too; `graph`: so is one behind graph lines (a context line that looks like
    a header there withholds its block - fail closed). `limit`: stop once the output is longer
    (a caller that truncates anyway - _bounded - need not filter a huge diff to the end)."""
    out, keep, size = [], True, 0
    rx = _GRAPH_HEADER if graph else _HEADER
    for found in _LINES.finditer(text):   # git ends a line at \n only (splitlines also breaks at \r, \x1c, U+2028 - N5)
        line = found.group()
        m = rx.match(_ANSI.sub("", line) if "\x1b" in line else line)
        if m:
            hdr = m.group(1)
            paths = (header_paths(hdr) if hdr.startswith("diff --git ")
                     else combined_path(hdr) if hdr.startswith(("diff --cc ", "diff --combined ")) else None)
            keep = paths is not None and not any(hidden(p) for p in paths)
            if not keep:
                out.append("diff --git [withheld: %s]\n" % (label if paths else "unparseable header"))
                size += len(out[-1])
        if keep:
            out.append(line)
            size += len(line)
        if limit is not None and size > limit:
            break
    return "".join(out)


_CHECK_HEADER = re.compile(r"^(.+):(\d+): (\S[^\n]*)\n?\Z")


def check_filter(text: str, hidden, label: str = "a path hidden from Claude") -> str:
    """N6: `--check` prints `<path>:<n>: trailing whitespace.` and then the offending line (`+...`) - outside any
    `diff --git` block, so strict_filter keeps it. The line after a hidden (or unparseable) path's entry is
    withheld; a `+` line that follows no entry at all as well (fail closed)."""
    out, keep = [], False
    for line in _LINES.findall(text):
        m = _CHECK_HEADER.match(line)
        if m:
            keep = not hidden(m.group(1))
            out.append(line)
        elif line.startswith("+"):
            out.append(line if keep else "+[withheld: %s]\n" % label)
        else:
            keep = False
            out.append(line)
    return "".join(out)


def _excludes(names: list[str], hidden) -> tuple[list[str], int]:
    """(pathspec after `--`, number withheld) for a patch that must leave hidden files out."""
    withheld = sorted({p for p in names if p and hidden(p)})
    if not withheld:
        return [], 0
    if len(withheld) > MAX_EXCLUDES:   # too long an argv: strict_filter alone drops them
        return [], len(withheld)
    return ["."] + [":(exclude,literal)" + p for p in withheld], len(withheld)


def _bounded(out: str) -> str:
    return out[:MAX_DIFF] + ("\n[diff truncated at 1 MiB]\n" if len(out) > MAX_DIFF else "")


def file_diff(top: str, rel: str, hidden, label: str = "a path hidden from Claude", *, symlink_text: bool = False) -> str:
    """Working tree vs HEAD of one file (untracked: vs /dev/null); blocks `hidden` names withheld.
    symlink_text: an untracked symlink diffs as its target text."""
    st = _git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", literal(rel))
    if st.startswith("?? "):
        try:   # --no-index would read a FIFO / device until the timeout
            mode = os.lstat(os.path.join(top, rel)).st_mode
        except OSError:
            mode = stat.S_IFREG
        if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
            return "%s is not a regular file - no diff\n" % rel
        if symlink_text and stat.S_ISLNK(mode):
            # --no-index treats a link to a directory as that directory, not its target text.
            import difflib
            import json
            a, b = (json.dumps(prefix + rel, ensure_ascii=False) for prefix in ("a/", "b/"))
            target = os.readlink(os.path.join(top, rel))
            hunks = difflib.unified_diff([], target.splitlines(keepends=True), "/dev/null", b)
            patch = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                            for line in hunks)
            out = "diff --git %s %s\nnew file mode 120000\n%s" % (a, b, patch)
        else:
            out = _git(top, *VIEW, "diff", "--no-index", *PATCH[:3], "--", "/dev/null", rel, ok=(0, 1))
    else:
        try:
            out = _git(top, *VIEW, "diff", "HEAD", *PATCH, "--", literal(rel))
        except GitError:
            out = _git(top, *VIEW, "diff", "--cached", *PATCH, "--", literal(rel))
    return _bounded(strict_filter(out, hidden, label, limit=MAX_DIFF))


LOG_FMT = "%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1f%D%x1e"


def commits(top: str, n: int = 50, rel: str | None = None, follow: bool = False) -> list[dict]:
    args = ["log", "--no-color", "-n", str(max(1, min(int(n), 200))), "--format=" + LOG_FMT]
    if rel:
        args += (["--follow"] if follow else []) + ["--", literal(rel)]
    try:
        out = _git(top, *VIEW, *args)
    except GitError:
        if not has_head(top):
            return []
        raise
    rows = []
    for rec in out.split("\x1e"):
        f = rec.strip("\n").split("\x1f")
        if len(f) < 6:
            continue
        row = {"hash": f[0], "short": f[1], "author": f[2], "date": f[3], "subject": f[4]}
        if f[5]:
            row["refs"] = f[5]
        rows.append(row)
    return rows


def parse_blame(text: str) -> list[dict]:
    """`git blame --porcelain` -> BlameLine rows (commit "" = not committed yet)."""
    info: dict[str, dict] = {}
    rows, cur, final = [], None, 0
    for line in text.split("\n"):
        if cur is None:
            m = re.match(r"^([0-9a-f]{40,64}) \d+ (\d+)(?: \d+)?$", line)
            if m:
                cur, final = m.group(1), int(m.group(2))
                info.setdefault(cur, {})
            continue
        if line.startswith("\t"):
            d = info[cur]
            zero = not cur.strip("0")
            rows.append({"line": final, "commit": "" if zero else cur[:8], "author": d.get("author", ""),
                         "time": int(d.get("author-time") or 0), "summary": d.get("summary", ""),
                         "text": line[1:]})
            cur = None
            continue
        k, _, v = line.partition(" ")
        if k in ("author", "author-time", "summary"):
            info[cur][k] = v
    return rows


def blame(top: str, rel: str) -> list[dict]:
    return parse_blame(_git(top, *VIEW, "blame", "--porcelain", "--no-textconv", "--", rel, timeout=60))


def is_tracked(top: str, rel: str) -> bool:
    return bool(_git(top, "ls-files", "-z", "--", literal(rel)).strip("\0"))


def graph(top: str, n: int = 80) -> list[str]:
    try:
        out = _git(top, *VIEW, "log", "--graph", "--oneline", "--decorate", "--all", "--no-color",
                   "-n", str(max(1, min(int(n), 300))))
    except GitError:
        if not has_head(top):
            return []
        raise
    return [l[:400] for l in out.splitlines()]


def resolve_commit(top: str, c: str) -> str:
    """A commit id (never a blob or tree: `git show <blob>` prints its content)."""
    if not _HEX.match(c or ""):
        raise GitError("commit must be 4-40 hex characters")
    try:
        return _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", c + "^{commit}").strip()
    except GitError:
        raise GitError("%s is not a commit of this repository" % c) from None


def show(top: str, commit: str, hidden, label: str = "a path hidden from Claude") -> str:
    full = resolve_commit(top, commit)
    common = ["--diff-merges=first-parent", "--no-renames"]
    names = _git(top, *VIEW, "show", *common, "--name-only", "-z", "--format=", full).split("\0")
    spec, n = _excludes([x.strip("\n") for x in names], hidden)
    out = _git(top, *VIEW, "show", "--stat", "-p", *PATCH, *common, "--format=fuller", full,
               *(["--", *spec] if spec else []))
    out = strict_filter(out, hidden, label, limit=MAX_DIFF)
    note = "[%d file(s) withheld: %s]\n" % (n, label) if n else ""
    return _bounded(note + out)


# ------------------------------------------------------------------ turn snapshots (9.7 #2)
def snap_env(top: str, objects: str | None) -> dict:
    """Snapshot objects go to `objects` (a directory of the session under $PIPER_HOME), with
    the repository's shared snapshot store (snapshot_store) and its own objects as alternates:
    a snapshot holds files hidden from the sandbox (their current content), and the sandbox
    reads the project's .git since git is open there (2026-10-01) - not one byte of them may
    land in .git/objects. None: the repository's objects (trees recorded before that)."""
    if not objects:
        return {}
    os.makedirs(objects, mode=0o700, exist_ok=True)
    cdir = _common_dir(top)
    # always named (an env built before the first pin still reads it); git reads an empty one as such
    shared = os.path.join(_store_for(cdir), "objects")
    _private_dirs(shared)
    return {"GIT_OBJECT_DIRECTORY": objects,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": _alternates([shared, os.path.join(cdir, "objects")])}


def _common_dir(top: str) -> str:
    return _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir", session=True).strip()


def _alternates(paths: list[str]) -> str:
    """GIT_ALTERNATE_OBJECT_DIRECTORIES: a path with the list separator (or starting with a quote) is C-quoted."""
    return os.pathsep.join('"%s"' % p.replace("\\", "\\\\").replace('"', '\\"')
                           if os.pathsep in p or p.startswith('"') else p for p in paths)


def _private_dirs(path: str) -> None:
    """snapshots/<store>/objects, each level 0700 (os.makedirs gives the mode to the last one only)."""
    root = snapshot_stores_dir()
    rel = os.path.relpath(path, root)
    for part in [root] + [os.path.join(root, *rel.split(os.sep)[:i + 1]) for i in range(len(rel.split(os.sep)))]:
        try:
            os.mkdir(part, 0o700)
        except FileExistsError:
            pass


def snapshot_stores_dir() -> str:
    """$PIPER_HOME/snapshots: no sandbox can read $PIPER_HOME (sessioncfg denies it)."""
    return os.path.join(common.PIPER_HOME, "snapshots")


def _store_for(cdir: str) -> str:
    key = hashlib.sha256(os.path.realpath(cdir).encode("utf-8", "surrogateescape")).hexdigest()[:24]
    return os.path.join(snapshot_stores_dir(), key + ".git")


def snapshot_store(top: str) -> str:
    """The host-only bare repository that keeps the pinned turn snapshots of every session of this
    repository (its worktrees included): a pinned tree is self-contained there - its objects, the
    repository's own included, never depend on the repository's gc - but each version is stored
    once for all sessions, not once per session (a 0.8 GB checkout was copied into every session)."""
    return _store_for(_common_dir(top))


class _StoreLock:
    """Pins of one store one at a time, also across processes (flock): a pin excludes what the store's
    refs already hold, so concurrent ones would each copy the same new objects."""

    def __init__(self, store: str):
        self.path = store + ".lock"

    def __enter__(self):
        import fcntl
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        os.close(self.fd)   # closing releases the flock


def _init_store(top: str, store: str) -> None:
    """Under _StoreLock: snap_env may already have made its (empty) objects directory."""
    if os.path.isfile(os.path.join(store, "HEAD")):
        return
    _private_dirs(os.path.join(store, "objects"))
    fmt = _git(top, "rev-parse", "--show-object-format", session=True).strip()
    # never the pinned dirs: `init` would take a set GIT_DIR for the repository it creates
    _git(top, "init", "-q", "--bare", "--template=", "--object-format=" + fmt, store, session=True, discover=True)


def is_tree(top: str, h: str, objects: str | None = None, *, env: dict | None = None) -> bool:
    if not _TREE.match(h or ""):
        return False
    try:
        return _git(top, "cat-file", "-t", h, env=snap_env(top, objects) if env is None else env).strip() == "tree"
    except GitError:
        return False


# (objects dir, path) -> (stat identity, oid): an unchanged file is not read again on the next turn.
# Only files whose mtime is a few seconds old are cached (a same-tick rewrite cannot hide behind it).
_BLOB_CACHE: dict = {}
_BLOB_CACHE_MAX = 200000
_BLOB_LOCK = threading.Lock()   # sessions snapshot in parallel (turn ends, live Review)


def _blob_ident(st, fmt: str) -> tuple:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode, fmt)


def _cached_blob(objects: str, path: str, ident: tuple, stored: str = "") -> str | None:
    key = (objects, path)
    with _BLOB_LOCK:
        hit = _BLOB_CACHE.get(key)
    if not hit or hit[0] != ident or hit[1] != stored and not os.path.exists(os.path.join(objects, hit[1][:2], hit[1][2:])):
        return None
    with _BLOB_LOCK:
        if _BLOB_CACHE.get(key) is hit:   # most recently used last: eviction drops the oldest
            _BLOB_CACHE[key] = _BLOB_CACHE.pop(key)
    return hit[1]


def _snapshot_blob(top: str, path: str, objects: str | None, fmt: str, dfd: int | None = None,
                   stored: str = "", *, capture=None) -> tuple[str, str]:
    """Stream exact regular-file bytes without following links. With no object store, only hash them.
    capture: in hash-only mode, retain exactly the bytes hashed in a private file for Git conversion.
    dfd: the already safely opened parent directory (the caller keeps and closes it). An
    unchanged file (the same inode, size and times as when it was read) is only lstat-ed.
    stored: the oid `git add` just recorded for it - that object exists (loose, packed or in the
    repository), so equal bytes are not written loose again (prune_packed would only drop them)."""
    parts = common._parts(path)
    own = dfd is None
    if own:
        dfd = common._open_dir(top, parts[:-1])
    try:
        try:
            st = os.stat(parts[-1], dir_fd=dfd, follow_symlinks=False)
        except OSError:
            st = None
        if objects and st is not None and stat.S_ISREG(st.st_mode):
            oid = _cached_blob(objects, path, _blob_ident(st, fmt), stored)
            if oid:
                return oid, "100755" if st.st_mode & 0o111 else "100644"
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0), dir_fd=dfd)
    finally:
        if own:
            os.close(dfd)
    tmp = ""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise GitError("snapshot path is not a regular file")
        ident = _blob_ident(st, fmt)
        mode = "100755" if st.st_mode & 0o111 else "100644"
        oid = _cached_blob(objects, path, ident, stored) if objects else None
        if oid:
            return oid, mode
        header = b"blob " + str(st.st_size).encode() + b"\0"

        def stream(out=None) -> str:
            """Hash (and with `out` compress) the file from its start; the bytes must match the fstat."""
            os.lseek(fd, 0, os.SEEK_SET)
            digest, compressor, total = hashlib.new(fmt, header), zlib.compressobj() if out else None, 0
            if out:
                out.write(compressor.compress(header))
            while True:
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                digest.update(chunk)
                if capture is not None:
                    capture.write(chunk)
                if out:
                    out.write(compressor.compress(chunk))
            if total != st.st_size or os.fstat(fd).st_mtime_ns != st.st_mtime_ns:
                raise GitError("file changed during snapshot; try again")
            if out:
                out.write(compressor.flush())
            return digest.hexdigest()

        # hash first: an object already stored (a daemon restart empties the cache, not the store) is
        # not compressed again; a new one is read twice and must hash the same both times
        oid = stream()
        if not objects:
            return oid, mode
        dest = os.path.join(objects, oid[:2], oid[2:])
        if oid != stored and not os.path.exists(dest):
            with tempfile.NamedTemporaryFile(dir=objects, prefix="snapshot-", delete=False) as out:
                tmp = out.name
                if stream(out) != oid:
                    raise GitError("file changed during snapshot; try again")
            os.makedirs(os.path.dirname(dest), mode=0o700, exist_ok=True)
            try:
                os.link(tmp, dest)
            except FileExistsError:
                pass
        if time.time_ns() - max(st.st_mtime_ns, st.st_ctime_ns) > 3_000_000_000:
            with _BLOB_LOCK:
                if len(_BLOB_CACHE) >= _BLOB_CACHE_MAX:   # drop the least recently used tenth, not every session's cache
                    for key in list(itertools.islice(_BLOB_CACHE, _BLOB_CACHE_MAX // 10 or 1)):
                        del _BLOB_CACHE[key]
                _BLOB_CACHE.pop((objects, path), None)
                _BLOB_CACHE[(objects, path)] = (ident, oid)
        return oid, mode
    finally:
        os.close(fd)
        if tmp:
            os.unlink(tmp)


def snapshot(top: str, index_path: str, objects: str | None = None, *, strict: bool = False, staged: bool = False,
             raw: bool = False, exclude: tuple[str, ...] = ()) -> str:
    """Tree id of the working tree NOW, without touching the user's index, HEAD or refs:
    a copy of the index (its stat cache keeps it fast), `add -A` into the copy, write-tree.
    New objects land in `objects` (snap_env), never in the repository's .git/objects.
    No global/system config, no fsmonitor, and `add` runs no hooks. A sandbox-written
    .gitattributes names drivers of the repository's own config - which the sandbox can
    write as well since git is open there (2026-10-01, see the module docstring): such a
    config refuses the snapshot instead (refuse_exec_config). `exclude`: top-relative paths `add` leaves as the
    index has them (literal pathspecs; an agent's nested worktree must not become a gitlink)."""
    refuse_exec_config(top)
    gitdir = _git(top, "rev-parse", "--absolute-git-dir", session=True).strip()
    src = os.path.join(gitdir, "index")
    try:
        os.unlink(index_path)
    except FileNotFoundError:
        pass
    if os.path.isfile(src) and not os.path.islink(src):
        with open(src, "rb") as f, open(index_path, "wb") as g:
            g.write(f.read())
            stamp = os.fstat(f.fileno())
        if strict:
            # Git's racy-index check needs the original timestamp; copying to "now"
            # otherwise hides equal-size edits on filesystems with second precision.
            os.utime(index_path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    env = dict(snap_env(top, objects), GIT_INDEX_FILE=index_path)
    # --ignore-errors: one unreadable file must not lose the whole snapshot (rc 1 then)
    if not staged:
        _git(top, "-c", "core.hooksPath=/dev/null", "add", "-A", "--ignore-errors", "--", ".",
             *(":(exclude,literal)" + e for e in exclude), session=True, env=env,
             timeout=120, ok=(0, 1))
    if raw and objects and not staged:
        # Rewind restores disk bytes, including CRLF, binary data and executable bits.
        # Git add's clean/eol conversion is appropriate for commits, not a file backup.
        fmt = _git(top, "rev-parse", "--show-object-format", session=True).strip()
        updates = []
        # ls-files is path-ordered: one safely walked directory fd serves all its files in a row
        # (walking every path component per file made a large repository take minutes)
        walk = _DirWalk(top)
        try:
            for rec in _git(top, "ls-files", "--stage", "-z", env=env, session=True).split("\0"):
                if not rec:
                    continue
                meta, path = rec.split("\t", 1)
                mode, oid, stage = meta.split()
                if stage != "0" or mode not in ("100644", "100755", "120000"):
                    continue
                parts = common._parts(path)
                entry = _raw_entry(top, path, parts, mode, objects, fmt, walk.open(parts[:-1]), oid)
                if entry != (mode + " " + oid + "\t" + path).encode("utf-8", "surrogateescape") + b"\0":
                    updates.append(entry)   # only what differs from `add`'s entry (CRLF, a clean filter, mode)
        finally:
            walk.close()
        if updates:
            _git(top, "update-index", "-z", "--index-info", env=env, session=True, input=b"".join(updates))
    return _git(top, "write-tree", session=True, env=env).strip()


class _DirWalk:
    """Directory fds along the current path, each component opened without following links
    (common._open_dir) from its parent's fd: path-ordered files reopen only what changed."""

    def __init__(self, top: str):
        self.top, self.names, self.fds = top, [], []

    def open(self, parts: list[str]) -> int:
        keep = 0
        while keep < min(len(parts), len(self.names)) and parts[keep] == self.names[keep]:
            keep += 1
        while len(self.names) > keep:
            self.names.pop()
            os.close(self.fds.pop())
        if not self.fds:
            self.fds.append(common._open_dir(self.top, []))
        for name in parts[keep:]:
            fd = common._open_dir_at(self.fds[-1], name)
            self.names.append(name)
            self.fds.append(fd)
        return self.fds[-1]

    def close(self) -> None:
        while self.fds:
            os.close(self.fds.pop())
        self.names = []


def _raw_entry(top: str, path: str, parts: list[str], mode: str, objects: str, fmt: str, dfd: int,
               stored: str = "") -> bytes:
    """One --index-info line with the exact disk bytes of `path` (its parent directory is `dfd`)."""
    if mode == "120000":
        target = os.readlink(parts[-1], dir_fd=dfd).encode("utf-8", "surrogateescape")
        obj = b"blob " + str(len(target)).encode() + b"\0" + target
        oid = hashlib.new(fmt, obj).hexdigest()
        os.makedirs(os.path.join(objects, oid[:2]), mode=0o700, exist_ok=True)
        try:
            common.safe_write(objects, oid[:2] + "/" + oid[2:], zlib.compress(obj), mode=0o600, create=True)
        except FileExistsError:
            pass
    else:
        try:
            oid, mode = _snapshot_blob(top, path, objects, fmt, dfd, stored)
        except GitError:   # a file still being written: once more before the turn is lost
            oid, mode = _snapshot_blob(top, path, objects, fmt, dfd, stored)
    return (mode + " " + oid + "\t" + path).encode("utf-8", "surrogateescape") + b"\0"


def pin_snapshot(top: str, objects: str, gitdir: str, ref: str, tree: str) -> None:
    """Pin one turn or Undo backup in the private repository."""
    pin_snapshots(top, objects, gitdir, {ref: tree})


def pin_snapshots(top: str, objects: str, gitdir: str, pins: dict[str, str]) -> None:
    """Pin self-contained trees in the repository's shared snapshot store, never expose hidden blobs in .git.

    Copy their reachable objects (the repository's own included) before updating the refs; what any
    pinned tree of any session already holds there is not copied again. `gitdir`: the session's own
    repository of older versions - a tree pinned there stays where it is. Legacy turns migrate as one batch.
    """
    if not pins:
        return
    if any(not re.fullmatch(r"refs/piper/turns/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", ref)
           or not isinstance(tree, str) or not _TREE.fullmatch(tree) for ref, tree in pins.items()):
        raise GitError("invalid snapshot reference")
    cdir = _common_dir(top)
    store = _store_for(cdir)
    _private_dirs(store)
    legacy = _refs(top, gitdir, objects) if os.path.isfile(os.path.join(gitdir, "HEAD")) else {}
    with _StoreLock(store):
        _init_store(top, store)
        shared = _refs(top, store)
        pins = {ref: tree for ref, tree in pins.items() if shared.get(ref) != tree and legacy.get(ref) != tree}
        if not pins:
            return
        env = {"GIT_DIR": store, "GIT_OBJECT_DIRECTORY": os.path.join(store, "objects"),
               "GIT_ALTERNATE_OBJECT_DIRECTORIES": _alternates([objects, os.path.join(cdir, "objects")])}
        revs = ("".join(tree + "\n" for tree in set(pins.values()))
                + "".join("^" + oid + "\n" for oid in set(shared.values()))).encode()
        _git(top, "pack-objects", "--revs", "--non-empty", os.path.join(store, "objects", "pack", "pack"), env=env,
             session=True, input=revs, timeout=600)
        updates = "".join("update %s %s\n" % (ref, tree) for ref, tree in pins.items()).encode()
        _git(top, "update-ref", "--stdin", env={"GIT_DIR": store}, session=True, input=updates)
    _prune_packed(top, objects, gitdir, store)


def _refs(top: str, gitdir: str, objects: str | None = None) -> dict[str, str]:
    env = {"GIT_DIR": gitdir}
    if objects:   # a session's own repository of older versions: its objects are the session store
        env.update(GIT_OBJECT_DIRECTORY=objects, GIT_ALTERNATE_OBJECT_DIRECTORIES="")
    rows = _git(top, "for-each-ref", "--format=%(refname) %(objectname)", "refs/piper/turns/", env=env, session=True)
    return dict(row.split(" ", 1) for row in rows.splitlines())


def prune_packed(top: str, objects: str, gitdir: str) -> None:
    """Drop the loose copies of objects the pinned snapshots already hold packed (the shared store's
    packs, or an older version's packs in the session store): every snapshot left its new blobs loose,
    so a long session kept each pinned version twice. The repository's packs never count: an
    object stays readable exactly as before."""
    _prune_packed(top, objects, gitdir, snapshot_store(top))


def _prune_packed(top: str, objects: str, gitdir: str, store: str) -> None:
    has_store = os.path.isfile(os.path.join(store, "HEAD"))
    own = os.path.isfile(os.path.join(gitdir, "HEAD")) and os.path.isdir(os.path.join(objects, "pack"))
    if not os.path.isdir(objects) or not (has_store or own):
        return
    _git(top, "prune-packed", "-q", env={"GIT_DIR": store if has_store else gitdir, "GIT_OBJECT_DIRECTORY": objects,
                                         "GIT_ALTERNATE_OBJECT_DIRECTORIES":
                                             _alternates([os.path.join(store, "objects")]) if has_store else ""},
         session=True, timeout=120)


def snapshot_refs(top: str, objects: str, gitdir: str) -> dict[str, str]:
    """All pinned snapshot refs of this repository (every session's, in its shared store) and those of
    the session's own repository of older versions, read together."""
    out = _refs(top, gitdir, objects) if os.path.isfile(os.path.join(gitdir, "HEAD")) else {}
    store = snapshot_store(top)
    if os.path.isfile(os.path.join(store, "HEAD")):
        out.update(_refs(top, store))
    return out


SNAPSHOT_PRUNE = "1.day.ago"   # unreferenced objects stay this long: a snapshot taken just now may name them
_GC_LOCK = threading.Lock()
_GC_RUN = threading.Lock()
_GC_PENDING: set = set()


def drop_snapshot_refs(session_id: str) -> None:
    """Unpin every snapshot of a session in all shared stores (its worktree may already be gone) and
    let gc reclaim what no other session's snapshot holds, in the background."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id or ""):
        raise ValueError("invalid session id")
    root = snapshot_stores_dir()
    try:
        stores = [os.path.join(root, n) for n in os.listdir(root) if n.endswith(".git")]
    except FileNotFoundError:
        return
    for store in stores:
        if not os.path.isfile(os.path.join(store, "HEAD")):
            continue
        # no _StoreLock: Remove must not wait for a running gc (a ref deleted meanwhile only keeps its
        # objects until the next one), and deleting refs cannot race a pin of another session
        rows = _git(store, "for-each-ref", "--format=%(refname)", "refs/piper/turns/" + session_id + "/",
                    env={"GIT_DIR": store}, session=True).split()
        if not rows:
            continue
        _git(store, "update-ref", "--stdin", env={"GIT_DIR": store}, session=True,
             input="".join("delete %s\n" % ref for ref in rows).encode())
        _schedule_gc(store)


def collect_snapshot_stores() -> None:
    """Daemon start: a gc for every store still holding objects an earlier gc left loose (unreferenced,
    waiting out SNAPSHOT_PRUNE) - without it they stayed until the repository's next Remove."""
    root = snapshot_stores_dir()
    try:
        stores = [os.path.join(root, n) for n in os.listdir(root) if n.endswith(".git")]
    except FileNotFoundError:
        return
    for store in stores:
        try:
            loose = any(re.fullmatch(r"[0-9a-f]{2}", n) for n in os.listdir(os.path.join(store, "objects")))
        except OSError:
            continue
        if loose and os.path.isfile(os.path.join(store, "HEAD")):
            _schedule_gc(store)


def _schedule_gc(store: str) -> None:
    with _GC_LOCK:
        if store in _GC_PENDING:
            return
        _GC_PENDING.add(store)
    threading.Thread(target=gc_snapshot_store, args=(store,), name="piper-snapshot-gc", daemon=True).start()


def gc_snapshot_store(store: str) -> None:
    """Repack a shared store without the objects no pinned snapshot names any more (after SNAPSHOT_PRUNE)."""
    # No _StoreLock: a pin must never wait for a repack. A pin's pack still unreferenced when gc starts
    # keeps its objects (loose, fresh - SNAPSHOT_PRUNE) until the ref names them.
    with _GC_RUN:   # one gc at a time (git refuses a second on the same store)
        with _GC_LOCK:
            _GC_PENDING.discard(store)   # refs dropped from now on schedule the next gc
        try:
            # --no-cruft: unreferenced objects wait loose, where a new snapshot that names one freshens it;
            # a cruft pack would also count as "packed" for prune_packed and drop the session's own copy
            _git(store, "gc", "--quiet", "--no-cruft", "--prune=" + SNAPSHOT_PRUNE, env={"GIT_DIR": store},
                 session=True, timeout=1800)
        except (OSError, GitError) as e:
            print("piperd: snapshot store gc failed (%s)" % common.brief_error(e), flush=True)


def available_trees(top: str, trees: list[str], objects: str) -> set[str]:
    """Check immutable snapshot objects in one process, including missing/corrupt legacy snapshots."""
    valid = list(dict.fromkeys(t for t in trees if isinstance(t, str) and _TREE.fullmatch(t)))
    if not valid:
        return set()
    rows = _git(top, "cat-file", "--batch-check=%(objectname) %(objecttype)",
                input=("\n".join(valid) + "\n").encode(), env=snap_env(top, objects), session=True)
    return {parts[0] for row in rows.splitlines() if len(parts := row.split()) == 2 and parts[1] == "tree"}


def tree_files(top: str, a: str, b: str, sensitive, objects: str | None = None, *, env: dict | None = None) -> list[dict]:
    out = _TREE_MEMO.get(("name-status", top, objects, a, b), (a, b), lambda: _git(
        top, "diff-tree", "-r", "-M", "--name-status", "-z", "--no-commit-id", a, b,
        env=snap_env(top, objects) if env is None else env))
    parts, rows, i = out.split("\0"), [], 0
    while i < len(parts):
        st = parts[i]
        i += 1
        if not st:
            continue
        row = {"status": st[0]}
        if st[0] in "RC" and i + 1 < len(parts):
            row["orig"], row["path"] = parts[i], parts[i + 1]
            i += 2
        elif i < len(parts):
            row["path"] = parts[i]
            i += 1
        else:
            break
        row["sensitive"] = bool(sensitive(row["path"]) or ("orig" in row and sensitive(row["orig"])))
        rows.append(row)
    return rows


def tree_diff(top: str, a: str, b: str, hidden, rel: str | None = None, objects: str | None = None,
              label: str = "a path hidden from Claude") -> str:
    if rel and hidden(rel):
        raise GitError("%s is withheld: %s" % (rel, label))
    # `hidden` is part of the key: a predicate built per call is never served another call's text
    return _DIFF_MEMO.get(("diff", top, objects, a, b, rel, label, hidden), (a, b),
                          lambda: _tree_diff(top, a, b, hidden, rel, objects, label))


def _tree_diff(top: str, a: str, b: str, hidden, rel: str | None, objects: str | None, label: str) -> str:
    env = snap_env(top, objects)
    names = _git(top, "diff-tree", "-r", "--no-renames", "--name-only", "-z", a, b,
                 *(["--", literal(rel)] if rel else []), env=env).split("\0")
    spec, n = _excludes(names, hidden)   # a directory `rel` may contain hidden files
    if rel:
        spec = [literal(rel)] + spec[1:]
    out, more = _git_head(top, *VIEW, "diff", *PATCH, a, b, *(["--", *spec] if spec else []), env=env,
                          limit=2 * MAX_DIFF)
    note = "[%d file(s) withheld: %s]\n" % (n, label) if n else ""
    text = _bounded(note + strict_filter(out, hidden, label, limit=MAX_DIFF))
    return text if not more or text.endswith("[diff truncated at 1 MiB]\n") else text + "\n[diff truncated at 1 MiB]\n"


# ------------------------------------------------------------------ guard of a sandbox-written .git
# git is open in the sandbox (2026-10-01): what it writes into .git that host git would RUN -
# a config key naming a program (fsmonitor, filter/diff drivers, sshCommand, pager, `!` alias,
# include ...), a hook, a planted commondir - is checked against a baseline (Manager._git_guard)
# and reverted. Config keys that run nothing (branches, remotes, user, gc ...) are free.
GUARD_SAFE_RX = re.compile(
    r"^(core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks|"
    r"autocrlf|eol|safecrlf|checkstat|trustctime|abbrev|compression|loosecompression|bigfilethreshold|"
    r"sparsecheckout|sparsecheckoutcone|splitindex|untrackedcache|commitgraph|multipackindex|preloadindex|"
    r"quotepath|longpaths|whitespace|warnambiguousrefs|excludesfile|attributesfile|commentchar|commentstring)"
    r"|remote\.[^\n]+\.(url|pushurl|fetch|push|tagopt|prune|prunetags|mirror|skipdefaultupdate|skipfetchall|"
    r"promisor|partialclonefilter)"
    r"|branch\.[^\n]+\.(remote|pushremote|merge|rebase|description|mergeoptions)"
    r"|user\.(name|email)|extensions\.[a-z]+|gc\.[a-z.]+|maintenance\.(auto|strategy)|index\.[a-z]+|feature\.[a-z]+"
    r"|pull\.(rebase|ff)|push\.(default|autosetupremote|followtags)|fetch\.(prune|prunetags|writecommitgraph)"
    r"|merge\.(ff|conflictstyle|log|renamelimit)|rebase\.(autosquash|autostash|updaterefs|stat)"
    r"|init\.defaultbranch|lfs\.(url|repositoryformatversion)|status\.[a-z]+|log\.[a-z]+|advice\.[a-z]+"
    r"|color\.[a-z.]+|i18n\.[a-z]+|commit\.(verbose|cleanup)"
    r"|submodule\.[^\n]+\.(url|active|branch|shallow|ignore|fetchrecursesubmodules))$")
# without a baseline (a writer already ran when piperd first looked): these at least are never kept
GUARD_DANGER_RX = re.compile(
    r"^(core\.(fsmonitor|hookspath|sshcommand|pager|editor|askpass|gitproxy)|sequence\.editor|include\.|includeif\."
    r"|filter\.|diff\.[^\n]+\.(command|textconv)|merge\.[^\n]+\.driver|alias\.|credential\.|gpg\."
    r"|uploadpack\.|receivepack\.|remote\.[^\n]+\.(uploadpack|receivepack|vcs)|pager\.|interactive\.difffilter"
    r"|tar\.[^\n]+\.command|web\.browser|man\.|difftool\.|mergetool\.|submodule\.[^\n]+\.update|core\.worktree)")
GUARD_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}


def _config_files(common: str, gitdir: str) -> list[str]:
    return [os.path.join(common, "config"), os.path.join(common, "config.worktree")] + \
        ([os.path.join(gitdir, "config.worktree")] if gitdir != common else [])


def _config_entries(path: str) -> list[list[str]]:
    """[[key, value], ...] of ONE config file - --file reads no include, runs nothing."""
    if not os.path.isfile(path) or os.path.islink(path):
        return [["(file)", "a symlink or not a file"]] if os.path.lexists(path) else []
    try:
        out = _git("/", "config", "--file", path, "--no-includes", "--list", "-z", env=GUARD_ENV)
    except GitError as e:
        return [["(unparsable)", str(e)[:200]]]
    return [list(e.split("\n", 1)) if "\n" in e else [e, ""] for e in out.split("\0") if e]


def _hooks(common: str) -> dict:
    d = os.path.join(common, "hooks")
    out: dict = {}
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for n in names:
        if n.endswith(".sample"):
            continue   # git never runs those
        p = os.path.join(d, n)
        if os.path.islink(p):
            out[n] = "link:" + os.readlink(p)
            continue
        try:
            fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        except OSError:
            out[n] = "unreadable"
            continue
        try:
            st = os.fstat(fd)
            out[n] = "sha256:" + hashlib.sha256(os.read(fd, 1 << 22)).hexdigest() if stat.S_ISREG(st.st_mode) \
                else "type:%o" % stat.S_IFMT(st.st_mode)
        finally:
            os.close(fd)
    return out


def guard_state(common: str, gitdir: str) -> dict:
    return {"config": {f: _config_entries(f) for f in _config_files(common, gitdir)},
            "hooks": _hooks(common), "commondir": os.path.lexists(os.path.join(common, "commondir"))}


def guard_signature(common: str, gitdir: str) -> tuple:
    """Cheap change detection (stat only) for the watcher and the hot paths."""
    def st(p):
        try:
            s = os.lstat(p)
            return s.st_mtime_ns, s.st_size, s.st_ino
        except OSError:
            return None
    hooks = os.path.join(common, "hooks")
    try:
        names = tuple(sorted((n, st(os.path.join(hooks, n))) for n in os.listdir(hooks)))
    except OSError:
        names = ()
    return tuple(st(f) for f in _config_files(common, gitdir)) + (st(hooks), names,
                                                                  st(os.path.join(common, "commondir")))


def guard_trusted(state: dict) -> dict:
    """A baseline taken while a sandbox may already have written: no program-naming key kept."""
    return dict(state, config={f: [e for e in es if not GUARD_DANGER_RX.match(e[0])]
                               for f, es in state["config"].items()})


def guard_violations(state: dict, base: dict) -> list[dict]:
    out = []
    for f, es in state["config"].items():
        known = base.get("config", {}).get(f) or []
        for k, v in es:
            if not GUARD_SAFE_RX.match(k) and [k, v] not in known:
                out.append({"kind": "config", "file": f, "key": k, "value": v})
    for n, h in state["hooks"].items():
        if base.get("hooks", {}).get(n) != h:
            out.append({"kind": "hook", "name": n})
    if state["commondir"] and not base.get("commondir"):
        out.append({"kind": "commondir"})
    return out


def guard_revert(common: str, violations: list[dict], quarantine: str) -> list[str]:
    """Undo `violations`: config entries unset (the file kept in `quarantine` first), hooks and
    a planted commondir moved there. Returns what could NOT be undone."""
    failed = []
    os.makedirs(quarantine, mode=0o700, exist_ok=True)
    saved = set()
    for v in violations:
        try:
            if v["kind"] == "config":
                f = v["file"]
                if f not in saved and os.path.isfile(f):
                    shutil.copy2(f, os.path.join(quarantine, os.path.basename(f)))
                    saved.add(f)
                if v["key"].startswith("("):   # a symlink / unparsable file: away with it
                    os.replace(f, os.path.join(quarantine, os.path.basename(f) + ".bad"))
                    continue
                _git("/", "config", "--file", f, "--fixed-value", "--unset-all", v["key"], v["value"],
                     env=GUARD_ENV, ok=(0, 5))
            elif v["kind"] == "hook":
                src = os.path.join(common, "hooks", v["name"])
                if os.path.lexists(src):
                    os.replace(src, os.path.join(quarantine, "hook-" + v["name"]))
            elif v["kind"] == "commondir":
                os.replace(os.path.join(common, "commondir"), os.path.join(quarantine, "commondir"))
        except (OSError, GitError) as e:
            failed.append("%s %s: %s" % (v["kind"], v.get("key") or v.get("name") or "", e))
    return failed


# ------------------------------------------------------------------ merge requests (9.7 #7)
def current_branch(top: str) -> str:
    return _git(top, "rev-parse", "--abbrev-ref", "HEAD").strip()


def upstream(top: str) -> str:
    try:
        return _git(top, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").strip()
    except GitError:
        return ""


def ref_exists(top: str, ref: str) -> bool:
    try:
        _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}")
        return True
    except GitError:
        return False


def check_branch(top: str, name: str) -> str:
    if not name or name.startswith("-") or len(name) > 250 or not re.match(r"^[A-Za-z0-9._/-]+$", name):
        raise GitError("invalid branch name %r" % name)
    _git(top, "check-ref-format", "--branch", name)
    return name


def subjects(top: str, base: str, n: int = 100) -> list[str]:
    """Subjects of base..HEAD, oldest first."""
    out = _git(top, *VIEW, "log", "--no-color", "--reverse", "--format=%s", "-n", str(n),
               "--end-of-options", "%s..HEAD" % base)
    return [l for l in out.splitlines() if l.strip()]


# ------------------------------------------------------------------ branches, worktrees, log (9.25)
# The GUI's own git (the human, K12): no hook ever runs - a post-checkout hook in a sandbox-written
# .git would run on the host - and nothing is forced: git's refusal (a switch that would lose changes,
# an unmerged branch) stands unless the GUI confirmed a named force.
NOHOOKS = ["-c", "core.hooksPath=/dev/null"]
REF_NAME_RX = re.compile(r"^[A-Za-z0-9._/-]{1,250}$")
GRAPH_FMT = "%x1f%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1f%D%x1f%P"
COMMIT_FILES_MAX = 2000
BLOB_MAX = 2 << 20


def check_ref(top: str, ref: str) -> str:
    """A branch / remote-branch / tag name the log may start from (never an option, never a range)."""
    if not REF_NAME_RX.match(ref or "") or ref.startswith("-") or ".." in ref or not ref_exists(top, ref):
        raise GitError("unknown branch %r" % ref)
    return ref


def _track(s: str) -> tuple[int, int, bool]:
    ahead = re.search(r"ahead (\d+)", s)
    behind = re.search(r"behind (\d+)", s)
    return int(ahead.group(1)) if ahead else 0, int(behind.group(1)) if behind else 0, s.strip() == "gone"


def worktrees(top: str) -> list[dict]:
    """`git worktree list --porcelain`: [{path, head, branch ("" detached), main, locked, prunable}]."""
    out, cur = [], None
    for line in _git(top, "worktree", "list", "--porcelain").splitlines() + [""]:
        if not line:
            if cur:
                out.append(cur)
            cur = None
            continue
        k, _, v = line.partition(" ")
        if k == "worktree":
            cur = {"path": os.path.realpath(v), "head": "", "branch": "", "main": not out and cur is None,
                   "locked": False, "prunable": False}
        elif cur is None:
            continue
        elif k == "HEAD":
            cur["head"] = v[:12]
        elif k == "branch":
            cur["branch"] = v[len("refs/heads/"):] if v.startswith("refs/heads/") else v
        elif k in ("locked", "prunable"):
            cur[k] = True
        elif k == "bare":
            cur["bare"] = True
    return out


def branches(top: str) -> dict:
    """{current, detached, local: [{name, upstream, ahead, behind, gone, head, subject, date, worktree}],
    remote: [{name, head, subject, date}], worktrees}."""
    fmt = "%(refname)%1f%(upstream:short)%1f%(upstream:track,nobracket)%1f%(objectname:short)%1f%(subject)%1f" \
          "%(committerdate:iso-strict)%1f%(worktreepath)%1f%(symref)"
    try:
        current = _git(top, "symbolic-ref", "--quiet", "--short", "HEAD").strip()
    except GitError:
        current = ""
    local, remote = [], []
    for line in _git(top, "for-each-ref", "--format=" + fmt, "refs/heads", "refs/remotes").splitlines():
        f = line.split("\x1f")
        if len(f) < 8 or f[7]:   # a symbolic ref (origin/HEAD) is no branch of its own
            continue
        ref = f[0]
        if ref.startswith("refs/heads/"):
            ahead, behind, gone = _track(f[2])
            local.append({"name": ref[11:], "upstream": f[1], "ahead": ahead, "behind": behind, "gone": gone,
                          "head": f[3], "subject": f[4], "date": f[5],
                          "worktree": os.path.realpath(f[6]) if f[6] else ""})
        elif ref.startswith("refs/remotes/"):
            remote.append({"name": ref[13:], "head": f[3], "subject": f[4], "date": f[5]})
    return {"current": current, "detached": not current and has_head(top), "local": local, "remote": remote,
            "worktrees": worktrees(top)}


def _has_changes(top: str) -> bool:
    return bool(_git(top, "status", "--porcelain=v1", "-z", "--untracked-files=normal").strip("\0"))


def switch(top: str, name: str) -> dict:
    """Switch the work tree to a local branch, or create the tracking branch of a remote one
    (`origin/x` -> local `x`). git refuses what would lose changes; nothing is forced."""
    refuse_exec_config(top)
    locals_ = {b["name"] for b in branches(top)["local"]}
    if name in locals_:
        _git(top, *NOHOOKS, "switch", "--no-guess", "--end-of-options", check_branch(top, name), timeout=120)
    else:
        check_ref(top, name)
        if not ref_exists(top, "refs/remotes/" + name):
            raise GitError("no branch %r" % name)
        local = name.split("/", 1)[1] if "/" in name else name
        if local in locals_:
            raise GitError("a local branch %r exists - switch to it" % local)
        _git(top, *NOHOOKS, "switch", "--track", "-c", check_branch(top, local), "--end-of-options", name, timeout=120)
    return {"branch": current_branch(top)}


def create_branch(top: str, name: str, start: str = "", checkout: bool = False) -> dict:
    refuse_exec_config(top)
    check_branch(top, name)
    if ref_exists(top, "refs/heads/" + name):
        raise GitError("branch %r already exists" % name)
    base = check_ref(top, start) if start else "HEAD"
    if checkout:
        _git(top, *NOHOOKS, "switch", "--no-track", "-c", name, "--end-of-options", base, timeout=120)
    else:
        _git(top, "branch", "--no-track", "--end-of-options", name, base)
    return {"branch": name, "current": current_branch(top)}


def unmerged(top: str, name: str, n: int = 20) -> list[str]:
    """Subjects of the branch's commits on neither HEAD nor its upstream - what `branch -D` would drop."""
    up = ""
    try:
        up = _git(top, "rev-parse", "--abbrev-ref", "--end-of-options", name + "@{upstream}").strip()
    except GitError:
        pass
    out = _git(top, *VIEW, "log", "--no-color", "--format=%h %s", "-n", str(n), "refs/heads/" + name,
               "--not", "HEAD", *([up] if up else []), "--")
    return [l for l in out.splitlines() if l.strip()]


def delete_branch(top: str, name: str, force: bool = False) -> dict:
    """`git branch -d` (merged only); `force` = -D, which the GUI asks for after naming the commits it drops.
    Never the current branch or one checked out in another worktree (git refuses those as well)."""
    check_branch(top, name)
    info = branches(top)
    b = next((x for x in info["local"] if x["name"] == name), None)
    if b is None:
        raise GitError("no local branch %r" % name)
    if name == info["current"] or b["worktree"]:
        raise GitError("%r is checked out%s - switch it away first" % (
            name, "" if name == info["current"] else " in worktree " + b["worktree"]))
    lost = unmerged(top, name)
    if lost and not force:
        return {"deleted": False, "unmerged": lost}
    _git(top, "branch", "-D" if force else "-d", "--end-of-options", name)
    return {"deleted": True, "unmerged": lost}


def fetch(top: str) -> dict:
    refuse_exec_config(top)
    out = _git(top, *NOHOOKS, "fetch", "--all", "--prune", "--no-recurse-submodules", timeout=180)
    return {"output": out[-2000:]}


def pull(top: str, mode: str = "ff-only", *, push_target: bool = False) -> dict:
    """Synchronize the human's checkout; merges require an explicit choice, conflicts stay for resolution."""
    if mode not in ("ff-only", "merge"):
        raise GitError("pull mode must be ff-only or merge")
    refuse_exec_config(top)
    target = []
    ref = upstream(top)
    if push_target:
        plan = push_plan(top)
        if not plan["remote"] or plan["new"]:
            raise GitError("the push target does not exist yet; refresh the push preview")
        target = [plan["remote"], plan["target"]]
        ref = plan["ref"]
    if not ref:
        raise GitError("No upstream is configured. Ask the agent to set the tracking branch with "
                       "git branch --set-upstream-to=<remote>/<branch>, then retry Pull.")
    before = repo_state(top)
    if before:
        raise GitError("A %s is already in progress. Ask the agent to finish it, then retry Pull." % before)
    # Fetch separately: transport failures must never be mistaken for branch divergence.
    fetched = _git(top, *NOHOOKS, "fetch", "--no-recurse-submodules", "--", *target, timeout=180)
    if push_target:
        ref = "FETCH_HEAD"
    try:
        out = fetched + _git(top, *NOHOOKS, "merge", "--ff-only" if mode == "ff-only" else "--ff",
                             "--no-edit", "--no-autostash", "--", ref, timeout=180)
    except GitError:
        conflicts = _git(top, "diff", "--name-only", "--diff-filter=U", "-z").split("\0")
        conflicts = [p for p in conflicts if p]
        state = repo_state(top)
        if mode == "merge" and state == "merge" and conflicts:
            return {"output": "Merge has conflicts. Ask the agent to resolve the listed files and finish the merge.",
                    "branch": current_branch(top), "state": state, "conflicts": conflicts}
        # The fetch succeeded: distinguish divergence from other merge failures.
        if mode == "ff-only" and not state and not conflicts:
            counts = _git(top, "rev-list", "--left-right", "--count", "HEAD..." + ref).split()
            if len(counts) == 2 and all(int(n) > 0 for n in counts):
                return {"output": "Local and remote branches have diverged. Pull with merge keeps both histories.",
                        "branch": current_branch(top), "needs_merge": True,
                        "ahead": int(counts[0]), "behind": int(counts[1])}
        raise
    return {"output": out[-2000:], "branch": current_branch(top)}


def worktree_add(top: str, path: str, branch: str, new: bool = False, start: str = "") -> dict:
    """A linked worktree at path: a new branch (from start or HEAD), or an existing local branch
    not checked out elsewhere (git refuses that one itself)."""
    refuse_exec_config(top)
    check_branch(top, branch)
    if os.path.lexists(path):
        raise GitError("%s already exists" % path)
    if new:
        if ref_exists(top, "refs/heads/" + branch):
            raise GitError("branch %r already exists" % branch)
        base = check_ref(top, start) if start else "HEAD"
        _git(top, *NOHOOKS, "worktree", "add", "--no-track", "-b", branch, "--", path, base, timeout=180)
    else:
        if not ref_exists(top, "refs/heads/" + branch):
            raise GitError("no local branch %r" % branch)
        _git(top, *NOHOOKS, "worktree", "add", "--", path, branch, timeout=180)
    return {"path": os.path.realpath(path), "branch": branch}


def ignored_files(top: str) -> list[str]:
    """What git ignores in the checkout; a folder ignored as a whole is one entry, `name/`. Single files come first:
    a local settings file must not hide behind the build output."""
    out = _git(top, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=normal", "--ignored=traditional")
    return sorted((e[3:] for e in out.split("\0") if e.startswith("!! ")), key=lambda p: (p.endswith("/"), p))


def worktree_remove(top: str, path: str, force: bool = False) -> dict:
    """Never forced past git: it refuses a worktree with changes or untracked files. git deletes ignored files without
    a word, so they are named and nothing is removed until `force`, which the GUI asks for after showing them."""
    if _has_changes(path):
        raise GitError("the worktree has changes - commit or discard them first")
    ignored = ignored_files(path)
    if ignored and not force:
        return {"removed": "", "ignored": ignored[:200], "ignored_count": len(ignored)}
    _git(top, "worktree", "remove", "--", path, timeout=120)
    return {"removed": path}


def ensure_excluded(top: str, pattern: str, why: str = "linked worktrees") -> bool:
    """Append pattern to the repository's info/exclude unless git already ignores it (the main
    checkout must not list a worktree as untracked). True when it was added."""
    try:
        _git(top, "check-ignore", "-q", "--no-index", "--", pattern.strip("/") + "/x")
        return False
    except GitError:   # rc 1: not ignored
        pass
    common_dir = _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    p = os.path.join(common_dir, "info", "exclude")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write("\n# Piper: %s\n%s\n" % (why, pattern))
    return True


def graph_rows(top: str, n: int = 300, ref: str = "") -> list[dict]:
    """`git log --graph` as rows: {graph} for a lane-only line, else {graph, hash, short, author, date,
    subject, refs, parents}. ref: one branch (check_ref) instead of --all."""
    args = ["log", "--graph", "--no-color", "--date-order", "--format=" + GRAPH_FMT, "-n", str(max(1, min(int(n), 2000)))]
    args += ["--end-of-options", check_ref(top, ref)] if ref else ["--all"]
    try:
        out = _git(top, *VIEW, *args, timeout=60)
    except GitError:
        if not has_head(top):
            return []
        raise
    rows = []
    for line in out.splitlines():
        g, sep, rest = line.partition("\x1f")
        if not sep:
            rows.append({"graph": line[:200]})
            continue
        f = rest.split("\x1f")
        if len(f) < 7:
            continue
        rows.append({"graph": g[:200], "hash": f[0], "short": f[1], "author": f[2], "date": f[3],
                     "subject": f[4][:500], "refs": f[5], "parents": f[6].split()})
    return rows


def _numstat(text: str) -> dict:
    """`diff-tree --numstat -z -M` -> {new path: (add, del)} (None, None for a binary file)."""
    out, parts, i = {}, text.split("\0"), 0
    while i < len(parts):
        head = parts[i]
        if not head.strip("\n"):
            i += 1
            continue
        f = head.strip("\n").split("\t")
        if len(f) < 3:
            i += 1
            continue
        add, dele = (None, None) if f[0] == "-" else (int(f[0]), int(f[1]))
        if f[2]:   # no rename: the path is in the same field
            out[f[2]] = (add, dele)
            i += 1
        else:      # rename: old\0new follow
            if i + 2 < len(parts):
                out[parts[i + 2]] = (add, dele)
            i += 3
    return out


def line_counts(top: str) -> dict:
    """S2 (the Commit panel's +N -N): {path: (add, del)} of the working tree against HEAD, staged or not
    ((None, None) for a binary file; untracked files have none). A fresh repository counts the index;
    a failing git = no counts, the panel shows none."""
    for rng in (["HEAD"], ["--cached"]):
        try:
            return _numstat(_git(top, *VIEW, "diff", *rng, "--numstat", "-z", "-M", "--no-ext-diff", "--no-textconv", timeout=30))
        except GitError:
            continue
    return {}


def commit_detail(top: str, commit: str, withheld) -> dict:
    """One commit for the Git window: {hash, short, parents, author, email, date, committer, committed,
    refs, message, files: [{path, old_path?, status, add, del, binary, withheld}], truncated}.
    Merges: against the first parent (as `show --diff-merges=first-parent`). withheld(path): `.git`."""
    full = resolve_commit(top, commit)
    f = _git(top, *VIEW, "show", "-s", "--no-color",
             "--format=%H%x1f%h%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%cn%x1f%cI%x1f%D%x1f%B", "--end-of-options", full).split("\x1f", 9)
    parents = f[2].split()
    files = _tree_files(top, [parents[0], full] if parents else ["--root", full], withheld)
    return {"hash": f[0], "short": f[1], "parents": parents, "author": f[3], "email": f[4], "date": f[5],
            "committer": f[6], "committed": f[7], "refs": f[8], "message": f[9].rstrip("\n")[:20000],
            "files": files[:COMMIT_FILES_MAX], "truncated": len(files) > COMMIT_FILES_MAX}


def _tree_files(top: str, rng: list[str], withheld) -> list[dict]:
    """diff-tree of `rng` (two commits, or --root and one) -> [{path, old_path?, status, add, del, binary, withheld}]."""
    common_args = ["diff-tree", "-r", "-z", "-M", "--no-ext-diff", "--no-textconv"]
    names = _git(top, *VIEW, *common_args, "--name-status", *rng, timeout=60).split("\0")
    stat = _numstat(_git(top, *VIEW, *common_args, "--numstat", *rng, timeout=60))
    files, i = [], 0
    if names and re.fullmatch(r"[0-9a-f]{40,64}\n?", names[0] or ""):
        i = 1   # --root prints the commit id first
    while i < len(names):
        st = names[i].strip("\n")
        if not st:
            i += 1
            continue
        code = st[0]
        if code in "RC" and i + 2 < len(names):
            old, new, i = names[i + 1], names[i + 2], i + 3
        else:
            old, new, i = None, names[i + 1] if i + 1 < len(names) else "", i + 2
        add, dele = stat.get(new, (None, None))
        row = {"path": new, "status": code, "add": add, "del": dele, "binary": add is None and new in stat,
               "withheld": bool(withheld(new) or (old and withheld(old)))}
        if old:
            row["old_path"] = old
        files.append(row)
    return files


def commit_blob(top: str, commit: str, path: str, side: str, withheld) -> dict:
    """A file of a commit (side "new") or of its first parent ("old"): {text, exists}. ≤ 2 MiB,
    binary refused, `.git` withheld."""
    if side not in ("old", "new") or not path or "\0" in path or withheld(path):
        raise GitError("invalid path %r" % path)
    full = resolve_commit(top, commit)
    if side == "old":
        parents = _git(top, "show", "-s", "--format=%P", "--end-of-options", full).split()
        if not parents:
            return {"text": "", "exists": False}
        full = parents[0]
    row = _git(top, "ls-tree", "-z", "--full-tree", "--end-of-options", full, "--", literal(path)).strip("\0")
    if not row:
        return {"text": "", "exists": False}
    meta, _, _ = row.partition("\t")
    mode, kind, oid = meta.split(" ")
    if kind != "blob":
        raise GitError("%s is not a file" % path)
    if mode == "120000":
        return {"text": read_blob(top, oid, limit=4096).decode("utf-8", "replace"), "exists": True, "symlink": True}
    if int(_git(top, "cat-file", "-s", oid).strip() or 0) > BLOB_MAX:
        raise GitError("%s is larger than 2 MiB" % path)
    raw = read_blob(top, oid, limit=BLOB_MAX)
    if b"\0" in raw[:8192]:
        raise GitError("%s looks binary" % path)
    return {"text": raw.decode("utf-8", "replace"), "exists": True}


# ------------------------------------------------------------------ unlocked full git (git_run)
# The user unlocked "Full git" for one session (GUI) and confirms EVERY call on a card: no
# command filter - the card with the exact argv is the boundary. What still holds (isolation
# invariants, not a filter): git runs in the trusted root with GIT_DIR/GIT_WORK_TREE pinned,
# hooks never run (a hook path may lie in the agent-writable tree, the card would not show
# what runs), no editor / terminal, and diff blocks of hidden files are dropped from the output.
# The human's global config applies (identity, credential helpers), like the GUI's own push.
RUN_ENV = dict(ENV, GIT_EDITOR="true", GIT_SEQUENCE_EDITOR="true", GIT_MERGE_AUTOEDIT="no")
RUN_TIMEOUT = 240
RUN_MAX_ARGS = 200

_W_CODE = ("can run a program on the host or permanently change the repository config "
           "(which then applies to piperd's git and your own too)")
_W_OUTSIDE = "an argument points outside the repository"
_W_DISCARD = "discards changes in the working tree - including hidden files the agent cannot see"


def check_run_args(args) -> list[str]:
    """The argv shape only (no filter): a non-empty list of strings; a leading "git" is dropped."""
    if isinstance(args, list) and args[:1] == ["git"]:
        args = args[1:]
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
        raise GitError('args must be a non-empty list of strings, e.g. ["merge", "origin/master"]')
    if len(args) > RUN_MAX_ARGS or any("\0" in a or len(a) > 10000 for a in args):
        raise GitError("too many or too long arguments")
    return list(args)


def _sub(args: list[str]) -> tuple[str, list[str]]:
    """(subcommand, the rest) past global options like -c x=y / -C dir / --no-pager."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-c", "-C", "--git-dir", "--work-tree", "--namespace", "--config-env") else 1
    return (args[i], args[i + 1:]) if i < len(args) else ("", [])


def push_targets(root: str, args: list[str]) -> list[str]:
    """Remote branch names a `git push` argv would update ("*" = every branch: --all/--mirror) - from
    the refspecs, else the upstream of the current branch, else the current branch (push.default
    current/simple). [] for anything that is not a push."""
    sub, rest = _sub(args)
    if sub not in ("push", "send-pack"):
        return []
    glob = args[:len(args) - len(rest) - 1]
    if any(a in ("--all", "--mirror", "--branches") for a in rest) or any(
            _PUSH_CFG_RX.match(a) for a in glob) or "--config-env" in glob:
        return ["*"]   # also a push configuration given on the command line (-c remote.x.push=...)
    pos, skip, repo = [], False, False
    for a in rest:
        if skip:
            skip = False
        elif a in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
            skip, repo = True, repo or a == "--repo"
        elif a.startswith("--repo="):
            repo = True
        elif not a.startswith("-"):
            pos.append(a)
    if repo:   # --repo names the remote: every positional is a refspec
        pos = ["<repo>"] + pos
    if any(r.lstrip("+") == ":" for r in pos[1:]):
        return ["*"]   # ":" = every matching branch
    st = None

    def current() -> str:
        nonlocal st
        st = st or status(root)
        return st["branch"]
    out = []
    for r in pos[1:]:
        dst = r.lstrip("+").split(":", 1)[-1]
        if "*" in dst or any(x in dst for x in ("//", "..", "@{", "\\")) or dst.startswith("/"):
            return ["*"]   # a pattern refspec may name any branch; an odd name is not worth resolving
        if dst in ("HEAD", "@", ""):
            dst = current()
        if dst.startswith("refs/heads/"):
            out.append(dst[len("refs/heads/"):])
        elif not dst.startswith("refs/"):
            # git resolves a short destination against the remote's refs ("heads/master" -> refs/heads/master)
            out.append(dst)
            if dst.startswith("heads/"):
                out.append(dst[len("heads/"):])
    if not pos[1:]:
        # configured push refspecs or push.default=matching decide more than the upstream: assume every branch
        try:
            cfg = _git(root, "config", "--get-regexp", r"^(remote\..*\.push|push\.default|branch\..*\.pushremote|remote\.pushdefault)$",
                       ok=(0, 1), session=True)
        except GitError:
            cfg = "x"
        if re.search(r"\.push |push\.default (matching|nothing)|pushremote |pushdefault ", cfg):
            return ["*"]
        st = st or status(root)
        up = st["upstream"]
        # push.default current pushes to the same name, upstream/simple to the upstream: check both
        out.append(current())
        if "/" in up:
            out.append(up.split("/", 1)[1])
    return out


_PUSH_CFG_RX = re.compile(r"(?i)^(remote\..*\.push|push\.default|branch\..*\.push(remote)?|remote\.pushdefault|"
                          r"url\..*\.pushinsteadof)=")


def refuse_program_options(args: list[str]) -> None:
    """Host-side Git may not execute an agent-supplied program, even after broad approval."""
    sub, rest = _sub(args)
    flags = rest[:rest.index("--")] if "--" in rest else rest
    program_options = ("exec", "upload-pack", "receive-pack", "extcmd", "tool", "run")
    # Git accepts unambiguous long-option abbreviations too (e.g. fetch --upload-p).
    bad = any(a.startswith("--") and any(name.startswith(a[2:].split("=", 1)[0]) for name in program_options)
              or a == "-x" and sub != "cherry-pick" for a in flags)
    bad = bad or sub == "clone" and any(a == "-u" or a.startswith("-u") and not a.startswith("--") for a in flags)
    bad = bad or sub in ("filter-branch", "difftool", "mergetool") or sub == "bisect" and rest[:1] == ["run"]
    bad = bad or sub == "rebase" and any(re.match(r"^-[a-wyzA-Z]*x", a) for a in flags)
    if bad:
        raise GitError("host git refused: program-executing options are not permitted (git_fail_closed)")


def refuse_global_config(args: list[str]) -> None:
    """git_fail_closed: no -c / --config-env / --exec-path in a git_run argv - a later -c beats the ones
    host git gets (core.hooksPath, protocol.file.allow), whatever the card showed."""
    if not FAIL_CLOSED:
        return
    sub, rest = _sub(args)
    glob = args[:len(args) - len(rest) - (1 if sub else 0)]
    bad = [a for a in glob if a in ("-c", "--config-env") or a.startswith(("--config-env=", "--exec-path"))]
    if bad:
        raise GitError("host git refused: global option %s (git_fail_closed) - set configuration in the "
                       "repository with `git config` instead" % bad[0])


def protected_hit(targets: list[str], protected: list[str]) -> str:
    """The first protected branch among the push targets ("" none)."""
    if not protected:
        return ""
    return next((t for t in targets if t == "*" or t in protected), "")


def _named_through(top: str, rest: list[str], hidden) -> list[str]:
    """N6: arguments that reach a hidden file another way than by its plain name: through a symlink in the work
    tree (`commit -F lnk`, `lnkdir/properties/x`), or as an option's value (`--exclude-from=<hidden>`,
    `-S<hidden>`) - git reads the REAL file on the host. Free text options (a message, a format) are no path."""
    root = os.path.realpath(top)
    out, text_next = [], False
    for a in rest:
        if text_next:
            text_next = False
            continue
        cands, lexical = [a], False
        if a.startswith("--"):
            name, eq, v = a.partition("=")
            if name in _AUTO_TEXT_OPT:
                text_next = not eq
                continue
            cands, lexical = ([v] if eq else []), True
        elif a.startswith("-") and len(a) > 1:
            if a in _AUTO_TEXT_OPT or a[1] == "m":
                text_next = a in _AUTO_TEXT_OPT or a == "-m"
                continue
            cands, lexical = [a[2:]], True
        for c in cands:
            if not c or c.startswith(("/", "~")) or ".." in c.split("/"):
                continue
            rel = os.path.normpath(c.rsplit(":", 1)[-1] if ":" in c and not c.startswith(":(") else c)
            if lexical and rel != "." and hidden(rel):
                out.append(c)
                continue
            full = os.path.join(root, rel)
            real = os.path.realpath(full)
            if real != full and (real == root or real.startswith(root + os.sep)) and \
                    real != root and hidden(os.path.relpath(real, root)):
                out.append(c)
    return out


def run_warnings(args: list[str], hidden, output_ok=None, top: str | None = None) -> list[str]:
    """What the card warns about - heuristics for the human, never a refusal.
    output_ok: as in auto_blockers - an `--output=<path>` inside the repository it accepts is no warning.
    top: the repository - an argument reaching a hidden file through a symlink or as an option value is named too."""
    sub, rest = _sub(args)
    if sub == "grep":
        rest = grep_args(rest)[0]
    flags = [a for a in rest if a.startswith("-")]
    w: list[str] = []
    glob = args[:len(args) - len(rest) - 1] if sub else args
    if sub in ("config", "submodule", "filter-branch", "difftool", "mergetool", "bisect") or \
            any(a == "-c" or a.startswith(("--config-env", "--exec-path")) for a in glob) or \
            any(re.match(r"^(--exec|--upload-pack|--receive-pack|--extcmd|--tool|-x$|--run)", a) for a in flags
                if not (sub == "cherry-pick" and a == "-x")) or \
            (sub == "rebase" and any(re.match(r"^-[a-wyzA-Z]*x", a) for a in flags)) or \
            any(a.startswith("!") for a in rest):
        w.append(_W_CODE)
    if sub == "push":
        w.append("sends commits to the server" + (" and REWRITES history on the server" if any(
            a in ("-f", "--force", "--mirror", "--delete", "-d") or a.startswith(("--force", "+")) for a in rest) else ""))
    if (sub == "reset" and "--hard" in flags) or sub == "clean" or \
            (sub in ("checkout", "restore") and ("--" in rest or "." in rest or "-f" in flags or "--force" in flags)) or \
            (sub == "stash" and rest[:1] and rest[0] in ("drop", "clear")) or \
            (sub == "branch" and any(a in ("-D", "--delete", "-d") for a in flags)) or \
            (sub == "switch" and any(a in ("-f", "--force", "--discard-changes") for a in flags)):
        w.append(_W_DISCARD)
    named = []
    for a in rest:
        for cand in (a, a.rsplit(":", 1)[-1] if ":" in a and not a.startswith(":(") else ""):
            p = os.path.normpath(cand) if cand and not cand.startswith("-") else ""
            if p and p != "." and not p.startswith(("/", "..")) and hidden(p):
                named.append(cand)
    if top:
        named += _named_through(top, rest, hidden)
    if named:
        w.append("names a hidden file (%s) - the agent gets whatever git prints" % ", ".join(sorted(set(named))[:3]))
    if any(a.startswith(("/", "~")) or ".." in a.replace("\\", "/").split("/") for a in rest if not a.startswith("-")) or \
            any(a in ("-C", "--git-dir", "--work-tree", "--namespace") or a.startswith(("--git-dir=", "--work-tree=", "--namespace="))
                for a in glob) or \
            any(a == "--no-index" or (a.startswith("--output") and not _output_inside(a, output_ok)) for a in flags):
        w.append(_W_OUTSIDE)
    return w


def _output_inside(flag: str, output_ok) -> bool:
    v = flag.partition("=")[2]
    return bool(output_ok and flag.startswith("--output=") and v and not v.startswith(("/", "~"))
                and ".." not in v.replace("\\", "/").split("/") and output_ok(v))


def risky_warnings(warns: list[str]) -> list[str]:
    """The warnings a git_mode "hole" run must still show on a card: running code, reading
    outside the repository or hidden files, rewriting the server's history. A plain push and
    discarding work-tree changes are what git in the sandbox may do anyway."""
    return [w for w in warns if w != _W_DISCARD and not (w.startswith("sends commits") and "REWRITES" not in w)]


# git_mode "hole": what git_run may run on the HOST without a card. An allowlist - the warnings
# above are heuristics, and review 2026-10-05 got past them (a symlink to / in the work tree,
# fetch file://, archive --remote). Everything else still runs, after a card.
AUTO_SUBS = frozenset(("status", "log", "diff", "show", "add", "rm", "mv", "commit", "push", "pull", "fetch",
                       "merge", "rebase", "cherry-pick", "revert", "checkout", "switch", "reset", "restore",
                       "branch", "stash", "tag", "apply"))
_NET_SUBS = ("push", "pull", "fetch")
# policy git_run_readonly_extra: read-only subcommands that run without a card too (a hidden path named in an
# argument still asks - run_warnings; ls-remote only to a configured remote, like fetch)
READONLY_SUBS = frozenset(("merge-base", "ls-remote", "rev-parse", "rev-list", "describe", "show-ref", "for-each-ref",
                           "ls-files", "ls-tree", "cat-file", "blame", "shortlog", "name-rev",
                           "check-attr", "check-ignore", "count-objects", "archive", "worktree", "symbolic-ref",
                           "grep", "diff-tree", "diff-index", "diff-files", "show-branch", "whatchanged", "cherry",
                           "range-diff", "check-ref-format", "version", "reflog", "remote"))
# a host file / program / another repository by option; a value after them is checked anyway
_AUTO_BAD_OPT = re.compile(r"^(--(file|template|pathspec-from-file|recurse-submodules(?!=no$)|upload-pack|receive-pack|"
                           r"exec|repo|remote|output|no-index|git-dir|work-tree|ext-diff|reference|separate-git-dir|"
                           r"server-option|config|"
                           # a working-tree file read as input (blame --contents / -S's long form): a hidden one leaks
                           r"contents|ignore-revs-file|"
                           # output strict_filter cannot parse (its block headers start a line, uncoloured)
                           r"color(?!=never$)|line-prefix|output-indicator-[a-z]+|"
                           # N4: a header coloured whatever color.ui says, or relative to a directory (its paths are
                           # no longer the repository's); graph lines before a header strict_filter reads itself
                           r"color-words|word-diff=color|relative)(=|$))")
# the next argument is free text (a message, an author, a date), never a path
_AUTO_TEXT_OPT = ("-m", "--message", "--author", "--format", "--pretty", "--grep", "--since", "--until",
                  "--after", "--before", "--date")
_NET_URL = re.compile(r"^((https?|ssh|git)://|[\w.-]+@[\w.-]+:(?!/)|[\w.-]+:(?![/\\]))")
# config keys a repository may not carry for a card-free run: what GUARD_DANGER_RX names, plus
# redirections of a remote (url.*.insteadOf to file:// / ext::) and transport / http settings
_RUN_DANGER_RX = re.compile(r"^(\(|url\.|protocol\.|http\.|core\.(sshcommand|askpass|gitproxy|worktree|hookspath))")


def exec_config_keys(top: str) -> list[str]:
    """Program-naming keys of the repository's own config files (lower-case, as git reports them)."""
    return [k for k, _v in _exec_config_entries(top)]


def _exec_config_entries(top: str) -> list[tuple[str, str]]:
    try:
        gitdir = _git(top, "rev-parse", "--absolute-git-dir", session=True).strip()
        common = _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir", session=True).strip()
    except GitError:
        return []
    return [(k, v) for f in _config_files(common, gitdir) for k, v in _config_entries(f)
            if GUARD_DANGER_RX.match(k) or _RUN_DANGER_RX.match(k) or _LFS_EXEC_RX.match(k)]


def config_warnings(top: str) -> list[str]:
    """What in the repository's own config (agent-writable in git_mode "hole") would make host
    git RUN something: a program-naming key, a remote redirection. Shown on every git_run card."""
    try:
        gitdir = _git(top, "rev-parse", "--absolute-git-dir", session=True).strip()
        common = _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir", session=True).strip()
    except GitError:
        return []
    keys, urls = [], []
    # fail-closed host git runs no hooks and no fsmonitor: these two keys then run nothing
    neutral = ("core.hookspath", "core.fsmonitor") if FAIL_CLOSED else ()
    for f in _config_files(common, gitdir):
        for k, v in _config_entries(f):
            if k in neutral:
                continue
            if GUARD_DANGER_RX.match(k) or _RUN_DANGER_RX.match(k):
                keys.append(k)
            elif re.match(r"^remote\..+\.(url|pushurl)$", k) and not _NET_URL.match(v):
                urls.append("%s=%s" % (k, v[:80]))
    w = []
    if keys:
        w.append("the repository config names programs or redirections host git would use (%s)"
                 % ", ".join(sorted(set(keys))[:5]))
    if urls:
        w.append("a remote is not a network URL (%s) - another repository or a program on the host"
                 % ", ".join(urls[:3]))
    return w


def _auto_value_bad(top: str, v: str) -> bool:
    """A positional / option value that may name something outside the repository."""
    if v.startswith(("/", "~")) or "://" in v or "::" in v or ".." in v.replace("\\", "/").split("/"):
        return True
    root = os.path.realpath(top)
    full = os.path.realpath(os.path.join(top, v))   # follows a planted symlink (lnk -> /)
    return not (full == root or full.startswith(root + os.sep)) or \
        full == os.path.join(root, ".git") or full.startswith(os.path.join(root, ".git") + os.sep)


def _output_through_link(top: str, v: str) -> bool:
    """An output path with a symlink in it (or at it): host git would write where the link points."""
    lexical = os.path.normpath(os.path.join(os.path.realpath(top), v))
    return os.path.realpath(lexical) != lexical


def grep_args(rest: list[str], execution=None, positions=None) -> tuple[list[str], list[str], list[str], list[str]]:
    """Arguments requiring path checks, pre-- operands, pathspecs and unsafe options; patterns are text."""
    checked, operands, paths, why = [], [], [], []
    execution = [] if execution is None else execution
    positions = {} if positions is None else positions
    positions.update(operands=[], files=[], separator=None)
    prefix = rest[:rest.index("--")] if "--" in rest else rest
    pattern = any(a.startswith("-") and not a.startswith("--") and any(c in "ef" for c in a[1:]) for a in prefix)
    flags = {"cached", "untracked", "exclude-standard", "invert-match", "ignore-case", "word-regexp", "text",
             "recursive", "extended-regexp", "basic-regexp", "fixed-strings", "perl-regexp", "line-number",
             "column", "full-name", "files-with-matches", "name-only", "files-without-match", "null",
             "only-matching", "count", "show-function", "function-context", "quiet", "all-match", "break", "heading", "color"}
    numbers = {"max-depth", "threads", "before-context", "after-context", "context", "max-count"}
    i, after = 0, False
    while i < len(rest):
        a = rest[i]
        if after:
            paths.append(a); checked.append(a)
            execution.append(a)
        elif a == "--":
            after = True; checked.append(a)
            positions["separator"] = len(execution)
            execution.append(a)
        elif a in ("(", ")", "--and", "--or", "--not"):
            execution.append(a)
        elif a.startswith("--"):
            name, eq, value = a[2:].partition("=")
            if name in numbers:
                if not eq and i + 1 < len(rest):
                    i += 1; value = rest[i]
                if not value.isascii() or not value.isdigit():
                    why.append("invalid grep option value " + a[:60])
                execution.append("--" + name + "=" + value)
            elif name == "color" and eq and value in ("always", "never", "auto"):
                execution.append(a)
            elif eq or name.removeprefix("no-") not in flags and a not in (
                    "--index", "--no-textconv", "--no-ext-grep", "--no-recurse-submodules", "--no-open-files-in-pager"):
                why.append("unchecked grep option " + a[:60])
            else:
                checked.append(a)
                execution.append(a)
        elif a.startswith("-") and a != "-":
            short = a[1:]
            if short.isascii() and short.isdigit():
                execution.append(a)
                i += 1; continue
            while short:
                c, short = short[0], short[1:]
                if c in "efABCm":
                    value = short
                    if not value and i + 1 < len(rest):
                        i += 1; value = rest[i]
                    if not value and c != "e":
                        why.append("missing grep option value -" + c)
                    if c == "f":
                        checked.extend(["-f", value])
                        positions["files"].append(len(execution))
                    elif c != "e" and (not value.isascii() or not value.isdigit()):
                        why.append("invalid grep numeric option -" + c)
                    execution.extend(["-" + c, value])
                    break
                if c not in "viwaIrEGFPnhHlLzocpWq":
                    why.append("unchecked grep option -" + c)
                else:
                    checked.append("-" + c)
                    execution.append("-" + c)
        elif not pattern:
            pattern = True
            execution.extend(["-e", a])
        else:
            operands.append(a); checked.append(a)
            positions["operands"].append(len(execution))
            execution.append(a)
        i += 1
    if not pattern:   # N6: git would take the first pathspec - grep_scope's :(exclude) of a hidden file - for it
        why.append("grep needs a pattern (the first argument or -e)")
    return checked, operands, paths, why


def _is_tree(top: str, rev: str, glob: tuple = ()) -> bool:
    """Does `rev` name a tree object itself (`HEAD:config`, a subtree's id, `X^{tree}`) - not a commit?
    glob: the run's own global options (-C <dir> moves `HEAD:./x`)."""
    try:
        oid = _git(top, *glob, "rev-parse", "--verify", "--quiet", "--end-of-options", rev, session=True,
                   ok=(0, 1)).strip()
        return bool(oid) and _git(top, *glob, "cat-file", "-t", oid, session=True).strip() == "tree"
    except GitError:
        return False


# subcommands whose output carries diff blocks of revisions named in the argv
_TREE_SUBS = ("diff", "diff-tree", "diff-index", "log", "show", "whatchanged", "reflog", "range-diff", "stash")


def tree_revs(top: str, args: list[str]) -> bool:
    """N5: a revision argument (before `--`, either side of a range) that is a tree object: a diff of it names
    every path relative to that tree (`diff HEAD:config HEAD~1:config` -> a/properties/db.properties), which no
    hidden rule can judge - like --relative."""
    sub, rest = _sub(args)
    if sub not in _TREE_SUBS:
        return False
    glob = tuple(args[:len(args) - len(rest) - 1])
    rest = rest[:rest.index("--")] if "--" in rest else rest
    for a in rest:
        if a.startswith("-") or a.startswith((":(", ":/")):
            continue
        for part in re.split(r"\.\.\.?", a):
            if part and _is_tree(top, part, glob):
                return True
    return False


_GREP_GLOBAL = ("git grep runs without global options before it (no -C / -c): its hidden-file scope "
                "needs the plain form - narrow it with a path after the pattern instead")


def grep_refusal(top: str, args: list[str], hidden) -> str:
    """N7 (B-N6-4): why session_run refuses this grep whatever a card says ('' = it does not) - asked before the
    card, so no card is shown for a run that then fails anyway (rev:path, a tree object, no pattern...)."""
    if _sub(args)[0] != "grep":
        return ""
    if args[:1] != ["grep"]:
        return _GREP_GLOBAL
    try:
        grep_scope(top, args, hidden)
    except GitError as e:
        return str(e)
    return ""


def grep_scope(top: str, args: list[str], hidden) -> tuple[list[str], bytes | None]:
    execution, positions = [], {}
    checked, operands, paths, why = grep_args(args[1:], execution, positions)
    if why:
        raise GitError("cannot safely scope grep: " + "; ".join(why))
    pattern_input = None
    file_indexes = positions["files"]
    if len(file_indexes) > 1:
        raise GitError("use one visible grep pattern file or repeated -e patterns")
    for i in file_indexes:
        rel = execution[i + 1]
        if _auto_value_bad(top, rel) or hidden(rel):
            raise GitError("grep pattern file is outside the visible repository")
        try:
            if common.safe_stat(top, rel).st_size > MAX_DIFF:
                raise GitError("grep pattern file exceeds 1 MiB")
            pattern_input = common.safe_read(top, rel, MAX_DIFF + 1)
        except (OSError, ValueError) as e:
            raise GitError("cannot read visible grep pattern file: " + str(e)) from None
        if len(pattern_input) > MAX_DIFF:
            raise GitError("grep pattern file exceeds 1 MiB")
        execution[i + 1] = "-"   # Git reads the authorized snapshot, never a swapped path.
    refs, path_indexes = [], set()
    for i, value in zip(positions["operands"], operands):
        if ":" in value:   # rev:path names paths relative to that tree - the hidden excludes would miss them
            raise GitError("grep of a revision:path (%s) is refused - name the commit and narrow with a path after "
                           "--: git grep <pattern> %s -- %s" % (value[:80], value.partition(":")[0][:40] or "HEAD",
                                                               value.partition(":")[2][:80] or "."))
        if _auto_value_bad(top, value):
            raise GitError("grep revision/path leaves the authorized tree")
        if _is_tree(top, value):   # N5: a subtree's names are relative to it - the hidden excludes would miss
            raise GitError("grep searches a commit, not a tree object - name a commit and narrow with a path after --")
        try:
            tree = _git(top, "rev-parse", "--verify", value + "^{tree}", session=True).strip()
            refs.append(tree)
            execution[i] = tree   # Search the tree whose hidden paths were checked even if HEAD moves.
        except GitError:
            paths.append(value)
            path_indexes.add(i)
    if refs:
        names = set(p for ref in refs for p in _git(top, "ls-files", "--cached", "--with-tree=" + ref, "-z", "--", *paths,
                                                   session=True).split("\0") if p)
    else:
        opts = ["--cached"]
        if "--untracked" in checked:
            opts += ["--others"] + ([] if "--no-exclude-standard" in checked else ["--exclude-standard"])
        names = set(p for p in _git(top, "ls-files", "-z", *opts, "--", *paths, session=True).split("\0") if p)
    excluded = sorted(p for p in names if hidden(p) or _auto_value_bad(top, p))
    if len(excluded) > MAX_EXCLUDES:
        raise GitError("too many hidden grep paths; narrow the search to a visible directory")
    prefix = execution[:positions["separator"]] if positions["separator"] is not None else execution
    scoped = [a for i, a in enumerate(prefix) if i not in path_indexes]
    return ["grep", *scoped, "--", *paths, *[":(exclude,literal)" + p for p in excluded]], pattern_input


def auto_blockers(top: str, args: list[str], output_ok=None, extra_subs: frozenset = frozenset(),
                  worktree_args: tuple[str, ...] = ()) -> list[str]:
    """git_mode "hole": why `args` may NOT run on the host without a card ([] = it may).
    output_ok(path) -> bool (policy git_run_output_in_repo): an `--output=<path>` it accepts is no blocker.
    worktree_args is the exact command the Manager verified against pinned checkouts and scoped destinations."""
    sub, rest = _sub(args)
    if not args or args[0] != sub:
        return ["global options before the subcommand"]
    if sub not in AUTO_SUBS and sub not in extra_subs:
        return ["git %s is not on the list that runs without a card" % sub]
    if sub == "worktree" and worktree_args == tuple(args):
        return []
    why: list[str] = []
    if sub == "grep":
        rest, operands, _, grep_why = grep_args(rest)
        why += grep_why
        if any(":" in p for p in operands):
            why.append("grep tree paths must use a revision followed by -- pathspecs")
    if sub == "reflog" and rest[:1] and rest[0] in ("expire", "delete", "drop", "write"):
        why.append("reflog changes can discard recovery history")
    if sub == "remote" and [a for a in rest if not a.startswith("-")][:1] not in ([], ["get-url"]):
        why.append("remote changes or network commands need approval")
    if sub == "worktree" and rest[:1] != ["list"]:
        why.append("worktree changes need verified checkouts and scoped destinations")
    if sub == "symbolic-ref":
        refs = [a for a in rest if not a.startswith("-")]
        if len(refs) != 1 or any(a.startswith("-") and a not in ("--", "-q", "--quiet", "--short", "--no-recurse") for a in rest):
            why.append("only reading one symbolic reference runs without a card")
    if sub == "archive":
        # Custom archive formats can execute tar.<format>.command on the host.
        output = next((a.partition("=")[2] for a in rest if a.startswith("--output=")), "")
        fmt = next((a.partition("=")[2] for a in rest if a.startswith("--format=")), "")
        if any(a in ("--format", "-o", "--output") or a.startswith(("--add-file", "--add-virtual-file")) for a in rest):
            why.append("archive uses an unchecked format, input or output option")
        for option in rest:
            if option.startswith("-") and option != "--" and not (
                    option in ("-v", "-l", "--verbose", "--list", "--worktree-attributes") or
                    re.fullmatch(r"-[0-9]", option) or option.startswith(("--format=", "--output=", "--prefix=", "--mtime="))):
                why.append("unchecked archive option " + option[:80])
        if (fmt and fmt not in ("tar", "zip")) or (not fmt and output and not output.endswith((".tar", ".zip"))):
            why.append("archive format may run a host program; use --format=tar or --format=zip")
    positional: list[str] = []
    text_next = after_dashdash = False
    for a in rest:
        if text_next:
            text_next = False
            continue
        if not after_dashdash and a == "--":
            after_dashdash = True
            continue
        if not after_dashdash and a.startswith("--"):
            name, eq, val = a.partition("=")
            if name == "--output" and eq and output_ok is not None and sub == "archive" and not _auto_value_bad(top, val) \
                    and not _output_through_link(top, val) and output_ok(val):
                # a file inside the repository the sandbox could write itself - only an archive: a diff / log
                # written to a file never passes strict_filter (a hidden file's working-tree change would land there)
                continue
            if _AUTO_BAD_OPT.match(a):
                why.append("option %s" % name)
            elif name in _AUTO_TEXT_OPT:
                text_next = not eq
            elif eq and _auto_value_bad(top, val):
                why.append("option value %s" % a[:80])
            continue
        if not after_dashdash and a.startswith("-") and a != "-":
            if re.match(r"^-(n?\d+)$", a):
                continue
            if not re.match(r"^-[A-Za-z]+$", a) or (len(a) > 2 and ("F" in a or "t" in a)):
                why.append("option %s" % a[:40])   # an attached value (-F/etc/x) is not checked here
            text_next = a[-1] == "m"
            continue
        positional.append(a)
        if _auto_value_bad(top, a):
            why.append("argument %s" % a[:80])
    if (sub in _NET_SUBS or sub == "ls-remote") and positional and not why:
        try:
            remotes = _git(top, "remote", session=True).split()
        except GitError:
            remotes = []
        if positional[0] not in remotes:
            why.append("%s names %s, not a configured remote" % (sub, positional[0][:80]))
    return why


# commit options that take the next argument as their value (never a pathspec)
_COMMIT_VALUE_OPT = ("-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message", "--author",
                     "--date", "--fixup", "--squash", "-t", "--template", "--cleanup", "--trailer", "--pathspec-from-file")
_STASH_KEEP = ("list", "show", "drop", "pop", "apply", "branch", "clear", "store")


def _stash_untracked(rest):
    """Match Git's option groups and long abbreviations. Stop before pathspecs."""
    untracked = ignored = skip = False
    for arg in rest:
        if skip:
            skip = False
        elif arg == "--":
            break
        elif arg.startswith("--"):
            opt = arg.split("=", 1)[0]
            if "--all".startswith(opt):
                ignored = True
            elif "--include-untracked".startswith(opt):
                untracked = True
            elif "=" not in arg and ("--message".startswith(opt) or "--pathspec-from-file".startswith(opt)):
                skip = True
        elif arg.startswith("-"):
            for i, flag in enumerate(arg[1:], 1):
                if flag == "m":
                    skip = i == len(arg) - 1
                    break
                untracked |= flag == "u"
                ignored |= flag == "a"
    return untracked or ignored, ignored


def _dirty(top: str, untracked: bool = False, ignored: bool = False) -> list[str]:
    """Paths whose work-tree content differs from the index (and untracked / ignored files when asked)."""
    out = _git(top, "status", "--porcelain=v1", "-z", "--no-renames",
               "--untracked-files=" + ("all" if untracked or ignored else "no"), *(["--ignored"] if ignored else []),
               session=True)
    paths = []
    for e in out.split("\0"):
        if len(e) > 3 and e[2] == " ":
            xy = e[:2]
            if xy == "??" or xy == "!!" or xy[1] != " ":
                paths.append(e[3:])
    return paths


def _config_true(top: str, key: str) -> bool:
    """N9: read as the run reads it - session_run's git sees the user's global / system config too (user.name for a
    commit); the repository config alone missed a global merge.autoStash / rebase.autoStash / pull.rebase."""
    try:
        return _git(top, "config", "--type=bool", "--get", key, ok=(0, 1)).strip() == "true"
    except GitError:
        return True   # an unreadable value: assume it is on (fail closed)


def _merge_config_flags(top: str) -> list[str]:
    """N9: the options a plain `git merge` takes from the config - branch.<current>.mergeOptions, and merge.ff when
    those name no fast-forward mode (K1: the sandbox writes .git/config). merge.ff=false or mergeOptions --no-ff /
    --squash turn a fast-forward into a real merge (save_state: `stash create` of the dirty work tree)."""
    branch = _git(top, "symbolic-ref", "--short", "-q", "HEAD", ok=(0, 1), session=True).strip()
    try:
        flags = shlex.split(_config(top, "branch.%s.mergeOptions" % branch)) if branch else []
    except ValueError:
        raise GitError("branch.%s.mergeOptions cannot be read" % branch) from None
    if not any(a in ("--ff", "--no-ff", "--ff-only") for a in flags):
        v = _config(top, "merge.ff").lower()
        if v == "only":
            flags.append("--ff-only")
        elif v:
            flags.append("--ff" if _config(top, "merge.ff", "bool") == "true" else "--no-ff")
    return flags


def _stashes_work_tree(top: str, sub: str, rest: list[str]) -> bool:
    """N6: does this run hash the dirty work tree into .git first? A real (not fast-forward) merge always does -
    builtin/merge.c save_state() runs `stash create`; so do --autostash (merge / rebase / pull, or their
    *.autoStash config) and checkout / switch --merge. A pull's merge target is unknown before it fetches - N8: a
    pull pull_plan models is checked after its fetch on the merge / rebase it runs (Manager._git_pull)."""
    flags = [a for a in rest if a.startswith("-")]
    cluster_m = any(re.fullmatch(r"-[A-Za-z]*m[A-Za-z]*", a) for a in flags)
    if sub in ("checkout", "switch"):
        return "--merge" in flags or cluster_m
    if sub not in ("merge", "pull", "rebase"):
        return False
    if sub == "merge" and not any(a in ("--abort", "--continue", "--quit") for a in flags):
        try:   # N9: the config's options first - the command line's own still count (fail closed when both)
            flags = _merge_config_flags(top) + flags
        except GitError:
            return True
    if any(a in ("--abort", "--continue", "--quit", "--skip") for a in flags):
        return False
    autostash = "--autostash" in flags or ("--no-autostash" not in flags and _config_true(
        top, "rebase.autoStash" if sub == "rebase" or (sub == "pull" and ("--rebase" in flags or any(
            a.startswith("--rebase=") and a != "--rebase=false" for a in flags) or _config_true(top, "pull.rebase")))
        else "merge.autoStash"))
    if autostash:
        return True
    if sub == "rebase":
        return False   # a dirty work tree stops it before anything is written
    mode = [a for a in flags if a in ("--ff", "--no-ff", "--ff-only")]   # the last one wins (config before argv)
    if mode[-1:] == ["--ff-only"] and "--squash" not in flags:
        return False
    if sub == "pull":
        return not ("--rebase" in flags or _config_true(top, "pull.rebase") or _config(top, "pull.ff").lower() == "only")
    targets, skip = [], False
    for a in rest:
        if skip:
            skip = False
        elif a in ("-m", "--message", "-F", "--file", "-s", "--strategy", "-X", "--strategy-option", "--into-name"):
            skip = True
        elif not a.startswith("-"):
            targets.append(a)
    if len(targets) != 1 or mode[-1:] == ["--no-ff"] or "--squash" in flags:
        return True
    for left, right in (("HEAD", targets[0]), (targets[0], "HEAD")):   # a fast-forward / up to date: no merge
        try:
            _git(top, "merge-base", "--is-ancestor", "--end-of-options", left, right, session=True)
            return False
        except GitError:
            continue
    return True


def staging_inputs(top: str, args: list[str], hidden) -> dict | None:
    """Bind all add/stash inputs, even when only their visibility changes while asking."""
    sub, rest = _sub(args)
    if sub not in ("add", "stash") or sub == "stash" and rest and rest[0] in _STASH_KEEP:
        return None
    names = stages_hidden(top, args, lambda _: True)
    stage = _index_identity(top)
    if not names or names == ["?"]:
        return {"paths": names, "versions": {}, "staged": {}, "stage": stage}
    hidden = getattr(hidden, "refresh", lambda: hidden)()
    protected = sorted({n for n in names if hidden(n) or '"' in n or "\\" in n})
    staged = index_entries(top, sorted(set(names)))
    fmt = _git(top, "rev-parse", "--show-object-format", session=True).strip()
    versions = {}
    for path in sorted(set(names)):
        if "\ufffd" in path:
            raise GitError("Cannot identify a hidden path; review locally in Git.")
        try:
            parts = common._parts(path)
            parent = common._open_dir(top, parts[:-1])
            try:
                st = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    link = os.readlink(parts[-1], dir_fd=parent)
                    versions[path] = (blob_oid(top, os.fsencode(link), object_format=fmt), "120000")
                else:
                    versions[path] = _snapshot_blob(top, path, None, fmt, parent)
            finally:
                os.close(parent)
        except FileNotFoundError:
            versions[path] = ("deleted", "")
        except (OSError, common.UnsafePath):
            raise GitError("Cannot identify a staging input; review locally in Git.") from None
    if stage != _index_identity(top):
        raise GitError("Index changed while identifying staging inputs; review again.")
    result = {"paths": protected, "versions": versions, "staged": staged, "stage": stage}
    if sub == "add":
        attrs = _git(top, "check-attr", "-z", "--all", "--stdin", session=True,
                     input=b"".join(os.fsencode(name) + b"\0" for name in versions))
        config = _git(top, "config", "-z", "--get-regexp", r"^(core\.(autocrlf|eol|safecrlf)|filter\.)",
                      ok=(0, 1))
        result["conversion"] = hashlib.sha256((attrs + "\0" + config).encode()).hexdigest()
    return result


def stages_hidden(top: str, args: list[str], hidden) -> list[str]:
    """N5: hidden files whose REAL work-tree content `add` / `commit -a|-i|-o|<path>` / a creating `stash` would
    write into .git's objects (the sandbox reads .git; a push ships them). In plain hole the sandbox's own git
    takes the stand-in. Fail closed: a dry run that fails answers ["?"]."""
    sub, rest = _sub(args)
    try:
        if sub == "add":
            out = _git(top, "add", "--dry-run", *rest, session=True)
            names = []
            for ln in out.split("\n"):   # `add '<raw name>'`: a name with a newline breaks the line - fail closed
                m = re.fullmatch(r"(?:add|remove) '(.*)'", ln)
                if ln and not m:
                    return ["?"]
                if m:
                    names.append(m.group(1))
            return [n for n in names if hidden(n) or '"' in n or "\\" in n]   # a C-quoted name: fail closed
        if sub == "commit":
            every, skip, after, paths = False, False, False, []
            for a in rest:
                if skip:
                    skip = False
                elif after or not a.startswith("-"):
                    paths.append(a)   # a pathspec: commits the work-tree content of what it matches
                elif a == "--":
                    after = True
                elif a in ("-a", "--all"):
                    every = True
                elif a in _COMMIT_VALUE_OPT:
                    skip = True
                elif re.match(r"^-[A-Za-z]+$", a):   # a cluster (-am, -qa): letters up to one that takes a value
                    for c in a[1:]:
                        every = every or c == "a"
                        if c in "mFCct":
                            skip = c == a[-1]
                            break
            if every:
                return [p for p in _dirty(top) if hidden(p)]
            if not paths:
                return []   # the index only - nothing from the work tree
            # N6: only what the pathspec matches (as commit matches it) - `commit -- README.md` takes no hidden file
            dirty = set(_dirty(top))
            matched = _git(top, "ls-files", "-z", "--", *paths, session=True).split("\0")
            return [p for p in matched if p in dirty and hidden(p)]
        if sub == "stash":
            if rest and rest[0] in _STASH_KEEP:
                return []
            unt, every = _stash_untracked(rest)
            # A stash also saves the index. M-space has no worktree delta,
            # and MM needs two different object ids on the card.
            staged = _git(top, "diff", "--cached", "--name-only", "-z", "--no-renames", session=True)
            names = set(staged.split("\0")) | set(_dirty(top, unt, every))
            return sorted(p for p in names if p and hidden(p))
        if _stashes_work_tree(top, sub, rest):   # N6: merge's save_state / --autostash run `stash create`
            return [p for p in _dirty(top) if hidden(p)]
    except GitError:
        return ["?"]
    return []


# N7: options of the work-tree writers that take the next argument as their value (never a revision / path)
_WT_VALUE_OPT = {"merge": ("-m", "--message", "-F", "--file", "-s", "--strategy", "-X", "--strategy-option", "--into-name"),
                 "checkout": ("-b", "-B", "--orphan", "--conflict", "--pathspec-from-file"),
                 "switch": ("-c", "-C", "--create", "--force-create", "--orphan", "--conflict"),
                 "restore": ("-s", "--source", "--conflict", "--pathspec-from-file"),
                 "rebase": ("--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec", "-C"),
                 # N8: `-s` is --signoff here (no value) - taken for a strategy it swallowed the target (fuzz)
                 "cherry-pick": ("-m", "--mainline", "--strategy", "-X", "--strategy-option"),
                 "revert": ("-m", "--mainline", "--strategy", "-X", "--strategy-option"),
                 "reset": ("--pathspec-from-file",), "stash": ("-m", "--message", "--pathspec-from-file"),
                 "mv": (), "rm": ("--pathspec-from-file",)}


def _wt_args(sub: str, rest: list[str]) -> tuple[list[str], list[str], dict]:
    """(positionals before --, pathspecs after --, {option: value}) of a work-tree writer's argv."""
    takes = _WT_VALUE_OPT.get(sub, ())
    pos, paths, vals, after, nxt = [], [], {}, False, None
    for a in rest:
        if nxt:
            vals[nxt], nxt = a, None
        elif after:
            paths.append(a)
        elif a == "--":
            after = True
        elif a.startswith("--") and "=" in a:
            k, _, v = a.partition("=")
            vals[k] = v
        elif a in takes:
            nxt = a
        elif re.fullmatch(r"-[A-Za-z]+", a) and len(a) > 2 and any(c in "".join(t[1:] for t in takes if len(t) == 2)
                                                                    for c in a[1:]):
            for i, c in enumerate(a[1:], 1):   # a cluster up to the letter that takes a value (-qm msg, -sX)
                if "-" + c in takes:
                    if a[i + 1:]:
                        vals["-" + c] = a[i + 1:]
                    else:
                        nxt = "-" + c
                    break
        elif re.fullmatch(r"-[A-Za-z]\S+", a) and a[:2] in takes:
            vals[a[:2]] = a[2:]   # an attached value (-sours, -bfeat)
        elif not a.startswith("-") or a == "-":
            pos.append(a)
    return pos, paths, vals


def _hidden_below(top: str, rel: str, hidden) -> list[str]:
    """Hidden paths at or under `rel` in the work tree (a directory is walked; links are not followed)."""
    rel = os.path.normpath(rel)
    if rel.startswith(("/", "..")) or rel == ".git":
        return []
    if rel != "." and hidden(rel):
        return [rel]
    full = os.path.join(top, rel)
    if os.path.islink(full) or not os.path.isdir(full):
        return []
    out = []
    for d, dirs, files in os.walk(full):
        dirs[:] = [x for x in dirs if x != ".git"]
        for n in files + [x for x in dirs]:
            p = os.path.relpath(os.path.join(d, n), top)
            if hidden(p):
                out.append(p)
        dirs[:] = [x for x in dirs if not hidden(os.path.relpath(os.path.join(d, x), top))]
        if len(out) > 20:
            break
    return out


def _changed(top: str, a: str, b: str) -> list[str]:
    return [p for p in _git(top, "diff", "--no-renames", "--name-only", "-z", a, b, "--", session=True).split("\0") if p]


def _commit(top: str, rev: str) -> str:
    """The commit `rev` names ('' = none - a path, a typo)."""
    if not rev or rev.startswith("-"):
        return ""
    if ":" in rev:   # N10: `:/<text>`, `<rev>:<path>` take the rest as text / a path - peel the oid, not the string
        rev = _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", rev, session=True, ok=(0, 1)).strip()
        if not rev:
            return ""
    return _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", rev + "^{commit}", session=True,
                ok=(0, 1)).strip()


def _tree_only(top: str, rev: str) -> bool:
    """N9: `rev` names a tree but no commit (HEAD:config, <tree oid>) - restore / checkout take it as a source, and
    its paths are not the work tree's: no check maps them, so a card."""
    if not rev or rev.startswith("-"):
        return False
    o = _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", rev, session=True, ok=(0, 1)).strip()
    # peeled by its oid: "HEAD:config^{tree}" would name the path config^{tree}
    return bool(o) and bool(_git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", o + "^{tree}",
                                 session=True, ok=(0, 1)).strip())


def moves_hidden(top: str, args: list[str], hidden) -> list[str]:
    """N7: hidden work-tree files a card-free `mv` / `rm` would MOVE (out of hiding: `mv config cfg2` - the sandbox
    then reads them under the new name) or delete (`rm -rf config`). The argv names only their directory, so
    run_warnings' hidden-name check missed it. Fail closed: ["?"] when a pathspec cannot be judged."""
    sub, rest = _sub(args)
    if sub not in ("mv", "rm") or (sub == "rm" and any(a == "--cached" for a in rest)):
        return []
    pos, paths, vals = _wt_args(sub, rest)
    if vals:
        return ["?"]   # --pathspec-from-file: auto_blockers asks anyway
    flags = [a for a in rest[:rest.index("--")] if a.startswith("-")] if "--" in rest else [a for a in rest if a.startswith("-")]
    if any(a in ("-n", "--dry-run") or re.fullmatch(r"-[A-Za-z]*n[A-Za-z]*", a) for a in flags):
        return []   # N8: a dry run moves nothing (no card that allows nothing)
    recursive = sub == "mv" or any(a in ("--recursive",) or re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*", a) for a in flags)
    srcs = (pos + paths)[:-1] if sub == "mv" else pos + paths
    out = []
    for src in srcs:
        if not recursive and not (src.startswith(":") or any(c in src for c in "*?[")) and \
                os.path.isdir(os.path.join(top, src)) and not os.path.islink(os.path.join(top, src)):
            continue   # N8: `rm <dir>` without -r - git refuses it before it deletes anything
        if sub == "rm" and (src.startswith(":") or any(c in src for c in "*?[")):
            try:   # a pathspec with magic or a glob: what it matches in the index
                out += [p for p in _git(top, "ls-files", "-z", "--", src, session=True).split("\0") if p and hidden(p)]
            except GitError:
                return ["?"]
            continue
        out += _hidden_below(top, src, hidden)
    return sorted(set(out))


def rewrites_hidden(top: str, args: list[str], hidden) -> list[str]:
    """N7: hidden work-tree files a card-free merge / checkout / switch / cherry-pick / revert / rebase / reset
    --merge|--keep / restore / stash apply would REWRITE with a commit's content. With .git open (K1) the sandbox
    writes such a commit itself (its hidden file is a stand-in it cannot change) - host git then replaces the real
    file, and a replaced file can lose the sandbox's over-mount. `pull` merges what it fetches: a card-free pull runs
    as fetch + this check on the fetched commit (N8: pull_plan / pull_step, Manager._git_pull).
    A target that names no commit adds nothing (git refuses before it touches the work tree); ["?"] (a card)
    when a check itself fails or a range is too long."""
    sub, rest = _sub(args)
    if sub not in ("merge", "checkout", "switch", "cherry-pick", "revert", "rebase", "reset", "restore", "stash"):
        return []
    if any(a in ("--abort", "--quit", "--skip", "--continue") for a in rest):
        return []
    pos, paths, vals = _wt_args(sub, rest)
    if sub in ("checkout", "switch", "merge") and pos[:1] == ["-"]:
        pos[0] = "@{-1}"   # the previous branch
    elif sub in ("cherry-pick", "revert", "rebase"):   # N8: `-` is @{-1} there too (cherry-pick - went card-free)
        pos = ["@{-1}" if p == "-" else p for p in pos]
    try:
        changed: list[str] = []
        if sub == "switch" and ("--orphan" in vals or any(a.startswith("--orphan=") for a in rest)):
            # an empty work tree: every tracked file goes, hidden ones too
            changed += [p for p in _git(top, "ls-files", "-z", session=True).split("\0") if p]
        elif sub == "merge":
            for t in pos or ["@{upstream}"]:
                c = _commit(top, t)
                if not c:
                    continue   # no such commit: git refuses the merge before it touches the work tree
                base = _git(top, "merge-base", "HEAD", c, session=True, ok=(0, 1)).strip()
                changed += _changed(top, base or _EMPTY_TREE, c)
        elif sub == "restore" and any(a in ("-S", "--staged") for a in rest) and \
                not any(a in ("-W", "--worktree") for a in rest):
            pass   # the index only - the work tree stays
        elif sub in ("checkout", "switch", "restore"):
            first = _commit(top, pos[0]) if pos and sub != "restore" else ""
            if sub == "restore" or (sub == "checkout" and (paths or len(pos) > 1 or (pos and not first))):
                # paths: from a source (restore --source, checkout <commit> <paths>) or from the index - a sandbox
                # with .git open stages what it likes there (update-index), so both are its content
                src = vals.get("-s") or vals.get("--source") or ""
                if sub == "checkout" and not first and pos and (paths or len(pos) > 1) and _tree_only(top, pos[0]):
                    return ["?"]   # N9 (fuzz): `checkout HEAD:config -- config` - a tree as the source (N10: no `--` too)
                specs = (pos[1:] if first else pos) + paths
                if first:
                    src = pos[0]
                if src:
                    c = _commit(top, src)
                    if not c and _tree_only(top, src):
                        return ["?"]   # N9 (fuzz): `restore --source=HEAD:config config` rewrote a hidden file card-free
                    if not c:
                        return []   # git refuses an unknown source
                    changed += [p for p in _git(top, "ls-tree", "-r", "--name-only", "-z", c, "--", *specs,
                                                session=True).split("\0") if p]
                elif specs:
                    changed += [p for p in _git(top, "diff", "--no-renames", "--name-only", "-z", "--", *specs,
                                                session=True).split("\0") if p]
            elif first:   # a branch switch (also -b/-B/-c/-C/--detach <start>): HEAD's tree -> that commit's
                changed += _changed(top, "HEAD", first)
        elif sub == "reset":
            if not any(a in ("--merge", "--keep") for a in rest) or paths:
                return []
            c = _commit(top, pos[0]) if pos else ""
            if c:   # an unknown target: git refuses
                changed += _changed(top, "HEAD", c)
        elif sub == "rebase":
            for t in [vals.get("--onto", "")] + (pos[:1] or ["@{upstream}"]):
                c = _commit(top, t) if t else ""
                if c:
                    base = _git(top, "merge-base", "HEAD", c, session=True, ok=(0, 1)).strip()
                    changed += _changed(top, base or _EMPTY_TREE, c)
            c = _commit(top, pos[1]) if pos[1:] else ""
            if c:
                changed += _changed(top, "HEAD", c)
        elif sub in ("cherry-pick", "revert"):
            if any(".." in t or t.startswith("^") for t in pos):   # a range: each of its commits (git walks them)
                rl = _git(top, "rev-list", "--max-count=201", "--end-of-options", *pos, session=True, ok=(0, 128, 129))
                if len(rl.split()) > 200:
                    return ["?"]
                todo = [rl.split()]
            else:   # a name that resolves to no commit: git refuses before it touches the work tree
                todo = [[c] for c in (_commit(top, t) for t in pos) if c]
            commits = [c for cs in todo for c in cs]
            if commits:   # N8: one diff-tree for the whole range (one per commit took ~2 s for 200 on a big repo)
                changed += [p for p in _git(top, "diff-tree", "--stdin", "--no-commit-id", "-r", "-m", "--root",
                                            "--name-only", "-z", session=True,
                                            input="\n".join(commits).encode() + b"\n").split("\0") if p]
        elif sub == "stash":
            verb = pos[0] if pos else ""
            if verb not in ("apply", "pop", "branch"):
                return []
            ref = (pos[2] if verb == "branch" and len(pos) > 2 else pos[1] if verb != "branch" and len(pos) > 1
                   else "stash@{0}")
            if re.fullmatch(r"\d+", ref):   # N8: `stash apply 1` is stash@{1}
                ref = "stash@{%s}" % ref
            c = _commit(top, ref)
            if not c:
                return []   # no such stash: git refuses
            changed += _changed(top, c + "^1", c)
            if _commit(top, c + "^3"):   # the untracked files of `stash -u`
                changed += [p for p in _git(top, "ls-tree", "-r", "--name-only", "-z", c + "^3", session=True).split("\0") if p]
    except GitError:
        return ["?"]
    return sorted({p for p in changed if hidden(p)})


_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def rewrite_blobs(top: str, args: list[str], paths: list[str]) -> set[str] | None:
    """The blob oids of hidden `paths` that a branch switch (switch / checkout <branch>) or a merge takes from its
    commit - a merge only when its result is that blob (HEAD's equals the merge base's or the target's). None:
    another form, an octopus, a target lacking a path, a local file HEAD does not track at a path (or a check
    failed) - the caller asks. Piper checks these on the GitLab server (2026-10-12): content the sandbox committed
    itself exists only locally."""
    sub, rest = _sub(args)
    pos, wt_paths, vals = _wt_args(sub, rest)
    if sub in ("checkout", "switch", "merge") and pos[:1] == ["-"]:
        pos[0] = "@{-1}"
    targets, also = [], []   # a hidden file a target lacks is deleted - the net would put it back: ask instead
    try:
        if sub == "switch" and not wt_paths and not ("--orphan" in vals or any(a.startswith("--orphan=") for a in rest)):
            targets = [_commit(top, pos[0])] if pos else []
        elif sub == "checkout" and not wt_paths and len(pos) == 1:
            targets = [_commit(top, pos[0])]
        elif sub == "merge":
            for t in pos or ["@{upstream}"]:
                c = _commit(top, t)
                targets.append(c)
                also += [_git(top, "merge-base", "HEAD", c, session=True, ok=(0, 1)).strip() if c else "", "HEAD"]
        else:
            return None
        if not targets or not all(targets) or len(targets) > 1:   # octopus: each head merges into the last result
            return None
        trees = {}
        for c in dict.fromkeys(targets + [x for x in also if x] + ["HEAD"]):
            trees[c] = {}
            for line in _git(top, "ls-tree", "-z", c, "--", *paths, session=True).split("\0"):
                meta, _, name = line.partition("\t")
                if meta.split(" ")[1:2] == ["blob"]:
                    trees[c][name] = meta.split(" ")[2]
        t = trees[targets[0]]
        if set(t) != set(paths) or any(p not in trees["HEAD"] and os.path.lexists(os.path.join(top, p)) for p in paths):
            return None   # review 2026-10-12: git overwrites an ignored local file the target tracks - its only copy
        if also:   # review 2026-10-12: the merged result must BE the target's blob (HEAD unchanged since the base,
            h, b = trees["HEAD"], trees.get(also[0], {})   # or equal) - both sides changed: a new blob / conflict
            if any(h.get(p) not in (t[p], b.get(p)) for p in paths):
                return None
        return set(t.values())
    except (GitError, IndexError):
        return None


def blob_oid(top: str, data: bytes, *, object_format: str | None = None) -> str:
    """Hash raw blob bytes, without clean filters. A caller with a pinned Git oid can supply
    its object format to avoid rediscovering the same repository format for every file."""
    fmt = object_format if object_format is not None else _git(
        top, "rev-parse", "--show-object-format", session=True, ok=(0, 128, 129)).strip()
    h = hashlib.sha256() if fmt == "sha256" else hashlib.sha1()
    h.update(b"blob %d\0" % len(data) + data)
    return h.hexdigest()


# ------------------------------------------------------------------ N8: the hidden files a work-tree writer must leave
# rewrites_hidden judges the commits the argv names NOW; host git resolves those names again when it runs - with .git
# open (K1) the sandbox moves a ref in between (a loop of update-ref wins that race) and `merge good` merges its evil
# commit. Where no card announced a hidden-file rewrite, the hidden files are kept as they were: snapshotted before,
# compared after, put back IN PLACE (never a rename over a path the sandbox over-mounts) when the run changed them.
WT_WRITERS = frozenset(("merge", "checkout", "switch", "cherry-pick", "revert", "rebase", "reset", "restore", "stash",
                        "pull", "am", "apply", "mv", "rm", "worktree"))
_SNAP_MAX = (400, 32 << 20)   # files, bytes: a project's hidden config, not a hidden build tree


def _hidden_names(top: str, hidden) -> list[str]:
    """The hidden work-tree paths git may write: tracked ones, and ignored untracked ones (a checkout overwrites
    those) - the files below a hidden ignored directory one by one (no symlinked directory followed)."""
    names = [p for p in _git(top, "ls-files", "-z", "--cached", session=True).split("\0") if p]
    # ignored as the run sees it (N10): the user's global core.excludesFile too - git overwrites what that ignores
    names += [p for p in _git(top, "ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory").split("\0") if p]
    out: list[str] = []
    for p in dict.fromkeys(n.rstrip("/") for n in names):
        if not hidden(p):
            continue
        full = os.path.join(top, p)
        if os.path.isdir(full) and not os.path.islink(full):
            for d, dirs, files in os.walk(full):
                dirs[:] = [x for x in dirs if not os.path.islink(os.path.join(d, x))]
                out += [os.path.relpath(os.path.join(d, f), top) for f in files]
        else:
            out.append(p)
    return out


def hidden_snapshot(top: str, hidden) -> dict | None:
    """{rel: (mode, bytes) | None (absent / not a regular file)} of the hidden work-tree files git may write.
    None = too many to keep (no net: the caller asks first). N9: only entries with a file count - index entries
    alone (K1: `update-index --add --cacheinfo` needs no file) switched the net off silently."""
    snap: dict = {}
    files = size = 0
    for rel in _hidden_names(top, hidden):
        snap[rel] = _snap_one(top, rel)
        if snap[rel] is not None:
            files += 1
            size += len(snap[rel][1])
        if files > _SNAP_MAX[0] or size > _SNAP_MAX[1]:
            return None
    return snap


def _snap_one(top: str, rel: str):
    try:
        st = os.lstat(os.path.join(top, rel))
        if not stat.S_ISREG(st.st_mode):
            return ("other", b"")
        return (st.st_mode & 0o7777, common.safe_read(top, rel, _SNAP_MAX[1]))
    except FileNotFoundError:
        return None
    except OSError:
        return ("other", b"")


def _shield_fd(top: str, over: str, ident) -> int:
    """A directory fd of over-mount `over` below `top` - refused (OSError) unless it is the very directory pinned
    when the sandbox started (st_dev, st_ino): content written through this fd stays under the sandbox's
    over-mount wherever the sandbox moved the directory's parent (N9)."""
    fd = common._open_dir(top, common._parts(over))
    st = os.fstat(fd)
    if [st.st_dev, st.st_ino] != list(ident):
        os.close(fd)
        raise OSError("%s is not the over-mounted directory pinned at the start" % over)
    return fd


def _shielded_write(top: str, rel: str, shield, data: bytes | None, mode: int = 0o644) -> None:
    """Write `data` IN PLACE at hidden `rel` (None: unlink it) through the pinned over-mounted directory that
    covers it - shield(rel) -> (over-mount, identity) or None (nowhere the sandbox cannot see: OSError)."""
    where = shield(rel) if shield else None
    if not where:
        raise OSError("not inside an intact over-mounted directory - the sandbox could read it there")
    over, ident = where
    dfd = _shield_fd(top, over, ident)
    try:
        parts = common._parts(os.path.relpath(rel, over))
        for part in parts[:-1]:
            try:
                os.mkdir(part, 0o755, dir_fd=dfd)
            except FileExistsError:
                pass
            nfd = os.open(part, common._DIRFLAGS, dir_fd=dfd)
            os.close(dfd)
            dfd = nfd
        if data is None:
            os.unlink(parts[-1], dir_fd=dfd)   # never follows the final symlink
            return
        fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | common._NOFOLLOW, mode, dir_fd=dfd)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("%s is not a regular file" % rel)
            os.ftruncate(fd, 0)
            os.fchmod(fd, mode & 0o7777)
            common._write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        os.close(dfd)


def hidden_restore(top: str, snap: dict, hidden, shield=None, keep=frozenset()) -> tuple[list[str], list[str], dict]:
    """Put the hidden files of `snap` back as they were (in place), remove a hidden file the run created.
    N9: only through a pinned, intact over-mounted directory (shield, _shielded_write) - by name the net wrote the
    real content into a directory the sandbox had put in place of the moved one, or into a file whose over-mount
    host git had just replaced. (changed, could not be put back, {rel: bytes}: content the net displaced or could
    not put back - the caller keeps it where the human finds it)."""
    names = set(snap)
    try:
        names |= set(_hidden_names(top, hidden))   # uncapped: 400 new hidden files are removed too
    except GitError:
        pass
    changed, failed, kept = [], [], {}
    for rel in sorted(names):
        was, now = snap.get(rel), _snap_one(top, rel)
        if was == now or now is not None and now[0] != "other" and blob_oid(top, now[1]) in keep:
            continue   # keep: content the run's check found on the GitLab server (a branch switch, a pull)
        changed.append(rel)
        if now is not None and now[0] != "other" and now[1] != (was or (0, b""))[1]:
            kept["now/" + rel] = now[1]   # what the run (or a human, in that window) left there
        try:
            if now is not None and (was is None or now[0] == "other"):
                if os.path.isdir(os.path.join(top, rel)) and not os.path.islink(os.path.join(top, rel)):
                    raise OSError("a directory now")
                _shielded_write(top, rel, shield, None)   # a symlink / a new file: gone
            if was is not None and was[0] != "other":
                _shielded_write(top, rel, shield, was[1], mode=was[0])
        except OSError:
            failed.append(rel)
            if was is not None and was[0] != "other":
                kept["was/" + rel] = was[1]   # the original: never lost, never where the sandbox reads it
    return changed, failed, kept


# ------------------------------------------------------------------ N8: a card-free pull, checked like a merge
# `pull` merges what it fetches - unknown before the fetch, so rewrites_hidden could not judge it (F-N7-2: with .git
# open the agent pushes a commit that changes a hidden file, then a card-free pull wrote it into the host work tree).
# A card-free pull now runs as pull runs it (builtin/pull.c): fetch, then merge / rebase of the fetched commit - by
# its oid, never FETCH_HEAD or a ref the sandbox can move between the check and the run - and that step goes through
# the same checks as a merge / rebase the agent named itself. A form not modelled here asks first (pull_plan None).
_PULL_VERBOSITY = ("-q", "--quiet", "-v", "--verbose")
_PULL_FETCH = ("-p", "--prune", "--no-prune", "--tags", "--no-tags", "-4", "-6", "--ipv4", "--ipv6", "--all",
               "--unshallow", "--update-shallow", "--set-upstream", "--progress", "--no-progress")
_PULL_FETCH_VALUE = ("--depth", "--deepen", "--shallow-since", "--shallow-exclude", "--jobs")   # =v or the next argument
_PULL_MERGE = ("--commit", "--no-commit", "--no-edit", "--verify", "--no-verify", "--signoff", "--no-signoff",
               "--allow-unrelated-histories", "--squash", "--no-squash")
_PULL_STAT = ("--stat", "-n", "--no-stat", "--summary", "--no-summary")
_PULL_DIVERGENT = (
    "hint: You have divergent branches and need to specify how to reconcile them.\n"
    "hint: You can do so by running one of the following commands sometime before\n"
    "hint: your next pull:\nhint:\n"
    "hint:   git config pull.rebase false  # merge\n"
    "hint:   git config pull.rebase true   # rebase\n"
    "hint:   git config pull.ff only       # fast-forward only\nhint:\n"
    "hint: You can replace \"git config\" with \"git config --global\" to set a default\n"
    "hint: preference for all repositories. You can also pass --rebase, --no-rebase,\n"
    "hint: or --ff-only on the command line to override the configured default per\n"
    "hint: invocation.\nfatal: Need to specify how to reconcile divergent branches.\n")
_PULL_NOT_FF = ("hint: Diverging branches can't be fast-forwarded, you need to either:\nhint:\n"
                "hint: \tgit merge --no-ff\nhint:\nhint: or:\nhint:\nhint: \tgit rebase\nhint:\n"
                "hint: Disable this message with \"git config set advice.diverging false\"\n"
                "fatal: Not possible to fast-forward, aborting.\n")


def _config(top: str, key: str, kind: str = "") -> str:
    """N9: as the run reads it (global / system config included - see _config_true)."""
    return _git(top, "config", *(["--type=" + kind] if kind else []), "--get", key, ok=(0, 1)).strip()


def _fails(top: str, *args: str) -> bool:
    """True when the git command exits non-zero (a check that cannot run counts as failed)."""
    try:
        _git(top, *args, session=True)
        return False
    except GitError:
        return True


def pull_plan(top: str, args: list[str]) -> dict | None:
    """N8: how pull would run `args` - {fetch, mode ...} - or None for a form this does not model (a card, then the
    real pull): an unknown option, a refspec with a destination, several refspecs, an interactive rebase, an
    unborn branch."""
    if args[:1] != ["pull"]:
        return None
    rest = args[1:]
    verb, fetch, merge, stat, strat, pos = [], [], [], [], [], []
    rebase_flag = ff_flag = autostash = log = None
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "--":
            pos += rest[i + 1:]
            break
        if a in _PULL_VERBOSITY:
            verb.append(a)
        elif a in _PULL_FETCH:
            fetch.append(a)
        elif a.partition("=")[0] in _PULL_FETCH_VALUE and ("=" in a or i + 1 < len(rest)):
            fetch += [a] if "=" in a else [a, rest[i + 1]]
            i += 0 if "=" in a else 1
        elif a in ("-r", "--rebase", "--no-rebase") or a.startswith("--rebase="):
            v = a.partition("=")[2] if "=" in a else ("false" if a == "--no-rebase" else "true")
            rebase_flag = {"true": True, "false": False, "merges": "merges", "m": "merges"}.get(v)
            if rebase_flag is None:
                return None   # interactive (or a value git refuses)
        elif a in ("--ff", "--no-ff", "--ff-only"):
            ff_flag = a
        elif a in ("--autostash", "--no-autostash"):
            autostash = a == "--autostash"
        elif a in ("--log", "--no-log"):
            log = a == "--log"
        elif a in _PULL_STAT:
            stat.append(a)
        elif a in _PULL_MERGE:
            merge.append(a)
        elif a in ("-s", "--strategy", "-X", "--strategy-option") and i + 1 < len(rest):
            strat += [a, rest[i + 1]]
            i += 1
        elif a.startswith(("--strategy=", "--strategy-option=")):
            strat.append(a)
        elif a.startswith("-") and a != "-":
            return None
        else:
            pos.append(a)
        i += 1
    if len(pos) > 2 or any(p.startswith(("-", "+")) or ":" in p for p in pos):
        return None   # a refspec with a destination (it may update a local branch), several refspecs
    try:
        if not _commit(top, "HEAD"):
            return None   # an unborn branch: pull checks the fetched commit out - asks
        branch = _git(top, "symbolic-ref", "--short", "-q", "HEAD", ok=(0, 1), session=True).strip()
        unspecified = False
        rebase = rebase_flag
        if rebase is None:   # --rebase > branch.<name>.rebase > pull.rebase
            key = "branch.%s.rebase" % branch if branch and _config(top, "branch.%s.rebase" % branch) else "pull.rebase"
            v = _config(top, key).lower()
            if not v:
                rebase, unspecified = False, True
            elif v in ("merges", "m"):
                rebase = "merges"
            elif v in ("interactive", "i"):
                return None
            else:
                rebase = _config(top, key, "bool") == "true"
        ff = ff_flag
        if ff is None:
            v = _config(top, "pull.ff")
            if v.lower() == "only":
                ff = None if rebase_flag is not None else "--ff-only"   # --[no-]rebase beats pull.ff=only
            elif v:
                ff = "--ff" if _config(top, "pull.ff", "bool") == "true" else "--no-ff"
        if rebase and ff != "--ff-only" and (merge or ff or log is not None):
            return None   # merge options with a rebase: not modelled
        if rebase and autostash is None:
            autostash = _config(top, "rebase.autoStash", "bool") == "true"
        remotes = _git(top, "remote", session=True).split()
        upstream_remote = _config(top, "branch.%s.remote" % branch) if branch else ""
    except GitError:
        return None
    return {"verb": verb, "fetch": ["fetch", *verb, *fetch, *pos], "pos": pos, "merge": merge, "stat": stat,
            "transport": _transport_version(top),
            "strat": strat, "rebase": rebase, "unspecified": unspecified, "ff": ff, "autostash": autostash, "log": log,
            "branch": branch, "remotes": remotes, "upstream_remote": upstream_remote,
            "reflog": " ".join(["pull", *rest])}


def pull_before_fetch(top: str, plan: dict) -> str:
    """What pull does before it fetches: a rebase without autostash wants a clean tree (pull's own refusal text, rc
    128 - '' = go on); the fork point of the upstream (rebase) into plan["fork"]."""
    plan["fork"] = ""
    if not plan["rebase"]:
        return ""
    if not plan["autostash"]:
        unstaged = _fails(top, "diff", "--quiet", "--ignore-submodules")   # refreshes the stat info, as pull does
        staged = _fails(top, "diff", "--cached", "--quiet", "--ignore-submodules", "HEAD", "--")
        if unstaged or staged:
            return "error: cannot pull with rebase: %s\n%serror: Please commit or stash them.\n" % (
                "You have unstaged changes." if unstaged else "Your index contains uncommitted changes.",
                "error: additionally, your index contains uncommitted changes.\n" if unstaged and staged else "")
    pos = plan["pos"]
    if len(pos) == 2:
        name = pos[1][len("refs/heads/"):] if pos[1].startswith("refs/heads/") else pos[1]
        ref = "refs/remotes/%s/%s" % (pos[0], name)
    elif not pos or pos[0] == plan["upstream_remote"]:
        ref = _git(top, "rev-parse", "--symbolic-full-name", "--verify", "-q", "@{upstream}", ok=(0, 1, 128),
                   session=True).strip()
    else:
        ref = ""
    if ref and _commit(top, ref):
        plan["fork"] = _git(top, "merge-base", "--fork-point", ref, "HEAD", ok=(0, 1), session=True).strip()
    return ""


def _pull_no_candidates(plan: dict) -> str:
    """pull's die_no_merge_candidates()"""
    what = "rebase against" if plan["rebase"] else "merge with"
    pos, branch = plan["pos"], plan["branch"]
    if len(pos) > 1:
        return ("There is no candidate for rebasing against among the refs that you just fetched.\n" if plan["rebase"]
                else "There are no candidates for merging among the refs that you just fetched.\n") + \
            "Generally this means that you provided a wildcard refspec which had no\nmatches on the remote end.\n"
    if pos and branch and pos[0] != plan["upstream_remote"]:
        return ("You asked to pull from the remote '%s', but did not specify\na branch. Because this is not the default "
                "configured remote\nfor your current branch, you must specify a branch on the command line.\n" % pos[0])
    if not branch:
        return ("You are not currently on a branch.\nPlease specify which branch you want to %s.\nSee git-pull(1) for "
                "details.\n\n    git pull <remote> <branch>\n\n" % what)
    remote = plan["remotes"][0] if len(plan["remotes"]) == 1 else "<remote>"
    return ("There is no tracking information for the current branch.\nPlease specify which branch you want to %s.\n"
            "See git-pull(1) for details.\n\n    git pull <remote> <branch>\n\nIf you wish to set tracking information "
            "for this branch you can do so with:\n\n    git branch --set-upstream-to=%s/<branch> %s\n\n" % (what, remote, branch))


def pull_fetch(top, plan, target, hidden, guard):
    """Keep this fetch's exact FETCH_HEAD private. A parallel fetch or another
    linked worktree must not choose the revision the approval will merge."""
    with tempfile.TemporaryDirectory() as private:
        head = "ref: " + target["ref"] if target["ref"] else target["head"]
        common.safe_write(private, "HEAD", (head + "\n").encode())
        # Git's ref backend also consults commondir. The environment alone
        # can resolve objects but treat every remote-tracking ref as new.
        shared = _common_dir(top)
        common.safe_write(private, "commondir", os.fsencode(shared) + b"\n")
        env = dict(GIT_REFLOG_ACTION=plan["reflog"], GIT_DIR=private, GIT_WORK_TREE=top, GIT_COMMON_DIR=shared)
        actual = pinned_env(top)["GIT_DIR"]
        try:
            previous = common.safe_stat(actual, "FETCH_HEAD")
        except FileNotFoundError:
            previous = None
        result = session_run(top, plan["fetch"], hidden, env=env, guard=guard)
        if result["rc"]:
            return result, ""
        try:
            data = common.safe_read(private, "FETCH_HEAD", 1 << 20)
            fetched = data.decode("utf-8")
        except (OSError, ValueError) as e:
            raise GitError("Cannot verify the fetched revisions - nothing merged.") from e
        # Preserve normal pull behaviour for later Git commands. Never use the
        # public copy to select the integration commit, even if publication fails.
        with guard():
            try:
                _publish_metadata(actual, "FETCH_HEAD", data, previous)
            except (OSError, common.NotPinned):
                result["output"] += "FETCH_HEAD was busy or changed and was left untouched.\n"
        return result, fetched


def pull_step(top: str, plan: dict, raw: str) -> dict:
    """After the fetch: {argv} - the merge / rebase pull runs, on the fetched commits' oids - or {rc, output} when
    pull stops here (nothing fetched to merge, divergent without a mode, --ff-only that cannot)."""
    lines = [ln for ln in raw.split("\n") if ln]
    heads = []
    for ln in lines:
        m = re.fullmatch(r"([0-9a-f]{40}|[0-9a-f]{64})\t(not-for-merge)?\t.*", ln)
        if not m:   # not what fetch writes (the sandbox can write .git): merge nothing
            return {"rc": 128, "output": "fatal: FETCH_HEAD is not what the fetch wrote - nothing merged\n"}
        if not m.group(2):
            heads.append(m.group(1))
    if not heads:
        return {"rc": 1, "output": _pull_no_candidates(plan)}
    if any(not _commit(top, h) for h in heads):
        return {"rc": 128, "output": "fatal: FETCH_HEAD names an object that is not a commit - nothing merged\n"}
    rebase, ff = plan["rebase"], plan["ff"]
    if len(heads) > 1 and rebase and ff != "--ff-only":
        return {"rc": 128, "output": "fatal: Cannot rebase onto multiple branches.\n"}
    if len(heads) > 1 and ff == "--ff-only":
        return {"rc": 128, "output": "fatal: Cannot fast-forward to multiple branches.\n"}

    def ancestor(a, b):
        return not _fails(top, "merge-base", "--is-ancestor", a, b)
    can_ff = len(heads) == 1 and ancestor("HEAD", heads[0])
    divergent = not can_ff and not all(ancestor(h, "HEAD") for h in heads)
    if ff == "--ff-only":
        if divergent:
            return {"rc": 128, "output": _PULL_NOT_FF}
        rebase = False
    if ff is None and plan["unspecified"] and divergent:
        return {"rc": 128, "output": _PULL_DIVERGENT}
    stash = [] if plan["autostash"] is None else ["--autostash" if plan["autostash"] else "--no-autostash"]
    if rebase and can_ff:   # pull fast-forwards without invoking rebase
        return {"argv": ["merge", *plan["verb"], "--ff-only", *stash, heads[0]]}
    if rebase:
        base = _git(top, "merge-base", "HEAD", heads[0], ok=(0, 1), session=True).strip()
        upstream = plan["fork"] if plan["fork"] and plan["fork"] != base else heads[0]
        return {"argv": ["rebase", *plan["verb"], *(["--rebase-merges"] if rebase == "merges" else []), *plan["stat"],
                         *plan["strat"], *stash, "--onto", heads[0], upstream]}
    # the message `git merge FETCH_HEAD` writes: fmt-merge-msg of the FETCH_HEAD lines this check read (a fast-forward
    # or an up-to-date merge writes none - merge would print "-m option ignored")
    msg = []
    # N9: without a mode on the command line merge takes it from merge.ff / branch.<b>.mergeOptions - a
    # fast-forward that config turns into a real merge gets pull's message too
    cfg = _merge_config_flags(top) if ff is None else []
    eff = ff or ([a for a in cfg if a in ("--ff", "--no-ff", "--ff-only")] or [None])[-1]
    squash = "--squash" in plan["merge"] or ("--squash" in cfg and "--no-squash" not in plan["merge"])
    if (divergent or (can_ff and eff == "--no-ff")) and not squash:   # a squash commits nothing
        # merge.log / merge.branchdesc as the run reads them (N9: the user's global config too)
        msg = ["--no-log", "-m", _git(top, "fmt-merge-msg", *([] if plan["log"] is None else
                                                             ["--log" if plan["log"] else "--no-log"]),
                                      input=raw.encode()).rstrip("\n")]
        # merge credits people only in its editor (# By / # Via comment lines): never in the commit
        msg[2] = "\n".join(ln for ln in msg[2].split("\n") if not ln.startswith(("# By ", "# Via ")))
    return {"argv": ["merge", *plan["verb"], *plan["stat"], *plan["merge"], *([ff] if ff else []), *plan["strat"],
                     *stash, *msg, *heads]}


# ------------------------------------------------------------------ N6: where the sandbox cannot read that .git
# Another project the sandbox does not mount, a session whose .git is hidden: K1 does not apply there (the
# sandbox could not read those objects itself). Four review rounds (D4, R-3, R5-1, R5-2) each found another argv
# that carried a hidden file's content past a card-free git_run - colour, word diff, graph, --relative, tree
# revisions, %(raw) - so a list of what leaks does not converge. There a card-free run is an ALLOWLIST instead:
# the subcommand, EVERY option and every revision must be known to print only names, object ids, messages or
# plain `diff --git a/X b/X` blocks strict_filter judges. Anything else (an option this table does not know, a
# revision that is a tree or a blob) runs after a card. auto_blockers / run_warnings still apply on top.
_XD = ("-p -u --patch -s --no-patch --stat --numstat --shortstat --name-only --name-status --raw --summary "
       "--compact-summary --patch-with-stat --patch-with-raw -R -w -b --ignore-all-space --ignore-space-change "
       "--ignore-space-at-eol --ignore-cr-at-eol --ignore-blank-lines --no-renames -M --find-renames --minimal "
       "--patience --histogram --full-index --abbrev --no-abbrev --no-color --no-ext-diff --no-textconv -W "
       "--function-context --no-function-context --exit-code --quiet --indent-heuristic --no-indent-heuristic --binary --text "
       "--check")   # --check: its lines pass check_filter
_XD_RX = (r"-U\d+|--unified=\d+|--stat=\d+(,\d+){0,2}|--stat-(width|name-width|graph-width|count)=\d+|"
          r"--diff-filter=[ACDMRTUXBacdmrtuxb*]+|--abbrev=\d+|-M\d+%?|--find-renames=\d+%?|--inter-hunk-context=\d+|"
          r"--diff-algorithm=(myers|default|minimal|patience|histogram)|"
          # porcelain word diff prefixes every content line like a patch (plain / colour words do not)
          r"--word-diff=porcelain")
# ref listings: a format of these atoms only - %(raw) / %(contents) print the object a ref names (a tag of a blob)
_XREF_FMT = (r"--format=([^%]|%%|%[0-9a-fA-F]{2}|%\((refname|objectname|objecttype|upstream|push|HEAD|symref|"
             r"worktreepath|subject|authorname|authoremail|authordate|committername|committeremail|committerdate|"
             r"taggername|taggerdate|creatordate|creator)(:[a-z0-9=,]*)?\))*")
_XREF_SORT = r"--sort=-?(refname|committerdate|creatordate|authordate|taggerdate|objectname|version:refname|v:refname)"
_XL = ("--oneline --graph --decorate --no-decorate --all --branches --tags --remotes --first-parent --merges "
       "--no-merges --reverse --abbrev-commit --no-abbrev-commit --date-order --topo-order --author-date-order "
       "--boundary --left-right --cherry-pick --cherry-mark --follow --full-history --simplify-by-decoration --source "
       "--parents --children --no-walk --no-notes -i --regexp-ignore-case --all-match --invert-grep -E "
       "--extended-regexp --fixed-strings --basic-regexp -m -c --cc --sparse --remove-empty --relative-date "
       "--use-mailmap --no-use-mailmap --pretty --clear-decorations")
# a format with %G runs gpg on the host; every other placeholder prints commit metadata or a message
_XL_RX = (r"-n?\d+|--max-count=\d+|--skip=\d+|--decorate=(short|full|auto|no)|--(max|min)-parents=\d+|"
          r"--date=[a-z0-9-]+|--(since|after|until|before|author|committer|grep)=.*|--(format|pretty)=(?!.*%G)[^\n]*")
_XL_VAL = "-n --max-count --skip --author --committer --grep --since --until --after --before"


def _xs(flags: str = "", rx: str = "", values: str = "", pos: str = "revs", revvals: str = "") -> tuple:
    """One subcommand's allowlist: flags, a regex of option=value forms, options taking the next argument,
    what the positionals are (revs: commits or paths, type-checked; paths; free: names / ids only; none) and
    the options whose value is a revision (type-checked like a positional)."""
    return (frozenset(flags.split()), re.compile(r"(%s)\Z" % rx) if rx else None, frozenset(values.split()), pos,
            frozenset(revvals.split()))


_XLOG = _xs(_XL + " " + _XD, _XL_RX + "|" + _XD_RX, _XL_VAL)
# Unlike log, show prints a selected blob verbatim. Implicit ref selectors bypass _rev_kind's
# checks of explicit revisions, so they need a card where the session cannot read .git itself.
_XSHOW = " ".join(flag for flag in _XL.split() if flag not in ("--all", "--branches", "--tags", "--remotes"))
EXPOSED = {
    "status": _xs("-s --short -b --branch --porcelain --long -z --null -u --untracked-files --ignored --show-stash "
                  "--ahead-behind --no-ahead-behind --no-renames --renames",
                  r"--porcelain=v[12]|--untracked-files=(no|normal|all)|-u(no|normal|all)|"
                  r"--ignored=(traditional|matching|no)|--find-renames=\d+%?", pos="paths"),
    "log": _XLOG,
    "show": _xs(_XSHOW + " " + _XD, _XL_RX + "|" + _XD_RX),
    "diff": _xs(_XD + " --cached --staged --merge-base", _XD_RX),
    "diff-tree": _xs(_XD + " -r -t --root --no-commit-id -m -c --cc --always -v --merge-base", _XD_RX),
    "diff-index": _xs(_XD + " --cached -m --merge-base", _XD_RX),
    "diff-files": _xs(_XD + " -q -0 -1 -2 -3 --base --ours --theirs -c --cc", _XD_RX, pos="paths"),
    "reflog": _XLOG,
    "rev-list": _xs("--all --branches --tags --remotes --count --objects --objects-edge --no-object-names "
                    "--object-names --reverse --first-parent --no-merges --merges --topo-order --date-order --parents "
                    "--children --left-right --boundary --abbrev-commit --quiet --timestamp --in-commit-order",
                    r"-n?\d+|--max-count=\d+|--skip=\d+|--(since|after|until|before|author|committer|grep)=.*|"
                    r"--(max|min)-parents=\d+|--abbrev=\d+", "-n --max-count"),
    "shortlog": _xs("-s --summary -n --numbered -e --email -c --committer", r"--group=(author|committer)"),
    "blame": _xs("-l -t -s -e --show-email -f --show-name -n --show-number -p --porcelain --line-porcelain -w -M -C "
                 "--root --show-stats -c --minimal --progress --no-progress", r"-L\d+(,[+-]?\d+)?|-M\d+|-C\d+", "-L"),
    "merge-base": _xs("--all --octopus --independent --is-ancestor --fork-point"),
    "describe": _xs("--all --tags --contains --long --always --first-parent --exact-match",
                    r"--(abbrev|candidates)=\d+|--(match|exclude)=[^\n]*", "--match --exclude", pos="free"),
    "name-rev": _xs("--tags --all --name-only --no-undefined --always", r"--(refs|exclude)=[^\n]*", pos="free"),
    "show-ref": _xs("--head --heads --tags --branches -d --dereference -s --hash --abbrev --verify -q --quiet --exists",
                    r"--(hash|abbrev)=\d+", pos="free"),
    "rev-parse": _xs("--verify -q --quiet --short --abbrev-ref --symbolic --symbolic-full-name --show-toplevel "
                     "--show-prefix --show-cdup --git-dir --git-common-dir --absolute-git-dir --is-inside-work-tree "
                     "--is-inside-git-dir --is-bare-repository --is-shallow-repository --show-object-format "
                     "--all --branches --tags --remotes",
                     r"--short=\d+|--abbrev-ref=(strict|loose)|--path-format=(absolute|relative)", pos="free"),
    "ls-files": _xs("-c --cached -d --deleted -m --modified -o --others -s --stage -u --unmerged -k --killed -z "
                    "--exclude-standard --directory --no-empty-directory --full-name -t -v -f --eol --error-unmatch "
                    "--deduplicate --sparse --resolve-undo", r"--abbrev=\d+", pos="paths"),
    "ls-tree": _xs("-d -r -t -l --long -z --name-only --name-status --object-only --full-name --full-tree --abbrev",
                   r"--abbrev=\d+", pos="free"),
    "count-objects": _xs("-v --verbose -H --human-readable", pos="none"),
    "check-ignore": _xs("-q --quiet -v --verbose -n --non-matching -z", pos="paths"),
    "check-attr": _xs("-a --all --cached -z", pos="free"),
    "show-branch": _xs("-a --all -r --remotes --topo-order --date-order --current --sparse --list --independent "
                       "--merge-base --no-name --sha1-name --topics", r"--more=\d+"),
    "cherry": _xs("-v", r"--abbrev=\d+"),
    "check-ref-format": _xs("--branch --normalize --allow-onelevel --no-allow-onelevel --refspec-pattern", pos="free"),
    "version": _xs("--build-options", pos="none"),
    # writes (card-free only in a session's own project or a mounted library): names / ids / a summary out
    "add": _xs("-A --all -u --update --no-all --ignore-removal --no-ignore-removal -n --dry-run -v --verbose -N "
               "--intent-to-add --ignore-errors --refresh --ignore-missing --sparse", pos="paths"),
    "rm": _xs("--cached -r -q --quiet -n --dry-run --ignore-unmatch --sparse -f --force", pos="paths"),
    "mv": _xs("-k -n --dry-run -v --verbose --sparse", pos="paths"),
    "commit": _xs("-a --all -q --quiet --allow-empty --allow-empty-message --no-edit -s --signoff --no-signoff "
                  "--no-verify -n -i --include -o --only --dry-run --short --porcelain --branch --long -z --null "
                  "--status --no-status --reset-author --amend --no-post-rewrite",
                  r"--(message|author|date|reuse-message|fixup|squash|trailer)=[^\n]*|"
                  r"--cleanup=(strip|whitespace|verbatim|scissors|default)",
                  "-m --message --author --date -C --reuse-message --fixup --squash --trailer", pos="paths",
                  revvals="-C --reuse-message --fixup --squash"),
    "push": _xs("-u --set-upstream --tags --follow-tags --no-follow-tags --dry-run -n -q --quiet -v --verbose "
                "--porcelain --no-verify --atomic --progress --no-progress", pos="free"),
    "pull": _xs("--rebase --no-rebase --ff --no-ff --ff-only -q --quiet -v --verbose --stat --no-stat -n --autostash "
                "--no-autostash --no-edit --commit --no-commit --prune -p --tags --no-tags --progress --no-progress",
                r"--rebase=(true|false|merges)", pos="free"),
    "fetch": _xs("--all -p --prune -t --tags --no-tags -q --quiet -v --verbose --dry-run --unshallow --progress "
                 "--no-progress -P --prune-tags --multiple", r"--depth=\d+", pos="free"),
    "merge": _xs("--ff --no-ff --ff-only --no-edit --squash --no-squash --abort --continue --quit --no-commit --commit "
                 "--stat -n --no-stat --summary -q --quiet -v --verbose --log --no-log --autostash --no-autostash "
                 "--allow-unrelated-histories --no-verify",
                 r"--message=[^\n]*|--strategy=(ort|recursive|resolve|octopus|ours|subtree)|"
                 r"-s(ort|recursive|resolve|octopus|ours|subtree)", "-m --message"),
    "rebase": _xs("--continue --abort --skip --quit --autostash --no-autostash -q --quiet -v --verbose --stat -n "
                  "--no-stat --root --keep-base --update-refs --no-update-refs --no-verify --fork-point --no-fork-point",
                  r"--onto=[^\n]*", "--onto", revvals="--onto"),
    "cherry-pick": _xs("-n --no-commit -x --continue --abort --skip --quit --ff --allow-empty -s --signoff --no-edit "
                       "--rerere-autoupdate --no-rerere-autoupdate", r"--mainline=\d+|-m\d+", "-m --mainline"),
    "revert": _xs("-n --no-commit --continue --abort --skip --quit -s --signoff --no-edit --rerere-autoupdate "
                  "--no-rerere-autoupdate", r"--mainline=\d+|-m\d+", "-m --mainline"),
    "checkout": _xs("-q --quiet --detach --track -t --no-track --merge -m --ours --theirs --progress --no-progress "
                    "--ignore-other-worktrees --guess --no-guess --overlay --no-overlay -f --force",
                    "", "-b -B --orphan"),
    "switch": _xs("-q --quiet --detach -d --track -t --no-track --guess --no-guess --merge -m --progress "
                  "--no-progress --ignore-other-worktrees --discard-changes -f --force",
                  r"--(create|force-create|orphan)=[^\n]*", "-c --create -C --force-create --orphan"),
    "reset": _xs("--soft --mixed --hard --keep --merge -q --quiet -N --intent-to-add --no-refresh --refresh"),
    "restore": _xs("-S --staged -W --worktree -q --quiet --ours --theirs --merge -m --overlay --no-overlay "
                   "--ignore-unmerged --progress --no-progress", r"--source=[^\n]*", "-s --source", pos="paths",
                   revvals="-s --source"),
    "branch": _xs("-a --all -r --remotes -v -vv --verbose -l --list --show-current --no-color --no-abbrev -i "
                  "--ignore-case --no-column -t --track --no-track --unset-upstream -q --quiet -m -M -c -C -d -D "
                  "--delete -f --force",
                  r"--(contains|no-contains|merged|no-merged|points-at|set-upstream-to)=[^\n]*|--abbrev=\d+|"
                  + _XREF_SORT + "|" + _XREF_FMT,
                  "--contains --no-contains --merged --no-merged --points-at -u --set-upstream-to",
                  revvals="--contains --no-contains --merged --no-merged --points-at"),
    "tag": _xs("-l --list --no-column -i --ignore-case -a --annotate --no-sign -d --delete -n",
               r"-n\d+|--(contains|no-contains|merged|no-merged|points-at)=[^\n]*|--message=[^\n]*|"
               + _XREF_SORT + "|" + _XREF_FMT,
               "-m --message --contains --no-contains --merged --no-merged --points-at",
               revvals="--contains --no-contains --merged --no-merged --points-at"),
    "for-each-ref": _xs("--ignore-case --omit-empty", r"--count=\d+|--(contains|no-contains|merged|no-merged|points-at|"
                        r"exclude)=[^\n]*|" + _XREF_SORT + "|" + _XREF_FMT,
                        "--contains --no-contains --merged --no-merged --points-at --exclude --count", pos="free",
                        revvals="--contains --no-contains --merged --no-merged --points-at"),
    "stash list": _XLOG,
    "stash show": _xs(_XD + " -u --include-untracked --only-untracked --no-include-untracked", _XD_RX),
    "stash push": _xs("-u --include-untracked -k --keep-index --no-keep-index -q --quiet --staged -S",
                      r"--message=[^\n]*", "-m --message", pos="paths"),
    "stash save": _xs("-u --include-untracked -k --keep-index --no-keep-index -q --quiet", pos="free"),
    "stash pop": _xs("--index -q --quiet"),
    "stash apply": _xs("--index -q --quiet"),
    "stash drop": _xs("-q --quiet"),
    "stash clear": _xs(pos="none"),
    "stash branch": _xs(),
}
# subcommands with their own complete check elsewhere: grep (grep_args / grep_scope), apply (the Manager's
# _git_apply_input), worktree (_git_worktree_command), remote / symbolic-ref / ls-remote (auto_blockers)
EXPOSED_OWN = frozenset(("grep", "apply", "worktree", "remote", "symbolic-ref", "ls-remote"))


def _rev_kind(top: str, rev: str) -> bool | None:
    """A revision argument: True = a commit (or an annotated tag of one), False = another object (a tree, a
    blob, a tag of either: its content or its names relative to a subtree), None = not a revision (a path)."""
    for part in re.split(r"\.\.\.?", rev):
        part = re.sub(r"\^(!|@|-\d*)\Z", "", part.removeprefix("^"))
        if not part:
            continue   # `..B`: HEAD
        try:
            oid = _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", part, session=True, ok=(0, 1)).strip()
            if not oid:
                if ":" in part.lstrip(":") or part.startswith(":") and not part.startswith((":(", ":/", ":!", ":^")):
                    return False   # rev:path / :path that does not resolve now: never a plain path
                return None
            kind = _git(top, "cat-file", "-t", oid, session=True).strip()
            if kind == "commit":
                continue
            if kind == "tag" and _git(top, "rev-parse", "--verify", "--quiet", "--end-of-options", part + "^{commit}",
                                      session=True, ok=(0, 1)).strip():
                continue
            return False
        except GitError:
            return False
    return True


def exposed_blockers(top: str, args: list[str]) -> list[str]:
    """N6: why `args` may not run card-free where the sandbox cannot read the repository's .git ([] = it may).
    An allowlist (EXPOSED): an unknown subcommand, option or option form, a revision that is not a commit, a
    positional where none belongs - each is a reason. The caller adds auto_blockers / run_warnings on top."""
    sub, rest = _sub(args)
    if not args or args[0] != sub:
        return ["global options before the subcommand"]
    if sub in EXPOSED_OWN:
        return []
    key = sub
    if sub == "stash":
        first = next((a for a in rest if not a.startswith("-")), "")
        key = "stash " + (first if first in ("list", "show", "pop", "apply", "drop", "clear", "branch", "push", "save")
                          else "push" if not first else "?")
        if first and key != "stash ?":
            rest = rest[:rest.index(first)] + rest[rest.index(first) + 1:]
    elif sub == "reflog" and rest[:1] in (["show"], ["exists"]):
        rest = rest[1:]
    spec = EXPOSED.get(key)
    if spec is None:
        return ["git %s is not on the list that runs without a card where this session cannot read .git" % key]
    flags, rx, values, pos, revvals = spec
    why: list[str] = []
    revs: list[str] = []
    i, after = 0, False
    while i < len(rest):
        a = rest[i]
        i += 1
        if after or a == "-" or not a.startswith("-"):
            if after:
                if pos == "none":
                    why.append("argument %s" % a[:80])
                continue
            if pos == "none":
                why.append("argument %s" % a[:80])
            elif pos == "revs":
                revs.append(a)
            continue
        if a == "--":
            after = True
            continue
        if a in flags or (rx and rx.match(a)):
            if a.startswith("--") and "=" in a and a.split("=", 1)[0] in revvals:
                revs.append(a.split("=", 1)[1] or "-")
            continue
        name, eq, _v = a.partition("=")
        if a in values and i < len(rest):   # the next argument is this option's value
            if a in revvals:
                revs.append(rest[i])
            i += 1
            continue
        if not a.startswith("--") and re.fullmatch(r"-[A-Za-z]{2,}", a):   # a cluster: -am, -qa, -vv, -bnew
            ok = True
            for k, c in enumerate(a[1:], 1):
                if "-" + c in flags:
                    continue
                if "-" + c in values:
                    if k == len(a) - 1:
                        if i < len(rest):
                            if "-" + c in revvals:
                                revs.append(rest[i])
                            i += 1
                    elif "-" + c in revvals:
                        revs.append(a[k + 1:])
                    break
                ok = False
                break
            if ok:
                continue
        why.append("option %s is not on the list for git %s" % (name[:60], key))
    for r in revs:
        if r == "-" or r.startswith("-"):
            continue
        kind = _rev_kind(top, r)
        if kind is False or (kind is None and pos != "revs"):
            why.append("%s is not a commit" % r[:80])
    return why


def repo_state(top: str) -> str:
    """"merge" / "rebase" / "cherry-pick" / "revert" / "bisect" in progress, else ""."""
    try:
        gd = _git(top, "rev-parse", "--absolute-git-dir", session=True).strip()
    except GitError:
        return ""
    for name, what in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
                       ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"), ("BISECT_LOG", "bisect")):
        if os.path.exists(os.path.join(gd, name)):
            return what
    return ""


COMMIT_DIFF_MAX = 16 << 20   # what binds a commit to its approval
CARD_DIFF_MAX = 128 << 10    # what its card shows


def card_patches(patches) -> tuple[str, list[str]]:
    """The patches as a card shows them, and the files whose content it leaves out: too large for the card or not
    UTF-8. Such a file keeps its header, mode and full object ids - they identify the content the approval covers."""
    out, unshown, left = [], [], CARD_DIFF_MAX
    for patch in patches:
        size = len(patch.encode())
        if size <= left and "\ufffd" not in patch:
            left -= size
            out.append(patch)
            continue
        header, _, body = patch.partition("\n")
        unshown.append(_commit_path(header))
        meta = []
        for line in body.split("\n"):
            if not re.fullmatch(r"(?:(?:old|new|new file|deleted file) mode [0-7]{6}|index [0-9a-f]+\.\.[0-9a-f]+(?: [0-7]{6})?)", line):
                break
            meta.append(line)
        out.append("\n".join([header, *meta, "Not shown here (%d KB): verify locally before allowing.\n" % max(1, size >> 10)]))
    return "".join(out), unshown


def _commit_diff(top, *revisions, paths=(), env=None):
    # Full object ids bind the actual bytes even for a binary file or a text diff with filters.
    patch, more = _git_head(top, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
                            "--binary", "--full-index", "--no-relative", "--submodule=short",
                            "--ignore-submodules=none", "--src-prefix=a/", "--dst-prefix=b/", *revisions,
                            "--", *paths, session=True, env=env, limit=COMMIT_DIFF_MAX)
    if more:
        raise GitError("The commit's diff is larger than %d MB; commit smaller changes." % (COMMIT_DIFF_MAX >> 20))
    return patch


def _patch_set(text):
    """Match complete patches including object ids and paths, independent of diff order."""
    return frozenset(filter(None, re.split(r"(?m)(?=^diff --git )", text)))


def _index_identity(top, env=None):
    # ls-files -s omits skip-worktree, assume-unchanged and intent-to-add.
    # A private index replaces the whole file, so bind every byte we copy.
    root = (env or pinned_env(top))["GIT_DIR"]
    try:
        return _snapshot_blob(root, "index", None, "sha256")[0]
    except FileNotFoundError:
        return "(absent)"


def _check_commit_tree(top, old, new, approved, env):
    """Compare Git's immutable output to the preview, not just the working copy after it ran."""
    base = old or _git(top, "hash-object", "-t", "tree", "--stdin", input=b"").strip()
    committed = _commit_diff(top, base, new, env=env)
    if _patch_set(committed) != approved["selected"]:
        raise GitError("Commit output changed during execution; review the new content.")


def _commit_path(header):
    paths = header_paths(header) if header.startswith("diff --git ") else None
    if not paths or len(set(paths)) != 1 or "\ufffd" in paths[0]:
        raise GitError("Cannot identify a selected commit path; review locally in Git.")
    return paths[0]


def commit_preview(top: str, approved: dict, hidden) -> tuple[str, list[str], list[str]]:
    """Render only the selected patches: (text, hidden files, files too large to show). Never send a hidden hunk, even
    one the text masker would miss."""
    target = approved["target"]
    lines = ["Commit target: %s @ %s" % (target["ref"] or "(detached)", target["head"] or "(unborn)"),
             "Selected changes"]
    protected, visible = [], []
    for patch in sorted(approved["selected"]):
        header, _, body = patch.partition("\n")
        name = _commit_path(header)
        if name not in approved["protected"]:
            visible.append(patch)
            continue
        protected.append(json.dumps(name, ensure_ascii=False))
        # A Git-generated header is safe to show. Allow only version and mode
        # metadata after it, never even the beginning of a text or binary hunk.
        lines.append(header)
        for line in body.split("\n"):
            if re.fullmatch(r"(?:old|new|new file|deleted file) mode [0-7]{6}", line):
                lines.append(line)
            elif re.fullmatch(r"index (?:[0-9a-f]{40}\.\.[0-9a-f]{40}|[0-9a-f]{64}\.\.[0-9a-f]{64})(?: [0-7]{6})?", line):
                lines.append(line)
                break
            elif not line and re.fullmatch(r"old mode [0-7]{6}\nnew mode [0-7]{6}\n", body):
                # Git omits the index line for an executable-bit change.
                oid = _git(top, "rev-parse", "--verify", target["head"] + ":" + name).strip()
                lines.append("index %s..%s" % (oid, oid))
                break
            else:
                raise GitError("Cannot identify a hidden file version; review locally in Git.")
        lines.append("Hidden content: verify locally before allowing.")
    shown, unshown = card_patches(visible)
    if shown:
        lines.append(shown)
    if not approved["selected"]:
        lines.append("(none)")
    for ref, oid in approved["refs"].values():
        lines.append("Commit metadata from %s @ %s" % (ref, oid))
    for name, (_, text) in approved["sources"].items():
        lines.append("\nCommit input " + name + "\n" + text)
    return "\n".join(lines), protected, unshown


def commit_inputs(top: str, target: dict, args: list[str], hidden) -> dict:
    """The staged and tracked working trees a native commit can consume, including external message inputs."""
    if commit_target(top) != target:
        raise GitError("Checkout, branch or HEAD changed; review again.")
    base = target["head"] or _git(top, "hash-object", "-t", "tree", "--stdin", input=b"").strip()
    hidden = getattr(hidden, "refresh", lambda: hidden)()
    sources, file_args, refs = {}, {}, {}
    ref_opts = ("--reuse-message", "--reedit-message", "--fixup", "--squash")
    external = ("--file", "--template", "--pathspec-from-file") + ref_opts
    _, options = _sub(args)
    paths = []
    all_files = include = only = skip = False
    for i, opt in enumerate(options):
        if skip:
            skip = False
            continue
        if opt == "--":
            paths.extend(options[i + 1:])
            break
        if not opt.startswith("-"):
            paths.append(opt)
            continue
        flags = re.match(r"^-([ainoqsv]+)", opt)
        if flags:
            group = flags.group(1)
            all_files |= "a" in group
            include |= "i" in group
            only |= "o" in group
            opt = "-" + opt[1 + len(group):]
        if opt.startswith("--"):
            flag, eq, value = opt.partition("=")
            matches = [key for key in external if key.startswith(flag)]
            if len(matches) == 1:  # Git accepts e.g. --fil=path
                opt = matches[0] + eq + value
        if opt.startswith(("-C", "-c")) or opt.partition("=")[0] in ref_opts:
            ref = opt[2:] if not opt.startswith("--") else opt.partition("=")[2]
            if not ref and i + 1 < len(options) and "=" not in opt:
                ref = options[i + 1]
                skip = True
            if opt.startswith("--fixup"):
                ref = re.sub(r"^(amend|reword):", "", ref)
            if not ref:
                raise GitError("A commit metadata source is required.")
            oid = _git(top, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}", session=True).strip()
            refs[len(args) - len(options) + i + int(skip)] = (ref, oid)
            continue
        if opt in ("-m", "--message", "--author", "--date", "--trailer", "--cleanup"):
            skip = True
            continue
        if opt in ("--all", "--no-all"):
            all_files = opt == "--all"
        include |= opt == "--include"
        only |= opt == "--only"
        if opt in ("-F", "--file", "-t", "--template", "--pathspec-from-file") and i + 1 < len(options):
            name = options[i + 1]
            skip = True
        elif opt.startswith(("--file=", "--template=", "--pathspec-from-file=")):
            name = opt.split("=", 1)[1]
        elif opt.startswith(("-F", "-t")):
            name = opt[2:]
        else:
            continue
        if name and name != "-":
            try:
                rel = os.path.relpath(os.path.join(top, name), top)
                if hidden(rel):
                    raise GitError("Cannot use a hidden file as a commit message, template or pathspec.")
                version = common.file_version(common.safe_stat(top, rel))
                data = common.safe_read(top, rel, (128 << 10) + 1)
                if len(data) > 128 << 10 or b"\0" in data or version != common.file_version(common.safe_stat(top, rel)):
                    raise GitError("Exact commit file preview unavailable; check the input file.")
                sources[name] = (version, data.decode("utf-8"))
                file_args[len(args) - len(options) + i + int(skip)] = name
                if opt.startswith("--pathspec-from-file"):
                    paths.extend(sources[name][1].splitlines())
            except (OSError, UnicodeError, common.UnsafePath):
                raise GitError("Exact commit file preview unavailable; use a readable file in the project.") from None
    state = {}
    gd = pinned_env(top)["GIT_DIR"]
    for name in ("MERGE_HEAD", "MERGE_MODE", "MERGE_MSG", "CHERRY_PICK_HEAD", "REVERT_HEAD", "SQUASH_MSG"):
        try:
            state[name] = common.safe_read(gd, name, 1 << 20)
        except FileNotFoundError:
            pass
    # Bound the preview to the actual selection. A staged-only commit must
    # never read an unrelated hidden working file into its patch or size cap.
    if paths:
        selected = _patch_set(_commit_diff(top, base, paths=paths))
        if include:
            staged = _patch_set(_commit_diff(top, "--cached", base))
            selected |= staged - _patch_set(_commit_diff(top, "--cached", base, paths=paths))
    elif only:
        selected = frozenset()  # message-only amend
    elif all_files:
        selected = _patch_set(_commit_diff(top, base))
    else:
        selected = _patch_set(_commit_diff(top, "--cached", base))
    names = {_commit_path(p.partition("\n")[0]) for p in selected}
    return {"target": target, "sources": sources, "file_args": file_args, "refs": refs,
            "protected": frozenset(n for n in names if hidden(n)), "state": state, "selected": selected,
            "stage": _index_identity(top)}


def _private_git_env(top, gitdir, old, stage, private):
    """Isolate both the index and new objects. No transient blob belongs in the shared checkout."""
    # HEAD and refs/worktree are per-worktree, even in an unborn repository.
    common.safe_write(private, "HEAD", ((old or "ref: refs/worktree/piper-initial") + "\n").encode())
    source, index = os.path.join(gitdir, "index"), os.path.join(private, "index")
    if os.path.islink(source):
        raise GitError("Cannot replace a linked index.")
    if os.path.exists(source):
        # Git uses the index mtime to detect same-size writes in its timestamp granularity.
        shutil.copy2(source, index)
    git_common = _common_dir(top)
    objects = os.path.join(private, "objects")
    os.mkdir(objects)
    env = dict(GIT_DIR=private, GIT_WORK_TREE=top, GIT_COMMON_DIR=git_common, GIT_INDEX_FILE=index,
               GIT_OBJECT_DIRECTORY=objects, GIT_ALTERNATE_OBJECT_DIRECTORIES=_alternates([os.path.join(git_common, "objects")]))
    if _index_identity(top, env) != stage:
        raise GitError("Index changed before execution; review the new staged content.")
    return env


def _publish_objects(top, env, objects, *, revisions=False):
    """Only import the verified result, never any other objects Git created along the way."""
    if not objects:
        return
    # pack-objects creates temporary files in the private object directory.
    # Let index-pack create and publish the pack and its index on the destination
    # filesystem, only after the producer has completed successfully.
    try:
        with tempfile.TemporaryFile(dir=env["GIT_DIR"]) as pack:
            _git(top, "pack-objects", "--local", *(["--revs"] if revisions else []), "--non-empty", "--stdout",
                 env=env, session=True, input="".join(oid + "\n" for oid in objects).encode("ascii"), stdout=pack)
            if pack.tell():
                pack.seek(0)
                destination = dict(env, GIT_OBJECT_DIRECTORY=os.path.join(env["GIT_COMMON_DIR"], "objects"),
                                   GIT_ALTERNATE_OBJECT_DIRECTORIES="")
                _git(top, "index-pack", "--stdin", env=destination, session=True, stdin=pack)
    except (GitError, OSError) as exc:
        raise GitError("Object import failed before this operation updated the index or HEAD. "
                       "Check git status before retrying. %s" % exc) from exc


def session_add(top, args, hidden, target, approved, guard):
    """Stage privately, then check what Git actually read before replacing the real index."""
    actual = pinned_env(top)
    with tempfile.TemporaryDirectory() as private:
        env = _private_git_env(top, actual["GIT_DIR"], target["head"], approved["stage"], private)
        def rows():
            return set(_git(top, "ls-files", "-s", "-z", session=True, env=env).split("\0")) - {""}
        before = rows()
        with guard():
            pass
        result = session_run(top, args, hidden, env=env)
        index = env["GIT_INDEX_FILE"]
        if result["rc"] or not os.path.isfile(index):
            return result
        after = rows()
        if before == after and _index_identity(top, env) == approved["stage"]:
            return result
        # An intent-to-add entry records the empty blob, never the worktree
        # contents. Check the actual index bit instead of guessing from argv.
        def cached(flag):
            return set(_git(top, "diff", "--cached", "--name-only", "-z", "--no-renames", flag,
                            session=True, env=env).split("\0"))
        intent = cached("--ita-visible-in-index") - cached("--ita-invisible-in-index")
        empty = _git(top, "hash-object", "--stdin", input=b"").strip() if intent else None
        entries, objects = {}, set()
        for row in before | after:
            meta, _, path = row.partition("\t")
            mode, oid, stage = meta.split()
            if "\ufffd" in path:
                raise GitError("Cannot identify a staged path; review locally in Git.")
            if row in after and stage == "0":
                entries[path] = (oid, mode)
                if row not in before and mode != "160000":
                    objects.add(oid)
        for path in {row.partition("\t")[2] for row in before ^ after}:
            version = approved["versions"].get(path)
            if version is not None and version[0] != "deleted":
                if path in intent:
                    version = (empty, version[1])
                elif path in entries and version[1] in ("100644", "100755") and version[0] != entries[path][0]:
                    # The reviewed bytes remain authoritative. Git can store a
                    # different blob after clean filters or EOL normalization.
                    # Feed only the exact reviewed bytes, never reopen via Git.
                    fmt = "sha256" if len(version[0]) == 64 else "sha1"
                    with tempfile.NamedTemporaryFile(dir=private) as raw:
                        if _snapshot_blob(top, path, None, fmt, capture=raw) != version:
                            raise GitError("Staging content changed during execution; review again.")
                        raw.flush()
                        oid = _git(top, "hash-object", "--path=" + path, "--", raw.name, env=env).strip()
                    version = (oid, version[1])
                if "--chmod=+x" in args:
                    version = (version[0], "100755")
                elif "--chmod=-x" in args:
                    version = (version[0], "100644")
            if version != entries.get(path, ("deleted", "")):
                raise GitError("Staging content changed during execution; review again.")
        if staging_inputs(top, args, hidden) != approved:
            raise GitError("Staging inputs changed during execution; review again.")
        @contextmanager
        def publish():
            with guard(), _locked_index(top, actual, {}, b"", replacement=index):
                if commit_target(top) != target or _index_identity(top) != approved["stage"]:
                    raise GitError("Checkout or index changed before staging; review again.")
                _publish_objects(top, env, objects)
            yield

        _verify_head_transaction(top, actual, target, publish)
        return result


def session_commit(top: str, args: list[str], hidden, approved: dict, guard) -> dict:
    """Run native commit options on a detached, private HEAD and index. Only Git's
    prepared transaction may move the user's branch, even for -a or an amend."""
    target = approved["target"]
    def verify():
        if commit_inputs(top, target, args, hidden) != approved:
            raise GitError("Commit inputs changed; review the new checkout, index and content.")
    verify()
    actual = pinned_env(top)
    gitdir, old = actual["GIT_DIR"], target["head"]
    with tempfile.TemporaryDirectory() as private:
        env = _private_git_env(top, gitdir, old, approved["stage"], private)
        index = env["GIT_INDEX_FILE"]
        for name, data in approved["state"].items():
            common.safe_write(private, name, data)
        # Git must read the reviewed bytes, even if an editor replaces and
        # restores the original file during execution.
        command = list(args)
        for pos, (ref, oid) in approved["refs"].items():
            command[pos] = command[pos][:-len(ref)] + oid
        for pos, name in approved["file_args"].items():
            path = "input-%d" % pos
            common.safe_write(private, path, approved["sources"][name][1].encode())
            command[pos] = command[pos][:-len(name)] + os.path.join(private, path)
        with guard():
            pass
        result = session_run(top, command, hidden, env=env)
        result.pop("streams", None)
        if result["rc"] or "--dry-run" in args:
            return result
        new = _git(top, "rev-parse", "--verify", "HEAD", env=env).strip()
        if new == old:
            return result
        _check_commit_tree(top, old, new, approved, env)

        @contextmanager
        def prepared():
            verify()
            with guard():
                yield
        request = "update HEAD %s %s\n" % (new, old or "0" * len(new))
        with _locked_index(top, actual, {}, b"", replacement=index if os.path.isfile(index) else None):
            verify()
            with guard():
                _publish_objects(top, env, [new] + (["^" + old] if old else []), revisions=True)
            _git(top, "update-ref", "-m", "commit: " + _git(top, "show", "-s", "--format=%s", new).strip(),
                 "--stdin", input=request.encode("ascii"), env=actual, prepared=prepared)
        for name, data in approved["state"].items():
            if not os.path.exists(os.path.join(private, name)) and common.safe_read(gitdir, name, 1 << 20) == data:
                common.safe_unlink(gitdir, name)
        result["state"] = repo_state(top)
        return result


def _session_process(cmd, env, data, guard, *, cwd, timeout=RUN_TIMEOUT):
    # Stop and the actual process launch are ordered, without holding the
    # session lock across a slow fetch, LFS upload or merge.
    with guard():
        p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL if data is None else subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    with p:
        try:
            out, err = p.communicate(input=data, timeout=timeout)
        except BaseException:
            p.kill()
            p.communicate()
            raise
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def session_run(top: str, args: list[str], hidden, input: bytes | None = None, env: dict | None = None, *,
                guard=None, push=None) -> dict:
    """Run a confirmed git_run in the trusted root: {rc, output}. A non-zero rc (a merge
    conflict) is an answer, not an error. env: GIT_REFLOG_ACTION of a checked pull's steps (N8)."""
    if args[:1] == ["grep"]:
        args, input = grep_scope(top, args, hidden)
    elif _sub(args)[0] == "grep":   # N4: -C / -c / --no-pager before it skipped the hidden-file scope
        raise GitError(_GREP_GLOBAL)
    # no colour whatever the repository's config says (sandbox-writable): strict_filter parses plain headers
    cmd = ["git", *SAFE, "-c", "core.hooksPath=/dev/null", *NO_COLOR, *_closed(), *args]
    lfs = _run_lfs_prepush(top, args, env=env if guard else None, guard=guard, push=push)
    if lfs is not None and lfs["rc"]:
        return dict(lfs, state=repo_state(top))
    try:
        process_env = _closed_env({**os.environ, **RUN_ENV, **pinned_env(top), **(env or {})})
        r = (_session_process(cmd, process_env, input, guard, cwd=top) if guard else
             subprocess.run(cmd, cwd=top, capture_output=True, timeout=RUN_TIMEOUT, env=process_env,
                            stdin=subprocess.DEVNULL if input is None else None, input=input))
    except subprocess.TimeoutExpired:
        raise GitError("git %s timed out after %d s" % (_sub(args)[0] or args[0], RUN_TIMEOUT)) from None
    except OSError as e:
        raise GitError("git not available: %s" % e) from None
    # --relative[=<dir>]: block paths relative to a directory - no hidden rule can judge them, every block is
    # withheld (N4)
    opts = args[:args.index("--")] if "--" in args else args
    # N7 (B-N6-3): the label says why - not "a path hidden from Claude" for a visible file of a tree revision
    rel = ("paths relative to a directory can't be checked"
           if any(a == "--relative" or a.startswith("--relative=") or "diff.relative" in a.lower() for a in opts) else
           "a tree revision's paths can't be checked" if tree_revs(top, args) else "")
    label = rel or "a path hidden from Claude"
    def judged(raw: bytes) -> str:
        out = strict_filter(raw.decode("utf-8", "replace"), (lambda p: True) if rel else hidden,
                            label=label, graph="--graph" in opts)
        if "--check" in opts and _sub(args)[0] != "apply":
            out = check_filter(out, (lambda p: True) if rel else hidden, label=label)
        if args[:1] == ["remote"]:
            out = common.scrub(out)
        return out
    out = judged(r.stdout + r.stderr)
    if lfs:
        out = lfs["output"] + out
    res = {"rc": r.returncode, "output": _bounded(out), "state": repo_state(top)}
    if env:   # a checked pull's step (N8): its streams apart - pull's own output is all stdout, then all stderr
        res["streams"] = (judged(r.stdout), judged(r.stderr))
    return res


def _run_lfs_prepush(top: str, args: list[str], *, env=None, guard=None, push=None) -> dict | None:
    """git_run push under git_fail_closed (no pre-push hook): the LFS objects of what it pushes first.
    None = nothing to upload; {rc, output} otherwise (rc != 0 stops the push)."""
    sub, rest = _sub(args)
    if sub != "push" or not FAIL_CLOSED or not _lfs_repo(top):
        return None
    try:
        remote, specs, skip_upload = push["specs"] if push else _push_specs(top, args)
    except GitError as e:
        return {"rc": 1, "output": "git lfs: %s\n" % e}
    if skip_upload:
        return None
    # Matching needs the live remote advertisement. The conservative set used to
    # review hidden deletions includes unpublished branches and cannot be uploaded.
    if any(x.lstrip("+") == ":" for x in specs):
        return {"rc": 1, "output": "git lfs: cannot verify matching branches before upload. "
                "Name the branches to push explicitly. Nothing uploaded or pushed.\n"}
    refs = []
    wildcards = []
    for spec in specs or ["HEAD"]:
        src = spec.lstrip("+").split(":", 1)[0]
        if "*" in src:
            wildcards.append(spec)
        elif src:
            refs.append("HEAD" if src == "@" else src)
    if wildcards:
        # HEAD and @ are pinned separately from the review's named sources.
        refs.extend(_push_selection(top, wildcards, push["refs"] if push else _push_refs(top)))
        refs = list(dict.fromkeys(refs))
    if not refs:
        return None
    try:
        options = {"guard": guard} if guard else {}
        if env:
            options["env"] = env
            if not _config(top, "lfs.storage"):
                options["config"] = ["-c", "lfs.storage=" + os.path.join(_common_dir(top), "lfs")]
        return {"rc": 0, "output": lfs_prepush(top, remote, refs, **options)}
    except GitError as e:
        return {"rc": 1, "output": "the LFS upload before the push failed, nothing pushed: %s\n" % e}
