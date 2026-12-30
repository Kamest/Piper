"""Tracks: how far the work on a track's branch is, as git and the forge say it.

Module `tracks`. An agent names the branch of its track once (tracks.py, `track` op `branch`); everything here is read
from the repository and from GitLab or GitHub, so a commit, a push, a merge or a red pipeline is never the agent's word.
Nothing is stored and no thread stays: it is read when the open view asks for it (GET /api/tracks/work), the forge at
most once a FORGE_TTL for a branch. Checkouts are read the way the Git window does it (workbench.git_branches,
project_git_status): one that is not proven to belong to the project has no count of changed files.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import features
import github
import gitlab
import gitops
import tracks

FORGE_TTL = 60.0
BRANCHES_MAX = 30   # branches of open tracks that are looked at, and worktrees without a track
WORKERS = 4
UNREADABLE = (gitops.GitError, ValueError, KeyError, OSError)


class TrackWork:
    """Mixin of sessions.Manager."""

    _track_forge: dict = {}   # (project, modules, branch) -> (time, answer); only replaced, never changed

    def tracks_work(self, repo: str) -> dict:
        """{branches: {name: row}, loose: [worktrees no open track has], more, error, forge_error}. KeyError: not shown."""
        shown = self._tracks_shown_repo(repo)
        out = {"repo": repo, "branches": {}, "loose": [], "more": 0, "error": "", "forge_error": ""}
        if not shown["project"]:
            return out
        try:
            git = self.git_branches(shown["project"])
        except UNREADABLE as e:
            return dict(out, error=str(e)[:300])
        named = list(dict.fromkeys(t["branch"] for t in tracks.by_age(shown["state"]["tracks"]) if t["state"] == "open" and t["branch"]))
        local = {b["name"] for b in git["local"]}
        trees = {w["branch"]: w for w in git["worktrees"] if w["branch"]}
        loose = [w for w in git["worktrees"] if not w["main"] and not w["prunable"] and w["branch"] not in named]
        out["more"] = max(0, len(named) - BRANCHES_MAX) + max(0, len(loose) - BRANCHES_MAX)
        named, loose = named[:BRANCHES_MAX], loose[:BRANCHES_MAX]
        remotes = bool(git["remote"])
        with ThreadPoolExecutor(WORKERS) as pool:
            def row(branch: str, w: dict | None) -> dict:
                known = branch in local
                return {"found": known or not branch, "worktree": _name(w), "main": bool(w and w["main"]), "sessions": w["sessions"] if w else [],
                        "dirty": pool.submit(self._track_dirty, w),
                        "only_here": pool.submit(_only_here, git["root"], branch) if known and remotes else None}
            rows = {b: row(b, trees.get(b)) for b in named}
            forge = {b: pool.submit(self._track_forge_row, shown["project"], b) for b in named}
            out["loose"] = [dict(_done(row(w["branch"], w)), branch=w["branch"]) for w in loose]
            for b in named:
                answer = forge[b].result()
                out["forge_error"] = out["forge_error"] or answer["error"]
                out["branches"][b] = dict(_done(rows[b]), pr=answer["pr"], ci=answer["ci"])
        return out

    def _track_dirty(self, w: dict | None) -> int | None:
        """Files changed in the worktree and not committed; None: no worktree, or it cannot be read."""
        if not w or not w["key"]:
            return None
        try:
            return len(self.project_git_status(w["key"])["files"])
        except UNREADABLE:
            return None

    def _track_forge_row(self, project: str, branch: str) -> dict:
        """{pr, ci, error}: the newest pull / merge request of the branch, and its pipeline while nothing is merged."""
        key = (project, features.on("gitlab"), features.on("github"), branch)
        hit = self._track_forge.get(key)
        if hit and time.monotonic() - hit[0] < FORGE_TTL:
            return hit[1]
        out = {"pr": None, "ci": None, "error": ""}
        try:
            forge = self._track_forge_of(project)
            if forge:
                module, client, name, allowed = forge
                pr = next(iter(module.branch_mrs(client, name, branch, allowed)), None)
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

    def _track_forge_of(self, project: str) -> tuple | None:
        """(module, client, project on the forge, allowed), GitLab first as git_ci does; None: no forge or no login."""
        p = self.gui_project(project)
        name, allowed = self._gl_pick(p)
        if name:
            token = gitlab.token()
            return (gitlab, gitlab.GitLab(self.gitlab_host(), token, opener=self.gitlab_opener), name, allowed) if token else None
        client, entry, allowed = self._gh_pick(p)
        return (github, client, github.split(entry)[1], allowed) if client and entry else None


def _name(w: dict | None) -> str:
    return "" if not w or w["main"] else w["path"].rstrip("/").rpartition("/")[2]


def _only_here(top: str, branch: str) -> int | None:
    try:
        return gitops.only_here(top, branch)
    except UNREADABLE:
        return None


def _done(row: dict) -> dict:
    return {k: v.result() if hasattr(v, "result") else v for k, v in row.items()}
