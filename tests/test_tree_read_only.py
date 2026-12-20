"""The Kit's reads in a workspace this process may not write (a host's read-only sandbox, a read-only folder or
file): every read of the requirements and their trees answers at once without a lock file, a temporary file or an
index; every write is still refused, at once, with ``WRITE_DENIED`` (the operating system's own words kept), and
nothing changes.

Two ways to make the store unwritable: ``unwritable`` refuses every write under a folder as a read-only sandbox
does (``PermissionError`` EACCES from ``os.open``, ``open``, ``mkdir``, ``replace``, ...), and ``ReadOnlyFileTests``
sets the real read-only permission on the lock files (Windows: the read-only attribute). Each test failed before the
lock files were opened with ``_filelock.open_lock`` (a read-only store waited 5 s and was refused with
``TREE_LOCK_UNAVAILABLE`` "does not support file locks", ``gc --dry-run`` was refused, a write's staging file gave a
bare ``PermissionError``)."""

from __future__ import annotations

import builtins
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import time
import unittest
from unittest import mock

from tests import tree_fixtures as tf
from tests.test_tree_solutions import Hand
from tests.workflow_fixtures import TempDir, expander, invoke, requires_engine

from os_optics_kit import _filelock, design_scope as ds, node_tool, requirement_tool, tree
from os_optics_kit import workflow_common as wc
from os_optics_kit.tree import api, store as st

#: An answer slower than this waited for something (the old retry of a refused lock file took 5 s).
AT_ONCE_S = 2.0
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


@contextlib.contextmanager
def unwritable(*roots: Path):
    """Every write under ``roots`` is refused with ``PermissionError`` (EACCES), as the read-only sandbox refuses it;
    reads work. On Windows ``CreateFileW`` would open the (really writable) lock file, so ``_filelock`` is told what
    the sandbox answers: a missing permission, not a sharing violation."""
    folders = [os.path.normcase(os.path.abspath(root)) for root in roots]

    def inside(path) -> bool:
        if isinstance(path, int):
            return False
        text = os.path.normcase(os.path.abspath(os.fsdecode(os.fspath(path))))
        return any(text == folder or text.startswith(folder + os.sep) for folder in folders)

    def deny(path):
        raise PermissionError(errno.EACCES, "Permission denied", os.fsdecode(os.fspath(path)))

    real = {name: getattr(os, name) for name in ("open", "replace", "rename", "link", "unlink", "remove", "rmdir",
                                                  "mkdir", "utime")}
    real_open = builtins.open

    def os_open(path, flags, *args, **kwargs):
        if flags & _WRITE_FLAGS and inside(path):
            deny(path)
        return real["open"](path, flags, *args, **kwargs)

    def guarded(name):
        def call(path, *args, **kwargs):
            if inside(path) or (args and name in ("replace", "rename", "link") and inside(args[0])):
                deny(path)
            return real[name](path, *args, **kwargs)
        return call

    def file_open(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, bytes, os.PathLike)) and any(c in mode for c in "wax+") and inside(file):
            deny(file)
        return real_open(file, mode, *args, **kwargs)

    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(os, "open", os_open))
        for name in ("replace", "rename", "link", "unlink", "remove", "rmdir", "mkdir", "utime"):
            stack.enter_context(mock.patch.object(os, name, guarded(name)))
        stack.enter_context(mock.patch.object(builtins, "open", file_open))
        stack.enter_context(mock.patch.object(io, "open", file_open))
        stack.enter_context(mock.patch.object(_filelock, "_refused_for_a_moment", lambda path: False, create=True))
        yield


def refusal(stderr: str) -> dict:
    """The ``error`` object of a refusal printed on stderr."""
    return json.loads(stderr.strip().splitlines()[-1])["error"]


def snapshot(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


class ReadOnlyCase(unittest.TestCase):
    """A workspace with two requirements: A has a hand-made tree (two solutions, a mark), B none yet; A is current.
    The workspace-wide tree of earlier kits is left out (it would be chosen before the requirements)."""

    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in (*ds.BINDING_ENVS, "SOURCE_DATE_EPOCH")}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in saved:
            os.environ.pop(name, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.a = ds.create_requirement(self.ws, name="Alpha")["id"]
        self.b = ds.create_requirement(self.ws, name="Beta")["id"]
        hand = Hand(self.tmp / "hand")
        self.n1 = hand.commit("s1", "one", None)
        self.n2 = hand.commit("s1", "two")
        self.n3 = hand.commit("alt", "three", self.n1)
        shutil.copytree(tf.store_dir(self.tmp / "hand"), ds.design_dir(self.ws, self.a), dirs_exist_ok=True)
        ds.write_current(self.ws, self.a, "s1")
        api.mark(self.n2, "delivery", on=True, message="delivered", workspace=self.ws)
        for lock in (tf.store_dir(self.ws) / ds.CURRENT_LOCK, ds.design_dir(self.ws, self.a) / "lock"):
            lock.touch()  # a writer has run here, as in a real workspace

    def node(self, *argv: str):
        return invoke(node_tool.main, [*argv, "--workspace", str(self.ws)])

    def requirement(self, *argv: str):
        return invoke(requirement_tool.main, [*argv, "--workspace", str(self.ws)])

    def reads(self) -> list[tuple[str, tuple]]:
        return [
            ("requirement list", ("requirement", "list")),
            ("node status", ("node", "status")),
            ("node status --solution alt", ("node", "status", "--solution", "alt")),
            ("node status --requirement B", ("node", "status", "--requirement", self.b)),
            ("node log --all --graph", ("node", "log", "--all", "--graph")),
            ("node log s1", ("node", "log", "s1")),
            ("node show", ("node", "show", self.n2)),
            ("node solution list", ("node", "solution", "list")),
            ("node solution list --requirement B", ("node", "solution", "list", "--requirement", self.b)),
            ("node verify --no-engine", ("node", "verify", "--no-engine")),
            ("node diff", ("node", "diff", self.n1, self.n2, "--metrics-only")),
            ("node gc --dry-run", ("node", "gc", "--dry-run")),
        ]

    def run_cli(self, argv: tuple):
        tool, *rest = argv
        return self.requirement(*rest) if tool == "requirement" else self.node(*rest)

    def assert_reads_answer(self) -> dict[str, dict]:
        answers = {}
        for label, argv in self.reads():
            started = time.monotonic()
            code, out, err = self.run_cli(argv)
            elapsed = time.monotonic() - started
            with self.subTest(label):
                self.assertEqual(code, 0, err)
                self.assertEqual(out["status"], "COMPLETED")
                self.assertEqual(err, "", "a read prints nothing on stderr (a host reads denial words there)")
                self.assertLess(elapsed, AT_ONCE_S, "a read never waits for a lock it cannot take")
            answers[label] = out
        return answers

    def assert_write_refused(self, argv: tuple) -> dict:
        started = time.monotonic()
        code, out, err = self.run_cli(argv)
        elapsed = time.monotonic() - started
        self.assertEqual(code, wc.ERROR_EXIT, err)
        self.assertIsNone(out)
        error = refusal(err)
        self.assertEqual(error["code"], "WRITE_DENIED", err)
        self.assertIn("this process may not write there (a read-only sandbox or a read-only folder); reading works "
                      "as usual", error["message"])
        self.assertLess(elapsed, AT_ONCE_S, f"{argv}: refused at once, not after a retry")
        return error


class SandboxTests(ReadOnlyCase):
    def test_every_read_answers_in_an_unwritable_workspace(self):
        before = snapshot(self.ws)
        with unwritable(self.ws):
            answers = self.assert_reads_answer()
        self.assertEqual(snapshot(self.ws), before)
        self.assertEqual({r["id"] for r in answers["requirement list"]["requirements"]}, {self.a, self.b})
        self.assertEqual({s["name"] for s in answers["node solution list"]["solutions"]}, {"s1", "alt"})
        self.assertEqual(answers["node solution list --requirement B"]["solutions"], [])
        self.assertTrue(answers["node verify --no-engine"]["ok"])
        gc = answers["node gc --dry-run"]
        self.assertTrue(gc["dry_run"])
        self.assertIs(gc.get("read_only"), True, "a dry run that cannot take the lock says it reported without it")
        self.assertEqual(gc["removed"], {"nodes": 0, "objects": 0, "artifacts": 0, "tmp": 0})

    def test_a_read_with_a_stale_pointer_does_not_wait_for_the_pointer_lock(self):
        """current.json naming no registered requirement is read once more under current.lock: a reader that may
        not open the lock goes on at once (it waited 5 s for a lock that could never be opened)."""
        (tf.store_dir(self.ws) / ds.CURRENT_FILE).write_text(
            (tf.store_dir(self.ws) / ds.CURRENT_FILE).read_text(encoding="utf-8").replace(self.a, "d-000000000000"),
            encoding="utf-8")
        with unwritable(self.ws):
            started = time.monotonic()
            code, out, err = self.node("status", "--requirement", self.b)
            self.assertLess(time.monotonic() - started, AT_ONCE_S)
            self.assertEqual(code, 0, err)
            code, out, err = self.node("status")
            self.assertEqual(refusal(err)["code"], "TREE_NOT_FOUND", "no current requirement: choose one")

    def test_every_write_is_refused_at_once_and_changes_nothing(self):
        project = tf.write_json(self.tmp / "p.json", {"schema": "opensci.project"})
        before = snapshot(self.ws)
        writes = [
            ("node", "mark", self.n1, "milestone"),
            ("node", "unmark", self.n2, "delivery"),
            ("node", "solution", "start", "x"),
            ("node", "solution", "status", "alt", "abandoned", "--reason", "worse"),
            ("node", "solution", "title", "s1", "first"),
            ("node", "ref", "alt", self.n2),
            ("node", "gc"),
            ("node", "layout", "docked"),
            ("requirement", "use", self.b),
            ("requirement", "new", "--name", "Gamma"),
            ("requirement", "set", "--name", "Alpha 2"),
        ]
        with unwritable(self.ws):
            for argv in writes:
                with self.subTest(" ".join(argv[:3])):
                    error = self.assert_write_refused(argv)
                    self.assertIn("Permission denied", error["message"], "the system's words stay in the message")
            with mock.patch.object(tree, "commit", side_effect=PermissionError(
                    errno.EACCES, "Permission denied", str(self.ws / ".os-optics" / "x.tmp"))):
                self.assert_write_refused(("node", "commit", str(project)))
        self.assertEqual(snapshot(self.ws), before)

    def test_a_real_gc_and_the_lock_still_refuse(self):
        """The read-only fallback is only for a dry run: a writer's lock is never skipped."""
        with unwritable(self.ws):
            store = st.open_tree(self.ws)
            with self.assertRaises(wc.WorkflowError) as caught:
                with store.locked():
                    self.fail("the lock was held in an unwritable workspace")
            self.assertEqual(caught.exception.code, "WRITE_DENIED")
            with self.assertRaises(wc.WorkflowError) as caught:
                with ds.current_lock(self.ws):
                    self.fail("current.lock was held in an unwritable workspace")
            self.assertEqual(caught.exception.code, "WRITE_DENIED")
            with self.assertRaises(wc.WorkflowError) as caught:
                store.gc(grace_s=0)
            self.assertEqual(caught.exception.code, "WRITE_DENIED")

    def test_a_lock_that_cannot_lock_is_still_unavailable_and_a_held_one_busy(self):
        """WRITE_DENIED is only for a lock file that cannot be written; the other refusals keep their codes."""
        store = st.open_tree(self.ws)
        with mock.patch.object(st, "try_lock", side_effect=OSError(errno.ENOLCK, "No locks available")):
            with self.assertRaises(wc.WorkflowError) as caught:
                store.gc(dry_run=True)
        self.assertEqual(caught.exception.code, "TREE_LOCK_UNAVAILABLE")
        with mock.patch.object(st, "try_lock", side_effect=BlockingIOError(errno.EWOULDBLOCK, "held")):
            with self.assertRaises(wc.WorkflowError) as caught:
                with store.locked(wait_s=0.05):
                    pass
        self.assertEqual(caught.exception.code, "TREE_LOCK_BUSY")

    def test_reproduce_without_a_writable_temporary_directory(self):
        """No usable temporary directory (a read-only sandbox: tempfile finds none), or one whose new folder the
        system refuses: WRITE_DENIED, and the --keep hint says a read-only sandbox has no folder to name."""
        refusals = {"none usable": mock.patch("tempfile.gettempdir", side_effect=FileNotFoundError(
                        errno.ENOENT, "No usable temporary directory found in ['/tmp']")),
                    "refused": mock.patch.object(os, "mkdir", side_effect=PermissionError(
                        errno.EACCES, "Permission denied", "os-optics-reproduce-x"))}
        for name, refused in refusals.items():
            with self.subTest(name), refused, self.assertRaises(wc.WorkflowError) as caught:
                api._private_folder(None)
            self.assertEqual(caught.exception.code, "WRITE_DENIED")
            message = str(caught.exception)
            self.assertIn("permission denied", message, "a host recognises a blocked write by these words")
            self.assertIn("--keep DIR runs it in a folder this process may write; under a read-only sandbox there "
                          "is none until the host grants write access", message)


class OpenLockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)

    def test_a_read_only_lock_file_is_refused_at_once(self):
        if sys.platform != "win32" and os.geteuid() == 0:
            self.skipTest("root writes a read-only file")
        path = self.tmp / "lock"
        path.touch()
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        started = time.monotonic()
        with self.assertRaises(_filelock.WriteDenied) as caught:
            _filelock.open_lock(path)
        self.assertLess(time.monotonic() - started, AT_ONCE_S)
        self.assertEqual(caught.exception.errno, errno.EACCES)
        self.assertNotIsInstance(caught.exception, PermissionError, "sharing_retry would retry a PermissionError")

    def test_a_read_only_file_system_is_refused_at_once(self):
        calls = []

        def erofs(path, flags, mode=0o777):
            calls.append(path)
            raise OSError(errno.EROFS, "Read-only file system", str(path))

        with mock.patch.object(_filelock.os, "open", erofs):
            with self.assertRaises(_filelock.WriteDenied) as caught:
                _filelock.open_lock(self.tmp / "lock")
        self.assertEqual((len(calls), caught.exception.strerror), (1, "Read-only file system"))

    def test_a_momentary_refusal_is_still_retried(self):
        """A Windows sharing violation ends by itself: it is retried as before."""
        real, refused = os.open, []

        def flaky(path, flags, mode=0o777):
            if len(refused) < 3:
                refused.append(path)
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real(path, flags, mode)

        with mock.patch.object(_filelock.os, "open", flaky), \
                mock.patch.object(_filelock, "_refused_for_a_moment", lambda path: True):
            fd = _filelock.open_lock(self.tmp / "lock")
        os.close(fd)
        self.assertEqual(len(refused), 3)

    @unittest.skipUnless(sys.platform == "win32", "Windows tells a sharing violation from a missing permission")
    def test_windows_tells_a_sharing_violation_from_a_missing_permission(self):
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        held = self.tmp / "held"
        held.touch()
        handle = kernel32.CreateFileW(str(held), 0x80000000, 0, None, 3, 0x80, None)  # GENERIC_READ, no sharing
        self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
        try:
            self.assertTrue(_filelock._refused_for_a_moment(held), "another process holds it: try again")
        finally:
            kernel32.CloseHandle(handle)
        self.assertTrue(_filelock._refused_for_a_moment(held), "it opens now")
        denied = self.tmp / "denied"
        denied.touch()
        os.chmod(denied, stat.S_IREAD)
        self.addCleanup(os.chmod, denied, stat.S_IREAD | stat.S_IWRITE)
        self.assertFalse(_filelock._refused_for_a_moment(denied), "no write permission: waiting does not help")


class ReadOnlyFileTests(ReadOnlyCase):
    """The lock files really read-only (the read-only attribute on Windows, mode 0444 on POSIX): the writers'
    first step, the lock, is refused at once by the operating system; the reads that would take a lock go on."""

    def setUp(self):
        super().setUp()
        if sys.platform != "win32" and os.geteuid() == 0:
            self.skipTest("root writes a read-only file")
        for lock in (tf.store_dir(self.ws) / ds.CURRENT_LOCK, ds.design_dir(self.ws, self.a) / "lock"):
            os.chmod(lock, stat.S_IREAD)
            self.addCleanup(os.chmod, lock, stat.S_IREAD | stat.S_IWRITE)

    def test_reads_answer_and_lock_takers_are_refused(self):
        answers = self.assert_reads_answer()
        self.assertIs(answers["node gc --dry-run"].get("read_only"), True)
        for argv in (("node", "mark", self.n1, "milestone"), ("requirement", "use", self.b),
                     ("requirement", "new", "--name", "Gamma")):
            with self.subTest(" ".join(argv[:3])):
                error = self.assert_write_refused(argv)
                self.assertTrue(error["path"].endswith("lock"), error)


@unittest.skipIf(sys.platform == "win32", "a POSIX folder without write permission")
class ReadOnlyFolderTests(ReadOnlyCase):
    """The whole store without write permission (POSIX folders 0555 and files 0444, as a read-only bind mount)."""

    def setUp(self):
        super().setUp()
        if os.geteuid() == 0:
            self.skipTest("root writes a read-only folder")
        store = tf.store_dir(self.ws)
        entries = [store, *store.rglob("*")]
        folders, files = [p for p in entries if p.is_dir()], [p for p in entries if p.is_file()]
        for path in files:
            os.chmod(path, 0o444)
        for folder in reversed(folders):
            os.chmod(folder, 0o555)
        self.addCleanup(lambda: [os.chmod(p, 0o755 if p in folders else 0o644) for p in [*folders, *files]])

    def test_reads_answer_and_writes_are_refused(self):
        before = snapshot(self.ws)
        self.assert_reads_answer()
        for argv in (("node", "mark", self.n1, "delivery"), ("node", "solution", "start", "x"),
                     ("requirement", "use", self.b)):
            with self.subTest(" ".join(argv[:3])):
                self.assert_write_refused(argv)
        self.assertEqual(snapshot(self.ws), before)


@requires_engine
class EngineTests(unittest.TestCase):
    """Real Projects committed to two requirements; the reads that load a Project with the Engine (show, verify,
    diff) answer in an unwritable workspace, and a commit is refused."""

    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name) for name in ds.BINDING_ENVS}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in saved:
            os.environ.pop(name, None)
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    def kit(self, main, *argv):
        code, out, err = invoke(main, [*argv, "--workspace", str(self.ws)])
        self.assertEqual(code, 0, err)
        return out

    def test_engine_reads_answer_and_a_commit_is_refused(self):
        a = self.kit(requirement_tool.main, "new", "--name", "Alpha", "--solution", "s1")["requirement"]["id"]
        p1 = tf.write_json(self.tmp / "p1.json", expander())
        p2 = tf.write_json(self.tmp / "p2.json", tf.radius_project(11.0))
        n1 = self.kit(node_tool.main, "commit", str(p1), "-m", "one")["node_id"]
        n2 = self.kit(node_tool.main, "commit", str(p2), "-m", "two")["node_id"]
        b = self.kit(requirement_tool.main, "new", "--name", "Beta", "--solution", "main")["requirement"]["id"]
        self.kit(node_tool.main, "commit", str(p1), "-m", "b one")
        self.kit(requirement_tool.main, "use", a)
        p3 = tf.write_json(self.tmp / "p3.json", tf.radius_project(10.0))
        before = snapshot(self.ws)
        with unwritable(self.ws):
            for argv in (("show", n2), ("show", n2, "--project"), ("verify",), ("verify", "--requirement", b),
                         ("diff", n1, n2), ("status",), ("log", "--all")):
                with self.subTest(" ".join(argv)):
                    code, out, err = invoke(node_tool.main, [*argv, "--workspace", str(self.ws)])
                    self.assertEqual(code, 0, err)
            code, out, err = invoke(node_tool.main, ["commit", str(p3), "--workspace", str(self.ws)])
            self.assertEqual((code, refusal(err)["code"]), (wc.ERROR_EXIT, "WRITE_DENIED"), err)
            code, out, err = invoke(node_tool.main, ["checkout", n1, "--out", str(self.ws / "out.json"),
                                                     "--workspace", str(self.ws)])
            self.assertEqual((code, refusal(err)["code"]), (wc.ERROR_EXIT, "WRITE_DENIED"), err)
        self.assertEqual(snapshot(self.ws), before)


class OtherWritersTests(unittest.TestCase):
    """The Kit's other writers in a folder this process may not write: refused at once, ``mode`` and the team and
    study locks with ``WRITE_DENIED``; the live channel's locks give up at once (a run never depends on its
    channel). Each failed before: ``mode set`` gave a bare ``PermissionError``, and the locks waited 5 s
    (``sharing_retry``) and then gave ``TEAM_LOCK_UNAVAILABLE``, a bare ``PermissionError`` or ``ChannelUnavailable``."""

    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        saved = {name: os.environ.get(name)
                 for name in (*ds.BINDING_ENVS, "OS_OPTICS_USER_SETTINGS", "DSH_OSO_ROOT_SESSION_ID")}
        self.addCleanup(lambda: [os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)
                                 for n, v in saved.items()])
        for name in saved:
            os.environ.pop(name, None)

    def refused_at_once(self, call):
        started = time.monotonic()
        with self.assertRaises(Exception) as caught:
            call()
        self.assertLess(time.monotonic() - started, AT_ONCE_S, "refused at once, not after a retry")
        return caught.exception

    def test_mode_set_and_clear_are_refused_with_write_denied(self):
        from os_optics_kit import mode_tool

        settings = self.tmp / "home" / ".os-optics" / "settings.json"
        os.environ["OS_OPTICS_USER_SETTINGS"] = str(settings)
        self.assertEqual(invoke(mode_tool.main, ["set", "user-directed"])[0], 0)
        with unwritable(self.tmp / "home"):
            for argv in (["set", "autonomous"], ["clear"]):
                with self.subTest(" ".join(argv)):
                    code, out, err = invoke(mode_tool.main, argv)
                    self.assertEqual((code, out), (wc.ERROR_EXIT, None), err)
                    self.assertEqual(refusal(err)["code"], "WRITE_DENIED", err)
            code, out, err = invoke(mode_tool.main, ["show"])
            self.assertEqual(code, 0, err)
        self.assertIn("user-directed", settings.read_text(encoding="utf-8"))

    def test_in_an_os_optics_host_the_refusal_names_the_design_mode_control(self):
        """In OS Optics Agent the settings file lies outside the folders the host's sandbox lets a shell write, also
        in its workspace-write mode: the refusal sends the agent to the person and the workbench header's Design
        mode control, never to a "read-only sandbox" (failed before: the generic WRITE_DENIED text)."""
        from os_optics_kit import mode_tool

        settings = self.tmp / "home" / ".os-optics" / "settings.json"
        os.environ["OS_OPTICS_USER_SETTINGS"] = str(settings)
        self.assertEqual(invoke(mode_tool.main, ["set", "user-directed"])[0], 0)  # clear writes only a saved mode
        for name, value in (("DSH_OSO_ROOT_SESSION_ID", "s-root"), (ds.DESIGN_ENV, "d-0123456789abcdef")):
            for argv in (["set", "autonomous"], ["clear"]):
                with self.subTest(f"{name} {' '.join(argv)}"), mock.patch.dict(os.environ, {name: value}), \
                        unwritable(self.tmp / "home"):
                    code, out, err = invoke(mode_tool.main, argv)
                    self.assertEqual((code, out), (wc.ERROR_EXIT, None), err)
                    error = refusal(err)
                    self.assertEqual(error["code"], "WRITE_DENIED", err)
                    self.assertIn("Design mode", error["message"])
                    self.assertIn("workbench header", error["message"])
                    self.assertIn("Tell the person", error["message"])
                    self.assertNotIn("read-only sandbox", error["message"])
        with unwritable(self.tmp / "home"):  # no host: the generic text
            code, out, err = invoke(mode_tool.main, ["set", "autonomous"])
        self.assertNotIn("workbench header", refusal(err)["message"])
        self.assertIn("read-only sandbox", refusal(err)["message"])

    def test_in_an_os_optics_host_the_saved_mode_and_the_hosts_override(self):
        """Failed before: ``mode set`` to the mode already saved was refused (the person was sent to a header that
        already shows it), and under the host's ``OS_OPTICS_DESIGN_MODE`` the refusal sent them to the header's
        Design mode, which is locked while the override decides. The control carries its Chinese labels."""
        from os_optics_kit import mode_tool

        settings = self.tmp / "home" / ".os-optics" / "settings.json"
        os.environ["OS_OPTICS_USER_SETTINGS"] = str(settings)
        self.assertEqual(invoke(mode_tool.main, ["set", "user-directed"])[0], 0)
        before = settings.read_bytes()
        host = {"DSH_OSO_ROOT_SESSION_ID": "s-root"}
        with mock.patch.dict(os.environ, host), unwritable(self.tmp / "home"):
            code, out, err = invoke(mode_tool.main, ["set", "用户主导"])
            self.assertEqual((code, out["status"], out["mode"]), (0, "COMPLETED", "user-directed"), err)
            code, out, err = invoke(mode_tool.main, ["set", "autonomous"])
        self.assertEqual(refusal(err)["control"], {
            "en": "Design mode", "zh": "设计模式", "where": "workbench header",
            "choices": [{"en": "Autonomous", "zh": "自主设计"}, {"en": "User-Directed", "zh": "用户主导"}]})
        self.assertIn("Design mode (设计模式) in the workbench header", refusal(err)["message"])
        for argv in (["set", "autonomous"], ["clear"]):
            with self.subTest(" ".join(argv)), mock.patch.dict(os.environ, dict(host, OS_OPTICS_DESIGN_MODE="自主设计")), \
                    unwritable(self.tmp / "home"):
                code, out, err = invoke(mode_tool.main, argv)
                self.assertEqual((code, out), (wc.ERROR_EXIT, None), err)
                error = refusal(err)
                self.assertEqual((error["code"], error["override"]), ("WRITE_DENIED", "OS_OPTICS_DESIGN_MODE"), err)
                self.assertIn("OS_OPTICS_DESIGN_MODE", error["message"])
                self.assertIn("autonomous", error["message"])
                self.assertIn("Tell the person", error["message"])
                self.assertNotIn("workbench header", error["message"])
                self.assertNotIn("control", error)
        self.assertEqual(settings.read_bytes(), before)

    def test_a_refused_mode_write_names_the_settings_file(self):
        """kit#213. Failed before: outside a host, a refused ``mode set``/``clear`` named the staging file next to
        the settings file (``.settings.json.<pid>-<hex>.tmp``), which the agent never asked to write."""
        from os_optics_kit import mode_tool

        settings = self.tmp / "home" / ".os-optics" / "settings.json"
        os.environ["OS_OPTICS_USER_SETTINGS"] = str(settings)
        self.assertEqual(invoke(mode_tool.main, ["set", "user-directed"])[0], 0)
        with unwritable(self.tmp / "home"):
            for argv in (["set", "autonomous"], ["clear"]):
                with self.subTest(" ".join(argv)):
                    code, out, err = invoke(mode_tool.main, argv)
                    error = refusal(err)
                    self.assertEqual((code, error["code"]), (wc.ERROR_EXIT, "WRITE_DENIED"), err)
                    self.assertEqual(error["path"], settings.as_posix())
                    self.assertIn(f"cannot write {settings.as_posix()} (Permission denied)", error["message"])
                    self.assertNotIn(".tmp", err)

    def test_in_an_os_optics_host_the_default_with_nothing_saved_completes(self):
        """kit#213. Failed before: in a host with no saved setting, ``mode set autonomous`` was refused and sent the
        person to the workbench header, although autonomous (the default) was already in force."""
        from os_optics_kit import mode_tool

        settings = self.tmp / "home" / ".os-optics" / "settings.json"
        os.environ["OS_OPTICS_USER_SETTINGS"] = str(settings)
        with mock.patch.dict(os.environ, {"DSH_OSO_ROOT_SESSION_ID": "s-root"}), unwritable(self.tmp / "home"):
            for spelling in ("autonomous", "自主设计"):
                with self.subTest(spelling):
                    code, out, err = invoke(mode_tool.main, ["set", spelling])
                    self.assertEqual((code, out["status"], out["mode"], out["source"]),
                                     (0, "COMPLETED", "autonomous", "default"), err)
                    self.assertNotIn("saved", out)
                    self.assertIn("nothing was written", out["note"])
            code, out, err = invoke(mode_tool.main, ["set", "user-directed"])  # a change is still refused
            self.assertEqual((code, refusal(err)["code"]), (wc.ERROR_EXIT, "WRITE_DENIED"), err)
        self.assertFalse(settings.parent.exists())

    def test_the_skill_pages_give_the_next_step_of_write_denied(self):
        skill = Path(__file__).resolve().parents[1] / "skills" / "optical-design"
        mode_page = (skill / "tools" / "mode.md").read_text(encoding="utf-8")
        limits = mode_page.split("## Limits", 1)[1].split("## Version", 1)[0]
        self.assertIn("`WRITE_DENIED`", limits)
        self.assertIn("workbench header", limits)
        self.assertIn("`workflows/design-team/hosts.md`", limits)
        when = " ".join(mode_page.split("## When to use", 1)[1].split("## When not to use", 1)[0].split())
        self.assertIn("in OS Optics Agent, point them to Design mode in the workbench header", when)
        self.assertIn("unless they chose Full access", when)
        from os_optics_kit import mode_tool

        self.assertIn("unless the person chose Full access", " ".join((mode_tool.__doc__ or "").split()))
        table = (skill / "workflows" / "design-tree" / "refusals.md").read_text(encoding="utf-8")
        row = next(line for line in table.splitlines() if line.startswith("| `WRITE_DENIED`"))
        steps = row.rsplit("|", 2)[1]
        self.assertTrue(steps.strip().startswith("the person chose Read Only: tell them"), row)
        self.assertLess(steps.index("Read Only"), steps.index("`REQUIREMENT_CHOICE`"), row)
        self.assertIn("outside the workspace", steps)
        self.assertNotIn("working folder", steps)
        self.assertIn("reproduce can be refused with `WRITE_DENIED`", table)

    def test_the_team_lock_is_refused_with_write_denied(self):
        from os_optics_kit.team.store import TeamStore

        ws = self.tmp / "ws"
        (ws / ".os-optics").mkdir(parents=True)
        store = TeamStore(ws)
        for exists in (False, True):  # the team folder not made yet, then made with its LOCK
            if exists:
                with store.locked():
                    pass
            with self.subTest(exists=exists), unwritable(ws):
                error = self.refused_at_once(lambda: store.locked().__enter__())
                self.assertIsInstance(error, wc.WorkflowError)
                self.assertEqual(error.code, "WRITE_DENIED", error)
                self.assertIn("this process may not write there", str(error))

    def test_the_study_owner_lock_is_refused_with_write_denied(self):
        from os_optics_kit.study import store as study_store

        study = self.tmp / "study"
        study.mkdir()
        with unwritable(study):
            error = self.refused_at_once(lambda: study_store.acquire_execution(study))
        self.assertIsInstance(error, wc.WorkflowError)
        self.assertEqual(error.code, "WRITE_DENIED", error)
        self.assertIn(study_store.OWNER_LOCK, str(error))
        self.assertFalse((study / study_store.OWNER_FILE).exists())

    def test_the_live_channel_locks_give_up_at_once(self):
        from os_optics_kit.live import capture, registry

        folder = self.tmp / "case"
        folder.mkdir()
        with unwritable(folder):
            error = self.refused_at_once(lambda: registry._case_lock(folder).__enter__())
            self.assertIsInstance(error, registry.ChannelUnavailable)
            self.assertIn("registry.lock cannot be opened", str(error))
            error = self.refused_at_once(lambda: capture._open_lock(folder / "run.lock"))
            self.assertIsInstance(error, _filelock.WriteDenied)


if __name__ == "__main__":
    unittest.main()
