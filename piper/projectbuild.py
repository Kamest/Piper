"""Approved Node builds from a disposable copy of the session's worktree."""
from __future__ import annotations

from dataclasses import dataclass
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
from typing import Callable
from urllib.parse import urlsplit

import common
import evidence
import extensions
import gitlab
import gitops

IMAGE = "node:24-bookworm-slim"
MAX_FILE = 32 << 20
MAX_PROJECT = 256 << 20
LOG_TAIL = 16 << 10
ASK_SECONDS = 120
RUN_SECONDS = 720
DEFAULT_MEMORY_GIB = 3
MAX_MEMORY_GIB = 8
LOCKS = {"npm": "package-lock.json", "pnpm": "pnpm-lock.yaml"}
SKIP = {".git", "node_modules", ".next", ".npmrc", ".pnpmfile.cjs", ".pnpmfile.mjs"}
PIN = re.compile(r"(npm|pnpm)@(\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?)(?:\+sha(?:224|256|384|512)\.[0-9a-f]+)?")
REGISTRY = "https://registry.npmjs.org/"
REGISTRY_LINE = re.compile(r"(@[a-z0-9][a-z0-9._-]*:)?registry\s*=\s*(\S+)", re.I)
NPM_OPTIONS = {"install-links", "legacy-peer-deps", "strict-peer-deps"}
PNPM_POLICY_FLAGS = {"blockExoticSubdeps", "minimumReleaseAgeStrict", "minimumReleaseAgeIgnoreMissingTime",
                     "minimumReleaseAgeExcludePrune", "trustPolicyExcludePrune"}
PNPM_POLICY_NUMBERS = {"minimumReleaseAge", "trustPolicyIgnoreAfter"}
PNPM_POLICY_LISTS = {"minimumReleaseAgeExclude", "trustPolicyExclude"}
PNPM_POLICY_KEYS = PNPM_POLICY_FLAGS | PNPM_POLICY_NUMBERS | PNPM_POLICY_LISTS | {"trustPolicy", "referenceTime"}
PACKAGE_SELECTOR = re.compile(r"[A-Za-z0-9@_./*+<>=~^| -]{1,250}")


@dataclass(frozen=True)
class Recipe:
    manager: str
    pin: str
    lock: str
    script: str
    hooks: tuple[tuple[str, str], ...] = ()
    npmrc: bytes = b""
    fetch_policy: bytes = b""

    @property
    def executable(self) -> tuple[str, ...]:
        return ("corepack", self.pin) if self.pin else (self.manager,)


def directory(value) -> PurePosixPath:
    if not isinstance(value, str) or len(value) > 400 or any(not c.isprintable() for c in value) or "\\" in value:
        raise ValueError("directory must be a relative directory within this session's project")
    path = PurePosixPath(value or ".")
    if path.is_absolute() or ".." in path.parts or SKIP.intersection(path.parts):
        raise ValueError("directory must be a relative directory within this session's project")
    return path


def recipe(files: dict) -> Recipe:
    try:
        pkg = json.loads(files.get("package.json", b""))
    except (ValueError, UnicodeError):
        raise ValueError("The selected directory needs a readable package.json") from None
    scripts = pkg.get("scripts") if isinstance(pkg, dict) else None
    script = scripts.get("build") if isinstance(scripts, dict) else None
    if not isinstance(script, str) or not script.strip() or len(script) > 1000 or not script.isprintable():
        raise ValueError("package.json needs a printable build script of at most 1000 characters")
    pin = pkg.get("packageManager", "")
    match = PIN.fullmatch(pin) if isinstance(pin, str) else None
    if pin != "" and not match:
        raise ValueError("packageManager must pin npm or pnpm to a specific version")
    has_locks = [name for name, file in LOCKS.items() if file in files]
    if match:
        manager = match[1]
    elif has_locks == ["npm"] and "yarn.lock" not in files:
        manager = "npm"
    else:
        raise ValueError("Select the directory with the build script and lockfile. pnpm needs a packageManager pin.")
    if manager not in has_locks:
        raise ValueError(f"{manager} requires {LOCKS[manager]} in the selected build directory")
    hooks = []
    for name in ("prebuild", "postbuild"):
        value = scripts.get(name)
        if value is not None and value != "":
            if not isinstance(value, str) or len(value) > 1000 or not value.isprintable():
                raise ValueError(f"package.json needs a printable {name} script of at most 1000 characters")
            hooks.append((name, value))
    config = files.get(".npmrc", b"").decode("utf-8")
    options = registry_lines(config)
    if manager == "npm":
        for line in config.splitlines():
            key, _, value = map(str.strip, line.partition("="))
            if key.lower() in NPM_OPTIONS:
                value = value.partition("#")[0].partition(";")[0].strip().lower()
                if value not in ("true", "false"):
                    raise ValueError(f"Use true or false for {key} in .npmrc")
                options[key.lower()] = value
    npmrc = "".join(f"{key}={value}\n" for key, value in sorted(options.items())).encode()
    policy = pnpm_policy(files.get("pnpm-workspace.yaml", b"")) if manager == "pnpm" else b""
    return Recipe(manager, pin, LOCKS[manager], script, tuple(hooks), npmrc, policy)


def _paths(top: str, project: str):
    pathspec = gitops.literal(project) if project != "." else "."
    listing, truncated = gitops._git_head(top, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                                        "--", pathspec, limit=8 << 20, session=True)
    if truncated:
        raise ValueError("The build checkout has too many files")
    return sorted(set(listing.rstrip("\0").split("\0")) - {""})


def _entry(archive, name: str, data: bytes | None = None, mode=0o600):
    info = tarfile.TarInfo(name)
    info.uid = info.gid = 1000
    info.mode = mode
    if data is None:
        info.type, info.mode = tarfile.DIRTYPE, 0o755
        archive.addfile(info)
    else:
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))


def snapshot(top: str, project: str, cwd: PurePosixPath, hidden, dest) -> tuple[Recipe, bytes, dict]:
    """Capture precisely the inputs used by the approval and build, through no-follow reads."""
    size = 0
    managed = {cwd / name: name for name in ("package.json", ".npmrc", "yarn.lock", "pnpm-workspace.yaml", *LOCKS.values())}
    files: dict[str, bytes] = {}
    prefix = PurePosixPath(project)
    scope = prefix / cwd
    dirs = {PurePosixPath(".")}
    with tarfile.open(fileobj=dest, mode="w") as archive:
        _entry(archive, "project")
        for name in _paths(top, str(scope)):
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or not path.is_relative_to(scope) or hidden(name):
                continue
            rel = path.relative_to(prefix)
            if any(not c.isprintable() for c in str(rel)):
                continue
            config = rel == cwd / ".npmrc"
            if not config and (SKIP.intersection(rel.parts) or any(p == ".env" or p.startswith(".env.") for p in rel.parts)):
                continue
            try:
                st = common.safe_stat(top, name)
            except (FileNotFoundError, common.UnsafePath):
                continue
            size += st.st_size
            limit = (64 << 10) if config else MAX_FILE
            if st.st_size > limit:
                raise ValueError(f"Build input {rel} exceeds its {limit // 1024} KiB size limit")
            if size > MAX_PROJECT:
                raise ValueError(f"The build directory exceeds {MAX_PROJECT >> 20} MiB at {rel}")
            data = common.safe_read(top, name, st.st_size + 1, single_link=True)
            if len(data) != st.st_size:
                raise ValueError("A build input changed while copying the worktree. Retry the build.")
            if rel in managed:
                files[managed[rel]] = data
            if config:
                continue   # raw auth, proxy, and other package-manager settings never enter the archive
            for parent in reversed(rel.parents):
                if parent not in dirs:
                    _entry(archive, str(PurePosixPath("project") / parent))
                    dirs.add(parent)
            _entry(archive, str(PurePosixPath("project") / rel), data, 0o700 if st.st_mode & stat.S_IXUSR else 0o600)
        build = recipe(files)
        registries = registry_lines(files.get(".npmrc", b"").decode("utf-8"))
        if build.npmrc:
            _entry(archive, str(PurePosixPath("project") / cwd / ".npmrc"), build.npmrc)
    dest.seek(0)
    return build, files[build.lock], registries


def registry_lines(npmrc: str) -> dict[str, str]:
    registries = {}
    for raw in npmrc.splitlines():
        key = raw.partition("=")[0].strip().lower()
        match = REGISTRY_LINE.fullmatch(re.split(r"\s[;#]", raw.strip(), maxsplit=1)[0].rstrip())
        if key == "registry" or key.endswith(":registry"):
            if not match:
                raise ValueError("The registry in .npmrc must be a literal HTTPS URL")
            url = match[2]
            parsed = urlsplit(url)
            if (not url.isprintable() or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment or "\\" in url or "${" in url):
                raise ValueError("The registry in .npmrc must be a literal HTTPS URL without credentials")
            registries[key] = parsed.geturl().rstrip("/") + "/"
    return registries


def pnpm_policy(workspace: bytes) -> bytes:
    """Project only typed supply-chain settings into the credential-bearing fetch container."""
    blocks: dict[str, list[str]] = {}
    key = ""
    for raw in workspace.decode("utf-8").splitlines():
        line = raw.partition("#")[0].rstrip()
        if not line.strip():
            continue
        if key in PNPM_POLICY_LISTS and line.lstrip().startswith("- "):
            blocks[key].append(line.strip())
        elif not line[0].isspace():
            field, colon, content = line.partition(":")
            key = field.strip().strip("'\"") if colon else ""
            if key in PNPM_POLICY_KEYS:
                if key in blocks:
                    raise ValueError(f"Duplicate {key} in pnpm-workspace.yaml")
                blocks[key] = [content.strip()]
        elif key in blocks:
            blocks[key].append(line.strip())
    config = {}
    for key, (header, *lines) in blocks.items():
        value = " ".join([header, *lines]).strip()
        if key in PNPM_POLICY_NUMBERS and re.fullmatch(r"[0-9]{1,9}", value):
            config[key] = int(value)
        elif key in PNPM_POLICY_FLAGS and value in ("true", "false"):
            config[key] = value == "true"
        elif key == "trustPolicy" and value.strip("'\"") in ("off", "no-downgrade"):
            config[key] = value.strip("'\"")
        elif key == "referenceTime" and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", value.strip("'\"")):
            config[key] = value.strip("'\"")
        elif key in PNPM_POLICY_LISTS:
            if value.startswith("[") and value.endswith("]"):
                content = value[1:-1].strip().removesuffix(",").rstrip()
                selectors = content.split(",") if content else []
            elif not header and lines and all(line.startswith("- ") for line in lines):
                selectors = [line[2:] for line in lines]
            else:
                raise ValueError(f"Use a list of package patterns for {key} in pnpm-workspace.yaml")
            items = [item.strip().strip("'\"") for item in selectors]
            if any(not PACKAGE_SELECTOR.fullmatch(item) for item in items):
                raise ValueError(f"Use literal package patterns for {key} in pnpm-workspace.yaml")
            config[key] = items
        else:
            raise ValueError(f"Unsupported {key} value in pnpm-workspace.yaml")
    return json.dumps(config).encode() if config else b""


def registry_provider(manager, recipe_: Recipe, registries: dict) -> tuple[tuple[str, ...], Callable[[], str | None] | None]:
    configured = set(registries.values()) - {REGISTRY}
    if not configured:
        return (), None
    for hook in extensions.each("node_build_registry"):
        match = hook(manager, registries)
        if match is not None:
            targets, load_credentials = match
            if not targets or not set(targets) <= configured:
                raise ValueError("A package registry provider returned an unapproved endpoint")
            if recipe_.manager != "pnpm":
                raise ValueError("Authenticated builds currently require a pnpm lockfile")
            return tuple(sorted(set(targets))), load_credentials
    return (), None


def _docker_environment() -> dict:
    return {key: os.environ[key] for key in ("HOME", "PATH", "USER", "LOGNAME") if key in os.environ}


def local_docker(binary: str, config_dir: str) -> tuple:
    check = _docker((binary,), "context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    endpoint = check.stdout.decode().strip()
    if check.returncode or not endpoint.startswith("unix:///") or not endpoint.isprintable():
        raise ValueError("Select a local Docker Engine context for the isolated build")
    # Docker CLI proxy defaults can inject credentials into containers. Use only the selected local socket.
    return binary, "--config", config_dir, "--host", endpoint


def _container(docker, image, volume, name, cwd, argv, *, memory_gib, downloads=False, stdin=False, populate=False):
    return [*docker, "run", "--rm", "--name", name, "--pull=never", "--log-driver=none",
            "--network", "bridge" if downloads else "none", "--read-only",
            "--cap-drop=ALL", *(["--cap-add=CHOWN", "--cap-add=FOWNER", "--cap-add=DAC_OVERRIDE"] if populate else []),
            "--security-opt=no-new-privileges", "--pids-limit=512", f"--memory={memory_gib}g",
            "--user", "0:0" if populate else "1000:1000",
            "--tmpfs", "/tmp:rw,mode=1777,size=256m",
            "--mount", f"type=volume,source={volume},target=/work",
            "--workdir", cwd, *(["--interactive"] if stdin else []),
            "--env", "HOME=/tmp", "--env", "CI=1", "--env", "NEXT_TELEMETRY_DISABLED=1",
            "--env", "PNPM_HOME=/work/cache/pnpm-home", "--env", "XDG_CACHE_HOME=/work/cache/metadata",
            *([] if downloads else ["--env", "npm_config_offline=true", "--env", "pnpm_config_offline=true"]),
            "--env", "COREPACK_HOME=/work/cache/corepack", "--env", "COREPACK_DEFAULT_TO_LATEST=0",
            "--env", "COREPACK_ENABLE_AUTO_PIN=0", "--env", "COREPACK_ENABLE_NETWORK=" + ("1" if downloads else "0"),
            "--entrypoint", argv[0], image, *argv[1:]]


def _docker(docker, *args):
    return subprocess.run([*docker, *args], env=_docker_environment(), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)


def _run(docker, cmd, name, deadline, active, *, source=None) -> tuple[int, str]:
    with subprocess.Popen(cmd, stdin=source if source is not None else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=_docker_environment()) as proc:
        tail = bytearray()

        def drain():
            while block := proc.stdout.read1(8192):
                tail.extend(block)
                del tail[:-LOG_TAIL]

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        stop = None
        try:
            while proc.poll() is None:
                if not active():
                    stop = (130, "The session ended and the build was stopped")
                elif time.monotonic() >= deadline:
                    stop = (124, "The build exceeded its time limit")
                if stop:
                    break
                time.sleep(0.15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
                try:
                    _docker(docker, "rm", "--force", name)
                except (OSError, subprocess.TimeoutExpired):
                    common.audit({"event": "project-build-cleanup-failed", "container": name})
            reader.join()
        return stop or (proc.returncode, bytes(tail).decode("utf-8", "replace"))


# Only the fixed download process consumes credentials. Its /tmp is not shared with the build.
FETCH_AUTH = 'umask 077; cat > /tmp/registry; export NPM_CONFIG_USERCONFIG=/tmp/registry; exec "$@"'
PNPM_SHIM = 'mkdir -p /tmp/bin; corepack enable --install-directory /tmp/bin pnpm; export PATH=/tmp/bin:$PATH; exec "$@"'


def execute(docker, image, source, cwd: PurePosixPath, build: Recipe, lock: bytes, provider, active, *,
            memory_gib=DEFAULT_MEMORY_GIB) -> dict:
    deadline = time.monotonic() + RUN_SECONDS
    where = (PurePosixPath("/work/project") / cwd).as_posix()
    name = "piper-build-" + secrets.token_hex(8)

    def run(argv: tuple, *, downloads=False, at=where, source=None, populate=False, limit=DEFAULT_MEMORY_GIB):
        cmd = _container(docker, image, name, name, at, argv, memory_gib=limit, downloads=downloads,
                         stdin=source is not None, populate=populate)
        return _run(docker, cmd, name, deadline, active, source=source)

    def populate(archive):
        archive.seek(0)
        rc, output = run(("/bin/tar", "-xf", "-"), at="/work", source=archive, populate=True)
        return _failure("setup", rc, output) if rc else None

    if _docker(docker, "volume", "create", "--label", "piper.project-build=1", name).returncode:
        return {"ok": False, "stage": "setup", "error": "Docker could not create the disposable build volume"}
    try:
        # The online pnpm stage sees a lockfile and synthetic manifest without workspace hooks or build scripts.
        with tempfile.TemporaryFile() as provision:
            with tarfile.open(fileobj=provision, mode="w") as archive:
                _entry(archive, "cache")
                if build.manager == "pnpm":
                    _entry(archive, "fetch")
                    _entry(archive, "fetch/" + build.lock, lock)
                    _entry(archive, "fetch/package.json", json.dumps({"packageManager": build.pin}).encode())
                    if build.npmrc:
                        _entry(archive, "fetch/.npmrc", build.npmrc)
                    if build.fetch_policy:
                        _entry(archive, "fetch/pnpm-workspace.yaml", build.fetch_policy)
            failure = populate(provision)
            if failure:
                return failure
        if build.manager == "npm":
            failure = populate(source)
            if failure:
                return failure
            rc, output = run((*build.executable, "ci", "--ignore-scripts", "--no-audit", "--no-fund"), downloads=True)
        else:
            argv = (*build.executable, "fetch", "--ignore-scripts", "--ignore-pnpmfile")
            if provider is not None:
                try:
                    credential = provider()
                except OSError:
                    return {"ok": False, "stage": "registry", "error": "The package registry credential could not be read"}
                except ValueError:
                    return {"ok": False, "stage": "registry",
                            "error": "The registry provider changed or its token is invalid. Check Settings and request a new build."}
                if not credential:
                    return {"ok": False, "stage": "registry", "error": "Set the package registry token in its Piper provider"}
                # The bounded configuration goes into Docker over a pipe, never in argv, env, or a host file.
                secret = credential.encode("utf-8")
                if len(secret) > 4000:
                    raise ValueError("The package registry credential configuration is too large")
                read_fd, write_fd = os.pipe()
                with os.fdopen(read_fd, "rb") as auth_input, os.fdopen(write_fd, "wb") as writer:
                    writer.write(secret)
                    writer.close()
                    rc, output = run(("/bin/sh", "-ec", FETCH_AUTH, "fetch", *argv),
                                     at="/work/fetch", downloads=True, source=auth_input)
            else:
                rc, output = run(argv, at="/work/fetch", downloads=True)
            if rc:
                return _failure("dependencies", rc, output, private=provider is not None)
            failure = populate(source)
            if failure:
                return failure
            rc, output = run((*build.executable, "install", "--offline", "--frozen-lockfile", "--ignore-scripts",
                              "--ignore-pnpmfile"))
        if rc:
            return _failure("dependencies", rc, output)
        if not active():
            return _failure("build", 130, "The session ended")
        build_argv = (*build.executable, "run", "build")
        # A workspace's build script can call pnpm itself. The base image need not enable shims globally.
        if build.manager == "pnpm":
            build_argv = ("/bin/sh", "-ec", PNPM_SHIM, "build", *build_argv)
        rc, output = run(build_argv, limit=memory_gib)
        return (_failure("build", rc, output) if rc else
                {"ok": True, "stage": "build", "exit_code": 0, "output": gitlab.scrub_strict(output)})
    finally:
        try:
            cleaned = not _docker(docker, "volume", "rm", name).returncode
        except (OSError, subprocess.TimeoutExpired):
            cleaned = False
        if not cleaned:
            common.audit({"event": "project-build-cleanup-failed", "volume": name})


def _failure(stage: str, rc: int, output: str, *, private=False) -> dict:
    if rc == 124:
        return {"ok": False, "stage": stage, "exit_code": rc, "error": "The build exceeded its time limit"}
    if rc == 130:
        return {"ok": False, "stage": stage, "exit_code": rc, "error": "The build was interrupted"}
    if stage == "dependencies" and re.search(r"\b(?:E|ERR_PNPM_FETCH_)(?:401|403)\b|\b(?:401 Unauthorized|403 Forbidden)\b", output, re.I):
        return {"ok": False, "stage": "registry", "exit_code": rc,
                "error": "The package registry refused access. Verify that its configured token can read the requested package."}
    if private:
        for marker, message in (
            ("ERR_PNPM_MINIMUM_RELEASE_AGE_VIOLATION", "pnpm rejected a locked package under the minimum release age policy."),
            ("ERR_PNPM_TRUST_DOWNGRADE", "pnpm rejected a locked package under the trust policy."),
        ):
            if marker in output:
                return {"ok": False, "stage": stage, "exit_code": rc, "error": message}
    return {"ok": False, "stage": stage, "exit_code": rc,
            "output": "Private dependency fetch failed" if private else gitlab.scrub_strict(output)}


def tool(manager, session, args: dict, active, *, view=None, hidden=None) -> dict:
    if session.kind != "project" or not session.path or not active():
        raise ValueError("Only a running project session can request a build")
    cwd = directory(args.get("directory", "."))
    memory_gib = args.get("memory_gib", DEFAULT_MEMORY_GIB)
    if type(memory_gib) is not int or not DEFAULT_MEMORY_GIB <= memory_gib <= MAX_MEMORY_GIB:
        raise ValueError(f"memory_gib must be an integer from {DEFAULT_MEMORY_GIB} to {MAX_MEMORY_GIB}")
    reason = args.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 300 or not reason.isprintable():
        raise ValueError("Give a short reason for the build")
    view = session if view is None else view
    top = manager._turn_top(view)
    project = os.path.relpath(os.path.realpath(view.path), top)
    if project == ".." or project.startswith("../"):
        raise ValueError("The session project is outside its verified worktree")
    binary = shutil.which("docker")
    if not binary:
        return {"ok": False, "stage": "setup", "error": "The Docker CLI is required for an isolated project build."}
    with tempfile.TemporaryDirectory(prefix="piper-build-docker-") as config_dir, tempfile.TemporaryFile() as source:
        try:
            docker = local_docker(binary, config_dir)
            check = _docker(docker, "image", "ls", "--quiet", "--no-trunc", "--filter", f"reference={IMAGE}")
            if check.returncode:
                return {"ok": False, "stage": "setup",
                        "error": "Docker Engine is unavailable. Check the selected local Docker context and retry."}
            image = check.stdout.decode("ascii", errors="replace").strip()
            if not image:
                return {"ok": False, "stage": "setup",
                        "error": f"Docker image {IMAGE} is missing from the selected local context. Install it first."}
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
                return {"ok": False, "stage": "setup", "error": f"Could not identify Docker image {IMAGE}."}
        except (OSError, subprocess.TimeoutExpired):
            return {"ok": False, "stage": "setup", "error": "Docker did not respond. Check its local engine and retry."}
        build, lock, registries = snapshot(top, project, cwd, hidden or manager.hidden_for(view), source)
        authenticated, provider = registry_provider(manager, build, registries)
        path = str(Path(view.path) / cwd)
        command = shlex.join((*build.executable, "run", "build"))
        scripts = dict(build.hooks)
        scripts["build"] = build.script
        steps = [(label, scripts[label]) for label in ("prebuild", "build", "postbuild") if label in scripts]
        if build.manager == "pnpm":
            steps = [(label + " if enabled" if label != "build" else label, script) for label, script in steps]
        memory_label = f"{memory_gib} GiB"
        summary = (f"{command} in {path}\n" + "\n".join(f"{label}: {script}" for label, script in steps) +
                   f"\nReason: {reason}\n"
                   f"Install locked dependencies in {IMAGE} with network access. "
                   f"Build in a fresh container with a {memory_label} memory limit, its own loopback and no external network.")
        rows = [{"text": script, "chips": [label.upper()]} for label, script in steps]
        rows.append({"text": memory_label, "chips": ["BUILD MEMORY LIMIT"]})
        for target in sorted(set(registries.values()) - {REGISTRY}):
            use_token = target in authenticated
            label = "USES PROVIDER TOKEN" if use_token else "NO PROVIDER TOKEN"
            rows.append({"text": target, "chips": [label]})
            summary += f"\n{label}: {target}"
        answer: dict = {}
        payload = {"_force_approval": True, "cwd": path, "command": command, "reason": reason,
                   "private_registry": provider is not None, "evidence": evidence.box("Build scope", rows=rows)}
        if not manager.ask("project_build", session, summary, payload,
                           timeout=ASK_SECONDS, result=answer):
            raise ValueError("Build approval expired or the session ended" if answer.get("answered") is False
                             else "The user declined the build")
        if not active():
            raise ValueError("The session ended before the build started")
        try:
            result = execute(docker, image, source, cwd, build, lock, provider, active, memory_gib=memory_gib)
        except (OSError, subprocess.TimeoutExpired):
            return {"ok": False, "stage": "setup", "error": "Docker did not respond. Check its local engine and retry."}
        common.audit({"event": "project-build", "session": session.id, "stage": result["stage"], "ok": result["ok"]})
        return result
