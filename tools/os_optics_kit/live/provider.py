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
  process, shared by the ``multiprocessing`` workers it starts (``ScriptFeed``), in a case of its own per entry
  script (``python opt_asphere.py``; the Kit's own analysis commands by their command line, ``os-optics-kit
  field-points``). Its records are the Engine's progress records of every evaluation, thinned to
  ``activity.MAX_RECORDS_S`` a second, and one ``evaluated`` record per finished evaluation the thinning lets
  through, which carries the count, the evaluation's outcome and the best one so far (``best``: the most targets met,
  then the lowest merit). The attempt ends when the process exits, with its exit code (``ERROR_EXIT`` for 0 after a
  failed last evaluation), or once nothing was evaluated for ``IDLE_S`` (a notebook, a REPL, the Viewer after ``view
  --evaluate``): the next evaluation then opens a new attempt. It registers no version and names no Project: scripts
  are exploration, never a node.
* **A run** (``run``, in an ``os-optics project run PROJECT --out-dir DIR`` process): the attempt ``live run`` would
  make, registered with the Project's bytes before the Engine traces; its end (when the process exits) names the run
  the Engine wrote, so the Viewer verifies it, and a run of a requirement becomes a node of its solution as through
  ``live run`` (without printing anything: the Engine's output stays its own).
* **A command** (``command``: a lookup of the Engine, ``catalog``, ``schema``, ``--help``, ``results``...): one line of
  the channel's ``commands.jsonl`` (``record_command``), which the Viewer lists among its commands and counts as an
  event. The Kit's own commands that publish no attempt record one too (``kit_command``). A file that has grown past
  ``COMMANDS_MAX_BYTES`` becomes ``commands.1.jsonl``, in place of the one before it.

A process the Kit already feeds (the Engine a ``live run`` starts, the workers of a fed analysis) carries
``OS_OPTICS_KIT_LIVE_FED`` and is never fed twice. Everything here is total and best effort: a failure returns no
monitor or drops a record, never costs an evaluation, and the monitor decides nothing (no limits, no stop, no number).
"""

from __future__ import annotations

import atexit
from collections.abc import Iterator, Mapping, Sequence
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
from typing import Any, BinaryIO

__all__ = ["COMMANDS_FILE", "COMMAND_SCHEMA", "CommandTail", "FED_ENV", "SCRIPT_ACTIVITY", "assessed", "better",
           "entry_label", "fed", "feed_channel", "kit_command", "provide", "read_commands", "record_command"]

#: Set for a process the Kit already feeds (its children inherit it): the provider gives it no monitor.
FED_ENV = "OS_OPTICS_KIT_LIVE_FED"
#: The channel's file of commands: one JSON line each, appended.
COMMANDS_FILE = "commands.jsonl"
#: The commands before those of ``COMMANDS_FILE``, once that file reached ``COMMANDS_MAX_BYTES`` (some 3000 commands).
EARLIER_COMMANDS_FILE = "commands.1.jsonl"
COMMANDS_MAX_BYTES = 1 << 20
COMMAND_SCHEMA = "os-optics-kit.live.command"
#: ``activity`` of a script's attempt (its start document; the hub and the page read it).
SCRIPT_ACTIVITY = "script"
#: Seconds without an evaluation after which a script's attempt ends (the next evaluation opens a new one).
IDLE_S = 60.0
#: The open attempts of a script's case, shared by the processes that write them (``ScriptFeed``).
OPEN_FILE = "open.json"
#: How long a process waits for its turn at ``OPEN_FILE``: to join or leave an attempt, and to write one record (an
#: evaluation waits meanwhile: a second try only, and then none before the next record is due).
JOIN_WAIT_S, WRITE_WAIT_S = 5.0, 0.005
#: The exit code of an attempt whose process exits with 0 after a failed last evaluation (as ``_exit_code``).
ERROR_EXIT = 4
_OFF = frozenset({"", "0", "false", "no", "off"})
#: Longest command line kept in a command record (characters of its label).
LABEL_MAX = 48
_KIT_SILENT = ("view", "live")  # the Viewer and the live channel's own commands are no work to show

_LOCK = threading.Lock()
_FEEDS: dict[str, Any] = {}   # (channel, kind) -> the feed of this process
_STATE: dict[str, Any] = {"published": False, "exit_code": None, "hooked": False, "root": None, "leaving": None,
                         "interrupted": False, "tool": None,
                         "before_prompt": None, "returned": False}
#: The name the Kit's ``sys.monitoring`` tool id is taken under (``_watch_exit``, from Python 3.12).
_TOOL_NAME = "os-optics-kit live"
#: From Python 3.14 CPython notes an unhandled ``KeyboardInterrupt`` only where it shows one itself (``PyErr_Print``:
#: one that leaves the code it runs, a statement at the basic REPL's prompt, the script of ``python -i``; a Ctrl-C at
#: that prompt; one raised by the ``sys.excepthook`` it calls), and nothing undoes it but a ``SystemExit``: the
#: process dies by SIGINT at the end of the session (``_STATE["interrupted"]``, kit#367). Before, any code it runs
#: itself notes or undoes it, also an ``exec`` of a string, and Ctrl-C at a prompt does neither.
_STICKY = sys.version_info >= (3, 14)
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
_CHANNELS_KEPT = 256  # the folders asked about last


def fed(environ: Mapping[str, str] | None = None) -> bool:
    """Whether this process is one the Kit feeds already (``FED_ENV``)."""
    environ = os.environ if environ is None else environ
    return (environ.get(FED_ENV) or "").strip().lower() not in _OFF


def feed_channel(folder: str | os.PathLike | None, environ: Mapping[str, str] | None = None) -> Path | None:
    """The channel the work of ``folder`` (a Project's folder, else the current one) is fed to, or None (no feed):
    the one ``live run`` would use (``channel.default_channel``) when ``$OS_OPTICS_KIT_LIVE_AUTO`` asks for a feed or
    that channel exists; else the folder channel a ``view --live`` kept for the folder above (``FOLDER_MARK``; no
    further up: a home folder or a drive root the Viewer was once opened in takes no part of what lies below it)."""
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
    kept = folder_channel(start.parent / "project.json")
    return kept if (kept / FOLDER_MARK).is_file() else None


def _cached_channel(folder: Path) -> Path | None:
    """``feed_channel(folder)``, kept for ``CHANNEL_TTL_S`` per folder (as named, made absolute without a lookup) and
    the environment it depends on (``_CHANNEL_ENVS``)."""
    environ = os.environ
    key = (os.path.abspath(folder), *(environ.get(name) for name in _CHANNEL_ENVS))
    now = time.monotonic()
    with _LOCK:
        found = _CHANNELS.pop(key, None)
        if found is not None and now < found[0]:
            _CHANNELS[key] = found  # the last one asked about
            return found[1]
    channel = feed_channel(folder)
    with _LOCK:
        _CHANNELS.pop(key, None)
        _CHANNELS[key] = (now + CHANNEL_TTL_S, channel)
        while len(_CHANNELS) > _CHANNELS_KEPT:
            del _CHANNELS[next(iter(_CHANNELS))]  # the one asked about longest ago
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


def _worker_parent() -> Any:
    """The process that started this one as a ``multiprocessing`` worker, or None."""
    process = sys.modules.get("multiprocessing.process")  # loaded in every worker
    return process.parent_process() if process is not None else None


def _process_fields(pid: int | None = None) -> dict[str, Any]:
    from ..study.store import process_state
    from . import registry

    pid = os.getpid() if pid is None else pid
    started_at, started_t = registry._stamp()
    _alive, token = process_state(pid)
    return {"started_at": started_at, "started_t": started_t, "pid": pid, "wrapper_pid": pid,
            "host": socket.gethostname(), "process_namespace": registry.process_namespace(), "process_started": token}


def _hook_exit() -> None:
    """The attempts end when the process exits (``atexit``; a ``multiprocessing`` worker runs its own finalizers and
    may skip those), with its exit code: 1 after an uncaught exception and 130 after Ctrl-C (``sys.excepthook``),
    that of a ``SystemExit`` (``_watch_exit``), else 0; None where it cannot be known (``exit_code``). In a REPL or
    under ``python -i`` an exception at the prompt (or one that leaves the script) does not end the process, so
    ``sys.excepthook`` notes nothing there (kit#362)."""
    if _worker_parent() is not None and not _STATE.get("finalizer"):
        from multiprocessing import util

        _STATE["finalizer"] = True
        util.Finalize(None, close_all, exitpriority=0)
    if _STATE["hooked"]:
        return
    _STATE["hooked"] = True
    previous = sys.excepthook

    def hook(kind: Any, value: Any, traceback: Any) -> None:
        with contextlib.suppress(Exception):
            if not _at_a_prompt(traceback):
                _STATE["exit_code"] = 130 if isinstance(value, KeyboardInterrupt) else 1
            elif _STATE.get("root") is not None and _interactive():
                # A statement that caught sys.exit and failed went back to the prompt (kit#367).
                _STATE["exit_code"] = None
            elif _STICKY and isinstance(value, KeyboardInterrupt):
                _shown(sys._getframe().f_back)
        if previous is not sys.__excepthook__ or _STICKY:
            previous(kind, value, traceback)
            return
        # CPython's own display of an exception keeps its note of an interrupted statement, though on Python 3.13
        # it imports ``traceback``, which evaluates strings (``_watch_exit``)
        interrupted = _STATE.get("interrupted")
        try:
            previous(kind, value, traceback)
        finally:
            with contextlib.suppress(Exception):
                if _STATE.get("interrupted") != interrupted:
                    _interrupted(bool(interrupted))

    sys.excepthook = hook
    _STATE["excepthook"] = hook
    with contextlib.suppress(Exception):
        _watch_exit()
    if _STICKY:
        with contextlib.suppress(Exception):
            _STATE["interrupted"] = _STATE["interrupted"] or _shown_before()
    atexit.register(_close_at_exit)


def _watch_exit(legacy: bool | None = None) -> None:
    """Note the code of the ``SystemExit`` that ends the process: neither ``atexit`` nor ``sys.excepthook`` sees it.
    ``sys.monitoring`` tells of an exception that leaves the outermost frame, and costs nothing while none is raised.
    Before Python 3.12 (``legacy``), ``sys.exit`` starts watching the main thread's outermost frame for ``SystemExit``,
    including a later one that replaces it. Once the frame is done, its last instruction tells a return (exit 0, also
    after a ``SystemExit`` that was caught) from an exception that left it. One the watch missed (a ``raise SystemExit``
    alone, or a ``sys.exit(main())`` looked up before the first evaluation, as console scripts do) leaves the exit code
    unknown (``exit_code``), never 0 (kit#336). Only that outermost frame is kept, never the frames ``sys.exit`` was
    called from, which would keep their locals alive after the ``SystemExit`` was caught. Under ``python -i`` a
    ``SystemExit`` that leaves the script (a file, ``-c`` or ``-m``: ``_the_script``) ends no process: the session
    goes on to its prompt, and only how the session ends counts (kit#365), also with ``PYTHONINSPECT``
    (``_inspected``, kit#367). From Python 3.12 an interrupted statement at the prompt is followed too
    (``_interrupted``): CPython dies by SIGINT when the session ends before another statement runs
    (``_STATE["interrupted"]``, kit#367). The callbacks are total: no error of the Kit's reaches the code being run."""
    main = threading.main_thread()

    def note(code: Any, frame: Any) -> None:
        """``frame``: the main thread's outermost frame, which the ``SystemExit`` leaves (or is raised in)."""
        if threading.current_thread() is main and not (_inspected() and _the_script(frame)):
            _STATE["exit_code"] = 0 if code is None else int(code) if isinstance(code, int) else 1
            _STATE["leaving"] = frame
            # From Python 3.14 the REPL that follows a script (``-i``, ``PYTHONINSPECT``) returns on a ``SystemExit``
            # at its prompt: the process exits 0 or 1, and dies by SIGINT where CPython noted an interrupt (kit#367)
            _STATE["returned"] = _STICKY and _the_repl_after_a_script(frame)
            if _STATE["returned"]:
                _STATE["exit_code"] = 1 if _STATE["exit_code"] else 0
            # From Python 3.14 a ``SystemExit`` that leaves a script which set ``PYTHONINSPECT`` itself ends the
            # process from a file or ``-c``, and goes on to the prompt from ``-m``: at the exit, ``sys.ps1`` tells
            # whether the prompt opened since (``exit_code``), unless it was set already (kit#367)
            _STATE["before_prompt"] = (hasattr(sys, "ps1") if _STICKY and _interactive() and _the_script(frame)
                                       else None)

    if sys.version_info < (3, 12) if legacy is None else legacy:
        # (imported now, for ``_returned``: on any Python, after an uncaught KeyboardInterrupt, a module imported
        # afresh at exit that evaluates a string as ``dis`` does makes the process exit with 1 instead of dying by
        # SIGINT, kit#365)
        import dis  # noqa: F401

        leave = sys.exit

        def ignore_calls(*_args: Any) -> None:
            # Enable the outer frame's local trace only. Never trace calls made by the script.
            return None

        def observe(frame: Any, event: str, arg: Any) -> Any:
            # A named re-raise and a new SystemExit both move the last instruction. Read the exception
            # that actually reaches this frame, keeping only its code.
            with contextlib.suppress(Exception):
                if event == "exception" and isinstance(arg[1], SystemExit):
                    note(arg[1].code, frame)
                    # A bare raise emits no exception event. If exits nest, follow the handler until
                    # it resumes the outer exception (or leaves both handlers).
                    if isinstance(sys.exception(), SystemExit):
                        frame.f_trace_lines = True
                elif event == "line":
                    handled = sys.exception()
                    if isinstance(handled, SystemExit):
                        note(handled.code, frame)
                    elif handled is None:
                        frame.f_trace_lines = False
                elif event == "return" and sys.gettrace() is ignore_calls:
                    sys.settrace(None)
            return observe

        def leaving(code: Any = None, /) -> Any:
            with contextlib.suppress(Exception):
                if threading.current_thread() is main and sys.gettrace() is None:
                    outer = sys._getframe(1)
                    while outer.f_back is not None:
                        outer = outer.f_back
                    # Leave a debugger's trace alone. Without a trace an unseen exit stays unknown.
                    if outer.f_trace is None and not (_inspected() and _the_script(outer)):
                        sys.settrace(ignore_calls)
                        outer.f_trace_lines = False
                        outer.f_trace = observe
                    del outer
            leave(code)

        sys.exit = leaving
        frame = sys._current_frames().get(main.ident) if main.ident is not None else None
        while frame is not None and frame.f_back is not None:
            frame = frame.f_back
        _STATE["root"] = frame
        return
    if sys.version_info >= (3, 12):
        monitoring = sys.monitoring
        events = monitoring.events

        def unwound(_code: Any, _offset: int, exc: BaseException) -> None:
            """Every frame an exception leaves: total, so that no error of the Kit's reaches the code being run."""
            kind = type(exc)
            if kind is not KeyboardInterrupt and not issubclass(kind, SystemExit):
                return None  # the fast path: any other exception
            try:
                frame = sys._getframe(1)
                if kind is not KeyboardInterrupt:
                    if frame.f_back is None:
                        note(exc.code, frame)
                elif _STICKY:
                    if frame.f_back is None and threading.current_thread() is main and _interactive() \
                            and _shows_it(frame):
                        _interrupted(True)
                elif _interactive():
                    # CPython dies by SIGINT at the end when the last code it evaluated itself (``_evaluated``;
                    # ``-m``: ``runpy``) ended by exactly this exception, and every later such code (a statement,
                    # also an empty one, an ``exec``/``eval`` of a string) undoes that: a statement at the prompt
                    # that fails or exits after it, or the import of ``rlcompleter`` before the first prompt (kit#367)
                    runpy = sys.modules.get("runpy")
                    if _evaluated(frame) or frame.f_back is None and runpy is not None \
                            and frame.f_code is runpy._run_module_as_main.__code__:
                        _interrupted(True)
            except Exception:  # noqa: BLE001
                pass
            return None

        def started(code: Any, _offset: int) -> Any:
            """Only while ``_STATE["interrupted"]``: the next code CPython evaluates itself undoes it. Total."""
            try:
                if code.co_name != "<module>":
                    return monitoring.DISABLE
                if _evaluated(sys._getframe(1)):
                    _interrupted(False)
            except Exception:  # noqa: BLE001
                pass
            return None

        for tool in (4, 3):  # the ids Python reserves for no kind of tool
            if monitoring.get_tool(tool) is None:
                monitoring.use_tool_id(tool, _TOOL_NAME)
                monitoring.register_callback(tool, events.PY_UNWIND, unwound)
                monitoring.register_callback(tool, events.PY_START, started)
                monitoring.set_events(tool, events.PY_UNWIND)
                _STATE["tool"] = tool
                return


def _the_repl_after_a_script(frame: Any) -> bool:
    """Whether the main thread's outermost ``frame`` runs the REPL of Python 3.13 after a script (a file, ``-c`` or
    ``-m``: ``sys.argv[0]``), not alone; from Python 3.14 CPython calls ``_pyrepl.main.interactive_console`` itself.
    Total."""
    try:
        code = frame.f_code
        return code.co_name == "interactive_console" and frame.f_globals.get("__name__") == "_pyrepl.main" \
            and sys.argv[:1] not in ([], [""])
    except Exception:  # noqa: BLE001
        return False


def _evaluated(frame: Any) -> bool:
    """Whether ``frame`` runs code that CPython evaluates itself, and after which it notes whether a
    ``KeyboardInterrupt`` ended it: module code with no caller (a statement at the prompt, the script of a file or
    ``-c``) or compiled from a string (``exec``, ``eval``)."""
    code = frame.f_code
    return code.co_name == "<module>" and (frame.f_back is None or code.co_filename == "<string>")


def _interrupted(on: bool) -> None:
    """Note (``on``) or undo a statement that a ``KeyboardInterrupt`` ended (``_watch_exit``, from Python 3.12): while
    one is noted, the start of any module code is watched too."""
    _STATE["interrupted"] = on
    tool = _STATE.get("tool")
    if tool is None or sys.version_info < (3, 12):
        return
    monitoring = sys.monitoring
    if monitoring.get_tool(tool) != _TOOL_NAME:
        return  # the id was freed and taken by another tool since: its events are its own
    events = monitoring.events
    monitoring.set_events(tool, events.PY_UNWIND | (events.PY_START if on and not _STICKY else 0))


def _shows_it(frame: Any) -> bool:
    """From Python 3.14 (``_STICKY``): whether CPython shows itself an exception that leaves the main thread's
    outermost ``frame``: module code (a statement at the basic REPL's prompt, the script of a file or ``-c``, the file
    of ``PYTHONSTARTUP``), ``runpy``'s of ``-m`` (also the one that runs the REPL of Python 3.13), or the
    ``sys.excepthook`` it calls; not a ``__del__`` or a signal handler, whose exception goes elsewhere."""
    code = frame.f_code
    if code.co_name == "<module>":
        return True
    runpy = sys.modules.get("runpy")
    if runpy is not None and code is runpy._run_module_as_main.__code__:
        return True
    hook = sys.excepthook
    return code is getattr(getattr(hook, "__func__", hook), "__code__", None)


def _shown(caller: Any) -> None:
    """From Python 3.14 (``_STICKY``): a ``KeyboardInterrupt`` reached the Kit's ``sys.excepthook`` at a prompt,
    called by ``caller`` (None: by CPython itself, which then notes it, also a Ctrl-C at the basic REPL's prompt that
    no code saw). A console of ``code`` (``code.interact``, the REPL of Python 3.13) shows its own, which CPython does
    not note; any other caller may be CPython's ``PyErr_Print`` below Python code, which cannot be told: unknown."""
    if threading.current_thread() is not threading.main_thread() or not _interactive():
        return
    if caller is None:
        _interrupted(True)
    elif caller.f_globals.get("__name__") != "code" and _STATE.get("interrupted") is False:
        _STATE["interrupted"] = None


def _shown_before() -> bool | None:
    """From Python 3.14 (``_STICKY``), as the exit is first watched: whether CPython has noted an unhandled
    ``KeyboardInterrupt`` already. Not while the script runs, before any prompt; at a prompt only where it has shown
    no exception at all (no ``sys.last_exc``), else unknown (None): a later one replaces what it noted. Total."""
    try:
        if not _interactive():
            return False
        main = threading.main_thread().ident
        frame = sys._current_frames().get(main) if main is not None else None
        while frame is not None and frame.f_back is not None:
            frame = frame.f_back
        if frame is not None and _the_script(frame):
            return False
        return None if any(hasattr(sys, name) for name in ("last_exc", "last_value", "last_type")) else False
    except Exception:  # noqa: BLE001
        return None


def _returned(frame: Any) -> bool | None:
    """Whether the main thread's outermost ``frame`` returned (True) or an exception left it (False), from its last
    instruction; None while it still runs, or where that cannot be told. Total."""
    try:
        import dis

        main = threading.main_thread().ident
        current = sys._current_frames().get(main) if main is not None else None
        while current is not None:
            if current is frame:
                return None
            current = current.f_back
        if frame.f_lasti < 0:
            return None
        return dis.opname[frame.f_code.co_code[frame.f_lasti]] in ("RETURN_VALUE", "RETURN_CONST")
    except Exception:  # noqa: BLE001
        return None


def exit_code() -> int | None:
    """The exit code the attempts end with (``_hook_exit``): the code noted, 0 when none was; None when the process is
    known to end by a ``SystemExit`` whose code was not seen (``_watch_exit``, before Python 3.12). In a REPL or under
    ``python -i`` before Python 3.12 only a code observed after a ``sys.exit`` in that statement counts, and only
    when it ended the session. Otherwise the code is unknown (None), also at a plain end of input. An
    exception at the prompt is noted as nothing, since the session goes on after it, and so is a ``SystemExit`` that
    leaves the script of ``python -i``. From Python 3.12 a session that ends right after an interrupted statement at
    the prompt dies by SIGINT, 130 (``_watch_exit``, kit#367); from Python 3.14, whose patch releases differ there,
    a session after a ``KeyboardInterrupt`` CPython showed (``_STICKY``), or a ``SystemExit`` at the prompt of the REPL
    that follows a script, is unknown."""
    code, root = _STATE["exit_code"], _STATE.get("root")
    if _STICKY and _interactive() and (_STATE.get("interrupted") or _STATE.get("returned")):
        # Python 3.14's patch releases differ in how such a session ends (after a KeyboardInterrupt CPython showed,
        # or a SystemExit at the prompt of the REPL that follows a script): unknown, never a wrong number (kit#371)
        return None
    if root is not None and _interactive():
        # In a REPL or under ``python -i`` the frame watched is the statement that ran the first evaluation, which
        # returns long before the process ends: only a noted code says anything, else the code is unknown.
        leaving = _STATE.get("leaving")
        if not isinstance(code, int) or leaving is not None and _returned(leaving) is not False:
            return None
        return code
    if root is not None:
        returned = _returned(root)
        if returned:
            return 0  # the outermost frame returned: whatever ``sys.exit`` was caught on the way, the process exits 0
        if returned is False and not isinstance(code, int):
            return None
    before_prompt = _STATE.get("before_prompt")
    if before_prompt is not None and isinstance(code, int):
        if before_prompt:
            return None  # a prompt the script opened (``code.interact``) also sets it: whether the process ended there
        if hasattr(sys, "ps1"):
            code = None  # the prompt opened after the script: how the session ended counts
    if isinstance(code, int) and _STATE.get("returned"):
        interrupted = _STATE.get("interrupted")
        return 130 if interrupted else None if interrupted is None else code
    if not isinstance(code, int):
        interrupted = _STATE.get("interrupted")
        if interrupted:
            return 130
        hook = _STATE.get("excepthook")
        if _STICKY and hook is not None and _interactive() and (interrupted is None or sys.excepthook is not hook):
            # (from Python 3.14 a Ctrl-C at the basic REPL's prompt is seen by the Kit's ``sys.excepthook`` alone, and
            # what CPython noted before the exit was first watched only in part: ``_shown_before``)
            return None
    return code if isinstance(code, int) else 0


def _at_a_prompt(traceback: Any) -> bool:
    """Whether an uncaught exception leaves the session going on: under ``python -i`` or in a REPL (``_interactive``),
    or one shown by a console the script opened (``code.interact``): its outermost frame then still has a caller,
    the console's, while an exception that leaves the script has unwound to a frame with none and ends the process."""
    if _interactive():
        return True
    if not hasattr(sys, "ps1"):
        return False
    if traceback is None:
        return True  # Python 3.13's console shows a SyntaxError typed there without one; one leaving a script has one
    return traceback.tb_frame.f_back is not None


def _the_script(frame: Any) -> bool:
    """Whether the main thread's outermost ``frame`` runs the script itself, which ``python -i`` runs before its
    prompt: a file (the code of the ``__main__`` module it runs in), ``-c`` (``<string>``) or ``-m`` (``runpy``'s,
    unless it runs the prompt, ``_pyrepl``); not a statement typed at the prompt (``<stdin>``, ``<python-input-0>``)
    or the prompt's own code. Total: False where it cannot tell."""
    try:
        code = frame.f_code
        if code.co_name == "<module>":
            # the frame's own ``__file__``, not that of the ``__main__`` module at the time, which ``runpy.run_path``
            # replaces while it runs another file (kit#367)
            return code.co_filename == "<string>" or code.co_filename == frame.f_globals.get("__file__")
        runpy = sys.modules.get("runpy")
        return runpy is not None and code is runpy._run_module_as_main.__code__ \
            and frame.f_locals.get("mod_name") != "_pyrepl"
    except Exception:  # noqa: BLE001
        return False


def _interactive() -> bool:
    """Whether this process reads statements from a prompt (a REPL, ``python -i``): its main frame is not its end. A
    console a script opened (``code.interact``, also from ``-c`` or ``-m``) leaves ``sys.ps1`` set, but the script
    goes on to its own end; a REPL's ``sys.argv[0]`` is empty. ``PYTHONINSPECT`` also opens the prompt after the
    script, as ``-i`` does, where the input is a terminal: set from the start, or by the script, which Python reads
    once the script is done (kit#367)."""
    if _inspected() or hasattr(sys, "ps1") and sys.argv[:1] in ([], [""]):
        return True
    return _inspect_set() and _a_terminal()


def _inspected() -> bool:
    """Whether a ``SystemExit`` that leaves the script goes on to the prompt instead of ending the process
    (``_watch_exit``): under ``-i``, or with ``PYTHONINSPECT`` and a terminal for input, set from the start or, from
    Python 3.13, by the script (kit#367); from Python 3.14 a script that sets it itself goes on to the prompt only
    when ``sys.ps1`` says so at the exit (``_watch_exit``)."""
    if getattr(sys.flags, "interactive", 0):
        return True
    inspect = getattr(sys.flags, "inspect", 0) or (3, 13) <= sys.version_info < (3, 14) and _inspect_set()
    return bool(inspect) and _a_terminal()


def _inspect_set() -> bool:
    """Whether ``PYTHONINSPECT`` is set now, as Python reads it (not under ``-E``)."""
    return bool(os.environ.get("PYTHONINSPECT")) and not sys.flags.ignore_environment


def _a_terminal() -> bool:
    """Whether the standard input Python reads its prompt from is a terminal. Total."""
    try:
        return os.isatty(0)
    except Exception:  # noqa: BLE001
        return False


def _forked() -> None:
    """A forked child has the parent's feeds without their threads: it starts with none (a worker joins the parent's
    attempt at its first evaluation), and with no exit code or interrupted statement of the parent's noted."""
    global _LOCK
    _LOCK = threading.Lock()
    _FEEDS.clear()
    interrupted = _STATE.get("interrupted")
    _STATE.update(exit_code=None, finalizer=False, leaving=None, interrupted=False, before_prompt=None,
                  returned=False)
    if interrupted:
        with contextlib.suppress(Exception):
            _interrupted(False)


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_forked)


def close_all() -> None:
    """End every attempt this process published (``atexit``). Total."""
    with _LOCK:
        feeds = list(_FEEDS.values())
        _FEEDS.clear()
    code = exit_code()
    for feed in feeds:
        with contextlib.suppress(Exception):
            feed.finish(code)


def _close_at_exit() -> None:
    """``close_all`` when the process exits. ``multiprocessing`` waits for the workers still at work only after this:
    then once they are done, so that the attempt keeps what they evaluate."""
    util, process = sys.modules.get("multiprocessing.util"), sys.modules.get("multiprocessing.process")
    if util is not None and process is not None and not util.is_exiting() \
            and any(not child.daemon for child in process.active_children()):
        util.Finalize(None, close_all, exitpriority=-1)
    else:
        close_all()


def _end_idle(feed: ScriptFeed) -> None:
    """End the script's attempt once it is idle (``IDLE_S``), as of its last evaluation. ``_LOCK`` keeps an
    evaluation from starting meanwhile."""
    with _LOCK:
        if feed.idle():
            feed.finish(0, idle=True)


class _Beater(threading.Thread):
    """The attempt's heartbeat every ``registry.BEAT_S`` seconds; each beat also lets a held ``evaluated`` record out
    and ends an idle script's attempt."""

    def __init__(self, feed: Any, interval: float) -> None:
        super().__init__(name="os-optics-kit-live-provider-beat", daemon=True)
        self.feed, self.interval = feed, interval
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(self.interval):
            with contextlib.suppress(Exception):
                self.feed.writer.beat()
                self.feed.flush()
                if isinstance(self.feed, ScriptFeed):
                    _end_idle(self.feed)

    def stop(self) -> None:
        self._stop_event.set()


class ScriptFeed:
    """The evaluations of one script process and of the ``multiprocessing`` workers it starts, as one attempt of the
    entry script's case (module docstring).

    The attempt belongs to the script's own process, the ``root``. Each process that evaluates joins it, and they
    take turns at its files: ``attempts/open.json`` holds, per root, the attempt, its members, its last sequence
    number, its count and its best evaluation, read and written under the case's lock. The root ends the attempt when
    it exits; where the root evaluates nothing itself, the last worker to leave does. A worker may be killed at any
    time (``Pool.terminate``, also at the end of ``with Pool()``), so it leaves each evaluation there as it ends
    (``held``: not in a record yet). Workers killed under a root that evaluates nothing leave an attempt without an
    end, which the Viewer shows as lost."""

    def __init__(self, channel: Path, folder: Path, argv: Sequence[str] | None = None) -> None:
        from .. import workflow_common as wc
        from ..study.store import process_state
        from . import registry
        from .channel import make_channel

        self.channel = channel
        self.closed = False
        self._lock = threading.Lock()
        self._next = 0.0  # when this process may write its next record (server clock, as in the shared state)
        self._crowded = 0.0  # until when it leaves the shared state alone: it found it taken
        self._running = 0  # evaluations in progress in this process
        self._active = time.monotonic(), time.time()  # its last sign of work
        # the evaluations not written yet: how many, the best of them, what the newest one's record says
        self._pending = 0
        self._best: dict[str, Any] | None = None
        self._held: dict[str, Any] | None = None
        self._left = False  # a worker's evaluation waits in the shared state for its record
        self.label = entry_label(argv)
        scope, fields, session, agent = _scope_fields(folder)
        self.case_id = _case_id(_entry_identity(argv), self.label, scope.design)

        make_channel(channel)
        self._folder = registry.case_dir(channel, self.case_id)
        (self._folder / "attempts").mkdir(parents=True, exist_ok=True)
        if registry.read_case(channel, self.case_id) is None:
            at, t = registry._stamp()
            wc.write_json_atomic(self._folder / "case.json", {
                "schema": registry.CASE_SCHEMA, "schema_version": registry.SCHEMA_VERSION, "case_id": self.case_id,
                "title": self.label, "created_at": at, "created_t": t, "created_by": agent, "created_session": session,
                "activity": SCRIPT_ACTIVITY, **registry.design_fields(scope.design, scope.variant, scope.solution)})
        self.run_dir = folder.as_posix()
        parent = _worker_parent()
        root = _process_fields(parent.pid if parent is not None else None)
        self._is_root = parent is None
        self._root = "/".join(str(root[key]) for key in ("host", "process_namespace", "pid", "process_started"))
        self.writer = registry.AttemptWriter(channel, self.case_id, None)
        with self._shared(JOIN_WAIT_S) as shared:
            for key, entry in list(shared.items()):
                if self._over(entry["attempt"]):
                    del shared[key]
            entry = shared.get(self._root)
            if entry is None:
                self.writer.begin({
                    "label": self.label, "agent": agent, "session": session, "activity": SCRIPT_ACTIVITY,
                    "project": None, "origin_dir": folder.as_posix(), "run_dir": None, **root, "compute_budget": None,
                    "wavelengths_nm": [], "changes": None, "engine_args": [], **fields})
                entry = shared[self._root] = {"attempt": self.writer.attempt, "events": 0, "next": 0.0, "t": 0.0,
                                              "evaluations": 0, "best": None, "held": None, "status": None,
                                              "members": {}}
            else:
                self.writer.join(entry["attempt"])
            if not self.writer.active:
                raise OSError(self.writer.error or "the channel takes no attempt")
            entry["members"][str(os.getpid())] = process_state(os.getpid())[1]
        self.beater = _Beater(self, registry.BEAT_S)
        self.beater.start()
        self.writer.beat()
        _STATE["published"] = True

    @contextlib.contextmanager
    def _shared(self, wait_s: float) -> Iterator[dict[str, Any]]:
        """The open attempts of the case by root, under the case's lock; written back when the body returns."""
        from .. import workflow_common as wc
        from . import registry
        from .follow import read_json

        path = self._folder / "attempts" / OPEN_FILE
        with registry._case_lock(self._folder, wait_s):
            found = read_json(path)
            shared = found if isinstance(found, dict) else {}
            yield shared
            wc.write_json_atomic(path, shared)  # whole also when a ``Pool`` kills this worker meanwhile

    def _over(self, attempt: int) -> bool:
        """Whether an open attempt has ended, or its root is gone without ending it."""
        from . import registry

        return (registry.read_end(self.channel, self.case_id, attempt) is not None
                or registry.attempt_status(registry.read_attempt(self.channel, self.case_id, attempt), None, None,
                                           now=time.time())["lost_reason"] == "process-gone")

    def monitor(self) -> Any:
        """The monitor of one evaluation, which starts now."""
        with self._lock:
            self._running += 1
        return _monitor(self.record, self.finished)

    def record(self, report: Mapping[str, Any]) -> None:
        """One progress report: a held ``evaluated`` record goes first (it says more), then the report when the
        second still has room."""
        try:
            self.flush()
            record = dict(report)
            if not record.get("phase"):  # between two evaluations: the script itself is the phase
                record["phase"], record["phases"] = self.label, [self.label]
            with self._lock:
                self._write(record)
        except Exception:  # noqa: BLE001 - a report never stops an evaluation
            pass

    def finished(self, summary: Mapping[str, Any]) -> None:
        """One evaluation ended (the Engine's ``finished`` summary): counted, the best kept, an ``evaluated`` record
        written when the second has room (else held for the next chance)."""
        try:
            outcome = _outcome(summary)
            with self._lock:
                self._running = max(0, self._running - 1)
                self._active = time.monotonic(), time.time()
                self._pending += 1
                if better(outcome, self._best):
                    self._best = {**outcome, "evaluation": self._pending, "t": round(time.time(), 3)}
                self._held = {**outcome, "duration_s": _number(summary.get("duration_s"))}
            self.flush()
        except Exception:  # noqa: BLE001 - a summary never stops an evaluation
            pass

    def flush(self, force: bool = False) -> None:
        """Write the held ``evaluated`` record when the thinning lets it through (``force``: now)."""
        with self._lock:
            if self._held is not None or self._left:
                self._write(None, force)

    def _write(self, record: dict[str, Any] | None, force: bool = False) -> None:
        """Append ``record`` (None: the held evaluation) to the attempt unless the second is full; a worker's
        evaluation reaches the shared state also then, and goes before the next ``record``. Call it with ``_lock``
        held."""
        now, pause = time.time(), 1.0 / _max_records()
        keep = record is None and self._held is not None and not self._is_root and not 0 < self._crowded - now <= pause
        if self.closed or not (force or keep) and 0 < self._next - now <= pause:
            return
        try:
            with self._shared(JOIN_WAIT_S if force else WRITE_WAIT_S) as shared:
                entry = shared.get(self._root)
                if entry is None:
                    return  # the root ended it
                self._next = entry["next"]
                full = not force and 0 < entry["next"] - now <= pause
                if full and not keep:
                    return
                if record is None and self._held is not None:
                    if self._best is not None and better(self._best, entry["best"]):
                        entry["best"] = {**self._best, "evaluation": entry["evaluations"] + self._best["evaluation"]}
                    entry["evaluations"] += self._pending
                    entry["status"], entry["held"], entry["t"] = self._held["status"], self._held, now
                    self._pending, self._best, self._held = 0, None, None
                self._left = full
                if not full and (record is not None or entry["held"] is not None):
                    self._append(entry, record if entry["held"] is None else None, now)
                    self._next = entry["next"] = now + pause
        except OSError:
            self._next = self._crowded = now + pause

    def _append(self, entry: dict[str, Any], record: dict[str, Any] | None, now: float) -> None:
        """One line of the attempt: ``record``, or (None) the evaluation held in the shared state."""
        if record is None:
            record = {"event": "evaluated", "evaluations": entry["evaluations"], **entry["held"], "best": entry["best"]}
            entry["held"] = None
        self.writer.events = entry["events"]
        self.writer.event(record)
        entry["events"], entry["t"] = self.writer.events, now

    def idle(self) -> bool:
        """Whether this process has evaluated nothing for ``IDLE_S``."""
        with self._lock:
            return not self.closed and not self._running and time.monotonic() - self._active[0] >= IDLE_S

    def finish(self, exit_code: int | None, *, idle: bool = False) -> None:
        """Leave the attempt, and end it (class docstring): with ``exit_code``, or ``ERROR_EXIT`` for 0 after a
        failed last evaluation; None: the process's exit code is unknown, and the end says so (``exit_code_known``
        false). ``idle``: as of the last evaluation; a root whose workers still evaluate stays."""
        from ..study.store import process_state

        self.flush(force=True)
        with self._lock:
            if self.closed:
                return
            try:
                with self._shared(JOIN_WAIT_S) as shared:
                    entry = shared.get(self._root)
                    members = entry["members"] if entry is not None else {}
                    own = str(os.getpid())
                    others = any(process_state(int(pid)) == (True, token) for pid, token in members.items()
                                 if pid != own)
                    if idle and self._is_root and others:
                        return
                    members.pop(own, None)
                    if entry is not None and (self._is_root or not others):
                        del shared[self._root]
                        if entry["held"] is not None:  # a worker's last word
                            self._append(entry, None, entry["t"])
                        self.writer.events = entry["events"]
                        # a failed last evaluation ends the attempt as failed, also when the exit code is unknown
                        code = exit_code if exit_code else ERROR_EXIT if entry["status"] == "ERROR" else \
                            None if exit_code is None else 0
                        self.writer.end(exit_code=code, run_dir=self.run_dir, execution_outcome=None,
                                        finished_t=max(self._active[1], entry["t"]) if idle else None,
                                        exit_code_known=exit_code is not None)
            except OSError:
                if idle:
                    return  # the case's lock is taken: the next beat tries again
            self.closed = True
            self.beater.stop()
            self.writer.close()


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

    closed = False  # it ends with its process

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

    def finish(self, _process_code: int | None) -> None:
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
        path = channel / COMMANDS_FILE
        with contextlib.suppress(OSError):  # (none yet; Windows refuses while another process has it open)
            if path.stat().st_size >= COMMANDS_MAX_BYTES:
                os.replace(path, channel / EARLIER_COMMANDS_FILE)
        with open(path, "ab") as handle:
            handle.write(data)
        return True
    except Exception:  # noqa: BLE001 - a command is never a reason for anything to fail
        return False


def _read_commands(handle: BinaryIO, offset: int) -> tuple[list[dict[str, Any]], int]:
    handle.seek(offset)
    data = handle.read()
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


def read_commands(channel: str | os.PathLike, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """The command records of the channel's ``commands.jsonl`` from byte ``offset`` (complete lines only) and the
    offset after them. A line that is not a command record is skipped. Total."""
    try:
        with open(Path(channel) / COMMANDS_FILE, "rb") as handle:
            return _read_commands(handle, offset)
    except OSError:
        return [], offset


class CommandTail:
    """Follows the command records of a channel across the change of files (``COMMANDS_MAX_BYTES``)."""

    def __init__(self, channel: str | os.PathLike) -> None:
        self.channel = Path(channel)
        self._file: tuple[int, int] | None = None  # the file read last (device, inode)
        self._offset = 0

    def read(self) -> list[dict[str, Any]]:
        """The records written since the last call; at first the newest ones, at most ``COMMANDS_MAX_BYTES`` of each
        file. Total."""
        try:
            with open(self.channel / COMMANDS_FILE, "rb") as handle:
                stat = os.fstat(handle.fileno())
                found: list[dict[str, Any]] = []
                if (stat.st_dev, stat.st_ino) != self._file:
                    found = self._earlier()
                    self._file = stat.st_dev, stat.st_ino
                    self._offset = max(0, stat.st_size - COMMANDS_MAX_BYTES)  # (an earlier kit's file has no limit)
                records, self._offset = _read_commands(handle, self._offset)
                return found + records
        except OSError:
            return []

    def _earlier(self) -> list[dict[str, Any]]:
        """What is left to read of the file before the current one."""
        try:
            with open(self.channel / EARLIER_COMMANDS_FILE, "rb") as handle:
                stat = os.fstat(handle.fileno())
                known = (stat.st_dev, stat.st_ino) == self._file
                return _read_commands(handle, self._offset if known else
                                      max(0, stat.st_size - COMMANDS_MAX_BYTES))[0]
        except OSError:
            return []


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
            if feed is None or feed.closed:
                feed = RunFeed(channel, *planned) if planned is not None else ScriptFeed(channel, folder)
                _FEEDS[key] = feed
                _hook_exit()
            _STATE["exit_code"] = None  # (an exit or an error the process went on after: a REPL, a caught one)
            return feed.monitor()
    except Exception:  # noqa: BLE001 - no monitor is never a reason for an evaluation not to run
        return None
