"""The design-case tree of a live channel: one case per lens design, each a tree of versions run as attempts.

    CHANNEL/designs/<case_id>/case.json                    atomic replace (title, creation)
    CHANNEL/designs/<case_id>/registry.lock                OS file lock of registration; never removed
    CHANNEL/designs/<case_id>/current.json                 atomic replace: the case's current version
    CHANNEL/designs/<case_id>/versions/<id>.json           written once, immutable afterwards
    CHANNEL/designs/<case_id>/versions/<id>.project.json   the exact Project bytes (written before the record)
    CHANNEL/designs/<case_id>/attempts/<n>.json            attempt start document: the exclusive claim of n
    CHANNEL/designs/<case_id>/attempts/events-<n>.jsonl    progress lines {"seq", "t", "rec"}
    CHANNEL/designs/<case_id>/attempts/beat-<n>.json       heartbeat, replaced every BEAT_S while the run lives
    CHANNEL/designs/<case_id>/attempts/end-<n>.json        end record, written once when the attempt ends

A version is one Project content (its ``document_sha256``); its parent is declared (``--parent``, ``--parent-project``,
``--root``), taken from the ``os-optics-kit edit`` record beside the Project (whose base file is registered as a version
first when the case does not hold its content yet), or, without a record, the case's current version; ancestry is
never guessed from names, titles or times, and a record whose base is gone (and held by no other case of the
requirement, whose version is then copied as the base) refuses (BASE_NOT_REGISTERED) rather than fall back on the
current version. Registration runs under the case's lock (an operating-system lock that
ends with its process, so a killed writer never leaves it held). Attempts are claimed without the lock, by a hard
link of a complete start document (exclusive create where the file system has no hard links).

The readers here are total: a file that is missing, half-written or not the document it should be reads as missing,
so the CLI and the viewer can read a channel while any number of writers work in it. Earlier kits wrote
``CHANNEL/streams/<id>/`` (one stream per Project file); the ``legacy_*`` readers present such a stream as the case
``~<id>`` without versions. Nothing writes ``streams/`` any more.

Who published: a run started in a conversation of a host (``live run --session``, else the host's environment;
``capture.py``) records that conversation's id as ``session`` on its attempt start document and on the version it
creates, and as ``created_session`` on a case it creates; an older record, or a run outside any conversation, has
none. It is a recorded fact, never inferred from times or paths. A viewer embedded for one conversation tells that
conversation's results from the others' with it.

Which design: a run of a process a host bound to a design (``design_scope.current``) records the design's id as
``design`` (and its working copy as ``variant``) on its attempt start document, on the version it creates and on a case
it creates. Records without them (earlier kits, unbound runs) belong to no design: the workspace's unscoped history.

Which solution: beside ``design`` a record carries ``solution``, the solution of that requirement the run belongs to
(``capture.resolve_scope``: the bound working copy, else the solution the requirement's tree offers at registration).
Outside a host, a run of a Project in a workspace that has a current requirement (``.os-optics/current.json``)
records that requirement as ``design`` and its current solution as ``solution``. A record without ``solution`` (an
earlier kit's, or a requirement that has no solution yet) names none. The ``solution`` of a ``case.json`` is the
case's owner (``case_owner``).
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
import uuid
from typing import Any, BinaryIO, Iterator

from .. import workflow_common as wc
from ..design_scope import DESIGN_ID
from .._filelock import open_lock
from ..study.store import _try_lock, _unlock, process_state
from .channel import (END_SCHEMA, STREAM_SCHEMA, _read_json_file, channel_workspace, file_identity, make_channel,
                      valid_stream_id, workspace_channel)

__all__ = [
    "ATTEMPT_SCHEMA", "BEAT_S", "CASE_SCHEMA", "CURRENT_SCHEMA", "LATE_S", "LOST_S", "RETENTION_S", "SESSION_GRAMMAR",
    "VERSION_SCHEMA",
    "AttemptWriter", "ChannelUnavailable", "LiveRunError", "Registration", "amend_end", "attempt_numbers",
    "attempt_status",
    "case_dir", "case_folders", "case_list", "case_owner", "case_solutions", "case_tree", "cases_with_digest",
    "design_fields", "document_digest",
    "edit_record",
    "legacy_attempt", "legacy_attempt_numbers", "legacy_end", "legacy_stream", "legacy_stream_ids", "list_case_ids",
    "bound_digests", "manifest_project_sha256", "newest_mtime", "process_namespace", "read_attempt", "read_beat",
    "read_case", "read_current", "read_end", "read_versions", "register", "resolve_version", "result_state",
    "running_attempts",
    "run_binding", "same_input", "set_current", "solution_of", "valid_design", "valid_id", "valid_session",
    "valid_version_id",
    "version_id_error",
]

CASE_SCHEMA = "os-optics-kit.live.case"
VERSION_SCHEMA = "os-optics-kit.live.version"
CURRENT_SCHEMA = "os-optics-kit.live.current"
ATTEMPT_SCHEMA = "os-optics-kit.live.attempt"
SCHEMA_VERSION = 1
DESIGNS = "designs"
LEGACY = "streams"
#: Seconds between heartbeats of a running attempt; an attempt whose last beat is older than LATE_S is "late",
#: older than LOST_S "lost".
BEAT_S, LATE_S, LOST_S = 5.0, 20.0, 60.0
#: A case with no file newer than this (before the viewer started; before now for ``live case list``) is archived:
#: the viewer gives it no tab and no session until it gets a new attempt.
RETENTION_S = 12 * 3600
#: How much older than a run's manifest the end file that names it may read.
END_TIME_SLACK_S = 60.0

#: Seconds registration waits for the case lock (held only while another run registers) before giving up.
LOCK_WAIT_S = 10.0
#: Known version ids a PARENT_NOT_FOUND refusal lists.
LIST_MAX = 50

_ATTEMPT_NAME = re.compile(r"(?:events-|end-)?([1-9][0-9]{0,8})\.(?:json|jsonl)")
_LEGACY_NAME = re.compile(r"(?:events-([1-9][0-9]{0,8})\.jsonl|end-([1-9][0-9]{0,8})\.json)")
_NUMBERED = re.compile(r"v([1-9][0-9]{0,8})")
_VERSION_FILE = re.compile(r"([a-z0-9][a-z0-9._-]{0,63})\.json")
#: ``versions/<id>.project.json`` is a version's Project copy, so no version id ends in this.
_COPY_SUFFIX = ".project"
_VERSION_GRAMMAR = "[a-z0-9][a-z0-9._-]{0,63}, not ending in .project"
#: A conversation (session) id as hosts give it: an opaque token, never shown as a name.
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
SESSION_GRAMMAR = "[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"
_DESIGN = DESIGN_ID


class LiveRunError(ValueError):
    """Refused input (exit 4): nothing was started."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), **self.details}


class ChannelUnavailable(OSError):
    """The channel cannot be written or its case lock not taken: the run goes on without a broadcast."""


def valid_id(value: object) -> bool:
    """The grammar of case and version ids: ``[a-z0-9][a-z0-9._-]{0,63}``."""
    return valid_stream_id(value)


def valid_version_id(value: object) -> bool:
    """A version id: ``valid_id`` and not ending in ``.project`` (its record would be another version's Project
    copy, ``versions/<id>.project.json``)."""
    return valid_id(value) and isinstance(value, str) and not value.endswith(_COPY_SUFFIX)


def valid_design(value: object) -> bool:
    """A design id or variant name as a record holds it (``design_scope.DESIGN_ID``)."""
    return isinstance(value, str) and _DESIGN.fullmatch(value) is not None


def valid_session(value: object) -> bool:
    """A conversation id a run records as its publisher (``SESSION_GRAMMAR``)."""
    return isinstance(value, str) and _SESSION.fullmatch(value) is not None


def _session_of(doc: dict[str, Any] | None, key: str = "session") -> str | None:
    """The conversation a record names, when it names a valid one (older records name none)."""
    value = (doc or {}).get(key)
    return value if valid_session(value) else None


def version_id_error(option: str, value: Any) -> LiveRunError | None:
    """The VERSION_ID_INVALID refusal of a version id given as ``option``, or None when it is valid."""
    if value is None or valid_version_id(value):
        return None
    return LiveRunError("VERSION_ID_INVALID", f"{option} must match {_VERSION_GRAMMAR}", option=option, value=value)


def _stamp(t: float | None = None) -> tuple[str, float]:
    """``(ISO time in UTC with milliseconds and Z, epoch seconds)`` of one instant (now by default)."""
    t = time.time() if t is None else float(t)
    iso = datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return iso, t


def _iso_t(value: Any) -> float | None:
    """Epoch seconds of an ISO time (as the old channel wrote them), or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def document_digest(project_bytes: bytes) -> str:
    """The content identity of a Project: ``canonical_digest`` of its JSON object (the digest ``edit`` records as
    ``base.document_sha256``), or the sha256 of the raw bytes when they are not a JSON object."""
    try:
        document = json.loads(project_bytes.decode("utf-8"))
        if isinstance(document, dict):
            return wc.canonical_digest(document)
    except (ValueError, TypeError):
        pass
    return hashlib.sha256(project_bytes).hexdigest()


_ID_KEYS = ("instance_id", "observation_id", "target_id", "model_id")
_SELECTOR_KEYS = ("ids", "instances", "groups")


def _change_targets(ops: Any) -> list[str]:
    """The object ids an edit names, in order of first mention: what the broadcast eases toward."""
    found: list[str] = []
    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict):
            continue
        values: list[Any] = [op.get(key) for key in _ID_KEYS]
        selector = op.get("selector")
        if isinstance(selector, dict):
            for key in _SELECTOR_KEYS:
                items = selector.get(key)
                values += items if isinstance(items, list) else [items]
        for value in values:
            if isinstance(value, str) and value and value not in found:
                found.append(value)
    return found


def edit_record(project: str | Path, project_sha256: str) -> dict[str, Any] | None:
    """The ``os-optics-kit edit`` record beside the Project (``NAME.changes.json``), only when it describes exactly
    these Project bytes: ``{"file", "ops", "targets", "base_document_sha256", "base_file", "output_file"}``.
    ``base_document_sha256`` and ``base_file`` name the content the edit started from and the file it was read from
    (``base.file`` as the edit was given it), so the registry can link the version to its parent; ``output_file`` is
    the edited file as the edit was given it (with a relative ``base_file``, it tells the folder the edit ran in).

    Total: whatever the file holds, the answer is a record or None, never an error that would refuse the run."""
    project = Path(project)
    record_path = project.with_name(project.stem + ".changes.json")
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        output = record.get("output") if isinstance(record, dict) else None
        if not isinstance(output, dict) or output.get("sha256") != project_sha256:
            return None
        base = record.get("base")
        base_digest = base.get("document_sha256") if isinstance(base, dict) else None
        base_file = base.get("file") if isinstance(base, dict) else None
        return {"file": record_path.as_posix(), "ops": record.get("ops"),
                "targets": _change_targets(record.get("ops")),
                "base_document_sha256": base_digest if isinstance(base_digest, str) else None,
                "base_file": base_file if isinstance(base_file, str) and base_file else None,
                "output_file": output.get("file") if isinstance(output.get("file"), str) else None}
    except Exception:  # noqa: BLE001 - a sidecar never stops a run
        return None


# ------------------------------------------------------------------------------------------------------- paths

def case_dir(channel: str | Path, case_id: str) -> Path:
    return Path(channel) / DESIGNS / case_id


def _attempts_dir(channel: str | Path, case_id: str) -> Path:
    return case_dir(channel, case_id) / "attempts"


def _versions_dir(channel: str | Path, case_id: str) -> Path:
    return case_dir(channel, case_id) / "versions"


def _listdir(path: Path) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


# ------------------------------------------------------------------------------------------------------- reads

def _doc(path: Path, schema: str) -> dict[str, Any] | None:
    doc = _read_json_file(path)
    return doc if isinstance(doc, dict) and doc.get("schema") == schema else None


def list_case_ids(channel: str | Path) -> list[str]:
    """The ids of the cases whose ``case.json`` reads, sorted (a case being created appears once it is written)."""
    return sorted(name for name in _listdir(Path(channel) / DESIGNS)
                  if valid_id(name) and read_case(channel, name) is not None)


def read_case(channel: str | Path, case_id: str) -> dict[str, Any] | None:
    if not valid_id(case_id):
        return None
    doc = _doc(case_dir(channel, case_id) / "case.json", CASE_SCHEMA)
    return doc if doc is not None and doc.get("case_id") == case_id else None


def _valid_version(doc: Any, case_id: str, version_id: str) -> bool:
    return (isinstance(doc, dict) and doc.get("schema") == VERSION_SCHEMA and doc.get("case_id") == case_id
            and doc.get("version_id") == version_id and _count(doc.get("number"))
            and isinstance(doc.get("document_sha256"), str))


def _version_ids_on_disk(channel: str | Path, case_id: str) -> set[str]:
    """Every version id that has a record file, readable or not (an id on disk is never given out again)."""
    found = set()
    for name in _listdir(_versions_dir(channel, case_id)):
        match = _VERSION_FILE.fullmatch(name)
        if match and not name.endswith(".project.json"):
            found.add(match.group(1))
    return found


def read_versions(channel: str | Path, case_id: str) -> dict[str, dict[str, Any]]:
    """``{version_id: record}`` of the case's readable version records, in number order."""
    if not valid_id(case_id):
        return {}
    folder = _versions_dir(channel, case_id)
    found = {}
    for version_id in _version_ids_on_disk(channel, case_id):
        doc = _read_json_file(folder / f"{version_id}.json")
        if _valid_version(doc, case_id, version_id):
            found[version_id] = doc
    return dict(sorted(found.items(), key=lambda item: (item[1]["number"], item[0])))


def resolve_version(versions: dict[str, dict[str, Any]], ref: str | None) -> str | None:
    """The version a reference names: a version id, else ``vN`` naming the version numbered N; else None."""
    if ref is None:
        return None
    if ref in versions:
        return ref
    match = _NUMBERED.fullmatch(ref)
    if match:
        number = int(match.group(1))
        for version_id, record in versions.items():
            if record["number"] == number:
                return version_id
    return None


def read_current(channel: str | Path, case_id: str) -> dict[str, Any] | None:
    if not valid_id(case_id):
        return None
    doc = _doc(case_dir(channel, case_id) / "current.json", CURRENT_SCHEMA)
    return doc if doc is not None and doc.get("case_id") == case_id and valid_id(doc.get("version_id")) else None


def attempt_numbers(channel: str | Path, case_id: str) -> list[int]:
    """Every attempt number with a start document, an events file or an end record, ascending."""
    if not valid_id(case_id):
        return []
    found = set()
    for name in _listdir(_attempts_dir(channel, case_id)):
        match = _ATTEMPT_NAME.fullmatch(name)
        if match and (name.endswith(".jsonl") == name.startswith("events-")):
            found.add(int(match.group(1)))
    return sorted(found)


def read_attempt(channel: str | Path, case_id: str, n: int) -> dict[str, Any] | None:
    """The start document of attempt ``n``, or None (also while an exclusive-create claim is half-written)."""
    if not valid_id(case_id):
        return None
    doc = _doc(_attempts_dir(channel, case_id) / f"{n}.json", ATTEMPT_SCHEMA)
    return doc if doc is not None and doc.get("attempt") == n and doc.get("case_id") == case_id else None


def read_end(channel: str | Path, case_id: str, n: int) -> dict[str, Any] | None:
    if not valid_id(case_id):
        return None
    doc = _doc(_attempts_dir(channel, case_id) / f"end-{n}.json", END_SCHEMA)
    return doc if doc is not None and doc.get("attempt") == n else None


def ends_since(channel: str | Path, mtime_ns: int) -> list[tuple[str, int]]:
    """``(case_id, attempt)`` of the end files written since ``mtime_ns``, newest first; found by their file times,
    without reading them. A file up to ``END_TIME_SLACK_S`` older counts too (coarse or differing file clocks)."""
    since, found = mtime_ns - int(END_TIME_SLACK_S * 1e9), []
    for case_id in filter(valid_id, _listdir(Path(channel) / DESIGNS)):
        with contextlib.suppress(OSError), os.scandir(_attempts_dir(channel, case_id)) as entries:
            for entry in entries:
                match = _ATTEMPT_NAME.fullmatch(entry.name)
                if match and entry.name.startswith("end-"):
                    with contextlib.suppress(OSError):
                        written = entry.stat().st_mtime_ns
                        if written >= since:
                            found.append((written, case_id, int(match.group(1))))
    return [(case_id, n) for _written, case_id, n in sorted(found, reverse=True)]


def read_beat(channel: str | Path, case_id: str, n: int) -> dict[str, Any] | None:
    if not valid_id(case_id):
        return None
    doc = _read_json_file(_attempts_dir(channel, case_id) / f"beat-{n}.json")
    return doc if isinstance(doc, dict) and _number(doc.get("t")) is not None else None


def case_solutions(channel: str | Path, case_id: str) -> set[str]:
    """The solutions the attempts of a case name: each attempt's start record, else (a run registered before its
    requirement had a solution) the ``solution`` its end record names, as the hub reads them. Total."""
    return {solution for solution in map(functools.partial(_attempt_solution, channel, case_id),
                                         attempt_numbers(channel, case_id)) if solution is not None}


def _attempt_solution(channel: str | Path, case_id: str, n: int) -> str | None:
    doc = read_attempt(channel, case_id, n)
    if doc is None:
        return None
    solution = solution_of(doc)
    if solution is None and valid_design(doc.get("design")):
        solution = solution_of({"design": doc["design"], "solution": (read_end(channel, case_id, n) or {})
                                .get("solution")})
    return solution


def _owner(channel: str | Path, case_id: str, case_doc: dict[str, Any] | None) -> str | None:
    owner = solution_of(case_doc)
    if owner is not None:
        return owner
    return next((solution for n in attempt_numbers(channel, case_id)
                 if (solution := _attempt_solution(channel, case_id, n)) is not None), None)


def case_owner(channel: str | Path, case_id: str) -> str | None:
    """The solution a case belongs to: the one its ``case.json`` names (the solution of the run that created it,
    or of the first run of a solution in a case created before its requirement had one, written under the case
    lock), else, for a case that names none, the solution of its oldest attempt that names one (as
    ``case_solutions`` reads them); None when nothing names one (the case is anybody's). Total."""
    return _owner(channel, case_id, read_case(channel, case_id))


def cases_with_digest(channel: str | Path, digest: str, *, design: str | None = None,
                      solution: str | None = None) -> list[str]:
    """The cases holding a version of this document digest (how a run that names no case finds its edit's case); with
    ``design``, only the cases that design created (``design`` of their ``case.json``); with ``solution``, only the
    cases that solution owns or nobody does (``case_owner``: one case per solution)."""
    return [case_id for case_id in list_case_ids(channel)
            if (design is None or (read_case(channel, case_id) or {}).get("design") == design)
            and any(v["document_sha256"] == digest for v in read_versions(channel, case_id).values())
            and (solution is None or case_owner(channel, case_id) in (None, solution))]


_START_NAME = re.compile(r"([1-9][0-9]{0,8})\.json")


def running_attempts(channel: str | Path, design: str, *, now: float | None = None) -> list[dict[str, Any]]:
    """The attempts of the channel that name requirement ``design``, started, have no end record and still live
    (``attempt_status`` "running": a live wrapper process and a recent heartbeat; a lost attempt is not listed):
    ``[{"case", "attempt", "started_at", "started_t", "solution", "conversation", "activity"}]`` (``solution``:
    ``solution_of``; ``conversation``: the publishing conversation; ``activity``: the analysis command of an analysis
    attempt), in no particular order. Total, lock-free, and cheap: one listing of each case's attempts, then the
    start document and heartbeat of the attempts without an end record only."""
    now = time.time() if now is None else now
    found: list[dict[str, Any]] = []
    for case_id in _listdir(Path(channel) / DESIGNS):
        if not valid_id(case_id):
            continue
        names = set(_listdir(_attempts_dir(channel, case_id)))
        for name in names:
            match = _START_NAME.fullmatch(name)
            if match is None or f"end-{match.group(1)}.json" in names:
                continue
            n = int(match.group(1))
            doc = read_attempt(channel, case_id, n)
            if doc is None or doc.get("design") != design:
                continue
            if attempt_status(doc, None, read_beat(channel, case_id, n), now=now)["status"] != "running":
                continue
            if read_end(channel, case_id, n) is not None:
                continue  # it ended while it was read
            started_t = _number(doc.get("started_t"))
            activity = doc.get("activity")
            found.append({"case": case_id, "attempt": n, "started_at": doc.get("started_at"),
                          "started_t": started_t if started_t is not None else _iso_t(doc.get("started_at")),
                          "solution": solution_of(doc), "conversation": _session_of(doc),
                          "activity": activity if isinstance(activity, str) else None})
    return found


def design_fields(design: str | None, variant: str | None = None, solution: str | None = None) -> dict[str, Any]:
    """``{"design", "variant", "solution"}`` of a record written for a requirement (only the members that are set: a
    run without a requirement keeps its records as earlier kits wrote them)."""
    out: dict[str, Any] = {}
    if design:
        out["design"] = design
        if variant:
            out["variant"] = variant
        if solution:
            out["solution"] = solution
    return out


# ------------------------------------------------------------------------------------------- legacy streams/

def legacy_stream_ids(channel: str | Path) -> list[str]:
    """The streams an earlier kit wrote (``streams/<id>/`` with a stream document or attempt files), sorted."""
    root = Path(channel) / LEGACY
    return sorted(name for name in _listdir(root) if valid_id(name)
                  and (legacy_stream(channel, name) is not None or legacy_attempt_numbers(channel, name)))


def legacy_stream(channel: str | Path, stream_id: str) -> dict[str, Any] | None:
    """The stream document (its latest attempt's metadata), or None."""
    if not valid_id(stream_id):
        return None
    doc = _doc(Path(channel) / LEGACY / stream_id / "stream.json", STREAM_SCHEMA)
    return doc if doc is not None and doc.get("stream_id") == stream_id and _count(doc.get("attempt")) else None


def legacy_attempt_numbers(channel: str | Path, stream_id: str) -> list[int]:
    if not valid_id(stream_id):
        return []
    found = set()
    for name in _listdir(Path(channel) / LEGACY / stream_id):
        match = _LEGACY_NAME.fullmatch(name)
        if match:
            found.add(int(match.group(1) or match.group(2)))
    return sorted(found)


def legacy_end(channel: str | Path, stream_id: str, n: int) -> dict[str, Any] | None:
    if not valid_id(stream_id):
        return None
    doc = _doc(Path(channel) / LEGACY / stream_id / f"end-{n}.json", END_SCHEMA)
    return doc if doc is not None and doc.get("attempt") == n else None


def legacy_attempt(channel: str | Path, stream_id: str, n: int, stream: dict[str, Any] | None = None,
                   end: dict[str, Any] | None = None) -> dict[str, Any]:
    """Attempt ``n`` of a legacy stream: the stream document when it is that attempt's (full metadata), else what
    the stream document says of the stream as a whole (Project, label, agent) and the end record of the run
    (run directory). Never a v2 attempt: ``attempt_status`` judges it by its Engine process alone."""
    stream = legacy_stream(channel, stream_id) if stream is None else stream
    if stream is not None and stream.get("attempt") == n:
        return dict(stream)
    end = legacy_end(channel, stream_id, n) if end is None else end
    base = {key: stream.get(key) for key in ("label", "agent", "project_name", "project")} if stream else {}
    return {"schema": STREAM_SCHEMA, "stream_id": stream_id, "attempt": n, **base,
            "run_dir": (end or {}).get("run_dir")}


# ---------------------------------------------------------------------------------------------- liveness

@functools.lru_cache(maxsize=1)
def process_namespace() -> str | None:
    """Where this process's ids name the same processes: on Linux its PID namespace and boot
    (``/proc/self/ns/pid``, the kernel's boot_id), elsewhere the platform; None when Linux hides them. A host name
    alone is not enough: WSL and Windows share one, and a sandbox or container has PID namespaces of its own."""
    if not sys.platform.startswith("linux"):
        return sys.platform
    try:
        pid_ns = os.readlink("/proc/self/ns/pid")
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return None
    return f"linux:{pid_ns}:{boot}" if pid_ns and boot else None


def attempt_status(doc: dict[str, Any] | None, end: dict[str, Any] | None, beat: dict[str, Any] | None, *,
                   now: float, host: str | None = None, namespace: str | None = None, late_s: float | None = None,
                   lost_s: float | None = None) -> dict[str, Any]:
    """``{"status", "liveness", "lost_reason"}`` of one attempt.

    Ended: exit 130 "cancelled", 0-3 "finished" (also an end that states its exit code is unknown,
    ``exit_code_known`` false: the process ended on its own), else "failed". Not ended, written by this kit: "lost"
    ("process-gone") when its wrapper ran on this host in this process namespace (``process_namespace``; the
    caller's by default) and is gone; else by the age of its last heartbeat (of its start before the first):
    "running" "alive" ("starting" before any beat) up to LATE_S, "running" "late" up to LOST_S, then "lost"
    ("no-heartbeat"). An attempt that names no namespace is judged by its heartbeat alone. Not ended, written by an
    earlier kit (no heartbeat): "running" "unverified" while its Engine process lives, else "lost". Callers re-read
    the end record before they publish "lost": an end written between the two reads wins. ``late_s``/``lost_s``
    replace LATE_S/LOST_S (the viewer's test knob)."""
    late_s = LATE_S if late_s is None else late_s
    lost_s = LOST_S if lost_s is None else lost_s
    if isinstance(end, dict):
        code = end.get("exit_code")
        status = ("cancelled" if code == 130 else
                  "finished" if isinstance(code, int) and not isinstance(code, bool) and 0 <= code <= 3
                  or code is None and end.get("exit_code_known") is False else
                  "failed")
        return {"status": status, "liveness": None, "lost_reason": None}
    doc = doc if isinstance(doc, dict) else {}
    host = socket.gethostname() if host is None else host
    if doc and doc.get("schema") != ATTEMPT_SCHEMA and beat is None:  # an earlier kit's attempt
        alive, _token = process_state(doc.get("pid"))
        return ({"status": "running", "liveness": "unverified", "lost_reason": None} if alive
                else {"status": "lost", "liveness": None, "lost_reason": "process-gone"})
    namespace = process_namespace() if namespace is None else namespace
    # A pid means the wrapper only where it was written: the same host and the same process namespace.
    if (doc.get("host") is not None and doc.get("host") == host and doc.get("wrapper_pid") is not None
            and isinstance(doc.get("process_namespace"), str) and doc.get("process_namespace") == namespace):
        alive, token = process_state(doc.get("wrapper_pid"))
        saved = doc.get("process_started")
        if not alive or (saved is not None and token is not None and saved != token):
            return {"status": "lost", "liveness": None, "lost_reason": "process-gone"}
    beat_t = _number((beat or {}).get("t"))
    since = beat_t if beat_t is not None else _number(doc.get("started_t"))
    age = now - since if since is not None else float("inf")
    if age <= late_s:
        return {"status": "running", "liveness": "alive" if beat_t is not None else "starting", "lost_reason": None}
    if age <= lost_s:
        return {"status": "running", "liveness": "late", "lost_reason": None}
    return {"status": "lost", "liveness": None, "lost_reason": "no-heartbeat"}


def _sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _read_identified(path: Path) -> tuple[dict[str, Any] | None, bytes | None]:
    """``channel.file_identity`` of a file and the bytes it was computed from (one read); (None, None) when it cannot
    be read or was replaced while being read."""
    try:
        before = path.stat()
        data = path.read_bytes()
        after = path.stat()
    except OSError:
        return None, None
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        return None, None
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": after.st_size, "mtime_ns": after.st_mtime_ns}, data


def _listed_project_sha256(manifest: bytes | None) -> str | None:
    """``files[role=project].sha256`` of a run manifest's bytes: the Project the Engine says it ran, or None (also
    when it lists none or several)."""
    try:
        doc = json.loads((manifest or b"").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    files = doc.get("files") if isinstance(doc, dict) else None
    listed = [f.get("sha256") for f in files if isinstance(f, dict) and f.get("role") == "project"] \
        if isinstance(files, list) else []
    return listed[0] if len(listed) == 1 and isinstance(listed[0], str) else None


def manifest_project_sha256(manifest_path: Path) -> str | None:
    """``files[role=project].sha256`` of a run's manifest: the Project the Engine says it ran, or None."""
    try:
        return _listed_project_sha256(manifest_path.read_bytes())
    except OSError:
        return None


def same_input(data: bytes | None, project_sha256: Any, document_sha256: Any,
               end: dict[str, Any] | None = None) -> bool:
    """Whether ``data`` (a run's ``project.json``) is the Engine's copy of the Project an attempt registered. The
    Engine writes the Project it ran in its own canonical form, so the bytes equal the registered ones only when
    those already had that form: also the same document (``document_sha256``), or the very bytes ``live run``
    compared with the registered ones right after its Engine exited (the end record's ``run_project_sha256`` with
    ``input_binding`` "exact": the Engine's form fills in defaults, which no digest of the input sees)."""
    if data is None:
        return False
    ran = hashlib.sha256(data).hexdigest()
    if isinstance(project_sha256, str) and ran == project_sha256:
        return True
    if isinstance(document_sha256, str) and document_digest(data) == document_sha256:
        return True
    end = end or {}
    return end.get("input_binding") == "exact" and end.get("run_project_sha256") == ran


def run_binding(end: dict[str, Any] | None, run_dir: Any, project_sha256: Any = None,
                document_sha256: Any = None) -> str:
    """Whether the run directory holds the attempt's result for its own version: the one rule of ``live case`` and
    the viewer.

    "none": the attempt recorded no run. "replaced": (i) the directory no longer holds the manifest its end record
    names. "other-input": it does, but (ii) the end record says the Engine read other content (``input_binding``
    "changed"), or (iii) the run's ``project.json`` is not the Engine's copy of the Project the attempt registered
    (``same_input``: ``project_sha256`` its bytes, ``document_sha256`` its document) or not the one the manifest
    lists. "own" otherwise. (iii) holds without the end record's word, so an end that names a manifest another run
    wrote (two runs sharing an out-dir) cannot bind it unless that run is of the same content; (ii) is never set
    aside, since ``live run`` judged it on the Engine's reading of both. ``project_sha256`` None (an earlier kit's attempt): (iii) does not apply."""
    end = end or {}
    manifest = end.get("run_manifest")
    if not isinstance(manifest, dict):
        return "none"
    if not isinstance(run_dir, str):
        return "replaced"
    root = Path(run_dir)
    identity, listing = _read_identified(root / "manifest.json")
    if identity is None or identity != manifest:
        return "replaced"
    try:
        data: bytes | None = (root / "project.json").read_bytes()
    except OSError:
        data = None
    ran = hashlib.sha256(data).hexdigest() if data is not None else None
    found = "own"
    if end.get("input_binding") == "changed":
        found = "other-input"  # live run compared the run with the registered bytes as the Engine reads them
    elif isinstance(project_sha256, str) and not (same_input(data, project_sha256, document_sha256, end)
                                                  and _listed_project_sha256(listing) == ran):
        found = "other-input"
    if found == "other-input" and file_identity(root / "manifest.json") != manifest:
        return "replaced"  # read after the manifest: a run moved in meanwhile is reported as what it is
    return found


def bound_digests(doc: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """``(project_sha256, document_sha256)`` an attempt binds its result to: those of a start document this kit wrote;
    (None, None) for an earlier kit's attempt, judged by its manifest alone."""
    doc = doc or {}
    if doc.get("schema") != ATTEMPT_SCHEMA or not isinstance(doc.get("project_sha256"), str):
        return None, None
    document = doc.get("document_sha256")
    return doc["project_sha256"], document if isinstance(document, str) else None


def result_state(end: dict[str, Any] | None, run_dir: Any, doc: dict[str, Any] | None = None) -> str:
    """What the run directory holds of the attempt's result (``run_binding``, ``doc`` its start document):
    "recorded", "replaced", "other-input" or "none"."""
    binding = run_binding(end, run_dir, *bound_digests(doc))
    return "recorded" if binding == "own" else binding


# ------------------------------------------------------------------------------- records of a moved workspace

def former_workspace(channel: str | Path, case_key: str, n: int, doc: dict[str, Any] | None,
                     end: dict[str, Any] | None) -> Path | None:
    """Where the workspace of ``channel`` lay when attempt ``n`` was recorded, or None when it lay where it does now
    (or that cannot be told). The records name absolute paths, and a workspace that is moved, or copied into a new
    one, takes its records and runs along: ``placed`` reads those paths where they lie now.

    A former place is a folder above the recorded run whose own channel holds this very record too (the workspace was
    copied and the source is still there; another workspace may have a case and an attempt of the same name), or one
    for which this workspace holds the attempt's very manifest at the same relative path (``file_identity``). Where
    neither the recorded Project nor its run is left, a folder above both for which either exists here is enough: what
    this workspace holds there now, also another run, is then what ``run_binding`` judges. A former place this user may
    not read counts as gone (``os.path``: ``Path`` raises there before Python 3.14). Nothing is written."""
    workspace = channel_workspace(channel)
    doc, end = doc or {}, end or {}
    recorded = doc.get("run_dir") or end.get("run_dir")
    if workspace is None or not isinstance(recorded, str) or not recorded:
        return None
    run = Path(recorded)
    if run.is_relative_to(workspace):
        return None
    record = (f"{LEGACY}/{case_key[1:]}/end-{n}.json" if case_key.startswith("~")
              else f"{DESIGNS}/{case_key}/attempts/{n}.json")
    manifest = end.get("run_manifest")
    folders = list(run.parents)[::-1]  # the topmost first: the longest path in common with this workspace
    own = _read_json_file(Path(channel) / record)
    for folder in folders:
        if own is not None and folder.is_absolute() and _read_json_file(workspace_channel(folder) / record) == own:
            return folder
        here = workspace / run.relative_to(folder) / "manifest.json"
        if isinstance(manifest, dict) and file_identity(here) == manifest:
            return folder
    project = Path(doc["project"]) if isinstance(doc.get("project"), str) and doc["project"] else None
    if os.path.exists(run / "manifest.json") or (project is not None and os.path.exists(project)):
        return None
    for folder in folders:
        if project is not None and not project.is_relative_to(folder):
            break
        if (os.path.isfile(workspace / run.relative_to(folder) / "manifest.json")
                or (project is not None and os.path.isfile(workspace / project.relative_to(folder)))):
            return folder
    return None


def placed(path: Any, former: Path | None, channel: str | Path) -> Any:
    """A recorded path as it lies now: below ``former`` (``former_workspace``), the same path in the channel's
    workspace; any other value unchanged."""
    workspace = channel_workspace(channel) if former is not None and isinstance(path, str) and path else None
    if former is None or workspace is None or not Path(path).is_relative_to(former):
        return path
    return (workspace / Path(path).relative_to(former)).as_posix()


# ----------------------------------------------------------------------------------------------- writes

def _write_bytes_atomic(path: Path, data: bytes) -> None:
    """``write_text_atomic`` for exact bytes: a unique temporary file moved into place, retried while Windows
    refuses the move for a moment."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{uuid.uuid4().hex[:12]}.tmp")
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
        for attempt in range(wc.REPLACE_ATTEMPTS):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == wc.REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(wc.REPLACE_PAUSE_S)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def _case_lock(folder: Path, wait_s: float | None = None) -> Iterator[None]:
    """Hold the case's ``registry.lock`` (an OS lock that ends with its process; the file is never removed, so two
    callers can never lock two files). Raises ChannelUnavailable after ``wait_s`` (LOCK_WAIT_S) or when the file
    system cannot lock; at once when the folder may not be written (``open_lock``: a read-only sandbox or folder)."""
    wait_s = LOCK_WAIT_S if wait_s is None else wait_s
    try:
        fd = open_lock(folder / "registry.lock", mode=0o600)
    except OSError as exc:
        raise ChannelUnavailable(f"{folder.as_posix()}/registry.lock cannot be opened: {exc}") from None
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                _try_lock(fd)
                break
            except (BlockingIOError, PermissionError):  # held by another registration
                if time.monotonic() > deadline:
                    raise ChannelUnavailable(f"{folder.as_posix()}/registry.lock is held by another registration "
                                             f"for more than {wait_s:g} s") from None
                time.sleep(0.01)
            except OSError as exc:  # the file system cannot lock
                raise ChannelUnavailable(f"{folder.as_posix()}/registry.lock cannot be locked: {exc}") from None
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                _unlock(fd)
    finally:
        os.close(fd)


@dataclass
class Registration:
    """What ``register`` decided: the version this run is an attempt of, and how it got there. ``registered_bases``:
    the versions registered for the edit's base files on the way (oldest first; ``register``)."""

    case_id: str
    version_id: str
    number: int
    parent: str | None
    parent_basis: str
    created: bool
    current_moved: bool
    document_sha256: str = ""
    warnings: list[dict[str, Any]] = field(default_factory=list)
    registered_bases: list[str] = field(default_factory=list)


#: How many base files ``register`` registers at most for one run, following edit records back.
BASE_DEPTH = 16


@dataclass
class _Base:
    """A base file no version of the case holds, registered as a version before the run's own. Its parent: the
    version registered for the next older base (``links_older``), else ``parent`` (an existing version, or None)."""

    path: Path
    data: bytes
    digest: str
    changes: dict[str, Any] | None
    parent: str | None = None
    basis: str = "root"
    links_older: bool = False
    copied_from: dict[str, Any] | None = None  # the version of another case it is a copy of (``_base_elsewhere``)


def _known(versions: dict[str, dict[str, Any]]) -> list[str]:
    return list(versions)[:LIST_MAX]


def _lowest_with(versions: dict[str, dict[str, Any]], digest: str | None) -> str | None:
    if digest is None:
        return None
    return next((vid for vid, record in versions.items() if record["document_sha256"] == digest), None)


def _verified_base(changes: dict[str, Any], digest: str) -> tuple[Path, bytes] | None:
    """The base file an edit record names (``base_file``), when it still holds content ``digest``: as given; a
    relative name against the working folder, the record's own folder, the folder the edit ran in (inferred from its
    relative output name) and, by its name alone, beside the Project. The digest decides, so trying them all is safe.
    None when no such file holds that content."""
    name = changes.get("base_file")
    if not isinstance(name, str) or not name:
        return None
    given = Path(name)
    candidates = [given]
    if not given.is_absolute():
        record_dir = Path(str(changes.get("file") or "")).parent
        candidates.append(record_dir / given)
        # the folder `edit` ran in: the Project's folder less the folders its relative output name went through
        output = changes.get("output_file")
        out_parts = Path(output).parent.parts if isinstance(output, str) and not Path(output).is_absolute() else ()
        here = record_dir.resolve().parts if record_dir.parts else ()
        if out_parts and ".." not in out_parts and len(here) > len(out_parts) and here[-len(out_parts):] == out_parts:
            candidates.append(Path(*here[:-len(out_parts)]) / given)
        candidates.append(record_dir / given.name)  # moved along with the Project
    for candidate in candidates:
        try:
            data = candidate.read_bytes()
            if document_digest(data) == digest:
                return candidate.resolve(), data
        except (OSError, RuntimeError):
            continue
    return None


def _base_chain(versions: dict[str, dict[str, Any]], found: tuple[Path, bytes], digest: str,
                own_digest: str) -> list[_Base]:
    """The base files to register, oldest first, starting from the verified base ``found`` of content ``digest``.
    Each base's parent follows its own edit record: a version of the case; else a base file that still holds the
    content (registered too, at most BASE_DEPTH in all); none ("root") without a record (or a record of a no-op
    edit); none ("unknown") when its base is neither, or names content already on the chain (a cycle)."""
    chain: list[_Base] = []  # newest first while it grows
    seen = {own_digest, digest}
    path, data = found
    while True:
        record = edit_record(path, hashlib.sha256(data).hexdigest())
        node = _Base(path, data, digest, record)
        chain.append(node)
        older = (record or {}).get("base_document_sha256")
        if not isinstance(older, str) or older == digest:
            break  # no edit record (or a no-op edit): a root
        node.parent = _lowest_with(versions, older)
        if node.parent is not None:
            node.basis = "edit-record"
            break
        nxt = _verified_base(record or {}, older) if older not in seen and len(chain) < BASE_DEPTH else None
        if nxt is None:
            node.basis = "unknown"  # derived from content that is not available (or a cycle, or too deep)
            break
        node.basis, node.links_older = "edit-record", True
        seen.add(older)
        (path, data), digest = nxt, older
    chain.reverse()
    return chain


def _base_elsewhere(channel: str | Path, digest: str, case_id: str, design: str | None) -> _Base | None:
    """A copy of the lowest version holding content ``digest`` in the first other case of the same requirement
    (``design`` of its ``case.json``; none: the cases of no requirement) whose Project copy still holds it, as a base
    to register: no parent in this case (``parent_basis`` ``other-case``), ``copied_from`` naming that version. How an
    edit of a version of another solution's case keeps its lineage when the base file has changed since. None when
    no other case holds it."""
    for other in list_case_ids(channel):
        if other == case_id or (read_case(channel, other) or {}).get("design") != design:
            continue
        versions = read_versions(channel, other)
        version_id = _lowest_with(versions, digest)
        if version_id is None:
            continue
        record = versions[version_id]
        copy = _versions_dir(channel, other) / f"{version_id}.project.json"  # as ``register`` writes it
        try:
            data = copy.read_bytes()
            if document_digest(data) != digest:
                continue
        except (OSError, ValueError):
            continue
        project = record.get("project")
        changes = record.get("changes")
        return _Base(Path(project) if isinstance(project, str) and project else copy, data, digest,
                     changes if isinstance(changes, dict) else None, basis="other-case",
                     copied_from={"case_id": other, "version_id": version_id})
    return None


def _derived_parent(versions: dict[str, dict[str, Any]], current: dict[str, Any] | None,
                    changes: dict[str, Any] | None, digest: str, case_id: str,
                    project_path: str | Path, channel: str | Path | None = None,
                    design: str | None = None, require_base: bool = True) -> tuple[str | None, str, list[_Base]]:
    """The parent of a new version that declares none: ``(parent, basis, bases to register first)``.

    The edit record's base content (unless it is this very content: a no-op edit) when the case holds it; else its
    base file, registered as a version first, when that file still holds the content; else a copy of the version of
    another case of the same requirement that holds it, registered as a version first (``_base_elsewhere``; with
    ``channel``); else BASE_NOT_REGISTERED (never the current version: that would be a false ancestry), or, without
    ``require_base``, no parent and basis ``unknown``. Without an edit record: the current version, else none."""
    base = (changes or {}).get("base_document_sha256")
    if isinstance(base, str) and base != digest:
        found_id = _lowest_with(versions, base)
        if found_id is not None:
            return found_id, "edit-record", []
        verified = _verified_base(changes or {}, base)
        if verified is None and channel is not None:
            elsewhere = _base_elsewhere(channel, base, case_id, design)
            if elsewhere is not None:
                return None, "edit-record", [elsewhere]
        if verified is None and not require_base:
            return None, "unknown", []
        if verified is None:
            base_file = (changes or {}).get("base_file")
            raise LiveRunError(
                "BASE_NOT_REGISTERED",
                f"the edit record says {Path(project_path).as_posix()} was edited from content {base} (file "
                f"{base_file}), which is not a version of case {case_id} and {base_file} no longer holds it; declare "
                "the parent with --parent VERSION or --parent-project FILE, or start a new root with --root",
                case_id=case_id, base_document_sha256=base, base_file=base_file, versions=_known(versions))
        return None, "edit-record", _base_chain(versions, verified, base, digest)
    current_id = current["version_id"] if current and current["version_id"] in versions else None
    return current_id, "current" if current_id is not None else "root", []


def register(channel: str | Path, case_id: str, project_path: str | Path, project_bytes: bytes, *,
             version: str | None = None, parent: str | None = None, parent_project: str | Path | None = None,
             root: bool = False, keep_current: bool = False, title: str | None = None,
             default_title: str | None = None, label: str | None = None, agent: str | None = None,
             changes: dict[str, Any] | None = None, session: str | None = None,
             now: float | None = None, design: str | None = None, variant: str | None = None,
             solution: str | None = None, solution_case: str | None = None,
             require_base: bool = True) -> Registration:
    """Register a run of ``project_bytes`` in case ``case_id``: find or create its version, move the current
    pointer (unless ``keep_current``). Idempotent: a retry of the same content registers nothing new.

    The parent of a new version: ``parent`` (a version id or ``vN``), the lowest-numbered version of
    ``parent_project``'s content, None with ``root``; else, from the edit record (``changes`` with
    ``base_document_sha256`` and ``base_file``), the version of its base content, or that base file registered as a
    version first (``registered_as: "base"``, no attempt, current unchanged, its own parent by the same rule from
    its own edit record: ``_derived_parent``); without an edit record the current version, else none. ``version``
    names the version (it must hold this content when it exists). Refusals (``LiveRunError``: CASE_ID_INVALID,
    VERSION_ID_INVALID, USAGE, PARENT_NOT_FOUND, PARENT_IS_SELF, VERSION_CONFLICT, BASE_NOT_REGISTERED) change
    nothing; a channel that cannot be written or locked raises ``ChannelUnavailable``. ``title`` replaces the case
    title when it differs; ``default_title`` names a new case when no title is given. ``session`` is the conversation
    that publishes the run (``valid_session``; None: none known): recorded on a new version and a new case. A new
    version whose parent is the case's current version (no parent declared, no edit record) when that version was
    published by another conversation is registered as asked, with a CURRENT_FROM_OTHER_SESSION warning: continuing
    another conversation's design is legitimate, but it should be meant (a new design takes its own ``--case``).
    ``design`` / ``variant`` / ``solution``: the requirement (its working copy, its solution) the run belongs to,
    recorded on a new version and a new case (``design_fields``): a case's ``solution`` is its owner
    (``case_owner``). ``solution_case``: the case a run of ``solution`` that named no case takes instead when
    ``case_id`` (a per-file case) turns out to be another solution's; decided under ``case_id``'s lock, so two first
    runs of two solutions on one file never share it (the returned ``case_id`` says which case it is).
    ``require_base``: False for a run nobody can be asked about (an ordinary run fed or published by itself): an edit
    whose base content is gone registers a version whose ancestry is ``unknown``, with a BASE_NOT_REGISTERED warning,
    where a ``live run`` is refused."""
    try:
        return _register(channel, case_id, project_path, project_bytes, version=version, parent=parent,
                         parent_project=parent_project, root=root, keep_current=keep_current, title=title,
                         default_title=default_title, label=label, agent=agent, changes=changes, session=session,
                         now=now, design=design, variant=variant, solution=solution, require_base=require_base,
                         solution_case=solution_case if solution is not None and solution_case != case_id else None)
    except _OwnedElsewhere:
        assert solution_case is not None
        return _register(channel, solution_case, project_path, project_bytes, version=version, parent=parent,
                         parent_project=parent_project, root=root, keep_current=keep_current, title=title,
                         default_title=default_title, label=label, agent=agent, changes=changes, session=session,
                         now=now, design=design, variant=variant, solution=solution, require_base=require_base)


def _require_open(channel: str | Path, case_id: str) -> None:
    from .access import Access

    Access(channel).require(case_id)


class _OwnedElsewhere(Exception):
    """``_register``: the per-file case is another solution's; nothing was written."""


def _register(channel: str | Path, case_id: str, project_path: str | Path, project_bytes: bytes, *,
              version: str | None, parent: str | None, parent_project: str | Path | None, root: bool,
              keep_current: bool, title: str | None, default_title: str | None, label: str | None,
              agent: str | None, changes: dict[str, Any] | None, session: str | None, now: float | None,
              design: str | None, variant: str | None, solution: str | None,
              solution_case: str | None = None, require_base: bool = True) -> Registration:
    if session is not None and not valid_session(session):
        raise LiveRunError("SESSION_INVALID", f"--session must match {SESSION_GRAMMAR}", session=str(session)[:80])
    if not valid_id(case_id):
        raise LiveRunError("CASE_ID_INVALID", "--case must match [a-z0-9][a-z0-9._-]{0,63}", case_id=case_id)
    for option, value in (("--version", version), ("--parent", parent)):
        if (refusal := version_id_error(option, value)) is not None:
            raise refusal
    if sum((parent is not None, parent_project is not None, bool(root))) > 1:
        raise LiveRunError("USAGE", "give at most one of --parent, --parent-project and --root")
    digest = document_digest(project_bytes)
    parent_file = parent_digest = None
    if parent_project is not None:
        parent_file = Path(parent_project).resolve().as_posix()
        try:
            parent_digest = document_digest(Path(parent_project).read_bytes())
        except OSError:
            parent_digest = None
    _require_open(channel, case_id)
    folder = case_dir(channel, case_id)
    declared = parent is not None or parent_project is not None

    def parent_not_found(versions: dict[str, dict[str, Any]]) -> LiveRunError:
        if parent is not None:
            return LiveRunError("PARENT_NOT_FOUND", f"case {case_id!r} has no version {parent!r}", case_id=case_id,
                                parent=parent, versions=_known(versions))
        return LiveRunError("PARENT_NOT_FOUND", f"case {case_id!r} has no version of the content of "
                            f"{parent_file}", case_id=case_id, parent_project=parent_file,
                            document_sha256=parent_digest, versions=_known(versions))

    if not folder.is_dir():  # refused without creating the case
        if declared:
            raise parent_not_found({})
        if not root:
            _derived_parent({}, None, changes, digest, case_id, project_path, channel, design, require_base)  # refusal
    try:
        make_channel(channel)  # a new channel folder is private to its owner (POSIX)
        (folder / "versions").mkdir(parents=True, exist_ok=True)
        (folder / "attempts").mkdir(exist_ok=True)
    except OSError as exc:
        raise ChannelUnavailable(f"{folder.as_posix()} cannot be created: {exc}") from None
    with _case_lock(folder):
        case_doc = read_case(channel, case_id)
        if solution_case is not None and case_doc is not None \
                and _owner(channel, case_id, case_doc) not in (None, solution):
            raise _OwnedElsewhere  # before anything is written
        versions = read_versions(channel, case_id)
        taken = _version_ids_on_disk(channel, case_id)
        current = read_current(channel, case_id)
        warnings: list[dict[str, Any]] = []
        # 1. the declared parent
        if version is not None and parent == version and version not in versions:
            raise LiveRunError("PARENT_IS_SELF", f"version {version!r} cannot be its own parent", case_id=case_id,
                               version=version)
        parent_id: str | None = None
        basis = "root"
        if parent is not None:
            parent_id = resolve_version(versions, parent)
            if parent_id is None:
                raise parent_not_found(versions)
            basis = "explicit"
        elif parent_project is not None:
            parent_id = _lowest_with(versions, parent_digest)
            if parent_id is None:
                raise parent_not_found(versions)
            basis = "explicit"
        # 2. the version of this content
        existing = None
        version_id: str | None = None
        if version is not None:
            existing = versions.get(version)
            if existing is not None and existing["document_sha256"] != digest:
                raise LiveRunError("VERSION_CONFLICT", f"version {version!r} of case {case_id!r} holds other "
                                   "content; give a new --version or none", case_id=case_id, version=version,
                                   document_sha256=digest, version_document_sha256=existing["document_sha256"])
            if existing is None and version in taken:
                raise LiveRunError("VERSION_CONFLICT", f"version {version!r} of case {case_id!r} exists but cannot "
                                   "be read; give a new --version or none", case_id=case_id, version=version)
            version_id = version
        else:
            version_id = _lowest_with(versions, digest)
            existing = versions.get(version_id) if version_id is not None else None
        # 3. the derived parent of a new version (a retry of an existing one needs none)
        bases: list[_Base] = []
        if existing is None and not declared and not root:
            parent_id, basis, bases = _derived_parent(versions, current, changes, digest, case_id, project_path,
                                                      channel, design, require_base)
            if basis == "unknown":
                warnings.append({"code": "BASE_NOT_REGISTERED", "message": (
                    "the content this Project was edited from is no longer in its file and no version of the "
                    "requirement holds it: the new version has no parent"), "case_id": case_id,
                    "base_document_sha256": (changes or {}).get("base_document_sha256"),
                    "base_file": (changes or {}).get("base_file")})
            earlier = _session_of(versions.get(parent_id or "")) if basis == "current" else None
            if session is not None and earlier is not None and earlier != session:
                warnings.append({"code": "CURRENT_FROM_OTHER_SESSION", "message": (
                    f"the new version's parent is case {case_id!r}'s current version {parent_id!r}, which another "
                    "conversation published: this run continues that design. A different design takes its own --case; "
                    "to continue on purpose, declare the parent (--parent)"), "case_id": case_id, "parent": parent_id,
                    "parent_session": earlier})
        stamp_at, stamp_t = _stamp(now)
        numbers = [record["number"] for record in versions.values()]
        numbers += [int(m.group(1)) for m in map(_NUMBERED.fullmatch, taken) if m]
        next_number = max(numbers, default=0) + 1

        def allocate(explicit: str | None = None) -> tuple[str, int]:
            nonlocal next_number
            number = next_number
            if explicit is None:
                while f"v{number}" in taken or (version is not None and f"v{number}" == version):
                    number += 1
            next_number = number + 1
            allocated = explicit or f"v{number}"
            taken.add(allocated)
            return allocated, number

        planned: list[tuple[_Base, str, int, str | None]] = []  # base, its id, number, parent
        for base in bases:
            base_id, base_number = allocate()
            planned.append((base, base_id, base_number,
                            planned[-1][1] if base.links_older and planned else base.parent))
        if planned:
            parent_id = planned[-1][1]
            copied = [f"{item[1]} (a copy of version {item[0].copied_from['version_id']} of case "
                      f"{item[0].copied_from['case_id']})" for item in planned if item[0].copied_from is not None]
            warnings.append({"code": "BASE_REGISTERED", "message": (
                f"the edit's base content was not a version of case {case_id!r}: registered "
                f"{', '.join(item[1] for item in planned)} from the base file(s) the edit records name"
                + (f"; {', '.join(copied)}, as the base file no longer holds it" if copied else "")),
                "case_id": case_id, "registered_bases": [item[1] for item in planned],
                "base_files": [item[0].path.as_posix() for item in planned],
                **({"copied_from": [item[0].copied_from for item in planned if item[0].copied_from is not None]}
                   if copied else {})})
        if existing is not None:
            if (declared or root) and existing.get("parent") != parent_id:
                warnings.append({"code": "PARENT_MISMATCH", "message": (
                    f"version {existing['version_id']!r} already exists with parent {existing.get('parent')!r}; "
                    f"versions are immutable, so this run is another attempt of it (declared parent "
                    f"{parent_id!r} ignored)"), "case_id": case_id, "version": existing["version_id"],
                    "recorded_parent": existing.get("parent"), "declared_parent": parent_id})
            registration = Registration(case_id, existing["version_id"], existing["number"], existing.get("parent"),
                                        existing.get("parent_basis") or "root", False, False, digest, warnings)
        else:
            version_id, number = allocate(version_id)
            registration = Registration(case_id, version_id, number, parent_id, basis, True, False, digest, warnings,
                                        [item[1] for item in planned])

        def write_version(vid: str, number: int, data: bytes, record: dict[str, Any]) -> None:
            copy_name = f"{vid}.project.json"
            _write_bytes_atomic(folder / "versions" / copy_name, data)
            wc.write_json_atomic(folder / "versions" / f"{vid}.json", {
                "schema": VERSION_SCHEMA, "schema_version": SCHEMA_VERSION, "case_id": case_id, "version_id": vid,
                "number": number, **record, "project_sha256": hashlib.sha256(data).hexdigest(),
                "project_copy": f"versions/{copy_name}", "created_at": stamp_at, "created_t": stamp_t})

        try:
            # 4. the case document: created once; its title replaced only by a run that gives a different one, its
            #    owner set by the first run of a solution when it was created before the requirement had one
            if case_doc is None:
                wc.write_json_atomic(folder / "case.json", {
                    "schema": CASE_SCHEMA, "schema_version": SCHEMA_VERSION, "case_id": case_id,
                    "title": title or default_title or case_id, "created_at": stamp_at, "created_t": stamp_t,
                    "created_by": agent, "created_session": session, **design_fields(design, variant, solution)})
            else:
                amended = {**case_doc, "title": title if title is not None else case_doc.get("title")}
                if solution is not None and case_doc.get("design") == design \
                        and _owner(channel, case_id, case_doc) is None:
                    amended["solution"] = solution
                if amended != case_doc:
                    wc.write_json_atomic(folder / "case.json", amended)
            # 5. new versions, oldest first: each its Project copy first, then the record that makes it exist
            for base, base_id, base_number, base_parent in planned:
                write_version(base_id, base_number, base.data, {
                    "parent": base_parent, "parent_basis": base.basis, "document_sha256": base.digest,
                    "project": base.path.as_posix(), "label": None, "agent": agent, "session": session,
                    "changes": base.changes, "registered_as": "base",
                    **({"copied_from": base.copied_from} if base.copied_from is not None else {}),
                    **design_fields(design, variant, solution)})
            if registration.created:
                write_version(registration.version_id, registration.number, project_bytes, {
                    "parent": parent_id, "parent_basis": basis, "document_sha256": digest,
                    "project": Path(project_path).resolve().as_posix(), "label": label, "agent": agent,
                    "session": session, "changes": changes, **design_fields(design, variant, solution)})
            # 6. the current pointer follows the run unless asked to stay (a base never moves it)
            if not keep_current and (current is None or current.get("version_id") != registration.version_id):
                _write_current(folder, case_id, registration.version_id, agent, "run", stamp_at, stamp_t)
                registration.current_moved = True
        except (OSError, ValueError) as exc:
            raise ChannelUnavailable(f"{folder.as_posix()} cannot be written: {exc}") from None
    return registration


def _write_current(folder: Path, case_id: str, version_id: str, by: str | None, reason: str, at: str,
                   t: float) -> None:
    wc.write_json_atomic(folder / "current.json", {
        "schema": CURRENT_SCHEMA, "schema_version": SCHEMA_VERSION, "case_id": case_id, "version_id": version_id,
        "set_at": at, "set_t": t, "by": by, "reason": reason})


def set_current(channel: str | Path, case_id: str, version_ref: str, by: str | None = None, *,
                now: float | None = None) -> dict[str, Any]:
    """Point the case's current version at ``version_ref`` (an id or ``vN``); ``{"case_id", "current",
    "previous"}``. Refuses CASE_NOT_FOUND, VERSION_NOT_FOUND and, for an id ending in ``.project`` (which no version
    can have), VERSION_ID_INVALID, and DELIVERY_DENIED for a case that a team delivery closes to this session
    (LiveRunError); ChannelUnavailable when it cannot write."""
    if valid_id(version_ref) and (refusal := version_id_error("VERSION", version_ref)) is not None:
        raise refusal
    if read_case(channel, case_id) is None:
        raise LiveRunError("CASE_NOT_FOUND", f"the channel has no case {case_id!r}", case_id=case_id,
                           channel=Path(channel).as_posix())
    folder = case_dir(channel, case_id)
    _require_open(channel, case_id)
    with _case_lock(folder):
        versions = read_versions(channel, case_id)
        version_id = resolve_version(versions, version_ref) if valid_version_id(version_ref) else None
        if version_id is None:
            raise LiveRunError("VERSION_NOT_FOUND", f"case {case_id!r} has no version {version_ref!r}",
                               case_id=case_id, version=version_ref, versions=_known(versions))
        current = read_current(channel, case_id)
        previous = current.get("version_id") if current else None
        if previous != version_id:
            at, t = _stamp(now)
            try:
                _write_current(folder, case_id, version_id, by, "set", at, t)
            except OSError as exc:
                raise ChannelUnavailable(f"{folder.as_posix()} cannot be written: {exc}") from None
    return {"case_id": case_id, "current": version_id, "previous": previous}


class AttemptWriter:
    """Writes one attempt of one case. Every method swallows OS errors: the run never depends on the channel."""

    def __init__(self, channel: str | Path, case_id: str, version_id: str | None = None) -> None:
        if not valid_id(case_id):
            raise ValueError(f"invalid case id {case_id!r}")
        self.channel = Path(channel)
        self.case_id = case_id
        self.version_id = version_id
        self.folder = _attempts_dir(channel, case_id)
        self.attempt: int | None = None
        self.events = 0
        self.error: str | None = None
        self._handle: BinaryIO | None = None

    @property
    def active(self) -> bool:
        return self._handle is not None

    def _fail(self, exc: BaseException) -> None:
        self.error = f"{type(exc).__name__}: {exc}"
        self.close()

    def _claim(self, fields: dict[str, Any]) -> int:
        """Claim the next free attempt number with a complete start document: hard-link a unique temporary file to
        ``<n>.json`` (taken: try n + 1); exclusive create where the file system has no hard links."""
        n = max(attempt_numbers(self.channel, self.case_id), default=0) + 1
        linking = hasattr(os, "link")
        while True:
            doc = {"schema": ATTEMPT_SCHEMA, "schema_version": SCHEMA_VERSION, "case_id": self.case_id,
                   "attempt": n, "version_id": self.version_id, **fields}
            text = wc.json_text(doc)
            target = self.folder / f"{n}.json"
            if linking:
                tmp = self.folder / f".claim-{os.getpid()}-{uuid.uuid4().hex[:12]}.tmp"
                try:
                    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
                        handle.write(text)
                    try:
                        os.link(tmp, target)
                        return n
                    except FileExistsError:
                        n += 1
                        continue
                    except OSError:
                        linking = False  # no hard links here (some network and FAT file systems)
                finally:
                    with contextlib.suppress(OSError):
                        tmp.unlink()
            try:
                with open(target, "x", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)  # readers take a half-written document for "not there yet"
                return n
            except FileExistsError:
                n += 1

    def begin(self, fields: dict[str, Any]) -> int | None:
        """Claim the next attempt and create its events file. ``fields`` are the start document's other members;
        ``process_namespace`` (where its ``wrapper_pid`` names a process) is this process's unless they give one.
        Returns the attempt, or None when the channel cannot be written."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.attempt = self._claim({"process_namespace": process_namespace(), **fields})
            self._handle = open(self.folder / f"events-{self.attempt}.jsonl", "ab")  # noqa: SIM115
            return self.attempt
        except (OSError, ValueError, TypeError) as exc:  # also a value strict JSON cannot hold
            self._fail(exc)
            return self.attempt

    def join(self, attempt: int) -> None:
        """Write to ``attempt``, which another process began. The caller keeps ``events`` in step with the others."""
        self.attempt = attempt
        try:
            self._handle = open(self.folder / f"events-{attempt}.jsonl", "ab")  # noqa: SIM115
        except OSError as exc:
            self._fail(exc)

    def close(self) -> None:
        """Close the events file without ending the attempt."""
        if self._handle is not None:
            with contextlib.suppress(OSError):
                self._handle.close()
            self._handle = None

    def event(self, record: dict[str, Any]) -> None:
        """Append one Engine record as one line, in a single write, flushed (a reader never sees two half lines)."""
        if self._handle is None:
            return
        self.events += 1
        try:
            line = json.dumps({"seq": self.events, "t": time.time(), "rec": record}, ensure_ascii=False,
                              separators=(",", ":"), allow_nan=False) + "\n"
            self._handle.write(line.encode("utf-8"))
            self._handle.flush()
        except (OSError, ValueError) as exc:
            self._fail(exc)

    def beat(self, now: float | None = None) -> bool:
        """Replace the heartbeat of the attempt; False when it could not be written."""
        if self.attempt is None:
            return False
        try:
            wc.write_json_atomic(self.folder / f"beat-{self.attempt}.json",
                                 {"t": time.time() if now is None else now, "wrapper_pid": os.getpid()})
            return True
        except (OSError, ValueError):
            return False

    def end(self, *, exit_code: int | None, run_dir: str, execution_outcome: str | None,
            run_manifest: dict[str, Any] | None = None, run_project_sha256: str | None = None,
            input_binding: str | None = None, finished_t: float | None = None, exit_code_known: bool = True) -> None:
        """Record the attempt's end. ``run_manifest`` is the identity of the run's manifest when this attempt wrote
        one (None when it left the run directory as it was): only that manifest is this attempt's result.
        ``run_project_sha256``: the sha256 of the ``project.json`` that run holds; ``input_binding``: "exact" when it
        is the Engine's form of the registered bytes, "changed" when not (both None without a new manifest).
        ``finished_t``: when the run ended (default now; ``adopt`` gives the time its manifest was written).
        ``exit_code_known`` False: the process ended and its exit code is not known (a script's ``SystemExit`` before
        Python 3.12, ``provider.exit_code``); the end says so, with ``exit_code`` None, or ``provider.ERROR_EXIT`` when
        the last evaluation failed (the attempt then reads as failed)."""
        self.close()
        if self.attempt is None:
            return
        at, t = _stamp(finished_t)
        doc = {"schema": END_SCHEMA, "schema_version": SCHEMA_VERSION, "case_id": self.case_id,
               "version_id": self.version_id, "attempt": self.attempt, "exit_code": exit_code, "finished_at": at,
               "finished_t": t, "run_dir": run_dir, "execution_outcome": execution_outcome,
               "run_manifest": run_manifest, "run_project_sha256": run_project_sha256,
               "input_binding": input_binding, "events": self.events}
        if not exit_code_known:  # the code given is None, or ERROR_EXIT for a failed last evaluation
            doc.update(exit_code_known=False)
        try:
            wc.write_json_atomic(self.folder / f"end-{self.attempt}.json", doc)
        except (OSError, ValueError) as exc:
            self._fail(exc)


def amend_end(channel: str | Path, case_id: str, n: int, fields: dict[str, Any]) -> bool:
    """Add ``fields`` to attempt ``n``'s end record (atomic replace, under the case's lock); members the record
    already holds are kept as they are. False when there is no end record. Raises ``ChannelUnavailable`` or OSError
    when the channel cannot be locked or written."""
    folder = case_dir(channel, case_id)
    with _case_lock(folder):
        end = read_end(channel, case_id, n)
        if not isinstance(end, dict):
            return False
        added = {key: value for key, value in fields.items() if key not in end}
        if added:
            wc.write_json_atomic(folder / "attempts" / f"end-{n}.json", {**end, **added})
    return True


# --------------------------------------------------------------------------------------- the CLI documents

def _attempt_entry(channel: str | Path, case_key: str, n: int, doc: dict[str, Any] | None, end: dict[str, Any] | None,
                   beat: dict[str, Any] | None, *, now: float, host: str, **limits: Any) -> dict[str, Any]:
    status = attempt_status(doc, end, beat, now=now, host=host, **limits)
    doc, end_doc = doc or {}, end or {}
    run_dir = placed(end_doc.get("run_dir") or doc.get("run_dir"),
                     former_workspace(channel, case_key, n, doc, end_doc), channel)
    finished_t = _number(end_doc.get("finished_t"))
    started_t = _number(doc.get("started_t"))
    return {"attempt": n, "attempt_key": f"{case_key}/{n}", **status, "superseded": False,
            "version_id": doc.get("version_id") or end_doc.get("version_id"), "agent": doc.get("agent"),
            "session": _session_of(doc), "label": doc.get("label"), "started_at": doc.get("started_at"),
            "started_t": started_t if started_t is not None else _iso_t(doc.get("started_at")),
            "finished_at": end_doc.get("finished_at"),
            "finished_t": finished_t if finished_t is not None else _iso_t(end_doc.get("finished_at")),
            "beat_t": _number((beat or {}).get("t")), "exit_code": end_doc.get("exit_code"),
            **({"exit_code_known": False} if end_doc.get("exit_code_known") is False else {}),
            "execution_outcome": end_doc.get("execution_outcome"), "run_dir": run_dir,
            "run_manifest": end_doc.get("run_manifest"), "result": result_state(end, run_dir, doc),
            **_design_of(doc)}


def _design_of(doc: dict[str, Any] | None) -> dict[str, Any]:
    """The ``design``/``variant``/``solution`` a record names, when it names a valid design (``design_fields``)."""
    doc = doc or {}
    design, variant = doc.get("design"), doc.get("variant")
    if not valid_design(design):
        return {}
    return design_fields(design, variant if valid_design(variant) else None, solution_of(doc))


def solution_of(doc: dict[str, Any] | None) -> str | None:
    """The solution a record names: its ``solution``, else the ``variant`` of a record an earlier kit wrote for a
    bound working copy (a variant is a solution); None for a record that names no requirement or no solution."""
    doc = doc or {}
    if not valid_design(doc.get("design")):
        return None
    for key in ("solution", "variant"):
        if valid_design(doc.get(key)):
            return str(doc[key])
    return None


def _mark_superseded(entries: list[dict[str, Any]]) -> None:
    """A not-ended attempt with a later attempt of the same version is superseded (a retry replaced it)."""
    latest: dict[str, int] = {}
    for entry in entries:
        if entry["version_id"] is not None:
            latest[entry["version_id"]] = max(latest.get(entry["version_id"], 0), entry["attempt"])
    for entry in entries:
        entry["superseded"] = (entry["status"] in ("running", "lost") and entry["version_id"] is not None
                               and latest[entry["version_id"]] > entry["attempt"])


def case_attempts(channel: str | Path, case_key: str, *, now: float | None = None, host: str | None = None,
                  namespace: str | None = None, late_s: float | None = None,
                  lost_s: float | None = None) -> list[dict[str, Any]]:
    """Every attempt of a case (``case_id``) or legacy stream (``~<id>``) with its status (``attempt_status``,
    re-read before "lost") and ``superseded``, in attempt order. Attempts with neither a readable start document
    nor an end record are not there yet and left out."""
    now = time.time() if now is None else now
    host = socket.gethostname() if host is None else host
    limits = {"namespace": namespace, "late_s": late_s, "lost_s": lost_s}
    entries = []
    if case_key.startswith("~"):
        stream_id = case_key[1:]
        stream = legacy_stream(channel, stream_id)
        for n in legacy_attempt_numbers(channel, stream_id):
            end = legacy_end(channel, stream_id, n)
            legacy_doc = legacy_attempt(channel, stream_id, n, stream, end)
            entry = _attempt_entry(channel, case_key, n, legacy_doc, end, None, now=now, host=host, **limits)
            if entry["status"] == "lost" and (end := legacy_end(channel, stream_id, n)) is not None:
                entry = _attempt_entry(channel, case_key, n, legacy_doc, end, None, now=now, host=host, **limits)
            entries.append(entry)
        return entries
    for n in attempt_numbers(channel, case_key):
        doc, end = read_attempt(channel, case_key, n), read_end(channel, case_key, n)
        if doc is None and end is None:
            continue  # a claim being written, or files without their start: not there yet
        beat = read_beat(channel, case_key, n)
        entry = _attempt_entry(channel, case_key, n, doc, end, beat, now=now, host=host, **limits)
        if entry["status"] == "lost" and (end := read_end(channel, case_key, n)) is not None:
            entry = _attempt_entry(channel, case_key, n, doc, end, None, now=now, host=host, **limits)  # ended meanwhile
        entries.append(entry)
    _mark_superseded(entries)
    return entries


def _case_meta(channel: str | Path, case_key: str) -> dict[str, Any] | None:
    if case_key.startswith("~"):
        stream_id = case_key[1:]
        stream = legacy_stream(channel, stream_id)
        if stream is None and not legacy_attempt_numbers(channel, stream_id):
            return None
        stream = stream or {}
        created_at = stream.get("started_at")
        created_t = _iso_t(created_at)
        if created_t is None:
            with contextlib.suppress(OSError):
                created_t = (Path(channel) / LEGACY / stream_id).stat().st_mtime
        return {"case_key": case_key, "case_id": stream_id, "legacy": True,
                "title": stream.get("project_name") or stream.get("label") or stream_id, "created_at": created_at,
                "created_t": created_t, "created_by": stream.get("agent"), "created_session": None}
    doc = read_case(channel, case_key)
    if doc is None:
        return None
    return {"case_key": case_key, "case_id": case_key, "legacy": False, "title": doc.get("title"),
            "created_at": doc.get("created_at"), "created_t": _number(doc.get("created_t")),
            "created_by": doc.get("created_by"), "created_session": _session_of(doc, "created_session"),
            **_design_of(doc)}


def _agents(entries: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for entry in reversed(entries):
        if isinstance(entry["agent"], str) and entry["agent"] not in found:
            found.append(entry["agent"])
    return found


def _sessions(entries: list[dict[str, Any]]) -> list[str]:
    """The conversations that published a case's attempts, newest first (as ``_agents``)."""
    found: list[str] = []
    for entry in reversed(entries):
        if entry["session"] is not None and entry["session"] not in found:
            found.append(entry["session"])
    return found


def _brief(entry: dict[str, Any]) -> str:
    text = f"a{entry['attempt']} {entry['status']}"
    if entry["status"] in ("finished", "failed") and entry["exit_code"] is not None:
        text += f" {entry['exit_code']}"
    if entry.get("exit_code_known") is False:
        text += " (exit code unknown)"
    if entry["liveness"] == "late":
        text += " late"
    if entry["superseded"]:
        text += " superseded"
    if entry.get("result") in ("replaced", "other-input"):
        text += f" {entry['result']}"  # its run directory holds no result of this version
    return text


def case_tree(channel: str | Path, case_key: str, now: float | None = None) -> dict[str, Any] | None:
    """The document ``live case show`` prints, or None when the channel has no such case (``~<id>``: a legacy
    stream). A case that a team delivery closes to this session is refused (DELIVERY_DENIED). Versions in number
    order, each with its children and attempts; attempts of no known version (all of
    a legacy stream's) under ``unversioned_attempts``; ``tree`` draws the versions as text lines."""
    meta = _case_meta(channel, case_key)
    if meta is None:
        return None
    _require_open(channel, case_key)
    entries = case_attempts(channel, case_key, now=now)
    versions = {} if meta["legacy"] else read_versions(channel, case_key)
    current = None if meta["legacy"] else read_current(channel, case_key)
    current_id = current.get("version_id") if current and current.get("version_id") in versions else None
    rows: dict[str, dict[str, Any]] = {}
    for version_id, record in versions.items():
        rows[version_id] = {**record, "children": [], "attempts": []}
    for version_id, record in versions.items():
        if record.get("parent") in rows:
            rows[record["parent"]]["children"].append(version_id)
    unversioned: list[dict[str, Any]] = []
    for entry in entries:
        (rows[entry["version_id"]]["attempts"] if entry["version_id"] in rows else unversioned).append(entry)
    lines: list[str] = []
    # Pre-order with an explicit stack (a serial chain is as deep as it is long): roots and children pushed in
    # reverse, so they are drawn in number order.
    stack = [(vid, "", True, 0) for vid, row in reversed(rows.items()) if row.get("parent") not in rows]
    while stack:
        version_id, prefix, last, depth = stack.pop()
        row = rows[version_id]
        text = version_id + (f" {row['label']}" if row.get("label") else "")
        basis = row.get("parent_basis")
        text += f" · {basis}" if row.get("parent") is not None or basis == "unknown" else " · root"
        if row.get("registered_as") == "base":
            text += " · base"
        if row["attempts"]:
            text += " · " + ", ".join(_brief(entry) for entry in row["attempts"])
        if version_id == current_id:
            text += " · CURRENT"
        lines.append(text if depth == 0 else prefix + ("└─ " if last else "├─ ") + text)
        below = "" if depth == 0 else prefix + ("   " if last else "│  ")
        kids = row["children"]
        stack.extend((kids[i], below, i == len(kids) - 1, depth + 1) for i in range(len(kids) - 1, -1, -1))
    lines += [_brief(entry) for entry in unversioned]
    current_doc = None
    if current is not None and current_id is not None:
        current_doc = {"version_id": current_id, "number": versions[current_id]["number"],
                       "set_at": current.get("set_at"), "set_t": current.get("set_t"), "by": current.get("by"),
                       "reason": current.get("reason")}
    return {"channel": Path(channel).as_posix(),
            "case": {**meta, "current": current_doc, "versions": list(rows.values()),
                     "unversioned_attempts": unversioned},
            "tree": lines}


def newest_mtime(*folders: Path) -> float:
    """The newest modification time of the files in ``folders`` (not their subfolders' files); 0 when none reads."""
    latest = 0.0
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        latest = max(latest, entry.stat().st_mtime)
                    except OSError:
                        continue
        except OSError:
            continue
    return latest


def case_folders(channel: str | Path, case_key: str) -> tuple[Path, ...]:
    """The folders whose files date a case's activity (the retention rule): a case's own, its versions and attempts;
    a legacy stream's folder."""
    if case_key.startswith("~"):
        return (Path(channel) / LEGACY / case_key[1:],)
    folder = case_dir(channel, case_key)
    return folder, folder / "versions", folder / "attempts"


def case_list(channel: str | Path, now: float | None = None) -> dict[str, Any]:
    """The document ``live case list`` prints: every case and legacy stream, by creation time then key. ``archived``:
    no file of the case is newer than ``now - RETENTION_S`` (the viewer's rule, with now for its start). Cases that a team delivery
    closes to this session are left out."""
    from .access import Access

    now = time.time() if now is None else now
    access = Access(channel)
    keys = [case_id for case_id in list_case_ids(channel) if not access.case_closed(case_id)]
    keys += [f"~{stream_id}" for stream_id in legacy_stream_ids(channel)]
    found = []
    for case_key in keys:
        meta = _case_meta(channel, case_key)
        if meta is None:
            continue
        entries = case_attempts(channel, case_key, now=now)
        versions = {} if meta["legacy"] else read_versions(channel, case_key)
        current = None if meta["legacy"] else read_current(channel, case_key)
        current_id = current.get("version_id") if current else None
        latest = entries[-1] if entries else None
        archived = newest_mtime(*case_folders(channel, case_key)) < now - RETENTION_S
        found.append({**meta, "archived": archived,
                      "current": ({"version_id": current_id, "number": versions[current_id]["number"]}
                                  if current_id in versions else None),
                      "versions": len(versions), "attempts": len(entries),
                      "running": sum(entry["status"] == "running" for entry in entries), "agents": _agents(entries),
                      "sessions": _sessions(entries),
                      "latest": None if latest is None else {
                          key: latest[key] for key in ("attempt", "version_id", "status", "started_at",
                                                       "finished_at", "result")}})
    found.sort(key=lambda item: (item["created_t"] if item["created_t"] is not None else float("inf"),
                                 item["case_key"]))
    return {"channel": Path(channel).as_posix(), "cases": found}
