"""Aggregation: rows, ``table.csv`` and ``summary.json`` from the saved records of a study, in plan order.

Aggregation reads only files (``study.json``, ``plan.jsonl``, ``samples/<id>/sample.json``) and never runs the
Engine, so it is the same whether the samples ran serially, in parallel, in several resumed executions or were
written by another evaluator. The sweep, sensitivity, tolerance and candidate studies build their summaries from
these helpers and add their own analysis (best sample, finite differences, distributions).

Row columns (``row_from_record``): ``sample_id, outcome, status, state`` (job), ``refused`` (planner or Engine),
``observation_power_states`` (plane id to quantity state), ``in_model_scope, execution, execution_outcome``
(``COMPLETED`` or ``PARTIAL``; empty for a sample without a run), ``budgets_exhausted`` (the budgets the run
reached; a ``COMPLETED`` run can list some too), ``requirements, model_scope_issues, out_of_model_issues, warnings, error_stage, error_code,
error_problems``, ``param:<name>`` and
``param:<name>:unit`` per parameter, per target ``target:<id>`` (value in the target unit) with ``:status``, ``:unit``,
``:assessment``, ``:issue_codes``, ``:quantity_state``, ``:exact``, ``:value_kind`` (``workflow_common.target_value_use``),
``:applicability_issue_codes``, then ``project_hash, input_hash,
result_hash, engine_build_id, catalog_version, run_dir`` (study-relative) and ``seconds``.
"""

from __future__ import annotations

from decimal import Decimal
import math
from pathlib import Path

from .. import workflow_common as wc
from ..design_scope import guard_delivery
from . import result_binding, store


# --------------------------------------------------------------------------------------------- records

def collect_records(study_dir, entries=None):
    """``[(plan entry, record)]`` in plan order. A sample without a record gets a ``NOT_RUN`` record (outcome
    ``ERROR``, code ``NOT_RUN``), so a partly executed study still aggregates."""
    study_dir = Path(study_dir)
    entries = store.read_plan(study_dir) if entries is None else entries
    out = []
    for entry in entries:
        record = store.read_record(study_dir, entry["sample_id"])
        labels = entry.get("labels") or {}
        wrong_unit = (result_binding.locked_focus(entry) and record is not None
                      and (record.get("sample_id") != entry["sample_id"]
                           or record.get("physical_sha256") != labels.get("physical_sha256")))
        if wrong_unit or record is None or record.get("request_hash") != entry["request_hash"]:
            record = wc.error_record("not_run", "NOT_RUN", [{"code": "NOT_RUN", "message": "no record for the "
                                                                     "planned request of this sample"}])
            record.update({"sample_id": entry["sample_id"], **(entry.get("labels") or {}),
                           "request_hash": entry["request_hash"], "state": "NOT_RUN"})
        out.append((entry, record))
    return out


def parameter_values(record, parameters, field="value"):
    """``{name: number}`` of a record's ``parameters`` label (``field``: ``value`` or ``offset``)."""
    saved = record.get("parameters") or {}
    return {p["name"]: (saved.get(p["name"]) or {}).get(field) for p in parameters}


def sample_status(record):
    """Keep job completion, an Engine refusal and plane power independent, including for older samples."""
    error = record.get("error") or {}
    state = record.get("state")
    power_states = record.get("observation_power_states")
    if not isinstance(power_states, dict):  # older records kept the state only on targets attached to a plane
        power_states = {t["observation_id"]: t["observation_power_state"] for t in record.get("targets") or []
                        if t.get("observation_id") and t.get("observation_power_state")}
    return {"state": state, "execution_outcome": (record.get("execution") or {}).get("outcome"),
            "refused": state == "REFUSED" or error.get("code") in ("PROJECT_REFUSED", "RUN_REFUSED"),
            "error_stage": error.get("stage"), "error_code": error.get("code"),
            "error_problems": sorted({p["code"] for p in error.get("problems") or [] if p.get("code")}),
            "observation_power_states": power_states}


def row_from_record(sample_id, values, parameters, record, study_dir):
    """One table row of a sample record (module docstring); ``values``: ``param:`` column values by name."""
    execution = record.get("execution") or {}
    row = {"sample_id": sample_id, "outcome": wc.record_outcome(record), "status": record.get("status"),
           "in_model_scope": record.get("in_model_scope"),
           "execution": record.get("execution"), **sample_status(record),
           "budgets_exhausted": list((execution.get("budgets") or {}).get("exhausted") or []),
           "requirements": record.get("requirements"),
           "model_scope_issues": sorted({i.get("code") for i in record.get("model_scope_issues") or []}),
           "out_of_model_issues": sorted({i.get("code") for i in record.get("out_of_model_issues") or []}),
           "warnings": record.get("warnings") or []}
    for parameter in parameters:
        row[f"param:{parameter['name']}"] = values[parameter["name"]]
        row[f"param:{parameter['name']}:unit"] = parameter["unit"]
    for target in record.get("targets") or []:
        row[f"target:{target['id']}"] = target["value"]
        row[f"target:{target['id']}:status"] = target["status"]
        row[f"target:{target['id']}:unit"] = target["unit"]
        row[f"target:{target['id']}:assessment"] = target.get("assessment")
        row[f"target:{target['id']}:issue_codes"] = target.get("issue_codes")
        row[f"target:{target['id']}:quantity_state"] = target.get("quantity_state")
        use = wc.target_value_use(target)
        row[f"target:{target['id']}:exact"] = use["kind"] == "EXACT"
        row[f"target:{target['id']}:value_kind"] = use["kind"]
        row[f"target:{target['id']}:applicability_issue_codes"] = target.get("applicability_issue_codes")
    identity = record.get("identity") or {}
    row.update({key: identity.get(key) for key in (
        "project_hash", "input_hash", "result_hash", "engine_build_id", "catalog_version")})
    row["run_dir"] = run_dir_of(record, study_dir)
    row["seconds"] = round(record.get("seconds") or 0.0, 4)
    return row


def run_dir_of(record, study_dir):
    """The record's run directory relative to the study directory (None without one)."""
    run_dir = record.get("run_dir")
    if run_dir is None:
        return None
    path = Path(run_dir)
    if not path.is_absolute():
        return path.as_posix()  # study-relative already
    return wc.relative(path, study_dir)


def resolve_paths(record, study_dir):
    """A copy of a record whose ``sample_dir``, ``project_file`` and ``run_dir`` are paths a reader can open (the saved
    record keeps them study-relative)."""
    out = dict(record)
    for key in ("sample_dir", "project_file", "run_dir"):
        value = out.get(key)
        if value is not None and not Path(value).is_absolute():
            out[key] = (Path(study_dir) / value).as_posix()
    return out


def rows_from_records(study_dir, pairs, parameters, *, field="value"):
    """Rows of ``collect_records`` pairs; ``param:`` columns from the record's ``parameters`` label ``field``."""
    return [row_from_record(entry["sample_id"], parameter_values(record, parameters, field), parameters, record,
                            study_dir) for entry, record in pairs]


# --------------------------------------------------------------------------------------------- columns / counts

def columns(rows):
    """Every key of the rows, in first-seen order."""
    out = []
    for row in rows:
        for key in row:
            if key not in out:
                out.append(key)
    return out


def target_units(rows):
    units = {}
    for row in rows:
        for key, value in row.items():
            if key.startswith("target:") and key.endswith(":unit") and value is not None:
                units.setdefault(key[len("target:"):-len(":unit")], value)
    return units


def counts(rows):
    """Outcome counts with explicit denominators, and ``by_execution``: the samples that have a run, by the Engine's
    execution outcome (``COMPLETED``, ``PARTIAL``)."""
    by = {outcome: 0 for outcome in wc.OUTCOMES}
    by_execution = {}
    for row in rows:
        by[row["outcome"]] += 1
        if row.get("execution_outcome") is not None:
            by_execution[row["execution_outcome"]] = by_execution.get(row["execution_outcome"], 0) + 1
    total = len(rows)
    evaluable = by["PASS"] + by["FAIL"]
    return {"requested": total, "by_outcome": by, "by_execution": dict(sorted(by_execution.items())),
            "pass_fraction": {"numerator": by["PASS"], "denominator": total,
                              "value": by["PASS"] / total if total else None,
                              "definition": "PASS samples / all requested samples"},
            "pass_fraction_among_evaluable": {"numerator": by["PASS"], "denominator": evaluable,
                                              "value": by["PASS"] / evaluable if evaluable else None,
                                              "definition": "PASS / (PASS + FAIL)"}}


def state_counts(pairs):
    """Job states of the records (``COMPLETED``, ``REFUSED``, ``FAILED``, ``CANCELLED``, ``NOT_RUN``)."""
    out = {}
    for _entry, record in pairs:
        state = record.get("state") or "COMPLETED"
        out[state] = out.get(state, 0) + 1
    return out


# --------------------------------------------------------------------------------------------- writers

def write_table(study_dir, rows, table_columns=None, name="table.csv"):
    """``table.csv`` (LF) of ``rows``; returns the columns."""
    guard_delivery("write_table")
    table_columns = columns(rows) if table_columns is None else table_columns
    wc.write_csv(Path(study_dir) / name, rows, table_columns)
    return table_columns


#: What the ``evaluation`` block of a session study's summary means.
SESSION_MEANING = (
    "every sample was evaluated with the session evaluator: its target values and assessments are those of the "
    "Engine's selective evaluation (requirements and the optical-solid check); the capabilities in not_computed were "
    "not computed, so facts only they give (plane power bounds, budgets of the untraced-light analysis, non-warning "
    "issues of those parts) are absent, not implied; result_hash is the hash of that selective result, and a row has a "
    "run_dir only when keep_runs kept a verified complete run for it")


def evaluation_block(study_dir):
    """The summary's ``evaluation`` block of a session study, or of a study with a keep step (``study.json``
    ``kept_runs``): ``evaluator``, ``keep_runs`` (the keep step's record), ``not_computed`` (the union over the
    samples' records) and ``meaning``; None for any other study, whose summary keeps its bytes."""
    guard_delivery("evaluation_block")
    study = wc.read_json(Path(study_dir) / store.STUDY_FILE)
    mode = store.identity_evaluator(study.get("identity"))
    kept = study.get("kept_runs")
    if mode != "session" and kept is None:
        return None
    not_computed = set()
    unresolved = set()
    for _entry, record in collect_records(study_dir):
        evaluation = record.get("evaluation") or {}
        not_computed.update(evaluation.get("not_computed") or ())
        unresolved.update(evaluation.get("unresolved_targets") or ())
    policy = {"session_scope": study["session_scope"]} if "session_scope" in study else {}
    if policy or unresolved:
        policy["unresolved_targets"] = sorted(unresolved)
    return {"evaluator": mode, "keep_runs": kept, "not_computed": sorted(not_computed), **policy,
            "meaning": SESSION_MEANING if mode == "session" else None}


def write_summary(study_dir, summary):
    """Write ``summary.json``; a session study's summary gains its ``evaluation`` block (``evaluation_block``)."""
    block = evaluation_block(study_dir)
    if block is not None:
        summary["evaluation"] = block
    return store.write_json_atomic(Path(study_dir) / "summary.json", summary)


def finish_study(study_dir, rows):
    """Record the run catalog provenance and the aggregation time in ``study.json`` and the journal event
    ``aggregated``; returns the study. It holds the study's ownership while it does, so it is refused
    (``STUDY_RUNNING``) while an execution runs: an aggregation calls it before it writes any other file."""
    guard_delivery("finish_study")
    with store.owned(study_dir):
        study = wc.read_json(Path(study_dir) / store.STUDY_FILE)
        study["catalog"] = wc.run_catalog_identity(rows)
        study["finished"] = wc.utc_now()
        store.write_study(study_dir, study)
        store.append_journal(study_dir, store.AGGREGATED_EVENT, rows=len(rows))
    return study


def identity(study, rows, base_project_hash=None):
    """The ``identity`` block of a summary: Engine of the study, catalog of the saved runs, base Project hash."""
    return {"engine": study["engine"], **wc.run_catalog_identity(rows), "base_project_hash": base_project_hash}


#: ``no_result.first`` shows at most this many of the sample's problems.
ERROR_PROBLEMS_SHOWN = 5


def no_result(pairs):
    """``{"message", "errors": {code: samples}, "first": {sample_id, error}}`` of a study none of whose samples was
    evaluated (every outcome is ``ERROR``: refused, failed or not run), else None. Such a study ends with status
    ``NO_RESULT`` (exit 4), whatever its constraints."""
    if any(record.get("outcome") != "ERROR" for _entry, record in pairs):
        return None
    errors = {}
    for _entry, record in pairs:
        code = (record.get("error") or {}).get("code")
        errors[code] = errors.get(code, 0) + 1
    entry, record = pairs[0]
    error = record.get("error") or {}
    return {"message": f"none of the {len(pairs)} samples was evaluated; every samples/<sample_id>/sample.json states "
                       "its error. Correct the cause, then repeat the planning command with --resume",
            "errors": errors, "first": {"sample_id": entry["sample_id"], "error": {
                **error, "problems": list(error.get("problems") or [])[:ERROR_PROBLEMS_SHOWN]}}}


def aggregate_generic(study_dir, *, plots=False, report=False):
    """Summary of a study without a tool-specific analysis (candidate studies, studies planned through Python):
    rows of every planned sample with the study's ``parameters`` (``[{name, unit}]``) and its ``row_labels``
    (label keys copied to each row), outcome counts, ``table.csv`` and ``summary.json``."""
    guard_delivery("aggregate_generic")
    study_dir = Path(study_dir)
    study = wc.read_json(study_dir / store.STUDY_FILE)
    parameters = list(study.get("parameters") or [])
    pairs = collect_records(study_dir)
    rows = rows_from_records(study_dir, pairs, parameters)
    for row, (_entry, record) in zip(rows, pairs):
        for key in study.get("row_labels") or []:
            row[key] = record.get(key)
    study = finish_study(study_dir, rows)  # first: refused while an execution owns the study
    table_columns = write_table(study_dir, rows)
    by_state = state_counts(pairs)
    failed = no_result(pairs)
    summary = {
        "status": "NO_RESULT" if failed else "COMPLETED",
        "kind": f"{study.get('kind')}-summary", "counts": counts(rows),
        "states": by_state, "feasible": None, "stopped_by": (study.get("execution") or {}).get("stopped_by"),
        "objective": None, "constraints": [], "best": None, "no_feasible": None,
        "parameters": [{"name": p["name"], "unit": p.get("unit"), "count": len(rows)} for p in parameters],
        "targets": target_units(rows), "columns": table_columns, "rows": rows,
        "identity": identity(study, rows, (study.get("base_project") or {}).get("project_hash")),
        "paths": {"study_dir": study_dir.as_posix(), "study": "study.json", "table": "table.csv",
                  "summary": "summary.json", "samples": "samples"},
    }
    if failed:
        summary["no_result"] = failed
    write_summary(study_dir, summary)
    return summary


# --------------------------------------------------------------------------------------------- locked-focus acceptance

def _all_pass(outcomes):
    """Three-valued AND. A known violation survives any missing evidence, including a missing condition."""
    states = set(outcomes)
    return "FAIL" if "FAIL" in states else "PASS" if states == {"PASS"} else "UNKNOWN"


def _unique_by(rows, key):
    """Ambiguous evidence is missing evidence. Never let the last duplicate win."""
    out = {}
    for row in rows or []:
        if isinstance(row, dict) and isinstance(row.get(key), str):
            name = row[key]
            out[name] = row if name not in out else None
    return out


def focus_lock(sample_id, physical_sha256, condition, focus_mm, *, request_hash):
    """The common identity on a locked optical reading and each separately supplied check."""
    return {"sample_id": sample_id, "physical_sha256": physical_sha256, "request_hash": request_hash,
            "name": condition["name"], "distance_mm": condition["distance_mm"], "focus_mm": focus_mm}


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def grade_component(component, reading):
    """Grade one named component by its declared operator, in its original unit. Preserve qualified numbers."""
    reading = reading or {}
    value = reading.get("value")
    kind = reading.get("value_kind") if _finite(value) else "NO_VALUE"
    if reading and reading.get("unit") != component["unit"]:
        kind = "UNIT_MISMATCH"
    out = {**component, "value": value if _finite(value) else None, "value_kind": kind or "UNDECIDED",
           "margin": None, "outcome": None, "reason": reading.get("reason")}
    if component["use"] == "diagnostic":
        return out
    out["outcome"] = "UNKNOWN"
    if kind == "EXACT":
        op = component["operator"]
        margin = (value - component["threshold"]) * (1 if op in (">", ">=") else -1)
        if _finite(margin):
            passed = margin > 0 if op in ("<", ">") else margin >= 0
            out.update(outcome="PASS" if passed else "FAIL", margin=margin)
    return out


def focus_command(nominal, offset):
    """Compose the declared millimetres in decimal before testing a closed travel limit or moving a part."""
    return float(Decimal(str(nominal)) + Decimal(str(offset)))


def command_allowed(focus, condition, plan, *, allow_off_grid=False):
    """Actual commands must be finite and in range. Only diagnostic interventions may leave a declared grid."""
    nominal = condition["nominal_focus_mm"]
    low, high = plan["compensators"][0]["bounds"]
    if not _finite(focus) or not focus_command(nominal, low) <= focus <= focus_command(nominal, high):
        return False
    grid = plan.get("focus_offsets_mm")
    return grid is None or allow_off_grid is True or any(
        math.isclose(focus, focus_command(nominal, offset), rel_tol=2e-15, abs_tol=1e-15) for offset in grid)


def joint_acceptance(record, plan, *, allow_off_grid=False):
    """Derive one unit's verdicts from saved evidence alone, using the normalized compensation plan.

    Require the same request, sample, physical draw, condition and *actual* focus on each evidence block. Missing,
    duplicate, unqualified or mismatched evidence stays UNKNOWN. A check that was never requested is None.
    """
    from .compensation import plan_identity

    sample_id, physical = record.get("sample_id"), record.get("physical_sha256")
    block = record.get("compensation") if isinstance(record.get("compensation"), dict) else {}
    request_hash = record.get("request_hash")
    matched = (isinstance(request_hash, str) and bool(request_hash) and block.get("request_hash") == request_hash
               and block.get("plan_sha256") == plan_identity(plan))
    saved = _unique_by(block.get("conditions"), "name") if matched else {}
    mechanical, policy = "assembly" in plan, plan.get("acceptance_enabled", False)
    conditions = []
    for condition in plan["conditions"]:
        item = saved.get(condition["name"]) or {}
        focus = item.get("focus_mm")
        off_grid = item.get("off_grid") is True
        valid = (isinstance(sample_id, str) and bool(sample_id) and item.get("state") == "SOLVED"
                 and item.get("distance_mm") == condition["distance_mm"]
                 and command_allowed(focus, condition, plan, allow_off_grid=allow_off_grid and off_grid))
        lock = focus_lock(sample_id, physical, condition, focus if valid else None, request_hash=request_hash)

        def evidence(key):
            data = item.get(key)
            if not valid or not isinstance(data, dict) or data.get("lock") != lock or data.get("error"):
                return {}
            if not _finite(data["lock"].get("focus_mm")) or not _finite(data["lock"].get("distance_mm")):
                return {}
            if "focus_mm" in data and (not _finite(data["focus_mm"]) or data["focus_mm"] != focus):
                return {}
            return data

        def check(key):
            outcome = evidence(key).get("outcome")
            return outcome if outcome in ("PASS", "FAIL") else "UNKNOWN"

        optics = evidence("optics")
        execution = (optics.get("execution") or {}).get("outcome")
        measured = optics.get("readings") if execution in (None, "COMPLETED", "PARTIAL") else []
        readings = _unique_by(measured, "target")
        components = [grade_component(c, readings.get(c["target"])) for c in plan["components"]]
        optical = _all_pass(c["outcome"] for c in components if c["use"] != "diagnostic")
        if execution == "PARTIAL" and optical == "PASS":
            optical = "UNKNOWN"
        assembly = check("assembly") if mechanical else None
        if mechanical:
            posed_hash = evidence("assembly").get("posed_project_hash")
            optics_hash = (optics.get("identity") or {}).get("project_hash")
            if posed_hash and optics_hash and posed_hash != optics_hash:
                assembly = "UNKNOWN"
        acceptance = check("constraint_policy") if policy else None
        joint = _all_pass(s for s in (optical, assembly, acceptance) if s) if mechanical or policy else None
        conditions.append({**lock, "off_grid": off_grid, "optical": optical, "mechanical": assembly, "policy": acceptance,
                           "joint": joint, "execution_outcome": execution, "components": components,
                           "unknown_components": sum(c["outcome"] == "UNKNOWN" for c in components)})
    states = {key: _all_pass(c[key] for c in conditions) if enabled else None
              for key, enabled in (("optical", True), ("mechanical", mechanical), ("policy", policy),
                                   ("joint", mechanical or policy))}
    return {"sample_id": sample_id, "physical_sha256": physical, "request_hash": request_hash,
            "conditions": conditions, **states,
            "required_components": len(conditions) * sum(c["use"] != "diagnostic" for c in plan["components"]),
            "unknown_components": sum(c["unknown_components"] for c in conditions)}
