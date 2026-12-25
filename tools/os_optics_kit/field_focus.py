"""One nominal rigid objective position per object distance, followed by a shared field-points run."""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import field_aberrations as fa
from . import field_geometry as fg
from . import field_pupil as pupil
from . import pattern_files
from . import workflow_common as wc

if TYPE_CHECKING:
    from .field_points import Request


@dataclass(frozen=True)
class Schedule:
    distances_mm: list[float | str]
    objective: list[str]
    travel_mm: list[float]
    shifts_mm: list[float | None] | None = None
    rings: int = 32
    check_step_mm: float = 0.001

    def check(self) -> None:
        def finite(x):
            return isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x)

        if (not self.distances_mm or any(d != "inf" and not (finite(d) and float(d) > 0) for d in self.distances_mm)
                or len(set(self.distances_mm)) != len(self.distances_mm)):
            raise wc.WorkflowError("BAD_ARGUMENT", "use distinct positive object distances (mm) or inf")
        if not self.objective or not all(self.objective) or len(set(self.objective)) != len(self.objective):
            raise wc.WorkflowError("BAD_ARGUMENT", "name each component of the moving objective once")
        if (len(self.travel_mm) != 2 or not all(map(finite, self.travel_mm))
                or self.travel_mm[0] >= self.travel_mm[1]):
            raise wc.WorkflowError("BAD_ARGUMENT", "state a finite increasing --focus-range-mm MIN,MAX")
        lo, hi = self.travel_mm
        if self.shifts_mm is not None and (len(self.shifts_mm) != len(self.distances_mm)
                or any(s is not None and not (finite(s) and lo <= s <= hi) for s in self.shifts_mm)):
            raise wc.WorkflowError("BAD_ARGUMENT", "give one in-range shift (mm) or auto per distance")
        if (type(self.rings) is not int or not 4 <= self.rings <= 4096
                or not finite(self.check_step_mm) or self.check_step_mm <= 0):
            raise wc.WorkflowError("BAD_ARGUMENT", "use 4..4096 equal-area rings and a positive check step in mm")


def _window(element: dict) -> bool:
    """A fixed plate has no first-order power or magnification. The re-trace checks the actual slope law."""
    (a, _), (c, d) = element["abcd"]
    return (element["model_kind"] == "SURFACE_SEQUENCE" and abs(a - 1) < 1e-10 and abs(d - 1) < 1e-10
            and abs(c) < 1e-10)


def _layout(doc: dict, plane: str, schedule: Schedule, stop: dict, elements: list[dict]) -> float:
    moving = set(schedule.objective)
    ids = [e["instance_id"] for e in elements]
    if (set(ids[:len(moving)]) != moving or stop["stop_id"].split("/", 1)[0] not in moving
            or any(e["reflector"] for e in elements) or any(not _window(e) for e in elements[len(moving):])):
        raise wc.WorkflowError("OBJECTIVE_INVALID", "move the complete front objective including its iris, "
                               "leaving only parallel plates fixed before the sensor", components=ids)
    back = elements[len(moving) - 1]
    tail = (back.get("members") or [back])[-1]
    if _window(tail):
        raise wc.WorkflowError("OBJECTIVE_INVALID", "place the fixed cover outside the moving objective")
    sensor_z = next(o["pose"]["position_mm"][2] for o in doc["observations"] if o["observation_id"] == plane)
    fixed_z = elements[len(moving)]["entrance_vertex_mm"][2] if len(moving) < len(ids) else sensor_z
    if back["exit_vertex_mm"][2] - schedule.travel_mm[0] >= min(sensor_z, fixed_z):
        raise wc.WorkflowError("FOCUS_CLEARANCE", "travel reaches the next fixed vertex or the observation plane")
    return pupil.front_vertex(elements)


def _position(base: dict, schedule: Schedule, front_z: float, distance: float | str, shift: float) -> dict:
    doc = copy.deepcopy(base)
    for component in doc["components"]:
        position = list(component["nominal_pose"]["position_mm"])
        if component["instance_id"] in schedule.objective:
            position[2] -= shift
        elif component["optical_role"] == "source":
            position[2] = position[2] - shift if distance == "inf" else front_z - shift - float(distance)
            if component.get("custom_part"):
                datum = "infinity" if distance == "inf" else f"{distance} mm from the first optical vertex"
                component["custom_part"]["description"] = f"Axial reference at {datum}"
        component["nominal_pose"]["position_mm"] = position
    doc["system_aperture"]["object_conjugate"] = fg.INFINITE if distance == "inf" else fg.FINITE
    return doc


def _nominal(doc: dict, schedule: Schedule, source: str, plane: str, clear: float, lines: list[dict],
             front_z: float, distance: float | str, preset: float | None, session: Any = None) -> tuple[dict, dict]:
    """Only the centre contributes to the fit. All fields are measured later at this one immutable shift."""
    lo, hi = schedule.travel_mm
    start = (lo + hi) / 2 if preset is None else preset
    initial = _position(doc, schedule, front_z, distance, start)
    profiles = []
    for line in lines:
        if line["power_w"] > 0:
            wave = line["wavelength_nm"]
            probe = pupil.AxialPupil(initial, source, plane, wave, session)
            profiles.append((line, probe.aim_rings(clear, schedule.rings)))

    def samples(state: dict) -> tuple[float, float]:
        weighted = []
        for spectral_line, rings in profiles:
            hits: list[pupil.Hit | None]
            if state is initial:
                hits = [sample for _, sample in rings]
            else:
                probe = pupil.AxialPupil(state, source, plane, spectral_line["wavelength_nm"], session)
                hits = probe.trace([0.0, *(rho for rho, _ in rings)])[1:]
            for j, hit in enumerate(hits):
                target = clear * math.sqrt((j + 0.5) / len(rings))
                if hit is None or abs(hit.radius_mm - target) > 1e-8 * clear:
                    raise pupil.PupilError("FOCUS_PUPIL_CHANGED", "a stop ring was lost or changed during travel")
                weighted.append((hit.u, hit.v, hit.du, hit.dv, spectral_line["power_w"] / len(rings)))
        return fg.axial_focus(weighted)

    rms, additional = samples(initial)
    if preset is not None:
        return initial, {"method": "PRESCRIBED", "focus_mm": preset, "rms_radius_mm": rms,
                         "stationary_point_verified": None, "checks": []}
    optimum = start + additional
    h = schedule.check_step_mm
    if not (lo <= optimum - h and optimum + h <= hi):
        raise pupil.PupilError("FOCUS_OUT_OF_RANGE", "the predicted minimum and both check points must fit the travel",
                               predicted_focus_mm=optimum, travel_mm=schedule.travel_mm, check_step_mm=h)
    checks = []
    focused = _position(doc, schedule, front_z, distance, optimum)
    for delta in (-h, 0.0, h):
        state = focused if delta == 0 else _position(doc, schedule, front_z, distance, optimum + delta)
        radius, residual = samples(state)
        checks.append({"focus_mm": optimum + delta, "rms_radius_mm": radius, "predicted_correction_mm": residual})
    left, centre, right = [check["rms_radius_mm"] ** 2 for check in checks]
    if not (centre < min(left, right) and all(abs(check["predicted_correction_mm"] + delta) <= h * 1e-4
                                             for check, delta in zip(checks, (-h, 0.0, h)))):
        raise pupil.PupilError("FOCUS_UNCONFIRMED", "the re-traced rays do not verify a rigid local minimum",
                               checks=checks)
    correction = h * (left - right) / (2 * (left + right - 2 * centre))
    if abs(correction) > h * 1e-4:
        raise pupil.PupilError("FOCUS_UNCONFIRMED", "two-sided RMS-squared fit disagrees with the ray slopes",
                               checks=checks, correction_mm=correction)
    return focused, {"method": "AXIAL_RMS", "focus_mm": optimum, "rms_radius_mm": checks[1]["rms_radius_mm"],
                     "stationary_point_verified": True, "checks": checks, "finite_difference_correction_mm": correction}


def run(request: Request, out_dir: str | Path, *, overwrite: bool, session: Any) -> dict:
    from os_optics.local import EvaluationSession
    from . import field_points as fp

    schedule = request.focus
    assert schedule is not None
    document, identity = fp.read_input(Path(request.project))
    identity["configuration_id"] = request.configuration
    base = wc.configured(document, request.configuration)
    if not any(o["observation_id"] == request.plane for o in base["observations"]):
        raise fp.FieldPointsError("PLANE_NOT_FOUND", f"no observation plane {request.plane!r}")
    source = fp.reference_source(base, request.source)
    source_id = source["instance_id"]
    lines = fp.spectral_lines(source.get("source_model") or {}, request.wavelengths_nm)
    wave = lines[fp._lines_index(lines, request.chief_ray_wavelength_nm)]["wavelength_nm"]
    outputs = ("focus-table.json", "focus-states")
    keep = (request.project, request.imaging_request_file, request.efno.path if request.efno else None)
    wc.check_output(out_dir, overwrite, outputs, keep=keep)
    pattern_dir = Path(request.project).parent
    session = session or EvaluationSession(pattern_dir=pattern_dir)
    view = fp._evaluate(session, base, ("readings", "view")).optical_view
    stops = fa.scene_stops(view.model_dump(mode="json"))
    if len(stops) != 1 or stops[0]["centre_mm"] is None:
        raise fp.FieldPointsError("FOCUS_STOP_REQUIRED", "one placed physical iris is required")
    stop = stops[0]
    if pupil.on_design_z(base, source_id, stop, {"kind": fg.INFINITE})[0] is not base:
        raise pupil.PupilError("PUPIL_GEOMETRY", "a focus table moves the objective along design +Z and needs the source "
                               "on that axis: turn and shift the whole Project onto it first (os-optics-kit edit, op "
                               "transform)")
    doc = pupil.prepare(base, source_id, request.plane, stop, {"kind": fg.INFINITE}, wave)
    reference = fp.reference_source(doc, source_id)
    reference["source_model"] = fp._with_lines(source["source_model"], lines)
    reference["source_model"]["waist_position_mm"] = 0.0
    paraxial = pupil.first_order(doc, source_id, request.plane, wave)
    elements = paraxial["elements"]
    front = _layout(doc, request.plane, schedule, stop, elements)
    out = wc.prepare_output(out_dir, overwrite, outputs, keep=keep)
    rows: list[dict] = []
    for i, distance in enumerate(schedule.distances_mm):
        row: dict[str, Any] = {"distance_mm": distance, "status": fp.INCOMPLETE, "nominal": None,
                               "tolerance_compensation": None}
        rows.append(row)
        preset = None if schedule.shifts_mm is None else schedule.shifts_mm[i]
        if distance != "inf" and front - float(distance) >= elements[0]["entrance_vertex_mm"][2]:
            row["error"] = {"code": "OBJECT_INSIDE_OBJECTIVE", "message": "the source must precede the objective"}
            continue
        try:
            state, nominal = _nominal(doc, schedule, source_id, request.plane, stop["clear_radius_mm"], lines,
                                      front, distance, preset, session)
            row["nominal"] = nominal
            directory = out / "focus-states" / f"{i:04d}"
            path = directory / "project.json"
            pattern_files.carry(state, pattern_dir, directory, overwrite=True)
            wc.write_json(path, state)
            child = replace(request, project=path, configuration=None, focus=None)
            fields = fp.run(child, directory / "fields", session=session, nominal_shift_mm=nominal["focus_mm"])
            report = directory / "fields" / "field-points.json"
            row.update(status=fields["status"], first_vertex_z_mm=front - nominal["focus_mm"],
                       project=path.relative_to(out).as_posix(), project_sha256=fields["input"]["sha256"],
                       fields=report.relative_to(out).as_posix(), fields_sha256=wc.sha256_file(report),
                       points=fp.summary(fields, directory)["points"])
        except (wc.WorkflowError, fg.FieldGeometryError) as exc:
            row["error"] = {"code": exc.code, "message": str(exc), **exc.details}
    shifts = [row["nominal"]["focus_mm"] for row in rows if row["nominal"] is not None]
    complete = all(row["status"] == fp.COMPLETED for row in rows)
    result = {"status": fp.COMPLETED if complete else fp.INCOMPLETE, "input": identity, "engine": wc.engine_identity(),
              "conditions": {"objective": schedule.objective, "fixed": [e["instance_id"] for e in elements
                             if e["instance_id"] not in schedule.objective], "plane": request.plane,
                             "source_id": source_id, "chief_ray_wavelength_nm": wave, "lines": lines,
                             "input_system_aperture": base.get("system_aperture"),
                             "distance_basis": "from the moved first optical vertex, excluding a preceding diaphragm",
                             "shift_basis": "positive toward the object (-Z), fixed observation plane and parallel plates",
                             "travel_mm": schedule.travel_mm, "check_step_mm": schedule.check_step_mm,
                             "objective_function": "axial geometric RMS radius, line-power weighted, equal stop area",
                             "rings_per_line": schedule.rings, "image_heights_mm": request.values,
                             "tolerance_compensation": "not applied to nominal focus"},
              "travel_span_mm": max(shifts) - min(shifts) if complete else None, "rows": rows}
    wc.write_json(out / "focus-table.json", result)
    return result
