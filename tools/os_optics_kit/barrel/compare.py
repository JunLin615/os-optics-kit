"""What the barrel takes from the light: the same launched rays traced by the Engine without and with it.

Both sides come from the housed Project: the bare side is that Project with the barrel removed. Per light source one launch is
fixed on the bare side and used on both, and the two traces are compared only when the Engine reports the same origins,
directions and weights for every ray. ``os_optics.local.trace_system_pupil`` traces each ray through the real surfaces of the
scene, the barrel's facets among them, and names the surface where each one ends; a loss is given to the barrel, and to one of
its walls, on that evidence only.

Three launches:

* ``ENTRANCE_PUPIL``: the Project declares a ``system_aperture``. Its entrance pupil is resolved once, on the bare side, and
  filled with rays of equal area;
* ``BEAM_PROFILE``: no declared pupil and a collimated Gaussian beam. Rays of equal power sample the beam's 1/e^2 profile,
  parallel to its axis;
* ``FILLED_BEAM``: a beam diameter given by the user instead. Rays of equal area fill it, parallel to the source's axis.

Anything else (a diverging beam without a declared pupil, an extended emitter, light that starts inside the barrel) is reported
``UNAVAILABLE`` with the reason, and its numbers are absent."""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass
from typing import Any, Sequence

from .. import geometry3d as g
from .. import workflow_common as wc
from . import derive, envelope, wall

#: Where a traced path can end with its fate known. Any other ending leaves the ray's light undecided.
KNOWN_ENDS = frozenset({"ESCAPED", "CLIPPED", "ABSORBED", "DETECTED", "BLOCKED_BY_BACK_SIDE", "OUTSIDE_ACCEPTANCE", "ZERO_POWER"})
#: A beam is launched as parallel rays only when its span is this small a part of its Rayleigh range (its radius then changes by
#: less than 0.5%).
PARALLEL_SHARE = 0.1
GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))
MIN_RAYS = 8
MAX_RAYS = 4096
#: What this report never states, and why.
UNAVAILABLE = (
    {"quantity": "beam_power", "code": "FACETS_DO_NOT_REDUCE_BEAM_POWER", "message":
     "the power of a Gaussian beam on an observation plane, and every metric made from it, is not reduced by a facet its edge meets "
     "while its chief ray passes: a normal run of the housed Project can show the bare power"},
    {"quantity": "relative_illumination", "code": "NOT_COMPUTED_HERE", "message":
     "the detected fractions of two fields hold for this launch only. The Engine's sensor imaging takes the barrel's walls as "
     "obstacles: give 'os-optics project sensor-imaging' one request for both Projects. Its radiometry (relative_illumination) refuses "
     "facet solids"},
    {"quantity": "wall_scatter", "code": "WALLS_ABSORB", "message":
     "the walls absorb every ray: scatter, wall reflections and ghosts are not modelled"},
)


class _Unavailable(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class _Launch:
    basis: str
    bare: dict[str, Any]
    housed: dict[str, Any]
    coordinates: list[tuple[float, float]]
    #: the pose in the design frame of the frame the two copies are traced in
    traced: envelope.Frame
    pupil: dict[str, Any]
    unit: str
    note: str


def compare(document: dict[str, Any], *, monitors: Sequence[str] = (), sources: Sequence[str] = (),
            rays: int = 96, beam_diameter: float | None = None) -> dict[str, Any]:
    """The report's comparison part for a housed Project whose barrels are ``CURRENT``."""

    from os_optics.local import EvaluationSession

    if not MIN_RAYS <= rays <= MAX_RAYS:
        raise wc.WorkflowError("BAD_ARGUMENT", f"--rays is from {MIN_RAYS} to {MAX_RAYS}")
    barrels = derive.find(document)
    lenses = [i for b in barrels for i in b.lenses]
    bare = derive.without(document, barrels)
    layouts = {b.instance_id: envelope.read(bare, b.lenses) for b in barrels}
    if beam_diameter is not None and (beam_diameter <= 0.0 or bare.get("system_aperture") is not None):
        raise wc.WorkflowError("BAD_ARGUMENT", "--beam-diameter is a positive length" if beam_diameter <= 0.0 else
                               "the Project declares its entrance pupil (system_aperture): leave out --beam-diameter")
    planes = _monitors(bare, monitors)
    lit = _sources(bare, sources)
    sessions = (EvaluationSession(), EvaluationSession())
    fields = [_field(bare, document, source, barrels, layouts, planes, rays, beam_diameter, sessions) for source in lit]
    complete = all(f["status"] == "COMPARED" for f in fields)
    return {"status": "COMPARED" if complete else "INCOMPLETE", "lenses": lenses,
            "normalization": "fractions are of the power launched per field and wavelength; every ray of one line carries the same "
                             "power",
            "fields": fields, "unavailable": [dict(u) for u in UNAVAILABLE]}


# ------------------------------------------------------------------------------------------------------ what is compared

def _monitors(document: dict[str, Any], named: Sequence[str]) -> list[dict[str, Any]]:
    """The observation planes a ray may be counted on: the named ones, or all (``_beyond`` then picks per field)."""

    planes = {o["observation_id"]: o for o in document.get("observations") or ()}
    unknown = [i for i in named if i not in planes]
    if unknown or not planes:
        raise wc.WorkflowError("MONITOR_NOT_FOUND", (f"no observation {unknown[0]!r} in the Project" if unknown else
                               "the Project has no observation plane to count the light on") + "; its observations are "
                               f"{', '.join(planes) or 'none'}", observations=sorted(planes))
    return [planes[i] for i in named or planes]


def _beyond(planes: list[dict[str, Any]], source: dict[str, Any], trace: dict[str, Any], launch: _Launch,
            barrels: list[derive.Barrel], layouts: dict[str, envelope.Layout]) -> list[str]:
    """The planes behind every housed lens as this source's light runs (light counted before them was not through them), and
    behind the barrels too when there are such: a plane inside a barrel counts light that a later wall still stops."""

    behind, clear = set(range(len(planes))), set(range(len(planes)))
    for barrel in barrels:
        layout = layouts[barrel.instance_id]
        heights = [layout.frame.local(p["pose"]["position_mm"])[2] for p in planes]
        lenses = min(h.extent.z0 for h in layout.housed), max(h.extent.z1 for h in layout.housed)
        ends = barrel.steps[0].z0, barrel.steps[-1].z1
        forward = _forward(source, trace, launch, layout)
        for kept, (front, back) in ((behind, lenses), (clear, ends)):
            kept &= {k for k, z in enumerate(heights) if (z >= back if forward else z <= front)}
    return [planes[k]["observation_id"] for k in sorted(clear or behind)]


def _forward(source: dict[str, Any], trace: dict[str, Any], launch: _Launch, layout: envelope.Layout) -> bool:
    """Whether the light runs along the barrel's +Z: as the traced rays arrive at its lenses (a mirror may have turned them),
    or as the source shines when none does."""

    along = 0.0
    for path in (p for ray in trace["rays"] for p in ray["paths"]):
        for s in path["segments"]:
            if any((s.get("end_surface_id") or "").startswith(e.surface_prefix) for e in layout.elements):
                run = g.rotate(launch.traced.quaternion_wxyz, g.sub(s["end_mm"], s["start_mm"]))
                along += float(s["power_start_W"]) * g.dot(run, layout.frame.axis)
    return (along or g.dot(_shines(source), layout.frame.axis)) >= 0.0


def _shines(source: dict[str, Any]) -> tuple[float, float, float]:
    return g.rotate(source["nominal_pose"]["quaternion_wxyz"], (0.0, 0.0, 1.0))


def _sources(document: dict[str, Any], named: Sequence[str]) -> list[dict[str, Any]]:
    sources = [c for c in document["components"] if c.get("optical_role") == "source"]
    ids = [c["instance_id"] for c in sources]
    unknown = [i for i in named if i not in ids]
    if unknown or not sources:
        raise wc.WorkflowError("SOURCE_NOT_FOUND", (f"no light source {unknown[0]!r} in the Project" if unknown else
                               "the Project has no light source to trace") + f"; its sources are {', '.join(ids) or 'none'}")
    return [c for c in sources if not named or c["instance_id"] in named]


def _field(bare: dict[str, Any], housed: dict[str, Any], source: dict[str, Any], barrels: list[derive.Barrel],
           layouts: dict[str, envelope.Layout], planes: list[dict[str, Any]], rays: int, beam_diameter: float | None,
           sessions: tuple[Any, Any]) -> dict[str, Any]:
    from os_optics.local import LocalRunError, trace_system_pupil

    source_id = source["instance_id"]
    row: dict[str, Any] = {"source_id": source_id}
    layout = layouts[barrels[0].instance_id]
    try:
        for barrel in barrels:
            _outside(source, layouts[barrel.instance_id].frame, barrel)
        launch = _launch(bare, housed, source, layout.frame, rays, beam_diameter)
        traces = [trace_system_pupil(doc, source_id=source_id, pupil_coordinates=launch.coordinates, session=session)
                  for doc, session in zip((launch.bare, launch.housed), sessions, strict=True)]
        beyond = _beyond(planes, source, traces[0], launch, barrels, layouts)
        if not beyond:
            raise _Unavailable("MONITOR_NOT_BEYOND_LENSES", "no chosen observation plane stands behind the housed lenses along this "
                               "light: add one, or name one with --monitor")
    except _Unavailable as exc:
        return {**row, "status": "UNAVAILABLE", "code": exc.code, "message": str(exc)}
    except (LocalRunError, ValueError) as exc:
        return {**row, "status": "UNAVAILABLE", "code": "ENGINE_REFUSED", "message": f"the Engine does not trace this field: {exc}"}
    row.update({"monitors": beyond, "launch": {"basis": launch.basis, "rays_per_wavelength": rays, "note": launch.note,
                                               **launch.pupil}})
    if launch.pupil.get("object_conjugate") == "FINITE":
        x, y, _ = layout.frame.local(source["nominal_pose"]["position_mm"])
        row["object_height_mm"] = round(math.hypot(x, y), 9)
    else:
        angle = g.angle_deg(_shines(source), layout.frame.axis)
        row["field_angle_deg"] = round(min(angle, 180.0 - angle), 6)
    _matched(source_id, traces)
    issues = [{"side": side, "code": i.get("code"), "message": i.get("message")}
              for side, trace in zip(("bare", "housed"), traces, strict=True) for i in trace["issues"]]
    lines: dict[float, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for before, after in zip(traces[0]["rays"], traces[1]["rays"], strict=True):
        lines.setdefault(float(before["wavelength_nm"]), []).append((before, after))
    row["wavelengths"] = [_line(w, pairs, launch, barrels, layouts, beyond) for w, pairs in lines.items()]
    row["status"] = "COMPARED" if all("lost_fraction" in w for w in row["wavelengths"]) else "UNRESOLVED"
    if issues:
        row["engine_issues"] = wc.bounded(issues, derive.LIST_LIMIT)
    return row


def _matched(source_id: str, traces: Sequence[dict[str, Any]]) -> None:
    """The common launch, checked on what the Engine reports it traced."""

    keys = ("pupil_coordinate", "wavelength_nm", "spectral_weight", "origin_mm", "direction")
    before, after = ([tuple(str(r[k]) for k in keys) for r in t["rays"]] for t in traces)
    if before != after:
        raise wc.WorkflowError("LAUNCH_MISMATCH", f"the Engine launched different rays from {source_id} without and with the barrel: "
                               "their difference is not the barrel's, and nothing is reported")


# ------------------------------------------------------------------------------------------------------ the common launch

def _launch(bare: dict[str, Any], housed: dict[str, Any], source: dict[str, Any], frame: envelope.Frame, rays: int,
            beam_diameter: float | None) -> _Launch:
    model = source.get("source_model") or {}
    if model.get("model_kind") != "GAUSSIAN_BEAM":
        raise _Unavailable("SOURCE_UNSUPPORTED", f"{source['instance_id']} is a {model.get('model_kind')} source: its rays cannot be "
                           "matched one by one. Run both Projects and compare 'os-optics results sampled-light'")
    if bare.get("system_aperture") is not None:
        return _pupil_launch(bare, housed, source, rays)
    return _beam_launch(bare, housed, source, model, frame, rays, beam_diameter)


def _disc(rays: int) -> list[tuple[float, float]]:
    """``(share of the area inside, angle)`` of rays that each stand for the same area of a disc."""

    return [((k + 0.5) / rays, k * GOLDEN_ANGLE) for k in range(rays)]


def _pupil_launch(bare: dict[str, Any], housed: dict[str, Any], source: dict[str, Any], rays: int) -> _Launch:
    from os_optics.local import system_aperture_analysis

    pupil = system_aperture_analysis(bare, source_id=source["instance_id"])
    radius, z = float(pupil["entrance_pupil_radius_mm"]), float(pupil["entrance_pupil_z_mm"])
    fixed = {"kind": "ENTRANCE_PUPIL_DIAMETER", "value": 2.0 * radius, "object_conjugate": pupil["object_conjugate"],
             "entrance_pupil_z_mm": z, "primary_wavelength_nm": pupil["primary_wavelength_nm"]}
    copies = [_with_aperture(doc, fixed) for doc in (bare, housed)]
    coordinates = [(math.sqrt(s) * math.cos(a), math.sqrt(s) * math.sin(a)) for s, a in _disc(rays)]
    same = envelope.Frame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0))
    return _Launch("ENTRANCE_PUPIL", copies[0], copies[1], coordinates, same,
                   {"declared": pupil["kind"], "object_conjugate": pupil["object_conjugate"], "entrance_pupil_radius_mm": radius,
                    "entrance_pupil_z_mm": z}, "entrance pupil radii",
                   "the declared entrance pupil, resolved without the barrel, filled with rays of equal area and equal power")


def _beam_launch(bare: dict[str, Any], housed: dict[str, Any], source: dict[str, Any], model: dict[str, Any],
                 frame: envelope.Frame, rays: int, beam_diameter: float | None) -> _Launch:
    from os_optics.local import GaussianBeamSourceV1

    quaternion = list(frame.quaternion_wxyz)
    if g.dot(_shines(source), frame.axis) < 0.0:  # the light runs against the lens axis: the traced frame is turned about local X
        quaternion = g.qmul(quaternion, (0.0, 1.0, 0.0, 0.0))
    traced = envelope.Frame.of(frame.position_mm, quaternion)
    wx = float(model["waist_radius_mm"])
    wy = float(model.get("waist_radius_y_mm") or wx)
    wavelengths = [float(w) for w in GaussianBeamSourceV1.model_validate_json(json.dumps(model)).wavelengths_nm]
    quality = max(float(model["m2"]), float(model.get("m2_y") or model["m2"]))
    span = max(abs(float(model["waist_position_mm"])) + 2.0 * g.norm(g.sub(source["nominal_pose"]["position_mm"], frame.position_mm)),
               1e-9)
    if beam_diameter is None:
        rayleigh = math.pi * min(wx, wy) ** 2 / (quality * max(wavelengths) * 1e-6)
        if span > PARALLEL_SHARE * rayleigh:
            raise _Unavailable("PUPIL_NOT_DECLARED", f"{source['instance_id']} is not a collimated beam here (Rayleigh range "
                               f"{rayleigh:.3g} mm) and the Project declares no system_aperture: declare the entrance pupil the "
                               "field fills, or give --beam-diameter for a parallel beam")
    copies = [_with_aperture(_placed(doc, traced), None) for doc in (bare, housed)]
    placed = next(c for c in copies[0]["components"] if c["instance_id"] == source["instance_id"])
    position, turn = placed["nominal_pose"]["position_mm"], placed["nominal_pose"]["quaternion_wxyz"]
    e1, e2, direction = g.frame(turn)
    if direction[2] < 0.05:
        raise _Unavailable("SOURCE_NOT_ALONG_AXIS", f"{source['instance_id']} does not shine along the barrel's axis (it may reach it "
                           "by a mirror): declare a system_aperture for the field")
    coordinates = []
    for share, angle in _disc(rays):
        if beam_diameter is None:  # the 1/e^2 radii inside which a Gaussian beam carries that share
            rx, ry = (math.sqrt(-0.5 * math.log(1.0 - share)) * w for w in (wx, wy))
        else:
            rx = ry = math.sqrt(share) * beam_diameter / 2.0
        across = g.add(g.scale(e1, rx * math.cos(angle)), g.scale(e2, ry * math.sin(angle)))
        point = g.sub(across, g.scale(direction, across[2] / direction[2]))
        coordinates.append((position[0] + point[0], position[1] + point[1]))
    fixed = {"kind": "ENTRANCE_PUPIL_DIAMETER", "value": 2.0, "object_conjugate": "INFINITE", "entrance_pupil_z_mm": position[2],
             "primary_wavelength_nm": wavelengths[0]}
    copies = [_with_aperture(doc, fixed) for doc in copies]
    if beam_diameter is not None:
        return _Launch("FILLED_BEAM", copies[0], copies[1], coordinates, traced, {"beam_diameter_mm": beam_diameter}, "mm",
                       "a parallel beam of the stated diameter along the source's axis, filled with rays of equal area and equal power")
    return _Launch("BEAM_PROFILE", copies[0], copies[1], coordinates, traced, {"beam_radius_mm": [wx, wy]}, "mm",
                   "the collimated beam's 1/e^2 profile, as parallel rays of equal power; its diffraction is left out")


def _with_aperture(document: dict[str, Any], aperture: dict[str, Any] | None) -> dict[str, Any]:
    out = {k: copy.deepcopy(v) for k, v in document.items() if k not in ("system_aperture", "targets", "design_intent")}
    out["targets"] = []
    if aperture is not None:
        out["system_aperture"] = aperture
    return out


def _placed(document: dict[str, Any], frame: envelope.Frame) -> dict[str, Any]:
    """The Project moved as one rigid body so that ``frame`` becomes the design frame."""

    w, x, y, z = frame.quaternion_wxyz
    out = copy.deepcopy(document)
    for pose in [c["nominal_pose"] for c in out["components"]] + [o["pose"] for o in out.get("observations") or ()]:
        turned = g.qmul((w, -x, -y, -z), pose["quaternion_wxyz"])
        size = math.sqrt(sum(c * c for c in turned))
        pose["position_mm"] = list(frame.local(pose["position_mm"]))
        pose["quaternion_wxyz"] = [c / size for c in turned]
    return out


def _outside(source: dict[str, Any], frame: envelope.Frame, barrel: derive.Barrel) -> None:
    """The rays start in the plane of the source: inside the barrel's length, its entrance would never be tested."""

    z = frame.local(source["nominal_pose"]["position_mm"])[2]
    front, back = barrel.steps[0].z0, barrel.steps[-1].z1
    if front <= z <= back:
        inside = z - front if g.dot(_shines(source), frame.axis) >= 0.0 else back - z
        raise _Unavailable("LAUNCH_INSIDE_BARREL", f"{source['instance_id']} starts {inside:.4g} mm behind the barrel's entrance, so the "
                           "entrance would never be tested: move the source back along its beam")


# ------------------------------------------------------------------------------------------------------ one field, one line

def _line(wavelength: float, pairs: list[tuple[dict[str, Any], dict[str, Any]]], launch: _Launch, barrels: list[derive.Barrel],
          layouts: dict[str, envelope.Layout], planes: list[str]) -> dict[str, Any]:
    count = len(pairs)
    prefixes = {e.element_id: e.surface_prefix for b in barrels for e in layouts[b.instance_id].elements}
    classes = dict.fromkeys(("newly_blocked", "bypassing_blocked", "bypassing_remaining", "already_lost", "unresolved"), 0)
    lost_before: dict[str, int] = {}
    on_wall: dict[tuple[str, str], list[tuple[list[dict[str, Any]], float]]] = {}
    arriving: dict[str, list[Any]] = {"bare": [], "housed": []}
    launched = power = kept = 0.0
    unattributed = 0
    for before, after in pairs:
        if _open(before) or _open(after):
            classes["unresolved"] += 1
            continue
        launched += _launched(before)
        reached, stays = _detected(before, planes), _detected(after, planes)
        power += reached
        kept += stays
        if stays > 0.0:
            arriving["housed"].append(after["pupil_coordinate"])
        if reached <= 0.0:
            classes["already_lost"] += 1
            where = _end(before)
            lost_before[where] = lost_before.get(where, 0) + 1
            continue
        arriving["bare"].append(before["pupil_coordinate"])
        seen = {s.get("end_surface_id") or "" for p in before["paths"] for s in p["segments"]}
        bypassing = any(not any(s.startswith(prefix) for s in seen) for prefix in prefixes.values())
        if stays < reached * (1.0 - 1e-9):
            hits = _wall_hits(after, barrels)
            stopped = sum(float(s["power_start_W"]) for ends in hits.values() for s in ends)
            for key, ends in hits.items():  # a split ray may end on two walls: each has its share of the loss
                on_wall.setdefault(key, []).append((ends, (reached - stays) * sum(float(s["power_start_W"]) for s in ends) / stopped))
            unattributed += not hits
        if stays <= 0.0:
            classes["bypassing_blocked" if bypassing else "newly_blocked"] += 1
        elif bypassing:
            classes["bypassing_remaining"] += 1
    row: dict[str, Any] = {"wavelength_nm": wavelength, "rays": count, "classes": classes}
    if lost_before:
        row["already_lost_at"] = [{"surface_id": k, "rays": n} for k, n in sorted(lost_before.items(), key=lambda i: -i[1])]
    if on_wall:
        row["blocked_by"] = [_blocked(key, hits, launch, layouts[key[0]].frame, launched) for key, hits in sorted(on_wall.items(), key=lambda i: -len(i[1]))]
    if unattributed:
        row["loss_without_evidence_rays"] = unattributed
    if classes["unresolved"]:
        row["note"] = "the Engine did not follow every ray to its end: no fraction is stated"
        return row
    row.update({"launched_power_W": launched, "bare_power_W": power, "housed_power_W": kept,
                "bare_fraction": power / launched, "housed_fraction": kept / launched, "lost_fraction": (power - kept) / launched,
                "fraction_step": 1.0 / count})
    if power > 0.0:
        row["lost_share_of_bare"] = (power - kept) / power
    row["pupil"] = {"unit": launch.unit, **{side: _spread(points) for side, points in arriving.items() if points}}
    return row


def _open(ray: dict[str, Any]) -> bool:
    return not ray["paths"] or any(p["termination"] not in KNOWN_ENDS for p in ray["paths"])


def _launched(ray: dict[str, Any]) -> float:
    return sum(float(p["segments"][0]["power_start_W"]) for p in ray["paths"] if p.get("parent_path_id") is None and p["segments"])


def _detected(ray: dict[str, Any], planes: Sequence[str]) -> float:
    """The ray's power on the plane that gets most of it (planes behind each other would count one ray twice)."""

    on = {p: 0.0 for p in planes}
    for crossing in ray["observations"]:
        if crossing["counted"] and crossing["observation_id"] in on:
            on[crossing["observation_id"]] += float(crossing["power_W"])
    return max(on.values())


def _end(ray: dict[str, Any]) -> str:
    """The surface the ray's (strongest) path ends on, or how it ends when it ends on none."""

    path = max(ray["paths"], key=lambda p: float(p["segments"][-1]["power_start_W"]) if p["segments"] else 0.0)
    return path.get("termination_surface_id") or "passes no monitor"


def _wall_hits(ray: dict[str, Any], barrels: list[derive.Barrel]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """``(part, zone)`` of every barrel wall one of the ray's paths ends on, with those paths' last segments (unpolarized light
    is traced as two paths on one line: they are one ray)."""

    hits: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for path in ray["paths"]:
        surface = path.get("termination_surface_id") or ""
        for barrel in barrels:
            if surface.startswith(f"{barrel.instance_id}/"):
                index = wall.zone_of(surface, barrel.segments)
                zone = barrel.zones[index].name if index is not None and index < len(barrel.zones) else "unnamed"
                hits.setdefault((barrel.instance_id, zone), []).append(path["segments"][-1])
    return hits


def _blocked(key: tuple[str, str], hits: list[tuple[list[dict[str, Any]], float]], launch: _Launch, frame: envelope.Frame,
             launched: float) -> dict[str, Any]:
    ends = [g.add(launch.traced.position_mm, g.rotate(launch.traced.quaternion_wxyz, s["end_mm"])) for on, _ in hits for s in on]
    heights = [frame.local(end)[2] for end in ends]
    return {"part_id": key[0], "zone": key[1], "rays": len(hits), "power_W": sum(p for _, p in hits),
            "fraction": sum(p for _, p in hits) / launched if launched else 0.0, "z_mm": [round(min(heights), 6), round(max(heights), 6)]}


def _spread(points: list[Any]) -> dict[str, Any]:
    xs, ys = [float(p[0]) for p in points], [float(p[1]) for p in points]
    return {"centroid": [sum(xs) / len(xs), sum(ys) / len(ys)], "x": [min(xs), max(xs)], "y": [min(ys), max(ys)]}
