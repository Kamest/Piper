"""scripts/piper-release.py and release.yml: what a daily run releases, in which order, and that a tag comes last."""
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _env  # noqa: F401  (require the isolated OS test sandbox)

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("piper_release", ROOT / "scripts/piper-release.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)

HEAD = "# Changelog\n\nAbout.\n\n"
OLD = "## 0.1.77 (2027-01-02)\n\n- Old.\n\n## 0.1.76 (2027-01-01)\n\n- Older.\n"
TAGS = ["v0.1.9", "v0.1.77", "v0.1.76", "desktop-v0.1.25", "v0.1.78-rc1"]


class CorePlanTest(unittest.TestCase):
    def test_unreleased_entries_become_the_next_version(self):
        p = R.core_plan(HEAD + "## Unreleased\n\n- New.\n\n" + OLD, TAGS, "2027-01-03")
        self.assertEqual((p["version"], p["commit"]), ((0, 1, 78), True))
        self.assertEqual(p["changelog"], HEAD + "## Unreleased\n\n## 0.1.78 (2027-01-03)\n\n- New.\n\n" + OLD)
        # the result has nothing left to release once it is tagged
        self.assertIsNone(R.core_plan(p["changelog"], TAGS + ["v0.1.78"], "2027-01-04"))

    def test_nothing_unreleased_is_no_release(self):
        self.assertIsNone(R.core_plan(HEAD + "## Unreleased\n\n" + OLD, TAGS, "2027-01-03"))

    def test_an_untagged_heading_is_released_as_written(self):
        changelog = HEAD + "## Unreleased\n\n## 0.2.0 (2027-01-03)\n\n- Big.\n\n" + OLD
        p = R.core_plan(changelog, TAGS, "2027-01-04")
        self.assertEqual(p, {"version": (0, 2, 0), "changelog": changelog, "commit": False})

    def test_an_interrupted_release_followed_by_a_merge_keeps_both_texts(self):
        changelog = HEAD + "## Unreleased\n\n- Later.\n\n## 0.1.78 (2027-01-03)\n\n- Lost.\n\n" + OLD
        p = R.core_plan(changelog, TAGS, "2027-01-04")
        self.assertEqual(p["version"], (0, 1, 79))
        body = R.notes(p["changelog"], p["version"], (0, 1, 77), False)
        self.assertIn("- Later.\n\n- Lost.\n\nptyhost did not change", body)
        self.assertNotIn("Old", body)

    def test_a_missing_heading_fails(self):
        with self.assertRaises(R.ReleaseError):
            R.core_plan(HEAD + OLD, TAGS, "2027-01-03")

    def test_the_real_changelog_has_a_plan_or_nothing(self):
        text = (ROOT / "CHANGELOG.md").read_text()
        newest = max(tuple(map(int, m.groups())) for m in R.HEADING.finditer(text))
        p = R.core_plan(text, ["v" + R.text(newest)], "2027-01-03")
        if p:
            self.assertEqual(p["version"], (*newest[:2], newest[2] + 1))

    def test_notes_say_when_ptyhost_changed_and_stay_under_the_limit(self):
        long = HEAD + "## Unreleased\n\n## 0.1.78 (2027-01-03)\n\n" + "- line\n" * 20000 + "\n" + OLD
        body = R.notes(long, (0, 1, 78), (0, 1, 77), True)
        self.assertLess(len(body), R.NOTES_LIMIT + 1000)
        self.assertIn("(shortened)", body)
        self.assertIn("**ptyhost changed**", body)
        self.assertIn("/blob/v0.1.78/CHANGELOG.md", body)


class DesktopPlanTest(unittest.TestCase):
    TAGS = ["desktop-v0.1.9", "desktop-v0.1.25", "v0.1.77"]

    def test_unchanged_app_is_no_release(self):
        self.assertIsNone(R.desktop_plan(self.TAGS, ["desktop-v0.1.25"], lambda t: False))

    def test_changed_app_gets_the_next_version(self):
        self.assertEqual(R.desktop_plan(self.TAGS, ["desktop-v0.1.25"], lambda t: True), ("desktop-v0.1.26", True))

    def test_a_failed_tag_is_built_again_until_the_app_changes(self):
        tags = self.TAGS + ["desktop-v0.1.26"]
        self.assertEqual(R.desktop_plan(tags, ["desktop-v0.1.25"], lambda t: t == "desktop-v0.1.25"),
                         ("desktop-v0.1.26", False))
        self.assertEqual(R.desktop_plan(tags, ["desktop-v0.1.25"], lambda t: True), ("desktop-v0.1.27", True))


class CoreRunTest(unittest.TestCase):
    """The whole core run against a real bare origin; only GitHub's side (gh) is replaced."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        self.origin, self.work = Path(tmp.name, "origin.git"), Path(tmp.name, "work")
        self.run_git(tmp.name, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.run_git(tmp.name, "clone", "-q", str(self.origin), str(self.work))
        os.chdir(self.work)
        for k, v in (("user.name", "T"), ("user.email", "t@example.invalid")):
            self.git("config", k, v)
        self.git("checkout", "-q", "-b", "main")
        self.commit(HEAD + "## Unreleased\n\n" + OLD)
        self.git("tag", "v0.1.77")
        self.commit(HEAD + "## Unreleased\n\n- New.\n\n" + OLD)
        self.git("push", "-q", "origin", "main", "--tags")
        self.events = []
        real = R.sh

        def sh(*argv, check=True):
            if argv[0] != "gh":
                return real(*argv, check=check)
            if argv[1] == "api":
                sha = argv[4].rsplit("/", 1)[1]
                self.assertIn("state=success", argv)
                self.assertNotEqual(self.run_git(self.origin, "rev-parse", "main"), sha, "statuses come before main")
                self.events.append(("status", argv[argv.index("state=success") + 2], sha))
            else:
                self.events.append(argv[1:3] + (argv[argv.index("--target") + 1],))
            return subprocess.CompletedProcess(argv, 0, "", "")
        for p in (mock.patch.object(R, "sh", sh), mock.patch.object(R, "dispatch", self.dispatch)):
            p.start()
            self.addCleanup(p.stop)
        self.on_ci = lambda: None

    def run_git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()

    def git(self, *args):
        return self.run_git(self.work, *args)

    def commit(self, text):
        (self.work / "CHANGELOG.md").write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def dispatch(self, workflow, ref, sha, *inputs, reruns=1):
        self.events.append((workflow, ref, sha))
        if workflow == "ci.yml":
            self.assertEqual(self.run_git(self.origin, "rev-parse", ref), sha)
            self.assertNotEqual(self.run_git(self.origin, "rev-parse", "main"), sha, "main moves only after ci")
            self.on_ci()

    def test_ci_then_main_then_release_then_phones_all_on_one_commit(self):
        R.core(False, "2027-01-03")
        sha = self.run_git(self.origin, "rev-parse", "main")
        self.assertEqual(self.events, [("ci.yml", "release/v0.1.78", sha), ("status", "context=build-check", sha),
                                       ("status", "context=unit", sha), ("release", "create", sha),
                                       ("mobile.yml", "v0.1.78", sha)])
        self.assertIn("## 0.1.78 (2027-01-03)\n\n- New.", self.run_git(self.origin, "show", "main:CHANGELOG.md"))
        self.assertEqual(self.run_git(self.origin, "branch", "--list", "release/*"), "")

    def test_red_ci_releases_nothing(self):
        before = self.run_git(self.origin, "rev-parse", "main")

        def red():
            raise R.ReleaseError("ci.yml ended as failure")
        self.on_ci = red
        with self.assertRaises(R.ReleaseError):
            R.core(False, "2027-01-03")
        self.assertEqual([e[0] for e in self.events], ["ci.yml"])
        self.assertEqual(self.run_git(self.origin, "rev-parse", "main"), before)
        self.assertEqual(self.run_git(self.origin, "branch", "--list", "release/*"), "")

    def test_a_merge_during_ci_starts_again_from_the_new_main(self):
        def merge():
            self.on_ci = lambda: None
            other = self.work.parent / "other"
            self.run_git(self.work.parent, "clone", "-q", str(self.origin), str(other))
            (other / "merged.txt").write_text("x")
            self.run_git(other, "add", "-A")
            self.run_git(other, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "merged")
            self.run_git(other, "push", "-q", "origin", "HEAD:main")
        self.on_ci = merge
        R.core(False, "2027-01-03")
        self.assertEqual([e[0] for e in self.events], ["ci.yml", "status", "status"] * 2 + ["release", "mobile.yml"])
        self.assertIn("merged.txt", self.run_git(self.origin, "ls-tree", "--name-only", "main"))

    def test_a_core_change_without_an_entry_fails_instead_of_never_shipping(self):
        R.core(False, "2027-01-03")   # the GitHub release would make the tag
        self.run_git(self.origin, "tag", "v0.1.78", "main")
        self.events.clear()
        R.core(False, "2027-01-04")
        self.assertEqual(self.events, [])
        self.git("checkout", "-q", "-B", "main", "origin/main")
        (self.work / "piper").mkdir()
        (self.work / "piper/x.py").write_text("x = 1\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "no entry")
        self.git("push", "-q", "origin", "main")
        with self.assertRaisesRegex(R.ReleaseError, "Unreleased is empty"):
            R.core(False, "2027-01-04")
        self.assertEqual(self.events, [])

    def test_dry_run_changes_nothing(self):
        before = self.run_git(self.origin, "for-each-ref")
        R.core(True, "2027-01-03")
        self.assertEqual(self.events, [])
        self.assertEqual(self.run_git(self.origin, "for-each-ref"), before)


class DispatchTest(unittest.TestCase):
    def gh(self, conclusions):
        calls, listed = [], iter([[1], [1], [1, 7]])

        def sh(*argv, check=True):
            calls.append(argv[1:3])
            out = ""
            if argv[1:3] == ("run", "list"):
                out = json.dumps([{"databaseId": i} for i in next(listed)])
            elif argv[1:3] == ("run", "view"):
                self.assertEqual(argv[3], "7", "only the run this dispatch started")
                out = json.dumps({"status": "completed", "conclusion": conclusions.pop(0)})
            return subprocess.CompletedProcess(argv, 0, out, "")
        return calls, mock.patch.object(R, "sh", sh)

    def test_a_cancelled_runner_is_run_again(self):
        calls, patch = self.gh(["cancelled", "success"])
        with patch:
            R.dispatch("desktop.yml", "desktop-v0.1.26", "abc", reruns=2, sleep=lambda s: None)
        self.assertEqual(calls.count(("run", "rerun")), 1)

    def test_a_lasting_failure_is_an_error(self):
        calls, patch = self.gh(["failure", "failure"])
        with patch, self.assertRaises(R.ReleaseError):
            R.dispatch("ci.yml", "release/v0.1.78", "abc", sleep=lambda s: None)
        self.assertEqual(calls.count(("run", "rerun")), 1)


class WorkflowTest(unittest.TestCase):
    def test_daily_or_by_hand_from_main_only_with_the_dispatched_workflows_ready(self):
        flows = ROOT / ".github/workflows"
        release = (flows / "release.yml").read_text()
        on = re.search(r"^on:\n((?:  .*\n)+)", release, re.M).group(1)
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["schedule", "workflow_dispatch"])
        self.assertIn("(github.ref == 'refs/heads/main' || inputs.dry_run)", release)
        self.assertIn("cancel-in-progress: false", release)
        self.assertNotIn("secrets.", release)
        self.assertIn("statuses: write", release)
        jobs = (flows / "ci.yml").read_text().split("\njobs:\n", 1)[1]
        self.assertEqual(re.findall(r"^  ([\w-]+):$", jobs, re.M), R.REQUIRED)
        for name in ("ci.yml", "mobile.yml", "desktop.yml", "desktop-release.yml", "pages.yml"):
            self.assertRegex((flows / name).read_text(), r"(?m)^  workflow_dispatch:", name)
        self.assertIn("'--clobber'", (flows / "desktop.yml").read_text())

    def test_desktop_paths_exist(self):
        for path in R.DESKTOP_PATHS:
            if not path.startswith(":"):
                self.assertTrue((ROOT / path).exists(), path)


if __name__ == "__main__":
    unittest.main()
