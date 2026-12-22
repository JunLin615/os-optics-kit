"""Compare saved direct, incoherent radiometry on a common circular image region.

The Engine supplies the weighted projected solid angles, ratios and convergence diagnostics.
The only spatial assumption here is linear interpolation of acceptance between sampled radii.
"""

from __future__ import annotations

import math
import re
from itertools import pairwise
from typing import Any

from . import workflow_common as wc
from .imaging_results import basis_facts, quantity_kind


def _require(test, message):
    if not test:
        raise ValueError(message)


def _number(value, name, *, positive=False):
    _require(type(value) in (int, float) and math.isfinite(value) and (value > 0 if positive else value >= 0),
             f"expected a finite {'positive' if positive else 'nonnegative'} {name}")
    return value


def _validate(document):
    _require(document["model"] == "direct_incoherent_radiometry" and document["method"] == "reverse_chords",
             "expected a reverse_chords direct_incoherent_radiometry result")
    digest = document["request_hash"]
    _require(re.fullmatch("[0-9a-f]{64}", digest), "invalid request_hash")
    if "run" in document:
        run = document["run"]
        _require(isinstance(run, dict) and run.get("input_hash") == digest and
                 run.get("engine_input_hash", digest) == digest, "saved run does not match request_hash")
        _require(re.fullmatch("[0-9a-f]{64}", run["result_hash"]), "invalid saved result_hash")
    _require(isinstance(document["observation_id"], str) and document["observation_id"].strip(),
             "missing observation_id")
    c = document["conditions"]
    _require(c["image_plane"] == "extended_before_detector", "expected acceptance before detector response")
    _require(c["rotational_symmetry"] is True and c["illumination"] == "uniform_unpolarized_radiance"
             and c["normalization"] == "sum_of_weighted_acceptances", "unsupported symmetry, source or normalization")
    _require(_number(c["half_angle_deg"], "half_angle_deg", positive=True) <= 90, "half_angle_deg exceeds 90")
    _require(c["hood_reference"] == "first_surface_vertex" and c["hood_shape"] == "circle",
             "unsupported hood shape or reference")
    hood = c["hood"]
    if hood is not None:
        _number(hood["radius_mm"], "hood radius_mm", positive=True)
        _number(hood["setback_mm"], "hood setback_mm")
    spectrum = c["spectrum"]
    waves = [_number(line["wavelength_nm"], "wavelength_nm", positive=True) for line in spectrum]
    weights = [_number(line["weight"], "weight", positive=True) for line in spectrum]
    _require(len(set(waves)) == len(waves) and math.isclose(math.fsum(weights), 1.0, rel_tol=1e-12),
             "expected unique wavelengths and normalized weights")
    sampling = document["sampling"]
    for name in ("rows", "chord_segments", "quadrature_order", "boundary_iterations"):
        _require(type(sampling[name]) is int and sampling[name] > 0, f"invalid sampling.{name}")
    _number(sampling["relative_tolerance"], "relative_tolerance", positive=True)


def _scalar(quantity, unit, converged):
    """Keep the Engine's reason when a saved number cannot participate in a comparison."""
    if quantity is None:
        return None, "ABSENT"
    _require(quantity["unit"] == unit, f"expected a quantity in {unit}")
    if quantity["status"] != "MODELED":
        reason = quantity.get("reason") or quantity["status"]
        _require(isinstance(reason, str) and re.fullmatch("[A-Z][A-Z0-9_]*", reason), "invalid quantity reason")
        return None, reason
    value = _number(quantity["value"], f"value in {unit}")
    if not converged:
        return None, "NOT_CONVERGED"
    basis = quantity.get("value_basis")
    if basis is not None:
        _require(isinstance(basis, dict) and basis.get("kind") in ("MODEL", "LOWER_BOUND", "UPPER_BOUND", "ESTIMATE"),
                 "invalid value_basis.kind")
    kind = quantity_kind("KNOWN", value, *basis_facts(basis), converged)
    return (value, None) if kind == "EXACT" else (None, kind)


def _acceptance(record: dict, tolerance: float, r: float) -> tuple[float | None, str | None]:
    """Apply the Engine's convergence checks to individual lines as well as their aggregate."""
    d = record["diagnostics"]
    _require(type(d["converged"]) is bool, "expected a convergence flag")
    for name in ("split_chords", "missed_nodes", "failed_intersections", "unknown_interfaces"):
        count = d.get(name, 0) if name in ("failed_intersections", "unknown_interfaces") else d[name]
        _require(type(count) is int and count >= 0, f"invalid {name}")
    _require(not d["converged"] or not (d["missed_nodes"] or d.get("failed_intersections")
                                        or d.get("unknown_interfaces")), "contradictory convergence diagnostics")
    sr, reason = _scalar(record["acceptance"], "sr", d["converged"])
    delta = d["refinement_delta_sr"]
    if delta is not None:
        _number(delta, "refinement_delta_sr")
        if sr is not None:
            # Positive weights imply the same limit on the weighted difference.
            limit = tolerance * sr
            _require(delta <= limit or math.isclose(delta, limit, rel_tol=1e-12),
                     f"converged refinement_delta_sr exceeds relative_tolerance at {r} mm")
    return sr, reason


def _relative(record: dict, sr: float | None, axis: float | None, r: float) -> tuple[float | None, str | None]:
    ratio, reason = _scalar(record.get("relative_illumination"), "1", record["diagnostics"]["converged"])
    if axis and sr is not None and ratio is not None:
        _require(math.isclose(ratio, sr / axis, rel_tol=1e-12), f"inconsistent relative illumination at {r} mm")
    return ratio, reason


def _check_lines(sample: dict, weights: dict[float, float], axes: dict[float, float | None],
                 total: float | None, tolerance: float) -> str | None:
    """A stale aggregate must never hide an unusable line. Match by wavelength, independent of array order."""
    r = sample["radius_mm"]
    lines = sample.get("lines")
    if not isinstance(lines, list) or len(lines) != len(weights):
        raise ValueError(f"incomplete spectrum at {r} mm")
    remaining = weights.copy()
    terms = []
    failure = None
    for line in lines:
        nm = _number(line["wavelength_nm"], "wavelength_nm", positive=True)
        weight = _number(line["weight"], "weight", positive=True)
        _require(remaining.pop(nm, None) == weight, f"line at {nm} nm disagrees with spectrum at {r} mm")
        sr, reason = _acceptance(line, tolerance, r)
        if r == 0:
            axes[nm] = sr
        # A line can be dark on axis even when the combined axis is usable.
        _relative(line, sr, axes.get(nm), r)
        if sr is None:
            failure = failure or reason
        else:
            terms.append(weight * sr)
    if not failure and total is not None:
        _require(math.isclose(math.fsum(terms), total, rel_tol=1e-12), f"inconsistent weighted acceptance at {r} mm")
    return failure


def _samples(document: dict, radius: float) -> list[dict[str, Any]]:
    samples = document["samples"]
    _require(isinstance(samples, list) and samples, "expected radial samples")
    axis, axis_reason = _scalar(document.get("axis_acceptance"), "sr", True)
    tolerance = document["sampling"]["relative_tolerance"]
    # Aggregate-only archives remain readable. Mixed detail would leave a hole in spectral coverage.
    detailed = any("lines" in s for s in samples)
    weights = {line["wavelength_nm"]: line["weight"] for line in document["conditions"]["spectrum"]}
    axes: dict[float, float | None] = {}
    rows: list[dict[str, Any]] = []
    for s in samples:
        r = _number(s["radius_mm"], "radius_mm")
        _require(not rows or r > rows[-1]["radius_mm"], "radii must increase strictly")
        sr, sr_reason = _acceptance(s, tolerance, r)
        if detailed:
            failure = _check_lines(s, weights, axes, sr, tolerance)
            if failure:
                sr, sr_reason = None, sr_reason or failure
        if not rows:
            if r != 0 or sr is None:
                axis, axis_reason = None, sr_reason or "NO_AXIS_SAMPLE"
            elif axis is not None:
                _require(axis == sr, "axis_acceptance differs from the sample at zero")
        ratio, reason = _relative(s, sr, axis, r)
        if not axis or sr is None:
            ratio, reason = None, sr_reason or axis_reason or "ZERO_AXIS"
        rows.append({"radius_mm": r, "acceptance_sr": sr, "acceptance_reason": sr_reason,
                     "relative_illumination": ratio, "relative_reason": reason, "diagnostics": s["diagnostics"],
                     "source_status": {key: (s.get(key) or {}).get("status") or "ABSENT"
                                       for key in ("acceptance", "relative_illumination")}})
    _require(rows[-1]["radius_mm"] == radius, "last sample must lie at the requested disk radius")
    return rows


def _integrate(points):
    """Exact 2 pi integral of r E(r) dr for piecewise linear E on a possibly irregular grid."""
    return math.pi / 3 * math.fsum((v - u) * ((2 * u + v) * a + (u + 2 * v) * b)
                                   for (u, a), (v, b) in pairwise(points))


def _disk(rows):
    points = [(s["radius_mm"], s["acceptance_sr"]) for s in rows]
    reason = None
    if points[0][0] != 0:
        reason = "NO_AXIS_SAMPLE"
    elif any(value is None for _, value in points):
        reason = "INCOMPLETE_ACCEPTANCE"
    elif len(points) < 3:
        reason = "NO_INTERIOR_SAMPLE"
    if reason:
        return {"status": "UNAVAILABLE", "reason": reason, "integral_mm2_sr": None}

    total = _number(_integrate(points), "integral_mm2_sr")
    # Decimate only the interior so both estimates cover the same area. Neither test bounds error.
    coarse = _number(_integrate(points[:-1:2] + points[-1:]), "coarse integral")
    delta = [(s["radius_mm"], s["diagnostics"]["refinement_delta_sr"]) for s in rows]
    pupil = (_number(_integrate(delta), "pupil refinement delta")
             if all(value is not None for _, value in delta) else None)
    return {"status": "MODELED", "basis": "piecewise_linear_acceptance", "integral_mm2_sr": total,
            "radial_grid_delta_mm2_sr": abs(total - coarse), "pupil_refinement_delta_mm2_sr": pupil}


def _percent(value, reference):
    return 100 * (value / reference - 1) if value is not None and reference else None


def _compare(profile, reference):
    for row, base in zip(profile["samples"], reference["samples"], strict=True):
        row["acceptance_change_pct"] = _percent(row["acceptance_sr"], base["acceptance_sr"])
        a, b = row["relative_illumination"], base["relative_illumination"]
        row["relative_change_pp"] = 100 * (a - b) if a is not None and b is not None else None
    disk = profile["disk"]
    disk["change_pct"] = _percent(disk["integral_mm2_sr"], reference["disk"]["integral_mm2_sr"])
    pp = profile["samples"][-1]["relative_change_pp"]
    if pp is not None and pp > 0 and disk["change_pct"] is not None and disk["change_pct"] < 0:
        profile["warnings"].append("EDGE_RATIO_UP_DISK_INTEGRAL_DOWN")


def light_report(radiometry, disk_radius_mm, *, runs=None):
    """Build the radiometry section from one Engine JSON file per design, reference first.

    Optional saved runs are paired in order by verified input hash. Standalone results retain their
    own request identities, without inferring correspondence from filenames.
    """
    if not radiometry or (runs is not None and len(radiometry) != len(runs)):
        raise wc.WorkflowError("BAD_ARGUMENT", "give one --radiometry file per run, reference first")
    profiles: list[dict[str, Any]] = []
    report: dict[str, Any] = {}
    for i, path in enumerate(radiometry):
        try:
            radius = _number(disk_radius_mm, "--disk-radius-mm", positive=True)
            area = _number(math.pi * radius * radius, "disk area", positive=True)
            doc = wc.read_json(path)
            _validate(doc)
            rows = _samples(doc, radius)
            disk = _disk(rows)
        except (ValueError, KeyError, TypeError, OverflowError, OSError) as exc:
            raise wc.WorkflowError("RADIOMETRY_INVALID", f"{path}: {exc}") from exc
        common = {key: doc[key] for key in ("model", "method", "observation_id", "conditions", "sampling")}
        grid = [s["radius_mm"] for s in rows]
        if not profiles:
            report = {**common, "disk_radius_mm": radius, "area_mm2": area, "radii_mm": grid}
        else:
            for field, value in {**common, "radii_mm": grid}.items():
                if value != report[field]:
                    if isinstance(value, dict):
                        changed = sorted(key for key in set(value) | set(report[field])
                                         if key not in value or key not in report[field]
                                         or value[key] != report[field][key])
                        field = f"{field}.{changed[0]}"
                    raise wc.WorkflowError("RADIOMETRY_MISMATCH", f"{path}: {field} differs from the reference")
        label = str(i + 1)
        if runs is not None:
            run = runs[i]
            label = run["label"]
            integrity = run.get("integrity") or {}
            identity = run.get("identity") or {}
            archived = doc.get("run", {})
            fields = ("project_hash", "result_hash", "engine_build_id", "engine_version", "catalog_version")
            if not (integrity.get("checked") is True and integrity.get("consistent") is True
                    and identity.get("input_hash") == doc["request_hash"]
                    and all(identity.get(k) == archived[k] for k in fields if k in archived)):
                raise wc.WorkflowError("RADIOMETRY_RUN_MISMATCH", f"{path}: no matching verified run for {label}")
        profile = {"label": label, "request_hash": doc["request_hash"], "samples": rows, "disk": disk, "warnings": []}
        if "run" in doc:
            profile["run"] = doc["run"]
        if disk["status"] == "UNAVAILABLE":
            profile["warnings"].append("RADIOMETRY_DISK_UNAVAILABLE")
        if any(s["relative_illumination"] is None for s in rows):
            profile["warnings"].append("RADIOMETRY_RATIO_UNAVAILABLE")
        if profiles:
            _compare(profile, profiles[0])
        profiles.append(profile)
    return {**report, "reference": profiles[0]["label"], "profiles": profiles}


def add_light_diagnostics(diagnostics, report):
    """Count affected designs alongside the other report warnings, including CLI stdout."""
    counts = diagnostics["warnings"]
    for profile in report["profiles"]:
        for code in profile["warnings"]:
            counts[code] = counts.get(code, 0) + 1


def render_light(report):
    """Markdown tables with separate units for field values, ratios and integrals."""
    from .build_report import _table

    profiles = report["profiles"]
    c = report["conditions"]
    hood = c["hood"]
    stop = ("No front hood." if hood is None else
            f"Hood radius {hood['radius_mm']} mm, {hood['setback_mm']} mm before the first surface vertex.")
    spectrum = ", ".join(f"{s['wavelength_nm']:g} nm × {s['weight']:.8g}" for s in c["spectrum"])

    def ratio(row):
        return row["relative_reason"] or 100 * row["relative_illumination"]

    # Group by radius for side-by-side comparison, even on a long irregular grid.
    def fields():
        for i in range(len(report["radii_mm"])):
            for p in profiles:
                yield p["label"], p["samples"][i]

    lines = ["## Direct incoherent radiometry", "",
             f"Observation {report['observation_id']}, uniform unpolarized radiance to {c['half_angle_deg']}° "
             f"half-angle. {stop} Spectrum weights are applied before axis normalization ({spectrum}).",
             "", f"Reference {report['reference']}. Acceptance is irradiance per unit radiance on the extended "
             "image plane before detector response. The area integral is a coefficient, with no conversion to watts.", ""]
    lines += _table(["design", "request hash", "split chords", "missed nodes", "unusable points"], [
        [p["label"], p["request_hash"], sum(s["diagnostics"]["split_chords"] for s in p["samples"]),
         sum(s["diagnostics"]["missed_nodes"] for s in p["samples"]),
         sum(s["acceptance_sr"] is None for s in p["samples"])] for p in profiles])
    lines += ["", "### Edge relative to the axis", ""]
    lines += _table(["design", "edge/axis (%)", "change (percentage points)"], [
        [p["label"], ratio(p["samples"][-1]), p["samples"][-1].get("relative_change_pp")] for p in profiles])
    lines += ["", "### Circular image area", "",
              f"{report['disk_radius_mm']} mm radius, {report['area_mm2']:.9g} mm². "
              "Piecewise linear acceptance integrated with area weight 2πr dr.", ""]
    lines += _table(["design", "integral (mm²·sr)", "change (%)", "radial grid Δ (mm²·sr)", "pupil Δ (mm²·sr)"], [
        [p["label"], d.get("reason", d["integral_mm2_sr"]), d.get("change_pct"), d.get("radial_grid_delta_mm2_sr"),
         d.get("pupil_refinement_delta_mm2_sr")] for p in profiles for d in [p["disk"]]])
    lines += ["", f"Reverse chords on {len(report['radii_mm'])} radii. "
              f"Fine pupil sampling `{wc.canonical_json(report['sampling'])}`.",
              "Radial Δ compares the full grid with every other point plus the edge. Pupil Δ integrates the "
              "absolute fine/coarse differences. Both measure sensitivity and provide no strict error bound.", ""]
    for p in profiles:
        if "EDGE_RATIO_UP_DISK_INTEGRAL_DOWN" in p["warnings"]:
            lines += [f"**Warning for {p['label']}.** The edge/axis ratio rose while the disk integral fell.", ""]
    lines += ["### Relative illumination", ""]
    lines += _table(["design", "radius (mm)", "field/axis (%)", "change (percentage points)"], [
        [label, s["radius_mm"], ratio(s), s.get("relative_change_pp")] for label, s in fields()])
    lines += ["", "### Absolute acceptance", ""]
    lines += _table(["design", "radius (mm)", "acceptance (sr)", "change (%)", "pupil Δ (sr)"], [
        [label, s["radius_mm"], s["acceptance_reason"] or s["acceptance_sr"], s.get("acceptance_change_pct"),
         s["diagnostics"]["refinement_delta_sr"]] for label, s in fields()])
    return lines
