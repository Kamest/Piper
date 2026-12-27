"""Shared plumbing for piperd: locations, tokens, scrubbing, audit.

Everything Piper keeps lives under $PIPER_HOME (default ~/.piper). That
directory must never sit under a hole library or include mount (Guard L3 checks it), so
nothing a sandbox can write decides what piperd does.
"""
from __future__ import annotations

import errno
import json
import os
import re
import secrets
import sys
import threading
import time


def gui_proxy_timeout(method: str, path: str, default: int = 28) -> int:
    """Keep proxy deadlines above the GUI's supported DB limit, including preview + write.

    Each phase permits 3600 s plus worker/metadata setup; cancellation stays a separate short request.
    """
    endpoint = path.partition('?')[0]
    if (method == 'POST' and endpoint in ('/api/db/query', '/api/db/execute', '/api/db/tx') or
            method == 'GET' and endpoint == '/api/db/meta'):
        return 2 * 3600 + 180
    return default


# Piper was "the hole orchestrator" before the rename: ORCH_* names and ~/.hole-orch. A machine
# that still has them keeps working (an existing ~/.hole-orch holds its running sessions).
for _k in [k for k in os.environ if k.startswith("ORCH_")]:
    os.environ.setdefault("PIPER_" + _k[len("ORCH_"):], os.environ[_k])

REAL_HOME = os.environ.get("PIPER_REAL_HOME") or os.path.expanduser("~")
LEGACY_HOME = os.path.join(REAL_HOME, ".hole-orch")

# Settings › Sandbox › Environment files as of the last session start: hole gets them in its environment and
# expands $NAME in library/include paths with them, so piperd's own checks of those paths must see the same.
HOST_ENV: dict[str, str] = {}
_START_ENV = threading.local()


def use_start_env(values: dict[str, str] | None) -> None:
    """This thread starts (or verifies) a session with an environment of its own (hostenv.py): host_env() is
    these values here, while other starts and the GUI keep HOST_ENV. None ends it."""
    _START_ENV.values = values


def host_env() -> dict[str, str]:
    own = getattr(_START_ENV, "values", None)
    return HOST_ENV if own is None else own


_VAR_RX = re.compile(r"\$(\w+|\{[^}]*\})", re.ASCII)


def expandvars(path: str) -> str:
    """os.path.expandvars over piperd's environment plus host_env() (which wins, as in the hole process)."""
    known = host_env()
    if "$" not in path or not known:
        return os.path.expandvars(path)

    def sub(m):
        name = m.group(1).strip("{}")
        value = known.get(name, os.environ.get(name))
        return m.group(0) if value is None else value
    return _VAR_RX.sub(sub, path)


def _home() -> str:
    """$PIPER_HOME, else ~/.piper - or ~/.hole-orch while only that one exists (migrate_home)."""
    env = os.environ.get("PIPER_HOME")
    if env:   # an old service file names ~/.hole-orch, a symlink to ~/.piper once migrated
        new = os.path.join(REAL_HOME, ".piper")
        migrated = env == LEGACY_HOME and os.path.islink(env) and os.path.realpath(env) == os.path.realpath(new)
        return new if migrated else env
    new = os.path.join(REAL_HOME, ".piper")
    return LEGACY_HOME if not os.path.isdir(new) and os.path.isdir(LEGACY_HOME) else new


PIPER_HOME = _home()


def _testing() -> bool:
    """A test process: a test runner is loaded, or a test harness marked it (and its children) with
    PIPER_TEST=1 - tests/piper-unit/_env.py and the e2e harness (tests/piper-e2e/run.py ENV) do."""
    return os.environ.get("PIPER_TEST") == "1" or "unittest" in sys.modules or "pytest" in sys.modules


def _refuse_real_home_in_tests() -> None:
    """A test process never sees the user's real home: the unit tests rmtree REAL_HOME/.claude,
    .ssh, .m2... in their cleanups. Incident 2026-10-12: `unittest test_guard test_sessions` imported
    common (via guard) before tests/piper-unit/_env.py and wiped the real ~/.claude, ~/.ssh, ~/.m2."""
    if not _testing():
        return
    import pwd
    real = pwd.getpwuid(os.getuid()).pw_dir

    def same(a: str, b: str) -> bool:
        try:
            return os.path.samefile(a, b)   # letter case, firmlinks, symlinks
        except OSError:
            return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))

    if same(REAL_HOME, real) or same(PIPER_HOME, os.path.join(real, ".piper")) \
            or same(PIPER_HOME, os.path.join(real, ".hole-orch")):
        raise RuntimeError("Piper imported in a test with the REAL home (%s, PIPER_HOME %s) - import "
                           "tests/piper-unit/_env.py before any Piper module" % (REAL_HOME, PIPER_HOME))


def _require_os_sandbox() -> None:
    """A test process runs in the OS sandbox of scripts/piper-sandbox.py or not at all: the
    guards below cover this process only, not its children."""
    if not _testing():
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("testsandbox", os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "testsandbox.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.require()


_require_os_sandbox()
_refuse_real_home_in_tests()


def _test_write_roots() -> tuple:
    import tempfile
    roots = [tempfile.gettempdir(), "/tmp", "/dev"]
    roots += [p for p in os.environ.get("PIPER_TEST_ROOTS", "").split(os.pathsep) if p]
    return tuple(os.path.realpath(r).rstrip(os.sep) + os.sep for r in roots)


def _check_test_write(path, what: str, follow: bool = True) -> None:
    """PermissionError unless `path` lies under a test root: the name itself (its directory resolved), and
    with `follow` also what it resolves to - unlink / rename / rmdir act on the name, a symlink's target may
    lie anywhere (a test of a link pointing out of a project); open / chmod / truncate reach the target."""
    if isinstance(path, int):
        return   # an fd: opened (and checked) earlier
    p = os.path.abspath(os.fsdecode(os.fspath(path)))
    names = (os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p)),) \
        + ((os.path.realpath(p),) if follow else ())
    if not all((n.rstrip(os.sep) + os.sep).startswith(_TEST_ROOTS) for n in names):
        raise PermissionError(errno.EACCES, "test process: %s outside the test temp dirs ("
                              "PIPER_TEST_ROOTS adds one)" % what, p)


def _guard_test_writes() -> None:
    """Belt and braces under _refuse_real_home_in_tests: in a test process nothing is deleted, renamed,
    created or written outside the temp dirs (+ PIPER_TEST_ROOTS), whatever path a test or Piper computes.
    Covers shutil.rmtree, os.remove/unlink/rmdir/rename/replace/mkdir/symlink/chmod/truncate, os.open and
    open() for writing; dir_fd-relative calls (rmtree's own inner loop) pass, their top was checked."""
    import builtins
    import io
    import shutil
    w_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def guard(mod, name, paths, cond=lambda a, k: True, follow=False):
        orig = getattr(mod, name)
        if getattr(orig, "_piper_test_guard", False):
            return

        def wrapped(*a, **k):
            if k.get("dir_fd") is None and k.get("src_dir_fd") is None and k.get("dst_dir_fd") is None \
                    and cond(a, k):
                for i, kw in paths:
                    v = a[i] if len(a) > i else k.get(kw)
                    if v is not None:
                        _check_test_write(v, "%s.%s" % (mod.__name__, name), follow)
            return orig(*a, **k)
        wrapped._piper_test_guard = True
        wrapped.__wrapped__ = orig
        setattr(mod, name, wrapped)

    guard(shutil, "rmtree", [(0, "path")])
    for n in ("remove", "unlink", "rmdir", "mkdir"):
        guard(os, n, [(0, "path")])
    for n in ("chmod", "truncate"):
        guard(os, n, [(0, "path")], follow=True)
    for n in ("rename", "replace"):
        guard(os, n, [(0, "src"), (1, "dst")])
    guard(os, "symlink", [(1, "dst")])
    guard(os, "open", [(0, "path")], lambda a, k: (a[1] if len(a) > 1 else k.get("flags", 0)) & w_flags, True)

    def writing(a, k):
        mode = a[1] if len(a) > 1 else k.get("mode", "r")
        return any(c in mode for c in "wax+")
    guard(builtins, "open", [(0, "file")], writing, True)
    io.open = builtins.open


_TEST_ROOTS = _test_write_roots() if _testing() else ()
if _testing():
    _guard_test_writes()


def refuse_real_data_in_tests(names) -> None:
    """Incident 2026-10-12 15:51: a unit run with a live service's data dir in its environment rewrote that
    service's real files - the live sessions lost their access. A test process names such dirs (an
    extension lists its own) under the test dirs or not at all."""
    if not _testing():
        return
    for k in names:
        v = os.environ.get(k)
        if v and not (os.path.realpath(v).rstrip(os.sep) + os.sep).startswith(_TEST_ROOTS):
            raise RuntimeError("Piper imported in a test with the REAL %s (%s) - the extension's test environment "
                               "drops it, the e2e harness sets its own" % (k, v))



def is_wsl() -> bool:
    """Linux under WSL (Windows: the browser and IntelliJ live on the Windows side)."""
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/version") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False
SK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPER_DIR = os.path.join(SK, "piper")

TOKENS_FILE = os.path.join(PIPER_HOME, "tokens")
AUDIT_FILE = os.path.join(PIPER_HOME, "audit.log")
POLICY_FILE = os.path.join(PIPER_HOME, "policy.json")
PROJECTS_FILE = os.path.join(PIPER_HOME, "projects.json")
PROJECTS_LOCK = threading.RLock()   # every read-modify-write of projects.json (Settings, obs mapping, add checkout)
APPROVED_FILE = os.path.join(PIPER_HOME, "approved-settings.json")
SESSIONS_DIR = os.path.join(PIPER_HOME, "sessions")
HOLE_HOME = os.path.join(PIPER_HOME, "hole-home")
TEMPLATE_DIR = os.path.join(PIPER_HOME, "claude-template")
ADVISOR_DIR = os.path.join(PIPER_HOME, "advisor")
# 9.141: the boot piperd last saw ptyhost in + the interrupted-sessions notice the GUI has shown
INTERRUPTED_FILE = os.path.join(PIPER_HOME, "interrupted.json")


def boot_id() -> str:
    """This machine's current boot ("" unknown): Linux's boot_id, macOS's kern.boottime - another value than
    the one stored at the last connect means the sessions ptyhost lost went down with a restart."""
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip()
    except OSError:
        pass
    try:
        import subprocess
        out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"sec\s*=\s*(\d+)", out)
    return m.group(1) if m else ""


def _pty_sock() -> str:
    """$PIPER_HOME/ptyhost.sock, unless that exceeds the AF_UNIX path limit (104 bytes on
    macOS): then a private 0700 dir in the per-user temp dir, named after PIPER_HOME."""
    p = os.path.join(PIPER_HOME, "ptyhost.sock")
    if len(p.encode()) < 100:
        return p
    import hashlib
    import tempfile
    h = (os.getuid(), hashlib.sha1(PIPER_HOME.encode()).hexdigest()[:10])
    old = os.path.join(tempfile.gettempdir(), "orch-%d-%s" % h, "ptyhost.sock")   # a ptyhost started before the rename
    return old if os.path.exists(old) else os.path.join(tempfile.gettempdir(), "piper-%d-%s" % h, "ptyhost.sock")


PTY_SOCK = os.environ.get("PIPER_PTY_SOCK") or _pty_sock()
GITLAB_TOKEN_FILE = os.path.join(PIPER_HOME, "gitlab-token")


def _encoded(path: str) -> str:
    """Claude Code's name of a cwd's transcript dir under ~/.claude/projects."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def _rebased(v, old: str, new: str):
    if isinstance(v, str):
        return new + v[len(old):] if v == old or v.startswith(old + os.sep) else v
    if isinstance(v, list):
        return [_rebased(x, old, new) for x in v]
    if isinstance(v, dict):
        return {k: _rebased(x, old, new) for k, x in v.items()}
    return v


def migrate_home() -> str:
    """Move a pre-rename ~/.hole-orch to ~/.piper, once, and only when nothing runs
    from it: live sandboxes bind-mount paths under it and ptyhost's socket is in it. Returns ""
    (nothing to do), "busy" (ptyhost answers - it moves at a start after `task piper:stop -- all`
    or a reboot) or "moved"; the caller restarts then, every path above was computed from the
    old home. The old path stays as a symlink for whatever still names it (an old service file's
    log, hole's own state); session records and the transcript dirs of the Global agent and the
    production check (their cwd is under the home) are moved along, so Continue finds them."""
    new = os.path.join(REAL_HOME, ".piper")
    if PIPER_HOME != LEGACY_HOME or os.path.islink(LEGACY_HOME) or not os.path.isdir(LEGACY_HOME) \
            or os.path.lexists(new):
        return ""
    import glob
    import socket
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(1)
        probe.connect(PTY_SOCK)
        return "busy"
    except OSError:
        pass
    finally:
        probe.close()
    os.rename(LEGACY_HOME, new)
    os.symlink(new, LEGACY_HOME)
    for meta in glob.glob(os.path.join(new, "sessions", "*", "meta.json")):
        try:
            write_json(meta, _rebased(read_json(meta, {}), LEGACY_HOME, new))
        except (OSError, ValueError):
            pass
    moves = {_encoded(os.path.join(LEGACY_HOME, d)): _encoded(os.path.join(new, d)) for d in ("advisor", "prodcheck")}
    for projects in [os.path.join(REAL_HOME, ".claude", "projects")] + \
            glob.glob(os.path.join(new, "sessions", "*", "claude", "projects")):
        own = projects.startswith(new + os.sep)
        for old_name, new_name in moves.items():
            src, dst = os.path.join(projects, old_name), os.path.join(projects, new_name)
            if os.path.isdir(src) and not os.path.islink(src) and not os.path.lexists(dst):
                try:   # the user's own ~/.claude (claude_dir=host) only gets a link, never a move
                    os.rename(src, dst) if own else os.symlink(old_name, dst)
                except OSError:
                    pass
    audit({"event": "home-migrated", "from": LEGACY_HOME, "to": new})   # AUDIT_FILE: through the symlink
    return "moved"


def ensure_home() -> None:
    os.makedirs(PIPER_HOME, mode=0o700, exist_ok=True)
    os.chmod(PIPER_HOME, 0o700)
    for d in (SESSIONS_DIR, HOLE_HOME, TEMPLATE_DIR, ADVISOR_DIR):
        os.makedirs(d, mode=0o700, exist_ok=True)
    for f in (TOKENS_FILE, AUDIT_FILE):
        if not os.path.exists(f):
            fd = os.open(f, os.O_WRONLY | os.O_CREAT, 0o600)
            if f == TOKENS_FILE:
                os.write(fd, b"# piperd tokens: <token> TAB <scope> TAB <label> (mode 600)\n")
            os.close(fd)
        os.chmod(f, 0o600)


# ------------------------------------------------------------------ tokens
def load_tokens() -> dict:
    """TSV `token scope label` per line, re-read on every request."""
    out = {}
    try:
        with open(TOKENS_FILE) as f:
            for line in f:
                line = line.rstrip("\n")
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 2 and parts[0]:
                    out[parts[0]] = {"scope": parts[1],
                                     "label": parts[2] if len(parts) > 2 else ""}
    except FileNotFoundError:
        pass
    return out


def mint_token(label: str = "gui") -> str:
    tok = secrets.token_urlsafe(24)
    with open(TOKENS_FILE, "a") as f:
        f.write("%s\t*\t%s\n" % (tok, label))
    os.chmod(TOKENS_FILE, 0o600)
    return tok


def own_token(label: str) -> str:
    """The token in $PIPER_HOME/<label>-token (0600), minted once with that label: the GUI's
    (`gui`) and `piper attach`'s (`tty`) - read from a file, never from argv (visible in ps)."""
    path = os.path.join(PIPER_HOME, "%s-token" % label)
    tok = None
    if os.path.exists(path):
        with open(path) as f:
            tok = f.read().strip()
        if tok not in load_tokens():
            tok = None
    if not tok:
        tok = mint_token(label)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.write(fd, tok.encode())
        os.close(fd)
    return tok


def revoke_token(label: str) -> int:
    """Drop every token with this label and its <label>-token file (9.56: the remote device's); the
    next request with it gets 401, load_tokens() is read per request. Returns how many went."""
    try:
        with open(TOKENS_FILE) as f:
            lines = f.readlines()
    except FileNotFoundError:
        lines = []
    keep = [ln for ln in lines if ln.startswith("#") or ln.rstrip("\n").split("\t")[2:3] != [label]]
    tmp = TOKENS_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.writelines(keep)
    os.replace(tmp, TOKENS_FILE)
    try:
        os.unlink(os.path.join(PIPER_HOME, "%s-token" % label))
    except FileNotFoundError:
        pass
    return len(lines) - len(keep)


# ------------------------------------------------------------------ scrubbing
# The secret scrubber of everything Piper shows a sandbox or the GUI from logs and tools
# (an extension may keep its own copy in step with it - its tests compare them).
SCRUB = [
    # the value may be quoted ("password": "a b", as in JSON) - the whole quoted value goes
    re.compile(r"(?i)\b((?:[\w.-]{0,64}[_.-])?(?:password|passwd|pwd|secret|token|api[_-]?key"
               r"|access[_-]?key|private[_-]?key)(?:[_.-][\w.-]{0,64})?)([\"']?\s*[=:]\s*)"
               r"(?:\"[^\"\n]{0,4096}\"|'[^'\n]{0,4096}'|\S+)"),
    re.compile(r"(?i)\b(authorization)(\s*:\s*)\S+(\s+\S+)?"),
    re.compile(r"(?i)\b(bearer)(\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)(://[^/\s:@]{0,256}:)[^@\s]{1,256}(@)"),  # scheme://user:pass@host (also redis://:pass@)
    # a bare token pasted without a key name: GitLab, GitHub, Slack prefixes
    re.compile(r"\b(glpat-|gldt-|glrt-|glptt-|ghp_|gho_|ghu_|ghs_|ghr_|github_pat_|xox[abpr]-)[A-Za-z0-9_.-]{8,}"),
    # an env-style name glued to the key word without a separator: PGPASSWORD=, REDISPASSWORD=
    # (upper case only, so prose like "mysecret=" or camelCase stays as the [0] rule decides)
    re.compile(r"\b([A-Z][A-Z0-9_]{0,63}(?:PASSWORD|PASSWD|PWD|SECRET|TOKEN|APIKEY))(=)\S+"),
    # a CLI flag with the value after a space: --password foo, --token foo
    re.compile(r"(?i)(?<![\w-])(--(?:password|passwd|pass|token|secret|api[_-]?key|access[_-]?key)\s+)(?!-)\S+"),
    # a private key block: the header stays, the body goes - a run glued to it (one line, JSON-escaped \n)
    # or the base64 / Proc-Type / DEK-Info / blank lines under it; a log quoting the header keeps its text
    re.compile(r"(-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----)(?:[A-Za-z0-9+/=\\]+|(?:[ \t]*\r?\n"
               r"(?:(?:Proc-Type|DEK-Info): [^\n\[]{0,200}|[A-Za-z0-9+/]{16,256}={0,2}|[A-Za-z0-9+/]{1,15}={1,2}|)"
               r"(?=[ \t]*\r?(?:\n|$)))+)"),
    # AWS access key ids and JWTs, pasted bare
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    # (?<!...) not \b: a start inside a run ("-eyJ-eyJ...") rescanned the rest of it - quadratic (review 3)
    re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"),
    # mysql/mariadb -pSECRET (only on a line that runs one of them: -p means a password there)
    re.compile(r"(\s-p)(?=[^\s-])\S+"),
]
# High-confidence secret VALUES (not names): source code and docs that only mention passwords or
# tokens pass; a pasted forge/Slack token, private key body, AWS key id or JWT does not.
SECRET_VALUE_RULES = {
    'forge or chat token': SCRUB[4],
    'private key': re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----\s*\r?\n(?:(?:Proc-Type|DEK-Info): [^\n]*\r?\n)*"
                              r"[ \t]*[A-Za-z0-9+/]{40,}"),
    'AWS access key': SCRUB[8],
    'JWT': re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    'URL password': re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,20}://[^/\s:@{}$<>]{1,256}:(?![{$<%])[^@\s/{}$<>]{4,256}@"),
}


def secret_findings(text: str) -> list[str]:
    """Rule names (never the matched values) of high-confidence secret values in a text."""
    return [name for name, rule in SECRET_VALUE_RULES.items() if rule.search(text)]


KEY_WORD = re.compile(r"(?i)passw|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key")
MYSQL_LINE = re.compile(r"(?i)\b(?:mysql|mysqldump|mysqladmin|mariadb)\b")


# bidi controls (LRE..RLO, LRI..PDI, LRM/RLM, ALM): in a title from GitLab or a rename they can show
# text in another order than it is stored (an "RLO" spoof) - dropped from untrusted display strings
BIDI = dict.fromkeys(map(ord, "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c"))


def no_bidi(text: str) -> str:
    return text.translate(BIDI)


def snapshot_error(turns) -> str:
    """The session's current snapshot warning: only its latest turn's. An earlier failed turn keeps its
    own mark in Review; once a later snapshot works the session no longer reports it."""
    last = turns[-1] if turns else None
    return (last.get("unavailable") or "") if isinstance(last, dict) else ""


# ...and what a card must not hide either: zero-width characters, word joiners, BOM, Unicode tags
# (U+E0000-E007F, invisible "ASCII smuggling" of text the human never sees but a reader model does).
# Not U+200D (ZWJ) nor the variation selectors: they join emoji (👨‍👩‍👧, ❤️) and reorder nothing (B-N5-1, as text.ts)
INVISIBLE = [0x180E, 0x200B, 0x200C, 0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0xFEFF] + \
    list(range(0xE0000, 0xE0080))
SHOW_BIDI = {c: "[U+%04X]" % c for c in list(BIDI) + INVISIBLE}


def show_bidi(obj):
    """What a card shows: a bidi control (or an invisible character) the agent put into a command, SQL or
    comment becomes a visible [U+202E] - the human must see the text in the order it RUNS, not reordered (round 11). Strings in
    dicts / lists too; the action itself uses its own copy."""
    if isinstance(obj, str):
        return obj.translate(SHOW_BIDI)
    if isinstance(obj, dict):
        return {k: show_bidi(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [show_bidi(v) for v in obj]
    return obj


def prod_words_rx() -> str:
    """An extension's PROD_WORDS (more names that mean production) as `|a|b`, the tail of a regex group."""
    import extensions   # lazily: an extension's modules import common
    return "".join("|" + re.escape(str(w).lower()) for w in extensions.items("PROD_WORDS"))


def scrub(line: str) -> str:
    if KEY_WORD.search(line):   # [0] costs ~64 steps per word boundary - skip it when no key word is there
        line = SCRUB[0].sub(r"\1\2[scrubbed]", line)
    line = SCRUB[1].sub(r"\1\2[scrubbed]", line)
    line = SCRUB[2].sub(r"\1\2[scrubbed]", line)
    line = SCRUB[3].sub(r"\1[scrubbed]\2", line)
    line = SCRUB[4].sub(r"\1[scrubbed]", line)
    line = SCRUB[5].sub(r"\1\2[scrubbed]", line)
    line = SCRUB[6].sub(r"\1[scrubbed]", line)
    line = SCRUB[7].sub(r"\1[scrubbed]", line)
    line = SCRUB[8].sub("[scrubbed]", line)
    line = SCRUB[9].sub("[scrubbed]", line)
    if MYSQL_LINE.search(line):
        line = "\n".join(SCRUB[10].sub(r"\1[scrubbed]", ln) if MYSQL_LINE.search(ln) else ln
                          for ln in line.split("\n"))
    return line


def brief_error(error: BaseException, limit: int = 200) -> str:
    """An exception for one log line: its class and the scrubbed, bounded first line of its message.
    The class alone ("failed (GitError)") could not be diagnosed; the whole message may span lines."""
    first = next((line.strip() for line in str(error).splitlines() if line.strip()), "")
    first = "".join(ch if ch.isprintable() else " " for ch in scrub(first))[:limit].rstrip()
    return "%s: %s" % (type(error).__name__, first) if first else type(error).__name__


# ------------------------------------------------------------------ audit
_AUDIT_LOCK = threading.Lock()


def audit(event: dict) -> None:
    """One JSON line per security-relevant decision (spawn, attestation, GitLab call, ...)."""
    rec = dict(event)
    rec["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    line = json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n"
    with _AUDIT_LOCK:
        fd = os.open(AUDIT_FILE, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode())
        finally:
            os.close(fd)


MODEL_RX = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,99}")   # an agent CLI's --model value, never an option


def audit_tail(limit: int = 300, session: str | None = None, max_bytes: int = 4 << 20) -> list[dict]:
    """The newest audit records first (the last max_bytes of the log), optionally of one session."""
    try:
        with open(AUDIT_FILE, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            raw = f.read()
    except FileNotFoundError:
        return []
    lines = raw.decode("utf-8", "replace").splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]   # the first line is cut
    out = []
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        # a session's history includes what it did in its agent's worktree (`<session>~<worktree>`)
        if not isinstance(rec, dict) or (session and rec.get("session") != session
                                         and not str(rec.get("session") or "").startswith(session + "~")):
            continue
        out.append(rec)
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ json files
_BROKEN: dict[str, tuple] = {}   # path -> (mtime_ns, size) of the broken version already reported


def read_json(path: str, default):
    """`default` for a missing file - and for a broken one (a hand edit, a full disk): it is kept as
    <path>.corrupt for the human and reported (once per version), rather than stopping piperd or every request."""
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except ValueError as e:
        try:
            st = os.stat(path)
            ver = (st.st_mtime_ns, st.st_size)
        except OSError:
            ver = None
        if ver is not None and _BROKEN.get(path) == ver:
            return default
        _BROKEN[path] = ver
        try:
            with open(path, "rb") as src, open(path + ".corrupt", "wb") as dst:
                dst.write(src.read())
        except OSError:
            pass
        print("piperd: %s is not valid JSON (%s) - ignored, a copy kept as %s.corrupt" % (path, e, path), flush=True)
        return default


def write_json(path: str, data, mode: int = 0o600) -> None:
    """Atomic write (tmp + rename) so a reader never sees half a file."""
    tmp = "%s.tmp.%d.%s" % (path, os.getpid(), secrets.token_hex(4))   # unique per writer thread
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


# ------------------------------------------------------------------ sandbox-writable trees
# A session's config dir is mounted read-write into its sandbox, and Claude runs there with
# --dangerously-skip-permissions: after the first spawn that whole tree is hostile. piperd
# touches it only through these helpers. Every path component is opened with O_NOFOLLOW
# relative to the previous directory fd, so a planted symlink (a file or any parent dir)
# can never redirect a host-side read or write outside the tree.
import stat as _stat  # noqa: E402

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_DIRFLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | _NOFOLLOW


class UnsafePath(OSError):
    pass


def _dataless_iopolicy():
    import ctypes
    return ctypes.CDLL(None)


def with_dataless_retry(operation, *args, **kwargs):
    """Retry an open or read with macOS File Provider downloads enabled for this thread only."""
    try:
        return operation(*args, **kwargs)
    except OSError as e:
        if sys.platform != "darwin" or e.errno != errno.EDEADLK:
            raise

    # Apple TN3150: dataless files can return EDEADLK when materialization is off.
    # sys/resource.h: IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES, IOPOL_SCOPE_THREAD, *_ON.
    kind, scope, enabled = 3, 1, 2
    try:
        libc = _dataless_iopolicy()
        previous = libc.getiopolicy_np(kind, scope)
        changed = previous >= 0 and previous != enabled and libc.setiopolicy_np(kind, scope, enabled) == 0
    except (AttributeError, OSError):
        changed = False
    if changed:
        try:
            return operation(*args, **kwargs)
        except OSError as e:
            if e.errno != errno.EDEADLK:
                raise
        finally:
            libc.setiopolicy_np(kind, scope, previous)
    raise OSError(errno.EDEADLK, "macOS could not read the file. If it is stored in the cloud, make it available "
                                "offline in Finder on the Mac running Piper and try again.")


def _parts(rel: str) -> list[str]:
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise UnsafePath("'..' in %r" % rel)
    return parts


def _open_dir(root: str, parts: list[str]) -> int:
    fd = os.open(root, _DIRFLAGS)
    try:
        for p in parts:
            nfd = _open_dir_at(fd, p)
            os.close(fd)
            fd = nfd
    except OSError:
        os.close(fd)
        raise
    return fd


def _open_dir_at(dfd: int, name: str) -> int:
    """One directory below an open directory fd, never through a symlink."""
    return os.open(name, _DIRFLAGS, dir_fd=dfd)


def safe_read(root: str, rel: str, max_bytes: int = 1 << 20, offset: int = 0, *, single_link: bool = False) -> bytes:
    """Read a regular file below `root` without following any symlink."""
    return _read_regular(root, rel, max_bytes, offset, single_link, complete=False)[0]


_EDIT_LIMIT = 1 << 20


def read_for_update(root: str, rel: str) -> tuple[bytes, os.stat_result | None]:
    """Whole contents and their version from the same descriptor. Only absence permits creation."""
    try:
        return _read_regular(root, rel, _EDIT_LIMIT, 0, True, complete=True)
    except FileNotFoundError:
        return b"", None


def _read_regular(root, rel, max_bytes, offset, single_link, *, complete):
    parts = _parts(rel)
    dfd = _open_dir(root, parts[:-1])
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=dfd)
    finally:
        os.close(dfd)
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode):
            raise UnsafePath("%s is not a regular file" % rel)
        if single_link and st.st_nlink != 1:
            raise UnsafePath("multiple hard links are not allowed")
        if offset:
            os.lseek(fd, offset, os.SEEK_SET)
        if complete and st.st_size > max_bytes:
            raise ValueError("%s exceeds %d bytes" % (rel, max_bytes))
        data = os.read(fd, max_bytes)
        if complete and (len(data) != st.st_size or file_version(os.fstat(fd)) != file_version(st)):
            raise NotPinned("%s changed while reading" % rel)
        return data, st
    finally:
        os.close(fd)


def safe_stat(root: str, rel: str) -> os.stat_result:
    """lstat of a regular file below `root` (raises UnsafePath for links, dirs, devices)."""
    parts = _parts(rel)
    dfd = _open_dir(root, parts[:-1])
    try:
        st = os.stat(parts[-1], dir_fd=dfd, follow_symlinks=False)
    finally:
        os.close(dfd)
    if not _stat.S_ISREG(st.st_mode):
        raise UnsafePath("%s is not a regular file" % rel)
    return st


def safe_size(root: str, rel: str) -> int:
    return safe_stat(root, rel).st_size


def safe_listdir(root: str, rel: str = "", *, directories_only: bool = False) -> list[str]:
    fd = _open_dir(root, _parts(rel))
    try:
        if directories_only:
            with os.scandir(fd) as entries:
                return [entry.name for entry in entries if entry.is_dir(follow_symlinks=False)]
        return os.listdir(fd)
    finally:
        os.close(fd)


def safe_is_dir(root: str, rel: str) -> bool:
    try:
        os.close(_open_dir(root, _parts(rel)))
        return True
    except OSError:
        return False


def safe_unlink(root: str, rel: str) -> None:
    parts = _parts(rel)
    dfd = _open_dir(root, parts[:-1])
    try:
        os.unlink(parts[-1], dir_fd=dfd)   # unlink never follows the final symlink
    finally:
        os.close(dfd)


class NotPinned(ValueError):
    """The write was refused before mutation or the displaced entry was restored."""


class WriteInterference(ValueError):
    """The destructive step ran and another writer may have lost data."""


def _lock_writer(fd: int) -> None:
    """Coordinate cooperating writers without blocking a session on a busy file."""
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        raise NotPinned("cannot lock the file for writing") from exc


def file_version(st: os.stat_result | None) -> tuple | None:
    """Identity and change token for an expected file at publication, including chmod and inode reuse."""
    return None if st is None else (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _renameat(sfd: int, src: str, dfd: int, dst: str, *, exchange: bool) -> None:
    """Atomic rename with either swap or no-replace semantics. Never fall back to replacement."""
    import ctypes
    if "\0" in src or "\0" in dst:
        raise ValueError("invalid file name")
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = getattr(libc, "renameatx_np", None)
        flags = 2 if exchange else 4  # sys/stdio.h: RENAME_SWAP, RENAME_EXCL
    else:
        rename = getattr(libc, "renameat2", None) if sys.platform.startswith("linux") else None
        flags = 2 if exchange else 1  # linux/fs.h: RENAME_EXCHANGE, RENAME_NOREPLACE
    if rename is None:
        raise OSError(errno.ENOTSUP, "safe rename unavailable; save to a new file")
    if rename(sfd, os.fsencode(src), dfd, os.fsencode(dst), flags):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def rename_exclusive(sfd: int, src: str, dfd: int, dst: str) -> None:
    """Move exactly one directory entry, refusing a concurrent creation at dst."""
    _renameat(sfd, src, dfd, dst, exchange=False)


def _exchange(dfd: int, left: str, right: str) -> None:
    """Swap existing entries atomically, retaining the actual displaced file."""
    _renameat(dfd, left, dfd, right, exchange=True)


def _file_digest(fd: int, size: int) -> str:
    import hashlib
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        chunk = os.pread(fd, min(size - offset, 1 << 20), offset)
        if not chunk:
            return ""
        digest.update(chunk)
        offset += len(chunk)
    return digest.hexdigest()


def _matches_entry(dfd, path, fd, version, digest):
    """A rename can change ctime. Check the actual inode and bytes, then recheck the full token."""
    before = os.fstat(fd)
    return (file_version(before)[:-1] == file_version(version)[:-1]
            and _file_digest(fd, before.st_size) == digest
            and file_version(os.stat(path, dir_fd=dfd, follow_symlinks=False)) == file_version(before))


def _linux_lease(fd: int, kind: int) -> None:
    import fcntl
    import signal
    # Keep lease notifications local to this fd. Default SIGIO would kill piperd.
    if signal.getsignal(signal.SIGURG) not in (signal.SIG_DFL, signal.SIG_IGN):
        raise NotPinned("cannot safely request exclusive file access")
    fcntl.fcntl(fd, fcntl.F_SETSIG, signal.SIGURG)
    fcntl.fcntl(fd, fcntl.F_SETLEASE, kind)


def _mac_sole_read_open(fd: int) -> bool:
    """A positive answer rules out another open on the displaced inode.

    Duplicates share an open file description, so only take this shortcut for
    a read-only fd. Busy includes event observers. Let the usual holder check
    distinguish those from writers, also on systems without this selector.
    """
    import ctypes
    import fcntl
    if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE:
        return False
    ffsctl = getattr(ctypes.CDLL(None), "ffsctl", None)
    if ffsctl is None:
        return False
    # XNU bsd/sys/fsctl.h: FSIOC_FD_ONLY_OPEN_ONCE = _IOWR('A', 21, uint32_t).
    return ffsctl(fd, ctypes.c_ulong(0xC0044115), ctypes.byref(ctypes.c_uint32()), 0) == 0


def _can_discard(dfd, path, fd, version, digest):
    """After displacement, a writer that opened the public name can still have this inode.
    Check for holders *before* validating its final bytes. Keep any lease until close."""
    import fcntl
    try:
        if not os.path.samestat(version, os.stat(path, dir_fd=dfd, follow_symlinks=False)):
            return False
        if sys.platform.startswith("linux"):
            kind = fcntl.F_WRLCK if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE else fcntl.F_RDLCK
            _linux_lease(fd, kind)
        elif sys.platform == "darwin":
            if not _mac_sole_read_open(fd):
                # F_GETPATH on the directory also works after an atomic swap.
                parent = fcntl.fcntl(dfd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]
                _mac_check_holders(os.fsdecode(os.path.join(parent, os.fsencode(path))), fd, version)
        else:
            return False
        return (_matches_entry(dfd, path, fd, version, digest)
                and (sys.platform == "darwin" or fcntl.fcntl(fd, fcntl.F_GETLEASE) == kind))
    except (OSError, NotPinned, AttributeError, NotImplementedError):
        return False


def remove_checked(root: str, rel: str, expected: os.stat_result, *, hidden: bool) -> None:
    """Revert a creation only if the displaced file matches the reviewed one.
    Never stage hidden data next to a mount. Reversal cannot replace a third writer."""
    parts = _parts(rel)
    dfd = _open_dir(root, parts[:-1])
    name = parts[-1]
    tmp = ".piperd-%s.tmp" % secrets.token_hex(16)
    stage = dfd
    try:
        if hidden:
            os.makedirs(RECOVERED_DIR, mode=0o700, exist_ok=True)
            stage = os.open(RECOVERED_DIR, _DIRFLAGS)
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=dfd)
        try:
            _lock_writer(fd)
            if file_version(os.fstat(fd)) != file_version(expected):
                raise NotPinned("the file changed before removal")
            original = _file_digest(fd, expected.st_size)
            if not original or file_version(os.fstat(fd)) != file_version(expected):
                raise NotPinned("the file changed before removal")
            rename_exclusive(dfd, name, stage, tmp)
            try:
                if _can_discard(stage, tmp, fd, expected, original):
                    os.unlink(tmp, dir_fd=stage)
                    return
                rename_exclusive(stage, tmp, dfd, name)
            except OSError as exc:
                where = "Piper's recovery directory" if hidden else "the file's directory"
                raise ValueError("Check %s in %s before retrying the removal." % (tmp, where)) from exc
            raise NotPinned("the file changed during removal and was restored")
        finally:
            os.close(fd)
    finally:
        if stage != dfd:
            os.close(stage)
        os.close(dfd)


def _publish_checked(dfd, name, tmp, new_fd, expected, data):
    """Never discard an unknown version, including during conflict recovery."""

    def matches(path, fd, version, digest):
        return _matches_entry(dfd, path, fd, version, digest)

    new = os.fstat(new_fd)
    swapped = False
    try:
        old_fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=dfd)
        try:
            _lock_writer(old_fd)
            if file_version(os.fstat(old_fd)) != file_version(expected):
                raise NotPinned("the file changed before writing")
            original = _file_digest(old_fd, expected.st_size)
            replacement = _sha(data)
            if (not original or not matches(tmp, new_fd, new, replacement)
                    or file_version(os.stat(name, dir_fd=dfd, follow_symlinks=False)) != file_version(expected)):
                raise NotPinned("the file changed before writing")
            _exchange(dfd, tmp, name)
            swapped = True
            if not matches(name, new_fd, new, replacement):
                raise OSError(errno.EBUSY, "another save followed the exchange")
            if not _can_discard(dfd, tmp, old_fd, expected, original):
                # Only reverse our own publication. A racing third save during
                # reversal must also survive at tmp, never fall through cleanup.
                if matches(name, new_fd, new, replacement):
                    _exchange(dfd, tmp, name)
                    if _can_discard(dfd, tmp, new_fd, new, replacement):
                        swapped = False
                        raise NotPinned("the file changed during save; the other version was restored")
                raise OSError(errno.EBUSY, "another save prevented rollback")
            os.unlink(tmp, dir_fd=dfd)
        finally:
            os.close(old_fd)
    except (OSError, NotPinned) as exc:
        if swapped:
            raise WriteInterference("Concurrent save or filesystem error. Check both the file and %s in its directory "
                                    "before retrying." % tmp) from exc
        if isinstance(exc, FileNotFoundError):
            raise NotPinned("the file was removed before writing") from exc
        raise


class _MacACL:
    """Edit a Darwin extended ACL only through the pinned file descriptor."""

    def __init__(self, fd: int):
        import ctypes as c
        self.fd = fd
        self.version = file_version(os.fstat(fd))
        lib = c.CDLL(None, use_errno=True)
        p, i = c.c_void_p, c.c_int

        def bind(name, result, *args):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, args
            return fn

        # sys/acl.h and membership.h. Resolve all symbols before allocating.
        get = bind("acl_get_fd", p, i)
        init = bind("acl_init", p, i)
        self._free = bind("acl_free", i, p)
        self._set = bind("acl_set_fd", i, i, p)
        self._copy = bind("acl_copy_ext", c.c_ssize_t, p, p, c.c_ssize_t)
        self._create = bind("acl_create_entry_np", i, p, p, i)
        self._tag = bind("acl_set_tag_type", i, p, i)
        self._permissions = bind("acl_set_permset_mask_np", i, p, c.c_uint64)
        self._qualifier = bind("acl_set_qualifier", i, p, p)
        self._uuid = bind("mbr_gid_to_uuid", i, c.c_uint, p)
        self._entry = bind("acl_get_entry", i, p, i, p)
        self._delete = bind("acl_delete_entry", i, p, p)
        self._dup = bind("acl_dup", p, p)
        c.set_errno(0)
        self.acl = p(get(fd))
        self.present = bool(self.acl)
        if not self.present:
            if c.get_errno() != errno.ENOENT:
                raise OSError("cannot read file permissions")
            self.acl = p(init(2))
            if not self.acl:
                raise OSError("cannot initialize file permissions")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._free(self.acl)

    def digest(self) -> str:
        import ctypes as c
        buf = c.create_string_buffer(8192)  # Darwin ACL_MAX_ENTRIES = 128
        size = self._copy(buf, self.acl, len(buf))
        if not 0 < size <= len(buf):
            raise OSError("cannot verify file permissions")
        return _sha(buf.raw[:size])

    def deny_writes(self, marker: str, index: int = 0) -> None:
        import ctypes as c
        import grp
        everyone = c.create_string_buffer(16)
        try:
            gid = grp.getgrnam("everyone").gr_gid
        except KeyError as exc:
            raise OSError("cannot resolve the everyone group") from exc
        if self._uuid(gid, everyone):
            raise OSError("cannot resolve the everyone group")
        # A second deny makes this exact guard unique across crashes. Neither
        # entry grants access. Prepend both before any existing allow entries.
        for principal in (bytes.fromhex(marker), everyone):
            entry = c.c_void_p()
            if (self._create(c.byref(self.acl), c.byref(entry), index)
                    or self._tag(entry, 2)   # ACL_EXTENDED_DENY
                    or self._permissions(entry, (1 << 2) | (1 << 5))  # WRITE_DATA | APPEND_DATA
                    or self._qualifier(entry, principal)):
                raise OSError("cannot protect file permissions")

    def _drop_pair(self, index: int) -> None:
        import ctypes as c
        for _ in range(2):
            entry = c.c_void_p()
            if self._entry(self.acl, index, c.byref(entry)) or self._delete(self.acl, entry):
                raise OSError("cannot restore file permissions")

    def drop_denials(self, marker: str) -> None:
        """A concurrent rule can shift the pair. Prove its identity on a copy
        by reconstructing both deny entries, including the per-write marker."""
        import ctypes as c
        original = self.acl
        digest = self.digest()
        for index in range(127):   # at most ACL_MAX_ENTRIES - 1 possible pairs
            copy = c.c_void_p(self._dup(original))
            if not copy:
                raise OSError("cannot check file permissions")
            try:
                self.acl = copy
                self._drop_pair(index)
                self.deny_writes(marker, index)
                matches = self.digest() == digest
            finally:
                self._free(self.acl)
                self.acl = original
            if matches:
                self._drop_pair(index)
                return
        raise OSError("cannot identify temporary file permissions")

    def apply(self, *, remove=False) -> None:
        import ctypes as c
        if file_version(os.fstat(self.fd)) != self.version:
            raise OSError("the file changed while checking permissions")
        # sys/fcntl.h: _FILESEC_REMOVE_ACL. An absent ACL is distinct from an empty one.
        if self._set(self.fd, c.c_void_p(1) if remove else self.acl):
            raise OSError("cannot update file permissions")


def _mac_restore_acl(fd: int, guard: dict) -> bool:
    """Never install permissions from a journal. Remove only our two exact denials."""
    with _MacACL(fd) as current:
        digest = current.digest()
        if digest == guard["before"] and current.present == guard["present"]:
            return True  # interrupted before applying the guard or after releasing it
        if not current.present:
            raise OSError("file permissions changed during the save")
        unchanged = digest == guard["protected"]
        current.drop_denials(guard["marker"])
        restored_digest = current.digest()
        if unchanged and restored_digest != guard["before"]:
            raise OSError("cannot identify the original permissions")
        remove = not guard["present"] and restored_digest == guard["before"]
        current.apply(remove=remove)
    with _MacACL(fd) as restored:
        if restored.digest() != restored_digest or restored.present == remove:
            raise OSError("cannot confirm restored permissions")
    return unchanged


def _mac_check_holders(path: str, fd: int, st: os.stat_result) -> None:
    """Once new write opens are blocked, refuse an already open file, including another fd here."""
    import ctypes
    import fcntl
    # libproc.h: PROC_ALL_PIDS, PROC_LISTPIDSPATH_EXCLUDE_EVTONLY. We need only
    # distinguish our own reference from any second holder. Never report pids.
    holders = (ctypes.c_int * 2)()
    size = ctypes.CDLL(None).proc_listpidspath(1, 0, os.fsencode(path), 2, holders, ctypes.sizeof(holders))
    if size != ctypes.sizeof(ctypes.c_int) or holders[0] != os.getpid():
        raise NotPinned("cannot confirm exclusive access to the open file")
    for entry in os.listdir("/dev/fd"):
        if not entry.isdecimal() or int(entry) == fd:
            continue
        other = int(entry)
        try:
            if os.path.samestat(st, os.fstat(other)) and fcntl.fcntl(other, fcntl.F_GETFL) & os.O_ACCMODE:
                raise NotPinned("another writer has the file open")
        except OSError as exc:
            if exc.errno != errno.EBADF:   # a descriptor can close during enumeration
                raise


def _linux_acl(fd: int) -> bytes:
    """The access ACL includes named principals whose rights depend on the group mask."""
    try:
        return os.getxattr(fd, "system.posix_acl_access")
    except OSError as exc:
        if exc.errno not in (errno.ENODATA, errno.ENOTSUP):
            raise
        return b""


def _linux_restricted_acl(acl: bytes) -> bytes:
    """Predict chmod's changes before applying them. A concurrent ACL is never our baseline."""
    import struct
    if not acl:
        return acl
    # Linux UAPI linux/posix_acl_xattr.h and linux/posix_acl.h. The mode maps
    # to USER_OBJ, MASK (GROUP_OBJ without a mask) and OTHER. Leave named entries alone.
    if acl[:4] != struct.pack("<I", 2) or (len(acl) - 4) % 8:
        raise OSError(errno.ENOTSUP, "unsupported access ACL")
    entries = list(struct.iter_unpack("<HHI", acl[4:]))
    group = 0x10 if any(tag == 0x10 for tag, _, _ in entries) else 0x04
    result = bytearray(acl)
    for index, (tag, bits, _) in enumerate(entries):
        if tag in (0x01, group, 0x20):
            struct.pack_into("<H", result, 4 + 8 * index + 2, bits & ~2)
    return bytes(result)


def _linux_restore_mode(fd: int, guard: dict, *, truncated: bool = False) -> bool:
    """Restore only our own restriction on the pinned inode. An ambiguous chmod needs review."""
    st = os.fstat(fd)
    mode = guard["mode"]
    if st.st_uid != os.geteuid() or st.st_gid != guard["gid"]:
        return False
    if _stat.S_IMODE(st.st_mode) == mode:
        return _sha(_linux_acl(fd)) == guard["before"]
    if (_stat.S_IMODE(st.st_mode) != mode & ~0o222 or "ctime" not in guard
            or _sha(_linux_acl(fd)) != guard["protected"]):
        return False
    # Only the live holder knows ftruncate returned. After a crash, touch or a
    # second truncate can also leave an empty file with identical mtime and ctime.
    if truncated:
        if st.st_size or not st.st_mtime_ns == st.st_ctime_ns >= guard["ctime"]:
            return False
    elif st.st_ctime_ns != guard["ctime"] or st.st_size != guard["size"]:
        return False
    if file_version(os.fstat(fd)) != file_version(st):
        return False
    os.fchmod(fd, mode)
    return _stat.S_IMODE(os.fstat(fd).st_mode) == mode and _sha(_linux_acl(fd)) == guard["before"]


# A blocked open can outlast the lease if the writer is stopped immediately
# after F_GETLEASE. Deliver the break notification to a single-use process
# that cannot resume the truncate with SIGIO pending. Only this process may
# opt into a fatal signal, and only after verifying ownership of the lease fd.
_LINUX_TRUNCATE = """
import fcntl, os, signal, sys
fd = int(sys.argv[1])
pid = os.getpid()
if pid <= 1:
    sys.exit(1)
fcntl.fcntl(fd, fcntl.F_SETOWN, pid)
if fcntl.fcntl(fd, fcntl.F_GETOWN) != pid:
    sys.exit(1)
signal.signal(signal.SIGIO, signal.SIG_DFL)
signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGIO])
fcntl.fcntl(fd, fcntl.F_SETSIG, signal.SIGIO)
if os.getppid() != int(sys.argv[2]) or fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK:
    sys.exit(1)
os.ftruncate(fd, 0)
os.write(1, b'done')
"""


def _truncate_pinned(fd: int) -> None:
    if not sys.platform.startswith("linux"):
        os.ftruncate(fd, 0)
        return
    import subprocess
    # No path lookup, project code or inherited environment in the helper.
    # A missing acknowledgement can also mean it died just after truncating.
    try:
        result = subprocess.run([sys.executable, "-ISB", "-c", _LINUX_TRUNCATE, str(fd), str(os.getpid())],
                                pass_fds=(fd,), env={}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=5)
        if result.returncode == 0 and result.stdout == b"done":
            return
    except (OSError, subprocess.SubprocessError):
        pass
    raise WriteInterference("Exclusive file access changed or the protected save was interrupted. "
                            "Check the file and Piper recovery before retrying.")


def _truncate_checked(dfd: int, name: str, path: str, fd: int, expected: os.stat_result, digest: str,
                      on_guard=None) -> None:
    """Protect the destructive step itself. Never replace a sandbox's over-mounted inode."""
    import fcntl
    lease = False
    truncated = False
    guard = None
    restriction = None
    transient = None
    changes = None
    try:
        try:
            if sys.platform.startswith("linux"):
                # F_SETLEASE excludes existing holders, but a blocked open can break
                # the lease while this thread is suspended just before ftruncate.
                _linux_lease(fd, fcntl.F_WRLCK)
                lease = True
                mode = _stat.S_IMODE(expected.st_mode)
                if mode & 0o222:
                    if mode & ~0o777 or expected.st_uid != os.geteuid():
                        raise NotPinned("cannot safely protect the file permissions")
                    acl = _linux_acl(fd)
                    intent = {"mode": mode, "gid": expected.st_gid, "size": expected.st_size, "before": _sha(acl),
                              "protected": _sha(_linux_restricted_acl(acl))}
                    transient = on_guard(linux_guard=intent)
                    if file_version(os.fstat(fd)) != file_version(expected):
                        raise NotPinned("the file changed before protecting it")
                    os.fchmod(fd, mode & ~0o222)
                    restriction = intent
                    fenced = os.fstat(fd)
                    intent["ctime"] = fenced.st_ctime_ns
                    if (fenced.st_mode != expected.st_mode & ~0o222 or fenced.st_size != expected.st_size
                            or fenced.st_mtime_ns != expected.st_mtime_ns or fenced.st_gid != expected.st_gid
                            or _sha(_linux_acl(fd)) != intent["protected"]):
                        raise NotPinned("cannot verify protected permissions")
                    on_guard(linux_guard=intent)
                    expected = fenced
            elif sys.platform == "darwin":
                import select
                # chmod alone lets a second editor restore owner-write and
                # overwrite the file between the last check and ftruncate.
                with _MacACL(fd) as access:
                    if access.version != file_version(expected):
                        raise NotPinned("the file changed before protecting it")
                    intent = {"before": access.digest(), "present": access.present, "marker": secrets.token_hex(16)}
                    access.deny_writes(intent["marker"])
                    intent["protected"] = access.digest()
                    transient = on_guard(intent)  # durable before altering access
                    access.apply()
                    guard = intent
                with _MacACL(fd) as actual:
                    if actual.digest() != guard["protected"]:
                        raise NotPinned("cannot verify protected permissions")
                fenced = os.fstat(fd)
                if (fenced.st_mode != expected.st_mode or fenced.st_size != expected.st_size
                        or fenced.st_mtime_ns != expected.st_mtime_ns or not os.path.samestat(fenced, expected)
                        or os.access(name, os.W_OK, dir_fd=dfd, effective_ids=True, follow_symlinks=False)):
                    raise NotPinned("cannot protect the file against other writers")
                _mac_check_holders(path, fd, fenced)
                # Watch also for writes through a descriptor authorized earlier.
                changes = select.kqueue()
                changes.control([select.kevent(fd, filter=select.KQ_FILTER_VNODE,
                                               flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                               fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND)], 0, 0)
                expected = fenced   # our own access change updated ctime
            else:
                raise NotPinned("exclusive in-place writes are unavailable")
            if (_file_digest(fd, expected.st_size) != digest
                    or file_version(os.fstat(fd)) != file_version(expected)
                    or file_version(os.stat(name, dir_fd=dfd, follow_symlinks=False)) != file_version(expected)
                    or changes is not None and changes.control(None, 1, 0)
                    or lease and fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK):
                raise NotPinned("the file changed before truncation")
        except (AttributeError, NotImplementedError, OSError) as exc:
            raise NotPinned("cannot obtain exclusive access to the file") from exc
        _truncate_pinned(fd)
        truncated = True
        if changes is not None:
            # APFS reports the shrink as NOTE_ATTRIB. A concurrent write is
            # distinct even if it ended with our mode and the same byte count.
            # Past the truncate we must retain the journal, never auto-replay.
            try:
                interference = changes.control(None, 1, 0) or os.fstat(fd).st_mode != expected.st_mode
            except OSError:
                interference = True
            if interference:
                raise WriteInterference("The file changed during truncation. An external edit may have been lost. "
                                        "Check the file and Piper recovery before retrying.")
    finally:
        if lease:
            try:
                if restriction is not None and not _linux_restore_mode(fd, restriction, truncated=truncated):
                    raise WriteInterference("File permissions changed during the save. "
                                            "Check the file and Piper recovery before retrying.")
            except OSError as exc:
                raise WriteInterference("File permissions could not be restored. "
                                        "Check the file and Piper recovery before retrying.") from exc
            finally:
                try:
                    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)
                except OSError as exc:
                    # The kernel can revoke a lease. An ordinary I/O error here
                    # would let recovery treat a known conflict as a partial write.
                    raise WriteInterference("The file lease was lost during the save. "
                                            "Check the file and Piper recovery before retrying.") from exc
        try:
            if changes is not None:
                changes.close()
        finally:
            if guard is not None:
                try:
                    unchanged = _mac_restore_acl(fd, guard)
                except (OSError, AttributeError) as exc:
                    raise WriteInterference("File permissions could not be restored. "
                                            "Check the file and Piper recovery before retrying.") from exc
                if not unchanged:
                    raise WriteInterference("File permissions changed during the save. "
                                            "Check the file and Piper recovery before retrying.")
            if transient is not None:
                os.unlink(transient)


def safe_write(root: str, rel: str, data: bytes, mode: int = 0o644, exact_mode: bool = False,
               in_place: bool = False, create: bool = False, pin=None, expected: os.stat_result | None = None,
               expected_sha: str | None = None, on_guard=None) -> None:
    """Atomically replace `rel` below `root`: random tmp name, O_EXCL|O_NOFOLLOW, rename in the dir fd.

    A symlink planted at the final name is replaced (rename does not follow it), never written through.
    exact_mode: chmod the new file to `mode` (the umask does not apply) - keeps an edited file's mode.
    in_place: no temporary file and no rename - the existing file (its inode) is truncated and written,
    a new one created under its own name. For a file hidden from Claude: a tmp file next to it would be
    visible to a sandbox that sees the directory, and a rename over the path a sandbox over-mounts can
    drop that over-mount on Linux (d_invalidate detaches mounts of the replaced dentry). Not atomic.
    create: the name must not exist (FileExistsError), it is never replaced.
    expected: exchange and check the displaced version, or guard an in-place truncate.
    expected_sha: digest of the bytes pinned by the in-place journal, including during recovery.
    on_guard: record a temporary ACL or owner-write grant before changing permissions.
    pin (in_place, a file hidden from Claude - N10): pin(dir fd, file fd) checks the very fds the write goes
    through, after they are open and before a byte is written (a new file: pin(dir fd, None) before it is
    created; an existing one is never created then); it raises NotPinned to refuse.
    """
    if not isinstance(rel, str) or os.path.isabs(rel) or "\0" in rel:
        raise UnsafePath("a relative file name is required")
    # Check the whole path with a directory boundary, including the separator.
    # Never use the normalized path for I/O. Walk the original components
    # without following links and reject '..' even if it stays under root.
    base = os.path.join(os.path.abspath(root), "")
    target = os.path.normpath(os.path.join(base, rel))
    if not target.startswith(base):
        raise UnsafePath("file must be inside the destination directory")
    name = os.path.basename(target)
    if not name or name != os.path.basename(rel):
        raise UnsafePath("a relative file name is required")
    parents = _parts(os.path.dirname(rel))
    dfd = _open_dir(root, parents)
    try:
        def verify(fd=None):
            if expected is None:
                return
            try:
                current = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            except FileNotFoundError:
                raise NotPinned("the file was removed before writing") from None
            if (file_version(current) != file_version(expected) or
                    fd is not None and file_version(os.fstat(fd)) != file_version(expected)):
                raise NotPinned("the file changed before writing")

        if in_place:
            if expected is None and not create:
                try:
                    expected = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                except FileNotFoundError:
                    if pin is not None:
                        raise
                    create = True
            if pin is not None and create:
                pin(dfd, None)
            if not create and on_guard is None:
                # Reserved replies have no payload journal. Persist only the
                # permissions if an operation actually needs to change them.
                on_guard = _journal_guard(None, {"root": os.path.realpath(root), "rel": rel,
                                                 "id": [expected.st_dev, expected.st_ino], "guard_only": True})
            try:
                # After the truncate (or exclusive create) start at EOF for each
                # write. A racing writer's bytes must survive for reconciliation.
                fd = os.open(name, os.O_RDWR | os.O_APPEND | _NOFOLLOW | os.O_NONBLOCK |
                             (os.O_CREAT | os.O_EXCL if create else 0), mode, dir_fd=dfd)
            except PermissionError:
                if create:
                    raise
                fd, expected = _open_unwritable(dfd, name, rel, expected, on_guard)
            try:
                if not _stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError(errno.EINVAL, "%s is not a regular file" % rel)
                if pin is not None and not create:
                    pin(dfd, fd)
                _lock_writer(fd)
                verify(fd)
                # A fresh, empty reply reservation only needs an append. Do not
                # change its permissions or risk truncating a late reply.
                if not create and (expected_sha is not None or expected.st_size):
                    digest = expected_sha if expected_sha is not None else _file_digest(fd, expected.st_size)
                    _truncate_checked(dfd, name, os.path.join(root, *parents, name), fd, expected, digest, on_guard)
                if os.fstat(fd).st_size:
                    raise WriteInterference("the file changed before the in-place write; check recovery before retrying")
                if exact_mode and _stat.S_IMODE(os.fstat(fd).st_mode) != mode & 0o7777:
                    os.fchmod(fd, mode & 0o7777)
                _write_all(fd, data)
                os.fsync(fd)
                # Bytes have already been written. Preserve the redo journal
                # for reconciliation on failure, even if the name vanished.
                written = os.fstat(fd)
                try:
                    if (written.st_size != len(data) or _file_digest(fd, len(data)) != _sha(data)
                            or file_version(written) != file_version(os.stat(name, dir_fd=dfd, follow_symlinks=False))):
                        raise WriteInterference("the file changed during the in-place write and may contain mixed content; "
                                                "check the file and recovery before retrying")
                except FileNotFoundError as exc:
                    raise WriteInterference("the file disappeared during the in-place write; "
                                            "check recovery before retrying") from exc
            finally:
                os.close(fd)
            return
        tmp = ".piperd-%s.tmp" % secrets.token_hex(8)
        fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | _NOFOLLOW, mode, dir_fd=dfd)
        try:
            if exact_mode:
                os.fchmod(fd, mode & 0o7777)
            _write_all(fd, data)
            if create:   # link, not rename: fails when the name appeared meanwhile
                os.link(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
                os.unlink(tmp, dir_fd=dfd)
            elif expected is not None:
                _publish_checked(dfd, name, tmp, fd, expected, data)
            else:
                os.replace(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
        except (OSError, NotPinned):
            try:
                if os.path.samestat(os.fstat(fd), os.stat(tmp, dir_fd=dfd, follow_symlinks=False)):
                    os.unlink(tmp, dir_fd=dfd)
            except OSError:
                pass
            raise
        finally:
            os.close(fd)
    finally:
        os.close(dfd)


def write_updated(root: str, rel: str, data: bytes, previous: os.stat_result | None) -> None:
    """Publish a read_for_update edit, preserving permissions and any competing save."""
    if len(data) > _EDIT_LIMIT:
        raise ValueError("%s would exceed %d bytes" % (rel, _EDIT_LIMIT))
    try:
        safe_write(root, rel, data, expected=previous, create=previous is None,
                   mode=previous.st_mode & 0o777 if previous is not None else 0o644, exact_mode=previous is not None)
    except FileExistsError as e:
        raise NotPinned("%s was created during the edit" % rel) from e


def _open_unwritable(dfd: int, name: str, rel: str, expected: os.stat_result, on_guard) -> tuple[int, os.stat_result]:
    """A write fd of an existing regular file of ours that lacks owner-write (0444): a hidden file is
    rewritten in place, so the tmp+rename that never needed the file's own write bit is out. The very
    inode throughout, never through a link: opened read-only (O_NOFOLLOW, O_NONBLOCK - a FIFO does not
    hang it) and checked (regular, ours, no owner-write), u+w set on that fd, opened for writing again
    and refused unless it is the same (st_dev, st_ino). Restore the mode before releasing the lock or
    attempting a write. The returned descriptor stays writable. A chmod changes ctime."""
    ro = os.open(name, os.O_RDONLY | _NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    try:
        st = os.fstat(ro)
        if not _stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & _stat.S_IWUSR:
            raise PermissionError(errno.EACCES, "%s is not writable" % rel)
        if file_version(st) != file_version(expected):
            raise NotPinned("the read-only file changed before writing")
        _lock_writer(ro)  # never reopen a temporarily guarded inode for a competing write
        orig = _stat.S_IMODE(st.st_mode)
        fd = None
        try:
            transient = on_guard(write_mode=orig)
            granted = False
            try:
                if file_version(os.fstat(ro)) != file_version(st):
                    raise NotPinned("the read-only file changed before chmod")
                os.fchmod(ro, orig | _stat.S_IWUSR)
                granted = True
                fd = os.open(name, os.O_RDWR | os.O_APPEND | _NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            finally:
                # Retire an unused intent too, without undoing an external chmod.
                if granted and os.fstat(ro).st_mode == st.st_mode | _stat.S_IWUSR:
                    os.fchmod(ro, orig)
                if transient is not None:
                    os.unlink(transient)
                else:
                    on_guard()   # retire the grant before any destructive step
            current = os.fstat(fd)
            if (not os.path.samestat(current, st) or current.st_mode != st.st_mode
                    or current.st_size != st.st_size or current.st_mtime_ns != st.st_mtime_ns):
                raise NotPinned("the read-only file changed during chmod")
            return fd, current
        except BaseException:
            if fd is not None:
                os.close(fd)
            raise
    finally:
        os.close(ro)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


# ------------------------------------------------------------------ crash-safe write of a hidden file
# A file hidden from Claude is over-mounted in running sandboxes: it is never replaced by a rename (that
# drops the over-mount, verified with Docker Desktop) and gets no temporary file next to it (a sandbox may
# see its directory). It is rewritten in place - and a redo journal under $PIPER_HOME (never mounted)
# makes that crash-safe: the new and the old content first, the commit record last, then the file.
JOURNAL_DIR = os.path.join(PIPER_HOME, "journal")
RECOVERED_DIR = os.path.join(PIPER_HOME, "recovered")


def _durable(path: str, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
    try:
        _write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def _sha(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _journal_ident(root: str, rel: str, create: bool, expected: os.stat_result | None = None) -> list[int]:
    """(st_dev, st_ino) the redo journal pins: the file itself, or for a create its directory. A recovery
    writes only where that identity still holds - not into a stand-in a sandbox put at the same path
    (an empty file, a re-created directory: the move-parent trick)."""
    if not create and expected is not None:
        # Journal the version that was reviewed, even if the name now refers
        # to a stand-in. The open descriptor and coverage pin still have to match.
        return [expected.st_dev, expected.st_ino]
    parts = _parts(rel)
    dfd = _open_dir(root, parts[:-1])
    try:
        st = os.fstat(dfd) if create else os.stat(parts[-1], dir_fd=dfd, follow_symlinks=False)
    finally:
        os.close(dfd)
    return [st.st_dev, st.st_ino]


def _identity_pin(ident: list[int]):
    """The default `pin` of overwrite_in_place: the fd the write goes through (the directory's for a create)
    must still be the one `ident` names."""
    def pin(dfd: int, fd: int | None) -> None:
        st = os.fstat(dfd if fd is None else fd)
        if [st.st_dev, st.st_ino] != ident:
            raise NotPinned("the file or its directory was replaced meanwhile")
    return pin


def _journal_guard(base: str | None, meta: dict):
    """Keep the previous record until the next permissions intent is durable."""
    name = base or os.path.join(JOURNAL_DIR, secrets.token_hex(16))
    def remember(guard: dict | None = None, *, write_mode: int | None = None, linux_guard: dict | None = None) -> str | None:
        if base is None:
            os.makedirs(JOURNAL_DIR, mode=0o700, exist_ok=True)
        updated = {k: v for k, v in meta.items() if k not in ("write_mode", "acl_guard", "linux_guard")}
        if guard is not None:
            updated["acl_guard"] = guard
        if linux_guard is not None:
            updated["linux_guard"] = linux_guard
            updated.setdefault("before_mode", linux_guard["mode"])
        if write_mode is not None:
            updated["write_mode"] = write_mode
        _durable(name + ".guard", json.dumps(updated).encode())
        os.replace(name + ".guard", name + ".json")
        directory = os.open(JOURNAL_DIR, _DIRFLAGS)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return name + ".json" if base is None else None
    return remember


def _recover_permissions(meta: dict) -> bool | None:
    """A crash can leave a guard on an empty or conflicted file. None means busy."""
    guard = meta.get("acl_guard")
    mode = meta.get("write_mode")
    restriction = meta.get("linux_guard")
    if "linux_guard" in meta:
        if (not sys.platform.startswith("linux") or not isinstance(restriction, dict)
                or "write_mode" in meta or "acl_guard" in meta
                or type(restriction.get("mode")) is not int or not 0 <= restriction["mode"] <= 0o777
                or not restriction["mode"] & 0o222 or restriction["mode"] != meta.get("before_mode")
                or type(restriction.get("gid")) is not int or type(restriction.get("ctime")) is not int
                or type(restriction.get("size")) is not int or restriction["size"] < 0
                or not all(isinstance(restriction.get(k), str) and re.fullmatch("[0-9a-f]{64}", restriction[k])
                           for k in ("before", "protected"))):
            return False
    elif "write_mode" in meta:
        # Recovery may only take away the temporary owner-write bit.
        if (not isinstance(mode, int) or not 0 <= mode <= 0o7777 or mode & _stat.S_IWUSR
                or "acl_guard" in meta or mode != meta.get("before_mode", mode)):
            return False
    elif "acl_guard" not in meta:
        return True
    elif (sys.platform != "darwin" or not isinstance(guard, dict)
            or not isinstance(guard.get("present"), bool)
            or not isinstance(guard.get("marker"), str) or not re.fullmatch("[0-9a-f]{32}", guard["marker"])
            or not all(isinstance(guard.get(k), str) and re.fullmatch("[0-9a-f]{64}", guard[k])
                       for k in ("before", "protected"))):
        return False
    try:
        parts = _parts(meta["rel"])
        if not parts:
            return False
        dfd = _open_dir(meta["root"], parts[:-1])
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=dfd)
            try:
                st = os.fstat(fd)
                if not _stat.S_ISREG(st.st_mode) or meta.get("id") != [st.st_dev, st.st_ino]:
                    return False
                _lock_writer(fd)
                if restriction is not None:
                    return _linux_restore_mode(fd, restriction)
                if mode is not None:
                    if st.st_uid != os.getuid() or file_version(os.fstat(fd)) != file_version(st):
                        return False
                    if _stat.S_IMODE(st.st_mode) == mode | _stat.S_IWUSR:
                        os.fchmod(fd, mode)
                    return _stat.S_IMODE(os.fstat(fd).st_mode) == mode
                return _mac_restore_acl(fd, guard)
            finally:
                os.close(fd)
        finally:
            os.close(dfd)
    except NotPinned:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def overwrite_in_place(root: str, rel: str, data: bytes, old: bytes, mode: int = 0o644,
                       exact_mode: bool = False, create: bool = False, pin=None, expected: os.stat_result | None = None) -> None:
    """safe_write(in_place=True) with a redo journal: after a crash journal_recover() finishes the write
    (the file holds the old content or a beginning of the new one) or keeps both versions in
    RECOVERED_DIR (someone changed the file meanwhile). `old`: the content being replaced (b"" for create).
    pin: see safe_write - a refusal drops the journal (nothing was written, nothing to redo). Without one
    the write is still pinned to the identity the journal records (the file, for a create its directory):
    an existing file is never created anew and a parent a sandbox swapped for a stand-in meanwhile is
    refused (N10) - a human-authorized write skips the coverage veto, never this check (review 2026-10-31)."""
    if not create and expected is None:
        expected = safe_stat(root, rel)
        if expected.st_size != len(old) or safe_read(root, rel, len(old) + 1) != old:
            raise NotPinned("the file changed before journaling")
    os.makedirs(JOURNAL_DIR, mode=0o700, exist_ok=True)
    base = os.path.join(JOURNAL_DIR, time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(6))
    _durable(base + ".new", data)
    _durable(base + ".old", old)
    meta = {"root": os.path.realpath(root), "rel": rel, "new": _sha(data), "old": _sha(old), "mode": mode,
            "exact": bool(exact_mode), "at": time.time(), "create": bool(create),
            "id": _journal_ident(root, rel, create, expected)}
    if expected is not None:
        meta["before_mode"] = _stat.S_IMODE(expected.st_mode)
    _durable(base + ".json", json.dumps(meta).encode())   # the commit record: from here on the write counts
    if pin is None:
        pin = _identity_pin(meta["id"])
    on_guard = _journal_guard(base, meta) if expected is not None else None
    try:
        safe_write(root, rel, data, mode=mode, exact_mode=exact_mode, in_place=True, create=create, pin=pin,
                   expected=expected, expected_sha=meta["old"], on_guard=on_guard)
    except (NotPinned, FileNotFoundError, FileExistsError):   # no byte written, nothing to redo
        for ext in (".json", ".new", ".old", ".guard"):
            try:
                os.unlink(base + ext)
            except OSError:
                pass
        raise
    except ValueError:
        # A known conflict is never a crash to resume. The other writer's
        # bytes may coincidentally be a prefix of our intended content.
        os.replace(base + ".json", base + ".conflict")
        raise
    for ext in (".json", ".new", ".old"):
        try:
            os.unlink(base + ext)
        except OSError:
            pass


def journal_recover() -> list[dict]:
    """At piperd's start: finish or set aside the in-place writes a crash interrupted. Audited, names only."""
    out: list[dict] = []
    try:
        names = sorted(os.listdir(JOURNAL_DIR))
    except FileNotFoundError:
        return out
    for n in names:
        if n.endswith(".guard"):   # interrupted before replacing the commit record, no truncate yet
            try:
                os.unlink(os.path.join(JOURNAL_DIR, n))
            except OSError:
                pass
    for n in names:
        stem, record = os.path.splitext(n)
        if record not in (".json", ".conflict"):
            continue
        base = os.path.join(JOURNAL_DIR, stem)
        meta = read_json(base + record, None)
        permissions_ok = isinstance(meta, dict) and _recover_permissions(meta)
        has_guard = isinstance(meta, dict) and any(k in meta for k in ("acl_guard", "write_mode", "linux_guard"))
        if permissions_ok is None:
            # A reader's shared lock can be transient. Keep the intent for
            # the next startup, but never let a delayed recovery write data.
            if record == ".json":
                os.replace(base + record, base + ".conflict")
            ev = {"event": "gui-write-recovered", "path": meta.get("rel"), "outcome": "kept",
                  "journal": stem, "permissions_pending": True}
            audit(ev)
            out.append(ev)
            continue
        if permissions_ok and has_guard and meta.get("guard_only"):
            os.unlink(base + record)
            continue
        try:
            with open(base + ".new", "rb") as f:
                new = f.read()
            with open(base + ".old", "rb") as f:
                old = f.read()
        except OSError:
            new = old = None
        outcome, partial = "kept", False
        if (record == ".json" and permissions_ok and new is not None and _sha(new) == meta.get("new")
                and old is not None and _sha(old) == meta.get("old")):
            root, rel = str(meta.get("root") or ""), str(meta.get("rel") or "")
            try:
                expected = safe_stat(root, rel)
                cur = safe_read(root, rel, max(len(new), len(old or b"")) + 1)
            except OSError:
                cur = None
            try:   # the same file (or, for a create, the same directory) as when the write began
                same = meta.get("id") == _journal_ident(root, rel, bool(meta.get("create")))
            except OSError:
                same = False
            # A crash in an older version can leave a mode guard in place. Its chmod has a
            # recorded ctime, a following APFS truncate changes mtime and
            # ctime together. A subsequent chmod alone changes only ctime.
            guarded = (cur is not None and same and isinstance(meta.get("guard_mode"), int)
                       and _stat.S_IMODE(expected.st_mode) == meta["guard_mode"] & ~0o222
                       and (expected.st_ctime_ns == meta.get("guard_ctime")
                            or cur == b"" and expected.st_ctime_ns == expected.st_mtime_ns))
            mode_changed = (cur is not None and "before_mode" in meta
                            and _stat.S_IMODE(expected.st_mode) != meta["before_mode"])
            if cur == new and same and not guarded:
                outcome = "done"
            # A create pinned only the directory. An empty file (or a prefix)
            # might belong to another writer. Keep both versions for a human.
            elif (cur is not None and same and not meta.get("create") and (guarded or not mode_changed)
                  and (cur == old or new.startswith(cur))):
                try:
                    # A prefix can also be a successful, independent edit after the crash.
                    # Never discard it just because the bytes would allow a replay.
                    if cur != old and cur != new:
                        os.makedirs(RECOVERED_DIR, mode=0o700, exist_ok=True)
                        _durable(os.path.join(RECOVERED_DIR, stem + ".partial"), cur)
                        partial = True
                    original_mode = meta["guard_mode"] if guarded else _stat.S_IMODE(expected.st_mode)
                    mode = int(meta.get("mode", 0o644)) if meta.get("exact") else original_mode
                    safe_write(root, rel, new, mode=mode, exact_mode=bool(meta.get("exact")) or guarded,
                               in_place=True, expected=expected, expected_sha=_sha(cur),
                               on_guard=_journal_guard(base, meta))
                    outcome = "completed"
                except (OSError, ValueError):
                    outcome = "kept"
        if outcome == "kept":   # changed by someone else, gone or unreadable: both versions for the human
            os.makedirs(RECOVERED_DIR, mode=0o700, exist_ok=True)
            # Mark before moving any bytes. Move the record last so that
            # interrupted recovery cannot turn either payload into an orphan.
            try:
                if record == ".json":
                    os.replace(base + record, base + ".conflict")
                for ext in (".new", ".old"):
                    try:
                        os.replace(base + ext, os.path.join(RECOVERED_DIR, stem + ext))
                    except FileNotFoundError:
                        pass  # missing or already moved on the previous attempt
                os.replace(base + ".conflict", os.path.join(RECOVERED_DIR, stem + ".json"))
            except OSError:
                pass  # keep the record and remaining payloads for the next start
        else:
            for ext in (".json", ".new", ".old"):
                try:
                    os.unlink(base + ext)
                except OSError:
                    pass
        ev = {"event": "gui-write-recovered", "path": (meta or {}).get("rel") if isinstance(meta, dict) else None,
              "outcome": outcome, "journal": os.path.basename(base)}
        if partial:
            ev["partial"] = True
        if not permissions_ok and has_guard:
            ev["permissions_unconfirmed"] = True
        audit(ev)
        out.append(ev)
    for n in os.listdir(JOURNAL_DIR):   # no commit record: the write never started - the file is untouched
        if n.endswith((".new", ".old")) and not any(
                os.path.lexists(os.path.join(JOURNAL_DIR, n[:-4] + ext)) for ext in (".json", ".conflict")):
            try:
                os.unlink(os.path.join(JOURNAL_DIR, n))
            except OSError:
                pass
    return out
