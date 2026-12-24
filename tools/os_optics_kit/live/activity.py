"""A live feed for the Kit's long analyses, where a product asks for one (``live.auto``: OS_OPTICS_KIT_LIVE_AUTO).

``field-points``, ``optimize``, ``tolerance``, ``sensitivity`` and ``sweep`` evaluate a Project many times inside
the Kit's process and write no run the Live page could show, so the page stood still for the minutes they take. With
the request, the command is an attempt of its Project's version for as long as it runs (``command_feed``, called by
``cli.main``):

* the attempt's start document names the command (``activity``) beside what a ``live run`` records (conversation,
  seat, requirement and solution, the registered bytes); the Project's version does not become its case's current
  one;
* the Engine's own progress records of every evaluation the command makes in its process reach the attempt's events
  (``run_control.monitored``: the Engine's active monitor), thinned to ``MAX_RECORDS_S`` a second;
* the attempt ends with the command (exit code 0, that of a ``SystemExit``, else 1; 130 for Ctrl-C) and
  names no run: the page shows the analysis while it runs and keeps the case's verified result afterwards.

The feed is on with the request, and also where a Live channel exists for the Project's work (``provider.feed_channel``:
a general agent's analyses show once the person has opened ``view --live``). The feed never costs an analysis:
without either, with a Project that cannot be told from the command line, with
a channel that cannot be written or an Engine without the monitor hook, the command runs exactly as before, and every
failure here is swallowed. The monitor decides nothing (no limits, no refusal, no number of a result) and leaves an
interrupt to the command, as without it.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
import contextlib
import json
import os
from pathlib import Path
import socket
import threading
import time
from typing import Any

__all__ = ["COMMANDS", "MAX_RECORDS_S", "Feed", "command_feed", "project_of"]

#: The commands that get a feed: each evaluates a Project (given, or named by its specification) in this process.
COMMANDS = ("field-points", "optimize", "tolerance", "sensitivity", "sweep")
#: Progress records a second that reach the channel (an optimization makes thousands of short evaluations).
MAX_RECORDS_S = 8.0
PROJECT_SCHEMA = "opensci.project"


def _read(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _is_project(path: Path) -> bool:
    if not path.is_file():
        return False
    document = _read(path)
    return isinstance(document, dict) and document.get("schema") == PROJECT_SCHEMA


def project_of(argv: Sequence[str]) -> tuple[Path, Path | None] | None:
    """``(project, out_dir)`` of an analysis command line: ``--base`` when it names a Project (it overrides the
    specification's, as for ``sweep``, ``sensitivity``, ``tolerance``); else its first positional that is a JSON file
    holding a Project, or a specification whose ``project`` or ``base_project`` names one (a path, or an object with
    ``file``; relative to the specification's folder, else to the current one); ``out_dir`` from ``--out``. None when
    no Project can be told with certainty."""
    out_dir: Path | None = None
    first: Path | None = None
    base: Path | None = None
    tokens = list(argv)
    for index, token in enumerate(tokens):
        if token == "--out" and index + 1 < len(tokens):
            out_dir = Path(tokens[index + 1])
        elif token.startswith("--out="):
            out_dir = Path(token.partition("=")[2])
        elif token == "--base" and index + 1 < len(tokens):
            base = Path(tokens[index + 1])
        elif token.startswith("--base="):
            base = Path(token.partition("=")[2])
        elif first is None and not token.startswith("-") and token.lower().endswith(".json") and \
                (index == 0 or not tokens[index - 1].startswith("-")):
            first = Path(token)
    if base is not None and _is_project(base):
        return base, out_dir
    if first is None or not first.is_file():
        return None
    document = _read(first)
    if not isinstance(document, dict):
        return None
    if document.get("schema") == PROJECT_SCHEMA:
        return first, out_dir
    for key in ("project", "base_project"):
        named = document.get(key)
        if isinstance(named, dict):
            named = named.get("file")
        if isinstance(named, str) and named:
            for candidate in (first.parent / named, Path(named)):
                if _is_project(candidate):
                    return candidate, out_dir
    return None


class Feed:
    """One analysis as an attempt on the live channel. ``record`` takes the Engine's progress records; ``close`` ends
    the attempt. Both are total."""

    def __init__(self, writer: Any, beater: Any, run_dir: str, command: str = "analysis") -> None:
        self._writer = writer
        self._beater = beater
        self._run_dir = run_dir
        self._command = command
        self._lock = threading.Lock()
        self._next = 0.0
        self._closed = False
        self.dropped = 0

    def record(self, report: Mapping[str, Any]) -> None:
        """One progress report of the Engine (``RunMonitor.on_progress``): written unless the second is full."""
        try:
            now = time.monotonic()
            with self._lock:
                if self._closed:
                    return
                if now < self._next:
                    self.dropped += 1
                    return
                self._next = now + 1.0 / MAX_RECORDS_S
                record = dict(report)
                if not record.get("phase"):  # between two evaluations: the analysis itself is the phase
                    record["phase"], record["phases"] = self._command, [self._command]
                self._writer.event(record)
        except Exception:  # noqa: BLE001 - a report never stops an evaluation
            pass

    def close(self, exit_code: int = 0) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        with contextlib.suppress(Exception):
            self._beater.stop()
        with contextlib.suppress(Exception):
            self._writer.end(exit_code=exit_code, run_dir=self._run_dir, execution_outcome=None)


def _open(command: str, project: Path, out_dir: Path | None) -> Feed | None:
    from ..study.store import process_state
    from . import capture, registry
    from .channel import default_channel

    project_path = project.resolve()
    data = project_path.read_bytes()
    scope = capture.run_scope(project_path)
    design, variant = scope.design, scope.variant
    channel_dir = default_channel(project_path)
    session, _from, _warning = capture.resolve_session(None)
    seat = (os.environ.get(capture.AGENT_ENV) or "").strip()
    agent = capture.fitted_name(seat) if seat else None
    import hashlib

    project_sha256 = hashlib.sha256(data).hexdigest()
    budget, wavelengths = capture._project_facts(data)
    changes = capture._changes(project_path, project_sha256)
    case_id = capture._undeclared_case(channel_dir, project_path, changes, design, scope.solution)
    registration = registry.register(
        channel_dir, case_id, project_path, data, keep_current=True,
        default_title=capture.fitted_name(capture.default_label(project_path)), agent=agent, changes=changes,
        session=session, design=design, variant=variant, solution=scope.solution,
        solution_case=capture._solution_case(project_path, case_id, design, scope.solution))
    case_id = registration.case_id
    writer = registry.AttemptWriter(channel_dir, case_id, registration.version_id)
    run_dir = (out_dir.resolve() if out_dir is not None else project_path.parent).as_posix()
    started_at, started_t = registry._stamp()
    _alive, token = process_state(os.getpid())
    writer.begin({
        "label": None, "agent": agent, "session": session, "activity": command,
        "project": project_path.as_posix(), "project_sha256": project_sha256,
        "document_sha256": registration.document_sha256, "engine_project": project_path.as_posix(),
        "run_dir": run_dir, "started_at": started_at, "started_t": started_t,
        "pid": os.getpid(), "wrapper_pid": os.getpid(), "host": socket.gethostname(),
        "process_namespace": registry.process_namespace(), "process_started": token,
        "compute_budget": budget, "wavelengths_nm": wavelengths, "changes": changes, "engine_args": [],
        **scope.fields()})
    if writer.attempt is None:
        return None
    beater = capture._Beater(writer, registry.BEAT_S)
    beater.start()
    return Feed(writer, beater, run_dir, command)


def _monitor(feed: Feed) -> Any:
    """The Engine monitor that passes its progress reports to ``feed`` and decides nothing. An interrupt stays the
    command's to handle: the Engine turns Ctrl-C into a stopped run only for a monitor that has
    ``stopped_by_interrupt``, and this one hides it."""
    from os_optics.run_monitor import RunMonitor

    class FeedMonitor(RunMonitor):
        @property
        def stopped_by_interrupt(self) -> Any:  # hasattr() is False: KeyboardInterrupt goes on as without a monitor
            raise AttributeError("stopped_by_interrupt")

    return FeedMonitor(feed.record, preflight=False)


@contextlib.contextmanager
def command_feed(command: str, argv: Sequence[str], environ: Mapping[str, str] | None = None) -> Iterator[Feed | None]:
    """Run the body as a live attempt of the Project ``command argv`` analyses (module docstring); yields the feed,
    or None when there is none. Exceptions of the body pass through unchanged."""
    feed: Feed | None = None
    scope: Any = None
    try:
        from . import provider

        if command in COMMANDS and not provider.fed(environ):
            found = project_of(argv)
            # the request (OS_OPTICS_KIT_LIVE_AUTO), or a Live channel that exists for the Project's work
            if found is not None and provider.feed_channel(found[0].resolve().parent, environ) is not None:
                feed = _open(command, *found)
        if feed is not None:
            from os_optics.run_control import monitored

            scope = monitored(_monitor(feed))
            scope.__enter__()
    except Exception:  # noqa: BLE001 - no feed is never a reason for the analysis not to run
        if feed is not None:
            feed.close(1)
        feed, scope = None, None
    tapped, previous_tap = False, None
    fed_before: str | None = None
    if feed is not None:
        # the workers and Engines it starts are this attempt's: the Engine's provider gives them no feed of their own
        from . import provider as _provider

        fed_before = os.environ.get(_provider.FED_ENV)
        os.environ[_provider.FED_ENV] = "1"
        _provider._STATE["published"] = True
        # a study's evaluations bring their own monitor (limits, cancellation): its reports are tapped instead
        with contextlib.suppress(Exception):
            from ..study import evaluators

            previous_tap = evaluators.set_progress_tap(feed.record)
            tapped = True
    code = 1
    try:
        yield feed
        code = 0
    except KeyboardInterrupt:
        code = 130
        raise
    except SystemExit as exc:
        code = 0 if exc.code is None else exc.code if isinstance(exc.code, int) else 1
        raise
    finally:
        if feed is not None:
            from . import provider as _provider

            if fed_before is None:
                os.environ.pop(_provider.FED_ENV, None)
            else:
                os.environ[_provider.FED_ENV] = fed_before
        if tapped:
            with contextlib.suppress(Exception):
                evaluators.set_progress_tap(previous_tap)
        if scope is not None:
            with contextlib.suppress(Exception):
                scope.__exit__(None, None, None)
        if feed is not None:
            feed.close(code)
