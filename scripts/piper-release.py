#!/usr/bin/env python3
"""piper-release.py - one release run of .github/workflows/release.yml (daily, or the button in GitHub Actions).

  core     CHANGELOG's *Unreleased* entries become `## X.Y.Z (date)` in a commit on a release branch; when `ci` is
           green there, main moves to exactly that commit, the GitHub release creates its `vX.Y.Z` tag and the phone
           client is deployed from it. Nothing under *Unreleased* = nothing to release. A version heading that main
           already has without a tag (written by hand for 0.2.0, or left by an interrupted run) is released as is.
  desktop  a `desktop-vX.Y.Z` tag when something the desktop app ships changed since its last published release:
           build to a draft, install it on every platform, publish (desktop-release.yml), check the update manifest.

The `vX.Y.Z` tag IS the deployment: installations that follow releases take the highest one by themselves and there
is no way back but a higher version. So the tag comes last, and --dry-run (prints, changes nothing) is the only way
to try this out. Events made with the workflow's own token start no other workflow except through
workflow_dispatch, hence every follow-up is dispatched here and waited for.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

REPO = os.environ.get("GITHUB_REPOSITORY", "Kamest/Piper")
MANIFEST = "https://kamest.github.io/Piper/desktop/latest.json"
CORE_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
DESKTOP_TAG = re.compile(r"desktop-v(\d+)\.(\d+)\.(\d+)")
HEADING = re.compile(r"^## (\d+)\.(\d+)\.(\d+)\b.*$", re.M)
UNRELEASED = "## Unreleased\n"
REQUIRED = ["build-check", "unit"]   # the jobs of ci.yml that main's ruleset requires
NOTES_LIMIT = 60000   # GitHub refuses a release body over 125 000 characters
# what the desktop app ships: its own sources and the core files desktop/build/prepare.mjs copies
DESKTOP_PATHS = ["desktop", "install.sh", "piper/extfind.py", "piper/web/restart.css", "piper/web/dist/restartview.js",
                 "piper/web/dist/text.js", ":(exclude)desktop/test", ":(exclude)desktop/design", ":(exclude)desktop/*.md"]


class ReleaseError(Exception):
    pass


def text(version: tuple) -> str:
    return "%d.%d.%d" % version


def newest(tags: list[str], pattern: re.Pattern) -> tuple | None:
    found = [tuple(map(int, m.groups())) for m in map(pattern.fullmatch, tags) if m]
    return max(found) if found else None


def core_plan(changelog: str, tags: list[str], today: str) -> dict | None:
    """{"version", "changelog", "commit"} of the next core release, None when there is nothing to release."""
    start = changelog.find("\n" + UNRELEASED) + 1
    if not start:
        raise ReleaseError("CHANGELOG.md has no '## Unreleased' heading")
    body = start + len(UNRELEASED)
    following = re.compile(r"^## ", re.M).search(changelog, body)
    end = following.start() if following else len(changelog)
    tagged = newest(tags, CORE_TAG) or (0, 0, 0)
    headings = [tuple(map(int, m.groups())) for m in HEADING.finditer(changelog)]
    written = max(headings, default=(0, 0, 0))
    if changelog[body:end].strip():
        last = max(tagged, written)
        version = (last[0], last[1], last[2] + 1)
        heading = "%s\n## %s (%s)\n" % (UNRELEASED, text(version), today)
        return {"version": version, "changelog": changelog[:start] + heading + changelog[body:], "commit": True}
    if written > tagged:
        return {"version": written, "changelog": changelog, "commit": False}
    return None


def notes(changelog: str, version: tuple, tagged: tuple, ptyhost_changed: bool) -> str:
    """The release text: every CHANGELOG section newer than the last tag, and how to install it."""
    marks = list(HEADING.finditer(changelog))
    parts = []
    for i, m in enumerate(marks):
        if tuple(map(int, m.groups())) > tagged:
            parts.append(changelog[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(changelog)].strip())
    body = "\n\n".join(p for p in parts if p)
    if len(body) > NOTES_LIMIT:
        body = body[:NOTES_LIMIT].rsplit("\n", 1)[0] + "\n\n(shortened)"
    install = ("**ptyhost changed**: `task piper:restart` installs the update and keeps running sessions, which stay on "
               "the old ptyhost. To replace it, run `task piper:stop -- all` and `task piper:open` once; that ends "
               "every running session." if ptyhost_changed else
               "ptyhost did not change: `task piper:restart` installs the update and keeps running sessions.")
    return "%s\n\n%s\n\nSee the [changelog](https://github.com/%s/blob/v%s/CHANGELOG.md) for all changes.\n" % (
        body, install, REPO, text(version))


def desktop_plan(tags: list[str], published: list[str], changed) -> tuple[str, bool] | None:
    """(tag, new) of the desktop release to make, None when the published one is current. `changed(tag)`: does main
    ship a different app than `tag`? A tag whose build or install test failed is built again until the app changes."""
    done = newest(published, DESKTOP_TAG)
    last = newest(tags, DESKTOP_TAG)
    if done and not changed("desktop-v" + text(done)):
        return None
    if last and (not done or last > done) and not changed("desktop-v" + text(last)):
        return "desktop-v" + text(last), False
    base = max(done or (0, 0, 0), last or (0, 0, 0))
    return "desktop-v" + text((base[0], base[1], base[2] + 1)), True


def sh(*argv: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(argv, capture_output=True, text=True)
    if check and r.returncode:
        raise ReleaseError("%s failed: %s" % (" ".join(argv[:3]), (r.stderr or r.stdout).strip()[-600:]))
    return r


def git(*args: str) -> str:
    return sh("git", *args).stdout.strip()


def runs(workflow: str, sha: str) -> set[int]:
    out = sh("gh", "run", "list", "-R", REPO, "--workflow", workflow, "--event", "workflow_dispatch", "--commit", sha,
             "--json", "databaseId").stdout
    return {r["databaseId"] for r in json.loads(out)}


def finish(run: int, sleep=time.sleep) -> str:
    """Wait for a run; its conclusion. GitHub not answering for a moment is not an answer."""
    misses = 0
    while True:
        r = sh("gh", "run", "view", str(run), "-R", REPO, "--json", "status,conclusion", check=False)
        if r.returncode:
            misses += 1
            if misses >= 10:
                raise ReleaseError("run %d cannot be read: %s" % (run, r.stderr.strip()[-300:]))
        else:
            misses = 0
            state = json.loads(r.stdout)
            if state["status"] == "completed":
                return state["conclusion"]
        sleep(30)


def dispatch(workflow: str, ref: str, sha: str, *inputs: str, reruns: int = 1, sleep=time.sleep) -> None:
    """Start `workflow` on `ref` and wait for success. Failed jobs run again `reruns` times: hosted macOS runners are
    regularly cancelled before they start, and package mirrors refuse a download now and then."""
    before = runs(workflow, sha)
    sh("gh", "workflow", "run", workflow, "-R", REPO, "--ref", ref, *[a for i in inputs for a in ("-f", i)])
    for _ in range(24):
        sleep(5)
        new = runs(workflow, sha) - before
        if new:
            break
    else:
        raise ReleaseError("%s did not start on %s" % (workflow, ref))
    run = max(new)
    url = "https://github.com/%s/actions/runs/%d" % (REPO, run)
    print("%s on %s: %s" % (workflow, ref, url), flush=True)
    conclusion = finish(run, sleep)
    while conclusion != "success" and reruns:
        reruns -= 1
        print("%s ended as %s, running its failed jobs again" % (workflow, conclusion), flush=True)
        sh("gh", "run", "rerun", str(run), "-R", REPO, "--failed")
        sleep(30)   # until the run stops reporting the finished attempt
        conclusion = finish(run, sleep)
    if conclusion != "success":
        raise ReleaseError("%s on %s ended as %s: %s" % (workflow, ref, conclusion, url))


def fetch() -> str:
    git("fetch", "--quiet", "--tags", "origin", "+refs/heads/main:refs/remotes/origin/main")
    return git("rev-parse", "origin/main")


def core(dry: bool, today: str) -> None:
    for _ in range(3):
        base = fetch()
        tags = git("tag", "--list", "v*").split()
        plan = core_plan(sh("git", "show", base + ":CHANGELOG.md").stdout, tags, today)
        if not plan:
            last = newest(tags, CORE_TAG)
            if last and git("diff", "--name-only", "v" + text(last), base, "--", "piper"):
                # a merged change without its entry, or with the entry merged into a section already released
                raise ReleaseError("piper/ changed since v%s but Unreleased is empty: add the change there, "
                                   "or it never ships" % text(last))
            print("core: nothing under Unreleased, no release")
            return
        version, tagged = plan["version"], newest(tags, CORE_TAG) or (0, 0, 0)
        tag = "v" + text(version)
        pty = bool(tagged != (0, 0, 0) and git("diff", "--name-only", "v" + text(tagged), base, "--", "piper/ptyhost.py"))
        body = notes(plan["changelog"], version, tagged, pty)
        if dry:
            print("core: would release %s from %s\n\n%s" % (tag, base, body))
            return
        git("checkout", "--quiet", "--detach", base)
        if plan["commit"]:
            with open("CHANGELOG.md", "w", encoding="utf-8") as f:
                f.write(plan["changelog"])
            git("commit", "--quiet", "-m", "Prepare core " + text(version), "--", "CHANGELOG.md")
        sha, branch = git("rev-parse", "HEAD"), "release/" + tag
        git("push", "--quiet", "--force", "origin", "%s:refs/heads/%s" % (sha, branch))
        try:
            dispatch("ci.yml", branch, sha)
            # main's ruleset does not count the checks of a dispatched run (tried 2027-01-02), only commit statuses:
            # repeat the result of the run that just passed on this very commit
            for job in REQUIRED:
                sh("gh", "api", "-X", "POST", "repos/%s/statuses/%s" % (REPO, sha), "-f", "state=success",
                   "-f", "context=" + job, "-f", "description=Passed in the ci run of the release workflow")
            moved = sh("git", "push", "--quiet", "origin", sha + ":refs/heads/main", check=False)
        finally:
            sh("git", "push", "--quiet", "origin", "--delete", branch, check=False)
        if moved.returncode:
            if fetch() != base:
                print("core: main moved while ci ran, starting again", flush=True)
                continue
            raise ReleaseError("main did not take %s: %s" % (sha, moved.stderr.strip()[-600:]))
        sh("gh", "release", "create", tag, "-R", REPO, "--target", sha, "--title", "Piper " + text(version),
           "--notes", body, "--latest")
        print("core: released %s (%s)" % (tag, sha), flush=True)
        dispatch("mobile.yml", tag, sha, reruns=2)
        return
    raise ReleaseError("main kept moving; the next run releases it")


def manifest_tag() -> str:
    try:
        with urllib.request.urlopen(MANIFEST + "?t=%d" % time.time(), timeout=20) as r:
            return json.load(r).get("tag_name", "")
    except (OSError, ValueError):
        return ""


def desktop(dry: bool) -> None:
    sha = fetch()
    listed = json.loads(sh("gh", "release", "list", "-R", REPO, "-L", "500", "--json", "tagName,isDraft,isPrerelease").stdout)
    published = [r["tagName"] for r in listed if not r["isDraft"] and not r["isPrerelease"]]
    plan = desktop_plan(git("tag", "--list", "desktop-v*").split(), published,
                        lambda tag: bool(git("diff", "--name-only", tag, sha, "--", *DESKTOP_PATHS)))
    if not plan:
        print("desktop: the published app is current, no release")
        return
    tag, new = plan
    if dry:
        print("desktop: would %s %s from %s" % ("release" if new else "build again", tag, sha))
        return
    if new:
        git("tag", "-a", tag, "-m", "Piper desktop " + tag.removeprefix("desktop-v"), sha)
        git("push", "--quiet", "origin", "refs/tags/" + tag)
    sha = git("rev-parse", tag + "^{commit}")
    dispatch("desktop.yml", tag, sha, reruns=2)
    dispatch("desktop-release.yml", tag, sha, "tag=" + tag, reruns=2)
    for attempt in range(2):   # the Pages deploy fails now and then: once more by a fresh run
        for _ in range(20):
            if manifest_tag() == tag:
                print("desktop: released %s" % tag)
                return
            time.sleep(15)
        if not attempt:
            sh("gh", "workflow", "run", "pages.yml", "-R", REPO, "--ref", "main")
    raise ReleaseError("%s is published, but %s does not name it" % (tag, MANIFEST))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("what", choices=["core", "desktop"])
    p.add_argument("--dry-run", action="store_true", help="print what would be released, change nothing")
    a = p.parse_args()
    try:
        if a.what == "core":
            core(a.dry_run, datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"))
        else:
            desktop(a.dry_run)
    except ReleaseError as e:
        print("::error::%s" % str(e).replace("\n", " "))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
