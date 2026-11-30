"""Settings › Sandbox › Environment files: shell secrets files read at every session start (Hole and Direct),
without executing them, never exposing a value outside the session's environment."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import _env
import common
import directruntime
import doctor
import holehome
import projects
import sessions
import settings

FILE = """# a zsh secrets file
export API_TOKEN=plain-token-value
export QUOTED_SECRET='single $not-expanded'
DOUBLE_SECRET="double-value"
export OSS_PATH="$HOME/oss"
export LIB_PATH=${OSS_PATH}/lucene
export TILDE_PATH=~/tools
export COMMENTED=value # trailing comment
export FROM_SHELL=$(security find-generic-password -w)
export UNKNOWN_REF="$NOT_DEFINED_ANYWHERE/x"
export PATH="/evil:$PATH"
export PIPER_HOME=/elsewhere
export GITLAB_TOKEN=never
alias gs='git status'
"""


class EnvFilesParseTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=_env.ROOT)
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "zsh_secrets")
        with open(self.path, "w") as f:
            f.write(FILE)

    def test_shell_file_is_parsed_without_running_it_and_the_report_names_only(self):
        with mock.patch.dict(os.environ, {"NOT_DEFINED_ANYWHERE": ""}):
            os.environ.pop("NOT_DEFINED_ANYWHERE")
            values, report = projects.host_env_files([self.path, os.path.join(self.dir, "absent")])
        home = common.REAL_HOME
        self.assertEqual(values, {"API_TOKEN": "plain-token-value", "QUOTED_SECRET": "single $not-expanded",
                                  "DOUBLE_SECRET": "double-value", "OSS_PATH": home + "/oss",
                                  "LIB_PATH": home + "/oss/lucene", "TILDE_PATH": home + "/tools",
                                  "COMMENTED": "value"})
        first, missing = report["files"]
        self.assertEqual(first["error"], "")
        self.assertEqual(sorted(first["skipped"]),
                         ["FROM_SHELL", "GITLAB_TOKEN", "PATH", "PIPER_HOME", "UNKNOWN_REF"])
        self.assertEqual(missing, {"path": os.path.join(self.dir, "absent"), "loaded": [], "skipped": [],
                                   "error": "missing"})
        self.assertNotIn("plain-token-value", json.dumps(report))

    def test_a_home_relative_path_a_fifo_and_a_later_assignment(self):
        rel = os.path.relpath(self.path, common.REAL_HOME)
        with open(self.path, "a") as f:
            f.write("export API_TOKEN=rotated\n")
        if not rel.startswith(".."):
            values, _ = projects.host_env_files(["~/" + rel])
            self.assertEqual(values["API_TOKEN"], "rotated")
        fifo = os.path.join(self.dir, "fifo")
        os.mkfifo(fifo)
        values, report = projects.host_env_files([fifo])
        self.assertEqual(values, {})
        self.assertIn("unreadable", report["files"][0]["error"])


class EnvFilesSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _env.manager(cls)

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=_env.ROOT)
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "secrets")
        self.write("export AGENT_GH_PAT=first-value\nexport API_PASSWORD=from-file\n")
        old = self.m.policy.get("env_files")
        self.m.policy["env_files"] = [self.path]
        self.addCleanup(self.m.policy.__setitem__, "env_files", old)
        self.addCleanup(setattr, common, "HOST_ENV", {})
        open(common.AUDIT_FILE, "w").close()

    def write(self, text):
        with open(self.path, "w") as f:
            f.write(text)

    def test_hole_start_reads_the_file_again_and_wins_over_a_stale_daemon_environment(self):
        s = sessions.Session(project="q", path="/x/q")
        with mock.patch.dict(os.environ, {"AGENT_GH_PAT": "stale-daemon-value"}):
            self.assertEqual(self.m._env(s)["AGENT_GH_PAT"], "first-value")
            self.write("export AGENT_GH_PAT=rotated-value\n")
            env = self.m._env(s)
        self.assertEqual(env["AGENT_GH_PAT"], "rotated-value")   # no piperd restart
        self.assertNotIn("API_PASSWORD", env)
        self.assertTrue(env["HOME"])
        with open(common.AUDIT_FILE) as f:
            text = f.read()
        self.assertIn('"env-files"', text)
        self.assertNotIn("rotated-value", text)
        self.assertNotIn("first-value", text)

    def test_a_projects_selected_sandbox_env_name_is_not_spread_to_other_sessions(self):
        root = _env.make_project("envfiles-api", {".env.local": "API_PASSWORD=project-value\n"})
        _env.register("envfiles-api", root, sandbox_env={"file": ".env.local", "keys": ["API_PASSWORD"]})
        other = sessions.Session(project="q", path="/x/q")
        self.assertNotIn("API_PASSWORD", self.m._env(other))
        self.assertEqual(self.m._env(other)["AGENT_GH_PAT"], "first-value")

    def test_direct_start_gets_the_values(self):
        s = sessions.Session(project="q", path=self.dir, agent="claude", runtime="direct")
        self.addCleanup(shutil.rmtree, s.dir, True)
        pty = mock.Mock()
        pty.call.return_value = {"ok": True, "pid": 4243}
        with mock.patch.object(directruntime, "prepare", return_value=(["/usr/bin/fake-agent"], {"HOME": "/h"})), \
                mock.patch.object(self.m, "pty", pty), mock.patch.object(self.m, "_set"), mock.patch.object(s, "save"):
            self.m._start_direct(s)
        spawn = next(c for c in pty.call.call_args_list if c.args[0] == "spawn")
        self.assertEqual(spawn.kwargs["env"]["AGENT_GH_PAT"], "first-value")
        self.assertEqual(spawn.kwargs["env"]["API_PASSWORD"], "from-file")
        self.assertEqual(spawn.kwargs["env"]["HOME"], "/h")

    def test_hole_paths_are_checked_with_the_file_values_before_the_settings_are_built(self):
        # hole expands $NAME in a library path with its environment (= the file values); piperd's protected check
        # must expand it the same way, or a $NAME pointing into a protected dir would pass unnoticed
        self.write("export OSS_LIBS=%s/oss\nexport SNEAKY=%s/.hole\n" % (common.REAL_HOME, common.REAL_HOME))
        s = sessions.Session(kind="advisor", path="/advisor", profile="advisor")
        seen = {}

        def base(sess):
            seen.update(common.HOST_ENV)
            raise RuntimeError("stop after the settings")
        with mock.patch.object(doctor, "_cached", return_value={"ok": True, "settings_override": True}), \
                mock.patch.object(self.m, "_base_settings", side_effect=base), \
                mock.patch.object(self.m, "_set"), mock.patch.object(s, "save"):
            try:
                self.m._start(s)
            except RuntimeError:
                pass
        self.assertEqual(seen.get("OSS_LIBS"), common.REAL_HOME + "/oss")
        self.assertEqual(common.expandvars("$OSS_LIBS/lucene"), common.REAL_HOME + "/oss/lucene")
        doc = {"libraries": {"$OSS_LIBS/lucene": "~/lucene", "${SNEAKY}/x": "~/x"}}
        out, changes = holehome.generate(doc, common.REAL_HOME, "/p", {"protected": [common.REAL_HOME + "/.hole"]})
        self.assertEqual(set(out["profiles"]["project"]["libraries"]), {"$OSS_LIBS/lucene"})
        self.assertIn("libraries ${SNEAKY}/x removed (overlaps protected", "\n".join(changes))

    def test_piper_session_names_the_variables_without_values(self):
        s = sessions.Session(kind="advisor", path="/advisor", profile="advisor")
        info = self.m.settings_tool(s, "piper_session", {})
        self.assertEqual(info["env_files"], [{"path": self.path, "loaded": ["AGENT_GH_PAT", "API_PASSWORD"],
                                              "skipped": [], "error": ""}])
        self.assertNotIn("first-value", json.dumps(info))


class EnvFilesSettingTest(unittest.TestCase):
    def setUp(self):
        for f in (common.POLICY_FILE,):
            try:
                os.unlink(f)
            except FileNotFoundError:
                pass

    def test_adding_a_file_needs_confirmation_and_an_agent_cannot_propose_it(self):
        field = next(f for sec in settings.describe()["sections"] if sec["id"] == "sandbox"
                     for f in sec["fields"] if f["key"] == "env_files")
        self.assertEqual((field["value"], field["type"]), ([], "list"))
        for bad in (["relative/file"], ["~/ok", "line\nbreak"]):
            with self.subTest(bad=bad), self.assertRaises(settings.SettingsError):
                settings.update("sandbox", {"env_files": bad})
        with self.assertRaises(settings.NeedsConfirm):
            settings.update("sandbox", {"env_files": ["~/.zsh_secrets"]})
        settings.update("sandbox", {"env_files": ["~/.zsh_secrets"]}, confirm=["env_files"])
        self.assertEqual(common.read_json(common.POLICY_FILE, {})["env_files"], ["~/.zsh_secrets"])
        self.assertFalse(any(f["key"] == "env_files" for sec in settings.agent_describe() for f in sec["fields"]))
        with self.assertRaises(settings.SettingsError):
            settings.agent_preview("sandbox", {"env_files": ["/tmp/x"]})


if __name__ == "__main__":
    unittest.main()
