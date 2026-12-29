"""Lines, the branches around the target: the test branch a finished line is merged into, and whether the target is known.

The test branch (a project's `deploy`, off by default). Once a line's merge request exists, gate G8 asks whether the
branch is to be merged into the test branch too (or the human agreed to it already at the push, lines.agree); the project's own pipeline then deploys it, the line does not watch
that. The merge is `gitlab.merge_into` / `github.merge_into`: through a merge request, of exactly the commit the gate
showed, and the line's branch stays - a change request goes on there. After it the line is done and waits for whoever
tests it. A conflict or a refusal of the forge comes back to G8 with the reason; nothing is resolved or forced here.

The target (`usual_targets`). A project without the setting "Target branch" takes the repository's default branch only
when the forge does not say that merged work mostly goes elsewhere; then the line waits before its first step.
"""
from __future__ import annotations

import time
from collections import Counter

import github
import gitlab
import gitops
from common import audit, scrub

MERGE_WAIT_S = 60      # the forge checks a new merge request by itself before it can be merged
MERGE_EVERY = 3.0
FEW_TARGETS = 3        # fewer merged merge requests elsewhere than this say nothing


def elsewhere(targets: list[str], default: str, deploy: str) -> str:
    """"" or where merged work goes instead of the default branch: `release 20, test 14, main 2`. A merge into the
    test branch is not where work ends, so it is not counted."""
    seen = Counter(t for t in targets if t != deploy)
    other = sum(n for t, n in seen.items() if t != default)
    if other < FEW_TARGETS or other <= seen[default]:
        return ""
    return ", ".join("%s %d" % x for x in seen.most_common(4))


class LineDeploy:
    """Manager mixin (before linerun.LineRunner in the bases)."""

    def _line_forge(self, run: dict) -> tuple | None:
        """(forge module, client, project, allowed) of the line's repository; None = it has no forge. Raises when
        there is one that piperd cannot ask."""
        p = self.gui_project(run["project"])
        glp, allowed = self._gl_pick(p)
        if glp:
            tok = gitlab.token()
            if not tok:
                raise ValueError("piperd has no GitLab token")
            return gitlab, gitlab.GitLab(self.gitlab_host(), tok, opener=self.gitlab_opener), glp, allowed
        gh, entry, gh_allowed = self._gh_pick(p)
        if not entry:
            return None
        if gh is None:
            raise ValueError("piperd has no GitHub login")
        return github, gh, github.split(entry)[1], gh_allowed

    # ------------------------------------------------------------ the target
    def _line_merged_targets(self, run: dict) -> list[str]:
        """Where the repository's newest merged merge requests went; [] = no forge, or it does not say."""
        try:
            f = self._line_forge(run)
            return f[0].merged_targets(*f[1:]) if f else []
        except (ValueError, gitlab.GitLabError, OSError):
            return []

    def _line_default_target(self, run: dict, target: str) -> dict:
        """The row of the first gate about a target nobody set; raises when the forge says that it is another one."""
        targets = self._line_merged_targets(run)
        other = elsewhere(targets, target, self._line_settings(run).get("deploy") or "")
        if other:
            raise ValueError("no target branch is set for this project and its merged merge requests mostly do not go to the "
                             "default branch %s (the last ones: %s): set Target branch in the project's Lines settings, then Resume" % (target, other))
        if 2 * targets.count(target) > len(targets):
            return {"text": "No target branch is set: the default branch %s is used, most of the merged merge requests went there" % target, "chips": ["BRANCH"]}
        return {"text": "No target branch is set: the default branch %s is used. Set Target branch in the project's Lines settings when it is another one" % target,
                "chips": ["UNVERIFIED"]}

    # ------------------------------------------------------------ the test branch
    def _line_deploy_refused(self, run: dict, top: str, to: str) -> str:
        """Why the line may not merge into this branch ("" = it may)."""
        if not to:
            return "the project has no test branch any more"
        if to != (self._line_settings(run).get("deploy") or ""):
            return "the project's test branch was changed after the gate showed it"
        target = self._line_target(run, top)
        main = {target, self.mr_draft(run["project"])["target"], "main", "master"} | set(gitops.main_lines()[len(gitops.MAIN_LINES):])
        if to in main or to == run.get("branch"):
            return "%s is not a test branch: work goes there through the line's own merge request only" % to
        if to == ((run.get("mr") and run.get("mr_draft")) or {}).get("target"):   # changed by hand at G7
            return "the line's own merge request goes to %s: that one is yours to merge" % to
        for k in ("protected_branches", "mr_target_protected"):
            if to in (self.policy.get(k) or []):
                return "%s is protected (policy %s)" % (to, k)
        return ""

    def _line_deploy_evidence(self, run: dict, top: str) -> tuple[list[dict], dict | None]:
        """(the rows of G8, what Continue approves: this commit into this branch)."""
        to, branch = run.get("deploy_to") or "", run.get("branch") or ""
        rows = [{"text": "%s → %s" % (branch, to), "chips": ["BRANCH"]}]
        why = self._line_deploy_refused(run, top, to)
        if why:
            rows.append({"text": why, "chips": ["REFUSED"]})
        stale = self._line_fetch(top)
        head = self._line_remote_head(top, branch)
        if stale:
            rows.append({"text": "The server did not answer: %s" % stale, "chips": ["UNVERIFIED"]})
        if not head:
            rows.append({"text": "The branch is not on the server", "chips": ["REFUSED"]})
            return rows, None
        rows.append({"text": "commit %s: %s" % (head[:10], scrub(gitops._git(top, "log", "-1", "--format=%s", head).strip())[:200]), "chips": ["COMMIT"]})
        wt = self._line_top(run)
        if (n := int(gitops._git(wt, "rev-list", "--count", "%s..HEAD" % head).strip() or 0)):
            rows.append({"text": "%d commit(s) here are not pushed and do not go to %s" % (n, to), "chips": ["UNVERIFIED"]})
        theirs = "refs/remotes/%s/%s" % (gitops.branch_remote(top, branch), to)
        if gitops.ref_exists(top, theirs):
            n = int(gitops._git(top, "rev-list", "--count", "%s..%s" % (theirs, head)).strip() or 0)
            rows.append({"text": "%d commit(s) are new for %s" % (n, to) if n else "%s has all of it already" % to, "chips": ["COMMIT"]})
        else:
            rows.append({"text": "%s is not on the server" % to, "chips": ["REFUSED"]})
        ci = next((s for s in reversed(run.get("steps") or []) if s.get("node") == "ci"), None)
        res = (ci or {}).get("result") or {}
        if (run.get("recheck") or {}).get("sent"):   # pushed by hand and only reviewed here: the line's last pipeline was of an older commit
            res = self._line_ci_now(run) or {"skipped": "it still runs"}
        rows.append({"text": "pipeline of the branch: %s" % (res.get("status") or "not verified (%s)" % (res.get("skipped") or "no result")),
                     "chips": ["OK"] if res.get("status") == "success" else ["FAILED"] if res.get("status") else ["UNVERIFIED"]})
        rows.append({"text": "The line's branch stays. What the merge starts (a pipeline, a deployment) is not watched by the line", "chips": []})
        return rows, {"head": head, "to": to}

    def _line_do_deploy(self, run: dict) -> dict:
        """The merge after G8. Repeatable: what is in the test branch already is not merged again."""
        import linerun   # noqa: PLC0415 - it imports this module's siblings
        shown = (linerun._approved(run, "G8").get("evidence") or {}).get("deploy") or {}
        if not shown.get("head") or not shown.get("to"):
            raise ValueError("the gate did not show what is merged - look at it again")
        to, head, branch = shown["to"], shown["head"], run["branch"]
        top = self._top(self.gui_project(run["project"]))
        if (why := self._line_deploy_refused(run, top, to)):
            raise ValueError(why)
        if (stale := self._line_fetch(top)):
            raise ValueError("the server did not answer: %s" % stale)
        remote = gitops.branch_remote(top, branch)
        if not gitops.ref_exists(top, "refs/remotes/%s/%s" % (remote, to)):
            raise ValueError("the test branch %s is not on the server" % to)
        done = {"to": to, "sha": head, "at": time.time()}
        if not int(gitops._git(top, "rev-list", "--count", "refs/remotes/%s/%s..%s" % (remote, to, head)).strip() or 0):
            return {"ok": True, "deployed": done, "already": True}   # also when piperd ended right after the merge
        if self._line_remote_head(top, branch) != head:
            raise ValueError("the branch %s changed on the server after the gate showed it - look at it again" % branch)
        self._line_agreed_still(run)
        forge = self._line_forge(run)
        if forge is None:
            raise ValueError("the project has no GitLab project or GitHub repository to merge on")
        until = time.monotonic() + MERGE_WAIT_S

        def wait() -> bool:
            return time.monotonic() < until and not self._stop_event.wait(MERGE_EVERY)
        mr = forge[0].merge_into(*forge[1:], branch, to, head, run["title"], "The line's work for a test on %s." % to, wait,
                                 own=(run.get("mr") or {}).get("iid"))
        audit({"event": "line-deploy", "line": run["id"], "branch": branch, "to": to, "head": head, "iid": mr.get("iid")})
        return {"ok": True, "deployed": dict(done, at=time.time(), mr={k: mr.get(k) for k in ("iid", "web_url")})}
