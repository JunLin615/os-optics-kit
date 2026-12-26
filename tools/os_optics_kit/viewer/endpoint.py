"""The endpoint descriptor of an embedded Viewer (``view --embed``): publish, read, verify, reuse and retract.

The descriptor (default ``.os-optics/run/viewer.json`` in the workspace: that of ``--tree`` when given, else that of
PATH) is compact ASCII JSON::

    {"schema": "os-optics-kit.viewer-endpoint", "schema_version": 1,
     "url": "http://127.0.0.1:<port>/", "origin": "http://127.0.0.1:<port>", "host": "127.0.0.1", "port": <port>,
     "pid": <pid>, "instance_id": "<32 hex>", "kit_version": "...", "workspace": "<absolute path>",
     "tree_root": "<absolute path>" | null, "channel": "<absolute path>" | null,
     "input": {"kind", "path", "project", "run", "configuration", "live", "evaluate"},
     "session": "<SHA-256 of the host session>" | null,
     "embed": {"enabled": true, "parent_origins": [...]}, "started_at": "<UTC ISO 8601>",
     "secret": "<unpadded base64url of 32 random bytes>"}

``instance_id`` is public (correlation, cache invalidation); ``secret`` is the separate per-instance HMAC key of
``embed_auth``. Every start draws both anew. ``input`` is the resolved, non-secret input spec ``--ensure`` compares.
``session`` tells whose rights in a team delivery the Viewer applies (null: started outside a host session);
``tree_root`` is the design-tree workspace the Viewer serves (``--tree``), else null, and is compared too.

Protection (fail closed, ``EMBED_ENDPOINT_UNPROTECTED``). POSIX: the descriptor's directory is owned by this user, not
a symbolic link and mode 0700 (the default ``.os-optics/run`` is created or tightened so; another existing directory
must already be private); every ancestor up to the file-system root is owned by this user or root and not writable by
other users unless sticky (like ssh's StrictModes; as in Debian's, a group-writable ancestor is accepted when its group
is its owner's private group, which must also be the owner's primary group), so nothing on the way can be replaced; the files are then created, renamed, locked and
removed relative to an open descriptor of the checked directory (``dir_fd``), the descriptor and its temporary file
0600 with ``O_EXCL`` and ``O_NOFOLLOW``. Windows: the default directory gets a protected ACL
(``icacls`` from the system directory, by full path: inheritance removed, full control for this user's SID, read from
the process token, inherited by the files created in it); every directory, default or not, is then read back and must
be owned by this user (or SYSTEM/Administrators) with a protected DACL granting access to no one else, and every file
written or read is checked the same way through its handle. A ``.gitignore`` holding ``*`` keeps the directory out of
Git.

Publication is atomic: a temporary file in the same directory, flushed to disk, then ``os.replace``. It happens after
the listener is bound and the proof routes answer, under a byte lock beside the descriptor (``viewer.json.lock``), so
two ``--ensure`` starts for one workspace serialize: the second finds the first's healthy instance. A start that fails
before it publishes removes, under the lock, a descriptor whose Viewer fails its health check. On a clean stop the
descriptor is removed if it still names this instance.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import errno
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
from typing import Any, Callable, Iterator

from .._filelock import sharing_retry, try_lock, unlock
from .._version import __version__ as KIT_VERSION
from . import embed_auth
from .embed import EMBED_HOST, EmbedConfig, viewer_origin
from .snapshot import SnapshotError

if sys.platform != "win32":
    import grp
    import pwd

DESCRIPTOR_SCHEMA = "os-optics-kit.viewer-endpoint"
DESCRIPTOR_VERSION = 1
#: The descriptor's path relative to the workspace when ``--endpoint-file`` is not given.
DEFAULT_ENDPOINT_FILE = Path(".os-optics") / "run" / "viewer.json"
#: Seconds a start waits for another start of the same descriptor (it may be loading its first snapshot).
LOCK_WAIT_S = 120.0
#: Seconds a clean stop waits for the lock before leaving the descriptor to the next start's health check.
RETRACT_WAIT_S = 5.0
PROBE_TIMEOUT_S = 3.0
SECRET_BYTES = 32
_CANONICAL_URL = re.compile(r"http://127\.0\.0\.1:([0-9]{1,5})/")
_GITIGNORE = b"# os-optics-kit view --embed: runtime state, never committed\n*\n"


def new_identity() -> tuple[str, bytes]:
    """A fresh public instance id and a secret of SECRET_BYTES cryptographically random bytes."""
    return secrets.token_hex(16), secrets.token_bytes(SECRET_BYTES)


def default_endpoint_file(workspace: Path) -> Path:
    return Path(workspace) / DEFAULT_ENDPOINT_FILE


def _child_text(data: bytes | None) -> str:
    """A system program's output as text: it writes in the console's code page (GBK on a Chinese Windows), which a
    process in Python's UTF-8 mode cannot read as UTF-8, so the bytes are decoded with the locale's code page and
    whatever does not fit is replaced."""
    import locale

    return (data or b"").decode(locale.getencoding(), errors="replace").strip()


def _unprotected(path: Path, why: str) -> SnapshotError:
    return SnapshotError("EMBED_ENDPOINT_UNPROTECTED", f"cannot keep the viewer endpoint private at "
                         f"{path.as_posix()}: {why}", path=path.as_posix())


# --------------------------------------------------------------------------------------------- Windows ACLs

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _PVOID = ctypes.c_void_p
    _P_PVOID = ctypes.POINTER(ctypes.c_void_p)
    _kernel32.GetCurrentProcess.argtypes = []
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [_PVOID]
    _kernel32.LocalFree.restype = _PVOID
    _kernel32.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    _kernel32.GetSystemDirectoryW.restype = wintypes.UINT
    _kernel32.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    _kernel32.GetVolumePathNameW.restype = wintypes.BOOL
    _kernel32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                                                ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                                ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]
    _kernel32.GetVolumeInformationW.restype = wintypes.BOOL
    _FILE_PERSISTENT_ACLS = 0x00000008
    _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, _PVOID, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD)]
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.ConvertSidToStringSidW.argtypes = [_PVOID, _P_PVOID]
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    _advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, _P_PVOID, _P_PVOID,
                                                _P_PVOID, _P_PVOID, _P_PVOID]
    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.GetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, _P_PVOID, _P_PVOID,
                                          _P_PVOID, _P_PVOID, _P_PVOID]
    _advapi32.GetSecurityInfo.restype = wintypes.DWORD
    _advapi32.GetSecurityDescriptorControl.argtypes = [_PVOID, ctypes.POINTER(wintypes.WORD),
                                                       ctypes.POINTER(wintypes.DWORD)]
    _advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
    _advapi32.GetAclInformation.argtypes = [_PVOID, _PVOID, wintypes.DWORD, ctypes.c_int]
    _advapi32.GetAclInformation.restype = wintypes.BOOL
    _advapi32.GetAce.argtypes = [_PVOID, wintypes.DWORD, _P_PVOID]
    _advapi32.GetAce.restype = wintypes.BOOL

    _TOKEN_QUERY = 0x0008
    _TOKEN_USER = 1
    _SE_FILE_OBJECT = 1
    _OWNER_SECURITY_INFORMATION = 0x00000001
    _DACL_SECURITY_INFORMATION = 0x00000004
    _SE_DACL_PROTECTED = 0x1000
    _ACL_SIZE_INFORMATION_CLASS = 2
    _ACCESS_ALLOWED_ACE_TYPE = 0
    _ACCESS_DENIED_ACE_TYPE = 1
    _INHERIT_ONLY_ACE = 0x08
    #: Owners and grantees besides this user that a private ACL may name: LocalSystem and the Administrators group,
    #: which can read any file anyway (like root on POSIX); CREATOR OWNER only as an inherit-only entry.
    _SYSTEM_SIDS = frozenset({"S-1-5-18", "S-1-5-32-544"})
    _CREATOR_OWNER = "S-1-3-0"

    class _AceHeader(ctypes.Structure):
        _fields_ = [("AceType", ctypes.c_ubyte), ("AceFlags", ctypes.c_ubyte), ("AceSize", wintypes.WORD)]

    class _AclSizeInformation(ctypes.Structure):
        _fields_ = [("AceCount", wintypes.DWORD), ("AclBytesInUse", wintypes.DWORD),
                    ("AclBytesFree", wintypes.DWORD)]

    def _last_error() -> OSError:
        return ctypes.WinError(ctypes.get_last_error())

    def _sid_string(psid: int | None) -> str:
        text = ctypes.c_void_p()
        if not psid or not _advapi32.ConvertSidToStringSidW(psid, ctypes.byref(text)):
            raise _last_error()
        try:
            if not text.value:
                raise OSError("Windows returned an empty SID pointer")
            return ctypes.wstring_at(text.value)
        finally:
            _kernel32.LocalFree(text)

    def _windows_sid() -> str:
        """This process's user SID, from its access token (no external program is run)."""
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
            raise _last_error()
        try:
            size = wintypes.DWORD()
            _advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(max(size.value, 1))
            if not _advapi32.GetTokenInformation(token, _TOKEN_USER, buffer, size, ctypes.byref(size)):
                raise _last_error()
            # TOKEN_USER starts with SID_AND_ATTRIBUTES, whose first member is the SID pointer
            return _sid_string(ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0])
        finally:
            _kernel32.CloseHandle(token)

    def _system_program(name: str) -> str:
        """The full path of a program in the Windows system directory (never searched for on PATH or in the
        current directory)."""
        buffer = ctypes.create_unicode_buffer(520)
        length = _kernel32.GetSystemDirectoryW(buffer, len(buffer))
        if not 0 < length < len(buffer):
            raise OSError("cannot locate the Windows system directory")
        return os.path.join(buffer.value, name)

    def _acl_problem(query: Callable[..., int], *, protected: bool) -> str | None:
        """Why the security descriptor ``query`` reads is not private to this user, or None. ``protected``: the
        DACL must also not inherit entries (the descriptor's directory)."""
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        status = query(_OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION, ctypes.byref(owner), None,
                       ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if status:
            raise ctypes.WinError(status)
        try:
            user = _windows_sid()
            owner_sid = _sid_string(owner.value)
            if owner_sid != user and owner_sid not in _SYSTEM_SIDS:
                return f"it is owned by {owner_sid}"
            if not dacl.value:
                return "it has no DACL (full access for everyone)"
            control, revision = wintypes.WORD(), wintypes.DWORD()
            if not _advapi32.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
                raise _last_error()
            if protected and not control.value & _SE_DACL_PROTECTED:
                return "its ACL inherits entries from its parent"
            info = _AclSizeInformation()
            if not _advapi32.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info),
                                               _ACL_SIZE_INFORMATION_CLASS):
                raise _last_error()
            for index in range(info.AceCount):
                ace = ctypes.c_void_p()
                if not _advapi32.GetAce(dacl, index, ctypes.byref(ace)) or not ace.value:
                    raise _last_error()
                header = _AceHeader.from_address(ace.value)
                if header.AceType == _ACCESS_DENIED_ACE_TYPE:
                    continue
                if header.AceType != _ACCESS_ALLOWED_ACE_TYPE:
                    return f"its ACL holds an entry of type {header.AceType}"
                # ACCESS_ALLOWED_ACE: the header, the access mask (4 bytes), then the SID
                trustee = _sid_string(ace.value + ctypes.sizeof(_AceHeader) + 4)
                if trustee == user or trustee in _SYSTEM_SIDS:
                    continue
                if trustee == _CREATOR_OWNER and header.AceFlags & _INHERIT_ONLY_ACE:
                    continue
                return f"its ACL grants access to {trustee}"
            return None
        finally:
            _kernel32.LocalFree(descriptor)

    def _path_acl_problem(path: Path, *, protected: bool) -> str | None:
        return _acl_problem(lambda *a: _advapi32.GetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, *a),
                            protected=protected)

    def _fd_acl_problem(fd: int) -> str | None:
        handle = msvcrt.get_osfhandle(fd)
        return _acl_problem(lambda *a: _advapi32.GetSecurityInfo(handle, _SE_FILE_OBJECT, *a), protected=False)

    def _volume_without_acls(folder: Path) -> str | None:
        """The file system of ``folder``'s volume when it keeps no access control (FAT32, exFAT, many network
        shares: ``FILE_PERSISTENT_ACLS`` unset), else None (also when Windows does not say)."""
        root = ctypes.create_unicode_buffer(32768)
        if not _kernel32.GetVolumePathNameW(str(folder), root, len(root)):
            return None
        flags, name = wintypes.DWORD(), ctypes.create_unicode_buffer(261)
        if not _kernel32.GetVolumeInformationW(root.value, None, 0, None, None, ctypes.byref(flags), name, len(name)):
            return None
        return None if flags.value & _FILE_PERSISTENT_ACLS else (name.value or "unknown")

    def _protect_windows(folder: Path) -> None:
        """A protected ACL on ``folder``: no inherited entries, full control for this user only, inherited by its
        files; ``icacls`` from the system directory by its full path."""
        sid = _windows_sid()
        icacls = _system_program("icacls.exe")
        for argv in ([icacls, str(folder), "/reset"],
                     [icacls, str(folder), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"]):
            # bytes, not text: icacls answers in the console's code page (the reader threads of a text capture
            # raised UnicodeDecodeError into the Viewer's log in Python's UTF-8 mode)
            done = subprocess.run(argv, capture_output=True, timeout=60, check=False)
            if done.returncode != 0:
                said = _child_text(done.stderr) or _child_text(done.stdout)
                raise OSError(f"icacls failed ({done.returncode})" + (f": {said[-300:]}" if said else ""))


# --------------------------------------------------------------------------------------------- directory protection

if sys.platform != "win32":
    def _is_private_group(st: os.stat_result) -> bool:
        """Whether the group of ``st`` is the private group of its owner (Debian's user private groups, the rule of its
        OpenSSH StrictModes): the group is the owner's primary group, bears the owner's name, names no supplementary
        member but the owner, and is no other user's primary group. Unknown owners or groups are not private.

        The primary-group test matters with directory services (SSSD, LDAP) that do not enumerate: ``getpwall`` and
        ``gr_mem`` may then miss other users of the group, so a group that is not even the owner's primary group is never
        taken as private on their word. A shared group that is also the owner's primary group cannot be detected there."""
        try:
            owner = pwd.getpwuid(st.st_uid)
            group = grp.getgrgid(st.st_gid)
        except KeyError:
            return False
        if owner.pw_gid != st.st_gid or group.gr_gid != st.st_gid:
            return False
        if group.gr_name != owner.pw_name or any(name != owner.pw_name for name in group.gr_mem):
            return False
        return all(entry.pw_uid == owner.pw_uid for entry in pwd.getpwall() if entry.pw_gid == group.gr_gid)


    def _check_ancestors(folder: Path) -> None:
        """No ancestor of the descriptor's directory, up to the file-system root, lets another user replace what it
        holds (POSIX; like ssh's StrictModes): each is owned by this user or root; it is not writable by others unless
        sticky (``/tmp``), and not writable by its group unless sticky or the group is its owner's private group (the
        default ``umask 002`` with user private groups on Debian and Ubuntu). Both the path as given and its resolved
        form are checked."""
        lexical = Path(os.path.abspath(folder))
        resolved = Path(os.path.realpath(folder))
        seen: set[str] = set()
        for ancestor in (*lexical.parents, *resolved.parents):
            key = os.fspath(ancestor)
            if key in seen:
                continue
            seen.add(key)
            st = os.stat(ancestor)
            if st.st_uid not in (os.geteuid(), 0):
                raise _unprotected(folder, f"its ancestor {ancestor.as_posix()} belongs to another user")
            if st.st_mode & stat.S_ISVTX:
                continue
            if st.st_mode & 0o002:
                raise _unprotected(folder, f"its ancestor {ancestor.as_posix()} is writable by other users")
            if st.st_mode & 0o020 and not _is_private_group(st):
                raise _unprotected(folder, f"its ancestor {ancestor.as_posix()} is writable by its group, which is "
                                           "not its owner's private group")


def _make_parents(folder: Path) -> None:
    """Create the missing directories up to ``folder``, never writable by other users whatever the umask."""
    missing = []
    while not folder.exists() and not folder.is_symlink() and folder.parent != folder:
        missing.append(folder)
        folder = folder.parent
    for path in reversed(missing):
        try:
            path.mkdir(mode=0o755)
        except FileExistsError:
            continue
        if sys.platform != "win32":
            os.chmod(path, stat.S_IMODE(os.stat(path).st_mode) & ~0o022)


def protect_dir(folder: Path, *, managed: bool) -> None:
    """Create or check the descriptor's directory (module docstring). ``managed``: the default ``.os-optics/run``,
    which this module may create, tighten and give a ``.gitignore``; another directory is only created when missing
    (then also managed) and otherwise must already be private."""
    folder = Path(folder)
    created = False
    try:
        if not folder.exists() and not folder.is_symlink():
            _make_parents(folder.parent)
            try:
                folder.mkdir(mode=0o700)
                created = True
            except FileExistsError:
                pass
        managed = managed or created
        if sys.platform == "win32":
            if folder.is_symlink() or not folder.is_dir():
                raise _unprotected(folder, "not a directory (or a link)")
            file_system = _volume_without_acls(folder)
            if file_system is not None:  # kit#197 item 4: no ACL can be set or read back there
                raise _unprotected(folder, f"its drive ({file_system}) keeps no access control; give --endpoint-file "
                                   "a file in a new folder on an NTFS drive, for example under %LOCALAPPDATA%")
            if managed:
                _protect_windows(folder)
            problem = _path_acl_problem(folder, protected=True)  # read back: fail closed
            if problem:
                raise _unprotected(folder, problem + ("" if managed else "; give it a protected ACL with full "
                                                      "control for your account only"))
        else:
            st = os.lstat(folder)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise _unprotected(folder, "not a directory (or a symbolic link)")
            if st.st_uid != os.geteuid():
                raise _unprotected(folder, "the directory belongs to another user")
            if st.st_mode & 0o077:
                if not managed:
                    raise _unprotected(folder, f"the directory has mode {stat.S_IMODE(st.st_mode):o}; make it 0700")
                os.chmod(folder, 0o700)
                if stat.S_IMODE(os.lstat(folder).st_mode) & 0o077:
                    raise _unprotected(folder, "the directory could not be made 0700")
            _check_ancestors(folder)
        if managed and not (folder / ".gitignore").exists():
            write_private(folder / ".gitignore", _GITIGNORE)
    except SnapshotError:
        raise
    except OSError as exc:
        raise _unprotected(folder, exc.strerror or str(exc)) from None


@contextlib.contextmanager
def _private_dir(folder: Path) -> Iterator[int | None]:
    """POSIX: an open descriptor of ``folder``, checked to be this user's private directory (not a link), so the
    files below are created, renamed, locked and removed relative to the directory that was checked (``dir_fd``),
    never through a path that could be swapped meanwhile. Windows: None (the ACL of each file is checked)."""
    if sys.platform == "win32":
        yield None
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(folder, flags)
    except OSError as exc:
        raise _unprotected(folder, exc.strerror or str(exc)) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise _unprotected(folder, "the directory is no longer this user's private directory")
        yield fd
    finally:
        os.close(fd)


def _at(folder: Path, dir_fd: int | None, name: str) -> str:
    """``name`` relative to ``dir_fd`` when there is one, else its path in ``folder``."""
    return name if dir_fd is not None else os.path.join(folder, name)


# --------------------------------------------------------------------------------------------- private files

def _check_private_fd(fd: int, path: Path) -> None:
    if sys.platform == "win32":
        problem = _fd_acl_problem(fd)
        if problem:
            raise _unprotected(path, problem)
        return
    os.fchmod(fd, 0o600)
    st = os.fstat(fd)
    if st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) & 0o077:
        raise _unprotected(path, "the file could not be made 0600")


def write_private(path: Path, data: bytes) -> None:
    """Replace ``path`` atomically with ``data``, through an owner-only temporary file in the same (checked, private)
    directory."""
    path = Path(path)
    folder = path.parent
    tmp_name = f".{path.name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with _private_dir(folder) as dir_fd:
        tmp = _at(folder, dir_fd, tmp_name)
        fd = os.open(tmp, flags, 0o600, dir_fd=dir_fd)
        try:
            try:
                _check_private_fd(fd, folder / tmp_name)
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
                os.fsync(fd)
            finally:
                os.close(fd)
            target = _at(folder, dir_fd, path.name)
            sharing_retry(lambda: os.replace(tmp, target, src_dir_fd=dir_fd, dst_dir_fd=dir_fd))
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=dir_fd)
            raise
        if dir_fd is not None:
            with contextlib.suppress(OSError):
                os.fsync(dir_fd)


def read_descriptor(path: Path) -> dict | None:
    """The descriptor at ``path`` if it is a private regular file in a private directory holding a v1 descriptor,
    else None."""
    path = Path(path)
    try:
        with _private_dir(path.parent) as dir_fd:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            target = _at(path.parent, dir_fd, path.name)
            if sys.platform == "win32":
                # A concurrent atomic replacement can briefly hold a sharing lock. Keep the
                # same protected-directory and file checks on the descriptor we actually open.
                fd = sharing_retry(lambda: os.open(target, flags, dir_fd=dir_fd), budget_s=0.2)
            else:
                fd = os.open(target, flags, dir_fd=dir_fd)
    except (OSError, SnapshotError):
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
            return None
        if sys.platform == "win32":
            if _fd_acl_problem(fd):
                return None
        elif st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) & 0o077:
            return None
        with os.fdopen(os.dup(fd), "rb") as handle:
            raw = handle.read(65537)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != DESCRIPTOR_SCHEMA or \
            doc.get("schema_version") != DESCRIPTOR_VERSION:
        return None
    return doc


def _unlink_descriptor(path: Path) -> None:
    path = Path(path)
    with _private_dir(path.parent) as dir_fd:
        target = _at(path.parent, dir_fd, path.name)
        sharing_retry(lambda: os.unlink(target, dir_fd=dir_fd))


# --------------------------------------------------------------------------------------------- lock

@contextlib.contextmanager
def locked(path: Path, wait_s: float = LOCK_WAIT_S) -> Iterator[None]:
    """Hold the byte lock beside the descriptor (``<name>.lock``); ``EMBED_ENDPOINT_BUSY`` after ``wait_s``."""
    lock_path = Path(path).with_name(Path(path).name + ".lock")
    try:
        with _private_dir(lock_path.parent) as dir_fd:
            fd = os.open(_at(lock_path.parent, dir_fd, lock_path.name),
                         os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=dir_fd)
    except OSError as exc:
        raise _unprotected(lock_path, exc.strerror or str(exc)) from None
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                try_lock(fd)
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    raise SnapshotError("EMBED_ENDPOINT_BUSY", f"another viewer start holds {lock_path.as_posix()} "
                                        f"for more than {wait_s:g} s", path=lock_path.as_posix()) from None
                time.sleep(0.05)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EACCES):
                    if time.monotonic() >= deadline:
                        raise SnapshotError("EMBED_ENDPOINT_BUSY", f"another viewer start holds "
                                            f"{lock_path.as_posix()}", path=lock_path.as_posix()) from None
                    time.sleep(0.05)
                    continue
                raise _unprotected(lock_path, "the file system cannot lock files") from None
        try:
            yield
        finally:
            unlock(fd)
    finally:
        os.close(fd)


# --------------------------------------------------------------------------------------------- descriptor

def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_descriptor(*, port: int, config: EmbedConfig, tree_root: str | None, channel: str | None,
                     started_at: str, input_spec: dict | None = None) -> dict:
    from ..live.access import viewer_session

    origin = viewer_origin(port)
    return {
        "schema": DESCRIPTOR_SCHEMA, "schema_version": DESCRIPTOR_VERSION,
        "url": origin + "/", "origin": origin, "host": EMBED_HOST, "port": port,
        "pid": os.getpid(), "instance_id": config.instance_id, "kit_version": KIT_VERSION,
        "workspace": config.workspace, "tree_root": tree_root, "channel": channel, "input": input_spec,
        "session": viewer_session(),
        "embed": {"enabled": True, "parent_origins": list(config.parent_origins)},
        "started_at": started_at,
        "secret": embed_auth.b64u_encode(config.secret),
    }


def public_record(descriptor: dict) -> dict:
    """What a descriptor may show on stdout or in a log: everything but the secret."""
    return {key: value for key, value in descriptor.items() if key != "secret"}


def canonical_port(descriptor: dict) -> int | None:
    """The port of a canonical ``http://127.0.0.1:<port>/`` descriptor whose fields agree, else None."""
    url = descriptor.get("url")
    match = _CANONICAL_URL.fullmatch(url) if isinstance(url, str) else None
    if not match:
        return None
    port = int(match.group(1))
    if not 1 <= port <= 65535 or descriptor.get("port") != port or descriptor.get("host") != EMBED_HOST or \
            descriptor.get("origin") != viewer_origin(port):
        return None
    return port


def _process_gone(pid: Any) -> bool:
    """Whether the process ``pid`` has certainly ended (Windows, where asking a closed loopback port takes about 2 s;
    elsewhere the port refuses at once and is asked)."""
    if sys.platform != "win32":
        return False
    from ..study.store import process_state

    return not process_state(pid)[0]


def probe(descriptor: dict, *, timeout: float = PROBE_TIMEOUT_S, refused: set[str] | None = None) -> bool:
    """Is the Viewer of ``descriptor`` alive and the authenticated instance it names? An authenticated health check at
    the literal published address (redirects are never followed); the secret never leaves this process.

    ``refused`` keeps, for the checks of one start, the instances whose port refused the connection: nobody listens
    there, and an instance never listens again, so it is not asked twice."""
    port = canonical_port(descriptor)
    if port is None:
        return False
    instance = str(descriptor.get("instance_id"))
    if (refused is not None and instance in refused) or _process_gone(descriptor.get("pid")):
        return False
    nonce = embed_auth.b64u_encode(secrets.token_bytes(32))
    conn = http.client.HTTPConnection(EMBED_HOST, port, timeout=timeout)
    try:
        conn.request("GET", f"/api/embed/health?nonce={nonce}", headers={"Host": f"{EMBED_HOST}:{port}"})
        resp = conn.getresponse()
        body = resp.read(65536)
        if resp.status != 200:
            return False
        answer = json.loads(body.decode("utf-8"))
    except ConnectionRefusedError:
        if refused is not None:
            refused.add(instance)
        return False
    except (OSError, http.client.HTTPException, UnicodeDecodeError, ValueError):
        return False
    finally:
        conn.close()
    return isinstance(answer, dict) and embed_auth.verify_health(descriptor, nonce, answer)


def input_record(spec: Any, *, live: bool, evaluate: bool = False) -> dict:
    """The resolved input of a Viewer (a ``viewer.snapshot.TargetSpec``) as the descriptor records it (no secret):
    what ``--ensure`` compares before it reuses a running Viewer."""
    def text(value: Any) -> str | None:
        return None if value is None else os.fspath(value)

    return {"kind": spec.kind, "path": text(spec.input_path), "project": text(spec.project_path),
            "run": text(spec.run_dir), "configuration": spec.configuration_id, "live": bool(live),
            "evaluate": bool(evaluate)}


def reusable(descriptor: dict | None, *, workspace: str, parent_origins: tuple[str, ...],
             channel: str | None, input_spec: dict | None = None, tree_root: str | None = None,
             refused: set[str] | None = None) -> bool:
    """May ``--ensure`` reuse the Viewer of ``descriptor``? The same workspace, Kit version, parent origins, channel,
    design tree (``tree_root``: a ``--tree`` start never reuses a tree-less Viewer, nor the reverse) and input (PATH,
    ``--project``, ``--run``, ``--configuration``, ``--live``, ``--evaluate``), a view with this session's rights in the
    workspace's team deliveries (``live.access.same_view``), and a verified health proof (``probe``, with
    ``refused``)."""
    from ..live.access import same_view

    if descriptor is None:
        return False
    embed = descriptor.get("embed")
    if descriptor.get("workspace") != workspace or descriptor.get("kit_version") != KIT_VERSION or \
            descriptor.get("channel") != channel or descriptor.get("tree_root") != tree_root or \
            not isinstance(embed, dict) or \
            embed.get("parent_origins") != list(parent_origins) or descriptor.get("input") != input_spec or \
            not same_view(descriptor.get("session", "unknown"), workspace, channel):
        return False
    return probe(descriptor, refused=refused)


def publish(path: Path, descriptor: dict) -> None:
    # ASCII JSON: a path that is not valid UTF-8 (surrogate escapes) is written as \udcXX and reads back the same
    write_private(Path(path), json.dumps(descriptor, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n")


def retract(path: Path, instance_id: str, *, wait_s: float = RETRACT_WAIT_S) -> bool:
    """Remove the descriptor if it still names ``instance_id`` (a later start's descriptor is kept)."""
    path = Path(path)
    try:
        with locked(path, wait_s):
            return _retract_held(path, instance_id)
    except (SnapshotError, OSError):
        return False


def _retract_held(path: Path, instance_id: str) -> bool:
    """``retract`` with the start lock already held."""
    current = read_descriptor(path)
    if current is None or current.get("instance_id") != instance_id:
        return False
    _unlink_descriptor(path)
    return True


def retract_dead(path: Path, *, refused: set[str] | None = None) -> bool:
    """With the start lock already held: remove the descriptor at ``path`` when the Viewer it names does not answer
    its authenticated health check (a crashed or failed start), so no stale descriptor outlives a failed start."""
    current = read_descriptor(path)
    if current is None or probe(current, refused=refused):
        return False
    try:
        _unlink_descriptor(path)
    except (SnapshotError, OSError):
        return False
    return True


def workspace_of(path: Path) -> Path:
    """The workspace of the Viewer input ``path``: the nearest of its folder (a run directory itself) and their
    ancestors holding a design tree (``.os-optics/VERSION``), else the folder holding the Project file or the run
    directory. Independent of the current directory.

    A process a host bound to a design (``design_scope``) takes the bound workspace for any input inside it: a bound
    design's tree lives under ``.os-optics/designs/<id>``, so a Project in a working folder (``<ws>/designs/<folder>/
    main``) has no ``.os-optics/VERSION`` above it, and the descriptor must never start a store inside that folder."""
    from .. import design_scope
    from ..tree.store import STORE_DIR
    from ..workflow_common import WorkflowError

    target = Path(path).resolve()
    try:
        binding = design_scope.current()
    except WorkflowError:
        binding = None
    if binding is not None and binding.workspace is not None:
        bound = binding.workspace.resolve()
        if target == bound or bound in target.parents:
            return bound
    start = target if target.is_dir() else target.parent
    for folder in (start, *start.parents):
        if (folder / STORE_DIR / "VERSION").is_file():
            return folder
    return target.parent


# --------------------------------------------------------------------------------------------- the CLI launch

class EmbeddedLaunch:
    """``view --embed``: the options, the lock, the ``--ensure`` reuse check, the publication and the retraction.

    Two steps: ``from_args`` checks the options before the input is resolved; ``resolve`` then fixes the workspace,
    and so the default descriptor location, from the resolved design-tree workspace (``--tree``) when there is one,
    else from PATH, so the descriptor always sits in, and names, the tree the Viewer serves."""

    host = EMBED_HOST

    def __init__(self, *, endpoint_file: Path | None, parent_origins: tuple[str, ...]) -> None:
        self.parent_origins = parent_origins
        self._endpoint_arg = endpoint_file  # --endpoint-file, absolute (not resolved), else None
        self.workspace: Path | None = None
        self.endpoint_file: Path | None = None
        self.managed = False
        self.tree_root: Path | None = None
        self.channel: str | None = None
        self.input_spec: dict | None = None
        self.config: EmbedConfig | None = None
        self.published = False
        self.replaced: dict | None = None
        self._refused: set[str] = set()  # instances whose port refused this start (``probe``)

    @classmethod
    def from_args(cls, args: Any) -> "EmbeddedLaunch | None":
        """The launch of parsed ``view`` arguments; None without ``--embed``. Engine-free checks only."""
        from .embed import parent_origins

        if not args.embed:
            for flag, value in (("--parent-origin", args.parent_origin), ("--endpoint-file", args.endpoint_file),
                                ("--ensure", args.ensure)):
                if value:
                    raise SnapshotError("USAGE", f"{flag} requires --embed")
            return None
        if args.host is not None and args.host.strip() != EMBED_HOST:
            raise SnapshotError("EMBED_HOST_INCOMPATIBLE", f"--embed binds only the IPv4 loopback address {EMBED_HOST} "
                                f"(never a hostname, wildcard or IPv6 address); refused --host {args.host!r}",
                                host=args.host)
        if args.once:
            raise SnapshotError("USAGE", "--embed serves a viewer and cannot be combined with --once")
        origins = parent_origins(args.parent_origin)
        # absolute, not resolved: a symbolic link on the way is checked, never followed silently
        endpoint = Path(os.path.abspath(args.endpoint_file)) if args.endpoint_file is not None else None
        return cls(endpoint_file=endpoint, parent_origins=origins)

    def resolve(self, path: Path, tree_workspace: Path | None) -> None:
        """Fix the workspace: the resolved design-tree workspace of ``--tree`` (``tree_workspace``, recorded as
        ``tree_root``) when given, else the workspace of PATH (``workspace_of``; ``tree_root`` null). The default
        descriptor is ``.os-optics/run/viewer.json`` in it."""
        if tree_workspace is not None:
            self.workspace = Path(tree_workspace).resolve()
            self.tree_root = self.workspace
        else:
            self.workspace = workspace_of(path).resolve()
            self.tree_root = None
        default = default_endpoint_file(self.workspace)
        self.endpoint_file = self._endpoint_arg if self._endpoint_arg is not None else default
        self.managed = self.endpoint_file == default

    def wildcard_warning(self) -> dict | None:
        """The warning a ``:*`` parent origin deserves (it admits every local page on that host, whatever its port,
        including another OS user's server), else None."""
        wild = [origin for origin in self.parent_origins if origin.endswith(":*")]
        if not wild:
            return None
        return {"code": "EMBED_PARENT_ORIGIN_WILDCARD", "parent_origins": wild,
                "message": f"--parent-origin {', '.join(wild)} admits every page served on that host at any port, "
                           "including another OS user's local server; prefer the workbench's exact origin"}

    @contextlib.contextmanager
    def locked(self, *, channel: Path | None, input_spec: dict | None = None) -> Iterator[None]:
        """Protect the descriptor's directory (fail closed), draw this start's identity and hold the start lock. A
        start that fails before it publishes retracts, still under the lock, a descriptor whose Viewer is dead; one
        that fails after it published (opening its live channel, a stop) retracts its own descriptor (kit#335)."""
        if self.workspace is None or self.endpoint_file is None:
            raise RuntimeError("EmbeddedLaunch.resolve() must run before locked()")
        self.channel = str(Path(channel).resolve()) if channel is not None else None
        self.input_spec = input_spec
        protect_dir(self.endpoint_file.parent, managed=self.managed)
        instance_id, secret = new_identity()
        self.config = EmbedConfig(instance_id=instance_id, workspace=str(self.workspace),
                                  parent_origins=self.parent_origins, secret=secret)
        with locked(self.endpoint_file):
            try:
                yield
            except BaseException:
                if self.published:
                    with contextlib.suppress(SnapshotError, OSError):
                        _retract_held(self.endpoint_file, instance_id)
                    self.published = False
                else:
                    retract_dead(self.endpoint_file, refused=self._refused)
                raise

    def reusable_record(self) -> dict | None:
        """The record of a running Viewer ``--ensure`` may reuse (``endpoint.reusable``), else None."""
        assert self.endpoint_file is not None
        current = read_descriptor(self.endpoint_file)
        if current is None or not reusable(current, workspace=str(self.workspace), parent_origins=self.parent_origins,
                                           channel=self.channel, input_spec=self.input_spec,
                                           tree_root=str(self.tree_root) if self.tree_root else None,
                                           refused=self._refused):
            return None
        record = {key: current[key] for key in ("url", "host", "port", "pid", "instance_id", "kit_version",
                                                "started_at") if key in current}
        return {"status": "READY", "reused": True, **record,
                "embed": {"instance_id": current["instance_id"], "parent_origins": list(self.parent_origins),
                          "endpoint_file": self.endpoint_file.as_posix(), "reused": True}}

    def publish(self, server: Any, payload: dict) -> dict:
        """Publish the descriptor of the ready ``server`` (closed if that fails); ``payload`` with its embed record.
        A live instance whose descriptor this start replaces (it was not reused: another input, tree, channel or
        parent origins, or no ``--ensure``) is named in ``embed.replaced`` as ``{pid, instance_id}``, else null; that
        instance keeps serving but is no longer published."""
        assert self.config is not None and self.endpoint_file is not None
        try:
            bound = server._httpd.socket.getsockname()[:2]
            if bound != (EMBED_HOST, server.port) or server.url != viewer_origin(server.port) + "/":
                raise SnapshotError("EMBED_BIND_FAILED", f"the viewer listens on {bound!r}, not the canonical "
                                    f"{viewer_origin(server.port)}/")
            descriptor = build_descriptor(port=server.port, config=self.config,
                                          tree_root=str(self.tree_root) if self.tree_root else None,
                                          channel=self.channel, started_at=utc_now(), input_spec=self.input_spec)
            previous = read_descriptor(self.endpoint_file)
            if previous is not None and previous.get("instance_id") != self.config.instance_id and \
                    probe(previous, refused=self._refused):
                self.replaced = {"pid": previous.get("pid"), "instance_id": previous.get("instance_id")}
            publish(self.endpoint_file, descriptor)
            self.published = True
        except BaseException:
            server.close()
            raise
        record = dict(payload)
        record["embed"] = {**dict(payload.get("embed") or {}), "endpoint_file": self.endpoint_file.as_posix(),
                           "reused": False, "replaced": self.replaced}
        record["pid"] = descriptor["pid"]
        return record

    def retract(self) -> None:
        if self.published and self.config is not None and self.endpoint_file is not None:
            retract(self.endpoint_file, self.config.instance_id)
            self.published = False
