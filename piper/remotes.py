"""SSH environment transport. SSH owns host verification; no public server ports or copied tokens.

Every mutation is sent once. A lost response has an unknown outcome and is never replayed.
"""
from __future__ import annotations

import base64
import hashlib
import gzip
import io
import json
import os
import re
import shlex
import socket
import subprocess
import tarfile
import threading
import time
import zlib
from urllib.parse import urlsplit

import common
import extensions
from httpcompat import HELPER_NAMES
from ptyclient import PtyClient

LOCK = threading.RLock()
_PEER_BOOTSTRAP: tuple[str, str] | None = None
FILE = os.path.join(common.PIPER_HOME, "environments.json")
ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}$")
HOST = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.@:-]{0,253}$")


class Unavailable(RuntimeError):
    pass


class Rejected(ValueError):
    """Authenticated peer refused a mutation before executing it; safe to show explicit retry."""


def entries() -> list[dict]:
    with LOCK:
        return common.read_json(FILE, {}).get("environments", [])


def get(eid: str) -> dict:
    for entry in entries():
        if entry["id"] == eid:
            return entry
    raise ValueError("unknown environment")


def save(body: dict) -> dict:
    eid, host = body.get("id", ""), body.get("host", "")
    if not isinstance(eid, str) or not ID.fullmatch(eid) or eid == "local":
        raise ValueError("environment id: 1–40 letters, digits, _ or -; local is reserved")
    if not isinstance(host, str) or not HOST.fullmatch(host):
        raise ValueError("use an SSH config alias or user@host, without shell options")
    path = body.get("project_path", "")
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 2048 or any(ord(c) < 32 for c in path):
        raise ValueError("project root must be an absolute server path")
    mode = body.get("mode", "service")
    if mode not in ("service", "ssh"):
        raise ValueError("mode must be service or ssh")
    label = body.get("label", eid)
    if not isinstance(label, str) or not label.strip() or len(label) > 100 or any(ord(c) < 32 for c in label):
        raise ValueError("invalid environment label")
    env_files = body.get("env_files", False)   # hand this computer's environment files to its starts (hostenv.py)
    if not isinstance(env_files, bool) or env_files and mode != "service":
        raise ValueError("environment files can only be switched on for a server with the Piper service")
    entry = dict(id=eid, host=host, label=common.no_bidi(label), project_path=path, mode=mode)
    if env_files:
        entry["env_files"] = True
    with LOCK:
        doc = common.read_json(FILE, {})
        if body.get("existing") is True and not any(row["id"] == eid for row in doc.get("environments", [])):
            raise ValueError("This server connection was removed. Reopen Servers before saving; add a new connection explicitly.")
        identities = doc.get("identities", {})
        for previous in doc.get("environments", []):
            identities.setdefault(previous["id"], {k: previous[k] for k in ("host", "project_path", "mode")})
        identity = {k: entry[k] for k in ("host", "project_path", "mode")}
        if eid in identities and identities[eid] != identity:
            raise ValueError("This id belongs to a different host, project root or mode. Use a new id; existing tabs and providers must keep their original target.")
        identities[eid] = identity
        if eid in doc.get("peer_identities", {}):
            entry["identity"] = doc["peer_identities"][eid]
        rows = [x for x in doc.get("environments", []) if x["id"] != eid] + [entry]
        common.write_json(FILE, dict(doc, environments=rows, identities=identities))
        os.chmod(FILE, 0o600)
    return entry


def remove(eid: str) -> None:
    with LOCK:
        get(eid)
        doc = common.read_json(FILE, {})
        identities = doc.get("identities", {})
        for row in doc.get("environments", []):
            identities.setdefault(row["id"], {k: row[k] for k in ("host", "project_path", "mode")})
        common.write_json(FILE, dict(doc, environments=[x for x in entries() if x["id"] != eid], identities=identities))


def ssh(entry: dict, command: list[str], *, terminal=False) -> list[str]:
    # No accept-new/StrictHostKeyChecking=no. A new or changed host must be verified by
    # the user using their regular SSH client. BatchMode never opens a hidden password prompt.
    if command[:2] == ['python3', '-c']:
        # SSH's login PATH often omits user-local Python (notably on macOS). Keep the
        # source as one positional argument, never interpolate it into shell code.
        selector = '''best=; version=0
for directory in "$HOME/.local/bin/" '' /opt/homebrew/bin/ /usr/local/bin/; do
for name in python3 python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python3.7 python3.6 python3.5 python3.4 python3.3 python3.2 python3.1 python3.0; do
    python=$directory$name
    command -v "$python" >/dev/null 2>&1 || continue
    if [ -z "$best" ]; then best=$python; fi
    found=$("$python" -c 'import sys; print(sys.version_info[0]*1000000+sys.version_info[1]*1000+sys.version_info[2])' 2>/dev/null) || continue
    case "$found" in ''|*[!0-9]*) continue;; esac
    if [ "$found" -ge 3000000 ] && [ "$found" -gt "$version" ]; then best=$python; version=$found; fi
done
done
if [ -z "$best" ]; then printf '%s\\n' 'piper-peer: no python3' >&2; exit 127; fi
exec "$best" "$@"'''
        command = ['sh', '-c', selector, 'piper-peer', *command[1:]]
    return ["ssh", "-tt" if terminal else "-T", "-oBatchMode=yes", "-oConnectTimeout=8",
            "-oServerAliveInterval=15", "-oServerAliveCountMax=2", "--", entry["host"], shlex.join(command)]


def peer_source() -> str:
    with open(os.path.join(common.PIPER_DIR, "remotepeer.py"), encoding="utf-8") as f:
        return f.read()


def peer_bootstrap() -> str:
    """Keep the escaped SSH command bounded without consuming the peer's stdin or argv."""
    global _PEER_BOOTSTRAP
    source = peer_source()   # edits, replacements and read failures are visible on the next request
    with LOCK:
        if _PEER_BOOTSTRAP is not None and _PEER_BOOTSTRAP[0] == source:
            return _PEER_BOOTSTRAP[1]
        packed = base64.b64encode(zlib.compress(source.encode('utf-8'), 9)).decode('ascii')
        bootstrap = "import base64,zlib;exec(compile(zlib.decompress(base64.b64decode(" + repr(packed) + \
                    ")), '<piper-peer>', 'exec'), {'__name__':'__main__'})"
        _PEER_BOOTSTRAP = (source, bootstrap)   # one bounded entry, no payload or credentials
        return bootstrap


def _hand_over(argv: list[str], payload: dict, host_env: dict, timeout: float) -> subprocess.CompletedProcess:
    """One SSH connection in two steps: the peer verifies its identity and its service on this very connection
    and says so, only then this computer's environment for the start (hostenv.py) goes to it. Until that moment
    nothing can have started, so every failure is a refusal."""
    failed = "SSH unavailable or the server could not be checked. Check the host key, SSH alias and login. Nothing was started."
    deadline = time.monotonic() + timeout   # one for both steps
    verified = False
    try:
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            stuck = threading.Timer(timeout, p.kill)   # ends a blocked write, a half line and a full stderr alike
            stuck.daemon = True
            stuck.start()
            try:
                p.stdin.write(json.dumps(dict(payload, host_env=True)).encode() + b"\n")
                p.stdin.flush()
                reply = json.loads(p.stdout.readline())
            except (OSError, ValueError) as e:
                p.kill()
                raise Rejected(failed) from e
            finally:
                stuck.cancel()
            if not isinstance(reply, dict) or reply.get("ready") is not True:
                p.stdin.close()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                error = str(isinstance(reply, dict) and reply.get("error") or failed)
                raise Rejected(error if "Nothing was started" in error else error + " Nothing was started.")
            verified = True
            try:
                out, err = p.communicate(json.dumps(host_env).encode() + b"\n", max(1.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                p.kill()
                raise
    except OSError as e:   # no ssh, or its pipe closed under the first step
        if verified:
            raise
        raise Rejected(failed) from e
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def request(entry: dict, payload: dict, timeout=35, host_env: dict | None = None) -> dict:
    if host_env is not None and entry.get("env_files") is not True:
        raise Rejected("Environment files were just switched off for this server. Nothing was started.")
    # Establish identity by a read before the first write; the peer verifies it BEFORE dispatch.
    if not entry.get("identity") and payload.get("op") != "probe" and not (payload.get("op") == "http" and payload.get("method") == "GET"):
        reply = request(entry, {"op": "probe"}, timeout)
        entry = dict(entry, identity=reply["_peer_identity"])
    payload = dict(payload, project_path=entry["project_path"], mode=entry["mode"], expected_identity=entry.get("identity"))
    try:
        argv = ssh(entry, ["python3", "-c", peer_bootstrap()])
        if host_env is not None:
            p = _hand_over(argv, payload, host_env, timeout)
        else:
            p = subprocess.run(argv, input=json.dumps(payload).encode(), stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unavailable("SSH unavailable; the server session may still be running. The request was not retried.") from e
    if p.returncode:
        # stderr can contain remote banners/config and commands; never return or log raw credentials.
        stderr = p.stderr.decode('utf-8', errors='replace') if isinstance(p.stderr, bytes) else (p.stderr or '')
        if any(marker in stderr for marker in ('is not recognized as an internal or external command',
                                               'is not recognized as the name of a cmdlet', 'CommandNotFoundException')):
            raise Rejected('The SSH login opens a Windows shell. Piper servers on Windows run in WSL2: '
                           'install a WSL2 distribution with systemd enabled and make SSH log in to it '
                           '(Windows OpenSSH DefaultShell set to wsl.exe, or an SSH server inside WSL), then test again.')
        if 'piper-peer: no python3' in stderr:
            raise Rejected('The server has no Python 3. Install python3 (any 3.x; Piper then installs its own 3.12), then run Fix.')
        raise Unavailable("SSH request failed. Check the host key, SSH alias, login and Python 3 on the server. No request was retried.")
    try:
        result = json.loads(p.stdout)
        if not isinstance(result, dict):
            raise ValueError()
        if "error" in result:
            if result.get('not_executed') is True and entry.get('identity') and result.get('_peer_identity') == entry['identity']:
                raise Rejected(str(result['error']))
            raise Unavailable(str(result["error"]))
        identity = result.get("_peer_identity", "")
        if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity):
            raise ValueError()
        if entry.get("identity") and identity != entry["identity"]:
            raise Unavailable("SSH target identity changed. Verify the server and use a new environment ID.")
        with LOCK:
            doc = common.read_json(FILE, {})
            pins = doc.get("peer_identities", {})
            if entry["id"] in pins and pins[entry["id"]] != identity:
                raise Unavailable("SSH target identity changed. Verify the server and use a new environment ID.")
            if pins.get(entry["id"]) != identity and any(row["id"] == entry["id"] for row in doc.get("environments", [])):
                pins[entry["id"]] = identity
                rows = [dict(row, identity=identity) if row["id"] == entry["id"] else row for row in doc["environments"]]
                common.write_json(FILE, dict(doc, environments=rows, peer_identities=pins))
                os.chmod(FILE, 0o600)
        return result
    except Rejected:
        raise
    except ValueError as e:
        raise Unavailable("Invalid server response; operation outcome is unknown. Refresh before repeating a write.") from e


def probe(eid: str) -> dict:
    return request(get(eid), {"op": "probe"})


def bundle() -> tuple[bytes, str]:
    """Ship only application files; never personal state, repo config, tokens or .git."""
    stream = io.BytesIO()
    http_helpers = {'piper/httpcompat/' + name for name in HELPER_NAMES}
    with gzip.GzipFile(fileobj=stream, mode="wb", mtime=0) as compressed, tarfile.open(fileobj=compressed, mode="w") as tf:
        for root in ("piper", "scripts"):
            for directory, dirs, files in os.walk(os.path.join(common.SK, root)):
                dirs[:] = [d for d in dirs if not d.startswith('.') and d not in ("design", "__pycache__", "node_modules", "src", "mobile-venv")]
                for name in sorted(files):
                    path = os.path.join(directory, name)
                    relative = os.path.relpath(path, common.SK)
                    if name.startswith('.') or os.path.islink(path):
                        continue
                    if root == "scripts" and not name.endswith((".sh", ".py")):
                        continue
                    if root == "piper" and not (name.endswith('.py') or relative in http_helpers or relative in ('piper/advisor/CLAUDE.md', 'piper/mobile-requirements.txt') or relative.startswith('piper/web/') and (name.endswith(('.js','.map','.mjs','.css','.html','.svg','.png','.woff2','.webmanifest')) or name in ('LICENSE','VERSIONS','SHA256SUMS'))):
                        continue
                    tf.add(path, arcname=relative, recursive=False)
        tf.add(os.path.join(common.SK, "piper", "web", "themes.json"), arcname="piper/web/themes.json")   # piperd.THEMES
    raw = stream.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


def install(eid: str) -> dict:
    entry = get(eid)
    if entry["mode"] != "service":
        raise ValueError("switch to service mode before installing")
    raw, sha = bundle()
    return request(entry, {"op": "install", "archive": base64.b64encode(raw).decode(), "sha": sha}, timeout=120)


SETUP_OPS = {'setup_status', 'install_python', 'install_hole', 'install_agent', 'enable_linger', 'setup_git_key', 'sync_extensions', 'run_requirement', 'clone_project',
             'git_access', 'configuration_manifest', 'configuration_apply', 'secrets_status', 'secrets_write',
             'mobile_status', 'setup_mobile', 'mobile_pair'}


def setup_request(eid: str, op: str, body: dict | None = None) -> dict:
    """One authenticated SSH request, with a budget including the bounded remote tool execution."""
    if op not in SETUP_OPS:
        raise ValueError('unknown setup operation')
    entry = get(eid)
    if entry['mode'] != 'service':
        raise ValueError('server setup needs service mode')
    timeout = 900 if op == 'install_agent' else 480 if op in ('install_python', 'install_hole', 'setup_mobile') else 360 if op in ('clone_project', 'run_requirement') else 180
    return request(entry, dict(body or {}, op=op), timeout=timeout)


def extension_bundle() -> tuple[bytes, str, list[str]]:
    """Snapshot only currently loaded, explicitly trusted sources. Scan every text before archiving.

    Environment files, credentials, symlinks, VCS and runtime files never enter this archive.
    A scan refusal names no values; nothing is sent when any candidate fails the scan.
    """
    import extfind
    import gitlab
    import remotepeer
    extensions.load()
    chosen = [e for e in extfind.selected(extfind.trusted_found()) if e['path'] in extensions.DIRS]
    if set(extensions.DIRS) - {e['path'] for e in chosen}:
        raise ValueError('Loaded extensions must be explicitly trusted before server sync.')
    files, names, total = {}, [], 0
    allowed = {'.py', '.sh', '.json', '.toml', '.yaml', '.yml', '.md', '.txt', '.xml', '.tmpl', '.j2'}
    for e in sorted(chosen, key=lambda row: (row['name'], row['path'])):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', e['name']):
            raise ValueError('Extension has an invalid server name.')
        prefix = e['name'] + '-' + hashlib.sha256(e['path'].encode()).hexdigest()[:8]
        names.append(e['name'])
        env_file = extfind.manifest(e['path'])['env_file']
        for directory, dirs, candidates in os.walk(e['path'], followlinks=False):
            dirs[:] = sorted(d for d in dirs if not remotepeer._unsafe_source_name(d)
                             and d not in ('__pycache__', 'node_modules', 'tests', 'e2e', 'development')
                             and not os.path.islink(os.path.join(directory, d)))
            for name in sorted(candidates):
                path = os.path.join(directory, name)
                if remotepeer._unsafe_source_name(name) or os.path.islink(path) or os.path.realpath(path) == env_file:
                    continue
                if os.path.splitext(name)[1] not in allowed:
                    continue
                if os.path.getsize(path) > 4 << 20:
                    raise ValueError('Extension source exceeds the setup size limit.')
                with open(path, 'rb') as source:
                    raw = source.read((4 << 20) + 1)
                try:
                    text = raw.decode('utf-8')
                except UnicodeError:
                    raise ValueError('Extension source must be scannable UTF-8 text.') from None
                if common.secret_findings(text):
                    raise ValueError('Extension source secret scan refused the snapshot; inspect sources locally.')
                total += len(raw)
                if total > remotepeer.SETUP_MAX or len(files) >= 10000:
                    raise ValueError('Extension sources exceed the setup size limit.')
                files[prefix + '/' + os.path.relpath(path, e['path'])] = (raw, os.stat(path).st_mode & 0o111)
        if prefix + '/extension.py' not in files or prefix + '/piper-extension.json' not in files:
            raise ValueError('Extension source snapshot is incomplete.')
    stream = io.BytesIO()
    with gzip.GzipFile(fileobj=stream, mode='wb', mtime=0) as compressed, tarfile.open(fileobj=compressed, mode='w') as archive:
        for name, (raw, executable) in sorted(files.items()):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(raw), 0o700 if executable else 0o600
            archive.addfile(info, io.BytesIO(raw))
    raw = stream.getvalue()
    return raw, hashlib.sha256(raw).hexdigest(), names


def transfer(eid: str, body: dict, host_env: dict | None = None) -> dict:
    """"Move to server" (transfer.py): the peer unpacks {handoff.md, transfer.json} (archive + sha, as install)
    and starts the continuing session through the service -> {session}. Sent once: a lost answer is unknown."""
    entry = get(eid)
    if entry["mode"] != "service":
        raise ValueError("moving work needs a server in service mode")
    if not entry.get("identity"):   # never a write to an unverified peer: a read pins its identity first
        probe(eid)
        entry = get(eid)
    return request(entry, dict(body, op="transfer"), timeout=90, host_env=host_env)


def delegation(entry: dict, body: dict, host_env: dict | None = None) -> dict:
    if entry["mode"] != "service" or not entry.get("identity"):
        raise Rejected("delegation requires a verified Piper server service")
    # Keep the original entry and verified SSH identity pinned throughout this call.
    return request(entry, {"op": "delegation", "delegation": body},
                   timeout=95 if body["action"] == "start" else 35, host_env=host_env)


def proxy(eid: str, method: str, path: str, raw: bytes = b"", ctype="application/json", host_env: dict | None = None) -> dict:
    if method not in ("GET", "POST") or not path.startswith("/api/") or urlsplit(path).netloc:
        raise ValueError("only Piper API requests can be forwarded")
    if path.startswith("/api/environments"):
        raise ValueError("nested environment forwarding is disabled")
    timeout = common.gui_proxy_timeout(method, path)
    payload = {"op": "http", "method": method, "path": path, "timeout": timeout,
               "body": base64.b64encode(raw).decode(), "ctype": ctype}
    return request(get(eid), payload, timeout=timeout + 7, host_env=host_env)


def terminal(eid: str, sid: str, callback) -> PtyClient:
    """Bridge the existing ptyhost protocol over SSH, with no publicly exposed PTY socket."""
    entry = get(eid)
    if not entry.get("identity"):
        probe(eid)
        entry = get(eid)
    identity_arg = "--identity=" + entry["identity"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", sid):
        raise ValueError("invalid session id")
    if entry["mode"] == "ssh":
        # The local PTY holds only an SSH attachment. tmux and the agent live on the server.
        import ptyclient
        pc = ptyclient.connect(common.PTY_SOCK)
        attachid = "remote-" + hashlib.sha256((eid + ":" + sid).encode()).hexdigest()[:24]
        rows = pc.call("list").get("sessions", [])
        if not any(x["id"] == attachid and x["alive"] for x in rows):
            result = pc.call("spawn", id=attachid, argv=ssh(entry, ["python3", "-c", peer_bootstrap(), identity_arg, "attach", sid], terminal=True),
                             env={k:v for k,v in os.environ.items() if not k.startswith(("PIPER_", *extensions.collect("daemon_env")))}, cwd=common.REAL_HOME, cols=120, rows=34, locked=False)
            if not result.get("ok"):
                pc.close()
                raise Unavailable("could not attach SSH terminal")
        pc.remote_id = attachid
        pc.on_event = callback
        return pc
    # socketpair keeps PtyClient's timeout/framing and streaming implementation unchanged.
    left, right = socket.socketpair()
    command = ["python3", "-c", peer_bootstrap(), identity_arg, "--project-root=" + entry["project_path"], "terminal"]
    p = subprocess.Popen(ssh(entry, command), stdin=right, stdout=right, stderr=subprocess.DEVNULL)
    right.close()
    class RemoteClient(PtyClient):
        def close(self):
            super().close()
            p.terminate()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=3)
    return RemoteClient(None, on_event=callback, sock=left)
