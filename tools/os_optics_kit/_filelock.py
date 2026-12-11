"""The kit's byte lock and its Windows sharing retry, shared by the study store, the live channel and the design tree.

* ``try_lock(fd)``: take an exclusive operating-system lock on the open file ``fd`` without waiting. A lock held by
  another process raises ``BlockingIOError`` (POSIX ``flock``: EWOULDBLOCK) or ``PermissionError`` (Windows
  ``msvcrt.locking`` of the first byte: EACCES); any other ``OSError`` (ENOLCK, ENOSYS, ENOTSUP, ...) means the file
  system cannot lock files at all. The lock ends with its process, so a killed holder never leaves it taken.
* ``unlock(fd)``: release it.
* ``sharing_retry(action, budget_s=5.0)``: ``action()``, retried while Windows refuses it with ``PermissionError``
  because another process has the file open for a moment (a reader, a scanner, a removal not finished yet).

Callers open the lock file with ``os.open(path, os.O_CREAT | os.O_RDWR)`` and never remove it (removing it would let
two callers lock two different files).
"""

from __future__ import annotations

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
