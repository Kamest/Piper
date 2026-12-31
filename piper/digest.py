"""session_digest: the last turns of a session from its Claude Code transcript (7.3).

The transcript lives in the session's own config dir on the host
($PIPER_HOME/sessions/<id>/claude/projects/<encoded cwd>/<session-id>.jsonl), so piperd reads
it without touching the sandbox. The JSONL format is Claude Code's internal one, not a
public contract - the parser keeps only what it recognises and never fails on the rest.
"""
from __future__ import annotations

import functools
import json
import re
import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import unicodedata
from datetime import datetime
from contextlib import contextmanager
from collections import deque

import common
from common import scrub


TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,160}\Z")
TASK_DONE = {"completed", "failed", "killed", "stopped", "cancelled"}


def background_events(rec: dict, stops: dict) -> list[tuple[str, str]]:
    """Task IDs and kinds only; task notifications can arrive while the foreground prompt is idle."""
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    content = content if isinstance(content, list) else []
    out = []
    for c in content:
        if not isinstance(c, dict):
            continue
        if rec.get("type") == "assistant" and c.get("type") == "tool_use" and c.get("name") == "TaskStop":
            args = c.get("input")
            tid = args.get("task_id") or args.get("shell_id") if isinstance(args, dict) else None
            if isinstance(c.get("id"), str) and len(c["id"]) <= 160 and isinstance(tid, str) and TASK_ID.fullmatch(tid) and len(stops) < 256:
                stops[c["id"]] = tid
        if rec.get("type") == "user" and c.get("type") == "tool_result" and not c.get("is_error"):
            use = c.get("tool_use_id")
            stopped = stops.pop(use, None) if isinstance(use, str) else None
            if stopped:
                out.append((stopped, "done"))
    result = rec.get("toolUseResult")
    if rec.get("type") == "user" and isinstance(result, dict) and not any(
            isinstance(c, dict) and c.get("is_error") for c in content):
        for key, kind in (("backgroundTaskId", "shell"), ("taskId", "monitor")):
            tid = result.get(key)
            if key == "taskId" and "timeoutMs" not in result:
                continue
            if isinstance(tid, str) and TASK_ID.fullmatch(tid):
                out.append((tid, kind))
    texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"] if rec.get("type") == "user" else []
    if rec.get("type") == "queue-operation" and rec.get("operation") == "enqueue":
        texts.append(rec.get("content", ""))
    for text in texts:
        if not isinstance(text, str):
            continue
        start = text.find("<task-notification>")
        while start >= 0:
            start += len("<task-notification>")
            end = text.find("</task-notification>", start)
            if end < 0:   # trying each later opener would scan the same unclosed tail again
                break
            notification = text[start:end]
            tid = re.search(r"<task-id>([^<]+)</task-id>", notification)
            status = re.search(r"<status>([^<]+)</status>", notification)
            if tid and status and TASK_ID.fullmatch(tid[1]) and status[1] in TASK_DONE:
                out.append((tid[1], "done"))
            start = text.find("<task-notification>", end + len("</task-notification>"))
    return out

def _short(text, n: int = 80) -> str:
    return scrub(" ".join(common.no_bidi(text).split()))[:n] if isinstance(text, str) else ""


def _record_ts(rec: dict) -> float:
    ts = rec.get("timestamp")
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() if isinstance(ts, str) else 0.0
    except (ValueError, OverflowError, OSError):
        return 0.0


def background_starts(rec: dict, pending: dict) -> list[tuple[str, str, float]]:
    """(task id, the agent's own `description` of the tool call, start) of background tasks started in this record.
    Only the description is kept - never the command or its output. `pending` carries tool_use id -> description
    across records (and chunks) until the matching result names the task."""
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    content = content if isinstance(content, list) else []
    if rec.get("type") == "assistant":
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") in ("Bash", "Monitor") \
                    and isinstance(c.get("id"), str) and len(c["id"]) <= 160 and isinstance(c.get("input"), dict):
                label = _short(c["input"].get("description"))
                if label and len(pending) < 256:
                    pending[c["id"]] = label
        return []
    result = rec.get("toolUseResult")
    if rec.get("type") != "user":
        return []
    out = []
    for c in content:
        if not (isinstance(c, dict) and c.get("type") == "tool_result" and isinstance(c.get("tool_use_id"), str)):
            continue
        label = pending.pop(c["tool_use_id"], "")
        if not label or c.get("is_error") or not isinstance(result, dict):
            continue
        tid = result.get("backgroundTaskId") or (result.get("taskId") if "timeoutMs" in result else None)
        if isinstance(tid, str) and TASK_ID.fullmatch(tid):
            out.append((tid, label, _record_ts(rec)))
    return out


_RUN_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")


def run_text(value) -> str:
    """Untrusted tool descriptions and model names are short, visible, scrubbed text."""
    if not isinstance(value, str):
        return ""
    shown = _RUN_CONTROL.sub(lambda m: "[U+%04X]" % ord(m[0]), common.show_bidi(scrub(value)))
    return scrub(" ".join(shown.split()))[:160]


def record_cwd(rec: dict) -> str:
    cwd = rec.get("cwd")
    return cwd if isinstance(cwd, str) and len(cwd) <= 4096 and cwd.startswith("/") and "\0" not in cwd else ""


class CommandRuns:
    """Tracks' private index of Bash and Monitor calls, with timings keyed only by command hash."""

    def __init__(self):
        self.pending: dict = {}
        self.background: dict = {}
        self.finished: dict = {}

    def _finish(self, call: dict, at: float) -> None:
        key, since = call["hash"], call["since"]
        if key and 0 < since <= at:
            recent = self.finished.pop(key, ())
            self.finished[key] = tuple(sorted((*recent, (at, at - since)), key=lambda run: run[0])[-5:])
            if len(self.finished) > 512:
                del self.finished[next(iter(self.finished))]

    def record(self, rec: dict, sid: str, events: list[tuple[str, str]], interrupted: bool) -> None:
        if rec.get("isSidechain"):
            return
        role = rec.get("type")
        msg = rec.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        at = _record_ts(rec)
        if role == "assistant":
            for block in blocks:
                name, ident, args = block.get("name"), block.get("id"), block.get("input")
                if block.get("type") != "tool_use" or name not in ("Bash", "Monitor") or not isinstance(ident, str) or \
                        not TASK_ID.fullmatch(ident) or not isinstance(args, dict) or len(self.pending) >= 256 or ident in self.pending:
                    continue
                cmd = args.get("command")
                key = hashlib.sha256(" ".join(cmd.split()).encode("utf-8", "surrogatepass")).digest() if isinstance(cmd, str) and cmd.strip() else b""
                self.pending[ident] = {"kind": "command" if name == "Bash" else "monitor", "label": run_text(args.get("description")),
                                       "hash": key, "cwd": record_cwd(rec), "since": at}
        elif role == "user":
            results = [b["tool_use_id"] for b in blocks if b.get("type") == "tool_result" and isinstance(b.get("tool_use_id"), str)]
            if interrupted or not results and readable_record(rec, sid, "claude"):
                self.pending.clear()
            started = next((tid for tid, kind in events if kind != "done"), "")
            if started and len(self.background) < 256:
                call = self.pending.pop(results[0], None) if len(results) == 1 else None
                call = call or {"label": "", "hash": b"", "cwd": "", "since": at}
                self.background.setdefault(started, dict(call, cwd=call["cwd"] or record_cwd(rec)))
            for ident in results:
                call = self.pending.pop(ident, None)
                if call is not None and not started:
                    self._finish(call, at)
        for tid, kind in events:
            if kind == "done":
                call = self.background.pop(tid, None)
                if call is not None:
                    self._finish(call, at)


def todo_progress(rec: dict) -> dict | None:
    """{done, total, step} from the agent's latest TodoWrite list; None when the record has none."""
    msg = rec.get("message")
    content = msg.get("content") if isinstance(msg, dict) and rec.get("type") == "assistant" else None
    found = None
    for c in content if isinstance(content, list) else []:
        if not (isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "TodoWrite"):
            continue
        todos = c.get("input", {}).get("todos") if isinstance(c.get("input"), dict) else None
        if not isinstance(todos, list):
            continue
        items = [t for t in todos[:200] if isinstance(t, dict)]
        current = next((t for t in items if t.get("status") == "in_progress"), None)
        found = {"done": sum(t.get("status") == "completed" for t in items), "total": len(items),
                 "step": _short((current or {}).get("activeForm") or (current or {}).get("content"))}
    return found


PROGRESS_RX_MAX = 300   # Settings › Interface: the pattern of a progress line the agents write themselves


def progress_rx_check(value: str) -> str | None:
    """Settings validation of the progress-line pattern: empty (off) or a regex with (?P<done>) and (?P<total>)."""
    if not value:
        return None
    if len(value) > PROGRESS_RX_MAX:
        return "at most %d characters" % PROGRESS_RX_MAX
    try:
        rx = re.compile(value)
    except re.error as e:
        return "not a regular expression: %s" % e
    return None if {"done", "total"} <= set(rx.groupindex) else "needs the named groups (?P<done>…) and (?P<total>…)"


@functools.lru_cache(maxsize=8)
def _progress_rx(value: str) -> re.Pattern | None:
    return re.compile(value) if isinstance(value, str) and not progress_rx_check(value) and value else None


def line_progress(text, pattern: str) -> dict | None:
    """{done, total, step} from the last progress line in one agent message, None when it has none.
    A missing or invalid pattern (hand-edited policy.json) is off, never an error. Only the numbers
    and the optional (?P<step>) group are kept, each line is matched on its own and capped, so a
    pattern cannot run over the whole message."""
    rx = _progress_rx(pattern) if pattern else None
    if not rx or not isinstance(text, str):
        return None
    found = None
    for line in text[-20000:].splitlines()[-200:]:
        m = rx.search(line[:500])
        if not m:
            continue
        try:
            done, total = int(m["done"]), int(m["total"])
        except (TypeError, ValueError):
            continue
        if 0 <= done <= total <= 200 and total > 0:
            step = m.groupdict().get("step")
            found = {"done": done, "total": total, "step": _short(step)}
    return found


# The closing line of an agent's final report, display only: never closes or changes a session.
# Settings > Interface holds the user's own pattern (their instructions' language); empty = this English default.
CLOSABLE_DEFAULT = r"can\s+close\s*:\s*(?:(?P<yes>yes)[.!]?|(?P<no>no)(?:\s*[-\u2013\u2014:,;(]\s*(?P<reason>.*?)\)?)?\.?)"
CLOSABLE_RX_MAX = 300
CLOSABLE_REASON_MAX = 200


def closable_rx_check(value: str) -> str | None:
    """Settings validation of the closing-line pattern: empty (the default) or a regex with (?P<yes>) and (?P<no>)."""
    if not value:
        return None
    if len(value) > CLOSABLE_RX_MAX:
        return "at most %d characters" % CLOSABLE_RX_MAX
    try:
        rx = re.compile(value)
    except re.error as e:
        return "not a regular expression: %s" % e
    return None if {"yes", "no"} <= set(rx.groupindex) else "needs the named groups (?P<yes>\u2026) and (?P<no>\u2026)"


@functools.lru_cache(maxsize=8)
def _closable_rx(value: str) -> re.Pattern:
    """The user's valid pattern, else the default; matched case-insensitively against a whole line."""
    return re.compile(value if isinstance(value, str) and value and not closable_rx_check(value) else CLOSABLE_DEFAULT, re.I)


def closable_line(text, pattern: str = "") -> tuple[bool | None, str]:
    """(closable, reason) from the LAST non-empty line of one agent message; (None, "") when that line is
    not the closing line. A marker earlier in the message (a quote, an example, a plan) does not count.
    The pattern must match the whole line (Markdown emphasis, backticks and list markers removed), so a
    "yes, but ..." is no claim the human can rely on unless the pattern says so."""
    if not isinstance(text, str):
        return None, ""
    lines = [x.strip() for x in unicodedata.normalize("NFC", text[-4000:]).splitlines()]
    lines = [x for x in lines if x and not re.fullmatch(r"(?:`{3,}|~{3,})\w*|[-*_]{3,}", x)]
    if not lines:
        return None, ""
    line = re.sub(r"^(?:[>#\-*+\u2022]\s*)+", "", lines[-1].replace("**", "").replace("__", "").replace("`", ""))
    m = _closable_rx(pattern).fullmatch(line.strip()[:500])
    if not m or (m["yes"] is None) == (m["no"] is None):
        return None, ""
    if m["yes"] is not None:
        return True, ""
    reason = (m.groupdict().get("reason") or "").strip().rstrip(" .")
    reason = scrub(" ".join(common.no_bidi(reason).split()))
    return False, reason[:CLOSABLE_REASON_MAX]


def last_turn_closable(records, sid: str, agent: str, pattern: str = "", limit: int = 400) -> tuple[bool | None, str, float]:
    """The closing line of the newest readable message when the agent wrote it (records newest first), with that
    answer's time (0 when there is no line). A newer human message is a new turn: nothing until the agent answers again."""
    for n, rec in enumerate(records):
        if n >= limit:
            break
        row = readable_record(rec, sid, agent) if isinstance(rec, dict) else None
        if not row or row.get("role") not in ("user", "assistant"):
            continue
        if row["role"] != "assistant":
            return None, "", 0
        value, reason = closable_line(row["text"], pattern)
        ts = row.get("ts")
        return value, reason, float(ts) if value is not None and isinstance(ts, (int, float)) and ts > 0 else 0
    return None, "", 0


def message_text(rec: dict, agent: str) -> tuple[str, float] | None:
    """(text, time) of one assistant message of the main conversation, None for anything else."""
    row = readable_record(rec, rec.get("sessionId", "") if agent == "claude" else "", agent)
    return (row["text"], row["ts"]) if row and row.get("role") == "assistant" else None


MAX_CHARS = 1500
# A readable conversation has room for long tables and expanded calls. Small preview digests
# and the number of records retained per page keep their independent bounds.
CONVERSATION_CHARS = 128 * 1024
TOOL_ARG_CHARS = 4096


ZST = ".zst"   # Codex compresses finished rollouts in place: rollout-<time>-<id>.jsonl -> .jsonl.zst
ZST_MAX = 1 << 30   # decompressed bound of one rollout (2026-11-25: the largest real one was 270 MiB)
ZST_KEEP = 3        # decompressed rollouts kept in the spool, newest use first
_zst_lock = threading.Lock()


class CompressedError(OSError, ValueError):
    """An unreadable compressed rollout: an OSError for readers that skip unreadable files, a ValueError with
    the reason for the ones that show it."""


_zst_failed: dict = {}   # source stat key -> the error: an unreadable rollout is not decompressed again every poll


def current_rel(cfg: str, rel: str) -> str:
    """A remembered compressed rollout, or its plain file once one exists (a resumed conversation)."""
    if rel and rel.endswith(ZST):
        try:
            common.safe_stat(cfg, rel[:-len(ZST)])
            return rel[:-len(ZST)]
        except OSError:
            pass
    return rel


def _zst_dir() -> str:
    return os.path.join(common.PIPER_HOME, "cache", "rollouts")


def _zst_chunks(cfg: str, rel: str):
    """The decompressed text of a compressed rollout in chunks, streamed (constant memory), at most ZST_MAX bytes:
    Python 3.14's compression.zstd, else the zstd command; neither -> a specific error instead of "missing"
    (2026-11-25: Codex 0.167 compressed finished rollouts and Resume said "The saved conversation is missing")."""
    st = common.safe_stat(cfg, rel)
    stamp = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)

    def source():   # the compressed bytes, read without following any link; a swapped file is refused
        offset = 0
        while offset < st.st_size:
            raw = common.safe_read(cfg, rel, min(1 << 20, st.st_size - offset), offset)
            if not raw:
                break
            offset += len(raw)
            yield raw
        now = common.safe_stat(cfg, rel)
        if offset != st.st_size or (now.st_dev, now.st_ino, now.st_mtime_ns, now.st_size) != stamp:
            raise OSError("conversation changed while reading")

    total = 0
    try:
        from compression import zstd   # Python 3.14+
    except ImportError:
        zstd = None
    if zstd is not None:
        d, fresh = zstd.ZstdDecompressor(), True
        for raw in source():
            while raw or not (fresh or d.needs_input):   # input to feed, or output still buffered
                try:
                    out = d.decompress(raw, max_length=1 << 20)
                except zstd.ZstdError as e:
                    raise CompressedError("The compressed conversation cannot be read.") from e
                raw, fresh = b"", False
                total += len(out)
                if total > ZST_MAX:
                    raise CompressedError("The saved conversation is too large to read.")
                if out:
                    yield out
                if d.eof:   # the next frame (a stream may hold several)
                    raw, d, fresh = d.unused_data, zstd.ZstdDecompressor(), True
        if not fresh:
            raise CompressedError("The compressed conversation is incomplete.")
        return
    exe = shutil.which("zstd")
    if not exe:
        raise CompressedError("The saved conversation is compressed by Codex (.jsonl.zst); reading it needs Python 3.14 "
                         "or the zstd command.")
    p = subprocess.Popen([exe, "-d", "-c", "-q"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL)
    failed: list = []

    def feed() -> None:
        try:
            for raw in source():
                p.stdin.write(raw)
        except Exception as e:   # noqa: BLE001 - reported below, after the reader
            failed.append(e)
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass   # killed: an oversized output or a reader that stopped early
    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    try:
        while out := p.stdout.read(1 << 20):
            total += len(out)
            if total > ZST_MAX:
                raise CompressedError("The saved conversation is too large to read.")
            yield out
        writer.join(30)
        if failed:
            raise failed[0]
        try:
            rc = p.wait(30)
        except subprocess.TimeoutExpired:
            rc = -1
        if rc != 0:
            raise CompressedError("The compressed conversation cannot be read.")
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdout.close()
        writer.join(5)


def _spool(cfg: str, rel: str) -> str:
    """A private decompressed copy of a compressed rollout (a finished file: it never grows), so readers keep
    their byte offsets and the daemon's memory stays bounded; the last ZST_KEEP are kept."""
    st = common.safe_stat(cfg, rel)
    key = "%s\0%s\0%d\0%d\0%d\0%d" % (cfg, rel, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    folder = _zst_dir()
    path = os.path.join(folder, hashlib.sha256(key.encode()).hexdigest()[:40] + ".jsonl")
    with _zst_lock:
        try:
            os.utime(path)
            return path
        except FileNotFoundError:
            pass
        if key in _zst_failed:
            raise CompressedError(str(_zst_failed[key]))
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".spool-")
        try:
            with os.fdopen(fd, "wb") as f:
                for out in _zst_chunks(cfg, rel):
                    f.write(out)
            os.replace(tmp, path)
        except BaseException as e:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            if isinstance(e, CompressedError):
                if len(_zst_failed) >= 256:
                    _zst_failed.clear()
                _zst_failed[key] = e
            raise
        kept = []
        for name in os.listdir(folder):
            full = os.path.join(folder, name)
            try:
                kept.append((os.stat(full).st_mtime, full))
            except OSError:
                continue
        for _, old in sorted(kept, reverse=True)[ZST_KEEP:]:
            if old != path:
                try:
                    os.unlink(old)
                except OSError:
                    pass
        return path


def read_bytes(cfg: str, rel: str, max_bytes: int = 1 << 20, offset: int = 0) -> bytes:
    """common.safe_read of a transcript; a compressed one reads its decompressed text."""
    if not rel.endswith(ZST):
        return common.safe_read(cfg, rel, max_bytes, offset)
    with open(_spool(cfg, rel), "rb") as f:
        f.seek(offset)
        return f.read(max_bytes)


def head_bytes(cfg: str, rel: str, max_bytes: int) -> bytes:
    """The first bytes of a transcript; a compressed one is decompressed only that far (an existence check
    must not decompress a 270 MiB rollout)."""
    if not rel.endswith(ZST):
        return common.safe_read(cfg, rel, max_bytes)
    out = bytearray()
    chunks = _zst_chunks(cfg, rel)
    try:
        for chunk in chunks:
            out += chunk
            if len(out) >= max_bytes:
                break
    finally:
        chunks.close()
    return bytes(out[:max_bytes])


def record_size(cfg: str, rel: str, size: int | None = None) -> int:
    """The readable length of a transcript: its size, or the decompressed length of a compressed one."""
    if rel.endswith(ZST):
        return os.path.getsize(_spool(cfg, rel))
    return common.safe_size(cfg, rel) if size is None else size


def _codex_rollout(name: str):
    """The id of a Codex rollout file name (plain or compressed), None for anything else."""
    return re.search(r"-([a-fA-F0-9-]{36})\.jsonl(?:\.zst)?$", name)


def _history_files(cfg: str, agent: str):
    """(rel, sid) of every main-conversation file under one config dir - ONE walk (a per-conversation
    lookup walked the whole tree once per conversation, every index pass)."""
    pending = [("projects", 0)] if agent == "claude" else [("sessions", 0), ("archived_sessions", 0)]
    visited = 0
    while pending and visited < 4096:
        folder, depth = pending.pop()
        visited += 1
        try:
            names = common.safe_listdir(cfg, folder)
        except OSError:
            continue
        # transcript() visits Claude project directories in listing order; the
        # stack must preserve that tie-break when two copies have equal mtimes.
        for name in reversed(names) if agent == "claude" and depth == 0 else names:
            rel = folder + "/" + name
            if ((agent == "claude" and depth == 0) or
                    (agent == "codex" and depth < 3 and re.fullmatch(r"\d{2,4}", name))):
                if common.safe_is_dir(cfg, rel):
                    pending.append((rel, depth + 1))
                continue
            match = re.fullmatch(r"([a-fA-F0-9-]{36})\.jsonl", name) if agent == "claude" else _codex_rollout(name)
            if match and name.endswith(ZST) and name[:-len(ZST)] in names:
                continue   # both forms: the plain one is the current text (a resumed rollout)
            if match:
                yield rel, match[1]


def history_file_map(cfg: str, agent: str) -> dict[str, str]:
    """{native id: rel} for one config dir; Claude: the newest file of an id (as transcript() picks)."""
    if agent == "codex":
        out = {}
        for rel, sid in _history_files(cfg, agent):
            if sid in out:
                continue
            try:
                common.safe_stat(cfg, rel)
            except OSError:
                continue
            out[sid] = rel   # same first valid match as session_file(), including archived files
        return out
    out, best = {}, {}
    for rel, sid in _history_files(cfg, agent):
        try:
            m = common.safe_stat(cfg, rel).st_mtime
        except OSError:
            continue
        if m > best.get(sid, -1.0):
            out[sid], best[sid] = rel, m
    return out


def _local_header(cfg: str, rel: str, sid: str, agent: str) -> dict | None:
    try:
        raw = head_bytes(cfg, rel, 1 << 20)
    except (OSError, ValueError):
        return None
    for line in raw.splitlines():
        try:
            rec = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("isSidechain"):
            return None
        meta = rec.get("payload") if agent == "codex" and rec.get("type") == "session_meta" else rec if agent == "claude" else None
        if not isinstance(meta, dict):
            continue
        if agent == "codex" and (meta.get("parent_thread_id") or meta.get("source") not in (None, "cli", "vscode", "exec", "app-server")):
            return None
        native = meta.get("sessionId") if agent == "claude" else meta.get("id") or meta.get("session_id")
        if native != sid:
            continue
        cwd = meta.get("cwd") if isinstance(meta.get("cwd"), str) else ""
        if not os.path.isabs(cwd):
            continue
        git = meta.get("git") or {}
        branch = str(meta.get("gitBranch") or (git.get("branch") if isinstance(git, dict) else "") or "")[:200]
        created = 0.0
        try:
            created = datetime.fromisoformat(str(meta.get("timestamp") or rec.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
        return {"cwd": cwd, "created": created, "native_branch": branch}
    return None


def local_conversations(cache: dict | None = None) -> list[dict]:
    """Opt-in discovery of main CLI conversations, with no foreign settings or subagents.
    `cache` (kept by the caller across index passes) holds each file's header by inode: a file's first
    record never changes, so an unchanged history is listed with a stat, not a 1 MB read per file."""
    out = []
    seen = set()
    for agent in ("claude", "codex"):
        cfg = os.path.join(common.REAL_HOME, "." + agent)
        for rel, sid in _history_files(cfg, agent):
            try:
                st = common.safe_stat(cfg, rel)
            except OSError:
                continue
            ck = (cfg, rel)
            hit = cache.get(ck) if cache is not None else None
            if hit and hit[0] == (st.st_dev, st.st_ino) and st.st_size >= hit[1]:
                head = hit[2]
            else:
                head = _local_header(cfg, rel, sid, agent)
            if cache is not None:
                cache[ck] = ((st.st_dev, st.st_ino), st.st_size, head)
            seen.add(ck)
            if head:
                key = hashlib.sha256((agent + "\0" + cfg + "\0" + sid).encode()).hexdigest()
                out.append({"key": key, "session": "local-" + key, "native": sid, "agent": agent,
                            "cfg": cfg, "rel": rel, "mtime": st.st_mtime, **head})
    if cache is not None:
        for gone in set(cache) - seen:
            del cache[gone]
    return list({s["key"]: s for s in out}.values())


def session_file(cfg: str, sid: str, agent: str = "claude") -> str | None:
    """Only the named main conversation, never a subagent or another session's newest file."""
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", sid):
        return None
    if agent == "claude":
        return transcript(cfg, sid)
    pending = [("sessions", 0), ("archived_sessions", 0)]
    visited = 0
    while pending and visited < 4096:
        folder, depth = pending.pop()
        visited += 1
        try:
            names = common.safe_listdir(cfg, folder)
        except OSError:
            continue
        for name in names:
            rel = folder + "/" + name
            if name.endswith("-" + sid + ".jsonl") or (
                    name.endswith("-" + sid + ".jsonl" + ZST) and name[:-len(ZST)] not in names):
                try:
                    common.safe_stat(cfg, rel)
                    return rel
                except OSError:
                    continue
            if depth < 3 and re.fullmatch(r"\d{2,4}", name) and common.safe_is_dir(cfg, rel):
                pending.append((rel, depth + 1))
    return None


def _codex_question(msg: dict) -> str:
    """Only explicit user-facing question tools become text, never arbitrary tool inputs/results."""
    return "\n\n".join(q["text"] for q in codex_question_items(msg))


def codex_question_items(msg: dict) -> list[dict]:
    """Keep native item indices so a partial answer cannot discard another question."""
    if msg.get("type") != "function_call" or msg.get("name") not in ("request_user_input", "request_user_input_async"):
        return []
    raw = msg.get("arguments")
    if not isinstance(raw, str) or len(raw) > 65536:
        return []
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return []
    return _question_items(value.get("questions") if isinstance(value, dict) else None)


def claude_question_items(block: dict) -> list[dict]:
    """The questions of one AskUserQuestion call, in the shape of codex_question_items."""
    if block.get("type") != "tool_use" or block.get("name") != "AskUserQuestion":
        return []
    args = block.get("input")
    return _question_items(args.get("questions") if isinstance(args, dict) else None)


def _question_items(questions) -> list[dict]:
    if not isinstance(questions, list):
        return []
    parts = []
    for index, question in enumerate(questions[:3]):
        if not isinstance(question, dict):
            continue
        title = question.get("title") or question.get("question")
        if not isinstance(title, str) or not title.strip():
            continue
        lines = [title.strip()[:2000]]
        options = question.get("options")
        for option in options[:8] if isinstance(options, list) else []:
            label = option.get("label") if isinstance(option, dict) else option
            description = option.get("description") if isinstance(option, dict) else None
            if isinstance(label, str) and label.strip():
                lines.append("- " + " ".join(label.split())[:200] +
                             (": " + " ".join(description.split())[:400] if isinstance(description, str) and description.strip() else ""))
        key = question.get("id")
        parts.append({"index": index, "key": key[:160] if isinstance(key, str) else "",
                      "text": common.scrub(common.no_bidi("\n".join(lines)))[:2000]})
    return parts


def title_prose(text: str, references: bool = False) -> str:
    """Bounded user prose for naming; quoted documents, code and injected context are not tasks."""
    text = "".join(c for c in common.no_bidi(str(text))[:20000] if c in "\n\t" or ord(c) >= 32 and ord(c) != 127).strip()
    if re.match(r"(?:<|# AGENTS\.md instructions)", text):
        return ""
    text = re.sub(r"<(environment_context|task-notification|INSTRUCTIONS|system-reminder)\b[^>]*>.*?(?:</\1>|\Z)",
                  "", text, flags=re.S | re.I)
    lines, fence = [], None
    for line in text.splitlines():
        stripped = line.strip()
        mark = re.match(r"(`{3,}|~{3,})", stripped)
        if mark:
            if fence is None:
                fence = mark[1][0]
            elif mark[1][0] == fence:
                fence = None
            continue
        if fence or line.startswith(("    ", "\t")) or stripped.startswith((">", "<", "# ")):
            continue
        lines.append(line)
    # Later paragraphs often contain a pasted issue, log or document. The opening request is the task.
    paragraphs = re.split(r"\n\s*\n", "\n".join(lines).strip())
    selected = paragraphs[:1]
    if references:
        # A link pasted below the request still identifies its issue; later document prose does not.
        selected += [p for p in paragraphs[1:] if re.fullmatch(r"https?://[^\s<>]+", p.strip())]
    return scrub("\n".join(selected)).strip()


def _title_fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def title_label(text: str) -> str:
    """Short stable fallback, never a greeting, a bare command, or a URL masquerading as a title."""
    text = title_prose(text)
    text = re.sub(r"https?://[^\s<>]+", "", text)
    text = re.sub(r"(?<!\w)[#!][1-9][0-9]{0,8}\b", "", text)
    text = " ".join(text.split()).strip(" ·:–—-")
    if not text or text.startswith("/") or re.fullmatch(
            r"(?:ahoj|dobry den|hi|hello|hey|ano|yes|ok|continue|pokracuj|otestuj(?: to)?|test(?: it)?)\W*", _title_fold(text)):
        return ""
    if len(text) > 70:
        cut = text.rfind(" ", 0, 70)
        text = text[:cut if cut >= 30 else 69].rstrip() + "…"
    return text


def title_reference(text: str, scopes: list[tuple[str, str, str]]) -> dict | None:
    """An unambiguous issue/MR reference in the user's request; metadata only, never an access grant.

    Scopes contain (forge, host, repository). Short refs need exactly one scope; full URLs
    need a configured host and retain their repository even if it differs from the checkout.
    """
    text = title_prose(text, references=True)
    if re.match(r"(?:related|see also|reference|example|log\b|souvisej|viz tak|priklad)", _title_fold(text)):
        return None
    refs = {}
    allowed = {(forge, host.casefold()) for forge, host, _ in scopes}
    for raw in re.findall(r"https?://[^\s<>]+", text):
        try:
            url = urllib.parse.urlsplit(raw.rstrip(".,;:)]}"))
            if url.username or url.password:
                continue
            host = url.netloc.casefold()
            match = re.fullmatch(r"/(.+)/-/(issues|merge_requests)/([1-9][0-9]{0,8})/?", url.path)
            forge = "gitlab"
            if not match:
                match = re.fullmatch(r"/([^/]+/[^/]+)/(issues|pull)/([1-9][0-9]{0,8})/?", url.path)
                forge = "github"
            if not match or (forge, host) not in allowed:
                continue
            project, kind, iid = match.groups()
            if not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)+", project) or any(x in (".", "..") for x in project.split("/")):
                continue
            ref = {"forge": forge, "host": host, "project": project,
                   "type": "issue" if kind == "issues" else "mr", "iid": int(iid)}
            refs[(forge, host, project, ref["type"], int(iid))] = ref
        except ValueError:
            continue
    prose = re.sub(r"https?://[^\s<>]+", "", text)
    short = re.findall(r"(?<![\w/])([#!])([1-9][0-9]{0,8})(?!\w)", prose)
    if short:
        if len(scopes) != 1:
            return None
        forge, host, project = scopes[0]
        for marker, iid in short:
            # A short number has to be the task's subject, not an incidental mention.
            if not re.search(r"(?:^\s*|\b(?:issue|mr|pr|fix|oprav|resime|res)\s+)"
                             + re.escape(marker + iid) + r"\b", _title_fold(prose)):
                return None
            kind = "issue" if marker == "#" else "mr"
            ref = {"forge": forge, "host": host.casefold(), "project": project, "type": kind, "iid": int(iid)}
            refs[(forge, host.casefold(), project, kind, int(iid))] = ref
    return next(iter(refs.values())) if len(refs) == 1 else None


def readable_record(rec: dict, sid: str, agent: str) -> dict | None:
    """Searchable messages and explicit questions; no tool results, thinking or injected context."""
    if rec.get("isSidechain") or rec.get("isMeta"):
        return None
    if agent == "claude":
        if rec.get("sessionId", sid) != sid:
            return None
        kind = rec.get("type")
        if kind in ("ai-title", "custom-title"):
            title = rec.get("aiTitle" if kind == "ai-title" else "customTitle")
            return {"title": scrub(title[:200]), "custom": kind == "custom-title"} if isinstance(title, str) else None
        role, msg = kind, rec.get("message")
    else:
        if rec.get("type") != "response_item":
            return None
        msg = rec.get("payload")
        if isinstance(msg, dict) and (question := _codex_question(msg)):
            msg = {"type": "message", "role": "assistant", "content": question}
        role = msg.get("role") if isinstance(msg, dict) and msg.get("type") == "message" else None
    if role not in ("user", "assistant") or not isinstance(msg, dict):
        return None
    content = msg.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(c["text"] for c in content if isinstance(c, dict)
                         and c.get("type") in ("text", "input_text", "output_text") and isinstance(c.get("text"), str))
    else:
        return None
    text = text.strip()
    if role == "user" and text.startswith("<command-message>"):
        name = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
        args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        text = " ".join(x.strip() for x in (name[1] if name else "", args[1] if args else "") if x.strip())
    if not text or (role == "user" and re.match(
            r"(?:<task-notification>|<command-message>|<command-name>|<local-command|<environment_context>|# AGENTS\.md instructions|<INSTRUCTIONS>)", text)):
        return None
    try:
        ts = datetime.fromisoformat(str(rec.get("timestamp", "")).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        ts = 0
    return {"role": role, "text": scrub(text), "ts": ts, "branch": rec.get("gitBranch", "")}


def iter_records(cfg: str, rel: str, offset: int = 0, size: int | None = None):
    """Bounded reads, complete JSONL records; leave a partial last line for the next pass.
    A compressed rollout is read in its decompressed text (`size`, its file size, does not apply)."""
    size = record_size(cfg, rel, size)
    pending, start = b"", offset
    oversized = False
    while offset < size:
        raw = read_bytes(cfg, rel, min(1 << 20, size - offset), offset)
        if not raw:
            break
        offset += len(raw)
        parts = (pending + raw).split(b"\n")
        pending = parts.pop()
        for line in parts:
            start += len(line) + 1
            if oversized:
                oversized = False
                yield start, None
                continue
            try:
                rec = json.loads(line)
            except (ValueError, UnicodeError):
                rec = None
            yield start, rec if isinstance(rec, dict) else None
        if len(pending) > 8 << 20:
            start += len(pending)
            pending = b""
            oversized = True
        time.sleep(0)   # a large import must leave the daemon's other threads responsive


def reverse_records(cfg: str, rel: str, size: int):
    """Complete JSONL records newest first, with bounded chunks and oversized-line skipping."""
    pending, skip, chunk = b"", True, 8192   # the final fragment is incomplete (or empty after a newline)
    if rel.endswith(ZST):
        size, skip = record_size(cfg, rel), False   # a finished file: its last line is complete
    while size:
        start = max(0, size - chunk)
        raw = read_bytes(cfg, rel, size - start, start)
        if len(raw) != size - start:
            raise OSError("conversation changed while reading")
        parts = (raw + pending).split(b"\n")
        pending = parts.pop(0)
        for line in reversed(parts):
            if skip:
                skip = False
                continue
            if len(line) > 8 << 20:
                continue
            try:
                rec = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(rec, dict):
                yield rec
        if len(pending) > 8 << 20:
            pending, skip = b"", True
        size, chunk = start, min(chunk * 2, 1 << 20)
        time.sleep(0)
    if pending and not skip:
        try:
            rec = json.loads(pending)
        except (ValueError, UnicodeError):
            return
        if isinstance(rec, dict):
            yield rec


def validate_conversation(cfg: str, sid: str, agent: str) -> str:
    rel = session_file(cfg, sid, agent)
    if not rel:
        raise ValueError("The saved conversation is missing. Start a new conversation explicitly instead.")
    identity = False
    for _, rec in iter_records(cfg, rel):
        if rec is None:
            continue
        if agent == "claude" and rec.get("sessionId") == sid:
            identity = True
        if agent == "codex" and rec.get("type") == "session_meta":
            p = rec.get("payload")
            if not isinstance(p, dict) or (p.get("id") or p.get("session_id")) != sid:
                raise ValueError("The saved conversation ID does not match its transcript.")
            identity = True
        row = readable_record(rec, sid, agent)
        if identity and row and "role" in row:
            return rel
    raise ValueError("The saved conversation has no readable messages. Start a new conversation explicitly instead.")


class ConversationIndex:
    """GUI-only, rebuildable local fulltext; importing never happens in /api/state's poll."""
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.status = {"busy": False, "done": 0, "total": 0, "error": ""}
        self.refreshed = 0.0
        self.sources = ()
        self.local = []
        self._running = False
        self._local_cache: dict = {}   # local_conversations' file headers, by inode
        self._titles: dict = {}        # Codex session_index.jsonl per config dir, by stat
        self.fts = True
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR | common._NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        os.close(fd)
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS conversation (key TEXT PRIMARY KEY, source TEXT, inode INTEGER, "
                       "size INTEGER, mtime INTEGER, offset INTEGER, title TEXT DEFAULT '', custom INTEGER DEFAULT 0, "
                       "first TEXT DEFAULT '', last TEXT DEFAULT '', answer TEXT DEFAULT '', branch TEXT DEFAULT '', "
                       "activity REAL DEFAULT 0, messages INTEGER DEFAULT 0)")
            db.execute("CREATE TABLE IF NOT EXISTS message (key TEXT, ordinal INTEGER, role TEXT, text TEXT, ts REAL, "
                       "PRIMARY KEY(key,ordinal))")
            try:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS searchable USING fts5(key UNINDEXED, text, tokenize='unicode61 remove_diacritics 2')")
            except sqlite3.OperationalError:
                self.fts = False
                db.execute("CREATE TABLE IF NOT EXISTS searchable (key TEXT, text TEXT)")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def refresh(self, sources: list[dict], external: bool = False) -> dict:
        """Start an index pass when the sources changed or 5 s passed. A pass first stats every history
        (one walk per config dir) and reports `busy` only while it really reads changed files - an
        unchanged history must not show "Indexing 0/N" every 5 s (2026-11-03)."""
        signature = (external, tuple(sorted((s["key"], s["cfg"], s["native"]) for s in sources)))
        with self.lock:
            if not self._running and (signature != self.sources or time.monotonic() - self.refreshed > 5):
                first = signature != self.sources
                self.sources = signature
                self._running = True
                if first:   # new sources: the GUI polls until their pass is done
                    self.status = {"busy": True, "done": 0, "total": 0, "error": ""}
                threading.Thread(target=self._refresh, args=(sources, external), daemon=True, name="conversation-index").start()
            return dict(self.status)

    def _codex_titles(self, cfg: str) -> dict[str, str]:
        """Codex's renamed threads (session_index.jsonl), read once per pass and only when it changed."""
        try:
            st = common.safe_stat(cfg, "session_index.jsonl")
        except OSError:
            return {}
        hit = self._titles.get(cfg)
        if hit and hit[0] == (st.st_ino, st.st_size, st.st_mtime_ns):
            return hit[1]
        titles = {}
        try:
            for line in common.safe_read(cfg, "session_index.jsonl", 8 << 20).splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and isinstance(rec.get("id"), str) and isinstance(rec.get("thread_name"), str):
                    titles[rec["id"]] = scrub(rec["thread_name"][:200])
        except OSError:
            return {}
        self._titles[cfg] = ((st.st_ino, st.st_size, st.st_mtime_ns), titles)
        return titles

    def _refresh(self, sources: list[dict], external: bool) -> None:
        try:
            if external:
                local = local_conversations(self._local_cache)
                with self.lock:
                    self.local = local
                # A CLI history Piper already manages (host-mode config) is listed under its Piper key only:
                # indexing its local twin parsed the same file twice (2026-11-03).
                managed = {(s["agent"], s["native"]) for s in sources if not s.get("import_from")}
                sources = sources + [x for x in local if (x["agent"], x["native"]) not in managed]
            maps: dict = {}
            work = []
            with self.db() as db:
                known = {r["key"]: r for r in db.execute("SELECT key,source,inode,size,mtime,title FROM conversation")}
                for s in sources:
                    cfg, sid, agent = s["cfg"], s["native"], s["agent"]
                    rel = s.get("rel")
                    if not rel:
                        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", sid) or not cfg:
                            continue
                        if (cfg, agent) not in maps:
                            maps[(cfg, agent)] = history_file_map(cfg, agent)
                        rel = maps[(cfg, agent)].get(sid)
                        if not rel:
                            continue
                    try:
                        st = common.safe_stat(cfg, rel)
                    except OSError:
                        continue   # a removed / unsafe transcript stays visible with an unavailable action
                    title = self._codex_titles(cfg).get(sid) if agent == "codex" else None
                    old = known.get(s["key"])
                    if old and old["source"] == os.path.join(cfg, rel) and old["inode"] == st.st_ino \
                            and old["size"] == st.st_size and old["mtime"] == st.st_mtime_ns:
                        if title and title != old["title"]:   # renamed in Codex, the rollout unchanged
                            db.execute("UPDATE conversation SET title=? WHERE key=?", (title, s["key"]))
                            db.execute("INSERT INTO searchable(key,text) VALUES(?,?)", (s["key"], title))
                        continue
                    work.append((st.st_mtime, s, rel, st, title))
            # Newest first: the conversations people look for (and their titles) are searchable first.
            work.sort(key=lambda w: -w[0])
            with self.lock:
                self.status = {"busy": bool(work), "done": 0, "total": len(work), "error": ""}
            with self.db() as db:
                for n, (_, s, rel, st, title) in enumerate(work):
                    try:
                        self._update(db, s, rel, st, title)
                    except (OSError, ValueError):
                        pass   # e.g. a compressed rollout with no decoder: the rest of the index still builds
                    db.commit()
                    with self.lock:
                        self.status["done"] = n + 1
        except (sqlite3.Error, ValueError) as e:
            with self.lock:
                self.status["error"] = "History indexing failed: " + str(e)[:200]
        finally:
            with self.lock:
                self.status["busy"] = False
                self._running = False
                self.refreshed = time.monotonic()

    def _update(self, db, s: dict, rel: str | None = None, st=None, title: str | None = None) -> None:
        cfg, sid, agent, key = s["cfg"], s["native"], s["agent"], s["key"]
        rel = rel or s.get("rel") or session_file(cfg, sid, agent)
        if not rel:
            return
        st = st or common.safe_stat(cfg, rel)
        if agent == "codex" and title is None:
            title = self._codex_titles(cfg).get(sid)
        old = db.execute("SELECT * FROM conversation WHERE key=?", (key,)).fetchone()
        source = os.path.join(cfg, rel)
        carried = ""
        if old and (old["source"] != source or old["inode"] != st.st_ino or old["size"] > st.st_size
                    or (old["size"] == st.st_size and old["mtime"] != st.st_mtime_ns)):
            # Reindexed from the start: keep the known title until the file names one again - the picker
            # showed the first prompt instead of the conversation's name for the whole re-read (2026-11-03).
            carried = old["title"]
            for table in ("conversation", "message", "searchable"):
                db.execute("DELETE FROM " + table + " WHERE key=?", (key,))
            old = None
        if old and old["size"] == st.st_size and old["mtime"] == st.st_mtime_ns and (not title or title == old["title"]):
            return
        db.execute("INSERT OR IGNORE INTO conversation(key,source,inode,size,mtime,offset,title) VALUES(?,?,?,?,?,0,?)",
                   (key, source, st.st_ino, 0, 0, carried))
        if carried:
            db.execute("INSERT INTO searchable(key,text) VALUES(?,?)", (key, carried))
        meta = dict(db.execute("SELECT * FROM conversation WHERE key=?", (key,)).fetchone())
        offset = meta["offset"]
        identity = agent == "claude" or offset > 0
        for end, rec in iter_records(cfg, rel, offset, st.st_size):
            meta["offset"] = end
            if not rec:
                continue
            if agent == "codex" and rec.get("type") == "session_meta":
                p = rec.get("payload") or {}
                identity = isinstance(p, dict) and (p.get("id") or p.get("session_id")) == sid
                if not identity:
                    raise common.UnsafePath("conversation ID mismatch")
            row = readable_record(rec, sid, agent) if identity else None
            if not row:
                continue
            if "title" in row:
                if row["custom"] or not meta["custom"]:
                    meta["title"], meta["custom"] = row["title"], int(row["custom"])
                    db.execute("INSERT INTO searchable(key,text) VALUES(?,?)", (key, row["title"]))
                continue
            text = row["text"]
            meta["messages"] += 1
            if row["role"] == "user":
                meta["first"] = meta["first"] or text[:1000]
                meta["last"] = text[:2000]
            else:
                meta["answer"] = text[:6000]
            meta["branch"] = str(row["branch"] or meta["branch"])[:200]
            meta["activity"] = max(meta["activity"], row["ts"])
            db.execute("INSERT OR REPLACE INTO message VALUES(?,?,?,?,?)", (key, end, row["role"], text, row["ts"]))
            # Index all text in small overlapping chunks, including the middle of long messages.
            for at in range(0, len(text), 4000):
                chunk = text[max(0, at - 128):at + 4000]
                normalized = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", chunk)
                db.execute("INSERT INTO searchable(key,text) VALUES(?,?)", (key, chunk + "\n" + normalized))
            if end - offset >= 1 << 20:
                cols = ("offset", "title", "custom", "first", "last", "answer", "branch", "activity", "messages")
                db.execute("UPDATE conversation SET " + ",".join(c + "=?" for c in cols) + ",size=0,mtime=0 WHERE key=?",
                           (*[meta[c] for c in cols], key))
                db.commit()
                offset = end
        if title and title != meta["title"]:
            db.execute("INSERT INTO searchable(key,text) VALUES(?,?)", (key, title))
            meta["title"] = title
        cols = ("offset", "title", "custom", "first", "last", "answer", "branch", "activity", "messages")
        db.execute("UPDATE conversation SET " + ",".join(c + "=?" for c in cols) + ",size=?,mtime=? WHERE key=?",
                   (*[meta[c] for c in cols], st.st_size, st.st_mtime_ns, key))

    def issue_branch_keys(self, n: int) -> set[str]:
        """Conversations recorded on an issue's branch: `412`, `412-slug` or `feature/412-slug`."""
        with self.db() as db:
            return {r[0] for r in db.execute("SELECT key FROM conversation WHERE branch=? OR branch LIKE ? OR branch LIKE ?",
                                             (str(n), "%d-%%" % n, "%%/%d-%%" % n))}

    def search(self, sources: list[dict], query: str) -> tuple[list[dict], dict]:
        words = re.findall(r"[^\W_]+", query, re.UNICODE)[:12]
        with self.db() as db:
            found = None
            for word in words:
                if self.fts:
                    keys = {r[0] for r in db.execute("SELECT DISTINCT key FROM searchable WHERE searchable MATCH ?", ('"' + word + '"*',))}
                else:
                    keys = {r[0] for r in db.execute("SELECT DISTINCT key FROM searchable WHERE instr(lower(text),lower(?))>0", (word,))}
                keys.update(r[0] for r in db.execute("SELECT key FROM conversation WHERE instr(lower(title),lower(?))>0", (word,)))
                # Project / title / issue metadata is cheap and joins matches across messages.
                keys.update(s["key"] for s in sources if word.casefold() in s["find"].casefold())
                found = keys if found is None else found & keys
            # Relevance (2026-11-03): a conversation whose one message holds every word ranks above one where
            # the words are scattered over a long history (results were ordered by last activity only).
            together = set()
            if words and self.fts:
                together = {r[0] for r in db.execute("SELECT DISTINCT key FROM searchable WHERE searchable MATCH ?",
                                                     (" ".join('"' + w + '"*' for w in words),))}
            out = []
            for s in sources:
                if found is not None and s["key"] not in found:
                    continue
                row = db.execute("SELECT * FROM conversation WHERE key=?", (s["key"],)).fetchone()
                meta = dict(row) if row else {}
                snippet = ""
                if words:
                    hit = db.execute("SELECT substr(text,max(1,instr(lower(text),lower(?))-100),340) FROM message "
                                     "WHERE key=? AND instr(lower(text),lower(?))>0 ORDER BY ordinal DESC LIMIT 1",
                                     (words[0], s["key"], words[0])).fetchone()
                    if hit:
                        snippet = hit[0]
                out.append({**s, **{k: meta.get(k, "") for k in ("title", "first", "last", "answer", "branch", "activity", "messages")}, "snippet": snippet,
                            "together": s["key"] in together})
        with self.lock:
            status = dict(self.status)
        return out, status


def transcript(cfg_dir: str, session_id: str | None) -> str | None:
    """Relative path (below cfg_dir) of the newest matching transcript; symlinks are ignored."""
    best, best_m = None, -1.0
    try:
        dirs = common.safe_listdir(cfg_dir, "projects")
    except OSError:
        return None
    for d in dirs:
        rel_dir = "projects/" + d
        if not common.safe_is_dir(cfg_dir, rel_dir):
            continue
        try:
            names = common.safe_listdir(cfg_dir, rel_dir)
        except OSError:
            continue
        for n in names:
            if not n.endswith(".jsonl") or (session_id and n != session_id + ".jsonl"):
                continue
            try:
                m = common.safe_stat(cfg_dir, rel_dir + "/" + n).st_mtime
            except OSError:
                continue
            if m > best_m:
                best, best_m = rel_dir + "/" + n, m
    return best


def _text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for c in content or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "text":
            parts.append(c.get("text", ""))
        elif c.get("type") == "tool_use":
            parts.append("[tool %s]" % c.get("name", "?"))
        elif c.get("type") == "tool_result":
            parts.append("[tool result]")
    return "\n".join(p for p in parts if p)


MAX_RECORD = 32 << 20   # one transcript line; a longer one is skipped


def _records(cfg_dir: str, session_id: str | None, *, files: dict[str, str] | None = None):
    rel = files.get(session_id) if files is not None else transcript(cfg_dir, session_id)
    if not rel:
        return
    # Whole file in bounded chunks: a transcript is append-only, so any cut would drop its newest records (#37).
    pending, offset, skip = b"", 0, False
    try:
        size = common.safe_stat(cfg_dir, rel).st_size   # what a running session appends meanwhile waits for the next read
    except OSError:
        return
    while True:
        try:
            raw = common.safe_read(cfg_dir, rel, min(1 << 20, size - offset), offset)   # the sandbox writes it: no symlink follows
        except OSError:
            return
        offset += len(raw)
        parts = (pending + raw).split(b"\n") if raw else [pending, b""]   # the end: a last line without a newline counts
        pending = parts.pop()
        for raw_line in parts:
            if skip:   # the rest of an oversized line
                skip = False
                continue
            for line in raw_line.decode("utf-8", "replace").splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    yield rec
        if not raw:
            return
        if len(pending) > MAX_RECORD:
            pending, skip = b"", True
        time.sleep(0)   # a long transcript must leave the daemon's other threads responsive


# F05 (9.77): the argument a tool row shows - the one input field that says what the call did
_TOOL_ARG = {"Bash": "command", "Read": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "Write": "file_path",
             "NotebookEdit": "notebook_path", "Grep": "pattern", "Glob": "pattern", "WebFetch": "url",
             "WebSearch": "query", "Task": "description", "Agent": "description", "TodoWrite": ""}
_PATH_TOOLS = ("Read", "Edit", "MultiEdit", "Write", "NotebookEdit")


def tool_arg(name: str, inp) -> str:
    """One line saying what a tool call did (scrubbed, cut): the command, the file's name, the pattern;
    an unknown tool (MCP) shows its first short string argument."""
    if not isinstance(inp, dict):
        return ""
    key = _TOOL_ARG.get(name)
    if key is None:
        key = next((k for k, v in inp.items() if isinstance(v, str) and v.strip()), "")
    v = inp.get(key) if key else None
    if not isinstance(v, str):
        return ""
    v = " ".join(v.split())
    if name in _PATH_TOOLS:
        v = v.rstrip("/").rsplit("/", 1)[-1]
    return scrub(v[:TOOL_ARG_CHARS] + (" …" if len(v) > TOOL_ARG_CHARS else ""))


def _ts(rec) -> float | None:
    try:
        return datetime.fromisoformat(str(rec.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _result_lines(content) -> int:
    if isinstance(content, list):
        content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return len(content.splitlines()) if isinstance(content, str) else 0


def digest(cfg_dir: str, session_id: str | None, turns: int = 6, max_chars: int | None = None,
           max_turns: int = 40, tools: bool = False, *, before: int = 0, page: bool = False,
           files: dict[str, str] | None = None) -> list[dict] | dict:
    """The transcript's text turns; `tools` (the Conversation view, F05) adds to each turn the
    `[tool X]` markers' details in their order: name, a one-line argument, the run time (until its
    result) and the result's line count - never the result itself (hidden content can be in it)."""
    if max_chars is None:
        max_chars = CONVERSATION_CHARS if page and tools else MAX_CHARS
    out = deque(maxlen=max(1, min(int(turns), max_turns))) if page else []
    total = 0
    calls: dict[str, dict] = {}
    for rec in _records(cfg_dir, session_id, files=files):
        kind = rec.get("type")
        msg = rec.get("message") or {}
        if kind not in ("user", "assistant") or not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if tools and isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in calls:
                    t = calls.pop(c["tool_use_id"])
                    t0, end = t.pop("_t0", None), _ts(rec)
                    if t0 is not None and end is not None:
                        t["ms"] = max(0, int((end - t0) * 1000))
                    t["lines"] = _result_lines(c.get("content"))
                    if c.get("is_error"):
                        t["error"] = True
        text = _text(content).strip()
        if not text or not text.replace("[tool result]", "").strip():   # results only (one per parallel call)
            continue
        if len(text) > max_chars:
            text = text[:max_chars] + " …"
        turn = {"role": kind, "text": scrub(text), "ts": rec.get("timestamp")}
        if tools and isinstance(content, list):
            uses = [c for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]
            if uses:
                turn["tools"] = []
                t0 = _ts(rec)
                for c in uses:
                    t = {"name": str(c.get("name", "?"))[:80], "arg": tool_arg(str(c.get("name", "")), c.get("input"))}
                    turn["tools"].append(t)
                    if isinstance(c.get("id"), str):
                        if t0 is not None:
                            t["_t0"] = t0
                        calls[c["id"]] = t
        if not before or total < before:
            out.append(turn)
        total += 1
    for t in calls.values():   # no result (yet): the call runs or was interrupted
        t.pop("_t0", None)
    if page:
        end = min(before, total) if before else total
        return {"turns": list(out), "total": total, "offset": end - len(out), "has_more": end > len(out)}
    return out[-max(1, min(int(turns), max_turns)):]


def codex_digest(cfg_dir: str, session_id: str | None, turns: int = 400, *, before: int = 0, page: bool = False,
                 files: dict[str, str] | None = None) -> list[dict] | dict:
    """Visible messages from this Codex rollout; ignore duplicate events and injected context."""
    rel = files.get(session_id) if files is not None else session_file(cfg_dir, session_id, "codex")
    if not rel:
        return {"turns": [], "total": 0, "offset": 0, "has_more": False} if page else []
    out = deque(maxlen=max(1, min(int(turns), 2000)))
    total = 0
    try:
        for _, rec in iter_records(cfg_dir, rel):
            row = readable_record(rec, session_id, "codex") if rec else None
            if row:
                text = row["text"]
                if not before or total < before:
                    out.append({"role": row["role"], "text": text[:CONVERSATION_CHARS] + " …" if len(text) > CONVERSATION_CHARS else text,
                                "ts": rec.get("timestamp")})
                total += 1
    except OSError:
        pass
    if page:
        end = min(before, total) if before else total
        return {"turns": list(out), "total": total, "offset": end - len(out), "has_more": end > len(out)}
    return list(out)


def usage(cfg_dir: str, session_id: str | None, *, files: dict[str, str] | None = None) -> dict:
    """Token totals of the transcript's assistant messages (Claude Code records `usage` on each;
    a message split over several records repeats it, so each message id counts once)."""
    tot = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "messages": 0}
    seen = set()
    for rec in _records(cfg_dir, session_id, files=files):
        msg = rec.get("message") or {}
        if rec.get("type") != "assistant" or not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
            continue
        mid = msg.get("id")
        if mid and mid in seen:
            continue
        seen.add(mid)
        u = msg["usage"]
        for k, src in (("input", "input_tokens"), ("output", "output_tokens"),
                       ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
            v = u.get(src)
            if isinstance(v, int):
                tot[k] += v
        tot["messages"] += 1
    return tot


def usage_between(cfg_dir: str, session_id: str | None, start: float, end: float, agent: str = "claude") -> dict | None:
    """Tokens of the main conversation's answers written between two times: {input, output, cache_read, cache_write,
    models}. None = not known (no transcript, or no answer with usage in it) - never a zero. Subagents keep
    transcripts of their own and are not counted."""
    from datetime import datetime
    rel = session_file(cfg_dir, session_id, agent) if session_id else None
    if not rel:
        return None

    def at(rec) -> float:
        try:
            return datetime.fromisoformat(str(rec.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError, OverflowError):
            return -1.0

    def count(row, name) -> int:
        v = row.get(name)
        return v if type(v) is int and v > 0 else 0
    tot, models, seen, hit = dict(input=0, output=0, cache_read=0, cache_write=0), [], set(), False
    before = dict(tot)   # Codex counts up: what it had reached before the window
    try:
        for _, rec in iter_records(cfg_dir, rel):
            if rec is None:
                continue
            inside = start <= at(rec) <= end
            if agent == "codex":
                payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                if rec.get("type") == "turn_context" and inside and isinstance(payload.get("model"), str):
                    models.append(payload["model"])
                info = payload.get("info") if rec.get("type") == "event_msg" and payload.get("type") == "token_count" else None
                u = info.get("total_token_usage") if isinstance(info, dict) else None
                if not isinstance(u, dict):
                    continue
                cached = min(count(u, "cached_input_tokens"), count(u, "input_tokens"))
                now = dict(input=count(u, "input_tokens") - cached, output=count(u, "output_tokens"), cache_read=cached, cache_write=0)
                if inside:
                    hit = True
                    for k in tot:
                        tot[k] += max(0, now[k] - before[k])
                before = {k: max(before[k], now[k]) for k in now}
                continue
            msg = rec.get("message")
            if not inside or rec.get("type") != "assistant" or not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
                continue
            if msg.get("id") and msg["id"] in seen:
                continue
            seen.add(msg.get("id"))
            hit = True
            if isinstance(msg.get("model"), str):
                models.append(msg["model"])
            for k, src in (("input", "input_tokens"), ("output", "output_tokens"),
                           ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
                tot[k] += count(msg["usage"], src)
    except OSError:
        return None
    return dict(tot, models=sorted({common.scrub(common.no_bidi(m))[:100] for m in models})[:5]) if hit else None


def usage_by_day(cfg_dir: str, session_id: str | None, seen: set, agent: str = "claude") -> dict:
    """{local date: token row} of the transcript's assistant messages; `seen` (message ids,
    shared across transcripts - a resumed conversation repeats them) keeps each once."""
    from datetime import datetime
    days: dict[str, dict] = {}
    if agent == 'codex':
        rel = session_file(cfg_dir, session_id, agent) if session_id else None
        if not rel:
            return days
        previous = dict(input=0, output=0, cache_read=0, cache_write=0)
        try:
            for _, rec in iter_records(cfg_dir, rel):
                if not isinstance(rec, dict) or rec.get('type') != 'event_msg':
                    continue
                payload = rec.get('payload')
                if not isinstance(payload, dict) or payload.get('type') != 'token_count':
                    continue
                info = payload.get('info')
                usage = info.get('total_token_usage') if isinstance(info, dict) else None
                if not isinstance(usage, dict):
                    continue
                try:
                    day = datetime.fromisoformat(str(rec.get('timestamp')).replace('Z', '+00:00')).astimezone().date().isoformat()
                except (ValueError, TypeError, OverflowError):
                    continue
                def count(name):
                    value = usage.get(name, 0)
                    return value if type(value) is int and value > 0 else 0
                cached = min(count('cached_input_tokens'), count('input_tokens'))
                # Codex includes cached input in input_tokens. Our common totals
                # keep it separate, as Claude does; reasoning is part of output.
                current = dict(input=count('input_tokens') - cached, output=count('output_tokens'),
                               cache_read=cached, cache_write=0)
                identity = ('codex', session_id, tuple(current.values()))
                delta = {name: max(0, value - previous[name]) for name, value in current.items()}
                previous = {name: max(previous[name], value) for name, value in current.items()}
                if identity in seen or not any(delta.values()):
                    continue
                seen.add(identity)
                row = days.setdefault(day, dict(input=0, output=0, cache_read=0, cache_write=0))
                for name, value in delta.items():
                    row[name] += value
        except OSError:
            pass
        return days
    for rec in _records(cfg_dir, session_id):
        msg = rec.get("message") or {}
        if rec.get("type") != "assistant" or not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
            continue
        mid = msg.get("id")
        if mid:
            if mid in seen:
                continue
            seen.add(mid)
        try:
            # "…Z": Python 3.10 (Ubuntu 22.04) reads no Z suffix
            day = datetime.fromisoformat(str(rec.get("timestamp")).replace("Z", "+00:00")).astimezone().date().isoformat()
        except (ValueError, TypeError, OverflowError):
            continue
        row = days.setdefault(day, {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0})
        u = msg["usage"]
        for k, src in (("input", "input_tokens"), ("output", "output_tokens"),
                       ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
            v = u.get(src)
            if isinstance(v, int) and v > 0:
                row[k] += v
    return days
