"""Temporary folders the Kit's own process can write into, also inside an agent host's sandbox on Windows.

Python 3.12.4 and later give a folder that ``os.mkdir(path, 0o700)`` makes on Windows (and so every folder of
``tempfile.mkdtemp`` and ``tempfile.TemporaryDirectory``) an access list of its own: full control for its owner,
SYSTEM and Administrators, nothing inherited. A process an agent host confines with a restricted token (the ACL
runner of the workspace-write mode, whose write grant is an inherited entry of the workspace and of its temporary
folder) can then make such a folder but write nothing in it.

``mkdtemp`` and ``TemporaryDirectory`` here make the folder with a plain ``os.mkdir`` on Windows, under a random
name, so it inherits the access of the folder it lies in, as on every Python before 3.12.4 (whose 0700 meant
nothing on Windows). Elsewhere they are ``tempfile``'s own (mode 0700): ``TemporaryDirectory`` is
``tempfile.TemporaryDirectory`` itself, cleanup included. ``private_mkdir`` is ``Path.mkdir`` that is owner-only (0700)
on POSIX and inherits on Windows. A folder that must be private on Windows too sets its own
access list (``viewer/endpoint.py``)."""

from __future__ import annotations

import os
from pathlib import Path
import secrets
import shutil
import stat
import sys
import tempfile
from types import TracebackType
from typing import Any
import weakref


def mkdtemp(suffix: str | None = None, prefix: str | None = None, dir: str | os.PathLike[str] | None = None) -> str:
    """``tempfile.mkdtemp``, whose folder inherits its parent's access on Windows (module docstring). Without a
    usable temporary directory it raises ``FileNotFoundError`` like ``tempfile.gettempdir``; a folder that may not be
    written raises the ``PermissionError`` of ``os.mkdir`` at once."""
    if os.name != "nt":
        return tempfile.mkdtemp(suffix, prefix, dir)
    return _inheriting(suffix, prefix, dir)


def _inheriting(suffix: str | None = None, prefix: str | None = None,
                dir: str | os.PathLike[str] | None = None) -> str:
    """``mkdtemp`` on Windows: a plain ``os.mkdir`` under a random name, another name when one is taken."""
    base = os.path.abspath(os.fspath(dir) if dir is not None else tempfile.gettempdir())
    head = tempfile.gettempprefix() if prefix is None else prefix
    for _ in range(tempfile.TMP_MAX):
        path = os.path.join(base, f"{head}{secrets.token_hex(6)}{suffix or ''}")
        sys.audit("tempfile.mkdtemp", path)
        try:
            os.mkdir(path)
        except FileExistsError:
            continue
        return path
    raise FileExistsError(f"no free name for a temporary folder in {base}")


def _remove(path: str, ignore_errors: bool) -> None:
    """Remove the folder ``path`` and everything in it; a read-only file is made writable first (Windows refuses to
    remove it otherwise), a folder already gone is fine."""

    def again(function: Any, target: str, error: Any) -> None:
        error = error[1] if isinstance(error, tuple) else error
        if isinstance(error, FileNotFoundError):
            return
        try:
            os.chmod(target, stat.S_IWRITE)
            function(target)
        except OSError:
            if not ignore_errors:
                raise

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=again)
    else:  # pragma: no cover - Python 3.11
        shutil.rmtree(path, onerror=again)


class _InheritingTemporaryDirectory:
    """``tempfile.TemporaryDirectory`` made by ``mkdtemp`` on Windows (module docstring): ``name``, ``cleanup()``, and
    a ``with`` that gives the folder's path and removes the folder at its end."""

    def __init__(self, suffix: str | None = None, prefix: str | None = None,
                 dir: str | os.PathLike[str] | None = None, ignore_cleanup_errors: bool = False) -> None:
        self.name = mkdtemp(suffix, prefix, dir)
        self._finalizer = weakref.finalize(self, _remove, self.name, ignore_cleanup_errors)

    def __enter__(self) -> str:
        return self.name

    def __exit__(self, kind: type[BaseException] | None, value: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self.cleanup()

    def cleanup(self) -> None:
        detached = self._finalizer.detach()
        if detached is not None:
            _remove(*detached[2])

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name!r}>"


# ``tempfile.TemporaryDirectory`` on POSIX (its 0700 folder and its cleanup, which also removes a subfolder made
# read-only), the inheriting one on Windows.
if sys.platform == "win32":
    TemporaryDirectory = _InheritingTemporaryDirectory
else:
    TemporaryDirectory = tempfile.TemporaryDirectory


def private_mkdir(path: str | os.PathLike[str], *, parents: bool = False, exist_ok: bool = False) -> None:
    """``Path(path).mkdir``: the new folder owner-only (0700) on POSIX, inheriting its parent's access on Windows
    (module docstring)."""
    if os.name == "nt":
        Path(path).mkdir(parents=parents, exist_ok=exist_ok)
    else:
        Path(path).mkdir(mode=0o700, parents=parents, exist_ok=exist_ok)
