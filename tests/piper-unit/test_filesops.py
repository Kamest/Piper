"""Files redesign, Manager side: create / rename / delete / restore
under fs_write's rules, git grep with the hidden filter, the files an agent edits (PostToolUse),
IntelliJ rename / usages, the turns that changed one file (piperd routes: test_piperd)."""
import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _env
import common
import projectfs
import sessions
import guard
import feed
import workbench
from test_workbench97 import git, wait, write

HERE = os.path.dirname(os.path.abspath(__file__))
EVENT_PY = os.path.join(HERE, "..", "..", "piper", "sandbox", "piper-event.py")


def case_insensitive(d: str) -> bool:
    """APFS by default: SRC opens src/."""
    return os.path.isdir(os.path.join(d, "SRC"))


class FilesOpsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_env = {k: os.environ.get(k) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
        os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
        cls.m = _env.manager(cls)
        cls.root = root = os.path.realpath(_env.make_project("fops", {
            "src/A.java": "class A {\n  int alpha;\n}\n",
            "config/secrets/db.properties": "db.password=SECRET\n",
            "notes.txt": "private notes needle SECRET\n",
            ".hole/settings.json": '{"files": {"exclude": ["notes.txt", "vault/keep.txt"]}}',
            ".gitignore": "development/\nnode_modules/\n",
            "README.md": "# Readme needle\n"}))
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "t@example.com")
        git(root, "config", "user.name", "Tester")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        cls.key = "team-x/fops"
        _env.register(cls.key, root)

    @classmethod
    def tearDownClass(cls):
        for k, v in cls.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def setUp(self):
        git(self.root, "checkout", "-q", "--", ".")
        for d in ("box", "vault", "new", "moved", "development", "node_modules", "a:b", "linkdir"):
            p = os.path.join(self.root, d)
            if os.path.islink(p):
                os.unlink(p)
            else:
                shutil.rmtree(p, ignore_errors=True)
        git(self.root, "clean", "-qfd", "--", "src")

    def _session(self, **kw):
        s = sessions.Session(**dict({"project": self.key, "path": self.root, "state": "waiting",
                                     "title": "fops"}, **kw))
        self.m.sessions[s.id] = s
        self.addCleanup(setattr, s, "hidden", True)
        return s

    def _read(self, rel):
        with open(os.path.join(self.root, rel), "rb") as f:
            return f.read()

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1" and shutil.which("agent-browser"),
                         "set PIPER_BROWSER_TESTS=1 for the agent-browser regression")
    def test_browser_files_encoding_undo_reload_and_symlink_rename(self):
        """A04-F01/F03/F04/F05: exercise the real Files component and host filesystem."""
        import piperd
        import threading
        raw = b"caf\xe9\n"
        write(self.root, "src/legacy.txt", raw, "wb")
        write(self.root, "src/recover.txt", "ORIGINAL\n")
        outside = os.path.join(tempfile.mkdtemp(), "outside.txt")
        self.addCleanup(shutil.rmtree, os.path.dirname(outside), True)
        with open(outside, "wb") as f:
            f.write(b"OUTSIDE PRESERVED\n")
        os.symlink(outside, os.path.join(self.root, "src/outside.txt"))
        old_manager, old_port = piperd.MANAGER, piperd.PORT
        server = piperd.ThreadingHTTPServer(("127.0.0.1", 0), piperd.Handler)
        piperd.MANAGER, piperd.PORT = self.m, server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = "piper-files-audit-%s" % os.getpid()

        def cli(*args):
            run = subprocess.run(["agent-browser", "--session", browser, "--json", *args],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).replace(common.own_token("gui"), "[token]"))
            data = json.loads(run.stdout)
            self.assertTrue(data["success"], data)
            return data.get("data", {}).get("result")

        def ready(code):
            self.assertTrue(wait(lambda: cli("eval", code) is True, timeout=20), code)

        def screenshot(name):
            path = os.path.join(os.environ["TEST_SANDBOX_WORK"], "files-audit-" + name + ".png")
            cli("screenshot", path)
            print("FILES_SCREENSHOT " + path, flush=True)

        def context(path, action):
            cli("eval", 'document.querySelector(\'.files [data-nav="%s"]\').dispatchEvent(new MouseEvent("contextmenu",'
                '{bubbles:true,cancelable:true,clientX:80,clientY:160})); true' % path)
            ready('Array.from(document.querySelectorAll("[role=menuitem]")).some(b=>b.textContent.trim().startsWith(%s))' % json.dumps(action))
            cli("eval", 'Array.from(document.querySelectorAll("[role=menuitem]")).find(b=>b.textContent.trim().startsWith(%s)).click(); true' % json.dumps(action))

        try:
            cli("open", piperd.gui_url())
            ready('!!document.querySelector("#actbar")')
            # Mount the production Files component with a controlled parent. The HTTP routes, filesystem,
            # editor, menus and confirmations remain real; no model or native windows are launched.
            cli("eval", '''(async()=>{
                const {createFiles}=await import('/piper/dist/files.js');
                window.fileAlerts=[];
                const modal=(title,...content)=>{
                    const box=document.createElement('section');box.id='file-regression-modal';
                    box.append(title,...content.filter(Boolean));document.body.append(box);
                };
                window.fileRegression=createFiles({
                    toast:text=>window.fileAlerts.push(text),notice:()=>{},modal,
                    closeModal:()=>document.querySelector('#file-regression-modal')?.remove(),
                    projects:()=>[%s],changed:()=>new Set(['src/outside.txt']),
                    insert:()=>false,diff:()=>{},addNote:()=>false,working:()=>false
                });
                document.body.replaceChildren(window.fileRegression.el);
                window.fileRegression.el.style.height='100vh';
                await window.fileRegression.openDirectory(%s,'src');return true;
            })()''' % (json.dumps({"key": self.key, "path": self.root}), json.dumps(self.key)))
            ready('!!document.querySelector(\'.files [data-nav="src/A.java"]\')')
            cli("eval", "window.fileRegression.open('src/legacy.txt'); true")
            ready('window.fileAlerts.some(t=>t.includes("UTF-8"))')
            self.assertEqual(self._read("src/legacy.txt"), raw)
            self.assertFalse(cli("eval", '!!document.querySelector(".cm-content[contenteditable=true]")'))

            # Rename in Changed must retain the symlink's row even though All intentionally hides it.
            cli("eval", 'Array.from(document.querySelectorAll(".files .scope button")).find(b=>b.textContent.startsWith("Changed")).click(); true')
            ready('!!document.querySelector(\'.files [data-nav="src/outside.txt"]\')')
            context("src/outside.txt", "Rename")
            ready('!!document.querySelector(".files input.tedit")')
            screenshot("symlink-rename")
            cli("fill", ".files input.tedit", "outside-renamed.txt")
            cli("press", "Enter")
            self.assertTrue(wait(lambda: os.path.islink(os.path.join(self.root, "src/outside-renamed.txt"))))
            self.assertFalse(os.path.lexists(os.path.join(self.root, "src/outside.txt")))
            with open(outside, "rb") as f:
                self.assertEqual(f.read(), b"OUTSIDE PRESERVED\n")

            cli("eval", 'Array.from(document.querySelectorAll(".files .scope button")).find(b=>b.textContent.startsWith("All")).click(); true')
            ready('!!document.querySelector(\'.files [data-nav="src/recover.txt"]\')')
            context("src/recover.txt", "Delete")
            ready('!!document.querySelector("#file-regression-modal button.danger")')
            cli("click", "#file-regression-modal button.danger")
            ready('!!document.querySelector(".ftoast button")')
            self.assertFalse(os.path.exists(os.path.join(self.root, "src/recover.txt")))
            write(self.root, "src/recover.txt", "LATER EXTERNAL\n")
            cli("click", ".ftoast button")
            ready('window.fileAlerts.some(t=>t.startsWith("Not restored:"))')
            ready('!!document.querySelector(".ftoast button:not(:disabled)")')
            screenshot("undo-retry")
            self.assertEqual(self._read("src/recover.txt"), b"LATER EXTERNAL\n")
            os.rename(os.path.join(self.root, "src/recover.txt"), os.path.join(self.root, "src/later.txt"))
            cli("click", ".ftoast button")
            ready('!document.querySelector(".ftoast")')
            self.assertEqual(self._read("src/recover.txt"), b"ORIGINAL\n")
            self.assertEqual(self._read("src/later.txt"), b"LATER EXTERNAL\n")

            cli("eval", "window.fileRegression.open('src/recover.txt'); true")
            ready('document.querySelector(".files .cm-content")?.textContent.includes("ORIGINAL")===true')
            # A failed "Load from disk" (the conflict banner) must preserve the draft's dirty state too.
            # Order the two real reads. A periodic stat can otherwise replace the reload error with
            # the missing-file banner before we inspect it (or load REMOTE before we type the draft).
            cli("eval", '''(async()=>{
                const {api}=await import('/piper/dist/api.js');
                const stat=api.fsStat, gate=new Promise(resolve=>{window.resumeFilePoll=()=>{
                    api.fsStat=stat;resolve();window.dispatchEvent(new Event('focus'));
                }});
                api.fsStat=async(...args)=>{await gate;return stat(...args)};
                return true;
            })()''')
            write(self.root, "src/recover.txt", "REMOTE\n")
            cli("eval", '''(async()=>{
                const cm=await (await import('/piper/dist/cmeditor.js')).loadCM();
                const editor=cm.EditorView.findFromDOM(document.querySelector('.files .cm-editor'));
                editor.dispatch({changes:{from:editor.state.doc.length,insert:' DRAFT'}});
                window.fileRegression.sessionEdited(%s,'files-audit',1,[]);
                window.fileRegression.sessionEdited(%s,'files-audit',2,['src/recover.txt']);return true;
            })()''' % (json.dumps(self.key), json.dumps(self.key)))
            ready('Array.from(document.querySelectorAll(".files .fbanner button")).some(b=>b.textContent==="Load from disk")')
            os.unlink(os.path.join(self.root, "src/recover.txt"))
            cli("eval", 'Array.from(document.querySelectorAll(".files .fbanner button")).find(b=>b.textContent==="Load from disk").click(); true')
            ready('document.querySelector(".files .b-error")?.textContent.startsWith("Not reloaded:")===true')
            # the status bar names the stronger state (conflict / gone, filedoc.docState); the draft stays unsaved
            self.assertTrue(cli("eval", '!!document.querySelector(".files .ftab.on.dirty")'))
            self.assertTrue(cli("eval", 'document.querySelector(".files .cm-content").textContent.includes("DRAFT")'))
            cli("eval", "window.resumeFilePoll(); true")
            ready('document.querySelector(".files .b-missing")?.textContent.includes("Your text is still here.")===true')
            self.assertTrue(cli("eval", '!!document.querySelector(".files .ftab.on.dirty")'))
            cli("click", ".files .ib.more")
            ready('Array.from(document.querySelectorAll("[role=menuitem]")).some(b=>b.textContent.includes("Reload from disk"))')
            cli("eval", 'Array.from(document.querySelectorAll("[role=menuitem]")).find(b=>b.textContent.includes("Reload from disk")).click(); true')
            ready('document.querySelector(".files .b-error")?.textContent.startsWith("Not reloaded:")===true')
            screenshot("reload-failed")
            self.assertTrue(cli("eval", 'document.querySelector(".files .cm-content").textContent.includes("ORIGINAL")'))
            self.assertTrue(cli("eval", 'document.querySelector(".files .cm-content").textContent.includes("DRAFT")'))
            self.assertFalse(os.path.exists(os.path.join(self.root, "src/recover.txt")))
            write(self.root, "src/recover.txt", "RECREATED\n")
            cli("click", ".files .ib.more")
            cli("eval", 'Array.from(document.querySelectorAll("[role=menuitem]")).find(b=>b.textContent.includes("Reload from disk")).click(); true')
            ready('document.querySelector(".files .cm-content")?.textContent.includes("RECREATED")===true && !document.querySelector(".files .b-error")')
        finally:
            subprocess.run(["agent-browser", "--session", browser, "close"], capture_output=True, timeout=20)
            server.shutdown()
            server.server_close()
            piperd.MANAGER, piperd.PORT = old_manager, old_port

    # ------------------------------------------------------------ create
    def test_files_operations_ignore_missing_worktree_coverage(self):
        """A worktree created after sandbox start remains editable by the human in Files."""
        wt = os.path.join(self.root, ".claude", "worktrees", "late")
        s = self._session(state="waiting", coverage=self._cov(["config/secrets"]))
        git(self.root, "worktree", "add", "--detach", wt, "HEAD")
        self.addCleanup(git, self.root, "worktree", "prune")
        write(wt, "config/secrets/db.properties", "key=before\n")
        self.addCleanup(shutil.rmtree, os.path.join(self.root, ".claude"), True)
        key = self.key + "@late"
        rel = "config/secrets/db.properties"
        sha = hashlib.sha256(b"key=before\n").hexdigest()
        ino = os.stat(os.path.join(wt, rel)).st_ino
        for state in ("waiting", "preflight"):
            s.state = state
            saved = self.m.fs_write(key, rel, "key=after", sha)
            sha = saved["sha"]
            self.assertEqual(os.stat(os.path.join(wt, rel)).st_ino, ino)
            self.m.fs_create(key, "config/secrets/new", "dir")
            self.m.fs_create(key, "config/secrets/new/file.properties", "file", "value=manual\n")
            self.m.fs_rename(key, "config/secrets/new/file.properties", "config/secrets/moved.properties")
            trash = self.m.fs_delete(key, "config/secrets/moved.properties")["trash"]
            self.m.fs_restore(key, trash)
            with open(os.path.join(wt, "config/secrets/moved.properties")) as f:
                self.assertEqual(f.read(), "value=manual\n")
            self.m.fs_delete(key, "config/secrets/moved.properties")
            self.m.fs_delete(key, "config/secrets/new")
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.m.fs_write(key, rel, "stale", "0" * 64)

    def test_create_file_and_dir(self):
        r = self.m.fs_create(self.key, "src/New.java", "file", "class New {}\n")
        self.assertEqual(r, {"path": "src/New.java", "sha": hashlib.sha256(b"class New {}\n").hexdigest()})
        self.assertEqual(self._read("src/New.java"), b"class New {}\n")
        self.assertFalse([n for n in os.listdir(os.path.join(self.root, "src")) if n.startswith(".piperd-")])
        ev = common.audit_tail(1)[0]
        self.assertEqual({k: ev[k] for k in ("event", "project", "path", "kind")},
                         {"event": "gui-create", "project": self.key, "path": "src/New.java", "kind": "file"})
        self.assertNotIn("class New", json.dumps(ev))                     # never the content
        self.assertEqual(self.m.fs_create(self.key, "new", "dir"), {"path": "new"})
        self.assertTrue(os.path.isdir(os.path.join(self.root, "new")))
        self.assertEqual(self.m.fs_create(self.key, "new/empty.txt", "file")["sha"], hashlib.sha256(b"").hexdigest())
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.m.fs_create(self.key, "src/New.java", "file", "other")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.m.fs_create(self.key, "new", "dir")
        self.assertEqual(self._read("src/New.java"), b"class New {}\n")   # never overwritten

    def test_upload_a_finder_drop_binary_conflicts_and_limits(self):
        """Files drag & drop: a file dropped from Finder keeps its bytes (binary too), never overwrites in place:
        fail / keep-both / replace (the old one to the trash, restorable), never into .git, at most 50 MiB."""
        png = b"\x89PNG\r\n\x1a\n\x00\xffbinary"
        r = self.m.fs_upload(self.key, "src/logo.png", png)
        self.assertEqual(r, {"path": "src/logo.png", "sha": hashlib.sha256(png).hexdigest()})
        self.assertEqual(self._read("src/logo.png"), png)
        ev = common.audit_tail(1)[0]
        self.assertEqual({k: ev[k] for k in ("event", "project", "path", "bytes")},
                         {"event": "gui-upload", "project": self.key, "path": "src/logo.png", "bytes": len(png)})
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.m.fs_upload(self.key, "src/logo.png", b"other")
        self.assertEqual(self._read("src/logo.png"), png)
        self.assertEqual(self.m.fs_upload(self.key, "src/logo.png", b"second", "keep-both")["path"], "src/logo copy.png")
        self.assertEqual(self._read("src/logo copy.png"), b"second")
        r = self.m.fs_upload(self.key, "src/logo.png", b"third", "replace")
        self.assertEqual(self._read("src/logo.png"), b"third")
        self.m.fs_delete(self.key, "src/logo.png")
        self.m.fs_restore(self.key, r["trash"])                           # the replaced original comes back
        self.assertEqual(self._read("src/logo.png"), png)
        with self.assertRaisesRegex(ValueError, "not a file"):
            self.m.fs_upload(self.key, "src", b"x", "replace")
        for bad in (".git/hooks/pre-commit", "../fops2/x", "src/"):
            with self.assertRaises(projectfs.FsError, msg=repr(bad)):
                self.m.fs_upload(self.key, bad, b"x")
        with self.assertRaisesRegex(ValueError, "larger than 50 MiB"):
            self.m.fs_upload(self.key, "big.bin", b"\0" * (workbench.UPLOAD_MAX + 1))
        with self.assertRaisesRegex(ValueError, "conflict must be"):
            self.m.fs_upload(self.key, "x.bin", b"x", "overwrite")
        self.assertFalse(os.path.exists(os.path.join(self.root, "big.bin")))

    def test_create_refusals(self):
        for bad in (".git/x", ".GIT/hooks/x", "../fops2/x", "/etc/x", "a//b", "a/./b", "src/", "", "x\0y", "src/../x"):
            with self.assertRaises(projectfs.FsError, msg=repr(bad)):
                self.m.fs_create(self.key, bad, "file", "x")
        with self.assertRaisesRegex(ValueError, "255 bytes"):
            self.m.fs_create(self.key, "src/" + "é" * 128, "file")           # 256 bytes
        with self.assertRaisesRegex(projectfs.FsError, "does not exist"):
            self.m.fs_create(self.key, "missing/x.txt", "file")              # the parent must exist
        with self.assertRaises(ValueError):
            self.m.fs_create(self.key, "src/x", "symlink")
        with self.assertRaises(ValueError):
            self.m.fs_create(self.key, "src/x", "dir", "text")
        with self.assertRaises(KeyError):
            self.m.fs_create("team-x/nope", "x", "file")
        os.symlink("src", os.path.join(self.root, "linkdir"))               # a symlinked parent
        with self.assertRaisesRegex(projectfs.FsError, "symbolic link"):
            self.m.fs_create(self.key, "linkdir/x.txt", "file")
        self.assertFalse(os.path.exists(os.path.join(self.root, "src/x.txt")))
        if case_insensitive(self.root):   # APFS: CONFIG resolves to config/ - refused, spelled as on disk only
            with self.assertRaises(projectfs.FsError):
                self.m.fs_create(self.key, "SRC/x.txt", "file")
        w = self._session(state="working")   # a session at work: no reason to wait (see test_ops_while_sessions_live)
        self.assertEqual(self.m.fs_create(self.key, "src/W.java", "file")["path"], "src/W.java")
        w.state = "exited"
        self.assertEqual(self.m.fs_create(self.key, "config/secrets/x.properties", "file", "k=v")["path"],
                         "config/secrets/x.properties")
        os.unlink(os.path.join(self.root, "config/secrets/x.properties"))

    # ------------------------------------------------------------ rename
    def test_rename_file_and_dir(self):
        self.assertEqual(self.m.fs_rename(self.key, "src/A.java", "src/B.java"), {"from": "src/A.java", "to": "src/B.java"})
        self.assertEqual(self._read("src/B.java"), b"class A {\n  int alpha;\n}\n")
        self.assertFalse(os.path.exists(os.path.join(self.root, "src/A.java")))
        ev = common.audit_tail(1)[0]
        self.assertEqual({k: ev[k] for k in ("event", "from", "to")}, {"event": "gui-rename", "from": "src/A.java", "to": "src/B.java"})
        os.makedirs(os.path.join(self.root, "box"))
        self.m.fs_rename(self.key, "src/B.java", "box/B.java")               # into another directory
        self.m.fs_rename(self.key, "box", "moved")                            # a directory
        self.assertTrue(os.path.isfile(os.path.join(self.root, "moved/B.java")))
        if case_insensitive(self.root):
            self.m.fs_rename(self.key, "moved/B.java", "moved/b.java")        # a change of case only
            self.assertIn("b.java", os.listdir(os.path.join(self.root, "moved")))

    def test_rename_refusals(self):
        write(self.root, "src/C.java", "c\n")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.m.fs_rename(self.key, "src/C.java", "README.md")
        for src, dst in (("README.md", ".git/R"), ("README.md", "../x"), ("src/C.java", "src/x/../C2")):
            with self.assertRaises(projectfs.FsError, msg=(src, dst)):
                self.m.fs_rename(self.key, src, dst)
        # Manual renames may change whether the isolation rule matches (files and whole directories).
        for src, dst in (("notes.txt", "src/n.txt"), ("config", "cfg"), ("config/secrets/db.properties", "db.properties")):
            self.m.fs_rename(self.key, src, dst)
            self.m.fs_rename(self.key, dst, src)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "config/secrets/db.properties")))
        # hidden -> hidden and visible -> hidden: fine without a sandbox of the tree
        self.m.fs_rename(self.key, "config/secrets/db.properties", "config/secrets/db2.properties")
        self.m.fs_rename(self.key, "config/secrets/db2.properties", "config/secrets/db.properties")
        write(self.root, "box/keep.txt", "k\n")
        self.m.fs_rename(self.key, "box", "vault")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "vault/keep.txt")))
        with self.assertRaisesRegex(ValueError, "into itself"):
            self.m.fs_rename(self.key, "box", "box/inner")
        with self.assertRaisesRegex(projectfs.FsError, "does not exist"):
            self.m.fs_rename(self.key, "src/Missing.java", "src/M.java")
        with self.assertRaisesRegex(projectfs.FsError, "does not exist"):
            self.m.fs_rename(self.key, "src/C.java", "missing/C.java")
        os.symlink("../README.md", os.path.join(self.root, "src/link.md"))   # K13: the link itself moves
        self.m.fs_rename(self.key, "src/link.md", "src/link2.md")
        self.assertEqual(os.readlink(os.path.join(self.root, "src/link2.md")), "../README.md")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "README.md")))   # its target stays
        os.unlink(os.path.join(self.root, "src/link2.md"))
        os.symlink("src", os.path.join(self.root, "linkdir"))
        with self.assertRaises(projectfs.FsError):
            self.m.fs_rename(self.key, "linkdir/C.java", "src/C3.java")
        with self.assertRaises(projectfs.FsError):
            self.m.fs_rename(self.key, "src/C.java", "linkdir/C3.java")
        if case_insensitive(self.root):
            with self.assertRaises(projectfs.FsError):
                self.m.fs_rename(self.key, "CONFIG", "cfg")                   # past the exclude by letter case
            with self.assertRaises(projectfs.FsError):
                self.m.fs_rename(self.key, "SRC/C.java", "src/C4.java")
        w = self._session(state="working", since=time.time() - 5)
        w.fsedits.append({"path": "src/C.java", "ts": time.time()})   # Claude's file of this turn
        self.m.fs_rename(self.key, "src/C.java", "src/D.java")
        self.assertTrue(os.path.exists(os.path.join(self.root, "src/D.java")))
        w.state = "waiting"

    # ------------------------------------------------------------ delete / restore
    def test_restore_and_symlink_rename_preserve_a_late_destination(self):
        stat = self.m._ops_lstat
        def intervene(dfd, name):
            result = stat(dfd, name)
            if name == destination and result is None:
                write(self.root, name, "external\n")
            return result
        for action in ("restore", "rename"):
            with self.subTest(action=action):
                destination = "new" if action == "restore" else "moved"
                if action == "restore":
                    write(self.root, "new", "original\n")
                    trash = self.m.fs_delete(self.key, "new")["trash"]
                else:
                    os.symlink("README.md", os.path.join(self.root, "linkdir"))
                with mock.patch.object(self.m, "_ops_lstat", intervene), self.assertRaisesRegex(ValueError, "exists"):
                    if action == "restore":
                        self.m.fs_restore(self.key, trash)
                    else:
                        self.m.fs_rename(self.key, "linkdir", destination)
                self.assertEqual(self._read(destination), b"external\n")
                os.unlink(os.path.join(self.root, destination))
                if action == "restore":
                    self.m.fs_restore(self.key, trash)
                    self.assertEqual(self._read("new"), b"original\n")
                    os.unlink(os.path.join(self.root, "new"))
                else:
                    self.assertTrue(os.path.islink(os.path.join(self.root, "linkdir")))

    def test_delete_to_trash_and_restore(self):
        write(self.root, "src/T.java", "trash me\n")
        r = self.m.fs_delete(self.key, "src/T.java")
        self.assertRegex(r["trash"], workbench.TRASH_ID.pattern)
        self.assertFalse(os.path.exists(os.path.join(self.root, "src/T.java")))
        tdir = os.path.join(workbench.TRASH_DIR, r["trash"])
        with open(os.path.join(tdir, "item"), "rb") as f:
            self.assertEqual(f.read(), b"trash me\n")
        meta = common.read_json(os.path.join(tdir, "meta.json"), {})
        self.assertEqual((meta["project"], meta["path"], meta["kind"]), (self.key, "src/T.java", "file"))
        self.assertEqual(common.audit_tail(1)[0]["event"], "gui-delete")
        # restore: refused while the path is taken, then back
        write(self.root, "src/T.java", "new one\n")
        with self.assertRaisesRegex(ValueError, "exists again"):
            self.m.fs_restore(self.key, r["trash"])
        os.unlink(os.path.join(self.root, "src/T.java"))
        self.assertEqual(self.m.fs_restore(self.key, r["trash"]), {"path": "src/T.java"})
        self.assertEqual(self._read("src/T.java"), b"trash me\n")
        self.assertFalse(os.path.exists(tdir))
        self.assertEqual(common.audit_tail(1)[0]["event"], "gui-restore")
        with self.assertRaises(projectfs.FsError):
            self.m.fs_restore(self.key, r["trash"])                         # gone
        # a directory
        write(self.root, "box/a.txt", "a\n")
        d = self.m.fs_delete(self.key, "box")["trash"]
        self.assertFalse(os.path.exists(os.path.join(self.root, "box")))
        self.assertEqual(self.m.fs_restore(self.key, d), {"path": "box"})
        self.assertTrue(os.path.isfile(os.path.join(self.root, "box/a.txt")))

    def test_delete_and_restore_refusals(self):
        for bad in (".git", ".git/HEAD", "../fops", ""):
            with self.assertRaises(projectfs.FsError, msg=bad):
                self.m.fs_delete(self.key, bad)
        # a directory holding a file hidden from Claude: deleted and restored (sandboxes: test_ops_while_sessions_live)
        write(self.root, "vault/keep.txt", "hidden by vault/keep.txt\n")
        v = self.m.fs_delete(self.key, "vault")["trash"]
        self.assertFalse(os.path.exists(os.path.join(self.root, "vault")))
        self.assertEqual(self.m.fs_restore(self.key, v), {"path": "vault"})
        self.assertTrue(os.path.isfile(os.path.join(self.root, "vault/keep.txt")))
        os.symlink("../README.md", os.path.join(self.root, "src/link.md"))   # K13: the link, never its target
        lt = self.m.fs_delete(self.key, "src/link.md")["trash"]
        self.assertFalse(os.path.lexists(os.path.join(self.root, "src/link.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "README.md")))
        self.assertEqual(common.read_json(os.path.join(workbench.TRASH_DIR, lt, "meta.json"), {})["kind"], "link")
        self.m.fs_restore(self.key, lt)
        self.assertEqual(os.readlink(os.path.join(self.root, "src/link.md")), "../README.md")
        os.unlink(os.path.join(self.root, "src/link.md"))
        for bad in ("../x", "x", "20261006-120000-0123abc", "20261006-120000-0123abcd/../../x"):
            with self.assertRaises(projectfs.FsError, msg=bad):
                self.m.fs_restore(self.key, bad)
        # EXDEV (the trash on another volume): refused, nothing moved, no trash entry left
        n = len(os.listdir(workbench.TRASH_DIR)) if os.path.isdir(workbench.TRASH_DIR) else 0
        real = os.rename

        def exdev(a, b, **kw):
            if str(b).endswith("/item"):
                raise OSError(errno.EXDEV, "cross-device link")
            return real(a, b, **kw)
        with mock.patch.object(workbench.os, "rename", exdev):
            with self.assertRaisesRegex(ValueError, "another volume"):
                self.m.fs_delete(self.key, "README.md")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "README.md")))
        self.assertEqual(len(os.listdir(workbench.TRASH_DIR)), n)
        # another project's trash entry, a path that is hidden by now
        write(self.root, "src/H.java", "h\n")
        t = self.m.fs_delete(self.key, "src/H.java")["trash"]
        other = os.path.realpath(_env.make_project("fops2", {"x.txt": "x\n"}))
        _env.register("team-x/fops2", other)
        with self.assertRaises(projectfs.FsError):
            self.m.fs_restore("team-x/fops2", t)
        orig = self.m.project_hidden
        live = self._session(state="ready", coverage=self._cov([]))
        with mock.patch.object(self.m, "project_hidden", lambda p: (lambda r: r.startswith("src/H") or orig(p)(r))):
            self.m.fs_restore(self.key, t)   # a policy mark does not block the human
        live.state = "exited"

    def test_ops_while_sessions_live(self):
        """Manual create / rename / delete / restore work even on paths edited in the current agent turn.
        Isolation marks and missing sandbox coverage do not restrict the human."""
        self.addCleanup(git, self.root, "clean", "-qfd", "--", "config", "vault")
        self.addCleanup(git, self.root, "checkout", "-q", "--", ".")
        write(self.root, "vault/keep.txt", "hidden by vault/keep.txt\n")
        s = self._session(state="working", since=time.time() - 60,
                          coverage=self._cov(["config/secrets", "notes.txt"]))
        # The human owns these files even when the agent edited them in this turn.
        self.m.fs_create(self.key, "src/W.java", "file", "w")
        self.m.fs_rename(self.key, "src/W.java", "src/W2.java")
        s.fsedits.append({"path": "src/A.java", "ts": time.time()})
        s.fsedits.append({"path": "README.md", "ts": time.time() - 3600})   # an earlier turn
        self.m.fs_rename(self.key, "src/A.java", "src/A2.java")
        self.m.fs_rename(self.key, "src/A2.java", "src/A.java")
        removed = self.m.fs_delete(self.key, "src")["trash"]
        self.m.fs_restore(self.key, removed)
        self.m.fs_delete(self.key, "README.md")
        # inside the over-mounted directory: invisible to the sandbox whatever happens there
        self.m.fs_create(self.key, "config/secrets/new.properties", "file", "k=v")
        self.m.fs_rename(self.key, "config/secrets/db.properties", "config/secrets/db2.properties")
        self.m.fs_rename(self.key, "notes.txt", "config/secrets/notes.txt")   # a file mountpoint moved in
        self.assertEqual(s.coverage[0]["detached"], ["notes.txt"])               # ... its over-mount is gone
        # A detached FILE mount and a newly hidden path do not block the human.
        self.m.fs_create(self.key, "notes.txt", "file", "x")
        self.m.fs_rename(self.key, "config/secrets/new.properties", "vault/keep2.txt")
        self.m.fs_write(self.key, "vault/keep.txt", "new value", self._sha("vault/keep.txt"))
        t = self.m.fs_delete(self.key, "config/secrets")["trash"]
        self.assertEqual(s.coverage[0]["detached"], ["config/secrets", "notes.txt"])
        s.state = "preflight"   # unknown coverage also does not block a restore
        self.assertEqual(self.m.fs_restore(self.key, t), {"path": "config/secrets"})

    def test_l5_counts_a_detached_over_mount_as_uncovered(self):
        """After the GUI moved a mountpoint away, a sensitive file that reappears there (an IDE, a shell)
        is visible in the sandbox: L5 must see it."""
        s = self._session(state="waiting", coverage=self._cov(["config/secrets"]))
        self.m._watch(s)
        self.assertEqual(s.watch, [])
        s.coverage[0]["detached"] = ["config/secrets"]
        self.m._watch(s)
        self.assertTrue([w for w in s.watch if w.endswith("config/secrets")], s.watch)
        # L5 is a security item of the feed, not an activity state (the session keeps waiting)
        self.assertEqual(s.state, "waiting")
        self.assertIn("security", [a["level"] for a in feed.derive_actions([feed.session_snap(s)], [], [], {}, {}, time.time(), 0)])

    def test_a_held_mountpoint_is_explained(self):
        """Docker Desktop refuses to move a directory a running container over-mounts (verified: EACCES)."""
        s = self._session(state="waiting", coverage=self._cov(["config/secrets"]))
        with mock.patch.object(workbench.os, "rename", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaisesRegex(ValueError, "over-mounted by the sandbox of session"):
                self.m.fs_delete(self.key, "config/secrets")
        self.assertNotIn("detached", s.coverage[0])   # nothing moved: nothing recorded
        self.assertTrue(os.path.isfile(os.path.join(self.root, "config/secrets/db.properties")))

    def test_unreadable_policy_and_audit(self):
        """Unreadable policy stays flagged, but does not block Files; audit still marks hidden paths."""
        self.addCleanup(git, self.root, "checkout", "-q", "--", ".")
        self.m.fs_rename(self.key, "README.md", "R2.md")
        ev = common.audit_tail(1)[0]
        self.assertEqual((ev["hidden"], ev["hidden_from"], ev["hidden_to"]), (False, False, False))
        self.m.fs_rename(self.key, "R2.md", "README.md")
        self.m.fs_create(self.key, "config/secrets/a.properties", "file", "x")
        self.assertTrue(common.audit_tail(1)[0]["hidden"])
        t = self.m.fs_delete(self.key, "config/secrets/a.properties")["trash"]
        self.assertTrue(common.audit_tail(1)[0]["hidden"])
        self.m.fs_restore(self.key, t)
        self.assertTrue(common.audit_tail(1)[0]["hidden"])
        os.unlink(os.path.join(self.root, "config/secrets/a.properties"))
        with mock.patch.object(self.m, "_base_settings", side_effect=ValueError("broken base")):
            ls = self.m.fs(self.key, "list", {"path": "."})
            self.assertEqual((ls["policy_unreadable"], ls["policy_error"]),
                             (True, "the base hole settings cannot be read: broken base"))
            self.assertFalse([e for e in ls["entries"] if e["hidden"]])        # one flag, not every file marked
            self.assertFalse(self.m.fs(self.key, "read", {"path": "notes.txt"})["hidden"])
            self.assertTrue(sessions.policy_unreadable(self.m.project_hidden(self.m.gui_project(self.key))))
            self.m.fs_rename(self.key, "src/A.java", "src/A2.java")
            self.m.fs_rename(self.key, "src/A2.java", "src/A.java")
            self.m.fs_create(self.key, "src/N.java", "file", "n")              # no sandbox: adding is fine
            live = self._session(state="waiting", coverage=self._cov([]))
            self.m.fs_create(self.key, "src/N2.java", "file", "n")
            self.m.fs_delete(self.key, "src/N.java")                          # deleting shows nothing
            live.state = "exited"
        self.assertFalse(self.m.fs(self.key, "list", {"path": "."})["policy_unreadable"])

    def _cov(self, over):
        """coverage as the preflight records it: the over-mounts and their identities pinned at the start"""
        return [{"root": self.root, "overmounts": list(over), "ids": guard.overmount_ids(self.root, over)}]

    def _net_entry(self, rel, data):
        """a trash entry as the git_run net leaves an original it could not put back (sessions._net_trash)"""
        tid = time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(4).hex()
        d = os.path.join(workbench.TRASH_DIR, tid)
        os.makedirs(d, 0o700)
        with open(os.path.join(d, "item"), "wb") as f:
            f.write(data)
        common.write_json(os.path.join(d, "meta.json"), {"project": self.key, "path": rel, "at": time.time(),
                                                         "kind": "file", "from": "git_run the original: s"})
        self.addCleanup(shutil.rmtree, d, True)
        return tid

    def test_hidden_save_and_restore_refuse_an_open_writer_and_keep_the_trash(self):
        rel = "config/secrets/db.properties"
        self._session(state="working", coverage=self._cov(["config/secrets"]))
        full = os.path.join(self.root, rel)
        before = os.stat(full)
        old = self._read(rel)
        tid = self._net_entry(rel, b"restored\n")
        with open(full, "r+b") as editor:
            with self.assertRaises(projectfs.WriteConflict):
                self.m.fs_write(self.key, rel, "mine", hashlib.sha256(old).hexdigest())
            with self.assertRaises(common.NotPinned):
                self.m.fs_restore(self.key, tid, replace=True)
            self.assertEqual(editor.read(), old)
            self.assertEqual(os.stat(full).st_mode, before.st_mode)
            self.assertTrue(os.path.isfile(os.path.join(workbench.TRASH_DIR, tid, "item")))
        self.assertEqual(self.m.fs_restore(self.key, tid, replace=True), {"path": rel, "replaced": True})
        self.assertEqual(self._read(rel), b"restored\n")
        self.assertTrue(os.path.samestat(before, os.stat(full)))

    def test_hidden_save_keeps_both_mount_identities_during_a_new_preflight(self):
        rel = "config/secrets/db.properties"
        path = os.path.join(self.root, rel)
        before = os.stat(path)
        directory = self._session(state="working", coverage=self._cov(["config/secrets"]))
        file = self._session(state="waiting", coverage=self._cov([rel]))
        starting = self._session(state="preflight", coverage=[])
        truncate = common._truncate_pinned

        def preflight(fd):
            if os.path.samestat(os.fstat(fd), before):
                starting.coverage = self._cov([rel])
                self.assertEqual(os.listdir(os.path.dirname(path)), ["db.properties"])
            truncate(fd)

        with mock.patch.object(common, "_truncate_pinned", side_effect=preflight):
            self.m.fs_write(self.key, rel, "mine", self._sha(rel))
        self.assertEqual(self._read(rel), b"mine\n")
        self.assertTrue(os.path.samestat(before, os.stat(path)))
        self.assertEqual(os.stat(path).st_mode, before.st_mode)
        self.assertEqual(guard.intact_overmounts(directory.coverage[0]), {"config/secrets"})
        for session in (file, starting):
            self.assertEqual(guard.intact_overmounts(session.coverage[0]), {rel})

    def test_restore_replace_writes_the_original_over_the_file_in_place(self):
        """2026-10-10 (the net-failed row's Restore): fs_restore(replace) puts the trash item over the existing hidden
        file - in place (the inode an over-mount may hold stays, no tmp next to it), mode kept, audited; while a
        session runs regardless of coverage. Refused: not a regular file,
        an unknown entry. A free path is restored as without replace."""
        self.addCleanup(git, self.root, "checkout", "-q", "--", ".")
        rel = "config/secrets/db.properties"
        full = os.path.join(self.root, rel)
        s = self._session(state="waiting", coverage=self._cov(["config/secrets"]))
        with open(full, "w") as f:
            f.write("db.url=attacker\n")     # what the run left there
        os.chmod(full, 0o640)
        ino = os.stat(full).st_ino
        tid = self._net_entry(rel, b"db.password=SECRET\n")
        self.assertEqual(self.m.fs_restore(self.key, tid, replace=True), {"path": rel, "replaced": True})
        with open(full) as f:
            self.assertEqual(f.read(), "db.password=SECRET\n")
        st = os.stat(full)
        self.assertEqual((st.st_ino, st.st_mode & 0o777), (ino, 0o640))
        self.assertFalse(os.path.exists(os.path.join(workbench.TRASH_DIR, tid)))
        self.assertEqual({k: common.audit_tail(1)[0][k] for k in ("event", "path", "trash", "replace", "hidden")},
                         {"event": "gui-restore", "path": rel, "trash": tid, "replace": True, "hidden": True})
        with self.assertRaises(projectfs.FsError):   # gone now
            self.m.fs_restore(self.key, tid, replace=True)
        # A changed isolation rule also does not prevent the human restoring the original.
        tid = self._net_entry("README.md", b"secret original\n")
        self.m.fs_restore(self.key, tid, replace=True)
        self.assertEqual(self._read("README.md"), b"secret original\n")
        self.assertFalse(common.audit_tail(1)[0]["hidden"])
        self.assertFalse(os.path.exists(os.path.join(workbench.TRASH_DIR, tid)))
        # not a regular file at the path
        s.state = "exited"
        tid = self._net_entry("config/secrets/d", b"x\n")
        os.makedirs(os.path.join(self.root, "config/secrets/d"))
        self.addCleanup(shutil.rmtree, os.path.join(self.root, "config/secrets/d"), True)
        with self.assertRaisesRegex(ValueError, "not a regular file"):
            self.m.fs_restore(self.key, tid, replace=True)
        # nothing at the path: back as an ordinary restore
        tid = self._net_entry("config/secrets/gone.properties", b"pw=back\n")
        self.assertEqual(self.m.fs_restore(self.key, tid, replace=True), {"path": "config/secrets/gone.properties"})
        os.unlink(os.path.join(self.root, "config/secrets/gone.properties"))
        # another project's entry: unknown here
        tid = self._net_entry(rel, b"x\n")
        common.write_json(os.path.join(workbench.TRASH_DIR, tid, "meta.json"), {"project": "team-x/other", "path": rel,
                                                                               "at": time.time(), "kind": "file"})
        with self.assertRaises(projectfs.FsError):
            self.m.fs_restore(self.key, tid, replace=True)

    def test_the_net_row_goes_only_when_every_failed_file_is_back(self):
        """feed_net_restored: a restored entry leaves the row; the row goes with the last one - unless a failed
        file had no original to restore (a file the run created), then it stays until dismissed."""
        s = self._session(state="exited")
        off = dict(feed.load_config(), enabled=False)
        with mock.patch.object(feed, "load_config", lambda: off):
            rows = lambda: [a for a in self.m.queue_summary()["actions"] if a["key"].startswith("net-failed:%s:" % s.id)]
            self.m.feed_net_failed(s, ["merge", "x"], ["a", "b"], ["t1", "t2"], restore=[{"id": "t1", "path": "a"},
                                                                                        {"id": "t2", "path": "b"}])
            self.assertEqual([(r["project"], r["trash"]) for r in rows()],
                             [(self.key, [{"id": "t1", "path": "a"}, {"id": "t2", "path": "b"}])])
            self.m.feed_net_restored("t1")
            self.assertEqual([r["trash"] for r in rows()], [[{"id": "t2", "path": "b"}]])
            self.m.feed_net_restored("t2")
            self.assertEqual(rows(), [])
            self.m.feed_net_failed(s, ["merge", "x"], ["a", "new"], ["t3"], restore=[{"id": "t3", "path": "a"}])
            self.m.feed_net_restored("t3")
            self.assertEqual(len(rows()), 1)                   # "new" has no original: the human checks it
            self.assertNotIn("trash", rows()[0])               # nothing left to restore: no button
            self.m._allowed_failed = [x for x in self.m._allowed_failed if x["session"] != s.id]

    def test_hidden_writes_with_no_live_sandbox_work_as_before(self):
        """No running session (or only ended ones): no pinned identities needed - the GUI edits, creates and
        renames hidden files as before."""
        self.addCleanup(git, self.root, "checkout", "-q", "--", ".")
        self._session(state="exited", coverage=[])
        rel = "config/secrets/db.properties"
        self.m.fs_write(self.key, rel, "db.password=E", self._sha(rel))
        self.assertEqual(self._read(rel), b"db.password=E\n")
        self.m.fs_create(self.key, "config/secrets/n.properties", "file", "n=1\n")
        self.m.fs_create(self.key, "config/secrets/d", "dir")
        self.m.fs_rename(self.key, "config/secrets/n.properties", "config/secrets/d/n.properties")
        self.assertEqual(self._read("config/secrets/d/n.properties"), b"n=1\n")
        shutil.rmtree(os.path.join(self.root, "config/secrets/d"))

    def _sha(self, rel):
        import hashlib
        with open(os.path.join(self.root, rel), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def test_non_files_callers_still_require_covered_paths(self):
        """Removing human Files blockers does not weaken automated HTTP/property write guards."""
        s = self._session(state="waiting", coverage=self._cov([]))
        with self.assertRaisesRegex(ValueError, "sees it"):
            self.m._hidden_write_guard(self.root, "notes.txt")
        with self.assertRaisesRegex(ValueError, "would see it there"):
            self.m._ops_guard(self.m.gui_project(self.key), self.root, [(None, "notes.txt")])
        s.state = "preflight"
        with self.assertRaisesRegex(ValueError, "isolation check"):
            self.m._hidden_write_guard(self.root, "notes.txt")

    def test_restore_replace_without_session_coverage(self):
        self.addCleanup(git, self.root, "checkout", "-q", "--", ".")
        self._session(state="waiting", coverage=[])
        rel = "config/secrets/db.properties"
        ino = os.stat(os.path.join(self.root, rel)).st_ino
        tid = self._net_entry(rel, b"key=restored\n")
        self.m.fs_restore(self.key, tid, replace=True)
        self.assertEqual(self._read(rel), b"key=restored\n")
        self.assertEqual(os.stat(os.path.join(self.root, rel)).st_ino, ino)

    def test_trash_prune(self):
        os.makedirs(workbench.TRASH_DIR, exist_ok=True)
        old = os.path.join(workbench.TRASH_DIR, "20200101-000000-00000000")
        new = os.path.join(workbench.TRASH_DIR, "20200101-000000-00000001")
        for d, at in ((old, time.time() - 8 * 86400), (new, time.time() - 86400)):
            os.makedirs(d, exist_ok=True)
            common.write_json(os.path.join(d, "meta.json"), {"project": "x", "path": "y", "at": at})
        workbench.Workbench._trash_prune()
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))
        shutil.rmtree(new)

    # ------------------------------------------------------------ git grep (L4)
    def _grep_tree(self):
        write(self.root, "src/Untracked.java", "// needle untracked\n")
        write(self.root, "development/analysis.md", "needle in the analyses\n")
        write(self.root, "node_modules/pkg/i.js", "needle in a dependency\n")
        write(self.root, "a:b/c:d.txt", "needle with colons\r\nÖl\n")
        write(self.root, "docs/de.md", "öl ist da\n")
        write(self.root, "src/bin.dat", b"needle\0binary", "wb")
        os.symlink("../README.md", os.path.join(self.root, "src/link.md"))   # a symlinked file
        os.symlink("src", os.path.join(self.root, "linkdir"))                # a symlinked dir

    def test_git_grep_matches_the_python_walker(self):
        self._grep_tree()
        hidden = self.m.project_hidden(self.m.gui_project(self.key))
        top = self.m.repo_top(self.root)
        self.assertEqual(top, self.root)
        g = projectfs.git_grep(self.root, top, "needle", hidden)
        p = projectfs.grep(self.root, "needle", hidden)
        self.assertEqual((g["engine"], p["engine"]), ("git", "python"))
        key = lambda r: sorted((m["path"], m["line"], m["text"]) for m in r["matches"])   # noqa: E731
        self.assertEqual(key(g), key(p))
        self.assertEqual([m["path"] for m in g["matches"]],
                         ["README.md", "a:b/c:d.txt", "development/analysis.md", "src/Untracked.java"])
        self.assertEqual(g["matches"][1]["text"], "needle with colons")       # \r dropped like split_lines
        self.assertFalse(g["truncated"])
        # case-insensitive beyond ASCII in both passes (git grep runs in a UTF-8 locale)
        g = projectfs.git_grep(self.root, top, "öl", hidden, ignore_case=True)
        p = projectfs.grep(self.root, "öl", hidden, ignore_case=True)
        self.assertEqual(key(g), key(p))
        self.assertEqual([m["path"] for m in g["matches"]], ["a:b/c:d.txt", "docs/de.md"])
        # the Manager uses git when the root is trusted; cs / limit
        r = self.m.fs(self.key, "grep", {"q": "NEEDLE"})
        self.assertEqual((r["engine"], r["matches"]), ("git", []))
        r = self.m.fs(self.key, "grep", {"q": "NEEDLE", "cs": "0"})
        self.assertEqual(len(r["matches"]), 5)                                  # notes.txt too: hidden from Claude only
        r = self.m.fs(self.key, "grep", {"q": "needle", "limit": "2"})
        self.assertEqual((len(r["matches"]), r["truncated"]), (2, True))
        r = self.m.fs(self.key, "grep", {"q": "needle", "path": "src"})
        self.assertEqual([m["path"] for m in r["matches"]], ["src/Untracked.java"])
        r = self.m.fs(self.key, "grep", {"q": "needle", "glob": "*.md"})
        self.assertEqual([m["path"] for m in r["matches"]], ["README.md", "development/analysis.md"])
        r = self.m.fs(self.key, "grep", {"q": "(?<=# Readme )needle"})        # PCRE
        self.assertEqual([m["path"] for m in r["matches"]], ["README.md"])
        with self.assertRaises(projectfs.FsError):
            self.m.fs(self.key, "grep", {"q": "x" * 501})
        r = self.m.fs(self.key, "grep", {"q": "needle", "path": "notes.txt"})   # hidden from Claude only
        self.assertEqual([m["path"] for m in r["matches"]], ["notes.txt"])
        with self.assertRaises(projectfs.FsError):
            self.m.fs(self.key, "grep", {"q": "needle", "path": ".git"})

    def test_gui_search_options_literal_word_and_per_file(self):
        """Files → IDE 1d (B9, S2): the search panel's opt-in literal / whole-word / per-file options, identical in
        git grep, its ignored-paths pass and the Python walker; without them the route stays a regex search (S6)."""
        write(self.root, "src/Calls.java", "a.place(1);\nreplace(2);\nplaces(3);\nplace (4)\n")
        write(self.root, "src/Many.java", "".join("place(%d)\n" % i for i in range(9)))
        write(self.root, "node_modules/pkg/x.js", "place(9)\n")
        write(self.root, "development/n.md", "place(7) in an ignored path\n")
        hidden = self.m.project_hidden(self.m.gui_project(self.key))
        top = self.m.repo_top(self.root)
        key = lambda r: sorted((m["path"], m["line"]) for m in r["matches"])   # noqa: E731
        for opts, want in (({"literal": True}, {"src/Calls.java": [1, 2], "src/Many.java": list(range(1, 10)),
                                                  "development/n.md": [1]}),
                           ({"literal": True, "word": True}, {"src/Calls.java": [1], "src/Many.java": list(range(1, 10)),
                                                               "development/n.md": [1]})):
            g = projectfs.git_grep(self.root, top, "place(", hidden, **opts)
            p = projectfs.grep(self.root, "place(", hidden, **opts)
            exp = sorted((f, n) for f, ns in want.items() for n in ns)
            self.assertEqual(key(g), exp, opts)
            self.assertEqual(key(p), exp, opts)
            self.assertEqual(g["regex"], "literal")
        # a regex in word mode: "place" alone, not "places" / "replace"
        r = self.m.fs(self.key, "grep", {"q": "pla[c]e", "word": "1", "path": "src"})
        self.assertEqual(key(r), [("src/Calls.java", 1), ("src/Calls.java", 4)] + [("src/Many.java", n) for n in range(1, 10)])
        # per file: a file shows at most N, the rest is counted; another file still gets its share of the limit
        r = self.m.fs(self.key, "grep", {"q": "place(", "literal": "1", "per_file": "3", "limit": "6"})
        self.assertEqual(key(r), [("development/n.md", 1), ("src/Calls.java", 1), ("src/Calls.java", 2),
                                  ("src/Many.java", 1), ("src/Many.java", 2), ("src/Many.java", 3)])
        self.assertEqual(r["more"], {"src/Many.java": 6})
        p = projectfs.grep(self.root, "place(", hidden, literal=True, per_file=3)
        self.assertEqual(p["more"], {"src/Many.java": 6})
        # the route without the options: still a regex (find usages and ⌘P /text send regexes), "more" absent
        with self.assertRaises(projectfs.FsError):
            self.m.fs(self.key, "grep", {"q": "place("})
        self.assertNotIn("more", self.m.fs(self.key, "grep", {"q": "place\\("}))
        with self.assertRaises(ValueError):
            self.m.fs(self.key, "grep", {"q": "x", "per_file": "many"})
        # the 500-character limit is the typed text's, not its escaped form (review: 400 characters of "a b " are 600
        # escaped): a literal query below the limit is searched in both engines, the ignored paths included
        long = "a b " * 100
        write(self.root, "development/long.md", long + "\n")
        p = projectfs.grep(self.root, long, hidden, literal=True)
        g = projectfs.git_grep(self.root, top, long, hidden, literal=True)
        self.assertEqual(key(p), [("development/long.md", 1)])
        self.assertEqual((key(g), g["truncated"]), ([("development/long.md", 1)], False))

    def test_git_grep_drops_a_tracked_dir_replaced_by_a_symlink(self):
        hidden = self.m.project_hidden(self.m.gui_project(self.key))
        # a tracked file whose directory the sandbox replaced by a link into a hidden directory
        os.rename(os.path.join(self.root, "src"), os.path.join(self.root, "src.real"))
        self.addCleanup(os.rename, os.path.join(self.root, "src.real"), os.path.join(self.root, "src"))
        os.symlink("config/secrets", os.path.join(self.root, "src"))
        self.addCleanup(os.unlink, os.path.join(self.root, "src"))
        r = projectfs.git_grep(self.root, self.root, "password|needle", hidden)
        self.assertFalse([m for m in r["matches"] if "SECRET" in m["text"]])
        self.assertFalse([m for m in r["matches"] if m["path"].startswith("src/")])

    def test_git_grep_uses_automatic_threads_despite_repository_config(self):
        git(self.root, "config", "grep.threads", "1")
        self.addCleanup(git, self.root, "config", "--unset", "grep.threads")
        hidden = self.m.project_hidden(self.m.gui_project(self.key))
        original = subprocess.Popen
        with mock.patch.object(subprocess, "Popen", wraps=original) as started:
            result = projectfs.git_grep(self.root, self.root, "needle", hidden)
        self.assertTrue(result["matches"])
        grep_calls = [call.args[0] for call in started.call_args_list if "grep" in call.args[0]]
        self.assertTrue(grep_calls)
        for args in grep_calls:
            self.assertIn("grep.threads=0", args)

    def test_posix_classes_in_the_python_pass(self):
        """git understands [[:digit:]]; the walker over ignored paths gets the same meaning, or says
        its answer is partial when it cannot."""
        self.assertEqual(projectfs.posix_to_python("[[:digit:]]+"), "[\\d]+")
        self.assertEqual(projectfs.posix_to_python("a[[:space:]]b"), "a[\\s]b")
        # Unicode in git (PCRE2 UCP), ASCII if translated: not translated; an escaped [: neither
        for bad in ("\\Qa.b\\E", "[[:^digit:]]", "[[:foo:]]", "[[.a.]]", "caf[[:alpha:]]", "[[:upper:]]", "\\[:digit:]"):
            self.assertIsNone(projectfs.posix_to_python(bad), bad)
        repo = os.path.realpath(tempfile.mkdtemp(prefix="piper-posix-", dir=_env.PP))
        self.addCleanup(shutil.rmtree, repo, True)
        write(repo, ".gitignore", "a/\n")
        write(repo, "t.txt", "year 2026\n")
        write(repo, "a/q.txt", "year 2027\n")
        write(repo, "a/p.txt", "no numbers here :]\n")
        git(repo, "init", "-q", "-b", "main")
        _env.register("team-x/posix", repo)
        r = self.m.fs("team-x/posix", "grep", {"q": "[[:digit:]]+"})
        self.assertEqual([m["path"] for m in r["matches"]], ["a/q.txt", "t.txt"])
        self.assertTrue(self.m.fs("team-x/posix", "grep", {"q": "[[:^digit:]]{9}"})["truncated"])

    def test_grep_nested_repository(self):
        """git grep does not enter a nested repository: the Python pass searches it."""
        repo = os.path.realpath(tempfile.mkdtemp(prefix="piper-nest-", dir=_env.PP))
        self.addCleanup(shutil.rmtree, repo, True)
        write(repo, "a.txt", "needle top\n")
        write(repo, "inner/b.txt", "needle nested\n")
        git(repo, "init", "-q", "-b", "main")
        git(os.path.join(repo, "inner"), "init", "-q", "-b", "main")
        _env.register("team-x/nest", repo)
        write(repo, "vendor/lib/c.txt", "needle deep\n")     # a repository inside an untracked directory
        git(os.path.join(repo, "vendor/lib"), "init", "-q", "-b", "main")
        r = self.m.fs("team-x/nest", "grep", {"q": "needle"})
        self.assertEqual((r["engine"], [m["path"] for m in r["matches"]]), ("git", ["a.txt", "inner/b.txt", "vendor/lib/c.txt"]))
        # a worktree's .git FILE is never a hit; an ignored dir holding a repository: its matches once
        write(repo, "inner/wt/.git", "gitdir: /x/needle\n")
        write(repo, ".gitignore", "tmp/\n")
        write(repo, "u/tmp/r/d.txt", "needle twice?\n")
        git(os.path.join(repo, "u/tmp/r"), "init", "-q", "-b", "main")
        paths = [m["path"] for m in self.m.fs("team-x/nest", "grep", {"q": "needle"})["matches"]]
        self.assertNotIn("inner/wt/.git", paths)
        self.assertEqual(paths.count("u/tmp/r/d.txt"), 1)

    def test_subdirectory_project_grep_and_turns(self):
        """A project inside a larger repository: git runs in the trusted root, paths come back
        project-relative, the rule applies to them, nothing from outside the project."""
        repo = os.path.realpath(tempfile.mkdtemp(prefix="piper-mono-", dir=_env.PP))
        self.addCleanup(shutil.rmtree, repo, True)
        write(repo, "outside.txt", "needle outside the project\n")
        write(repo, "app/src/M.java", "needle inside\n")
        write(repo, "app/notes.txt", "needle hidden\n")
        write(repo, "app/.hole/settings.json", '{"files": {"exclude": ["notes.txt"]}}')
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.email", "t@example.com")
        git(repo, "config", "user.name", "Tester")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "init")
        _env.register("team-x/mono", os.path.join(repo, "app"))
        self.assertEqual(self.m.repo_top(os.path.join(repo, "app")), repo)
        show = self.m.git_show("team-x/mono", git(repo, "rev-parse", "HEAD").strip())   # K12 + L9: the whole commit, nothing called "hidden from Claude"
        self.assertIn("needle outside the project", show)
        self.assertNotIn("withheld", show)
        r = self.m.fs("team-x/mono", "grep", {"q": "needle"})
        self.assertEqual((r["engine"], [m["path"] for m in r["matches"]]), ("git", ["notes.txt", "src/M.java"]))
        s = sessions.Session(project="team-x/mono", path=os.path.join(repo, "app"), state="working", title="mono")
        self.m.sessions[s.id] = s
        self.addCleanup(setattr, s, "hidden", True)
        now = time.time() - 5
        self.m._turn_event(s, "UserPromptSubmit", {"ts": now, "prompt": "p"})
        self.assertTrue(wait(lambda: len(s.turns) == 1 and not s.turn_busy))
        write(repo, "app/src/M.java", "changed\n")
        self.m._turn_event(s, "Stop", {"ts": now + 1})
        self.assertTrue(wait(lambda: s.turns[-1].get("to") and not s.turn_busy))
        h = self.m.turn_file_history(s.id, "src/M.java")
        self.assertEqual((h["diff_path"], [(t["add"], t["del"]) for t in h["turns"]]), ("app/src/M.java", [(1, 1)]))
        self.assertIn("+changed", self.m.turn_diff(s.id, h["turns"][0]["from"], h["turns"][0]["to"], h["diff_path"]))
        self.assertEqual(self.m.turn_file_history(s.id, "notes.txt")["diff_path"], "app/notes.txt")
        # K12: the human owns the whole repository - outside the project dir is not withheld, only .git
        self.assertEqual(self.m.turn_diff(s.id, h["turns"][0]["from"], h["turns"][0]["to"], "outside.txt"), "")
        with self.assertRaises(projectfs.FsError):
            self.m.turn_diff(s.id, h["turns"][0]["from"], h["turns"][0]["to"], ".git/config")
        self._events(s, {"ev": "PostToolUse", "ts": time.time(), "tool_name": "Edit",
                         "file_paths": [repo + "/app/src/M.java", repo + "/outside.txt", repo + "/app/notes.txt"]})
        self.assertEqual(sorted(self.m.fsedit_state(s)["paths"]), ["notes.txt", "src/M.java"])

    # ------------------------------------------------------------ File operations (S1-S3, S7, K1, K2, K10, K11, K13)
    def test_grep_falls_back_to_python_without_a_repository(self):
        plain = os.path.realpath(_env.make_project("fops-plain", {"a.txt": "needle\n"}))
        _env.register("team-x/fops-plain", plain)
        r = self.m.fs("team-x/fops-plain", "grep", {"q": "needle"})
        self.assertEqual((r["engine"], [m["path"] for m in r["matches"]]), ("python", ["a.txt"]))
        hidden = lambda r: False   # noqa: E731
        with self.assertRaises(projectfs.GrepUnavailable):
            projectfs.git_grep(plain, plain, "needle", hidden)

    # ------------------------------------------------------------ live sync (L6)
    def _events(self, s, *lines):
        os.makedirs(s.box, exist_ok=True)
        with open(os.path.join(s.box, "piper-events.jsonl"), "a") as f:
            for ln in lines:
                f.write(json.dumps(ln) + "\n")
        self.m._events(s)

    def test_post_tool_use_records_edited_files(self):
        s = self._session(state="working")
        now = time.time()
        self.assertNotIn("fsedit", [x for x in self.m.list() if x["id"] == s.id][0])
        self._events(s, {"ev": "PostToolUse", "ts": now, "tool_name": "Edit", "file_paths": [self.root + "/src/A.java"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "Write", "file_paths": ["/etc/passwd"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "Edit", "file_paths": [self.root + "/notes.txt"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "Edit",
                      "file_paths": [self.root + "/config/secrets/db.properties"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "Edit", "file_paths": [self.root + "/.git/config"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "Edit", "file_paths": [self.root + "/../fops2/x"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "apply_patch", "file_paths": ["src/B.java", "README.md"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "Bash", "file_paths": []},
                     {"ev": "PostToolUse", "ts": now - 600, "tool_name": "Edit", "file_paths": [self.root + "/old.txt"]},
                     {"ev": "PostToolUse", "ts": now, "tool_name": "Edit", "file_paths": [self.root + "/src/A.java"]})
        self.assertEqual(s.state, "working")                                 # the state machine is untouched
        st = [x for x in self.m.list() if x["id"] == s.id][0]["fsedit"]
        # files hidden from Claude are the GUI's too (2026-10-07); .git, outside and stale events are dropped
        self.assertEqual(st, {"seq": 5, "paths": ["src/A.java", "README.md", "src/B.java", "config/secrets/db.properties",
                                                  "notes.txt"], "unknown": 0})
        before = json.dumps(self.m.list(), sort_keys=True)
        self._events(s, {"ev": "PostToolUse", "ts": time.time(), "tool_name": "apply_patch", "file_paths": []})
        st = [x for x in self.m.list() if x["id"] == s.id][0]["fsedit"]
        self.assertEqual((st["seq"], st["unknown"]), (6, 6))                  # no path: the GUI re-reads every tab
        self.assertNotEqual(json.dumps(self.m.list(), sort_keys=True), before)   # the /api/state ETag moves
        self.assertEqual(s.state, "working")
        s.fsedits.extend({"path": "f%d" % i, "ts": 0} for i in range(60))
        self.assertEqual(len(s.fsedits), workbench.FSEDITS_MAX)
        self.assertEqual(len(self.m.fsedit_state(s)["paths"]), 20)

    def test_a_failing_edit_hint_never_loses_the_stop_after_it(self):
        s = self._session(state="working")
        with mock.patch.object(workbench.guard, "is_git_path", side_effect=RuntimeError("boom")):
            self._events(s, {"ev": "PostToolUse", "ts": time.time(), "tool_name": "Edit",
                             "file_paths": [self.root + "/src/A.java"]},
                         {"ev": "Stop", "ts": time.time()})
        self.assertEqual(s.state, "waiting")
        self.assertEqual(s.fsedit_seq, 0)

    def test_hook_keeps_the_path_never_the_content(self):
        out = os.path.join(tempfile.mkdtemp(prefix="piper-ev-"), "ev.jsonl")
        self.addCleanup(shutil.rmtree, os.path.dirname(out), True)

        def run(payload):
            subprocess.run([sys.executable, EVENT_PY, "PostToolUse", out], check=True, input=json.dumps(payload).encode())
            with open(out) as f:
                return json.loads(f.read().splitlines()[-1])
        r = run({"tool_name": "Edit", "tool_input": {"file_path": "/w/src/A.java", "old_string": "SECRET1",
                                                     "new_string": "SECRET2"}, "tool_response": {"x": "SECRET3"}})
        self.assertEqual((r["ev"], r["tool_name"], r["file_paths"]), ("PostToolUse", "Edit", ["/w/src/A.java"]))
        r = run({"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "/w/n.ipynb", "new_source": "SECRET4"}})
        self.assertEqual(r["file_paths"], ["/w/n.ipynb"])
        patch = "*** Begin Patch\n*** Update File: src/x.py\n*** Move to: src/y.py\n@@\n-SECRET5\n+z\n" \
                "*** Add File: new.txt\n+SECRET6\n*** Delete File: gone.txt\n*** End Patch\n"
        r = run({"tool_name": "apply_patch", "tool_input": {"input": patch}})
        self.assertEqual(r["file_paths"], ["src/x.py", "src/y.py", "new.txt", "gone.txt"])
        r = run({"tool_name": "shell", "tool_input": {"command": ["apply_patch", patch]}})
        self.assertEqual(r["file_paths"], ["src/x.py", "src/y.py", "new.txt", "gone.txt"])
        r = run({"tool_name": "Bash", "tool_input": {"command": "echo SECRET7"}})
        self.assertEqual(r["file_paths"], [])
        with open(out) as f:
            self.assertNotIn("SECRET", f.read())

    def test_git_status_marks_what_this_session_changed(self):
        write(self.root, "src/old-notes.md", "the user's scratch, before the session\n")
        s = self._session(state="working")
        now = time.time() - 10
        self.m._turn_event(s, "UserPromptSubmit", {"ts": now, "prompt": "one"})
        self.assertTrue(wait(lambda: len(s.turns) == 1 and not s.turn_busy))
        write(self.root, "src/New.java", "class New {}\n")
        self.m._turn_event(s, "Stop", {"ts": now + 1})
        self.assertTrue(wait(lambda: s.turns[-1].get("to") and not s.turn_busy))
        st = self.m.git_status(s.id)
        self.assertIn("src/New.java", st["session_files"])
        self.assertNotIn("src/old-notes.md", st["session_files"])
        self.assertIn("src/old-notes.md", [f["path"] for f in st["files"]])   # still listed, only sorted apart

    # ------------------------------------------------------------ turns per file (L9)
    def test_turn_file_history(self):
        s = self._session(state="working")
        now = time.time() - 10
        self.m._turn_event(s, "UserPromptSubmit", {"ts": now, "prompt": "one"})
        self.assertTrue(wait(lambda: len(s.turns) == 1 and not s.turn_busy))
        write(self.root, "src/A.java", "class A {\n  int beta;\n  int gamma;\n}\n")
        write(self.root, "notes.txt", "private notes TURNSECRET\n")
        self.m._turn_event(s, "Stop", {"ts": now + 1})
        self.assertTrue(wait(lambda: s.turns[-1].get("to") and not s.turn_busy))
        self.m._turn_event(s, "UserPromptSubmit", {"ts": now + 2, "prompt": "two"})
        self.assertTrue(wait(lambda: len(s.turns) == 2 and not s.turn_busy))
        write(self.root, "README.md", "# Readme\n")
        self.m._turn_event(s, "Stop", {"ts": now + 3})
        self.assertTrue(wait(lambda: s.turns[-1].get("to") and not s.turn_busy))
        self.m._turn_event(s, "UserPromptSubmit", {"ts": now + 4, "prompt": "three (open)"})
        self.assertTrue(wait(lambda: len(s.turns) == 3 and not s.turn_busy))
        write(self.root, "src/A.java", "class A {}\n")
        r = self.m.turn_file_history(s.id, "src/A.java")
        self.assertEqual(r["diff_path"], "src/A.java")
        self.assertEqual([(t["index"], t["n"], t["add"], t["del"]) for t in r["turns"]], [(2, 3, 1, 4), (0, 1, 2, 1)])
        self.assertIsNone(r["turns"][0]["to"])                               # open: compared with now
        self.assertEqual(r["turns"][1]["prompt"], "one")
        self.assertEqual([t["n"] for t in self.m.turn_file_history(s.id, "README.md")["turns"]], [2])
        self.assertEqual(self.m.turn_file_history(s.id, "src/None.java")["turns"], [])
        # a directory is not a file: its files (a hidden one among them) never show up
        self.assertEqual(self.m.turn_file_history(s.id, "src")["turns"], [])
        self.assertEqual(self.m.turn_file_history(s.id, ".")["turns"], [])
        d = self.m.turn_diff(s.id, r["turns"][1]["from"], r["turns"][1]["to"], r["diff_path"])
        self.assertIn("+  int gamma;", d)
        self.assertEqual(self.m.turn_file_history(s.id, "notes.txt")["diff_path"], "notes.txt")   # the GUI's too
        with self.assertRaises(projectfs.FsError):
            self.m.turn_file_history(s.id, ".git/config")
        for bad in ("../x", "/etc/passwd", ""):
            with self.assertRaises(ValueError, msg=bad):
                self.m.turn_file_history(s.id, bad)
        with self.assertRaises(KeyError):
            self.m.turn_file_history("nope", "README.md")

    def _rm(self, *rels):
        for rel in rels:
            p = os.path.join(self.root, rel)
            self.addCleanup(lambda p=p: os.unlink(p) if os.path.islink(p) or os.path.isfile(p) else shutil.rmtree(p, True))

    def test_s1_a_hidden_file_is_saved_while_a_session_works(self):
        """S1: a hidden file is saved while a session works (since 2026-10-07 a visible one too: the sha lock)."""
        self._session(state="working", coverage=self._cov(["notes.txt"]))   # over-mounted there
        sha = lambda rel: hashlib.sha256(self._read(rel)).hexdigest()   # noqa: E731
        self.m.fs_write(self.key, "notes.txt", "mine", sha("notes.txt"))
        self.assertEqual(self._read("notes.txt"), b"mine\n")
        self.assertTrue(common.audit_tail(1)[0]["hidden"])
        self.m.fs_write(self.key, "README.md", "x", sha("README.md"))
        self.assertEqual(self._read("README.md"), b"x\n")
        git(self.root, "checkout", "-q", "--", "README.md")

    def test_s2_an_unreadable_policy_is_one_flag(self):
        """S2: without the base settings everything stays hidden from Claude (fail closed), the GUI
        gets one flag instead of every file marked; manual operations remain available."""
        with mock.patch.object(self.m, "_base_settings", side_effect=ValueError("broken settings")):
            rule = self.m.project_hidden(self.m.gui_project(self.key))
            self.assertTrue(rule("src/A.java"))                                  # the agent's rule: fail closed
            self.assertIn("broken settings", sessions.policy_unreadable(rule))
            ls = self.m.fs(self.key, "list", {"path": "."})
            self.assertTrue(ls["policy_unreadable"])
            self.assertIn("broken settings", ls["policy_error"])
            self.assertFalse(any(e["hidden"] for e in ls["entries"]))
            rd = self.m.fs(self.key, "read", {"path": "notes.txt"})
            self.assertEqual((rd["hidden"], rd["policy_unreadable"]), (False, True))
            fl = self.m.fs(self.key, "files", {})
            self.assertEqual((fl["hidden"], fl["policy_unreadable"]), ([], True))
            gr = self.m.fs(self.key, "grep", {"q": "needle"})
            self.assertTrue(gr["policy_unreadable"] and gr["matches"] and not any(m["hidden"] for m in gr["matches"]))
            write(self.root, "README.md", "# changed\n")             # git views: fail-closed marks + the flag
            st = self.m.project_git_status(self.key)
            self.assertTrue(st["policy_unreadable"] and all(f["sensitive"] for f in st["files"]))
            git(self.root, "checkout", "-q", "--", "README.md")
            w = self._session(state="waiting", coverage=self._cov(["notes.txt"]))
            w.state = "working"                         # unreadable: treated as hidden - written in place
            ino = os.stat(os.path.join(self.root, "notes.txt")).st_ino
            self.m.fs_write(self.key, "notes.txt", "x", hashlib.sha256(self._read("notes.txt")).hexdigest())
            self.assertEqual(os.stat(os.path.join(self.root, "notes.txt")).st_ino, ino)
        ls = self.m.fs(self.key, "list", {"path": "."})
        self.assertFalse(ls["policy_unreadable"])
        self.assertTrue(next(e for e in ls["entries"] if e["name"] == "notes.txt")["hidden"])

    def test_k1_k10_k13_noise_hidden_marks_and_skipped_files(self):
        """K1: one NOISE list - flagged in the tree, left out of quick open and search unless all=1;
        K10: quick open and grep say what is hidden from Claude; K13: what was skipped is counted,
        a too large or binary read is TooLarge / Binary (413 / 415), not a missing file."""
        write(self.root, ".vscode/n.txt", "needle in noise\n")
        write(self.root, "node_modules/m.txt", "needle in deps\n")   # ignored: the Python pass
        write(self.root, ".DS_Store", "needle\n")
        write(self.root, "big/huge.txt", "needle\n" + "x" * (3 << 20))
        write(self.root, "development/huge.txt", "needle\n" + "x" * (3 << 20))
        write(self.root, "src/bin.dat", "a\0b")
        os.symlink("../README.md", os.path.join(self.root, "src/link.md"))
        self._rm(".vscode", ".DS_Store", "big", "src/bin.dat", "src/link.md")
        ents = {e["name"]: e for e in self.m.fs(self.key, "list", {"path": "."})["entries"]}
        self.assertEqual((ents[".vscode"]["noise"], ents["node_modules"]["noise"], ents["src"]["noise"]), (True, True, False))
        self.assertTrue(ents["notes.txt"]["hidden"] and not ents["README.md"]["hidden"])
        self.m._files_cache.pop(self.key, None)
        fl = self.m.fs(self.key, "files", {})
        self.assertNotIn(".vscode/n.txt", fl["files"])
        self.assertNotIn(".DS_Store", fl["files"])
        self.assertIn("notes.txt", fl["hidden"])
        self.assertIn("config/secrets/db.properties", fl["hidden"])
        self.assertNotIn("README.md", fl["hidden"])
        self.assertGreaterEqual(fl["skipped_links"], 1)
        every = self.m.fs(self.key, "files", {"all": "1"})["files"]
        self.assertTrue({".vscode/n.txt", ".DS_Store", "node_modules/m.txt"} <= set(every))
        self.assertNotIn(".vscode/n.txt", self.m.fs(self.key, "files", {})["files"])   # cached apart
        gr = self.m.fs(self.key, "grep", {"q": "needle"})
        paths = {m["path"]: m["hidden"] for m in gr["matches"]}
        self.assertEqual(gr["engine"], "git")
        self.assertFalse({".vscode/n.txt", "node_modules/m.txt", ".DS_Store"} & set(paths))
        self.assertEqual((paths["notes.txt"], paths["README.md"]), (True, False))
        self.assertEqual(gr["skipped_large"], 2)                            # git grep's + the ignored path's
        ga = self.m.fs(self.key, "grep", {"q": "needle", "all": "1"})
        self.assertTrue({".vscode/n.txt", "node_modules/m.txt", ".DS_Store"} <= {m["path"] for m in ga["matches"]})
        hidden = lambda r: False   # noqa: E731 - the Python engine (no repository) the same way
        py = projectfs.grep(self.root, "needle", hidden)
        self.assertFalse({".vscode/n.txt", ".DS_Store"} & {m["path"] for m in py["matches"]})
        self.assertGreaterEqual(py["skipped_large"], 2)
        self.assertIn(".vscode/n.txt", {m["path"] for m in projectfs.grep(self.root, "needle", hidden, all=True)["matches"]})
        with self.assertRaises(projectfs.TooLarge):
            self.m.fs(self.key, "read", {"path": "big/huge.txt"})
        with self.assertRaises(projectfs.Binary):
            self.m.fs(self.key, "read", {"path": "src/bin.dat"})
        with self.assertRaisesRegex(projectfs.FsError, "inside .git"):   # the human is not told "isolation policy"
            self.m.fs(self.key, "read", {"path": ".git/HEAD"})

    def test_k2_k11_project_git_status_and_one_hidden_mark(self):
        """K2: the git status of a project without a session; K11: the git panel marks what Files
        marks (project_hidden), not only what one session pinned."""
        write(self.root, "notes.txt", "changed\n")
        write(self.root, "README.md", "# changed\n")
        st = self.m.project_git_status(self.key)
        self.assertEqual((st["root"], st["branch"], st["policy_unreadable"]), (self.root, "main", False))
        files = {f["path"]: f["sensitive"] for f in st["files"]}
        self.assertEqual((files["notes.txt"], files["README.md"]), (True, False))
        s = self._session(excludes=[])        # pinned nothing: before K11 notes.txt was not marked here
        files = {f["path"]: f["sensitive"] for f in self.m.git_status(s.id)["files"]}
        self.assertEqual((files["notes.txt"], files["README.md"]), (True, False))
        with self.assertRaises(KeyError):
            self.m.project_git_status("team-x/nope")


if __name__ == "__main__":
    unittest.main()
