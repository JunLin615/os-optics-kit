"""Read the samples a report cites. Check saved records without running any evaluator."""

from __future__ import annotations

import csv

from .. import workflow_common as wc
from . import aggregate, evaluators, keep, result_binding, store


def _different(sample_id, detail):
    raise wc.WorkflowError("STUDY_IDENTITY", f"{sample_id}: {detail}", sample_id=sample_id)


# A pre-diagnostics table omitted this entire group of columns. Recognize it by its
# header, never by a missing cell in a current row. Both versions use study schema 1.
_STATUS_COLUMNS = {"state", "refused", "observation_power_states"}


def _diagnostic(key):
    return key in _STATUS_COLUMNS or (key.startswith("target:") and key.endswith(":issue_codes"))


def _check_row(study_dir, study, row, record, *, legacy):
    """Use the aggregation rule, including record_outcome and the target quantity/assessment columns."""
    sid = row["sample_id"]
    try:
        targets = [target["id"] for target in record.get("targets") or []]
        normalized = study.get("normalized") or {}
        parameters = normalized.get("parameters", study.get("parameters")) or []
        # Sensitivity and tolerance report perturbations in param columns, absolute values in sample records.
        offsets = bool(normalized) and all("nominal" in p for p in parameters)
        values = aggregate.parameter_values(record, parameters, "offset" if offsets else "value")
        rebuilt = aggregate.row_from_record(sid, values, parameters, record, study_dir)
        for key in study.get("row_labels") or []:
            rebuilt[key] = record.get(key)
    except (AttributeError, KeyError, TypeError, ValueError):
        _different(sid, "invalid sample record")
    if (record.get("sample_id") != sid or record.get("outcome") != rebuilt["outcome"]
            or len(targets) != len(set(targets))):
        _different(sid, "inconsistent sample id, outcome or target ids")
    for key, value in rebuilt.items():
        if legacy and key not in row and _diagnostic(key):
            continue
        if key != "seconds" and (key not in row or row[key] != value):
            _different(sid, f"summary and sample differ at {key}")
    if any(key.startswith("target:") and key not in rebuilt for key in row):
        _different(sid, "summary contains a target absent from the sample")


def _check_project(folder, record, request, mode):
    sid = record["sample_id"]
    path = folder / "project.json"
    digest = record.get("project_file_sha256")
    if not digest:
        if record.get("run_dir") or (mode and record.get("status") is not None):
            _different(sid, "missing sample Project digest")
        return
    if (record.get("project_file") != f"samples/{sid}/project.json" or not path.is_file()
            or wc.sha256_file(path) != digest):
        _different(sid, "sample Project file differs from the saved record")
    document = wc.read_json(path)
    # A custom evaluator may transform its input, e.g. by thermal expansion.
    if mode and request and wc.canonical_digest(document) != wc.canonical_digest(request["project"]):
        _different(sid, "sample Project differs from the planned Project")
    project_hash = (record.get("identity") or {}).get("project_hash")
    if project_hash:
        from os_optics.local import load_project

        if load_project(document).content_hash() != project_hash:
            _different(sid, "sample Project differs from the result identity")


def _check_job(record, request):
    """A planner refusal has no evaluated Project. A worker failure has no successful measurement."""
    sid, state = record["sample_id"], record.get("state")
    error = record.get("error") or {}
    refusal = (request or {}).get("refusal")
    # A stop rule can supersede a later refusal with an explicit NOT_RUN record.
    if refusal is not None and not (state == "NOT_RUN" and error.get("code") == "STOPPED"):
        expected = {**refusal, "problems": refusal.get("problems") or []}
        if (state != "REFUSED" or record.get("worker") != "planner" or record.get("evaluator") is not None
                or any(error.get(k) != expected[k] for k in ("stage", "code", "problems"))):
            _different(sid, "sample differs from the planned refusal")
    elif state == "REFUSED" and request and record.get("worker") == "planner":
        _different(sid, "planner refused a request without a refusal")
    if state in ("NOT_RUN", "REFUSED") and record.get("project_file_sha256"):
        _different(sid, "unexecuted sample claims a Project")

    # Cancellation during a compensation solve or intervention may leave a
    # completed as-built measurement. Its outcome describes only that stage.
    labels = request["labels"] if request else record
    interrupted_solve = (state == "CANCELLED" and record.get("result_stage") == "as_built"
                         and labels.get("compensation_plan") and not error
                         and (((record.get("compensation") or {}).get("reason") or {}).get("code") == "RUN_STOPPED"
                              or "fixed_stages" in record))
    failed = state in ("FAILED", "CANCELLED", "NOT_RUN", "REFUSED") and not interrupted_solve
    if failed or error.get("code") in ("PROJECT_REFUSED", "RUN_REFUSED"):
        if (not error or record.get("outcome") != "ERROR" or record.get("run_dir") or record.get("targets")
                or record.get("status") is not None or record.get("execution") is not None
                or (record.get("identity") or {}).get("result_hash")):
            _different(sid, "failed or refused sample claims a result")


def _check_result(folder, record, request):
    """A kept complete run is an attachment, distinct from a session's selective evaluation."""
    sid = record["sample_id"]
    selected = record.get("selected_targets")
    mode = evaluators.MODES.get(record.get("evaluator"))
    _check_job(record, request)
    _check_project(folder, record, request, mode)
    if mode and request and not record.get("error") and request["selected_targets"] != selected:
        _different(sid, "selected targets differ from the plan")
    if record.get("run_dir") is None:
        if (mode == "run_project" and request and request["outputs"]["run_directory"]
                and not record.get("error")):
            _different(sid, "missing planned run")
        return "RECORD_ONLY"
    if record["run_dir"] != f"samples/{sid}/run" or not (folder / "run" / "manifest.json").is_file():
        _different(sid, "missing or misplaced saved run")
    if keep.session_record(record):
        if not keep._existing_run_is_kept(folder / "run", record, selected):
            _different(sid, "kept run differs from the session attachment")
        return "SESSION_ATTACHMENT"
    _, fields = wc.read_saved_run(folder / "run", selected, require_integrity=True)
    for key, value in fields.items():
        # Records from Kit 0.9.0 and older have the target-level power facts but no full
        # plane map, also after a newer Kit aggregated the study again. Check every
        # recorded field and leave an absent map absent.
        if key == "observation_power_states" and key not in record:
            continue
        if key != "run_dir" and record.get(key) != value:
            _different(sid, f"saved run and sample differ at {key}")
    return "SAVED_RUN"


def _check_binding(folder, request, record):
    """Check grouped and locked-focus units. An older, unbound record stays unbound."""
    if request and request["labels"].get("role") == "nominal":
        result_binding.verify_record(request, record, folder)
        return None
    expected = request and result_binding.required(request)
    if not expected and not record.get("physical_sha256"):
        return None
    if result_binding.KEY not in record:
        return {"status": "MISSING", "sha256": None}
    if not expected:
        _different(record["sample_id"], "result binding has no matching request")
    result_binding.verify_record(request, record, folder)
    return {"status": "VERIFIED", "sha256": record[result_binding.KEY]}


def _read_record(study_dir, plan, sid, *, legacy):
    folder = store.sample_dir(study_dir, sid)
    request = store.read_request(study_dir, sid) if plan else None
    if plan and store.plan_entry(request) != plan[sid]:
        _different(sid, "request differs from plan")
    if not (folder / store.SAMPLE_FILE).is_file():
        if not plan:
            _different(sid, "missing sample record")
        return aggregate.collect_records(study_dir, [plan[sid]])[0][1], "NOT_RUN", None
    record = store.read_record(study_dir, sid) if plan else wc.read_json(folder / store.SAMPLE_FILE)
    if not isinstance(record, dict) or record.get("sample_id") != sid:
        _different(sid, "missing or invalid sample record")
    if request and (record.get("request_hash") != request["request_hash"]
                    or any(record.get(k) != v for k, v in request["labels"].items())):
        _different(sid, "sample request or labels differ from plan")
    binding = _check_binding(folder, request, record)
    return record, _check_result(folder, record, request), binding


def _nominal_row(study_dir, study, summary, plan, *, legacy):
    """Tolerance tables include a nominal row outside the sampled denominator."""
    nominal = summary["nominal"]
    sid = nominal["sample_id"]
    record, _, _ = _read_record(study_dir, plan, sid, legacy=legacy)
    parameters = study["normalized"]["parameters"]
    zero = {p["name"]: 0.0 for p in parameters}
    row = aggregate.row_from_record(sid, zero, parameters, record, study_dir)
    if (record.get("role") != "nominal" or row["outcome"] != record.get("outcome")
            or any(row[key] != nominal[key] for key in ("status", "outcome", "run_dir"))):
        _different(sid, "nominal record differs from summary")
    selected = summary["selected_targets"]
    keys = ("id", "value", "unit", "status", "assessment", "quantity_state", "power_upper_bound_W")
    targets = [{k: t.get(k) for k in keys} for t in record["targets"] if t["id"] in selected]
    if targets != nominal["targets"]:
        _different(sid, "nominal targets differ from summary")
    if study["normalized"].get("compensation"):
        row["result_stage"] = "nominal"
    return {**row, "role": "nominal"}


def _check_table(study_dir, summary, nominal):
    """Compare CSV cells as written by aggregate.write_table, including row order and missing samples."""
    columns = summary["columns"]
    with (study_dir / "table.csv").open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        if next(reader, None) != columns or "sample_id" not in columns or len(columns) != len(set(columns)):
            raise wc.WorkflowError("STUDY_IDENTITY", "table.csv columns differ from summary")
        if nominal and next(reader, None) != [wc.csv_cell(nominal.get(k)) for k in columns]:
            _different(nominal["sample_id"], "table.csv differs from the nominal record")
        for row in summary["rows"]:
            expected = {**row, "role": "sample"} if nominal else row
            if next(reader, None) != [wc.csv_cell(expected.get(k)) for k in columns]:
                _different(row["sample_id"], "table.csv differs from summary")
        if next(reader, None) is not None:
            raise wc.WorkflowError("STUDY_IDENTITY", "table.csv has extra rows")


def checked_records(study_dir, study, summary):
    """Yield each row, record, verification scope and optional binding. Never follow paths supplied by a row."""
    plan = {}
    rows = [row["sample_id"] for row in summary["rows"]]
    nominal = (summary.get("nominal") or {}).get("sample_id")
    separate = nominal and nominal not in rows
    if study.get("identity") or (study_dir / store.PLAN_FILE).is_file():
        entries = store.read_plan(study_dir)
        if store.plan_hash(entries) != (study.get("identity") or {}).get("plan_hash"):
            raise wc.WorkflowError("STUDY_IDENTITY", "saved plan differs from the study")
        plan = {entry["sample_id"]: entry for entry in entries}
        if ([nominal, *rows] if separate else rows) != list(plan):
            raise wc.WorkflowError("STUDY_IDENTITY", "summary samples differ from plan order")
    columns = set(summary["columns"])
    if any(not columns.issuperset(row) for row in summary["rows"]):
        raise wc.WorkflowError("STUDY_IDENTITY", "table columns omit fields from summary rows")
    legacy = not any(_diagnostic(key) for key in columns)
    if not legacy and not _STATUS_COLUMNS <= columns:
        raise wc.WorkflowError("STUDY_IDENTITY", "incomplete sample diagnostics in table columns")
    nominal_row = _nominal_row(study_dir, study, summary, plan, legacy=legacy) if separate else None
    _check_table(study_dir, summary, nominal_row)
    for row in summary["rows"]:
        record, verification, binding = _read_record(study_dir, plan, row["sample_id"], legacy=legacy)
        _check_row(study_dir, study, row, record, legacy=legacy)
        if binding and any(k in row and row[k] != record.get(k) for k in ("physical_sha256", "standard_sha256", "cohort")):
            _different(row["sample_id"], "grouped sample identifiers differ from the summary")
        yield row, record, verification, binding
