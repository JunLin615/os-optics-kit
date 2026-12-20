"""The kit's byte lock and its Windows sharing retry, shared by the study store, the live channel and the design tree.

* ``try_lock(fd)``: take an exclusive operating-system lock on the open file ``fd`` without waiting. A lock held by
  another process raises ``BlockingIOError`` (POSIX ``flock``: EWOULDBLOCK) or ``PermissionError`` (Windows
  ``msvcrt.locking`` of the first byte: EACCES); any other ``OSError`` (ENOLCK, ENOSYS, ENOTSUP, ...) means the file
  system cannot lock files at all. The lock ends with its process, so a killed holder never leaves it taken.
* ``unlock(fd)``: release it.
* ``sharing_retry(action, budget_s=5.0)``: ``action()``, retried while Windows refuses it with ``PermissionError``
  because another process has the file open for a moment (a reader, a scanner, a removal not finished yet).
* ``open_lock(path)``: open (create) a lock file for ``try_lock``. A refusal to write it that waiting does not end (a
  read-only sandbox, a read-only folder, file or file system) raises ``WriteDenied`` at once; a momentary refusal
  (Windows: another process has the file open without sharing) is retried like ``sharing_retry``.

Callers open the lock file with ``open_lock`` (``os.open(path, os.O_CREAT | os.O_RDWR)``) and never remove it
(removing it would let two callers lock two different files; it also keeps a lock file from being "deleted but
still open", which Windows refuses like a missing permission).
"""

from __future__ import annotations

import errno
import os
import sys
import time
from typing import Callable, TypeVar

T = TypeVar("T")


def sharing_retry(action: Callable[[], T], budget_s: float = 5.0) -> T:
    """``action()``, retried for up to ``budget_s`` seconds while Windows refuses it because another process has
    the file open for a moment (a reader of the file, or a removal not finished yet)."""
    deadline = time.monotonic() + budget_s
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


class WriteDenied(OSError):
    """This process may not create or write a lock file, and waiting does not change that: a read-only sandbox, a
    read-only folder or file, a read-only file system. ``errno``, ``strerror`` and ``filename`` are the refusal's."""


#: Windows errors of ``CreateFileW`` that end by themselves: another process has the file open without sharing it
#: (ERROR_SHARING_VIOLATION) or has locked a range of it (ERROR_LOCK_VIOLATION).
_MOMENTARY_WINERRORS = (32, 33)


def _refused_for_a_moment(path: str | os.PathLike) -> bool:
    """Whether the ``PermissionError`` ``os.open`` just gave for ``path`` on Windows may end by itself (a sharing
    violation: try again) rather than being a missing write permission. ``os.open`` reports both as EACCES, so the
    open is asked again of ``CreateFileW``, whose error tells them apart. An open that succeeds now (the other
    process let go) also counts as momentary; a POSIX system has no sharing violations."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read_write, share_all, open_always, normal = 0xC0000000, 0x7, 4, 0x80
    handle = create(os.fspath(path), generic_read_write, share_all, None, open_always, normal, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        return ctypes.get_last_error() in _MOMENTARY_WINERRORS
    kernel32.CloseHandle(handle)
    return True


def open_lock(path: str | os.PathLike, budget_s: float = 5.0, mode: int = 0o644) -> int:
    """``os.open(path, os.O_CREAT | os.O_RDWR, mode)`` of a lock file, for ``try_lock``. A momentary Windows
    refusal is retried for up to ``budget_s`` seconds (``sharing_retry``); a refusal to write that waiting does not
    end raises ``WriteDenied`` at once: EACCES or EPERM that is no sharing violation, or EROFS. A caller that only
    reads then goes on without the lock; a writer refuses."""

    def attempt() -> int:
        try:
            return os.open(path, os.O_CREAT | os.O_RDWR, mode)
        except PermissionError as exc:
            if _refused_for_a_moment(path):
                raise
            raise WriteDenied(exc.errno, exc.strerror, exc.filename) from None
        except OSError as exc:
            if exc.errno == errno.EROFS:
                raise WriteDenied(exc.errno, exc.strerror, exc.filename) from None
            raise

    return sharing_retry(attempt, budget_s)


def try_lock(fd: int) -> None:
    """Take the exclusive lock of ``fd`` or raise at once (module docstring)."""
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock(fd: int) -> None:
    """Release the lock ``try_lock`` took on ``fd``."""
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)
