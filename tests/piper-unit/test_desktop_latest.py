"""scripts/desktop-latest.py: the Pages manifest the desktop app checks instead of the rate-limited GitHub API,
and the workflows that publish it."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _env  # noqa: F401  (require the isolated OS test sandbox)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "desktop-latest.py"
PAGE = "https://github.com/Kamest/Piper/releases/tag/"


def rel(tag, **extra):
    return {"tag_name": tag, "html_url": PAGE + tag, "draft": False, "prerelease": False, **extra}


def run(data):
    return subprocess.run([sys.executable, "-I", str(SCRIPT)], input=json.dumps(data), capture_output=True, text=True)


class DesktopLatestTest(unittest.TestCase):
    def test_guide_uses_the_readme_downloads_without_pinning_an_older_release(self):
        guide = (ROOT / "docs/GUIDE.md").read_text().split("## Desktop app\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("(../README.md#desktop-app)", guide)
        self.assertNotIn("releases/tag/desktop-v", guide)
        self.assertNotIn("releases/download/desktop-v", guide)
        desktop = (ROOT / "README.md").read_text().split("## Desktop app\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("(https://kamest.github.io/Piper/#desktop)", desktop)

    def test_newest_published_desktop_release_by_version(self):
        pages = [[rel("v0.9.0"), rel("desktop-v0.1.9"), rel("desktop-v0.1.10")],
                 [rel("desktop-v0.2.0", draft=True), rel("desktop-v0.3.0", prerelease=True),
                  rel("desktop-v0.1.2"), {**rel("desktop-v0.4.0"), "html_url": "https://example.com/x"},
                  rel("desktop-v0.5.0-beta")]]
        r = run(pages)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"tag_name": "desktop-v0.1.10", "html_url": PAGE + "desktop-v0.1.10"})
        self.assertEqual(json.loads(run(pages[0]).stdout)["tag_name"], "desktop-v0.1.10")   # one unpaged list

    def test_no_desktop_release_fails_instead_of_publishing_an_empty_manifest(self):
        for data in ([], [[rel("v0.1.0")]], {"message": "rate limited"}):
            r = run(data)
            self.assertEqual(r.returncode, 1, data)
            self.assertEqual(r.stdout, "")

    def test_pages_publishes_the_manifest_and_a_release_redeploys_pages(self):
        pages = (ROOT / ".github/workflows/pages.yml").read_text()
        self.assertIn("scripts/desktop-latest.py", pages)
        self.assertIn("_site/desktop/latest.json", pages)
        self.assertIn('node desktop/build/manifests.mjs --pages "$RUNNER_TEMP/releases.json" _site', pages)
        release = (ROOT / ".github/workflows/desktop-release.yml").read_text()
        self.assertIn("gh workflow run pages.yml", release)
        self.assertIn("actions: write", release)

    @unittest.skipUnless(shutil.which("node"), "the Pages download generator needs Node")
    def test_pages_links_match_published_assets_and_never_advance_on_partial_uploads(self):
        # Published asset names and versions from github.com/Kamest/Piper/releases/tag/desktop-v0.1.24.
        tag = "desktop-v0.1.24"
        download = "https://github.com/Kamest/Piper/releases/download/" + tag + "/"
        names = ["Piper-0.1.24-" + suffix for suffix in (
            "mac-arm64.dmg", "mac-x64.dmg", "win-x64.exe", "win-arm64.exe", "linux-x86_64.AppImage")]
        assets = [dict(name=name, state="uploaded", size=12, browser_download_url=download + name) for name in names]
        old = re.sub(r"(desktop-v|Piper-)\d+\.\d+\.\d+", r"\g<1>0.1.18", (ROOT / "site/index.html").read_text())
        old += "<p>Changelog for desktop-v0.1.9</p>"
        with tempfile.TemporaryDirectory() as work:
            dest = Path(work)
            (dest / "desktop").mkdir()
            index = dest / "index.html"
            source = dest / "releases.json"

            def build(files):
                releases = [[rel("desktop-v0.1.18")], [rel(tag, assets=files)]]
                source.write_text(json.dumps(releases))
                (dest / "desktop/latest.json").write_text(run(releases).stdout)
                index.write_text(old)
                return subprocess.run(["node", str(ROOT / "desktop/build/manifests.mjs"), "--pages",
                                       str(source), str(dest)], capture_output=True, text=True)

            result = build(assets)
            self.assertEqual(result.returncode, 0, result.stderr)
            page = index.read_text()
            self.assertNotIn("0.1.18", page)
            self.assertIn("Changelog for desktop-v0.1.9", page)
            self.assertIn(PAGE + tag, page)
            for name in names:
                # Windows Arm is selected at runtime by the browser.
                self.assertIn(name if "win-arm64" in name else download + name, page)
            for bad in (assets[:-1], [dict(assets[0], state="new"), *assets[1:]],
                        [dict(assets[0], browser_download_url="https://example.com/x"), *assets[1:]]):
                self.assertNotEqual(build(bad).returncode, 0)
                self.assertEqual(index.read_text(), old)


if __name__ == "__main__":
    unittest.main()
