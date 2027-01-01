"""Per-unit focus lock for tolerance studies. The same declared mask drives focus and final acceptance.

Native targets and per-line MTF readings share a signed margin. Only focus components can move the compensator.
A condition has its own source edits and nominal command; it always starts from the *same* as-built Project.
The evaluator stores evidence, not verdicts. See study.aggregate.joint_acceptance for the read-only reduction.
"""

from __future__ import annotations

from collections import defaultdict
import math
from pathlib import Path

from .. import workflow_common as wc
from . import aggregate, compensation as cm, evaluation_adapter as ea, evaluators, store


def _require(test, message):
    if not test:
        raise wc.WorkflowError("SPEC_INVALID", f"compensation: {message}")


def _component(raw, units):
    from .parameters import quantity

    _require(isinstance(raw, dict) and isinstance(raw.get("target"), str) and raw["target"],
             "each component needs a target name")
    target, use = raw["target"], raw.get("use")
    _require(use in ("focus", "acceptance", "diagnostic"), f"{target}: set use to focus, acceptance or diagnostic")
    allowed = {"target", "use", "mtf", "field", "azimuth_deg"}
    if use != "diagnostic":
        allowed.update(("operator", "threshold", "scale"))
    _require(not set(raw) - allowed, f"{target}: unsupported component keys {sorted(set(raw) - allowed)}")
    result = {"target": target, "use": use}
    if "field" in raw:
        _require(isinstance(raw["field"], str) and raw["field"], f"{target}: field must be a non-empty label")
        result["field"] = raw["field"]
    if "azimuth_deg" in raw:
        result["azimuth_deg"] = quantity(raw["azimuth_deg"], "deg", f"{target}.azimuth_deg")
    if "mtf" in raw:
        _require(target not in units, f"{target}: a named MTF component cannot shadow a Project target")
        spec = raw["mtf"]
        try:
            ea.Problem({}, (), constraints=[ea.Constraint(target, {"mtf": spec}, minimum=0)])
        except ea.ProblemError as exc:
            raise wc.WorkflowError("SPEC_INVALID", str(exc)) from None
        _require({"source_id", "wavelength_nm", "direction"} <= set(spec),
                 f"{target}: specify the MTF source_id, wavelength_nm and direction of one spectral line")
        result.update(mtf=spec, unit="1", frequency_lp_mm=spec["frequency_cyc_per_mm"], direction=spec["direction"])
    else:
        if target not in units:
            raise wc.WorkflowError("TARGET_UNKNOWN", f"compensation component {target!r} is not a Project target")
        result["unit"] = units[target]
    if use != "diagnostic":
        op = raw.get("operator")
        _require(op in (">", ">=", "<", "<="), f"{target}: operator must be >, >=, < or <=")
        threshold = quantity(raw.get("threshold"), result["unit"], f"{target}.threshold")
        scale = quantity(raw.get("scale", 1), result["unit"], f"{target}.scale")
        _require(scale > 0, f"{target}: scale must be positive")
        result.update(operator=op, threshold=threshold, scale=scale)
    return result


def _conditions(items):
    from .parameters import quantity

    _require(isinstance(items, list) and items, "conditions must be a non-empty list")
    names, conditions = set(), []
    for item in items:
        _require(isinstance(item, dict) and not set(item) - {"name", "distance_mm", "ops", "nominal_focus_mm"},
                 "each condition takes name, distance_mm, ops and nominal_focus_mm")
        name = item.get("name")
        _require(isinstance(name, str) and name.strip() and name not in names, "condition names must be unique")
        names.add(name)
        distance = quantity(item.get("distance_mm"), "mm", f"{name}.distance_mm")
        _require(distance > 0, f"{name}: distance_mm must be positive")
        nominal = quantity(item.get("nominal_focus_mm", 0), "mm", f"{name}.nominal_focus_mm")
        ops = item.get("ops", [])
        controls = ("set_component_pose", "set_source_model", "set_observation_pose", "transform")
        _require(isinstance(ops, list) and all(isinstance(op, dict) and op.get("op") in controls for op in ops),
                 f"{name}: conditions may only set source models or poses and apply rigid transforms")
        conditions.append({"name": name, "distance_mm": distance, "ops": ops, "nominal_focus_mm": nominal})
    return conditions


def normalize(raw, plan, document, units):
    """Add the opt-in locked-focus settings to a normalized one-axis compensation plan."""
    from .parameters import quantity

    _require("objective" not in raw, "conditions use the focus components instead of a separate objective")
    _require(math.isfinite(plan["cost_tolerance"]), "cost_tolerance must be finite")
    comp = plan["compensators"][0]
    _require(len(plan["compensators"]) == 1 and comp["unit"] == "mm" and comp["nominal"] == 0,
             "conditions require one relative compensator in mm with nominal 0")
    _require(all(isinstance(op, dict) and op.get("op") == "transform" and "rotation" not in op for op in comp["ops"]),
             "locked focus requires a translation relative to the as-built pose")
    plan["conditions"] = _conditions(raw["conditions"])
    _require(all(math.isfinite(aggregate.focus_command(c["nominal_focus_mm"], x))
                 for c in plan["conditions"] for x in comp["bounds"]),
             "focus bounds must give finite commands")
    components = raw.get("components")
    _require(isinstance(components, list) and components, "components must be a non-empty list")
    components = [_component(c, units) for c in components]
    _require(len({c["target"] for c in components}) == len(components), "duplicate component name")
    focus = [c for c in components if c["use"] == "focus"]
    _require(focus, "at least one component must select focus")
    plan.update(components=components, objective=focus,
                objective_definition="maximize the smallest signed margin / scale over focus components")
    if "focus_offsets_mm" in raw:
        grid = raw["focus_offsets_mm"]
        _require(isinstance(grid, list) and 0 < len(grid) <= plan["max_evaluations"],
                 "focus_offsets_mm must list one or more offsets within the evaluation budget")
        grid = [quantity(x, "mm", "focus_offsets_mm") for x in grid]
        low, high = comp["bounds"]
        _require(len(set(grid)) == len(grid) and all(low <= x <= high for x in grid),
                 "focus_offsets_mm entries must be unique and within bounds")
        plan.update(focus_offsets_mm=grid, solver="declared offsets in order, first maximum wins")
    if "imaging" in raw:
        imaging = raw["imaging"]
        _require(isinstance(imaging, dict) and not {"fields", "frequencies_cyc_per_mm", "wavelengths_nm"} & set(imaging),
                 "imaging fields, frequencies and lines come from the components")
        plan["imaging"] = imaging
    if "assembly" in raw:
        from ..dfx.assembly import validate_assembly

        assembly = raw["assembly"]
        validate_assembly(assembly, nominal_project=document)
        ops = comp["ops"]
        _require(len(ops) == 1 and ops[0].get("frame", "design") == "design"
                 and ops[0].get("translation_mm") == [0, 0, "$value"]
                 and isinstance(ops[0].get("selector"), dict) and set(ops[0]["selector"]) == {"ids"}
                 and isinstance(ops[0]["selector"]["ids"], list)
                 and all(isinstance(i, str) for i in ops[0]["selector"]["ids"])
                 and sorted(ops[0]["selector"]["ids"]) == sorted(assembly["moving"]),
                 "assembly requires moving exactly its declared components along design +Z")
        plan["assembly"] = assembly
    if "constraint_policy" in raw:
        from ..constraint_policy import load_policy

        policy = load_policy(raw["constraint_policy"])
        plan.update(constraint_policy=policy.as_dict(), acceptance_enabled=policy.acceptance_enabled)
    return plan


def _condition_project(document, condition):
    from ..edit_project import apply_edits

    if not condition["ops"]:
        return document
    return apply_edits(document, condition["ops"], validate=False)["project"]


def _station(document, condition, plan):
    """A station may move a source. The actuator's zero stays at the unit's as-built pose."""
    project = _condition_project(document, condition)
    if "assembly" in plan and condition["ops"]:
        moving = set(plan["assembly"]["moving"])

        def poses(doc):
            out = {}
            for part in doc["components"]:
                if part["instance_id"] in moving:
                    pose = part.get("nominal_pose") or {}
                    out[part["instance_id"]] = (tuple(map(float, pose.get("position_mm", [0, 0, 0]))),
                                                tuple(map(float, pose.get("quaternion_wxyz", [1, 0, 0, 0]))))
            return out

        if poses(document) != poses(project):
            raise wc.WorkflowError("COMPENSATOR_OVERLAP", "condition edits change the moving assembly before focus",
                                   condition=condition["name"], moving=sorted(moving))
    return project


def check_conditions(plan, base, samples, pattern_dir=None):
    """A distance is evidence metadata. Require actual edits for different distances, and keep sampled errors."""
    if "imaging" in plan:
        from os_optics.contracts.imaging import ImagingRequestV1

        try:
            ImagingRequestV1.model_validate(plan["imaging"])
        except ValueError as exc:
            raise wc.WorkflowError("SPEC_INVALID", f"compensation.imaging: {exc}") from None
    documents = {}
    for condition in plan["conditions"]:
        project = _station(base, condition, plan)
        check = wc.check(project, pattern_dir)
        if not check.get("ok"):
            raise wc.WorkflowError("SPEC_INVALID", f"condition {condition['name']!r} has an invalid Project",
                                   error=check.get("error"))
        key = check["project_hash"]
        _require(documents.setdefault(key, condition["distance_mm"]) == condition["distance_mm"],
                 "different distances require different condition edits on the Project")
        if not condition["ops"]:
            continue
        for sample_id, sample in samples:
            changed = cm._changed_fields(base, sample)
            if not changed:
                continue
            kept = cm._changed_fields(project, _station(sample, condition, plan))
            if not set(changed) <= set(kept):
                raise wc.WorkflowError("COMPENSATOR_OVERLAP", "condition edits overwrite a sampled perturbation",
                                       sample_id=sample_id, condition=condition["name"],
                                       fields=sorted(set(changed) - set(kept)))


def _mtf_readings(results, components, imaging, project):
    """Group by use as well as plane. A diagnostic cannot alter an in-domain imaging request."""
    from os_optics.results import ResultsError

    # As in field-points, a geometric point at the source origin needs a finite pupil trace.
    # The Engine's Gaussian imaging grid launches parallel rays for a zero waist offset.
    finite_points = set()
    if (project.get("system_aperture") or {}).get("object_conjugate") == "FINITE":
        for source in project.get("components") or []:
            model = source.get("source_model") or {}
            if model.get("model_kind") == "GAUSSIAN_BEAM" and float(model.get("waist_position_mm") or 0) == 0:
                finite_points.add(source["instance_id"])
    groups = defaultdict(list)
    readings = []
    for component in components:
        if "mtf" not in component:
            continue
        if component["mtf"]["source_id"] in finite_points:
            readings.append({"target": component["target"], "unit": "1", "value": None, "value_kind": "NO_VALUE",
                             "reason": "FINITE_PUPIL_REQUIRED"})
            continue
        groups[component["use"], component["mtf"]["observation"]].append(component)
    for (_, observation), group in groups.items():
        sources = sorted({c["mtf"]["source_id"] for c in group})
        for start in range(0, len(sources), ea.MAX_IMAGING_FIELDS):
            fields = sources[start:start + ea.MAX_IMAGING_FIELDS]
            chunk = [c for c in group if c["mtf"]["source_id"] in fields]
            frequencies = sorted({c["mtf"]["frequency_cyc_per_mm"] for c in chunk})
            request = {**ea.DEFAULT_IMAGING, **imaging, "fields": fields, "frequencies_cyc_per_mm": frequencies}
            try:
                analysis = results.imaging(observation, request)
            except ResultsError as exc:
                readings.extend({"target": c["target"], "unit": "1", "value": None, "value_kind": "NO_VALUE",
                                 "reason": getattr(exc, "code", None) or "ANALYSIS_REFUSED"} for c in chunk)
                continue
            for c in chunk:
                spec = c["mtf"]
                selected = [q for q in analysis.quantities
                            if q.quantity_id.rsplit(".", 1)[-1] == f"mtf_{spec['direction']}"
                            and getattr(q.scope, "observation_id", None) in (None, observation)
                            and ea._selected(q, spec)]
                if len(selected) == 1:
                    reading = ea._mtf_member(analysis, selected[0], spec["frequency_cyc_per_mm"])
                else:
                    reading = {"value": None, "value_kind": "NO_VALUE",
                               "reason": "MTF_AMBIGUOUS" if selected else "MTF_SOURCE_NOT_FOUND"}
                readings.append({"target": c["target"], "unit": "1", **reading})
    return readings


def _measure(request, project, components, imaging, run, folder, limits, session):
    """Read the declared components only. Additional Project targets never become operands."""
    selected = [c["target"] for c in components if "mtf" not in c]
    sub = {"sample_id": request["sample_id"], "project": project, "selected_targets": selected or None,
           "outputs": {**request.get("outputs", {}), "run_directory": False, "ray_data": "summary"},
           "pattern_files": request.get("pattern_files")}
    if run is None or run is evaluators.run_session or run is evaluators.run_project:
        def read(results):
            return _mtf_readings(results, components, imaging, project)
        result = evaluators.run_session(sub, None, limits, session=session,
                                        read_results=read if any("mtf" in c for c in components) else None)
    else:
        result = run(sub, folder, limits)
    evidence = {"identity": result.get("identity"), "execution": result.get("execution"),
                "error": result.get("error"), "readings": []}
    if (result.get("evaluation") or {}).get("session_scope") is not None:
        evidence["evaluation"] = result["evaluation"]
    execution = (evidence["execution"] or {}).get("outcome")
    if execution == "CANCELLED" and (evidence["error"] or {}).get("code") != "RUN_STOPPED":
        evidence["error"] = {"code": "RUN_STOPPED", "execution": execution, "cause": evidence["error"]}
    elif execution == "FAILED" and not evidence["error"]:
        evidence["error"] = {"code": "EVALUATION_ERROR", "execution": execution}
    if evidence["error"]:
        return evidence
    readings = list(result.get("readings") or [])
    for row in result.get("targets") or []:
        if row.get("id") not in selected:
            continue
        use = wc.target_value_use(row)
        readings.append({"target": row["id"], "value": row.get("value"), "unit": row.get("unit"),
                         "value_kind": use["kind"], "codes": use["codes"], "status": row.get("status")})
    evidence["readings"] = readings
    return evidence


def _grid(offsets, name, cost):
    """A declared discrete actuator. Unlike the continuous solve, its endpoints are valid commands."""
    trace, best, where = [], None, None
    for offset in offsets:
        try:
            score = cost({name: offset})
        except cm.NotExact as exc:
            trace.append({"offset_mm": offset, "cost": None, "infeasible": exc.reason})
            continue
        except cm.SolveFailure as exc:
            return {"state": cm.FAILED, "reason": exc.reason, "evaluations": len(trace) + 1, "trace": trace}
        trace.append({"offset_mm": offset, "cost": score})
        if best is None or score < best:
            where, best = offset, score
    if where is None:
        return {"state": cm.FAILED, "reason": {"code": "EVALUATION_ERROR", "message": "no exact focus trial"},
                "evaluations": len(trace), "trace": trace}
    return {"state": cm.SOLVED, "reason": None, "offsets": {name: where}, "cost": best,
            "evaluations": len(trace), "trace": trace}


def _select(condition, plan, measure, fixed, allow_off_grid):
    comp = plan["compensators"][0]
    nominal = condition["nominal_focus_mm"]
    if fixed is not None:
        focus = fixed.get(condition["name"])
        if not aggregate.command_allowed(focus, condition, plan, allow_off_grid=allow_off_grid):
            return None, {"state": cm.FAILED, "reason": {"code": "FOCUS_UNAVAILABLE"}, "evaluations": 0}
        return focus, {"state": cm.SOLVED, "reason": None, "evaluations": 0, "fixed": True}

    focus_components = [c for c in plan["components"] if c["use"] == "focus"]

    def cost(offsets):
        evidence = measure(aggregate.focus_command(nominal, offsets[comp["name"]]), focus_components)
        error = evidence["error"]
        if error:
            # A solid collision refuses this pose before tracing. Other declared positions remain independent.
            if "focus_offsets_mm" in plan and error["code"] == "OPTICAL_SOLIDS_INVALID" and not evidence["execution"]:
                raise cm.NotExact(error)
            code = "RUN_STOPPED" if error["code"] == "RUN_STOPPED" else "EVALUATION_ERROR"
            raise cm.SolveFailure({"code": code, "error": error})
        by_target = aggregate._unique_by(evidence["readings"], "target")
        margins = []
        for c in focus_components:
            reading = aggregate.grade_component(c, by_target.get(c["target"]))
            if reading["margin"] is None or not math.isfinite(reading["margin"] / c["scale"]):
                reason = {"code": "EVALUATION_ERROR", "target": c["target"], "value_kind": reading["value_kind"]}
                if reading["reason"]:
                    reason["codes"] = [reading["reason"]]
                raise cm.NotExact(reason)
            margins.append(reading["margin"] / c["scale"])
        return -min(margins)

    if "focus_offsets_mm" in plan:
        solved = _grid(plan["focus_offsets_mm"], comp["name"], cost)
    else:
        solved = cm.solve(cost, [comp], max_evaluations=plan["max_evaluations"], max_sweeps=plan["max_sweeps"],
                          cost_tolerance=plan["cost_tolerance"])
    focus = aggregate.focus_command(nominal, solved["offsets"][comp["name"]]) if solved["state"] == cm.SOLVED else None
    return focus, solved


def _checks(item, lock, project, focused, plan, nominal_project):
    """Use the actual command on the unmoved assembly and the already moved Project for general checks."""
    if "assembly" in plan:
        from ..dfx.assembly import check_pose

        try:
            report = check_pose(project, assembly=plan["assembly"], focus_mm=lock["focus_mm"],
                                nominal_project=nominal_project)
        except wc.WorkflowError as exc:
            report = {"outcome": "UNKNOWN", "error": exc.as_dict()}
        item["assembly"] = {**report, "lock": lock.copy()}
    if "constraint_policy" in plan:
        from ..constraint_policy import load_policy

        try:
            report = load_policy(plan["constraint_policy"]).evaluate_unit(focused)
        except wc.WorkflowError as exc:
            report = {"outcome": "UNKNOWN", "error": exc.as_dict()}
        item["constraint_policy"] = {**report, "lock": lock.copy()}


def evaluate(request, sample_dir, plan, *, run=None, limits=None, fixed_focus_mm=None, nominal_project=None,
             session=None, allow_off_grid=False):
    """Execute locked conditions on one as-built request. Return its compensation block.

    A fixed mapping replays only its named commands; missing names never trigger a solve. Built-in probes use
    the worker's in-memory session or the caller's session. A custom run(sub_request, folder, limits) supplies
    standard target rows and optional MTF readings. No part of the study is resampled. Off-grid diagnostic
    adjustments require allow_off_grid=True when both executing and reading them.
    """
    from .tolerance_results import source_conditions

    request_hash = request.get("request_hash")
    _require(isinstance(request_hash, str) and request_hash, "a locked measurement needs its study request hash")
    if fixed_focus_mm is not None:
        names = {c["name"] for c in plan["conditions"]}
        _require(isinstance(fixed_focus_mm, dict) and not set(fixed_focus_mm) - names,
                 "fixed_focus_mm must map known condition names to commands")
    if "assembly" in plan and nominal_project is None:
        _require(sample_dir is not None, "assembly requires the nominal Project")
        nominal_project = store.read_request(Path(sample_dir).parent.parent, "s0000")["project"]
    physical = (request.get("labels") or {}).get("physical_sha256")
    block = {"state": cm.SOLVED, "reason": None, "plan_sha256": cm.plan_identity(plan), "request_hash": request_hash,
             "evaluations": 0, "conditions": []}
    comp = plan["compensators"][0]
    for index, condition in enumerate(plan["conditions"]):
        item = {"name": condition["name"], "distance_mm": condition["distance_mm"], "focus_mm": None,
                "state": cm.FAILED, "reason": None}
        block["conditions"].append(item)
        folder = None if sample_dir is None else Path(sample_dir) / "conditions" / str(index)

        def moved(focus):
            return cm.compensated_document(project, [comp], {comp["name"]: focus})

        def measure(focus, components):
            return _measure(request, moved(focus), components, plan.get("imaging", {}), run, folder, limits, session)

        try:
            project = _station(request["project"], condition, plan)
            focus, solved = _select(condition, plan, measure, fixed_focus_mm, allow_off_grid)
            item.update(solve=solved, reason=solved["reason"])
            block["evaluations"] += solved["evaluations"]
            # The same edit in a component frame can illuminate two designs from different directions.
            item["sources_sha256"] = source_conditions(project)
            if focus is not None:
                lock = aggregate.focus_lock(request["sample_id"], physical, condition, focus, request_hash=request_hash)
                item["off_grid"] = not aggregate.command_allowed(focus, condition, plan)
                focused = moved(focus)
                final = _measure(request, focused, plan["components"], plan.get("imaging", {}), run, folder, limits,
                                 session)
                item.update(state=cm.SOLVED, focus_mm=focus,
                            optics={**final, "lock": lock, "sources_sha256": source_conditions(focused)})
                if final["error"]:
                    item["reason"] = final["error"]
                _checks(item, lock, project, focused, plan, nominal_project)
        except wc.WorkflowError as exc:
            item["reason"] = exc.as_dict()
        if item["reason"]:
            block["state"] = cm.FAILED
            block["reason"] = block["reason"] or item["reason"]
            if item["reason"]["code"] == "RUN_STOPPED":
                block["reason"] = item["reason"]
                break
    return block
