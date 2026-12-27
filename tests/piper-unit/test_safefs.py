"""The session config dir is sandbox-writable: planted symlinks must never redirect piperd."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import _env  # noqa: F401
import common
import digest
import sessioncfg


class SafeFsTest(unittest.TestCase):
    def setUp(self):
        self.cfg = tempfile.mkdtemp()
        self.outside = tempfile.mkdtemp()
        self.secret = os.path.join(self.outside, "secret")
        with open(self.secret, "w") as f:
            f.write("TOP-SECRET")

    def test_read_refuses_symlinked_file_and_parent(self):
        os.symlink(self.secret, os.path.join(self.cfg, "piper-events.jsonl"))
        with self.assertRaises(OSError):
            common.safe_read(self.cfg, "piper-events.jsonl")
        os.symlink(self.outside, os.path.join(self.cfg, "projects"))
        with self.assertRaises(OSError):
            common.safe_read(self.cfg, "projects/secret")
        with self.assertRaises(OSError):
            common.safe_read(self.cfg, "../" + os.path.basename(self.outside) + "/secret")

    def test_write_replaces_planted_symlink_without_following(self):
        os.makedirs(os.path.join(self.cfg, "piper-mailbox", "in"))
        target = os.path.join(self.cfg, "piper-mailbox", "in", "abc.json")
        os.symlink(self.secret, target)
        common.safe_write(self.cfg, "piper-mailbox/in/abc.json", b'{"ok":true}')
        self.assertEqual(open(self.secret).read(), "TOP-SECRET")
        self.assertFalse(os.path.islink(target))
        self.assertEqual(json.load(open(target)), {"ok": True})

    def test_write_through_symlinked_dir_refused(self):
        os.makedirs(os.path.join(self.cfg, "piper-mailbox"))
        os.symlink(self.outside, os.path.join(self.cfg, "piper-mailbox", "in"))
        with self.assertRaises(OSError):
            common.safe_write(self.cfg, "piper-mailbox/in/x.json", b"{}")
        self.assertEqual(sorted(os.listdir(self.outside)), ["secret"])

    def test_write_only_accepts_a_named_file_relative_to_the_open_root(self):
        target = Path(self.cfg, "units")
        for rel in ("/units", "units/", "units/.", "", ".", "../units", "units\0",
                    "dir/../units", "../" + Path(self.cfg).name + "/units", str(target), b"units"):
            with self.subTest(rel=rel):
                target.write_bytes(b"16")
                with self.assertRaises(common.UnsafePath):
                    common.safe_write(self.cfg, rel, b"17", expected=target.stat())
                self.assertEqual(target.read_bytes(), b"16")
        common.safe_write(self.cfg, "./units", b"17", expected=target.stat())
        self.assertEqual(target.read_bytes(), b"17")

    def test_write_preserves_a_nested_name_inside_the_reviewed_directory(self):
        root = Path(self.cfg, "project")
        (root / "nested").mkdir(parents=True)
        sibling = Path(self.cfg, "project-other")
        sibling.mkdir()
        name = "data..1.txt"
        for opts in ({"create": True}, {"in_place": True, "create": True}):
            with self.subTest(opts=opts), self.assertRaises(common.UnsafePath):
                common.safe_write(str(root), "../project-other/" + name, b"wrong", **opts)
        self.assertEqual(list(sibling.iterdir()), [])
        common.safe_write(str(root) + "/.", "nested/./" + name, b"ok", create=True)
        self.assertEqual((root / "nested" / name).read_bytes(), b"ok")

    def test_change_at_publication_is_preserved(self):
        target = Path(self.cfg, "units")
        for change in ("replace", "edit", "remove", "link"):
            with self.subTest(change=change):
                target.unlink(missing_ok=True)
                target.write_bytes(b"16")
                st = target.stat()
                # Interleave a second editor at the actual publication syscall,
                # after every precondition has succeeded.
                publish = common._exchange
                def race(*args, **kwargs):
                    if call.call_count == 1:
                        if change == "replace":
                            other = target.with_name("external")
                            other.write_bytes(b"91")
                            other.rename(target)
                        elif change == "edit":
                            target.write_bytes(b"91")
                            os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
                        else:
                            target.unlink()
                            if change == "link":
                                target.symlink_to(self.secret)
                    return publish(*args, **kwargs)
                with mock.patch.object(common, "_exchange", side_effect=race) as call:
                    with self.assertRaises(common.NotPinned):
                        common.safe_write(self.cfg, "units", b"17", expected=st)
                self.assertEqual(os.listdir(self.cfg), [] if change == "remove" else ["units"])
                if change == "link":
                    self.assertTrue(target.is_symlink())
                    self.assertEqual(Path(self.secret).read_text(), "TOP-SECRET")
                elif change != "remove":
                    self.assertEqual(target.read_bytes(), b"91")

    def test_another_save_during_reversal_preserves_both_external_edits(self):
        target = Path(self.cfg, "units")
        target.write_bytes(b"16")
        exchange = common._exchange
        def race(*args):
            other = target.with_name("external")
            other.write_bytes(b"91" if call.call_count == 1 else b"92")
            other.rename(target)
            exchange(*args)
        with mock.patch.object(common, "_exchange", side_effect=race) as call:
            with self.assertRaisesRegex(common.WriteInterference, "Check both") as error:
                common.safe_write(self.cfg, "units", b"17", expected=target.stat())
        retained, = target.parent.glob(".piperd-*")
        self.assertIn(retained.name, str(error.exception))
        self.assertEqual((target.read_bytes(), retained.read_bytes()), (b"91", b"92"))

    def test_no_destructive_fallback_if_exchange_is_unavailable(self):
        target = Path(self.cfg, "units")
        target.write_bytes(b"16")
        with mock.patch.object(common, "_exchange", side_effect=OSError("unsupported")), self.assertRaises(OSError):
            common.safe_write(self.cfg, "units", b"17", expected=target.stat())
        self.assertEqual(os.listdir(self.cfg), ["units"])
        self.assertEqual(target.read_bytes(), b"16")

    def test_checked_replace_honors_a_writer_lock(self):
        import fcntl
        target = Path(self.cfg, "units")
        target.write_bytes(b"16")
        with target.open("rb") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            with self.assertRaises(common.NotPinned):
                common.safe_write(self.cfg, "units", b"17", expected=target.stat())
        self.assertEqual(target.read_bytes(), b"16")
        self.assertEqual(os.listdir(self.cfg), ["units"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS open file checks")
    def test_a_sole_read_open_needs_no_process_scan_and_an_event_observer_allows_save(self):
        target = Path(self.cfg, "units")
        target.write_bytes(b"16")
        with mock.patch.object(common, "_mac_check_holders", wraps=common._mac_check_holders) as scan:
            common.safe_write(self.cfg, "units", b"17", expected=target.stat())
            scan.assert_not_called()
        observer = os.open(target, os.O_EVTONLY)
        try:
            common.safe_write(self.cfg, "units", b"18", expected=target.stat())
        finally:
            os.close(observer)
        self.assertEqual(target.read_bytes(), b"18")
        self.assertEqual(os.listdir(self.cfg), ["units"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS open file checks")
    def test_an_independent_writer_can_finish_on_the_original_after_a_refused_save(self):
        target = Path(self.cfg, "units")
        target.write_bytes(b"16")
        before = target.stat()
        code = ("import sys\nwith open(sys.argv[1], 'r+b') as f:\n"
                "    print('open', flush=True)\n    if sys.stdin.readline(): f.write(b'91')\n")
        with subprocess.Popen([sys.executable, "-c", code, str(target)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as writer:
            try:
                self.assertEqual(writer.stdout.readline(), b"open\n")
                with self.assertRaises(common.NotPinned):
                    common.safe_write(self.cfg, "units", b"17", expected=before)
                self.assertTrue(os.path.samestat(target.stat(), before))
                writer.communicate(b"finish\n", timeout=5)
                self.assertEqual(writer.returncode, 0)
            finally:
                if writer.poll() is None:
                    writer.kill()
        self.assertEqual(target.read_bytes(), b"91")
        self.assertEqual(os.listdir(self.cfg), ["units"])

    def test_writer_opened_at_publication_still_has_the_reviewed_path(self):
        target = Path(self.cfg, "units")
        for operation in ("replace", "remove", "hidden_remove"):
            with self.subTest(operation=operation):
                target.write_bytes(b"16")
                st = target.stat()
                action = "_exchange" if operation == "replace" else "rename_exclusive"
                publish = getattr(common, action)
                writers = []

                def at_publish(*args):
                    if not writers:
                        writers.append(target.open("r+b"))
                    publish(*args)

                try:
                    with mock.patch.object(common, action, side_effect=at_publish), self.assertRaises(common.NotPinned):
                        if operation == "replace":
                            common.safe_write(self.cfg, "units", b"17", expected=st)
                        else:
                            common.remove_checked(self.cfg, "units", st, hidden=operation == "hidden_remove")
                finally:
                    for writer in writers:
                        with writer:
                            writer.write(b"91")
                self.assertTrue(os.path.samestat(st, target.stat()))
                self.assertEqual(target.read_bytes(), b"91")
                self.assertEqual(os.listdir(self.cfg), ["units"])

    def test_writer_on_the_reversed_publication_keeps_a_recovery_path(self):
        target = Path(self.cfg, "units")
        target.write_bytes(b"16")
        exchange = common._exchange
        writers = []

        def intervene(*args):
            if call.call_count == 1:
                target.write_bytes(b"91")
            else:
                writers.append(target.open("r+b"))
            exchange(*args)

        try:
            with mock.patch.object(common, "_exchange", side_effect=intervene) as call:
                with self.assertRaisesRegex(ValueError, "Check both") as error:
                    common.safe_write(self.cfg, "units", b"17", expected=target.stat())
        finally:
            for writer in writers:
                with writer:
                    writer.write(b"92")
        retained, = target.parent.glob(".piperd-*")
        self.assertIn(retained.name, str(error.exception))
        self.assertEqual((target.read_bytes(), retained.read_bytes()), (b"91", b"92"))

    def test_checked_removal_restores_a_late_edit_without_replacing_a_third_file(self):
        target = Path(self.cfg, "units")
        move = common.rename_exclusive
        for hidden in (False, True):
            for third in (False, True):
                with self.subTest(hidden=hidden, third=third):
                    target.write_bytes(b"16")
                    def intervene(*args):
                        if call.call_count == 1:
                            target.write_bytes(b"91")
                        elif third:
                            target.write_bytes(b"92")
                        move(*args)
                    with mock.patch.object(common, "rename_exclusive", side_effect=intervene) as call:
                        with self.assertRaises(ValueError) as error:
                            common.remove_checked(self.cfg, "units", target.stat(), hidden=hidden)
                    self.assertEqual(target.read_bytes(), b"92" if third else b"91")
                    if third:
                        folder = Path(common.RECOVERED_DIR if hidden else self.cfg)
                        name = call.call_args_list[0].args[3]
                        self.assertIn(name, str(error.exception))
                        self.assertEqual((folder / name).read_bytes(), b"91")
                        (folder / name).unlink()
                    self.assertEqual(os.listdir(self.cfg), ["units"])

    def test_credentials_copy_back_refuses_symlink(self):
        os.symlink(self.secret, os.path.join(self.cfg, ".credentials.json"))
        self.assertFalse(sessioncfg.copy_back_credentials(self.cfg, ""))
        self.assertFalse(os.path.exists(os.path.join(common.TEMPLATE_DIR, ".credentials.json")))

    def test_digest_ignores_symlinked_transcript(self):
        d = os.path.join(self.cfg, "projects", "-p")
        os.makedirs(d)
        with open(os.path.join(self.outside, "t.jsonl"), "w") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "other session secret"}}) + "\n")
        os.symlink(os.path.join(self.outside, "t.jsonl"), os.path.join(d, "s.jsonl"))
        self.assertEqual(digest.digest(self.cfg, None), [])
        with open(os.path.join(d, "real.jsonl"), "w") as f:
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "hi token=abc"}]}}) + "\n")
        self.assertEqual(digest.digest(self.cfg, None), [{"role": "assistant", "text": "hi token=[scrubbed]", "ts": None}])

    def test_rebuild_starts_fresh_and_keeps_only_transcripts_and_login(self):
        cfg = os.path.join(tempfile.mkdtemp(), "claude")
        sessioncfg.build(cfg, "/home/in", "session")
        os.makedirs(os.path.join(cfg, "projects", "-p"))
        open(os.path.join(cfg, "projects", "-p", "a.jsonl"), "w").close()
        os.makedirs(os.path.join(cfg, ".hole"))
        open(os.path.join(cfg, ".hole", "settings.json"), "w").write("{broken")
        os.symlink(self.outside, os.path.join(cfg, "skills"))
        with open(os.path.join(cfg, ".credentials.json"), "w") as f:
            f.write('{"claudeAiOauth": {}}')
        sessioncfg.build(cfg, "/home/in", "session")
        self.assertTrue(os.path.exists(os.path.join(cfg, "projects", "-p", "a.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(cfg, ".hole")))
        self.assertFalse(os.path.islink(os.path.join(cfg, "skills")))
        self.assertEqual(json.load(open(os.path.join(cfg, ".credentials.json"))), {"claudeAiOauth": {}})
        self.assertEqual(sorted(os.listdir(self.outside)), ["secret"])
        self.assertEqual([n for n in os.listdir(os.path.dirname(cfg)) if ".prev-" in n], [])


class JournalTest(unittest.TestCase):
    """overwrite_in_place: a file hidden from Claude is rewritten in its own inode (an over-mount stays),
    and a redo journal under $PIPER_HOME makes that crash-safe."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.f = os.path.join(self.root, "secret.properties")
        with open(self.f, "wb") as fh:
            fh.write(b"db.password=old\n")
        os.chmod(self.f, 0o640)
        import shutil
        for d in (common.JOURNAL_DIR, common.RECOVERED_DIR):
            shutil.rmtree(d, ignore_errors=True)

    def _crash(self, new: bytes, file_now: bytes | None):
        """the journal of a write that died after its commit record, the file as the crash left it"""
        old = Path(self.f).read_bytes()
        with mock.patch.object(common, "safe_write", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                common.overwrite_in_place(self.root, "secret.properties", new, old, mode=0o640, exact_mode=True)
        if file_now is None:
            os.unlink(self.f)
        else:
            with open(self.f, "r+b") as fh:   # in place, like the interrupted write
                fh.truncate(0)
                fh.write(file_now)

    def test_locked_hidden_file_is_never_truncated_or_replayed(self):
        import fcntl
        old = Path(self.f).read_bytes()
        with open(self.f, "rb") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            with self.assertRaises(common.NotPinned):
                common.overwrite_in_place(self.root, "secret.properties", b"new", old, expected=os.stat(self.f))
        self.assertEqual(common.journal_recover(), [])
        self.assertEqual(Path(self.f).read_bytes(), old)

    def test_journal_requires_the_actual_previous_contents(self):
        Path(self.f).write_bytes(b"91")
        with self.assertRaises(common.NotPinned):
            common.overwrite_in_place(self.root, "secret.properties", b"17", b"16")
        self.assertEqual(Path(self.f).read_bytes(), b"91")
        self.assertEqual(common.journal_recover(), [])

    def test_independent_writer_at_the_truncate_cannot_lose_a_successful_edit(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        before = target.stat()
        truncate = common._truncate_pinned
        attempts = []
        writer = """
import errno, os, sys
try:
    fd = os.open(sys.argv[1], os.O_WRONLY | os.O_NONBLOCK | os.O_TRUNC)
except OSError as exc:
    if exc.errno not in (errno.EACCES, errno.EPERM, errno.EWOULDBLOCK):
        raise
    print("busy")
else:
    os.write(fd, b"91")
    os.close(fd)
    print("written")
"""
        def intervene(fd):
            if os.path.samestat(os.fstat(fd), before):
                attempts.append(subprocess.check_output(
                    [sys.executable, "-I", "-c", writer, str(target)], timeout=5).strip())
            truncate(fd)

        with mock.patch.object(common, "_truncate_pinned", side_effect=intervene):
            common.overwrite_in_place(self.root, target.name, b"17", b"16", expected=before)
        self.assertEqual(attempts, [b"busy"], (attempts, target.read_bytes()))
        self.assertEqual(target.read_bytes(), b"17")
        self.assertTrue(os.path.samestat(before, target.stat()))
        self.assertEqual(target.stat().st_mode, before.st_mode)
        self.assertEqual(common.journal_recover(), [])

    def test_open_writer_refused_before_truncate_even_without_flock(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        before = target.stat()
        child = """
import sys
with open(sys.argv[1], 'r+b') as out:
    print('open', flush=True)
    if sys.stdin.readline():
        out.write(b'91')
"""
        with subprocess.Popen([sys.executable, "-I", "-c", child, str(target)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
            try:
                self.assertEqual(writer.stdout.readline(), b"open\n")
                with self.assertRaises(common.NotPinned):
                    common.overwrite_in_place(self.root, target.name, b"17", b"16", expected=before)
                self.assertEqual(target.read_bytes(), b"16")
                self.assertEqual(target.stat().st_mode, before.st_mode)
            finally:
                writer.communicate(b"go\n", timeout=5)
        self.assertEqual(writer.returncode, 0)
        self.assertEqual(common.journal_recover(), [])
        self.assertEqual(target.read_bytes(), b"91")

    def test_blocking_open_during_truncate_cannot_lose_a_successful_edit(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        before = target.stat()
        truncate = common._truncate_pinned
        checked = common._truncate_checked
        child = """
import sys
from pathlib import Path
print("ready", flush=True)
input()
if sys.platform.startswith("linux"):
    # Even an owner who explicitly restores write access must still wait on the lease.
    Path(sys.argv[1]).chmod(0o640)
print("opening", flush=True)
try:
    Path(sys.argv[1]).write_bytes(b"91")
except PermissionError:
    print("refused")
else:
    print("written")
"""
        with subprocess.Popen([sys.executable, "-I", "-c", child, self.f],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
            self.assertEqual(writer.stdout.readline(), b"ready\n")

            def at_truncate(fd):
                writer.stdin.write(b"go\n")
                writer.stdin.flush()
                self.assertEqual(writer.stdout.readline(), b"opening\n")
                if sys.platform.startswith("linux"):
                    with self.assertRaises(subprocess.TimeoutExpired):
                        writer.wait(timeout=0.2)   # a lease defers a blocking open
                else:
                    writer.wait(timeout=5)  # a denied open returns immediately
                truncate(fd)

            def at_release(*args):
                try:
                    checked(*args)
                finally:
                    writer.wait(timeout=5)  # the helper may already have refused the broken lease

            try:
                with mock.patch.object(common, "_truncate_pinned", side_effect=at_truncate), \
                        mock.patch.object(common, "_truncate_checked", side_effect=at_release):
                    if sys.platform.startswith("linux"):
                        with self.assertRaisesRegex(ValueError, "changed"):
                            common.overwrite_in_place(self.root, target.name, b"17", b"16")
                        self.assertEqual(writer.stdout.readline(), b"written\n")
                        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
                        self.assertEqual(target.read_bytes(), b"91")
                    else:
                        common.overwrite_in_place(self.root, target.name, b"17", b"16")
                        self.assertEqual(writer.stdout.readline(), b"refused\n")
                        self.assertEqual(common.journal_recover(), [])
                        self.assertEqual(target.read_bytes(), b"17")
                self.assertEqual(writer.returncode, 0)
            finally:
                if writer.poll() is None:
                    writer.kill()
        self.assertTrue(os.path.samestat(target.stat(), before))
        self.assertEqual(target.stat().st_mode, before.st_mode)

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0, "ordinary Linux writer")
    def test_a_forced_lease_break_cannot_admit_a_writer_or_replay_the_truncate(self):
        import fcntl
        target = Path(self.f)
        target.write_bytes(b"16")
        target.chmod(0o662)
        before = target.stat()
        truncate = common._truncate_pinned
        results = []

        def intervene(fd):
            # The kernel can revoke a lease after /proc/sys/fs/lease-break-time.
            # Drop this real lease at the same boundary without sleeping in the suite.
            fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)
            results.append(subprocess.check_output([sys.executable, "-I", "-c", """
import sys
try:
    with open(sys.argv[1], 'r+b') as out:
        out.write(b'91')
except PermissionError:
    print('refused')
else:
    print('written')
""", self.f], timeout=5).strip())
            truncate(fd)

        with mock.patch.object(common, "_truncate_pinned", side_effect=intervene), \
                self.assertRaisesRegex(common.WriteInterference, "lease"):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        self.assertEqual(results, [b"refused"])
        self.assertTrue(os.path.samestat(target.stat(), before))
        self.assertEqual(target.stat().st_mode, before.st_mode)
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(target.read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux lease notification")
    def test_owner_open_after_final_lease_check_interrupts_only_the_truncating_process(self):
        import signal
        target = Path(self.f)
        target.write_bytes(b"16")
        before = target.stat()
        ready = target.with_suffix(".ready")
        # Stop just inside the real helper's last call. A writer can restore
        # permissions, block on open and cause the kernel to break the lease.
        delay = f"""
import os, time
truncate = os.ftruncate
def pause(fd, size):
    open({str(ready)!r}, 'xb').close()
    time.sleep(3)
    truncate(fd, size)
os.ftruncate = pause
"""
        rival = """
import os, sys, time
end = time.monotonic() + 5
while not os.path.exists(sys.argv[2]):
    if time.monotonic() >= end:
        sys.exit(1)
    time.sleep(0.005)
os.chmod(sys.argv[1], 0o640)
with open(sys.argv[1], 'r+b', buffering=0) as out:
    out.write(b'91')
    os.fsync(out.fileno())
"""
        run = subprocess.run
        status = []

        def watch(*args, **kwargs):
            result = run(*args, **kwargs)
            status.append(result.returncode)
            return result

        handler = signal.getsignal(signal.SIGIO)
        with subprocess.Popen([sys.executable, "-ISB", "-c", rival, self.f, str(ready)]) as writer:
            with mock.patch.object(common, "_LINUX_TRUNCATE", delay + common._LINUX_TRUNCATE), \
                    mock.patch.object(subprocess, "run", side_effect=watch), self.assertRaises(common.WriteInterference):
                common.overwrite_in_place(self.root, target.name, b"17", b"16")
            self.assertEqual(writer.wait(timeout=5), 0)
        self.assertEqual(status, [-signal.SIGIO])
        self.assertEqual(signal.getsignal(signal.SIGIO), handler)
        self.assertTrue(os.path.samestat(target.stat(), before))
        self.assertEqual(target.stat().st_mode, before.st_mode)
        self.assertEqual(target.read_bytes(), b"91")
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(target.read_bytes(), b"91")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux lease notification")
    def test_missing_truncate_acknowledgement_keeps_both_versions_without_replay(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        # A zero exit code alone is insufficient if the child died before
        # acknowledging the truncate or a different reaper collected it.
        unconfirmed = common._LINUX_TRUNCATE.replace("os.write(1, b'done')", "os._exit(0)")
        with mock.patch.object(common, "_LINUX_TRUNCATE", unconfirmed), self.assertRaises(common.WriteInterference):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        self.assertEqual(target.read_bytes(), b"")
        event, = common.journal_recover()
        self.assertEqual(event["outcome"], "kept")
        self.assertTrue(event["permissions_unconfirmed"])
        self.assertEqual(target.read_bytes(), b"")
        self.assertEqual(target.stat().st_mode & 0o777, 0o440)
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux permissions guard")
    def test_linux_crash_recovery_does_not_grant_write_after_a_later_chmod(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        child = """
import os, sys
sys.path.insert(0, sys.argv[1])
import common
assert common.JOURNAL_DIR == sys.argv[2]
common._truncate_pinned = lambda fd: os._exit(73)
common.overwrite_in_place(sys.argv[3], sys.argv[4], b'17', b'16')
"""
        result = subprocess.run([sys.executable, "-B", "-c", child, str(Path(common.__file__).parent),
                                 common.JOURNAL_DIR, self.root, target.name], timeout=10)
        self.assertEqual(result.returncode, 73)
        self.assertEqual(target.stat().st_mode & 0o777, 0o440)
        # A later administrator decision can choose even the same protected mode.
        original = target.stat()
        for _ in range(100):
            target.chmod(0o440)
            if target.stat().st_ctime_ns != original.st_ctime_ns:
                break
            time.sleep(0.001)
        self.assertNotEqual(target.stat().st_ctime_ns, original.st_ctime_ns)
        event, = common.journal_recover()
        self.assertEqual(event["outcome"], "kept")
        self.assertTrue(event["permissions_unconfirmed"])
        self.assertEqual(target.stat().st_mode & 0o777, 0o440)
        self.assertEqual(target.read_bytes(), b"16")
        self.assertEqual(common.journal_recover(), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux permissions guard")
    def test_linux_unconfirmed_truncate_never_reopens_a_later_empty_file(self):
        target = Path(self.f)
        child = """
import os, sys
sys.path.insert(0, sys.argv[1])
import common
assert common.JOURNAL_DIR == sys.argv[2]
truncate = common._truncate_pinned
def interrupt(fd):
    truncate(fd)
    os._exit(73)
common._truncate_pinned = interrupt
if sys.argv[5] == 'guard-only':
    common.safe_write(sys.argv[3], sys.argv[4], b'17', in_place=True)
else:
    common.overwrite_in_place(sys.argv[3], sys.argv[4], sys.argv[6].encode(), b'16')
"""
        for action, new in (("interrupt", "17"), ("interrupt", ""), ("touch", "17"),
                            ("truncate", "17"), ("guard-only", "17")):
            with self.subTest(action=action, new=new):
                target.chmod(0o640)
                target.write_bytes(b"16")
                result = subprocess.run([sys.executable, "-B", "-c", child, str(Path(common.__file__).parent),
                                         common.JOURNAL_DIR, self.root, target.name, action, new], timeout=10)
                self.assertEqual(result.returncode, 73)
                self.assertEqual(target.stat().st_mode & 0o777, 0o440)
                if action == "touch":
                    target.touch()
                elif action == "truncate":
                    # A second editor can choose read-only and commit an empty file.
                    target.chmod(0o640)
                    with target.open("r+b") as editor:
                        target.chmod(0o440)
                        editor.truncate(0)
                before = common.file_version(target.stat())
                event, = common.journal_recover()
                self.assertEqual(event["outcome"], "kept")
                self.assertTrue(event["permissions_unconfirmed"])
                self.assertEqual(common.file_version(target.stat()), before)
                self.assertEqual(target.read_bytes(), b"")
                base = Path(common.RECOVERED_DIR, event["journal"])
                self.assertTrue(base.with_suffix(".json").is_file())
                if action != "guard-only":
                    self.assertEqual(base.with_suffix(".old").read_bytes(), b"16")
                    self.assertEqual(base.with_suffix(".new").read_bytes(), new.encode())
                self.assertEqual(common.journal_recover(), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux POSIX ACL")
    def test_linux_guard_cannot_give_write_access_to_a_changed_acl(self):
        import errno
        import struct

        # Linux UAPI linux/posix_acl{,_xattr}.h. A user namespace may
        # map only our own IDs. Switch the named user to a named group
        # with masked write access, leaving the protected mode unchanged.
        def acl(named, mask):
            entries = sorted([(1, mask, -1), named, (4, 4, -1), (16, mask, -1), (32, 0, -1)])
            return struct.pack("<I", 2) + b"".join(struct.pack("<HHi", *entry) for entry in entries)

        attr = "system.posix_acl_access"
        original = acl((2, 6, os.getuid()), 6)
        changed = acl((8, 6, os.getgid()), 4)
        target = Path(self.f)
        target.write_bytes(b"16")
        try:
            os.setxattr(target, attr, original)
        except OSError as exc:
            if exc.errno == errno.ENOTSUP:
                self.skipTest("this filesystem does not support POSIX ACLs")
            raise
        common.overwrite_in_place(self.root, target.name, b"17", b"16")
        self.assertEqual(os.getxattr(target, attr), original)
        chmod = os.fchmod

        def intervene(fd, mode):
            chmod(fd, mode)
            if mode == 0o440:
                os.setxattr(fd, attr, changed)

        with mock.patch.object(os, "fchmod", side_effect=intervene), \
                mock.patch.object(common, "_truncate_pinned", wraps=common._truncate_pinned) as truncate, \
                self.assertRaises(common.WriteInterference):
            common.overwrite_in_place(self.root, target.name, b"18", b"17")
        truncate.assert_not_called()
        self.assertEqual(os.getxattr(target, attr), changed)
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(os.getxattr(target, attr), changed)
        self.assertEqual(target.read_bytes(), b"17")

    def test_no_truncate_when_exclusive_access_is_unavailable(self):
        import fcntl
        target = Path(self.f)
        before = target.stat()
        old = target.read_bytes()
        unavailable = (mock.patch.object(fcntl, "fcntl", side_effect=OSError("unsupported lease"))
                       if sys.platform.startswith("linux") else
                       mock.patch.object(common, "_mac_check_holders", side_effect=OSError("unavailable")))
        with unavailable, mock.patch.object(common, "_truncate_pinned") as truncate, self.assertRaises(common.NotPinned):
            common.overwrite_in_place(self.root, target.name, b"17", old)
        truncate.assert_not_called()
        self.assertEqual(target.stat().st_mode, before.st_mode)
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(common.journal_recover(), [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions guard")
    def test_owner_chmod_cannot_enable_a_write_in_the_truncate_window(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        before = target.stat()
        truncate = os.ftruncate
        attempts = []
        child = """
import os, sys
path = sys.argv[1]
mode = os.stat(path).st_mode & 0o777
for operation in ('r+b', 'wb', 'ab'):
    os.chmod(path, 0o640)
    try:
        with open(path, operation) as out:
            out.write(b'91')
    except PermissionError:
        print('refused')
    else:
        print('written')
    finally:
        os.chmod(path, mode)
"""
        def intervene(fd, size):
            attempts.extend(subprocess.check_output(
                [sys.executable, "-I", "-c", child, self.f], timeout=5).splitlines())
            truncate(fd, size)

        with mock.patch.object(os, "ftruncate", side_effect=intervene):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        self.assertEqual(attempts, [b"refused"] * 3)
        self.assertEqual(target.read_bytes(), b"17")
        self.assertTrue(os.path.samestat(target.stat(), before))
        self.assertEqual(target.stat().st_mode, before.st_mode)
        self.assertTrue(os.access(target, os.W_OK))
        self.assertEqual(os.listdir(common.JOURNAL_DIR), [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS vnode notifications")
    def test_write_through_the_existing_descriptor_cannot_pass_as_a_clean_save(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        truncate = os.ftruncate

        def intervene(fd, size):
            # A descriptor already authorized to write is unaffected by access rules.
            with os.fdopen(os.dup(fd), "ab", buffering=0) as writer:
                writer.write(b"91")
            truncate(fd, size)

        with mock.patch.object(os, "ftruncate", side_effect=intervene), self.assertRaisesRegex(common.WriteInterference, "lost"):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        # A vnode notification proves interference, but cannot recover the
        # overwritten external bytes. Preserve both known versions for inspection.
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")

    def test_second_write_descriptor_in_this_process_is_also_a_conflict(self):
        target = Path(self.f)
        old = target.read_bytes()
        with target.open("r+b") as writer:
            with self.assertRaises(common.NotPinned):
                common.overwrite_in_place(self.root, target.name, b"17", old)
            self.assertEqual(writer.read(), old)
        self.assertEqual(common.journal_recover(), [])

    def test_data_and_stat_must_identify_the_same_previous_version(self):
        target = Path(self.f)
        target.write_bytes(b"91")
        with self.assertRaises(common.NotPinned):
            common.overwrite_in_place(self.root, target.name, b"17", b"16", expected=target.stat())
        self.assertEqual(target.read_bytes(), b"91")
        self.assertEqual(common.journal_recover(), [])

    def test_process_death_at_truncate_recovers_content_and_original_mode(self):
        target = Path(self.f)
        child = """
import os, sys
sys.path.insert(0, sys.argv[1])
import common
assert common.JOURNAL_DIR == sys.argv[2]
truncate = common._truncate_pinned
def interrupt(fd):
    if sys.argv[5] != 'before':
        truncate(fd)
    os._exit(73)
if sys.platform.startswith("linux") and sys.argv[5] != "before":
    # Crash after the protected operation, before any new bytes. A death
    # inside the syscall is ambiguous and covered separately above.
    checked = common._truncate_checked
    def after(*args):
        checked(*args)
        os._exit(73)
    common._truncate_checked = after
else:
    common._truncate_pinned = interrupt
common.overwrite_in_place(sys.argv[3], sys.argv[4], sys.argv[7].encode(), sys.argv[6].encode())
"""
        for stage, old, new in (("before", "16", "17"), ("after", "16", "17"),
                                ("empty-goal", "16", ""), ("empty-start", "", "17")):
            with self.subTest(stage=stage):
                target.write_bytes(old.encode())
                before = target.stat()
                result = subprocess.run([sys.executable, "-B", "-c", child, str(Path(common.__file__).parent),
                                         common.JOURNAL_DIR, self.root, target.name, stage, old, new], timeout=10)
                self.assertEqual(result.returncode, 73)
                self.assertEqual(target.read_bytes(), old.encode() if stage == "before" else b"")
                event, = common.journal_recover()
                self.assertIn(event["outcome"], ("completed", "done") if not new else ("completed",))
                self.assertEqual(target.read_bytes(), new.encode())
                self.assertEqual(target.stat().st_mode, before.st_mode)
                self.assertTrue(os.path.samestat(target.stat(), before))
                self.assertEqual(os.listdir(common.JOURNAL_DIR), [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions guard")
    def test_existing_acl_survives_save_and_crash_with_or_without_a_payload_journal(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        # A real, unrelated extended ACL. Compare the OS view independently of Piper.
        subprocess.run(["/bin/chmod", "+a", "everyone deny writeextattr", self.f], check=True)

        def rules():
            return subprocess.check_output(["/bin/ls", "-led", self.f]).splitlines()[1:]

        original = rules()
        self.assertTrue(original)
        common.overwrite_in_place(self.root, target.name, b"17", b"16")
        self.assertEqual(rules(), original)
        child = """
import os, sys
sys.path.insert(0, sys.argv[1])
import common
assert common.JOURNAL_DIR == sys.argv[2]
os.ftruncate = lambda *_: os._exit(73)
if sys.argv[5] == 'journal':
    common.overwrite_in_place(sys.argv[3], sys.argv[4], b'18', b'17')
else:
    common.safe_write(sys.argv[3], sys.argv[4], b'reply data', in_place=True)
"""
        for kind in ("transient", "journal"):
            result = subprocess.run([sys.executable, "-B", "-c", child, str(Path(common.__file__).parent),
                                     common.JOURNAL_DIR, self.root, target.name, kind], timeout=10)
            self.assertEqual(result.returncode, 73)
            self.assertFalse(os.access(target, os.W_OK))
            self.assertEqual(target.read_bytes(), b"17")
            if kind == "transient":
                marker, = Path(common.JOURNAL_DIR).iterdir()
                self.assertEqual(set(json.loads(marker.read_bytes())), {"id", "root", "rel", "guard_only", "acl_guard"})
                self.assertNotIn(b"reply data", marker.read_bytes())
                self.assertEqual(common.journal_recover(), [])
                self.assertEqual(target.read_bytes(), b"17")
            else:
                event, = common.journal_recover()
                self.assertEqual(event["outcome"], "completed")
                self.assertEqual(target.read_bytes(), b"18")
            self.assertEqual(rules(), original)
            self.assertTrue(os.access(target, os.W_OK))
            self.assertEqual(os.listdir(common.JOURNAL_DIR), [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions guard")
    def test_acl_intent_must_be_durable_before_access_changes(self):
        target = Path(self.f)
        before = target.stat()
        old = target.read_bytes()
        durable = common._durable

        def interrupted(path, data):
            if path.endswith(".guard"):
                raise OSError("no space")
            durable(path, data)

        with mock.patch.object(common, "_durable", side_effect=interrupted), \
                mock.patch.object(common, "_truncate_pinned") as truncate, self.assertRaises(common.NotPinned):
            common.overwrite_in_place(self.root, target.name, b"17", old)
        truncate.assert_not_called()
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(common.file_version(target.stat()), common.file_version(before))
        self.assertEqual(os.listdir(common.JOURNAL_DIR), [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions guard")
    def test_concurrent_acl_edit_keeps_the_new_rule_without_stranding_the_denials(self):
        target = Path(self.f)
        target.write_bytes(b"16")

        def intervene(*_):
            subprocess.run(["/bin/chmod", "+a#", "0", "everyone deny writeextattr", self.f], check=True)

        with mock.patch.object(common, "_mac_check_holders", side_effect=intervene), \
                mock.patch.object(common, "_truncate_pinned") as truncate, self.assertRaises(ValueError):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        truncate.assert_not_called()
        self.assertEqual(target.read_bytes(), b"16")
        self.assertTrue(os.access(target, os.W_OK))
        rules = subprocess.check_output(["/bin/ls", "-led", self.f]).splitlines()[1:]
        self.assertEqual(len(rules), 1)
        self.assertIn(b"deny writeextattr", rules[0])
        self.assertNotIn("completed", [event["outcome"] for event in common.journal_recover()])
        self.assertEqual(target.read_bytes(), b"16")

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions guard")
    def test_interrupted_guard_release_is_recovered_without_replaying_a_conflict(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        with mock.patch.object(common, "_mac_restore_acl", side_effect=OSError("interrupted")), \
                self.assertRaises(common.WriteInterference):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        self.assertFalse(os.access(target, os.W_OK))
        event, = common.journal_recover()
        self.assertEqual(event["outcome"], "kept")
        self.assertNotIn("permissions_unconfirmed", event)
        self.assertTrue(os.access(target, os.W_OK))
        self.assertEqual(target.read_bytes(), b"")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")
        self.assertEqual(common.journal_recover(), [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions guard")
    def test_busy_recovery_retries_permissions_only_after_the_reader_leaves(self):
        import fcntl
        target = Path(self.f)
        target.write_bytes(b"16")
        with mock.patch.object(common, "_mac_restore_acl", side_effect=OSError("interrupted")), \
                self.assertRaises(common.WriteInterference):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        with target.open("rb") as reader:
            fcntl.flock(reader, fcntl.LOCK_SH)
            pending, = common.journal_recover()
            self.assertEqual(pending["outcome"], "kept")
            self.assertFalse(os.access(target, os.W_OK))
        recovered = common.journal_recover()
        self.assertTrue(os.access(target, os.W_OK))
        self.assertTrue(pending["permissions_pending"])
        self.assertEqual([x["outcome"] for x in recovered], ["kept"])
        self.assertEqual(target.read_bytes(), b"")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")
        self.assertEqual(common.journal_recover(), [])

    def test_abandoned_temporary_grant_does_not_undo_an_external_chmod(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        target.chmod(0o444)
        original = common._journal_guard
        def intervene(*args):
            save = original(*args)
            def guard(*args, **kwargs):
                result = save(*args, **kwargs)
                target.chmod(0o644)
                return result
            return guard
        with mock.patch.object(common, "_journal_guard", side_effect=intervene), self.assertRaises(common.NotPinned):
            common.safe_write(self.root, target.name, b"17", in_place=True)
        self.assertEqual(common.journal_recover(), [])
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        self.assertEqual(target.read_bytes(), b"16")

    def _interrupt_read_only_open(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        target.chmod(0o444)
        before = target.stat()
        child = """
import os, sys
sys.path.insert(0, sys.argv[1])
import common
assert common.JOURNAL_DIR == sys.argv[2]
chmod = os.fchmod
def interrupt(fd, mode):
    chmod(fd, mode)
    if mode == 0o644:
        os._exit(73)
os.fchmod = interrupt
common.overwrite_in_place(sys.argv[3], sys.argv[4], b'17', b'16', mode=0o444, exact_mode=True)
"""
        result = subprocess.run([sys.executable, "-B", "-c", child, str(Path(common.__file__).parent),
                                 common.JOURNAL_DIR, self.root, target.name], timeout=10)
        self.assertEqual(result.returncode, 73)
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        self.assertEqual(target.read_bytes(), b"16")
        return target, before

    def test_process_death_while_opening_a_read_only_file_restores_the_original_mode(self):
        target, before = self._interrupt_read_only_open()
        event, = common.journal_recover()
        self.assertEqual(target.stat().st_mode, before.st_mode)
        self.assertTrue(os.path.samestat(target.stat(), before))
        self.assertEqual(event["outcome"], "completed")
        self.assertEqual(target.read_bytes(), b"17")
        self.assertEqual(os.listdir(common.JOURNAL_DIR), [])

    def test_busy_recovery_after_process_death_never_replays_after_reader_leaves(self):
        import fcntl
        target, before = self._interrupt_read_only_open()
        intent, = Path(common.JOURNAL_DIR).glob("*.json")
        with target.open("rb") as reader:
            fcntl.flock(reader, fcntl.LOCK_SH)
            pending, = common.journal_recover()
            self.assertTrue(pending["permissions_pending"])
            self.assertFalse(intent.exists())
            self.assertTrue(intent.with_suffix(".conflict").exists())
        event, = common.journal_recover()
        self.assertEqual(event["outcome"], "kept")
        self.assertEqual(target.stat().st_mode, before.st_mode)
        self.assertEqual(target.read_bytes(), b"16")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), b"16")
        self.assertEqual(common.journal_recover(), [])

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions guard")
    def test_recovery_never_transplants_permissions_to_a_replacement(self):
        target = Path(self.f)
        target.write_bytes(b"16")
        with mock.patch.object(common, "_mac_restore_acl", side_effect=OSError("interrupted")), \
                self.assertRaises(common.WriteInterference):
            common.overwrite_in_place(self.root, target.name, b"17", b"16")
        displaced = target.rename(target.with_name("displaced"))
        target.write_bytes(b"91")
        target.chmod(0o400)
        before = common.file_version(target.stat())
        event, = common.journal_recover()
        self.assertTrue(event["permissions_unconfirmed"])
        self.assertEqual(event["outcome"], "kept")
        self.assertEqual(common.file_version(target.stat()), before)
        self.assertEqual(target.read_bytes(), b"91")
        self.assertFalse(os.access(displaced, os.W_OK))

    def test_in_place_keeps_the_inode_and_leaves_no_journal(self):
        ino = os.stat(self.f).st_ino
        common.overwrite_in_place(self.root, "secret.properties", b"db.password=new\n", b"db.password=old\n",
                                  mode=0o640, exact_mode=True)
        self.assertEqual(open(self.f, "rb").read(), b"db.password=new\n")
        self.assertEqual((os.stat(self.f).st_ino, os.stat(self.f).st_mode & 0o777), (ino, 0o640))
        self.assertEqual(os.listdir(self.root), ["secret.properties"])   # never a tmp file next to it
        self.assertEqual(os.listdir(common.JOURNAL_DIR), [])

    def test_empty_reply_reservation_never_needs_a_truncate_or_permission_change(self):
        target = Path(self.f)
        target.write_bytes(b"")
        before = target.stat()
        with mock.patch.object(common, "_truncate_checked") as truncate:
            common.safe_write(self.root, target.name, b"reply\n", in_place=True)
        truncate.assert_not_called()
        self.assertEqual(target.read_bytes(), b"reply\n")
        self.assertTrue(os.path.samestat(target.stat(), before))
        self.assertEqual(target.stat().st_mode, before.st_mode)

    def test_a_read_only_file_is_rewritten_in_its_inode(self):
        """review 2026-10-08: in place, a 0444 file (ours) gets u+w on its own inode for the write and its
        mode back after - no tmp+rename (that drops an over-mount); a link is never followed."""
        os.chmod(self.f, 0o444)
        ino = os.stat(self.f).st_ino
        common.overwrite_in_place(self.root, "secret.properties", b"db.password=new\n", b"db.password=old\n",
                                  mode=0o444, exact_mode=True)
        self.assertEqual(open(self.f, "rb").read(), b"db.password=new\n")
        self.assertEqual((os.stat(self.f).st_ino, os.stat(self.f).st_mode & 0o7777), (ino, 0o444))
        self.assertEqual(os.listdir(self.root), ["secret.properties"])
        common.safe_write(self.root, "secret.properties", b"plain\n", in_place=True)   # no exact_mode: mode kept
        self.assertEqual(open(self.f, "rb").read(), b"plain\n")
        self.assertEqual((os.stat(self.f).st_ino, os.stat(self.f).st_mode & 0o7777), (ino, 0o444))
        other = tempfile.mkdtemp()
        target = os.path.join(other, "t")
        with open(target, "wb") as fh:
            fh.write(b"outside\n")
        os.chmod(target, 0o444)
        os.symlink(target, os.path.join(self.root, "link"))
        with self.assertRaises(OSError):
            common.safe_write(self.root, "link", b"x", in_place=True)
        self.assertEqual((open(target, "rb").read(), os.stat(target).st_mode & 0o777), (b"outside\n", 0o444))
        os.mkfifo(os.path.join(self.root, "fifo"), 0o444)             # neither hangs nor gets written
        with self.assertRaises(OSError):
            common.safe_write(self.root, "fifo", b"x", in_place=True)
        self.assertEqual(os.stat(os.path.join(self.root, "fifo")).st_mode & 0o777, 0o444)

    def test_recover_completes_a_write_cut_short(self):
        for now in (b"db.pass", b"", b"db.password=old\n"):   # a beginning of the new / untouched
            self._crash(b"db.password=new\n", now)
            ino = os.stat(self.f).st_ino
            r = common.journal_recover()
            self.assertEqual([x["outcome"] for x in r], ["completed"], now)
            self.assertEqual(open(self.f, "rb").read(), b"db.password=new\n")
            self.assertEqual(os.stat(self.f).st_ino, ino)
            self.assertEqual(os.listdir(common.JOURNAL_DIR), [])
            with open(self.f, "wb") as fh:
                fh.write(b"db.password=old\n")

    def test_recover_never_overwrites_a_later_change(self):
        self._crash(b"db.password=new\n", b"edited by hand meanwhile\n")
        r = common.journal_recover()
        self.assertEqual([x["outcome"] for x in r], ["kept"])
        self.assertEqual(open(self.f, "rb").read(), b"edited by hand meanwhile\n")
        kept = sorted(os.listdir(common.RECOVERED_DIR))
        self.assertEqual([n.rsplit(".", 1)[1] for n in kept], ["json", "new", "old"])   # both versions kept
        self.assertNotIn("db.password", json.dumps(r))                                 # the audit: names only

    def test_recovery_cannot_lose_an_independent_edit_matching_a_prefix(self):
        target = Path(self.f)
        self._crash(b"17", b"")
        # A separate successful save after the crash looks just like a partial write.
        subprocess.run([sys.executable, "-I", "-c",
                        "import sys; from pathlib import Path; Path(sys.argv[1]).write_bytes(b'1')",
                        self.f], check=True, timeout=5)
        event, = common.journal_recover()
        self.assertEqual(event["outcome"], "completed")
        self.assertEqual(target.read_bytes(), b"17")
        self.assertTrue(event.get("partial"))
        saved = Path(common.RECOVERED_DIR, event["journal"] + ".partial")
        self.assertEqual(saved.read_bytes(), b"1")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(self.root), [target.name])
        self.assertEqual(common.journal_recover(), [])

    def test_recovery_does_not_reverse_a_later_chmod(self):
        target = Path(self.f)
        old = target.read_bytes()
        self._crash(b"17", old)
        target.chmod(0o400)
        event, = common.journal_recover()
        self.assertEqual(event["outcome"], "kept")
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(target.stat().st_mode & 0o777, 0o400)
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")

    def test_journal_never_adopts_a_replacement_before_the_commit_record(self):
        target = Path(self.f)
        old = target.read_bytes()
        before = target.stat()
        target.rename(target.with_suffix(".original"))
        target.write_bytes(old)
        target.chmod(before.st_mode & 0o777)
        # A crash just after preparing the record must not authorize recovery into this inode.
        with mock.patch.object(common, "safe_write", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                common.overwrite_in_place(self.root, target.name, b"17", old, expected=before)
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")
        self.assertEqual(target.read_bytes(), old)
        self.assertEqual(target.with_suffix(".original").read_bytes(), old)

    def test_recovery_keeps_disk_if_the_ambiguous_prefix_cannot_be_preserved(self):
        self._crash(b"17", b"1")
        with mock.patch.object(common, "_durable", side_effect=OSError("no space")):
            event, = common.journal_recover()
        self.assertEqual(event["outcome"], "kept")
        self.assertEqual(Path(self.f).read_bytes(), b"1")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")

    def test_read_only_file_stays_read_only_at_the_truncate(self):
        target = Path(self.f)
        old = target.read_bytes()
        target.chmod(0o440)
        truncate = common._truncate_pinned
        modes = []

        def intervene(fd):
            modes.append(os.fstat(fd).st_mode & 0o777)
            truncate(fd)

        with mock.patch.object(common, "_truncate_pinned", side_effect=intervene):
            common.overwrite_in_place(self.root, target.name, b"17", old)
        self.assertEqual(modes, [0o440])
        self.assertEqual(target.stat().st_mode & 0o777, 0o440)
        self.assertEqual(target.read_bytes(), b"17")

    def test_recovery_rechecks_the_file_even_after_deciding_to_resume(self):
        self._crash(b"new", b"n")
        original = common.safe_write
        def intervene(*args, **kwargs):
            Path(self.f).write_bytes(b"external")
            return original(*args, **kwargs)
        with mock.patch.object(common, "safe_write", side_effect=intervene):
            result = common.journal_recover()
        self.assertEqual(Path(self.f).read_bytes(), b"external")
        self.assertEqual([x["outcome"] for x in result], ["kept"])

    def test_failed_exclusive_create_never_replays_into_the_other_file(self):
        Path(self.f).write_bytes(b"")
        with self.assertRaises(FileExistsError):
            common.overwrite_in_place(self.root, "secret.properties", b"new", b"", create=True)
        self.assertEqual(common.journal_recover(), [])
        self.assertEqual(Path(self.f).read_bytes(), b"")

    def test_interrupted_create_cannot_identify_a_later_empty_file_from_the_parent(self):
        Path(self.f).unlink()
        with mock.patch.object(common, "safe_write", side_effect=OSError("crash")), self.assertRaises(OSError):
            common.overwrite_in_place(self.root, "secret.properties", b"new", b"", create=True)
        Path(self.f).touch()
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(Path(self.f).read_bytes(), b"")

    def test_external_write_right_after_exclusive_create_survives(self):
        target = Path(self.f)
        target.unlink()
        original_open = os.open

        def intervene(name, flags, *args, **kwargs):
            fd = original_open(name, flags, *args, **kwargs)
            if name == target.name and flags & os.O_EXCL:
                target.write_bytes(b"91")
            return fd

        with mock.patch.object(os, "open", side_effect=intervene), self.assertRaisesRegex(ValueError, "changed"):
            common.overwrite_in_place(self.root, target.name, b"17", b"", create=True)
        self.assertEqual(target.read_bytes(), b"91")
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(target.read_bytes(), b"91")

    def test_external_write_after_truncate_survives_the_first_write(self):
        target = Path(self.f)
        old = target.read_bytes()
        original_write = os.write

        def intervene(fd, data):
            if os.path.samestat(os.fstat(fd), target.stat()):
                self.assertEqual(target.read_bytes(), b"")
                target.write_bytes(b"91")
            return original_write(fd, data)

        with mock.patch.object(os, "write", side_effect=intervene), self.assertRaisesRegex(common.WriteInterference, "changed"):
            common.overwrite_in_place(self.root, target.name, b"17", old)
        self.assertTrue(target.read_bytes().startswith(b"91"))
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), old)
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")
        self.assertTrue(target.read_bytes().startswith(b"91"))

    def test_detected_conflict_is_not_replayed_as_a_partial_write(self):
        target = Path(self.f)
        old = target.read_bytes()
        truncate = common._truncate_checked

        def intervene(*args):
            truncate(*args)  # first opportunity once the truncate guard has released
            self.assertEqual(target.read_bytes(), b"")
            target.write_bytes(b"1")  # also a prefix of our intended bytes

        with mock.patch.object(common, "_truncate_checked", side_effect=intervene), self.assertRaisesRegex(ValueError, "changed"):
            common.overwrite_in_place(self.root, target.name, b"17", old)
        self.assertEqual(target.read_bytes(), b"1")
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(target.read_bytes(), b"1")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), old)
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")

    def test_interrupted_quarantine_does_not_discard_or_retry_the_write(self):
        target = Path(self.f)
        old = target.read_bytes()
        self._crash(b"17", b"91")
        replace = os.replace

        def fail_moving_data(src, dst, *args, **kwargs):
            if str(src).endswith(".new"):
                raise PermissionError("interrupted recovery")
            return replace(src, dst, *args, **kwargs)

        with mock.patch.object(os, "replace", side_effect=fail_moving_data):
            self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(target.read_bytes(), b"91")
        self.assertEqual([p.read_bytes() for p in Path(common.JOURNAL_DIR).glob("*.new")], [b"17"])
        target.write_bytes(b"1")
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(target.read_bytes(), b"1")
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), old)
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"17")
        self.assertEqual(os.listdir(common.JOURNAL_DIR), [])

    def test_replacement_during_in_place_write_keeps_the_journal_for_recovery(self):
        old = Path(self.f).read_bytes()
        write = common._write_all
        def replace(fd, data):
            if os.path.samestat(os.fstat(fd), os.stat(self.f)):
                other = Path(self.root, "other")
                other.write_bytes(b"external")
                other.rename(self.f)
            write(fd, data)
        with mock.patch.object(common, "_write_all", side_effect=replace), self.assertRaises(ValueError):
            common.overwrite_in_place(self.root, "secret.properties", b"new", old, expected=os.stat(self.f))
        self.assertEqual(Path(self.f).read_bytes(), b"external")
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.old")).read_bytes(), old)
        self.assertEqual(next(Path(common.RECOVERED_DIR).glob("*.new")).read_bytes(), b"new")

    def _swap_after_ident(self, rel: str, old: bytes, create: bool, stand_in: bytes | None):
        """overwrite_in_place without a pin while the sandbox swaps rel's parent for a stand-in right after the
        journal took its identity; returns the stand-in's files that got the hidden content"""
        from unittest import mock
        cfg = os.path.join(self.root, "config")
        orig = common._journal_ident

        def racing(*a):
            r = orig(*a)
            os.rename(cfg, cfg + ".real")
            os.mkdir(cfg)
            if stand_in is not None:   # a file of the same name in the stand-in (another inode)
                with open(os.path.join(self.root, rel), "wb") as fh:
                    fh.write(stand_in)
            return r
        with mock.patch.object(common, "_journal_ident", side_effect=racing), self.assertRaises((common.NotPinned, FileNotFoundError)):
            common.overwrite_in_place(self.root, rel, b"db.password=SECRET\nnew=1\n", old, mode=0o600,
                                      exact_mode=True, create=create)
        self.assertEqual(os.listdir(common.JOURNAL_DIR), [])   # refused before a byte: nothing to redo
        return [n for n in os.listdir(cfg) if b"SECRET" in open(os.path.join(cfg, n), "rb").read()]

    def test_a_write_without_pin_never_lands_in_a_swapped_stand_in(self):
        """review 2026-10-31 (B1): human-authorized writes (properties_set, http env, Files save) pass no pin;
        a parent swapped for a stand-in between the journal's identity and the open is refused - never a NEW
        file with the hidden content where the sandbox reads it."""
        import shutil
        cfg = os.path.join(self.root, "config")
        old = b"db.password=SECRET\n"
        for stand_in in (None, b"x=1\n"):
            os.makedirs(cfg)
            with open(os.path.join(cfg, "app.properties"), "wb") as fh:
                fh.write(old)
            self.assertEqual(self._swap_after_ident("config/app.properties", old, False, stand_in), [], stand_in)
            self.assertEqual(open(cfg + ".real/app.properties", "rb").read(), old)   # the real file untouched
            shutil.rmtree(cfg)
            shutil.rmtree(cfg + ".real")
        os.makedirs(cfg)   # a create: pinned to the directory
        self.assertEqual(self._swap_after_ident("config/new.env", b"", True, None), [])

    def test_recover_never_writes_into_a_stand_in(self):
        """review 2026-10-08: a sandbox could replace the file (or its directory) with an empty stand-in
        while piperd was down - b"" is a prefix of anything; the pinned identity tells them apart."""
        self._crash(b"db.password=new\n", b"")
        os.rename(self.f, self.f + ".aside")   # the old inode stays alive: ext4/overlayfs (CI) would hand an
        open(self.f, "wb").close()             # unlinked one straight back to the new file - same path, new inode
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertEqual(open(self.f, "rb").read(), b"")

    def test_recover_done_gone_and_orphans(self):
        self._crash(b"db.password=new\n", b"db.password=new\n")
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["done"])
        self._crash(b"db.password=new\n", None)                           # deleted meanwhile: not recreated
        self.assertEqual([x["outcome"] for x in common.journal_recover()], ["kept"])
        self.assertFalse(os.path.exists(self.f))
        with open(os.path.join(common.JOURNAL_DIR, "x.new"), "wb") as fh:   # no commit record: never started
            fh.write(b"half")
        common.journal_recover()
        self.assertEqual(os.listdir(common.JOURNAL_DIR), [])



if __name__ == "__main__":
    unittest.main()
