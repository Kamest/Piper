"""Tracks: what runs now, and how far a track's branch is as git and the forge say it.

Module `tracks`. An agent names the branch of its track once (tracks.py, `track` op `branch`); everything here is read
from the repository and from GitLab or GitHub, so a commit, a push, a merge or a red pipeline is never the agent's word.
Nothing is stored and no thread stays: it is read when the open view asks for it (GET /api/tracks/work), the forge at
most once a FORGE_TTL for a branch. As in the Git window, only verified checkouts are read.
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import common
import digest
import features
import github
import gitlab
import gitops
import tracks

FORGE_TTL = 60.0
BRANCHES_MAX = 30   # named branches, and another such limit shared by loose worktrees and branches
RUNNING_MAX = 20   # per session
AGENT_BYTES = 64 << 10   # at each end of a subagent transcript
RECENT = 30 * 86400
WORKERS = 4
UNREADABLE = (gitops.GitError, ValueError, KeyError, OSError)
TAG = re.compile(r"\[(t[0-9]+)\]")


class TrackWork:
    """Mixin of sessions.Manager."""

    _track_forge: dict = {}   # (repo, project, modules, branch) -> (time, answer); only replaced, never changed

    def _track_project(self, repo: str, key: str) -> dict | None:
        """A project key displayed with this log may now name another checkout."""
        try:
            p = self.gui_project(key)
        except KeyError:
            return None
        rec = self._tracks_roots().get(os.path.realpath(p["path"]))
        return p if isinstance(rec, dict) and rec.get("common") and tracks.repo_id(rec["common"]) == repo else None

    def tracks_work(self, repo: str) -> dict:
        """Activity and branch facts for one shown repository. KeyError: not shown."""
        shown = self._tracks_shown_repo(repo)
        out = {"repo": repo, "branches": {}, "loose": [], "more": 0, "error": "", "forge_error": ""}
        git = project = None
        try:
            if shown["project"]:
                project = self._track_project(repo, shown["project"])
            if project:
                git = self._git_branches(project)
        except UNREADABLE as e:
            out["error"] = str(e)[:300]
        opened = [t for t in tracks.by_age(shown["state"]["tracks"]) if t["state"] == "open"]
        out["running"], out["running_more"] = self._track_running(shown["state"], opened, git["worktrees"] if git else [])
        if git is None:
            return out
        named = list(dict.fromkeys(t["branch"] for t in opened if t["branch"]))
        local = {b["name"]: b for b in git["local"]}
        trees = {w["branch"]: w for w in git["worktrees"] if w["branch"]}
        try:
            loose = _loose(git, local, trees, set(named))
        except UNREADABLE as e:
            out["error"] = str(e)[:300]
            loose = [(w["branch"], w) for w in _loose_trees(git, set(named))]
        out["more"] = max(0, len(named) - BRANCHES_MAX) + max(0, len(loose) - BRANCHES_MAX)
        named, loose = named[:BRANCHES_MAX], loose[:BRANCHES_MAX]
        remotes = bool(git["remote"])
        skip = tracks.skipped()
        kept = {s.id for s in list(self.sessions.values()) if skip is not None and s.project.partition("@")[0] not in skip}
        with ThreadPoolExecutor(WORKERS) as pool:
            def row(branch: str, w: dict | None) -> dict:
                known = branch in local
                return {"found": known or not branch, "worktree": _name(w), "main": bool(w and w["main"]),
                        "sessions": [sid for sid in w["sessions"] if sid in kept] if w else [],
                        "gone": bool(known and local[branch]["gone"]),
                        "dirty": pool.submit(self._track_dirty, w),
                        "only_here": pool.submit(_only_here, git["root"], branch) if known and remotes else None}
            rows = {b: row(b, trees.get(b)) for b in named}
            forge = {b: pool.submit(self._track_forge_row, repo, project, b) for b in named}
            out["loose"] = [dict(_done(row(branch, w)), branch=branch) for branch, w in loose]
            for b in named:
                answer = forge[b].result()
                out["forge_error"] = out["forge_error"] or answer["error"]
                out["branches"][b] = dict(_done(rows[b]), pr=answer["pr"], ci=answer["ci"])
        return out

    def _track_running(self, state: dict, opened: list[dict], worktrees: list[dict]) -> tuple[list[dict], int]:
        sessions = dict.fromkeys(t["session"] for t in opened)
        sessions.update(dict.fromkeys(p["session"] for p in state["points"].values() if p["state"] in tracks.AWAITED))
        trees = sorted(worktrees, key=lambda w: len(w["path"]), reverse=True)
        now, out, more = time.time(), [], 0
        for sid in sessions:
            s = self.sessions.get(sid)
            if not s or s.hidden or s.state not in self.SANDBOX_STATES or s.state in self.PRE_SANDBOX_STATES or not self._tracks_keep(s):
                continue
            c = self._background_cache.get(sid, {})
            snapshot = c.get("running") if c.get("key", ())[:3] == (s.claude_src, s.claude_session, s.background_since) else None
            pending, background, finished = snapshot or ({}, {}, {})
            agents = list(s.subagents.items())
            tasks = list(s.background_tasks.items())
            foreground = [call for call in pending.values() if call["kind"] == "command" and call["since"] > 0
                          and now - call["since"] >= 30] if s.state == "working" and not s.idle else []
            more += max(0, len(agents) + len(tasks) + len(foreground) - RUNNING_MAX)
            rows, mine = [], {t["id"] for t in opened if t["session"] == sid}
            src = self._transcript_file(s.claude_src, s.claude_session) if agents and s.agent == "claude" and s.claude_session else None
            for ident, kind in agents[:RUNNING_MAX]:
                desc, model, since, cwd = _agent(s.claude_src, src, ident)
                rows.append(("agent", desc, digest.run_text(kind) or "Agent", model, since, cwd, None))
            for ident, kind in tasks[:RUNNING_MAX - len(rows)]:
                detail, call = s.background_detail.get(ident, {}), background.get(ident, {})
                rows.append(("monitor" if kind == "monitor" else "command", call.get("label") or digest.run_text(detail.get("label")),
                             "Background command", "", call.get("since") or detail.get("since", 0), call.get("cwd", ""),
                             _usual(finished, call)))
            for call in foreground[:RUNNING_MAX - len(rows)]:
                rows.append(("command", call["label"], "Command", "", call["since"], call["cwd"], _usual(finished, call)))
            for kind, desc, fallback, model, since, cwd, usual in rows:
                track, label = _place(sid, desc, mine, cwd, trees, opened)
                out.append({"session": sid, "track": track, "kind": kind, "label": label or fallback,
                            "model": model, "since": since if 0 < since <= now else 0, "usual": usual})
        return out, more

    def _track_dirty(self, w: dict | None) -> int | None:
        """Files changed in the worktree and not committed; None: no worktree, or it cannot be read."""
        if not w or not w["key"]:
            return None
        try:
            top = self._top(self.gui_project(w["key"]))
            if top != w["path"]:
                return None
            gitops.refuse_exec_config(top)
            return len(gitops.file_status(top)["files"])
        except UNREADABLE:
            return None

    def _track_forge_row(self, repo: str, project: dict, branch: str) -> dict:
        """{pr, ci, error}: the newest pull / merge request of the branch, and its pipeline while nothing is merged."""
        key = (repo, project["key"], features.on("gitlab"), features.on("github"), branch)
        hit = self._track_forge.get(key)
        if hit and time.monotonic() - hit[0] < FORGE_TTL:
            return hit[1]
        out = {"pr": None, "ci": None, "error": ""}
        try:
            forge = self._track_forge_of(project)
            if forge:
                module, client, name, allowed = forge
                opts = {"forks": True} if module is github else {}
                pr = next(iter(module.branch_mrs(client, name, branch, allowed, **opts)), None)
                if pr:
                    out["pr"] = dict({k: pr.get(k) for k in ("iid", "title", "state", "web_url")}, forge=module.__name__)
                if not pr or pr["state"] == "opened":
                    ci = module.latest_pipeline(client, name, branch, allowed)
                    out["ci"] = ci and {k: ci.get(k) for k in ("status", "web_url", "sha")}
        except (*UNREADABLE, gitlab.GitLabError) as e:
            out["error"] = str(e)[:300]
        now = time.monotonic()
        kept = {k: v for k, v in list(self._track_forge.items()) if now - v[0] < FORGE_TTL}
        TrackWork._track_forge = {**kept, key: (now, out)}
        return out

    def _track_forge_of(self, p: dict) -> tuple | None:
        """(module, client, project on the forge, allowed), GitLab first as git_ci does; None: no forge or no login."""
        name, allowed = self._gl_pick(p)
        if name:
            token = gitlab.token()
            return (gitlab, gitlab.GitLab(self.gitlab_host(), token, opener=self.gitlab_opener), name, allowed) if token else None
        client, entry, allowed = self._gh_pick(p)
        return (github, client, github.split(entry)[1], allowed) if client and entry else None


def _usual(finished: dict, call: dict) -> list[float] | None:
    """[shortest, longest] of the earlier runs of exactly this command; None: fewer than two."""
    recent = [duration for _, duration in finished.get(call.get("hash"), ())]
    return [min(recent), max(recent)] if len(recent) >= 2 else None


def _place(sid: str, desc: str, mine: set[str], cwd: str, trees: list[dict], opened: list[dict]) -> tuple[str, str]:
    """(track, label): the track a tag in the description names, else the only one whose worktree the activity runs in."""
    tag = next((m[1] for m in TAG.finditer(desc) if m[1] in mine), "")
    if tag:
        return tag, " ".join(TAG.sub(lambda m: "" if m[1] in mine else m[0], desc).split())
    cwd = os.path.normpath(cwd) if cwd else ""
    branch = next((w["branch"] for w in trees if cwd == w["path"] or cwd.startswith(w["path"].rstrip("/") + "/")), "")
    if branch:
        matches = [t for t in opened if t["branch"] == branch]
        own = next((t for t in matches if t["session"] == sid), None)
        if own or len(matches) == 1:
            return (own or matches[0])["id"], desc
    return "", desc


def _agent(cfg: str, main: str | None, ident: str) -> tuple[str, str, float, str]:
    """(description, model, start, folder) of a subagent, from its own files; empty where they do not say."""
    if not main or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", ident):
        return "", "", 0, ""
    base = os.path.relpath(main.removesuffix(".jsonl"), cfg) + "/subagents/agent-" + ident
    desc = model = used = cwd = ""
    since = 0.0
    try:
        raw = common.safe_read(cfg, base + ".meta.json", 8193, single_link=True)
        meta = json.loads(raw) if len(raw) <= 8192 else None
        if isinstance(meta, dict):
            desc, model = digest.run_text(meta.get("description")), digest.run_text(meta.get("model"))
    except (OSError, ValueError, RecursionError):
        pass
    try:
        rel = base + ".jsonl"
        size = common.safe_size(cfg, rel)
        head = common.safe_read(cfg, rel, min(size, AGENT_BYTES), single_link=True)
        head = head.split(b"\n")
        if size > AGENT_BYTES:
            head.pop()
            tail = common.safe_read(cfg, rel, AGENT_BYTES + 1, size - AGENT_BYTES - 1, single_link=True).split(b"\n")[1:]
        else:
            tail = head
        since = next((at for rec in _json_lines(head) if (at := digest._record_ts(rec)) > 0), 0.0)
        for rec in _json_lines(reversed(tail)):
            msg = rec.get("message")
            used = used or (digest.run_text(msg.get("model")) if rec.get("type") == "assistant" and isinstance(msg, dict) else "")
            cwd = cwd or digest.record_cwd(rec)
            if used and cwd:
                break
    except (OSError, ValueError):
        pass
    return desc, used or model, since, cwd   # what it ran on; the start names it only roughly (`opus`)


def _json_lines(lines):
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            yield row


def _loose_trees(git: dict, named: set[str]) -> list[dict]:
    return [w for w in git["worktrees"] if not w["main"] and not w["prunable"] and w["branch"] not in named]


def _loose(git: dict, local: dict, trees: dict, named: set[str]) -> list[tuple[str, dict | None]]:
    """Worktrees and recent unmerged local branches that no open track names, newest first within each kind."""
    top, now = git["root"], time.time()
    dates = {name: _date(b["date"]) for name, b in local.items()}
    detached_dates = {}
    loose = _loose_trees(git, named)
    detached = list(dict.fromkeys(w["head"] for w in loose if not w["branch"] and re.fullmatch(r"[a-f0-9]{12}", w["head"])))
    if detached:
        for line in gitops._git(top, *gitops.VIEW, "show", "-s", "--abbrev=12", "--format=%h %ct", *detached, "--").splitlines():
            head, _, at = line.partition(" ")
            if at.isdecimal():
                detached_dates[head] = int(at)
    ordered = [(w["branch"], w) for w in sorted(loose, key=lambda w: dates.get(w["branch"], detached_dates.get(w["head"], 0)), reverse=True)]
    candidates = [b for b in local.values() if b["name"] not in named and b["name"] not in trees and not b["worktree"]
                  and now - RECENT <= dates[b["name"]] <= now]
    if not candidates:
        return ordered
    base, refs = _default_refs(git, local)
    merged = set()
    for ref in refs:
        merged.update(gitops._git(top, *gitops.VIEW, "for-each-ref", "--merged=" + ref, "--format=%(refname:strip=2)", "refs/heads").splitlines())
    if refs:
        ordered.extend((b["name"], None) for b in sorted(candidates, key=lambda b: dates[b["name"]], reverse=True)
                       if b["name"] != base and b["name"] not in merged)
    return ordered


def _default_refs(git: dict, local: dict) -> tuple[str, list[str]]:
    remote = {b["name"] for b in git["remote"]}
    names = dict.fromkeys(["origin", *(n.partition("/")[0] for n in sorted(remote))])
    for name in names:
        prefix = "refs/remotes/" + name + "/"
        ref = gitops._git(git["root"], "symbolic-ref", "-q", prefix + "HEAD", ok=(0, 1, 128)).strip()
        if ref.startswith(prefix):
            branch = ref[len(prefix):]
            refs = ([ref] if ref.removeprefix("refs/remotes/") in remote else []) + (["refs/heads/" + branch] if branch in local else [])
            if refs:
                return branch, refs
    main = next((w["branch"] for w in git["worktrees"] if w["main"]), "")
    branch = next((b for b in ("main", "master", main) if b in local or "origin/" + b in remote), "")
    return branch, (["refs/heads/" + branch] if branch in local else []) + \
        (["refs/remotes/origin/" + branch] if "origin/" + branch in remote else [])


def _date(value: str) -> float:
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, OSError, OverflowError):
        return 0


def _name(w: dict | None) -> str:
    return "" if not w or w["main"] else w["path"].rstrip("/").rpartition("/")[2]


def _only_here(top: str, branch: str) -> int | None:
    try:
        return gitops.only_here(top, branch)
    except UNREADABLE:
        return None


def _done(row: dict) -> dict:
    return {k: v.result() if hasattr(v, "result") else v for k, v in row.items()}
