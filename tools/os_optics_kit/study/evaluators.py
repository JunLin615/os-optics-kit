"""Evaluators: the function that turns one request into one sample record.

An evaluator is ``evaluator(request, sample_dir, limits) -> record``. ``request`` is a study request
(``requests.py``); ``sample_dir`` is the sample's own directory, written only by the evaluating process: the
executor keeps its attempt marker ``attempt.json`` there during the evaluation and writes ``sample.json`` after it
(an evaluator may empty the directory first); ``limits`` is
``{"time_limit_s", "max_memory_mib"}`` (either may be None). A request whose Project binds modulator pattern files has
``pattern_files``, ``{file name: path}``, in memory only: an evaluator puts them beside the Project it writes. The
record holds at least ``outcome`` (``ERROR``, ``OUT_OF_MODEL``, ``UNKNOWN``, ``FAIL``, ``PASS`` or
``NOT_APPLICABLE``); ``empty_record`` gives every other key its default. An evaluator never raises for a refused
design: it returns a record with ``error``.

``run_project`` is the default: one in-process ``os_optics.local.run_optical_project`` call through
``workflow_common.run_sample``, monitored by an ``os_optics.run_monitor.RunMonitor``. The monitor enforces the memory
limit, stops the run when the time limit has passed or the study was cancelled, and supplies the phase timings and
the peak memory of the record. Limits act at the Engine's checkpoints: the time limit and a cancellation are read
when the Engine reports progress (every phase change, and at most every 0.1 s inside a phase) and stop the run at the
next checkpoint.

``run_session`` (``--evaluator session``, opt-in) evaluates the request with the Engine's ``EvaluationSession``: one
session per process (a worker process keeps its own for its lifetime, so catalogs, compiled elements and the Engine's
products are reused across samples), asked for ``SESSION_OUTPUTS`` (the requirements of every declared target and the
optical-solid check; the plan adds the beam trace, the plane readings, the ray paths and the model scope). A design
whose lowered Engine request states a power rating (a catalog product's, a declared model's or a ``COMPOUND``
member's) is extended with ``RATED_OUTPUTS``, so its exposure notices are in the record as in a run. It writes
``project.json`` and no run directory. By default a target the scope cannot decide (``CAPABILITY_NOT_COMPUTED``)
escalates the evaluation (``plane_bounds``, then ``complete``). By default invalid optical solids fall back to the
default evaluator's refusal record. An explicit ``outputs.session_scope`` caps automatic extensions and uses the
solid report directly. The record's ``evaluation`` block states what was not computed. Its ``identity.result_hash``
is the hash of that selective result.

A caller may pass another evaluator to ``execute_study`` (a function, or ``"module:function"`` for worker
processes), for example one that evaluates the request with a different tool. Its ``module:function`` name is its
identity on resume; a function without one (a closure, a lambda, a ``functools.partial``, a bound method) has none,
so a resume runs its samples again.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import shutil
import time

from .. import pattern_files, workflow_common as wc
from ..design_scope import guard_delivery
from .requests import session_scope

DEFAULT_EVALUATOR = "os_optics_kit.study.evaluators:run_project"
SESSION_EVALUATOR = "os_optics_kit.study.evaluators:run_session"
#: The compensated tolerance evaluators (``study.compensation``), by mode; named here so no import cycle is needed.
COMPENSATED_EVALUATORS = {"run_project": "os_optics_kit.study.compensation:run_compensated",
                          "session": "os_optics_kit.study.compensation:run_compensated_session"}
#: The built-in evaluator modes (``--evaluator``) and their ``module:function``.
EVALUATORS = {"run_project": DEFAULT_EVALUATOR, "session": SESSION_EVALUATOR}
#: ``module:function`` of every built-in evaluator -> its mode.
MODES = {DEFAULT_EVALUATOR: "run_project", SESSION_EVALUATOR: "session",
         **{name: mode for mode, name in COMPENSATED_EVALUATORS.items()},
         "os_optics_kit.study.interventions:evaluate": "run_project",
         "os_optics_kit.study.interventions:evaluate_session": "session"}
#: What a session sample asks the Engine for (the plan adds beam trace, plane readings, ray paths, model scope).
SESSION_OUTPUTS = ("requirements", "solid_check")
#: Added for a design that states a power rating: its exposure warnings decide the status.
RATED_OUTPUTS = ("surface_exposures",)
#: The escalation of a target the session scope cannot decide, in order.
ESCALATION = (("plane_bounds",), ("complete",))
#: Only the extra steps triggered by CAPABILITY_NOT_COMPUTED. Dependencies of declared targets and the exposure
#: notices for rated designs remain part of the session evaluation, even under the minimal policy.
SESSION_STEPS = {"minimal": (), "plane_bounds": ESCALATION[:1], "complete": ESCALATION}
#: Seconds between two progress reports of a monitored run (the granularity of the time limit inside a phase).
PROGRESS_INTERVAL_S = 0.1
MIB = 1024 * 1024

_CANCEL = None  # an Event-like object set when the study is cancelled (installed by the scheduler)
_SESSION = None  # this process's EvaluationSession (run_session; a worker process keeps one for its lifetime)


def set_cancel_event(event):
    """Install the object whose ``is_set()`` tells evaluators of this process that the study was cancelled (None
    uninstalls it); returns the one installed before."""
    global _CANCEL
    previous, _CANCEL = _CANCEL, event
    return previous


def cancel_requested():
    """Whether the study this process works for was cancelled."""
    return _CANCEL is not None and _CANCEL.is_set()


def request_cancel():
    """Cancel the study this process works for (an evaluator that saw Ctrl-C calls it: the study stops, not only
    the evaluation)."""
    if _CANCEL is not None:
        _CANCEL.set()


def empty_record(sample_dir=None, selected_targets=None):
    """A sample record with every key at its default (outcome ``ERROR``); an evaluator fills in what it computed."""
    return wc._empty_record(sample_dir, None, selected_targets)


def normalize_limits(limits):
    """``{"time_limit_s": float | None, "max_memory_mib": int | None}``; refuses non-positive values."""
    limits = dict(limits or {})
    unknown = sorted(set(limits) - {"time_limit_s", "max_memory_mib"})
    if unknown:
        raise wc.WorkflowError("BAD_ARGUMENT", f"limits: unknown keys {unknown}; known: time_limit_s, max_memory_mib")
    out = {}
    for key in ("time_limit_s", "max_memory_mib"):
        value = limits.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0):
            raise wc.WorkflowError("BAD_ARGUMENT", f"limits.{key} must be a positive number")
        out[key] = value
    if out["max_memory_mib"] is not None:
        out["max_memory_mib"] = int(out["max_memory_mib"])
    return out


#: Takes every progress report of the evaluations of this process (``live.activity``: the command's live feed); None:
#: nobody listens. What it raises is dropped.
_PROGRESS_TAP = None


def set_progress_tap(tap):
    """Install ``tap(report)`` (None: remove it); returns the one it replaces."""
    global _PROGRESS_TAP
    previous, _PROGRESS_TAP = _PROGRESS_TAP, tap
    return previous


def _monitor(limits, started, stop):
    """The ``RunMonitor`` of one evaluation: the memory limit, and a stop when the time limit has passed or the study
    was cancelled (``stop["code"]`` names which)."""
    from os_optics.run_monitor import RunMonitor

    def on_progress(_report):
        tap = _PROGRESS_TAP
        if tap is not None:
            try:
                tap(_report)
            except Exception:  # noqa: BLE001 - a listener never stops an evaluation
                pass
        if monitor.cancelled:
            return
        if cancel_requested():
            stop["code"] = "STUDY_CANCELLED"
            monitor.cancel("the study was cancelled")
        elif limits["time_limit_s"] is not None and time.monotonic() - started > limits["time_limit_s"]:
            stop["code"] = "TIME_LIMIT"
            monitor.cancel(f"the evaluation passed its time limit of {limits['time_limit_s']:g} s")

    monitor = RunMonitor(on_progress, interval_s=PROGRESS_INTERVAL_S,
                         max_memory_bytes=None if limits["max_memory_mib"] is None
                         else limits["max_memory_mib"] * MIB)
    return monitor


def _settle_stop(record, stop):
    """A run the caller stopped names why (``TIME_LIMIT``, ``STUDY_CANCELLED``; ``INTERRUPTED`` for Ctrl-C inside the
    Engine, which also cancels the study)."""
    if (record.get("error") or {}).get("code") == "RUN_STOPPED":
        for problem in record["error"]["problems"]:
            if problem.get("code") == "CALLER":  # cancelled here: by the study, the time limit or Ctrl-C
                problem["code"] = stop["code"] or "INTERRUPTED"
                if stop["code"] is None:  # Ctrl-C inside the Engine run: it stops the whole study
                    request_cancel()


def _clear_run(sample_dir):
    run_dir = Path(sample_dir) / "run"
    if run_dir.exists():  # files of an interrupted or superseded evaluation of this sample
        shutil.rmtree(run_dir, ignore_errors=True)


def run_project(request, sample_dir, limits=None):
    """Run the request's Project once with the installed Engine and return the sample record."""
    guard_delivery("run_project")
    limits = normalize_limits(limits)
    outputs = request["outputs"]
    if session_scope(outputs) is not None:
        raise wc.WorkflowError("BAD_ARGUMENT", "session_scope requires the session evaluator")
    sample_dir = Path(sample_dir)
    _clear_run(sample_dir)
    started = time.monotonic()
    stop = {"code": None}
    monitor = _monitor(limits, started, stop)
    record = wc.run_sample(request["project"], sample_dir, targets=request["selected_targets"],
                           write_run=outputs["run_directory"], monitor=monitor, ray_data=outputs["ray_data"],
                           pattern_files=request.get("pattern_files"))
    _settle_stop(record, stop)
    progress = monitor.summary()
    record["timing"] = {"run_s": record["seconds"], "phase_seconds": progress["phase_seconds"]}
    record["peak_memory_bytes"] = progress["peak_memory_bytes"]
    return record


# --------------------------------------------------------------------------------------------- session evaluator

def worker_session():
    """This process's ``os_optics.local.EvaluationSession`` (made at the first call, kept for the process's
    lifetime: a worker process of a study reuses it for every sample it evaluates)."""
    global _SESSION
    if _SESSION is None:
        from os_optics.local import EvaluationSession

        _SESSION = EvaluationSession()
    return _SESSION


def reset_session():
    """Drop this process's session (after an unexpected Engine exception or a memory-limit stop; tests): the next
    evaluation starts a new one."""
    global _SESSION
    _SESSION = None


def evaluator_mode(evaluator):
    """``"run_project"`` or ``"session"`` of a built-in evaluator (given by mode, ``module:function`` or as the
    function itself; the compensated ones included), None for any other evaluator."""
    if evaluator is None:
        return "run_project"
    if isinstance(evaluator, str) and evaluator in EVALUATORS:
        return evaluator
    return MODES.get(evaluator_name(evaluator))


def states_power_rating(evaluation):
    """Whether the Engine request of ``evaluation`` (an ``Evaluation``) states a power rating: a component of the
    lowered request has ``power_ratings`` (a catalog product's, a declared model's or a ``COMPOUND`` member's), read
    where the Engine reads it (``Evaluation.not_computed``, the evaluation plan)."""
    return any(part.power_ratings for part in evaluation.request.project.components)


def _session_step(evaluation, requested):
    """One completed call, including work done before a later step was stopped."""
    return {"requested": list(requested), "executed": list(evaluation.executed), "reused": list(evaluation.reused)}


def run_session(request, sample_dir, limits=None, *, session=None, read_results=None):
    """Evaluate the request's Project with this process's ``EvaluationSession`` (module docstring) and return the
    sample record; no run directory is written. Internal probes can omit sample_dir for an in-memory
    evaluation and supply a session and a callback reading additional measurements from its RunResults."""
    guard_delivery("run_session")
    from os_optics.local import LocalRunError, load_project
    from os_optics.run_control import RunStopped

    limits = normalize_limits(limits)
    scope = session_scope(request.get("outputs"))
    steps = ESCALATION if scope is None else SESSION_STEPS[scope]
    selected = request["selected_targets"]
    patterns = request.get("pattern_files") or {}
    if sample_dir is not None:
        sample_dir = Path(sample_dir)
        sample_dir.mkdir(parents=True, exist_ok=True)
        _clear_run(sample_dir)
        pattern_files.place(patterns, sample_dir, overwrite=True)
    started = time.monotonic()
    clock = time.perf_counter()
    stop = {"code": None}
    monitor = _monitor(limits, started, stop)
    project_file = None if sample_dir is None else wc.write_json(sample_dir / "project.json", request["project"])
    try:
        project = load_project(json.loads(json.dumps(wc.json_safe(request["project"]))))
    except LocalRunError as exc:
        return _finish(wc.error_record("load", "PROJECT_REFUSED", wc._problems(exc), sample_dir=sample_dir,
                                       project_file=project_file, seconds=time.perf_counter() - clock,
                                       selected=selected), monitor, stop)
    record = wc._empty_record(sample_dir, project_file, selected)
    work = [] if scope is not None else None
    if scope is not None:
        record["evaluation"] = {"evaluator": "session", "session_scope": scope, "steps": work}
    record["identity"]["project_hash"] = project.content_hash()
    outputs = SESSION_OUTPUTS
    extended = []
    session = worker_session() if session is None else session
    if patterns:
        session.pattern_files = {name: Path(path).read_bytes() for name, path in patterns.items()}
    try:
        evaluation = session.evaluate(project, outputs=outputs, monitor=monitor)
        if work is not None:
            work.append(_session_step(evaluation, outputs))
        if evaluation.optical_solids is None or evaluation.optical_solids.valid:
            if states_power_rating(evaluation) and (
                    scope is None or any(c not in evaluation.scope.executed for c in RATED_OUTPUTS)):
                # a rated design: its surface exposures (and their notices) are part of the record, as in a run;
                # the ratings are known once the Project is lowered (equal to a fresh evaluation of this scope)
                outputs = SESSION_OUTPUTS + RATED_OUTPUTS
                evaluation = evaluation.extend(RATED_OUTPUTS, monitor=monitor)
                if work is not None:
                    work.append(_session_step(evaluation, RATED_OUTPUTS))
            for step in steps:
                if not wc.capability_not_computed(evaluation):
                    break
                if scope is not None and (evaluation.complete or all(c in evaluation.scope.executed for c in step)):
                    continue  # A target's metric may already have requested this capability.
                evaluation = evaluation.extend(step, monitor=monitor)
                if work is not None:
                    work.append(_session_step(evaluation, step))
                extended.extend(step)
    except RunStopped as exc:
        if exc.cause == "MEMORY_LIMIT":
            reset_session()
        problem = {"code": exc.cause, "message": exc.message, "phase": exc.phase}
        record.update({"error": {"stage": "run", "code": "RUN_STOPPED", "problems": [problem]},
                       "seconds": time.perf_counter() - clock})
        return _finish(record, monitor, stop)
    except LocalRunError as exc:
        record.update({"error": {"stage": "run", "code": "RUN_REFUSED", "problems": wc._problems(exc)},
                       "seconds": time.perf_counter() - clock})
        return _finish(record, monitor, stop)
    except Exception as exc:  # noqa: BLE001 - an unexpected Engine failure is a recorded ERROR sample, not a crash
        reset_session()
        record.update({"error": {"stage": "run", "code": "ENGINE_EXCEPTION", "problems": wc._problems(exc)},
                       "seconds": time.perf_counter() - clock})
        return _finish(record, monitor, stop)
    if evaluation.optical_solids is not None and not evaluation.optical_solids.valid:
        if scope is not None:
            # Use the same structured findings as a run refusal. Do not re-enter the full-run evaluator.
            # In-memory focus probes use a distinct code to reject only the colliding pose.
            problems = [p.as_dict() for p in evaluation.optical_solids.local_run_problems()]
            code = "OPTICAL_SOLIDS_INVALID" if sample_dir is None else "RUN_REFUSED"
            record.update({"error": {"stage": "run", "code": code, "problems": problems},
                           "seconds": time.perf_counter() - clock,
                           "evaluation": {"evaluator": "session", "session_scope": scope, "steps": work,
                                          "outputs": list(outputs), "extended": extended,
                                          "capabilities": list(evaluation.scope.executed),
                                          "complete": bool(evaluation.complete),
                                          "not_computed": [i["capability"] for i in evaluation.not_computed()],
                                          "reason": "OPTICAL_SOLIDS_INVALID"}})
            return _finish(record, monitor, stop)
        # the record, and so the complete run, is refused for invalid optical solids: give the default evaluator's
        # refusal record (it refuses while lowering, before any trace)
        if sample_dir is None:
            return _finish(wc.error_record("run", "OPTICAL_SOLIDS_INVALID", [], selected=selected,
                                           seconds=time.perf_counter() - clock), monitor, stop)
        record = wc.run_sample(request["project"], sample_dir, targets=selected, write_run=False, monitor=monitor,
                               pattern_files=patterns)
        record["evaluation"] = {"evaluator": "session", "outputs": list(outputs), "extended": [], "complete": False,
                                "not_computed": [], "fallback": "run_optical_project",
                                "reason": "OPTICAL_SOLIDS_INVALID"}
        record["seconds"] = time.perf_counter() - clock
        return _finish(record, monitor, stop)
    record.update(wc.sample_from_evaluation(evaluation, selected, outputs=outputs, extended=extended))
    if scope is not None:
        record["evaluation"].update(session_scope=scope, steps=work, capabilities=list(evaluation.scope.executed),
                                    unresolved_targets=wc.capability_not_computed(evaluation))
    if read_results is not None:
        record["readings"] = read_results(evaluation.results())
    record["seconds"] = time.perf_counter() - clock
    return _finish(record, monitor, stop)


def _finish(record, monitor, stop):
    _settle_stop(record, stop)
    progress = monitor.summary()
    record["timing"] = {"run_s": record["seconds"], "phase_seconds": progress["phase_seconds"]}
    record["peak_memory_bytes"] = progress["peak_memory_bytes"]
    return record


def evaluator_name(evaluator):
    """``"module:function"`` of an evaluator given as that text or as an importable function, else None."""
    if evaluator is None:
        return DEFAULT_EVALUATOR
    if isinstance(evaluator, str):
        return evaluator
    module, name = getattr(evaluator, "__module__", None), getattr(evaluator, "__qualname__", "")
    if not module or "<" in name or "." in name:
        return None
    try:
        found = getattr(importlib.import_module(module), name, None)
    except ImportError:
        return None
    return f"{module}:{name}" if found is evaluator else None


def load_evaluator(spec):
    """The function named ``"module:function"`` (``EVALUATOR_INVALID`` when it cannot be imported or called)."""
    module_name, sep, function_name = str(spec).partition(":")
    if not sep or not module_name or not function_name:
        raise wc.WorkflowError("EVALUATOR_INVALID", f"evaluator {spec!r}: use module:function", evaluator=str(spec))
    try:
        function = getattr(importlib.import_module(module_name), function_name)
    except (ImportError, AttributeError) as exc:
        raise wc.WorkflowError("EVALUATOR_INVALID", f"evaluator {spec!r} cannot be imported: {exc}",
                               evaluator=str(spec)) from None
    if not callable(function):
        raise wc.WorkflowError("EVALUATOR_INVALID", f"evaluator {spec!r} is not a function", evaluator=str(spec))
    return function
