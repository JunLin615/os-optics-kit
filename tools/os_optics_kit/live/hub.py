"""The viewer side of live mode: follows a channel and turns it into ``live`` messages for the SSE clients.

One hub thread polls the channel (0.1 s) and passes every progress record on at once, in order, never coalesced.
Each stream also gets its own ``ViewerSession``: a geometry preview of its Project while an attempt runs, the
attempt's run once it has ended. Sessions are built on worker threads, so a slow preview never delays progress.
A slow subscriber loses its oldest messages (it sees the ``live_seq`` jump and re-reads the state); the channel,
the hub and the run never wait on it.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import os
from pathlib import Path
import queue
import threading
import time
from typing import Any

from ..interop import json_safe
from ..viewer.snapshot import TargetSpec
from ..viewer.watcher import ViewerSession
from .channel import ChannelReader, file_identity, valid_stream_id
from .results import spot_diagrams, thinned

LIVE_STATE_SCHEMA = "os-optics-kit.live.state"
LIVE_STATE_SCHEMA_VERSION = 1
SUBSCRIBER_QUEUE_SIZE = 512
FINISHED_EXIT_CODES = (0, 1, 2, 3)
CANCELLED_EXIT_CODE = 130
# A stream with no activity for this long before the viewer started is history, not part of the broadcast: it gets no
# tab and no session unless it starts a new attempt.
RETENTION_S = 12 * 3600
# Earlier results of a stream kept for the page (newest last), with thinned spot diagrams.
HISTORY_SIZE = 6
HISTORY_POINTS = 24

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
    return json_safe({
        "snapshot_id": snap.get("snapshot_id"),
        "revision": snap.get("revision"),
        "status": envelope.get("status"),
        "result_mode": snap.get("result_mode"),
        "is_computed_result": bool(snap.get("is_computed_result")),
        "is_current_result": bool(current),
        "freshness": freshness,
        "execution_outcome": (snap.get("execution") or {}).get("outcome"),
        "requirement_outcome": (snap.get("target_summary") or {}).get("requirement_outcome"),
        "targets": [{"id": row.get("target_id"), "assessment": row.get("assessment"), "metric": row.get("metric"),
                     "unit": row.get("unit"), "value": row.get("value"), "bounds": row.get("bounds")}
                    for row in snap.get("targets") or [] if isinstance(row, dict)],
        "power": ({"input_W": ledger.get("total_input_W"), "conserved": ledger.get("conserved")}
                  if ledger.get("available") else None),
        "branch_count": scene.get("branch_count"),
        "drawable_ray_count": scene.get("drawable_ray_count"),
    })


@dataclass
class _Stream:
    stream_id: str
    order: int
    attempt: int
    doc: dict[str, Any]
    counters: dict[str, int] = field(default_factory=dict)
    last: dict[str, Any] | None = None
    first_t: float | None = None
    last_t: float | None = None
    end: dict[str, Any] | None = None
    session: ViewerSession | None = None
    sub: queue.Queue[Any] | None = None
    session_key: str | None = None
    token: int = 0  # increases with every session build requested for this stream
    installed: int = 0  # token of the installed session (a build older than it is discarded)
    summary: dict[str, Any] | None = None
    frozen: bool = False  # the attempt's result is on screen; its session no longer follows the run directory
    spots: list[dict[str, Any]] | None = None  # the current result's spot diagrams, once read
    history: list[dict[str, Any]] = field(default_factory=list)  # earlier attempts' current results

    def status(self) -> str:
        if self.end is None:
            return "running"
        code = self.end.get("exit_code")
        if code == CANCELLED_EXIT_CODE:
            return "cancelled"
        return "finished" if code in FINISHED_EXIT_CODES else "failed"

    def as_dict(self) -> dict[str, Any]:
        last = self.last or {}
        return {
            "stream_id": self.stream_id,
            "label": self.doc.get("label"),
            "agent": self.doc.get("agent"),
            "project_name": self.doc.get("project_name"),
            "attempt": self.attempt,
            "project": self.doc.get("project"),
            "run_dir": self.doc.get("run_dir"),
            "started_at": self.doc.get("started_at"),
            "compute_budget": self.doc.get("compute_budget"),
            "wavelengths_nm": self.doc.get("wavelengths_nm") or [],
            "changes": self.doc.get("changes"),
            "status": self.status(),
            "phase": last.get("phase"),
            "completed_phases": list(last.get("completed_phases") or []),
            "last": self.last,
            "counters": dict(self.counters),
            "first_t": self.first_t,
            "last_t": self.last_t,
            "end": self.end,
            "snapshot": self.summary,
            "history": list(self.history),
        }

    def result_record(self) -> dict[str, Any] | None:
        """This attempt's current result as a history entry, or None when it has none."""
        summary = self.summary or {}
        if not summary.get("is_current_result"):
            return None
        return {
            "attempt": self.attempt,
            "label": self.doc.get("label"),
            "agent": self.doc.get("agent"),
            "project_name": self.doc.get("project_name"),
            "changes": self.doc.get("changes"),
            "finished_at": (self.end or {}).get("finished_at"),
            "requirement_outcome": summary.get("requirement_outcome"),
            "execution_outcome": summary.get("execution_outcome"),
            "targets": summary.get("targets"),
            "spots": thinned(summary.get("spots") or [], HISTORY_POINTS),
        }


class LiveHub:
    """Follows ``channel_dir`` and publishes ``live`` messages; owns the per-stream viewer sessions."""

    def __init__(self, channel_dir: str | Path, home_session: ViewerSession, *, poll_interval: float = 0.1,
                 stream_poll_interval: float = 0.4) -> None:
        self.channel = Path(channel_dir)
        self.home_session = home_session
        self.poll_interval = float(poll_interval)
        self.stream_poll_interval = float(stream_poll_interval)
        self._reader = ChannelReader(self.channel)
        self._lock = threading.RLock()
        self._streams: dict[str, _Stream] = {}
        self._subscribers: set[queue.Queue[Any]] = set()
        self._live_seq = 0
        self._home_sub = home_session.state.subscribe()
        self._home_summary = compact_summary(home_session.state.envelope())
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="os-optics-kit-live-session")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._started = time.time()
        self._history: dict[str, int] = {}  # stream id -> attempt left out as history (RETENTION_S)

    # -- lifecycle ---------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self.poll_once()  # streams already in the channel are listed before the first page asks
        self._thread = threading.Thread(target=self._loop, name="os-optics-kit-live-hub", daemon=True)
        self._thread.start()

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
            sessions = [(s.session, s.sub) for s in self._streams.values() if s.session is not None]
            for s in self._streams.values():
                s.session = s.sub = None
            subscribers = list(self._subscribers)
            self._subscribers.clear()
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._workers.shutdown(wait=True, cancel_futures=True)
        for session, _sub in sessions:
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

    def state(self) -> dict[str, Any]:
        with self._lock:
            return json_safe({
                "schema": LIVE_STATE_SCHEMA,
                "schema_version": LIVE_STATE_SCHEMA_VERSION,
                "live_seq": self._live_seq,
                "channel": self.channel.as_posix(),
                "home": self._home_summary,
                "streams": [s.as_dict() for s in sorted(self._streams.values(), key=lambda s: s.order)],
            })

    def stream_session(self, stream_id: str) -> tuple[bool, ViewerSession | None, str | None]:
        """``(known, session, session_key)``: whether the stream exists and its current session, if built yet."""
        if not valid_stream_id(stream_id):
            return False, None, None
        with self._lock:
            stream = self._streams.get(stream_id)
            if stream is None:
                return False, None, None
            return True, stream.session, stream.session_key

    def sessions(self) -> list[ViewerSession]:
        with self._lock:
            return [s.session for s in self._streams.values() if s.session is not None]

    # -- polling ---------------------------------------------------------------------------------------------------

    def poll_once(self) -> None:
        events = self._reader.poll()
        with self._lock:
            if self._closed:
                return
            for event in events:
                self._apply_locked(event)
            # A malformed line is counted without a message: the state shows the reader's count at once.
            for stream in self._streams.values():
                tail = self._reader.streams.get(stream.stream_id)
                if tail is not None and tail.attempt == stream.attempt:
                    stream.counters = tail.counters()
            self._drain_sessions_locked()

    def _emit_locked(self, message: dict[str, Any]) -> None:
        self._live_seq += 1
        payload = json_safe({"live_seq": self._live_seq, **message})
        for sub in list(self._subscribers):
            offer(sub, ("live", payload))

    def _apply_locked(self, event: dict[str, Any]) -> None:
        kind, stream_id = event["kind"], event["stream_id"]
        base = {"stream_id": stream_id, "attempt": event["attempt"]}
        stream = self._streams.get(stream_id)
        tail = self._reader.streams.get(stream_id)
        if kind == "stream":
            doc = event["stream"]
            if stream is None and self._is_history(stream_id, event["attempt"]):
                return
            if stream is None:
                stream = _Stream(stream_id, tail.order if tail else len(self._streams) + 1, event["attempt"], doc)
                self._streams[stream_id] = stream
            else:
                # A new attempt: its predecessor's session and result leave the stage at once; the result itself
                # joins the stream's history.
                record = stream.result_record()
                if record is not None:
                    stream.history = [*stream.history, record][-HISTORY_SIZE:]
                self._detach_locked(stream)
                stream.attempt, stream.doc = event["attempt"], doc
                stream.last = stream.first_t = stream.last_t = stream.end = stream.summary = None
                stream.frozen = False
                stream.spots = None
            stream.counters = dict(event.get("counters") or {})
            self._build_locked(stream, run_dir=None)
            self._emit_locked({"kind": "stream", **base, "stream": stream.as_dict()})
            return
        if stream is None or event["attempt"] != stream.attempt:
            return
        # The counters as they were at this record, so a message never counts records that follow it.
        if event.get("counters"):
            stream.counters = dict(event["counters"])
        if kind == "progress":
            stream.last = event["rec"]
            if event["t"] is not None:
                stream.first_t = stream.first_t if stream.first_t is not None else event["t"]
                stream.last_t = event["t"]
            self._emit_locked({"kind": "progress", **base, "seq": event["seq"], "t": event["t"],
                               "rec": event["rec"]})
        elif kind == "gap":
            self._emit_locked({"kind": "gap", **base, "missing_from": event["missing_from"],
                               "missing_to": event["missing_to"]})
        elif kind == "end":
            stream.end = event["end"]
            self._emit_locked({"kind": "end", **base, "end": stream.end})
            run_dir = stream.doc.get("run_dir")
            # Only a run this attempt wrote (its end names the manifest it moved into place) becomes its result.
            if stream.end.get("exit_code") in FINISHED_EXIT_CODES and owns_run(stream.end, run_dir):
                self._build_locked(stream, run_dir=Path(str(run_dir)))

    def _is_history(self, stream_id: str, attempt: int) -> bool:
        """A stream idle since long before the viewer started stays out, until it starts a new attempt."""
        known = self._history.get(stream_id)
        if known is not None:
            if attempt <= known:
                return True
            del self._history[stream_id]
            return False
        try:
            folder = self.channel / "streams" / stream_id
            latest = max(entry.stat().st_mtime for entry in os.scandir(folder))
        except (OSError, ValueError):
            return False
        if latest < self._started - RETENTION_S:
            self._history[stream_id] = attempt
            return True
        return False

    def _detach_locked(self, stream: _Stream) -> None:
        session, sub = stream.session, stream.sub
        stream.session = stream.sub = stream.session_key = None
        stream.installed = stream.token
        if session is not None:
            if sub is not None:
                session.state.unsubscribe(sub)
            # Closing joins the session's watcher, which may be mid-build: never on the hub thread.
            threading.Thread(target=session.close, name="os-optics-kit-live-close", daemon=True).start()

    def _build_locked(self, stream: _Stream, *, run_dir: Path | None) -> None:
        project = stream.doc.get("project")
        if not isinstance(project, str) or not Path(project).is_absolute():
            return
        project_path = Path(project)
        spec = TargetSpec(kind="project", input_path=project_path, project_path=project_path, run_dir=run_dir)
        stream.token += 1
        self._workers.submit(self._build_session, stream.stream_id, stream.attempt, stream.token, spec)

    def _build_session(self, stream_id: str, attempt: int, token: int, spec: TargetSpec) -> None:
        session = ViewerSession(spec, poll_interval=self.stream_poll_interval, max_cached_snapshots=2)
        sub = session.state.subscribe()  # before the first build, so its publish becomes a snapshot message
        try:
            session.load_initial()
        except Exception:  # noqa: BLE001 - the session's watcher retries and publishes the problem
            pass
        session.start()
        old: tuple[ViewerSession | None, queue.Queue[Any] | None] = (None, None)
        with self._lock:
            stream = self._streams.get(stream_id)
            accept = (not self._closed and stream is not None and stream.attempt == attempt
                      and token > stream.installed)
            if accept and stream is not None:
                old = (stream.session, stream.sub)
                stream.session, stream.sub, stream.installed = session, sub, token
                stream.session_key = f"{stream_id}.{attempt}.{token}"
        if not accept:
            session.close()
            return
        if old[0] is not None:
            if old[1] is not None:
                old[0].state.unsubscribe(old[1])
            old[0].close()

    def _drain_sessions_locked(self) -> None:
        if _drained(self._home_sub):
            summary = compact_summary(self.home_session.state.envelope())
            if summary != self._home_summary:
                self._home_summary = summary
                self._emit_locked({"kind": "home", "snapshot": summary})
        for stream in self._streams.values():
            if stream.session is None or stream.sub is None or not _drained(stream.sub):
                continue
            ended = stream.end is not None
            summary = compact_summary(stream.session.state.envelope(), attempt_run_dir=stream.doc.get("run_dir"),
                                      attempt_ended=ended,
                                      attempt_owns_run=ended and owns_run(stream.end, stream.doc.get("run_dir")))
            if summary is not None and summary.get("is_current_result") and not stream.frozen:
                # The attempt's result is on screen: stop following its run directory, so a later run written there
                # (an agent's next plain run, another stream) can never appear as this attempt's result.
                stream.frozen = True
                stream.session.stop_following()
                self._workers.submit(self._read_spots, stream.stream_id, stream.attempt, stream.doc.get("run_dir"),
                                     stream.end)
            if summary is not None and stream.spots is not None and summary.get("is_current_result"):
                summary = {**summary, "spots": stream.spots}
            if summary != stream.summary:
                stream.summary = summary
                self._emit_locked({"kind": "snapshot", "stream_id": stream.stream_id, "attempt": stream.attempt,
                                   "snapshot": summary})


    def _read_spots(self, stream_id: str, attempt: int, run_dir: Any, end: dict[str, Any] | None) -> None:
        """Read the accepted result's spot diagrams (worker thread); kept only if the run directory still holds that
        attempt's run once read."""
        if not isinstance(run_dir, str):
            return
        spots = spot_diagrams(run_dir)
        if not owns_run(end, run_dir):
            return
        with self._lock:
            stream = self._streams.get(stream_id)
            if self._closed or stream is None or stream.attempt != attempt or not stream.frozen:
                return
            stream.spots = spots
            if stream.summary is not None and stream.summary.get("is_current_result"):
                stream.summary = {**stream.summary, "spots": spots}
                self._emit_locked({"kind": "snapshot", "stream_id": stream_id, "attempt": attempt,
                                   "snapshot": stream.summary})


def _drained(sub: queue.Queue[Any]) -> bool:
    """Empty ``sub``; True when it held a state change (its content is re-read from the session itself)."""
    changed = False
    while True:
        try:
            item = sub.get_nowait()
        except queue.Empty:
            return changed
        changed = changed or item is not None
