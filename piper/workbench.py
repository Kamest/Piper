"""The GUI workbench, part two: editor, code navigation, git
history, CI and merge requests, the dev stack, turn snapshots, diagnostics, IntelliJ, usage.

A mixin of sessions.Manager (it uses gui_project, project_hidden, hidden_for, _gl_projects,
_transcript_src, siblings ...). Everything here serves the human's GUI (9.6, 2026-10-07): a file
hidden from Claude by project_hidden(p) (policy candidates + effective hole excludes) is shown,
diffed, searched and edited like any other, and the git views show the whole repository (K12) -
only `.git` is never served. Non-Files operations retain the isolation guards (_ops_guard);
manual Files operations are independent of sandbox coverage. The working tree is sandbox-writable: reads are
symlink-safe (common.safe_*) and bounded, git runs with gitops.SAFE, --no-ext-diff --no-textconv,
never hooks.
"""
from __future__ import annotations

import contextlib
import errno
import gzip
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import stat
import threading
import time

import common
import extensions
import quietwindow
import diagnostics
import digest
import features
import github
import gitlab
import gitops
import guard
import ideamcp
import projectfs
import projects
import stackview
import symbols
import tracks
from common import audit, scrub

RAW_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
             ".webp": "image/webp", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".bmp": "image/bmp"}
RAW_MAX = 10 << 20
WRITE_MAX = 2 << 20
UPLOAD_MAX = 50 << 20   # one file dropped into the Files tree (POST /api/fs/upload, the raw bytes)
# a session's write into another checkout is confirmed on a card; these paths get a warning there
# (they run on the host without anyone starting them, or when a build does)
AUTO_RUN = {".envrc", ".vscode", ".idea", ".hole", ".husky", ".githooks", ".mvn", ".github", ".gitlab-ci.yml", ".claude"}
# the checkouts whose code the HOST runs (piperd itself, its extensions, what they name): never written from a
# session, whatever is auto-approved
INFRA_ROOTS = {os.path.realpath(x) for x in [os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."), common.SK]
               + extensions.DIRS + extensions.collect("infra_roots") if x}
BUILD_FILES = re.compile(r"(^|/)(pom\.xml|package\.json|Taskfile\.ya?ml|Makefile|build\.gradle(\.kts)?|settings\.gradle(\.kts)?"
                         r"|gradlew|mvnw|Dockerfile|docker-compose[^/]*\.ya?ml|[^/]*\.(sh|bash|zsh|py|mjs|cjs))$")
CARD_DIFF_MAX = 60_000
GUI_WITHHELD = "a .git path"   # what the GUI's git views withhold (L9) - never "hidden from Claude"
BLAME_MAX = 2 << 20
CI_TTL = 30.0
EVENT_MAX_AGE = 120.0   # older hook events are a replay (piperd restarted): no snapshot
TRASH_DIR = os.path.join(common.PIPER_HOME, "trash")   # fs_delete: never unlinked, moved here
TRASH_DAYS = 7
TRASH_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}$")
NAME_MAX = 255
TURN_FAILURES_MAX = 50   # Session.turn_failures kept for the Review lane
FSEDITS_MAX = 50   # Session.fsedits: the files a session's agent edited
EDIT_TOOLS = {"edit", "write", "multiedit", "notebookedit", "apply_patch", "applypatch"}
# Files > New scratch file (IDEA Scratches): the checkout's unversioned development/scratch, one starter per type
SCRATCH_DIR = "development/scratch"
SCRATCH_TYPES = {"sql": "-- scratch\n", "http": "GET {{host}}/\n\n###\n", "json": "{\n}\n", "yaml": "", "xml": '<?xml version="1.0" encoding="UTF-8"?>\n',
                 "md": "# Scratch\n", "java": "class Scratch {\n}\n", "sh": "#!/bin/sh\n", "properties": "", "txt": ""}


def scratch_name(taken, ext: str) -> str:
    """scratch.<ext>, else scratch_2.<ext>, scratch_3.<ext> … - the first name not in `taken` (any letter case)."""
    low = {t.lower() for t in taken}
    n = 1
    while ("scratch.%s" % ext if n == 1 else "scratch_%d.%s" % (n, ext)).lower() in low:
        n += 1
    return "scratch.%s" % ext if n == 1 else "scratch_%d.%s" % (n, ext)
_DIRFLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
# External roots in Files: a folder outside every registered project, opened by the human. Its key travels
# where a project key does (the `project` parameter / body field), but only the routes of Files resolve it
# (piperd dispatches to the ext_* methods); gui_project / projects.find - git, sessions, agent tools - never do.
EXTERNAL_PREFIX = projectfs.EXTERNAL_PREFIX
is_external_key = projectfs.is_external_key
# POST /api/fs/transfer: one copy / move, checked completely before anything is written
TRANSFER_MAX_ENTRIES = 1000        # files + folders (projectfs.MAX_LIST, what one listing shows)
TRANSFER_MAX_BYTES = 100 << 20     # all files together (ten times RAW_MAX)
EXTERNAL_FILES_SECONDS = 1.5       # quick open of an external root ($HOME, /): a time bound beside MAX_FILES


def _inside(path: str, root: str) -> bool:
    """path is root or below it (absolute, normalized; root may be "/")."""
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def copy_name(name: str, taken, is_dir: bool = False) -> str:
    """"name copy.ext", else "name copy 2.ext", "name copy 3.ext" … - the first not in `taken` (any letter case)."""
    low = {t.lower() for t in taken}
    stem, ext = (name, "") if is_dir else os.path.splitext(name)
    n = 1
    while True:
        cand = "%s copy%s%s" % (stem, "" if n == 1 else " %d" % n, ext)
        if cand.lower() not in low:
            return cand
        n += 1


def _parallel(*calls):
    """Results of independent calls run at once (git subprocesses wait in parallel); the first error is raised."""
    results, errors = [None] * len(calls), [None] * len(calls)

    def run(i):
        try:
            results[i] = calls[i]()
        except BaseException as e:   # re-raised in the caller's thread
            errors[i] = e

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(1, len(calls))]
    for t in threads:
        t.start()
    run(0)
    for t in threads:
        t.join()
    for e in errors:
        if e is not None:
            raise e
    return results



def tree_incarnation(path: str) -> str:
    """Which worktree at `path` this is: its `.git` file's identity. A worktree removed and added again under
    the same name is another one - its turns start anew (Workbench._tree_turn)."""
    try:
        st = os.lstat(os.path.join(path, ".git"))
    except OSError:
        return ""
    return "%d:%d:%d" % (st.st_dev, st.st_ino, st.st_ctime_ns)

class Workbench:
    def _wb_init(self) -> None:
        self._stack_seen: dict = {}   # stackview.stack_jobs: job id -> when it was first seen finished
        self.idea_opener = None
        self.gitlab_opener = None
        self._write_lock = threading.Lock()
        self._turn_lock = threading.Lock()
        self._review_lock = threading.RLock()
        self._reviews: dict = {}
        self._work_cache: dict = {}   # (top, path) -> stat identity, sha256 and raw blob ids of a live file
        self._live_jobs: dict = {}    # (sid, scope, n) -> the live comparison being computed
        self._live_last: dict = {}    # (sid, scope, n) -> the last live comparison (served while a new one runs)
        self._seeding: dict = {}      # sid -> the turn end whose All turns is being prepared
        self._ci_cache: dict = {}
        self._usage_cache = None
        self._diag_cache: dict = {}
        self._idea_status = None      # (time, status)
        self._idea_client = None
        self._idea_lock = threading.Lock()
        common.journal_recover()   # in-place writes of hidden files a crash interrupted

    # ------------------------------------------------------------ helpers
    def _pfile(self, key: str, rel: str):
        """(project, real project root, real relative path, full path) of one path of a project
        for the GUI; FsError (404) when it leaves the project or is `.git` - a file hidden from
        Claude is the GUI's like any other."""
        p = self.gui_project(key)
        full, base = projectfs._resolve(p["path"], str(rel or ""), guard.is_git_path)
        if not base:
            raise projectfs.FsError("a path inside the project is required")
        return p, os.path.realpath(p["path"]), base, full

    def _top(self, p: dict) -> str:
        """The trusted repository root of project p (Manager.repo_top) - never what git
        discovers from a path inside the sandbox-written tree."""
        top = self.repo_top(p["path"])
        if top is None:
            raise gitops.GitError("no trusted repository for %s: %s" % (p.get("key", p["path"]), self.repo_top_why(p["path"])))
        return top

    def _repo_hidden(self, p: dict, top: str, hidden=None):
        """`hidden(repo-relative path)` for project p: `hidden` (the project rule by default - what a
        session reads), plus everything of the repository outside the project directory (like
        Manager.hidden_for). Not for the GUI's git views (K12: only `.git` is withheld there)."""
        hidden = hidden or self.project_hidden(p)
        proj = os.path.realpath(p["path"])

        def h(rel: str) -> bool:
            r = os.path.relpath(os.path.join(top, rel), proj)
            if r == ".." or r.startswith("../"):
                return True
            return r != "." and (hidden(r) or guard.is_git_path(r))
        return h

    def _in_repo(self, p: dict, full: str) -> tuple[str, str, object]:
        """(trusted root, repo-relative path, the GUI's diff filter) of a path of project p: the
        human owns the whole repository - only `.git` is withheld (K12)."""
        top = self._top(p)
        grel = os.path.relpath(full, top)
        if grel == ".." or grel.startswith("../") or guard.is_git_path(grel):
            raise projectfs.FsError("%s is outside the repository (or .git)" % grel)
        return top, grel, guard.is_git_path

    def _same_tree(self, root: str) -> list:
        """Live project sessions whose checkout is (inside / around) this tree - or whose sandbox mounts a tree
        (inside / around) it: a sibling worktree, a library (2026-10-10, the net row's Restore into <repo>-work)."""
        out = []
        for s in list(self.sessions.values()):
            if s.kind != "project" or s.hidden:
                continue
            rs = [os.path.realpath(s.path)] + [os.path.realpath(c["root"]) for c in s.coverage or []
                                               if isinstance(c, dict) and c.get("kind") != "include"
                                               and isinstance(c.get("root"), str) and c["root"]]
            if any(r == root or root.startswith(r + os.sep) or r.startswith(root + os.sep) for r in rs):
                out.append(s)
        return out

    # ------------------------------------------------------------ files (9.7 #3 #4 #5 #6)
    def _gui_protected(self) -> tuple[list[str], set]:
        """(real paths, (st_dev, st_ino) identities) the human's GUI never reaches outside a project: Piper's
        own state, the agents' homes and what extensions name (`protected`, `forbidden` "any"). Computed once
        per request - the extension hooks run every time, so a newly protected path counts at once."""
        import sessions
        protected = [common.PIPER_HOME, common.LEGACY_HOME, os.path.join(common.REAL_HOME, ".piper"), os.path.join(common.REAL_HOME, ".config", "piper")]
        # Runtime providers may keep credentials outside PIPER_HOME. Respect the existing
        # protected/forbidden hooks; rw-only source roots remain human-readable.
        protected += [os.path.join(common.REAL_HOME, name) for name in (".hole", ".codex", ".claude")]
        protected += extensions.collect("protected", self, None)
        context = sessions.Session(kind="advisor", title="GUI file access")
        protected += [root for root, mode in extensions.collect("forbidden", self, context) if mode == "any"]
        # realpath preserves case aliases on case-insensitive filesystems, and macOS
        # firmlinks can expose the same directory under another absolute path.
        identities = set()
        for root in protected:
            try:
                info = os.stat(root)
                identities.add((info.st_dev, info.st_ino))
            except OSError:
                pass
        return [os.path.realpath(root) for root in protected if root], identities

    @staticmethod
    def _refused(full: str, guard_: tuple, ancestors: bool = True, st=None) -> str:
        """Why absolute path `full` is refused under _gui_protected() `guard_` ("" when it is not): inside a protected
        root by name, by identity of the path or (ancestors) of any directory above it, or a `.git` path.
        st: the path's own lstat when the caller has it (a listing - its parent was checked already)."""
        reals, identities = guard_
        if any(_inside(full, root) for root in reals):
            return "Refused: Piper's own state"
        if st is not None and (st.st_dev, st.st_ino) in identities:
            return "Refused: Piper's own state"
        ancestor = full
        while identities and (ancestors or st is None):
            try:
                info = os.stat(ancestor)
                if (info.st_dev, info.st_ino) in identities:
                    return "Refused: Piper's own state"
            except OSError:
                pass
            parent = os.path.dirname(ancestor)
            if parent == ancestor or not ancestors:
                break
            ancestor = parent
        if guard.is_git_path(full):
            return "Refused: a .git path"
        return ""

    def fs_target(self, path: str) -> dict:
        """Resolve an explicit human GUI path without widening any agent's project access.
        `~/…` is this computer's home (an agent prints its paths so; the client cannot know the home of a server)."""
        if isinstance(path, str) and path.startswith("~/"):
            path = os.path.expanduser("~") + path[1:]
        if not isinstance(path, str) or not os.path.isabs(path) or "\0" in path:
            raise projectfs.FsError("an absolute path is required")
        full = os.path.realpath(path)
        import sessions
        why = self._refused(full, self._gui_protected())
        if why:
            raise projectfs.FsError(why)
        try:
            st = os.stat(full)
        except FileNotFoundError:
            return {"path": full, "kind": "missing"}
        except PermissionError:
            raise projectfs.FsError("No permission") from None
        kind = "dir" if stat.S_ISDIR(st.st_mode) else "file" if stat.S_ISREG(st.st_mode) else "unsupported"
        # Native launch is deliberately unavailable: Launch Services can execute non-executable
        # document/package types, and a checked path can change before a default app opens it.
        # Finder reveal and drag-out remain separate explicit human actions.
        out = {"path": full, "kind": kind, "external": True, "link": path != full, "openable": False}
        if kind == "file":
            out["size"] = st.st_size
        # Prefer the deepest registered checkout, including an already registered worktree.
        # One inventory per request: a gui_project() per session re-read projects.json, its globs and every
        # realpath, so with hundreds of sessions a right-click or a drag-out waited seconds (latency budget).
        known = projects.load(sessions.PROJECT_PATH)
        candidates = list(known.values())
        for key in {s.project for s in self.sessions.values() if s.kind == "project" and s.project}:
            base, at, name = key.partition("@")
            # a key outside the inventory (an old session's removed project) is skipped: find() would re-run
            # the whole discovery for it on every call
            if key not in known and at and base in known:
                p = projects.worktree(known[base], name)
                if p:
                    candidates.append(p)
        for p in sorted(candidates, key=lambda p: len(os.path.realpath(p["path"])), reverse=True):
            root = os.path.realpath(p["path"])
            if full == root or full.startswith(root + os.sep):
                out.update(project=p["key"], relative=os.path.relpath(full, root), external=False)
                break
        return out

    def _external_target(self, path: str, root: str = "") -> dict:
        """Validate every GUI-only navigation/download, including the selected folder boundary."""
        target = self.fs_target(path)
        if target["kind"] == "missing":
            raise projectfs.FsError("File or folder no longer exists")
        if root:
            base = self.fs_target(root)
            if base["kind"] != "dir" or not base["external"]:
                raise projectfs.FsError("an external folder is required")
            if os.path.commonpath((base["path"], target["path"])) != base["path"]:
                raise projectfs.FsError("path leaves the selected folder")
            target["root"] = base["path"]
        elif not target.get("external"):
            raise projectfs.FsError("an external file or folder is required")
        if target["kind"] not in ("file", "dir"):
            raise projectfs.FsError("a regular file or folder is required")
        return target

    def fs_external(self, path: str, root: str = "") -> dict:
        """Read-only human browsing, never project registration or an agent filesystem grant."""
        target = self._external_target(path, root)
        full = target["path"]
        if target["kind"] == "dir":
            base = target.get("root", full)
            try:
                names = common.safe_listdir(os.path.sep, full.lstrip(os.path.sep))
            except OSError:
                raise projectfs.FsError("No permission or path changed while opening") from None
            entries = []
            # Bound inspected candidates as well as returned rows: a directory full
            # of refused links must not cause an unbounded series of guard/stat calls.
            for name in sorted(names)[:projectfs.MAX_LIST]:
                try:
                    child = self._external_target(os.path.join(full, name), base)
                except (projectfs.FsError, OSError):
                    continue
                entries.append({"name": name, "path": child["path"], "kind": child["kind"],
                                "openable": bool(child.get("openable")), "size": child.get("size")})
            entries.sort(key=lambda entry: (entry["kind"] != "dir", entry["name"].casefold(), entry["name"]))
            return {"path": full, "root": base, "kind": "dir", "external": True,
                    "entries": entries, "truncated": len(names) > projectfs.MAX_LIST}
        # Start at the filesystem root and walk every component with O_NOFOLLOW. Re-resolving
        # the parent here would follow a directory swapped to a symlink after fs_target.
        try:
            info = common.safe_stat(os.path.sep, full.lstrip(os.path.sep))
            out = {"path": full, "root": target.get("root", ""), "kind": "file", "external": True,
                   "size": info.st_size, "openable": bool(target.get("openable")),
                   "downloadable": info.st_size <= RAW_MAX, "preview": "download"}
            ext = os.path.splitext(full)[1].lower()
            if ext in RAW_TYPES and info.st_size <= RAW_MAX:
                return dict(out, preview="image", mime=RAW_TYPES[ext])
            if info.st_size > projectfs.MAX_READ or ext in (".pdf", ".zip", ".gz", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"):
                return out
            raw = common.safe_read(os.path.sep, full.lstrip(os.path.sep), projectfs.MAX_READ + 1)
        except OSError:
            raise projectfs.FsError("No permission or path changed while opening") from None
        if len(raw) > projectfs.MAX_READ:
            return out
        try:
            lines = projectfs.split_lines(projectfs.editable_text(raw, full))
        except projectfs.Binary:
            return out
        eol, final = projectfs.eol_info(raw)
        audit({"event": "gui-external-open", "path": full})
        return dict(out, preview="text", total_lines=len(lines), offset=0,
                    lines=["%d\t%s" % (i + 1, line) for i, line in enumerate(lines)], eol=eol, final_newline=final)

    def fs_external_download(self, path: str, root: str = "") -> tuple[str, bytes]:
        """The same bounded artifact/image transport as project Files, with external guards."""
        target = self._external_target(path, root)
        if target["kind"] != "file":
            raise projectfs.FsError("a regular file is required")
        full = target["path"]
        try:
            if common.safe_stat(os.path.sep, full.lstrip(os.path.sep)).st_size > RAW_MAX:
                raise projectfs.TooLarge("artifact is larger than 10 MiB")
            data = common.safe_read(os.path.sep, full.lstrip(os.path.sep), RAW_MAX + 1)
        except OSError:
            raise projectfs.FsError("No permission or path changed while opening") from None
        if len(data) > RAW_MAX:
            raise projectfs.TooLarge("artifact is larger than 10 MiB")
        return RAW_TYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream"), data

    # ------------------------------------------------------------ external roots in Files
    # A folder outside every registered project, opened in Files like a project (key "external:<absolute
    # folder path>", EXTERNAL_PREFIX). The human's GUI only: piperd dispatches the key of the Files routes here
    # behind the full GUI token; gui_project / projects.find (git, sessions, policy, agent tools) never know it,
    # so it is never a project, a session's path or an agent grant. Every operation re-checks the resolved
    # path(s) - and for a folder every entry - against _gui_protected() by name and by identity (Piper's state, the
    # agents' homes, extension `protected` / `forbidden`, `.git`), and does its I/O without following a link
    # (common.safe_*, _ops_dir). No hidden rule, git, marks or search here. A path inside a registered project
    # or a live session's checkout is read like any other, but never changed through an external root
    # (_ext_unowned): the project's own rules apply there - the GUI opens it in that project.
    def _ext_root(self, key: str) -> tuple[str, str, tuple]:
        """(canonical key, real root, _gui_protected()) of an external root key; FsError (404) otherwise."""
        if not is_external_key(key):
            raise projectfs.FsError("an external folder key is required")
        target = self.fs_target(key[len(EXTERNAL_PREFIX):])
        if target["kind"] != "dir":
            raise projectfs.FsError("an existing external folder is required")
        if not target.get("external"):
            raise projectfs.FsError("%s belongs to project %s - open it there" % (target["path"], target.get("project")))
        return EXTERNAL_PREFIX + target["path"], target["path"], self._gui_protected()

    def _ext_resolve(self, root: str, rel, g: tuple) -> tuple[str, str]:
        """(real full path, real path relative to root) of `rel` in an external root - like projectfs._resolve
        (a link may point anywhere inside the root), plus the protected check; root may be "/"."""
        rel = str(rel or ".").strip()
        if rel.startswith("/") or "\0" in rel or ".." in rel.replace("\\", "/").split("/"):
            raise projectfs.FsError("path must be relative to the folder, without '..'")
        if os.path.normpath(rel) != "." and guard.is_git_path(os.path.normpath(rel)):
            raise projectfs.FsError("Refused: a .git path")
        full = os.path.realpath(os.path.join(root, rel))
        if not _inside(full, root):
            raise projectfs.FsError("%s leaves the folder" % rel)
        why = self._refused(full, g)
        if why:
            raise projectfs.FsError(why)
        return full, "" if full == root else os.path.relpath(full, root)

    @staticmethod
    def _ext_holds(full: str, g: tuple) -> None:
        """A folder operation: refused when a protected root lies below `full` by name (_ext_tree checks identities)."""
        if any(_inside(r, full) and r != full for r in g[0]):
            raise projectfs.FsError("Refused: %s holds Piper's own state" % full)

    def _ext_owners(self) -> tuple[list[tuple[str, str]], dict]:
        """([(key, real path)], {(st_dev, st_ino): key}) of every registered project and live project session."""
        import sessions
        roots = [(p["key"], os.path.realpath(p["path"])) for p in projects.load(sessions.PROJECT_PATH).values()]
        roots += [(s.project, os.path.realpath(s.path)) for s in list(self.sessions.values())
                  if s.kind == "project" and s.path]
        ids = {}
        for key, path in roots:
            try:
                st = os.stat(path)
                ids[(st.st_dev, st.st_ino)] = key
            except OSError:
                pass
        return roots, ids

    def _ext_unowned(self, full: str, owners: tuple, tree: bool = False) -> None:
        """A change through an external root never reaches a project's checkout - by name or by identity of a
        directory above (a case alias, a firmlink); tree (a folder moved or deleted): nor holds one by name
        (_ext_tree checks identities inside)."""
        roots, ids = owners
        for key, path in roots:
            if _inside(full, path):
                raise ValueError("%s is inside project %s - change it there" % (full, key))
            if tree and _inside(path, full):
                raise ValueError("%s holds project %s - not changed from outside it" % (full, key))
        ancestor = full
        while ids:
            try:
                st = os.stat(ancestor)
                if (st.st_dev, st.st_ino) in ids:
                    raise ValueError("%s is inside project %s - change it there" % (full, ids[(st.st_dev, st.st_ino)]))
            except OSError:
                pass
            parent = os.path.dirname(ancestor)
            if parent == ancestor:
                break
            ancestor = parent

    def _ext_tree(self, dfd: int, name: str, full: str, g: tuple, owners: tuple | None = None, *,
                  transfer: bool = False) -> tuple[list[tuple[str, str, int, int]], int]:
        """([(path below the folder, "dir"|"file"|"link", size, mode)], bytes of the files) of folder `name` of dfd
        (absolute path `full`), top-down: a folder before its entries. Refused: a `.git` entry, a protected entry (by
        name or identity), a project's checkout (owners: by identity), more than MAX_FILES entries; transfer: anything
        but a regular file or folder (a link is never followed), more than TRANSFER_MAX_ENTRIES / _BYTES."""
        limit = TRANSFER_MAX_ENTRIES if transfer else projectfs.MAX_FILES
        reals, ids = g
        pids = owners[1] if owners else {}
        out, total = [], 0

        def unreadable(e: OSError):   # fail closed: a folder that cannot be listed cannot be checked (or copied)
            raise ValueError("%s: a folder inside cannot be read (%s: %s) - nothing was changed" % (
                full, e.filename, e.strerror or e)) from None
        for dirpath, dirnames, filenames, dirfd in os.fwalk(name, dir_fd=dfd, follow_symlinks=False, onerror=unreadable):
            sub = os.path.relpath(dirpath, name)
            sub = "" if sub == "." else sub + "/"
            here = os.fstat(dirfd)
            if (here.st_dev, here.st_ino) in ids:
                raise projectfs.FsError("Refused: %s holds Piper's own state" % full)
            if (here.st_dev, here.st_ino) in pids:
                raise ValueError("%s holds project %s - not changed from outside it" % (full, pids[(here.st_dev, here.st_ino)]))
            for e in sorted(dirnames) + sorted(filenames):
                path = sub + e
                if len(out) >= limit:
                    raise ValueError("%s holds more than %d files and folders - %s" % (
                        full, limit, "too many to copy or move here" if transfer else "too many to check"))
                if e.lower() == ".git":
                    raise projectfs.FsError("%s contains a .git entry (%s)" % (full, path))
                st = os.stat(e, dir_fd=dirfd, follow_symlinks=False)
                if (st.st_dev, st.st_ino) in ids or any(_inside(os.path.join(full, path), r) for r in reals):
                    raise projectfs.FsError("Refused: %s holds Piper's own state" % full)
                kind = "dir" if stat.S_ISDIR(st.st_mode) else "file" if stat.S_ISREG(st.st_mode) else \
                    "link" if stat.S_ISLNK(st.st_mode) else ""
                if transfer and kind not in ("dir", "file"):
                    raise ValueError("%s is a %s - only regular files and folders are copied or moved; nothing was "
                                     "written" % (os.path.join(full, path), "symbolic link" if kind == "link" else "special file"))
                if not kind:
                    raise ValueError("%s is not a regular file, directory or symbolic link" % os.path.join(full, path))
                if kind == "file":
                    total += st.st_size
                    if transfer and total > TRANSFER_MAX_BYTES:
                        raise ValueError("%s holds more than %d MiB - too much to copy or move here; nothing was written"
                                         % (full, TRANSFER_MAX_BYTES >> 20))
                out.append((path, kind, st.st_size, st.st_mode))
        return out, total

    def ext_fs(self, key: str, op: str, args: dict) -> dict:
        """GET /api/fs/list|read|files|grep of an external root, in the shapes of Manager.fs (+ `external`, `key`, the
        canonical root key, `root`): nothing is hidden from Claude here (`hidden` false, `policy_unreadable` false).
        list: protected entries, `.git` and links leaving the root are left out (MAX_LIST names inspected);
        read: + sha, eol (the lock of ext_write); files: quick open within the root, bounded by MAX_FILES and
        EXTERNAL_FILES_SECONDS (`truncated`); grep: refused - no project search outside a project."""
        key, root, g = self._ext_root(key)
        flag = {"policy_unreadable": False, "external": True, "key": key, "root": root}
        if op == "list":
            full, base = self._ext_resolve(root, args.get("path"), g)
            try:
                fd = common._open_dir(root, common._parts(base))
            except OSError:
                raise projectfs.FsError("%s is not a folder (or cannot be opened)" % (base or ".")) from None
            entries = []
            try:
                names = sorted(os.listdir(fd))
                for name in names[:projectfs.MAX_LIST]:   # inspected candidates are bounded too
                    if name.lower() == ".git":
                        continue
                    try:
                        lst = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    except OSError:
                        continue
                    child, link = os.path.join(full, name), stat.S_ISLNK(lst.st_mode)
                    if link:   # shown when it stays inside the root and is not protected, as in a project
                        real = os.path.realpath(child)
                        if not _inside(real, root) or self._refused(real, g):
                            continue
                        try:
                            st = os.stat(real)
                        except OSError:
                            continue
                    else:
                        if self._refused(child, g, ancestors=False, st=lst):
                            continue
                        st = lst
                    kind = "dir" if stat.S_ISDIR(st.st_mode) else "file" if stat.S_ISREG(st.st_mode) else None
                    if kind is None:
                        continue
                    entries.append({"name": name, "type": kind, "size": st.st_size if kind == "file" else None,
                                    "link": link, "hidden": False, "noise": projectfs.is_noise(name)})
            except OSError:
                raise projectfs.FsError("%s cannot be listed" % (base or ".")) from None
            finally:
                os.close(fd)
            return dict(flag, path=base or ".", entries=entries, truncated=len(names) > projectfs.MAX_LIST)
        if op == "read":
            full, rel, st = self._ext_file(root, args.get("path"), g)
            if st.st_size > projectfs.MAX_READ:
                raise projectfs.TooLarge("%s is larger than 2 MiB (%d bytes) - not opened" % (rel, st.st_size))
            try:
                raw = common.with_dataless_retry(common.safe_read, root, rel, projectfs.MAX_READ + 1)
            except OSError as e:
                raise projectfs.FsError("%s cannot be read: %s" % (rel, e)) from None
            if len(raw) > projectfs.MAX_READ:
                raise projectfs.TooLarge("%s is larger than 2 MiB - not opened" % rel)
            lines = projectfs.split_lines(projectfs.editable_text(raw, rel))
            offset = max(0, gitlab._whole(args.get("offset") or 0, "offset"))
            limit = max(1, min(gitlab._whole(args.get("limit") or 5000, "limit"), 5000))
            eol, final = projectfs.eol_info(raw)
            if not offset:
                audit({"event": "gui-external-open", "path": full})
            return dict(flag, path=rel, total_lines=len(lines), offset=offset,
                        lines=["%d\t%s" % (offset + i + 1, line) for i, line in enumerate(lines[offset:offset + limit])],
                        sha=hashlib.sha256(raw).hexdigest(), eol=eol, final_newline=final, hidden=False)
        if op == "files":
            every = str(args.get("all") or "0") == "1"
            deadline = time.monotonic() + EXTERNAL_FILES_SECONDS
            out, links, truncated = [], 0, False
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                drel = os.path.relpath(dirpath, root)
                drel = "" if drel == "." else drel
                keep = []
                for d in sorted(dirnames):
                    p = os.path.join(dirpath, d)
                    if d.lower() == ".git" or (not every and d in projectfs.NOISE):
                        continue
                    try:
                        lst = os.lstat(p)
                    except OSError:
                        continue
                    if not self._refused(p, g, ancestors=False, st=lst):
                        keep.append(d)
                dirnames[:] = keep
                for fn in sorted(filenames):
                    p = os.path.join(dirpath, fn)
                    if fn.lower() == ".git" or (not every and fn in projectfs.NOISE) or any(_inside(p, r) for r in g[0]):
                        continue
                    if os.path.islink(p):
                        links += 1
                        continue
                    out.append(os.path.join(drel, fn) if drel else fn)
                    if len(out) >= projectfs.MAX_FILES:
                        truncated = True
                        break
                if truncated or time.monotonic() > deadline:
                    truncated = True
                    break
            return dict(flag, files=out, truncated=truncated, skipped_links=links, hidden=[])
        if op == "grep":
            raise ValueError("search is available inside a project only, not in a folder outside the projects")
        raise ValueError("unknown fs operation %r" % op)

    def _ext_file(self, root: str, path, g: tuple) -> tuple[str, str, os.stat_result]:
        """(full, rel, lstat) of an existing regular file of an external root, reached without following a link."""
        full, rel = self._ext_resolve(root, path, g)
        if not rel:
            raise projectfs.FsError("a file path is required")
        try:
            return full, rel, common.safe_stat(root, rel)
        except FileNotFoundError:
            raise projectfs.FsError("%s does not exist" % rel) from None
        except OSError:
            raise projectfs.FsError("%s is not a regular file (or cannot be opened)" % rel) from None

    def ext_raw(self, key: str, path: str) -> tuple[str, bytes]:
        """GET /api/fs/raw of an external root: fs_raw's image types and bound."""
        _, root, g = self._ext_root(key)
        _, rel, st = self._ext_file(root, path, g)
        ctype = RAW_TYPES.get(os.path.splitext(rel)[1].lower())
        if ctype is None:
            raise ValueError("%s is not an image (png jpg gif webp svg ico bmp)" % path)
        if st.st_size > RAW_MAX:
            raise ValueError("%s is larger than 10 MiB" % path)
        data = common.with_dataless_retry(common.safe_read, root, rel, RAW_MAX + 1)
        if len(data) > RAW_MAX:
            raise ValueError("%s is larger than 10 MiB" % path)
        return ctype, data

    def ext_download(self, key: str, path: str) -> bytes:
        """GET /api/fs/download of an external root: fs_download's bound."""
        _, root, g = self._ext_root(key)
        _, rel, st = self._ext_file(root, path, g)
        if st.st_size > RAW_MAX:
            raise projectfs.TooLarge("artifact is larger than 10 MiB")
        data = common.with_dataless_retry(common.safe_read, root, rel, RAW_MAX + 1)
        if len(data) > RAW_MAX:
            raise projectfs.TooLarge("artifact is larger than 10 MiB")
        return data

    def ext_write(self, key: str, path: str, text: str, sha: str) -> dict:
        """POST /api/fs/write of an external root: fs_write's rules (an existing regular file, no link, the sha
        lock, its line endings and mode) - replaced atomically, no hidden rule, no session checks."""
        key, root, g = self._ext_root(key)
        if not isinstance(text, str):
            raise ValueError("text is required")
        if not isinstance(sha, str) or not re.match(r"^[0-9a-fA-F]{64}$", sha):
            raise ValueError("sha must be the sha256 (64 hex digits) of the file as it was read")
        if len(text) > WRITE_MAX:
            raise projectfs.TooLarge("text larger than 2 MiB")
        full, rel = self._ext_resolve(root, path, g)
        if not rel:
            raise projectfs.FsError("a file path is required")
        if os.path.normpath(str(path)) != rel:
            raise projectfs.Unsupported("%s goes through a symbolic link - edit the file it points to" % path)
        self._ext_unowned(full, self._ext_owners())
        with self._write_lock:
            try:
                st = common.safe_stat(root, rel)
            except FileNotFoundError:
                raise projectfs.Gone("%s does not exist (the GUI edits existing files only)" % path) from None
            if not st.st_mode & 0o222:
                raise projectfs.Unsupported("%s is read-only - change its permissions or use Save as" % path)
            if st.st_size > WRITE_MAX:
                raise projectfs.TooLarge("%s is larger than 2 MiB" % path)
            cur = common.with_dataless_retry(common.safe_read, root, rel, WRITE_MAX + 1)
            if hashlib.sha256(cur).hexdigest() != sha.lower():
                raise projectfs.WriteConflict("%s changed since you opened it - reload it" % path)
            projectfs.editable_text(cur, rel)
            eol, final = projectfs.eol_info(cur)
            body = text.replace("\r\n", "\n") + ("\n" if final else "")
            data = (body.replace("\n", "\r\n") if eol == "\r\n" else body).encode("utf-8")
            if len(data) > WRITE_MAX:
                raise projectfs.TooLarge("text larger than 2 MiB")
            try:
                common.safe_write(root, rel, data, mode=st.st_mode & 0o7777, exact_mode=True, expected=st)
            except common.NotPinned as exc:
                raise projectfs.WriteConflict("%s changed during save - reload it" % path) from exc
        audit({"event": "gui-external-write", "root": root, "path": rel, "bytes": len(data)})
        return {"sha": hashlib.sha256(data).hexdigest(), "total_lines": len(projectfs.split_lines(body))}

    def _ext_target(self, root: str, path, g: tuple, owners: tuple, tree: bool = False) -> tuple[list[str], str, str]:
        """(parts, rel, full) of a path an operation creates, moves or removes in an external root: spelled
        exactly (_ops_parts), not protected, not a project's (_ext_unowned); tree: nor holding either by name."""
        parts = self._ops_parts(path, guard.is_git_path)
        rel = "/".join(parts)
        full = os.path.join(root, rel)
        why = self._refused(full, g) or self._refused(os.path.realpath(full), g)   # the I/O never follows a link
        if why:
            raise projectfs.FsError(why)
        if tree:
            self._ext_holds(full, g)
        self._ext_unowned(full, owners, tree=tree)
        return parts, rel, full

    def ext_create(self, key: str, path: str, kind: str, text: str | None = None) -> dict:
        """POST /api/fs/create of an external root: fs_create's rules, never over an existing path."""
        key, root, g = self._ext_root(key)
        if kind not in ("file", "dir"):
            raise ValueError("kind must be file or dir")
        if text is not None and (kind != "file" or not isinstance(text, str)):
            raise ValueError("text must be a string (files only)")
        data = (text or "").encode("utf-8")
        if len(data) > WRITE_MAX:
            raise ValueError("text larger than 2 MiB")
        parts, rel, _ = self._ext_target(root, path, g, self._ext_owners())
        with self._write_lock:
            dfd = self._ops_dir(root, parts[:-1])
            try:
                if self._ops_lstat(dfd, parts[-1]) is not None:
                    raise ValueError("%s already exists" % rel)
                try:
                    if kind == "dir":
                        os.mkdir(parts[-1], 0o755, dir_fd=dfd)
                    else:
                        common.safe_write(root, rel, data, create=True)
                except FileExistsError:
                    raise ValueError("%s already exists" % rel) from None
            finally:
                os.close(dfd)
        audit({"event": "gui-external-create", "root": root, "path": rel, "kind": kind})
        out = {"path": rel}
        if kind == "file":
            out["sha"] = hashlib.sha256(data).hexdigest()
        return out

    def ext_rename(self, key: str, src: str, dst: str) -> dict:
        """POST /api/fs/rename inside one external root: fs_rename's rules; both ends and, for a folder, every
        entry are checked (_ext_tree)."""
        key, root, g = self._ext_root(key)
        owners = self._ext_owners()
        sp, srel, sfull = self._ext_target(root, src, g, owners, tree=True)
        dp, drel, _ = self._ext_target(root, dst, g, owners, tree=True)
        if srel == drel:
            raise ValueError("the new name is the same")
        if drel.startswith(srel + "/"):
            raise ValueError("%s cannot move into itself" % srel)
        with self._write_lock:
            sfd = self._ops_dir(root, sp[:-1])
            try:
                dfd = self._ops_dir(root, dp[:-1])
                try:
                    if sp[-1] not in os.listdir(sfd):
                        raise projectfs.FsError("%s does not exist" % srel)
                    st = os.stat(sp[-1], dir_fd=sfd, follow_symlinks=False)
                    link = stat.S_ISLNK(st.st_mode)
                    have = self._ops_lstat(dfd, dp[-1])
                    if have is not None and not os.path.samestat(have, st):
                        raise ValueError("%s already exists" % drel)
                    is_dir = stat.S_ISDIR(st.st_mode)
                    if is_dir:
                        self._ext_tree(sfd, sp[-1], sfull, g, owners)
                    elif not (stat.S_ISREG(st.st_mode) or link):
                        raise ValueError("%s is not a regular file, directory or symbolic link" % srel)
                    try:
                        # The OS distinguishes a change of case from another hard link.
                        common.rename_exclusive(sfd, sp[-1], dfd, dp[-1])
                    except FileExistsError:
                        raise ValueError("%s already exists" % drel) from None
                finally:
                    os.close(dfd)
            finally:
                os.close(sfd)
        audit({"event": "gui-external-rename", "root": root, "from": srel, "to": drel})
        return {"from": srel, "to": drel}

    @staticmethod
    def _trash_device(dfd: int, rel: str) -> None:
        """Delete only moves into the trash: refused up front when the entry's folder is on another volume."""
        os.makedirs(TRASH_DIR, mode=0o700, exist_ok=True)
        if os.fstat(dfd).st_dev != os.stat(TRASH_DIR).st_dev:
            raise ValueError("%s is on another volume than %s - Piper cannot move it to its trash, so it does not "
                             "delete or move it" % (rel, TRASH_DIR))

    def ext_delete(self, key: str, path: str) -> dict:
        """POST /api/fs/delete of an external root: into $PIPER_HOME/trash like fs_delete (restorable, never
        unlinked); a folder is checked entry by entry (_ext_tree), another volume is refused before anything moves."""
        key, root, g = self._ext_root(key)
        owners = self._ext_owners()
        parts, rel, full = self._ext_target(root, path, g, owners, tree=True)
        self._trash_prune()
        tid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
        tdir = os.path.join(TRASH_DIR, tid)
        with self._write_lock:
            dfd = self._ops_dir(root, parts[:-1])
            try:
                if parts[-1] not in os.listdir(dfd):
                    raise projectfs.FsError("%s does not exist" % rel)
                st = os.stat(parts[-1], dir_fd=dfd, follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    self._ext_tree(dfd, parts[-1], full, g, owners)
                elif not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                    raise ValueError("%s is not a regular file, directory or symbolic link" % rel)
                self._trash_device(dfd, rel)
                os.mkdir(tdir, 0o700)
                try:
                    os.rename(parts[-1], os.path.join(tdir, "item"), src_dir_fd=dfd)
                except OSError as e:
                    shutil.rmtree(tdir, ignore_errors=True)
                    if e.errno == errno.EXDEV:
                        raise ValueError("%s is on another volume than %s - not moved to the trash"
                                         % (rel, TRASH_DIR)) from None
                    raise
                common.write_json(os.path.join(tdir, "meta.json"),
                                  {"project": key, "path": rel, "at": time.time(), "external": True,
                                   "kind": "dir" if stat.S_ISDIR(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode) else "file"})
            finally:
                os.close(dfd)
        audit({"event": "gui-external-delete", "root": root, "path": rel, "trash": tid})
        return {"trash": tid}

    def ext_restore(self, key: str, trash: str, replace: bool = False) -> dict:
        """POST /api/fs/restore of an external root: the entry its ext_delete trashed, back where it was when that
        is free and still allowed (protected, project and spelling checks run again)."""
        key, root, g = self._ext_root(key)
        if replace:
            raise ValueError("restoring over an existing file is available inside a project only")
        if not isinstance(trash, str) or not TRASH_ID.match(trash):
            raise projectfs.FsError("unknown trash entry")
        tdir = os.path.join(TRASH_DIR, trash)
        meta = common.read_json(os.path.join(tdir, "meta.json"), None) if os.path.isdir(tdir) else None
        if not isinstance(meta, dict) or meta.get("project") != key or not os.path.lexists(os.path.join(tdir, "item")):
            raise projectfs.FsError("unknown trash entry")
        parts, rel, _ = self._ext_target(root, meta.get("path"), g, self._ext_owners(), tree=True)
        with self._write_lock:
            dfd = self._ops_dir(root, parts[:-1])
            try:
                if self._ops_lstat(dfd, parts[-1]) is not None:
                    raise ValueError("%s exists again - rename or delete it first" % rel)
                tfd = os.open(tdir, _DIRFLAGS)
                try:
                    st = os.stat("item", dir_fd=tfd, follow_symlinks=False)
                    if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                        raise ValueError("the trash entry is not a regular file, directory or symbolic link")
                    try:
                        common.rename_exclusive(tfd, "item", dfd, parts[-1])
                    except FileExistsError:
                        raise ValueError("%s exists again - rename or delete it first" % rel) from None
                    except OSError as e:
                        if e.errno == errno.EXDEV:
                            raise ValueError("the trash is on another volume than %s" % rel) from None
                        raise
                finally:
                    os.close(tfd)
            finally:
                os.close(dfd)
        shutil.rmtree(tdir, ignore_errors=True)
        audit({"event": "gui-external-restore", "root": root, "path": rel, "trash": trash})
        return {"path": rel}

    # ------------------------------------------------------------ transfer between Files roots
    def _files_end(self, key) -> dict:
        """One end of a transfer: an external root, or a project under its own rules (gui_project)."""
        key = str(key or "")
        if is_external_key(key):
            key, root, _ = self._ext_root(key)
            return {"key": key, "root": root, "p": None}
        p = self.gui_project(key)
        return {"key": p["key"], "root": os.path.realpath(p["path"]), "p": p}

    def _end_delete(self, end: dict, rel: str) -> str:
        return (self.ext_delete(end["key"], rel) if end["p"] is None else self.fs_delete(end["key"], rel))["trash"]

    def _end_restore(self, end: dict, trash: str) -> None:
        if end["p"] is None:
            self.ext_restore(end["key"], trash)
        else:
            self.fs_restore(end["key"], trash)

    @staticmethod
    def _open_below(fd: int, segs) -> int:
        """A new directory fd of fd/segs, never through a link."""
        cur = os.dup(fd)
        try:
            for seg in segs:
                nfd = os.open(seg, _DIRFLAGS, dir_fd=cur)
                os.close(cur)
                cur = nfd
        except BaseException:
            os.close(cur)
            raise
        return cur

    @staticmethod
    def _copy_file(sfd: int, sname: str, dfd: int, dname: str, size: int, mode: int, made: list, where: list) -> None:
        """Copy one regular file (O_NOFOLLOW both sides, a new name only) and verify what landed: the same size and
        sha256 as what was read; refused when the source changed since it was checked."""
        try:
            fd = os.open(sname, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=sfd)
        except OSError as e:
            raise ValueError("%s cannot be read (%s) - nothing kept" % (sname, e.strerror or e)) from None
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size != size:
                raise ValueError("%s changed while it was copied - nothing kept" % sname)
            out = os.open(dname, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
            made.append((where, dname, False))
            h, n = hashlib.sha256(), 0
            try:
                while True:
                    b = os.read(fd, 1 << 20)
                    if not b:
                        break
                    n += len(b)
                    if n > size:
                        raise ValueError("%s changed while it was copied - nothing kept" % sname)
                    h.update(b)
                    common._write_all(out, b)
                if n != size:
                    raise ValueError("%s changed while it was copied - nothing kept" % sname)
                os.fchmod(out, mode & 0o777)
                os.fsync(out)
            finally:
                os.close(out)
        finally:
            os.close(fd)
        vfd = os.open(dname, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        try:
            v, m = hashlib.sha256(), 0
            while True:
                b = os.read(vfd, 1 << 20)
                if not b:
                    break
                m += len(b)
                v.update(b)
        finally:
            os.close(vfd)
        if m != size or v.digest() != h.digest():
            raise ValueError("%s: the copy differs from the original - nothing kept" % dname)

    def _undo_made(self, root: str, made: list) -> None:
        """Remove what a failed transfer created (newest first) - only those entries, nothing else."""
        for where, name, is_dir in reversed(made):
            try:
                fd = self._ops_dir(root, where)
                try:
                    (os.rmdir if is_dir else os.unlink)(name, dir_fd=fd)
                finally:
                    os.close(fd)
            except OSError:
                pass

    def fs_transfer(self, src: dict, dst: dict, mode: str = "copy", conflict: str = "fail",
                    name: str | None = None, dry: bool = False) -> dict:
        """POST /api/fs/transfer: copy or move a file or folder from one Files root to a folder of another (or the
        same) - a project or an external root, either direction. Everything is checked before a byte is written:
        both ends and every entry (protected, `.git`, a project's checkout from an external root, no link or special
        file inside, TRANSFER_MAX_ENTRIES / _BYTES, the destination and the trash volume). dry: only that check ->
        {dry, kind, files, dirs, bytes, path, conflict, keep_both}. The destination is never overwritten: conflict
        "fail" -> 409, "keep-both" -> "name copy.ext" / "name copy 2.ext", "replace" -> the old destination goes to
        Piper's trash first (`replaced`). Every file is verified (size, sha256) after it is written; move = copy,
        verify, then the source goes to Piper's trash (`trash`, restorable) - never unlinked. A failure removes
        what this request created and restores a replaced destination. A project end follows fs_create / fs_delete
        (inside the checkout, no `.git`, caches refreshed). Audited with paths, never content."""
        if not isinstance(src, dict) or not isinstance(dst, dict):
            raise ValueError("from {project, path} and to {project, dir} are required")
        if mode not in ("copy", "move"):
            raise ValueError("mode must be copy or move")
        if conflict not in ("fail", "keep-both", "replace"):
            raise ValueError("conflict must be fail, keep-both or replace")
        if name is not None and (not isinstance(name, str) or "/" in name or name in ("", ".", "..")):
            raise ValueError("name must be one file or folder name")
        s, d = self._files_end(src.get("project")), self._files_end(dst.get("project"))
        g, owners = self._gui_protected(), self._ext_owners()
        sparts = self._ops_parts(src.get("path"), guard.is_git_path)
        srel = "/".join(sparts)
        sfull = os.path.join(s["root"], srel)
        why = self._refused(sfull, g) or self._refused(os.path.realpath(sfull), g)
        if why:
            raise projectfs.FsError(why)
        ddir = str(dst.get("dir") or "").strip("/")
        dparts = self._ops_parts(ddir, guard.is_git_path) if ddir not in ("", ".") else []
        nm = name or sparts[-1]
        if guard.is_git_path(nm) or len(nm.encode("utf-8", "surrogatepass")) > NAME_MAX:
            raise ValueError("%s cannot be the name of a copy" % nm)
        sfd = self._ops_dir(s["root"], sparts[:-1])
        try:
            if sparts[-1] not in os.listdir(sfd):
                raise projectfs.FsError("%s does not exist" % srel)
            st = os.stat(sparts[-1], dir_fd=sfd, follow_symlinks=False)
            if stat.S_ISREG(st.st_mode):
                kind, entries, total = "file", [], st.st_size
                if (st.st_dev, st.st_ino) in g[1]:
                    raise projectfs.FsError("Refused: Piper's own state")
                if total > TRANSFER_MAX_BYTES:
                    raise ValueError("%s is larger than %d MiB - too large to copy or move here; nothing was written"
                                     % (srel, TRANSFER_MAX_BYTES >> 20))
            elif stat.S_ISDIR(st.st_mode):
                kind = "dir"
                self._ext_holds(sfull, g)
                entries, total = self._ext_tree(sfd, sparts[-1], sfull, g,
                                                owners if s["p"] is None and mode == "move" else None, transfer=True)
            else:
                raise ValueError("%s is a %s - only regular files and folders are copied or moved" % (
                    srel, "symbolic link" if stat.S_ISLNK(st.st_mode) else "special file"))
            if s["p"] is None and mode == "move":
                self._ext_unowned(sfull, owners, tree=True)
            if mode == "move":
                self._trash_device(sfd, srel)
            ddfd = self._ops_dir(d["root"], dparts)
            try:
                if kind == "dir":   # never into itself (a link-free path; the identity catches an alias)
                    anc = os.path.realpath(os.path.join(d["root"], *dparts))
                    while True:
                        try:
                            a = os.stat(anc)
                            if (a.st_dev, a.st_ino) == (st.st_dev, st.st_ino):
                                raise ValueError("%s cannot be copied or moved into itself" % srel)
                        except OSError:
                            pass
                        if os.path.dirname(anc) == anc:
                            break
                        anc = os.path.dirname(anc)
                have = self._ops_lstat(ddfd, nm)
                same = have is not None and os.path.samestat(have, st)
                if same and mode == "move":
                    raise ValueError("%s is already there" % srel)
                taken = os.listdir(ddfd)
                both = copy_name(nm, taken, kind == "dir") if have is not None else None
                final = both if have is not None and (conflict == "keep-both" or same) else nm
                if len(final.encode("utf-8", "surrogatepass")) > NAME_MAX:
                    raise ValueError("%s: a name longer than %d bytes" % (final, NAME_MAX))
                drel = "/".join(dparts + [final])
                self._ops_parts(drel, guard.is_git_path)
                dfull = os.path.join(d["root"], drel)
                why = self._refused(dfull, g) or self._refused(os.path.realpath(dfull), g)
                if why:
                    raise projectfs.FsError(why)
                if kind == "dir":
                    self._ext_holds(dfull, g)
                if d["p"] is None:
                    self._ext_unowned(dfull, owners, tree=True)
                replace = have is not None and final == nm
                if replace and conflict == "replace":
                    if _inside(os.path.realpath(sfull), os.path.realpath(dfull)):
                        raise ValueError("%s holds %s - it cannot be replaced by it" % (drel, srel))
                    self._trash_device(ddfd, drel)
            finally:
                os.close(ddfd)
        finally:
            os.close(sfd)
        files = sum(1 for e in entries if e[1] == "file") + (kind == "file")
        dirs = sum(1 for e in entries if e[1] == "dir") + (kind == "dir")
        if dry:
            return {"dry": True, "kind": kind, "files": files, "dirs": dirs, "bytes": total, "path": drel,
                    "conflict": have is not None and not same, "keep_both": both}
        if replace and conflict != "replace":
            raise ValueError("%s already exists in %s - keep both or replace it" % (nm, ddir or "the folder"))
        replaced = self._end_delete(d, drel) if replace else None
        made: list = []
        try:
            with self._write_lock:
                sfd = self._ops_dir(s["root"], sparts[:-1])
                try:
                    ddfd = self._ops_dir(d["root"], dparts)
                    try:
                        if self._ops_lstat(ddfd, final) is not None:
                            raise ValueError("%s appeared meanwhile - nothing was written" % drel)
                        if kind == "file":
                            self._copy_file(sfd, sparts[-1], ddfd, final, st.st_size, st.st_mode, made, dparts)
                        else:
                            top = os.open(sparts[-1], _DIRFLAGS, dir_fd=sfd)
                            try:
                                if not os.path.samestat(os.fstat(top), st):
                                    raise ValueError("%s changed while it was copied - nothing kept" % srel)
                                os.mkdir(final, 0o755, dir_fd=ddfd)
                                made.append((dparts, final, True))
                                for path, k, size, emode in entries:
                                    segs = path.split("/")
                                    a = self._open_below(top, segs[:-1])
                                    try:
                                        b = self._open_below(ddfd, [final] + segs[:-1])
                                        try:
                                            where = dparts + [final] + segs[:-1]
                                            if k == "dir":
                                                if not stat.S_ISDIR(os.stat(segs[-1], dir_fd=a, follow_symlinks=False).st_mode):
                                                    raise ValueError("%s changed while it was copied - nothing kept" % path)
                                                os.mkdir(segs[-1], 0o755, dir_fd=b)
                                                made.append((where, segs[-1], True))
                                            else:
                                                self._copy_file(a, segs[-1], b, segs[-1], size, emode, made, where)
                                        finally:
                                            os.close(b)
                                    finally:
                                        os.close(a)
                            finally:
                                os.close(top)
                    finally:
                        os.close(ddfd)
                finally:
                    os.close(sfd)
            trash = self._end_delete(s, srel) if mode == "move" else None
        except BaseException:
            self._undo_made(d["root"], made)
            if replaced:
                try:
                    self._end_restore(d, replaced)
                except (ValueError, OSError, KeyError):
                    pass   # it stays in Piper's trash, restorable from there
            raise
        if d["p"] is not None:
            self._ops_done(d["p"])
        ext = s["p"] is None or d["p"] is None
        audit({"event": "gui-external-transfer" if ext else "gui-transfer", "mode": mode,
               "from": {"project": s["key"], "path": srel}, "to": {"project": d["key"], "path": drel},
               "files": files, "bytes": total, "trash": trash, "replaced": replaced,
               **({"hidden_to": bool(self.project_hidden(d["p"])(drel))} if d["p"] is not None else {}),
               **({"hidden_from": bool(self.project_hidden(s["p"])(srel))} if s["p"] is not None else {})})
        out = {"path": drel, "kind": kind, "files": files, "dirs": dirs, "bytes": total}
        if trash:
            out["trash"] = trash
        if replaced:
            out["replaced"] = replaced
        return out

    def fs_blob(self, key: str, path: str, tree: str = "HEAD", orig: str = "") -> dict:
        """One Git file of the project, including metadata; snapshots use their host-only object store.

        The GUI's rule (K12): a file hidden from Claude is the human's too - only `.git` and what lies
        outside the project or repository are refused, for both rename paths before object access. Keep
        the lexical file name after _pfile checks its real target so a symlink blob is target text,
        never target content.
        """
        p, root, rel, full = self._pfile(key, path)
        top, _, _ = self._in_repo(p, full)
        grel = os.path.relpath(os.path.join(root, os.path.normpath(path.strip())), top)
        if grel == ".." or grel.startswith("../") or guard.is_git_path(grel):
            raise projectfs.FsError("%s is outside the repository (or .git)" % grel)
        if orig:
            op, _, _, of = self._pfile(key, orig)
            self._in_repo(op, of)
        env = None
        if tree == "HEAD":
            tree = gitops._git(top, "rev-parse", "--verify", "HEAD^{tree}").strip()
        else:
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree or ""):
                raise ValueError("tree must be HEAD or a tree id")
            if not gitops.is_tree(top, tree):
                for session in self._same_tree(root):
                    if session.project == p["key"] and gitops.is_tree(top, tree, self._snap_objects(session)):
                        env = gitops.snap_env(top, self._snap_objects(session))
                        break
                else:
                    raise ValueError("unknown snapshot tree")
        return dict(gitops.tree_blob(top, tree, grel, env, projectfs.MAX_READ), path=path)

    def fs_marks(self, key: str, path: str) -> dict:
        p, root, rel, full = self._pfile(key, path)
        st = common.safe_stat(root, rel)
        if st.st_size > projectfs.MAX_READ:
            raise projectfs.TooLarge("%s is larger than 2 MiB - no change marks" % path)
        out = {"path": os.path.normpath(path), "added": [], "changed": [], "deleted": [], "untracked": False}
        try:
            top, grel, _ = self._in_repo(p, full)
        except gitops.GitError:
            return out   # not in a repository

        def nlines() -> int:
            raw = common.safe_read(root, rel, projectfs.MAX_READ + 1)
            return 0 if b"\0" in raw[:8192] else len(projectfs.split_lines(raw.decode("utf-8", "replace")))
        try:
            return dict(out, **gitops.file_marks(top, grel, nlines))
        except gitops.GitError:
            return out

    def fs_symbols(self, key: str, name: str = "", q: str = "") -> dict:
        p = self.gui_project(key)
        idx = symbols.index_for(p["key"])
        if time.time() - idx.checked >= symbols.TTL:   # B12: scanned in the background, never inside this request
            key = p["key"]
            scan = idx.refresh_async(p["path"], lambda: self.fs(key, "files", {})["files"])
            scan.join(symbols.STALE_WAIT if idx.built else symbols.COLD_WAIT)
        out = idx.query(name, q)
        if not idx.built:
            out["building"] = True   # the first scan still runs: an empty answer is not "no such symbol"
        return out

    STAT_MAX = 1000

    def fs_stat(self, key: str, dirs, files) -> dict:
        """POST /api/fs/stat (Files phase 1b): the change token (projectfs.version) of each listed folder and
        file - what the GUI shows (expanded folders, open tabs) - or null when it is not there. Read-only, no
        content. The GUI's visibility rule of list / read: `.git`, a path leaving the project (also through a
        link) or a file where a folder is asked answers null exactly like a missing path, so the answer never
        tells a refused path from an absent one."""
        p = self.gui_project(key)
        out = {}
        for kind, rels in (("dirs", dirs), ("files", files)):
            if rels is None:
                rels = []
            if not isinstance(rels, list) or not all(isinstance(r, str) for r in rels):
                raise ValueError("%s must be a list of paths" % kind)
            if len(rels) > self.STAT_MAX:
                raise ValueError("at most %d %s per request" % (self.STAT_MAX, kind))
            want = stat.S_ISDIR if kind == "dirs" else stat.S_ISREG
            got = {}
            for rel in rels:
                try:
                    full, _ = projectfs._resolve(p["path"], rel, guard.is_git_path)
                    st = os.stat(full)
                except (ValueError, OSError):
                    got[rel] = None
                    continue
                got[rel] = projectfs.version(st) if want(st.st_mode) else None
            out[kind] = got
        return out

    def fs_download(self, key: str, path: str) -> bytes:
        """GUI-only artifact download: project file, no .git, no symlink traversal, bounded to 10 MiB."""
        _, root, rel, _ = self._pfile(key, path)
        info = common.safe_stat(root, rel)
        if not stat.S_ISREG(info.st_mode):
            raise projectfs.FsError("a regular project file is required")
        if info.st_size > RAW_MAX:
            raise projectfs.TooLarge("artifact is larger than 10 MiB")
        data = common.safe_read(root, rel, RAW_MAX + 1)
        if len(data) > RAW_MAX:
            raise projectfs.TooLarge("artifact is larger than 10 MiB")
        return data

    def fs_raw(self, key: str, path: str) -> tuple[str, bytes]:
        p, root, rel, full = self._pfile(key, path)
        ctype = RAW_TYPES.get(os.path.splitext(rel)[1].lower())
        if ctype is None:
            raise ValueError("%s is not an image (png jpg gif webp svg ico bmp)" % path)
        if common.safe_stat(root, rel).st_size > RAW_MAX:
            raise ValueError("%s is larger than 10 MiB" % path)
        data = common.safe_read(root, rel, RAW_MAX + 1)
        if len(data) > RAW_MAX:
            raise ValueError("%s is larger than 10 MiB" % path)
        return ctype, data

    def fs_write(self, key: str, path: str, text: str, sha: str, exact: bool = False) -> dict:
        """Save from the GUI (9.7 #6): an existing, regular file only, never through a symlink or into
        `.git`; refused when it changed since it was read (sha). Allowed while a session of the tree works
        (2026-10-07, audited `while_working`) - best-effort: the sha lock catches a change made before the save, and Claude Code's
        Edit refuses a file changed since its Read - but a whole-file write by the agent after the save
        (Claude Code's Write, a `sed -i` in Bash, Codex's apply_patch) can still replace it. A visible
        file is replaced atomically; one marked hidden is rewritten in place with a redo journal
        (common.overwrite_in_place), preserving any intact over-mount. Missing or stale sandbox coverage
        never blocks the human's save (2026-10-23); it is not proof that the file is unreadable to the agent.
        Keeps the file's mode. exact (review): `text` is the whole file, line endings included."""
        p = self.gui_project(key)   # an unknown project first: 404, not a complaint about the body
        if not isinstance(text, str):
            raise ValueError("text is required")
        if not isinstance(sha, str) or not re.match(r"^[0-9a-fA-F]{64}$", sha):
            raise ValueError("sha must be the sha256 (64 hex digits) of the file as it was read")
        if len(text) > WRITE_MAX:
            raise projectfs.TooLarge("text larger than 2 MiB")
        rule = self.project_hidden(p)
        full, rel = projectfs._resolve(p["path"], str(path or ""), guard.is_git_path)
        if not rel:
            raise projectfs.FsError("a file path is required")
        if os.path.normpath(str(path)) != rel:
            raise projectfs.Unsupported("%s goes through a symbolic link - edit the file it points to" % path)
        root = os.path.realpath(p["path"])
        with self._write_lock:
            try:
                st = common.safe_stat(root, rel)   # lstat: a symlink, a dir or a device is refused
            except FileNotFoundError:
                raise projectfs.Gone("%s does not exist (the GUI edits existing files only)" % path) from None
            if not st.st_mode & 0o222:
                raise projectfs.Unsupported("%s is read-only - change its permissions or use Save as" % path)
            if st.st_size > WRITE_MAX:
                raise projectfs.TooLarge("%s is larger than 2 MiB" % path)
            cur = common.safe_read(root, rel, WRITE_MAX + 1)
            if hashlib.sha256(cur).hexdigest() != sha.lower():
                raise projectfs.WriteConflict("%s changed since you opened it - reload it" % path)
            projectfs.editable_text(cur, rel)   # old clients may hold replacement-decoded source
            # the GUI edits lines joined by \n (no final newline); the file keeps its own
            # line ending and final-newline state, detected from its current bytes
            eol, final = projectfs.eol_info(cur)
            body = text.replace("\r\n", "\n") if exact else text.replace("\r\n", "\n") + ("\n" if final else "")
            data = text.encode("utf-8") if exact else (body.replace("\n", "\r\n") if eol == "\r\n" else body).encode("utf-8")
            if len(data) > WRITE_MAX:
                raise projectfs.TooLarge("text larger than 2 MiB")
            busy = [s.id for s in self._same_tree(root) if s.state == "working"]
            try:
                if rule(rel):   # no tmp file next to it, no rename over its over-mount; crash-safe by the journal
                    common.overwrite_in_place(root, rel, data, cur, mode=st.st_mode & 0o7777, exact_mode=True, expected=st)
                else:
                    common.safe_write(root, rel, data, mode=st.st_mode & 0o7777, exact_mode=True, expected=st)
            except (common.NotPinned, FileNotFoundError) as exc:
                raise projectfs.WriteConflict("%s changed during save - reload it" % path) from exc
            ver = self._written_version(root, rel, data)
        audit({"event": "gui-write", "project": p["key"], "path": rel, "bytes": len(data), "hidden": bool(rule(rel)),
               "while_working": busy})
        # a save changes one existing file's content, never the file list: quick open keeps its cache and the
        # symbol index re-parses this one file (B12: dropping both made the next ⌘+click walk the project)
        symbols.index_for(p["key"]).update(root, rel)
        return {"sha": hashlib.sha256(data).hexdigest(), "total_lines": len(projectfs.split_lines(body)), "version": ver}

    @staticmethod
    def _written_version(root: str, rel: str, data: bytes) -> str:
        """The change token (projectfs.version) of what a GUI save just wrote - "" when the bytes on disk are
        already someone else's (a write right after ours): the GUI then reads the file again on its next check."""
        try:
            st = common.safe_stat(root, rel)   # before the read: a token older than the bytes only costs a re-read
            now = common.safe_read(root, rel, len(data) + 1)
        except OSError:
            return ""
        return projectfs.version(st) if now == data else ""

    # ------------------------------------------------------------ file operations
    # create / rename / delete / restore from the GUI's tree, under fs_write's rules: a path
    # inside the checkout spelled exactly as on disk (APFS would resolve CONFIG to config/),
    # no symlink in any component (every step O_NOFOLLOW from a directory fd), never `.git` -
    # for a directory not one entry inside it, at the source AND at the destination. A session of the
    # tree may work meanwhile: the human owns these operations even during an agent turn.
    # Files hidden from Claude are the GUI's too, but their
    # isolation coverage never blocks human Files operations. Delete only moves into
    # $PIPER_HOME/trash/<id>/ (restore moves it back). Audited, names only.
    @staticmethod
    def _ops_parts(path, hidden) -> list[str]:
        raw = str(path if path is not None else "")
        if not raw or "\0" in raw or raw.startswith("/"):
            raise projectfs.FsError("a path relative to the project is required")
        parts = raw.split("/")
        for seg in parts:
            if seg in ("", ".", ".."):
                raise projectfs.FsError("%s: empty, '.' or '..' path segment" % raw)
            if len(seg.encode("utf-8", "surrogatepass")) > NAME_MAX:
                raise ValueError("%s: a name longer than %d bytes" % (raw, NAME_MAX))
        for i in range(1, len(parts) + 1):   # an excluded directory covers what is below it
            r = "/".join(parts[:i])
            if hidden(r) or guard.is_git_path(r):
                raise projectfs.FsError("%s is inside .git" % raw)
        return parts

    @staticmethod
    def _ops_dir(root: str, parts: list[str]) -> int:
        """A directory fd of root/parts: each component exactly as listed (no case variant),
        never through a symlink. FsError (404) when it is missing or not a plain directory."""
        fd = os.open(root, _DIRFLAGS)
        try:
            for seg in parts:
                if seg not in os.listdir(fd):
                    raise projectfs.FsError("%s does not exist" % "/".join(parts))
                try:
                    nfd = os.open(seg, _DIRFLAGS, dir_fd=fd)
                except OSError:
                    raise projectfs.FsError("%s is not a directory (or a symbolic link)" % "/".join(parts)) from None
                os.close(fd)
                fd = nfd
        except BaseException:
            os.close(fd)
            raise
        return fd

    @staticmethod
    def _ops_lstat(dfd: int, name: str):
        """lstat of an entry (any letter case APFS resolves), None when there is none."""
        try:
            return os.stat(name, dir_fd=dfd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    @staticmethod
    def _ops_tree(dfd: int, name: str, src: str, dst: str | None, hidden) -> list[tuple[str, str | None]]:
        """A directory to move: refused when any entry inside is `.git` where it is now or where
        it would land; the (source, destination) pairs of its entries otherwise (_ops_guard).
        Bounded: a tree too large to check is refused (fail closed)."""
        n, pairs = 0, []
        for dirpath, dirnames, filenames, _ in os.fwalk(name, dir_fd=dfd, follow_symlinks=False):
            sub = os.path.relpath(dirpath, name)
            sub = "" if sub == "." else sub + "/"
            for e in dirnames + filenames:
                n += 1
                if n > projectfs.MAX_FILES:
                    raise ValueError("%s holds more than %d entries" % (src, projectfs.MAX_FILES))
                pair = (src + "/" + sub + e, dst + "/" + sub + e if dst else None)
                for r in pair:
                    if r and (hidden(r) or guard.is_git_path(r)):
                        raise projectfs.FsError("%s contains a .git entry" % src)
                pairs.append(pair)
        return pairs

    # the states in which a sandbox of the tree exists (or is about to): its over-mounts were fixed at the start
    SANDBOX_STATES = ("preflight", "preparing", "spawning", "trust", "starting", "attesting", "ready", "working",
                      "waiting", "attention", "stopping")

    # a start before hole runs: s.coverage may still be the previous run's (_start resets it only when
    # its preflight returns), and this run's over-mounts are not fixed yet - nothing about them is known
    PRE_SANDBOX_STATES = ("preflight", "preparing", "spawning")

    def _hidden_write_guard(self, root: str, rel: str) -> None:
        """Non-Files writes of hidden content (HTTP/property helpers): refused while a sandbox of
        the tree sees it - it appeared after that sandbox started (L5), so no over-mount covers it - and
        while a session's isolation check has not finished (which files it over-mounts is not known yet;
        _ops_guard refuses the same)."""
        for s in self._same_tree(root):
            if s.state not in self.SANDBOX_STATES:
                continue
            covered, _, known = self._box_view(s, root)
            if not known:
                raise ValueError("%s is hidden from Claude, but the isolation check of session \"%s\" has not "
                                 "finished - Piper cannot tell yet whether it sees the file; not written. Retry "
                                 "once the session is ready, or stop it first" % (rel, s.title))
            if not covered(rel):
                raise ValueError("%s is hidden from Claude, but session \"%s\" sees it (it is not over-mounted "
                                 "there) - not written; stop the session first" % (rel, s.title))

    def _box_view(self, s, root: str):
        """(covered, shielded, known) for project-relative paths of tree `root` in the sandbox of session s:
        covered = the sandbox does not see its content now (an over-mount at it or above it); shielded =
        strictly inside an over-mounted DIRECTORY - whatever happens there on the host stays invisible to
        the sandbox (the mountpoint is that directory, not the entries). Only INTACT over-mounts count
        (guard.intact_overmounts): not detached by a GUI operation, and the host entry at the path is the
        one pinned at the start - a sandbox can move a mountpoint's parent away (the mount goes with it)
        and create a plain directory at the old path. No pinned identities (a session started before
        they were recorded): nothing counts. known: False before the preflight recorded the coverage, and
        for a start that has not run hole yet (PRE_SANDBOX_STATES) - a stale coverage of the previous run
        says nothing about the coming sandbox."""
        roots = []
        for c in ([] if s.state in self.PRE_SANDBOX_STATES else s.coverage or []):
            if c.get("kind") == "include" or not c.get("root"):
                continue
            roots.append((os.path.realpath(c["root"]), guard.intact_overmounts(c) or set()))

        def rels(rel: str):
            for croot, over in roots:
                r = os.path.relpath(os.path.join(root, rel), croot)
                if not (r == ".." or r.startswith("../")):
                    yield croot, over, r

        def covered(rel: str) -> bool:
            return any(guard.covered(r, over) for _, over, r in rels(rel))

        def shielded(rel: str) -> bool:   # intact: the very directory pinned at the start (no link, no stand-in)
            return any(r.startswith(o + "/") and os.path.isdir(os.path.join(croot, o))
                       and not os.path.islink(os.path.join(croot, o))
                       for croot, over, r in rels(rel) for o in over)
        return covered, shielded, bool(roots)

    def _ops_guard(self, p: dict, root: str, pairs: list[tuple[str | None, str | None]]) -> list:
        """Guard non-Files writes against exposing hidden content to a live session.
        Manual Files operations use _ops_detachments directly. `pairs`: (from, to) of every entry;
        from None = new content (create,
        restore), to None = gone (delete). Refused:
          - content hidden from Claude moved to a path the isolation rule does not hide (any time);
          - hidden content (new, or covered in a running sandbox) landing on a hidden path that sandbox
            does not shield: over-mounts are fixed at the start, only an over-mounted DIRECTORY hides
            what appears inside it later.
        Deleting is always fine: the content goes to Piper's trash. Returns the (session, coverage root,
        mountpoint) over-mounts the operation detaches (a mountpoint deleted or moved away - on Linux its
        mount goes with it), for _ops_detached once it is done. An unreadable isolation policy (S2): no
        move, and nothing new while a sandbox of the tree exists - which files are hidden is unknown."""
        rule = self.project_hidden(p)
        why = getattr(rule, "unreadable", "")
        live = [s for s in self._same_tree(root) if s.state in self.SANDBOX_STATES]
        moves = any(frm is not None and to is not None for frm, to in pairs)
        if why and (moves or live and any(to is not None for _, to in pairs)):
            raise ValueError("isolation policy unreadable (%s) - Piper cannot tell which files are hidden from "
                             "Claude, so it does not %s now" % (why, "move files" if moves
                                                                  else "add files while a session runs"))
        for frm, to in pairs:
            if frm is not None and to is not None and rule(frm) and not rule(to):
                raise ValueError("%s is hidden from Claude - at %s it would be shown to every session, the future "
                                 "ones too (the exclude does not match the new path)" % (frm, to))
        for s in live:
            covered, shielded, known = self._box_view(s, root)
            for frm, to in pairs:
                if to is not None and rule(to) and (frm is None or covered(frm)) and not shielded(to):
                    why = ("its isolation check has not finished" if not known else
                           "its over-mounts were fixed at its start and %s is not inside an over-mounted directory" % to)
                    raise ValueError("%s is hidden from Claude, but session \"%s\" would see it there - %s. Stop the "
                                     "session first, or exclude the whole directory" % (to, s.title, why))
        return self._ops_detachments(root, pairs)

    def _ops_detachments(self, root: str, pairs: list[tuple[str | None, str | None]]) -> list:
        """Track mounts moved by human Files operations without enforcing sandbox isolation on the human.

        Isolation warnings and agent-side guards remain separate from manual filesystem access.
        """
        detach = []
        for s in self._same_tree(root):
            if s.state not in self.SANDBOX_STATES:
                continue
            for frm, _ in pairs:
                if frm is None:
                    continue
                for c in s.coverage or []:
                    if c.get("kind") == "include" or not c.get("root"):
                        continue
                    r = os.path.relpath(os.path.join(root, frm), os.path.realpath(c["root"]))
                    if r in (guard.intact_overmounts(c) or set()):
                        detach.append((s, c, r))
        return detach

    def _ops_pinned(self, root: str, rel: str, dfd: int, fst=None, need=None) -> None:
        """N10: content hidden from Claude is written / moved through `dfd` (rel's directory) - and `fst`, the
        fstat of the opened file - which were opened by path, apart from the path checks of _ops_guard /
        _hidden_write_guard. A sandbox that swaps a stand-in in (moves the mount's parent, mkdir) and the real
        directory back around those checks would get it where it reads it. So for every live sandbox of the
        tree the fds themselves must be shielded: dfd is (or lies below) an over-mounted directory reached from
        its pinned identity (gitops._shield_fd, O_NOFOLLOW descent), or fst is the over-mounted FILE pinned at
        the start (an existing file rewritten in place). need(s) False: s needs no shield for this operation.
        Raises common.NotPinned (a ValueError) - fail closed."""
        st = os.fstat(dfd)
        for s in self._same_tree(root):
            if s.state not in self.SANDBOX_STATES or need is not None and not need(s):
                continue
            ok = False
            for c in [] if s.state in self.PRE_SANDBOX_STATES else s.coverage or []:
                if ok or c.get("kind") == "include" or not c.get("root") or not isinstance(c.get("ids"), dict):
                    continue
                croot = os.path.realpath(c["root"])
                r = os.path.relpath(os.path.join(root, rel), croot)
                for o in guard.intact_overmounts(c) or set():
                    ident = c["ids"].get(o)
                    if ok or not isinstance(ident, list):
                        continue
                    if r == o:   # the over-mounted file itself, as opened
                        ok = fst is not None and [fst.st_dev, fst.st_ino] == ident
                        continue
                    if not r.startswith(o + "/"):
                        continue
                    try:
                        fd = gitops._shield_fd(croot, o, ident)
                        try:
                            for part in common._parts(os.path.relpath(os.path.dirname(r), o)):
                                nfd = os.open(part, _DIRFLAGS, dir_fd=fd)
                                os.close(fd)
                                fd = nfd
                            pin = os.fstat(fd)
                        finally:
                            os.close(fd)
                        ok = (pin.st_dev, pin.st_ino) == (st.st_dev, st.st_ino)
                    except OSError:
                        pass
            if not ok:
                raise common.NotPinned("%s is hidden from Claude, but session \"%s\" would see it there - the "
                                       "over-mounted directory changed while Piper looked. Stop the session first"
                                       % (rel, s.title))

    def _ops_pin(self, root: str, rel: str):
        """The `pin` of common.safe_write / overwrite_in_place for hidden `rel` (_ops_pinned on the write's fds)."""
        return lambda dfd, fd: self._ops_pinned(root, rel, dfd, None if fd is None else os.fstat(fd))

    def _ops_detached(self, detach: list) -> None:
        """Record over-mounts an operation removed: L5 no longer counts them as covering, and nothing
        is shielded by them any more."""
        for s, c, r in detach:
            c["detached"] = sorted(set(c.get("detached") or []) | {r})
            audit({"event": "overmount-detached", "session": s.id, "path": os.path.join(c["root"], r)})
            s.save()

    @staticmethod
    def _ops_held(detach: list) -> None:
        """Docker Desktop (macOS) refuses to move a directory a running container over-mounts (EACCES):
        say so instead of a bare "Permission denied"."""
        if detach:
            s, c, r = detach[0]
            raise ValueError("%s is over-mounted by the sandbox of session \"%s\" - the host refuses to move it "
                             "while that runs; stop the session first" % (r, s.title)) from None

    def _ops_done(self, p: dict) -> None:
        self._files_cache.pop(p["key"], None)
        symbols.index_for(p["key"]).invalidate()

    def fs_create(self, key: str, path: str, kind: str, text: str | None = None, *, mode: int | None = None) -> dict:
        """Create without replacing an existing path; review restoration may retain a Git file mode."""
        p = self.gui_project(key)
        if kind not in ("file", "dir"):
            raise ValueError("kind must be file or dir")
        if text is not None and (kind != "file" or not isinstance(text, str)):
            raise ValueError("text must be a string (files only)")
        if mode is not None and (kind != "file" or mode not in (0o644, 0o755)):
            raise ValueError("restored file mode must be 644 or 755")
        data = (text or "").encode("utf-8")
        if len(data) > WRITE_MAX:
            raise ValueError("text larger than 2 MiB")
        parts = self._ops_parts(path, guard.is_git_path)
        rel, name = "/".join(parts), parts[-1]
        root = os.path.realpath(p["path"])
        with self._write_lock:
            dfd = self._ops_dir(root, parts[:-1])
            try:
                if self._ops_lstat(dfd, name) is not None:
                    raise ValueError("%s already exists" % rel)
                if kind == "dir":
                    try:
                        os.mkdir(name, 0o755, dir_fd=dfd)
                    except FileExistsError:
                        raise ValueError("%s already exists" % rel) from None
                else:   # never over an existing file; a hidden one without a tmp file next to it (safe_write)
                    try:
                        keep = {"mode": mode, "exact_mode": True} if mode is not None else {}
                        if self.project_hidden(p)(rel):
                            common.overwrite_in_place(root, rel, data, b"", create=True, **keep)
                        else:
                            common.safe_write(root, rel, data, create=True, **keep)
                    except FileExistsError:
                        raise ValueError("%s already exists" % rel) from None
            finally:
                os.close(dfd)
        audit({"event": "gui-create", "project": p["key"], "path": rel, "kind": kind,
               "hidden": bool(self.project_hidden(p)(rel))})
        self._ops_done(p)
        out = {"path": rel}
        if kind == "file":
            out["sha"] = hashlib.sha256(data).hexdigest()
        return out

    def fs_upload(self, key: str, path: str, data: bytes, conflict: str = "fail") -> dict:
        """POST /api/fs/upload: a file dropped from Finder / the desktop into the tree - its bytes as they are
        (binary too, at most UPLOAD_MAX). fs_create's rules: inside the checkout, never `.git`, the parent must
        exist, nothing is overwritten - conflict "fail" -> 409, "keep-both" -> "name copy.ext", "replace" -> the
        old file goes to Piper's trash first (restorable). Audited with the path and size, never content."""
        if conflict not in ("fail", "keep-both", "replace"):
            raise ValueError("conflict must be fail, keep-both or replace")
        if not isinstance(data, bytes) or len(data) > UPLOAD_MAX:
            raise ValueError("file larger than %d MiB" % (UPLOAD_MAX >> 20))
        p = self.gui_project(key)
        parts = self._ops_parts(path, guard.is_git_path)
        rel, name = "/".join(parts), parts[-1]
        root = os.path.realpath(p["path"])
        replaced = None
        with self._write_lock:
            dfd = self._ops_dir(root, parts[:-1])
            try:
                have = self._ops_lstat(dfd, name)
                if have is not None and conflict == "keep-both":
                    name = copy_name(name, set(os.listdir(dfd)))
                    parts = parts[:-1] + [name]
                    rel = "/".join(parts)
                elif have is not None and conflict == "fail":
                    raise ValueError("%s already exists" % rel)
                elif have is not None and not stat.S_ISREG(have.st_mode):
                    raise ValueError("%s is not a file - it is not replaced" % rel)
            finally:
                os.close(dfd)
        if have is not None and conflict == "replace":
            replaced = self.fs_delete(key, rel).get("trash")
        with self._write_lock:
            try:
                if self.project_hidden(p)(rel):
                    common.overwrite_in_place(root, rel, data, b"", create=True)
                else:
                    common.safe_write(root, rel, data, create=True)
            except FileExistsError:
                raise ValueError("%s already exists" % rel) from None
        audit({"event": "gui-upload", "project": p["key"], "path": rel, "bytes": len(data),
               "hidden": bool(self.project_hidden(p)(rel)), **({"replaced": True} if replaced else {})})
        self._ops_done(p)
        out = {"path": rel, "sha": hashlib.sha256(data).hexdigest()}
        if replaced:
            out["trash"] = replaced
        return out

    def fs_scratch(self, key: str, ext: str) -> dict:
        """A new scratch file of type `ext` in the checkout's development/scratch (made when missing),
        kept out of git: info/exclude gets the folder unless git already ignores it. fs_create's rules apply."""
        if ext not in SCRATCH_TYPES:
            raise ValueError("unknown scratch type %r" % ext)
        p = self.gui_project(key)
        root = os.path.realpath(p["path"])
        top = self.repo_top(root)
        if top:   # never committed; a subdirectory project anchors the pattern at its own folder
            sub = os.path.relpath(root, top).replace(os.sep, "/")
            gitops.ensure_excluded(top, "/" + ("" if sub == "." else sub + "/") + SCRATCH_DIR + "/",
                                   "scratch files (Files > New scratch file)")
        here = ""
        for part in SCRATCH_DIR.split("/"):
            here = here + "/" + part if here else part
            if os.path.islink(os.path.join(root, here)):
                raise ValueError("%s is a symbolic link - Piper does not create scratch files through it" % here)
            if not os.path.isdir(os.path.join(root, here)):
                self.fs_create(key, here, "dir")
        taken = os.listdir(os.path.join(root, SCRATCH_DIR))
        return self.fs_create(key, SCRATCH_DIR + "/" + scratch_name(taken, ext), "file", SCRATCH_TYPES[ext])

    def fs_rename(self, key: str, src: str, dst: str) -> dict:
        """Rename or move a file or directory into an existing visible directory; the
        destination must not exist (a change of letter case only is allowed)."""
        p = self.gui_project(key)
        hidden = guard.is_git_path
        sp, dp = self._ops_parts(src, hidden), self._ops_parts(dst, hidden)
        srel, drel = "/".join(sp), "/".join(dp)
        if srel == drel:
            raise ValueError("the new name is the same")
        if drel.startswith(srel + "/"):
            raise ValueError("%s cannot move into itself" % srel)
        root = os.path.realpath(p["path"])
        detach = []
        with self._write_lock:
            sfd = self._ops_dir(root, sp[:-1])
            try:
                dfd = self._ops_dir(root, dp[:-1])
                try:
                    if sp[-1] not in os.listdir(sfd):
                        raise projectfs.FsError("%s does not exist" % srel)
                    st = os.stat(sp[-1], dir_fd=sfd, follow_symlinks=False)
                    link = stat.S_ISLNK(st.st_mode)   # the link itself moves, its target stays (K13)
                    have = self._ops_lstat(dfd, dp[-1])
                    if have is not None and not os.path.samestat(have, st):
                        raise ValueError("%s already exists" % drel)
                    is_dir = stat.S_ISDIR(st.st_mode)
                    pairs = [(srel, drel)]
                    if is_dir:
                        pairs += self._ops_tree(sfd, sp[-1], srel, drel, hidden)
                    elif not (stat.S_ISREG(st.st_mode) or link):
                        raise ValueError("%s is not a regular file, directory or symbolic link" % srel)
                    detach = self._ops_detachments(root, pairs)
                    try:
                        # The OS distinguishes a change of case from another hard link.
                        common.rename_exclusive(sfd, sp[-1], dfd, dp[-1])
                    except FileExistsError:
                        raise ValueError("%s already exists" % drel) from None
                    except PermissionError:
                        self._ops_held(detach)
                        raise
                finally:
                    os.close(dfd)
            finally:
                os.close(sfd)
        self._ops_detached(detach)
        rule = self.project_hidden(p)
        audit({"event": "gui-rename", "project": p["key"], "from": srel, "to": drel,
               "hidden": bool(rule(srel) or rule(drel)), "hidden_from": bool(rule(srel)), "hidden_to": bool(rule(drel))})
        self._ops_done(p)
        return {"from": srel, "to": drel}

    def fs_delete(self, key: str, path: str, *, expected_sha: str | None = None) -> dict:
        """Move into trash; review deletion additionally checks a regular file's raw SHA under the write lock."""
        if expected_sha is not None and (not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha)):
            raise ValueError("sha must be the sha256 (64 hex digits) of the file as it was read")
        p = self.gui_project(key)
        hidden = guard.is_git_path
        parts = self._ops_parts(path, hidden)
        rel = "/".join(parts)
        root = os.path.realpath(p["path"])
        self._trash_prune()
        tid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
        tdir = os.path.join(TRASH_DIR, tid)
        with self._write_lock:
            dfd = self._ops_dir(root, parts[:-1])
            try:
                if parts[-1] not in os.listdir(dfd):
                    raise projectfs.FsError("%s does not exist" % rel)
                st = os.stat(parts[-1], dir_fd=dfd, follow_symlinks=False)
                gone = [rel]
                if stat.S_ISDIR(st.st_mode):
                    gone += [frm for frm, _ in self._ops_tree(dfd, parts[-1], rel, None, hidden)]
                elif not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):   # a link: the link, never its target
                    raise ValueError("%s is not a regular file, directory or symbolic link" % rel)
                if expected_sha is not None:
                    if not stat.S_ISREG(st.st_mode):
                        raise ValueError("%s is not a regular file" % rel)
                    if st.st_size > WRITE_MAX:
                        raise ValueError("%s is larger than 2 MiB" % rel)
                    current = common.safe_read(root, rel, WRITE_MAX + 1)
                    if len(current) > WRITE_MAX or hashlib.sha256(current).hexdigest() != expected_sha.lower():
                        raise ValueError("%s changed since you opened it - reload it" % rel)
                detach = self._ops_detachments(root, [(x, None) for x in gone])
                os.makedirs(TRASH_DIR, mode=0o700, exist_ok=True)
                os.mkdir(tdir, 0o700)
                try:
                    os.rename(parts[-1], os.path.join(tdir, "item"), src_dir_fd=dfd)
                except OSError as e:
                    shutil.rmtree(tdir, ignore_errors=True)
                    if isinstance(e, PermissionError):
                        self._ops_held(detach)
                    if e.errno == errno.EXDEV:
                        raise ValueError("%s is on another volume than %s - not moved to the trash"
                                         % (rel, TRASH_DIR)) from None
                    raise
                common.write_json(os.path.join(tdir, "meta.json"),
                                  {"project": p["key"], "path": rel, "at": time.time(),
                                   "kind": "dir" if stat.S_ISDIR(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode) else "file"})
            finally:
                os.close(dfd)
        self._ops_detached(detach)
        audit({"event": "gui-delete", "project": p["key"], "path": rel, "trash": tid,
               "hidden": bool(self.project_hidden(p)(rel))})
        self._ops_done(p)
        return {"trash": tid}

    def fs_restore(self, key: str, trash: str, replace: bool = False) -> dict:
        """Move a trashed entry back to its path - when that is free and still allowed. replace (2026-10-10, the
        net-failed queue row): the original the git_run net could not put back goes OVER the file at its path -
        only a regular file, rewritten in place like fs_write's hidden save (redo
        journal, no sandbox-coverage requirement); a free path is restored as without replace."""
        p = self.gui_project(key)
        if not isinstance(trash, str) or not TRASH_ID.match(trash):
            raise projectfs.FsError("unknown trash entry")
        tdir = os.path.join(TRASH_DIR, trash)
        meta = common.read_json(os.path.join(tdir, "meta.json"), None) if os.path.isdir(tdir) else None
        if not isinstance(meta, dict) or meta.get("project") != p["key"] or \
                not os.path.lexists(os.path.join(tdir, "item")):
            raise projectfs.FsError("unknown trash entry")
        hidden = guard.is_git_path
        root, parts = self._trash_target(p, meta, hidden)
        rel = "/".join(parts)
        if replace:
            done = self._restore_over(p, root, rel, tdir, trash)
            if done is not None:
                return done
        with self._write_lock:
            dfd = self._ops_dir(root, parts[:-1])
            try:
                if self._ops_lstat(dfd, parts[-1]) is not None:
                    raise ValueError("%s exists again - rename or delete it first" % rel)
                tfd = os.open(tdir, _DIRFLAGS)
                try:
                    st = os.stat("item", dir_fd=tfd, follow_symlinks=False)
                    pairs = [(None, rel)]   # back where it was: new content for a running sandbox
                    if stat.S_ISDIR(st.st_mode):
                        pairs += [(None, to) for _, to in self._ops_tree(tfd, "item", rel, rel, hidden)]
                    elif not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                        raise ValueError("the trash entry is not a regular file, directory or symbolic link")
                    try:
                        common.rename_exclusive(tfd, "item", dfd, parts[-1])
                    except FileExistsError:
                        raise ValueError("%s exists again - rename or delete it first" % rel) from None
                    except OSError as e:
                        if e.errno == errno.EXDEV:
                            raise ValueError("the trash is on another volume than %s" % rel) from None
                        raise
                finally:
                    os.close(tfd)
            finally:
                os.close(dfd)
        shutil.rmtree(tdir, ignore_errors=True)
        audit({"event": "gui-restore", "project": p["key"], "path": rel, "trash": trash,
               "hidden": bool(self.project_hidden(p)(rel))})
        self._ops_done(p)
        if hasattr(self, "feed_net_restored"):
            self.feed_net_restored(trash)
        return {"path": rel}

    def _trash_target(self, p: dict, meta: dict, hidden) -> tuple[str, list[str]]:
        """(tree root, path parts) a trash entry goes back to. An entry of the git_run net records the tree it ran
        on (`root` + `rel`): inside the project that is the project's own path; a linked sibling worktree
        (<repo>-work, git_run -C) is that tree - only while it is a trusted work tree of the project's repository
        (repo_top recorded and unchanged, the same common dir, beside the project's checkout). Anything else: refused."""
        proj = os.path.realpath(p["path"])
        tree, trel = meta.get("root"), meta.get("rel")
        if not isinstance(tree, str) or not isinstance(trel, str) or not tree:
            return proj, self._ops_parts(meta.get("path"), hidden)
        tree = os.path.realpath(tree)
        full = os.path.normpath(os.path.join(tree, trel))
        if full == proj or full.startswith(proj + os.sep):   # in the project's own checkout
            return proj, self._ops_parts(os.path.relpath(full, proj), hidden)
        repo_top = getattr(self, "repo_top", None)
        top = repo_top(proj, record="") if repo_top else None
        ptop = os.path.realpath(top) if top else ""
        if not ptop or tree == ptop or os.path.dirname(tree) != os.path.dirname(ptop) or \
                (repo_top(tree, record="") or "") != tree:
            raise ValueError("the trash entry belongs to %s, which is not a trusted work tree of %s now - not restored; "
                             "it stays in the trash" % (tree, p["key"]))
        with self._roots_lock:
            roots = self._roots or {}
            same = isinstance(roots.get(tree), dict) and isinstance(roots.get(ptop), dict) and \
                roots[tree].get("common") and roots[tree].get("common") == roots[ptop].get("common")
        if not same:
            raise ValueError("the trash entry belongs to %s, which is not a work tree of %s's repository - not "
                             "restored; it stays in the trash" % (tree, p["key"]))
        return tree, self._ops_parts(trel, hidden)

    def _restore_over(self, p: dict, root: str, rel: str, tdir: str, trash: str) -> dict | None:
        """fs_restore(replace): the trash item's bytes over the existing file at rel, in place. None: nothing is
        at rel - the caller restores as usual. Both item and target must be regular files.
        Isolation policy and sandbox coverage do not block a manual restore."""
        with self._write_lock:
            try:
                st = common.safe_stat(root, rel)
            except FileNotFoundError:
                return None
            except common.UnsafePath:   # a directory, a symlink, a device
                raise ValueError("%s is not a regular file - rename or delete it first" % rel) from None
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("%s is not a regular file - rename or delete it first" % rel)
            try:
                tfd = os.open(tdir, _DIRFLAGS)
            except FileNotFoundError:   # restored meanwhile (a second click)
                raise projectfs.FsError("unknown trash entry") from None
            try:
                try:
                    fd = os.open("item", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=tfd)
                except OSError:
                    raise ValueError("the trash entry is not a regular file") from None
                try:
                    ist = os.fstat(fd)
                    if not stat.S_ISREG(ist.st_mode) or ist.st_size > RAW_MAX:
                        raise ValueError("the trash entry is not a regular file of at most 10 MiB")
                    chunks = []
                    while True:
                        b = os.read(fd, 1 << 20)
                        if not b:
                            break
                        chunks.append(b)
                    data = b"".join(chunks)
                finally:
                    os.close(fd)
            finally:
                os.close(tfd)
            cur = common.safe_read(root, rel, RAW_MAX + 1)
            common.overwrite_in_place(root, rel, data, cur, mode=st.st_mode & 0o7777, exact_mode=True, expected=st)
        shutil.rmtree(tdir, ignore_errors=True)
        audit({"event": "gui-restore", "project": p["key"], "path": rel, "trash": trash,
               "hidden": bool(self.project_hidden(p)(rel)),
               "replace": True, "bytes": len(data),
               **({"tree": root} if root != os.path.realpath(p["path"]) else {})})
        self._files_cache.pop(p["key"], None)
        symbols.index_for(p["key"]).invalidate(rel)
        self._ops_done(p)
        if hasattr(self, "feed_net_restored"):
            self.feed_net_restored(trash)
        return {"path": rel, "replaced": True}

    @staticmethod
    def _trash_prune(now: float | None = None) -> None:
        """Opportunistic: trash entries older than TRASH_DAYS (by meta.json "at") are removed."""
        now = time.time() if now is None else now
        try:
            names = os.listdir(TRASH_DIR)
        except OSError:
            return
        for n in names:
            if not TRASH_ID.match(n):
                continue
            d = os.path.join(TRASH_DIR, n)
            meta = common.read_json(os.path.join(d, "meta.json"), None)
            at = meta.get("at") if isinstance(meta, dict) else None
            if not isinstance(at, (int, float)):
                try:
                    at = os.lstat(d).st_mtime
                except OSError:
                    continue
            if now - at > TRASH_DAYS * 86400:
                shutil.rmtree(d, ignore_errors=True)

    def agent_write(self, session, key: str, path: str, content: str | None = None,
                    old: str | None = None, new: str | None = None, replace_all: bool = False,
                    confirm=None) -> dict:
        """A project session writes into ANOTHER checkout (unlock "projects_write"): edit_file
        (exact old -> new, like Claude's Edit) or write_file (whole content, creates the file and
        its directories). `confirm(summary, payload) -> bool` shows the exact change on a card
        first; what is written is what was shown (the file changed meanwhile -> refused). Walls
        that stay (isolation, not a filter): not the session's own project, not .git, not a file
        hidden by that project's rule, never through a symlink, not while another session works there."""
        p = self.gui_project(key)
        # A base-project path may name a linked checkout. Resolve its trusted worktree identity
        # before checking busy sessions, hidden paths and approvals, just like an explicit key@name.
        prefix = projects.WORKTREES + os.sep
        if not p.get("worktree") and str(path).startswith(prefix):
            name, separator, relative = str(path)[len(prefix):].partition(os.sep)
            target = projects.worktree(p, name)
            if separator and relative and target:
                p, path = target, relative
        root = os.path.realpath(p["path"])
        if root == os.path.realpath(session.path):
            raise ValueError("this is your own project - edit it directly in the sandbox")
        if self.policy.get("write_guard") and any(root == r or root.startswith(r + os.sep) or r.startswith(root + os.sep)
                                                  for r in INFRA_ROOTS):
            raise ValueError("%s holds code the host runs (Piper, its extensions) - never written from a session"
                             % p["key"])
        hidden = self.project_hidden(p)
        full, rel = projectfs._resolve(p["path"], str(path or ""), hidden)
        if not rel:
            raise projectfs.FsError("a file path is required")
        if os.path.normpath(str(path)) != rel:
            raise ValueError("%s goes through a symbolic link - write the file it points to" % path)
        parts = rel.split(os.sep)
        if guard.is_git_path(rel):
            raise ValueError("%s: .git is never written from a session" % path)

        def current():
            try:
                return common.safe_stat(root, rel), common.safe_read(root, rel, WRITE_MAX + 1)
            except FileNotFoundError:
                return None, None
        def owner():
            selected = self.gui_project(p["key"])
            directory = os.path.realpath(selected["path"])
            st = os.stat(directory)
            if directory != root or self.project_hidden(selected)(rel):
                raise ValueError("the project or file access changed - review the file again")
            top = self.repo_top(directory)
            return st.st_dev, st.st_ino, gitops.commit_target(top) if top else None

        run = self._request_run(session)
        target = owner()
        st, cur = current()
        if cur is not None and len(cur) > WRITE_MAX:
            raise ValueError("%s is larger than 2 MiB - cannot preview the complete change" % path)
        if content is None:   # edit_file
            if cur is None:
                raise ValueError("%s does not exist - use write_file to create it" % path)
            try:
                text = cur.decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError("%s is not UTF-8 text - use write_file" % path) from None
            if not old or old == new:
                raise ValueError("old_string must be non-empty and differ from new_string")
            n = text.count(old)
            if n == 0:
                raise ValueError("old_string not found in %s" % path)
            if n > 1 and not replace_all:
                raise ValueError("old_string occurs %d times in %s - make it unique or set replace_all" % (n, path))
            data = text.replace(old, new or "").encode("utf-8")
        else:
            data = str(content).encode("utf-8")
        if len(data) > WRITE_MAX:
            raise ValueError("text larger than 2 MiB")
        if cur is not None and data == cur:
            return {"project": p["key"], "path": rel, "created": False, "bytes": len(data), "unchanged": True}
        self._agent_write_busy(session, root)
        if confirm is not None:
            # a file the host runs on its own or in a build: always a card, even when writes are auto-approved
            flagged = bool(AUTO_RUN & set(parts)) or bool(BUILD_FILES.search(rel.replace(os.sep, "/")))
            if not confirm(self._agent_write_card(session, p["key"], rel, cur, data),
                           {"project": p["key"], "path": rel, "flagged": flagged}):
                raise ValueError("the user declined the change of %s in %s" % (rel, p["key"]))
        with self._write_lock, self._execution_guard(session, run):
            st2, cur2 = current()
            if cur2 != cur or common.file_version(st2) != common.file_version(st) or owner() != target:
                raise ValueError("%s changed while the change waited for approval - read it and try again" % path)
            self._agent_write_busy(session, root)
            for i in range(1, len(parts)):   # write_file: missing directories, created without following links
                d = os.sep.join(parts[:i])
                if not common.safe_is_dir(root, d):
                    fd = common._open_dir(root, parts[:i - 1])
                    try:
                        os.mkdir(parts[i - 1], 0o755, dir_fd=fd)
                    finally:
                        os.close(fd)
            common.safe_write(root, rel, data, mode=(st2.st_mode & 0o7777) if st2 else 0o644,
                              exact_mode=bool(st2), expected=st2, create=st2 is None)
        audit({"event": "session-write", "session": session.id, "project": p["key"], "path": rel,
               "bytes": len(data), "created": st2 is None})
        self._files_cache.pop(p["key"], None)
        symbols.index_for(p["key"]).update(root, rel)
        return {"project": p["key"], "path": rel, "created": st2 is None, "bytes": len(data)}

    def _agent_write_busy(self, session, root: str) -> None:
        busy = [x for x in self._same_tree(root) if x.state == "working" and x.id != session.id]
        if busy:
            raise ValueError("session \"%s\" is working in that tree - try again when it stops" % busy[0].title)

    @staticmethod
    def _agent_write_card(session, key: str, rel: str, cur: bytes | None, data: bytes) -> str:
        """The card: what changes, as a unified diff (a new file: all of it), and warnings."""
        import difflib
        try:
            a = [] if cur is None else cur.decode("utf-8").splitlines(keepends=True)
            b = data.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            raise ValueError("cannot preview non-UTF-8 content exactly") from None
        lines = difflib.unified_diff(a, b, "a/" + rel if cur is not None else "/dev/null", "b/" + rel, n=3)
        diff = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)
        warn = []
        if AUTO_RUN & set(rel.split(os.sep)):
            warn.append("⚠ a file the host runs on its own (direnv, IDE, hooks, CI)")
        elif BUILD_FILES.search(rel.replace(os.sep, "/")):
            warn.append("⚠ build / executable file - it runs when you or another session use it")
        head = "Session %s wants to %s in project %s:\n%s (%d B)" % (
            session.title, "create a file" if cur is None else "change a file", key, rel, len(data))
        if len(diff) > CARD_DIFF_MAX or "\0" in diff or gitlab.scrub_text(diff) != diff:
            raise ValueError("the complete diff cannot be previewed safely - review a smaller text change")
        return "\n".join([head, *warn, "", diff])

    # ------------------------------------------------------------ git history (9.7 #3 #7)
    def git_file_diff(self, key: str, path: str) -> str:
        p, root, rel, full = self._pfile(key, path)
        lexical = os.path.join(root, os.path.normpath(path.strip()))
        if os.path.isdir(full) and not os.path.islink(lexical):
            raise ValueError("%s is a directory" % path)
        top, grel, rh = self._in_repo(p, full)
        # _pfile authorized the target; Git must compare the link itself, not that target.
        grel = os.path.relpath(lexical, top)
        if grel == ".." or grel.startswith("../") or rh(grel):
            raise projectfs.FsError("%s is outside the repository (or .git)" % grel)
        return gitops.file_diff(top, grel, rh, GUI_WITHHELD, symlink_text=True)

    def git_log(self, key: str, path: str = "", n: int = 50) -> dict:
        p = self.gui_project(key)
        if path and os.path.normpath(path) != ".":
            full, _ = projectfs._resolve(p["path"], path, guard.is_git_path)
            top, grel, _ = self._in_repo(p, full)
            return {"commits": gitops.commits(top, n, grel, follow=not os.path.isdir(full))}
        return {"commits": gitops.commits(self._top(p), n)}

    def git_blame(self, key: str, path: str) -> dict:
        p, root, rel, full = self._pfile(key, path)
        st = common.safe_stat(root, rel)
        if st.st_size > BLAME_MAX:
            raise projectfs.TooLarge("%s is larger than 2 MiB - no blame" % path)
        top, grel, _ = self._in_repo(p, full)
        raw = common.safe_read(root, rel, BLAME_MAX + 1)
        if b"\0" in raw[:8192]:
            raise projectfs.Binary("%s looks binary - no blame" % path)
        if not gitops.is_tracked(top, grel):
            return {"lines": [{"line": i, "commit": "", "author": "", "time": 0, "summary": "", "text": t}
                              for i, t in enumerate(projectfs.split_lines(raw.decode("utf-8", "replace")), 1)]}
        return {"lines": gitops.blame(top, grel)}

    def git_graph(self, key: str, n: int = 80) -> dict:
        return {"lines": gitops.graph(self._top(self.gui_project(key)), n)}

    def git_show(self, key: str, commit: str) -> str:
        """A commit of the project's repository - all of it (the human owns the repository, K12);
        only a `.git` path (or an unparseable diff header) is withheld."""
        p = self.gui_project(key)
        return gitops.show(self._top(p), commit, guard.is_git_path, GUI_WITHHELD)

    # ------------------------------------------------------------ Git window (9.25): branches, worktrees, log
    def _git_base(self, p: dict) -> dict:
        """The project whose `.claude/worktrees` holds the worktrees: p itself, or the base of a worktree project."""
        return self.gui_project(p["base"]) if p.get("base") else p

    def _live_in(self, path: str) -> list:
        """Live sessions whose checkout IS this work tree, shown as context in the human Git window."""
        real = os.path.realpath(path)
        return [s for s in list(self.sessions.values()) if s.kind == "project" and s.path and not s.hidden
                and s.state in self.SANDBOX_STATES and os.path.realpath(s.path) == real]

    def git_branches(self, key: str) -> dict:
        """GET /api/git/branches: gitops.branches + per worktree its project key (a worktree in
        `<base>/.claude/worktrees/<name>` opens as `<base>@<name>`, one elsewhere by the name git registered it
        under, projects.worktree) and the live sessions in it."""
        return self._git_branches(self.gui_project(key))

    def _git_branches(self, p: dict) -> dict:
        top = self._top(p)
        out = gitops.branches(top)
        base = self._git_base(p)
        wroot = os.path.realpath(os.path.join(base["path"], projects.WORKTREES))
        for w in out["worktrees"]:
            name = os.path.basename(w["path"])
            if w["path"] != os.path.realpath(base["path"]) and os.path.dirname(w["path"]) != wroot:
                # elsewhere: the name git registered it under (`.git/worktrees/<name>`), when that resolves back here
                gd = projects.worktree_gitdir(base["path"], w["path"])
                name = os.path.basename(gd) if gd else ""
            wt = projects.worktree(base, name) if name and w["path"] != os.path.realpath(base["path"]) else None
            w["key"] = base["key"] if w["path"] == os.path.realpath(base["path"]) else (
                wt["key"] if wt and wt["path"] == w["path"] else "")
            w["sessions"] = [s.id for s in self._live_in(w["path"])]
        return dict(out, project=p["key"], base=base["key"], root=top)

    def git_branch_op(self, key: str, body: dict) -> dict:
        """POST /api/git/branch {project, action: switch|create|delete, name, start?, checkout?, force?}."""
        p = self.gui_project(key)
        top = self._top(p)
        action, name = str(body.get("action") or ""), str(body.get("name") or "").strip()
        if action == "switch":
            r = gitops.switch(top, name)
        elif action == "create":
            r = gitops.create_branch(top, name, str(body.get("start") or "").strip(), bool(body.get("checkout")))
        elif action == "delete":
            r = gitops.delete_branch(top, name, bool(body.get("force")))
        else:
            raise ValueError("unknown branch action %r" % action)
        audit({"event": "git-branch", "project": p["key"], "action": action, "name": name,
               "force": bool(body.get("force")), "done": r.get("deleted", True)})
        self.bump()
        return r

    def git_remote_op(self, key: str, action: str, mode: str = "ff-only", *, push_target: bool = False) -> dict:
        """POST /api/git/fetch | /api/git/pull {project}: fetch --all --prune, pull --ff-only or an explicitly chosen merge."""
        p = self.gui_project(key)
        top = self._top(p)
        if action == "fetch":
            r = gitops.fetch(top)
        elif action == "pull":
            r = gitops.pull(top, mode, push_target=push_target)
        else:
            raise ValueError("unknown git action %r" % action)
        audit({"event": "git-" + action, "project": p["key"]})
        self.bump()
        return r

    def _worktree_unshielded(self, path: str) -> list[str]:
        """Titles of the live sessions that mount `path` (a worktree about to be created) without hiding it: old
        sandboxes carry per-file wildcard matches only, so its hidden files are readable through their parent
        mount until they restart. Every alias of the mount must hide it, a broad directory include too."""
        if not self.policy.get("candidates"):
            return []
        out = []
        for session in list(self.sessions.values()):
            if session.hidden or session.kind != "project" or session.state not in self.SANDBOX_STATES:
                continue
            views = [c for c in session.coverage or [] if isinstance(c.get("root"), str)
                     and guard._inside(path, os.path.realpath(c["root"]))]
            possible = [session.path] + list(session.mount_roots or [])
            if not views and not any(r and guard._inside(path, os.path.realpath(r)) for r in possible):
                continue   # e.g. a sibling worktree, with no mount of the parent checkout
            safe = bool(views) and session.state not in self.PRE_SANDBOX_STATES
            for c in views:
                root = os.path.realpath(c["root"])
                rel = os.path.relpath(path, root)
                safe = safe and any(rel.startswith(o + "/") and os.path.isdir(os.path.join(root, o))
                                    and not os.path.islink(os.path.join(root, o))
                                    for o in guard.intact_overmounts(c) or [])
            if not safe:
                out.append(session.title or session.id)
        return out

    @quietwindow.managed("worktree")
    def git_worktree_op(self, key: str, body: dict) -> dict:
        """POST /api/git/worktree {project, action: add|remove, name, branch?, new?, start?, force?}: worktrees live in
        `<base>/.claude/worktrees/<name>` (the repo convention), opened as project `<base>@<name>`. A remove that would
        delete ignored files answers {removed: "", ignored} and changes nothing without force."""
        base = self._git_base(self.gui_project(key))
        top = self._top(base)
        action, name = str(body.get("action") or ""), str(body.get("name") or "").strip()
        path = projects.worktree_path(base, name)
        if action == "add":
            # The GUI is the human's; live sessions do not veto creating a checkout - but one whose sandbox does
            # not shield it is named in a warning (review 2026-10-31, B2: the user chose a warning, not a veto).
            unshielded = self._worktree_unshielded(path)
            branch = str(body.get("branch") or name).strip()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            gitops.ensure_excluded(top, "/" + projects.WORKTREES.replace(os.sep, "/") + "/")
            r = gitops.worktree_add(top, path, branch, bool(body.get("new")), str(body.get("start") or "").strip())
            self.forget_root(path)
            if not self.record_worktree_root(base["path"], path):
                raise gitops.GitError("the worktree was created, but its repository could not be verified - "
                                      "Piper does not open it (see the audit log)")
            r["key"] = "%s@%s" % (base["key"], name)
            if unshielded:
                r["warning"] = ("%s can read the hidden files of this worktree until %s restarted" % (
                    ", ".join('session "%s"' % t for t in unshielded[:3]), "it is" if len(unshielded) == 1 else "they are"))
        elif action == "remove":
            wt = projects.worktree(base, name)
            if wt is None:
                raise ValueError("no worktree %r of %s" % (name, base["key"]))
            r = gitops.worktree_remove(top, wt["path"], body.get("force") is True)
            if not r["removed"]:
                return r
            self.forget_root(wt["path"])
            self.forget_worktree_stack(wt["path"])
        else:
            raise ValueError("unknown worktree action %r" % action)
        audit({"event": "git-worktree", "project": base["key"], "action": action, "name": name,
               "branch": r.get("branch", "")})
        self.bump()
        return r

    def git_graph_rows(self, key: str, n: int = 300, ref: str = "") -> dict:
        return {"rows": gitops.graph_rows(self._top(self.gui_project(key)), n, ref)}

    def git_commit_detail(self, key: str, commit: str) -> dict:
        return gitops.commit_detail(self._top(self.gui_project(key)), commit, guard.is_git_path)

    def git_blob(self, key: str, commit: str, path: str, side: str) -> dict:
        return gitops.commit_blob(self._top(self.gui_project(key)), commit, path, side, guard.is_git_path)

    # ------------------------------------------------------------ CI + merge requests (9.7 #7)
    def _gl_pick(self, p: dict) -> tuple[str | None, list[str]]:
        if not features.on("gitlab"):
            return None, []
        allowed = self._gl_projects(p)
        own = self.origin_gl(p["path"])
        return (own if own in allowed else (allowed[0] if allowed else None)), allowed

    def _gh_pick(self, p: dict) -> tuple[github.GitHub | None, str | None, list[str]]:
        """W23: (client, scope entry, allowed) of a checkout on GitHub - its origin's repository
        first; (None, None, allowed) while the module is off, without a repository or a `gh` login."""
        if not features.on("github"):
            return None, None, []
        allowed = self._gh_projects(p)
        own = (self.origin_gh(p["path"]) or "").lower()
        entry = next((a for a in allowed if a.lower() == own), allowed[0] if allowed else None)
        if not entry:
            return None, None, allowed
        host, _ = github.split(entry)
        if host not in self.github_hosts():
            return None, None, allowed
        tok = github.token(host)
        return (github.GitHub(host, tok, opener=getattr(self, "github_opener", None)) if tok else None), entry, allowed

    def git_ci(self, key: str) -> dict:
        p = self.gui_project(key)
        forges = (features.on("gitlab"), features.on("github"))
        if not any(forges):
            self._ci_cache.pop(p["key"], None)
            return {"project": p["key"], "pipeline": None, "mr": None}
        hit = self._ci_cache.get(p["key"])
        if hit and len(hit) == 3 and hit[2] == forges and time.time() - hit[0] < CI_TTL:
            return hit[1]
        top = self._top(p)
        branch = gitops.current_branch(top)
        out = {"project": p["key"], "branch": branch, "pipeline": None, "mr": None}
        glp, allowed = self._gl_pick(p)
        tok = gitlab.token()
        if glp and tok and branch and branch != "HEAD":
            out["gitlab"] = glp
            gl = gitlab.GitLab(self.gitlab_host(), tok, opener=self.gitlab_opener)
            try:
                out["pipeline"] = gitlab.latest_pipeline(gl, glp, branch, allowed)
                out["mr"] = gitlab.open_mr(gl, glp, branch, allowed)
            except gitlab.GitLabError as e:
                out["error"] = str(e)
        elif not glp and branch and branch != "HEAD" and self._gh_pick(p)[1]:   # W23: Actions + the open PR
            gh, entry, allowed = self._gh_pick(p)
            out["github"] = entry
            if gh is None:
                out["note"] = "piperd has no GitHub login (gh auth login --hostname %s)" % github.split(entry)[0]
            else:
                try:
                    out["pipeline"] = github.latest_pipeline(gh, github.split(entry)[1], branch, allowed)
                    out["mr"] = github.open_mr(gh, github.split(entry)[1], branch, allowed)
                except gitlab.GitLabError as e:   # GitHubError
                    out["error"] = str(e)
        elif features.on("gitlab") and not tok:
            out["note"] = "piperd has no GitLab token (sh scripts/piper.sh gitlab-token < pat.txt)"
        elif features.on("gitlab") and not glp:
            out["note"] = "the checkout has no GitLab project (projects.json / origin)"
        self._ci_cache[p["key"]] = (time.time(), out, forges)
        return out

    def mr_draft(self, key: str, target: str = "") -> dict:
        p = self.gui_project(key)
        top = self._top(p)
        branch = gitops.current_branch(top)
        target = (target or "").strip()
        if not target:
            glp, allowed = self._gl_pick(p)
            tok = gitlab.token()
            if glp and tok:
                try:
                    gl = gitlab.GitLab(self.gitlab_host(), tok, opener=self.gitlab_opener)
                    target = gitlab.default_branch(gl, glp, allowed) or ""
                except gitlab.GitLabError:
                    target = ""
            elif not glp:   # W23: the GitHub repository's default branch
                gh, entry, allowed = self._gh_pick(p)
                if gh is not None:
                    try:
                        target = github.default_branch(gh, github.split(entry)[1], allowed) or ""
                    except gitlab.GitLabError:
                        target = ""
            if not target:
                target = next((c for c in ("master", "main") if gitops.ref_exists(top, "origin/" + c)
                               or gitops.ref_exists(top, c)), "master")
        gitops.check_branch(top, target)
        base = next((r for r in ("origin/" + target, target) if gitops.ref_exists(top, r)), None)
        subs = gitops.subjects(top, base) if base else []
        return {"project": p["key"], "source": branch, "target": target,
                "title": (subs[0] if subs else branch)[:255],
                "description": "\n".join("- " + s for s in subs)}

    def create_mr(self, key: str, title: str, description: str, target: str, draft: bool) -> dict:
        p = self.gui_project(key)
        top = self._top(p)
        branch = gitops.current_branch(top)
        up = gitops.upstream(top)
        if not up:
            raise ValueError("push first: %s has no upstream branch" % branch)
        ahead = gitops.status(top)["ahead"]
        if ahead:
            raise ValueError("push first: %d commit(s) of %s are not pushed" % (ahead, branch))
        gitops.check_branch(top, target)
        source = up.split("/", 1)[1] if "/" in up else branch
        glp, allowed = self._gl_pick(p)
        title = str(title or "").strip()
        if not glp:
            gh, entry, gh_allowed = self._gh_pick(p)
            if not entry:
                raise ValueError("the checkout has no GitLab project / GitHub repository (projects.json / origin)")
            if gh is None:
                raise ValueError("piperd has no GitHub login (gh auth login --hostname %s)" % github.split(entry)[0])
            # W23: a pull request - GitHub has a real draft flag, the title stays as written
            mr = github.create_mr(gh, github.split(entry)[1], gh_allowed, source, target, title,
                                  str(description or ""), draft=bool(draft))
            audit({"event": "gui-pr", "project": p["key"], "github": entry, "iid": mr.get("iid"), "source": source,
                   "target": target})
            self._ci_cache.pop(p["key"], None)
            return mr
        if draft and not re.match(r"(?i)^(draft:|\[draft\]|wip:)", title):
            title = "Draft: " + title
        gl = gitlab.GitLab(self.gitlab_host(), gitlab.token(), opener=self.gitlab_opener)
        mr = gitlab.create_mr(gl, glp, allowed, source, target, title, str(description or ""))
        audit({"event": "gui-mr", "project": p["key"], "gitlab": glp, "iid": mr.get("iid"), "source": source,
               "target": target})
        self._ci_cache.pop(p["key"], None)
        return mr

    # ------------------------------------------------------------ dev stack through a provider (9.7 #8)
    def stack_overview(self) -> dict:
        """List the provider's running stacks once, including independently managed children."""
        if not features.on("stack_overview") or not features.on("stack"):
            raise ValueError("running stacks feature is disabled")
        try:
            provider = self._stack()
        except stackview.StackError:
            return {"supported": False, "stacks": []}
        inventory = getattr(provider, "running_stacks", None)
        if not callable(inventory):
            return {"supported": False, "stacks": []}
        rows, seen = [], set()
        for item in inventory():
            if not isinstance(item, dict):
                continue
            root = item.get("root")
            if not isinstance(root, str) or not os.path.isabs(root) or "\0" in root:
                continue
            root = os.path.realpath(root)
            if root in seen:
                continue
            running = item.get("running", 0)
            if not isinstance(running, int) or isinstance(running, bool) or running <= 0:
                continue
            seen.add(root)
            parent = item.get("parent")
            parent = os.path.realpath(parent) if isinstance(parent, str) and os.path.isabs(parent) and "\0" not in parent else ""
            total = item.get("total", running)
            total = max(running, total) if isinstance(total, int) and not isinstance(total, bool) else running
            rows.append({"root": root, "name": scrub(str(item.get("name") or os.path.basename(root)))[:200],
                         "parent": parent if parent != root else "", "running": running, "total": total,
                         "can_stop": item.get("can_stop") is True})
        return {"supported": True, "stacks": rows}

    @quietwindow.managed("stack")
    def stack_stop_all(self, roots) -> dict:
        """Queue stop for explicitly previewed provider roots; never remove containers or data."""
        if not isinstance(roots, list) or not roots or len(roots) > 500 or any(
                not isinstance(root, str) or not os.path.isabs(root) or "\0" in root for root in roots):
            raise ValueError("choose the running stacks to stop")
        selected = list(dict.fromkeys(os.path.realpath(root) for root in roots))
        overview = self.stack_overview()
        current = {row["root"]: row for row in overview["stacks"]}
        if any(root not in current or not current[root]["can_stop"] for root in selected):
            raise ValueError("the running stacks changed or cannot be stopped; refresh the list")
        provider = self._stack()
        # A parent may stop children too. Dispatch every independent child first, once.
        def depth(root):
            seen = set()
            while root in current and root not in seen:
                seen.add(root)
                root = current[root]["parent"]
            return len(seen)
        results = []
        for root in sorted(selected, key=depth, reverse=True):
            try:
                job = provider.verb(root, "stop", "")
                results.append({"root": root, "job": stackview.job_view(job) if job.get("id") else None})
                audit({"event": "gui-stack-stop", "root": root, "job": job.get("id")})
            except (stackview.StackError, ValueError, OSError) as e:
                results.append({"root": root, "error": scrub(str(e))[:500]})
        return {"ok": all("error" not in row for row in results), "results": results}

    def stack_overview_job(self, root: str, jid: str) -> dict:
        """Expose a global stop job only with its provider-confirmed stack identity."""
        if not features.on("stack_overview") or not features.on("stack"):
            raise ValueError("running stacks feature is disabled")
        stackview.check_job(jid)
        if not os.path.isabs(root) or "\0" in root:
            raise ValueError("invalid stack root")
        job = self._stack().job(jid)
        if os.path.realpath(str(job.get("root") or "")) != os.path.realpath(root):
            raise ValueError("this job does not belong to the stack")
        result = stackview.job_view(job)
        result["error"] = scrub(str(result.get("error") or ""))[:500]
        return result

    def _stack(self):
        """The stack provider an extension supplies (stackview.py), else StackError."""
        for make in extensions.each("stack_provider"):
            prov = make(self)
            if prov is not None:
                return prov
        raise stackview.StackError("no dev stack provider (an extension supplies one)")

    def _stack_up(self) -> bool:
        """Whether the provider answers (the Stack section and the Stacks link only make sense then)."""
        try:
            return bool(self._stack().up())
        except Exception:  # noqa: BLE001 - no provider, or it failed: no stack
            return False

    def _stack_dash(self) -> str:
        try:
            return str(self._stack().dashboard_url() or "")
        except stackview.StackError:
            return ""

    def _stack_wt(self, p: dict) -> dict:
        prov = self._stack()
        w = self.stack_worktree(p["path"])
        if not w:
            hint = str(getattr(prov, "NO_STACK", "") or "")
            raise stackview.StackError("no dev stack for %s%s" % (p["path"], " (%s)" % hint if hint else ""))
        return w

    def stack_status(self, key: str) -> dict:
        p = self.gui_project(key)
        dash = self._stack_dash()
        try:
            w = self._stack_wt(p)
            st = self._stack().status(w["root"])
        except stackview.StackError as e:
            return {"stack": None, "services": [], "dashboard": dash, "error": str(e)}
        out = {"stack": str(w.get("name") or w["root"]), "services": stackview.service_rows(st), "dashboard": dash}
        if st.get("ps_err"):
            out["error"] = scrub(str(st["ps_err"]))[:500]
        return out

    def stack_view(self, key: str) -> dict:
        """stack_status() with what the panel acts on: the provider's card (per-service verbs,
        primary action, links) and the stack's running or lately ended job. A provider without
        the card falls back to the plain status (no actions but Logs and Restart).
        A linked worktree adds `worktree` {mode main|own, main}: whose stack this is; "own" with
        no stack yet is the panel's "Set up and start" state (its setup job in `jobs`)."""
        p = self.gui_project(key)
        out = self._stack_view(p)
        link = self.worktree_link(p["path"])
        if link:
            out["worktree"] = {"mode": self.worktree_stack_mode(link["top"]), "main": link["main_top"]}
            if out["worktree"]["mode"] == "own" and not out.get("stack"):
                out.pop("error", None)   # not a failure: nothing set up yet
                try:
                    out["jobs"] = stackview.stack_jobs(self._stack().jobs(), link["top"], time.time(), self._stack_seen)
                except stackview.StackError as e:
                    out["error"], out["jobs"] = str(e), []
                for j in out["jobs"]:
                    j["error"] = scrub(j["error"])
        return out

    def _stack_view(self, p: dict) -> dict:
        key = p["key"]
        dash = self._stack_dash()
        try:
            td = self._stack()
            w = self._stack_wt(p)
        except stackview.StackError as e:
            return {"stack": None, "services": [], "dashboard": dash, "error": str(e)}
        try:
            card = td.dash(w["root"])
        except stackview.StackError:
            return self.stack_status(key)
        if card is None:
            return self.stack_status(key)
        if card.get("error") and not card.get("services"):
            # the provider could not build the card (a broken stack definition, ...) - its
            # empty placeholder would hide running containers; the plain status still lists them
            out = self.stack_status(key)
            out["error"] = scrub("the provider's card failed: %s%s" % (
                card["error"], " - " + out["error"] if out.get("error") else ""))[:500]
            return out
        out = dict(stackview.dash_view(card), stack=str(w.get("name") or w["root"]), dashboard=dash)
        if out.get("error"):
            out["error"] = scrub(out["error"])[:500]
        try:
            out["jobs"] = stackview.stack_jobs(td.jobs(), w["root"], time.time(), self._stack_seen)
        except stackview.StackError:
            out["jobs"] = []
        for j in out["jobs"]:
            j["error"] = scrub(j["error"])
        return out

    def _worktree_of(self, key: str) -> tuple[dict, dict]:
        p = self.gui_project(key)
        link = self.worktree_link(p["path"])
        if not link:
            raise ValueError("%s is not a linked worktree of a recorded main checkout" % p["key"])
        return p, link

    def stack_mode(self, key: str, mode: str) -> dict:
        """The worktree's choice: the main checkout's stack or its own - the Stack panel, HTTP dev, the DB
        view's dev connection and existing sessions' stack access follow it; nothing is started or stopped"""
        p, link = self._worktree_of(key)
        self.set_worktree_stack_mode(link["top"], mode)
        audit({"event": "gui-stack-mode", "project": p["key"], "mode": mode})
        return {"ok": True, "mode": mode}

    @quietwindow.managed("stack")
    def stack_setup(self, key: str) -> dict:
        """"Set up and start": the provider's adopt job (verb worktree_adopt) for the worktree checkout,
        then the worktree uses its own stack"""
        p, link = self._worktree_of(key)
        r = self._stack().adopt(link["top"])
        self.set_worktree_stack_mode(link["top"], "own")
        audit({"event": "gui-stack-setup", "project": p["key"], "job": r.get("id")})
        return {"ok": True, "job": {"id": str(r.get("id") or ""), "verb": "worktree_adopt", "state": "running",
                                    "stage": "", "rc": None, "error": "", "started": int(time.time()), "services": []}}

    @quietwindow.managed("stack")
    def stack_action(self, key: str, verb: str, service: str = "") -> dict:
        p = self.gui_project(key)
        stackview.check_service(service)
        if verb not in stackview.VERBS:
            raise ValueError("verb %r is not offered here (the stack's own dashboard has it)" % verb)
        w = self._stack_wt(p)
        r = self._stack().verb(w["root"], verb, service)
        audit({"event": "gui-stack-" + verb, "project": p["key"], "service": service or "*", "job": r.get("id")})
        return {"ok": True, "job": stackview.job_view(r) if r.get("id") else None}

    def _stack_own_job(self, key: str, jid: str) -> tuple[object, dict]:
        """the job, only when it belongs to this project's stack (a 404 otherwise)"""
        p = self.gui_project(key)
        stackview.check_job(jid)
        link = self.worktree_link(p["path"])
        try:
            roots = {os.path.realpath(self._stack_wt(p)["root"])}
        except stackview.StackError:   # a worktree setting up its own stack has none registered yet
            if not link or self.worktree_stack_mode(link["top"]) != "own":
                raise
            roots = set()
        td = self._stack()
        j = td.job(jid)
        jroot = os.path.realpath(str(j.get("root") or ""))
        # the worktree's own setup stays reachable after "Use main" switched the panel away from it
        mine = jroot in roots or (link and j.get("verb") == "worktree_adopt" and jroot == os.path.realpath(link["top"]))
        # the panel's own kinds only: an exec transcript or a restore stays the dashboard's
        if not mine or j.get("verb") not in stackview.PANEL_JOBS:
            raise KeyError("no such job of this stack")
        return td, j

    def stack_job_log(self, key: str, jid: str, offset: int = 0) -> dict:
        td, j = self._stack_own_job(key, jid)
        r = td.job_log(jid, offset)
        state = str(r.get("state") or j.get("state") or "")
        if state != "running" and j.get("state") == "running":
            j = td.job(jid)   # it ended between the two reads: rc and the error tail are in the new JSON
        # the human's own job log, never sent to a session: not scrubbed (L4), like stack_logs
        return {"job": stackview.job_view(j), "offset": int(r.get("offset") or 0), "chunk": str(r.get("chunk") or ""),
                "state": state}

    def stack_job_cancel(self, key: str, jid: str) -> dict:
        td, _ = self._stack_own_job(key, jid)
        r = td.cancel(jid)
        audit({"event": "gui-stack-cancel", "project": self.gui_project(key)["key"], "job": jid})
        return {"ok": True, "state": str(r.get("state") or ""), "signalled": bool(r.get("signalled"))}

    def stack_logs(self, key: str, service: str, tail: int = 300) -> str:
        p = self.gui_project(key)
        stackview.check_service(service)
        return self._stack().logs(self._stack_wt(p)["root"], service, tail)

    @quietwindow.managed("stack")
    def stack_restart(self, key: str, service: str) -> dict:
        p = self.gui_project(key)
        stackview.check_service(service)
        w = self._stack_wt(p)
        r = self._stack().restart(w["root"], service)
        audit({"event": "gui-stack-restart", "project": p["key"], "service": service or "*", "job": r.get("id")})
        return {"ok": True, "job": r.get("id")} if r.get("id") else {"ok": True}

    # ------------------------------------------------------------ turn snapshots (9.7 #2)
    def _turn_event(self, s, ev: str, e: dict) -> None:
        """A hook event of a project session (untrusted: only WHEN to snapshot, never what)."""
        ts = e.get("ts")
        ok = isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts)   # NaN would stick in turn_seen
        ts = float(ts) if ok else time.time()
        now = time.time()
        if now - ts > EVENT_MAX_AGE:
            return
        ts = min(ts, now)   # a future stamp (the sandbox writes it) must not block every later turn
        last = s.turns[-1] if s.turns else None
        stamp = max(float(last.get("started") or 0), float(last.get("ended") or 0)) if last else 0.0
        with self._turn_lock:
            if ts <= max(stamp, s.turn_seen):
                return
            s.turn_seen = ts
            if ev == "UserPromptSubmit":
                s.review_pending = False
                s.save_activity()
            raw = str(e.get("prompt") or "") if ev == "UserPromptSubmit" else ""
            prompt = common.no_bidi(scrub(raw[:8192]))[:tracks.PROMPT_MAX]   # shown as Last turn (E25)
            native = getattr(s, "claude_session", None)
            tags = {"claude_session": native if e.get("session_id") in (None, native) else False, "prompt_cut": len(raw) >= tracks.PROMPT_MAX}
            s.turn_q.append((ev, ts, prompt, e.get("_human"), tags))   # _human comes from piperd, never the hook file
            if s.turn_busy:
                return
            s.turn_busy = True
        threading.Thread(target=self._turn_worker, args=(s,), daemon=True, name="snap-" + s.id).start()

    def _fsedit_event(self, s, e: dict) -> None:
        """PostToolUse of an editing tool: the GUI re-reads what the agent wrote.
        Untrusted, a hint only: a path outside the session's checkout or `.git` is dropped; a known editing tool without a path (Codex apply_patch whose
        patch named none) counts as "unknown" - the GUI re-reads every open tab. Never touches
        the session state (working / waiting)."""
        ts = e.get("ts")
        if not isinstance(ts, (int, float)) or isinstance(ts, bool) or not math.isfinite(ts) \
                or time.time() - ts > EVENT_MAX_AGE:
            return   # a replay after a piperd restart
        raw = e.get("file_paths")
        paths = [x for x in raw if isinstance(x, str) and x][:50] if isinstance(raw, list) else []
        if isinstance(e.get("file_path"), str) and e["file_path"]:
            paths.insert(0, e["file_path"])
        tool = str(e.get("tool_name") or "").lower()
        if not paths and tool not in EDIT_TOOLS:
            return   # another tool (Codex sends PostToolUse for every tool)
        roots = {s.path.rstrip("/") + "/", os.path.realpath(s.path).rstrip("/") + "/"}
        rels = []
        for x in paths:
            if "\0" in x or len(x) > 4096:
                continue
            if x.startswith("/"):
                hit = [r for r in roots if x.startswith(r)]
                if not hit:
                    continue
                x = x[len(hit[0]):]
            x = os.path.normpath(x)
            if x in (".", "") or x == ".." or x.startswith("../") or x.startswith("/") \
                    or guard.is_git_path(x):
                continue
            rels.append(x)
        if paths and not rels:
            return   # every path outside the checkout or `.git`: nothing the GUI may show
        wt = next((n for n in (self._edited_worktree(s, r) for r in reversed(rels)) if n), "")   # the newest one
        now = time.time()
        with s.lock:
            moved = bool(wt) and s.agent_wt != wt
            if moved:
                s.agent_wt = wt
            s.fsedit_seq += 1
            if rels:
                for x in rels:
                    s.fsedits.append({"path": x, "ts": now})
            else:
                s.fsedit_unknown = s.fsedit_seq
        if moved:
            s.save_activity()   # Files keeps following it across a piperd restart
        self.bump()

    @staticmethod
    def _edited_worktree(s, rel: str) -> str:
        """The linked worktree an edit at `rel` (relative to the session's checkout) landed in: its name under
        `.claude/worktrees`; "" otherwise (the checkout itself, a worktree project's session, a folder there that
        is no linked worktree of this repository). Sticky on purpose: an edit in the checkout (a plan, a revert,
        a Codex path relative to its worktree) does not take Files back - only another worktree or its removal."""
        if "@" in str(s.project or ""):
            return ""   # the session already works in a worktree project: Files shows it
        prefix = projects.WORKTREES + os.sep
        if not rel.startswith(prefix):
            return ""
        name = rel[len(prefix):].split(os.sep, 1)[0]
        if not projects.WORKTREE_RX.match(name) or name in (".", "..") \
                or not projects.worktree_gitdir(s.path, os.path.join(s.path, projects.WORKTREES, name)):
            return ""
        return name

    @staticmethod
    def agent_worktree_state(s) -> dict | None:
        """/api/state "agent_worktree" of a session: {name, project, turn} of the linked worktree its agent last
        edited in (Files follows it; `turn`: the last turn snapshotted there, 0: none - its Review reloads on a
        change); None before that and once that worktree is gone."""
        with s.lock:
            name = s.agent_wt
        if not name:
            return None
        if not os.path.isfile(os.path.join(s.path, projects.WORKTREES, name, ".git")):
            with s.lock:   # the worktree was removed (merged, cleaned up): Files goes back to the checkout
                if s.agent_wt == name:
                    s.agent_wt = ""
            return None
        with s.lock:
            turn = next((t.get("n") or 0 for t in reversed(s.turns)
                         if isinstance((t.get("trees") or {}).get(name), dict) and t["trees"][name].get("to")), 0)
        return {"name": name, "project": "%s@%s" % (s.project, name), "turn": turn}

    @staticmethod
    def fsedit_state(s) -> dict | None:
        """/api/state "fsedit" of a session: {seq, paths (last 20 distinct, newest first),
        unknown (the seq of the last edit without a path, 0: none)}; None before the first edit."""
        with s.lock:
            seq = s.fsedit_seq
            if not seq:
                return None
            items = list(s.fsedits)
            unknown = s.fsedit_unknown
        out: list[str] = []
        for it in reversed(items):
            if it["path"] not in out:
                out.append(it["path"])
                if len(out) >= 20:
                    break
        return {"seq": seq, "paths": out, "unknown": unknown}

    def _snapshot(self, s, name: str = "snap.index", raw: bool = True) -> str:
        """raw: the disk bytes (turn snapshots, revert); else Git's clean/eol conversion, as a commit sees it."""
        with s.snap_lock:
            top = self._turn_top(s)
            os.makedirs(s.dir, mode=0o700, exist_ok=True)
            return gitops.snapshot(top, os.path.join(s.dir, name), self._snap_objects(s), strict=True, raw=raw,
                                   exclude=self._worktrees_exclude(s, top))

    def _worktrees_exclude(self, s, top: str) -> tuple[str, ...]:
        """The session's agent worktrees (`.claude/worktrees/<name>` holding a `.git`), relative to `top`: their own
        TreeView snapshots them, so a worktree the agent adds mid-turn is no gitlink in the checkout's turn - before
        the repository's info/exclude names it (Manager._exclude_worktrees). Other files there stay in."""
        rel = self._worktrees_rel(s, top)
        base = os.path.join(os.path.realpath(top), rel)
        try:
            names = sorted(os.listdir(base)) if rel else []
        except OSError:
            return ()
        return tuple(rel + "/" + n for n in names
                     if not os.path.islink(os.path.join(base, n)) and os.path.lexists(os.path.join(base, n, ".git")))

    @staticmethod
    def _worktrees_rel(s, top: str) -> str:
        """The session's agent worktrees directory (projects.WORKTREES under its path), relative to `top`, `/`-separated."""
        rel = os.path.relpath(os.path.join(os.path.realpath(s.path), projects.WORKTREES), os.path.realpath(top))
        return "" if rel == ".." or rel.startswith(".." + os.sep) else rel.replace(os.sep, "/")

    @staticmethod
    def _snap_objects(s) -> str:
        """The session's own object store for its snapshots (gitops.snap_env): in its
        directory, beside - never inside - the box the sandbox mounts."""
        return os.path.join(s.dir, "snap-objects")

    @staticmethod
    def _snap_gitdir(s) -> str:
        """The session's own repository of pinned snapshots of older versions (read, never written):
        pins now go to the repository's shared store (gitops.snapshot_store)."""
        return os.path.join(s.dir, "snap.git")

    @staticmethod
    def _turn_ref(s, name: str) -> str:
        """The pin of one snapshot: refs/piper/turns/<session>/<name>. A TreeView's (the session over its agent's
        worktree) live under the same session as `w<hash>_<tree>-<name>`, so removing the session unpins them too."""
        sid = str(s.id).split("~", 1)[0]
        tree = getattr(s, "tree", None)
        if tree:
            name = "w%s_%s-%s" % (hashlib.sha1(tree.encode()).hexdigest()[:8], re.sub(r"[^A-Za-z0-9]", "_", tree)[:40],
                                  name)
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sid) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("invalid snapshot reference")
        return "refs/piper/turns/" + sid + "/" + name

    def _pin_turn(self, s, tree: str, name: str) -> None:
        ref = self._turn_ref(s, name)
        with s.snap_lock:
            gitops.pin_snapshot(self._turn_top(s), self._snap_objects(s), self._snap_gitdir(s), ref, tree)

    LEFTOVER_S = 86400   # a temporary file this old belongs to no running write (a crash left it)

    def _prune_snapshots(self, s) -> None:
        """Daemon start: the loose copies of pinned objects and temporary files a crash left behind
        in the session's private stores (a long session otherwise kept every pinned version twice)."""
        objects = self._snap_objects(s)
        with s.snap_lock:
            gitops.prune_packed(self._turn_top(s), objects, self._snap_gitdir(s))
        cutoff = time.time() - self.LEFTOVER_S
        for folder, prefix in ((objects, "snapshot-"), (s.dir, self.SAVED_NAME + ".tmp.")):
            try:
                names = [n for n in os.listdir(folder) if n.startswith(prefix)]
            except OSError:
                continue
            for name in names:
                path = os.path.join(folder, name)
                try:
                    if os.lstat(path).st_mtime < cutoff:
                        os.unlink(path)
                except OSError:
                    pass

    def _drop_turn_snapshots(self, s) -> None:
        """Remove private refs and their objects when their session/worktree is forgotten."""
        with s.turn_action_lock, s.snap_lock:
            try:   # its refs in the repository's shared store; gc reclaims what no other session pins
                gitops.drop_snapshot_refs(s.id)
            except (OSError, ValueError, gitops.GitError) as e:
                print("piperd: snapshots of %s not unpinned (%s)" % (s.id, common.brief_error(e)), flush=True)
            shutil.rmtree(self._snap_gitdir(s), ignore_errors=True)
            shutil.rmtree(self._snap_objects(s), ignore_errors=True)
            trees = os.path.join(s.dir, "trees")   # TreeView stores: copies of the worktrees' files, hidden ones too
            for name in (os.listdir(trees) if os.path.isdir(trees) else []):
                shutil.rmtree(os.path.join(trees, name, "snap.git"), ignore_errors=True)
                shutil.rmtree(os.path.join(trees, name, "snap-objects"), ignore_errors=True)
            s.turns, s.reverts, s.revert_note, s.turn_failures = [], [], "", []
            with self._review_lock:
                for key in [k for k in self._live_last if k[0] == s.id]:
                    del self._live_last[key]
            self._drop_saved_review(s)
            s.review_pending, s.review_summary = False, {}
        s.save()

    @staticmethod
    def _turn_running(s) -> bool:
        return (s.state == "working" or bool(s.subagents or s.background_tasks)
                or bool(s.state not in ("exited", "error", "blocked") and s.turns
                        and not s.turns[-1].get("to") and not s.turns[-1].get("ended"))
                or any(ev == "UserPromptSubmit" for ev, *_ in s.turn_q))

    def review_done(self, sid: str) -> dict:
        s = self.git_view(sid)
        s = s.__dict__.get("_s", s)   # a TreeView: the NEW mark is the session's
        s.review_pending = False
        s.save()
        self.bump()
        return {"ok": True}

    def _turn_summary(self, s, frm: str, to: str) -> dict:
        counts = gitops.tree_numstat(self._turn_top(s), frm, to, self._snap_objects(s))
        rows = [v for p, v in counts.items() if not guard.is_git_path(p)]
        return {"files": len(rows), "add": sum(r["add"] or 0 for r in rows),
                "del": sum(r["del"] or 0 for r in rows), "turns": len(s.turns)}

    @staticmethod
    def _snapshot_reason(e: BaseException) -> str:
        """What the Review lane may say about a failed turn snapshot: the fail-closed refusal names
        config keys only; any other error text can carry paths, so only its type is kept."""
        text = str(e)
        if isinstance(e, gitops.GitError) and text.startswith("host git refused"):
            return common.no_bidi(scrub(text))[:300]
        return "the snapshot could not be taken (%s)" % type(e).__name__

    def _turn_failed(self, s, ev: str, ts: float, e: BaseException) -> None:
        """Keep safe snapshot failure diagnostics alongside the hook's actual turn boundary."""
        with s.lock:
            s.turn_failures = (list(s.turn_failures) + [{"ts": ts, "event": ev, "reason": self._snapshot_reason(e)}]
                               )[-TURN_FAILURES_MAX:]
        s.save_activity()
        self.bump()

    def _turn_worker(self, s) -> None:
        while True:
            with self._turn_lock:
                if not s.turn_q:
                    s.turn_busy = False
                    return
                ev, ts, prompt, human, *tags = s.turn_q.pop(0)
                tags = tags[0] if tags else {}
            with s.turn_action_lock:
                if s.hidden:
                    continue
                tree, unavailable = None, ""
                try:
                    tree = self._snapshot(s)
                except (gitops.GitError, OSError) as e:
                    print("piperd: snapshot %s failed (%s)" % (s.id, common.brief_error(e)), flush=True)
                    self._turn_failed(s, ev, ts, e)
                    unavailable = "Snapshot unavailable. Check disk space, permissions and repository settings."
                wts = self._tree_snapshots(s)   # after the checkout's: the agent's worktree never delays it
                try:
                    with s.lock:
                        turns = [dict(t) for t in s.turns]
                        last = turns[-1] if turns else None
                        is_open = last is not None and not last.get("ended") and not last.get("to")
                        if ev == "UserPromptSubmit":
                            if is_open:   # the previous turn never saw its Stop (interrupted)
                                if tree:
                                    self._pin_turn(s, tree, str(last["n"]))
                                last["to"], last["ended"] = tree, ts
                                if unavailable:
                                    last["unavailable"] = unavailable
                            n = (int(last["n"]) + 1) if last else 1
                            if tree:
                                self._pin_turn(s, tree, str(n) + "-start")
                            turns.append({"n": n, "prompt": prompt, "started": ts,
                                          "ended": None, "from": tree, "to": None,
                                          "human": human, **tags})   # the timesheet counts only a turn the human typed (None: cannot tell)
                            if unavailable:
                                turns[-1]["unavailable"] = unavailable
                        elif is_open:
                            if tree:
                                self._pin_turn(s, tree, str(last["n"]))
                            last["to"], last["ended"] = tree, ts
                            if unavailable:
                                last["unavailable"] = unavailable
                        else:
                            continue
                        self._tree_turn(s, turns, ev, is_open, wts)
                        s.turns = turns
                        if unavailable or turns[-1].get("unavailable"):
                            s.review_pending, s.review_summary = False, {}
                        elif ev != "UserPromptSubmit":
                            last["summary"] = self._turn_summary(s, last["from"], tree)
                            s.review_summary = self._turn_summary(s, turns[0]["from"], tree) \
                                if all(not t.get("unavailable") for t in turns) else {}
                            s.review_pending = bool(last["summary"]["files"] or any(
                                isinstance(r, dict) and (r.get("summary") or {}).get("files")
                                for r in (last.get("trees") or {}).values())) and not any(
                                queued == "UserPromptSubmit" for queued, *_ in s.turn_q)
                except (gitops.GitError, OSError, ValueError) as e:
                    self._turn_failed(s, ev, ts, e)
                    # Preserve this hook's boundary even if pinning or statistics failed.
                    print("piperd: could not pin turn snapshot for %s" % s.id, flush=True)
                    message = "Snapshot unavailable. Check disk space, permissions and repository settings."
                    with s.lock:
                        last = s.turns[-1] if s.turns else None
                        if last and not last.get("ended"):
                            last["ended"], last["unavailable"] = ts, message
                        if ev == "UserPromptSubmit" and (not last or last.get("started") != ts):
                            s.turns.append({"n": int(last["n"]) + 1 if last else 1, "prompt": prompt,
                                            "started": ts, "ended": None, "from": None, "to": None,
                                            "human": human, "unavailable": message, **tags})
                        elif last:
                            last["unavailable"] = message
                        s.review_pending, s.review_summary = False, {}
                s.save_activity()
                self.bump()
            if ev != "UserPromptSubmit" and tree:
                self._seed_later(s.id, tree)   # never in this loop: the next prompt's snapshot must not wait

    TREE_UNAVAILABLE = "Snapshot of the worktree unavailable."

    def _tree_snapshots(self, s) -> dict:
        """At a turn boundary: {worktree name: (TreeView, snapshot tree or None)} of the worktree the agent edits
        in (Session.agent_wt) and of every worktree the open turn snapshotted (to close it). A gone or untrusted
        worktree maps to (None, None)."""
        with s.lock:
            last = s.turns[-1] if s.turns else None
            names = set((last.get("trees") or {}) if last and not last.get("ended") and not last.get("to") else ())
            if s.agent_wt and s.kind == "project" and "@" not in str(s.project or ""):
                names.add(s.agent_wt)
        out = {}
        for name in sorted(names):
            view = snap = None
            try:
                view = self.git_view("%s~%s" % (s.id, name))
                snap = self._snapshot(view)
            except (KeyError, ValueError, gitops.GitError, OSError) as e:
                print("piperd: worktree snapshot %s~%s failed (%s)" % (s.id, name, common.brief_error(e)), flush=True)
            out[name] = (view, snap)
        return out

    def _tree_base(self, view) -> str | None:
        """The start of a worktree first seen at a turn's end (the agent entered it during the turn): where its
        branch left the checkout's HEAD, i.e. what `git worktree add` / EnterWorktree gave it; None if unknown."""
        try:
            top = self._turn_top(view)
            base = gitops._git(top, "merge-base", "HEAD", "main-worktree/HEAD").strip()
            return gitops._git(top, "rev-parse", "--verify", base + "^{tree}").strip() or None
        except (gitops.GitError, OSError, ValueError):
            return None

    def _tree_turn(self, s, turns: list, ev: str, is_open: bool, wts: dict) -> None:
        """Record the worktrees' snapshots in the session's turn records (under s.lock, in the turn worker):
        `trees[<name>] = {from, to, summary?, base?, unavailable?}`. A worktree first seen at a turn's end starts
        from its previous turn's end, else its branch point (`base`: the Review says so)."""
        if not wts:
            return
        last = turns[-2] if ev == "UserPromptSubmit" and len(turns) > 1 else turns[-1] if turns else None
        if is_open and last is not None:   # the turn that ends now
            recs = last.setdefault("trees", {})
            for name, (view, snap) in wts.items():
                rec = recs.get(name)
                if rec is None:
                    if view is None or snap is None:
                        continue
                    inc = tree_incarnation(view.path)
                    prev = next((t["trees"][name]["to"] for t in reversed(turns[:-1] if ev != "UserPromptSubmit" else turns[:-2])
                                 if (t.get("trees") or {}).get(name, {}).get("to")
                                 and t["trees"][name].get("inc") == inc), None)   # never a removed one's
                    rec = recs[name] = {"from": prev or self._tree_base(view), "to": None,
                                        "base": "previous" if prev else "branch", "inc": inc}
                    if not rec["from"]:
                        rec["unavailable"] = self.TREE_UNAVAILABLE
                if rec.get("to"):
                    continue
                if snap is None:
                    rec["unavailable"] = self.TREE_UNAVAILABLE
                    continue
                try:
                    self._pin_turn(view, snap, str(last["n"]))
                    if rec.get("from") and not rec.get("unavailable"):
                        self._pin_turn(view, rec["from"], str(last["n"]) + "-start")
                        rec["summary"] = self._turn_summary(view, rec["from"], snap)
                    rec["to"] = snap
                except (gitops.GitError, OSError, ValueError):
                    rec["unavailable"] = self.TREE_UNAVAILABLE
        if ev == "UserPromptSubmit" and turns:   # the turn that starts now: the worktree the agent edits in
            new = turns[-1]
            for name, (view, snap) in wts.items():
                if name != s.agent_wt or view is None or snap is None:
                    continue
                try:
                    self._pin_turn(view, snap, str(new["n"]) + "-start")
                    new.setdefault("trees", {})[name] = {"from": snap, "to": None,
                                                         "inc": tree_incarnation(view.path)}
                except (gitops.GitError, OSError, ValueError):
                    pass

    def _turn_top(self, s) -> str:
        if s.kind != "project":
            raise ValueError("only a project session has a working tree")
        # the root recorded before any sandbox ran (Manager.repo_top); git answering differently
        # now means a repository was planted in the project - snapshotting it would copy hidden
        # files into a .git the sandbox reads - refused
        top = self._session_top(s)
        if top is None:
            raise gitops.GitError("no trusted repository for this project: %s" % self.repo_top_why(s.path))
        return top

    def turns(self, sid: str) -> dict:
        s = self.git_view(sid)
        if s.kind != "project":
            return {"turns": [], "note": "%s has no working tree" % ("The Global agent" if s.kind == "advisor"
                                                                     else "All projects" if s.kind == "workspace"
                                                                     else "The production check")}
        notes = []
        sib = self.siblings(s)
        if sib:
            notes.append("%s also works in the same tree: the turn diff includes their changes too."
                         % ", ".join("\"%s\"" % x.title for x in sib))
        if not s.turns:
            notes.append("A snapshot is taken when a prompt is sent and when the turn ends." if not getattr(s, "tree", None)
                         else "The worktree is snapshotted with the session's turns from the first one the agent "
                              "edits in it.")
        elif any(t.get("base") == "branch" for t in s.turns):
            notes.append("The first turn in this worktree starts where its branch left the checkout (the agent "
                         "entered it during that turn).")
        with s.lock:
            out = {"turns": [dict(t) for t in s.turns]}
            failures = [dict(f) for f in s.turn_failures if isinstance(f, dict)]
        # A failed snapshot belongs to the first turn still open at that moment (or the next one):
        # that turn then spans several prompts, or the changes made meanwhile show only in All turns.
        for f in failures:
            ts = f.get("ts") if isinstance(f.get("ts"), (int, float)) else 0
            hit = next((t for t in out["turns"] if t.get("ended") is None or t["ended"] >= ts), None)
            if hit is not None:
                hit["failed"] = hit.get("failed", 0) + 1
        if failures:
            notes.append("%d turn snapshot%s could not be taken (latest: %s). A turn marked “snapshot failed” may hold "
                         "the changes of several prompts; changes made between recorded turns show only in All turns."
                         % (len(failures), "" if len(failures) == 1 else "s", failures[-1].get("reason") or "unknown"))
        # Also migrate snapshots made by older daemons before offering Revert.
        # Existing refs/objects are checked in batches, never with Git calls per turn.
        try:
            top = self._turn_top(s) if out["turns"] else None
        except gitops.GitError:
            top = None
        objects = self._snap_objects(s)
        try:
            refs = gitops.snapshot_refs(top, objects, self._snap_gitdir(s)) if top else {}
            trees = gitops.available_trees(top, [tree for t in out["turns"]
                                               for tree in (t.get("from"), t.get("to")) if tree], objects) if top else set()
            pins = {self._turn_ref(s, name): tree for t in out["turns"]
                    for tree, name in ((t["from"], str(t["n"]) + "-start"), (t.get("to"), str(t["n"])))
                    if tree in trees and refs.get(self._turn_ref(s, name)) != tree}
            if pins:
                with s.snap_lock:
                    if self._turn_top(s) != top:
                        raise gitops.GitError("review repository changed; refresh")
                    gitops.pin_snapshots(top, objects, self._snap_gitdir(s), pins)
        except (gitops.GitError, OSError, ValueError):
            trees = set()
        summaries = {}
        for t in out["turns"]:
            try:
                if t.get("unavailable") or not t.get("from"):
                    raise ValueError("snapshot is unavailable")
                for tree in (t["from"], t.get("to")):
                    if tree is None:
                        continue
                    if tree not in trees:
                        raise ValueError("snapshot is unavailable")
                # A running turn has no end snapshot yet: no summary (from-vs-from claimed "no files"
                # for its whole duration); the worker saves one when the turn finishes.
                if "summary" not in t and t.get("to"):
                    t["summary"] = self._turn_summary(s, t["from"], t["to"])
                    summaries[(t["n"], t["from"], t["to"])] = t["summary"]
            except (gitops.GitError, OSError, ValueError):
                t["unavailable"] = "Could not check: snapshot is unavailable"
        if top and self._turn_top(s) != top:
            raise gitops.GitError("review repository changed; refresh")
        if summaries:
            with s.lock:
                for t in s.turns:
                    key = (t["n"], t["from"], t.get("to"))
                    if key in summaries and "summary" not in t:
                        if getattr(s, "tree", None):
                            s.set_tree_turn(t["n"], summary=summaries[key])
                        else:
                            t["summary"] = summaries[key]
                s.save()
        out["reverts"] = [dict(r) for r in s.reverts if r.get("tree", "") == (getattr(s, "tree", None) or "")]
        if notes:
            out["note"] = " ".join(notes)
        return out

    def _turn_trees(self, s, frm: str, to: str) -> tuple[str, str, str]:
        top = self._turn_top(s)
        known = {t.get("from") for t in s.turns} | {t.get("to") for t in s.turns if t.get("to")}
        if frm not in known or not gitops.is_tree(top, frm, self._snap_objects(s)):
            raise ValueError("unknown snapshot %r" % frm)
        if to:
            if to not in known or not gitops.is_tree(top, to, self._snap_objects(s)):
                raise ValueError("unknown snapshot %r" % to)
        else:
            to = self._snapshot(s, "snap-now.index")   # "now": fresh, not stored
        return top, frm, to

    def _session_hidden(self, s):
        """sensitive(repo-relative) for a session's turn views - a mark only, the GUI's one
        definition (K11: Manager.gui_sensitive, project_hidden); hidden_for when the project is gone."""
        try:
            return self.gui_sensitive(self.gui_project(s.project), self._turn_top(s))
        except (KeyError, ValueError, gitops.GitError):
            return self.hidden_for(s)

    def _turn_gui_hidden(self, s):
        """What the turn views never show (repository-relative): `.git` only (K12 - the human owns
        the whole repository; a file hidden from Claude is the GUI's like any other)."""
        self._turn_top(s)   # the trusted root, or refused
        return guard.is_git_path

    def turn_files(self, sid: str, frm: str, to: str = "", *, pinned: bool = False) -> dict:
        s = self.git_view(sid)
        if pinned:
            top = self._turn_top(s)
            if not all(gitops.is_tree(top, tree, self._snap_objects(s)) for tree in (frm, to)):
                raise ValueError("unknown pinned tree")
        else:
            top, frm, to = self._turn_trees(s, frm, to)
        out = gitops.tree_files(top, frm, to, self._session_hidden(s), self._snap_objects(s))
        gone = self._turn_gui_hidden(s)
        try:
            flag = self.policy_flag(self.gui_project(s.project))
        except KeyError:
            flag = {"policy_unreadable": False}
        return dict({"from": frm, "to": to, "files": [f for f in out if not gone(f["path"])]}, **flag)

    def turn_diff(self, sid: str, frm: str, to: str = "", path: str = "") -> str:
        s = self.git_view(sid)
        rel = None if path in ("", ".") else path
        if rel is not None and (rel.startswith("/") or "\0" in rel or ".." in rel.split("/")):
            raise ValueError("invalid path %r" % path)
        hidden = self._turn_gui_hidden(s)
        if rel is not None and hidden(rel):
            raise projectfs.FsError("%s is inside .git" % rel)
        top, frm, to = self._turn_trees(s, frm, to)
        return gitops.tree_diff(top, frm, to, hidden, rel, self._snap_objects(s), GUI_WITHHELD)

    def turn_file_history(self, sid: str, path: str, *, live_to: str = "") -> dict:
        """The turns of a session in which one file changed, newest first, with
        +/- lines (None for a binary file). `path` is relative to the session's checkout;
        `diff_path` (repository-relative) is what GET .../turn ?diff= takes. An open turn is
        compared with the working tree now (a fresh snapshot, not stored)."""
        s = self.git_view(sid)
        if s.kind != "project":
            return {"turns": [], "diff_path": ""}
        rel = str(path or "")
        if not rel or rel.startswith("/") or "\0" in rel or ".." in rel.split("/"):
            raise ValueError("invalid path %r" % path)
        rel = os.path.normpath(rel)
        top = self._turn_top(s)
        grel = os.path.relpath(os.path.join(os.path.realpath(s.path), rel), top)
        hidden = self._turn_gui_hidden(s)
        if grel == ".." or grel.startswith("../") or hidden(grel):
            raise projectfs.FsError("%s is outside the repository (or .git)" % rel)
        objs = self._snap_objects(s)
        env = gitops.snap_env(top, objs)
        now = None
        out = []
        for i, t in enumerate(list(s.turns)):
            frm, to = t.get("from"), t.get("to")
            if t.get("unavailable") or (t.get("ended") and not to) or not frm or not gitops.is_tree(top, frm, objs):
                continue
            b = to
            if not to:
                if i != len(s.turns) - 1:
                    continue
                if now is None:
                    now = live_to or self._snapshot(s, "snap-now.index")
                b = now
            elif not gitops.is_tree(top, to, objs):
                continue
            rows = gitops._git(top, "diff-tree", "-r", "--no-renames", "--numstat", "-z", frm, b, "--",
                               gitops.literal(grel), env=env)
            # exactly this file: a directory path would list (and leak) every file below it
            rec = [x.split("\t", 2) for x in rows.split("\0") if x]
            hit = next((r for r in rec if len(r) == 3 and r[2] == grel), None)
            if hit is None:
                continue
            a, d = hit[0], hit[1]
            out.append({"index": i, "n": t.get("n"), "prompt": t.get("prompt") or "", "from": frm, "to": to,
                        "at": t.get("ended") or t.get("started"),
                        "add": int(a) if a.isdigit() else None, "del": int(d) if d.isdigit() else None})
        out.reverse()
        return {"turns": out, "diff_path": grel}

    def _revert_target(self, s, n: int, undo: str = "") -> tuple[str, dict | None]:
        if self._turn_running(s) or s.turn_busy or s.state in self.PRE_SANDBOX_STATES or s.state == "stopping":
            raise ValueError("Stop the turn first (Esc)")
        if undo:
            # only an Undo of this tree's revert: a tree id must never restore the checkout's files, nor the reverse
            entry = next((r for r in s.reverts if r["id"] == undo and not r.get("undone")
                          and r.get("tree", "") == (getattr(s, "tree", None) or "")), None)
            if not entry:
                raise ValueError("Undo revert is no longer available")
            return entry["before"], entry
        turn = next((t for t in s.turns if t["n"] == n and t.get("to") and not t.get("unavailable")), None)
        if not turn:
            raise ValueError("no finished snapshot for this turn")
        self._pin_turn(s, turn["to"], str(n))
        return turn["to"], None

    def _revert_files(self, s, current: str, target: str, entry: dict | None = None) -> list[dict]:
        """Only historical paths: never remove an unrelated, newly untracked file."""
        top, objects = self._turn_top(s), self._snap_objects(s)
        wts = self._worktrees_rel(s, top)
        changed = [p for p in gitops._git(top, "diff-tree", "-r", "--no-renames", "--name-only", "-z",
                                        current, target, env=gitops.snap_env(top, objects)).split("\0") if p]
        if entry:
            allowed = set(entry["paths"])
        else:
            allowed = set()
            for tree in {t[k] for t in s.turns for k in ("from", "to") if t.get(k)}:
                allowed.update(p for p in gitops._git(top, "ls-tree", "-r", "--name-only", "-z", tree,
                                                    env=gitops.snap_env(top, objects)).split("\0") if p)
        paths = sorted(set(changed) & allowed)
        before = gitops.tree_versions(top, current, paths, objects)
        after = gitops.tree_versions(top, target, paths, objects)
        # older snapshots stored an agent's worktree as a gitlink: that is the worktree's own, never reverted here
        paths = [p for p in paths if not (wts and (p + "/").startswith(wts + "/")
                                          and "160000" in (before[p]["mode"], after[p]["mode"]))]
        rows = []
        for path in paths:
            self._review_path(s, top, path)
            for version in (before[path], after[path]):
                if version["mode"] not in (None, "100644", "100755"):
                    raise ValueError("Could not check: %s is a symlink, submodule or directory; restore it manually" % path)
            version = self._working_version(s, top, path)
            if version["mode"] not in (None, "100644", "100755"):
                raise ValueError("Could not check: %s is not a regular file of at most 2 MiB" % path)
            row = {"path": path, "removed": after[path]["oid"] is None, "before": before[path], "after": after[path]}
            if row["removed"]:
                for turn in s.turns:
                    if turn.get("to") and gitops.tree_versions(top, turn["to"], [path], objects)[path]["oid"]:
                        row["added_in"] = turn["n"]
                        break
            rows.append(row)
        return rows

    def turn_revert_preview(self, sid: str, n: int = 0, undo: str = "") -> dict:
        s = self.git_view(sid)
        with s.turn_action_lock, self._write_lock:
            target, entry = self._revert_target(s, n, undo)
            current = self._snapshot(s, "revert-preview.index")
            return {"n": n, "undo": undo, "current": current, "files": self._revert_files(s, current, target, entry)}

    def turn_revert(self, sid: str, n: int = 0, current: str = "", undo: str = "") -> dict:
        """Back up first, then restore bytes/modes through GUI guards; HEAD/index never change."""
        s = self.git_view(sid)
        with s.turn_action_lock, self._write_lock:
            target, entry = self._revert_target(s, n, undo)
            top, objects = self._turn_top(s), self._snap_objects(s)
            before = self._snapshot(s, "revert-before.index")
            if not current or current != before:
                raise ValueError("Files changed since the preview; open Revert to here again")
            rows = self._revert_files(s, before, target, entry)
            p, root = self.gui_project(s.project), os.path.realpath(s.path)
            paths = [r["path"] for r in rows]
            if not paths:
                raise ValueError("No files need to be reverted")
            # A sibling may be writing paths absent from its PostToolUse hints: refuse the whole operation.
            if any(self._turn_running(x) for x in self._same_tree(top)):
                raise ValueError("Stop the turn first (Esc)")
            rels = {path: os.path.relpath(os.path.join(top, path), root) for path in paths}
            rule = self.project_hidden(p)
            writes = []
            for row in rows:
                path, rel = row["path"], rels[row["path"]]
                data = None
                if not row["removed"]:
                    size = int(gitops._git(top, "cat-file", "-s", row["after"]["oid"], env=gitops.snap_env(top, objects)))
                    if size > WRITE_MAX:
                        raise ValueError("Could not check: %s exceeds the 2 MiB file-write limit" % path)
                    data = gitops.read_blob(top, row["after"]["oid"], gitops.snap_env(top, objects), WRITE_MAX)
                if rule(rel) and data is not None:
                    self._hidden_write_guard(root, rel)
                pairs = [(rel, None)] if data is None else [(None, rel)]
                if data is not None and row["before"]["oid"] is not None:
                    pairs = []   # existing hidden files are rewritten in place, preserving their mount
                detach = self._ops_guard(p, root, pairs)
                self._ops_held(detach)
                expected = None
                oid = row["before"]["oid"]
                if oid is not None:
                    expected = common.safe_stat(root, rel)
                    fmt = "sha256" if len(oid) == 64 else "sha1"
                    if gitops._snapshot_blob(root, rel, None, fmt) != (oid, row["before"]["mode"]):
                        raise ValueError("Files changed since the preview; open Revert to here again")
                writes.append((row, rel, data, expected))
            rid = secrets.token_hex(8)
            self._pin_turn(s, before, "undo-" + rid)
            history = {"id": rid, "n": n, "at": time.time(), "before": before, "target": target,
                       "paths": paths, "reverted": [t["n"] for t in s.turns if t.get("reverted")],
                       "status": "saved", "undone": False, **({"tree": s.tree} if getattr(s, "tree", None) else {})}
            s.reverts.append(history)
            s.save()   # even a partial filesystem failure has a durable Undo
            audit({"event": "turn-revert", "session": sid, "turn": n, "undo": rid, "files": paths, "status": "saved"})
            try:
                # Check the whole selection again after preparing durable Undo,
                # then verify each displaced version at its own publication.
                for _, rel, _, expected in writes:
                    try:
                        current_file = common.safe_stat(root, rel)
                    except FileNotFoundError:
                        current_file = None
                    if common.file_version(current_file) != common.file_version(expected):
                        raise ValueError("Files changed since the preview; open Revert to here again")
                for row, rel, data, expected in writes:
                    if self._turn_running(s):
                        raise ValueError("Stop the turn first (Esc)")
                    if data is None:
                        common.remove_checked(root, rel, expected, hidden=bool(rule(rel)))
                    else:
                        # Create parents without traversing symlinks; no recursive deletion of directories.
                        fd = common._open_dir(root, [])
                        try:
                            for part in common._parts(rel)[:-1]:
                                try:
                                    os.mkdir(part, mode=0o755, dir_fd=fd)
                                except FileExistsError:
                                    pass
                                nfd = os.open(part, _DIRFLAGS, dir_fd=fd)
                                os.close(fd)
                                fd = nfd
                        finally:
                            os.close(fd)
                        mode = 0o755 if row["after"]["mode"] == "100755" else 0o644
                        if rule(rel) and row["before"]["oid"] is not None:
                            old = common.safe_read(root, rel, WRITE_MAX + 1)
                            common.overwrite_in_place(root, rel, data, old, mode=mode, exact_mode=True,
                                                      pin=self._ops_pin(root, rel), expected=expected)
                        else:
                            common.safe_write(root, rel, data, mode=mode, exact_mode=True,
                                              create=expected is None, expected=expected,
                                              in_place=bool(rule(rel)),
                                              pin=self._ops_pin(root, rel) if rule(rel) else None)
                if entry:
                    entry["undone"] = True
                for turn in (s._s.turns if getattr(s, "tree", None) else s.turns):
                    if getattr(s, "tree", None):
                        if isinstance((turn.get("trees") or {}).get(s.tree), dict):
                            s.set_tree_turn(turn["n"], reverted=turn["n"] in entry["reverted"] if entry else turn["n"] > n)
                    else:
                        turn["reverted"] = turn["n"] in entry["reverted"] if entry else turn["n"] > n
                history["status"] = "applied"
            finally:
                hidden = self._session_hidden(s)
                shown = [x for x in paths if not hidden(x)]
                owner = getattr(s, "_s", s)   # a TreeView's note and edit hints are its session's, named from the checkout
                lead_dir = (projects.WORKTREES.replace(os.sep, "/") + "/" + s.tree + "/") if owner is not s else ""
                prior = owner.revert_note
                lead = ("[piper] The user restored worktree files" + (" (Undo revert)" if undo else " to the end of turn %d" % n)
                        if history["status"] == "applied" else "[piper] A file revert was interrupted; some of these files may have changed (Undo is available in History)")
                owner.revert_note = (lead
                                 + ". Commits and the index were left unchanged. Re-read these files before continuing:\n"
                                 + "\n".join("- " + common.show_bidi(lead_dir + os.path.relpath(os.path.join(top, x), root))
                                             .replace("\n", "\\n").replace("\r", "\\r") for x in shown)
                                 + ("\nSome hidden files were also restored; their names and contents are withheld." if len(shown) < len(paths) else ""))
                if prior:
                    owner.revert_note = prior + "\n\n" + owner.revert_note
                s.save()
                # Reuse the editor's change notification so other tabs reload restored files too.
                self._fsedit_event(owner, {"ts": time.time(), "file_paths": [lead_dir + rels[path] for path in paths]})
                self._ops_done(p)
                self.bump()
            return {"ok": True, "n": n, "undo": rid, "files": paths}

    # ------------------------------------------------------------ pinned review (9.21)
    def _review_path(self, session, top: str, path: str, *, project: dict | None = None) -> None:
        """Authorize a repository path for the GUI like its diffs (K12): inside the session's project and
        repository, never `.git`. A file hidden from Claude is the human's too - review_dispatch keeps it
        away from the agent. `project` is a request-local, already repository-checked context;
        the batch caller must revalidate it before publishing. Path resolution is never cached."""
        if not path or path.startswith("/") or "\0" in path or ".." in path.replace("\\", "/").split("/"):
            raise projectfs.FsError("invalid review path")
        rel = os.path.relpath(os.path.join(top, path), os.path.realpath(session.path))
        if project is None:
            p, _, _, full = self._pfile(session.project, rel)
            repo, _, _ = self._in_repo(p, full)
        else:
            full, base = projectfs._resolve(project["path"], rel, guard.is_git_path)
            if not base:
                raise projectfs.FsError("a path inside the project is required")
            repo = top
        grel = os.path.relpath(full, top)
        if repo != top or grel == ".." or grel.startswith("../") or guard.is_git_path(grel) or guard.is_git_path(path):
            raise projectfs.FsError("%s is outside the repository (or .git)" % path)

    def _working_version(self, session, top: str, path: str, *, canonical: bool = False,
                         project: dict | None = None, expected_oid: str | None = None, walk=None) -> dict:
        """Bounded bytes and mode of a live path, without following a link or its parents.
        walk: a gitops._DirWalk of `top` the caller keeps (path-ordered rows share their directories).
        A file with the same inode, size and times as when it was read is not read again."""
        self._review_path(session, top, path, project=project)
        parts = common._parts(path)
        gone = {"sha": None, "mode": None, "oid": None} if canonical else {"sha": None, "mode": None}
        try:
            dfd = walk.open(parts[:-1]) if walk else common._open_dir(top, parts[:-1])
        except FileNotFoundError:   # (a walk keeps only the components it opened)
            return gone
        fmt = ("sha256" if len(expected_oid) == 64 else "sha1") if expected_oid else None
        try:
            try:
                st = os.stat(parts[-1], dir_fd=dfd, follow_symlinks=False)
            except FileNotFoundError:
                return gone
            if stat.S_ISLNK(st.st_mode):
                raw = os.readlink(parts[-1], dir_fd=dfd).encode("utf-8", "surrogateescape")
                mode = "120000"
            elif stat.S_ISREG(st.st_mode):
                if st.st_size > projectfs.MAX_READ:
                    return {"sha": None, "mode": "too_large"}
                mode = "100755" if st.st_mode & 0o111 else "100644"
                hit = self._work_cached(top, path, st)
                if hit and not canonical:
                    return {"sha": hit["sha"], "mode": mode}
                if hit and fmt and hit.get(fmt) == expected_oid:
                    return {"sha": hit["sha"], "mode": mode, "oid": expected_oid}
                fd = os.open(parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dfd)
                try:
                    st = os.fstat(fd)
                    if not stat.S_ISREG(st.st_mode):
                        raise projectfs.FsError("path is no longer a regular file")
                    mode = "100755" if st.st_mode & 0o111 else "100644"
                    raw = os.read(fd, projectfs.MAX_READ + 1)
                    if len(raw) > projectfs.MAX_READ:
                        return {"sha": None, "mode": "too_large"}
                    if os.fstat(fd).st_mtime_ns != st.st_mtime_ns or len(raw) != st.st_size:
                        st = None   # written meanwhile: correct for these bytes, not cached
                finally:
                    os.close(fd)
            else:
                return {"sha": None, "mode": "unsupported"}
        finally:
            if not walk:
                os.close(dfd)
        out = {"sha": hashlib.sha256(raw).hexdigest(), "mode": mode}
        raw_oid = gitops.blob_oid(top, raw, object_format=fmt) if fmt else None
        if mode != "120000" and st is not None:
            self._work_remember(top, path, st, out["sha"], fmt, raw_oid)
        if canonical:
            # Exact raw equality with the pinned blob needs neither attributes nor a Git process.
            # A mismatch may only be CRLF/encoding/a clean filter: let Git canonicalize those bytes.
            # Commit/stage still revalidate the live canonical version before writing anything.
            if expected_oid and raw_oid == expected_oid:
                out["oid"] = expected_oid
            else:
                if project is not None:
                    self._review_path(session, top, path)  # recheck repository identity before invoking Git
                out["oid"] = gitops._git(top, "hash-object", "--path=" + path, "--stdin", input=raw).strip()
        return out

    WORK_CACHE_MAX = 100000

    def _work_cached(self, top: str, path: str, st) -> dict | None:
        key, ident = (top, path), (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode)
        with self._review_lock:
            hit = self._work_cache.get(key)
            if hit and hit["ident"] == ident:
                self._work_cache[key] = self._work_cache.pop(key)
                return hit
        return None

    def _work_remember(self, top: str, path: str, st, sha: str, fmt: str | None, raw_oid: str | None) -> None:
        """Only a file a few seconds old is remembered: a same-tick rewrite cannot hide behind its stat."""
        if time.time_ns() - max(st.st_mtime_ns, st.st_ctime_ns) <= 3_000_000_000:
            return
        ident = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode)
        with self._review_lock:
            entry = self._work_cache.pop((top, path), None)
            entry = entry if entry and entry["ident"] == ident else {"ident": ident, "sha": sha}
            if fmt and raw_oid:
                entry[fmt] = raw_oid
            self._work_cache[(top, path)] = entry
            while len(self._work_cache) > self.WORK_CACHE_MAX:
                self._work_cache.pop(next(iter(self._work_cache)))

    def _review(self, sid: str, rid: str):
        session = self.git_view(sid)
        with self._review_lock:
            review = self._reviews.get(str(rid))
        if not review or review["session"] != sid or review["top"] != self._turn_top(session):
            raise ValueError("review expired or belongs to another session; refresh")
        return session, review

    def _review_branch_base(self, session, top: str, head: str) -> tuple[str, str]:
        """Prefer the known MR target; otherwise retain the branch's recorded starting commit."""
        branch = gitops.current_branch(top)
        hit = self._ci_cache.get(session.project)
        ci = hit[1] if hit and hit[1].get("branch") == branch else {}
        mr = ci.get("mr") or {}
        target = mr.get("target_branch") if mr.get("source_branch") == branch and mr.get("state") == "opened" else None
        def commit(ref):
            return gitops._git(top, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}", ok=(0, 128)).strip()
        if target:
            for ref in ("refs/remotes/origin/" + target, "refs/heads/" + target):
                oid = commit(ref)
                if gitops._TREE.fullmatch(oid):
                    base = gitops._git(top, "merge-base", head, oid, ok=(0, 1)).strip()
                    if gitops._TREE.fullmatch(base):
                        return base, "Merge request against " + target
            if features.on("github" if ci.get("github") else "gitlab"):
                raise ValueError("MR target " + target + " is unavailable locally; fetch its branch and refresh")
        # A branch created from HEAD still records its original commit, even without a remote.
        if branch and branch != "HEAD":
            entries = gitops._git(top, "reflog", "show", "--format=%H%x00%gs", "refs/heads/" + branch, ok=(0, 128)).splitlines()
            if entries:
                oid, _, message = entries[-1].partition("\0")
                source = message.removeprefix("branch: Created from ")
                same_branch = source in (branch, "origin/" + branch, "refs/heads/" + branch, "refs/remotes/origin/" + branch)
                if message.startswith("branch: Created from ") and not same_branch and gitops._TREE.fullmatch(oid):
                    return oid, "Branch start (" + source + ")"
        remote = gitops._git(top, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", ok=(0, 1, 128)).strip()
        for ref in dict.fromkeys([remote, "refs/heads/dev", "refs/heads/main", "refs/heads/master"]):
            if not ref or ref == "refs/heads/" + branch or ref == "refs/remotes/origin/" + branch:
                continue
            oid = commit(ref)
            if gitops._TREE.fullmatch(oid) and head:
                base = gitops._git(top, "merge-base", head, oid, ok=(0, 1)).strip()
                if gitops._TREE.fullmatch(base):
                    return base, "Common base with " + ref.removeprefix("refs/heads/").removeprefix("refs/remotes/")
        raise ValueError("Branch base unavailable; use Uncommitted changes or This session’s changes")

    LIVE_WAIT = 0.8      # s a live comparison may take before the previous one is served (pending)
    LIVE_FRESH = 2.0     # s a just finished live comparison answers later requests as current
    LIVE_KEPT = 32

    def review_files(self, sid: str, scope: str = "session", n: int = 0) -> dict:
        """Pin one comparison. Only a live scope takes a fresh snapshot; blob reads never do.
        A live scope (All turns, a running turn) answers within LIVE_WAIT: when its snapshot takes
        longer, the previous comparison comes back with `pending` while the new one is finished."""
        if scope not in ("session", "head", "turn", "branch", "index", "unstaged"):
            raise ValueError("unknown review scope")
        session = self.git_view(sid)
        if scope == "session" or scope == "turn" and self._open_turn(session, n):
            return self._live_review(sid, scope, n)
        return self._review_compute(sid, scope, n)

    @staticmethod
    def _open_turn(session, n: int) -> bool:
        turns = list(session.turns)
        turn = next((t for t in turns if t["n"] == n), None) if n else (turns[-1] if turns else None)
        return bool(turn) and not turn.get("to")

    def _live_review(self, sid: str, scope: str, n: int) -> dict:
        """A request is answered by a comparison finished at most LIVE_FRESH s before it (and no agent
        edit since its snapshot): it joins a running one; else it starts one and, when that takes
        longer than LIVE_WAIT, gets the previous comparison marked `pending` - the client asks again
        and joins the same computation, so an open tab never snapshots in a loop."""
        key, asked = (sid, scope, n), time.monotonic()
        session = self.git_view(sid)
        if scope == "session" and key not in self._live_last and key not in self._live_jobs:
            self._restore_review(session)   # after a daemon start: the last one saved, served as pending
        with self._review_lock:
            job, last = self._live_jobs.get(key), self._live_last.get(key)
            if job is None and last and last["finished"] >= asked - self.LIVE_FRESH and last["seq"] == session.fsedit_seq:
                return last["result"]
            if job is None:   # one computation at a time per comparison; requests meanwhile join it
                job = {"done": threading.Event(), "result": None, "error": None, "seq": session.fsedit_seq}
                self._live_jobs[key] = job
                threading.Thread(target=self._live_run, args=(key, job), name="piper-review", daemon=True).start()
        if not job["done"].wait(self.LIVE_WAIT if last is not None else None):
            with self._review_lock:
                kept = last["result"]["id"] in self._reviews
            if kept:
                return dict(last["result"], pending=True)
            job["done"].wait()
        if job["error"] is not None:
            raise job["error"]
        return job["result"]

    def _live_run(self, key: tuple, job: dict) -> None:
        sid, scope, n = key
        try:
            job["result"] = self._review_compute(sid, scope, n)
        except BaseException as e:   # handed to the waiting request
            job["error"] = e
        with self._review_lock:
            if self._live_jobs.get(key) is job:
                del self._live_jobs[key]
            self._live_last.pop(key, None)   # a failure is not hidden behind an older result
            if job["result"] is not None:
                self._live_keep(key, {"result": job["result"], "seq": job["seq"], "finished": time.monotonic()})
        if scope == "session":
            self._save_review(sid, job["result"])
        job["done"].set()

    def _live_keep(self, key: tuple, entry: dict) -> None:
        self._live_last.pop(key, None)
        self._live_last[key] = entry
        while len(self._live_last) > self.LIVE_KEPT:
            self._live_last.pop(next(iter(self._live_last)))

    def _review_seed(self, sid: str, to: str, *, current: bool = True) -> None:
        """At a turn's end its snapshot IS the working tree: All turns compared with it is the live
        comparison of that moment - kept for the next Review open (it then only refreshes).
        current=False: an older end (daemon start) - served only as `pending`, never as current."""
        key = (sid, "session", 0)
        with self._review_lock:
            if key in self._live_jobs or not current and key in self._live_last:
                return
        seq = self.git_view(sid).fsedit_seq
        result = self._review_compute(sid, "session", 0, live_to=to)
        with self._review_lock:
            if key not in self._live_jobs and (current or key not in self._live_last):
                self._live_keep(key, {"result": result, "seq": seq, "finished": time.monotonic() if current else 0.0})
            else:
                return
        self._save_review(sid, result)

    # The last All turns comparison of a session survives a daemon start (served as `pending` while the
    # fresh one runs): one gzip file per session in its private directory, overwritten, dropped with the
    # session's snapshots, after a failure, when too large, or SAVED_DAYS after it was written.
    SAVED_NAME, SAVED_DAYS, SAVED_MAX, SAVED_UNPACKED = "review-all.json.gz", 7, 8 << 20, 64 << 20

    def _saved_review(self, s) -> str:
        return os.path.join(s.dir, self.SAVED_NAME)

    def _drop_saved_review(self, s) -> None:
        try:
            os.unlink(self._saved_review(s))
        except FileNotFoundError:
            pass
        except OSError as e:
            print("piperd: could not remove saved review for %s (%s)" % (s.id, common.brief_error(e)), flush=True)

    def _save_review(self, sid: str, result: dict | None) -> None:
        try:
            s = self.git_view(sid)
        except (KeyError, ValueError):
            return
        with self._review_lock:
            review = self._reviews.get(result["id"]) if result else None
        if not review:   # failed: never bring an older comparison back after a restart
            self._drop_saved_review(s)
            return
        try:
            data = gzip.compress(json.dumps({"v": 1, "top": review["top"], "objects": review["objects"],
                                             "raw": review["raw"], "versions": review["versions"],
                                             "working": review["working"], "staging": review["staging"], "public": review["public"]},
                                            separators=(",", ":")).encode(), 1)
            if len(data) > self.SAVED_MAX:
                self._drop_saved_review(s)
                return
            path = self._saved_review(s)
            tmp = "%s.tmp.%s" % (path, secrets.token_hex(4))
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                os.replace(tmp, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise
        except (OSError, TypeError, ValueError) as e:   # only a warm start is lost
            print("piperd: could not save review for %s (%s)" % (sid, common.brief_error(e)), flush=True)

    def _restore_review(self, s) -> bool:
        """Load the saved All turns comparison as the previous one (pending only); False when there is none
        usable - older than SAVED_DAYS, another repository or store, other turns, or its trees are gone."""
        path = self._saved_review(s)
        try:
            if time.time() - os.stat(path).st_mtime > self.SAVED_DAYS * 86400:
                self._drop_saved_review(s)
                return False
            with gzip.open(path, "rb") as f:
                text = f.read(self.SAVED_UNPACKED + 1)
            if len(text) > self.SAVED_UNPACKED:
                raise ValueError("saved review too large")
            saved = json.loads(text)
            public, turns = saved["public"], list(s.turns)
            if (saved.get("v") != 1 or saved["top"] != self._turn_top(s) or saved["objects"] != self._snap_objects(s)
                    or not turns or public["from"] != turns[0].get("from") or public["scope"] != "session"):
                return False
            gitops._git(saved["top"], "cat-file", "-e", public["to"] + "^{tree}",
                        env=gitops.snap_env(saved["top"], saved["objects"]))
        except FileNotFoundError:
            return False
        except (OSError, EOFError, ValueError, KeyError, TypeError, gitops.GitError) as e:
            print("piperd: saved review for %s not used (%s)" % (s.id, common.brief_error(e)), flush=True)
            self._drop_saved_review(s)
            return False
        key = (s.id, "session", 0)
        with self._review_lock:
            if key in self._live_last:
                return True
            self._reviews[public["id"]] = {"session": s.id, "top": saved["top"], "objects": saved["objects"],
                                           "public": public, "raw": saved["raw"], "versions": saved["versions"],
                                           "working": saved["working"], "staging": saved.get("staging"), "index_before": None}
            while len(self._reviews) > 32:
                self._reviews.pop(next(iter(self._reviews)))
            self._live_keep(key, {"result": public, "seq": -1, "finished": 0.0})
        return True

    def _seed_later(self, sid: str, to: str) -> None:
        """_review_seed in the background, one per session at a time, always for its latest turn end."""
        with self._review_lock:
            running = sid in self._seeding
            self._seeding[sid] = to
            if running:
                return

        def run():
            while True:
                with self._review_lock:
                    want = self._seeding[sid]
                try:
                    self._review_seed(sid, want)
                except Exception as e:   # a warm-up only: the turn is recorded already
                    print("piperd: review warm-up for %s failed (%s)" % (sid, common.brief_error(e)), flush=True)
                with self._review_lock:
                    if self._seeding.get(sid) == want:
                        del self._seeding[sid]
                        return

        threading.Thread(target=run, name="piper-review-seed", daemon=True).start()

    WARM_SESSIONS, WARM_DAYS = 8, 2

    def warm_reviews(self) -> threading.Thread:
        """After a daemon start: drop expired saved comparisons, load the saved All turns of the recently
        active sessions, and prepare the rest from their last finished turn, one at a time in the
        background (no snapshot is taken), so that Review opens at once and only refreshes."""
        def run():
            cutoff, expired = time.time() - self.WARM_DAYS * 86400, time.time() - self.SAVED_DAYS * 86400
            recent = []
            for s in list(self.sessions.values()):
                try:   # retention: a saved comparison of a hidden or long idle session goes
                    if s.hidden or os.stat(self._saved_review(s)).st_mtime < expired:
                        self._drop_saved_review(s)
                except OSError:
                    pass
                ended = [t for t in list(s.turns) if t.get("to")] if s.kind == "project" and not s.hidden else []
                if ended and (ended[-1].get("ended") or 0) >= cutoff:
                    recent.append((ended[-1]["ended"], s.id, ended[-1]["to"]))
            for _, sid, to in sorted(recent, reverse=True)[:self.WARM_SESSIONS]:
                try:
                    if not self._restore_review(self.get(sid)):
                        self._review_seed(sid, to, current=False)
                except Exception as e:   # a warm-up only
                    print("piperd: review warm-up for %s failed (%s)" % (sid, common.brief_error(e)), flush=True)

        t = threading.Thread(target=run, name="piper-review-warm", daemon=True)
        t.start()
        return t

    def _review_compute(self, sid: str, scope: str, n: int, live_to: str | None = None) -> dict:
        session = self.git_view(sid)
        turns = list(session.turns)
        if scope == "turn":
            selected = next((t for t in turns if t["n"] == n), None) if n else (turns[-1] if turns else None)
            if selected and (selected.get("unavailable") or not selected.get("from") or
                             selected.get("ended") and not selected.get("to")):
                raise ValueError("Snapshot unavailable for this turn; compare uncommitted changes instead.")
        if scope == "session" and any(t.get("unavailable") or not t.get("from") or
                                      t.get("ended") and not t.get("to") for t in turns):
            raise ValueError("Some turn snapshots are unavailable; compare uncommitted changes instead.")
        top, objects = self._turn_top(session), self._snap_objects(session)
        target = gitops.commit_target(top)
        starting_index = gitops.index_stamp(top)
        head = target["head"]
        base = (gitops._git(top, "rev-parse", head + "^{tree}").strip() if head else
                gitops._git(top, "hash-object", "-w", "-t", "tree", "--stdin", input=b"").strip())
        note = ""
        # a turn's own trees are raw disk bytes (revert): its live side matches them; every other live side is
        # clean/eol-converted, as a commit sees it. review_commit re-snapshots the same way.
        raw = scope == "turn" or (scope == "session" and bool(turns))
        if scope == "turn":
            turn = next((t for t in turns if t["n"] == n), None) if n else (turns[-1] if turns else None)
            if not turn:
                raise ValueError("the session has no such turn")
            frm = turn["from"]
            to = turn.get("to") or self._snapshot(session, "review-now.index", raw=raw)
        else:
            frm = turns[0]["from"] if scope == "session" and turns else base
            if scope == "branch":
                base_commit, note = self._review_branch_base(session, top, head)
                frm = gitops._git(top, "rev-parse", base_commit + "^{tree}").strip()
                note += " → current files (includes uncommitted edits)."
            if scope == "session" and not turns:
                note = "No session snapshot yet; comparing HEAD with the working tree."
            if scope == "unstaged":
                frm = gitops.snapshot(top, os.path.join(session.dir, "review-unstaged-base.index"), objects, staged=True)
            to = (gitops.snapshot(top, os.path.join(session.dir, "review-staged.index"), objects, staged=True)
                  if scope == "index" else live_to or
                  self._snapshot(session, "review-now.index", raw=raw))
        hidden = self._session_hidden(session)
        object_env = gitops.snap_env(top, objects)

        def compared():
            if not all(gitops.is_tree(top, tree, objects, env=object_env) for tree in (frm, to)):
                raise ValueError("unknown pinned tree")
            rows = [row for row in gitops.tree_files(top, frm, to, hidden, objects, env=object_env)
                    if not guard.is_git_path(row["path"])]
            # `sensitive` is the "hidden from Claude" mark only (K11): the human reviews those files too;
            # `withheld` = no content (outside the session's project or repository, unreadable)
            paths = list(dict.fromkeys(p for r in rows for p in (r.get("orig"), r["path"]) if p))
            return (rows, gitops.tree_versions(top, frm, paths, objects, env=object_env),
                    gitops.tree_versions(top, to, paths, objects, env=object_env))

        # independent reads in parallel: the tree comparison (cached by tree ids), its counts and the live status
        (rows, before, after), counts, live = _parallel(
            compared, lambda: gitops.tree_numstat(top, frm, to, objects, env=object_env), lambda: gitops.status(top, hidden)["files"])
        live_status = {r["path"]: r["x"] + r["y"] for r in live}
        changed = {r["path"] for r in live} | {r["orig"] for r in live if r.get("orig")}
        project = self.gui_project(session.project)
        if self._top(project) != top:
            raise gitops.GitError("review repository changed; refresh")
        working = {}
        files = []
        walk = gitops._DirWalk(top)
        try:
            for row in rows:
                row = dict(row, withheld=False)
                needed = [row["path"]] + ([row["orig"]] if row.get("orig") else [])
                can_commit = any(p in changed for p in needed)
                try:
                    for path in needed:
                        version = self._working_version(session, top, path, project=project,
                                                        canonical=scope != "index" and can_commit and path == row["path"],
                                                        expected_oid=after[path]["oid"], walk=walk)
                        working[path] = {k: version[k] for k in ("sha", "mode")}
                        if path == row["path"]:
                            current_oid = version.get("oid")
                    row.update(live_status=live_status.get(row["path"], ""), before=before[row.get("orig") or row["path"]], after=after[row["path"]],
                               **counts.get(row["path"], {"add": 0, "del": 0}), work_sha=working[row["path"]]["sha"], work_mode=working[row["path"]]["mode"],
                               committable=scope != "unstaged" and can_commit and (scope == "index" or current_oid == after[row["path"]]["oid"]))
                    if row.get("orig"):
                        row["orig_after"] = after[row["orig"]]
                except (projectfs.FsError, OSError):
                    row["withheld"] = True
                files.append(row)
        finally:
            walk.close()
        # No request-local context escapes if the project mapping or repository changed mid-scan.
        current_project = self.gui_project(session.project)
        if current_project["path"] != project["path"] or self._top(current_project) != top or self._turn_top(session) != top:
            raise gitops.GitError("review repository changed; refresh")
        rid = secrets.token_hex(16)
        staging = gitops.index_entries(top, list(after))
        gitops.selection_versions(top, files, staging)
        if gitops.commit_target(top) != target or gitops.index_stamp(top) != starting_index:
            raise gitops.GitError("Checkout, branch, HEAD or index changed during review; refresh.")
        public = {"id": rid, "scope": scope, "target": target, "head": head, "from": frm, "to": to,
                  "project": session.project, "root": top, "files": files, "turns": [dict(t) for t in turns], "note": note}
        with self._review_lock:
            self._reviews[rid] = {"session": sid, "top": top, "objects": objects, "public": public, "raw": raw,
                                  "versions": after, "working": working, "staging": staging, "index_before": before if scope == "unstaged" else None}
            while len(self._reviews) > 32:
                self._reviews.pop(next(iter(self._reviews)))
        return public

    def review_blob(self, sid: str, rid: str, path: str, side: str) -> dict:
        """A cached comparison row authorizes both rename paths before reading either blob."""
        session, review = self._review(sid, rid)
        row = next((r for r in review["public"]["files"] if r["path"] == path), None)
        if not row or row["withheld"] or side not in ("left", "right"):
            raise projectfs.FsError("file is not visible in this review")
        for name in (row["path"], row.get("orig")):
            if name:
                self._review_path(session, review["top"], name)
        name = (row.get("orig") or path) if side == "left" else path
        tree = review["public"]["from" if side == "left" else "to"]
        return gitops.tree_blob(review["top"], tree, name, gitops.snap_env(review["top"], review["objects"]), projectfs.MAX_READ)

    def review_diff(self, sid: str, rid: str) -> str:
        session, review = self._review(sid, rid)
        return gitops.tree_diff(review["top"], review["public"]["from"], review["public"]["to"],
                                self._turn_gui_hidden(session), objects=review["objects"], label=GUI_WITHHELD)

    def review_check(self, sid: str, rid: str, path: str = "") -> dict:
        """Invalidate viewed versions without replacing the comparison or creating snapshots."""
        session, review = self._review(sid, rid)
        top = review["top"]
        head_changed = gitops.commit_target(top) != review["public"].get("target")
        changed = []
        versions = review["working"]
        if path:
            row = next((r for r in review["public"]["files"] if r["path"] == path and not r["withheld"]), None)
            if not row:
                raise projectfs.FsError("file is not visible in this review")
            names = {row["path"], row.get("orig")}
            versions = {name: version for name, version in versions.items() if name in names}
        if review["public"]["scope"] == "index":
            current = gitops.snapshot(top, os.path.join(session.dir, "review-staged-check.index"), review["objects"], staged=True)
            actual = gitops.tree_versions(top, current, list(versions), review["objects"])
            return {"head_changed": head_changed,
                    "changed": [p for p in versions if actual[p] != review["versions"][p]]}
        if review["public"]["scope"] == "unstaged":
            current = gitops.snapshot(top, os.path.join(session.dir, "review-unstaged-check.index"), review["objects"], staged=True)
            actual = gitops.tree_versions(top, current, list(versions), review["objects"])
            changed.extend(p for p in versions if actual[p] != review["index_before"][p])
        project = self.gui_project(session.project)
        if self._top(project) != top:
            raise gitops.GitError("review repository changed; refresh")
        walk = gitops._DirWalk(top)
        try:
            for path, expected in versions.items():
                try:
                    actual = self._working_version(session, top, path, project=project, walk=walk)
                except (OSError, projectfs.FsError):
                    actual = None
                if actual != expected:
                    changed.append(path)
        finally:
            walk.close()
        current_project = self.gui_project(session.project)
        if current_project["path"] != project["path"] or self._top(current_project) != top or self._turn_top(session) != top:
            raise gitops.GitError("review repository changed; refresh")
        return {"head_changed": head_changed, "changed": changed}

    def review_stage(self, sid: str, rid: str, path: str) -> dict:
        """Add the exact reviewed bytes to Git; unrelated index entries remain intact."""
        session, review = self._review(sid, rid)
        # Porcelain exposes an unstaged rename as a deletion plus an untracked path.
        # Index-mode Stage acts on the selected status path, not its unselected counterpart.
        index_stage = review["public"]["scope"] == "unstaged"
        row = next((r for r in review["public"]["files"] if r["path"] == path or index_stage and r.get("orig") == path), None)
        if not row or row["withheld"] or review["public"]["scope"] == "index":
            raise projectfs.FsError("file cannot be staged from this review")
        names = [path] if index_stage else [path] + ([row["orig"]] if row.get("orig") else [])
        for name in names:
            if name:
                self._review_path(session, review["top"], name)
        with self._write_lock:
            check = self.review_check(sid, rid)
            if check["head_changed"] or set(names) & set(check["changed"]):
                raise ValueError("file or HEAD changed since review; refresh")
            current = self._working_version(session, review["top"], path, canonical=True)
            version = review["versions"][path]
            if current.get("oid") != version["oid"] or current["mode"] != review["working"][path]["mode"]:
                raise ValueError("working file differs from the pinned comparison; refresh")
            if row.get("orig") and not index_stage:
                gitops.stage_versions(review["top"], {p: review["versions"][p] for p in names}, review["objects"],
                                      review["staging"], review["public"]["target"])
            else:
                gitops.stage_reviewed(review["top"], path, version, review["objects"],
                                      review["staging"], review["public"]["target"])
        audit({"event": "review-stage", "session": sid, "path": path})
        return {"staged": path}

    def review_unstage(self, sid: str, rid: str, path: str) -> dict:
        """Restore selected index entries to reviewed HEAD; working files and unrelated staging stay intact."""
        session, review = self._review(sid, rid)
        row = next((r for r in review["public"]["files"] if r["path"] == path), None)
        if review["public"]["scope"] != "index" or not row or row["withheld"]:
            raise projectfs.FsError("file is not visible in this staged review")
        paths = [path] + ([row["orig"]] if row.get("orig") else [])
        for name in paths:
            self._review_path(session, review["top"], name)
        with self._write_lock:
            check = self.review_check(sid, rid)
            if check["head_changed"] or set(paths) & set(check["changed"]):
                raise ValueError("index or HEAD changed since review; refresh")
            versions = gitops.tree_versions(review["top"], review["public"]["from"], paths, review["objects"])
            gitops.stage_versions(review["top"], versions, review["objects"], review["staging"], review["public"]["target"])
        audit({"event": "review-unstage", "session": sid, "path": path})
        self.bump()
        return {"unstaged": path}

    def review_write(self, sid: str, rid: str, path: str, text: str | None, sha: str | None) -> dict:
        """Replace exact bytes or restore an added/deleted file; every apply and Undo checks content or absence."""
        session, review = self._review(sid, rid)
        if gitops.commit_target(review["top"]) != review["public"].get("target"):
            raise ValueError("Checkout, branch or HEAD changed since review; refresh before applying or undoing.")
        row = next((r for r in review["public"]["files"] if r["path"] == path), None)
        if not row or row["withheld"]:
            raise projectfs.FsError("file is not visible in this review")
        for name in (path, row.get("orig")):
            if name:
                self._review_path(session, review["top"], name)
        rel = os.path.relpath(os.path.join(review["top"], path), os.path.realpath(session.path))
        if text is None or sha is None:
            version = row.get("before") if row.get("before", {}).get("oid") else row.get("after")
            if row.get("orig") or row.get("status") not in ("A", "D") or not version or version.get("mode") not in ("100644", "100755"):
                raise ValueError("whole-file restoration requires an added or deleted regular file")
            if text is None:
                if sha is None:
                    raise ValueError("deleting a reviewed file requires its current sha")
                return dict(self.fs_delete(session.project, rel, expected_sha=sha), sha=None)
            if not isinstance(text, str):
                raise ValueError("text must be a string")
            return self.fs_create(session.project, rel, "file", text, mode=int(version["mode"], 8) & 0o777)
        return self.fs_write(session.project, rel, text, sha, exact=True)

    def review_dispatch(self, sid: str, body: dict) -> dict:
        """Recheck every target before sending one batch to the current or a child session. The agent
        rule applies here (not the GUI's): a target hidden from the session is refused - its path, ranges
        and code never reach a prompt."""
        session = self.git_view(sid)
        text, target, items = body.get("text"), body.get("target"), body.get("items")
        if not isinstance(text, str) or not text.strip() or len(text) > 20000:
            raise ValueError("review prompt must be 1..20000 characters; split the batch by file")
        if target not in ("current", "new") or not isinstance(items, list) or not items or len(items) > 200:
            raise ValueError("choose a session and 1..200 review targets")
        top = self._turn_top(session)
        agent_hidden, mark = self.hidden_for(session), self._session_hidden(session)
        live = gitops.status(top, mark)["files"]   # a rename from a hidden file: its old side is hidden too
        # ...and a rename committed on the branch (scope Entire branch / MR, R5 2026-10-09): not in the live
        # status, only in this session's pinned reviews - the GUI's "original side" code comes from those rows
        with self._review_lock:
            pinned = [r for v in self._reviews.values() if v["session"] == sid and v["top"] == top
                      for r in v["public"]["files"]]
        hidden_names = {n for r in live + pinned for n in (r.get("path"), r.get("orig"))
                        if n and (agent_hidden(n) or mark(n))}
        # a path boundary on both sides: src/notes.txt does not name a hidden notes.txt at the top
        named = sorted(n for n in hidden_names if re.search(r"(?<![\w./-])%s(?![\w./-])" % re.escape(n), text))
        if named:   # the prompt itself (a template's {{file}} / {{code}}) must not carry a hidden file either
            raise ValueError("the review prompt names %s, which is hidden from Claude - review it yourself, it "
                             "cannot go to a session" % named[0])
        with self._write_lock:
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str) or "sha" not in item:
                    raise ValueError("each review target needs a path and its working content version")
                _, root, _, _ = self._pfile(session.project, item["path"])
                # the lexical path, like review_files' work_sha (a symlink row hashes its link text)
                name = os.path.relpath(os.path.join(root, os.path.normpath(item["path"].strip())), top)
                self._review_path(session, top, name)
                origs = {r.get("orig") for r in live + pinned if r.get("path") == name and r.get("orig")}
                if agent_hidden(name) or mark(name) or any(agent_hidden(o) or mark(o) for o in origs):
                    raise ValueError("%s is hidden from Claude - review it yourself, it cannot go to a session"
                                     % item["path"])
                if self._working_version(session, top, name)["sha"] != item["sha"]:
                    raise ValueError("%s changed since review; refresh this target" % item["path"])
            real = session.id.split("~", 1)[0]   # a TreeView's session
            if target == "current" and getattr(session, "tree", None):   # the agent's cwd is the checkout
                text = "These files are in the worktree %s/%s/.\n\n%s" % (
                    projects.WORKTREES.replace(os.sep, "/"), session.tree, text)
            if target == "current":
                if self.send(real, text) is False:
                    raise ValueError("Submission unconfirmed. Check the terminal before sending again.")
                return {"session": real, "sent": True}
            child = self.create(session.project, text, "Review: " + session.title[:150],
                                parent=real, agent=session.agent, opts=session.opts)
            return {"session": child.id, "sent": True, "agent": child.agent}

    def review_history(self, sid: str, rid: str, path: str) -> dict:
        session, review = self._review(sid, rid)
        row = next((r for r in review["public"]["files"] if r["path"] == path), None)
        if not row or row["withheld"]:
            raise projectfs.FsError("file is not visible in this review")
        for name in (row["path"], row.get("orig")):
            if name:
                self._review_path(session, review["top"], name)
        rel = os.path.relpath(os.path.join(review["top"], path), os.path.realpath(session.path))
        return self.turn_file_history(sid, rel, live_to=review["public"]["to"])

    def review_commit(self, sid: str, message: str, files: list[str], reviewed: dict, amend: bool = False) -> dict:
        """Refuse stale HEAD, path, content or mode, then commit only the pinned selected blobs."""
        if not isinstance(reviewed, dict):
            raise ValueError("reviewed versions are required; open the review pane")
        session, review = self._review(sid, reviewed.get("review", ""))
        public, top = review["public"], review["top"]
        requested = reviewed.get("versions")
        if reviewed.get("head") != public["head"] or not isinstance(requested, dict) or set(requested) != set(files) \
                or not (files or amend):
            raise ValueError("reviewed versions must match every selected path, including both rename paths")
        allowed = set()
        for row in public["files"]:
            if row["path"] in files:
                if row["withheld"] or not row.get("committable"):
                    raise ValueError("file cannot be committed from this review; refresh")
                allowed.add(row["path"])
                if row.get("orig"):
                    if row["orig"] not in files:
                        raise ValueError("a rename needs both reviewed paths")
                    allowed.add(row["orig"])
        if allowed != set(files) or any(requested[p] != review["versions"].get(p) for p in files):
            raise ValueError("selected paths do not match their reviewed versions")
        for path in files:
            self._review_path(session, top, path)
        with self._write_lock:
            check = self.review_check(sid, public["id"])
            if check["head_changed"]:
                raise ValueError("HEAD changed since review; refresh")
            if set(files) & set(check["changed"]):
                raise ValueError("selected file content or mode changed since review; refresh")
            # Snapshot and compare clean-filtered Git blobs as well as raw bytes/mode above.
            current = (gitops.snapshot(top, os.path.join(session.dir, "review-staged-verify.index"), review["objects"], staged=True)
                       if public["scope"] == "index" else self._snapshot(session, "review-verify.index", raw=review["raw"]))
            actual = gitops.tree_versions(top, current, files, review["objects"])
            if actual != requested:
                raise ValueError("selected file versions changed since review; refresh")
            return gitops.commit_reviewed(top, message, public["head"], requested, review["objects"],
                                          os.path.join(session.dir, "review-commit-" + public["id"] + ".index"), amend=amend,
                                          keep_index=public["scope"] == "index", target=public["target"],
                                          staging={p: review["staging"][p] for p in files})

    # ------------------------------------------------------------ diagnostics (9.7 #9)
    def diagnostics(self, sid: str) -> dict:
        s = self.get(sid)
        src = self._transcript_src(s)
        if src is None:
            return {"at": None, "source": "", "items": [], "note": "the Claude session ID is not known yet"}
        path = self._transcript_file(*src)
        try:
            key = (path, os.path.getmtime(path) if path else 0.0)
        except OSError:
            key = (path, 0.0)
        hit = self._diag_cache.get(s.id)
        if hit and hit[0] == key:
            return hit[1]
        res = diagnostics.from_records(digest._records(*src))
        res["items"] = diagnostics.relativize(res["items"], s.path, self._class_resolver(s), self._rel_resolver(s))
        if not res["items"]:
            res["note"] = "the session's last Bash output has no compile or test errors"
        self._diag_cache[s.id] = (key, res)
        return res

    def _rel_resolver(self, s):
        """A relative path as printed (maybe from a sub-directory of the project) -> the project
        file it names (quick open's list): as is when it exists, else the one file ending in /<path>."""
        cache: dict = {}

        def resolve(rel: str) -> str | None:
            if "f" not in cache:
                try:
                    cache["f"] = self.fs(s.project, "files", {})["files"] if s.kind == "project" else []
                except (KeyError, ValueError, OSError):
                    cache["f"] = []
            files = cache["f"]
            while rel.startswith("./"):
                rel = rel[2:]
            if rel in files:
                return rel
            hits = [f for f in files if f.endswith("/" + rel)]
            return hits[0] if len(hits) == 1 else None
        return resolve

    def _class_resolver(self, s):
        """junit class name -> a source file of the project (quick open's list; shortest match, tests first)."""
        cache: dict = {}

        def files() -> list[str]:
            if "f" not in cache:
                try:
                    cache["f"] = self.fs(s.project, "files", {})["files"] if s.kind == "project" else []
                except (KeyError, ValueError, OSError):
                    cache["f"] = []
            return cache["f"]

        def resolve(name: str) -> str | None:
            base = name.split("$")[0]
            suffix = base.replace(".", "/")
            hits = [f for f in files() if re.search(r"(^|/)%s\.(java|kt|groovy|scala)$" % re.escape(suffix), f)]
            hits.sort(key=lambda f: (0 if "/test/" in "/" + f else 1, len(f)))
            return hits[0] if hits else None
        return resolve

    # ------------------------------------------------------------ IntelliJ (9.7 #10)
    def idea_status(self, fresh: bool = False) -> dict:
        conf = str(self.policy.get("idea_mcp_url") or "").strip()
        urls = [conf] if conf else list(ideamcp.DEFAULT_URLS)
        hit = self._idea_status
        if hit and not fresh and hit[1].get("url") in urls and time.time() - hit[0] < ideamcp.STATUS_TTL:
            return hit[1]
        note = ""
        with self._idea_lock:
            self._idea_client = None
            for u in urls:
                if not ideamcp.loopback(u):
                    note = "policy idea_mcp_url must be http://127.0.0.1:<port>/…"
                    continue
                try:
                    c = ideamcp.Client(u, opener=self.idea_opener)
                    c.initialize()
                except ideamcp.McpError as e:
                    note = "IntelliJ MCP server not reachable at %s (%s) - IDEA 2025.2+, Settings > Tools > " \
                           "MCP Server" % (u, e)
                    continue
                self._idea_client = c
                st = {"available": True, "url": u, "note": c.server}
                break
            else:
                if not conf and any(ideamcp.legacy_only(u, self.idea_opener) for u in ideamcp.LEGACY_URLS):
                    note = "IntelliJ offers only the legacy SSE transport; piperd needs streamable HTTP (/stream)"
                st = {"available": False, "url": urls[0], "note": note}
        self._idea_status = (time.time(), st)
        return st

    def _idea_call(self, tool: str, args: dict) -> dict | None:
        if not self.idea_status()["available"]:
            return None
        with self._idea_lock:
            c = self._idea_client
            if c is None:
                return None
            try:
                return c.call(tool, args)
            except ideamcp.McpError as e:
                self._idea_status = (time.time(), {"available": False, "url": c.url, "note": str(e)})
                self._idea_client = None
                return None

    def idea_problems(self, key: str, path: str) -> dict:
        p, root, rel, full = self._pfile(key, path)   # `.git` / outside: 404 before IDEA hears of it
        r = self._idea_call("get_file_problems", {"filePath": rel, "errorsOnly": False, "timeout": 2000,
                                                  "projectPath": p["path"]})
        if r is None:
            return {"available": False, "problems": [], "note": self.idea_status()["note"]}
        if r["error"]:
            return {"available": True, "problems": [], "note": r["text"].strip().splitlines()[0][:300]
                    if r["text"].strip() else "IntelliJ refused"}
        out = {"available": True, "problems": ideamcp.problems(r["data"], r["text"])}
        if (r["data"] or {}).get("timedOut"):
            out["note"] = "IntelliJ timed out - the list may be incomplete"
        return out

    def idea_symbol(self, key: str, path: str, line: int, col: int) -> dict:
        """The GUI's view: a symbol declared in a file hidden from Claude is shown like any other."""
        p, root, rel, full = self._pfile(key, path)
        line, col = int(line), int(col)
        if line < 1 or col < 1:
            raise ValueError("line and col are 1-based")
        r = self._idea_call("get_symbol_info", {"filePath": rel, "line": line, "column": col,
                                                "projectPath": p["path"]})
        if r is None:
            return {"available": False, "info": "", "note": self.idea_status()["note"]}
        if r["error"]:
            return {"available": True, "info": "", "note": r["text"].strip()[:300]}
        data = r["data"] or {}
        info = data.get("symbolInfo") if isinstance(data.get("symbolInfo"), dict) else {}
        text = str(data.get("documentation") or (r["text"] if not data else "") or "")
        decl_text = str(info.get("declarationText") or "")
        if decl_text and decl_text not in text:
            text = (text + "\n\n" + decl_text).strip()
        return {"available": True, "info": text[:20000]}

    # ------------------------------------------------------------ usage (9.7 #11)
    def usage(self) -> dict:
        srcs = []
        for s in sorted(list(self.sessions.values()), key=lambda x: x.created):
            if s.hidden and s.kind != "prodcheck":   # the morning check hides itself when done, its tokens still count
                continue
            src = self._transcript_src(s)
            rel = digest.session_file(src[0], src[1], s.agent) if src and src[1] else None
            path = os.path.join(src[0], rel) if src and rel else self._transcript_file(*src) if src else None
            if not path:
                continue
            try:
                m = os.path.getmtime(path)
            except OSError:
                continue
            srcs.append((s, src, (s.id, path, m)))
        key = tuple(x[2] for x in srcs)
        if self._usage_cache and self._usage_cache[0] == key:
            return self._usage_cache[1]
        zero = lambda: {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}   # noqa: E731
        seen: set = set()
        days: dict[str, dict] = {}
        projs: dict[str, dict] = {}
        total = zero()
        for s, src, _ in srcs:
            per = digest.usage_by_day(src[0], src[1], seen, agent=s.agent)
            pr = projs.setdefault(s.project, dict(zero(), project=s.project, sessions=0))
            pr["sessions"] += 1
            for day, row in per.items():
                d = days.setdefault(day, dict(zero(), day=day))
                for k, v in row.items():
                    d[k] += v
                    pr[k] += v
                    total[k] += v
        tok = lambda r: r["input"] + r["output"] + r["cache_read"] + r["cache_write"]   # noqa: E731
        out = {"days": sorted(days.values(), key=lambda r: r["day"], reverse=True)[:60],
               "projects": sorted(projs.values(), key=lambda r: -tok(r)), "total": total}
        self._usage_cache = (key, out)
        return out
