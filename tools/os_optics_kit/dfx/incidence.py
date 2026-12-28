"""DFM measurements of the angles the light meets each lens surface at, from the rays a saved run recorded.

``measure(parts, bodies, rays)`` reads the run's ``ray_data.json`` (``RunRays``, prepared by ``inputs``): the chief ray
and the pupil rays of every traced path, each with the surfaces it met, its points and its directions. It traces
nothing. At each crossing of an air-to-glass surface the normal comes from the surface the Project states, at the
recorded point in the body's own frame. Two metrics per surface:

* ``coating_incidence_deg``: the largest angle in air between a recorded ray and the normal. A ray arriving through the
  glass counts with the angle it leaves at, so both faces of a lens read alike;
* ``coating_range_excess_deg``: how far the recorded angles leave the range the surface's coating record states.

The rays are a sample: the Engine's pupil rays lie on rings that carry equal power, the outermost near 1.2 beam radii.
Light farther out meets a steeper surface. Every row with a value says how far out the rays reach against the clear
radius (``Measurement.covers``, ``details.covered_fraction_of_clear_radius``): nothing is extrapolated beyond them. Where the
run did not record every ray (a summary file, a source without recorded rays, an extended emitter), or did not follow some of its rays to the
surface (they part from the chief ray, as at another lenslet or past the rim of a small lens), the value is a lower
bound, which can break a limit but never meet it.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from ..cad.lens_model import CIRCLE, BodyFace, Coating, GlassBody, LensPart, LensSurface
from . import surface_metrics as sm
from .dfm import FAMILY, _computed, _place, _surface_context, _surface_subject, _text
from .model import (
    BOUNDED, EXACT, MISSING_INPUT, NOT_APPLICABLE, SURFACE, UNRESOLVED, Measurement, MetricDef, Subject,
)

INCIDENCE = "coating_incidence_deg"
EXCESS = "coating_range_excess_deg"
#: Distance (mm) a recorded point may lie off the surface it names: farther, the run used another geometry.
OFF_SURFACE_MM = 1e-3
#: An angle outside a coating's range by no more than this (deg) is rounding.
ANGLE_ROUNDING_DEG = 1e-9
#: The end of a pupil ray that stops at its last surface (an aperture, total internal reflection).
_STOPPED = "STOPPED_AT_SURFACE"
#: The end of a pupil ray that would next reach another surface than its chief ray: the Engine records it no further.
_PARTED = "NOT_FOLLOWED"
#: The surface ids the ray document gives an observation plane: ``observation/<observation id>``.
OBSERVATION_PREFIX = "observation/"

_CONTEXT = ("surface_shape", "material", "element_shape", "outline_diameter_mm", "clear_diameter_mm", "coating_kind")
_RAYS = ("Rays: the chief ray and the pupil rays of every path in the saved run's ray_data.json, all sources and "
         "wavelengths. The check excludes reference steps (chief.physical[k] = false), rays stopped at the surface "
         "and rays reflected inside the glass. The value holds for "
         "these rays only (details: their number, the largest ray height and the clear radius). BOUNDED from below "
         "when the run did not record every ray, or did not follow a ray that parts from its chief ray on to the "
         "surface (a ray a branch of its path records again from there, such as the light beside a lens smaller than "
         "the beam, is followed). NOT_EVALUATED without a saved run that is CURRENT for the Project, "
         "and where no recorded ray crosses the surface. Air-to-glass surfaces only. ")
_KIND = ("Context: coating_kind is the kind of the coating record the Project puts on the surface (NONE: no coating "
         "stated).")

METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        INCIDENCE, FAMILY, SURFACE, "deg", "Largest angle of incidence",
        "Largest angle, in air, between a recorded ray and the surface normal where the ray crosses the surface: the "
        "arriving direction of light that comes from air, the leaving direction of light that comes through the glass. "
        "The normal is that of the surface the Project states, at the recorded point. " + _RAYS + _KIND, _CONTEXT),
    MetricDef(
        EXCESS, FAMILY, SURFACE, "deg", "Incidence outside the coating's stated range",
        "How far the recorded angles leave the range valid_aoi_deg of the coating record: the largest of 0, the "
        "largest angle minus max_deg, and min_deg minus the smallest angle. The angle is the one in air, or, for a "
        "record with aoi_reference INCIDENT_MEDIUM, the arriving angle in the medium the ray comes from. "
        "NOT_APPLICABLE without a coating; NOT_EVALUATED for a record that states a single design angle (it gives no "
        "range around it). " + _RAYS + _KIND, _CONTEXT),
)


@dataclass(frozen=True)
class RunRays:
    """The ray document of the saved run (``ray_data.json``), or why there is none to read (``reason``, ``message``).
    ``sources``: the Project's light sources."""

    document: Mapping[str, Any] | None = None
    reason: str = "NO_SAVED_RUN"
    message: str = "No saved run was given: check a run directory (os-optics project run --out-dir RUN) as the source."
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Crossing:
    """One ray at one surface: its angle in air, the arriving angle, the point in the body's frame and the ray."""

    air_deg: float
    arriving_deg: float
    x: float
    y: float
    ray: dict[str, Any]


@dataclass
class _Tally:
    crossings: list[_Crossing] = field(default_factory=list)
    stopped: int = 0
    internal: int = 0
    off_surface_mm: float | None = None
    unfollowed: bool = False


# --------------------------------------------------------------------------------------------- geometry

def _to_local(q: Sequence[float], v: Sequence[float]) -> tuple[float, float, float]:
    """``v`` in the frame a unit quaternion ``q`` (w, x, y, z) turns into the design frame."""

    w, x, y, z = q
    a, b, c = v
    return ((1 - 2 * (y * y + z * z)) * a + 2 * (x * y + w * z) * b + 2 * (x * z - w * y) * c,
            2 * (x * y - w * z) * a + (1 - 2 * (x * x + z * z)) * b + 2 * (y * z + w * x) * c,
            2 * (x * z + w * y) * a + 2 * (y * z - w * x) * b + (1 - 2 * (x * x + y * y)) * c)


def _normal(surface: LensSurface, x: float, y: float) -> tuple[float, float, float]:
    """The normal of ``LensSurface.profile_sag`` at ``(x, y)``, toward +z and not of unit length: ``(-z', 1)`` times the
    conic's root, which a vertical tangent leaves finite."""

    rho = surface.rho(x, y)
    if rho == 0.0 or surface.held(x, y) != (x, y):  # the vertex, or the flat annulus beyond an own edge
        return 0.0, 0.0, 1.0
    c = surface.curvature
    root = math.sqrt(max(0.0, 1.0 - (1.0 + surface.conic) * c * c * rho * rho))
    polynomial = surface.linear + sum((4 + 2 * n) * a * rho ** (3 + 2 * n)
                                      for n, a in enumerate(surface.coefficients))
    slope = c * rho + root * polynomial
    along_x = 0.0 if surface.cylinder_axis == "X" else x / rho
    along_y = 0.0 if surface.cylinder_axis == "Y" else y / rho
    return -slope * along_x, -slope * along_y, root


def _angle(a: Sequence[float], b: Sequence[float]) -> float:
    """The angle in degrees between a line along ``a`` and one along ``b`` (0 to 90)."""

    cross = math.hypot(a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    return math.degrees(math.atan2(cross, abs(sum(p * q for p, q in zip(a, b)))))


# --------------------------------------------------------------------------------------------- reading the rays

@dataclass(frozen=True)
class _Face:
    body: GlassBody
    face: BodyFace
    front: bool


def _faces(bodies: Sequence[GlassBody]) -> dict[str, _Face]:
    """The outer faces of the placed bodies by the surface id of the ray document: ``L1/S1``, a compound's member
    ``OBJ/L4-S1`` (an array's cell ``OBJ/LA_0_1-S1``)."""

    out: dict[str, _Face] = {}
    for body in bodies:
        prefix = f"{body.instance_id}/" + ("" if body.cell_id is None else f"{body.cell_id}-")
        for face, front in ((body.front, True), (body.back, False)):
            out[prefix + face.surface_id] = _Face(body, face, front)
    return out


def _rays(path: Mapping[str, Any]) -> Iterator[tuple[Mapping[str, Any], str, str | None]]:
    """``(record, name, the surface the ray stops at)`` of the path's chief ray and pupil rays."""

    yield path["chief"], "chief", path.get("termination_surface_id")
    for ray in (path.get("pupil") or {}).get("rays") or ():
        yield ray, f"pupil {ray.get('ray_index')}", ray.get("end_surface_id") if ray.get("end") == _STOPPED else None


def _cross(at: _Face, point: Sequence[float], arriving: Sequence[float], leaving: Sequence[float],
           ray: dict[str, Any], tally: _Tally) -> None:
    """Add one ray at one surface to its tally."""

    body, surface = at.body, at.face.surface
    assert surface is not None
    x, y, z = _to_local(body.quaternion_wxyz, [p - o for p, o in zip(point, body.position_mm)])
    sag = surface.sag(x, y)
    off = math.inf if sag is None else abs(z - float(at.face.vertex_z_mm) - sag)
    if off > OFF_SURFACE_MM:
        tally.off_surface_mm = max(off, tally.off_surface_mm or 0.0)
        return
    normal = _normal(surface, x, y)
    outward = -1.0 if at.front else 1.0
    inward, outgoing = (_to_local(body.quaternion_wxyz, d) for d in (arriving, leaving))
    if outward * sum(a * b for a, b in zip(inward, normal)) < 0:  # from air
        air = _angle(inward, normal)
    elif outward * sum(a * b for a, b in zip(outgoing, normal)) > 0:  # out of the glass
        air = _angle(outgoing, normal)
    else:
        tally.internal += 1
        return
    tally.crossings.append(_Crossing(air, _angle(inward, normal), x, y, ray))


def body_id(part: LensPart) -> str:
    """The ``GlassBody.element_id`` of the body ``part`` belongs to (without ``:Gn``)."""

    source = part.source
    return source.component_id if source.member_id is None else f"{source.component_id}/{source.member_id}"


def air_faces(bodies: Sequence[GlassBody]) -> set[tuple[str, str]]:
    """``(body id, surface id)`` of every surface with air on one side."""

    return {(b.element_id, face.surface_id) for b in bodies for face in (b.front, b.back)}


def _first_met(surface_ids: Sequence[str | None]) -> str | None:
    """The surface a branch's ray meets first after the branch point (step 0): the first step that is not an observation
    plane, which samples the light where it crosses and leaves it unchanged (a monitor between the lens the light passes
    beside and the next one is recorded before that lens)."""

    return next((i for i in surface_ids[1:] if i and not i.startswith(OBSERVATION_PREFIX)), None)


def _continued(branches: Sequence[Mapping[str, Any]]) -> set[tuple[Any, str]]:
    """``(ray index, surface)`` of the pupil rays the ``branches`` of a path record from the surface they meet first after
    the branch point (step 0 of a branch is that point, its parent's; ``_first_met``). A ray its path does not follow
    because it parts from the chief ray -- the light beside a lens smaller than the beam -- goes on in such a branch when
    the Engine traces that light as a beam of its own: the same pupil sample (``ray_index``), meeting the surface the
    parent named as the one it would reach next."""

    return {(ray.get("ray_index"), met) for branch in branches for ray in (branch.get("pupil") or {}).get("rays") or ()
            if (met := _first_met(ray.get("surface_ids") or ())) is not None}


def _unfollowed(path: Mapping[str, Any], faces: Mapping[str, _Face], parent: set[str],
                continued: Collection[tuple[Any, str]] = ()) -> set[str]:
    """The surfaces that rays of ``path`` reach without a recorded point. A pupil ray that parts from the chief ray ends
    before the lens body it would meet next; from there it may go on to every later surface of the chief ray, unless a
    branch of the path records it from that body on (``continued``: ``_continued`` of the path's branches). A branch
    lacks the rays its ``parent`` path (its set of these surfaces) lost before the branch."""

    ids = [i for i in path["chief"]["surface_ids"] if i]
    if path["chief"]["surface_ids"][0] in parent:
        return set(ids)
    out: set[str] = set()
    for ray in (path.get("pupil") or {}).get("rays") or ():
        met = ray.get("next_surface_id")
        if ray.get("end") != _PARTED or met not in faces or (ray.get("ray_index"), met) in continued:
            continue
        out |= {i for i, at in faces.items() if at.body is faces[met].body}
        known = met if met in ids else ray.get("end_surface_id")
        out.update(ids[ids.index(known) + 1:] if known in ids else ids)
    return out


def _collect(bodies: Sequence[GlassBody], document: Mapping[str, Any]) -> dict[tuple[str, str], _Tally]:
    """``(element id without :Gn, surface id)`` -> the recorded rays at it, over every placed cell."""

    faces = _faces(bodies)
    tallies: dict[tuple[str, str], _Tally] = {}
    parents = {path["path_id"]: path.get("parent_path_id") for path in document.get("paths") or ()}
    branches: dict[str, list[Mapping[str, Any]]] = {}
    for path in document.get("paths") or ():
        if path.get("parent_path_id") is not None:
            branches.setdefault(path["parent_path_id"], []).append(path)
    lost: dict[str, set[str]] = {}

    def depth(path_id: str | None) -> int:
        steps = 0
        while path_id in parents:
            path_id, steps = parents[path_id], steps + 1
        return steps

    for path in sorted(document.get("paths") or (), key=lambda p: depth(p["path_id"])):  # a parent before its branches
        lost[path["path_id"]] = _unfollowed(path, faces, lost.get(parents[path["path_id"]] or "", set()),
                                            _continued(branches.get(path["path_id"], ())))
        for surface_id in lost[path["path_id"]]:
            at = faces.get(surface_id)
            if at is not None:
                tallies.setdefault((at.body.element_id, at.face.surface_id), _Tally()).unfollowed = True
        for record, name, stopped_at in _rays(path):
            ids, points, directions = record["surface_ids"], record["points_mm"], record["directions"]
            physical = record.get("physical")  # absent on pupil rays and in older ray documents
            for k in range(1, len(ids)):  # step 0 is the source, or the surface the path branched at (its parent's)
                if physical is not None and not physical[k]:  # the chief arriving here is only a reference
                    continue
                at = faces.get(ids[k] or "")
                if at is None or at.face.surface is None:
                    continue
                tally = tallies.setdefault((at.body.element_id, at.face.surface_id), _Tally())
                if k == len(ids) - 1 and stopped_at == ids[k]:
                    tally.stopped += 1
                    continue
                ray = {"path_id": path["path_id"], "source_id": path["source_id"],
                       "wavelength_nm": path["wavelength_nm"], "ray": name}
                _cross(at, points[k], directions[k - 1], directions[k], ray, tally)
    return tallies


def _incomplete(rays: RunRays) -> tuple[str, str] | None:
    """``(reason, sentence)`` when the document does not hold every ray of the run."""

    assert rays.document is not None
    paths = rays.document.get("paths") or ()
    if rays.document.get("recording") == "summary":
        return "PUPIL_RAYS_NOT_RECORDED", "the run recorded its chief rays only"
    missing = sorted(set(rays.sources) - {str(p.get("source_component_id")) for p in paths})
    if missing:
        return "SOURCE_RAYS_NOT_RECORDED", f"the run recorded no rays of {', '.join(missing)}"
    # an emitter's samples have no pupil rays, and the run keeps the first few of them
    sampled = sorted({str(p.get("source_component_id")) for p in paths
                      if p.get("parent_path_id") is None and not (p.get("pupil") or {}).get("ray_count")})
    if sampled:
        return "SOURCE_RAYS_SAMPLED", f"the run recorded only some of the rays of {', '.join(sampled)}"
    return None


# --------------------------------------------------------------------------------------------- measurements

def _coating_kind(coating: Coating | None) -> str:
    if coating is None or coating.kind == "UNCOATED":
        return "NONE"
    return coating.kind or "UNSTATED"


def _excess(coating: Coating, tally: _Tally) -> tuple[float, _Crossing]:
    """The excess of the crossings over the coating's range and the ray that makes it."""

    assert coating.aoi_deg is not None
    low, high = (float(t) for t in coating.aoi_deg)

    def outside(c: _Crossing) -> float:
        angle = c.arriving_deg if coating.aoi_reference == "INCIDENT_MEDIUM" else c.air_deg
        return max(angle - high, low - angle)

    worst = max(tally.crossings, key=outside)
    excess = outside(worst)
    return (excess if excess > ANGLE_ROUNDING_DEG else 0.0), worst


def covered(rays: int, height_mm: float, clear_mm: Decimal | None, *, rectangular: bool = False) -> str:
    """What the angles of one surface hold for: the recorded rays and how far out they reach, against the clear radius
    (of a ``rectangular`` clear aperture: its half diagonal, the smallest centred disc holding it). The Engine's pupil
    rays of a Gaussian beam reach about 1.2 beam radii; light the run did not trace (farther out in a filled clear
    aperture) is not in the value."""

    reach = f"the {rays} recorded rays, out to r = {_place(height_mm)} mm"
    if clear_mm is None or clear_mm <= 0:
        return f"{reach}; the Project states no clear radius for the surface"
    share = min(height_mm / float(clear_mm), 1.0)
    what = "clear radius (the half diagonal of the rectangular clear aperture)" if rectangular else "clear radius"
    return f"{reach} of the {_text(clear_mm)} mm {what} ({100 * share:.0f} %)"


def _surface_rows(part: LensPart, surface: LensSurface, tally: _Tally | None,
                  incomplete: tuple[str, str] | None) -> list[Measurement]:
    name = f"{part.element_id}/{surface.surface_id}"
    subject = _surface_subject(part.element_id, surface.surface_id)
    coating = surface.coating
    context = {**_surface_context(part, surface, None), "coating_kind": _coating_kind(coating)}
    details: dict[str, Any] = {}
    if incomplete is None and tally is not None and tally.unfollowed:
        incomplete = "RAYS_NOT_FOLLOWED", "the run did not follow every ray that reaches it"
    if coating is not None:
        details["coating"] = {"coating_id": coating.coating_id, "kind": coating.kind,
                              "valid_aoi_deg": None if coating.aoi_deg is None else list(coating.aoi_deg),
                              "aoi_reference": coating.aoi_reference}

    def without(metric_id: str, state: str, reason: str, message: str) -> Measurement:
        return Measurement(metric_id, subject, state, reason=reason, message=message, context=context,
                           details=dict(details))

    def both(state: str, reason: str, message: str) -> list[Measurement]:
        return [without(INCIDENCE, state, reason, message),
                no_coating if context["coating_kind"] == "NONE" else without(EXCESS, state, reason, message)]

    no_coating = without(EXCESS, NOT_APPLICABLE, "NO_COATING", f"The Project puts no coating on {name}.")
    if tally is not None and tally.off_surface_mm is not None:
        return both(UNRESOLVED, "RAY_OFF_SURFACE", f"A recorded ray point of {name} lies off the surface the Project "
                    "states: the run used another geometry (another configuration?).")
    if tally is None or not tally.crossings:
        if incomplete is not None:
            return both(MISSING_INPUT, incomplete[0], f"No recorded ray crosses {name}, and {incomplete[1]}.")
        return both(MISSING_INPUT, "NO_RAY_AT_SURFACE", f"No recorded ray crosses {name}.")
    clear = sm.clear_radius_mm(surface)
    chief = [c.air_deg for c in tally.crossings if c.ray["ray"] == "chief"]
    height = max(math.hypot(c.x, c.y) for c in tally.crossings)
    details.update(rays=len(tally.crossings), stopped_rays=tally.stopped, internal_reflections=tally.internal,
                   largest_ray_height_mm=_place(height), clear_radius_mm=None if clear is None else _text(clear),
                   chief_angle_deg=_text(_computed(max(chief))) if chief else None)
    covers = covered(len(tally.crossings), height, clear, rectangular=surface.clear_aperture is not None
                     and surface.clear_aperture.shape != CIRCLE)
    if clear is not None and clear > 0:
        details["covered_fraction_of_clear_radius"] = _text(_computed(min(height / float(clear), 1.0)))

    def row(metric_id: str, value: Decimal, at: _Crossing, message: str) -> Measurement:
        location = {"r_mm": _place(math.hypot(at.x, at.y)), "x_mm": _place(at.x), "y_mm": _place(at.y)}
        found = {**details, "at": at.ray}
        if incomplete is None:
            return Measurement(metric_id, subject, EXACT, value=value, location=location, context=context,
                               details=found, message=message, covers=covers)
        return Measurement(metric_id, subject, BOUNDED, value=value, lower=value, reason=incomplete[0],
                           location=location, context=context, details=found,
                           message=f"{message} A lower bound: {incomplete[1]}.", covers=covers)

    steepest = max(tally.crossings, key=lambda c: c.air_deg)
    value = _computed(steepest.air_deg)
    where = f"r = {_place(math.hypot(steepest.x, steepest.y))} mm ({steepest.ray['ray']} ray of {steepest.ray['path_id']})"
    out = [row(INCIDENCE, value, steepest, f"Largest angle of incidence on {name} over {len(tally.crossings)} recorded "
               f"rays: {_text(value)} deg at {where}.")]
    if coating is None or context["coating_kind"] == "NONE":
        return [*out, no_coating]
    if coating.aoi_deg is None:
        return [*out, without(EXCESS, MISSING_INPUT, "COATING_RANGE_UNKNOWN",
                              f"The record of coating {coating.coating_id} on {name} is not available.")]
    low, high = coating.aoi_deg
    if low == high:
        return [*out, without(EXCESS, MISSING_INPUT, "COATING_STATES_ONE_ANGLE",
                              f"Coating {coating.coating_id} on {name} states one design angle, {low} deg, and no "
                              "range around it.")]
    excess, at = _excess(coating, tally)
    value = _computed(excess)
    return [*out, row(EXCESS, value, at, f"The recorded rays leave the {low} to {high} deg range of coating "
                      f"{coating.coating_id} on {name} by {_text(value)} deg.")]


def measure(parts: Sequence[LensPart], bodies: Sequence[GlassBody], rays: RunRays) -> list[Measurement]:
    """Both metrics for every surface of the selected ``parts``; without a usable ray document one row per metric that
    says why."""

    if not parts:
        return []
    if rays.document is None:
        subject = Subject(SURFACE, "surfaces", label="every lens surface")
        return [Measurement(m.metric_id, subject, MISSING_INPUT, reason=rays.reason, message=rays.message)
                for m in METRICS]
    tallies = _collect(bodies, rays.document)
    incomplete = _incomplete(rays)
    outer = air_faces(bodies)
    out: list[Measurement] = []
    for part in parts:
        for surface in part.surfaces:
            key = (body_id(part), surface.surface_id)
            if key in outer:
                out += _surface_rows(part, surface, tallies.get(key), incomplete)
                continue
            out += [Measurement(m.metric_id, _surface_subject(part.element_id, surface.surface_id), NOT_APPLICABLE,
                                reason="CEMENTED_SURFACE", context={**_surface_context(part, surface, None),
                                                                    "coating_kind": _coating_kind(surface.coating)},
                                message=f"{part.element_id}/{surface.surface_id} is cemented: it has no air side.")
                    for m in METRICS]
    return out
