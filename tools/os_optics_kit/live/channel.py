"""The live channel: a folder of append-only files beside the runs, written by ``live run``, read by ``view --live``.

This kit writes the design-case tree ``CHANNEL/designs/<case_id>/`` (``registry.py``: cases, versions, attempts).
Earlier kits wrote one stream per Project, one events file per attempt, which is still read:

    CHANNEL/streams/<stream_id>/stream.json          current attempt, replaced atomically when an attempt starts
    CHANNEL/streams/<stream_id>/events-<attempt>.jsonl
    CHANNEL/streams/<stream_id>/end-<attempt>.json   written atomically once, when that attempt ends

The writer never waits on a reader and never fails a run: a write error disables the channel for that attempt. The
reader tails the files from byte offsets and tolerates every intermediate state a concurrent writer can leave (a
half-written line, a truncated end record, a stream directory that appears or disappears). Pure standard library.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any, BinaryIO

from .. import _tempdir

STREAM_SCHEMA = "os-optics-kit.live.stream"
END_SCHEMA = "os-optics-kit.live.end"
SCHEMA_VERSION = 1
STREAM_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_EVENTS_NAME = re.compile(r"events-([1-9][0-9]{0,8})\.jsonl")
_END_NAME = re.compile(r"end-([1-9][0-9]{0,8})\.json")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def valid_stream_id(value: object) -> bool:
    return isinstance(value, str) and STREAM_ID_PATTERN.fullmatch(value) is not None


def _project_name(project_path: Path) -> str:
    """The name a Project is known by: its file stem, or its folder's name for the usual ``project.json``."""
    stem = project_path.stem
    if stem.lower() == "project" and project_path.parent.name:
        return project_path.parent.name
    return stem


def default_label(project_path: str | Path) -> str:
    return _project_name(Path(project_path).resolve())


def default_stream_id(project_path: str | Path) -> str:
    """Sanitized Project name + ``-`` + 6 hex of the resolved path, so two Projects of one name stay apart."""
    resolved = Path(project_path).resolve()
    name = re.sub(r"[^a-z0-9._-]+", "-", _project_name(resolved).lower()).strip("-._")[:57] or "project"
    return f"{name}-{hashlib.sha1(str(resolved).encode('utf-8')).hexdigest()[:6]}"


def design_stream_id(project_path: str | Path, design: str) -> str:
    """``default_stream_id`` of a run bound to ``design``: the sanitized Project name + ``-`` + 8 hex of the design and
    the resolved path, so two designs running one Project file keep apart cases (and never join an unbound run's)."""
    resolved = Path(project_path).resolve()
    name = re.sub(r"[^a-z0-9._-]+", "-", _project_name(resolved).lower()).strip("-._")[:55] or "project"
    return f"{name}-{hashlib.sha1(f'{design}/{resolved}'.encode('utf-8')).hexdigest()[:8]}"


def channels_root() -> Path:
    """The user's own folder of the channels of Projects outside a workspace: never a shared temporary folder another
    user could plant files in.

    Windows: %LOCALAPPDATA%\\os-optics-kit\\live; elsewhere $XDG_CACHE_HOME/os-optics-kit/live (~/.cache by default)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    else:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "os-optics-kit" / "live"


#: A channel folder that replaces the default of ``live run``, ``live case`` and ``view --live`` (an orchestrator sets
#: it once for all its workers; ``--channel`` still wins).
CHANNEL_ENV = "OS_OPTICS_KIT_LIVE_CHANNEL"
#: A workspace's own channel, inside its design-tree store: ``<workspace>/.os-optics/live``.
WORKSPACE_CHANNEL_DIR = "live"
#: The file that keeps a folder's cache channel (``folder_channel``) as that folder's channel once a workspace appears
#: around it: written by this kit when ``live run`` or ``view --live`` uses the channel outside any workspace.
FOLDER_MARK = "folder.json"
FOLDER_SCHEMA = "os-optics-kit.live.folder-channel"


def default_channel(project_path: str | Path, environ: Any = None) -> Path:
    """The channel a Project's runs use without ``--channel``: ``$OS_OPTICS_KIT_LIVE_CHANNEL`` when it is set, else in
    design mode the bound workspace's (``design_channel``), else the channel of the Project's workspace
    (``project_channel``)."""
    return env_channel() or design_channel(environ) or project_channel(project_path)


def design_channel(environ: Any = None) -> Path | None:
    """The channel of a process a host bound to a design (``design_scope.current``): its workspace's own
    (``<DSH_OSO_DESIGN_WORKSPACE>/.os-optics/live``, created by the first write), never a cache channel, whether or
    not the workspace has a workspace-wide tree; None when unbound. A malformed binding is refused
    (``DESIGN_ID_INVALID``, a ``WorkflowError``)."""
    from ..design_scope import bound_workspace, current

    binding = current(environ)
    if binding is None:
        return None
    return workspace_channel(bound_workspace(binding)).resolve()


def env_channel() -> Path | None:
    """``$OS_OPTICS_KIT_LIVE_CHANNEL`` as a resolved folder, or None when it is not set."""
    configured = (os.environ.get(CHANNEL_ENV) or "").strip()
    return Path(configured).expanduser().resolve() if configured else None


def store_workspace(path: str | Path) -> Path | None:
    """The workspace the file ``path`` lies in: the nearest of its folder and that folder's ancestors holding a
    workspace's records (``folder_workspace``), or None."""
    return folder_workspace(Path(path).resolve().parent)


def folder_workspace(folder: str | Path) -> Path | None:
    """The nearest of ``folder`` and its ancestors holding a workspace's records, or None: the rule of ``node``
    (``design_scope.is_workspace``): ``.os-optics/current.json``, ``.os-optics/VERSION`` (the workspace-wide tree of
    earlier kits) or ``.os-optics/designs/`` (requirements). So a workspace that only has requirements, and no
    workspace-wide tree, has its own channel like any other."""
    from ..design_scope import is_workspace

    start = Path(folder).resolve()
    return next((each for each in (start, *start.parents) if is_workspace(each)), None)


def workspace_channel(workspace: str | Path) -> Path:
    """The channel of a workspace: ``<workspace>/.os-optics/live``. Inside the workspace, so a run that may write
    only there (an agent's sandboxed shell) can publish, and the workspace's Viewer reads the same folder."""
    from ..tree.store import STORE_DIR

    return Path(workspace) / STORE_DIR / WORKSPACE_CHANNEL_DIR


def channel_workspace(channel: str | Path) -> Path | None:
    """The workspace whose own channel ``channel`` is (``workspace_channel``), or None for a channel elsewhere."""
    from ..tree.store import STORE_DIR

    channel = Path(channel).resolve()
    own = channel.name == WORKSPACE_CHANNEL_DIR and channel.parent.name == STORE_DIR
    return channel.parent.parent if own else None


def project_channel(project_path: str | Path) -> Path:
    """The channel of a Project (or a run directory, which stands where its Project would) without the environment.

    Outside a workspace, the one of its folder (``folder_channel``). In a workspace, the workspace's
    (``workspace_channel``), unless this kit already used the folder's channel while the folder lay outside any
    workspace (``FOLDER_MARK``): the first ``node commit`` creates the workspace around a folder whose Viewer and case
    lineage follow that channel, so it stays the folder's channel and nothing is split between two channels."""
    workspace = store_workspace(project_path)
    folder = folder_channel(project_path)
    if workspace is None or (folder / FOLDER_MARK).is_file():
        return folder
    return workspace_channel(workspace)


def folder_channel(project_path: str | Path) -> Path:
    """The channel shared by every Project of one folder, in the user's cache (``channels_root``): the default for a
    Project outside a workspace, and the one earlier kits used for every Project."""
    parent = str(Path(project_path).resolve().parent)
    if os.name == "nt":
        parent = parent.lower()  # one folder has one channel whatever the case of the path it was named by
    digest = hashlib.sha256(parent.encode("utf-8")).hexdigest()[:16]
    return channels_root() / digest


def keep_folder_channel(channel: str | Path, project_path: str | Path) -> None:
    """Mark ``channel`` as the channel of the Project's folder when it is that folder's cache channel
    (``folder_channel``: the default outside a workspace), creating it if needed, so a workspace created around the
    folder later does not move the folder's runs away from it (``project_channel``). Nothing for any other channel.
    Raises OSError when the channel cannot be written."""
    folder = folder_channel(project_path)
    if Path(channel) != folder or (folder / FOLDER_MARK).is_file():
        return
    make_channel(folder)
    atomic_write_json(folder / FOLDER_MARK, {"schema": FOLDER_SCHEMA, "schema_version": SCHEMA_VERSION,
                                            "folder": Path(project_path).resolve().parent.as_posix()})


def earlier_channel(project_path: str | Path) -> Path | None:
    """The cache channel earlier kits used for a Project now given its workspace's channel (``folder_channel``, not
    kept by this kit), when that folder exists: what they published there stays there, read with ``--channel``. None
    otherwise."""
    if store_workspace(project_path) is None:
        return None
    earlier = folder_channel(project_path)
    return earlier if earlier.is_dir() and not (earlier / FOLDER_MARK).is_file() else None


def make_channel(channel: str | Path) -> None:
    """Create a channel folder that does not exist yet. On POSIX it is created owner-only (0700), so what it holds is
    never more readable than its owner's own files; on Windows it inherits the folder it lies in (its workspace's
    access, which an agent sandbox's write grant is part of: an explicit owner-only ACL would drop that grant)."""
    channel = Path(channel)
    if channel.is_dir():
        return
    channel.parent.mkdir(parents=True, exist_ok=True)
    try:
        _tempdir.private_mkdir(channel)
    except FileExistsError:
        pass


def run_dirs_lock_roots(run_dir: str | Path) -> list[Path]:
    """The folders of the run-directory locks of ``live run`` for ``run_dir`` (one lock per folder whatever the
    channel), each taken where it can be written: ``run-dirs`` beside the user's channels folder, and ``run-dirs`` in
    the channel folder of the workspace ``run_dir`` lies in (writable wherever the run is). Two runs of one folder
    always share one of them, also when a workspace was created around the folder between them."""
    roots = [channels_root().parent / "run-dirs"]
    workspace = folder_workspace(run_dir)
    if workspace is not None:
        roots.append(workspace_channel(workspace) / "run-dirs")
    return roots


def file_identity(path: str | Path) -> dict[str, Any] | None:
    """``{"sha256", "size", "mtime_ns"}`` of a file, or None when it cannot be read.

    A run's manifest is deterministic (an identical rerun writes identical bytes), so its identity includes the
    modification time: the Engine moves a new manifest into place, which gives it a new time."""
    try:
        path = Path(path)
        before = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        after = path.stat()
    except OSError:
        return None
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        return None  # replaced while being read
    return {"sha256": digest, "size": after.st_size, "mtime_ns": after.st_mtime_ns}


def _replace(src: Path, dst: Path) -> None:
    # On Windows a reader holding dst open makes os.replace fail for a moment; a short retry outlasts the read.
    for attempt in range(6):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.02 * (attempt + 1))


def atomic_write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=1) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        _replace(Path(tmp), path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _attempts_in(stream_dir: Path) -> set[int]:
    found: set[int] = set()
    try:
        names = os.listdir(stream_dir)
    except OSError:
        return found
    for name in names:
        match = _EVENTS_NAME.fullmatch(name) or _END_NAME.fullmatch(name)
        if match:
            found.add(int(match.group(1)))
    return found


class ChannelWriter:
    """Writes one attempt of one stream in the layout of earlier kits (``streams/``). ``live run`` no longer uses it
    (``registry.AttemptWriter`` writes ``designs/``); it stays to produce the channels earlier kits left, which the
    viewer still reads. Every method swallows OS errors: the run never depends on the channel."""

    def __init__(self, channel: str | Path, stream_id: str) -> None:
        if not valid_stream_id(stream_id):
            raise ValueError(f"invalid stream id {stream_id!r}")
        self.channel = Path(channel)
        self.stream_id = stream_id
        self.stream_dir = self.channel / "streams" / stream_id
        self.attempt: int | None = None
        self.events = 0
        self.error: str | None = None
        self._handle: BinaryIO | None = None

    @property
    def active(self) -> bool:
        return self._handle is not None

    def _fail(self, exc: OSError) -> None:
        self.error = f"{type(exc).__name__}: {exc}"
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None

    def begin(self, fields: dict[str, Any]) -> int | None:
        """Claim the next attempt (exclusive create of its events file), then publish ``stream.json``.

        ``fields`` are the stream document's other members. Returns the attempt, or None when the channel cannot be
        written."""
        try:
            _tempdir.private_mkdir(self.stream_dir, parents=True, exist_ok=True)  # owner-only on POSIX
            attempt = max(_attempts_in(self.stream_dir), default=0) + 1
            while True:
                try:
                    # Exclusive create: two writers of one stream can never share an attempt number.
                    self._handle = open(self.stream_dir / f"events-{attempt}.jsonl", "xb")  # noqa: SIM115
                    break
                except FileExistsError:
                    attempt += 1
            self.attempt = attempt
            doc = {"schema": STREAM_SCHEMA, "schema_version": SCHEMA_VERSION, "stream_id": self.stream_id,
                   "attempt": attempt, **fields}
            atomic_write_json(self.stream_dir / "stream.json", doc)
            return attempt
        except (OSError, ValueError, TypeError) as exc:  # also a Project value strict JSON cannot hold (NaN)
            self._fail(exc if isinstance(exc, OSError) else OSError(str(exc)))
            return None

    def event(self, record: dict[str, Any]) -> None:
        """Append one Engine record as one line, in a single write, flushed (a reader never sees two half lines)."""
        if self._handle is None:
            return
        self.events += 1
        line = json.dumps({"seq": self.events, "t": time.time(), "rec": record}, ensure_ascii=False,
                          separators=(",", ":")) + "\n"
        try:
            self._handle.write(line.encode("utf-8"))
            self._handle.flush()
        except (OSError, ValueError) as exc:
            self._fail(exc if isinstance(exc, OSError) else OSError(str(exc)))

    def end(self, *, exit_code: int, run_dir: str, execution_outcome: str | None,
            run_manifest: dict[str, Any] | None = None) -> None:
        """Record the attempt's end. ``run_manifest`` is the identity of the run's manifest when this attempt wrote
        one (None when it left the run directory as it was): only that manifest is this attempt's result."""
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None
        if self.attempt is None:
            return
        doc = {"schema": END_SCHEMA, "schema_version": SCHEMA_VERSION, "stream_id": self.stream_id,
               "attempt": self.attempt, "exit_code": exit_code, "finished_at": utc_now(), "run_dir": run_dir,
               "execution_outcome": execution_outcome, "run_manifest": run_manifest, "events": self.events}
        try:
            atomic_write_json(self.stream_dir / f"end-{self.attempt}.json", doc)
        except OSError as exc:
            self._fail(exc)


def _no_constants(name: str) -> Any:
    # NaN and Infinity are not JSON; a record holding them could not be passed on to a browser.
    raise ValueError(f"non-JSON constant {name}")


def _loads(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"), parse_constant=_no_constants)


def _read_json_file(path: Path) -> Any:
    """The parsed file, or None while it is missing, half-written or not JSON."""
    try:
        return _loads(path.read_bytes())
    except (OSError, ValueError):
        return None


class StreamTail:
    """Reader state of one stream: the attempt being followed and how far its events file was read."""

    def __init__(self, stream_id: str, doc: dict[str, Any], order: int) -> None:
        self.stream_id = stream_id
        self.order = order
        self.doc = doc
        self.attempt = int(doc["attempt"])
        self.offset = 0
        self.last_seq = 0
        self.events = 0
        self.gaps = 0
        self.malformed = 0
        self.end: dict[str, Any] | None = None
        self.stream_stat: tuple[int, int, int] | None = None

    def counters(self) -> dict[str, int]:
        return {"events": self.events, "gaps": self.gaps, "malformed": self.malformed, "last_seq": self.last_seq}


def _attempt_key(doc: dict[str, Any]) -> tuple[Any, ...]:
    return doc.get("attempt"), doc.get("started_at"), doc.get("pid")


def _valid_stream_doc(doc: Any, stream_id: str) -> bool:
    return (isinstance(doc, dict) and doc.get("schema") == STREAM_SCHEMA and doc.get("stream_id") == stream_id
            and isinstance(doc.get("attempt"), int) and not isinstance(doc.get("attempt"), bool)
            and doc["attempt"] >= 1)


class ChannelReader:
    """Tails a channel. ``poll()`` returns, in order, what changed since the last call:

    ``{"kind": "stream", "stream_id", "attempt", "stream": doc}`` a stream or a new attempt of it appeared;
    ``{"kind": "progress", "stream_id", "attempt", "seq", "t", "rec"}`` one accepted record, in seq order;
    ``{"kind": "gap", "stream_id", "attempt", "missing_from", "missing_to"}`` before the record after a seq jump;
    ``{"kind": "end", "stream_id", "attempt", "end": doc}`` after the attempt's last record.

    A trailing line without a newline waits for the next poll; a complete line that is not JSON or lacks seq/rec is
    counted as malformed and skipped; a seq not above the last one is a duplicate and ignored. A stream.json or end
    record that does not parse is ignored until it does. Not thread-safe: one thread polls.
    """

    def __init__(self, channel: str | Path) -> None:
        self.channel = Path(channel)
        self.streams: dict[str, StreamTail] = {}
        self._order = 0

    def poll(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        root = self.channel / "streams"
        try:
            names = sorted(os.listdir(root))
        except OSError:
            names = []
        fresh: list[tuple[str, str, dict[str, Any]]] = []
        for name in names:
            if not valid_stream_id(name):
                continue
            tail = self.streams.get(name)
            if tail is None:
                doc = _read_json_file(root / name / "stream.json")
                if _valid_stream_doc(doc, name):
                    fresh.append((str(doc.get("started_at") or ""), name, doc))
                continue
            self._poll_stream(tail, root / name, out)
        # Streams found in one poll (a viewer started after the runs) are listed in the order they started.
        for _started, name, doc in sorted(fresh):
            self._order += 1
            tail = StreamTail(name, doc, self._order)
            self.streams[name] = tail
            out.append(self._stream_event(tail))
            self._poll_stream(tail, root / name, out)
        return out

    @staticmethod
    def _stream_event(tail: StreamTail) -> dict[str, Any]:
        return {"kind": "stream", "stream_id": tail.stream_id, "attempt": tail.attempt, "stream": tail.doc,
                "counters": tail.counters()}

    def _poll_stream(self, tail: StreamTail, stream_dir: Path, out: list[dict[str, Any]]) -> None:
        stream_path = stream_dir / "stream.json"
        try:
            st = stream_path.stat()
            # the file's identity too: an attempt that replaces stream.json within the same tick of the file clock
            # (Windows: often 15.6 ms) at the same size has the same time, but always a new file (kit#220)
            stat_key: tuple[int, int, int] | None = (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            stat_key = None
        if stat_key is not None and stat_key != tail.stream_stat:
            doc = _read_json_file(stream_path)
            if _valid_stream_doc(doc, tail.stream_id):
                tail.stream_stat = stat_key
                if _attempt_key(doc) != _attempt_key(tail.doc):
                    if doc["attempt"] > tail.attempt:
                        # Finish what the old attempt wrote before following the new one, so nothing is reordered.
                        self._read_attempt(tail, stream_dir, out)
                    # A lower or equal number is a stream whose files were removed and started over: its old files
                    # are gone, so there is nothing of the old attempt left to read.
                    tail.doc = doc
                    tail.attempt = doc["attempt"]
                    tail.offset = tail.last_seq = tail.events = tail.gaps = tail.malformed = 0
                    tail.end = None
                    out.append(self._stream_event(tail))
        self._read_attempt(tail, stream_dir, out)

    def _read_attempt(self, tail: StreamTail, stream_dir: Path, out: list[dict[str, Any]]) -> None:
        if tail.end is not None:
            return
        # The end record is written after the last event, so one seen before reading the events follows all of them.
        end = _read_json_file(stream_dir / f"end-{tail.attempt}.json")
        if not (isinstance(end, dict) and end.get("schema") == END_SCHEMA and end.get("attempt") == tail.attempt):
            end = None
        self._read_events(tail, stream_dir / f"events-{tail.attempt}.jsonl", out)
        if end is not None:
            tail.end = end
            out.append({"kind": "end", "stream_id": tail.stream_id, "attempt": tail.attempt, "end": end,
                        "counters": tail.counters()})

    def _read_events(self, tail: StreamTail, path: Path, out: list[dict[str, Any]]) -> None:
        try:
            with open(path, "rb") as handle:
                handle.seek(tail.offset)
                data = handle.read()
        except OSError:
            return
        cut = data.rfind(b"\n")
        if cut < 0:
            return  # only a partial line so far: read it again, whole, next time
        tail.offset += cut + 1
        for raw in data[:cut].split(b"\n"):
            if not raw.strip():
                continue
            try:
                line = _loads(raw)
            except ValueError:
                line = None
            seq = line.get("seq") if isinstance(line, dict) else None
            if (not isinstance(line, dict) or not isinstance(seq, int) or isinstance(seq, bool)
                    or not isinstance(line.get("rec"), dict)):
                tail.malformed += 1
                continue
            if seq <= tail.last_seq:
                continue
            base = {"stream_id": tail.stream_id, "attempt": tail.attempt}
            if seq > tail.last_seq + 1:
                tail.gaps += 1
                out.append({"kind": "gap", **base, "missing_from": tail.last_seq + 1, "missing_to": seq - 1,
                            "counters": tail.counters()})
            tail.last_seq = seq
            tail.events += 1
            t = line.get("t")
            out.append({"kind": "progress", **base, "seq": seq,
                        "t": float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t)
                        else None,
                        "rec": line["rec"], "counters": tail.counters()})
