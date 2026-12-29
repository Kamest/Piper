"""Review lane and file rewind: real temporary repositories, no live daemon or agent."""
import json
import os
import secrets
import shutil
import stat
import subprocess
import threading
import time
import unittest
from unittest import mock

import _env
import common
import gitops
import sessions
from test_workbench97 import git, wait, write


class TurnReviewTest(unittest.TestCase):
    def setUp(self):
        name = "review-" + secrets.token_hex(4)
        self.root = os.path.realpath(_env.make_project(name, {
            "src/app.txt": "base\n", "index.txt": "base index\n",
            ".gitattributes": "*.txt text eol=lf\n", ".gitignore": "scratch/\n"}))
        self.key = "acme/" + name
        _env.register(self.key, self.root)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "Tester")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "Initial files")
        self.m = _env.manager(self)
        self.addCleanup(self.join_snapshot_gc)
        self.s = sessions.Session(project=self.key, path=self.root, state="waiting", idle=True)
        self.m.sessions[self.s.id] = self.s
        self.ts = time.time() - 60

    def event(self, ev, settle=True):
        self.ts += 1
        self.s.state = "working" if ev == "UserPromptSubmit" else "waiting"
        self.s.idle = ev != "UserPromptSubmit"
        self.m._turn_event(self.s, ev, {"ts": self.ts, "prompt": "Update the example"})
        self.assertTrue(wait(lambda: not self.s.turn_busy), "snapshot worker did not finish")
        if settle:   # the turn end's All turns warm-up runs in its own thread
            self.assertTrue(wait(lambda: self.s.id not in self.m._seeding), "review warm-up did not finish")

    def turn(self, data, settle=True, **files):
        self.event("UserPromptSubmit")
        write(self.root, "src/app.txt", data, "wb")
        for path, content in files.items():
            write(self.root, path, content, "wb")
        self.event("Stop", settle)
        self.assertTrue(self.s.turns[-1]["to"], "finished turn has no snapshot")

    def preview(self, n=1, undo=""):
        return self.m.turn_revert_preview(self.s.id, n, undo)

    def apply(self, preview):
        return self.m.turn_revert(self.s.id, preview["n"], preview["current"], preview["undo"])

    def read(self, path):
        with open(os.path.join(self.root, path), "rb") as f:
            return f.read()

    @staticmethod
    def join_snapshot_gc():
        """A Remove's background store gc must not run into the next test (its Git calls are counted there)."""
        for thread in threading.enumerate():
            if thread.name == "piper-snapshot-gc":
                thread.join(60)

    def store(self):
        """The repository's shared store of pinned snapshots (every session's refs)."""
        return gitops.snapshot_store(self.root)

    def git_state(self):
        return (git(self.root, "rev-parse", "HEAD"), self.read(".git/index"), git(self.root, "show-ref"))

    def test_turn_refs_are_private_and_survive_both_gcs(self):
        self.turn(b"first\r\n\x00\xff")
        tree = self.s.turns[-1]["to"]
        private = self.store()
        ref = "refs/piper/turns/" + self.s.id + "/1"
        self.assertEqual(git(self.root, "--git-dir=" + private, "rev-parse", ref).strip(), tree)
        self.assertNotIn("refs/piper/", git(self.root, "show-ref"))
        self.assertNotIn(tree, git(self.root, "cat-file", "--batch-all-objects", "--batch-check"))
        git(self.root, "gc", "--prune=now")
        git(self.root, "--git-dir=" + private, "gc", "--prune=now")
        env = gitops.snap_env(self.root, self.m._snap_objects(self.s))
        oid = gitops.tree_versions(self.root, tree, ["src/app.txt"], self.m._snap_objects(self.s))["src/app.txt"]["oid"]
        self.assertEqual(gitops.read_blob(self.root, oid, env), b"first\r\n\x00\xff")
        self.assertTrue(gitops.is_tree(self.root, self.s.turns[0]["from"], self.m._snap_objects(self.s)))

    def test_revert_exact_bytes_modes_added_files_index_head_and_durable_undo(self):
        self.turn(b"one\r\n\x00\xff")
        os.chmod(os.path.join(self.root, "src/app.txt"), 0o755)
        # Capture the executable bit in the target turn too.
        self.turn(b"two\r\n\x00\xfe")
        self.turn(b"three\n", **{"src/later.txt": b"added later\n"})
        os.chmod(os.path.join(self.root, "src/app.txt"), 0o644)
        write(self.root, "index.txt", "staged by the user\n")
        git(self.root, "add", "index.txt")
        write(self.root, "unrelated.txt", "not part of any turn\n")
        before = self.git_state()
        p = self.preview(2)
        self.assertEqual({r["path"] for r in p["files"]}, {"src/app.txt", "src/later.txt", "index.txt"})
        removed = next(r for r in p["files"] if r["path"] == "src/later.txt")
        self.assertEqual((removed["removed"], removed["added_in"]), (True, 3))
        result = self.apply(p)
        self.assertIn("src/app.txt", self.m.fsedit_state(self.s)["paths"])
        private = self.store()
        self.assertEqual(git(self.root, "--git-dir=" + private, "rev-parse", "refs/piper/turns/" + self.s.id + "/undo-" + result["undo"]).strip(), self.s.reverts[-1]["before"])
        git(self.root, "--git-dir=" + private, "gc", "--prune=now")
        self.assertEqual(self.read("src/app.txt"), b"two\r\n\x00\xfe")
        self.assertTrue(os.stat(os.path.join(self.root, "src/app.txt")).st_mode & stat.S_IXUSR)
        self.assertFalse(os.path.exists(os.path.join(self.root, "src/later.txt")))
        self.assertEqual(self.read("unrelated.txt"), b"not part of any turn\n")
        self.assertEqual(self.git_state(), before)
        self.assertEqual([t["n"] for t in self.s.turns if t.get("reverted")], [3])
        self.assertIn("src/later.txt", self.s.revert_note)
        with open(os.path.join(self.s.dir, "meta.json")) as f:
            self.s = sessions.Session(**json.load(f))   # daemon restart
        self.m.sessions[self.s.id] = self.s
        self.apply(self.preview(undo=result["undo"]))
        self.assertEqual(self.read("src/app.txt"), b"three\n")
        self.assertFalse(os.stat(os.path.join(self.root, "src/app.txt")).st_mode & stat.S_IXUSR)
        self.assertEqual(self.read("src/later.txt"), b"added later\n")
        self.assertEqual(self.read("index.txt"), b"staged by the user\n")
        self.assertEqual(self.git_state(), before)
        self.assertFalse(any(t.get("reverted") for t in self.s.turns))

    def test_unchanged_files_are_not_read_again(self):
        # Strict snapshots stream every file; one that did not change since the last turn is reused.
        real_ns, real_new = time.time_ns, gitops.hashlib.new
        with mock.patch.object(gitops.time, "time_ns", lambda: real_ns() + 10 ** 10):
            self.turn(b"one\n")
            made = []
            with mock.patch.object(gitops.hashlib, "new", lambda *a: made.append(a[1:2] and a[1].startswith(b"blob "))
                                   or real_new(*a)):
                self.turn(b"two\n")
        self.assertEqual(made.count(True), 1, "only the changed file is read again (hashed once: `add` stored its blob)")
        self.assertEqual({r["path"] for r in self.preview(1)["files"]}, {"src/app.txt"})
        gitops._BLOB_CACHE.clear()

    def seeded(self):
        """The turn end prepares All turns in its own thread: wait for it."""
        key = (self.s.id, "session", 0)
        self.assertTrue(wait(lambda: self.s.id not in self.m._seeding and key in self.m._live_last), "no All turns prepared")
        return self.m._live_last[key]

    def test_a_slow_review_warm_up_never_delays_the_next_prompts_snapshot(self):
        """Preparing All turns took seconds on a large tree inside the snapshot worker: the next prompt's
        start snapshot waited, and the agent's first edits landed in its `from` (a turn looked empty)."""
        gate, real = threading.Event(), self.m._review_seed
        self.addCleanup(gate.set)
        with mock.patch.object(self.m, "_review_seed", lambda *a, **k: gate.wait(10) and real(*a, **k)):
            self.turn(b"one\n", settle=False)
            self.assertIn(self.s.id, self.m._seeding, "the warm-up is still held")
            started = time.monotonic()
            self.event("UserPromptSubmit", settle=False)
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(self.s.turns[-1]["from"], self.s.turns[-2]["to"], "taken at once, before any edit")
            gate.set()
            self.seeded()

    def slow_snapshots(self, gate):
        real = self.m._snapshot

        def slow(s, name="snap.index", raw=True):
            if name == "review-now.index":
                gate.wait(10)
            return real(s, name, raw)
        return mock.patch.object(self.m, "_snapshot", slow)

    def test_turn_end_seeds_all_turns_and_a_slow_snapshot_serves_it_pending(self):
        """All turns took a fresh snapshot of the whole tree on every open (minutes on a large repository):
        the comparison of the turn's end is served at once and refreshed behind it."""
        self.turn(b"one\n")
        seeded = self.seeded()
        self.m.LIVE_FRESH = 600   # wall-clock independent
        self.assertEqual(seeded["result"]["to"], self.s.turns[-1]["to"])
        self.assertIs(self.m.review_files(self.s.id, "session"), seeded["result"], "right after the turn it is current")
        seeded["finished"] -= 6000
        write(self.root, "src/app.txt", b"edited after the turn\n", "wb")
        gate = threading.Event()
        with self.slow_snapshots(gate):
            started = time.monotonic()
            first = self.m.review_files(self.s.id, "session")
            self.assertLess(time.monotonic() - started, self.m.LIVE_WAIT + 1)
            self.assertTrue(first["pending"])
            self.assertEqual(first["to"], seeded["result"]["to"])
            self.assertEqual(self.m.review_diff(self.s.id, first["id"]).count("+one"), 1, "its diff still loads")
            gate.set()
            fresh = self.m.review_files(self.s.id, "session")
        self.assertFalse(fresh.get("pending"))
        self.assertNotEqual(fresh["to"], seeded["result"]["to"])
        self.assertIn("+edited after the turn", self.m.review_diff(self.s.id, fresh["id"]))

    def test_daemon_start_prepares_recent_sessions_as_pending_only(self):
        """After a restart the first Review open waited for a cold snapshot of the whole tree."""
        self.turn(b"one\n")
        self.seeded()
        self.m._live_last.clear()
        self.m.warm_reviews().join(30)
        entry = self.m._live_last.get((self.s.id, "session", 0))
        self.assertIsNotNone(entry)
        self.assertEqual(entry["result"]["to"], self.s.turns[-1]["to"])
        gate = threading.Event()
        with self.slow_snapshots(gate):
            started = time.monotonic()
            first = self.m.review_files(self.s.id, "session")
            self.assertLess(time.monotonic() - started, self.m.LIVE_WAIT + 1)
            self.assertTrue(first["pending"], "an older turn end is never served as current")
            gate.set()
            job = self.m._live_jobs.get((self.s.id, "session", 0))
            if job:
                job["done"].wait(10)
        old = dict(self.s.turns[-1], ended=time.time() - 30 * 86400)
        self.s.turns = self.s.turns[:-1] + [old]
        self.m._live_last.clear()
        self.m.warm_reviews().join(30)
        self.assertNotIn((self.s.id, "session", 0), self.m._live_last, "an old session is left alone")

    def restart(self):
        """What a daemon start loses: every comparison kept in memory."""
        with self.m._review_lock:
            self.m._live_last.clear()
            self.m._reviews.clear()

    def test_after_a_daemon_start_all_turns_opens_from_the_saved_comparison(self):
        """After a restart the first All turns open of a large session computed everything cold (93 s live)."""
        self.turn(b"one\n")
        self.seeded()
        saved = self.m._saved_review(self.s)
        self.assertEqual(stat.S_IMODE(os.stat(saved).st_mode), 0o600)
        self.restart()
        write(self.root, "src/app.txt", b"edited after the restart\n", "wb")
        gate = threading.Event()
        self.addCleanup(gate.set)
        with self.slow_snapshots(gate):
            started = time.monotonic()
            first = self.m.review_files(self.s.id, "session")
            self.assertLess(time.monotonic() - started, self.m.LIVE_WAIT + 1)
            self.assertTrue(first["pending"], "a saved comparison is never served as current")
            self.assertEqual(first["to"], self.s.turns[-1]["to"])
            self.assertEqual(self.m.review_diff(self.s.id, first["id"]).count("+one"), 1, "its diff loads")
            gate.set()
            fresh = self.m.review_files(self.s.id, "session")
        self.assertFalse(fresh.get("pending"))
        self.assertNotEqual(fresh["to"], first["to"])
        import gzip
        with gzip.open(saved, "rb") as f:
            self.assertEqual(json.loads(f.read())["public"]["to"], fresh["to"], "the fresh one replaces the file")

    def test_saved_comparisons_are_bounded_and_expire(self):
        self.turn(b"one\n")
        self.seeded()
        saved = self.m._saved_review(self.s)
        self.assertTrue(os.path.exists(saved))
        self.assertEqual([n for n in os.listdir(self.s.dir) if n.startswith(self.m.SAVED_NAME)],
                         [self.m.SAVED_NAME], "one file per session, no leftovers")
        old = time.time() - (self.m.SAVED_DAYS + 1) * 86400
        os.utime(saved, (old, old))
        self.restart()
        self.m.warm_reviews().join(30)
        self.assertGreater(os.stat(saved).st_mtime, old + 86400, "expired at daemon start (and prepared anew)")
        os.utime(saved, (old, old))
        self.restart()
        self.assertFalse(self.m._restore_review(self.s))
        self.assertFalse(os.path.exists(saved), "expired when opened")

        self.m.SAVED_MAX = 10
        self.turn(b"two\n")
        self.seeded()
        self.assertFalse(os.path.exists(saved), "too large: not kept")
        self.m.SAVED_MAX = type(self.m).SAVED_MAX

        self.turn(b"three\n")
        self.seeded()["finished"] -= 6000
        self.assertTrue(os.path.exists(saved))
        with mock.patch.object(self.m, "_review_compute", side_effect=gitops.GitError("snapshot failed")):
            with self.assertRaises(gitops.GitError):
                self.m.review_files(self.s.id, "session")
        self.assertTrue(wait(lambda: not os.path.exists(saved)), "a failure never comes back after a restart")

        self.turn(b"four\n")
        self.seeded()
        self.restart()
        self.s.turns[0] = dict(self.s.turns[0], **{"from": self.s.turns[-1]["to"]})
        self.assertFalse(self.m._restore_review(self.s), "other turns: not used")
        self.m._drop_turn_snapshots(self.s)
        self.assertFalse(os.path.exists(saved), "dropped with the session's snapshots")

    def test_turn_snapshots_keep_no_duplicates_or_crash_leftovers(self):
        self.turn(b"one\n", **{"big.bin": os.urandom(4096)})
        self.turn(b"two\n")
        env = dict(os.environ, GIT_DIR=self.store(), GIT_OBJECT_DIRECTORY=self.m._snap_objects(self.s),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=os.path.join(self.store(), "objects"))
        counts = dict(line.split(": ") for line in subprocess.run(
            ["git", "count-objects", "-v"], capture_output=True, text=True, check=True, env=env).stdout.splitlines())
        self.assertEqual(counts["prune-packable"], "0", "pinned objects are not kept loose as well")
        objects, old = self.m._snap_objects(self.s), time.time() - 2 * self.m.LEFTOVER_S
        leftovers = [os.path.join(objects, "snapshot-crashed"), os.path.join(self.s.dir, self.m.SAVED_NAME + ".tmp.crashed")]
        fresh = os.path.join(objects, "snapshot-writing")
        for path in leftovers + [fresh]:
            write(os.path.dirname(path), os.path.basename(path), b"partial", "wb")
        for path in leftovers:
            os.utime(path, (old, old))
        self.m._prune_snapshots(self.s)
        self.assertEqual([p for p in leftovers if os.path.exists(p)], [])
        self.assertTrue(os.path.exists(fresh), "a write in progress is left alone")
        self.assertEqual(self.m.review_files(self.s.id, "turn", 1)["files"][0]["path"], "big.bin")

    def test_an_open_tab_does_not_snapshot_in_a_loop(self):
        """A snapshot slower than LIVE_WAIT made every answer `pending`; each poll would start another one."""
        self.turn(b"one\n")
        self.seeded()["finished"] -= 6000
        self.m.LIVE_FRESH = 600   # wall-clock independent
        made, real = [], self.m._snapshot

        def counted(s, name="snap.index", raw=True):
            made.append(name)
            return real(s, name, raw)

        with mock.patch.object(self.m, "_snapshot", counted):
            first = self.m.review_files(self.s.id, "session")
            job = self.m._live_jobs.get((self.s.id, "session", 0))
            if job:
                job["done"].wait(10)
            for _ in range(3):   # the client's polls right after: the finished comparison answers them
                again = self.m.review_files(self.s.id, "session")
                self.assertFalse(again.get("pending"))
            self.assertEqual(made, ["review-now.index"])
            self.s.fsedit_seq += 1   # an agent edit makes it old at once
            self.m.review_files(self.s.id, "session")
            job = self.m._live_jobs.get((self.s.id, "session", 0))
            if job:
                job["done"].wait(10)
        self.assertEqual(made, ["review-now.index"] * 2)
        self.assertTrue(first)

    def test_live_review_answers_fresh_when_quick_and_never_hides_a_failure(self):
        self.turn(b"one\n")
        self.seeded()
        fresh = self.m.review_files(self.s.id, "session")
        self.assertFalse(fresh.get("pending"))
        self.m._live_last[(self.s.id, "session", 0)]["finished"] -= 60
        with mock.patch.object(self.m, "_snapshot", side_effect=gitops.GitError("host git refused: test")):
            with self.assertRaisesRegex(gitops.GitError, "refused"):
                self.m.review_files(self.s.id, "session")
        self.assertNotIn((self.s.id, "session", 0), self.m._live_last, "no older result masks the failure")
        self.m._drop_turn_snapshots(self.s)
        self.assertFalse([k for k in self.m._live_last if k[0] == self.s.id])

    def test_closed_turn_reuses_its_tree_comparison_but_reads_live_versions(self):
        self.turn(b"one\n")
        first = self.m.review_files(self.s.id, "turn", 1)
        self.m.review_diff(self.s.id, first["id"])
        write(self.root, "src/app.txt", b"changed later\n", "wb")
        calls, real = [], gitops._git

        def spy(cwd, *args, **kw):
            calls.append(args)
            return real(cwd, *args, **kw)

        with mock.patch.object(gitops, "_git", spy):
            again = self.m.review_files(self.s.id, "turn", 1)
            text = self.m.review_diff(self.s.id, again["id"])
        self.assertFalse([a for a in calls if "diff-tree" in a or "ls-tree" in a or "diff" in a], calls)
        self.assertEqual([f["path"] for f in again["files"]], [f["path"] for f in first["files"]])
        self.assertNotEqual(again["files"][0]["work_sha"], first["files"][0]["work_sha"], "the live version is read again")
        self.assertIn("+one", text)

    def test_revert_refuses_running_turn_and_stale_confirmation(self):
        self.turn(b"one\n")
        self.turn(b"two\n")
        p = self.preview()
        write(self.root, "src/app.txt", "changed after preview\n")
        with self.assertRaisesRegex(ValueError, "Files changed since the preview"):
            self.apply(p)
        self.s.state = "working"
        for action in (lambda: self.preview(), lambda: self.apply(p)):
            with self.assertRaisesRegex(ValueError, "Stop the turn first"):
                action()
        self.assertEqual(self.read("src/app.txt"), b"changed after preview\n")
        self.assertFalse(self.s.reverts)

    def test_revert_cannot_overwrite_or_delete_an_edit_during_undo_preparation(self):
        self.turn(b"one\n")
        self.turn(b"two\n", **{"src/later.txt": b"created\n"})
        pin = self.m._pin_turn
        for path in ("src/app.txt", "src/later.txt"):
            with self.subTest(path=path):
                write(self.root, "src/app.txt", "two\n")
                write(self.root, "src/later.txt", "created\n")
                preview = self.preview()
                def edit(*args, **kwargs):
                    pin(*args, **kwargs)
                    if args[2].startswith("undo-"):
                        write(self.root, path, "external\n")
                with mock.patch.object(self.m, "_pin_turn", edit), self.assertRaisesRegex(ValueError, "changed"):
                    self.apply(preview)
                self.assertEqual(self.read(path), b"external\n")

    def test_sibling_running_and_symlink_guards(self):
        self.turn(b"one\n")
        self.turn(b"two\n")
        p = self.preview()
        other = sessions.Session(project=self.key, path=self.root, state="working")
        self.m.sessions[other.id] = other
        with self.assertRaisesRegex(ValueError, "Stop the turn first"):
            self.apply(p)
        other.hidden = True
        os.unlink(os.path.join(self.root, "src/app.txt"))
        os.symlink("../index.txt", os.path.join(self.root, "src/app.txt"))
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(self.read("index.txt"), b"base index\n")

    def test_oversized_target_refused_before_any_file_write(self):
        self.turn(b"x" * ((2 << 20) + 1))
        self.turn(b"small\n")
        with self.assertRaisesRegex(ValueError, "2 MiB"):
            self.apply(self.preview())
        self.assertEqual(self.read("src/app.txt"), b"small\n")
        self.assertFalse(self.s.reverts)

    def test_partial_write_has_a_pinned_undo_and_no_false_applied_status(self):
        self.turn(b"one\n")
        self.turn(b"two\n")
        p = self.preview()
        with mock.patch.object(common, "safe_write", side_effect=OSError("fixture write refusal")):
            with self.assertRaises(OSError):
                self.apply(p)
        self.assertEqual(self.s.reverts[-1]["status"], "saved")
        self.assertEqual(common.audit_tail(1, self.s.id)[0]["status"], "saved")

    def test_review_every_changed_turn_done_prompt_push_and_persistence(self):
        self.turn(b"one\n")
        self.assertTrue(self.s.review_pending)
        self.assertEqual(self.s.review_summary["files"], 1)
        with open(os.path.join(self.s.dir, "meta.json")) as f:
            restored = sessions.Session(**json.load(f))
        self.assertTrue(restored.review_pending)
        self.assertEqual(restored.review_summary, self.s.review_summary)
        self.m.review_done(self.s.id)
        self.assertFalse(self.s.review_pending)
        self.turn(b"two\n")
        self.assertTrue(self.s.review_pending)
        self.event("UserPromptSubmit")
        self.assertFalse(self.s.review_pending)
        self.event("Stop")   # unchanged turn does not enter
        self.assertFalse(self.s.review_pending)
        self.turn(b"three\n")
        with mock.patch.object(self.m, "hidden_deletions", return_value=[]), mock.patch.object(gitops, "push", return_value={"branch": "main"}):
            self.m.git_push(self.s.id)
        self.assertFalse(self.s.review_pending)

    def test_sessions_of_one_repository_share_pinned_snapshots(self):
        """Disk audit 2026-11-13: each session copied the whole checkout into its own snapshot pack
        (0.8 GB for one repository, again for every session - 6 GB in all). Pins of all sessions of a
        repository share one store: a version is stored once, a session adds only what is new, its
        snapshots stay self-contained (the repository's gc does not matter) and readable after
        another session is removed and the store collected."""
        def du(path):
            return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(path) for f in fs)
        big = os.urandom(1 << 20)   # incompressible, like the GIFs and JARs of the audit
        write(self.root, "assets/big.bin", big, "wb")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "Big asset")
        self.turn(b"one\n")
        store = os.path.join(self.store(), "objects")
        first = du(store)
        self.assertGreater(first, len(big), "pinned self-contained: the repository's objects are copied once")
        self.assertLess(du(self.m._snap_objects(self.s)), len(big) // 4, "not into the session store")
        other = sessions.Session(project=self.key, path=self.root, state="waiting", idle=True)
        self.m.sessions[other.id] = other
        before = self.m._snapshot(other)
        write(self.root, "src/app.txt", b"other session\n", "wb")
        after = self.m._snapshot(other)
        self.m._pin_turn(other, before, "1-start")
        self.m._pin_turn(other, after, "1")
        self.assertLess(du(store) - first, len(big) // 4, "a second session stores only what is new")
        self.assertLess(du(self.m._snap_objects(other)), len(big) // 4)
        self.s.state = "exited"
        self.m.pty = mock.Mock()
        self.m.pty.call.return_value = {"ok": True}
        self.m.forget(self.s.id)
        self.join_snapshot_gc()                                           # the gc Remove schedules
        git(self.root, "--git-dir=" + self.store(), "gc", "--prune=now")  # and its grace period over
        git(self.root, "gc", "--prune=now")
        objects = self.m._snap_objects(other)
        oid = gitops.tree_versions(self.root, after, ["assets/big.bin"], objects)["assets/big.bin"]["oid"]
        self.assertEqual(gitops.read_blob(self.root, oid, gitops.snap_env(self.root, objects), 2 << 20), big)
        self.assertEqual(gitops.tree_numstat(self.root, before, after, objects)["src/app.txt"]["add"], 1)
        self.assertEqual(git(self.root, "--git-dir=" + self.store(), "for-each-ref", "--format=%(refname)").split(),
                         ["refs/piper/turns/%s/%s" % (other.id, n) for n in ("1", "1-start")])
        other.state = "exited"
        self.m.forget(other.id)
        self.join_snapshot_gc()
        loose = [os.path.join(d, f) for d, _, fs in os.walk(store) if os.path.basename(d) != "pack" for f in fs
                 if len(os.path.basename(d)) == 2]
        self.assertTrue(loose, "unreferenced objects wait loose for SNAPSHOT_PRUNE (no cruft pack)")
        self.assertEqual([n for n in os.listdir(os.path.join(store, "pack")) if n.endswith(".mtimes")], [])
        old = time.time() - 2 * 86400
        for path in loose:
            os.utime(path, (old, old))
        gitops.collect_snapshot_stores()   # the next daemon start collects them
        self.join_snapshot_gc()
        self.assertLess(du(store), len(big) // 4, "nothing pinned: the store is collected")

    def test_snapshots_pinned_by_an_older_version_stay_in_the_session(self):
        """Sessions of older versions pinned into their own repository (snap.git): readable as before and
        not copied again into the shared store; Remove deletes them."""
        tree = self.m._snapshot(self.s)
        objects, legacy = self.m._snap_objects(self.s), self.m._snap_gitdir(self.s)
        git(self.root, "init", "-q", "--bare", "--template=", legacy)
        shutil.rmtree(os.path.join(legacy, "objects"))
        os.symlink(objects, os.path.join(legacy, "objects"))
        env = dict(os.environ, GIT_DIR=legacy, GIT_OBJECT_DIRECTORY=objects,
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=os.path.join(self.root, ".git", "objects"))
        os.makedirs(os.path.join(objects, "pack"), exist_ok=True)
        subprocess.run(["git", "-C", self.root, "pack-objects", "--revs", "-q", os.path.join(objects, "pack", "pack")],
                       input=tree + "\n", text=True, env=env, check=True, capture_output=True)
        prefix = "refs/piper/turns/" + self.s.id + "/"
        for name in ("1-start", "1"):
            subprocess.run(["git", "-C", self.root, "update-ref", prefix + name, tree], env=env, check=True)
        self.s.turns = [{"n": 1, "from": tree, "to": tree, "started": 1, "ended": 2, "prompt": "Example"}]
        self.m.turns(self.s.id)
        self.assertEqual(gitops.snapshot_refs(self.root, objects, legacy)[prefix + "1"], tree)
        self.assertFalse(os.path.isfile(os.path.join(self.store(), "HEAD")) and
                         git(self.root, "--git-dir=" + self.store(), "for-each-ref", prefix + "1"),
                         "already pinned in the session: not copied")
        self.assertTrue(gitops.is_tree(self.root, tree, objects))
        # the upgrade day: the next turn pins into the shared store; Review and rewind span both stores
        self.s.turns[0]["prompt"] = "Example"
        write(self.root, "src/app.txt", b"before the new version\n", "wb")
        self.turn(b"after the new version\n")
        self.assertEqual(git(self.root, "--git-dir=" + self.store(), "for-each-ref", "--format=%(refname)").split(),
                         [prefix + "2", prefix + "2-start"])
        git(self.root, "--git-dir=" + legacy, "gc", "--prune=now")
        git(self.root, "--git-dir=" + self.store(), "gc", "--prune=now")
        git(self.root, "gc", "--prune=now")
        files = {f["path"]: f["status"] for f in self.m.turn_files(self.s.id, tree, self.s.turns[-1]["to"])["files"]}
        self.assertEqual(files, {"src/app.txt": "M"})
        self.assertFalse(any(t.get("unavailable") for t in self.m.turns(self.s.id)["turns"]))
        p = self.preview(1)
        self.assertEqual({r["path"] for r in p["files"]}, {"src/app.txt"})
        self.apply(p)
        self.assertEqual(self.read("src/app.txt"), b"base\n")
        self.s.state = "exited"
        self.m.pty = mock.Mock()
        self.m.pty.call.return_value = {"ok": True}
        self.m.forget(self.s.id)
        self.join_snapshot_gc()
        self.assertFalse(os.path.exists(legacy) or os.path.exists(objects))
        self.assertEqual(git(self.root, "--git-dir=" + self.store(), "for-each-ref"), "")

    def test_refs_removed_with_session_or_worktree(self):
        self.turn(b"one\n")
        private = self.store()

        def pinned():
            return git(self.root, "--git-dir=" + private, "for-each-ref", "refs/piper/turns/" + self.s.id + "/")
        self.assertTrue(pinned())
        self.m.forget_root(self.root)
        self.assertEqual(pinned(), "")
        self.assertFalse(os.path.exists(self.m._snap_objects(self.s)))
        self.assertFalse(self.s.turns)
        self.assertFalse(self.s.review_pending)
        # Same lifecycle method used by Remove, with the PTY explicitly stubbed.
        self.turn(b"new turn\n")
        self.assertTrue(pinned())
        self.s.state = "exited"
        self.m.pty = mock.Mock()
        self.m.pty.call.return_value = {"ok": True}
        self.m.forget(self.s.id)
        self.assertTrue(self.s.hidden)
        self.assertEqual(pinned(), "")

    def test_queued_note_uses_send_only_at_idle_and_has_no_file_contents(self):
        self.turn(b"one\n")
        self.turn(b"two\n")
        self.apply(self.preview())
        self.assertNotIn("one\n", self.s.revert_note)
        self.s.pid = 123
        self.s.state = "working"
        note, run = self.s.revert_note, self.s.request_run
        with mock.patch.object(self.m, "type_text", return_value=True) as typed:
            self.assertFalse(self.m.send(self.s.id, self.s.revert_note, idle_only=True))
            typed.assert_not_called()
            self.s.state, self.s.idle = "waiting", True
            with mock.patch.object(self.m, "auto_type_ok", return_value=True):
                self.assertTrue(self.m.send(self.s.id, self.s.revert_note, idle_only=True))
            typed.assert_called_once_with(self.s, note, idle_only=True, expected_run=run)
        self.assertEqual(self.s.revert_note, "")

    def test_old_turns_are_pinned_before_revert_is_offered(self):
        tree = self.m._snapshot(self.s)
        self.s.turns = [{"n": 1, "from": tree, "to": tree, "started": 1, "ended": 2, "prompt": "Example"}]
        self.m.turns(self.s.id)
        self.assertEqual(git(self.root, "--git-dir=" + self.store(), "rev-parse",
                             "refs/piper/turns/" + self.s.id + "/1").strip(), tree)

    def test_startup_upkeep_skips_turns_without_a_snapshot(self):
        # Regression: a turn whose start snapshot failed has "from": None; the daemon's startup
        # upkeep passed it to pin_snapshot, the TypeError killed the upkeep thread and later turns
        # and sessions were never pinned or pruned.
        tree = self.m._snapshot(self.s)
        self.s.turns = [{"n": 1, "from": None, "to": tree, "started": 1, "ended": 2, "prompt": "Example"},
                        {"n": 2, "from": tree, "to": None, "started": 3, "ended": None, "prompt": "Example"}]
        with mock.patch.object(self.m, "_sync_stack_scopes"), mock.patch.object(self.m, "_backfill_origins"):
            self.m._startup_upkeep()
        refs = git(self.root, "--git-dir=" + self.store(), "for-each-ref", "--format=%(refname)").split()
        prefix = "refs/piper/turns/" + self.s.id + "/"
        self.assertEqual(sorted(refs), [prefix + "1", prefix + "2-start"])
        with self.assertRaises(gitops.GitError):   # any other caller: a refusal, never a TypeError
            gitops.pin_snapshot(self.root, self.m._snap_objects(self.s), self.m._snap_gitdir(self.s),
                                prefix + "3", None)

    def test_startup_upkeep_is_silent_for_a_removed_checkout_and_names_a_real_failure(self):
        # Log audit 2026-11-11: every daemon start logged "snapshot upkeep <id> failed (GitError)" for
        # each ended session whose worktree had been removed, and a real failure named only its class.
        import contextlib
        import io
        tree = self.m._snapshot(self.s)
        self.s.turns = [{"n": 1, "from": tree, "to": tree, "started": 1, "ended": 2, "prompt": "Example"}]
        self.s.state = "exited"
        patches = (mock.patch.object(self.m, "_sync_stack_scopes"), mock.patch.object(self.m, "_backfill_origins"))
        out = io.StringIO()
        with patches[0], patches[1], contextlib.redirect_stdout(out), \
                mock.patch.object(self.m, "_prune_snapshots",
                                  side_effect=gitops.GitError("fatal: bad object store\nsecond line")):
            self.m._startup_upkeep()
        self.assertIn("snapshot upkeep %s failed (GitError: fatal: bad object store)" % self.s.id, out.getvalue())
        self.assertNotIn("second line", out.getvalue())
        self.s.path = self.root + "-removed"
        out = io.StringIO()
        with patches[0], patches[1], contextlib.redirect_stdout(out), \
                mock.patch.object(self.m, "_prune_snapshots") as prune:
            self.m._startup_upkeep()
        prune.assert_not_called()
        self.assertNotIn(self.s.id, out.getvalue())

    def test_startup_upkeep_batches_long_history_and_preserves_available_snapshots(self):
        tree = self.m._snapshot(self.s)
        # only this thread's Git calls: a background store gc or an earlier test's review warm-up still running
        # would land in the count at random (CI 2026-12-02: 40 against the usual 13)
        me, git_, calls = threading.get_ident(), gitops._git, []

        def counted(*a, **k):
            if threading.get_ident() == me:
                calls.append(a)
            return git_(*a, **k)
        self.s.turns = [{"n": n, "from": tree, "to": tree} for n in range(1, 61)]
        with mock.patch.object(self.m, "_sync_stack_scopes"), mock.patch.object(self.m, "_backfill_origins"), \
                mock.patch.object(self.m, "_expire_snapshots"), \
                mock.patch.object(gitops, "_git", new=counted):
            self.m._startup_upkeep()
        self.assertLess(len(calls), 40, "startup must not fork Git for each saved turn")
        refs = gitops.snapshot_refs(self.root, self.m._snap_objects(self.s), self.m._snap_gitdir(self.s))
        prefix = "refs/piper/turns/" + self.s.id + "/"
        self.assertEqual(len(refs), 120)
        self.assertEqual(refs[prefix + "60"], tree)
        calls.clear()
        with mock.patch.object(self.m, "_sync_stack_scopes"), mock.patch.object(self.m, "_backfill_origins"), \
                mock.patch.object(self.m, "_expire_snapshots"), \
                mock.patch.object(gitops, "_git", new=counted):
            self.m._startup_upkeep()
        self.assertLess(len(calls), 20, "already pinned history needs only batch checks")

    def test_startup_upkeep_keeps_valid_trees_after_a_pruned_legacy_turn(self):
        tree = self.m._snapshot(self.s)
        self.s.turns = [{"n": 0, "from": "f" * 40, "to": None},
                        {"n": 1, "from": tree, "to": tree}]
        with mock.patch.object(self.m, "_sync_stack_scopes"), mock.patch.object(self.m, "_backfill_origins"), \
                mock.patch.object(self.m, "_expire_snapshots"):
            self.m._startup_upkeep()
        refs = gitops.snapshot_refs(self.root, self.m._snap_objects(self.s), self.m._snap_gitdir(self.s))
        prefix = "refs/piper/turns/" + self.s.id + "/"
        self.assertEqual(refs, {prefix + "1-start": tree, prefix + "1": tree})

    def test_long_history_batches_snapshot_checks_and_reuses_saved_summaries(self):
        self.turn(b"one\n")
        turn = self.s.turns[0]
        self.s.turns = [dict(turn, n=n) for n in range(1, 61)]
        with mock.patch.object(gitops, "_git", wraps=gitops._git) as calls:
            self.m.turns(self.s.id)   # migrate the legacy refs once, as a batch
        self.assertLess(calls.call_count, 30, "legacy refs must also migrate without Git processes per turn")
        with mock.patch.object(gitops, "_git", wraps=gitops._git) as calls, \
                mock.patch.object(self.m, "_turn_summary", wraps=self.m._turn_summary) as summary:
            result = self.m.turns(self.s.id)
        self.assertEqual(len(result["turns"]), 60)
        self.assertFalse(any(t.get("unavailable") for t in result["turns"]))
        summary.assert_not_called()
        self.assertLess(calls.call_count, 30, "history must not start Git processes per saved turn")
        # A missing object must still be reported even when its ref is unchanged.
        oid = turn["to"]
        loose = os.path.join(self.m._snap_objects(self.s), oid[:2], oid[2:])
        if os.path.exists(loose):   # pinning keeps it packed only
            os.unlink(loose)
        # pinning packed the tree into the shared store; remove those private packs too.
        shutil.rmtree(os.path.join(self.store(), "objects", "pack"))
        result = self.m.turns(self.s.id)
        self.assertTrue(all(t.get("unavailable") for t in result["turns"]))

    def test_legacy_summary_is_computed_once_and_persisted(self):
        self.turn(b"one\n")
        self.s.turns[0].pop("summary")
        with mock.patch.object(self.m, "_turn_summary", wraps=self.m._turn_summary) as summary:
            self.assertEqual(self.m.turns(self.s.id)["turns"][0]["summary"]["files"], 1)
            self.m.turns(self.s.id)
        self.assertEqual(summary.call_count, 1)
        with open(os.path.join(self.s.dir, "meta.json")) as f:
            self.assertEqual(json.load(f)["turns"][0]["summary"]["files"], 1)

    REFUSED = ("host git refused: the repository config names programs host git would run "
               "(filter.example.clean) - remove them from .git/config (or ask the user) first")

    def failing(self, ev, error=None):
        with mock.patch.object(self.m, "_snapshot", side_effect=error or gitops.GitError(self.REFUSED)):
            self.event(ev)

    def test_failed_snapshots_preserve_boundaries_and_mark_each_affected_turn(self):
        # Regression: a refused snapshot dropped the hook silently, so one recorded turn held the
        # changes of every prompt during the refusal and Review presented it as a single turn.
        self.turn(b"one\n")
        self.event("UserPromptSubmit")                    # turn 2 starts normally
        write(self.root, "src/app.txt", b"two\n", "wb")
        self.failing("Stop")                              # ...its end is refused
        self.failing("UserPromptSubmit")                  # ...and so is the next prompt
        write(self.root, "index.txt", b"three\n", "wb")
        self.event("Stop")                                # the next snapshot works again
        self.assertEqual(len(self.s.turns), 3, "each prompt keeps its own actual boundary")
        result = self.m.turns(self.s.id)
        first, second, third = result["turns"]
        self.assertNotIn("failed", first)
        self.assertEqual([second["failed"], third["failed"]], [1, 1])
        for turn in (second, third):
            self.assertTrue(turn["unavailable"])
            self.assertIsNotNone(turn["ended"])
            self.assertNotIn("summary", turn, "missing snapshots never combine prompts' changes")
        self.assertIn("2 turn snapshots could not be taken", result["note"])
        self.assertIn("filter.example.clean", result["note"])
        with open(os.path.join(self.s.dir, "meta.json")) as f:
            restored = sessions.Session(**json.load(f))
        self.assertEqual([f["event"] for f in restored.turn_failures], ["Stop", "UserPromptSubmit"])
        self.assertNotIn("turn_failures", sessions.Session.LISTED)

    def test_failed_prompt_between_turns_keeps_its_boundary_and_hides_paths(self):
        self.turn(b"one\n")
        self.failing("UserPromptSubmit", OSError("cannot read " + self.root + "/src/app.txt"))
        write(self.root, "src/app.txt", b"between\n", "wb")
        self.failing("Stop", OSError("cannot read " + self.root + "/src/app.txt"))
        self.turn(b"after\n")
        result = self.m.turns(self.s.id)
        self.assertEqual([t.get("failed") for t in result["turns"]], [None, 2, None])
        self.assertTrue(result["turns"][1]["unavailable"])
        self.assertNotIn("summary", result["turns"][1])
        self.assertIsNone(result["turns"][1]["from"])
        self.assertTrue(result["turns"][2]["from"], "the next healthy turn has its own snapshot")
        self.assertIn("the snapshot could not be taken (OSError)", result["note"])
        self.assertNotIn(self.root, json.dumps(result))
        self.m.forget_root(self.root)
        self.assertEqual(self.s.turn_failures, [])

    def test_running_turn_claims_no_file_counts(self):
        # Regression: an open turn was summarized from-vs-from, so a long turn read "no files"
        # until its Stop, then showed everything at once.
        self.turn(b"one\n")
        self.event("UserPromptSubmit")
        write(self.root, "src/app.txt", b"still running\n", "wb")
        running = self.m.turns(self.s.id)["turns"][-1]
        self.assertIsNone(running["to"])
        self.assertNotIn("summary", running)
        self.event("Stop")
        self.assertEqual(self.m.turns(self.s.id)["turns"][-1]["summary"]["files"], 1)

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1" and shutil.which("agent-browser"),
                         "set PIPER_BROWSER_TESTS=1 for the agent-browser regression")
    def test_browser_review_is_only_a_tab_and_long_history_loads_quickly(self):
        import piperd
        self.enterContext(mock.patch.object(self.m, "_istate_at_prompt", return_value=True))
        self.turn(b"reviewed change\n")
        turn = self.s.turns[0]
        self.s.turns = [dict(turn, n=n, prompt="Example change %d" % n) for n in range(1, 121)]
        refs = "".join("update refs/piper/turns/%s/%s %s\n" % (self.s.id, name, tree)
                       for t in self.s.turns for name, tree in ((str(t["n"]) + "-start", t["from"]),
                                                              (str(t["n"]), t["to"])))
        subprocess.run(["git", "-C", self.root, "--git-dir=" + self.store(),
                        "update-ref", "--stdin"], input=refs, text=True, check=True, capture_output=True)
        self.s.review_summary["turns"] = len(self.s.turns)
        self.s.save()
        server = piperd.ThreadingHTTPServer(("127.0.0.1", 0), piperd.Handler)
        browser = "review-tab-" + self.s.id

        def cli(*args):
            r = subprocess.run(["agent-browser", "--session", browser, "--json", *args],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr).replace(common.own_token("gui"), "[token]"))
            data = json.loads(r.stdout)
            self.assertTrue(data["success"], "agent-browser action failed")
            return data.get("data", {}).get("result")

        def ready(code):
            cli("wait", "--fn", code)

        def screenshot(name):
            path = os.path.join(os.environ["TEST_SANDBOX_WORK"], name)
            cli("screenshot", path)
            print("REVIEW_SCREENSHOT " + path, flush=True)

        with mock.patch.object(piperd, "MANAGER", self.m), mock.patch.object(piperd, "PORT", server.server_port):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                cli("open", piperd.gui_url())
                cli("set", "viewport", "1440", "1000")
                ready('!!document.querySelector(".tabs button[title=\\"turn changes, line notes and Revert to here\\"]")')
                cli("click", 'button[aria-label="Overview"]')
                ready('document.querySelector(".queue")?.getBoundingClientRect().width>200')
                self.assertFalse(cli("eval", 'document.querySelector(".queue").textContent.includes("To review")'))
                screenshot("review-overview.png")
                cli("eval", '''window.reviewRequests=[];const originalFetch=window.fetch;
                    window.fetch=(url,init)=>{if(/\\/(turns|review)([/?]|$)/.test(String(url)))window.reviewRequests.push(String(url));return originalFetch(url,init)};
                    window.reviewOpened=performance.now();document.querySelector('.tabs button[title="turn changes, line notes and Revert to here"]').click();true''')
                ready('document.querySelectorAll(".tr-turn").length===120 && document.querySelector(".tr-code")?.textContent.includes("reviewed change")')
                elapsed = cli("eval", 'performance.now()-window.reviewOpened')
                self.assertLess(elapsed, 2000, "Review must show a 120-turn history in under two seconds")
                self.assertEqual(cli("eval", 'window.reviewRequests.filter(u=>u.endsWith("/turns")).length'), 1)
                self.assertEqual(cli("eval", 'window.reviewRequests.filter(u=>/\\/review\\?/.test(u)).length'), 1)
                cli("eval", 'document.querySelector(".tr-pick").click();true')
                ready('document.querySelector(".tr-diff-title")?.textContent.startsWith("turn 120")')
                cli("eval", 'window.reviewOpened=performance.now();document.querySelector(".tr-all").click();true')
                ready('document.querySelector(".tr-diff-title")?.textContent.startsWith("All turns since the session started")')
                cached = cli("eval", 'performance.now()-window.reviewOpened')
                self.assertLess(cached, 1000)
                self.assertEqual(cli("eval", 'window.reviewRequests.filter(u=>u.endsWith("/turns")).length'), 1)
                self.assertEqual(cli("eval", 'window.reviewRequests.filter(u=>/\\/review\\?/.test(u)).length'), 2)
                screenshot("review-tab.png")
                print("REVIEW_TIMING 120 turns: %.0f ms; cached comparison: %.0f ms" % (elapsed, cached), flush=True)
                # A cached comparison must also lose the inline copy when the agent acknowledges delivery.
                cli("eval", """(async()=>{
                    const {api}=await import('/piper/dist/api.js');
                    api.reviewNotes=async (sid,text)=>{window.received=[sid,text];return {data:{sent:true}}};
                    return true})()""")
                cli("click", ".tr-line.add .tr-line-no")
                cli("fill", ".tr-note-editor textarea", "Check the change")
                cli("click", ".tr-note-editor button:last-child")
                ready('!!document.querySelector(".tr-saved-note")')
                cli("click", ".tr-foot button:first-of-type")
                ready('!!window.received && document.querySelector(".tr-foot button").textContent==="Send notes to the agent"')
                sid, message = cli("eval", "window.received")
                self.assertEqual(sid, self.s.id)
                self.assertIn("Check the change", message)
                self.assertFalse(cli("eval", '!!document.querySelector(".tr-saved-note")'))
                cli("eval", 'Array.from(document.querySelectorAll(".tr-foot button")).find(b=>b.textContent==="Done reviewing").click();true')
                ready('!document.querySelector(".tr-tab-new")')
                self.assertFalse(self.s.review_pending)
                self.assertFalse(cli("eval", 'document.querySelector(".queue").textContent.includes("To review")'))
            finally:
                subprocess.run(["agent-browser", "--session", browser, "close"], capture_output=True, timeout=30)
                server.shutdown()
                server.server_close()

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1" and shutil.which("agent-browser"),
                         "set PIPER_BROWSER_TESTS=1 for the agent-browser regression")
    def test_browser_a_long_comparison_shows_its_state(self):
        """A comparison taking seconds showed a bare "Loading…" or an older result with no sign of a refresh."""
        import piperd
        self.turn(b"reviewed change\n")
        self.seeded()
        self.restart()
        os.unlink(self.m._saved_review(self.s))
        server = piperd.ThreadingHTTPServer(("127.0.0.1", 0), piperd.Handler)
        browser = "review-state-" + self.s.id

        def cli(*args):
            r = subprocess.run(["agent-browser", "--session", browser, "--json", *args],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr).replace(common.own_token("gui"), "[token]"))
            data = json.loads(r.stdout)
            self.assertTrue(data["success"], "agent-browser action failed")
            return data.get("data", {}).get("result")

        def ready(code):
            cli("wait", "--fn", code)

        def screenshot(name):
            path = os.path.join(os.environ["TEST_SANDBOX_WORK"], name)
            cli("screenshot", path)
            print("REVIEW_SCREENSHOT " + path, flush=True)

        tab = '.tabs button[title="turn changes, line notes and Revert to here"]'
        first, second = threading.Event(), threading.Event()
        self.addCleanup(first.set)
        self.addCleanup(second.set)
        gates, real = [first, second], self.m._snapshot

        def slow(s, name="snap.index", raw=True):
            if name == "review-now.index" and gates:
                gates.pop(0).wait(20)
            return real(s, name, raw)

        with mock.patch.object(piperd, "MANAGER", self.m), mock.patch.object(piperd, "PORT", server.server_port), \
                mock.patch.object(self.m, "_snapshot", slow):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                cli("open", piperd.gui_url())
                cli("set", "viewport", "1440", "1000")
                ready('!!document.querySelector(\'%s\')' % tab)
                cli("eval", 'document.querySelector(\'%s\').click();true' % tab)
                ready('document.querySelector(".tr-detail")?.textContent.includes("Comparing all turns with the working tree")'
                      ' && !!document.querySelector(".tr-detail .spinner")')
                screenshot("review-comparing.png")
                first.set()
                ready('!!document.querySelector(".tr-code") && !document.querySelector(".tr-updating")')
                self.m._live_last[(self.s.id, "session", 0)]["finished"] -= 6000
                write(self.root, "src/app.txt", b"edited while the tab is open\n", "wb")
                cli("eval", 'location.reload();true')   # a new page: no comparison cached in the client
                ready('!!document.querySelector(\'%s\')' % tab)
                cli("eval", 'document.querySelector(\'%s\').click();true' % tab)
                ready('document.querySelector(".tr-updating")?.textContent==="Updating…"'
                      ' && document.querySelector(".tr-code")?.textContent.includes("reviewed change")')
                screenshot("review-updating.png")
                second.set()
                ready('!document.querySelector(".tr-updating")'
                      ' && document.querySelector(".tr-code")?.textContent.includes("edited while the tab is open")')
            finally:
                subprocess.run(["agent-browser", "--session", browser, "close"], capture_output=True, timeout=30)
                server.shutdown()
                server.server_close()

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1" and shutil.which("agent-browser"),
                         "set PIPER_BROWSER_TESTS=1 for the agent-browser regression")
    def test_browser_distinct_turns_and_a_large_diff_stay_responsive(self):
        # Regression: each turn must show its own files; a ~1 MiB / 600-file turn must not freeze the
        # GUI; a click must mark the new turn at once (not leave the previous "No files changed.");
        # the agent's edits must not reload and redraw a finished turn's diff.
        import piperd
        self.turn(b"first change\n")                                            # turn 1: src/app.txt
        big = {"gen/file%03d.txt" % i: "".join("generated line %03d of file %03d with some text\n" % (j, i)
                                               for j in range(30)).encode() for i in range(600)}
        self.turn(b"first change\n", **big)                                     # turn 2: 600 files
        self.turn(b"first change\n")                                            # turn 3: no files
        self.turn(b"first change\n", **{"index.txt": b"fourth turn only\n"})    # turn 4: index.txt
        self.assertEqual([t["summary"]["files"] for t in self.s.turns], [1, 600, 0, 1])
        self.s.turn_failures = [{"ts": self.s.turns[3]["ended"], "event": "Stop", "reason": self.REFUSED}]
        server = piperd.ThreadingHTTPServer(("127.0.0.1", 0), piperd.Handler)
        browser = "review-large-" + self.s.id

        def cli(*args):
            r = subprocess.run(["agent-browser", "--session", browser, "--json", *args],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, (r.stdout + r.stderr).replace(common.own_token("gui"), "[token]"))
            data = json.loads(r.stdout)
            self.assertTrue(data["success"], "agent-browser action failed")
            return data.get("data", {}).get("result")

        def ready(code):
            cli("wait", "--fn", code)

        def files():
            return cli("eval", 'Array.from(document.querySelectorAll(".tr-file")).map(e=>e.dataset.file)')

        def pick(n):   # click, then read the GUI in the same task: before any response can arrive
            return cli("eval", '''(()=>{window.longTasks=[];document.querySelector('.tr-turn[data-turn="%d"] .tr-pick').click();
                const row=document.querySelector('.tr-turn[data-turn="%d"] .tr-pick');
                return {pressed:row?.getAttribute("aria-pressed"),detail:document.querySelector(".tr-detail").textContent}})()''' % (n, n))

        last = '!!document.querySelector(\'[data-file="gen/file599.txt"]\')'
        reviews = 'window.reviewRequests.filter(u=>/\\/review\\?/.test(u)).length'
        with mock.patch.object(piperd, "MANAGER", self.m), mock.patch.object(piperd, "PORT", server.server_port):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                cli("open", piperd.gui_url())
                cli("set", "viewport", "1440", "1000")
                ready('!!document.querySelector(".tabs button[title=\\"turn changes, line notes and Revert to here\\"]")')
                cli("eval", '''window.reviewRequests=[];window.longTasks=[];const originalFetch=window.fetch;
                    let frame=performance.now();const tickFrame=now=>{if(now-frame>50)window.longTasks.push(now-frame);frame=now;requestAnimationFrame(tickFrame)};requestAnimationFrame(tickFrame);
                    window.fetch=(url,init)=>{if(/\\/(turns|review)([/?]|$)/.test(String(url)))window.reviewRequests.push(String(url));return originalFetch(url,init)};true''')
                cli("eval", 'const end=performance.now()+120;while(performance.now()<end){};true')   # the probe: a known long task
                ready('window.longTasks.length>0')
                cli("eval", '''window.longTasks=[];window.reviewOpened=performance.now();
                    document.querySelector('.tabs button[title="turn changes, line notes and Revert to here"]').click();true''')
                ready('document.querySelectorAll(".tr-turn").length===4 && ' + last)
                opened = cli("eval", 'performance.now()-window.reviewOpened')
                open_tasks = cli("eval", 'window.longTasks.slice()')
                print("REVIEW_TIMING open All turns (602 files): %.0f ms, longest frame gap %.0f ms (%d over 50 ms)"
                      % (opened, max(open_tasks, default=0), len(open_tasks)), flush=True)
                self.assertEqual(len(files()), 602, "All turns lists every changed file")

                state = pick(1)
                self.assertEqual(state["pressed"], "true", "the clicked turn is marked before its diff arrives")
                self.assertNotIn("generated line", state["detail"], "the previous comparison stays on screen while loading")
                ready('document.querySelector(".tr-diff-title")?.textContent.startsWith("turn 1")')
                self.assertEqual(files(), ["src/app.txt"])
                pick(3)
                ready('document.querySelector(".tr-diff-title")?.textContent.startsWith("turn 3")')
                self.assertEqual(files(), [])
                self.assertIn("No files changed.", cli("eval", 'document.querySelector(".tr-detail").textContent'))
                state = pick(4)
                self.assertNotIn("No files changed.", state["detail"], "turn 3's empty result must not stay under turn 4")
                ready('document.querySelector(".tr-diff-title")?.textContent.startsWith("turn 4")')
                self.assertEqual(files(), ["index.txt"])
                self.assertTrue(cli("eval", 'document.querySelector(\'.tr-turn[data-turn="4"] .tr-meta\').textContent'
                                            '.startsWith("turn 4 · snapshot failed")'))
                self.assertIn("1 turn snapshot could not be taken", cli("eval", 'document.querySelector(".tr-detail").textContent'))
                shot = os.path.join(os.environ["TEST_SANDBOX_WORK"], "review-snapshot-failed.png")
                cli("screenshot", shot)
                print("REVIEW_SCREENSHOT " + shot, flush=True)
                cli("eval", 'window.reviewOpened=performance.now();true')
                pick(2)
                ready('document.querySelector(".tr-diff-title")?.textContent.startsWith("turn 2") && ' + last)
                turn2 = cli("eval", 'performance.now()-window.reviewOpened')
                turn2_tasks = cli("eval", 'window.longTasks.slice()')
                self.assertEqual(len(files()), 600)
                lines = cli("eval", 'document.querySelectorAll(".tr-line").length')
                print("REVIEW_TIMING turn 2 (600 files/%d lines): %.0f ms, longest frame gap %.0f ms (%d over 50 ms)"
                      % (lines, turn2, max(turn2_tasks, default=0), len(turn2_tasks)), flush=True)
                screenshot = os.path.join(os.environ["TEST_SANDBOX_WORK"], "review-large-turn.png")
                cli("screenshot", screenshot)
                print("REVIEW_SCREENSHOT " + screenshot, flush=True)
                self.assertLess(max(open_tasks + turn2_tasks, default=0), 400, "rendering must not freeze the GUI (frame gap)")

                # The agent keeps editing (fsedit) while a finished turn is shown: no reload, no redraw.
                cli("eval", 'window.shownNode=document.querySelector(".tr-file");true')
                before = cli("eval", reviews)
                for _ in range(3):
                    self.m._fsedit_event(self.s, {"ts": time.time(), "tool_name": "Edit",
                                                  "file_path": os.path.join(self.root, "src/app.txt")})
                    time.sleep(1.7)
                self.assertEqual(cli("eval", reviews), before, "a finished turn's comparison is not refetched")
                self.assertTrue(cli("eval", 'document.contains(window.shownNode)'), "a finished turn is not redrawn")
            finally:
                subprocess.run(["agent-browser", "--session", browser, "close"], capture_output=True, timeout=30)
                server.shutdown()
                server.server_close()

    def test_subproject_notes_use_the_agents_relative_paths(self):
        self.key = "acme/subproject"
        _env.register(self.key, os.path.join(self.root, "src"))
        self.s.project, self.s.path = self.key, os.path.join(self.root, "src")
        self.turn(b"one\n")
        self.turn(b"two\n")
        self.assertEqual(self.m.review_files(self.s.id)["root"], self.root)
        self.apply(self.preview())
        self.assertIn("- app.txt", self.s.revert_note)
        self.assertNotIn("- src/app.txt", self.s.revert_note)

    def test_hidden_undo_refuses_an_open_writer_and_preserves_the_original_undo(self):
        rel = "config/secrets/config.txt"
        self.turn(b"same\n", **{rel: b"one\n"})
        self.turn(b"same\n", **{rel: b"two\n"})
        self.s.state = "exited"
        full = os.path.join(self.root, rel)
        before = os.stat(full)
        result = self.apply(self.preview())
        self.assertEqual(self.read(rel), b"one\n")
        preview = self.preview(undo=result["undo"])
        with open(full, "r+b"), self.assertRaises(common.NotPinned):
            self.apply(preview)
        self.assertEqual(self.read(rel), b"one\n")
        self.assertFalse(self.s.reverts[0]["undone"])
        self.assertEqual(self.s.reverts[-1]["status"], "saved")
        self.assertNotIn(rel, self.s.revert_note)
        self.apply(self.preview(undo=result["undo"]))
        self.assertEqual(self.read(rel), b"two\n")
        self.assertTrue(self.s.reverts[0]["undone"])
        self.assertTrue(os.path.samestat(before, os.stat(full)))

    def test_hidden_file_guard_and_notes_keep_hidden_names_from_agent(self):
        self.turn(b"one\n", **{"config/secrets/config.txt": b"fixture one\n"})
        self.turn(b"two\n", **{"config/secrets/config.txt": b"fixture two\n"})
        p = self.preview()
        with mock.patch.object(self.m, "_hidden_write_guard", side_effect=ValueError("hidden write refused")):
            with self.assertRaisesRegex(ValueError, "hidden write refused"):
                self.apply(p)
        self.assertFalse(self.s.reverts)
        self.s.state = "exited"   # no sandbox can see the restored bytes
        self.apply(self.preview())
        self.assertNotIn("config/secrets/config.txt", self.s.revert_note)
        events = json.dumps(common.audit_tail(20, self.s.id))
        self.assertNotIn("fixture one", events)
        self.assertNotIn("fixture two", events)


if __name__ == "__main__":
    unittest.main()
