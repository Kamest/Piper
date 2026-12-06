"""Build a Next.js fixture and a pnpm fixture with an authenticated local registry in Piper DIND."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

CORE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(CORE / "tests" / "piper-unit"), str(CORE / "piper")]
import _env
import projectbuild
import testsandbox

DOCKER = ("/usr/local/libexec/piper/docker.real", "--host", "tcp://127.0.0.1:2375")
TEST_TOKEN = "private-build-fixture"
PACKAGE = "@fixture/library"
PUBLIC_PACKAGE = "@mirror/library"


def docker(*args, **kwargs):
    proc = subprocess.run([*DOCKER, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=200, **kwargs)
    if proc.returncode:
        raise AssertionError(proc.stderr.decode())
    return proc.stdout


def archive_bytes(files, gz=False):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz" if gz else "w") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


class BuildE2E(unittest.TestCase):
    def setUp(self):
        testsandbox.require()
        if os.environ.get("TEST_SANDBOX") != "dind":
            self.fail("Use the disposable Piper DIND sandbox")
        self.before = docker("volume", "ls", "--filter", "label=piper.project-build=1", "-q")
        self.addCleanup(self.assert_volumes_unchanged)

    def assert_volumes_unchanged(self):
        self.assertEqual(self.before, docker("volume", "ls", "--filter", "label=piper.project-build=1", "-q"))

    def run_build(self, files, provider=None, **options):
        root = Path(_env.make_project(self._testMethodName, files))
        subprocess.run(["git", "init", "--quiet", str(root)], check=True)
        session = SimpleNamespace(kind="project", path=str(root), id="fixture-build")
        manager = SimpleNamespace(_turn_top=lambda _: str(root), hidden_for=lambda _: lambda p: False,
                                  ask=mock.Mock(return_value=True))
        hooks = projectbuild.extensions.each

        def registry_hook(attr):
            return (lambda *_: provider,) if attr == "node_build_registry" else hooks(attr)

        def docker_in_test_daemon(_binary, config):
            self.assertEqual(list(Path(config).iterdir()), [])
            return (DOCKER[0], "--config", config, *DOCKER[1:])

        with mock.patch.object(projectbuild, "local_docker", side_effect=docker_in_test_daemon), \
                mock.patch.object(projectbuild.extensions, "each", side_effect=registry_hook):
            result = projectbuild.tool(manager, session, {"reason": "Verify the fixture build", **options}, lambda: True)
        manager.ask.assert_called_once()
        self.assertTrue(result["ok"], result)
        self.assertNotIn("Error loading config file", result["output"])
        return result["output"]

    def test_next_turbopack(self):
        package = json.dumps({
            "name": "piper-next-fixture", "private": True,
            "scripts": {"prebuild": "node -e \"require('assert').equal(require('fixture-local'), 'installed')\"",
                        "build": "next build --turbopack", "postbuild": "echo npm-postbuild-verified"},
            "dependencies": {"next": "16.0.10", "react": "19.2.3", "react-dom": "19.2.3",
                             "fixture-local": "file:packages/local"},
        })
        files = {
            "package.json": package, ".npmrc": "install-links=true\n",
            "packages/local/package.json": '{"name":"fixture-local","version":"1.0.0","main":"index.js"}',
            "packages/local/index.js": "module.exports = 'installed';",
        }
        lock = docker("run", "--rm", "-i", projectbuild.IMAGE, "sh", "-ec",
                      "mkdir /tmp/fixture; tar -xf - -C /tmp/fixture; "
                      "npm --prefix /tmp/fixture install --package-lock-only --ignore-scripts --no-audit --no-fund >&2; "
                      "cat /tmp/fixture/package-lock.json",
                      input=archive_bytes({k: v.encode() for k, v in files.items()})).decode()
        output = self.run_build({
            **files, "package-lock.json": lock,
            "app/layout.js": "import './style.css'; export default function Layout({children}) {"
                             "return <html lang='en'><body>{children}</body></html> }",
            "app/page.js": "export default function Page() { return <main>Piper build fixture</main> }",
            "app/style.css": "main { padding: 2rem; }",
        }, memory_gib=6)
        self.assertIn("Turbopack", output)
        self.assertIn("Compiled successfully", output)
        self.assertIn("npm-postbuild-verified", output)
        print("PASS Next.js 16.0.10 Turbopack with CSS", flush=True)

    def test_pnpm_private_package_and_tokenless_loopback_build(self):
        bodies = {name: archive_bytes({
            "package/package.json": json.dumps({"name": name, "version": "1.0.0",
                                                "scripts": {"postinstall": "exit 99"}}).encode(),
            "package/index.js": f"module.exports = {json.dumps(name)};".encode(),
        }, gz=True) for name in (PACKAGE, PUBLIC_PACKAGE)}
        requests = []
        integrity = {name: base64.b64encode(hashlib.sha512(body).digest()).decode() for name, body in bodies.items()}
        published = datetime.now(timezone.utc).isoformat()

        class Registry(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                private = self.headers.get("Host", "").startswith("packages.example.test:")
                name = PACKAGE if private else PUBLIC_PACKAGE
                expected = "Bearer " + TEST_TOKEN if private else None
                accepted = self.headers.get("Authorization") == expected
                tarball = self.path.endswith(".tgz")
                requests.append((name, tarball, accepted))
                if not accepted:
                    self.send_error(401)
                    return
                metadata = {
                    "name": name, "dist-tags": {"latest": "1.0.0"},
                    "versions": {"1.0.0": {"name": name, "version": "1.0.0",
                                            "dist": {"tarball": tarballs[name], "integrity": "sha512-" + integrity[name]}}},
                    "time": {"created": "2020-01-01T00:00:00Z", "modified": "2020-01-01T00:00:00Z",
                             "1.0.0": published if private else "2020-01-01T00:00:00Z"},
                }
                response = bodies[name] if tarball else json.dumps(metadata).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream" if tarball else "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        with tempfile.TemporaryDirectory() as working:
            cert, key = Path(working, "fixture.pem"), Path(working, "key.pem")
            subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-keyout", str(key),
                            "-out", str(cert), "-subj", "/CN=packages.example.test",
                            "-addext", "subjectAltName=DNS:packages.example.test,DNS:mirror.example.test", "-days", "1"],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            registry = ThreadingHTTPServer(("0.0.0.0", 0), Registry)
            registry.socket = ctx.wrap_socket(registry.socket, server_side=True)
            threading.Thread(target=registry.serve_forever, daemon=True).start()
            self.addCleanup(registry.server_close)
            self.addCleanup(registry.shutdown)
            tag = "piper-node-package-fixture:latest"
            dockerfile = (f"FROM {projectbuild.IMAGE}\nCOPY fixture.pem /usr/local/share/piper-fixture.pem\n"
                          "ENV NODE_EXTRA_CA_CERTS=/usr/local/share/piper-fixture.pem\n").encode()
            docker("build", "--network=none", "-t", tag, "-",
                   input=archive_bytes({"Dockerfile": dockerfile, "fixture.pem": cert.read_bytes()}))
            self.addCleanup(docker, "rmi", tag)

        container = projectbuild._container

        def routed(*args, **kwargs):
            argv = container(*args, **kwargs)
            if kwargs.get("downloads"):
                i = argv.index("run") + 1
                argv[i:i] = ["--add-host", "packages.example.test:host-gateway",
                             "--add-host", "mirror.example.test:host-gateway"]
            return argv

        authority = f"packages.example.test:{registry.server_port}"
        registry_path = "/api/v4/projects/1/packages/npm/"
        url = f"https://{authority}{registry_path}"
        mirror = f"https://mirror.example.test:{registry.server_port}/npm/"
        tarballs = {PACKAGE: f"{url}{PACKAGE}/-/library-1.0.0.tgz",
                    PUBLIC_PACKAGE: f"{mirror}{PUBLIC_PACKAGE}/-/library-1.0.0.tgz"}
        lock = f"""lockfileVersion: '9.0'
settings:
  autoInstallPeers: true
  excludeLinksFromLockfile: false
importers:
  .:
    dependencies:
      '@fixture/helper':
        specifier: workspace:*
        version: link:packages/helper
      '{PACKAGE}':
        specifier: 1.0.0
        version: 1.0.0
      '{PUBLIC_PACKAGE}':
        specifier: 1.0.0
        version: 1.0.0
  packages/helper: {{}}
packages:
  '{PACKAGE}@1.0.0':
    resolution: {{integrity: sha512-{integrity[PACKAGE]}, tarball: '{tarballs[PACKAGE]}'}}
  '{PUBLIC_PACKAGE}@1.0.0':
    resolution: {{integrity: sha512-{integrity[PUBLIC_PACKAGE]}, tarball: '{tarballs[PUBLIC_PACKAGE]}'}}
snapshots:
  '{PACKAGE}@1.0.0': {{}}
  '{PUBLIC_PACKAGE}@1.0.0': {{}}
"""

        def credential():
            return f"//{authority}{registry_path}:_authToken={TEST_TOKEN}\n"

        run = projectbuild._run

        def fixture_run(*args, **kwargs):
            rc, output = run(*args, **kwargs)
            if rc:
                # Only this synthetic test registry has credentials. Keep diagnostics without their value.
                print(projectbuild.gitlab.scrub_strict(output.replace(TEST_TOKEN, "[fixture token]")), flush=True)
            return rc, output

        with mock.patch.object(projectbuild, "IMAGE", tag), mock.patch.object(projectbuild, "_container", side_effect=routed), \
                mock.patch.object(projectbuild, "_run", side_effect=fixture_run):
            for version in ("10.18.2", "11.9.0"):
                with self.subTest(pnpm=version):
                    out = self.run_build({
                        "package.json": json.dumps({"name": "piper-private-fixture", "private": True,
                                                    "packageManager": f"pnpm@{version}",
                                                    "scripts": {"build": "pnpm --version && node build.cjs"},
                                                    "dependencies": {PACKAGE: "1.0.0", PUBLIC_PACKAGE: "1.0.0",
                                                                     "@fixture/helper": "workspace:*"}}),
                        "pnpm-workspace.yaml": f"packages:\n  - packages/*\nminimumReleaseAgeExclude: ['{PACKAGE}']\n",
                        "packages/helper/package.json": '{"name":"@fixture/helper","version":"1.0.0","main":"index.js"}',
                        "packages/helper/index.js": "module.exports = 'local workspace package';",
                        ".npmrc": f"@fixture:registry={url}\n@mirror:registry={mirror}\n", "pnpm-lock.yaml": lock,
                        "build.cjs": f"""
const fs = require('node:fs');
const net = require('node:net');
const assert = require('node:assert/strict');
assert.equal(require('{PACKAGE}'), '{PACKAGE}');
assert.equal(require('{PUBLIC_PACKAGE}'), '{PUBLIC_PACKAGE}');
assert.equal(require('@fixture/helper'), 'local workspace package');
assert(!fs.existsSync('/tmp/registry'));
assert(!Object.values(process.env).some(s => s.includes('{TEST_TOKEN}')));
const server = net.createServer();
server.listen(0, '127.0.0.1', () => {{ console.log('private dependency and loopback verified'); server.close(); }});
""",
                    }, provider=((url,), credential))
                    self.assertIn(version, out)
                    self.assertIn("private dependency and loopback verified", out)
                    print(f"PASS private pnpm {version} package fetched with auth and built without auth", flush=True)
        self.assertTrue(all(accepted for _, _, accepted in requests), requests)
        for package in (PACKAGE, PUBLIC_PACKAGE):
            self.assertEqual(sum(1 for name, tarball, _ in requests if name == package and tarball), 2)


if __name__ == "__main__":
    unittest.main()
