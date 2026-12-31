"""Summarize a saved local run without rerunning the simulation.

Usage: os-optics-kit summary RUN_DIR [--configuration ID] [--details]
(or: python -m os_optics_kit summary RUN_DIR)

A run of a Project with configurations holds one run per configuration: --configuration names the one to read.

A run whose files do not match their recorded hashes is summarized as stored: "integrity" holds consistent false
and the problems, and one JSON line {"warning": {"code": "RUN_INTEGRITY_FAILED", ...}} goes to stderr.
Exit codes follow the os-optics requirements exit contract: 0 the run completed and every target is met, or none
is declared; 1 an unmet target; 2 an indeterminate target or a target that does not apply; 3 a target reads a
quantity outside its model, or completion is unconfirmed (execution PARTIAL or not recorded); 4
invalid input or artifact, or a FAILED or CANCELLED run. requirement_outcome is the class of the declared targets'
assessments; a PARTIAL run is never PASS or NOT_APPLICABLE (UNKNOWN when its targets are met or none is declared),
and outcome.execution names the budgets it reached. The aggregate status is in "status".
"exit_code" is this command's requirements exit. Check "observations" and "notices" separately for
power limits, even with exit 0 and all declared targets met.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stdout
import contextvars
import json
from pathlib import Path
import sys

from . import _output
from ._engine import dependency_error, require_engine

PROG = "os-optics-kit summary"

EXIT_CODES = {
    "PASS": 0, "WARNING": 0, "NOT_APPLICABLE": 0,
    "FAIL": 1, "UNKNOWN": 2, "OUT_OF_MODEL_SCOPE": 3, "OUT_OF_MODEL": 3, "ERROR": 4,
}
ERROR_EXIT = 4
#: Exit code of a run whose calculation did not complete (execution ``PARTIAL``: a compute budget was reached),
#: whatever its class: the os-optics ``requirements`` exit contract's code for an incomplete calculation.
EXECUTION_INCOMPLETE_EXIT = 3


def summary_execution(summary):
    """A native result without recorded execution returns {}. None means the workflow has no run to grade."""
    if "outcome" not in summary:
        return None
    return (summary["outcome"] or {}).get("execution") or {}


def requirement_exit_code(label, execution=None, exit_codes=None):
    """Exit code of a run's class or status ``label`` (a key of ``exit_codes``, default ``EXIT_CODES``) under the
    os-optics ``requirements`` exit contract: ``EXECUTION_INCOMPLETE_EXIT`` when ``execution`` (the run's
    ``outcome.execution``) is partial or unrecorded. An error or a failed or cancelled run exits 4."""
    code = (exit_codes or EXIT_CODES)[label]
    if isinstance(execution, dict):
        state = execution.get("outcome")
        if state in ("FAILED", "CANCELLED"):
            return ERROR_EXIT
        if code != ERROR_EXIT and state != "COMPLETED":
            return EXECUTION_INCOMPLETE_EXIT
    return code


#: where --help goes while a command's own prints are redirected to stderr (set by ``json_cli_stdout``)
_HELP_STREAM = contextvars.ContextVar("os_optics_kit_help_stream", default=None)


class UsageError(ValueError):
    """A command line the parser does not accept: ``BAD_ARGUMENT``, whichever command it is."""

    code = "BAD_ARGUMENT"


class ArgumentParser(argparse.ArgumentParser):
    """The commands' parser. It keeps usage errors distinct from an UNKNOWN scientific result: one raises
    ``UsageError`` (exit 4). --help goes to the command's real stdout."""

    def error(self, message):
        raise UsageError(message)

    def print_help(self, file=None):
        super().print_help(file if file is not None else (_HELP_STREAM.get() or sys.stdout))


@contextmanager
def json_cli_stdout():
    """Send the workflow's own prints to stderr (stdout carries one JSON document); --help stays on stdout."""
    token = _HELP_STREAM.set(sys.stdout)
    try:
        with redirect_stdout(sys.stderr):
            yield
    finally:
        _HELP_STREAM.reset(token)


def exit_status(exc):
    """Exit code of a ``SystemExit`` raised inside a command (argparse --help: 0)."""
    if exc.code is None:
        return 0
    return exc.code if isinstance(exc.code, int) else ERROR_EXIT


def error_document(exc):
    """``{"code", "message", ...}`` of a failed command; a missing dependency and a path this process may not read
    (``READ_DENIED``) get their own stable codes."""
    if isinstance(exc, PermissionError):
        from .workflow_common import denied_read

        refused = denied_read(exc)
        if refused is not None:
            return refused.as_dict()
    found = dependency_error(exc)
    if found:
        return found
    return located({"code": getattr(exc, "code", None) or type(exc).__name__, "message": str(exc)}, exc)


def located(error: dict, exc: BaseException) -> dict:
    """``error`` with ``where`` ``exc`` was raised (``exception_where``) when ``exc`` is a bug rather than a refusal:
    it has no ``code`` of its own and no document of its own (``as_dict``, as the Engine's ``LocalRunError`` has, whose
    problems carry the codes)."""
    refusal = getattr(exc, "code", None) or callable(getattr(exc, "as_dict", None))
    where = None if refusal else exception_where(exc)
    return {**error, "where": where} if where else error


#: This Kit's package: ``exception_where`` names its innermost frame too.
_KIT_PACKAGE = __name__.split(".")[0]
#: Packages whose frames are named relative to the package folder, wherever it is installed.
_FRAME_PACKAGES = frozenset({_KIT_PACKAGE, "os_optics"})


def _frame_name(frame) -> str:
    """``package/module.py:LINE in FUNCTION``, never a path that names a folder of the user's: a frame of this Kit or
    of the Engine relative to its package (``os_optics_kit/...``, ``os_optics/...``); another frame relative to the
    import root it was loaded from when the first folder below that root is a package (``numpy/...``); else its bare
    file name. An import root that only holds the user's folders (``/home``, ``C:\\Users``, the drive root, the
    current folder of a script) gives no package, and a name that would contain the home folder's own name is not
    used."""
    path = Path(frame.filename)
    parts = path.parts
    try:
        home = Path.home().name
    except (RuntimeError, KeyError):
        home = None
    for index in range(len(parts) - 2, -1, -1):  # the innermost Kit or Engine package folder
        if parts[index] in _FRAME_PACKAGES:
            return f"{Path(*parts[index:]).as_posix()}:{frame.lineno} in {frame.name}"
    names = []
    for entry in sys.path:
        try:
            root = Path(entry or ".").resolve()
            if root.parent == root:
                continue
            rel = path.resolve().relative_to(root)
            if len(rel.parts) > 1 and (root / rel.parts[0] / "__init__.py").is_file() and home not in rel.parts[:-1]:
                names.append(rel)
        except (OSError, ValueError, RuntimeError):
            continue
    name = min(names, key=lambda rel: len(rel.parts)).as_posix() if names else path.name
    return f"{name}:{frame.lineno} in {frame.name}"


def exception_where(exc) -> list[str] | None:
    """Where an unexpected exception (one without a ``code`` of its own: a bug, not a refusal) was raised, so that a
    report of it can be located (kit#197 item 8): the innermost frame of its traceback, then the innermost frame of
    this Kit when the innermost is in another package (the Engine, NumPy, SciPy). None without a traceback."""
    import traceback

    try:
        frames = traceback.extract_tb(exc.__traceback__) if exc.__traceback__ is not None else []
        if not frames:
            return None
        where = [_frame_name(frames[-1])]
        kit = [frame for frame in frames if _KIT_PACKAGE in Path(frame.filename).parts]
        if kit and kit[-1] is not frames[-1]:
            where.append(_frame_name(kit[-1]))
        return where
    except Exception:  # noqa: BLE001 - a location is a hint; it never replaces the error it describes
        return None


def _result_notices(targets, observations):
    """Actions that remain relevant even for a completed run with all declared requirements met."""
    notices = []

    def note(code, message, key, ids, level="warning"):
        if ids:
            notices.append({"level": level, "code": code, "message": message, key: ids})

    note("TARGETS_INDETERMINATE", "Check the indeterminate targets' messages and issue codes before grading them.",
         "target_ids", [t["id"] for t in targets if t.get("assessment") == "INDETERMINATE"])
    uncomputed, unbounded, limited, diagnostic = [], [], [], []
    for row in observations:
        plane = row["observation_id"]
        state = row.get("quantity_state")
        if state == "NOT_COMPUTED":
            uncomputed.append(plane)
        elif state != "NOT_APPLICABLE":
            if row.get("power_upper_bound_W") is None:
                unbounded.append(plane)
            elif state not in ("KNOWN", "KNOWN_ZERO") or not row.get("power_complete"):
                limited.append(plane)
        if row.get("untraced_power_W"):
            diagnostic.append(plane)
    note("POWER_NOT_COMPUTED", "Request the plane power calculation before using these observations.",
         "observation_ids", uncomputed)
    note("POWER_NO_UPPER_BOUND", "No power upper bound is reported. Check each plane's quantity state and model "
         "limits. Do not infer transmittance from these values.", "observation_ids", unbounded)
    note("POWER_LIMITED", "Check each plane's quantity state and bounds. A reported power alone cannot establish "
         "an exact transmittance.", "observation_ids", limited)
    note("UNTRACED_POWER_DIAGNOSTIC", "Untraced power is diagnostic. Contributions can overlap and exceed input "
         "power. Do not add them to the traced value or use them as losses.", "observation_ids", diagnostic, "info")
    return notices


def summarize_results(results, *, artifacts=None, details=False, status=None):
    """Return JSON-safe results using the public RunResults API; never simulate.

    All targets and diagnostics are retained. Only the power overview is reduced;
    complete power entries and rays remain in the supplied artifact files. ``integrity``
    (``checked``, ``consistent``, ``problems``) states whether the run's files match their recorded hashes; a run
    that does not verify is summarized as stored, with that record.

    ``status``: the status to use when the results record no validation status (an in-memory selective evaluation,
    ``EvaluationSession``: pass ``Evaluation.status``); a run directory always records one, and it wins. A power
    budget the results did not compute (``ResultsError`` ``NOT_COMPUTED``) is reported as
    ``{"available": false, "not_computed": true}``.
    """
    description = results.describe()
    integrity = description["integrity"]
    statuses = description["status"]
    given = status
    status = statuses.get("validation_status")
    if status is None:
        status = given if given is not None else statuses["engine_status"]
    if status not in EXIT_CODES:
        raise ValueError(f"Unsupported result status: {status}")
    compact = results.targets()
    quantities = {row["observation_id"]: row for row in results.monitors()}
    targets = []
    for target in compact["targets"]:
        row = {"id": target["target_id"], **{k: v for k, v in target.items() if k != "target_id"}}
        quantity = quantities.get(target.get("observation_id"), {})
        row["observation_power_state"] = quantity.get("quantity_state")
        row["quantity_state"] = quantity.get("quantity_state") if target.get("metric") == "power_W" else None
        row["power_complete"] = quantity.get("power_complete")
        # Plane context only. The target can select a subset of the arriving beams.
        for key in ("power_lower_bound_W", "power_upper_bound_W"):
            if key in quantity:
                row[key] = quantity[key]
                row["power_bounds_scope"] = "observation"
        targets.append(row)
    from .workflow_common import requirement_outcome as settle

    execution = summary_execution(compact) or {}
    requirement_outcome = settle(status, execution, compact["model_scope_issues"], targets)
    notices = _result_notices(targets, quantities.values())
    if not execution.get("outcome"):
        notices.append({"level": "warning", "code": "EXECUTION_NOT_RECORDED",
                        "message": "This result does not record execution. Completion cannot be confirmed."})
    from os_optics.results import ResultsError

    try:
        power = results.power_budget()
    except ResultsError as exc:  # only a part the results did not compute is tolerated
        if getattr(exc, "code", None) != "NOT_COMPUTED":
            raise
        power = {"available": False, "not_computed": True}
    summary = {
        "status": status,
        "outcome": compact.get("outcome"),
        "requirement_outcome": requirement_outcome,
        "observations": list(quantities.values()),
        "notices": notices,
        "in_model_scope": compact["in_model_scope"],
        "out_of_model_issues": compact["out_of_model_issues"],
        "engine_status": statuses["engine_status"],
        "validation_status": statuses.get("validation_status"),
        "targets": targets,
        "power_budget": {key: power[key] for key in (
            "available", "not_computed", "total_input_W", "total_sinks", "residual_W", "tolerance_W", "conserved"
        ) if key in power},
        "issues": [issue.model_dump(mode="json") for issue in results.result.issues],
        "model_scope_issues": statuses.get("model_scope_issues", []),
        "element_models": description["element_models"],
        "identity": results.identity(),
        "integrity": integrity,
        "artifacts": {key: str(path) for key, path in (artifacts or {}).items()},
    }
    if details:
        summary["power_budget_details"] = power
    return summary


def open_run(directory, **options):
    """``os_optics.results.load_run``. A path that holds no run is refused (``RUN_NOT_READABLE``) with what it is and
    how a run is made."""
    from os_optics.results import ResultsError, load_run

    from .workflow_common import not_a_run

    try:
        return load_run(directory, **options)
    except ResultsError as exc:
        if exc.code != "RUN_NOT_READABLE" or (Path(directory) / "manifest.json").exists():
            raise
        raise ResultsError(exc.code, not_a_run(directory)) from None


def summarize_run(directory, *, details=False, verify=True, configuration=None):
    """Read a native local run and, with ``verify`` (the default), check its files against their recorded hashes
    (``integrity``); do not modify its files. ``verify=False`` reads the run as stored: ``integrity.checked`` is
    then false. ``configuration``: the one to read of a run of a Project with configurations."""
    from .design_scope import guard_delivery

    guard_delivery("summary")
    directory = Path(directory)
    if configuration is not None:
        from .run_configurations import configuration_directory

        directory = configuration_directory(directory, configuration)
    results = open_run(directory, verify=bool(verify))
    artifacts = {"run_directory": directory, "manifest": directory / "manifest.json"}
    artifacts.update({item["role"]: directory / item["name"]
                      for item in results.describe()["files"]})
    summary = summarize_results(results, artifacts=artifacts, details=details)
    summary["view_command"] = f'os-optics view "{directory}"'
    return summary


def emit_cli(workflow, *, exit_status_key="requirement_outcome", include_exit_code=False):
    """Emit JSON using the caller's declared outcome field. For a native result, partial or unrecorded execution
    takes precedence over a target verdict (``requirement_exit_code``)."""
    try:
        with json_cli_stdout():
            summary = workflow()
        if exit_status_key == "requirement_outcome":
            code = requirement_exit_code(summary[exit_status_key], summary_execution(summary))
        else:
            code = EXIT_CODES[summary[exit_status_key]]
        if include_exit_code:
            summary = {**summary, "exit_code": code}
        output = _output.readable(json.dumps(summary, allow_nan=False, separators=(",", ":")), sys.stdout)
    except SystemExit as exc:  # --help
        return exit_status(exc)
    except Exception as exc:  # noqa: BLE001 - every failure becomes a JSON error
        error = {**error_document(exc), **(exc.as_dict() if hasattr(exc, "as_dict") else {})}
        _output.print_json({"error": error}, sys.stderr, separators=None)
        return ERROR_EXIT
    print(output)
    return code


def main(argv=None):
    def workflow():
        parser = ArgumentParser(prog=PROG, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        parser.add_argument("directory", type=Path, help="Saved local run directory")
        parser.add_argument("--configuration", metavar="ID", help="Configuration of a run of a Project with them")
        parser.add_argument("--details", action="store_true", help="Include the complete power ledger")
        args = parser.parse_args(argv)
        require_engine()
        summary = summarize_run(args.directory, details=args.details, configuration=args.configuration)
        integrity = summary["integrity"]
        if integrity["checked"] and not integrity["consistent"]:
            _output.print_json({"warning": {
                "code": "RUN_INTEGRITY_FAILED", "problems": integrity["problems"],
                "check": f'os-optics project verify "{summary["artifacts"]["run_directory"]}"'}}, sys.stderr)
        return summary

    return emit_cli(workflow, include_exit_code=True)


if __name__ == "__main__":
    raise SystemExit(main())
