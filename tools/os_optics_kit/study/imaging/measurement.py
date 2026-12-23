"""Versioned consumer contract for common-plane diffraction measurements.

The producer traces rays, integrates pupils and forms the transfer. Kit checks the serialized
coordinates, normalization and reported quantities before applying the supplied task gates.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from decimal import Decimal
import math
import re
from typing import Any

from ... import geometry3d as geo, workflow_common as wc
from ...design_scope import guard_delivery
from ...field_geometry import inside_aperture
from .. import aggregate, requests
from .assemblies import sample_id, shifted, verify_assembly, verify_table
from .geometry import geometry, joint
from .profile import check_profile, fields, finite, positive, require

API = "os-optics-kit.common-plane.v1"
POSITION = "os-optics-kit.imaging-position.v1"
MODEL = {"otf": "TRANSMITTED_DC_COMPLEX_V1", "pixel_response": "NONE", "reference": "COMMON_SENSOR",
         "irradiance": "PROJECTED_VISIBLE_PUPIL", "radiance": "UNIFORM", "object": "INFINITY"}
UNITS = {"length": "mm", "wavelength": "nm_vacuum", "frequency": "cycles/mm", "field": "rad",
         "azimuth": "deg", "temperature": "degC", "irradiance_per_radiance": "sr",
         "dc": "transmitted/incident", "transmitted": "mm2", "mtf": "1", "distortion": "1", "relative_illumination": "1"}
LOST = ("clipped", "occulted", "missed", "reflected", "absorbed", "total_internal_reflection", "turned_back")
STATUS = ("MEASURED", "UNSUPPORTED", "OBSTRUCTED", "UNKNOWN", "EXECUTION_ERROR")


def producer(kind: str, name: str, revision: str, *, wheel_sha256: str | None = None) -> dict:
    """A synthetic producer can exercise the same contract, with its identity in every request and result."""
    require(kind in ("synthetic", "engine") and isinstance(name, str) and name and isinstance(revision, str)
            and revision, "identify the producer")
    if kind == "engine":
        require(re.fullmatch("[0-9a-f]{40}", revision) and re.fullmatch("[0-9a-f]{64}", wheel_sha256 or ""),
                "record the actual Engine Git revision and wheel digest")
    return {"kind": kind, "name": name, "revision": revision, "wheel_sha256": wheel_sha256}


def _coordinates(project: dict, profile: dict) -> tuple[dict, list[dict]]:
    sensor = project["observations"][0]
    pose = sensor["pose"]
    u, v, _ = geo.frame(pose["quaternion_wxyz"])
    plane = {"id": sensor["observation_id"], "origin_mm": pose["position_mm"], "u": list(u), "v": list(v),
             "image_sign": profile["image_sign"]}
    if sensor.get("aperture"):
        plane["aperture"] = sensor["aperture"]
    requested = fields(profile)
    for point in requested:
        angle = math.radians(point["azimuth_deg"])
        x, y = math.cos(angle), math.sin(angle)
        sign = profile["image_sign"]
        radial = [sign * (x * axis[0] + y * axis[1]) for axis in (u, v)]
        point["axes"] = ["radial", "perpendicular"] if point["r"] else ["x", "y"]
        point["basis_uv"] = [radial, [-radial[1], radial[0]]] if point["r"] else [[1, 0], [0, 1]]
    return plane, requested


def request(assembly: dict, shift_mm: float, samples: int, source: dict, *, quick: list[float] | None = None) -> dict:
    """A study request whose hash covers the native input and every measurement setting."""
    guard_delivery("request")
    verify_assembly(assembly)
    p = assembly["profile"]
    require(finite(shift_mm) and abs(Decimal(str(shift_mm))) * 1000 <= Decimal(str(p["half_stroke_um"])),
            "actuator outside travel")
    shift_mm = float(shift_mm) if shift_mm else 0.0
    require(type(samples) is int and samples in p["pupil_samples"], "unknown pupil density")
    require(source == producer(**source), "invalid producer")
    project = shifted(assembly, shift_mm)
    if quick is not None:
        require(samples == p["pupil_samples"][0] and isinstance(quick, list) and quick
                and all(finite(v) and 0 <= v <= 1 for v in quick) and sorted(set(quick)) == quick and quick[0] == 0,
                "quick reads use ordered radii and the first pupil density")
    sensor, directions = _coordinates(project, {**p, "field_radii": quick} if quick is not None else p)
    spec = {"api": API, "model": MODEL.copy(), "units": UNITS.copy(), "producer": source, "prescription": assembly["key"],
            "project_sha256": wc.canonical_digest(project), "catalog": assembly["catalog"],
            "profile": p, "batch": assembly["batch"], "unit": assembly["unit"], "sample_id": assembly["sample_id"],
            "assembly_sha256": assembly["assembly_sha256"], "sensor": sensor, "fields": directions,
            "pupil_samples": samples, "shift_mm": shift_mm, "quick": quick is not None}
    sample = requests.make_request(assembly["sample_id"], project,
                                   labels={requests.EVALUATION_LABEL: wc.canonical_digest(spec), "imaging": spec})
    sample["labels"]["focus_lock"] = aggregate.focus_lock(
        assembly["sample_id"], assembly["assembly_sha256"], {"name": "infinity", "distance_mm": None},
        shift_mm, request_hash=sample["request_hash"])
    return sample


def _close(a: Any, b: float) -> bool:
    return finite(a) and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-12)


def _vector(value: Any, n: int) -> bool:
    return isinstance(value, list) and len(value) == n and all(finite(x) for x in value)


def _match(value: Any, vector: Sequence[float]) -> bool:
    return _vector(value, len(vector)) and all(_close(a, b) for a, b in zip(value, vector, strict=True))


def _spectrum(row: dict, p: dict, area: float) -> float:
    """Verify normalization of the reported complex contributions. No propagation or pupil model here.

    ``dc`` is the transmitted area over ``area``, one incident reference for every color, field and density. Dividing by
    a color's own clear area instead would hide clipping that differs between colors.
    """
    lines, weights = row["lines"], p["incident_weights"]
    require(isinstance(lines, list) and [c["wavelength_nm"] for c in lines] == p["wavelengths_nm"],
            "missing or reordered wavelengths")
    for c in lines:
        # Passive transmission cannot exceed incident power. A full visible hemisphere projects to pi sr.
        require(finite(c["dc"]) and 0 <= c["dc"] <= 1 + 1e-10
                and finite(c["projected_sr"]) and 0 <= c["projected_sr"] <= math.pi + 1e-10,
                "expected passive per-unit incident DC and projected spectral irradiance")
        require(finite(c["transmitted_mm2"]) and _close(c["transmitted_mm2"], c["dc"] * area),
                "DC differs from the transmitted area over the common incident area", field=row["id"])
        if c["dc"] == 0 and c["otf"] is None:
            continue
        require(isinstance(c["otf"], list) and len(c["otf"]) == 2 and
                all(_vector(h, 2) and math.hypot(*h) <= 1 + 1e-10 for h in c["otf"]),
                "two unit-DC complex transfers in one frame required")
    flux = [w * line["dc"] for w, line in zip(weights, lines, strict=True)]
    total = math.fsum(flux)
    require(positive(total), "zero combined DC cannot be a measurement")
    require(_vector(row["mtf"], 2), "both MTF axes required")
    for i, mtf in enumerate(row["mtf"]):
        expected = abs(sum(d * complex(*c["otf"][i]) for d, c in zip(flux, lines, strict=True) if d) / total)
        require(0 <= mtf <= 1 and _close(mtf, expected), "reported MTF differs from weighted complex sum",
                field=row["id"], axis=i, expected=expected)
    return math.fsum(w * c["projected_sr"] for w, c in zip(weights, lines, strict=True))


def _limit(value: float, bound: float | None, *, maximum: bool = False) -> str:
    if bound is None:
        return "UNKNOWN"
    return "PASS" if (value <= bound if maximum else value >= bound) else "FAIL"


def _quantities(spec: dict, payload: dict) -> dict:
    p, plane = spec["profile"], spec["sensor"]
    rows = payload["fields"]
    require(isinstance(rows, list) and [r["id"] for r in rows] == [f["id"] for f in spec["fields"]],
            "all requested field directions in order required")
    efl, fno = payload["f_eff_mm"], payload["f_number"]
    require(positive(efl) and positive(fno), "provide measured effective focal length and F-number")
    require(payload["sensor"] == plane and payload["chief_nm"] == p["chief_nm"], "sensor or chief line mismatch")
    f0, tolerance = Decimal(str(p["f0_mm"])), p["efl_relative_tolerance"]
    efl_gate = "UNKNOWN" if tolerance is None else (
        "PASS" if abs(Decimal(str(efl)) - f0) <= f0 * Decimal(str(tolerance)) else "FAIL")
    gates = {"efl": efl_gate,
             "f_number": "PASS" if p["f_number"][0] <= fno <= p["f_number"][1] else "FAIL"}
    area = payload["incident_area_mm2"]
    require(positive(area), "one incident reference area required")
    irradiances = [_spectrum(row, p, area) for row in rows]
    require(positive(irradiances[0]), "the assembly needs a positive axis reference")
    readings: dict[str, float] = {}
    diagnostics = []
    for f, row, irradiance in zip(spec["fields"], rows, irradiances, strict=True):
        key = f["id"]
        chief = row["chief_uv_mm"]
        require(_vector(chief, 2) and _match(row["direction"], f["direction"])
                and len(row["basis_uv"]) == 2 and all(_match(a, b) for a, b in zip(row["basis_uv"], f["basis_uv"])),
                "field direction, chief ray or axis orientation mismatch", field=key)
        point = [z + chief[0] * u + chief[1] * v for z, u, v in zip(plane["origin_mm"], plane["u"], plane["v"])]
        require(_match(row["point_xyz_mm"], point), "measurement off the common sensor or chief ray", field=key)
        if "aperture" in plane:
            gates[key + "/active_area"] = "PASS" if inside_aperture(plane["aperture"], chief) else "FAIL"
        ideal = efl * math.tan(f["theta_rad"])
        error = [x - x0 - ideal * a for x, x0, a in zip(chief, rows[0]["chief_uv_mm"], f["basis_uv"][0])]
        distortion = math.hypot(*error) / ideal if ideal else 0.0
        ratio = irradiance / irradiances[0]
        require(_close(row["relative_illumination"], ratio) and row["relative_illumination"] >= 0
                and _close(row["distortion"], distortion) and row["distortion"] >= 0,
                "illumination or vector distortion mismatch", field=key)
        diagnostics.append({"id": key, "error_uv_mm": error, "irradiance_sr": irradiance})
        readings[key + "/illumination"] = row["relative_illumination"]
        gates[key + "/illumination"] = _limit(row["relative_illumination"], p["min_illumination"])
        gates[key + "/distortion"] = _limit(row["distortion"], p["max_distortion"], maximum=True)
        for axis, value in zip(f["axes"], row["mtf"], strict=True):
            name = key + "/" + axis
            readings[name] = value
            gates[name + "/mtf"] = _limit(value, p["base_min_mtf"])
    limiting = min((k for k in readings if not k.endswith("/illumination")), key=readings.__getitem__)
    return {"gates": gates, "readings": readings, "limiting": limiting, "min_mtf": readings[limiting],
            "diagnostics": diagnostics, "target_mtf": _limit(readings[limiting], p["target_min_mtf"])}


def _surfaces(project: dict) -> set[str]:
    from .prescription import layout

    result: set[str] = set()
    for component, model in layout(project)[0]:
        name = component["instance_id"]
        if model["model_kind"] == "APERTURE_STOP":
            result.update((name, name + "/stop"))
        else:
            result.update(name + "/" + surface["surface_id"] for surface in model["surfaces"])
    return result


def consume(sample: dict, raw: dict) -> dict:
    """Check a producer result by value, without the producer's Python classes."""
    guard_delivery("consume")
    requests.validate_request(sample)
    labels = sample["labels"]
    spec = labels["imaging"]
    lock = aggregate.focus_lock(sample["sample_id"], spec["assembly_sha256"], {"name": "infinity", "distance_mm": None},
                                spec["shift_mm"], request_hash=sample["request_hash"])
    require(spec["api"] == API and spec["model"] == MODEL and spec["units"] == UNITS and labels["focus_lock"] == lock
            and spec["sample_id"] == sample["sample_id"] and labels[requests.EVALUATION_LABEL] == wc.canonical_digest(spec)
            and wc.canonical_digest(sample["project"]) == spec["project_sha256"], "measurement request changed")
    p = check_profile(spec["profile"])
    if spec["batch"] is None:
        require(spec["unit"] is None and spec["sample_id"] == "nominal" and spec["shift_mm"] == 0,
                "invalid nominal sensor or sample")
    else:
        verify_table(p, spec["batch"])
        require(sample_id(spec["batch"], spec["unit"]) == spec["sample_id"], "sample address differs")
    radii = sorted({f["r"] for f in spec["fields"]}) if spec["quick"] else p["field_radii"]
    plane, directions = _coordinates(sample["project"], {**p, "field_radii": radii})
    require(spec["sensor"] == plane and spec["fields"] == directions and radii and radii[0] == 0 and radii[-1] <= 1
            and spec["pupil_samples"] in (p["pupil_samples"][:1] if spec["quick"] else p["pupil_samples"])
            and spec["producer"] == producer(**spec["producer"]), "request coordinates, model or sampling differ")
    try:
        require(isinstance(raw, dict) and raw["request_hash"] == sample["request_hash"]
                and raw["api"] == API and raw["producer"] == spec["producer"] and raw["model"] == MODEL
                and raw["units"] == UNITS and raw["pupil_samples"] == spec["pupil_samples"],
                "producer or request mismatch")
        status = raw["status"]
        require(status in STATUS and finite(raw["seconds"]) and raw["seconds"] >= 0, "status and elapsed time required")
        facts: dict = {}
        if status == "MEASURED":
            for row in raw["fields"]:
                require(isinstance(row["lost_rays"], dict) and
                        all(reason in LOST and type(n) is int and n >= 0 for reason, n in row["lost_rays"].items()),
                        "unresolved lost rays cannot produce a measured result")
                require(all(_match(c["origin_uv_mm"], [0, 0]) for c in row["lines"]),
                        "line recentered off the common origin")
            facts = _quantities(spec, raw)
        else:
            require(isinstance(raw["reason"], str) and raw["reason"], "missing failure diagnostics")
            if status == "OBSTRUCTED":
                proof = raw["proof"]
                require(proof["kind"] == "INDEPENDENT_PHYSICAL_VETO" and proof["surface"] in _surfaces(sample["project"])
                        and proof["field"] in {f["id"] for f in spec["fields"]}
                        and isinstance(proof["evidence"], str) and proof["evidence"].strip(),
                        "a sampling dropout is not a proven physical veto")
    except (IndexError, KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise wc.WorkflowError("IMAGING_INVALID", f"incomplete or invalid measurement: {exc}") from exc
    return {"status": status, "samples": spec["pupil_samples"], "raw": raw, "focus_lock": lock,
            "receipt_sha256": wc.canonical_digest(raw), **facts}


def compare_levels(before: dict, after: dict, profile: dict) -> dict:
    """Check each reading and each decision, including shifts of the limiting direction."""
    readings, previous = after["readings"], before["readings"]
    require(readings.keys() == previous.keys() and before["gates"].keys() == after["gates"].keys(),
            "different readings between sampling levels")
    differences = {}
    violations = []
    for name, value in readings.items():
        key = "illumination_tolerance" if name.endswith("/illumination") else "mtf_tolerance"
        delta = abs(Decimal(str(value)) - Decimal(str(previous[name])))
        differences[name] = float(delta)
        if delta > Decimal(str(profile[key])):
            violations.append(name)
    flips = [name for name, gate in after["gates"].items() if gate != before["gates"][name]]
    if before["target_mtf"] != after["target_mtf"]:
        flips.append("target_mtf")
    return {"from": before["samples"], "to": after["samples"], "differences": differences, "exceeded": violations,
            "flips": flips, "converged": not (violations or flips)}


def evaluate(assembly: dict, shift_mm: float, source: dict, measure: Callable[[dict], dict]) -> dict:
    """Evaluate every direction at one fixed sensor position, refining unresolved adjacent pairs."""
    guard_delivery("evaluate")
    p = assembly["profile"]
    first = request(assembly, shift_mm, p["pupil_samples"][0], source)
    mechanical = geometry(first["project"], p, order=assembly["order"])
    gates = dict(mechanical["gates"])
    levels: list[dict] = []
    comparisons: list[dict] = []
    result = {"schema": POSITION, "profile_sha256": assembly["profile_sha256"], "ordinals": assembly["ordinals"],
              "batch": assembly["batch"], "unit": assembly["unit"],
              "key": assembly["key"], "catalog": assembly["catalog"],
              "sample_id": assembly["sample_id"], "assembly_sha256": assembly["assembly_sha256"],
              "shift_mm": shift_mm, "producer": source, "geometry": mechanical, "gates": gates,
              "ttl_mm": mechanical["ttl_mm"], "rear_mm": mechanical["rear_mm"],
              "levels": levels, "comparisons": comparisons, "min_mtf": None, "limiting": None}

    def finish(status: str, reason: str | None) -> dict:
        other = {k: g for k, g in gates.items() if not k.endswith("/mtf")}
        row = {**result, "status": status, "outcome": joint(gates), "admissible": joint(other), "reason": reason}
        return {**row, "position_sha256": wc.canonical_digest(row)}

    if mechanical["outcome"] == "FAIL":
        return finish("PHYSICAL_VETO", next(k for k, v in gates.items() if v == "FAIL"))
    for i, density in enumerate(p["pupil_samples"]):
        sample = request(assembly, shift_mm, density, source) if i else first
        try:
            raw = measure(sample)
        except (RuntimeError, OSError) as exc:
            gates["execution"] = "UNKNOWN"
            result["failed_request"] = sample["request_hash"]
            # Use the same portable categories on replay, including for platform-specific subclasses.
            category = next(kind for kind in (TimeoutError, OSError, RuntimeError) if isinstance(exc, kind))
            return finish("EXECUTION_ERROR", category.__name__)
        level = consume(sample, raw)
        levels.append(level)
        if level["status"] == "OBSTRUCTED":
            gates["transmission"] = "FAIL"
            return finish("PHYSICAL_VETO", raw["reason"])
        if level["status"] in ("UNSUPPORTED", "EXECUTION_ERROR"):
            gates["measurement"] = "UNKNOWN"
            return finish(level["status"], raw["reason"])
        if i and level["status"] == levels[-2]["status"] == "MEASURED":
            comparisons.append(compare_levels(levels[-2], level, p))
            if comparisons[-1]["converged"]:
                gates.update(level["gates"])
                result.update(min_mtf=level["min_mtf"], limiting=level["limiting"])
                reason = next((k for k, v in gates.items() if v == "FAIL"), None)
                if not reason:
                    reason = next((k for k, v in gates.items() if v == "UNKNOWN"), None)
                return finish("CONVERGED", reason)
    gates["convergence"] = "UNKNOWN"
    return finish("UNKNOWN", levels[-1]["raw"].get("reason", "PUPIL_REFINEMENT_UNRESOLVED"))
