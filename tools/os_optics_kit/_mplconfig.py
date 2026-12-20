"""A configuration and cache folder for matplotlib that this process may write, chosen before matplotlib is imported.

matplotlib keeps its font cache in its configuration folder (``MPLCONFIGDIR``, else a per-user default). When that
folder cannot be made or written, as in an agent host's sandbox that lets a shell write only its workspace and its
temporary folder, matplotlib makes a ``tempfile.mkdtemp`` folder instead, warns about it on every run, builds the
font cache anew (seconds) and removes the folder at exit. On Windows, with Python 3.12.4 and later, that folder has
an owner-only access list the sandboxed process cannot write in (``_tempdir``): the font cache is not saved, the
removal at exit fails with a ``PermissionError`` traceback, and the folder stays behind.

``prepare`` (run by ``os-optics-kit`` before each command that may import matplotlib, ``cli.MATPLOTLIB_COMMANDS``;
every other command leaves matplotlib's folders alone) leaves a set ``MPLCONFIGDIR`` alone, and a
default folder matplotlib uses that already holds this matplotlib's font cache (matplotlib only reads it then, so a
sandbox that refuses writes there does not matter), and a writable default folder. Otherwise it sets
``MPLCONFIGDIR`` to a folder this process may write and keep:

- ``<workspace>/.os-optics/cache/matplotlib`` when a host bound the process to a workspace
  (``DSH_OSO_DESIGN_WORKSPACE``), made only when it is chosen;
- else ``os-optics-kit-matplotlib-<user>`` in the temporary folder, under the same name every time so the font cache
  is built once (owner-only on POSIX, where a folder of that name that another user owns is not used).

A process the child processes of a command start inherits the setting. When no folder is writable (a read-only
sandbox), a workspace folder that already holds a font cache is still set (matplotlib reads it and need not write);
otherwise nothing is set and matplotlib does what it did before. Nothing is done when matplotlib is not installed."""

from __future__ import annotations

import getpass
from importlib import metadata, util
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
from typing import MutableMapping

from . import _tempdir

ENV = "MPLCONFIGDIR"
WORKSPACE_ENV = "DSH_OSO_DESIGN_WORKSPACE"
#: The folder under a workspace: the Kit's own folder, beside the requirements (``.os-optics/designs``).
WORKSPACE_FOLDER = (".os-optics", "cache", "matplotlib")
TEMP_PREFIX = "os-optics-kit-matplotlib-"


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:2])


def default_folders(environ: MutableMapping[str, str] | None = None, platform: str | None = None,
                    version: tuple[int, ...] | None = None) -> list[Path]:
    """The folders matplotlib (``version``, default: the installed one) uses when ``MPLCONFIGDIR`` is unset: its
    configuration and its cache folder (one folder outside Linux). Empty when the home folder is unknown."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    try:
        home = Path.home()
    except RuntimeError:
        return []
    if platform.startswith(("linux", "freebsd")):
        return [Path(environ.get("XDG_CONFIG_HOME") or home / ".config", "matplotlib"),
                Path(environ.get("XDG_CACHE_HOME") or home / ".cache", "matplotlib")]
    old = home / ".matplotlib"
    if platform == "win32":
        if version is None:
            try:
                version = _version(metadata.version("matplotlib"))
            except (metadata.PackageNotFoundError, ValueError):
                version = ()
        local = environ.get("LOCALAPPDATA")
        if version >= (3, 11) and not old.is_dir() and local:  # matplotlib 3.11 moved it to %LOCALAPPDATA%
            return [Path(local, "matplotlib")]
    return [old]


def font_cache_name() -> str | None:
    """The name of the installed matplotlib's font cache, ``fontlist-v<FontManager.__version__>.json``, read from
    its ``font_manager.py`` without importing matplotlib; None when it cannot be told."""
    spec = util.find_spec("matplotlib")
    locations = getattr(spec, "submodule_search_locations", None)
    if not locations:
        return None
    for location in locations:
        try:
            source = Path(location, "font_manager.py").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found = re.search(r"^class FontManager\b.*?^    __version__ = ([\"']?)([\w.]+)\1\s*$", source, re.M | re.S)
        if found:
            return f"fontlist-v{found.group(2)}.json"
    return None


def read_in_place(folders: list[Path]) -> bool:
    """Whether matplotlib would use the default ``folders`` as they are and only read its font cache there: each is
    a folder ``os.access`` calls writable (matplotlib's own test) and the cache folder, the last, holds this
    matplotlib's font cache."""
    name = font_cache_name()
    if not folders or name is None:
        return False
    resolved = [folder.resolve() for folder in folders]
    return all(folder.is_dir() and os.access(folder, os.W_OK) for folder in resolved) and \
        (resolved[-1] / name).is_file()


def writable(folder: Path) -> bool:
    """Whether this process may make ``folder`` (with its parents, as matplotlib does) and write in it: a file is
    made and removed again, since ``os.access`` on Windows answers from the read-only attribute alone."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".os-optics-kit-probe-{secrets.token_hex(4)}"
        os.close(os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        os.unlink(probe)
    except OSError:
        return False
    return True


def could_make(folder: Path, root: Path) -> bool:
    """Whether this process could make ``folder``, at or below the existing folder ``root``, and write in it, without
    making it: a file is made and removed again in the deepest folder of the path that exists."""
    existing = folder
    while not existing.exists():
        if existing == root or existing.parent == existing:
            return False
        existing = existing.parent
    if existing != root and root not in existing.parents:
        return False
    try:
        probe = existing / f".os-optics-kit-probe-{secrets.token_hex(4)}"
        os.close(os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        os.unlink(probe)
    except OSError:
        return False
    return True


def _user() -> str:
    """This user, as a folder name: the user id on POSIX, the account name on Windows."""
    if sys.platform != "win32":
        return str(os.getuid())
    try:
        name = getpass.getuser()
    except Exception:  # noqa: BLE001 - getuser raises whatever its last lookup raises
        name = "user"
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:64] or "user"


def _ours(folder: Path) -> bool:
    """On POSIX: ``folder`` is a folder of this user that nobody else may write (not a link someone planted)."""
    if sys.platform == "win32":
        return True
    info = os.lstat(folder)
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022


def _temp_folder() -> Path | None:
    """The stable folder in the temporary folder, made when missing; None when it cannot be used."""
    try:
        folder = Path(tempfile.gettempdir()) / f"{TEMP_PREFIX}{_user()}"
        _tempdir.private_mkdir(folder, exist_ok=True)
        if not _ours(folder):
            return None
    except OSError:
        return None
    return folder if writable(folder) else None


def choose(environ: MutableMapping[str, str] | None = None) -> Path | None:
    """The folder ``prepare`` sets, or None when it sets nothing (module docstring)."""
    environ = os.environ if environ is None else environ
    if environ.get(ENV) or util.find_spec("matplotlib") is None:
        return None
    defaults = default_folders(environ)
    if read_in_place(defaults) or (defaults and all(writable(folder.resolve()) for folder in defaults)):
        return None
    workspace = environ.get(WORKSPACE_ENV, "").strip()
    folder = Path(workspace, *WORKSPACE_FOLDER) if workspace and os.path.isabs(workspace) else None
    if folder is not None and could_make(folder, Path(workspace)):
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        else:
            if writable(folder):
                return folder
    temporary = _temp_folder()
    if temporary is None and folder is not None and any(folder.glob("fontlist-*.json")):
        return folder  # nothing writable (read-only): the workspace's font cache still reads
    return temporary


def prepare(environ: MutableMapping[str, str] | None = None) -> Path | None:
    """Set ``MPLCONFIGDIR`` when matplotlib could not write its default folder (module docstring); the folder set,
    else None. Never raises: matplotlib's own fallback is still there."""
    environ = os.environ if environ is None else environ
    try:
        folder = choose(environ)
    except Exception:  # noqa: BLE001 - a cache folder is never a reason for a command not to run
        return None
    if folder is not None:
        environ[ENV] = str(folder)
    return folder
