"""The execution options every study tool shares, and the documents a tool prints when it plans or is cancelled.

CLI (``add_execution_options``): ``--workers N|auto`` (default 1: serial in this process; ``auto`` picks a count from
the samples to run and their measured run time, see ``resources.suggest_workers``), ``--resume``
(continue a planned or interrupted study in --out),
``--plan-only`` (write the plan and stop; ``os-optics-kit study run`` executes it), ``--time-limit-s S`` and
``--max-memory-mib M`` (per evaluation, enforced at Engine checkpoints), ``--ray-data full|summary`` (requested
outputs: ``summary`` keeps chief rays only), ``--evaluator run_project|session`` (``session``: one
``EvaluationSession`` per process, the declared targets' requirements, no run directory; recorded in the study
identity, so a resume never mixes the two; default on ``--resume`` the study's own, else ``run_project``),
``--session-scope minimal|plane_bounds|complete`` (optional ceiling on extra work for undecided targets) and
``--keep-runs none|failed|best|all`` (complete verified runs of the chosen samples of a session study, ``keep.py``;
default ``none`` for session, ``all`` for run_project, which accepts no other rule).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from .. import workflow_common as wc
from . import evaluators, requests, store
from .keep import KEEP_RULES, check_rule
from .progress import run_command

#: Exit code of a study that was cancelled (Ctrl-C or the API): the study stays resumable.
CANCELLED_EXIT = 130
EXIT_CODES = {"PLANNED": 0, "CANCELLED": CANCELLED_EXIT}


#: What ``--workers auto`` does, for help texts.
AUTO_HELP = ("auto: from the number of samples to run and their run time (the median of the study's completed "
             "samples on --resume, else measured on the first samples, which run one at a time), serial unless "
             "workers save time, at most 4")


def workers_value(text):
    """``--workers`` value: a positive integer or ``auto``."""
    if str(text).strip().lower() == "auto":
        return "auto"
    try:
        value = int(text)
    except ValueError:
        raise ValueError(f"give a positive integer or auto, not {text!r}") from None
    if value < 1:
        raise ValueError(f"give at least 1 worker, not {value}")
    return value


def workers_argument(text):
    """``workers_value`` for argparse (its message reaches the user as ``argument --workers: ...``)."""
    try:
        return workers_value(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


EVALUATOR_HELP = ("run_project: one complete Engine run per sample, written to samples/<id>/run; session: one "
                  "EvaluationSession per worker process computes the requirements of every target and the "
                  "optical-solid check, writes no run directory and is recorded in the study identity (a resume "
                  "refuses the other one); default: on --resume the study's own, else run_project")
KEEP_HELP = ("session evaluator only: write a complete, verified run (run_project) for the chosen samples after "
             "the study: none (session default), failed (FAIL, OUT_OF_MODEL, UNKNOWN), best (the sweep's best sample; "
             "the nominal of sensitivity and tolerance) or all (the run_project default; the only rule it accepts)")


def study_mode(evaluator, study_dir, resume, *, outputs=None):
    """``(mode, evaluator)`` of a planning tool: the evaluator mode its plan records (``run_project`` or ``session``;
    None for a custom evaluator, whose study records the ``run_project`` identity as before) and the evaluator to
    execute with (a mode name becomes None for ``run_project``, the default or the recorded one, and
    ``evaluators.SESSION_EVALUATOR`` for ``session``). Without ``evaluator`` a resume keeps the planned study's
    mode. An explicit session scope selects session when the evaluator is omitted."""
    if evaluator is None and requests.session_scope(outputs) is not None:
        evaluator = "session"
    if evaluator is None:
        mode = (store.recorded_mode(study_dir) if resume else None) or "run_project"
        return mode, (evaluators.SESSION_EVALUATOR if mode == "session" else None)
    mode = evaluators.evaluator_mode(evaluator)
    if mode == "run_project" and isinstance(evaluator, str) and evaluator in evaluators.EVALUATORS:
        return mode, None
    if mode == "session":
        return mode, evaluators.SESSION_EVALUATOR
    return mode, evaluator


def session_outputs(outputs, mode, study_dir, resume, *, default=None):
    """Inherit an explicit ceiling when continuing a plan. Resolve it before requests get their hashes."""
    scope = requests.session_scope(outputs)
    if scope is not None and mode != "session":
        raise wc.WorkflowError("BAD_ARGUMENT", "--session-scope requires --evaluator session")
    if mode != "session" or scope is not None:
        return outputs
    if resume and store.has_study(study_dir):
        default = store.read_study(study_dir).get("session_scope", default)
    return outputs if default is None else {**(outputs or {}), "session_scope": default}


def keep_rule(keep_runs, mode, study_dir, resume, *, best=True):
    """The keep rule of a planning tool (``keep.check_rule``); without ``keep_runs`` a resume keeps the rule the
    planned session study records."""
    if keep_runs is None and resume and mode == "session" and store.has_study(study_dir):
        keep_runs = store.read_study(study_dir).get("keep_runs")
    return check_rule(keep_runs, mode, best=best)


def session_keys(mode, keep_runs, evaluator=evaluators.SESSION_EVALUATOR):
    """The ``study.json`` keys a session study records (none for another mode, whose study keeps its bytes): the
    ``evaluator`` its samples are evaluated with (``study run`` uses it and refuses another) and ``keep_runs``."""
    if mode != "session":
        return {}
    return {"evaluator": evaluator, "keep_runs": keep_runs}


def add_execution_options(parser, *, plan_only=True, outputs=True, evaluator=True):
    group = parser.add_argument_group("execution and evaluation scope")
    group.add_argument("--workers", type=workers_argument, default=1, metavar="N|auto",
                       help=f"worker processes (default 1: serial in this process; {AUTO_HELP})")
    group.add_argument("--resume", action="store_true",
                       help="continue a planned or interrupted study: samples whose request is unchanged and that "
                            "completed with the same evaluator are kept, the rest run")
    if plan_only:
        group.add_argument("--plan-only", action="store_true",
                           help="write the plan (study.json, plan.jsonl, requests/) and stop; run it with "
                                "os-optics-kit study run")
    group.add_argument("--time-limit-s", type=float, metavar="S",
                       help="per evaluation: stop a run still going after S seconds (at its next Engine checkpoint)")
    group.add_argument("--max-memory-mib", type=int, metavar="M",
                       help="per evaluation: stop a run whose process memory reaches M MiB")
    if outputs:
        group.add_argument("--ray-data", choices=("full", "summary"), default="full",
                           help="ray data kept in each run directory (summary: chief rays only; results and hashes "
                                "are the same)")
    if evaluator:
        group.add_argument("--evaluator", choices=tuple(evaluators.EVALUATORS), help=EVALUATOR_HELP)
        if outputs:
            group.add_argument("--session-scope", choices=requests.SESSION_SCOPES,
                               help="use the session evaluator and limit extensions for undecided targets: "
                                    "minimal (none), plane_bounds, or complete (allow both steps as needed). "
                                    "Required dependencies and rated exposures still apply. An explicit scope "
                                    "uses the solid report directly. --keep-runs requests separate full runs.")
    group.add_argument("--keep-runs", choices=KEEP_RULES, help=KEEP_HELP)
    return group


def execution_arguments(args):
    """Keyword arguments of a study tool's run function from the parsed execution options."""
    limits = {"time_limit_s": args.time_limit_s, "max_memory_mib": args.max_memory_mib}
    out = {"workers": args.workers, "resume": args.resume, "plan_only": getattr(args, "plan_only", False),
           "limits": limits if any(v is not None for v in limits.values()) else None}
    if hasattr(args, "ray_data"):
        out["outputs"] = {"ray_data": args.ray_data}
        if getattr(args, "session_scope", None) is not None:
            out["outputs"]["session_scope"] = args.session_scope
    if isinstance(getattr(args, "evaluator", None), str) and args.evaluator in evaluators.EVALUATORS:
        out["evaluator"] = args.evaluator
    if getattr(args, "keep_runs", None) is not None:
        out["keep_runs"] = args.keep_runs
    return out


def scope_brief(summary, limit=20):
    """Bounded evidence about an explicitly scoped session. Preserve stdout for existing commands."""
    evaluation = summary.get("evaluation") or {}
    if "session_scope" not in evaluation:
        return {}
    targets = wc.bounded(evaluation["unresolved_targets"], limit)
    return {"evaluation": {"session_scope": evaluation["session_scope"],
                           "not_computed": evaluation["not_computed"],
                           "unresolved_targets": targets["shown"], "unresolved_targets_omitted": targets["omitted"]}}


def planned_summary(study_dir, kind, extra=None):
    """The document of a study that was planned and not executed (``--plan-only``); ``next`` names the evaluator
    ``study.json`` records."""
    study_dir = Path(study_dir)
    entries = store.read_plan(study_dir)
    study = store.read_study(study_dir)
    return {"status": "PLANNED", "kind": f"{kind}-plan", "samples": len(entries),
            **({"session_scope": study["session_scope"], "keep_runs": study.get("keep_runs")}
               if "session_scope" in study else {}),
            "identity": study["identity"], **(extra or {}),
            "next": run_command(study_dir, resume=False, evaluator=study.get("evaluator")),
            "paths": {"study_dir": study_dir.as_posix(), "study": store.STUDY_FILE, "plan": store.PLAN_FILE,
                      "requests": store.REQUESTS_DIR}}


def cancelled_summary(study_dir, kind, execution):
    """The document of a cancelled execution (exit 130): what ran, and how to continue."""
    study_dir = Path(study_dir)
    return {"status": "CANCELLED", "kind": f"{kind}-execution", "execution": execution.as_dict(),
            "next": run_command(study_dir, resume=True, evaluator=execution.evaluator),
            "paths": {"study_dir": study_dir.as_posix(), "study": store.STUDY_FILE,
                      "journal": store.JOURNAL_FILE, "samples": store.SAMPLES_DIR}}


def execution_brief(study_dir):
    """``study.json`` ``execution`` in short (for a tool's stdout), or None."""
    if study_dir is None:
        return None
    try:
        execution = wc.read_json(Path(study_dir) / store.STUDY_FILE).get("execution") or {}
    except (OSError, ValueError):
        return None
    counts = execution.get("counts") or {}
    return {key: execution.get(key) for key in ("state", "scheduler", "workers", "blas_threads", "seconds")} | {
        key: counts.get(key) for key in ("ran", "reused", "recovered", "refused")}
