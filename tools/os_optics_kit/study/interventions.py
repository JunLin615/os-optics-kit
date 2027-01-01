"""Diagnose joint failures by resetting complete error groups in saved development draws.

Each intervention is one normal study request per original draw. It owns the as-built retrace
and (where declared) the held, adjusted and independently re-solved commands. Aggregation
never executes the model, draws samples or needs the original study.
"""

from __future__ import annotations

import csv
from decimal import Decimal, ROUND_HALF_EVEN
import math
from pathlib import Path

from .. import sensitivity_analysis as sa
from .. import tolerance_study as ts
from .. import workflow_common as wc
from . import aggregate as agg, compensation as cm, evaluators, execute as ex, options as opts, requests as rq, store
from .pairing import paired_counts, transition
from .result_binding import verify_record

KIND = sa.INTERVENTION_KIND
EVALUATOR = "os_optics_kit.study.interventions:evaluate"


def _require(condition, message, code="SPEC_INVALID"):
    if not condition:
        raise wc.WorkflowError(code, message)


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _groups(spec, normalized):
    _require(isinstance(spec, dict) and not set(spec) - {
        "groups", "command_steps", "command_bias", "local_sensitivity", "max_evaluations", "description"},
        "give groups, optional command_steps, command_bias, local_sensitivity and max_evaluations")
    groups = spec.get("groups")
    _require(isinstance(groups, dict) and groups, "groups must map intervention names to lists of error groups")
    physical = normalized.get("physical_groups")
    members = ({g["id"]: [p for channel in g["channels"].values() for p in channel] for g in physical}
               if physical else {p["name"]: [p["name"]] for p in normalized["parameters"]})
    expanded = {}
    for name, keys in groups.items():
        _require(isinstance(name, str) and name.strip() and isinstance(keys, list)
                 and all(isinstance(k, str) and k in members for k in keys) and len(set(keys)) == len(keys),
                 f"groups.{name}: give distinct names from {list(members)} or [] for an unchanged control")
        expanded[name] = [p for key in keys for p in members[key]]
    return expanded


def _units(plan):
    return ({c["name"]: "mm" for c in plan["conditions"]} if plan and plan.get("conditions")
             else {c["name"]: c["unit"] for c in (plan or {}).get("compensators", [])})


def _adjustments(spec, plan):
    units = _units(plan)
    changes: dict[str, dict] = {}
    for field in ("command_steps", "command_bias"):
        raw = spec.get(field, {})
        _require(isinstance(raw, dict) and raw.keys() <= units.keys(),
                 f"{field} must map compensator or focus condition names from {list(units)} to quantities")
        for name, value in raw.items():
            number = sa.quantity(value, units[name], f"{field}.{name}")
            _require(field != "command_steps" or number > 0, f"{field}.{name} must be positive")
            changes.setdefault(name, {"unit": units[name]})[field] = number
    return changes


def _adjust(commands, changes):
    result = dict(commands)
    for name, change in changes.items():
        if name in commands:
            value = Decimal(str(commands[name]))
            if "command_steps" in change:
                step = Decimal(str(change["command_steps"]))
                value = (value / step).to_integral_value(rounding=ROUND_HALF_EVEN) * step
            result[name] = float(value + Decimal(str(change.get("command_bias", 0))))
    return result


def _draws(folder, study):
    """Read the saved offsets. No new random numbers, even for a legacy independent study."""
    normalized = study["normalized"]
    if normalized.get("physical_groups"):
        saved = ts.read_physical_samples(folder)
        _require(saved["cohort"] == "development", "physical samples must be from a development cohort")
        return saved["samples"], saved["samples_csv_sha256"], saved
    path = folder / "samples.csv"
    digest = wc.sha256_file(path)
    sampling = wc.read_json(folder / "sampling.json")
    _require(digest == sampling.get("samples_csv_sha256")
             and all(sampling.get(k) == normalized[k] for k in ("seed", "zero_tolerance", "samples")),
             "samples.csv or sampling metadata differs from the planned study", "SAMPLE_MISMATCH")
    parameters = normalized["parameters"]
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        _require(reader.fieldnames == ts.samples_columns(parameters), "invalid samples.csv header", "SAMPLE_MISMATCH")
        draws = []
        for row in reader:
            sid = row["sample_id"]
            try:
                offsets = {p["name"]: float(row[f"offset:{p['name']}"]) for p in parameters}
            except (TypeError, ValueError):
                raise wc.WorkflowError("SAMPLE_MISMATCH", f"{sid}: invalid saved offset") from None
            expected = ts.samples_rows(parameters, [(sid, offsets)])[0]
            _require(all(_finite(v) for v in offsets.values())
                     and {key: wc.csv_cell(v) for key, v in expected.items()} == row,
                     f"{sid}: invalid value, unit or offset", "SAMPLE_MISMATCH")
            draws.append({"sample_id": sid, "offsets": offsets})
    return draws, digest, None


def _saved_sample(folder, entry, targets):
    """Validate the planned request and its original evidence before reading either side of a pair."""
    sid = entry["sample_id"]
    request = store.read_planned_request(folder, entry)
    _require(store.plan_entry(request) == entry and request["selected_targets"] == targets,
             f"{sid}: request differs from plan or selected targets", "STUDY_UNVERIFIED")
    record = store.read_record(folder, sid)
    if record is None:
        _require(not store.sample_path(folder, sid).is_file(), f"{sid}: unreadable sample", "STUDY_UNVERIFIED")
    else:
        compared = ("role", "parameters", "physical_sha256", "standard_sha256", "cohort", rq.EVALUATION_LABEL)
        _require(record.get("sample_id") == sid and record.get("request_hash") == entry["request_hash"]
                 and all(record.get(k) == request["labels"].get(k) for k in compared),
                 f"{sid}: sample or labels differ from the planned request", "SAMPLE_MISMATCH")
        verify_record(request, record, store.sample_dir(folder, sid))
    return request, record


def _inputs(folder, study, mode):
    """Join by id and check every request against the saved nominal, plan and physical offsets."""
    normalized = study["normalized"]
    parameters, targets, plan = normalized["parameters"], normalized["targets"], normalized.get("compensation")
    entries = store.read_plan(folder)
    store.require_same_identity(study["identity"], ex.current_identity(entries, evaluator=mode), study_dir=folder)
    draws, digest, physical = _draws(folder, study)
    ids = [s["sample_id"] for s in draws]
    _require(len(draws) == normalized["samples"] and [sa.NOMINAL_ID, *ids] == [e["sample_id"] for e in entries],
             "draw ids differ from the planned study", "SAMPLE_MISMATCH")
    nominal, _ = _saved_sample(folder, entries[0], targets)
    base = nominal["project"]
    _require(entries[0]["role"] == "nominal"
             and wc.canonical_digest(base) == study["base_project"]["document_sha256"],
             "nominal Project differs from the planned study", "SAMPLE_MISMATCH")
    expected_evaluator = (evaluators.COMPENSATED_EVALUATORS if plan else evaluators.EVALUATORS)[mode]
    metrics = {t["target_id"]: t["metric"] for t in base.get("targets") or []}
    baseline = {}
    for draw, entry in zip(draws, entries[1:], strict=True):
        sid = draw["sample_id"]
        request, record = _saved_sample(folder, entry, targets)
        rebuilt = sa.offset_request(sid, base, parameters, draw["offsets"], build=None, targets=targets,
                                    labels={}, outputs=request["outputs"])
        labels = request["labels"]
        _require(entry["role"] == "sample" and labels.get(cm.PLAN_LABEL) == plan
                 and (plan is None or labels.get(rq.EVALUATION_LABEL) == cm.plan_identity(plan))
                 and labels.get("physical_sha256") == draw.get("physical_sha256")
                 and labels.get("standard_sha256") == draw.get("standard_sha256")
                 and labels.get("cohort", "development") == "development"
                 and labels.get("parameters") == rebuilt["labels"]["parameters"]
                 and all(request[k] == rebuilt[k] for k in ("project", "refusal"))
                 and (record is None or record.get("state") != "COMPLETED"
                      or record.get("evaluator") == expected_evaluator),
                 f"{sid}: mismatched saved request, settings, sample or evaluator", "SAMPLE_MISMATCH")
        view = _view(record, plan, targets, metrics) if record else _missing("NOT_RUN")
        baseline[sid] = {**view, "offsets": draw["offsets"],
                         "request_hash": entry["request_hash"], "record_sha256": wc.canonical_digest(record),
                         "physical_sha256": draw.get("physical_sha256"), "standard_sha256": draw.get("standard_sha256"),
                         "as_built": _values(record or {}, targets)}
    _require(any(v["reason"] != "NOT_RUN" for v in baseline.values()), "run the source tolerance study first",
             "STUDY_NOT_RUN")
    return base, baseline, digest, physical, metrics


def _gradient(folder, study, groups):
    """Use a local derivative only for an identical Project, edit, unit and evaluator."""
    store.require_not_running(folder)
    local = store.read_study(folder)
    summary = wc.read_json(folder / "summary.json")
    _require(local["kind"] == sa.KIND and summary.get("kind") == f"{sa.KIND}-summary",
             "local_sensitivity must be a finite-difference study", "SENSITIVITY_MISMATCH")
    parameters = {p["name"]: p for p in local["normalized"]["parameters"]}
    required = {p for names in groups.values() for p in names}
    _require(summary.get("value_use", "exact") == "exact" and summary["identity"]["engine"] == local["engine"]
             and local["base_project"]["document_sha256"] == study["base_project"]["document_sha256"]
             and summary["identity"]["base_project_hash"] == study["base_project"]["project_hash"]
             and not store.identity_differences(local["identity"], study["identity"], plan=False,
                                                evaluator=store.identity_evaluator(study["identity"]))
             and all(p["name"] in parameters and all(p.get(k) == parameters[p["name"]].get(k)
                     for k in ("ops", "unit", "nominal")) for p in study["normalized"]["parameters"]
                     if p["name"] in required),
             "local_sensitivity needs matching exact finite differences, Project, parameters and evaluator",
             "SENSITIVITY_MISMATCH")
    terms = {}
    for pair in summary["sensitivities"]:
        if pair["parameter"] in required and pair["target"] in study["normalized"]["targets"]:
            parameter = parameters[pair["parameter"]]
            _require(pair["target_unit"] == study["analysis"]["target_units"].get(pair["target"])
                     and pair["parameter_unit"] == parameter["unit"] and pair["nominal"] == parameter["nominal"],
                     "sensitivity units or nominal differ from the source", "SENSITIVITY_MISMATCH")
            terms.setdefault(pair["target"], {})[pair["parameter"]] = {
                k: pair[k] for k in ("derivative", "derivative_unit", "target_unit", "method", "flags")}
    _require(terms, "local_sensitivity has no shared targets and parameters", "SENSITIVITY_MISMATCH")
    return {"summary_sha256": wc.sha256_file(folder / "summary.json"), "terms": terms}


def _values(record, targets):
    return {t["id"]: t["value"] for t in record.get("targets") or []
            if t["id"] in targets and wc.target_value_is_exact(t) and not record.get("error")}


def _components(record, targets):
    rows = {t["id"]: t for t in record.get("targets") or []}
    for name in targets:
        row = rows.get(name) or {}
        margins = []
        if row and wc.target_value_is_exact(row):
            bounds = wc.target_bounds(row)
            if bounds["minimum"] is not None:
                margins.append(row["value"] - bounds["minimum"])
            if bounds["maximum"] is not None:
                margins.append(bounds["maximum"] - row["value"])
        yield {"target": name, "unit": row.get("unit"), "metric": row.get("metric"),
               "value": row.get("value"), "margin": min(margins, default=None),
               "outcome": wc.classify(record.get("status"), [], [row], [name]) if row else "UNKNOWN"}


def _view(record, plan, targets, metrics=None, *, adjusted=False):
    """Diagnose only the stage requested. A failed solve never falls back to an as-built pass."""
    commands, reason = {}, (record.get("error") or {}).get("code")
    block = record.get("compensation") or {}
    off_grid = []
    if plan and plan.get("conditions") and block:
        reason = reason or (block.get("reason") or {}).get("code")
        joined = agg.joint_acceptance(record, plan, allow_off_grid=adjusted)
        outcome = joined["joint"] or joined["optical"]
        components = []
        for condition in joined["conditions"]:
            name = condition["name"]
            if _finite(condition.get("focus_mm")):
                commands[name] = condition["focus_mm"]
                if condition.get("off_grid"):
                    off_grid.append(name)
            for item in condition["components"]:
                if item["use"] != "diagnostic":
                    metric = "mtf" if "mtf" in item else (metrics or {}).get(item["target"])
                    components.append({**item, "metric": metric, "condition": name,
                                       "distance_mm": condition["distance_mm"]})
            for check in ("mechanical", "policy"):
                if condition.get(check) is not None:
                    components.append({"condition": name, "target": None, "check": check,
                                       "outcome": condition[check]})
    else:
        if plan:
            if block.get("state") == cm.SOLVED:
                offsets = block.get("compensators") or {}
                for comp in plan["compensators"]:
                    value = (offsets.get(comp["name"]) or {}).get("offset")
                    if not _finite(value):
                        return _missing("MISSING_COMMAND")
                    if not comp["bounds"][0] <= value <= comp["bounds"][1]:
                        return _missing("COMMAND_OUT_OF_BOUNDS")
                    commands[comp["name"]] = value
            reason = reason or (block.get("reason") or {}).get("code")
            if not commands:
                return _missing(reason or "MISSING_COMMAND")
            record = block.get("compensated") or {}
        outcome = wc.record_outcome(record)
        components = list(_components(record, targets))
    failed, unknown, worst = [], [], {}
    for item in components:
        ref = {"condition": item.get("condition"), "target": item["target"], "check": item.get("check", "optical")}
        if item["outcome"] == "FAIL":
            failed.append(ref)
        elif item["outcome"] != "PASS":
            unknown.append(ref)
        key = (item.get("metric"), item.get("unit"))
        if (_finite(item.get("margin")) and item["outcome"] in ("PASS", "FAIL")
                and (key not in worst or item["margin"] < worst[key]["margin"])):
            worst[key] = item
    if failed and outcome != "ERROR":
        outcome = "FAIL"
    elif unknown and outcome == "PASS":
        outcome = "UNKNOWN"
    return {"outcome": outcome if outcome in ("PASS", "FAIL") else "UNKNOWN", "commands": commands,
            "reason": reason or (outcome if outcome not in ("PASS", "FAIL") else None),
            "failed": failed, "unresolved": unknown, "worst": list(worst.values()), "off_grid": off_grid}


def _missing(reason):
    return {"outcome": "UNKNOWN", "reason": reason, "commands": {}, "failed": [], "unresolved": [],
            "worst": [], "off_grid": []}


def _held(request, folder, plan, commands, run, limits):
    """Re-evaluate exactly the original commands, or an explicitly adjusted copy of them."""
    if plan.get("conditions"):
        from . import locked_focus

        nominal = store.read_request(folder.parents[2], sa.NOMINAL_ID)["project"]
        block = locked_focus.evaluate(request, folder, plan, run=run, limits=limits, fixed_focus_mm=commands,
                                      nominal_project=nominal, allow_off_grid=folder.name == "adjusted")
        return {"compensation": block}
    for comp in plan["compensators"]:
        offset = commands.get(comp["name"])
        if not _finite(offset) or not comp["bounds"][0] <= offset <= comp["bounds"][1]:
            return wc.error_record("held", "MISSING_COMMAND" if offset is None else "COMMAND_OUT_OF_BOUNDS", [])
    project = cm.compensated_document(request["project"], plan["compensators"], commands)
    record = run({**request, "project": project}, folder, limits)
    return cm._stage_record(record, folder.name, request["sample_id"], folder.name)


def _verify_labels(labels):
    settings = {k: v for k, v in labels.items() if k not in ("parameters", rq.EVALUATION_LABEL)}
    _require(labels.get(rq.EVALUATION_LABEL) == wc.canonical_digest(settings),
             "intervention settings differ from their planned digest", "SAMPLE_MISMATCH")


def evaluate(request, sample_dir, limits=None, *, run=evaluators.run_project):
    """Study evaluator. Keep each held retrace beside the independently compensated run."""
    labels = request["labels"]
    if labels.get("role") != "nominal":
        _verify_labels(labels)
    plan = labels.get(cm.PLAN_LABEL)
    if not plan:
        return run(request, sample_dir, limits)
    record = cm.run_compensated(request, sample_dir, limits, run=run)
    fixed = labels["fixed_commands"]
    stages = {"held": fixed}
    if labels["adjustments"]:
        stages["adjusted"] = _adjust(fixed, labels["adjustments"])
    record["fixed_stages"] = {}
    for name, commands in stages.items():
        if evaluators.cancel_requested():
            record["state"] = "CANCELLED"
            break
        try:
            held = _held(request, Path(sample_dir) / name, plan, commands, run, limits)
        except wc.WorkflowError as exc:
            held = wc.error_record(name, exc.code, [exc.as_dict()])
        held.update(sample_id=request["sample_id"], request_hash=request["request_hash"],
                    physical_sha256=labels.get("physical_sha256"))
        record["fixed_stages"][name] = {"commands": commands, "record": held}
        if evaluators.cancel_requested():
            record["state"] = "CANCELLED"
            break
    return record


def evaluate_session(request, sample_dir, limits=None):
    return evaluate(request, sample_dir, limits, run=evaluators.run_session)


def _run_bound(labels):
    plan = labels.get(cm.PLAN_LABEL)
    extra = (1 + bool(labels.get("adjustments"))) * len(plan.get("conditions") or [None]) if plan else 0
    return cm.engine_runs(labels) + extra


evaluate.engine_runs = _run_bound  # type: ignore[attr-defined]
evaluate_session.engine_runs = _run_bound  # type: ignore[attr-defined]


def _physical_labels(physical, saved, keys, offsets):
    from .. import tolerance_groups

    standard = {key: dict.fromkeys(channels, 0.0) if key in keys else channels
                for key, channels in saved["standard"].items()}
    sample = tolerance_groups.sample_record(physical["groups"], physical["basis_sha256"], saved["sample_id"], standard)
    _require(sample["offsets"] == offsets, "group reset does not reproduce physical offsets", "SAMPLE_MISMATCH")
    return {"physical_sha256": sample["physical_sha256"], "standard_sha256": sample["standard_sha256"],
            "cohort": physical["cohort"]}


def run_interventions(spec, source, study_dir, *, spec_dir=None, overwrite=False, resume=False, plan_only=False,
                      workers=1, scheduler=None, limits=None, outputs=None, evaluator=None, keep_runs=None):
    """Replay a saved tolerance development cohort under one or more group interventions."""
    source, study_dir = Path(source), Path(study_dir)
    store.require_not_running(source)
    study = store.read_study(source)
    _require(study.get("kind") == ts.KIND and study["spec"].get("cohort", "development") == "development"
             and study["normalized"].get("cohort", "development") == "development"
             and not study["options"].get("build_function"),
             "interventions require a development tolerance study with replayable edit operations")
    mode = store.identity_evaluator(study["identity"])
    _require(evaluator in (None, mode), "use the source study's evaluator", "EVALUATOR_MISMATCH")
    outputs = opts.session_outputs(outputs, mode, study_dir, resume and not overwrite,
                                   default=study.get("session_scope"))
    keep_rule = opts.keep_rule(keep_runs, mode, study_dir, resume, best=False)
    normalized = study["normalized"]
    plan = normalized.get("compensation")
    groups = _groups(spec, normalized)
    changes = _adjustments(spec, plan)
    local = spec.get("local_sensitivity")
    _require(local is None or (isinstance(local, str) and local), "local_sensitivity must name a study directory")
    local_dir = Path(spec_dir or ".") / local if local else None
    for folder in (source, local_dir):
        if folder is not None:
            _require(not study_dir.resolve().is_relative_to(folder.resolve())
                     and not folder.resolve().is_relative_to(study_dir.resolve()),
                     "output and source studies must have separate directories", "BAD_ARGUMENT")
    gradient = _gradient(local_dir, study, groups) if local_dir else None
    count = 1 + len(groups) * normalized["samples"]
    cap = wc.evaluation_cap(spec, count, f"the intervention study needs {count} requests including nominal")
    base, baseline, digest, physical, metrics = _inputs(source, study, mode)
    parameters, targets = normalized["parameters"], normalized["targets"]
    requests = [sa.offset_request(sa.NOMINAL_ID, base, parameters, {}, build=None, targets=targets,
                                  labels={"role": "nominal"}, outputs=outputs)]
    ids = iter(rq.sample_ids(count - 1, prefix="i"))
    for name, names in groups.items():
        for idx, (sid, saved) in enumerate(baseline.items()):
            offsets = {**saved["offsets"], **dict.fromkeys(names, 0.0)}
            labels = {"role": "sample", "source_id": sid, "group": name, "fixed_commands": saved["commands"],
                      "adjustments": changes, "baseline_sha256": wc.canonical_digest(saved)}
            if physical:
                labels.update(_physical_labels(physical, physical["samples"][idx], spec["groups"][name], offsets))
            if plan:
                labels[cm.PLAN_LABEL] = plan
            labels[rq.EVALUATION_LABEL] = wc.canonical_digest(labels)
            request = sa.offset_request(next(ids), base, parameters, offsets, build=None, targets=targets,
                                        labels=labels, outputs=outputs)
            requests.append(request)
    pattern_dir = store.sample_dir(source, sa.NOMINAL_ID)  # the source's nominal holds the pattern files it ran with
    if plan:
        cm.check_documents(plan, base, [(r["sample_id"], r["project"]) for r in requests[1:] if not r["refusal"]],
                           parameters, pattern_dir)
    header = store.study_header(
        KIND, spec=spec, normalized={"groups": groups, "targets": targets, "compensation": plan,
                                     "adjustments": changes, "local_sensitivity": gradient},
        baseline=baseline, base_project=study["base_project"], metrics=metrics,
        source={"identity": study["identity"], "seed": study["seed"], "samples_csv_sha256": digest,
                **({k: physical[k] for k in ("input_sha256", "basis_sha256", "version")} if physical else {}),
                "cohort": "development", "stage": "compensated" if plan else "as_built"},
        budget={"max_evaluations": cap, "samples": count, "runs_max": sum(_run_bound(r["labels"]) for r in requests)},
        evaluator=EVALUATOR + ("_session" if mode == "session" else ""), keep_runs=keep_rule, stop_on=[])
    folder, resuming = store.prepare_study_dir(study_dir, overwrite=overwrite, resume=resume,
                                               files=("summary.json", "table.csv"))
    store.plan_study(folder, header, requests, resume=resuming, evaluator=mode, pattern_dir=pattern_dir)
    if plan_only:
        return opts.planned_summary(folder, KIND, {"runs_max": header["budget"]["runs_max"]})
    return sa.execute(folder, KIND, aggregate=aggregate, workers=workers, scheduler=scheduler, limits=limits,
                      resume=resume, keep_runs=keep_rule)


def _model_check(gradient, names, saved, retraced):
    """Compare like stages. A nominal derivative predicts the change in the *as-built* target only."""
    checks = {}
    for target, terms in (gradient or {}).get("terms", {}).items():
        derivatives = {p: terms.get(p, {}).get("derivative") for p in names}
        valid = all(_finite(d) for d in derivatives.values())
        predicted = -math.fsum(d * saved["offsets"][p] for p, d in derivatives.items()) if valid else None
        actual = (retraced[target] - saved["as_built"][target]
                  if target in retraced and target in saved["as_built"] else None)
        compared = predicted is not None and actual is not None
        checks[target] = {"unit": next(iter(terms.values()))["target_unit"], "predicted_delta": predicted,
                          "retraced_delta": actual, "residual": actual - predicted if compared else None,
                          "opposite_sign": predicted * actual < 0 if compared else None}
    return checks


def _overlap(views):
    """Count known co-failures. Do not call a failure exclusive if another component was unresolved."""
    counts = {}
    multiple = []
    for sid, view in views.items():
        failures = view["failed"]
        if len(failures) > 1:
            multiple.append(sid)
        for ref in failures:
            key = (ref["condition"], ref["target"], ref["check"])
            entry = counts.setdefault(key, {**ref, "failed": 0, "exclusive": 0, "overlap": 0})
            entry["failed"] += 1
            entry["exclusive"] += int(len(failures) == 1 and not view["unresolved"])
            entry["overlap"] += int(len(failures) > 1)
    return {"multiple_failure_ids": multiple, "components": list(counts.values())}


def _worst_changes(before, after):
    """Match only like margins. Retain the original field even if the worst target moved."""
    old = {(c.get("metric"), c.get("unit")): c for c in before["worst"]}
    changes = []
    for item in after["worst"]:
        prior = old.get((item.get("metric"), item.get("unit")))
        if prior:
            a = [prior.get("condition"), prior["target"]]
            b = [item.get("condition"), item["target"]]
            changes.append({"metric": item.get("metric"), "unit": item.get("unit"), "before": a, "after": b,
                            "changed": a != b, "margin_delta": item["margin"] - prior["margin"]})
    return changes


def _comparison(left, right):
    before = {sid: view["outcome"] for sid, view in left.items()}
    after = {sid: view["outcome"] for sid, view in right.items()}
    counts = paired_counts(before, after)
    counts["net_gain"] = counts["gain"] - counts["loss"]
    counts["unknown_ids"] = [sid for sid in before if transition(before[sid], after[sid]) == "unknown"]
    return counts


def _fixed_view(entry, expected, record, plan, targets, metrics, adjusted):
    """Verify the saved command and draw lock against the planned stage before comparing any results."""
    held = entry.get("record") or {}
    if (entry.get("commands") != expected
            or any(held.get(k) != record.get(k) for k in ("sample_id", "request_hash", "physical_sha256"))):
        return _missing("COMMAND_IDENTITY_MISMATCH")
    if not plan.get("conditions"):
        return {**_view(held, None, targets), "commands": expected}
    # Keep the unaffected conditions when a focus lock does not match the requested command.
    block = held.get("compensation") or {}
    items = []
    for item in block.get("conditions") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        valid = (item.get("solve") or {}).get("fixed") is True and item.get("focus_mm") == expected.get(name)
        # Keep duplicate keys duplicated, even if only one of the two commands matches.
        items.append(item if valid else {"name": name})
    checked = {**held, "compensation": {**block, "conditions": items}}
    return _view(checked, plan, targets, metrics, adjusted=adjusted)


def _stages(record, plan, targets, labels, metrics):
    if not plan:
        return {"as_built": _view(record, None, targets)}
    stages = {"recompensated": _view(record, plan, targets, metrics)}
    expected = {"held": labels["fixed_commands"]}
    if labels["adjustments"]:
        expected["adjusted"] = _adjust(expected["held"], labels["adjustments"])
    for key, commands in expected.items():
        entry = (record.get("fixed_stages") or {}).get(key)
        if entry is None:
            stages[key] = _missing((record.get("error") or {}).get("code") or "NOT_RUN")
            continue
        stages[key] = _fixed_view(entry, commands, record, plan, targets, metrics, key == "adjusted")
    return stages


def aggregate(study_dir, *, plots=None, report=None):
    """Compute the paired diagnostic from the frozen baseline and the saved retraces only."""
    folder = Path(study_dir)
    study = store.read_study(folder)
    normalized, baseline = study["normalized"], study["baseline"]
    groups, plan, targets = normalized["groups"], normalized["compensation"], normalized["targets"]
    gradient = normalized["local_sensitivity"]
    by_group: dict[str, dict] = {name: {} for name in groups}
    rows, checks = [], {}
    entries = store.read_plan(folder)
    _require(study["identity"]["plan_hash"] == store.plan_hash(entries),
             "intervention plan changed after planning", "SAMPLE_MISMATCH")
    for entry in entries:
        request, record = _saved_sample(folder, entry, targets)
        labels = request["labels"]
        if labels["role"] == "nominal":
            continue
        _verify_labels(labels)
        name, sid = labels["group"], labels["source_id"]
        saved = baseline[sid]
        _require(labels["baseline_sha256"] == wc.canonical_digest(saved)
                 and labels.get(cm.PLAN_LABEL) == plan and labels["adjustments"] == normalized["adjustments"],
                 "baseline or intervention settings mismatch", "SAMPLE_MISMATCH")
        if record is None:
            record = wc.error_record("not_run", "NOT_RUN", [])
        stages = _stages(record, plan, targets, labels, study["metrics"])
        row = {"sample_id": entry["sample_id"], "source_id": sid, "group": name,
               "baseline": saved["outcome"], "physical_sha256": labels.get("physical_sha256"),
               **{k: (record.get("identity") or {}).get(k) for k in ("result_hash", "catalog_version")}}
        for key, view in stages.items():
            by_group[name].setdefault(key, {})[sid] = view
            row[key] = view["outcome"]
            row[f"{key}:transition"] = transition(saved["outcome"], view["outcome"])
            row[f"{key}:commands"] = view["commands"]
            row[f"{key}:worst"] = view["worst"]
            row[f"{key}:reason"] = view["reason"]
            row[f"{key}:worst_changes"] = _worst_changes(saved, view)
            if key == "adjusted":
                row["adjusted:off_grid"] = view["off_grid"]
        for effect, stage in (("feedback", "recompensated"), ("command_effect", "adjusted")):
            if stage in stages:
                row[f"{effect}:transition"] = transition(stages["held"]["outcome"], stages[stage]["outcome"])
                row[f"{effect}:worst_changes"] = _worst_changes(stages["held"], stages[stage])
        if gradient:
            row["local_check"] = _model_check(gradient, groups[name], saved, _values(record, targets))
            checks.setdefault(name, {})[sid] = row["local_check"]
        rows.append(row)
    results = {}
    for name, stages in by_group.items():
        contrasts = {key: _comparison(baseline, views) for key, views in stages.items()}
        if plan:
            contrasts["feedback"] = _comparison(stages["held"], stages["recompensated"])
            if "adjusted" in stages:
                contrasts["command_effect"] = _comparison(stages["held"], stages["adjusted"])
        # An additional reset can undo a gain. Compare actual pairs, never the sum of individual gains.
        reversals = {}
        for smaller, members in groups.items():
            if set(members) < set(groups[name]):
                reversals[smaller] = {key: _comparison(by_group[smaller][key], views)["loss_ids"]
                                      for key, views in stages.items()}
        results[name] = {"parameters": groups[name], "contrasts": contrasts, "losses_vs_subset": reversals,
                         "overlap": {key: _overlap(views) for key, views in stages.items()},
                         "opposite_sign_ids": [sid for sid, terms in checks.get(name, {}).items()
                                               if any(item["opposite_sign"] for item in terms.values())],
                         "stages": stages}
    incomplete = any(c["unknown"] for result in results.values() for c in result["contrasts"].values())
    study = agg.finish_study(folder, rows)
    summary = {"kind": f"{KIND}-summary", "status": "INCOMPLETE" if incomplete else "COMPLETED",
               "source": study["source"], "baseline": baseline, "baseline_overlap": _overlap(baseline),
               "command_units": _units(plan), "adjustments": normalized["adjustments"],
               "local_sensitivity": gradient, "groups": results,
               "identity": agg.identity(study, rows, study["base_project"]["project_hash"]),
               "columns": agg.write_table(folder, rows), "rows": rows,
               "paths": {"study_dir": folder.as_posix(), "study": "study.json", "summary": "summary.json",
                         "table": "table.csv", "samples": "samples"}}
    agg.write_summary(folder, summary)
    return summary


def compact(summary):
    """Bound stdout by intervention and stage count. Keep every ID in summary.json."""
    return {k: summary[k] for k in ("kind", "status", "paths", "source")} | {
        **opts.scope_brief(summary),
        "groups": {name: {key: {k: v for k, v in counts.items() if not k.endswith("_ids")}
                          for key, counts in result["contrasts"].items()}
                   for name, result in summary["groups"].items()}}
