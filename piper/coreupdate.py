"""Is a newer Piper release available, and can this checkout take it by itself? (the update prompt)

piperd checks in the background - shortly after start and every CHECK_EVERY seconds, never in a test process -
and /api/state only reads the cached answer, so a poll never waits for git or the network.

The prompt is offered only where `piper update` (`git pull --ff-only`) works: the checkout is on a branch with an
upstream, nothing is committed ahead of it and no tracked file is modified. A checkout detached at a tag or commit
has its version chosen by whoever placed it there (an extension's wrapper pins a release), so it is never offered
an update and is not checked over the network at all. The newest release is the highest `vX.Y.Z` tag of the
upstream remote, read with `git ls-remote` (git's own protocol, not the rate-limited GitHub REST API), compared
with the version of the files on disk; while piperd still runs older code than its checkout (codebuild's
`code_outdated`) the restart notice comes first and no update is offered.

A checkout its installer lets follow releases (`git config piper.follow releases`, e.g. an extension's wrapper that
cloned it at a release tag) is the exception to "detached = pinned": while it sits clean on a `vX.Y.Z` tag it is
offered the newest release of `origin`, and an update moves it to that tag (shallow fetch, checkout). The new tree
must load every extension this piperd runs and pass the restart check, else it goes back to the previous tag.
Such a checkout also installs a release by itself when piperd is quiet (Settings › Interface › Install Piper
updates automatically): no session starting or working, none active in the last AUTO_QUIET seconds, no quiet
window - piperd answers the waiting callers, then re-executes itself; the PTYs and sessions keep running.
Removing the setting `piper.follow` (an installer freezing a version) makes it pinned again.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time

import codebuild
import common
import extensions

CHECKOUT = os.path.dirname(codebuild.ROOT)
CHECK_EVERY = int(os.environ.get("PIPER_UPDATE_CHECK_EVERY", "21600"))   # 6 h; 0 = off
FIRST_CHECK = 60.0
AUTO_POLL = 60.0          # how often a pending automatic install looks whether piperd is quiet
AUTO_QUIET = 15 * 60      # no session activity for this long before an automatic install
FOLLOW_KEY = "piper.follow"
_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
_lock = threading.Lock()
_cached: dict = {}
_undeliverable: set[str] = set()   # versions a successful pull did not bring (the branch lacks the release tag)


def _git(root: str, *args: str, timeout: float = 20) -> tuple[int, str]:
    """git without the caller's GIT_* overrides, never prompting for credentials."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    if "sshCommand" not in _ssh_config(env):   # an ssh remote never asks for a passphrase, password or host key
        env["GIT_SSH_COMMAND"] = "ssh -oBatchMode=yes"
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=timeout, env=env,
                           stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _ssh_config(env: dict) -> str:
    """"sshCommand" when git config sets core.sshCommand (it is kept as configured)."""
    try:
        r = subprocess.run(["git", "config", "--get", "core.sshCommand"], capture_output=True, text=True, timeout=5,
                           env=env, stdin=subprocess.DEVNULL)
        return "sshCommand" if r.returncode == 0 and r.stdout.strip() else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _version(text: str) -> tuple[int, int, int] | None:
    m = _TAG.fullmatch(text) or re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:\+.*)?", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def local(root: str = CHECKOUT) -> dict:
    """Can `git pull --ff-only` update this checkout? {"updatable", "reason", "remote"}; reason is one of
    "", "not-git", "embedded" (inside another repository), "pinned" (detached HEAD), "no-upstream", "ahead", "modified"."""
    rc, top = _git(root, "rev-parse", "--show-toplevel", timeout=5)
    if rc or not top:
        return {"updatable": False, "reason": "not-git", "remote": ""}
    if os.path.realpath(top) != os.path.realpath(root):
        # Piper's files inside another repository (a project that bundles it): its tags and branch are not Piper's
        return {"updatable": False, "reason": "embedded", "remote": ""}
    rc, branch = _git(root, "symbolic-ref", "-q", "--short", "HEAD", timeout=5)
    if rc or not branch:
        return _release_local(root)
    rc, remote = _git(root, "config", "--get", "branch.%s.remote" % branch, timeout=5)
    rc2, _ = _git(root, "rev-parse", "--verify", "-q", "@{upstream}", timeout=5)
    if rc or rc2 or not remote or remote == ".":
        return {"updatable": False, "reason": "no-upstream", "remote": ""}
    rc, ahead = _git(root, "rev-list", "--count", "@{upstream}..HEAD", timeout=10)
    if rc or ahead != "0":
        return {"updatable": False, "reason": "ahead", "remote": remote}
    rc, status = _git(root, "status", "--porcelain", "--untracked-files=no", timeout=10)
    if rc or status:
        return {"updatable": False, "reason": "modified", "remote": remote}
    return {"updatable": True, "reason": "", "remote": remote}


def _release_local(root: str) -> dict:
    """A detached checkout: pinned, unless its installer lets it follow releases and it sits clean on one."""
    pinned = {"updatable": False, "reason": "pinned", "remote": ""}
    rc, follow = _git(root, "config", "--get", FOLLOW_KEY, timeout=5)
    if rc or follow != "releases":
        return pinned
    rc, tags = _git(root, "tag", "--points-at", "HEAD", timeout=5)
    if rc or not any(_TAG.fullmatch(x) for x in tags.split()):
        return pinned   # a commit between releases was chosen by hand
    rc, url = _git(root, "config", "--get", "remote.origin.url", timeout=5)
    if rc or not url:
        return {"updatable": False, "reason": "no-upstream", "remote": ""}
    rc, status = _git(root, "status", "--porcelain", "--untracked-files=no", timeout=10)
    if rc or status:
        return {"updatable": False, "reason": "modified", "remote": "origin"}
    return {"updatable": True, "reason": "", "remote": "origin", "mode": "release"}


def remote_latest(root: str, remote: str) -> str:
    """The highest vX.Y.Z tag of `remote` ("" when there is none or it cannot be reached)."""
    rc, out = _git(root, "ls-remote", "--tags", "--refs", remote, "refs/tags/v*")
    if rc:
        return ""
    best = None
    for line in out.splitlines():
        name = line.rpartition("refs/tags/")[2]
        v = _version(name) if _TAG.fullmatch(name) else None
        if v and (best is None or v > best):
            best = v
    return "%d.%d.%d" % best if best else ""


def check(root: str = CHECKOUT, package: str | None = None) -> dict:
    """One check; the network only for an updatable checkout. Caches and returns the answer."""
    loc = local(root)
    current = codebuild.release_version(package or os.path.join(root, "piper")) or ""
    latest = remote_latest(root, loc["remote"]) if loc["updatable"] else ""
    answer = {"updatable": loc["updatable"], "reason": loc["reason"], "current": current, "latest": latest,
              "mode": loc.get("mode", ""), "checked": time.time()}
    with _lock:
        _cached.clear()
        _cached.update(answer)
    return answer


def state(code_outdated: bool, can_update: bool) -> dict:
    """/api/state's `core_update`: `available` is the version to offer, "" when none may be offered."""
    with _lock:
        c = dict(_cached)
    current, latest = _version(c.get("current", "")), _version(c.get("latest", ""))
    offer = bool(c.get("updatable") and current and latest and latest > current and not code_outdated
                 and c.get("latest") not in _undeliverable)
    return {"available": c["latest"] if offer else "", "current": c.get("current", ""),
            "updatable": bool(c.get("updatable")), "reason": c.get("reason", ""), "can_update": bool(can_update),
            "mode": c.get("mode", ""), "auto": bool(offer and c.get("mode") == "release" and _auto_enabled())}


def _auto_enabled() -> bool:
    try:
        return bool(_hooks and _hooks["enabled"]())
    except Exception:  # noqa: BLE001 - piperd not fully up yet: no automatic install
        return False


def update(root: str = CHECKOUT) -> tuple[bool, str]:
    """`git pull --ff-only` under the same rule as the offer: (ok, message)."""
    loc = local(root)
    if not loc["updatable"]:
        return False, {"pinned": "This Piper is pinned to a release by whoever installed it; update it there.",
                       "no-upstream": "This Piper's branch has no upstream to update from.",
                       "ahead": "This Piper has commits that are not pushed; update it yourself.",
                       "modified": "This Piper has modified files; update it yourself.",
                       "embedded": "This Piper is part of another repository; update it there.",
                       }.get(loc["reason"], "This Piper is not a git checkout; update it the way it was installed.")
    with _lock:
        latest = _cached.get("latest", "")
    if loc.get("mode") == "release":
        return _release_update(root, latest)
    rc, _ = _git(root, "pull", "--ff-only", "-q", timeout=180)
    if rc:
        return False, "git pull --ff-only failed; nothing was changed. Run piper update in a terminal to see why."
    now = _version(codebuild.release_version(os.path.join(root, "piper")) or "")
    if _version(latest) and (not now or now < _version(latest)):
        # the release tag is not on this checkout's branch: never offer it again in this piperd
        with _lock:
            _undeliverable.add(latest)
        return False, "This Piper's branch does not have Piper %s yet; switch to main to get releases." % latest
    with _lock:
        _cached["updatable"] = False   # until the restarted piperd checks again
    return True, ""


def incompatible(root: str, tag: str) -> str:
    """Why the core at `tag` cannot run this piperd's extensions ("" when it can): its extensions.APIS must hold
    the `api` of every loaded extension's manifest."""
    rc, text = _git(root, "show", "%s:piper/extensions.py" % tag, timeout=20)
    m = re.search(r"^APIS = \(([^)]*)\)", text, re.M) if not rc else None
    apis = {int(x) for x in re.findall(r"\d+", m.group(1))} if m else set()
    # piperd: what it loaded; `piper update` (no extension loaded): what a piperd would load
    for d in extensions.DIRS if extensions._DONE else extensions._selected():
        manifest = common.read_json(os.path.join(d, "piper-extension.json"), {})
        api = manifest.get("api") if isinstance(manifest, dict) else None
        if api not in apis:
            return "Piper %s cannot load the extension %s (API %s); Piper stays on its current version." % (
                tag[1:], (manifest or {}).get("name") or os.path.basename(d), api)
    return ""


def _smoke(root: str) -> str:
    """The new tree passes the restart check and piperd imports it (`--print-url` loads every module, no server)."""
    error = codebuild.restart_error(os.path.join(root, "piper"))
    if error:
        return error
    try:
        r = subprocess.run([sys.executable, os.path.join(root, "piper", "piperd.py"), "--print-url"],
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return "Piper update is not ready: the new version did not start."
    return "" if r.returncode == 0 else "Piper update is not ready: the new version did not start."


def _release_update(root: str, latest: str) -> tuple[bool, str]:
    """Move a release-following checkout to the newest release tag; back to the previous one on any failure."""
    current = _version(codebuild.release_version(os.path.join(root, "piper")) or "")
    version = latest if _version(latest) else remote_latest(root, "origin")
    if not _version(version):
        return False, "The newest Piper release could not be looked up; nothing was changed."
    if current and _version(version) <= current:
        return True, ""
    tag = "v" + version
    _, before = _git(root, "rev-parse", "HEAD", timeout=5)
    rc, _ = _git(root, "rev-parse", "-q", "--verify", "refs/tags/%s^{commit}" % tag, timeout=5)
    if rc:
        rc, _ = _git(root, "fetch", "--quiet", "--depth", "1", "origin", "refs/tags/%s:refs/tags/%s" % (tag, tag),
                     timeout=180)
        if rc:
            return False, "Piper %s could not be downloaded; nothing was changed." % version
    why = incompatible(root, tag)
    if not why:
        rc, _ = _git(root, "-c", "advice.detachedHead=false", "checkout", "--quiet", tag, timeout=60)
        why = "Piper %s could not be checked out; nothing was changed." % version if rc else _smoke(root)
        if why and not rc:
            _git(root, "-c", "advice.detachedHead=false", "checkout", "--quiet", before, timeout=60)
            why += " Piper went back to its current version."
    if why:
        with _lock:
            _undeliverable.add(version)   # not offered (nor installed by itself) again by this piperd
        return False, why
    with _lock:
        _cached["updatable"] = False   # until the restarted piperd checks again
    return True, ""


# piperd's part of the automatic install: {"enabled": () -> bool, "busy": () -> str, "restart": () -> None}
_hooks: dict | None = None


def auto_step(code_outdated: bool) -> str:
    """One look at a pending automatic install: "" nothing to do, "waiting: <why>", "installed <v>" or the failure."""
    if not _auto_enabled():
        return ""
    st = state(code_outdated, True)
    if not st["available"] or st["mode"] != "release":
        return ""
    why = _hooks["busy"]()
    if why:
        return "waiting: " + why
    version = st["available"]
    ok, message = update(CHECKOUT)
    common.audit({"event": "piper-update", "who": "automatic", "ok": ok, "version": version})
    if not ok:
        print("piperd: automatic update to %s failed: %s" % (version, message), flush=True)
        return message
    print("piperd: Piper %s installed by itself; restarting (sessions keep running)" % version, flush=True)
    _hooks["restart"]()
    return "installed " + version


def _loop() -> None:
    time.sleep(FIRST_CHECK)
    last = 0.0
    while True:
        try:
            if time.time() - last >= CHECK_EVERY:
                last = time.time()
                check()
            auto_step(codebuild.on_disk() != codebuild.LOADED)
        except Exception as e:  # noqa: BLE001 - a failed check never stops piperd
            print("piperd: update check failed: %s" % type(e).__name__, flush=True)
        time.sleep(min(AUTO_POLL, CHECK_EVERY))


def start_thread(testing: bool, hooks: dict | None = None) -> None:
    global _hooks
    _hooks = hooks
    if CHECK_EVERY > 0 and not testing:
        threading.Thread(target=_loop, daemon=True, name="piper-update-check").start()


if __name__ == "__main__":   # scripts/piper.sh update on a release-following checkout: `coreupdate.py update <root>`
    if sys.argv[1:2] != ["update"] or len(sys.argv) != 3:
        sys.exit("usage: coreupdate.py update <checkout>")
    check(sys.argv[2])
    _ok, _message = update(sys.argv[2])
    if not _ok:
        sys.exit("piper: " + _message)
