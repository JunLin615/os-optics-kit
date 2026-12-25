"""Fixed development errors for bounded optimization.

The tolerance study owns sampling, parameter units and compensation. The nominal evaluation adapter supplies
candidate and sample residuals. The last comparison is made only among fresh, complete direct evaluations.
"""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Any

from .. import tolerance_groups, workflow_common as wc
from . import compensation, parameters as params, tolerance_inputs as tolerance
from . import evaluation_adapter as ea
from . import solvers

METRICS = ("mean_loss", "worst_loss", "failure_rate", "optical_failure_rate", "joint_failure_rate")
COMPENSATED = ("optical_failure_rate", "joint_failure_rate")
_SPEC_KEYS = {"enabled", "metric", "weight", "tolerance", "shortlist", "audit"}
_TOLERANCE_KEYS = {"cohort", "seed", "samples", "max_evaluations", "parameters", "physical_groups", "compensation"}


def _invalid(path: str, message: str) -> wc.WorkflowError:
    return wc.WorkflowError("SPEC_INVALID", f"{path}: {message}", path=path)


def _check(value: Any, path: str, keys: set[str]) -> None:
    if not isinstance(value, dict):
        raise _invalid(path, "must be an object")
    if extra := sorted(set(value) - keys):
        raise _invalid(path, f"unknown key(s) {', '.join(extra)}")


def _conditions(project: dict) -> str:
    # A target can omit its illumination. Keep the nominal spectrum and source poses fixed across the search.
    from .tolerance_results import source_conditions

    return wc.canonical_digest({"sources": source_conditions(project),
                               "targets": wc.canonical_numbers(project.get("targets")),
                               "environment": wc.canonical_numbers(project.get("environment"))})


def _normalize(spec: dict, document: dict) -> dict:
    # Re-read the fields of *this* candidate. A set_* op with a stale nominal can undo a solver step.
    normalized = tolerance.normalize_spec(spec, base=document)
    for parameter in normalized["parameters"]:
        zero = params.offset_document(document, [parameter], {parameter["name"]: 0.0})
        if compensation._changed_fields(document, zero):
            raise _invalid("robust.tolerance.parameters",
                           f"{parameter['name']!r} changes the candidate at zero error. Omit a fixed nominal.")
    return normalized


def _focus(spec: dict, document: dict, parameters: list[dict]) -> dict:
    units = params.target_units(document)
    plan = compensation.normalize(spec["compensation"], document=document, targets=list(units), units=units,
                                  parameter_names=[p["name"] for p in parameters])
    if not plan or not plan.get("conditions"):
        raise _invalid("robust.tolerance.compensation", "requires a locked focus plan with conditions")
    return plan


def compile_spec(raw: Any, problem: ea.Problem, verify: dict, pattern_dir: Any = None) -> dict | None:
    """Validate and draw once. The table is part of the Problem digest checked by every probe worker."""
    _check(raw, "robust", _SPEC_KEYS)
    if not isinstance(raw.get("enabled", True), bool):
        raise _invalid("robust.enabled", "must be true or false")
    if not raw.get("enabled", True):
        return None
    if raw.get("metric") not in METRICS:
        raise _invalid("robust.metric", f"choose one of {', '.join(METRICS)}")
    if problem.value_use != "exact":
        raise _invalid("value_use", "robust comparisons require exact values")
    if any(not isinstance(op, dict) or op.get("op") != "set_compute_budget" for op in verify["ops"]):
        raise _invalid("verify.ops", "robust rechecks allow only set_compute_budget")
    if set(verify["imaging"]) - {"launch_grid"}:
        raise _invalid("verify.imaging", "only launch_grid may change at a robust recheck")
    weight = raw.get("weight")
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight <= 0:
        raise _invalid("robust.weight", "must be a positive finite number")
    options = {"shortlist": 1, "audit": 1, **raw}
    for name, low in (("shortlist", 1), ("audit", 0)):
        value = options[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < low:
            raise _invalid(f"robust.{name}", f"must be an integer >= {low}")
    spec = raw.get("tolerance", {})
    _check(spec, "robust.tolerance", _TOLERANCE_KEYS)
    if spec.get("cohort") != "development":
        raise _invalid("robust.tolerance.cohort", "only development samples may guide optimization")
    normalized = _normalize(spec, problem.project)
    parameters = normalized["parameters"]
    if any(op.get("op") == "set_source_model" for variable in problem.variables for op in variable.ops):
        raise _invalid("variables", "the nominal source must stay fixed during a robust comparison")
    for path, edits in (("variables", [v.ops for v in problem.variables]),
                        ("robust.tolerance.parameters", [p["ops"] for p in parameters])):
        if any(op.get("op") in ("set_compute_budget", "set_target", "add_target", "remove_target")
               for ops in edits for op in ops):
            raise _invalid(path, "keep targets and the compute budget fixed within each comparison")
    if (raw["metric"] in COMPENSATED) != ("compensation" in spec):
        raise _invalid("robust.tolerance.compensation", "supply a focus plan only for a compensated failure rate")
    plan = None
    if "compensation" in spec:
        focus = spec["compensation"]
        if isinstance(focus, dict) and "assembly" in focus:
            raise _invalid("robust.tolerance.compensation.assembly",
                           "assembly profiles are bound to a fixed Project. Test them after design selection.")
        policy = getattr(problem, "policy", None)
        if raw["metric"] == "joint_failure_rate" and policy is not None and policy.acceptance_enabled:
            if isinstance(focus, dict) and "constraint_policy" not in focus:
                options["tolerance"] = spec = {**spec, "compensation": {**focus, "constraint_policy": policy.as_dict()}}
        plan = _focus(spec, problem.project, parameters)
        if raw["metric"] == "joint_failure_rate":
            if not plan.get("acceptance_enabled"):
                raise _invalid("robust.metric", "joint failure rate requires a unit acceptance test")
            if policy is not None and plan["constraint_policy"] != policy.as_dict():
                raise _invalid("robust.tolerance.compensation.constraint_policy",
                               "the unit acceptance route must agree with the optimizer policy")
    if "physical_groups" in spec:
        physical = tolerance_groups.draw_physical_samples(normalized)
        table = physical["samples"]
        options["basis_sha256"] = physical["basis_sha256"]
    else:
        drawn = tolerance.draw_samples(parameters, spec["samples"], spec["seed"])
        table = [{"sample_id": sid, "offsets": offsets} for sid, offsets in drawn]
    ids = {row["sample_id"] for row in table}
    names = {parameter["name"] for parameter in parameters}
    if len(ids) != len(table) or len(ids) != spec["samples"] or any(set(row["offsets"]) != names for row in table):
        raise _invalid("robust.tolerance.samples", "development sample count, identities or offsets are inconsistent")
    if plan:
        offsets = [(row["sample_id"], row["offsets"]) for row in table]
        samples = tolerance._sample_documents(problem.project, parameters, offsets, None)
        compensation.check_documents(plan, problem.project, samples, parameters, pattern_dir)
    return {**options, "table": table, "conditions_sha256": _conditions(problem.project),
            "sample_sha256": wc.canonical_digest({"tolerance": spec, "table": table})}


def _domain(result: ea.CandidateResult) -> str:
    """Evaluation identity and measured domain, independent of the design and the binding member."""
    keys = ("quantity_id", "unit", "metric", "field_id", "source_id", "wavelength_nm")
    identity = result.identity or {}
    sources = []
    for item in [*result.objectives, *result.constraints]:
        members = item.get("members") or [item]
        scope = sorted(wc.canonical_json([member.get(k) for k in keys]) for member in members)
        sources.append((item["name"], item["source"], scope))
    engine = {key: identity.get(key) for key in ("engine_version", "engine_build_id", "catalog_version")}
    return wc.canonical_digest({"sources": sources, "engine": engine})


def _sample(adapter: ea.Adapter, document: dict, domain: str | None, metric: str) -> dict:
    sample = replace(adapter.problem, project=document, variables=[], robust=None)
    result = ea.Adapter(sample, session=adapter.session, edit=adapter._edit, paraxial=adapter._paraxial).evaluate({})
    if not result.valid or result.feasible is None:
        return {"outcome": "UNKNOWN", "reason": result.reason or {"code": "FEASIBILITY_UNDETERMINED"}}
    if domain is not None and _domain(result) != domain:
        return {"outcome": "UNKNOWN", "reason": {"code": "DOMAIN_MISMATCH"}}
    if metric != "failure_rate" and "RAYS_LOST" in result.infeasible:
        # A clipped spot can have a smaller residual. It cannot supply a comparable loss.
        return {"outcome": "UNKNOWN", "reason": {"code": "RAYS_LOST"}}
    if metric != "failure_rate" and any(m["margin"] is None for c in result.constraints for m in c.get("members") or ()):
        # An exact curve fails the sample, but the curves without a usable value are missing from its loss.
        return {"outcome": "UNKNOWN", "reason": {"code": "QUANTITY_UNAVAILABLE"}}
    return {"outcome": "PASS" if result.feasible else "FAIL", "loss": result.residual_objective,
            "infeasible": result.infeasible, "engine_input_hash": (result.identity or {}).get("engine_input_hash")}


def _compensated(document: dict, nominal: dict, row: dict, plan: dict, metric: str, session: Any) -> dict:
    from . import aggregate, evaluators, locked_focus, requests

    locked_focus.check_conditions(plan, nominal, [(row["sample_id"], document)])
    labels = {"physical_sha256": row.get("physical_sha256"), "evaluation_sha256": compensation.plan_identity(plan)}
    request = requests.make_request(row["sample_id"], document, selected_targets=params.selected_targets(document, None),
                                    labels=labels, outputs={"run_directory": False})
    block = locked_focus.evaluate(request, None, plan, run=evaluators.run_session, nominal_project=nominal,
                                  session=session)
    record = {"sample_id": row["sample_id"], "request_hash": request["request_hash"],
              "physical_sha256": row.get("physical_sha256"), "compensation": block}
    outcome = aggregate.joint_acceptance(record, plan)
    key = "joint" if metric == "joint_failure_rate" else "optical"
    inputs = [((item.get("optics") or {}).get("identity") or {}).get("input_hash")
              for item in block["conditions"]]
    return {"outcome": outcome.get(key) or "UNKNOWN", "conditions": outcome["conditions"],
            "focus_trials": block["evaluations"], "plan_sha256": block["plan_sha256"],
            "request_hash": request["request_hash"], "focus_input_hashes": inputs, "reason": block.get("reason")}


def score(adapter: ea.Adapter, result: ea.CandidateResult, document: dict) -> None:
    """Insert one independent development residual between nominal objectives and constraint penalties."""
    options = adapter.problem.robust
    assert options is not None
    spec, metric = options["tolerance"], options["metric"]
    domain = None if result.lagged else _domain(result)
    rows: list[dict] = []
    details = {"sample_sha256": options["sample_sha256"], "metric": metric, "nominal_objective": result.objective,
               "domain_sha256": domain, "rows": rows}
    result.robust = details
    if _conditions(document) != options["conditions_sha256"]:
        raise ea._Refused("DOMAIN_MISMATCH", "development", "the nominal source, targets or environment changed")
    try:
        normalized = _normalize(spec, document)
        parameters = normalized["parameters"]
        plan = _focus(spec, document, parameters) if metric in COMPENSATED else None
        if plan and options.get("verify_imaging"):
            plan["imaging"] = {**plan.get("imaging", {}), **options["verify_imaging"]}
    except wc.WorkflowError as exc:
        raise ea._Refused("DOMAIN_MISMATCH", "development", str(exc), details=exc.as_dict()) from None
    if "basis_sha256" in options:
        basis = tolerance_groups.basis_digest(tolerance_groups.sampling_basis(normalized))
        if basis != options["basis_sha256"]:
            raise ea._Refused("DOMAIN_MISMATCH", "development", "the physical error reference frame changed")
    for row in options["table"]:
        try:
            built = params.offset_document(document, parameters, row["offsets"])
            if built.get("targets") != document.get("targets"):
                reading = {"outcome": "UNKNOWN", "reason": {"code": "DOMAIN_MISMATCH"}}
            elif plan is not None:
                reading = _compensated(built, document, row, plan, metric, adapter.session)
            else:
                reading = _sample(adapter, built, domain, metric)
        except wc.WorkflowError as exc:
            reading = {"outcome": "UNKNOWN", "reason": exc.as_dict()}
        rows.append({"sample_id": row["sample_id"], **reading})
    passed = sum(row["outcome"] == "PASS" for row in rows)
    failed = sum(row["outcome"] == "FAIL" for row in rows)
    unresolved = len(rows) - passed - failed
    details.update(samples=len(rows), passed=passed, failed=failed, unresolved=unresolved)
    if unresolved:
        raise ea._Refused("DEVELOPMENT_UNRESOLVED", "development",
                          f"{unresolved} of {len(rows)} development samples are unresolved")
    if metric == "mean_loss":
        value = math.fsum(r["loss"] / len(rows) for r in rows)
    elif metric == "worst_loss":
        value = max(r["loss"] for r in rows)
    else:
        value = failed / len(rows)
    term = options["weight"] * value
    details.update(value=value, weighted_loss=term)
    result.residuals.insert(len(adapter.problem.objectives), math.sqrt(term))
    if result.objective is not None:
        result.objective += term
    if result.residual_objective is not None:
        result.residual_objective += term
    if any(v is not None and not math.isfinite(v) for v in (term, result.objective, result.residual_objective)):
        raise ea._Refused("AGGREGATE_NOT_FINITE", "development", "weighted development loss overflowed")


def review_queue(records: list[solvers.EvaluationRecord], options: dict) -> list[tuple[str, solvers.EvaluationRecord]]:
    """Always include the start. Audit excluded candidates, testing the nearest infeasible point first."""
    if not records:
        return []
    eligible = [r for r in records[1:] if r.result.valid and r.result.feasible is True]
    eligible.sort(key=lambda r: (solvers.objective_value(r.result), r.index))
    selected = eligible[:options["shortlist"]]
    rejected = [r for r in records[1:] if r.result.valid and r.result.feasible is not True]
    rejected.sort(key=lambda r: (math.hypot(*(min(0.0, c["margin"]) for c in r.result.constraints)), r.index))
    rejected += eligible[options["shortlist"]:] + [r for r in records[1:] if not r.result.valid]
    return [("parent", records[0]), *(("shortlist", r) for r in selected),
            *(("audit", r) for r in rejected[:options["audit"]])]
