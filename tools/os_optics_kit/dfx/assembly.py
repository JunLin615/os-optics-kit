"""One explicit focus command on an actual (possibly perturbed) Project, without fitting or sampling.

The Project given to check_pose is before the command. Seats follow their component's commanded displacement,
independently of its manufacturing errors. Positive travel translates the moving group along design +Z.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from fractions import Fraction
from itertools import combinations
from typing import Any

from .. import workflow_common as wc
from ..cad import lens_source
from ..cad.lens_model import ElementProblem
from . import dfa, dfm, evaluate, sections
from . import profile as pf
from . import surface_metrics as sm
from .interval import sqrt
from .model import Measurement
from .sections import enclosure, mm

_ROOT = {"project_hash", "travel_mm", "moving", "pairs", "gap_allowance_mm", "rims", "seats", "hood"}
_SEAT = {"inner_radius_mm", "outer_radius_mm", "width_mm", "z_mm", "bond_width_mm"}
_HOOD = {"parts", "bore_radius_mm", "opening_radius_mm", "lip_z_mm"}
_RIM = {"outer_radius_mm", "shoulder_radius_mm", "bevel_width_mm", "bevel_slope"}


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise wc.WorkflowError("ASSEMBLY_INVALID", message)


def _number(value: Any, name: str, *, minimum: float | None = None) -> float:
    try:
        finite = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        finite = False
    _require(finite, f"{name} must be a finite number")
    if minimum is not None:
        _require(value >= minimum, f"{name} must be at least {minimum}")
    return float(value)


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    _require(isinstance(value, Mapping) and all(isinstance(k, str) and k.strip() for k in value),
             f"{path} must be an object with non-empty keys")
    return value


def _fields(value: Any, path: str, required: set[str], allowed: set[str]) -> None:
    entry = _mapping(value, path)
    _require(required <= entry.keys(), f"{path} requires {sorted(required)}")
    _require(entry.keys() <= allowed, f"{path} has unknown fields {sorted(entry.keys() - allowed)}")


def _ids(value: Any, path: str) -> None:
    _require(isinstance(value, list) and bool(value) and all(isinstance(i, str) and i.strip() for i in value)
             and len(set(value)) == len(value), f"{path} must list distinct component IDs")


def _subjects(assembly: Mapping[str, Any]) -> set[str]:
    return ({i for pair in assembly.get("pairs", []) for i in pair} | set(assembly.get("seats", {}))
            | set(assembly.get("rims", {})) | set(assembly.get("hood", {}).get("parts", [])))


def validate_assembly(assembly: Mapping[str, Any], *, nominal_project: Mapping[str, Any] | None = None) -> None:
    """Validate process inputs before a study. Bind the fixture to the original Project, before tolerances."""

    _fields(assembly, "assembly", {"project_hash", "travel_mm", "moving"}, _ROOT)
    digest = assembly["project_hash"]
    _require(isinstance(digest, str) and bool(re.fullmatch("[0-9a-f]{64}", digest)),
             "project_hash must be the Engine's Project content hash")
    travel = assembly["travel_mm"]
    _require(isinstance(travel, list) and len(travel) == 2
             and _number(travel[0], "travel_mm[0]") <= _number(travel[1], "travel_mm[1]"),
             "travel_mm must be [minimum, maximum] in mm")
    _ids(assembly["moving"], "moving")
    pairs = assembly.get("pairs", [])
    _require(isinstance(pairs, list), "pairs must be a list of ordered component pairs")
    seen: set[frozenset[str]] = set()
    for pair in pairs:
        _ids(pair, "pair")
        _require(len(pair) == 2 and frozenset(pair) not in seen, "give each ordered pair exactly once")
        seen.add(frozenset(pair))
    if "gap_allowance_mm" in assembly:
        _require(bool(pairs), "gap_allowance_mm requires pairs")
        _number(assembly["gap_allowance_mm"], "gap_allowance_mm", minimum=0)
    for key, faces in _mapping(assembly.get("rims", {}), "rims").items():
        _require(bool(_mapping(faces, f"rims.{key}")), "each rim entry needs at least one surface")
        for sid, spec in faces.items():
            name = f"rims.{key}.{sid}"
            _fields(spec, name, {"outer_radius_mm"}, _RIM)
            for field in spec:
                _number(spec[field], f"{name}.{field}", minimum=0)
            _require(spec["outer_radius_mm"] > spec.get("bevel_width_mm", 0) and spec.get("bevel_slope", 1) > 0,
                     f"{name} needs a positive bevel slope and an outer radius exceeding the bevel width")
    for key, seat in _mapping(assembly.get("seats", {}), "seats").items():
        name = f"seats.{key}"
        _fields(seat, name, _SEAT, _SEAT | {"front_allowance_mm", "back_allowance_mm", "radial_allowance_mm"})
        for field in seat:
            _number(seat[field], f"{name}.{field}", minimum=None if field == "z_mm" else 0)
        _require(0 < seat["inner_radius_mm"] < seat["outer_radius_mm"]
                 and 0 < seat["bond_width_mm"] <= seat["width_mm"],
                 f"{name} needs ordered positive radii and 0 < bond_width_mm <= width_mm")
    if "hood" in assembly:
        hood = assembly["hood"]
        _fields(hood, "hood", _HOOD, _HOOD | {"slope", "moving", "radial_allowance_mm", "axial_allowance_mm"})
        _ids(hood["parts"], "hood.parts")
        for field in set(hood) - {"parts", "moving"}:
            _number(hood[field], f"hood.{field}", minimum=None if field in {"lip_z_mm", "slope"} else 0)
        _require(hood["opening_radius_mm"] < hood["bore_radius_mm"]
                 and isinstance(hood.get("moving", False), bool), "invalid hood radii or movement")
    subjects = _subjects(assembly)
    _require(bool(subjects), "specify at least one pair, seat, rim or hood")
    if nominal_project is not None:
        actual = dfa.project_hash(nominal_project)
        if actual != digest:
            raise wc.WorkflowError("ASSEMBLY_PROJECT_MISMATCH", "the assembly belongs to another nominal Project",
                                   expected=digest, actual=actual)
        ids = {c["instance_id"] for c in nominal_project["components"]}
        unknown = (subjects | set(assembly["moving"])) - ids
        _require(not unknown, f"unknown component IDs {sorted(unknown)}")


def _outcome(rows: list[dict]) -> str:
    return dfa.pose_outcome([row["outcome"] for row in rows])


def _minimum_gap(rows: list[dict], count: int) -> dict[str, Any]:
    """The least attained gap and the independent global lower bound can belong to different pairs."""

    gaps = [r for r in rows if r["kind"] == "AIR_GAP"]
    upper = min((r for r in gaps if r.get("value_mm") is not None), key=lambda r: r["value_mm"], default=None)
    bounded = count > 0 and len(gaps) == count and all(r.get("lower_mm") is not None for r in gaps)
    lower = min(gaps, key=lambda r: r["lower_mm"]) if bounded else None
    result = {"value_mm": upper["value_mm"] if upper else None, "pair": upper["subject"] if upper else None,
              "r_mm": upper.get("r_mm") if upper else None, "faces": upper.get("faces") if upper else None,
              "lower_mm": lower["lower_mm"] if lower else None, "bound_pair": lower["subject"] if lower else None,
              "tight": bounded and all(r.get("tight") for r in gaps), "pairs": count}
    return {**result, "outcome": dfa.clearance_outcome(result)}


def _engine_row(report: Any, kind: str) -> dict:
    data = report.as_dict()
    uncertain = any(issue["code"] == dfa.UNDETERMINED for issue in data["issues"])
    outcome = "FAIL" if not report.valid else "UNKNOWN" if uncertain else "PASS"
    return {"kind": kind, "outcome": outcome, "issues": data["issues"], "elements": data["elements"],
            "pairs_checked": data["pairs_checked"]}


def _inspect(document: dict, assembly: Mapping[str, Any], rows: list[dict]) -> dict[str, sections.Section]:
    """Read the same lowered Project as CAD. Keep the nominal Engine refusal even with explicit rims."""

    from os_optics import optical_solids as solids

    project, lowered, catalog = lens_source._lower(document, None)
    placed, _ = solids.placed_elements(lowered.elements, {c.instance_id: c.nominal_pose for c in project.components})
    inspect: Any = solids.inspect_lowered  # optional rims argument on Engines with RimSpec
    rows.append(_engine_row(inspect(lowered, project), "ENGINE_SOLIDS"))
    requested = assembly.get("rims", {})
    rims: dict[tuple[str, None], dict] = {}
    unavailable: set[str] = set()
    with_rims = getattr(solids, "with_rims", None)
    if requested:
        rim_spec = getattr(solids, "RimSpec", None)
        if rim_spec is None or with_rims is None:
            unavailable.update(requested)
            rows.append({"kind": "ENGINE_RIMS", "outcome": "UNKNOWN", "reason": "RIM_INSPECTION_UNAVAILABLE",
                         "subjects": sorted(requested)})
        else:
            try:
                rims = {(key, None): {sid: rim_spec(**spec) for sid, spec in faces.items()}
                        for key, faces in requested.items()}
                rows.append(_engine_row(inspect(lowered, project, rims=rims), "ENGINE_RIMS"))
            except ValueError as exc:
                unavailable.update(requested)
                rows.append({"kind": "ENGINE_RIMS", "outcome": "UNKNOWN", "reason": "RIM_UNRESOLVED",
                             "message": str(exc), "subjects": sorted(requested)})
    index = lens_source._Index(document, project, lowered, catalog)
    builder = lens_source._Builder(index)
    by_id = {p.element.instance_id: p for p in placed if p.member_id is None}
    result = {}
    for key in sorted(_subjects(assembly) - unavailable):
        part = builder.build(key) if key in index.glass and key not in index.ambiguous else None
        if isinstance(part, ElementProblem):
            rows.append({"kind": "SECTION", "subject": key, "outcome": "UNKNOWN", "reason": part.code,
                         "details": part.as_dict()})
            continue
        if part is None or key not in by_id or not part.rotational or part.glass_index is not None:
            rows.append({"kind": "SECTION", "subject": key, "outcome": "UNKNOWN", "reason": "ROUND_SINGLET_REQUIRED"})
            continue
        item = by_id[key]
        body = solids.body_of(item.element, design_geometry=item.design_geometry)
        if len(body.surfaces) != 2 or len(body.pieces) != 1:
            rows.append({"kind": "SECTION", "subject": key, "outcome": "UNKNOWN", "reason": "ROUND_SINGLET_REQUIRED"})
            continue
        if key in requested and with_rims is not None:
            body = with_rims(body, rims[key, None])
        # Inspect the posed Project above, but measure sections relative to each lens's Z origin. Adding
        # the same command to two world coordinates before subtracting can change a zero gap's sign.
        placed_body = solids.PlacedBody(body, (*item.position_mm[:2], 0.0), item.quaternion_wxyz)
        result[key] = sections.Section(part, placed_body)
    return result


def _margin(gap: Fraction, *, attained: bool = True) -> dict:
    return {"lower_mm": gap, "value_mm": gap if attained else None}


def _radial_margin(radius: Fraction, rim: dict, part: sections.Section) -> dict:
    if not part.axial:
        # A one-sided enclosure from the Engine must not shrink when read as a decimal.
        upper = rim["radial_upper_mm"]
        return _margin(radius - max(mm(upper), Fraction(upper)), attained=False)

    # An untilted circle reaches its own radius plus its decentre. Preserve rational distances
    # (including zero) exactly and bracket an irrational distance before subtracting allowances.
    x, y = part.placed.position_mm[:2]
    squared = mm(x) ** 2 + mm(y) ** 2
    root = Fraction(math.isqrt(squared.numerator), math.isqrt(squared.denominator))
    if root ** 2 == squared:
        low = high = mm(part.radius) + root
    else:
        offset = sqrt(enclosure(squared))
        low, high = mm(part.radius) + Fraction(offset.lo), mm(part.radius) + Fraction(offset.hi)
    rim["radial_upper_mm"] = enclosure(high).hi
    return {"lower_mm": radius - high, "value_mm": radius - low if rim["radial_exact"] else None}


def _translated(facts: dict, shift: Fraction) -> dict:
    """Round once, outwards, after combining the section evidence with all exact fixture terms."""

    result = dict(facts)
    if facts.get("lower_mm") is not None:
        result["lower_mm"] = enclosure(Fraction(facts["lower_mm"]) + shift).lo
    if facts.get("value_mm") is not None:
        result["value_mm"] = enclosure(Fraction(facts["value_mm"]) + shift).hi
    return result


class _Checks:
    """Compare actual and full-limit clearances separately. Only axial translations vary over the stroke."""

    def __init__(self, assembly: Mapping[str, Any], focus: float) -> None:
        self.assembly = assembly
        self.focus = mm(focus)
        self.origins: dict[str, Fraction] = {}
        self.travel = assembly["travel_mm"]
        self.rows: list[dict] = []
        self.limits: list[dict] = []

    @contextmanager
    def measuring(self, kind: str, subject: str | list[str]) -> Iterator[None]:
        """Preserve the other checks when one section cannot be enclosed."""

        try:
            yield
        except (sm.Unsupported, ValueError, ArithmeticError) as exc:
            row = {"kind": kind, "subject": subject, "outcome": "UNKNOWN", "reason": "UNRESOLVED_SECTION",
                   "message": str(exc)}
            self.rows.append(row)
            self.limits.append(row)

    def moving(self, key: str) -> int:
        return int(key in self.assembly["moving"])

    def origin(self, key: str, command: Fraction) -> Fraction:
        return self.origins[key] + self.moving(key) * command

    def add(self, kind: str, subject: str | list[str], facts: dict, *, rate: int = 0,
            offset: Fraction = Fraction(), allowance: float = 0.0, swept: dict | None = None) -> None:
        """Evaluate affine clearances from the same local evidence at both commands."""

        def at(data: dict, command: Fraction, deduction: float) -> dict:
            row = _translated(data, offset + rate * command - mm(deduction))
            if kind == "AIR_GAP" and isinstance(subject, list):
                first, second = (self.origin(key, command) for key in subject)
                if "points_mm" in data:
                    row["points_mm"] = [[x, y, float(base + Fraction(z))]
                                        for base, (x, y, z) in zip((first, second), data["points_mm"])]
                if "negative_max_z" in data:
                    row["negative_max_z"] = _translated(data["negative_max_z"], -first)
                    row["min_z"] = _translated(data["min_z"], second)
            return {"kind": kind, "subject": subject, **row, "outcome": dfa.clearance_outcome(row)}

        self.rows.append(at(facts, self.focus, 0))
        endpoint = self.travel[0 if rate > 0 else 1] if rate else None
        limit = at(facts if swept is None else swept, self.focus if endpoint is None else mm(endpoint), allowance)
        if endpoint is not None:
            limit["at_focus_mm"] = endpoint
        if "axial_allowance_mm" not in limit:
            limit["allowance_mm"] = allowance
        self.limits.append(limit)

    def seat(self, key: str, seat: dict, parts: dict[str, sections.Section]) -> None:
        """A finite metal ring and a centred adhesive band on the side of its intended lens."""

        z = mm(seat["z_mm"])
        half = mm(seat["width_mm"]) / 2
        inner, outer = seat["inner_radius_mm"], seat["outer_radius_mm"]
        if key in parts:
            part = parts[key]
            local = z - self.origins[key]
            rim = _rim_section(part, (enclosure(local - half).lo, enclosure(local + half).hi))
            front, back = rim["front_z_mm"], rim["back_z_mm"]
            if part.placed.axis[2] < 0:
                front, back = back, front
            # The band and its own lens move together. Only coordinates in the report need the command.
            world = self.origin(key, self.focus)
            for side in ("front", "back"):
                rim[f"{side}_z_mm"] = [float(world + mm(v)) for v in rim[f"{side}_z_mm"]]
                if (centre := rim.get(f"{side}_center_mm")) is not None:
                    centre[2] = float(world + mm(centre[2]))
            centre_z = local + world
            rim["axial_band_mm"] = [float(centre_z - half), float(centre_z + half)]
            if rim["radial_exact"]:
                # The band sent to the Engine encloses the exact band. Confirm actual occupancy before
                # treating a radial bound at an outward-rounded endpoint as a witness.
                rim["radial_exact"] = max(mm(front[0]), local - half) <= min(mm(back[1]), local + half)
            self.add("SEAT_RADIAL", key, {**_radial_margin(mm(inner), rim, part), "section": rim},
                     allowance=seat.get("radial_allowance_mm", 0.0))
            bond = mm(seat["bond_width_mm"]) / 2
            band = [float(centre_z - bond), float(centre_z + bond)]
            for side, value in (("front", local - bond - mm(front[1])), ("back", mm(back[0]) - local - bond)):
                self.add(f"BOND_{side.upper()}", key, {**_margin(value), "bond_band_mm": band},
                         allowance=seat.get(f"{side}_allowance_mm", 0.0))
        for other, lens in parts.items():
            if key == other:
                continue
            rate = self.moving(key) - self.moving(other)
            relative = z - self.origins[other]
            centre = relative + rate * self.focus
            low, high = sorted(relative + rate * mm(t) for t in self.travel)
            self.add("SEAT_TO_LENS", [key, other], lens.ring(inner, outer, centre - half, centre + half),
                     swept=lens.ring(inner, outer, low - half, high + half) if rate else None)

    def adjacent_seats(self, first: str, second: str) -> None:
        """Two coaxial annuli. Relative travel sweeps the signed centre spacing over one closed interval."""

        a, b = (self.assembly["seats"][k] for k in (first, second))
        radial = max(mm(a["inner_radius_mm"]) - mm(b["outer_radius_mm"]),
                     mm(b["inner_radius_mm"]) - mm(a["outer_radius_mm"]))
        half = (mm(a["width_mm"]) + mm(b["width_mm"])) / 2
        rate = self.moving(first) - self.moving(second)
        separation = mm(a["z_mm"]) - mm(b["z_mm"])
        low, high = sorted(separation + rate * mm(t) for t in self.travel)
        closest = max(Fraction(), low, -high)
        actual = max(radial, abs(separation + rate * self.focus) - half)
        worst = max(radial, closest - half)
        self.add("SEAT_TO_SEAT", [first, second], _margin(actual), swept=_margin(worst))

    def hood(self, key: str, hood: dict, part: sections.Section) -> None:
        """Wall of a through bore and the plane or conical rear face of a front lip."""

        rate = self.moving(key) - int(hood.get("moving", False))
        z = mm(hood["lip_z_mm"])
        bore, opening = mm(hood["bore_radius_mm"]), mm(hood["opening_radius_mm"])
        radial_allowance = hood.get("radial_allowance_mm", 0.0)
        axial_allowance = hood.get("axial_allowance_mm", 0.0)
        low, high = part.extreme(1).bound, -part.extreme(-1).bound
        rim = _rim_section(part, (low, high))
        self.add("HOOD_RADIAL", key, _radial_margin(bore, rim, part), allowance=radial_allowance)
        lip = part.lip(hood["opening_radius_mm"], 0.0, hood.get("slope", 0.0))
        if lip.get("reason") == "NO_COMMON_RADII":
            lip = {"method": "RADIAL", **_margin(opening - mm(part.radius))}
        if lip.get("method") == "RADIAL":
            self.add("HOOD_OPENING", key, lip, allowance=radial_allowance)
        else:
            self.add("HOOD_LIP", key, lip, offset=self.origins[key] - z, rate=rate, allowance=axial_allowance)
        seat = self.assembly.get("seats", {}).get(key)
        if seat is None:
            return
        outer, inner = mm(seat["outer_radius_mm"]), mm(seat["inner_radius_mm"])
        self.add("HOOD_TO_SEAT_RADIAL", key, _margin(bore - outer), allowance=radial_allowance)
        if inner > bore:
            return  # Entire seat outside the bore, already rejected by the wall check.
        slope = mm(hood.get("slope", 0.0))
        axial = mm(seat["z_mm"]) - mm(seat["width_mm"]) / 2 - z
        # A radial stack can bring the seat under a previously clear lip, or expose a higher point
        # of a cone. Bound every reachable radius on the lip, including the first point of contact.
        radial = opening - outer
        stack = mm(radial_allowance)
        remaining = radial - stack
        reachable = max(opening, inner - stack), min(bore, outer + stack)
        rise = max(slope * (r - opening) for r in reachable) if remaining <= 0 else Fraction()
        if radial <= 0:
            nominal = max(slope * (r - opening) for r in (max(opening, inner), min(bore, outer)))
            self.add("HOOD_TO_SEAT_LIP", key, _margin(axial - nominal), rate=rate, allowance=axial_allowance,
                     swept={**_margin(axial - rise), "radial_allowance_mm": radial_allowance})
        else:
            endpoint = self.travel[0 if rate > 0 else 1]
            worst_z = axial + rate * mm(endpoint) - mm(axial_allowance) - rise
            worst = remaining if remaining > 0 else max(remaining, worst_z)
            swept = {**_margin(worst), "radial_mm": float(remaining), "axial_mm": float(worst_z),
                     "radial_allowance_mm": radial_allowance, "axial_allowance_mm": axial_allowance}
            if rate:
                swept["at_focus_mm"] = endpoint
            self.add("HOOD_TO_SEAT_OPENING", key, _margin(radial), swept=swept)


def _rim_section(part: sections.Section, band: tuple[float, float]) -> dict[str, Any]:
    """Use the Engine's section query, or the native face circles and a radial enclosure."""

    from os_optics import optical_solids as solids

    placed = part.placed
    if hasattr(solids, "rim_section"):
        return solids.rim_section(placed, axial_band_mm=band)
    x, y, z = placed.position_mm
    r = part.radius
    front, back = (z + placed.axis[2] * face.z(r, 0.0) for face in placed.body.surfaces)
    dz = math.hypot(*placed.axis[:2]) * r
    radial = math.hypot(x, y) + r if part.axial else max(box.hi for box, _ in part.envelopes)
    exact = part.axial and max(min(front, back), band[0]) <= min(max(front, back), band[1])
    return {"radius_mm": r, "front_z_mm": [front - dz, front + dz], "back_z_mm": [back - dz, back + dz],
            "axial_band_mm": list(band), "radial_upper_mm": radial, "radial_exact": exact}


def check_pose(project: Mapping[str, Any], *, assembly: Mapping[str, Any], focus_mm: float,
               nominal_project: Mapping[str, Any] | None = None,
               profile: pf.EffectiveProfile | None = None) -> dict[str, Any]:
    """Re-check one actual Project at its signed command. No draw, refocus, or reuse of a recorded plan.

    The separate full_limits result covers only the named clearances over the given travel, including the explicit
    adverse allowances. It neither replaces the actual-pose verdict nor proves clearance of unlisted hardware.
    """

    nominal = project if nominal_project is None else nominal_project
    validate_assembly(assembly, nominal_project=nominal)
    focus = _number(focus_mm, "focus_mm")
    checks = _Checks(assembly, focus)
    document = lens_source._configured(dict(project), None)
    components = {c["instance_id"]: c for c in document["components"]}
    for key in _subjects(assembly) | set(assembly["moving"]):
        _require(key in components, f"missing component {key} in the actual Project")
        pose = components[key]["nominal_pose"]
        x, y, z = pose["position_mm"]
        checks.origins[key] = mm(float(z))
        if checks.moving(key):
            pose["position_mm"] = [x, y, _number(float(z) + focus, f"{key} displaced Z")]
    checks.rows.append({"kind": "TRAVEL", "value_mm": focus, "limits_mm": list(checks.travel),
                        "outcome": "PASS" if checks.travel[0] <= focus <= checks.travel[1] else "FAIL"})
    parts = _inspect(document, assembly, checks.rows)
    missing = sorted(_subjects(assembly) - parts.keys())
    if missing:
        checks.limits.append({"kind": "UNAVAILABLE_SECTIONS", "subjects": missing, "outcome": "UNKNOWN"})
    measurements: list[Measurement] = []
    for key, part in parts.items():
        with checks.measuring("WALL", key):
            minimum, edge = part.wall()
            faces = part.faces
            facts = sections.evidence(minimum, *faces)
            facts.update(edge=sections.evidence(edge, *faces), outer_radius_mm=part.radius,
                         rims={f.surface.surface_id: f.rim.as_dict() for f in faces if f.rim is not None})
            checks.add("WALL", key, facts)
            if profile is not None:
                measurements.extend(dfm.wall_measurements(part.part, minimum, edge, outer_radius_mm=part.radius,
                                                          rims=facts["rims"]))
    for first, second in assembly.get("pairs", []):
        if first in parts and second in parts:
            with checks.measuring("AIR_GAP", [first, second]):
                checks.add("AIR_GAP", [first, second], sections.axial_gap(parts[first], parts[second]),
                           offset=checks.origins[second] - checks.origins[first],
                           rate=checks.moving(second) - checks.moving(first),
                           allowance=assembly.get("gap_allowance_mm", 0.0))
    for key, seat in assembly.get("seats", {}).items():
        with checks.measuring("SEAT", key):
            checks.seat(key, seat, parts)
    for first, second in combinations(assembly.get("seats", {}), 2):
        with checks.measuring("SEAT_TO_SEAT", [first, second]):
            checks.adjacent_seats(first, second)
    if "hood" in assembly:
        hood = assembly["hood"]
        for key in hood["parts"]:
            if key in parts:
                with checks.measuring("HOOD", key):
                    checks.hood(key, hood, parts[key])
    result: dict[str, Any] = {
        "status": "REPORTED", "outcome": _outcome(checks.rows), "focus_mm": focus, "negative_travel": focus < 0,
        "moving": list(assembly["moving"]), "axis": "+Z", "subjects": sorted(_subjects(assembly)),
        "nominal_project_hash": assembly["project_hash"], "project_hash": dfa.project_hash(project),
        "posed_project_hash": dfa.project_hash(document), "assembly_sha256": wc.canonical_digest(assembly),
        "checks": checks.rows,
        "full_limits": {"basis": "DECLARED_CLEARANCES_OVER_TRAVEL_WITH_ALLOWANCES",
                        "travel_mm": list(checks.travel), "outcome": _outcome(checks.limits), "checks": checks.limits},
    }
    if assembly.get("pairs"):
        count = len(assembly["pairs"])
        result["minimum_air_gap"] = _minimum_gap(checks.rows, count)
        result["full_limits"]["minimum_air_gap"] = _minimum_gap(checks.limits, count)
    if profile is not None:
        unavailable = sorted(_subjects(assembly) - {m.subject.subject_id for m in measurements})
        for key in unavailable:
            error = ElementProblem(key, "UNRESOLVED_SECTION", "no finished thickness for this component")
            measurements.extend(m for m in dfm.measure([], [error])
                                if m.metric_id in {"min_thickness_mm", "edge_thickness_mm"})
        rules = tuple(r["rule_id"] for r in profile.entries("rules")
                      if r["metric"] in {"min_thickness_mm", "edge_thickness_mm"})
        selection = evaluate.Selection(families=("DFM",), rules=rules, families_default=False)
        result["manufacture"] = evaluate.evaluate(measurements, profile, selection)
    return result
