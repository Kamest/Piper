"""The environment files of the user's computer, for a session that starts on one of its servers.

Settings › Sandbox › Environment files stay on the computer they are on. When a server has them switched on
(Settings › Servers), the computer that asks for a start reads them (offer) and sends them inside that one
request, over SSH stdin. The server's piperd keeps them in memory only, on the session it starts (receive,
current; sessions.Manager._hand_over), until that start is over. No file, log, audit entry or reply there
holds more than their names.

A sandbox sees only what a Hole settings file maps, so the references of the user's own `environment`
(`"GH_TOKEN": "$AGENT_PAT"`) travel along - never its literal values, which Hole settings keep on disk.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from urllib.parse import urlsplit

import projects

MAX_BYTES = 512 << 10   # serialized; the service accepts 1 MiB of JSON for a start
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,199}")
REF = projects._ENV_REF   # $NAME and ${NAME}, as in the files themselves
STARTS = re.compile(r"/api/(?:sessions|sessions/[^/]+/(?:retry|approve|fix-excludes|allow-uncovered|switch-agent)"
                    r"|sessions/[^/]+/review/dispatch|conversations/[^/]+/(?:resume|fork|continue|import)"
                    r"|inbox/start|feed/chat/start|prod/(?:run|investigate))")
KEEPS_RUNTIME = re.compile(r"/api/(?:sessions|conversations)/([^/]+)/(?:retry|approve|fix-excludes|allow-uncovered|switch-agent"
                           r"|resume|fork|continue)")
_request = threading.local()
_direct: dict[str, set[str]] = {}   # server -> its Direct sessions, as of the last state the GUI read


def _names(template: str) -> set[str]:
    return {a or b for a, b in REF.findall(template)}


def saw_state(server: str, state: dict) -> None:
    _direct[server] = {s["id"] for s in state.get("sessions") or [] if s.get("runtime") == "direct"}


def asks_runtime(server: str, path: str) -> bool:
    """A start that keeps its session's runtime, on a server whose state this Piper has not seen yet (it was
    restarted while the GUI stayed open)."""
    return server not in _direct and KEEPS_RUNTIME.fullmatch(path) is not None


def starts_sandbox(server: str, method: str, path: str, raw: bytes) -> bool:
    """Does this API request start a Hole session at once? A queued start (Quiet window) and one an agent or an
    automation makes on the server run without the user's computer."""
    path = urlsplit(path).path.rstrip("/")
    if method != "POST" or not STARTS.fullmatch(path):
        return False
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return False   # the service refuses it
    if not isinstance(body, dict) or body.get("runtime") == "direct":
        return False
    same = KEEPS_RUNTIME.fullmatch(path)
    if same and same[1] in _direct.get(server, ()) and body.get("runtime") != "hole":
        return False
    return not path.endswith("/review/dispatch") or body.get("target") == "new"


def offer(paths: list, personal: dict, reserved: set) -> dict | None:
    """{values, environment} of these environment files and the user's Hole settings, None without any value.
    `reserved`: names a project's sandbox_env keeps to itself. A file that cannot be read refuses the start."""
    values, report = projects.host_env_files(paths)
    unread = ["%s (%s)" % (f["path"], f["error"]) for f in report["files"] if f["error"]]
    if unread:
        raise ValueError("Environment files could not be read on this computer: %s. Nothing was started. Check Settings › "
                         "Sandbox › Environment files, or switch them off for this server." % ", ".join(unread))
    values = {k: v for k, v in values.items() if k not in reserved}
    if not values:
        return None
    mapped = personal.get("environment") if isinstance(personal, dict) else None
    environment, composed = {}, {}
    for name, template in (mapped if isinstance(mapped, dict) else {}).items():
        if not isinstance(template, str) or not NAME.fullmatch(name):
            continue
        refs = _names(template)
        if not refs or not refs <= values.keys():
            continue
        if REF.fullmatch(template):
            environment[name] = template
        elif "$" not in REF.sub("", template):
            # text around a reference may be a secret too: it travels as a value, not as a setting, under a name
            # no file sets - here or on the server, whose own files win on the same name - and of a fixed length
            own = "HANDED_" + hashlib.sha256(name.encode()).hexdigest()[:16].upper()
            composed[own] = REF.sub(lambda m: values[m[1] or m[2]], template)
            environment[name] = "$" + own
    offered = {"values": {**values, **composed}, "environment": environment}
    if len(json.dumps(offered)) > MAX_BYTES:
        raise ValueError("The environment files are too large to hand to a server (over %d KB). Nothing was started."
                         % (MAX_BYTES >> 10))
    return offered


def _accept(raw) -> dict:
    """The received set, checked again: whoever sent it, this server decides what a start may set."""
    values = raw.get("values") if isinstance(raw, dict) else None
    environment = raw.get("environment") if isinstance(raw, dict) else None
    if not isinstance(values, dict) or not isinstance(environment, dict) or len(json.dumps(raw)) > MAX_BYTES:
        raise ValueError("invalid or oversized environment from the other computer")
    for name, value in (*values.items(), *environment.items()):
        if not NAME.fullmatch(name) or not isinstance(value, str) or "\0" in value:
            raise ValueError("the environment from the other computer has an invalid name or value")
    values = {k: v for k, v in values.items() if not projects.host_env_reserved(k)}
    if not all(REF.fullmatch(template) for template in environment.values()):
        raise ValueError("the environment from the other computer maps something else than a variable")
    return {"values": values, "environment": {k: t for k, t in environment.items() if _names(t) <= values.keys()}}


def receive(raw) -> None:
    """Keep a request's environment for the start it makes - on this thread, until release()."""
    _request.handed = _accept(raw)


def current() -> dict | None:
    return getattr(_request, "handed", None)


def release() -> None:
    _request.handed = None
