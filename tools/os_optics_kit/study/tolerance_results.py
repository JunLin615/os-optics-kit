"""Read a grouped tolerance study from its saved requests, draws and sample records."""

from __future__ import annotations

from pathlib import Path

from .. import workflow_common as wc
from . import aggregate, compensation, evaluators, progress, requests, store
from .result_binding import verify_record, verify_result_binding


def _require(condition, what):
    if not condition:
        raise wc.WorkflowError("STUDY_INVALID", f"inconsistent saved tolerance results: {what}")


def source_conditions(project):
    """Map source IDs to pose, model, binding and parameter digests at the supplied stage."""
    keys = ("nominal_pose", "source_model", "product", "optical_model_id", "selected_parameters")
    models = {m["model_id"]: m for m in project.get("optical_models") or []}
    sources = {}
    for c in project.get("components") or []:
        if c.get("source_model") is not None or c.get("optical_role") == "source":
            settings = {key: c.get(key) for key in keys}
            settings["model"] = models.get(c.get("optical_model_id"))
            sources[c["instance_id"]] = wc.canonical_digest(wc.canonical_numbers(settings))
    return sources


def _sample_sources(project, record, plan):
    """Compare only realized stages. A refused sample or missing measurement still has an unknown decision."""
    if project is None:
        return {}
    sources = {"as_built": source_conditions(project)}
    if not plan or not plan.get("conditions"):
        return sources
    conditions = {c["name"]: c for c in plan["conditions"]}
    for item in (record.get("compensation") or {}).get("conditions", []):
        name = item["name"]
        station = item.get("sources_sha256")
        optics = item.get("optics")
        measured = (optics or {}).get("sources_sha256")
        if optics and (station is None or measured is None):
            # Older records can prove no change if the only edits explicitly translate non-source IDs.
            selectors = [op.get("selector") or {} for op in plan["compensators"][0]["ops"]]
            if conditions[name]["ops"] or not all(set(s) == {"ids"} and s["ids"]
                                                  and sources["as_built"].keys().isdisjoint(s["ids"]) for s in selectors):
                raise wc.WorkflowError("STUDY_UNVERIFIED",
                                       f"{record['sample_id']}: missing source evidence for condition {name!r}")
            station = measured = sources["as_built"]
        if station is not None:
            sources[f"condition:{name}"] = station
        if measured is not None:
            sources[f"measurement:{name}"] = measured
    return sources


def decision_criteria(project, targets, plan, value_use):
    """Settings defining one decision. Omitted assembly and policy checks remain unrequested."""
    from .. import tolerance_groups

    fields = tolerance_groups.assessment_fields(project)
    decision = "as_built"
    if plan:
        decision = "compensated"
        if plan.get("conditions"):
            decision = "joint" if "assembly" in plan or plan.get("acceptance_enabled") else "optical"
    used = set(targets)
    if plan:
        used.update(t["target"] for t in plan.get("components", plan["objective"]) if "mtf" not in t)
    definitions = {t["target_id"]: t for t in fields["targets"] if t["target_id"] in used}
    _require(definitions.keys() == used, "selected and compensation target definitions")
    # Wavelength, field, source position and spectrum can be implicit in an otherwise identical target.
    return {"targets": definitions, "selected_targets": sorted(targets), "sources_sha256": source_conditions(project),
            # How the offsets are searched is no part of what decides: both line searches solve to the same tolerance.
            "compensation": compensation.plan_identity({k: v for k, v in plan.items() if k != "line_search"}) if plan else None,
            "decision": decision, "value_use": value_use, "compute_budget": fields["compute_budget"]}


def _check_readings(sid, record, project):
    """Confirm exact target decisions against both the stored limits and the request, even after reaggregation."""
    from .. import tolerance_groups

    targets = {t["target_id"]: t for t in tolerance_groups.assessment_fields(project)["targets"]} if project else {}
    seen = set()
    for row in record.get("targets") or []:
        name = row["id"]
        _require(name not in seen and name in targets, f"{sid} duplicate or unknown target {name}")
        seen.add(name)
        _require(all(row.get(k) == targets[name].get(k) for k in ("metric", "observation_id")),
                 f"{sid} {name} metric or observation")
        if row.get("assessment") in ("MET", "UNMET"):
            _require(wc.target_value_use(row)["kind"] != "NO_VALUE", f"{sid} {name} missing reading")
        if row.get("assessment") not in ("MET", "UNMET") or wc.target_value_use(row)["kind"] != "EXACT":
            continue
        target, bounds = targets[name], row.get("bounds") or {}
        low, high, goal = (target.get(k) for k in ("minimum", "maximum", "target_value"))
        tolerance = None if goal is None else max(target.get("tolerance_abs") or 0,
                                                   abs(goal) * (target.get("tolerance_rel") or 0))
        _require(all(bounds.get(k) == target.get(k) for k in ("minimum", "maximum", "target_value"))
                 and bounds.get("tolerance") == tolerance
                 and (target.get("unit") is None or row.get("unit") == target["unit"]), f"{sid} {name} bounds or unit")
        value = row["value"]
        meets = ((low is None or value >= low) and (high is None or value <= high)
                 and (goal is None or abs(value - goal) <= tolerance))
        _require(meets == (row["assessment"] == "MET"), f"{sid} {name} exact value contradicts assessment")


def _check_engine(sid, record, study, *, nested=False):
    """A refused request or an evaluation error can have no Engine result. A completed observation must have one."""
    if record.get("error") and wc.record_outcome(record) == record.get("outcome") == "ERROR":
        return
    expected = study["identity"]
    if not nested:
        names = evaluators.COMPENSATED_EVALUATORS if study["normalized"].get("compensation") else evaluators.EVALUATORS
        _require(record.get("state") == "COMPLETED" and record.get("evaluator") == names[store.identity_evaluator(expected)],
                 f"{sid} evaluator differs from the planned built-in evaluator")
    if record.get("outcome") in ("PASS", "FAIL"):
        _require((record.get("execution") or {}).get("outcome"), f"{sid} missing execution outcome")
    actual = record.get("identity") or {}
    _require(actual.get("engine_version") == expected["engine"]["version"]
             and actual.get("engine_build_id") == expected["engine"]["build_id"]
             and actual.get("catalog_version") in (None, expected["catalog"]["version"])
             and all(isinstance(actual.get(k), str) and actual[k] for k in
                     ("engine_version", "engine_build_id", "project_hash", "input_hash", "result_hash")),
             f"{sid} missing or inconsistent Engine result identity")
    if not nested and sid == "s0000":
        _require(actual["project_hash"] == study["base_project"]["project_hash"]
                 and actual["input_hash"] == study["base_project"]["engine_input_hash"], "nominal Engine identity")


def _checked_record(path, entry, study):
    targets = study["normalized"]["targets"]
    sid = entry["sample_id"]
    request = store.read_request(path, sid)
    record = store.read_record(path, sid)
    _require(store.plan_entry(request) == entry and request["selected_targets"] == targets,
             f"{sid} request differs from plan or selected targets")
    _require(record and record.get("sample_id") == sid and record.get("request_hash") == entry["request_hash"]
             and all(record.get(key) == value for key, value in request["labels"].items()),
             f"{sid} sample missing or inconsistent with request")
    _require(record.get("error") or record.get("selected_targets") == targets, f"{sid} selected targets")
    _check_engine(sid, record, study)
    _check_readings(sid, record, request["project"])
    return request, record


def _check_classic(sid, record, plan):
    """An unsolved sample has no final decision. A solved sample must retain every actual control command."""
    block = record.get("compensation") or {}
    final = block.get("compensated")
    commands = block.get("compensators") or {}
    if not plan or block.get("state") != compensation.SOLVED:
        _require(final is None and all(c.get("offset") is None and c.get("value") is None for c in commands.values()),
                 f"{sid} stale compensation result")
        return
    _require(isinstance(final, dict) and final.get("sample_id", sid) == sid
             and final.get("result_stage") == "compensated"
             and final.get("project_file") == f"{store.SAMPLES_DIR}/{sid}/compensated/project.json",
             f"{sid} compensated record identity")
    _require(commands.keys() == {c["name"] for c in plan["compensators"]}, f"{sid} missing compensator command")
    best = block["best_trial"]["offsets"]
    for c in plan["compensators"]:
        command = commands[c["name"]]
        offset = command.get("offset")
        _require(type(offset) in (int, float) and c["bounds"][0] <= offset <= c["bounds"][1]
                 and offset == best[c["name"]] and command.get("unit") == c["unit"]
                 and command.get("bounds") == c["bounds"] and type(command.get("value")) in (int, float)
                 and command["value"] == c["nominal"] + offset, f"{sid} invalid {c['name']} command")
    for stage, source in (("as_built", record), ("compensated", final)):
        cost, values = compensation.objective_value(source, plan["objective"])
        _require(block["objective"][stage] == {"cost": cost, "values": values}, f"{sid} {stage} objective")


def _piece(path, entry, draw, row, study, base, index, keep_details):
    from .. import tolerance_groups

    normalized = study["normalized"]
    sid = entry["sample_id"]
    parameters = normalized["parameters"]
    plan = normalized.get("compensation")
    request, record = _checked_record(path, entry, study)
    tolerance_groups.check_assessment(base, request["project"], sid)
    expected = {p["name"]: {"offset": draw["offsets"][p["name"]], "unit": p["unit"],
                             "value": p["nominal"] + draw["offsets"][p["name"]]} for p in parameters}
    _require(entry["role"] == "sample" and record["parameters"] == expected
             and record.get("cohort") == normalized["cohort"]
             and all(record.get(k) == draw[k] for k in ("physical_sha256", "standard_sha256")),
             f"{sid} physical sample")
    plan_hash = compensation.plan_identity(plan) if plan else None
    _require(record.get(compensation.PLAN_LABEL) == plan and record.get(requests.EVALUATION_LABEL) == plan_hash,
             f"{sid} compensation plan")
    replay = aggregate.row_from_record(sid, draw["offsets"], parameters, record, path)
    replay.update({k: record[k] for k in ("physical_sha256", "standard_sha256", "cohort")})
    replay.update({f"param:{name}:value": item["value"] for name, item in expected.items()})
    if plan:
        replay.update(compensation.row_fields(record, plan))
    if not plan or not plan.get("conditions"):
        _check_classic(sid, record, plan)
    final = (record.get("compensation") or {}).get("compensated")
    if final:
        _check_engine(sid, final, study, nested=True)
        _check_readings(sid, final, request["project"])
        _require(final.get("selected_targets") == normalized["targets"]
                 and wc.record_outcome(final) == final.get("outcome"), f"{sid} compensated decision")
    # File locations and run duration are not observations.
    for key, value in replay.items():
        if key not in ("seconds", "run_dir", "compensated:run_dir"):
            _require(key in row and row[key] == value, f"{sid} summary column {key}")
    _require(replay["outcome"] == record["outcome"], f"{sid} as-built decision")
    verify_result_binding(request, record, store.sample_dir(path, sid))
    identity = {"sample_id": sid, "index_0": index, "index_1": index + 1,
                "physical_sha256": draw["physical_sha256"], "request_hash": request["request_hash"],
                "record_sha256": wc.canonical_digest(record)}
    decisions = {"as_built": replay["outcome"], "compensated": replay.get("compensated:outcome"),
                 "joint": replay.get("joint:outcome"),
                 **{key: replay.get(f"joint:{key}") for key in ("optical", "mechanical", "policy")}}
    piece = {"identity": identity, "decisions": decisions,
             "sources": _sample_sources(request["project"], record, plan)}
    if keep_details:
        conditions = aggregate.joint_acceptance(record, plan)["conditions"] if plan and plan.get("conditions") else []
        piece.update(conditions=conditions, record=record, project=request["project"], draw=draw)
    return piece, replay


def _check_totals(study, summary, rows, nominal_row):
    normalized = study["normalized"]
    counts = aggregate.counts(rows)
    _require(all(summary["counts"][k] == counts[k] for k in ("requested", "by_outcome", "by_execution")) and
             all(summary["counts"][label][k] == counts[label][k] for label in
                 ("pass_fraction", "pass_fraction_among_evaluable") for k in ("numerator", "denominator", "value")),
             "as-built counts")
    plan = normalized.get("compensation")
    saved = summary.get("compensation")
    rebuilt = None
    if plan:
        # The suggested recovery command can refer to the original location of a copied study.
        command = ((saved or {}).get("not_evaluated") or {}).get("next")
        rebuilt = compensation.summarize(rows, plan, normalized["targets"], study["analysis"]["target_units"],
                                         nominal_row, next_command=command)
    _require(wc.canonical_json(saved) == wc.canonical_json(rebuilt), "compensation summary differs from the samples")


def check_grouped_summary(study, summary):
    """Check internal consistency for ordinary reports. Only read_results verifies the underlying evidence."""
    normalized = study.get("normalized")
    if not isinstance(normalized, dict) or not normalized.get("physical_groups"):
        return  # older independent summaries can lack per-sample decisions
    try:
        by_id = {row["sample_id"]: row for row in summary["rows"]}
        _require(len(by_id) == len(summary["rows"]) == normalized["samples"], "summary sample IDs")
        rows = [by_id[f"s{i:04d}"] for i in range(1, len(by_id) + 1)]
        plan = normalized.get("compensation")
        if plan and not plan.get("conditions"):
            for row in rows:
                state, outcome = row["compensation:state"], row.get("compensated:outcome")
                _require((state == compensation.SOLVED and outcome in wc.OUTCOMES) or
                         (state in (compensation.FAILED, compensation.NOT_EVALUATED) and outcome is None),
                         f"{row['sample_id']} compensation state or decision")
        nominal = summary["nominal"]
        nominal_row = {"outcome": nominal["outcome"],
                       **{f"target:{t['id']}": t.get("value") for t in nominal["targets"]}}
        _check_totals(study, summary, rows, nominal_row)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise wc.WorkflowError("STUDY_INVALID", f"invalid grouped tolerance summary: {exc}") from exc


def read_results(path, *, summary=None, keep_details=False):
    """Validate the full ID set and replay saved decisions. No redraw, project edit or Engine call."""
    try:
        return _read_results(Path(path), summary, keep_details)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, compensation.SolveFailure) as exc:
        raise wc.WorkflowError("STUDY_INVALID", f"invalid saved tolerance study at {path}: {exc}") from exc


def _read_results(path, summary, keep_details):
    from . import tolerance_inputs as tolerance

    store.require_not_running(path)
    progress.require_results(path)
    study = store.read_study(path)
    normalized = study.get("normalized") or {}
    if summary is None:
        summary = wc.read_json(path / "summary.json")
    _require(study["kind"] == tolerance.KIND and summary["kind"] == f"{tolerance.KIND}-summary", "study kind")
    _require(normalized.get("physical_groups") and not normalized.get("zero_tolerance"),
             "a nonzero study with physical_groups is required")
    # A Python build(values) replaces every parameter op. Its labels identify the draw, not how it was applied.
    if study["base_project"].get("source") == "build_function" or study["options"].get("build_function") is not None:
        raise wc.WorkflowError("STUDY_UNVERIFIED", "a custom build function cannot verify the declared perturbations. "
                               "Use a base Project and parameter ops for paired comparison and per-piece export")
    physical = tolerance.read_physical_samples(path)
    sampling = summary["sampling"]
    _require(sampling["seed"] == physical["seed"] == normalized["seed"]
             and sampling["samples"] == normalized["samples"] == len(physical["samples"])
             and all(sampling.get(key) == physical[key] for key in
                     ("input_sha256", "basis_sha256", "samples_csv_sha256", "cohort", "version", "numpy_version"))
             and sampling.get("physical_groups") == physical["groups"]
             and sampling.get("zero_tolerance") is False and summary["selected_targets"] == normalized["targets"]
             and physical["cohort"] == study["spec"].get("cohort", "development"), "sampling or target selection")
    entries = store.read_plan(path)
    mode = store.identity_evaluator(study["identity"])
    expected = store.study_identity(entries, study["engine"], study["installed_catalog"], evaluator=mode)
    _require(all(expected[k] == study["identity"][k] for k in ("engine", "catalog", "plan_hash")),
             "plan hash, Engine or catalog")
    nominal, *samples = entries
    base, record = _checked_record(path, nominal, study)
    verify_record(base, record, store.sample_dir(path, nominal["sample_id"]))
    digest = study["base_project"]["document_sha256"]
    _require(nominal["sample_id"] == "s0000" and nominal["role"] == "nominal"
             and wc.canonical_digest(base["project"]) == digest, "base project")
    draws = {draw["sample_id"]: draw for draw in physical["samples"]}
    rows = {row["sample_id"]: row for row in summary["rows"]}
    _require(len(draws) == len(samples) == len(physical["samples"]) == len(summary["rows"])
             and rows.keys() == draws.keys() == {entry["sample_id"] for entry in samples}, "sample IDs")
    pieces = {}
    planned = {entry["sample_id"]: entry for entry in samples}
    for index, (sid, draw) in enumerate(draws.items()):
        pieces[sid], rows[sid] = _piece(path, planned[sid], draw, rows[sid], study, base["project"], index, keep_details)
    # Reduce only fields reconstructed from bound records, in draw order even if summary rows were reordered.
    verified = [rows[sid] for sid in draws]
    _check_totals(study, summary, verified, aggregate.row_from_record("s0000", {}, (), record, path))
    plan = normalized.get("compensation")
    criteria = decision_criteria(base["project"], normalized["targets"], plan, normalized.get("value_use", "exact"))
    return {"physical": physical, "project_sha256": digest, "spec": study["spec"], "criteria": criteria,
            "started": study["started"], "evaluator": mode, "engine": study["identity"]["engine"], "catalog": study["identity"]["catalog"],
            "pieces": pieces, "decision": criteria["decision"], "summary_sha256": wc.sha256_file(path / "summary.json")}
