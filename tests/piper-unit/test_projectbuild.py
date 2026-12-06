"""Approved Node builds use the session's visible snapshot and a disposable runner."""
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import unittest
from types import SimpleNamespace
from unittest import mock

import _env
import projectbuild
import sessions


IMAGE = "sha256:" + "1" * 64
NPM = {"scripts": {"build": "next build --turbopack"}}
PNPM = {**NPM, "packageManager": "pnpm@10.34.5"}


class ProjectBuildTest(unittest.TestCase):
    def setUp(self):
        self.manager = _env.manager(self)
        self.root = Path(_env.make_project(self._testMethodName, {
            "web/package.json": json.dumps(NPM),
            "web/package-lock.json": "{}",
            "web/.npmrc": "registry=https://registry.npmjs.org/\n_authToken=synthetic-secret\ninstall-links=true\n"
                          "legacy-peer-deps=true # lockfile layout\nproxy=https://example.com/\n",
            "web/.env": "SYNTHETIC=secret",
            "web/.env.local": "SYNTHETIC=secret",
            "web/readme.txt": "visible",
            "web/hidden.txt": "hidden",
        }))
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        self.session = sessions.Session(project="acme/shop", path=str(self.root), state="ready")
        self.addCleanup(_env.clear_sessions, self.manager)
        self.manager.sessions[self.session.id] = self.session

    def test_snapshot_contains_visible_edits_and_safe_registry_only(self):
        (self.root / "web/readme.txt").write_text("edited")
        (self.root / "web/new.ts").write_text("new")
        (self.root / "web/link.txt").symlink_to("hidden.txt")
        with (self.root / "large-unrelated.xml").open("wb") as file:
            file.truncate(projectbuild.MAX_FILE + 1)
        capture = io.BytesIO()
        plan, lock, registries = projectbuild.snapshot(
            str(self.root), ".", PurePosixPath("web"), lambda p: p.endswith("hidden.txt"), capture)
        self.assertEqual((plan.manager, plan.script, lock), ("npm", "next build --turbopack", b"{}"))
        self.assertEqual(registries, {"registry": projectbuild.REGISTRY})
        with tarfile.open(fileobj=capture) as archive:
            self.assertEqual(archive.extractfile("project/web/readme.txt").read(), b"edited")
            self.assertEqual(archive.extractfile("project/web/new.ts").read(), b"new")
            self.assertEqual(archive.extractfile("project/web/.npmrc").read(),
                             b"install-links=true\nlegacy-peer-deps=true\nregistry=https://registry.npmjs.org/\n")
            self.assertNotIn("project/large-unrelated.xml", archive.getnames())
            self.assertFalse(any(name.split("/")[-1] in {".git", ".env", ".env.local", "hidden.txt", "link.txt"}
                                 for name in archive.getnames()))

    def test_build_uses_one_card_with_hooks_and_the_approved_snapshot(self):
        manifest = {"scripts": {**NPM["scripts"], "prebuild": "node setup.js", "postbuild": "node verify.js"}}
        (self.root / "web/package.json").write_text(json.dumps(manifest))
        request = {"directory": "web", "reason": "Verify Next.js", "memory_gib": 6}

        def approve(kind, session, summary, payload, **kw):
            self.assertEqual(kind, "project_build")
            self.assertIs(session, self.session)
            self.assertTrue(payload["_force_approval"])
            self.assertEqual(payload["command"], "npm run build")
            self.assertEqual(payload["cwd"], str(self.root / "web"))
            self.assertIn("next build --turbopack", summary)
            self.assertIn("network", summary)
            self.assertIn("6 GiB", summary)
            self.assertEqual(payload["evidence"]["rows"], [
                {"chips": ["PREBUILD"], "text": "node setup.js"},
                {"chips": ["BUILD"], "text": "next build --turbopack"},
                {"chips": ["POSTBUILD"], "text": "node verify.js"},
                {"chips": ["BUILD MEMORY LIMIT"], "text": "6 GiB"},
            ])
            request["memory_gib"] = 8
            (self.root / "web/package.json").write_text('{"scripts":{"build":"changed after approval"}}')
            return True

        def execute(docker, image, source, cwd, plan, lock, provider, active, *, memory_gib):
            self.assertEqual(memory_gib, 6)
            with tarfile.open(fileobj=source) as archive:
                self.assertEqual(json.load(archive.extractfile("project/web/package.json")), manifest)
            self.assertEqual(plan.script, NPM["scripts"]["build"])
            return {"ok": True, "stage": "build"}

        with mock.patch.object(self.manager, "_turn_top", return_value=str(self.root)), \
                mock.patch.object(self.manager, "ask", side_effect=approve) as card, \
                mock.patch.object(projectbuild.shutil, "which", return_value="/usr/bin/docker"), \
                mock.patch.object(projectbuild, "local_docker", return_value=("/usr/bin/docker",)), \
                mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(
                    returncode=0, stdout=IMAGE.encode())), \
                mock.patch.object(projectbuild, "execute", side_effect=execute):
            self.assertTrue(self.manager.tool(self.session, "piper_build", request)["ok"])
        self.assertEqual(card.call_count, 1)

    def test_dispatch_selects_linked_worktree_and_fails_closed_when_missing(self):
        self.session.agent_wt = "feature"
        linked = SimpleNamespace(project="acme/shop@feature", path="/fixture/feature")
        with mock.patch.object(self.manager, "git_view", return_value=linked) as git_view, \
                mock.patch.object(sessions.projects, "find", return_value={"path": linked.path}), \
                mock.patch.object(self.manager, "hidden_for", return_value=lambda path: path == "session-secret"), \
                mock.patch.object(self.manager, "project_hidden", return_value=lambda path: path == "worktree-secret"), \
                mock.patch.object(projectbuild, "tool") as run:
            self.manager.tool(self.session, "piper_build", {"reason": "Verify"})
            git_view.assert_called_once_with(f"{self.session.id}~feature")
            self.assertIs(run.call_args.kwargs["view"], linked)
            hidden = run.call_args.kwargs["hidden"]
            self.assertTrue(hidden("session-secret"))
            self.assertTrue(hidden("worktree-secret"))
            self.assertFalse(hidden("source.js"))
            self.manager.tool(self.session, "piper_build", {"worktree": "", "reason": "Verify"})
            self.assertIs(run.call_args.kwargs["view"], self.session)
            git_view.side_effect = KeyError("removed")
            with self.assertRaisesRegex(ValueError, "no longer available"):
                self.manager.tool(self.session, "piper_build", {"reason": "Verify"})
            self.assertEqual(run.call_count, 2)

    def test_build_uses_registered_linked_checkout_bytes(self):
        def git(*args):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

        git("add", "--", "web/package.json", "web/package-lock.json")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.com", "commit", "-qm", "Node fixture")
        _env.register(self.session.project, str(self.root))
        self.assertEqual(self.manager.repo_top(str(self.root), record="start"), str(self.root.resolve()))
        linked = self.root / ".claude/worktrees/feature"
        git("worktree", "add", "-q", "--detach", str(linked))
        updated = {"scripts": {"build": "node linked-build.js"}}
        (linked / "web/package.json").write_text(json.dumps(updated))
        self.session.agent_wt = "feature"

        def collect(_docker, _image, source, *_, memory_gib):
            self.assertEqual(memory_gib, 3)
            with tarfile.open(fileobj=source) as archive:
                self.assertEqual(json.load(archive.extractfile("project/web/package.json")), updated)
            return {"ok": True, "stage": "build"}

        with mock.patch.object(self.manager, "ask", return_value=True) as approve, \
                mock.patch.object(projectbuild.shutil, "which", return_value="/usr/bin/docker"), \
                mock.patch.object(projectbuild, "local_docker", return_value=("/usr/bin/docker",)), \
                mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(
                    returncode=0, stdout=IMAGE.encode())), \
                mock.patch.object(projectbuild, "execute", side_effect=collect):
            self.assertTrue(self.manager.tool(self.session, "piper_build", {"directory": "web", "reason": "Verify"})["ok"])
        payload = approve.call_args.args[3]
        self.assertEqual(payload["cwd"], str(linked / "web"))
        self.assertIn({"chips": ["BUILD MEMORY LIMIT"], "text": "3 GiB"}, payload["evidence"]["rows"])

    def test_large_file_inside_selected_directory_names_the_limit(self):
        with (self.root / "web/large.css").open("wb") as file:
            file.truncate(projectbuild.MAX_FILE + 1)
        with self.assertRaisesRegex(ValueError, r"web/large.css exceeds its 32768 KiB"):
            projectbuild.snapshot(str(self.root), ".", PurePosixPath("web"), lambda _: False, io.BytesIO())

    def test_refused_or_expired_card_never_starts_a_container(self):
        for answered in (True, False):
            with self.subTest(answered=answered), \
                    mock.patch.object(self.manager, "_turn_top", return_value=str(self.root)), \
                    mock.patch.object(projectbuild.shutil, "which", return_value="/usr/bin/docker"), \
                    mock.patch.object(projectbuild, "local_docker", return_value=("/usr/bin/docker",)), \
                    mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(
                        returncode=0, stdout=IMAGE.encode())), \
                    mock.patch.object(projectbuild, "execute") as run:
                def deny(*args, result, **kwargs):
                    result["answered"] = answered
                    return False

                with mock.patch.object(self.manager, "ask", side_effect=deny):
                    with self.assertRaisesRegex(ValueError, "declined" if answered else "expired"):
                        self.manager.tool(self.session, "piper_build", {"directory": "web", "reason": "Verify"})
                run.assert_not_called()

    def test_private_fetch_receives_auth_through_stdin_then_builds_offline(self):
        build = projectbuild.recipe({"package.json": json.dumps(PNPM), "pnpm-lock.yaml": b"lock",
                                     ".npmrc": b"@fixture:registry=https://example.com/npm/\n_authToken=not-exported\n",
                                     "pnpm-workspace.yaml": b"minimumReleaseAge: 1440\nminimumReleaseAgeExclude:\n"
                                                            b"  - '@fixture/*'\n  # comment\n  - example@1.2.3\n"
                                                            b"blockExoticSubdeps: true\npnpmPath: ./run.js\n"})
        files = io.BytesIO()
        with tarfile.open(fileobj=files, mode="w") as archive:
            projectbuild._entry(archive, "project/package.json", json.dumps(PNPM).encode())
        calls = []

        limits = []

        def run(docker, argv, name, deadline, active, *, source):
            limits.append(next(arg for arg in argv if arg.startswith("--memory=")))
            if argv[argv.index("--entrypoint") + 1] == "/bin/tar":
                with tarfile.open(fileobj=source) as archive:
                    calls.append(("stage", archive.getnames()))
                    if "fetch/pnpm-workspace.yaml" in archive.getnames():
                        self.assertEqual(json.load(archive.extractfile("fetch/pnpm-workspace.yaml")), {
                            "minimumReleaseAge": 1440, "minimumReleaseAgeExclude": ["@fixture/*", "example@1.2.3"],
                            "blockExoticSubdeps": True,
                        })
                        self.assertEqual(archive.extractfile("fetch/.npmrc").read(), b"@fixture:registry=https://example.com/npm/\n")
            elif projectbuild.FETCH_AUTH in argv:
                calls.append(("fetch", argv))
                self.assertEqual(source.read(), b"fixture-token")
                self.assertNotIn("fixture-token", " ".join(argv))
            else:
                calls.append(("offline", argv))
                self.assertIsNone(source)
            return 0, "OK"

        with mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(returncode=0)) as docker, \
                mock.patch.object(projectbuild, "_run", side_effect=run):
            out = projectbuild.execute(("docker",), IMAGE, files, PurePosixPath("."), build, b"lock",
                                       lambda: "fixture-token", lambda: True, memory_gib=6)
        self.assertTrue(out["ok"], out)
        self.assertEqual(limits, ["--memory=3g"] * 4 + ["--memory=6g"])
        self.assertNotIn("project/package.json", calls[0][1])
        self.assertIn("fetch/pnpm-workspace.yaml", calls[0][1])
        self.assertIn("bridge", calls[1][1])
        self.assertIn("project/package.json", calls[2][1])
        for _, argv in calls[3:]:
            self.assertIn("none", argv)
            self.assertNotIn("bridge", argv)
            self.assertIn("type=volume", next(arg for arg in argv if arg.startswith("type=")))
            self.assertNotIn("fixture-token", " ".join(argv))
        self.assertEqual(docker.call_args.args[1:3], ("volume", "rm"))

    def test_failed_fetch_hides_raw_private_output_and_cleans_volume(self):
        plan = projectbuild.recipe({"package.json": json.dumps(PNPM), "pnpm-lock.yaml": b"lock"})
        with mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(returncode=0)) as docker, \
                mock.patch.object(projectbuild, "_run", side_effect=[(0, ""), (1, "ERR_PNPM_FETCH_401 fixture-token")]):
            out = projectbuild.execute(("docker",), IMAGE, io.BytesIO(), PurePosixPath("."), plan, b"lock",
                                       lambda: "fixture-token", lambda: True)
        self.assertEqual(out["stage"], "registry")
        self.assertNotIn("fixture-token", str(out))
        self.assertEqual(docker.call_args.args[1:3], ("volume", "rm"))

    def test_input_and_docker_context_validation(self):
        for path in ("/tmp", "a/../b", "node_modules", "a\x1b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                projectbuild.directory(path)
        with mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(
                returncode=0, stdout=b"ssh://example.com")):
            with self.assertRaisesRegex(ValueError, "local Docker"):
                projectbuild.local_docker("docker", "/tmp/private-config")
        with mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(
                returncode=0, stdout=b"unix:///tmp/docker.sock")):
            self.assertEqual(projectbuild.local_docker("docker", "/tmp/private-config"),
                             ("docker", "--config", "/tmp/private-config", "--host", "unix:///tmp/docker.sock"))
        with self.assertRaisesRegex(ValueError, "pin npm or pnpm"):
            projectbuild.recipe({"package.json": json.dumps({**NPM, "packageManager": "pnpm@https://example.com/a.tgz"})})

    def test_memory_limit_is_validated_before_preflight_or_approval(self):
        with mock.patch.object(projectbuild.shutil, "which") as docker, \
                mock.patch.object(self.manager, "ask") as approve:
            for value in (2, 9, True, 6.0, "6", None):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "memory_gib.*3.*8"):
                    self.manager.tool(self.session, "piper_build", {"reason": "Verify", "memory_gib": value})
            docker.assert_not_called()
            approve.assert_not_called()

    def test_docker_preflight_distinguishes_unavailable_engine_and_missing_image(self):
        for rc, stdout, note in (
                (1, b"", "Docker Engine is unavailable"),
                (0, b"", "node:24-bookworm-slim is missing"),
                (0, b"unexpected image metadata", "Could not identify")):
            with self.subTest(rc=rc, stdout=stdout), \
                    mock.patch.object(self.manager, "_turn_top", return_value=str(self.root)), \
                    mock.patch.object(projectbuild.shutil, "which", return_value="/usr/bin/docker"), \
                    mock.patch.object(projectbuild, "local_docker", return_value=("/usr/bin/docker",)), \
                    mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(
                        returncode=rc, stdout=stdout)), \
                    mock.patch.object(self.manager, "ask") as approve:
                result = self.manager.tool(self.session, "piper_build", {"directory": "web", "reason": "Verify"})
                self.assertFalse(result["ok"])
                self.assertEqual(result["stage"], "setup")
                self.assertIn(note, result["error"])
                approve.assert_not_called()

    def test_pnpm_fetch_policy_rejects_nonliteral_values_and_keeps_safe_diagnostics(self):
        for policy in (b"minimumReleaseAge: &unknown 3", b"minimumReleaseAgeExclude: [!!map]",
                       b"trustPolicy: off\ntrustPolicy: no-downgrade"):
            with self.subTest(policy=policy), self.assertRaisesRegex(ValueError, "pnpm-workspace.yaml"):
                projectbuild.pnpm_policy(policy)
        result = projectbuild._failure("dependencies", 1, "ERR_PNPM_MINIMUM_RELEASE_AGE_VIOLATION fixture-token", private=True)
        self.assertIn("minimum release age", result["error"])
        self.assertNotIn("fixture-token", str(result))

    def test_attach_kills_and_removes_only_its_container_on_timeout(self):
        with mock.patch.object(projectbuild, "_docker", return_value=SimpleNamespace(returncode=0)) as docker:
            rc, note = projectbuild._run(("docker",), ["/bin/sleep", "60"], "piper-build-test",
                                         0, lambda: True)
        self.assertEqual(rc, 124)
        self.assertIn("time limit", note)
        docker.assert_called_once_with(("docker",), "rm", "--force", "piper-build-test")


if __name__ == "__main__":
    unittest.main()
