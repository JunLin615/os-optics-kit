"""Translate selected capability half-bands using the caller's explicit sampling assumptions."""
from __future__ import annotations

from copy import deepcopy
import math

from .. import workflow_common as wc
from ..study import parameters, tolerance_inputs
from . import evaluate, metrics
from .profile import EffectiveProfile


def _check(ok: bool, message: str) -> None:
    if not ok:
        raise wc.WorkflowError("SPEC_INVALID", message)


def _distribution(model: dict, half: float, center: float) -> dict:
    _check(math.isfinite(center) and math.isfinite(half) and half > 0, "need a finite positive half-band")
    if model == {"kind": "uniform", "coverage": "hard"}:
        return {"kind": "uniform", "low": center - half, "high": center + half}
    _check(isinstance(model, dict) and set(model) == {"kind", "coverage_sigma", "truncate_sigma"}
           and model["kind"] == "normal",
           "specify uniform with hard coverage or normal with coverage_sigma and truncate_sigma")
    coverage = parameters.quantity(model["coverage_sigma"], None, "coverage_sigma")
    truncation = parameters.quantity(model["truncate_sigma"], None, "truncate_sigma")
    _check(coverage > 0 and truncation > 0, "coverage_sigma and truncate_sigma must be positive")
    sigma = half / coverage
    _check(sigma > 0 and math.isfinite(abs(center) + sigma * truncation), "invalid normal sampling range")
    return {"kind": "normal", "sigma": sigma, "truncate_sigma": truncation, "mean_offset": center}


def validate_row(row: dict, parameter: dict) -> None:
    """Rebuild the mapping before any zero-tolerance override changes the draws."""
    name = parameter["name"]
    _check(row.get("unit") == parameter.get("unit") and isinstance(row.get("unit"), str),
           f"{name}: regenerate the DFX assumptions for the parameter unit")
    half = parameters.quantity(row.get("half_band"), None, f"{name} half_band")
    center = parameters.quantity(row.get("center_offset"), None, f"{name} center_offset")
    expected = _distribution(row["assumption"], half, center)
    _check(expected == parameter.get("distribution"),
           f"{name}: regenerate the DFX assumptions for the parameter distribution")


def tolerance_spec(profile: EffectiveProfile, spec: dict, mapping: dict) -> dict:
    """Fill selected independent distributions without choosing a process, coverage, centring or edit."""
    _check(isinstance(spec, dict) and isinstance(spec.get("parameters"), list), "need a tolerance spec with parameters")
    _check("physical_groups" not in spec and "dfx_assumptions" not in spec, "use a fresh independent parameter spec")
    _check(isinstance(mapping, dict) and set(mapping) == {"parameters", "by_basis"}
           and isinstance(mapping["parameters"], dict) and bool(mapping["parameters"])
           and isinstance(mapping["by_basis"], dict), "map parameters to limit rows and state assumptions by_basis")
    result = deepcopy(spec)
    limits = profile.by_id("limits")
    rows = {}
    for param in result["parameters"]:
        _check(isinstance(param, dict) and isinstance(param.get("name"), str), "need named parameters")
        name = param["name"]
        if name not in mapping["parameters"]:
            continue
        _check("distribution" not in param, f"{name} already has a distribution")
        entry = mapping["parameters"][name]
        _check(isinstance(entry, dict) and set(entry) == {"limit_id", "center_offset"}
               and isinstance(entry["limit_id"], str), f"{name} needs limit_id and center_offset")
        limit = limits.get(entry["limit_id"])
        if not limit or limit.get("policy") == "DISABLED" or limit.get("value") is None:
            raise wc.WorkflowError("SPEC_INVALID", f"{name} needs an enabled numeric limit")
        rule = profile.rule(limit["rule_id"])
        if not rule or not rule.get("enabled", True) or rule["metric"] not in (
                "centre_thickness_tolerance_mm", "outline_tolerance_mm", "radius_tolerance_percent"):
            raise wc.WorkflowError("SPEC_INVALID", f"{name} requires a thickness, outline or radius tolerance")
        metric = metrics.catalog()[rule["metric"]]
        value = float(evaluate.limit_value(limit, metric))
        unit = param.get("unit")
        _check(isinstance(unit, str), f"{name} needs a length unit")
        length_scale = wc.convert(1, "mm", unit)
        if metric.unit == "%":
            radius = parameters.quantity(param.get("nominal"), unit, f"{name} nominal radius")
            half = abs(radius) * value / 100
        else:
            half = value * length_scale
        center = parameters.quantity(entry["center_offset"], unit, f"{name} center_offset")
        basis = limit["basis"]
        model = mapping["by_basis"].get(basis)
        if not isinstance(model, dict):
            raise wc.WorkflowError("SPEC_INVALID", f"state a distribution and coverage for {basis}")
        param["distribution"] = _distribution(model, half, center)
        rows[name] = {"limit_id": limit["limit_id"], "metric": metric.metric_id, "basis": basis,
                      "source_refs": limit.get("source_refs", []), "scope": limit.get("scope", {}),
                      "half_band": half, "center_offset": center, "unit": unit, "assumption": deepcopy(model)}
    _check(rows.keys() == mapping["parameters"].keys(), "unknown parameter in mapping")
    result["dfx_assumptions"] = {"profile_id": profile.profile_id, "effective_digest": profile.effective_digest,
                                 "rows": rows, "parameters_sha256": wc.canonical_digest(result["parameters"])}
    tolerance_inputs.normalize_spec(result)
    return result
