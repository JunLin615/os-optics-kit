"""Kept runs: complete, verified Engine runs for the chosen samples of a session study (``--keep-runs``).

A study evaluated with the session evaluator (``evaluators.run_session``) writes no run directory. After its execution
the keep step makes one for each sample the rule chooses, with the default evaluator (``evaluators.run_project``: one
fresh ``run_optical_project`` with the request's ``ray_data``, written to ``samples/<id>/run``), verifies it as
``os-optics project verify`` does (``workflow_common.read_saved_run(..., require_integrity=True)``) and compares it
with the session record (``workflow_common.evaluator_differences``). The sample record keeps the session's numbers and
result hash; the run is attached: ``run_dir`` names it and ``kept_run`` holds ``rule``, the run's ``result_hash``,
``verified``, ``agrees``, the first ``differences`` and ``seconds`` (or ``state`` ``FAILED`` with the ``error`` of a
run that was refused or stopped: no run directory is kept then).

Rules (``KEEP_RULES``): ``none`` keeps no run; ``failed`` the completed samples whose outcome is FAIL, OUT_OF_MODEL or
UNKNOWN; ``best`` the sample the study names best (a sweep: the summary's best sample, none without one; sensitivity
and tolerance: the nominal ``s0000``; a candidate study has none and refuses it); ``all`` every completed sample
without an error. The default is ``none`` for a session study and ``all`` for a ``run_project`` study, which keeps every
run by construction and accepts no other rule.

The step owns the study while it runs. A chosen sample whose run directory exists is kept as it is when the run
verifies and is the one its record names (same ``result_hash`` in ``kept_run``, same project, input and Engine build):
journal ``kept_run_reused``; otherwise the run is made again (``kept_run_replaced`` when one was there, else ``kept``).
A sample that is not chosen loses its run directory and ``kept_run`` (``kept_run_removed``), so a narrower rule on
``--resume`` prunes the study. The runs are made one after another in this process; on aspheric-like designs each one
is a complete run (minutes on os-optics 0.15.0). ``study.json`` ``kept_runs`` records the outcome.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import time

from .. import workflow_common as wc
from . import aggregate as agg, evaluators, store

KEEP_RULES = ("none", "failed", "best", "all")
FAILED_OUTCOMES = ("FAIL", "OUT_OF_MODEL", "UNKNOWN")
#: The keep rule of each evaluator mode when none is given.
DEFAULT_RULES = {"run_project": "all", "session": "none"}
#: ``kept_run.differences`` lists at most this many field paths.
DIFFERENCES_SHOWN = 20
RUN_DIR = "run"


def check_rule(rule, mode, *, best=True):
    """The keep rule of a study with evaluator ``mode`` (``run_project``, ``session``; None: another evaluator):
    ``rule`` or the mode's default. Refuses (``BAD_ARGUMENT``) an unknown rule, a rule other than ``all`` for an
    evaluator that writes its own runs, and ``best`` where the study names no best sample (``best=False``)."""
    if rule is None:
        return DEFAULT_RULES.get(mode, "all")
    if rule not in KEEP_RULES:
        raise wc.WorkflowError("BAD_ARGUMENT", f"--keep-runs is one of {', '.join(KEEP_RULES)}, not {rule!r}")
    if mode != "session" and rule != "all":
        raise wc.WorkflowError("BAD_ARGUMENT", f"--keep-runs {rule} needs --evaluator session: the "
                               f"{mode or 'given'} evaluator writes every sample's run itself (all)",
                               keep_runs=rule, evaluator=mode)
    if rule == "best" and not best:
        raise wc.WorkflowError("BAD_ARGUMENT", "--keep-runs best: a candidate study names no best sample; use failed, "
                               "all or none", keep_runs=rule)
    return rule


def session_record(record):
    """Whether a sample record was made by a session evaluator (``run_session`` or its compensated form)."""
    return evaluators.MODES.get(record.get("evaluator")) == "session"


def kept_samples(pairs, rule, best=None):
    """The sample ids ``rule`` chooses among ``collect_records`` pairs (module docstring); ``best``: the study's best
    sample id (None: none)."""
    if rule == "none":
        return []
    chosen = []
    for entry, record in pairs:
        if record.get("state") != "COMPLETED" or record.get("error") or not session_record(record):
            continue
        sample_id = entry["sample_id"]
        if (rule == "all" or (rule == "failed" and record.get("outcome") in FAILED_OUTCOMES)
                or (rule == "best" and sample_id == best)):
            chosen.append(sample_id)
    return chosen


def _relative_run(sample_id):
    return f"{store.SAMPLES_DIR}/{sample_id}/{RUN_DIR}"


def _existing_run_is_kept(run_dir, record, selected):
    """Whether the run directory there verifies and is the run ``record`` attaches."""
    kept = record.get("kept_run") or {}
    if not run_dir.is_dir() or not kept.get("result_hash") or record.get("run_dir") is None:
        return False
    try:
        _summary, fields = wc.read_saved_run(run_dir, selected, require_integrity=True)
    except Exception:  # noqa: BLE001 - a run that cannot be read or verified is made again
        return False
    identity, saved = fields["identity"], record.get("identity") or {}
    return identity.get("result_hash") == kept["result_hash"] and all(
        identity.get(key) == saved.get(key) for key in ("project_hash", "input_hash", "engine_build_id"))


def _make_run(study_dir, sample_id, record, rule, limits):
    """Make, verify and compare the kept run of one sample; returns the updated record."""
    request = store.read_request(study_dir, sample_id)
    folder = store.sample_dir(study_dir, sample_id)
    run_dir = folder / RUN_DIR
    shutil.rmtree(run_dir, ignore_errors=True)
    started = time.perf_counter()
    outputs = {**request["outputs"], "run_directory": True}
    outputs.pop("session_scope", None)  # This full run was requested separately by the keep rule.
    made = evaluators.run_project({**request, "outputs": outputs}, folder, limits)
    seconds = round(time.perf_counter() - started, 4)
    record = dict(record)
    if made.get("error") is not None or made.get("run_dir") is None:
        shutil.rmtree(run_dir, ignore_errors=True)
        record["run_dir"] = None
        record["kept_run"] = {"rule": rule, "state": "FAILED", "error": made.get("error"), "seconds": seconds}
        return record
    try:
        _summary, fields = wc.read_saved_run(run_dir, request["selected_targets"], require_integrity=True)
    except wc.WorkflowError as exc:
        shutil.rmtree(run_dir, ignore_errors=True)
        record["run_dir"] = None
        record["kept_run"] = {"rule": rule, "state": "FAILED", "error": exc.as_dict(), "seconds": seconds}
        return record
    not_computed = (record.get("evaluation") or {}).get("not_computed") or ()
    differences = wc.evaluator_differences(record, fields, not_computed=not_computed)
    record["run_dir"] = _relative_run(sample_id)
    record["kept_run"] = {"rule": rule, "state": "KEPT", "result_hash": fields["identity"].get("result_hash"),
                          "verified": True, "agrees": not differences,
                          "differences": differences[:DIFFERENCES_SHOWN], "seconds": seconds}
    return record


def keep_runs(study_dir, rule, *, best=None, limits=None):
    """Apply ``rule`` to the session samples of the study in ``study_dir`` (module docstring); returns the
    ``kept_runs`` block written to ``study.json``. Ctrl-C during a kept run stops the step (``KeyboardInterrupt``
    after the bookkeeping is written); a resume runs it again."""
    study_dir = Path(study_dir)
    started = time.perf_counter()
    block = {"rule": rule, "best": best if rule == "best" else None, "kept": [], "made": [], "reused": [],
             "replaced": [], "removed": [], "agree": 0, "disagree": [], "failed": [], "seconds": 0.0}
    interrupted = False
    with store.owned(study_dir):
        pairs = agg.collect_records(study_dir)
        chosen = set(kept_samples(pairs, rule, best))
        to_make = []
        for entry, record in pairs:
            sample_id = entry["sample_id"]
            if not session_record(record) or record.get("request_hash") != entry["request_hash"]:
                continue
            run_dir = store.sample_dir(study_dir, sample_id) / RUN_DIR
            if sample_id not in chosen:
                if run_dir.exists() or record.get("run_dir") is not None or record.get("kept_run") is not None:
                    shutil.rmtree(run_dir, ignore_errors=True)
                    store.write_json_atomic(store.sample_path(study_dir, sample_id),
                                            {**record, "run_dir": None, "kept_run": None})
                    block["removed"].append(sample_id)
                    store.append_journal(study_dir, "kept_run_removed", sample_id)
                continue
            if _existing_run_is_kept(run_dir, record, record.get("selected_targets")):
                block["reused"].append(sample_id)
                block["kept"].append(sample_id)
                if (record.get("kept_run") or {}).get("agrees"):
                    block["agree"] += 1
                else:
                    block["disagree"].append(sample_id)
                store.append_journal(study_dir, "kept_run_reused", sample_id)
                continue
            to_make.append((sample_id, record, run_dir.exists()))
        if to_make:
            print(f"keep-runs {rule}: {len(to_make)} complete run(s) to make with run_project", file=sys.stderr)
            store.append_journal(study_dir, "keep_started", rule=rule, runs=len(to_make))
        for sample_id, record, replacing in to_make:
            updated = _make_run(study_dir, sample_id, record, rule, limits)
            store.write_json_atomic(store.sample_path(study_dir, sample_id), updated)
            kept = updated["kept_run"]
            if kept["state"] == "FAILED":
                block["failed"].append(sample_id)
                store.append_journal(study_dir, "kept_run_failed", sample_id, worker_s=kept["seconds"],
                                     code=(kept.get("error") or {}).get("code"))
                problems = (kept.get("error") or {}).get("problems") or []
                if any(isinstance(p, dict) and p.get("code") == "INTERRUPTED" for p in problems):
                    interrupted = True
                    break
                continue
            block["made"].append(sample_id)
            block["kept"].append(sample_id)
            if replacing:
                block["replaced"].append(sample_id)
            if kept["agrees"]:
                block["agree"] += 1
            else:
                block["disagree"].append(sample_id)
            store.append_journal(study_dir, "kept_run_replaced" if replacing else "kept", sample_id,
                                 agrees=kept["agrees"], worker_s=kept["seconds"])
        block["seconds"] = round(time.perf_counter() - started, 3)
        if interrupted:
            block["state"] = "CANCELLED"
        study = store.read_study(study_dir)
        study["keep_runs"] = rule
        study["kept_runs"] = block
        store.write_study(study_dir, study)
    if interrupted:
        raise KeyboardInterrupt
    return block


def after_execution(study_dir, rule, *, best=None, limits=None):
    """The keep step of a study after its execution, when it applies (a session study): ``rule`` (None: the one
    ``study.json`` records, else ``none``); ``best``: the best sample id, or a function of no argument that gives it
    (called only for the rule ``best``). Returns the ``kept_runs`` block, None for a study of another evaluator."""
    study = store.read_study(study_dir)
    mode = store.identity_evaluator(study["identity"])
    if mode != "session":
        return None
    rule = check_rule(rule if rule is not None else study.get("keep_runs"), mode)
    best_id = best() if callable(best) and rule == "best" else (None if callable(best) else best)
    return keep_runs(study_dir, rule, best=best_id, limits=limits)
