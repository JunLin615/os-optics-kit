"""Versioned consumer contract for common-plane diffraction measurements.

The producer traces rays, integrates pupils and forms the transfer. Kit checks the serialized
coordinates, normalization and reported quantities before applying the supplied task gates.
"""
from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from decimal import Decimal
import math
import re
from typing import Any

from ... import geometry3d as geo, workflow_common as wc
from ...design_scope import guard_delivery
from ...field_geometry import inside_aperture
from .. import aggregate, requests
from .assemblies import centered, sample_id, shifted, verify_assembly, verify_table
from .geometry import geometry, joint, verdict
from .profile import LIMITS, check_profile, fields, finite, needs, positive, require, unchecked, with_settings

API = "os-optics-kit.common-plane.v1"
POSITION = "os-optics-kit.imaging-position.v1"
MODEL = {"otf": "TRANSMITTED_DC_COMPLEX_V1", "pixel_response": "NONE", "reference": "COMMON_SENSOR",
         "irradiance": "PROJECTED_VISIBLE_PUPIL", "radiance": "UNIFORM", "object": "INFINITY"}
UNITS = {"length": "mm", "wavelength": "nm_vacuum", "frequency": "cycles/mm", "field": "rad",
         "azimuth": "deg", "temperature": "degC", "irradiance_per_radiance": "sr",
         "dc": "transmitted/incident", "mtf": "1", "distortion": "1", "relative_illumination": "1"}
LOST = ("clipped", "occulted", "missed", "reflected", "absorbed", "total_internal_reflection", "turned_back")
STATUS = ("MEASURED", "UNSUPPORTED", "OBSTRUCTED", "UNKNOWN", "EXECUTION_ERROR")
#: At a frequency near zero, a sum over pupil samples can give a color a modulus slightly above 1. Up to this limit the excess
#: is far below the sampling error of a usual density, and the MTF is stated as 1. A larger one is no reading.
UNIT_MODULUS = 1 + 1e-4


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


def _model(profile: dict) -> dict:
    """The declared physics. Losses are named only when the profile chooses them."""
    return {**MODEL, **({"losses": profile["losses"]} if "losses" in profile else {})}


def _first_order(project: dict, profile: dict) -> dict:
    """The system that defines focal length and F-number. Absent, both are measured on the assembly as built."""
    if profile.get("first_order", "as_built") == "as_built":
        return {}
    return {"first_order": {"definition": "CENTERED_AXIAL", "project": centered(project)}}


def request(assembly: dict, shift_mm: float, samples: int, source: dict, *, quick: list[float] | None = None,
            settings: dict | None = None) -> dict:
    """One measurement at any pupil density. Its hash covers the native input and every measurement setting.

    ``settings`` replaces sampling fields of the profile for this call. ``quick`` marks a reading of selected field radii
    that never enters an acceptance decision."""
    guard_delivery("request")
    verify_assembly(assembly)
    p = assembly["profile"]
    chosen = with_settings(p, settings)
    require(finite(shift_mm), "invalid sensor shift")
    # The same rounded endpoint as focus.offsets
    require("half_stroke_um" not in p or abs(shift_mm) <= float(Decimal(str(p["half_stroke_um"])) / 1000),
            "actuator outside travel")
    shift_mm = float(shift_mm) if shift_mm else 0.0
    require(type(samples) is int and samples > 0, "pupil density must be a positive integer")
    require(source == producer(**source), "invalid producer")
    project = shifted(assembly, shift_mm)
    if quick is not None:
        require(isinstance(quick, list) and quick
                and all(finite(v) and 0 <= v <= 1 for v in quick) and sorted(set(quick)) == quick and quick[0] == 0,
                "quick reads use ordered radii from the axis")
        quick = [float(v) if v else 0.0 for v in quick]  # equal radii must give one request hash
        chosen = {**chosen, "field_radii": quick}
    sensor, directions = _coordinates(project, chosen)
    spec = {"api": API, "model": _model(p), "units": UNITS.copy(), "producer": source, "prescription": assembly["key"],
            "project_sha256": wc.canonical_digest(project), "catalog": assembly["catalog"],
            "profile": p, "batch": assembly["batch"], "unit": assembly["unit"], "sample_id": assembly["sample_id"],
            "assembly_sha256": assembly["assembly_sha256"], "sensor": sensor, "fields": directions,
            "pupil_samples": samples, "shift_mm": shift_mm, "quick": quick is not None,
            **({"settings": settings} if settings is not None else {}), **_first_order(project, p)}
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


def _spectrum(row: dict, p: dict, area: float | None) -> float:
    """Verify normalization of the reported complex contributions. No propagation or pupil model here.

    A producer that states ``area``, one incident reference for every color, field and density, also gives each color's
    transmitted area. ``dc`` is their ratio. Dividing by a color's own clear area would hide clipping that differs
    between colors.
    """
    lines, colours = row["lines"], list(zip(p["wavelengths_nm"], p["incident_weights"], strict=True))
    # A color without incident light adds nothing to any sum, so a producer can leave it out.
    lit = [(nm, w) for nm, w in colours if w]
    if isinstance(lines, list) and len(lines) == len(lit):
        colours = lit
    require(isinstance(lines, list) and [c["wavelength_nm"] for c in lines] == [nm for nm, _ in colours],
            "missing or reordered wavelengths")
    weights = [w for _, w in colours]
    for c in lines:
        # Passive transmission cannot exceed incident power. A full visible hemisphere projects to pi sr.
        require(finite(c["dc"]) and 0 <= c["dc"] <= 1 + 1e-10
                and finite(c["projected_sr"]) and 0 <= c["projected_sr"] <= math.pi + 1e-10,
                "expected passive per-unit incident DC and projected spectral irradiance")
        require(area is None and "transmitted_mm2" not in c or area is not None and
                finite(c["transmitted_mm2"]) and _close(c["transmitted_mm2"], c["dc"] * area),
                "DC differs from the transmitted area over the common incident area", field=row["id"])
        if c["dc"] == 0 and c["otf"] is None:
            continue
        require(isinstance(c["otf"], list) and len(c["otf"]) == 2 and
                all(_vector(h, 2) and math.hypot(*h) <= UNIT_MODULUS for h in c["otf"]),
                "two unit-DC complex transfers in one frame required")
    flux = [w * line["dc"] for w, line in zip(weights, lines, strict=True)]
    total = math.fsum(flux)
    require(positive(total), "zero combined DC cannot be a measurement")
    require(_vector(row["mtf"], 2), "both MTF axes required")
    for i, mtf in enumerate(row["mtf"]):
        expected = min(1.0, abs(sum(d * complex(*c["otf"][i]) for d, c in zip(flux, lines, strict=True) if d) / total))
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
    require(positive(efl), "provide the measured effective focal length")
    # Null for a lens whose stop does not set the beam. Nothing but its own limit uses this number.
    require(positive(fno) or fno is None and "f_number" not in p, "provide the measured F-number for its limit")
    require(payload["sensor"] == plane and payload["chief_nm"] == p["chief_nm"], "sensor or chief line mismatch")
    gates: dict[str, str] = {}
    if "efl_relative_tolerance" in p:
        f0, tolerance = Decimal(str(p["f0_mm"])), p["efl_relative_tolerance"]
        gates["efl"] = "UNKNOWN" if tolerance is None else (
            "PASS" if abs(Decimal(str(efl)) - f0) <= f0 * Decimal(str(tolerance)) else "FAIL")
    if "f_number" in p:
        gates["f_number"] = "PASS" if p["f_number"][0] <= fno <= p["f_number"][1] else "FAIL"
    area = payload.get("incident_area_mm2")
    require(area is None or positive(area), "the incident reference area must be positive")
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
        if "min_illumination" in p:
            gates[key + "/illumination"] = _limit(row["relative_illumination"], p["min_illumination"])
        if "max_distortion" in p:
            gates[key + "/distortion"] = _limit(row["distortion"], p["max_distortion"], maximum=True)
        for axis, value in zip(f["axes"], row["mtf"], strict=True):
            name = key + "/" + axis
            readings[name] = value
            if "base_min_mtf" in p:
                gates[name + "/mtf"] = _limit(value, p["base_min_mtf"])
    limiting = min((k for k in readings if not k.endswith("/illumination")), key=readings.__getitem__)
    return {"gates": gates, "readings": readings, "limiting": limiting, "min_mtf": readings[limiting],
            "diagnostics": diagnostics,
            "target_mtf": _limit(readings[limiting], p["target_min_mtf"]) if "target_min_mtf" in p else None}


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
    p = check_profile(spec["profile"])
    require(spec["api"] == API and spec["model"] == _model(p) and spec["units"] == UNITS and labels["focus_lock"] == lock
            and spec["sample_id"] == sample["sample_id"] and labels[requests.EVALUATION_LABEL] == wc.canonical_digest(spec)
            and wc.canonical_digest(sample["project"]) == spec["project_sha256"], "measurement request changed")
    if spec["batch"] is None:
        require(spec["unit"] is None and spec["sample_id"] == "nominal", "invalid nominal sample")
    else:
        verify_table(p, spec["batch"])
        require(sample_id(spec["batch"], spec["unit"]) == spec["sample_id"], "sample address differs")
    chosen = with_settings(p, spec.get("settings"))
    if spec["quick"]:
        chosen = {**chosen, "field_radii": sorted({f["r"] for f in spec["fields"]})}
    radii = chosen["field_radii"]
    plane, directions = _coordinates(sample["project"], chosen)
    first_order = _first_order(sample["project"], p)
    require(spec["sensor"] == plane and spec["fields"] == directions and radii and radii[0] == 0 and radii[-1] <= 1
            and type(spec["pupil_samples"]) is int and spec["pupil_samples"] > 0
            and spec.get("first_order") == first_order.get("first_order")
            and spec["producer"] == producer(**spec["producer"]), "request coordinates, model or sampling differ")
    try:
        require(isinstance(raw, dict) and raw["request_hash"] == sample["request_hash"]
                and raw["api"] == API and raw["producer"] == spec["producer"] and raw["model"] == spec["model"]
                and raw["units"] == UNITS and raw["pupil_samples"] == spec["pupil_samples"],
                "producer or request mismatch")
        status = raw["status"]
        require(status in STATUS and finite(raw["seconds"]) and raw["seconds"] >= 0, "status and elapsed time required")
        facts: dict = {}
        if status == "MEASURED":
            require("first_order" not in spec or raw["first_order"] == spec["first_order"]["definition"],
                    "focal length and F-number follow another definition")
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


def compare_levels(before: dict, after: dict, tolerances: dict) -> dict:
    """Check each reading and each decision, including shifts of the limiting direction.

    ``tolerances`` is a profile or a mapping with ``mtf_tolerance`` and ``illumination_tolerance``."""
    readings, previous = after["readings"], before["readings"]
    require(readings.keys() == previous.keys() and before["gates"].keys() == after["gates"].keys(),
            "different readings between sampling levels")
    differences = {}
    violations = []
    for name, value in readings.items():
        key = "illumination_tolerance" if name.endswith("/illumination") else "mtf_tolerance"
        delta = abs(Decimal(str(value)) - Decimal(str(previous[name])))
        differences[name] = float(delta)
        if delta > Decimal(str(tolerances[key])):
            violations.append(name)
    flips = [name for name, gate in after["gates"].items() if gate != before["gates"][name]]
    if before["target_mtf"] != after["target_mtf"]:
        flips.append("target_mtf")
    return {"from": before["samples"], "to": after["samples"], "differences": differences, "exceeded": violations,
            "flips": flips, "converged": not (violations or flips)}


def evaluate(assembly: dict, shift_mm: float, source: dict, measure: Callable[[dict], dict], *,
             settings: dict | None = None) -> dict:
    """Evaluate every direction at one fixed sensor position.

    With one pupil density the reading is final and its status is MEASURED, with convergence recorded as NOT_CHECKED.
    With several, adjacent densities are compared and only an agreeing pair gives CONVERGED. ``adaptive`` refinement stops
    at the first such pair. ``all`` measures every density and decides on the last pair.
    """
    return evaluate_together(assembly, [shift_mm], source, lambda samples: [measure(samples[0])], settings=settings)[0]


def evaluate_together(assembly: dict, shifts_mm: Sequence[float], source: dict, measure: Callable[[list[dict]], list[dict]],
                      *, settings: dict | None = None) -> list[dict]:
    """``evaluate`` at several sensor positions, with one call of ``measure`` per pupil density for all that still need it.

    The requests of a call differ only in their sensor position. ``measure`` returns their receipts in the same order."""
    guard_delivery("evaluate")
    steps = [_evaluation(assembly, shift, source, settings) for shift in shifts_mm]
    rows: list[dict] = [{} for _ in steps]
    answers: dict[int, Any] = dict.fromkeys(range(len(steps)))
    while answers:
        asked = {}
        for i, answer in answers.items():
            try:
                asked[i] = steps[i].throw(answer) if isinstance(answer, Exception) else steps[i].send(answer)
            except StopIteration as decided:
                rows[i] = decided.value
        answers = dict(zip(asked, _receipts(list(asked.values()), measure), strict=True))
    return rows


def _receipts(samples: list[dict], measure: Callable[[list[dict]], list[dict]]) -> list:
    """The receipts, or the failure of each request that fails on its own."""
    if not samples:
        return []
    try:
        return measure(samples)
    except (RuntimeError, OSError) as exc:
        return [exc] if len(samples) == 1 else [_receipts([sample], measure)[0] for sample in samples]


def _evaluation(assembly: dict, shift_mm: float, source: dict, settings: dict | None) -> Generator[dict, Any, dict]:
    """One position. Yields each request it needs, takes its receipt or its failure, and returns the record."""
    p = assembly["profile"]
    chosen = with_settings(p, settings)
    densities = chosen["pupil_samples"]
    fixed = unchecked(chosen)
    if not fixed:
        needs(chosen, "a comparison of pupil densities", "mtf_tolerance", "illumination_tolerance")
    inspect_all = chosen.get("refinement") == "all"
    first = request(assembly, shift_mm, densities[0], source, settings=settings)
    shift_mm = first["labels"]["imaging"]["shift_mm"]  # equal numbers give one record
    made = assembly["unit"] is not None
    mechanical = geometry(first["project"], p, order=assembly["order"], made=made)
    gates = dict(mechanical["gates"])
    levels: list[dict] = []
    comparisons: list[dict] = []
    # Absent limits were not applied. An outcome speaks only for the limits the profile declares.
    unlimited = sorted(LIMITS - p.keys())
    result = {"schema": POSITION, "profile_sha256": assembly["profile_sha256"], "ordinals": assembly["ordinals"],
              "batch": assembly["batch"], "unit": assembly["unit"],
              "key": assembly["key"], "catalog": assembly["catalog"],
              "sample_id": assembly["sample_id"], "assembly_sha256": assembly["assembly_sha256"],
              "shift_mm": shift_mm, "producer": source, "geometry": mechanical, "gates": gates,
              "ttl_mm": mechanical["ttl_mm"], "rear_mm": mechanical["rear_mm"],
              "levels": levels, "comparisons": comparisons, "min_mtf": None, "limiting": None,
              **({"settings": settings} if settings is not None else {}), **fixed,
              **({"limits_not_declared": unlimited} if unlimited else {})}

    def finish(status: str, reason: str | None) -> dict:
        other = {k: g for k, g in gates.items() if not k.endswith("/mtf")}
        row = {**result, "status": status, "outcome": verdict(gates, p, made=made),
               "admissible": joint(other), "reason": reason}
        return {**row, "position_sha256": wc.canonical_digest(row)}

    def accept(status: str, level: dict) -> dict:
        gates.update(level["gates"])
        result.update(min_mtf=level["min_mtf"], limiting=level["limiting"])
        reason = next((k for k, v in gates.items() if v == "FAIL"), None)
        return finish(status, reason or next((k for k, v in gates.items() if v == "UNKNOWN"), None))

    if mechanical["outcome"] == "FAIL":
        return finish("PHYSICAL_VETO", next(k for k, v in gates.items() if v == "FAIL"))
    for i, density in enumerate(densities):
        sample = request(assembly, shift_mm, density, source, settings=settings) if i else first
        try:
            raw = yield sample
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
        if fixed and level["status"] == "MEASURED":
            return accept("MEASURED", level)
        if i and level["status"] == levels[-2]["status"] == "MEASURED":
            comparisons.append(compare_levels(levels[-2], level, chosen))
            if comparisons[-1]["converged"] and (not inspect_all or density == densities[-1]):
                return accept("CONVERGED", level)
    gates["measurement" if fixed else "convergence"] = "UNKNOWN"
    return finish("UNKNOWN", levels[-1]["raw"].get("reason", "PUPIL_REFINEMENT_UNRESOLVED"))
