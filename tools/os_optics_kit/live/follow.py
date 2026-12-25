"""The viewer's reader of a live channel: every design case, its versions and all of its attempts at once.

    CHANNEL/designs/<case_id>/case.json, current.json, versions/<id>.json   re-read when their stat changes
    CHANNEL/designs/<case_id>/attempts/<n>.json, events-<n>.jsonl, beat-<n>.json, end-<n>.json
    CHANNEL/streams/<stream_id>/...                                       earlier kits' streams, case ``~<id>``

``ChannelFollower.poll()`` (0.1 s) returns what changed since the last call, in order:

``{"kind": "case", "case_key", "new": bool}`` a case appeared, or its case.json, current.json or versions changed
(the case's documents are on ``follower.cases[case_key]``);
``{"kind": "attempt", "case_key", "attempt", "counters"}`` an attempt appeared (its start document is on the attempt's
tail; the counters as they are before any of its records, which follow as their own events);
``{"kind": "progress", "case_key", "attempt", "seq", "t", "rec", "counters"}`` one accepted record, in seq order;
``{"kind": "gap", "case_key", "attempt", "missing_from", "missing_to", "counters"}`` before the record after a jump;
``{"kind": "end", "case_key", "attempt", "end", "counters"}`` after the attempt's last record.

Every attempt without an end record is tailed, so several attempts of one case (parallel branches, retries) run at
once, each in its own order: attempt, progress..., end. The tolerance rules of the first channel reader hold: a
trailing line without a newline waits for the next poll, a complete line that is not JSON or lacks seq/rec is counted
as malformed and skipped, a seq not above the last one is a duplicate and ignored, a document that does not parse is
ignored until it does, and a folder that vanishes is tolerated. Heartbeats are read (stat-gated) by ``read_beats``,
which the hub calls about once a second for its liveness check. Not thread-safe: one thread polls. Standard library
only; nothing here writes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any, TypeGuard

from .channel import END_SCHEMA, STREAM_SCHEMA as LEGACY_STREAM_SCHEMA
from .registry import (ATTEMPT_SCHEMA, CASE_SCHEMA, DESIGNS as DESIGNS_DIR, LATE_S, LEGACY as LEGACY_DIR, LOST_S,
                       VERSION_SCHEMA, attempt_status, case_folders, legacy_attempt, newest_mtime, valid_id,
                       valid_version_id)

__all__ = ["AttemptTail", "CaseTail", "ChannelFollower", "attempt_liveness", "end_status", "epoch", "valid_case_key",
           "valid_id"]

_NUMBER = r"([1-9][0-9]{0,8})"
_ATTEMPT_NAME = re.compile(_NUMBER + r"\.json")
_EVENTS_NAME = re.compile(r"events-" + _NUMBER + r"\.jsonl")
_END_NAME = re.compile(r"end-" + _NUMBER + r"\.json")
_VERSION_NAME = re.compile(r"([a-z0-9][a-z0-9._-]{0,63})\.json")
#: Versions are re-listed at least this often even when the folder's stat looks unchanged (coarse folder times).
VERSIONS_RELIST_S = 1.0


def valid_case_key(value: object) -> bool:
    """``<case_id>`` of a case this kit writes, ``~<stream_id>`` of an earlier kit's stream."""
    if not isinstance(value, str):
        return False
    return valid_id(value[1:]) if value.startswith("~") else valid_id(value)


def _no_constants(name: str) -> Any:
    # NaN and Infinity are not JSON; a record holding them could not be passed on to a browser.
    raise ValueError(f"non-JSON constant {name}")


def _loads(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"), parse_constant=_no_constants)


def read_json(path: Path) -> Any:
    """The parsed file, or None while it is missing, half-written or not JSON."""
    try:
        return _loads(path.read_bytes())
    except (OSError, ValueError):
        return None


def _stat_key(path: Path) -> tuple[int, int, int] | None:
    """What tells a changed file: its identity (a replaced file is a new one, also within the same tick of the file
    clock, which on Windows is often 15.6 ms), time and size."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def _listdir(path: Path) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def epoch(iso: Any) -> float | None:
    """Epoch seconds of an ISO time the kit wrote (``...Z``), or None."""
    if not isinstance(iso, str):
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass
class AttemptTail:
    """Reader state of one attempt: its start document and how far its events file was read."""

    case_key: str
    n: int
    doc: dict[str, Any]
    events_path: Path
    end_path: Path
    beat_path: Path | None  # None for an earlier kit's stream (no heartbeat)
    offset: int = 0
    last_seq: int = 0
    events: int = 0
    gaps: int = 0
    malformed: int = 0
    end: dict[str, Any] | None = None
    end_stat: tuple[int, int, int] | None = None  # the end record's file as it was when read
    end_watch_until: float | None = None  # monotonic time before which a changed end record is read again
    beat: dict[str, Any] | None = None
    beat_stat: tuple[int, int, int] | None = None

    def counters(self) -> dict[str, int]:
        return {"events": self.events, "gaps": self.gaps, "malformed": self.malformed, "last_seq": self.last_seq}


@dataclass
class CaseTail:
    """Reader state of one case: its documents (as last read) and its attempts."""

    case_key: str
    folder: Path
    legacy: bool
    meta: dict[str, Any]  # case.json, or what an earlier kit's stream.json tells of the stream
    created_t: float
    order: int = 0
    current: dict[str, Any] | None = None
    versions: dict[str, dict[str, Any]] = field(default_factory=dict)
    attempts: dict[int, AttemptTail] = field(default_factory=dict)
    latest_mtime: float = 0.0  # newest file time seen at discovery (the hub's retention rule)
    stats: dict[str, Any] = field(default_factory=dict)
    skipped: dict[str, tuple[int, int, int] | None] = field(default_factory=dict)  # names that are not version records
    versions_listed: float = 0.0

    @property
    def case_id(self) -> str:
        return self.case_key[1:] if self.legacy else self.case_key


def _valid_case_doc(doc: Any, case_id: str) -> bool:
    return isinstance(doc, dict) and doc.get("schema") == CASE_SCHEMA and doc.get("case_id") == case_id


def _valid_attempt_doc(doc: Any, case_id: str, n: int) -> bool:
    return (isinstance(doc, dict) and doc.get("schema") == ATTEMPT_SCHEMA and doc.get("case_id") == case_id
            and doc.get("attempt") == n and _is_int(n))


def _valid_end(doc: Any, n: int) -> bool:
    return isinstance(doc, dict) and doc.get("schema") == END_SCHEMA and doc.get("attempt") == n


def _valid_stream_doc(doc: Any, stream_id: str) -> bool:
    return (isinstance(doc, dict) and doc.get("schema") == LEGACY_STREAM_SCHEMA and doc.get("stream_id") == stream_id
            and _is_int(doc.get("attempt")) and doc["attempt"] >= 1)


def _first_t(path: Path) -> float | None:
    """The time of the first record of an events file, or None."""
    try:
        with open(path, "rb") as handle:
            line = handle.readline(1 << 20)
    except OSError:
        return None
    if not line.endswith(b"\n"):
        return None
    try:
        record = _loads(line)
    except ValueError:
        return None
    return _number(record.get("t")) if isinstance(record, dict) else None


class ChannelFollower:
    """Tails every case of a channel (see the module documentation)."""

    def __init__(self, channel: str | Path) -> None:
        self.channel = Path(channel)
        self.cases: dict[str, CaseTail] = {}
        self._order = 0

    # -- discovery -------------------------------------------------------------------------------------------------

    def poll(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        fresh: list[CaseTail] = []
        designs = self.channel / DESIGNS_DIR
        for name in sorted(_listdir(designs)):
            if not valid_id(name):
                continue
            tail = self.cases.get(name)
            if tail is None:
                found = self._discover_case(name, designs / name)
                if found is not None:
                    fresh.append(found)
                continue
            self._poll_case(tail, out)
        legacy = self.channel / LEGACY_DIR
        for name in sorted(_listdir(legacy)):
            if not valid_id(name):
                continue
            tail = self.cases.get("~" + name)
            if tail is None:
                found = self._discover_legacy(name, legacy / name)
                if found is not None:
                    fresh.append(found)
                continue
            self._poll_legacy(tail, out)
        # Cases found in one poll (a viewer started after the runs) are listed in the order they were created.
        for tail in sorted(fresh, key=lambda c: (c.created_t, c.case_key)):
            self._order += 1
            tail.order = self._order
            self.cases[tail.case_key] = tail
            out.append({"kind": "case", "case_key": tail.case_key, "new": True})
            if tail.legacy:
                self._poll_legacy(tail, out)
            else:
                self._poll_case(tail, out)
        return out

    def _discover_case(self, case_id: str, folder: Path) -> CaseTail | None:
        stat = _stat_key(folder / "case.json")
        doc = read_json(folder / "case.json")
        if not _valid_case_doc(doc, case_id):
            return None  # not written yet (or half-written): the next poll looks again
        created = _number(doc.get("created_t")) or epoch(doc.get("created_at")) or 0.0
        tail = CaseTail(case_id, folder, False, doc, created,
                        latest_mtime=newest_mtime(*case_folders(self.channel, case_id)))
        tail.stats["case"] = stat
        return tail

    def _discover_legacy(self, stream_id: str, folder: Path) -> CaseTail | None:
        stat = _stat_key(folder / "stream.json")
        doc = read_json(folder / "stream.json")
        if not _valid_stream_doc(doc, stream_id):
            return None
        numbers = self._legacy_numbers(folder)
        first = min(numbers, default=doc["attempt"])
        created = (_first_t(folder / f"events-{first}.jsonl") if first != doc["attempt"] else None)
        created = created or epoch(doc.get("started_at")) or 0.0
        tail = CaseTail("~" + stream_id, folder, True, doc, created,
                        latest_mtime=newest_mtime(*case_folders(self.channel, "~" + stream_id)))
        tail.stats["stream"] = stat
        return tail

    @staticmethod
    def _legacy_numbers(folder: Path) -> set[int]:
        found: set[int] = set()
        for name in _listdir(folder):
            match = _EVENTS_NAME.fullmatch(name) or _END_NAME.fullmatch(name)
            if match:
                found.add(int(match.group(1)))
        return found

    # -- one case --------------------------------------------------------------------------------------------------

    def _changed(self, tail: CaseTail, key: str, path: Path) -> tuple[bool, tuple[int, int, int] | None]:
        stat = _stat_key(path)
        return stat != tail.stats.get(key, ...), stat

    def _poll_case(self, tail: CaseTail, out: list[dict[str, Any]]) -> None:
        changed = False
        moved, stat = self._changed(tail, "case", tail.folder / "case.json")
        if moved:
            doc = read_json(tail.folder / "case.json")
            if _valid_case_doc(doc, tail.case_id):
                tail.stats["case"] = stat
                if doc != tail.meta:
                    tail.meta, changed = doc, True
        moved, stat = self._changed(tail, "current", tail.folder / "current.json")
        if moved:
            doc = read_json(tail.folder / "current.json")
            if doc is None and stat is not None:
                pass  # half-written: read again next time
            else:
                tail.stats["current"] = stat
                doc = doc if isinstance(doc, dict) and doc.get("case_id") == tail.case_id else None
                if doc != tail.current:
                    tail.current, changed = doc, True
        changed = self._poll_versions(tail) or changed
        if changed:
            out.append({"kind": "case", "case_key": tail.case_key, "new": False})
        attempts_dir = tail.folder / "attempts"
        new: list[int] = []
        for name in _listdir(attempts_dir):
            match = _ATTEMPT_NAME.fullmatch(name)
            if match and int(match.group(1)) not in tail.attempts:
                new.append(int(match.group(1)))
        for n in sorted(new):
            doc = read_json(attempts_dir / f"{n}.json")
            if not _valid_attempt_doc(doc, tail.case_id, n):
                continue  # an exclusive create still being written: not there yet
            att = AttemptTail(tail.case_key, n, doc, attempts_dir / f"events-{n}.jsonl",
                              attempts_dir / f"end-{n}.json", attempts_dir / f"beat-{n}.json")
            self._read_beat(att)  # its liveness is judged at first sight: by its heartbeat, not its start time
            tail.attempts[n] = att
            out.append({"kind": "attempt", "case_key": tail.case_key, "attempt": n, "counters": att.counters()})
        for n in sorted(tail.attempts):
            self._read_attempt(tail.attempts[n], out)

    def _poll_versions(self, tail: CaseTail) -> bool:
        folder = tail.folder / "versions"
        moved, stat = self._changed(tail, "versions", folder)
        now = time.monotonic()
        if not moved and now - tail.versions_listed < VERSIONS_RELIST_S:
            return False
        tail.stats["versions"], tail.versions_listed = stat, now
        changed = False
        for name in sorted(_listdir(folder)):
            match = _VERSION_NAME.fullmatch(name)
            # <id>.project.json is a Project copy, never a record (registry._version_ids_on_disk lists the same ids)
            if not match or not valid_version_id(match.group(1)) or match.group(1) in tail.versions:
                continue
            if name in tail.skipped and tail.skipped[name] == _stat_key(folder / name):
                continue  # a Project copy (or another file) already found not to be a version record
            doc = read_json(folder / name)
            if (isinstance(doc, dict) and doc.get("schema") == VERSION_SCHEMA and doc.get("case_id") == tail.case_id
                    and doc.get("version_id") == match.group(1)):
                # Copy on write: the hub lists a case's versions from other threads while this one polls.
                tail.versions = {**tail.versions, match.group(1): doc}
                tail.skipped.pop(name, None)
                changed = True
            elif doc is not None:
                tail.skipped[name] = _stat_key(folder / name)
        return changed

    def _poll_legacy(self, tail: CaseTail, out: list[dict[str, Any]]) -> None:
        stream_id = tail.case_id
        moved, stat = self._changed(tail, "stream", tail.folder / "stream.json")
        if moved:
            doc = read_json(tail.folder / "stream.json")
            if _valid_stream_doc(doc, stream_id):
                tail.stats["stream"] = stat
                if doc != tail.meta:
                    tail.meta = doc
                    out.append({"kind": "case", "case_key": tail.case_key, "new": False})
        newest = tail.meta.get("attempt") if _is_int(tail.meta.get("attempt")) else None
        numbers = self._legacy_numbers(tail.folder) | ({newest} if newest is not None else set())
        for n in sorted(numbers - set(tail.attempts)):
            end_path = tail.folder / f"end-{n}.json"
            if n == newest:
                doc = tail.meta
            else:
                end = read_json(end_path)
                if not _valid_end(end, n) and newest is not None and n > newest:
                    continue  # its stream.json is being written: it will carry the attempt's document
                # What is known of an earlier attempt (stream.json held only the newest): the stream's own facts
                # and its end record's run directory (registry.legacy_attempt, as ``live case show`` lists it), and
                # the time of its first record. No Project digest: its run is verified against the run's own copy.
                doc = {**legacy_attempt(self.channel, stream_id, n, stream=tail.meta,
                                        end=end if _valid_end(end, n) else {}),
                       "started_t": _first_t(tail.folder / f"events-{n}.jsonl")}
            att = AttemptTail(tail.case_key, n, doc, tail.folder / f"events-{n}.jsonl", end_path, None)
            tail.attempts[n] = att
            out.append({"kind": "attempt", "case_key": tail.case_key, "attempt": n, "counters": att.counters()})
        for n in sorted(tail.attempts):
            self._read_attempt(tail.attempts[n], out)

    # -- one attempt -----------------------------------------------------------------------------------------------

    def _read_attempt(self, att: AttemptTail, out: list[dict[str, Any]]) -> None:
        if att.end is not None:
            return
        # The end record is written after the last event, so one seen before reading the events follows all of them.
        stat = _stat_key(att.end_path)
        end = read_json(att.end_path)
        end = end if _valid_end(end, att.n) else None
        self._read_events(att, out)
        if end is not None:
            att.end, att.end_stat = end, stat
            out.append({"kind": "end", "case_key": att.case_key, "attempt": att.n, "end": end,
                        "counters": att.counters()})

    def refresh_ends(self, window_s: float) -> list[tuple[str, int, dict[str, Any]]]:
        """``[(case_key, attempt, end record)]`` of the ended attempts whose end record changed on disk since it was
        read: the commit of an attempt's run writes the node's id there (``node_id``), after the end. Only an end
        record written less than ``window_s`` ago is looked at (one stat each), and only until it links a node, so
        a channel's history costs nothing. The new record is the tail's from then on."""
        now, wall = time.monotonic(), time.time()
        found: list[tuple[str, int, dict[str, Any]]] = []
        for tail in self.cases.values():
            if tail.legacy:
                continue
            for att in tail.attempts.values():
                if att.end is None or isinstance(att.end.get("node_id"), str):
                    continue
                if att.end_watch_until is None:  # first look: how long it stays watched, from when it was written
                    written = att.end_stat[1] / 1e9 if att.end_stat is not None else wall  # (identity, time, size)
                    att.end_watch_until = now + max(0.0, window_s - max(0.0, wall - written))
                if now >= att.end_watch_until:
                    continue
                stat = _stat_key(att.end_path)
                if stat is None or stat == att.end_stat:
                    continue
                end = read_json(att.end_path)
                if not _valid_end(end, att.n):
                    continue  # being replaced: read again next time
                att.end_stat = stat
                # a change of the file restarts the watch (a note was added; the node's link may still follow)
                att.end_watch_until = now + window_s
                if end != att.end:
                    att.end = end
                    found.append((att.case_key, att.n, end))
        return found

    def reread_end(self, case_key: str, n: int) -> dict[str, Any] | None:
        """The attempt's end record as it is on disk now (read before publishing an attempt as lost); the next poll
        passes it on in order."""
        tail = self.cases.get(case_key)
        att = tail.attempts.get(n) if tail is not None else None
        if att is None:
            return None
        if att.end is not None:
            return att.end
        end = read_json(att.end_path)
        return end if _valid_end(end, n) else None

    def read_beats(self) -> None:
        """Re-read the heartbeat of every attempt without an end record whose beat file's stat changed."""
        for tail in self.cases.values():
            for att in tail.attempts.values():
                if att.end is None:
                    self._read_beat(att)

    @staticmethod
    def _read_beat(att: AttemptTail) -> None:
        if att.beat_path is None:
            return
        stat = _stat_key(att.beat_path)
        if stat is None or stat == att.beat_stat:
            return
        beat = read_json(att.beat_path)
        if isinstance(beat, dict) and _number(beat.get("t")) is not None:
            att.beat, att.beat_stat = beat, stat  # one assignment each: readers on other threads see either beat

    @staticmethod
    def _read_events(att: AttemptTail, out: list[dict[str, Any]]) -> None:
        try:
            with open(att.events_path, "rb") as handle:
                handle.seek(att.offset)
                data = handle.read()
        except OSError:
            return
        cut = data.rfind(b"\n")
        if cut < 0:
            return  # only a partial line so far: read it again, whole, next time
        att.offset += cut + 1
        base = {"case_key": att.case_key, "attempt": att.n}
        for raw in data[:cut].split(b"\n"):
            if not raw.strip():
                continue
            try:
                line = _loads(raw)
            except ValueError:
                line = None
            seq = line.get("seq") if isinstance(line, dict) else None
            if not isinstance(line, dict) or not _is_int(seq) or not isinstance(line.get("rec"), dict):
                att.malformed += 1
                continue
            if seq <= att.last_seq:
                continue
            if seq > att.last_seq + 1:
                att.gaps += 1
                out.append({"kind": "gap", **base, "missing_from": att.last_seq + 1, "missing_to": seq - 1,
                            "counters": att.counters()})
            att.last_seq = seq
            att.events += 1
            out.append({"kind": "progress", **base, "seq": seq, "t": _number(line.get("t")), "rec": line["rec"],
                        "counters": att.counters()})


# -- liveness ----------------------------------------------------------------------------------------------------------

FINISHED_EXIT_CODES = (0, 1, 2, 3)
CANCELLED_EXIT_CODE = 130


def end_status(end: dict[str, Any]) -> str:
    return attempt_status(None, end, None, now=0.0)["status"]


def attempt_liveness(doc: dict[str, Any], end: dict[str, Any] | None, beat: dict[str, Any] | None, *, now: float,
                     host: str, namespace: str | None = None, lost_s: float = LOST_S) -> dict[str, Any]:
    """``registry.attempt_status`` (the one liveness rule of the CLI and the viewer) with the hub's ``lost_s``: late
    after min(LATE_S, lost_s), lost after lost_s. Callers re-read the end record before publishing "lost"."""
    return attempt_status(doc, end, beat, now=now, host=host, namespace=namespace, late_s=min(LATE_S, lost_s),
                          lost_s=lost_s)
