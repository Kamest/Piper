"""A project session delegates one task to a verified Piper server over SSH."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import gzip
import hashlib
import io
import json
import os
import re
import secrets
import stat
import tarfile
import threading
import time
import unicodedata
from urllib.parse import urlsplit

import common
import evidence
import features
import gitops
import guard
import projects
import remotes
from ptyclient import PtyHostError

TOOL = "delegate_session"
ROUTE = "/api/delegation"
MAX_BYTES = 8 << 20
MAX_JSON = 14 << 20
MAX_FILES = 128
ID = re.compile(r"[a-f0-9]{32}")
OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
SHA = re.compile(r"[a-f0-9]{64}")
ENDED = {"exited", "canceled"}


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _id(value) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("a 32-character delegation or message id is required")
    return value


def _path(value) -> str:
    if not isinstance(value, str) or not value or len(value.encode()) > 512 or "\\" in value:
        raise ValueError("invalid delegation path")
    parts = value.split("/")
    if (any(unicodedata.category(c).startswith("C") for c in value) or any(p in ("", ".", "..") for p in parts) or
            guard.is_git_path(value)):
        raise ValueError("invalid delegation path")
    return value


def _text(value, label, limit, *, required=False):
    if (not isinstance(value, str) or len(value) > limit or required and not value.strip() or
            any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in value)):
        raise ValueError(f"invalid delegation {label}")
    return value.strip()


def _mkdirs(root: str, rel: str) -> None:
    """Make directories in a project or a drop folder without following a planted link."""
    fd = common._open_dir(root, [])
    try:
        for part in _path(rel).split("/"):
            try:
                os.mkdir(part, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = common._open_dir_at(fd, part)
            os.close(fd)
            fd = child
    finally:
        os.close(fd)


def _write(root: str, name: str, raw: bytes, mode=0o600, *, create=False) -> None:
    if "/" in name:
        _mkdirs(root, name.rsplit("/", 1)[0])
    common.safe_write(root, name, raw, mode=mode, exact_mode=True, create=create)


def _delete(root: str, name: str) -> None:
    common.safe_stat(root, name)
    common.safe_unlink(root, name)
    parts = name.split("/")[:-1]
    while parts:
        leaf = parts.pop()
        parent = common._open_dir(root, parts)
        try:
            try:
                os.rmdir(leaf, dir_fd=parent)
            except OSError:
                break  # contains another file, or is no longer an empty directory
        finally:
            os.close(parent)


def _read_file(root, name, permitted, budget):
    permitted(name)
    before = common.safe_stat(root, name)
    if before.st_size > budget or before.st_nlink != 1:
        raise ValueError("a delegation file exceeds the transfer limit or has multiple hard links")
    data = common.safe_read(root, name, budget + 1, single_link=True)
    after = common.safe_stat(root, name)
    def signature(st):
        return st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns
    if len(data) != before.st_size or signature(before) != signature(after):
        raise ValueError("a delegation file changed while being captured")
    if data.startswith(b"version https://git-lfs.github.com/spec/v1\n") and b"\noid sha256:" in data[:512]:
        raise ValueError("a selected file is a Git LFS pointer; materialize its contents first")
    return data, (0o755 if before.st_mode & stat.S_IXUSR else 0o644)


def _archive(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as tf:
        for name, (raw, mode) in sorted(files.items()):
            item = tarfile.TarInfo(name)
            item.size, item.mode = len(raw), mode
            tf.addfile(item, io.BytesIO(raw))
    return stream.getvalue()


def _members(raw):
    result, folded = {}, {}
    remaining = MAX_BYTES
    try:
        limit = MAX_BYTES + (1 << 20)
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as compressed:
            contents = compressed.read(limit + 1)
        if len(contents) > limit:
            raise ValueError("delegation archive expands beyond the transfer limit")
        with tarfile.open(fileobj=io.BytesIO(contents), mode="r:") as tf:
            for item in tf:
                name = _path(item.name)
                if (item.type != tarfile.REGTYPE or item.mode not in (0o644, 0o755) or name in result or
                        item.size < 0 or item.size > remaining or len(result) >= MAX_FILES):
                    raise ValueError("invalid delegation archive member or size limit exceeded")
                parts = name.split("/")
                for count in range(1, len(parts) + 1):
                    prefix = "/".join(parts[:count])
                    key = unicodedata.normalize("NFC", prefix).casefold()
                    if folded.setdefault(key, prefix) != prefix:
                        raise ValueError("delegation archive contains ambiguous names")
                with tf.extractfile(item) as source:
                    data = source.read()
                if len(data) != item.size:
                    raise ValueError("incomplete delegation archive")
                remaining -= len(data)
                result[name] = (data, item.mode)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise ValueError("invalid delegation archive") from exc
    for name in result:
        parts = name.split("/")
        if any("/".join(parts[:count]) in result for count in range(1, len(parts))):
            raise ValueError("delegation archive uses a file as a directory")
    return result


def _decode(value, checksum):
    if not isinstance(value, str) or len(value) > MAX_JSON or not isinstance(checksum, str) or not SHA.fullmatch(checksum):
        raise ValueError("invalid delegation archive or checksum")
    raw = base64.b64decode(value, validate=True)
    if len(raw) > MAX_BYTES + (1 << 20) or _digest(raw) != checksum:
        raise ValueError("delegation archive checksum or size mismatch")
    return raw


def _project_files(root, paths, permitted, *, budget=MAX_BYTES, slots=MAX_FILES):
    """Capture explicit regular files or directories under the project's read rules."""
    files = {}
    todo = list(paths)
    visited = set()
    while todo:
        name = _path(todo.pop())
        if name in visited:
            continue
        permitted(name)
        visited.add(name)
        if len(visited) > 4 * MAX_FILES:
            raise ValueError("too many delegation paths")
        if common.safe_is_dir(root, name):
            children = common.safe_listdir(root, name)
            if len(children) + len(todo) > 4 * MAX_FILES:
                raise ValueError("too many delegation paths")
            todo.extend(f"{name}/{child}" for child in children)
            continue
        if len(files) >= slots:
            raise ValueError("too many delegation files")
        files[name] = _read_file(root, name, permitted, budget)
        budget -= len(files[name][0])
    return files


def _repository(origin):
    """Compare fetch identities without sending credentials or requiring identical SSH/HTTPS URLs."""
    if not origin:
        raise ValueError("delegation requires a trusted origin in both checkouts")
    parsed = urlsplit(origin)
    if parsed.scheme in ("https", "http", "ssh", "git") and parsed.hostname:
        default = {"https": 443, "http": 80, "ssh": 22, "git": 9418}[parsed.scheme]
        port = f":{parsed.port}" if parsed.port not in (None, default) else ""
        name = parsed.hostname.lower() + port + "/" + parsed.path.strip("/")
    elif match := re.fullmatch(r"(?:[^@/:]+@)?([^/:]+):([^/].+)", origin):
        name = match[1].lower() + "/" + match[2].strip("/")
    else:
        name = origin.rstrip("/")
    return _digest(name.removesuffix(".git").encode())


def _git_delta(top, base, permitted):
    """A bounded binary-safe patch represented as changed files and explicit deletions."""
    diff, cut = gitops._git_head(top, "diff", "--raw", "--no-abbrev", "-z", "--no-renames", "--no-ext-diff",
                                "--no-textconv", "--ignore-submodules=none", base, "--", limit=256 << 10,
                                session=True)
    fields = diff.split("\0")
    if cut or fields[-1] or len(fields) > 2 * MAX_FILES + 1:
        raise ValueError("too many worktree changes to delegate")
    files, deleted = {}, []
    remaining = MAX_BYTES
    for metadata, name in zip(fields[0:-1:2], fields[1:-1:2]):
        parsed = re.fullmatch(r":(\d{6}) (\d{6}) [0-9a-f]+ [0-9a-f]+ ([ADMT])", metadata)
        if not parsed or {parsed[1], parsed[2]} - {"000000", "100644", "100755"} or "\ufffd" in name:
            raise ValueError("delegation supports regular files and deletions; resolve unmerged paths or special Git entries first")
        permitted(name)
        if parsed[3] == "D":
            deleted.append(name)
            continue
        files[name] = _read_file(top, name, permitted, remaining)
        remaining -= len(files[name][0])
    return files, deleted


class Delegations:
    def _delegation_init(self):
        self._delegation_lock = threading.Lock()
        self._delegation_inflight = set()

    @staticmethod
    def _delegation_dir(side, key, *, create=False):
        root = os.path.join(common.PIPER_HOME, "delegations", side, key)
        if create:
            os.makedirs(root, mode=0o700, exist_ok=True)
        return root

    @staticmethod
    def _delegation_save(root, name, data):
        common.safe_write(root, name, json.dumps(data, ensure_ascii=False).encode(), mode=0o600)

    @staticmethod
    def _delegation_load(root, name):
        try:
            return json.loads(common.safe_read(root, name, 1 << 20))
        except FileNotFoundError:
            return None

    def _delegation_rule(self, root, hidden, session=None):
        roots, identities = self._gui_protected()
        nested_worktrees = "/" + projects.WORKTREES.replace(os.sep, "/").casefold() + "/"
        if session is not None:
            scoped = self._protected(session) + [path for path, mode in self.forbidden(session) if mode == "any"]
            for path in scoped:
                roots.append(os.path.realpath(path))
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                identities.add((st.st_dev, st.st_ino))

        def permitted(name):
            _path(name)
            if (nested_worktrees in "/" + name.casefold() + "/" or hidden(name) or
                    self._refused(os.path.join(root, name), (roots, identities))):
                raise ValueError("delegation includes a hidden or protected path")
        return permitted

    def delegation_tool(self, parent, args):
        if parent.kind != "project":
            raise ValueError("delegation is only available to project sessions")
        action = args.get("action")
        if action == "servers":
            return [{k: env[k] for k in ("id", "label")} for env in remotes.entries() if env["mode"] == "service"]
        if action == "start":
            return self._delegate_start(parent, args)
        if action not in ("status", "followup", "stop", "result"):
            raise ValueError("unknown delegation action")
        run = self._request_run(parent)
        root = self._delegation_dir("outgoing", parent.id)
        if action == "status" and not args.get("id"):
            if not os.path.isdir(root):
                return []
            rows = [self._delegation_load(root, name) for name in sorted(os.listdir(root))
                    if name.endswith(".json") and ID.fullmatch(name[:-5])]
            return [{k: v for k, v in row.items() if k != "peer"} for row in rows]
        tid = _id(args.get("id"))
        record = self._delegation_load(root, tid + ".json")
        if not record:
            raise ValueError("this delegation does not belong to this session")
        entry = remotes.get(record["environment"])
        if entry.get("identity") != record["peer"] or entry["mode"] != "service":
            raise ValueError("the approved server identity is no longer available")
        request = {"action": action, "id": tid}
        if action == "followup":
            request.update(message_id=_id(args.get("message_id")),
                           text=_text(args.get("text"), "follow-up", 20000, required=True))
        if not self._run_current(parent, run):
            raise ValueError("the requesting session ended before the delegation request")
        try:
            reply = remotes.delegation(entry, request)
            self._check_delegation_reply(record, request, reply)
        except remotes.Unavailable:
            return {"id": tid, "status": "unavailable", "outcome": "unknown",
                    "note": "Check status or the existing message id before repeating a mutation."}
        if action == "result" and "archive" in reply:
            raw = _decode(reply.pop("archive"), reply["sha256"])
            files = _members(raw)
            rel = f'{parent.names["drop"]}/delegation-{tid}-{reply["sha256"][:16]}'
            with self._execution_guard(parent, run):
                _mkdirs(parent.box, rel)
            for name, (data, _mode) in files.items():
                path = f"{rel}/{name}"
                try:
                    with self._execution_guard(parent, run):
                        _write(parent.box, path, data, create=True)
                except FileExistsError:
                    if common.safe_read(parent.box, path, len(data) + 1, single_link=True) != data:
                        raise ValueError("a local result already exists with different content") from None
            reply.update(directory=f"{self.box_in(parent)}/{rel}", files=sorted(files))
        return {"id": tid, **reply}

    @staticmethod
    def _check_delegation_reply(record, request, reply):
        # Older peers omit the id but include its unique worktree in results.
        # Never adopt contradictory fields or replay a write on a bad receipt.
        expected = {k: record[k] for k in ("id", "environment", "agent", "runtime", "base", "worktree")}
        expected["project"] = record["project"] + "@" + record["worktree"]
        if (not isinstance(reply, dict) or any(k in reply and reply[k] != v for k, v in expected.items()) or
                "delivery" in reply and (request["action"] != "followup" or reply.get("message_id") != request["message_id"])):
            raise remotes.Unavailable("delegation receipt does not match the request")
        if "archive" in reply and (request["action"] != "result" or record.get("output") == "" or
                                   not ("id" in reply or "worktree" in reply)):
            raise remotes.Unavailable("unexpected or unidentified delegation output")

    def _delegate_start(self, parent, args):
        run = self._request_run(parent)
        self._refuse_moved(parent)
        if args.get("user_requested") is not True:
            raise ValueError("remote delegation needs an explicit user request")
        task = _text(args.get("task"), "task", 17000, required=True)
        title = _text(args.get("title", ""), "title", 200)
        runtime = self._child_runtime(parent, {"runtime": args.get("runtime") or "hole"})
        agent = args.get("agent") or parent.agent
        if agent not in ("claude", "codex"):
            raise ValueError("choose claude or codex")
        server = args.get("environment")
        if not server:
            choices = self.delegation_tool(parent, {"action": "servers"})
            if len(choices) != 1:
                raise ValueError("choose one of the configured service servers (action=servers)")
            server = choices[0]["id"]
        entry = remotes.get(server)
        if entry["mode"] != "service":
            raise ValueError("remote delegation requires the Piper server service")
        if not entry.get("identity"):
            remotes.probe(server)
            entry = remotes.get(server)
        source = self.git_view(f"{parent.id}~{args['worktree']}") if args.get("worktree") else parent
        top = self._turn_top(source)
        gitops.refuse_exec_config(top)
        if os.path.realpath(source.path) != top:
            raise ValueError("delegation requires a project registered at the Git checkout root")
        project = _text(args.get("project", parent.project.partition("@")[0]), "project", 240, required=True)
        branch = gitops.check_branch(top, _text(args.get("branch") or gitops.current_branch(top), "branch", 250, required=True))
        head = gitops._git(top, "rev-parse", "--verify", "HEAD^{commit}", session=True).strip()
        base = args.get("base")
        if not base:
            remote_ref = f"refs/remotes/origin/{branch}"
            base = (gitops._git(top, "merge-base", head, remote_ref, session=True).strip()
                    if gitops.ref_exists(top, remote_ref) else head)
        if not isinstance(base, str) or not OID.fullmatch(base):
            raise ValueError("base must be a full Git commit id")
        gitops._git(top, "merge-base", "--is-ancestor", base, head, session=True)
        base_tree = gitops._git(top, "rev-parse", "--verify", base + "^{tree}", session=True).strip()
        output = _path(args["output"]) if args.get("output") else ""
        selected = args.get("files", [])
        new = args.get("new_files", [])
        if any(not isinstance(paths, list) or len(paths) > MAX_FILES for paths in (selected, new)):
            raise ValueError("files and new_files must be bounded lists of project-relative paths")
        hidden = self.hidden_for(source)
        rule = self.project_hidden(self.gui_project(source.project))
        permitted = self._delegation_rule(top, lambda path: hidden(path) or rule(path), parent)
        files, deletes = _git_delta(top, base, permitted)
        new_files = _project_files(top, new, permitted,
                                   budget=MAX_BYTES - sum(len(data) for data, _mode in files.values()),
                                   slots=MAX_FILES - len(files) - len(deletes))
        if new_files:
            tracked = gitops._git(top, "ls-files", "-z", "--", *(f":(literal){name}" for name in new_files), session=True)
            if tracked or set(new_files) & set(deletes):
                raise ValueError("new_files must contain only untracked additions")
            files.update(new_files)
        if gitops._git(top, "rev-parse", "--verify", "HEAD^{commit}", session=True).strip() != head:
            raise ValueError("the source HEAD changed while capturing the delegation")
        attachments = _project_files(top, selected, permitted, budget=MAX_BYTES - sum(len(data) for data, _mode in files.values()),
                                     slots=MAX_FILES - len(files) - len(deletes))
        raw = _archive({**{f"changes/{k}": v for k, v in files.items()}, **{f"inputs/{k}": v for k, v in attachments.items()}})
        tid = secrets.token_hex(16)
        worktree = "delegation-" + tid
        request = dict(action="start", id=tid, project=project, branch=branch, base=base, tree=base_tree, head=head,
                       repository=_repository(self._trusted_origin(source.path)), runtime=runtime, agent=agent,
                       title=title, task=task, deletes=deletes, output=output, sha256=_digest(raw))
        offered = self.host_env_offer(entry) if runtime == "hole" else None   # as approved, like the files
        variables = len(offered["values"]) if offered else 0
        summary = (f"Delegate on {entry['label']} ({entry['host']})\nProject: {project}\nBranch: {branch}\n"
                   f"Worktree: {worktree}\nBase commit: {base}\nSource HEAD: {head}\n"
                   f"Agent: {agent} ({runtime})\nOutput: {output or 'summary only'}\n\n"
                   "Task:\n" + task + "\n\nWorktree changes:\n" +
                   ("\n".join(["Write " + p for p in sorted(files)] + ["Delete " + p for p in sorted(deletes)]) or "(none)") +
                   "\n\nAttachments:\n" + ("\n".join(sorted(attachments)) or "(none)") +
                   (f"\n\nEnvironment files of this computer: {variables} variables" if variables else ""))
        card = {"project": project, "environment": server, "_force_approval": True,
                "_approval_reason": {"label": "Approve this remote delegation once", "rule": None},
                "evidence": evidence.box("What Piper sends", rows=[
                    {"text": f"{project} · {branch} · {agent} ({runtime})"},
                    {"text": f"{len(files)} writes · {len(deletes)} deletions · {len(attachments)} attachments"},
                    *([{"text": f"{variables} variables from this computer's environment files"}] if variables else []),
                ])}
        if not self.ask(TOOL, parent, summary, card, timeout=780):
            raise ValueError("the user declined the remote delegation")
        self._refuse_moved(parent)
        if not self._run_current(parent, run):
            raise ValueError("the requesting session ended before the delegation could start")
        current = remotes.get(server)
        if current.get("identity") != entry.get("identity") or current["mode"] != "service":
            raise ValueError("the approved server identity changed")
        root = self._delegation_dir("outgoing", parent.id, create=True)
        record = dict(id=tid, environment=server, peer=entry["identity"], project=project,
                      agent=agent, runtime=runtime, worktree=worktree, base=base, output=output, status="requested")
        packet = dict(request, archive=base64.b64encode(raw).decode())
        with self._execution_guard(parent, run):
            self._delegation_save(root, tid + ".json", record)
        try:
            if not self._run_current(parent, run):
                raise ValueError("the requesting session ended before dispatch")
            reply = remotes.delegation(current, packet, offered)
            self._check_delegation_reply(record, request, reply)
        except remotes.Rejected as e:
            reply = {"status": "refused", "error": str(e)}
        except remotes.Unavailable:
            reply = {"status": "unavailable", "outcome": "unknown", "note": "Use status with this id before opening another delegation."}
        public = {k: v for k, v in record.items() if k != "peer"}
        return {**public, **reply}

    def delegation_request(self, args):
        """The SSH peer calls this on its own controller, never from an agent mailbox."""
        tid = _id(args.get("id"))
        return {**self._delegation_action(tid, args), "id": tid}

    def _delegation_action(self, tid, args):
        action = args.get("action")
        if action == "start":
            return self._delegation_receive(tid, args)
        if action not in ("status", "followup", "stop", "result"):
            raise ValueError("unknown delegation action")
        root = self._delegation_dir("incoming", tid, create=action == "stop")
        with self._delegation_lock:
            record = self._delegation_load(root, "start.json")
            child = self._delegated_child(tid, record)
            active = tid in self._delegation_inflight
            if action == "stop" and child is None and (not record or record["status"] == "starting"):
                # SSH calls can arrive out of order. Remember Stop even if start is
                # still in transit, and retain a known fingerprint across restarts.
                self._delegation_save(root, "start.json", dict(record or {}, status="canceled"))
                self._delegation_inflight.discard(tid)
                common.audit({"event": "delegation-canceled", "delegation": tid})
                return {"status": "canceled"}
        if child is None:
            if not record:
                return {"status": "not_found"}
            if record.get("session"):
                return {"status": "removed", "session": record["session"]}
            if active:
                return {"status": "starting"}
            return {"status": record["status"] if record["status"] != "starting" else "unknown"}
        run = child.request_run
        state = self._delegation_status(child)
        if action == "status":
            return state
        if action == "stop":
            if child.state not in ENDED and child.state != "stopping":
                self.stop(child.id, expected_run=run)
            return self._delegation_status(child)
        if action == "followup":
            return self._delegation_followup(root, child, args, run)
        result = self._delegation_load(root, "result.json")
        if result is None:
            return {**state, "reported": False}
        if "sha256" in result:
            raw = common.safe_read(root, result["sha256"] + ".tgz", MAX_BYTES + (1 << 20) + 1)
            if _digest(raw) != result["sha256"]:
                raise ValueError("the stored result archive checksum does not match")
            result["archive"] = base64.b64encode(raw).decode()
        return {**state, **result}

    def _delegated_child(self, tid, record):
        if not record:
            return None
        sid = record.get("session")
        if sid:
            child = self.sessions.get(sid)
            return child if child is not None and (child.delegated_from or {}).get("id") == tid else None
        return next((s for s in list(self.sessions.values()) if (s.delegated_from or {}).get("id") == tid), None)

    def _delegation_status(self, child):
        info = child.delegated_from
        root = self._delegation_dir("incoming", info["id"])
        return dict(session=child.id, status=child.state, state=child.state, phase=child.phase, rc=child.rc,
                    project=child.project, worktree=child.project.partition("@")[2], agent=child.agent,
                    runtime=child.runtime, base=info["base"], reported=self._delegation_load(root, "result.json") is not None)

    def _delegation_existing(self, root, tid, fingerprint):
        record = self._delegation_load(root, "start.json")
        if record is None:
            return None
        if record["status"] == "canceled" and "fingerprint" not in record:
            return {"status": "canceled"}
        if record["fingerprint"] != fingerprint:
            raise ValueError("this delegation id already belongs to different inputs")
        child = self._delegated_child(tid, record)
        if child:
            return self._delegation_status(child)
        if record.get("session"):
            return {"status": "removed", "session": record["session"]}
        status = record["status"]
        return {"status": "unknown" if status == "starting" and tid not in self._delegation_inflight else status}

    def _delegation_receive(self, tid, args):
        fingerprint = _digest(json.dumps({k: v for k, v in args.items() if k != "archive"}, sort_keys=True).encode())
        root = self._delegation_dir("incoming", tid)
        with self._delegation_lock:
            if existing := self._delegation_existing(root, tid, fingerprint):
                return existing
        data = _decode(args.get("archive"), args.get("sha256"))
        members = _members(data)
        changes, inputs = {}, {}
        for name, file in members.items():
            category, sep, path = name.partition("/")
            if not sep or category not in ("changes", "inputs"):
                raise ValueError("unknown delegation archive member")
            (changes if category == "changes" else inputs)[_path(path)] = file
        deletes = args.get("deletes")
        if not isinstance(deletes, list) or len(deletes) + len(members) > MAX_FILES:
            raise ValueError("invalid or oversized delegation patch")
        deletes = [_path(path) for path in deletes]
        changed = list(changes) + deletes
        if len({unicodedata.normalize("NFC", path).casefold() for path in changed}) != len(changed):
            raise ValueError("the patch repeats a path")
        task = _text(args.get("task"), "task", 17000, required=True)
        title = _text(args.get("title"), "title", 200)
        output = _path(args["output"]) if args.get("output") else ""
        base = args.get("base")
        project = _text(args.get("project"), "project", 240, required=True)
        agent, runtime = args.get("agent"), args.get("runtime")
        if (agent not in ("claude", "codex") or runtime not in ("hole", "direct") or
                not isinstance(base, str) or not OID.fullmatch(base) or "@" in project):
            raise ValueError("invalid agent, runtime, project or base commit")
        available = features.session_agents()
        if available is not None and not available.get(agent):
            raise ValueError("the selected agent is unavailable on this server")
        p = self.gui_project(project)
        top = self._top(p)
        if os.path.realpath(p["path"]) != top or _repository(self._trusted_origin(p["path"])) != args.get("repository"):
            raise ValueError("the registered target repository does not match the source origin")
        gitops.refuse_exec_config(top)
        branch = gitops.check_branch(top, _text(args.get("branch"), "branch", 250, required=True))
        refs = [ref for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}") if gitops.ref_exists(top, ref)]
        if not refs or not gitops.ref_exists(top, base) or not any(self._delegation_ancestor(top, base, ref) for ref in refs):
            raise ValueError("the exact base commit is unavailable on the target branch; fetch it or choose a shared base")
        base_tree = gitops._git(top, "rev-parse", "--verify", base + "^{tree}", session=True).strip()
        if base_tree != args.get("tree"):
            raise ValueError("the server's base tree differs from the approved snapshot")
        name = "delegation-" + tid
        path = projects.worktree_path(p, name)
        if self._worktree_unshielded(path):
            raise ValueError("a running server sandbox can see the new worktree; use a shielded project on this server")
        # Validate before creating a worktree and again against the derived project's own rules after applying.
        permitted = self._delegation_rule(top, self.project_hidden(p))
        for relative in changed:
            permitted(relative)
        for relative in ([output] if output else []) + [f"piper-inputs-{tid}/{item}" for item in inputs]:
            permitted(relative)
        root = self._delegation_dir("incoming", tid, create=True)
        with self._delegation_lock:
            if existing := self._delegation_existing(root, tid, fingerprint):
                return existing
            self._check_limit()
            record = {"fingerprint": fingerprint, "status": "starting"}
            self._delegation_save(root, "start.json", record)
            self._delegation_inflight.add(tid)
        try:
            self._delegation_worktree(p, top, path, name, base, base_tree, changes, deletes, inputs, output, tid)
            notes = "\n\nReport the outcome to the parent with report_result(summary)."
            if inputs:
                notes += f" Attachments are in piper-inputs-{tid}/ in this worktree."
            if output:
                notes += f" Put any output files under {output}/ and call report_result(summary, outputs) with that directory."
            child = self.create(f"{project}@{name}", "Delegated task from the parent session:\n\n" + task + notes,
                                title, origin="handoff", agent=agent,
                                runtime=runtime, opts={}, _delegated={"id": tid, "base": base, "output": output})
            self._delegation_save(root, "start.json", dict(record, status="created", session=child.id))
            common.audit({"event": "delegation-started", "delegation": tid, "session": child.id})
            return self._delegation_status(child)
        except (OSError, ValueError, KeyError, gitops.GitError):
            with self._delegation_lock:
                if tid not in self._delegation_inflight:
                    return {"status": "canceled"}
                if self._delegated_child(tid, record) is None:
                    self._delegation_save(root, "start.json", dict(record, status="failed"))
            raise
        finally:
            with self._delegation_lock:
                self._delegation_inflight.discard(tid)

    @staticmethod
    def _delegation_ancestor(top, base, ref):
        try:
            gitops._git(top, "merge-base", "--is-ancestor", base, ref, session=True)
            return True
        except gitops.GitError:
            return False

    @contextmanager
    def _delegation_change(self, tid):
        """Publish one local change or honor Stop. Never hold the lock over a Git operation."""
        with self._delegation_lock:
            if tid not in self._delegation_inflight:
                raise ValueError("the delegation was canceled before session creation")
            yield

    def _delegation_worktree(self, project, top, path, name, base, base_tree, changes, deletes, inputs, output, tid):
        parents = os.path.relpath(os.path.dirname(path), top)
        with self._delegation_change(tid):
            _mkdirs(top, parents)
        if os.path.realpath(os.path.dirname(path)) != os.path.dirname(path):
            raise ValueError("the server worktree parent changed")
        result = self.git_worktree_op(project["key"], {"action": "add", "name": name, "new": True, "start": base})
        if (result["path"] != path or
                gitops._git(path, "rev-parse", "HEAD", "HEAD^{tree}", session=True).splitlines() != [base, base_tree]):
            raise ValueError("the server did not create the approved worktree and base")
        derived = projects.worktree(project, name)
        if not derived or derived["path"] != path:
            raise ValueError("the new server worktree could not be verified")
        rule = self._delegation_rule(path, self.project_hidden(derived))
        for item in deletes:
            rule(item)
            with self._delegation_change(tid):
                _delete(path, item)
        input_files = {f"piper-inputs-{tid}/{item}": data for item, data in inputs.items()}
        if changes.keys() & input_files.keys():
            raise ValueError("the patch overlaps the reserved attachment directory")
        transfer = {**changes, **input_files}
        for item, (data, mode) in transfer.items():
            rule(item)
            if os.path.lexists(os.path.join(path, item)):
                common.safe_stat(path, item)
            with self._delegation_change(tid):
                _write(path, item, data, mode, create=item not in changes)
            if _read_file(path, item, rule, len(data)) != (data, mode):
                raise ValueError("the applied worktree file differs from the approved patch")
        final_rule = self._delegation_rule(path, self.project_hidden(derived))
        for item in list(transfer) + deletes + ([output] if output else []):
            final_rule(item)

    def _delegation_followup(self, root, child, args, run):
        mid = _id(args.get("message_id"))
        text = _text(args.get("text"), "follow-up", 20000, required=True)
        name = f"message-{mid}.json"
        fingerprint = _digest(text.encode())
        with child.turn_action_lock:
            current = self._delegation_load(root, name)
            if current:
                if current["fingerprint"] != fingerprint:
                    raise ValueError("this message id already belongs to different text")
                return {"delivery": current["delivery"], "message_id": mid}
            if not self._run_current(child, run):
                return {"delivery": "ended", "message_id": mid}
            if (self._dialog_up(child) or self._turn_running(child) or not self._istate_at_prompt(child) or
                    self.input_pending(child) is not False or self.quiet.blocked(child.id)):
                return {"delivery": "waiting", "message_id": mid}
            # A crash or lost PTY receipt after reservation is uncertain, never an automatic duplicate.
            self._delegation_save(root, name, {"fingerprint": fingerprint, "delivery": "unknown"})
            prompt = "Follow-up from the parent session:\n\n" + text
            try:
                delivery = "sent" if self.type_text(child, prompt, idle_only=True, expected_run=run) else "unknown"
            except (OSError, PtyHostError, ValueError):
                delivery = "unknown"
            self._delegation_save(root, name, {"fingerprint": fingerprint, "delivery": delivery})
            common.audit({"event": "delegation-followup", "session": child.id, "message": mid, "delivery": delivery})
            return {"delivery": delivery, "message_id": mid}

    def _delegation_report(self, child, summary, outputs):
        run = self._request_run(child)
        info = child.delegated_from
        root = self._delegation_dir("incoming", info["id"])
        result = {"reported": True, "reported_at": time.time(),
                  "summary_from_other_agent": "\n".join(common.scrub(line) for line in summary.splitlines())}
        if outputs:
            folder = _path(outputs)
            allowed = info["output"]
            if not allowed or not (folder == allowed or folder.startswith(allowed + "/")):
                raise ValueError("outputs must be under the directory approved by the parent")
            top = self._turn_top(child)
            if not common.safe_is_dir(top, folder):
                raise ValueError("outputs must identify a directory inside the delegated worktree")
            rule = self._delegation_rule(top, self.hidden_for(child), child)
            files = _project_files(top, [folder], rule)
            raw = _archive({path[len(folder) + 1:]: file for path, file in files.items()})
            sha = _digest(raw)
            result["sha256"] = sha
        with self._execution_guard(child, run):
            if outputs:
                common.safe_write(root, sha + ".tgz", raw, mode=0o600)
            self._delegation_save(root, "result.json", result)
        common.audit({"event": "delegation-reported", "session": child.id, "delegation": info["id"]})
        return {"reported": True}
