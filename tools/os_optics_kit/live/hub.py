"""The viewer side of live mode: follows a channel and turns it into ``live`` messages for the SSE clients.

One hub thread polls the channel (0.1 s, ``follow.ChannelFollower``) and passes every progress record on at once, in
order, never coalesced. A channel holds design cases; a case holds versions and attempts (``live run`` of a version),
and several attempts of one case can run at once (parallel branches, retries): each attempt is tracked on its own, so
no attempt ever overwrites another's progress, end, session or result.

Viewer sessions (``ViewerSession``) are per attempt and built on worker threads, so a slow build never delays progress:

- a geometry preview of its Project while an attempt runs (and is not lost);
- once it ended with exit code 0-3 and its run directory still holds the run it wrote of its own version's Project
  (``run_binding``), the session of its run, kept for the newest such attempt of each case and for attempts pinned
  through the attempt routes (``PIN_TTL_S``); a run of other Project content (``other-input``) is never a result:
  no run session, never verified, never the attempt a case shows, its routes serve its version's preview;
- every other ended attempt with a run manifest is verified once in the background (one worker, newest first): a
  session is built, its summary taken and the session closed, so every recorded result is verified again after a
  restart without keeping a session per result open;
- at most ``IDLE_SESSIONS`` other run sessions stay open (least recently used closed first), closed off the hub thread.

Each attempt, version and case carries the conversation that published it (``session``, ``sessions``,
``created_session``; None for older records and runs outside a conversation): the Live page embedded for one
conversation features that conversation's own cases and labels the others (live.js "scope"). Likewise the design a
host bound the publishing process to (``design``, ``variant`` of attempts and versions; ``design`` of a case: the one
that created it, ``designs``: those its attempts name; None for unscoped history): a page scoped to a design shows
that design's results as its own. And the solution of that requirement (``solution`` of an attempt and a version:
the one its record names, ``registry.solution_of``; of a case: the one its newest attempt that names one belongs to,
else the one that created it, ``solutions``: those its attempts name, newest first; None when unknown: records of
earlier kits, runs of no requirement, a requirement that had no solution yet).

A design-tree node linked to an attempt after it ended (``node_id`` written on its end record by the commit of its
run, a moment after the end for a run that is committed by itself) is passed on as an ``attempt`` message: end
records are read again for ``LINK_WATCH_S`` after they were written.

Liveness (heartbeat age, the wrapper's process) is re-evaluated about every second. A slow subscriber loses its oldest
messages (it sees the ``live_seq`` jump and re-reads the state); the channel, the hub and the run never wait on it.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import math
import os
from pathlib import Path
import queue
import re
import shlex
import socket
import subprocess
import threading
import time
from typing import Any

from ..interop import json_safe
from ..viewer.snapshot import TargetSpec
from ..viewer.watcher import ViewerSession
from . import scene_style
from .access import Access
from .channel import file_identity
from .follow import (CANCELLED_EXIT_CODE, FINISHED_EXIT_CODES, LOST_S, AttemptTail, CaseTail, ChannelFollower,
                     _stat_key, attempt_liveness, end_status, epoch, valid_case_key, valid_id)
from .provider import CommandTail
from .registry import (RETENTION_S, former_workspace, placed, process_namespace, run_binding, same_input, solution_of,
                       valid_design, valid_session, valid_version_id)
from .results import spot_diagrams, thinned

__all__ = ["CANCELLED_EXIT_CODE", "FINISHED_EXIT_CODES", "LiveHub", "compact_summary", "offer", "owns_run",
           "run_binding"]

LIVE_STATE_SCHEMA = "os-optics-kit.live.state"
LIVE_STATE_SCHEMA_VERSION = 2
SUBSCRIBER_QUEUE_SIZE = 512
# RETENTION_S (registry): a case with no file newer than this before the viewer started is archived: listed in the
# state, but no tab and no session, until it gets a new attempt.
#: An attempt requested through the attempt routes keeps (or gets) a session for this long after the last request.
PIN_TTL_S = 120.0
#: Run sessions of ended, unpinned attempts other than each case's newest result kept open (least recently used
#: closed first).
IDLE_SESSIONS = 10
LIVENESS_INTERVAL_S = 1.0
#: An ended attempt's end record is read again when it changes for this long after it was written (the commit of its
#: run links the node there).
LINK_WATCH_S = 600.0
#: Points per wavelength kept for a result's spot diagrams when it is verified in the background.
HISTORY_POINTS = 24
#: A background verification that met a transient read (a file being moved) is tried again this often, this many times.
VERIFY_RETRY_S = 2.0
VERIFY_TRIES = 3
#: A run session that still cannot be read this long after it first said why has its verdict (``not-current``). Its
#: files are still followed: a run that becomes readable after all is verified then.
SETTLE_S = 2.0
#: Environment variable of ``view --live``: the hub's ``lost_s`` (seconds, at least 5). A test knob.
LOST_S_ENV = "OS_OPTICS_KIT_LIVE_LOST_S"
_ATTEMPT_NUMBER = re.compile(r"[1-9][0-9]{0,8}")
_NODE_ID = re.compile(r"[0-9a-f]{64}")
#: Steps of a script's best-so-far line an attempt keeps (its first one and the newest).
BESTS_KEPT = 200
#: Commands (``live.provider`` records) the hub keeps, the newest, of the last ``RETENTION_S``.
COMMANDS_KEPT = 2000


def offer(sub: queue.Queue[Any], item: Any) -> None:
    """Put without waiting; a full queue drops its oldest item first."""
    while True:
        try:
            sub.put_nowait(item)
            return
        except queue.Full:
            try:
                sub.get_nowait()
            except queue.Empty:
                pass


def lost_s_from_env(default: float = LOST_S) -> float:
    """``OS_OPTICS_KIT_LIVE_LOST_S`` when it is a finite number of at least 5 seconds, else ``default``."""
    try:
        value = float(os.environ.get(LOST_S_ENV, ""))
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 5.0 else default


def _same_dir(a: Any, b: Any) -> bool:
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    try:
        return Path(a).resolve() == Path(b).resolve()
    except (OSError, ValueError):
        return False


def owns_run(end: dict[str, Any] | None, run_dir: Any) -> bool:
    """Whether the run directory still holds the manifest the attempt itself wrote (its end record's identity)."""
    manifest = (end or {}).get("run_manifest")
    if not isinstance(manifest, dict) or not isinstance(run_dir, str):
        return False
    return file_identity(Path(run_dir) / "manifest.json") == manifest


def _project_stat(run_dir: Any) -> tuple[int, int] | None:
    if not isinstance(run_dir, str):
        return None
    try:
        st = (Path(run_dir) / "project.json").stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _manifest_moved(end: dict[str, Any] | None, run_dir: Any) -> bool:
    """One stat: the run directory's manifest is no longer the one the attempt wrote (a new run moves a new manifest
    into place, which gives it a new time)."""
    manifest = (end or {}).get("run_manifest")
    if not isinstance(manifest, dict) or not isinstance(run_dir, str):
        return False
    try:
        st = (Path(run_dir) / "manifest.json").stat()
    except OSError:
        return True
    return (st.st_mtime_ns, st.st_size) != (manifest.get("mtime_ns"), manifest.get("size"))


def compact_summary(envelope: dict[str, Any], *, attempt_run_dir: str | None = None,
                    attempt_ended: bool = True, attempt_owns_run: bool = True) -> dict[str, Any] | None:
    """A short view of a session's snapshot for the broadcast page.

    ``is_current_result`` is the integrity rule: a computed run whose files verify, CURRENT against its Project,
    shown by the session while it is ok, from the attempt's own run directory, once that attempt has ended and while
    that directory holds the manifest the attempt wrote. A preview, a stale or historical run, a run of another
    attempt or of another process writing there, or a torn read is never the current result."""
    snap = envelope.get("snapshot") or envelope.get("last_valid_snapshot")
    if not isinstance(snap, dict):
        return None
    integrity = snap.get("integrity") or {}
    freshness = (snap.get("freshness") or {}).get("state")
    source = snap.get("source") or {}
    computed = snap.get("result_mode") == "computed_run"
    current = (computed and envelope.get("status") == "ok" and integrity.get("checked") is True
               and integrity.get("consistent") is True and freshness == "CURRENT" and attempt_ended
               and attempt_owns_run)
    if current and attempt_run_dir is not None:
        current = _same_dir(source.get("root_run_dir") or source.get("run_dir"), attempt_run_dir)
    ledger = snap.get("power_ledger") or {}
    scene = snap.get("scene") or {}
    execution = snap.get("execution") or {}
    return json_safe({
        "snapshot_id": snap.get("snapshot_id"),
        "revision": snap.get("revision"),
        "status": envelope.get("status"),
        "result_mode": snap.get("result_mode"),
        "is_computed_result": bool(snap.get("is_computed_result")),
        "is_current_result": bool(current),
        "freshness": freshness,
        "execution_outcome": execution.get("outcome"),
        # (the model, apart from the targets: a run may meet every target outside its scope, or leave quantities open)
        "engine_status": execution.get("engine_status"),
        "in_model_scope": execution.get("in_model_scope"),
        "requirement_outcome": (snap.get("target_summary") or {}).get("requirement_outcome"),
        "targets": [{"id": row.get("target_id"), "assessment": row.get("assessment"), "metric": row.get("metric"),
                     "unit": row.get("unit"), "value": row.get("value"), "bounds": row.get("bounds")}
                    for row in snap.get("targets") or [] if isinstance(row, dict)],
        "power": ({"input_W": ledger.get("total_input_W"), "conserved": ledger.get("conserved")}
                  if ledger.get("available") else None),
        "branch_count": scene.get("branch_count"),
        "drawable_ray_count": scene.get("drawable_ray_count"),
    })


def unfit_reasons(envelope: dict[str, Any]) -> list[str]:
    """Why a session's run is not a current result: the code of the error it reports, else the reasons its snapshot's
    freshness gives (``ENGINE_CHANGED``, ``PHYSICS_CHANGED``, ...)."""
    code = (envelope.get("error") or {}).get("code")
    if code:
        return [str(code)]
    snap = envelope.get("snapshot") or envelope.get("last_valid_snapshot") or {}
    return [str(reason) for reason in (snap.get("freshness") or {}).get("reasons") or []]


def replaced_reasons(run_dir: str | None) -> list[str]:
    """``["RUN_MISSING"]`` for a replaced attempt whose run directory holds no run at all (deleted, moved away): no
    other run took its place."""
    return [] if run_dir is not None and (Path(run_dir) / "manifest.json").is_file() else ["RUN_MISSING"]


def _command_line(args: list[str]) -> str:
    """``args`` as one line to paste into this machine's shell."""
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def _iso(t: float | None) -> str | None:
    if t is None:
        return None
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


@dataclass
class _Attempt:
    case_key: str
    n: int
    tail: AttemptTail
    counters: dict[str, int] = field(default_factory=dict)
    last: dict[str, Any] | None = None
    first_t: float | None = None
    last_t: float | None = None
    end: dict[str, Any] | None = None
    status: str = "running"
    liveness: str | None = "starting"
    lost_reason: str | None = None
    superseded: bool = False
    # none | pending | verified | not-current | replaced | other-input (its run directory holds a run of other
    # Project content than the attempt registered: a finished attempt without a result for its version)
    result_state: str = "none"
    # why it is not-current (``unfit_reasons``) or replaced (``replaced_reasons``), as codes; else empty
    result_reasons: list[str] = field(default_factory=list)
    settle_at: float | None = None  # when a run session that cannot be read has its verdict (monotonic s)
    summary: dict[str, Any] | None = None
    # its session
    session: ViewerSession | None = None
    sub: queue.Queue[Any] | None = None
    session_key: str | None = None
    session_kind: str | None = None  # "preview" | "run"
    token: int = 0  # increases with every session build requested for this attempt
    installed: int = 0  # token of the installed session (a build older than it is discarded)
    building: str | None = None  # kind of the build in flight
    unbuildable: set[str] = field(default_factory=set)  # kinds with no Project to show (not tried again)
    frozen: bool = False  # the attempt's result is on screen; its session no longer follows the run directory
    spots: list[dict[str, Any]] | None = None
    pinned_until: float = 0.0
    used: float = 0.0
    verifying: bool = False
    verify_tries: int = 0
    verify_after: float = 0.0
    legacy: bool = False  # an earlier kit's stream: its attempts are not bound to registered bytes
    channel: Path | None = None
    former: Path | None = None  # where its workspace lay when it was recorded (``registry.former_workspace``)
    bound_stat: tuple[int, int] | None = None  # the run's project.json (mtime_ns, size) when last bound
    # the session history (the page's strip): its events per second of the server's clock (start, records, end)
    secs: dict[int, int] = field(default_factory=dict)
    # a script's evaluations (live.provider): how many, the best so far, and each time the best improved
    evaluations: int = 0
    best: dict[str, Any] | None = None
    bests: list[dict[str, Any]] = field(default_factory=list)
    # whether the newest evaluation assessed its declared targets (``provider.assessed``; None: it declares none)
    targets_assessed: bool | None = None

    def count(self, t: float | None) -> None:
        """One event of this attempt at ``t`` (server epoch s; now when unknown) in its history."""
        second = int(t if t is not None else time.time())
        self.secs[second] = self.secs.get(second, 0) + 1

    def evaluated(self, rec: dict[str, Any], t: float | None) -> None:
        """An ``evaluated`` record of a script's attempt: its count and best; a new best is a step of its line."""
        from .provider import assessed

        count = rec.get("evaluations")
        if isinstance(count, int) and not isinstance(count, bool):
            self.evaluations = max(self.evaluations, count)
        self.targets_assessed = assessed(rec.get("targets"))
        best = rec.get("best")
        if not isinstance(best, dict) or assessed(best.get("targets")) is False:
            return  # (targets not assessed are no step of the line: an earlier kit's records may name one)
        if self.best is None or best.get("evaluation") != self.best.get("evaluation"):
            found = best.get("targets")
            targets: dict[str, Any] = found if isinstance(found, dict) else {}
            self.bests.append({"t": _float(best.get("t")) or t, "evaluation": best.get("evaluation"),
                               "met": targets.get("met"), "declared": targets.get("declared"),
                               "merit": _float(best.get("merit"))})
            if len(self.bests) > BESTS_KEPT:
                del self.bests[1:len(self.bests) - BESTS_KEPT + 1]  # the first step and the newest ones
        self.best = best

    @property
    def doc(self) -> dict[str, Any]:
        return self.tail.doc

    @property
    def bound_sha256(self) -> str | None:
        """The bytes this kit registered for the attempt (check (iii)); None for an earlier kit's attempt."""
        value = self.doc.get("project_sha256")
        return value if isinstance(value, str) and not self.legacy else None

    @property
    def bound_document(self) -> str | None:
        value = self.doc.get("document_sha256")
        return value if isinstance(value, str) and not self.legacy else None

    def binding(self) -> str:
        return run_binding(self.end, self.run_dir, self.bound_sha256, self.bound_document)

    @property
    def key(self) -> str:
        return f"{self.case_key}/{self.n}"

    @property
    def version_id(self) -> str | None:
        value = self.doc.get("version_id")
        return value if isinstance(value, str) else None

    @property
    def started_t(self) -> float | None:
        value = _float(self.doc.get("started_t"))
        return value if value is not None else epoch(self.doc.get("started_at"))

    @property
    def finished_t(self) -> float | None:
        if self.end is None:
            return None
        value = _float(self.end.get("finished_t"))
        return value if value is not None else epoch(self.end.get("finished_at"))

    @property
    def run_dir(self) -> str | None:
        value = self._placed(self.doc.get("run_dir") or (self.end or {}).get("run_dir"))
        return value if isinstance(value, str) else None

    @property
    def project(self) -> Any:
        return self._placed(self.doc.get("project"))

    def _placed(self, path: Any) -> Any:
        return placed(path, self.former, self.channel) if self.channel is not None else path

    def locate(self) -> None:
        """Find the recorded paths again where a moved workspace has them now."""
        if self.channel is not None:
            self.former = former_workspace(self.channel, self.case_key, self.n, self.doc, self.end)

    @property
    def node_id(self) -> str | None:
        """The design-tree node the attempt links (``node_id`` of its start record, else of its end record)."""
        for value in (self.doc.get("node_id"), (self.end or {}).get("node_id")):
            if isinstance(value, str) and _NODE_ID.fullmatch(value):
                return value
        return None

    @property
    def design(self) -> str | None:
        """The design the publishing process was bound to (None: unscoped)."""
        return _design(self.doc.get("design"))

    @property
    def solution(self) -> str | None:
        """The solution of its requirement the attempt belongs to (None: unknown, or no requirement): the one its
        start record names, else, for a run registered before its requirement had a solution, the one its node went
        to (``solution`` of its end record)."""
        found = solution_of(self.doc)
        if found is None and self.end is not None and self.design is not None:
            found = solution_of({"design": self.design, "solution": self.end.get("solution")})
        return found

    @property
    def running(self) -> bool:
        return self.end is None and self.status == "running"

    @property
    def has_run(self) -> bool:
        """Ended (exit 0-3) with a run it wrote, as far as known: not replaced, not found to fail verification."""
        return (self.end is not None and self.end.get("exit_code") in FINISHED_EXIT_CODES
                and self.result_state in ("pending", "verified"))

    def as_dict(self) -> dict[str, Any]:
        last = self.last or {}
        doc = self.doc
        return {
            "attempt_key": self.key,
            "attempt": self.n,
            "version_id": self.version_id,
            "label": doc.get("label"),
            "agent": doc.get("agent"),
            "session": _conversation(doc.get("session")),
            "design": self.design,
            "variant": _design(doc.get("variant")) if self.design else None,
            "solution": self.solution,
            "project": self.project,
            "run_dir": self.run_dir,
            "started_at": doc.get("started_at") or _iso(self.started_t),
            "started_t": self.started_t,
            "compute_budget": doc.get("compute_budget"),
            "wavelengths_nm": doc.get("wavelengths_nm") or [],
            "changes": doc.get("changes"),
            "engine_args": doc.get("engine_args") or [],
            # the Kit command an analysis attempt is (live.activity); None for a run
            "activity": doc.get("activity") if isinstance(doc.get("activity"), str) else None,
            "status": self.status,
            "liveness": self.liveness,
            "lost_reason": self.lost_reason,
            "superseded": self.superseded,
            "phase": last.get("phase"),
            "completed_phases": list(last.get("completed_phases") or []),
            "last": self.last,
            "counters": dict(self.counters),
            "first_t": self.first_t,
            "last_t": self.last_t,
            "beat_t": _float((self.tail.beat or {}).get("t")),
            "end": self.end,
            "finished_t": self.finished_t,
            "snapshot": self.summary,
            "result_state": self.result_state,
            "result_reasons": list(self.result_reasons),
            "node_id": self.node_id,
            "evaluations": self.evaluations,
            "best": self.best,
            "bests": list(self.bests),
            "targets_assessed": self.targets_assessed,
        }

    def flags(self) -> tuple[Any, ...]:
        """What an ``attempt`` message is sent for when it changes."""
        return self.status, self.liveness, self.lost_reason, self.superseded, self.result_state


@dataclass
class _Case:
    tail: CaseTail
    archived: bool = False
    attempts: dict[int, _Attempt] = field(default_factory=dict)
    emitted: dict[str, Any] | None = None
    style: dict[str, Any] | None = None  # scene_style.resolve: how the page draws it
    shown_project: tuple[str, Any] | None = None  # the version the style was read from, and its Project document

    @property
    def key(self) -> str:
        return self.tail.case_key

    def as_dict(self, *, with_attempts: bool = True) -> dict[str, Any]:
        tail = self.tail
        meta = tail.meta
        attempts = [self.attempts[n] for n in sorted(self.attempts)]
        agents: list[str] = []
        sessions: list[str] = []
        designs: list[str] = []
        solutions: list[str] = []
        for att in sorted(attempts, key=lambda a: (a.started_t or 0.0, a.n), reverse=True):
            if att.design is not None and att.design not in designs:
                designs.append(att.design)
            if att.solution is not None and att.solution not in solutions:
                solutions.append(att.solution)
            agent = att.doc.get("agent")
            if isinstance(agent, str) and agent not in agents:
                agents.append(agent)
            session = _conversation(att.doc.get("session"))
            if session is not None and session not in sessions:
                sessions.append(session)
        if tail.legacy:
            title = meta.get("project_name") or meta.get("label") or tail.case_id
            created_at = _iso(tail.created_t)
            if isinstance(meta.get("agent"), str) and meta["agent"] not in agents:
                agents.append(meta["agent"])
        else:
            title = meta.get("title") or tail.case_id
            created_at = meta.get("created_at")
            creator = meta.get("created_by")
            if isinstance(creator, str) and creator not in agents:
                agents.append(creator)
        versions_by_id = tail.versions  # replaced (never changed in place) by the follower
        children: dict[str, list[tuple[int, str]]] = {}
        for vid, record in versions_by_id.items():
            parent = record.get("parent")
            if isinstance(parent, str):
                children.setdefault(parent, []).append((_int(record.get("number")), vid))
        versions = []
        for vid, record in sorted(versions_by_id.items(), key=lambda item: (_int(item[1].get("number")), item[0])):
            versions.append({
                "version_id": vid, "number": record.get("number"), "parent": record.get("parent"),
                "parent_basis": record.get("parent_basis"), "label": record.get("label"),
                "agent": record.get("agent"), "session": _conversation(record.get("session")),
                "design": _design(record.get("design")),
                "variant": _design(record.get("variant")) if _design(record.get("design")) else None,
                "solution": solution_of(record),
                "created_at": record.get("created_at"),
                "created_t": record.get("created_t"), "project": record.get("project"),
                "document_sha256": record.get("document_sha256"),
                "children": [c for _n, c in sorted(children.get(vid, []))], "changes": record.get("changes"),
            })
        current = tail.current or {}
        out: dict[str, Any] = {
            "case_key": tail.case_key,
            "case_id": tail.case_id,
            "legacy": tail.legacy,
            "archived": self.archived,
            "title": title,
            "created_at": created_at,
            "created_t": tail.created_t,
            "order": tail.order,
            "agents": agents,
            "sessions": sessions,
            "created_session": None if tail.legacy else _conversation(meta.get("created_session")),
            "design": None if tail.legacy else _design(meta.get("design")),
            "designs": designs,
            "solution": solutions[0] if solutions else None if tail.legacy else solution_of(meta),
            "solutions": solutions,
            "scene_style": self.style,
            "current_version": current.get("version_id"),
            "current_set_at": current.get("set_at"),
            "versions": versions,
        }
        if with_attempts:
            out["attempts"] = [att.as_dict() for att in attempts]
        return out


def _command_doc(record: dict[str, Any]) -> dict[str, Any] | None:
    """What the page gets of a command record: its time, label, exit code and duration, and whose work it was."""
    t = _float(record.get("t"))
    if t is None:
        return None
    label = record.get("label")
    code = record.get("exit_code")
    return {"t": t, "label": label[:80] if isinstance(label, str) and label else "command",
            "exit_code": code if isinstance(code, int) and not isinstance(code, bool) else None,
            "duration_s": _float(record.get("duration_s")), "session": _conversation(record.get("session")),
            "agent": record.get("agent") if isinstance(record.get("agent"), str) else None,
            "design": _design(record.get("design")),
            "solution": solution_of(record)}


def _conversation(value: Any) -> str | None:
    """A recorded conversation id, else None (older records name none)."""
    return value if valid_session(value) else None


def _design(value: Any) -> str | None:
    """A recorded design id (or variant name), else None (unscoped records name none)."""
    return value if valid_design(value) else None


def _newest(attempts: list[_Attempt], key: Any) -> _Attempt | None:
    return max(attempts, key=key, default=None)


class LiveHub:
    """Follows ``channel_dir`` and publishes ``live`` messages; owns the per-attempt viewer sessions.

    ``lost_s``: seconds without a heartbeat after which a running attempt is lost (``OS_OPTICS_KIT_LIVE_LOST_S`` for
    ``view --live``); ``idle_sessions`` and ``pin_ttl_s`` as ``IDLE_SESSIONS`` and ``PIN_TTL_S``."""

    def __init__(self, channel_dir: str | Path, home_session: ViewerSession, *, poll_interval: float = 0.1,
                 stream_poll_interval: float = 0.4, lost_s: float = LOST_S, idle_sessions: int = IDLE_SESSIONS,
                 pin_ttl_s: float = PIN_TTL_S) -> None:
        self.channel = Path(channel_dir)
        self.home_session = home_session
        self.poll_interval = float(poll_interval)
        self.stream_poll_interval = float(stream_poll_interval)
        self.lost_s = float(lost_s)
        self.idle_sessions = int(idle_sessions)
        self.pin_ttl_s = float(pin_ttl_s)
        self.host = socket.gethostname()
        self.namespace = process_namespace()
        self._follower = ChannelFollower(self.channel)
        self._lock = threading.RLock()
        self._cases: dict[str, _Case] = {}
        self._access = Access(self.channel)
        self._withheld: set[str] = set()
        self._untold: set[str] = set()  # withheld when the last poll told the pages
        self._subscribers: set[queue.Queue[Any]] = set()
        self._live_seq = 0
        self._home_sub = home_session.state.subscribe()
        self._home_scene = compact_summary(home_session.state.envelope())
        self._home_style: dict[str, Any] | None = None
        self._home_summary = self._home_doc()
        self._home_key: tuple[Any, str] | None = None  # the design of the home scene, and what it was told from
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="os-optics-kit-live-session")
        self._closer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="os-optics-kit-live-close")
        self._verify_wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._verifier: threading.Thread | None = None
        self._closed = False
        self._started = time.time()
        self._liveness_at = 0.0
        self._commands: list[dict[str, Any]] = []
        self._command_tail = CommandTail(self.channel)

    # -- lifecycle ---------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self.poll_once()  # cases already in the channel are listed before the first page asks
        self._thread = threading.Thread(target=self._loop, name="os-optics-kit-live-hub", daemon=True)
        self._thread.start()
        self._verifier = threading.Thread(target=self._verify_loop, name="os-optics-kit-live-verify", daemon=True)
        self._verifier.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_interval):
            try:
                self.poll_once()
            except Exception:  # noqa: BLE001 - a bad poll must not end the broadcast; the next one retries
                continue

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            sessions = []
            for case in self._cases.values():
                for att in case.attempts.values():
                    if att.session is not None:
                        sessions.append(att.session)
                    att.session = att.sub = None
            subscribers = list(self._subscribers)
            self._subscribers.clear()
        self._stop.set()
        self._verify_wake.set()
        for thread in (self._thread, self._verifier):
            if thread is not None and thread.is_alive():
                thread.join(timeout=5.0)
        self._workers.shutdown(wait=True, cancel_futures=True)
        self._closer.shutdown(wait=True)
        for session in sessions:
            session.close()
        self.home_session.state.unsubscribe(self._home_sub)
        for sub in subscribers:
            offer(sub, None)

    # -- subscribers and queries ---------------------------------------------------------------------------------

    def subscribe(self, sub: queue.Queue[Any]) -> None:
        with self._lock:
            if self._closed:
                offer(sub, None)
            else:
                self._subscribers.add(sub)

    def unsubscribe(self, sub: queue.Queue[Any]) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def _shown_locked(self) -> list[_Case]:
        """The cases this viewer's session may see now (``live.access``): every reader of the hub goes through here."""
        self._withheld = self._access.closed_tails(self._follower.cases)
        return [case for case in self._cases.values() if case.key not in self._withheld]

    def _shown_case_locked(self, case_key: str) -> _Case | None:
        return next((case for case in self._shown_locked() if case.key == case_key), None)

    def state(self) -> dict[str, Any]:
        with self._lock:
            shown = self._shown_locked()
            hidden = {design for design in {doc["design"] for doc in self._commands}
                      if self._access.closed([{"design": design}])}
            return json_safe({
                "schema": LIVE_STATE_SCHEMA,
                "schema_version": LIVE_STATE_SCHEMA_VERSION,
                "live_seq": self._live_seq,
                "server_time": time.time(),
                "channel": self.channel.as_posix(),
                "home": self._home_summary,
                "cases": [case.as_dict() for case in sorted(shown, key=lambda c: c.tail.order)],
                "commands": [doc for doc in self._commands if doc["design"] not in hidden],
                "history": self._history_locked(shown),
            })

    def _history_locked(self, shown: list[_Case]) -> dict[str, Any]:
        """The session's events per second, each attempt's of the last ``RETENTION_S``: ``{"bin_s": 1, "series":
        {attempt_key: [second, count, gap, count, ...]}}``, the seconds of the server's clock ascending, each after
        the first as the gap from the one before (only the seconds with events). The commands count from
        ``commands``."""
        since = int(time.time() - RETENTION_S)
        series: dict[str, list[int]] = {}
        for case in shown:
            for att in case.attempts.values():
                flat: list[int] = []
                last = None
                for second in sorted(att.secs):
                    if second < since:
                        continue
                    flat += [second if last is None else second - last, att.secs[second]]
                    last = second
                if flat:
                    series[att.key] = flat
        return {"bin_s": 1, "series": series}

    def _poll_commands_locked(self) -> None:
        """New command records of the channel (``live.provider``): kept (the newest ``COMMANDS_KEPT`` of the last
        ``RETENTION_S``) and passed on as ``command`` messages."""
        records = self._command_tail.read()
        if not records:
            return
        since = time.time() - RETENTION_S
        for record in records:
            doc = _command_doc(record)
            if doc is None or doc["t"] < since:
                continue
            self._commands.append(doc)
            if not self._access.closed([doc]):
                self._emit_locked({"kind": "command", "command": doc})
        if len(self._commands) > COMMANDS_KEPT:
            del self._commands[:len(self._commands) - COMMANDS_KEPT]

    def case_doc(self, case_key: str) -> dict[str, Any] | None:
        """The case's CaseDoc (as in the state), or None for an unknown case."""
        if not valid_case_key(case_key):
            return None
        with self._lock:
            case = self._shown_case_locked(case_key)
            return json_safe(case.as_dict()) if case is not None else None

    def resolve(self, ref: str) -> tuple[str, int] | None:
        """``(case_key, attempt)`` named by ``ref``: an attempt key ``<case_key>/<n>``, a case key (its display attempt:
        the newest running, else the newest verified result, else the newest) or an earlier kit's stream id (the case
        with that id when present, else its ``~<id>`` case: after an upgrade both exist, and the case is the one being
        written). None when it names nothing."""
        if not isinstance(ref, str):
            return None
        with self._lock:
            if "/" in ref:
                case_key, _sep, number = ref.rpartition("/")
                if not valid_case_key(case_key) or not _ATTEMPT_NUMBER.fullmatch(number):
                    return None
                case = self._shown_case_locked(case_key)
                return (case_key, int(number)) if case is not None and int(number) in case.attempts else None
            if not valid_case_key(ref):
                return None
            case = self._shown_case_locked(ref)
            if case is None and valid_id(ref):
                case = self._shown_case_locked("~" + ref)
            if case is None:
                return None
            att = self._display_attempt(case)
            return (case.key, att.n) if att is not None else None

    def attempt_session(self, case_key: str, n: int, *, pin: bool = True
                        ) -> tuple[str, ViewerSession | None, str | None]:
        """``(found, session, session_key)`` of one attempt, ``found`` one of "ok", "CASE_NOT_FOUND",
        "ATTEMPT_NOT_FOUND", "PROJECT_UNAVAILABLE" (no Project of it is left to show: no session will come). A request
        pins the attempt for ``PIN_TTL_S``: it gets or keeps a session (built on a worker; None until then)."""
        if not valid_case_key(case_key):
            return "CASE_NOT_FOUND", None, None
        with self._lock:
            case = self._shown_case_locked(case_key)
            if case is None:
                return "CASE_NOT_FOUND", None, None
            att = case.attempts.get(n)
            if att is None:
                return "ATTEMPT_NOT_FOUND", None, None
            now = time.monotonic()
            att.used = now
            if pin:
                fresh = att.pinned_until < now
                att.pinned_until = now + self.pin_ttl_s
                if fresh and not self._closed:
                    self._plan_locked()  # build at once rather than at the next poll
            if (att.session is None and att.building is None
                    and self._wanted(case, att, None, time.monotonic()) in att.unbuildable):
                return "PROJECT_UNAVAILABLE", None, None
            return "ok", att.session, att.session_key

    def recompute(self, case_key: str, n: int) -> tuple[str, dict[str, Any] | None]:
        """``("ok", {"attempt_key", "command", "argv", "run_dir"})``: the ``live run`` command that runs the attempt's
        recorded Project again as a new attempt of its version, into a run directory of its own (the old record stays),
        and is refused (VERSION_CONFLICT) once the file holds other content than that version. ``command`` is that
        command as one line for this machine's shell; ``argv`` its arguments after ``os-optics-kit`` as a list (what a
        workbench that runs the recomputation with its own Kit passes, without a shell). Else
        ``(code, None)`` with CASE_NOT_FOUND, ATTEMPT_NOT_FOUND or PROJECT_UNAVAILABLE (its bytes are nowhere left).
        Nothing is started here: the page only shows the command."""
        if not valid_case_key(case_key):
            return "CASE_NOT_FOUND", None
        with self._lock:
            case = self._shown_case_locked(case_key)
            if case is None:
                return "CASE_NOT_FOUND", None
            att = case.attempts.get(n)
            if att is None:
                return "ATTEMPT_NOT_FOUND", None
            tail, run_dir = case.tail, att.run_dir
            path, sha = att.project, att.doc.get("project_sha256")
            copy = self._version_copy(tail, att.version_id)
            named = {other.run_dir for each in self._cases.values() for other in each.attempts.values()}
            version = ["--version", att.version_id] if att.version_id is not None and not tail.legacy else []
            keep = not tail.legacy and att.version_id != (tail.current or {}).get("version_id")
            engine_args = [arg for arg in att.doc.get("engine_args") or [] if isinstance(arg, str)]
        # The Project file itself while it holds the recorded bytes (its folder may hold files it names), else the
        # channel's copy of the version.
        project = copy if copy is not None and copy.is_file() else None
        if isinstance(path, str) and isinstance(sha, str) and _sha256_file(Path(path)) == sha:
            project = Path(path)
        if project is None or run_dir is None:
            return "PROJECT_UNAVAILABLE", None
        new, i = f"{run_dir}-recomputed", 2
        while new in named or os.path.lexists(new):
            new, i = f"{run_dir}-recomputed-{i}", i + 1
        command = ["os-optics-kit", "live", "run", str(project), "--out-dir", new, "--case", tail.case_id,
                   *version, "--channel", str(self.channel.resolve()), *(["--keep-current"] if keep else []),
                   *(["--", *engine_args] if engine_args else [])]
        return "ok", {"attempt_key": f"{case_key}/{n}", "command": _command_line(command), "argv": command[1:],
                      "run_dir": new}

    def version_project(self, case_key: str, version_id: str) -> tuple[str, bytes | None]:
        """``("ok", bytes)`` of the Project copy the channel holds for one version, else ``(code, None)`` with code
        CASE_NOT_FOUND, VERSION_NOT_FOUND or PROJECT_UNAVAILABLE."""
        if not valid_case_key(case_key):
            return "CASE_NOT_FOUND", None
        with self._lock:
            case = self._shown_case_locked(case_key)
            if case is None:
                return "CASE_NOT_FOUND", None
            path = self._version_copy(case.tail, version_id) if valid_version_id(version_id) else None
            if path is None or version_id not in case.tail.versions:
                return "VERSION_NOT_FOUND", None
        try:
            return "ok", path.read_bytes()
        except OSError:
            return "PROJECT_UNAVAILABLE", None

    def node_attempts(self, node_id: str) -> list[dict[str, Any]]:
        """The attempts that link design-tree node ``node_id`` (the viewer's tree source: run status and run
        directories to match), with what ``run_binding`` needs."""
        with self._lock:
            return [{"attempt_key": att.key, "case_key": att.case_key, "attempt": att.n, "status": att.status,
                     "design": att.design, "solution": att.solution, "result_state": att.result_state,
                     "run_dir": att.run_dir, "end": att.end,
                     "finished_t": att.finished_t, "bound_sha256": att.bound_sha256,
                     "bound_document": att.bound_document}
                    for case in self._shown_locked() for att in case.attempts.values() if att.node_id == node_id]

    def links(self) -> list[dict[str, Any]]:
        """Every attempt's owner and design-tree link: ``{"attempt_key", "session", "design", "solution",
        "node_id"}`` (the tree source's conversation scope: the nodes a conversation's attempts link)."""
        with self._lock:
            return [{"attempt_key": att.key, "session": _conversation(att.doc.get("session")), "design": att.design,
                     "solution": att.solution, "node_id": att.node_id}
                    for case in self._shown_locked() for att in case.attempts.values()]

    def sessions(self) -> list[ViewerSession]:
        with self._lock:
            return [att.session for case in self._shown_locked() for att in case.attempts.values()
                    if att.session is not None]

    # -- polling ---------------------------------------------------------------------------------------------------

    def poll_once(self) -> None:
        events = self._follower.poll()
        with self._lock:
            if self._closed:
                return
            self._shown_locked()
            opened, self._untold = self._untold - self._withheld, self._withheld
            for event in events:
                self._apply_locked(event)
            for case_key in opened:  # the session got a post: the page has not heard of these yet
                if (case := self._cases.get(case_key)) is not None:
                    case.emitted = None
                    self._emit_case_locked(case)
                    for att in case.attempts.values():
                        self._emit_attempt_locked(att)
            self._poll_commands_locked()
            # A malformed line is counted without a message: the state shows the reader's count at once.
            for case in self._cases.values():
                for att in case.attempts.values():
                    if att.end is None:
                        att.counters = att.tail.counters()
        now = time.monotonic()
        if now - self._liveness_at >= LIVENESS_INTERVAL_S:
            self._liveness_at = now
            self._follower.read_beats()
            relinked = self._follower.refresh_ends(LINK_WATCH_S)
            home_style = self._restyle_home()
            with self._lock:
                self._home_style = home_style
                for case in self._cases.values():
                    if not self._closed and self._style_locked(case) != case.style:
                        self._emit_case_locked(case)
                for case_key, n, end in relinked:  # a node was linked to an ended attempt (or a note added)
                    found = self._attempt(case_key, n)
                    if found is not None and found.end is not None and not self._closed:
                        found.end = end
                        self._emit_attempt_locked(found)
                recorded = [(att, att.end, att.run_dir, (att.bound_sha256, att.bound_document), att.bound_stat,
                             att.result_state)
                            for case in self._cases.values() for att in case.attempts.values()
                            if att.end is not None
                            and att.result_state in ("pending", "verified", "not-current", "other-input")]
            # Stats, unlocked: a new manifest replaces the result; a project.json changed under an unchanged
            # manifest is bound again (it may now be a run of other content).
            moved: list[_Attempt] = []
            rebound: list[tuple[_Attempt, tuple[int, int] | None, str]] = []
            for att, end, run_dir, bound, stat, state in recorded:
                if _manifest_moved(end, run_dir):
                    moved.append(att)
                elif state != "other-input" and _project_stat(run_dir) != stat:
                    now_stat = _project_stat(run_dir)
                    rebound.append((att, now_stat, run_binding(end, run_dir, *bound)))
            with self._lock:
                if self._closed:
                    return
                for att in moved:
                    self._replaced_locked(att)
                for att, now_stat, binding in rebound:
                    att.bound_stat = now_stat
                    if binding == "other-input":
                        self._other_input_locked(att)
                    elif binding != "own":
                        self._replaced_locked(att)
                self._liveness_locked()
        with self._lock:
            if self._closed:
                return
            self._drain_sessions_locked()
            self._plan_locked()

    def _emit_locked(self, message: dict[str, Any]) -> None:
        if message.get("case_key") in self._withheld:
            return
        self._live_seq += 1
        if not self._subscribers:
            return
        payload = json_safe({"live_seq": self._live_seq, "server_time": time.time(), **message})
        for sub in list(self._subscribers):
            offer(sub, ("live", payload))

    def _home_doc(self) -> dict[str, Any] | None:
        return self._home_scene and {**self._home_scene, "scene_style": self._home_style}

    def _style_locked(self, case: _Case) -> dict[str, Any]:
        """How the page draws the case (``live.scene_style``), judged by its current version."""
        tail = case.tail
        meta = {**tail.meta, "title": tail.meta.get("title") or tail.meta.get("project_name")}
        version = (tail.current or {}).get("version_id")
        if version is not None and (case.shown_project is None or case.shown_project[0] != version):
            project = scene_style.read_project(self._version_copy(tail, version))
            case.shown_project = None if project is None else (version, project)
        setting = scene_style.read_setting(self.channel, *scene_style.case_keys(case.key, meta, tail.versions))
        return scene_style.resolve(setting, case.shown_project and case.shown_project[1],
                                   scene_style.purpose_of(self.channel, meta))

    def _restyle_home(self) -> dict[str, Any] | None:
        """The style of the scene of the PATH the viewer was given; None when that has no scene."""
        if self._home_scene is None:
            return None
        path = self.home_session.spec.input_path
        told = (_stat_key(scene_style.project_file(path)),
                sum(len(tail.versions) for tail in self._follower.cases.values()))
        try:
            if self._home_key is None or self._home_key[0] != told:
                self._home_key = told, scene_style.design_key(self.channel, path)
            return scene_style.describe(self.channel, self._home_key[1], path)
        except Exception:  # noqa: BLE001 - a design that cannot be told is drawn as any unconfigured one
            return None

    def _emit_case_locked(self, case: _Case) -> None:
        case.style = self._style_locked(case)
        doc = case.as_dict(with_attempts=False)
        if doc != case.emitted:
            case.emitted = doc
            self._emit_locked({"kind": "case", "case_key": case.key, "case": doc})

    def _emit_attempt_locked(self, att: _Attempt) -> None:
        self._emit_locked({"kind": "attempt", "case_key": att.case_key, "attempt": att.n, "data": att.as_dict()})

    def _apply_locked(self, event: dict[str, Any]) -> None:
        kind, case_key = event["kind"], event["case_key"]
        tail = self._follower.cases.get(case_key)
        if kind == "case":
            if tail is None:
                return
            case = self._cases.get(case_key)
            if case is None:
                case = _Case(tail, archived=tail.latest_mtime < self._started - RETENTION_S)
                self._cases[case_key] = case
            self._emit_case_locked(case)
            return
        case = self._cases.get(case_key)
        if case is None or tail is None:
            return
        n = event["attempt"]
        if kind == "attempt":
            att_tail = tail.attempts.get(n)
            if att_tail is None or n in case.attempts:
                return
            # The counters as they were when the attempt appeared: its records follow as their own messages, so the
            # attempt message never counts a record the page has not been sent yet.
            att = _Attempt(case_key, n, att_tail, counters=dict(event.get("counters") or {}), used=time.monotonic(),
                           legacy=tail.legacy, channel=self.channel)
            att.locate()
            case.attempts[n] = att
            started = att.started_t
            if case.archived and started is not None and started >= self._started - RETENTION_S:
                case.archived = False  # new activity brings an archived case back
            att.count(att.started_t)
            self._evaluate_locked(case, att, time.time())
            self._emit_case_locked(case)  # its agents, its archived flag
            self._emit_attempt_locked(att)
            for other in case.attempts.values():
                self._supersede_locked(case, other)
            return
        found = case.attempts.get(n)
        if found is None:
            return
        att = found
        # The counters as they were at this record, so a message never counts records that follow it.
        if event.get("counters"):
            att.counters = dict(event["counters"])
        base = {"case_key": case_key, "attempt": n}
        if kind == "progress":
            att.last = event["rec"]
            if event["t"] is not None:
                att.first_t = att.first_t if att.first_t is not None else event["t"]
                att.last_t = event["t"]
            att.count(event["t"])
            rec = event["rec"]
            if isinstance(rec, dict) and rec.get("event") == "evaluated":
                att.evaluated(rec, event["t"])
            self._emit_locked({"kind": "progress", **base, "seq": event["seq"], "t": event["t"],
                               "rec": event["rec"]})
        elif kind == "gap":
            self._emit_locked({"kind": "gap", **base, "missing_from": event["missing_from"],
                               "missing_to": event["missing_to"]})
        elif kind == "end":
            att.end = event["end"]
            att.locate()
            att.count(att.finished_t)
            att.status, att.liveness, att.lost_reason = end_status(att.end), None, None
            att.superseded = False
            if isinstance(att.end.get("run_manifest"), dict):
                # Only a run this attempt wrote (its end names the manifest it moved into place) of the bytes it
                # registered becomes its result.
                att.bound_stat = _project_stat(att.run_dir)  # before the read: a later change is seen as a change
                binding = att.binding()
                att.result_state = ("pending" if binding == "own" else
                                    "other-input" if binding == "other-input" else "replaced")
                att.result_reasons = replaced_reasons(att.run_dir) if att.result_state == "replaced" else []
            self._emit_locked({"kind": "end", **base, "end": att.end})
            self._emit_attempt_locked(att)
            if att.result_state == "pending":
                self._verify_wake.set()

    # -- liveness --------------------------------------------------------------------------------------------------

    def _evaluate_locked(self, case: _Case, att: _Attempt, now: float) -> bool:
        """Re-evaluate one attempt's status; True when its flags changed."""
        if att.end is not None:
            return False
        before = att.flags()
        found = attempt_liveness(att.doc, None, att.tail.beat, now=now, host=self.host, namespace=self.namespace,
                                 lost_s=self.lost_s)
        if found["status"] == "lost" and self._follower.reread_end(case.key, att.n) is not None:
            return False  # it ended meanwhile: the next poll passes the end on, in order
        att.status, att.liveness, att.lost_reason = found["status"], found["liveness"], found["lost_reason"]
        return att.flags() != before

    def _supersede_locked(self, case: _Case, att: _Attempt) -> None:
        """A not-ended attempt with a later attempt of the same version is superseded."""
        flag = (att.end is None and att.version_id is not None
                and any(o.n > att.n and o.version_id == att.version_id for o in case.attempts.values()))
        if flag != att.superseded:
            att.superseded = flag
            self._emit_attempt_locked(att)

    def _liveness_locked(self) -> None:
        now = time.time()
        mono = time.monotonic()
        for case in self._cases.values():
            for att in case.attempts.values():
                if att.end is None and self._evaluate_locked(case, att, now):
                    self._emit_attempt_locked(att)
                if att.pinned_until and att.pinned_until < mono:
                    att.pinned_until = 0.0

    def _no_result_locked(self, att: _Attempt, state: str, reasons: list[str] | None = None) -> None:
        """The attempt has no current result (``state``: replaced, other-input or not-current): what was shown of one
        is withdrawn."""
        att.result_state, att.result_reasons, att.spots = state, reasons or [], None
        if att.summary is not None and (att.summary.get("is_current_result") or "spots" in att.summary):
            att.summary = {key: value for key, value in att.summary.items() if key != "spots"}
            att.summary["is_current_result"] = False
            self._emit_locked({"kind": "snapshot", "case_key": att.case_key, "attempt": att.n,
                               "snapshot": att.summary})

    def _replaced_locked(self, att: _Attempt) -> None:
        """The run directory now holds another run: the attempt's result is no longer current."""
        if att.result_state == "replaced":
            return
        self._no_result_locked(att, "replaced", replaced_reasons(att.run_dir))
        if att.session_kind == "run" or att.building == "run":
            self._detach_locked(att)
        self._emit_attempt_locked(att)

    def _other_input_locked(self, att: _Attempt) -> None:
        """The run directory holds a run of other Project content than the attempt's version: never its result."""
        if att.result_state in ("other-input", "replaced"):
            return
        self._no_result_locked(att, "other-input")
        if att.session_kind == "run" or att.building == "run":
            self._detach_locked(att)  # a pinned request then gets its version's preview
        self._emit_attempt_locked(att)

    def _unbound_locked(self, att: _Attempt, binding: str) -> None:
        if binding == "other-input":
            self._other_input_locked(att)
        else:
            self._replaced_locked(att)

    # -- sessions --------------------------------------------------------------------------------------------------

    def _display_attempt(self, case: _Case) -> _Attempt | None:
        attempts = list(case.attempts.values())
        running = [a for a in attempts if a.running and not a.superseded]
        if running:
            return _newest(running, lambda a: (max(a.last_t or 0.0, a.started_t or 0.0), a.n))
        verified = [a for a in attempts if a.result_state == "verified"]
        if verified:
            return _newest(verified, lambda a: (a.finished_t or 0.0, a.n))
        # An attempt whose run directory holds a run of other content is never what a case shows, unless the case
        # has nothing else (its routes then serve its version's preview, never that run).
        own = [a for a in attempts if a.result_state != "other-input"]
        return _newest(own or attempts, lambda a: a.n)

    def _wanted(self, case: _Case, att: _Attempt, candidate: _Attempt | None, now: float) -> str | None:
        pinned = att.pinned_until >= now
        if case.archived and not pinned:
            return None
        if att.running:
            return "preview"
        if att.has_run and att is candidate:
            return "run"
        if not pinned:
            return None
        # A pinned attempt shows the run it recorded (verified or not: the audit page states its freshness), else
        # its Project; a run of other content (other-input) is never shown as the attempt's: its version's preview.
        recorded = att.end is not None and att.result_state in ("pending", "verified", "not-current")
        return "run" if recorded and "run" not in att.unbuildable else "preview"

    def _plan_locked(self) -> None:
        """Build the sessions the policy wants, close previews nobody wants, keep at most ``idle_sessions`` others."""
        now = time.monotonic()
        idle: list[_Attempt] = []
        for case in self._cases.values():
            # The run session a case keeps: its newest result, verified or still to be verified.
            candidate = _newest([a for a in case.attempts.values() if a.has_run],
                                lambda a: (a.finished_t or 0.0, a.n))
            for att in case.attempts.values():
                want = self._wanted(case, att, candidate, now)
                if want is None:
                    if att.session_kind == "preview" or att.building == "preview":
                        self._detach_locked(att)  # a preview of an attempt no longer running shows nothing new
                    elif att.session is not None:
                        idle.append(att)
                    continue
                att.used = now
                have = att.building or (att.session_kind if att.session is not None else None)
                if have != want and want not in att.unbuildable:
                    self._build_locked(att, want)
        if len(idle) > self.idle_sessions:
            idle.sort(key=lambda a: a.used)
            for att in idle[:len(idle) - self.idle_sessions]:
                self._detach_locked(att)

    def _version_copy(self, tail: CaseTail, version_id: str | None) -> Path | None:
        if tail.legacy or not isinstance(version_id, str) or not valid_version_id(version_id):
            return None
        copy = (tail.versions.get(version_id) or {}).get("project_copy")
        if isinstance(copy, str) and copy == f"versions/{version_id}.project.json":
            return tail.folder / copy
        return tail.folder / "versions" / f"{version_id}.project.json"

    def _session_inputs(self, att: _Attempt, kind: str) -> dict[str, Any]:
        case = self._cases[att.case_key]
        return {"project": att.project, "project_sha256": att.doc.get("project_sha256"),
                "bound_sha256": att.bound_sha256, "bound_document": att.bound_document, "end": att.end,
                "version_copy": self._version_copy(case.tail, att.version_id), "run_dir": att.run_dir, "kind": kind}

    def _build_locked(self, att: _Attempt, kind: str) -> None:
        att.token += 1
        att.building = kind
        try:
            self._workers.submit(self._build_session, att.case_key, att.n, att.token, self._session_inputs(att, kind))
        except RuntimeError:  # the hub is closing
            att.building = None

    def _detach_locked(self, att: _Attempt) -> None:
        session, sub = att.session, att.sub
        att.session = att.sub = att.session_key = att.session_kind = att.building = None
        att.installed = att.token  # a build still in flight is discarded when it finishes
        att.frozen, att.settle_at = False, None
        if session is not None:
            if sub is not None:
                session.state.unsubscribe(sub)
            # Closing joins the session's watcher, which may be mid-build: never on the hub thread.
            try:
                self._closer.submit(session.close)
            except RuntimeError:  # the hub is closing: close here
                session.close()

    @staticmethod
    def _session_spec(inputs: dict[str, Any]) -> TargetSpec | None:
        """The Project a session shows. A session follows its files, so it is given one nobody rewrites: for a run
        the Engine's own copy in the run directory (the run is checked against it), else the channel's copy of the
        version (written once); for a preview the version's copy (never the run directory's: it may be an earlier
        run's). The attempt's own Project file, which the agent edits on, comes last (channels without version copies):
        while it still holds the attempt's bytes, or named without its digest by an earlier kit. A run of an attempt
        that registered its Project is shown only with the Engine's copy of that Project (its bytes, or its document
        canonically formatted); anything else is a run of other content, never this attempt's result: no session."""
        run = inputs["kind"] == "run"
        run_dir = Path(inputs["run_dir"]) if run and isinstance(inputs["run_dir"], str) else None
        if run and run_dir is None:
            return None
        bound = inputs.get("bound_sha256")
        if run_dir is not None and isinstance(bound, str):
            copy = run_dir / "project.json"
            try:
                data: bytes | None = copy.read_bytes()
            except OSError:
                data = None
            if not same_input(data, bound, inputs.get("bound_document"), inputs.get("end")):
                return None
            return TargetSpec(kind="project", input_path=copy, project_path=copy, run_dir=run_dir)
        candidates: list[Path] = []
        if run_dir is not None:
            candidates.append(run_dir / "project.json")
        if inputs["version_copy"] is not None:
            candidates.append(inputs["version_copy"])
        project = inputs["project"]
        project = Path(project) if isinstance(project, str) and Path(project).is_absolute() else None
        sha = inputs["project_sha256"]
        if project is not None and isinstance(sha, str) and _sha256_file(project) == sha:
            candidates.append(project)
        if project is not None and not isinstance(sha, str):
            candidates.append(project)  # an earlier kit's attempt that names a Project without its digest
        for path in candidates:
            if path.is_file():
                return TargetSpec(kind="project", input_path=path, project_path=path, run_dir=run_dir)
        return None

    def _new_session(self, spec: TargetSpec) -> tuple[ViewerSession, queue.Queue[Any]]:
        session = ViewerSession(spec, poll_interval=self.stream_poll_interval, max_cached_snapshots=2)
        sub = session.state.subscribe()  # before the first build, so its publish becomes a snapshot message
        try:
            session.load_initial()
        except Exception:  # noqa: BLE001 - read once more, which publishes the problem; the watcher goes on retrying
            with contextlib.suppress(Exception):
                session.poll_once()
        return session, sub

    def _attempt(self, case_key: str, n: int) -> _Attempt | None:
        case = self._cases.get(case_key)
        return case.attempts.get(n) if case is not None else None

    def _build_session(self, case_key: str, n: int, token: int, inputs: dict[str, Any]) -> None:
        spec = self._session_spec(inputs)
        if spec is None:
            run = inputs["kind"] == "run"
            binding = (run_binding(inputs["end"], inputs["run_dir"], inputs["bound_sha256"], inputs["bound_document"])
                       if run else "own")
            with self._lock:
                att = self._attempt(case_key, n)
                if att is not None and att.token == token:
                    att.building = None
                    att.unbuildable.add(inputs["kind"])
                    if run and att.result_state in ("pending", "verified", "not-current") and binding != "own":
                        self._unbound_locked(att, binding)
                    elif run and att.result_state == "pending":
                        self._no_result_locked(att, "not-current", ["PROJECT_UNAVAILABLE"])
                        self._emit_attempt_locked(att)
            return
        session, sub = self._new_session(spec)
        session.start()
        old: tuple[ViewerSession | None, queue.Queue[Any] | None] = (None, None)
        with self._lock:
            att = self._attempt(case_key, n)
            accept = not self._closed and att is not None and token == att.token and token > att.installed
            if accept and att is not None:
                old = (att.session, att.sub)
                att.session, att.sub, att.installed = session, sub, token
                att.session_kind, att.building, att.frozen, att.settle_at = inputs["kind"], None, False, None
                att.session_key = f"{case_key}.{n}.{token}"
        if not accept:
            session.close()
            return
        if old[0] is not None:
            if old[1] is not None:
                old[0].state.unsubscribe(old[1])
            old[0].close()

    def _drain_sessions_locked(self) -> None:
        if _drained(self._home_sub):
            self._home_scene = compact_summary(self.home_session.state.envelope())
        summary = self._home_doc()
        if summary != self._home_summary:
            self._home_summary = summary
            self._emit_locked({"kind": "home", "snapshot": summary})
        for case in self._cases.values():
            for att in case.attempts.values():
                if att.session is not None and att.sub is not None and (_drained(att.sub) or _due(att.settle_at)):
                    self._session_changed_locked(att)

    @staticmethod
    def _settled_locked(att: _Attempt, envelope: dict[str, Any]) -> bool:
        """Whether a run session's word is final: it built a snapshot or failed, or it has been waiting for files it
        cannot read for ``SETTLE_S``."""
        waiting = envelope.get("status") == "waiting"
        if waiting and envelope.get("error") is None:
            return False  # nothing read yet
        if waiting and att.settle_at is None:
            att.settle_at = time.monotonic() + SETTLE_S
        if waiting and not _due(att.settle_at):
            return False
        att.settle_at = None
        return True

    def _session_changed_locked(self, att: _Attempt) -> None:
        assert att.session is not None
        ended = att.end is not None
        run = att.session_kind == "run"
        envelope = att.session.state.envelope()
        binding = att.binding() if run and ended and att.result_state not in ("replaced", "other-input") else None
        owned = binding == "own"
        summary = compact_summary(envelope, attempt_run_dir=att.run_dir, attempt_ended=ended,
                                  attempt_owns_run=owned)
        before = att.result_state, att.result_reasons
        if run and att.result_state in ("pending", "not-current", "verified"):
            if summary is not None and summary.get("is_current_result"):
                att.result_state, att.result_reasons, att.settle_at = "verified", [], None
                if not att.frozen:
                    # The attempt's result is on screen: stop following its run directory, so a later run written
                    # there (an agent's next plain run, another attempt) can never appear as this attempt's result.
                    att.frozen = True
                    att.session.stop_following()
                    self._workers.submit(self._read_spots, att.case_key, att.n, att.run_dir, att.end,
                                         (att.bound_sha256, att.bound_document))
            elif not owned:
                self._unbound_locked(att, binding or "replaced")
                return
            elif self._settled_locked(att, envelope):
                self._no_result_locked(att, "not-current", unfit_reasons(envelope))
        if not run and att.summary is not None and att.summary.get("is_current_result"):
            summary = att.summary  # a pinned preview never hides a verified result
        elif summary is None:
            summary = att.summary  # a session still building (a re-pinned run, a new preview) never blanks what is known
        elif att.spots is not None and summary.get("is_current_result"):
            summary = {**summary, "spots": att.spots}
        if summary != att.summary:
            att.summary = summary
            self._emit_locked({"kind": "snapshot", "case_key": att.case_key, "attempt": att.n, "snapshot": summary})
        if (att.result_state, att.result_reasons) != before:
            self._emit_attempt_locked(att)

    def _read_spots(self, case_key: str, n: int, run_dir: Any, end: dict[str, Any] | None,
                    bound: tuple[str | None, str | None]) -> None:
        """Read the accepted result's spot diagrams (worker thread); kept only if the run directory still holds that
        attempt's run of its own bytes once read."""
        if not isinstance(run_dir, str):
            return
        spots = spot_diagrams(run_dir)
        if run_binding(end, run_dir, *bound) != "own":
            return
        with self._lock:
            att = self._attempt(case_key, n)
            if self._closed or att is None or att.result_state != "verified":
                return
            att.spots = spots
            if att.summary is not None and att.summary.get("is_current_result"):
                att.summary = {**att.summary, "spots": spots}
                self._emit_locked({"kind": "snapshot", "case_key": case_key, "attempt": n, "snapshot": att.summary})

    # -- background verification ------------------------------------------------------------------------------------

    def _next_to_verify(self) -> tuple[_Attempt, dict[str, Any]] | None:
        """The newest ended attempt with a recorded run still to verify that no run session is checking (cases with a
        tab first)."""
        now = time.monotonic()
        best: tuple[Any, _Attempt] | None = None
        for case in self._cases.values():
            for att in case.attempts.values():
                if (att.result_state != "pending" or att.verifying or att.verify_after > now
                        or att.session_kind == "run" or att.building == "run"):
                    continue
                rank = (not case.archived, att.finished_t or 0.0, att.n)
                if best is None or rank > best[0]:
                    best = (rank, att)
        if best is None:
            return None
        att = best[1]
        att.verifying = True
        return att, self._session_inputs(att, "run")

    def _verify_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                job = None if self._closed else self._next_to_verify()
            if job is None:
                self._verify_wake.wait(0.5)
                self._verify_wake.clear()
                continue
            att, inputs = job
            try:
                self._verify(att, inputs)
            except Exception:  # noqa: BLE001 - one unreadable run must not stop the others' verification
                with self._lock:
                    att.verifying = False
                    if att.result_state == "pending":
                        self._no_result_locked(att, "not-current", ["CHECK_FAILED"])
                        self._emit_attempt_locked(att)

    def _verify(self, att: _Attempt, inputs: dict[str, Any]) -> None:
        """Build the attempt's run session once, take its summary (and thinned spot diagrams), close it."""
        end, run_dir = inputs["end"], inputs["run_dir"]
        bound = inputs["bound_sha256"], inputs["bound_document"]
        summary: dict[str, Any] | None = None
        status, reasons = None, ["PROJECT_UNAVAILABLE"]
        spec = self._session_spec(inputs) if run_binding(end, run_dir, *bound) == "own" else None
        if spec is not None:
            session, _sub = self._new_session(spec)
            try:
                envelope = session.state.envelope()
                status, reasons = envelope.get("status"), unfit_reasons(envelope)
                summary = compact_summary(envelope, attempt_run_dir=run_dir, attempt_ended=True,
                                          attempt_owns_run=True)
            finally:
                session.close()
        spots = None
        if summary is not None and summary.get("is_current_result"):
            spots = thinned(spot_diagrams(str(run_dir)), HISTORY_POINTS)
        binding = run_binding(end, run_dir, *bound)  # still, once read
        with self._lock:
            att.verifying = False
            if self._closed or att.result_state != "pending":
                return
            if binding != "own":
                self._unbound_locked(att, binding)
                return
            current = summary is not None and bool(summary.get("is_current_result"))
            if summary is not None and current:
                att.result_state = "verified"
                att.spots = spots
                summary = {**summary, "spots": spots}
            elif spec is not None and status not in ("ok", "error") and att.verify_tries + 1 < VERIFY_TRIES:
                att.verify_tries += 1  # a transient read (a file being moved): verified again shortly
                att.verify_after = time.monotonic() + VERIFY_RETRY_S
                return
            else:
                self._no_result_locked(att, "not-current", reasons)
            # What was verified is what the attempt shows, whatever session it has by now: a preview says nothing of
            # its result, and a run session built meanwhile may not have been read yet.
            if summary is not None and (current or att.session_kind != "run"):
                att.summary = summary
                self._emit_locked({"kind": "snapshot", "case_key": att.case_key, "attempt": att.n,
                                   "snapshot": summary})
            self._emit_attempt_locked(att)


def _due(at: float | None) -> bool:
    return at is not None and time.monotonic() >= at


def _drained(sub: queue.Queue[Any]) -> bool:
    """Empty ``sub``; True when it held a state change (its content is re-read from the session itself)."""
    changed = False
    while True:
        try:
            item = sub.get_nowait()
        except queue.Empty:
            return changed
        changed = changed or item is not None
