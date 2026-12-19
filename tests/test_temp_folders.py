"""The Kit's temporary and private folders stay writable inside an agent host's sandbox on Windows (``_tempdir``).

Python 3.12.4+ gives a folder ``os.mkdir(path, 0o700)`` makes on Windows (``tempfile.mkdtemp``,
``tempfile.TemporaryDirectory``) a protected access list of its own; the host's ACL runner in workspace-write (its
write grant is an inherited entry) could then make the folder but write nothing in it, so ``node reproduce`` without
``--keep`` failed with WRITE_DENIED there. The Windows tests read the folder's access list back: it must inherit
(not be protected). The guard keeps every other folder of the Kit's tools on ``_tempdir``."""

from __future__ import annotations

import errno
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unittest
from unittest import mock

from tests.workflow_fixtures import TempDir

from os_optics_kit import _tempdir
from os_optics_kit.live import channel as live_channel
from os_optics_kit.tree import api

TOOLS = Path(__file__).resolve().parents[1] / "tools" / "os_optics_kit"
#: Owner-only folders on purpose: the helpers themselves, and the embedded Viewer's descriptor folder (it sets a
#: protected access list for this user on Windows and checks it back: its secret is never readable by others).
OWNER_ONLY_ALLOWED = {"_tempdir.py", "viewer/endpoint.py"}
OWNER_ONLY = re.compile(r"tempfile\.mkdtemp\(|tempfile\.TemporaryDirectory\(|from tempfile import[^\n]*"
                        r"(?:mkdtemp|TemporaryDirectory)|mode=0o700|mkdir\([^)\n]*0o700")


def dacl_protected(path: Path) -> bool:
    """Whether the access list of ``path`` is protected (inherits nothing from its parent): Windows only."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get = advapi32.GetNamedSecurityInfoW
    get.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    get.restype = wintypes.DWORD
    control_of = advapi32.GetSecurityDescriptorControl
    control_of.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    se_file_object, dacl_information, se_dacl_protected = 1, 4, 0x1000
    found = get(str(path), se_file_object, dacl_information, None, None, None, None, ctypes.byref(descriptor))
    if found != 0:
        raise OSError(found, "GetNamedSecurityInfoW failed", str(path))
    try:
        control, revision = wintypes.WORD(), wintypes.DWORD()
        if not control_of(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(control.value & se_dacl_protected)
    finally:
        kernel32.LocalFree(descriptor)


class GuardTests(unittest.TestCase):
    def test_the_tools_make_no_owner_only_folder_but_through_tempdir(self):
        found = []
        for path in sorted(TOOLS.rglob("*.py")):
            rel = path.relative_to(TOOLS).as_posix()
            if rel in OWNER_ONLY_ALLOWED:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if OWNER_ONLY.search(line):
                    found.append(f"{rel}:{number}: {line.strip()}")
        self.assertEqual(found, [], "use _tempdir.mkdtemp / TemporaryDirectory / private_mkdir: on Windows a 0700 "
                                    "folder cannot be written inside an agent host's sandbox")


class MkdtempTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)

    def test_the_windows_way_names_a_new_folder_and_tries_another_name_when_one_is_taken(self):
        names = iter(["aaaa", "aaaa", "bbbb"])
        with mock.patch.object(_tempdir.secrets, "token_hex", lambda _n: next(names)):
            first = _tempdir._inheriting(prefix="p-", suffix=".x", dir=self.tmp)
            second = _tempdir._inheriting(prefix="p-", suffix=".x", dir=self.tmp)
        self.assertEqual(Path(first), self.tmp / "p-aaaa.x")
        self.assertEqual(Path(second), self.tmp / "p-bbbb.x")
        self.assertTrue(Path(second).is_dir())

    def test_the_windows_way_refuses_a_folder_it_may_not_write_at_once(self):
        calls = []

        def refuse(path, *args):
            calls.append(path)
            raise PermissionError(errno.EACCES, "Access is denied", path)

        with mock.patch.object(_tempdir.os, "mkdir", refuse), self.assertRaises(PermissionError):
            _tempdir._inheriting(dir=self.tmp)
        self.assertEqual(len(calls), 1, "no retry loop on a refusal (tempfile retries TMP_MAX times on Windows)")

    def test_no_usable_temporary_directory_is_tempfiles_own_refusal(self):
        missing = FileNotFoundError(errno.ENOENT, "No usable temporary directory found")
        for make in (_tempdir.mkdtemp, _tempdir._inheriting):
            with self.subTest(make.__name__), mock.patch.object(tempfile, "gettempdir", side_effect=missing), \
                    self.assertRaises(FileNotFoundError):
                make()

    def test_a_temporary_directory_is_removed_with_a_read_only_file_in_it(self):
        with _tempdir.TemporaryDirectory(prefix="t-", dir=self.tmp) as name:
            folder = Path(name)
            self.assertEqual(folder.parent, self.tmp)
            (folder / "sub").mkdir()
            (folder / "sub" / "locked.txt").write_text("x", encoding="utf-8")
            os.chmod(folder / "sub" / "locked.txt", stat.S_IREAD)
        self.assertFalse(folder.exists())
        held = _tempdir.TemporaryDirectory(dir=self.tmp)
        held.cleanup()
        held.cleanup()  # a second cleanup does nothing
        self.assertFalse(Path(held.name).exists())


@unittest.skipIf(os.name == "nt", "POSIX permissions")
class PosixTests(unittest.TestCase):
    """On POSIX the helpers are ``tempfile``'s own: a folder in them that its owner made read-only (0555) or closed
    (0000) is still removed at the end, as ``tempfile.TemporaryDirectory`` removes it."""

    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)

    def test_the_temporary_directory_is_tempfiles_own(self):
        self.assertIs(_tempdir.TemporaryDirectory, tempfile.TemporaryDirectory)

    def test_a_read_only_or_closed_subfolder_is_removed(self):
        for mode in (0o555, 0o000):
            with self.subTest(oct(mode)):
                with _tempdir.TemporaryDirectory(prefix="t-", dir=self.tmp) as name:
                    sub = Path(name) / "sub"
                    sub.mkdir()
                    (sub / "file.txt").write_text("x", encoding="utf-8")
                    os.chmod(sub, mode)
                self.assertFalse(Path(name).exists())


@unittest.skipUnless(sys.platform == "win32", "Windows access lists")
class WindowsInheritanceTests(unittest.TestCase):
    """Every folder the Kit makes for its own writes inherits its parent's access (the sandbox's write grant)."""

    def setUp(self):
        self._tmp = TempDir()
        self.tmp = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)

    def test_pythons_own_0700_folder_is_protected_which_is_the_cause(self):
        if sys.version_info < (3, 12, 4):
            self.skipTest("Python before 3.12.4 ignored the mode on Windows")
        self.assertTrue(dacl_protected(Path(tempfile.mkdtemp(dir=self.tmp))))

    def test_the_kits_folders_inherit(self):
        held = _tempdir.TemporaryDirectory(prefix="t-", dir=self.tmp)
        self.addCleanup(held.cleanup)
        made = {
            "mkdtemp": Path(_tempdir.mkdtemp(prefix="m-", dir=self.tmp)),
            "TemporaryDirectory": Path(held.name),
            "private_mkdir": self.tmp / "private",
        }
        _tempdir.private_mkdir(made["private_mkdir"])
        folder, temporary = api._private_folder(None)  # node reproduce without --keep
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        self.assertTrue(temporary)
        made["node reproduce"] = folder
        writer = live_channel.ChannelWriter(self.tmp / "channel", "s-1")
        self.assertIsNotNone(writer.begin({"label": "x"}), writer.error)
        writer.end(exit_code=0, run_dir="run", execution_outcome=None)
        made["live stream"] = writer.stream_dir
        for name, path in made.items():
            with self.subTest(name):
                self.assertTrue(path.is_dir())
                self.assertFalse(dacl_protected(path), f"{path} has an access list of its own")


if __name__ == "__main__":
    unittest.main()
