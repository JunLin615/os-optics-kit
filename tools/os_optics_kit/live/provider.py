"""The Kit's provider of the Engine's default monitor: what any agent does with the Engine shows on the Live page.

The Engine asks the providers of the entry-point group ``os_optics.monitor_providers`` for a monitor whenever an
evaluation runs without one (``os_optics.monitor_providers``; this module is the Kit's, registered as ``kit``):
``provide(kind, origin_dir)`` with ``kind`` ``run``, ``evaluate`` or ``command`` and ``origin_dir`` the Project's
folder (the current folder for a command) or None. An Engine without that hook never asks: everything here then stays
as it was.

The feed is on where a Live channel exists for the work (``feed_channel``): ``$OS_OPTICS_KIT_LIVE_AUTO`` (a product
that wants every run fed), or the channel ``live run`` and ``view --live`` use for that folder already exists (the
workspace's ``.os-optics/live``, made by the first ``view --live`` there; a folder's own channel). So a general agent
needs no setting: once the person has opened the Live Viewer, the work shows. Without a channel nothing is written.

* **Evaluations of a script** (``evaluate``, and a ``run`` that is not ``os-optics project run``): one attempt per
  process, in a case of its own per entry script (``python opt_asphere.py``; the Kit's own analysis commands by their
  command line, ``os-optics-kit field-points``). Its records are the Engine's progress records of every evaluation,
  thinned to ``activity.MAX_RECORDS_S`` a second, and one ``evaluated`` record per finished evaluation the thinning
  lets through, which carries the count, the evaluation's outcome and the best one so far (``best``: the most targets
  met, then the lowest merit). The attempt ends when the process exits (exit code 0; 1 after an uncaught exception,
  130 after Ctrl-C). It registers no version and names no Project: scripts are exploration, never a node.
* **A run** (``run``, in an ``os-optics project run PROJECT --out-dir DIR`` process): the attempt ``live run`` would
  make, registered with the Project's bytes before the Engine traces; its end (when the process exits) names the run
  the Engine wrote, so the Viewer verifies it, and a run of a requirement becomes a node of its solution as through
  ``live run`` (without printing anything: the Engine's output stays its own).
* **A command** (``command``: a lookup of the Engine, ``catalog``, ``schema``, ``--help``, ``results``...): one line of
  the channel's ``commands.jsonl`` (``record_command``), which the Viewer lists among its commands and counts as an
  event. The Kit's own commands that publish no attempt record one too (``kit_command``).

A process the Kit already feeds (the Engine a ``live run`` starts, the workers of a fed analysis) carries
``OS_OPTICS_KIT_LIVE_FED`` and is never fed twice. Everything here is total and best effort: a failure returns no
monitor or drops a record, never costs an evaluation, and the monitor decides nothing (no limits, no stop, no number).
"""

from __future__ import annotations

import atexit
from collections.abc import Mapping, Sequence
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
from typing import Any

__all__ = ["COMMANDS_FILE", "COMMAND_SCHEMA", "FED_ENV", "SCRIPT_ACTIVITY", "assessed", "better", "entry_label", "fed",
           "feed_channel", "kit_command", "provide", "read_commands", "record_command"]

#: Set for a process the Kit already feeds (its children inherit it): the provider gives it no monitor.
FED_ENV = "OS_OPTICS_KIT_LIVE_FED"
#: The channel's file of commands: one JSON line each, appended.
COMMANDS_FILE = "commands.jsonl"
COMMAND_SCHEMA = "os-optics-kit.live.command"
#: ``activity`` of a script's attempt (its start document; the hub and the page read it).
SCRIPT_ACTIVITY = "script"
_OFF = frozenset({"", "0", "false", "no", "off"})
#: Longest command line kept in a command record (characters of its label).
LABEL_MAX = 48
_KIT_SILENT = ("view", "live")  # the Viewer and the live channel's own commands are no work to show

_LOCK = threading.Lock()
_FEEDS: dict[str, Any] = {}   # (channel, kind) -> the feed of this process
_STATE: dict[str, Any] = {"published": False, "exit_code": None, "hooked": False}
#: How long ``provide`` keeps its answer of ``feed_channel`` for one folder and environment (seconds): the Engine asks
#: at every evaluation, and the answer takes a few ms of file lookups; short enough that a Viewer opened while a
#: script runs is found within a couple of seconds.
CHANNEL_TTL_S = 2.0
#: The environment the answer of ``feed_channel`` depends on (``channel.default_channel``, ``auto.enabled``,
#: ``channel.channels_root``): a change of any of them is a new question.
_CHANNEL_ENVS = ("OS_OPTICS_KIT_LIVE_AUTO", "OS_OPTICS_KIT_LIVE_CHANNEL", "DSH_OSO_DESIGN_ID",
                 "DSH_OSO_DESIGN_WORKSPACE", "DSH_OSO_DESIGN_VARIANT", "DSH_OSO_DESIGN_BASE",
                 "DSH_OSO_DESIGN_SOURCE", "DSH_OSO_DESIGN_DIR", "LOCALAPPDATA", "XDG_CACHE_HOME")
_CHANNELS: dict[tuple[Any, ...], tuple[float, Path | None]] = {}  # (folder, environment) -> (until, channel)


def fed(environ: Mapping[str, str] | None = None) -> bool:
    """Whether this process is one the Kit feeds already (``FED_ENV``)."""
    environ = os.environ if environ is None else environ
    return (environ.get(FED_ENV) or "").strip().lower() not in _OFF


def feed_channel(folder: str | os.PathLike | None, environ: Mapping[str, str] | None = None) -> Path | None:
    """The channel the work of ``folder`` (a Project's folder, else the current one) is fed to, or None (no feed):
    the one ``live run`` would use (``channel.default_channel``) when ``$OS_OPTICS_KIT_LIVE_AUTO`` asks for a feed or
    that channel exists; else the folder channel of the nearest ancestor a ``view --live`` kept (``FOLDER_MARK``)."""
    from . import auto
    from .channel import FOLDER_MARK, default_channel, folder_channel

    start = Path(folder) if folder is not None else Path.cwd()
    try:
        start = start.resolve()
        channel = default_channel(start / "project.json", environ)
    except Exception:  # noqa: BLE001 - a malformed binding, an unreadable folder: no feed
        return None
    if auto.enabled(environ) or channel.is_dir():
        return channel
    for parent in start.parents:
        kept = folder_channel(parent / "project.json")
        if (kept / FOLDER_MARK).is_file():
            return kept
    return None


def _cached_channel(folder: Path) -> Path | None:
    """``feed_channel(folder)``, kept for ``CHANNEL_TTL_S`` per folder (as named, made absolute without a lookup) and
    the environment it depends on (``_CHANNEL_ENVS``)."""
    environ = os.environ
    key = (os.path.abspath(folder), *(environ.get(name) for name in _CHANNEL_ENVS))
    now = time.monotonic()
    found = _CHANNELS.get(key)
    if found is not None and now < found[0]:
        return found[1]
    channel = feed_channel(folder)
    if len(_CHANNELS) > 64:
        _CHANNELS.clear()
    _CHANNELS[key] = (now + CHANNEL_TTL_S, channel)
    return channel


def entry_label(argv: Sequence[str] | None = None) -> str:
    """What a process is called on the Live page: ``python opt_asphere.py``, ``python -m pkg``, ``python -c``, or
    the console command with its subcommands (``os-optics-kit field-points``, ``os-optics-kit cases images``); at
    most ``LABEL_MAX`` characters."""
    from .capture import fitted_name

    argv = list(sys.argv if argv is None else argv)
    first = str(argv[0]) if argv else ""
    if first in ("", "-"):
        return "python"
    if first == "-c":
        return "python -c"
    path = Path(first)
    if path.name == "__main__.py" and path.parent.name:
        words = [f"python -m {path.parent.name}"]
    elif path.name.lower().endswith(".py"):
        return fitted_name(f"python {path.name}")
    else:
        words = [re.sub(r"\.(exe|cmd|bat|py)$", "", path.name, flags=re.IGNORECASE) or "python"]
    # (the Kit's command line names its command in argv[0] already, "os-optics-kit cases": one subcommand more)
    for token in argv[1:2 if " " in first else 3]:
        token = str(token)
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", token):
            break  # an option, a path, a value: the command line's words end there
        words.append(token)
    return fitted_name(" ".join(words))


def _entry_identity(argv: Sequence[str] | None = None) -> str:
    """What makes two processes the same entry script: its resolved path, else its label."""
    argv = list(sys.argv if argv is None else argv)
    first = str(argv[0]) if argv else ""
    if first.lower().endswith(".py") and Path(first).name != "__main__.py":
        with contextlib.suppress(OSError, ValueError):
            return Path(first).resolve().as_posix()
    return entry_label(argv)


def _case_id(identity: str, label: str, design: str | None) -> str:
    stem = re.sub(r"[^a-z0-9._-]+", "-", label.lower().removeprefix("python ")).strip("-._")[:44] or "script"
    digest = hashlib.sha1(f"{design or ''}/{identity}".encode("utf-8")).hexdigest()[:8]
    return f"script-{stem}-{digest}"


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _outcome(summary: Mapping[str, Any]) -> dict[str, Any]:
    """The part of an Engine ``finished`` summary the page reads: status, target counts, merit."""
    targets = summary.get("targets")
    counts = None
    if isinstance(targets, Mapping):
        counts = {key: _count(targets.get(key)) for key in ("declared", "met", "unmet", "indeterminate")}
    status = summary.get("status")
    return {"status": status if isinstance(status, str) else None, "targets": counts,
            "merit": _number(summary.get("merit"))}


def assessed(targets: Mapping[str, Any] | None) -> bool | None:
    """Whether an evaluation assessed its declared targets (``_outcome``'s ``targets``): None when it declares none;
    False when it declares some but assessed none (``met + unmet + indeterminate == 0``: nobody asked for the
    requirements), which is no "0 of N met"."""
    if not isinstance(targets, Mapping) or not _count(targets.get("declared")):
        return None
    return any(_count(targets.get(key)) for key in ("met", "unmet", "indeterminate"))


def better(candidate: Mapping[str, Any], best: Mapping[str, Any] | None) -> bool:
    """Whether the evaluation outcome ``candidate`` (``_outcome``) is better than ``best``: only a completed one
    counts, and never one whose declared targets were not assessed (``assessed``); more targets met first, then the
    lower merit."""
    if candidate.get("status") != "COMPLETED" or assessed(candidate.get("targets")) is False:
        return False
    if best is None:
        return True
    met = (candidate.get("targets") or {}).get("met", -1)
    best_met = (best.get("targets") or {}).get("met", -1)
    if met != best_met:
        return met > best_met
    merit, best_merit = candidate.get("merit"), best.get("merit")
    return merit is not None and (best_merit is None or merit < best_merit)


def _scope_fields(folder: Path) -> tuple[Any, dict[str, Any], str | None, str | None]:
    """``(scope, its fields, session, agent)`` of work in ``folder``: the requirement and solution a run there
    belongs to, the publishing conversation and the seat."""
    from . import capture

    scope = capture.run_scope(folder / "project.json")
    session, _from, _warning = capture.resolve_session(None)
    seat = (os.environ.get(capture.AGENT_ENV) or "").strip()
    return scope, scope.fields(), session, capture.fitted_name(seat) if seat else None


def _process_fields() -> dict[str, Any]:
    from ..study.store import process_state
    from . import registry

    started_at, started_t = registry._stamp()
    _alive, token = process_state(os.getpid())
    return {"started_at": started_at, "started_t": started_t, "pid": os.getpid(), "wrapper_pid": os.getpid(),
            "host": socket.gethostname(), "process_namespace": registry.process_namespace(), "process_started": token}


def _hook_exit() -> None:
    """Once per process: the attempts end when it exits (``atexit``), with 1 after an uncaught exception and 130
    after Ctrl-C (``sys.excepthook``), else 0."""
    if _STATE["hooked"]:
        return
    _STATE["hooked"] = True
    previous = sys.excepthook

    def hook(kind: Any, value: Any, traceback: Any) -> None:
        with contextlib.suppress(Exception):
            _STATE["exit_code"] = 130 if isinstance(value, KeyboardInterrupt) else 1
        previous(kind, value, traceback)

    sys.excepthook = hook
    atexit.register(close_all)


def close_all() -> None:
    """End every attempt this process published (``atexit``). Total."""
    with _LOCK:
        feeds = list(_FEEDS.values())
        _FEEDS.clear()
    code = _STATE["exit_code"] if isinstance(_STATE["exit_code"], int) else 0
    for feed in feeds:
        with contextlib.suppress(Exception):
            feed.finish(code)


class _Beater(threading.Thread):
    """The attempt's heartbeat every ``registry.BEAT_S`` seconds; each beat also lets a held ``evaluated`` record out."""

    def __init__(self, feed: Any, interval: float) -> None:
        super().__init__(name="os-optics-kit-live-provider-beat", daemon=True)
        self.feed, self.interval = feed, interval
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(self.interval):
            with contextlib.suppress(Exception):
                self.feed.writer.beat()
                self.feed.flush()

    def stop(self) -> None:
        self._stop_event.set()


class ScriptFeed:
    """One process's evaluations as one attempt of its entry script's case (module docstring)."""

    def __init__(self, channel: Path, folder: Path, argv: Sequence[str] | None = None) -> None:
        from . import registry
        from .activity import Feed

        self.channel = channel
        self._lock = threading.Lock()
        self.evaluations = 0
        self.best: dict[str, Any] | None = None
        self._held: dict[str, Any] | None = None
        self.label = entry_label(argv)
        scope, fields, session, agent = _scope_fields(folder)
        self.case_id = _case_id(_entry_identity(argv), self.label, scope.design)
        from .. import workflow_common as wc
        from .channel import make_channel

        make_channel(channel)
        folder_path = registry.case_dir(channel, self.case_id)
        (folder_path / "attempts").mkdir(parents=True, exist_ok=True)
        if registry.read_case(channel, self.case_id) is None:
            at, t = registry._stamp()
            wc.write_json_atomic(folder_path / "case.json", {
                "schema": registry.CASE_SCHEMA, "schema_version": registry.SCHEMA_VERSION, "case_id": self.case_id,
                "title": self.label, "created_at": at, "created_t": t, "created_by": agent, "created_session": session,
                "activity": SCRIPT_ACTIVITY, **registry.design_fields(scope.design, scope.variant, scope.solution)})
        self.writer = registry.AttemptWriter(channel, self.case_id, None)
        self.writer.begin({
            "label": self.label, "agent": agent, "session": session, "activity": SCRIPT_ACTIVITY, "project": None,
            "origin_dir": folder.as_posix(), "run_dir": None, **_process_fields(), "compute_budget": None,
            "wavelengths_nm": [], "changes": None, "engine_args": [], **fields})
        if self.writer.attempt is None:
            raise OSError(self.writer.error or "the channel takes no attempt")
        self.beater = _Beater(self, registry.BEAT_S)
        self.feed = Feed(self.writer, self.beater, folder.as_posix(), self.label)
        self.beater.start()
        self.writer.beat()
        _STATE["published"] = True

    def monitor(self) -> Any:
        return _monitor(self.record, self.finished)

    def record(self, report: Mapping[str, Any]) -> None:
        """One progress report: a held ``evaluated`` record goes first (it says more), then the report when the
        second still has room."""
        if self._held is not None:
            self.flush()
        self.feed.record(report)

    def finished(self, summary: Mapping[str, Any]) -> None:
        """One evaluation ended (the Engine's ``finished`` summary): counted, the best kept, an ``evaluated`` record
        written when the second has room (else held for the next chance)."""
        try:
            outcome = _outcome(summary)
            with self._lock:
                self.evaluations += 1
                if better(outcome, self.best):
                    self.best = {**outcome, "evaluation": self.evaluations, "t": round(time.time(), 3)}
                self._held = {"event": "evaluated", "evaluations": self.evaluations, **outcome,
                              "duration_s": _number(summary.get("duration_s")), "best": self.best}
            self.flush()
        except Exception:  # noqa: BLE001 - a summary never stops an evaluation
            pass

    def flush(self, force: bool = False) -> None:
        """Write the held ``evaluated`` record when the thinning lets it through (``force``: now)."""
        with self._lock:
            held = self._held
            if held is None:
                return
            feed = self.feed
            now = time.monotonic()
            with feed._lock:
                if feed._closed or (not force and now < feed._next):
                    return
                feed._next = now + 1.0 / _max_records()
                self._held = None
                feed._writer.event(held)

    def finish(self, exit_code: int) -> None:
        self.flush(force=True)
        self.feed.close(exit_code)


def _max_records() -> float:
    from .activity import MAX_RECORDS_S

    return MAX_RECORDS_S


_MONITOR_CLASS: list[Any] = []  # the class of the provided monitors, made once (it needs the Engine, which is present
#                                 whenever the Engine asks; the Kit's other commands import this module without it)


def _monitor_class() -> Any:
    if not _MONITOR_CLASS:
        from os_optics.run_monitor import RunMonitor

        class ProvidedMonitor(RunMonitor):
            """An Engine monitor that passes its progress reports on and its ``finished`` summary to
            ``on_finished``, and decides nothing: no limits, no refusal on an estimate, an interrupt the caller's."""

            def __init__(self, on_progress: Any, on_finished: Any) -> None:
                super().__init__(on_progress, preflight=False)
                self._on_finished = on_finished

            @property
            def stopped_by_interrupt(self) -> Any:  # hasattr() is False: KeyboardInterrupt goes on as without one
                raise AttributeError("stopped_by_interrupt")

            def finished(self, summary: Mapping[str, Any]) -> None:
                self._on_finished(summary)

        _MONITOR_CLASS.append(ProvidedMonitor)
    return _MONITOR_CLASS[0]


def _monitor(on_progress: Any, finished: Any) -> Any:
    """An Engine monitor that passes its progress reports to ``on_progress`` and its ``finished`` summary to
    ``finished``, and decides nothing (``_monitor_class``)."""
    return _monitor_class()(on_progress, finished)


# ---------------------------------------------------------------------------------------------- os-optics project run

_RUN_VALUE_OPTIONS = ("--out-dir", "--pattern-dir", "--status-contract", "--pupil-rays", "--ray-data",
                      "--max-memory-mib", "--max-artifact-mib", "--catalog", "--model-kind", "--configuration",
                      "--progress", "-o", "--output")


def run_plan(argv: Sequence[str] | None = None) -> tuple[Path, Path] | None:
    """``(project, out_dir)`` when this process is ``os-optics project run PROJECT --out-dir DIR`` (or ``python -m
    os_optics ...``), else None."""
    argv = list(sys.argv if argv is None else argv)
    tokens = [str(t) for t in argv[1:]]
    if len(tokens) < 3 or tokens[0] != "project" or tokens[1] != "run":
        return None
    project = out_dir = None
    index = 2
    while index < len(tokens):
        token = tokens[index]
        index += 1
        name, equals, value = token.partition("=")
        if token.startswith("--") and equals:
            if name == "--out-dir":
                out_dir = value
        elif token in _RUN_VALUE_OPTIONS:
            if index < len(tokens) and token == "--out-dir":
                out_dir = tokens[index]
            index += 1
        elif not token.startswith("-") and project is None:
            project = token
    if not project or not out_dir or not Path(project).is_file():
        return None
    return Path(project).resolve(), Path(out_dir).resolve()


def _exit_code(summary: Mapping[str, Any] | None) -> int:
    """The exit code an attempt of a run records from the Engine's summary of it: 0 every declared target met (or
    none), 1 one unmet, 2 one indeterminate; 130 stopped; 4 an error or no summary."""
    if not summary:
        return 4
    status = summary.get("status")
    if status == "STOPPED":
        return 130
    if status != "COMPLETED":
        return 4
    found = summary.get("targets")
    targets: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    if _count(targets.get("unmet")):
        return 1
    if _count(targets.get("indeterminate")):
        return 2
    return 0


class RunFeed:
    """``os-optics project run`` as the attempt ``live run`` makes of it (module docstring)."""

    def __init__(self, channel: Path, project: Path, out_dir: Path) -> None:
        from . import capture, registry
        from .channel import default_label, file_identity

        self.channel, self.project, self.run_dir = channel, project, out_dir
        self.data = project.read_bytes()
        self.project_sha256 = hashlib.sha256(self.data).hexdigest()
        _folder_scope, _fields, session, agent = _scope_fields(project.parent)
        scope = self.scope = capture.run_scope(project)  # the requirement of the Project's own workspace
        fields = scope.fields()
        budget, wavelengths = capture._project_facts(self.data)
        changes = capture._changes(project, self.project_sha256)
        case_id = capture._undeclared_case(channel, project, changes, scope.design, scope.solution)
        registration = registry.register(
            channel, case_id, project, self.data, default_title=capture.fitted_name(default_label(project)),
            agent=agent, changes=changes, session=session, design=scope.design, variant=scope.variant,
            solution=scope.solution, solution_case=capture._solution_case(project, case_id, scope.design,
                                                                          scope.solution), require_base=False)
        self.case_id = registration.case_id
        self.manifest_before = file_identity(out_dir / "manifest.json")
        self.writer = registry.AttemptWriter(channel, self.case_id, registration.version_id)
        self.writer.begin({
            "label": None, "agent": agent, "session": session, "project": project.as_posix(),
            "project_sha256": self.project_sha256, "document_sha256": registration.document_sha256,
            "engine_project": project.as_posix(), "run_dir": out_dir.as_posix(), **_process_fields(),
            "compute_budget": budget, "wavelengths_nm": wavelengths, "changes": changes, "engine_args": [], **fields})
        if self.writer.attempt is None:
            raise OSError(self.writer.error or "the channel takes no attempt")
        from .activity import Feed

        self.beater = _Beater(self, registry.BEAT_S)
        self.feed = Feed(self.writer, self.beater, out_dir.as_posix(), "run")
        self.beater.start()
        self.writer.beat()
        self.summary: dict[str, Any] | None = None
        self._ended = False
        _STATE["published"] = True

    def monitor(self) -> Any:
        return _monitor(self.feed.record, self.finished)

    def finished(self, summary: Mapping[str, Any]) -> None:
        with contextlib.suppress(Exception):
            self.summary = dict(summary)

    def flush(self) -> None:
        pass

    def finish(self, _process_code: int) -> None:
        """The end record when the process exits: the run it wrote (its manifest moved into place), bound to the
        registered bytes; a run of a requirement then becomes a node of its solution (as ``live run`` does)."""
        if self._ended:
            return
        self._ended = True
        from . import capture
        from .channel import file_identity

        with contextlib.suppress(Exception):
            self.beater.stop()
        code = _exit_code(self.summary)
        outcome = "COMPLETED" if code in (0, 1, 2) else "CANCELLED" if code == 130 else None
        manifest_after = file_identity(self.run_dir / "manifest.json")
        run_manifest = manifest_after if manifest_after != self.manifest_before else None
        run_sha = binding = None
        if run_manifest is not None:
            run_sha, binding = capture._input_binding(self.run_dir, self.data, self.project_sha256)
        with self.feed._lock:
            self.feed._closed = True
        self.writer.end(exit_code=code, run_dir=self.run_dir.as_posix(), execution_outcome=outcome,
                        run_manifest=run_manifest, run_project_sha256=run_sha, input_binding=binding)
        if self.scope.design and binding == "exact" and code in capture.RESULT_EXIT_CODES \
                and outcome in capture.RESULT_OUTCOMES and self.writer.attempt is not None:
            with contextlib.suppress(Exception):
                found = capture.run_node(self.project, self.run_dir, self.scope, label=None, original=self.project,
                                         attempt=(self.channel, self.case_id, self.writer.attempt))
                node = found.get("node")
                if node is not None and found.get("linked_attempt") is None:
                    capture._link_node(self.channel, self.case_id, self.writer.attempt, node["node_id"])


# ---------------------------------------------------------------------------------------------------------- commands

class _CommandMonitor:
    """The ``command`` kind's monitor: nothing to follow; its ``finished`` summary is the command's record."""

    def __init__(self, channel: Path, folder: Path) -> None:
        self.channel, self.folder = channel, folder

    def enter(self, name: str, total: int | None, unit: str) -> None:
        pass

    def leave(self, name: str) -> None:
        pass

    def unwind(self, name: str) -> None:
        pass

    def step(self, count: int) -> None:
        pass

    def finished(self, summary: Mapping[str, Any]) -> None:
        found = summary.get("argv")
        argv: Sequence[Any] = found if isinstance(found, (list, tuple)) else []
        words = [str(w) for w in argv if isinstance(w, str)][:2]
        record_command(self.channel, "os-optics " + " ".join(words) if words else "os-optics", words,
                       summary.get("exit_code"), summary.get("duration_s"), folder=self.folder)


def record_command(channel: Path, label: str, argv: Sequence[str], exit_code: Any, duration_s: Any, *,
                   folder: Path | None = None) -> bool:
    """Append one command to the channel's ``commands.jsonl`` (one line, one write): its label (the command line's
    first words), exit code, duration, and the conversation, seat, requirement and solution of the work, as an
    attempt records them. False when nothing was written. Total."""
    try:
        from .capture import fitted_name
        from .channel import make_channel

        if not channel.is_dir():
            make_channel(channel)
        _scope, fields, session, agent = _scope_fields(folder if folder is not None else Path.cwd())
        line = {"schema": COMMAND_SCHEMA, "t": round(time.time(), 3), "label": fitted_name(label)[:LABEL_MAX],
                "argv": [str(a)[:64] for a in list(argv)[:4]],
                "exit_code": exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None,
                "duration_s": _number(duration_s), "session": session, "agent": agent, "pid": os.getpid(), **fields}
        data = (json.dumps(line, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
        with open(channel / COMMANDS_FILE, "ab") as handle:
            handle.write(data)
        return True
    except Exception:  # noqa: BLE001 - a command is never a reason for anything to fail
        return False


def read_commands(channel: str | os.PathLike, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """The command records of ``channel`` from byte ``offset`` (complete lines only) and the offset after them.
    A line that is not a command record is skipped. Total."""
    path = Path(channel) / COMMANDS_FILE
    try:
        with open(path, "rb") as handle:
            handle.seek(offset)
            data = handle.read()
    except OSError:
        return [], offset
    cut = data.rfind(b"\n")
    if cut < 0:
        return [], offset
    out: list[dict[str, Any]] = []
    for raw in data[:cut].split(b"\n"):
        try:
            record = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("schema") == COMMAND_SCHEMA and _number(record.get("t")) is not None:
            out.append(record)
    return out, offset + cut + 1


def kit_command(name: str, rest: Sequence[str], exit_code: int, duration_s: float) -> None:
    """The Kit's own command ``os-optics-kit NAME REST`` as a command record, where the feed is on and the command
    published no attempt of its own (the Viewer's and the channel's own commands record none). Total."""
    try:
        if name in _KIT_SILENT or _STATE["published"] or fed():
            return
        channel = feed_channel(None)
        if channel is None:
            return
        words = [name] + [w for w in list(rest)[:1] if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", str(w))]
        record_command(channel, "os-optics-kit " + " ".join(words), words, exit_code, duration_s)
    except Exception:  # noqa: BLE001
        pass


# ----------------------------------------------------------------------------------------------------- the provider

def provide(kind: str, origin_dir: Any = None) -> Any:
    """The entry point (``os_optics.monitor_providers``): a monitor for an evaluation (``run``, ``evaluate``) or a
    command (``command``) of ``origin_dir``'s work, or None where there is no feed (module docstring). Total."""
    try:
        if fed() or kind not in ("run", "evaluate", "command"):
            return None
        folder = Path(origin_dir) if origin_dir is not None else Path.cwd()
        if kind == "command":
            channel = _cached_channel(folder)
            return _CommandMonitor(channel, folder) if channel is not None else None
        planned = run_plan() if kind == "run" else None
        channel = _cached_channel(planned[0].parent if planned is not None else folder)
        if channel is None:
            return None
        key = f"{channel.as_posix()}|{'run' if planned is not None else 'script'}"
        with _LOCK:
            feed = _FEEDS.get(key)
            if feed is None:
                feed = RunFeed(channel, *planned) if planned is not None else ScriptFeed(channel, folder)
                _FEEDS[key] = feed
                _hook_exit()
        return feed.monitor()
    except Exception:  # noqa: BLE001 - no monitor is never a reason for an evaluation not to run
        return None
