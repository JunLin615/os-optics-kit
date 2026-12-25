"""On-axis measurements with the Engine's live stop projection and geometric pupil trace.

The Engine projects the stop along design +Z. A straight system lying along another direction is measured on a
private copy turned onto +Z (``on_design_z``). A transmitted sample must follow the axial surface sequence
through the physical iris. A ray which entirely bypasses a lens or stop is not a marginal ray.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import inspect
import math
from pathlib import Path
from typing import Any, Sequence

from . import field_aberrations as fa
from . import field_geometry as fg
from . import geometry3d as g
from . import workflow_common as wc


#: Engine warnings about a ray's power. Its path stays valid, and nothing here reads power.
POWER_ONLY_ISSUES = frozenset({"BULK_LOSS_NOT_ESTABLISHED"})


class PupilError(wc.WorkflowError):
    """The attempted measurement cannot establish a single filled, rotationally symmetric pupil."""


@dataclass(frozen=True)
class OperandFile:
    path: Path
    version: str
    prescription_sha256: str
    wave_index: int
    field_index: int


def efno_series(file: OperandFile, wavelength_nm: float, distance_mm: float | str, focus_mm: float) -> dict:
    """Keep every sample of one axial operand, explicitly separate from geometric f-numbers."""
    from .zos import read_efno

    try:
        rows = read_efno(file.path, version=file.version, prescription_sha256=file.prescription_sha256,
                         wave_index=file.wave_index, field_index=file.field_index,
                         wavelength_nm=wavelength_nm if file.wave_index else None)
    except (KeyError, ValueError, OSError) as exc:
        raise PupilError("EFNO_INVALID", str(exc)) from None

    def same_distance(value: float | str) -> bool:
        if value == "inf" or distance_mm == "inf":
            return value == distance_mm
        return math.isclose(float(value), float(distance_mm), rel_tol=0, abs_tol=1e-9)

    selected = [row for row in rows if same_distance(row["distance_mm"])
                and math.isclose(row["focus_mm"], focus_mm, rel_tol=0, abs_tol=1e-9)]
    if not selected:
        raise PupilError("EFNO_STATE_MISMATCH", "no operand at the selected distance and objective shift",
                         distance_mm=distance_mm, focus_mm=focus_mm)
    selected.sort(key=lambda row: row["sampling_requested"])
    values = [row["value"] for row in selected]
    return {"basis": "external axial operand, prescription and line mapping stated by the caller",
            "samples": selected, "range": [min(values), max(values)],
            "successive_differences": [b - a for a, b in zip(values, values[1:])],
            "sampling_verified": all(row["sampling_actual"] == row["sampling_requested"] for row in selected)}


def _centred(pose: dict) -> bool:
    return (math.hypot(*pose["position_mm"][:2]) < 1e-8
            and g.norm(g.sub(g.rotate(pose["quaternion_wxyz"], (0, 0, 1)), (0, 0, 1))) < 1e-8)


def on_design_z(project: dict, source_id: str, stop: dict, conjugate: dict) -> tuple[dict, dict, dict]:
    """The Project, stop and conjugate with the source's axis moved rigidly onto design +Z (the same objects when it
    lies there). A point's Z is its former coordinate along that axis."""
    source = next(c for c in project["components"] if c["instance_id"] == source_id)
    pose = source["nominal_pose"]
    if _centred(pose):
        return project, stop, conjugate
    axis = g.unit(g.rotate(pose["quaternion_wxyz"], (0.0, 0.0, 1.0)))
    # The smallest turn is undefined for an axis along -Z: half a turn about X does it.
    turn = [0.0, 1.0, 0.0, 0.0] if axis[2] < -1 + 1e-12 else g.turn_between(axis, (0.0, 0.0, 1.0))
    offset = g.rotate(turn, pose["position_mm"])

    def moved(point: Sequence[float]) -> list[float]:
        x, y, z = g.rotate(turn, point)
        return [x - offset[0], y - offset[1], z]

    doc = copy.deepcopy(project)
    poses = [c["nominal_pose"] for c in doc["components"]]
    poses += [o["pose"] for o in doc["observations"] if not o.get("device_instance_id")]  # else in its device's frame
    for item in poses:
        item["position_mm"] = moved(item["position_mm"])
        item["quaternion_wxyz"] = g.qmul(turn, item["quaternion_wxyz"])
    stop = {**stop, "centre_mm": moved(stop["centre_mm"])}
    if conjugate.get("object_point_mm") is not None:
        conjugate = {**conjugate, "object_point_mm": moved(conjugate["object_point_mm"])}
    return doc, stop, conjugate


def prepare(project: dict, source_id: str, plane: str, stop: dict, conjugate: dict, wavelength_nm: float) -> dict:
    """A private axial probe. In a geometric finite pupil trace the source origin is the object point."""
    doc = copy.deepcopy(project)
    doc["targets"] = []
    doc["components"] = [c for c in doc["components"] if c["optical_role"] != "source" or c["instance_id"] == source_id]
    source = next(c for c in doc["components"] if c["instance_id"] == source_id)
    detector = next(o for o in doc["observations"] if o["observation_id"] == plane)
    if ((source.get("source_model") or {}).get("model_kind") != "GAUSSIAN_BEAM"
            or not _centred(source["nominal_pose"]) or not _centred(detector["pose"]) or not stop.get("stop_id")
            or not stop.get("clear_radius_mm") or math.hypot(*stop["centre_mm"][:2]) > 1e-8):
        raise PupilError("PUPIL_GEOMETRY", "the axial probe needs one straight axis: a Gaussian source, a physical "
                         "iris and an image plane centred on it, facing along it")
    if conjugate["kind"] == fg.FINITE:
        source["nominal_pose"]["position_mm"] = list(conjugate["object_point_mm"])
    source["source_model"]["waist_position_mm"] = 0.0
    doc["system_aperture"] = {"kind": "FLOAT_BY_STOP", "object_conjugate": conjugate["kind"],
                              "primary_wavelength_nm": wavelength_nm, "stop_surface_id": stop["stop_id"]}
    return doc


def first_order(document: dict, source: str, plane: str, wave: float) -> dict:
    """Resolve the powered path separately from the physical aperture and geometric image-space NA."""
    from os_optics.local import LocalRunError, paraxial_analysis
    from os_optics.local.paraxial import ParaxialError

    try:
        ids = fa.axis_components(document, source, plane, hint="the axial probe requires one straight axis")
        return paraxial_analysis(document, {"components": ids, "wavelength_nm": wave, "source_id": source})
    except (fa.FieldError, LocalRunError, ParaxialError) as exc:
        raise PupilError("PUPIL_GEOMETRY", str(exc)) from None


def front_vertex(elements: list[dict]) -> float:
    """Distance datum at the entrance vertex of the first optic, excluding a preceding diaphragm."""
    for element in elements:
        for part in element.get("members") or [element]:
            if part["model_kind"] != "APERTURE_STOP":
                return float(part["entrance_vertex_mm"][2])
    raise PupilError("NO_OBJECTIVE", "no imaging optic precedes the measurement plane")


@dataclass(frozen=True)
class Hit:
    radius_mm: float
    u: float
    v: float
    du: float
    dv: float
    na: float


class AxialPupil:
    """One line at one conjugate. The pupil coordinate is normalized to the paraxial entrance radius."""

    def __init__(self, document: dict, source: str, plane: str, wave: float, session: Any = None):
        # One polarization suffices for geometric intercepts. Keep the saved state unchanged,
        # including a partially polarized source that would otherwise create two primary paths.
        self.doc = document
        for i, component in enumerate(document.get("components", [])):
            if component["instance_id"] == source:
                polarization = component["source_model"].get("polarization") or {}
                if polarization.get("kind") != "LINEAR":
                    self.doc = copy.deepcopy(document)
                    model = self.doc["components"][i]["source_model"]
                    model["polarization"] = {"kind": "LINEAR", "angle_deg": 0.0}
                break
        self.source = source
        self.plane = plane
        self.wave = wave
        self.stop = document["system_aperture"]["stop_surface_id"]
        self.lineage: list[str] | None = None
        self.radius_mm = 0.0
        self.z_mm = 0.0
        self.session = session
        self.rejected_medium = 0
        self.stop_clips: dict[float, float] = {}

    def trace(self, coordinates: Sequence[float]) -> list[Hit | None]:
        from os_optics.local import LocalRunError, trace_system_pupil

        # Older supported Engine builds have no session keyword for this trace.
        options = {}
        if self.session is not None and "session" in inspect.signature(trace_system_pupil).parameters:
            options["session"] = self.session
        try:
            data = trace_system_pupil(self.doc, source_id=self.source, pupil_coordinates=[(0.0, x) for x in coordinates],
                                      wavelength_nm=self.wave, **options)
        except (LocalRunError, ValueError) as exc:
            raise PupilError("PUPIL_TRACE_INCOMPLETE", str(exc), wavelength_nm=self.wave) from None
        issues = [issue for issue in data["issues"] if issue["code"] not in POWER_ONLY_ISSUES]
        self.radius_mm, self.z_mm = data["entrance_pupil_radius_mm"], data["entrance_pupil_z_mm"]
        # A wide probe can miss the rear of an element entirely and reach the sensor in the
        # wrong medium. Account for every such warning on a rejected ray before using any hits.
        mismatches = [issue for issue in issues if issue["code"] == "MEDIUM_MISMATCH"
                      and issue["location"] == f"observation:{self.plane}" and issue["status"] == "WARNING"]
        if len(mismatches) != len(issues) or len(data["rays"]) != len(coordinates):
            raise PupilError("PUPIL_TRACE_INCOMPLETE", "pupil trace returned issues or missing samples",
                             issues=issues[:5])
        rejected = 0
        medium = next((o.get("medium", "air") for o in self.doc.get("observations", [])
                       if o["observation_id"] == self.plane), "air")
        hits: list[Hit | None] = []
        for rho, ray in zip(coordinates, data["rays"], strict=True):
            roots = [p for p in ray["paths"] if not p["parent_path_id"]]
            if len(roots) != 1:
                raise PupilError("PUPIL_TRACE_INCOMPLETE", "expected one primary geometric path per sample")
            path = roots[0]
            arrivals = [o for o in ray["observations"] if o["observation_id"] == self.plane
                        and o["path_id"] == path["path_id"]]
            stops = [s for s in path["segments"] if s["end_surface_id"] == self.stop]
            wrong = [s for s in path["segments"] if s["end_surface_id"] == f"observation/{self.plane}"
                     and s["medium_id"] != medium]
            if (len(arrivals) == 1 and len(stops) == 1 and not arrivals[0]["counted"]
                    and self.lineage == path["lineage"]):
                raise PupilError("PUPIL_SENSOR_CUTOFF", "a direct ray misses the active observation area")
            if (len(arrivals) != 1 or len(stops) != 1 or not arrivals[0]["counted"]
                    or arrivals[0]["direction_n"] <= 0 or (self.lineage is not None and path["lineage"] != self.lineage)):
                if rho == 0:
                    raise PupilError("AXIS_NOT_REACHED", "the primary on-axis ray must cross the iris and reach the plane")
                if path["termination"] not in ("CLIPPED", "DETECTED", "ESCAPED", "ABSORBED"):
                    raise PupilError("PUPIL_TRACE_INCOMPLETE", f"unresolved path termination {path['termination']}")
                if (self.lineage and path["termination"] == "CLIPPED" and path["termination_surface_id"] == self.stop
                        and len(stops) == 1 and self.lineage[:len(path["lineage"])] == path["lineage"]):
                    # A blocked ray can bracket an aim at the diaphragm. Never use it as an image hit.
                    self.stop_clips[rho] = math.hypot(*stops[0]["end_mm"][:2])
                rejected += len(wrong)
                hits.append(None)
                continue
            if wrong:
                raise PupilError("PUPIL_MEDIUM_MISMATCH", "a direct geometric ray reaches the plane in the wrong medium")
            if self.lineage is None:
                if rho != 0 or any("reflect" in event.lower() for event in path["lineage"]):
                    raise PupilError("PUPIL_GEOMETRY", "a direct axial reference is required before pupil samples")
                self.lineage = path["lineage"]
            image = arrivals[0]
            hits.append(Hit(math.hypot(*stops[0]["end_mm"][:2]), image["u_mm"], image["v_mm"],
                            image["direction_u"] / image["direction_n"], image["direction_v"] / image["direction_n"],
                            image["numerical_aperture"]))
        if rejected != sum(i["numerical_context"].get("sampled_ray_events", 1) for i in mismatches):
            raise PupilError("PUPIL_MEDIUM_MISMATCH", "unattributed medium warnings", issues=mismatches)
        self.rejected_medium += rejected
        return hits

    def rim(self) -> dict:
        """Bracket the first passing-to-blocked transition on both sides, rejecting sampled holes."""
        intervals = 32
        grid = [k / intervals for k in range(1, 2 * intervals + 1)]
        signs = (-1, 1)
        hits = self.trace([0.0] + [sign * rho for sign in signs for rho in grid])[1:]
        bounds = []
        for i in range(2):
            side = hits[i * len(grid):(i + 1) * len(grid)]
            if None not in side or not side[0] or any(side[side.index(None):]):
                raise PupilError("PUPIL_UNBRACKETED", "no unique sampled rim within two paraxial pupil radii")
            k = side.index(None)
            bounds.append((grid[k - 1], grid[k]))
        # Subdivide in batches to avoid rebuilding the Engine scene once per bisection bit.
        for _ in range(8):
            probes = [[lo + (hi - lo) * j / 8 for j in range(1, 8)] for lo, hi in bounds]
            hits = self.trace([s * rho for s, row in zip(signs, probes) for rho in row])
            for i, (lo, hi) in enumerate(bounds):
                samples = hits[7 * i:7 * (i + 1)] + [None]
                index = samples.index(None)
                if any(samples[index:]):
                    raise PupilError("PUPIL_SPLIT", "multiple transmitted zones on a sampled pupil radius")
                edges = [lo, *probes[i], hi]
                bounds[i] = edges[index], edges[index + 1]
        edges_report = []
        for sign, (lo, hi), ray in zip(signs, bounds, self.trace([s * b[0] for s, b in zip(signs, bounds)])):
            if ray is None or not math.isfinite(ray.na) or ray.na <= 0:
                raise PupilError("PUPIL_RIM_INVALID", "the last passing ray has no positive image-space NA")
            edges_report.append({"sign": sign, "last_pass_rho": lo, "first_miss_rho": hi, "image_na": ray.na,
                                 "stop_radius_mm": ray.radius_mm, "working_f_number": 0.5 / ray.na})
        a, b = edges_report
        if not all(math.isclose(a[k], b[k], rel_tol=1e-6) for k in ("last_pass_rho", "image_na")):
            raise PupilError("PUPIL_ASYMMETRIC", "the two sampled marginal rays disagree", edges=edges_report)
        return {"basis": "1 / (2 image-space NA), last direct ray on the two design Y semi-diameters",
                "scan": {"intervals_per_radius": intervals, "max_rho": grid[-1],
                         "rejected_medium_mismatches": self.rejected_medium}, "edges": edges_report,
                "working_f_number": a["working_f_number"], "paraxial_entrance_radius_mm": self.radius_mm,
                "paraxial_entrance_z_mm": self.z_mm}

    def aim_rings(self, clear_mm: float, count: int) -> list[tuple[float, Hit]]:
        """Invert a sampled monotone entrance-to-stop mapping on one radius for uniform stop area."""
        # At each wavelength, the same normalized ray height can hit the stop at a different radius.
        # Aim only out to the first blocking interval. A wider search is necessary for
        # marginal measurements but can take a trial ray around an entire lens body.
        knots = [j / 32 for j in range(35)]
        initial = self.trace(knots)
        if None not in initial:
            extended = [j / 32 for j in range(len(knots), 65)]
            initial.extend(self.trace(extended))
            knots.extend(extended)
        if None not in initial:
            raise PupilError("PUPIL_UNBRACKETED", "no stop boundary within two paraxial pupil radii")
        end = initial.index(None)
        radii = [hit.radius_mm for hit in initial[:end] if hit is not None]
        if any(initial[end:]) or len(radii) < 2:
            raise PupilError("STOP_MAPPING_INVALID", "no single sampled physical pupil at this wavelength")
        if knots[end] in self.stop_clips:
            radii.append(self.stop_clips[knots[end]])
        if radii[-1] < clear_mm * (1 - 1e-9):
            # The immediately blocked sample missed the stop itself. Resolve the physical
            # boundary before concluding that another aperture limits the objective.
            edge = self.rim()["edges"][1]
            if not math.isclose(edge["stop_radius_mm"], clear_mm, rel_tol=1e-6):
                raise PupilError("STOP_NOT_FILLED", "another aperture limits the physical stop at this line",
                                 wavelength_nm=self.wave, reached_mm=edge["stop_radius_mm"], clear_mm=clear_mm)
            knots[end] = edge["last_pass_rho"]
            radii.append(edge["stop_radius_mm"])
        if any(b <= a for a, b in zip(radii, radii[1:])):
            raise PupilError("STOP_MAPPING_INVALID", "the sampled radial stop mapping has gaps or turns back")
        targets = [clear_mm * math.sqrt((j + 0.5) / count) for j in range(count)]
        brackets = []
        for target in targets:
            k = next(i for i, r in enumerate(radii) if r >= target)
            brackets.append((knots[k - 1], radii[k - 1], knots[k], radii[k]))
        # Keep the exact ray for each converged ring. The nominal fit uses these hits directly.
        aimed: dict[int, tuple[float, Hit]] = {}
        for _ in range(12):
            trial = {j: lo + (hi - lo) * (targets[j] - a) / (b - a)
                     for j, (lo, a, hi, b) in enumerate(brackets) if j not in aimed}
            for (j, rho), hit in zip(trial.items(), self.trace(list(trial.values())), strict=True):
                if hit is None:
                    raise PupilError("STOP_MAPPING_INVALID", "a physical stop ring is clipped or unresolved")
                if abs(hit.radius_mm - targets[j]) <= clear_mm * 1e-9:
                    aimed[j] = rho, hit
                    continue
                lo, a, hi, b = brackets[j]
                if not a < hit.radius_mm < b:
                    raise PupilError("STOP_MAPPING_INVALID", "non-monotone stop mapping while aiming")
                brackets[j] = ((rho, hit.radius_mm, hi, b) if hit.radius_mm < targets[j] else (lo, a, rho, hit.radius_mm))
            if len(aimed) == count:
                return [aimed[j] for j in range(count)]
        raise PupilError("STOP_MAPPING_INVALID", "the equal-area stop aim did not converge")


def working_f(project: dict, source: str, plane: str, stop: dict, conjugate: dict, wave: float,
              efno: OperandFile | None = None, focus_mm: float = 0.0, session: Any = None) -> dict:
    project, stop, conjugate = on_design_z(project, source, stop, conjugate)
    doc = prepare(project, source, plane, stop, conjugate, wave)
    paraxial = first_order(doc, source, plane, wave)
    efl = paraxial["system"]["efl_mm"]
    if efl is None or efl <= 0:
        raise PupilError("PUPIL_GEOMETRY", "a positive finite effective focal length is required")
    vertex = front_vertex(paraxial["elements"])
    distance = "inf" if conjugate["kind"] == fg.INFINITE else vertex - conjugate["object_point_mm"][2]
    probe = AxialPupil(doc, source, plane, wave, session)
    report = {"status": "EVALUATED", "wavelength_nm": wave, "source_id": source, "observation_id": plane,
              "distance_mm": distance, "focus_mm": focus_mm, "first_vertex_z_mm": vertex,
              "input_system_aperture": project.get("system_aperture"),
              "aperture": doc["system_aperture"], "efl_mm": efl, "marginal": None,
              "paraxial_basis": "EFL / paraxial entrance diameter of the physical stop",
              "efno": None}
    if efno is not None:
        try:
            report["efno"] = efno_series(efno, wave, distance, focus_mm)
        except PupilError as exc:
            # A missing external setting must not erase a usable native measurement.
            report.update(status="NOT_EVALUATED", efno_error=exc.as_dict())
    try:
        report["marginal"] = probe.rim()
    except PupilError as exc:
        report.update(status="NOT_EVALUATED", error=exc.as_dict())
    report["paraxial_f_number"] = efl / (2 * probe.radius_mm) if probe.radius_mm else None
    return report
