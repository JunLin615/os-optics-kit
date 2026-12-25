"""DFM geometry measurements of lens elements: thicknesses, aspect ratio, aperture margins and the shape of each
surface over its clear and machined domains (``surface_metrics``).

``measure(parts, problems)`` turns the ``LensPart`` records of ``cad.lens_source.read_selection`` into measurements:

* per element (``L1``, ``SN/L4``, ``D1:G2``): centre, edge and minimum glass thickness (certified, ``thickness``),
  outline diameter over centre thickness;
* per surface (``L1/S2``): aperture margin and clear / physical diameter ratio;
* per surface and domain (``L1/S2@CLEAR``, ``L1/S2@MACHINED``; ``L1/S2@OVERRUN`` where the requirements state a
  ``polishing_overrun_mm``): largest slope angle, smallest concave local radius, vertex radius over domain diameter,
  largest departure from the vertex-and-rim reference sphere and its slope, and the number of inflections.

A protective chamfer that the requirements or the lens spec state is deducted from the edge and minimum thickness
(``thickness``), and from nothing else: the oversize blank is not chamfered yet, and the aperture margin and the
domains are those of the polished surface.

Every part gets one measurement of every metric, also when it cannot be measured (a cylindrical or axicon surface:
OUT_OF_MODEL_SCOPE surface-domain metrics; a sphere's departure: NOT_APPLICABLE). An element that ``read_selection``
reports as a problem (no ``LensPart``) gets its element metrics only, OUT_OF_MODEL_SCOPE with the problem's code (or
NOT_APPLICABLE for ``NOT_A_LENS``): its surfaces are not known.

Computed geometry is binary floating point, reported rounded to ``DIGITS`` significant digits; numbers the Project
states (centre thickness, radii, apertures, outlines) are used exactly.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from fractions import Fraction
from typing import Any

from ..cad.lens_model import CIRCLE, ElementProblem, LensPart, LensSurface, Outline
from . import requirements as rq, surface_metrics as sm
from . import thickness as th
from .model import (
    BOUNDED, EXACT, LENS_ELEMENT, MISSING_INPUT, NOT_APPLICABLE, OUT_OF_MODEL_SCOPE, SURFACE, UNRESOLVED, Extremum,
    Measurement, MetricDef, Subject, number_text, to_decimal,
)

FAMILY = "DFM"
#: Significant digits of a computed (floating-point) value in a measurement.
DIGITS = 12
#: Significant digits of a location text.
LOCATION_DIGITS = 6

CLEAR = "CLEAR"
MACHINED = "MACHINED"
OVERRUN = "OVERRUN"

_ELEMENT_CONTEXT = ("process", "surface_shape", "material", "element_shape", "outline_diameter_mm",
                    "clear_diameter_mm")
_SURFACE_CONTEXT = ("process", "surface_shape", "surface_form", "material", "element_shape", "outline_diameter_mm",
                    "clear_diameter_mm")
_DOMAIN_CONTEXT = _SURFACE_CONTEXT + ("domain",)

_ELEMENT_NOTE = ("Context: material, element_shape (ROUND | RECTANGULAR outline), outline_diameter_mm (a rectangle: "
                 "its diagonal), clear_diameter_mm (the larger of the two surfaces' clear-aperture diameters, a "
                 "rectangular aperture: its diagonal) and surface_shape (the more complex of the two surfaces, in the "
                 "order PLANE, SPHERE, CONIC, EVEN_ASPHERE; absent when either surface is cylindrical or has an axicon "
                 "term).")
_SURFACE_NOTE = ("Context: the element's material, element_shape and outline_diameter_mm, this surface's "
                 "surface_shape and clear_diameter_mm, and surface_form (CONVEX | CONCAVE | PLANO | MIXED: the signs "
                 "of the tangential and sagittal curvature over the domain, seen from the air side; over the MACHINED "
                 "domain for a surface fact without domain; absent when a sign could not be certified).")
_DOMAIN_NOTE = ("Domains: CLEAR = r from 0 to the clear-aperture radius (a rectangular clear aperture: its half "
                "diagonal, the smallest centred disc holding it); MACHINED = r from 0 to the surface's own edge radius, "
                "or the outline radius when it states none (the polished profile up to its physical edge; beyond an own "
                "edge the part is a flat annulus, not part of the domain); OVERRUN, only where the requirements state "
                "polishing_overrun_mm = r from 0 to the clear-aperture radius plus that width (past the outline the "
                "profile is continued, as on an oversize blank). Planes, spheres, conics and even aspheres "
                "only. Extrema: certified by branch and bound with interval enclosures of the analytic profile and its "
                "derivative, seeded by 257 equally spaced samples refined by golden-section search; EXACT when the "
                "certified bound meets the attained value to rounding level, else BOUNDED between the attained value "
                "and the certified bound (a limit is decided only when the whole interval is on one side of it).")

_CHAMFER_NOTE = ("A protective chamfer stated in the requirements or the lens spec is deducted at its nominal size on "
                 "a round, rotationally symmetric part; on any other part the row is BOUNDED from above by the "
                 "thickness without it (CHAMFER_NOT_MODELLED).")
_THICKNESS_NOTE = ("Certified: a sampled search seeds a branch and bound with interval enclosures of the analytic "
                   "profiles and their derivatives (``thickness``); EXACT when the certified lower bound meets the "
                   "attained value to rounding level, else BOUNDED between the certified lower bound and the attained "
                   "value (a limit is decided only when the whole interval is on one side of it).")

METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        "centre_thickness_mm", FAMILY, LENS_ELEMENT, "mm", "Centre thickness",
        "Glass thickness on the optical axis: the distance between the two surface vertices, the Project's exact "
        "value. " + _ELEMENT_NOTE, _ELEMENT_CONTEXT),
    MetricDef(
        "edge_thickness_mm", FAMILY, LENS_ELEMENT, "mm", "Edge thickness",
        "Smallest glass thickness (axial distance between the surfaces, flat annuli beyond own edges included) on the "
        "part outline. The pose check includes any explicitly modelled rim. One evaluation at the outline radius "
        "suffices for a rotationally symmetric round part. Other parts require a minimum along the outline. "
        + _CHAMFER_NOTE + " " + _THICKNESS_NOTE + " "
        + _ELEMENT_NOTE, _ELEMENT_CONTEXT, (("location", "r_mm or x_mm/y_mm of the minimum"),)),
    MetricDef(
        "edge_thickness_oversize_mm", FAMILY, LENS_ELEMENT, "mm", "Edge thickness of the oversize blank",
        "Glass thickness at the outline radius + 0.5 mm (a blank 1 mm larger in diameter than the finished part, "
        "before final edging), on the surfaces continued past the outline (a surface's own profile, held flat beyond "
        "its own edge as everywhere else); no chamfer or bevel is modelled. A rotationally symmetric round part "
        "only; otherwise OUT_OF_MODEL_SCOPE. " + _ELEMENT_NOTE, _ELEMENT_CONTEXT, (("location", "r_mm of the evaluation"),)),
    MetricDef(
        "min_thickness_mm", FAMILY, LENS_ELEMENT, "mm", "Minimum thickness",
        "Smallest glass thickness (axial distance between the surfaces) anywhere over the outline region, flat annuli "
        "beyond own edges included: a rotationally symmetric part searched along the radius from 0 to the outline "
        "radius (a rectangle: its half diagonal), any other part over the outline in two variables; the location "
        "says VERTEX, INTERIOR or RIM; along the radius, a minimum held over a flat stretch (beyond the own edges) is "
        "reported where the stretch starts. " + _CHAMFER_NOTE + " " + _THICKNESS_NOTE + " " + _ELEMENT_NOTE,
        _ELEMENT_CONTEXT),
    MetricDef(
        "outline_to_centre_thickness_ratio", FAMILY, LENS_ELEMENT, "1", "Outline diameter / centre thickness",
        "Outline diameter (a rectangular outline: its diagonal) divided by the centre thickness, both the Project's "
        "exact values (the aspect ratio of the blank). " + _ELEMENT_NOTE, _ELEMENT_CONTEXT),
    MetricDef(
        "aperture_margin_mm", FAMILY, SURFACE, "mm", "Clear-aperture margin",
        "Radial distance from the clear aperture to the surface's physical edge (its own edge, else the part "
        "outline): round in round, the edge radius minus the clear radius; a rectangle on either side, the smallest "
        "per-axis difference of the extents (a round edge around a rectangular aperture: the edge radius minus the "
        "aperture's half diagonal). Negative when the clear aperture reaches beyond the edge. " + _SURFACE_NOTE,
        _SURFACE_CONTEXT),
    MetricDef(
        "clear_to_physical_diameter_ratio", FAMILY, SURFACE, "1", "Clear / physical diameter",
        "Clear-aperture diameter divided by the surface's physical diameter (its own edge, else the part outline); a "
        "rectangle counts with its diagonal. A ratio; a limit may be written in %. " + _SURFACE_NOTE,
        _SURFACE_CONTEXT),
    MetricDef(
        "max_slope_deg", FAMILY, SURFACE, "deg", "Largest surface slope",
        "Largest angle between the surface normal and the optical axis, atan|dz/dr| from the analytic derivative of "
        "the profile, over the domain; the location gives r and whether it lies at the VERTEX, in the INTERIOR (an "
        "inflection of an asphere) or at the RIM, details the slope at the rim. " + _DOMAIN_NOTE + " " + _SURFACE_NOTE,
        _DOMAIN_CONTEXT),
    MetricDef(
        "min_concave_radius_mm", FAMILY, SURFACE, "mm", "Smallest concave local radius",
        "Smallest local radius of curvature, tangential (1 + z'^2)^(3/2) / z'' or sagittal r sqrt(1 + z'^2) / z', at "
        "a point where the surface is concave seen from the air side (centre of curvature outside the glass), over "
        "the domain: the smallest tool radius that reaches every point. NOT_APPLICABLE when no point is concave. "
        + _DOMAIN_NOTE + " " + _SURFACE_NOTE, _DOMAIN_CONTEXT),
    MetricDef(
        "vertex_radius_to_diameter_ratio", FAMILY, SURFACE, "1", "Vertex radius / domain diameter",
        "Absolute vertex radius of curvature divided by the domain diameter (2 x domain radius), exact from the "
        "Project's values; 0.5 is a hemisphere. NOT_APPLICABLE for a surface without a vertex radius (a plane). "
        + _DOMAIN_NOTE + " " + _SURFACE_NOTE, _DOMAIN_CONTEXT),
    MetricDef(
        "max_departure_um", FAMILY, SURFACE, "um", "Largest aspheric departure",
        "Largest absolute axial difference z(r) - z_ref(r) over the domain between the surface and its reference "
        "sphere VERTEX_AND_RIM: the sphere through the vertex and the profile point at the domain's rim (vertex "
        "fixed, no tilt; a zero rim sag gives the plane z = 0). Zero at the vertex and the rim by construction. "
        "NOT_APPLICABLE for planes and spheres. " + _DOMAIN_NOTE + " " + _SURFACE_NOTE, _DOMAIN_CONTEXT,
        (("reference", "VERTEX_AND_RIM"), ("direction", "axial")),),
    MetricDef(
        "max_departure_slope_um_per_mm", FAMILY, SURFACE, "um/mm", "Largest departure slope",
        "Largest absolute radial derivative d/dr (z - z_ref) over the domain of the departure from the "
        "VERTEX_AND_RIM reference sphere (see max_departure_um), in micrometres of axial departure per millimetre "
        "of radius. Not a slope-error tolerance. NOT_APPLICABLE for planes and spheres. " + _DOMAIN_NOTE + " "
        + _SURFACE_NOTE, _DOMAIN_CONTEXT, (("reference", "VERTEX_AND_RIM"),)),
    MetricDef(
        "inflection_count", FAMILY, SURFACE, "count", "Inflections",
        "Number of radii inside the domain where the tangential curvature z'' changes sign: certified sign changes "
        "of the analytic z'' (interval enclosures of it and its derivative; each listed radius holds exactly one, "
        "located by bisection). BOUNDED [proven, upper] when a sub-interval could not be decided (details list it; "
        "no finite upper bound when nothing limits it). The location lists the radii. " + _DOMAIN_NOTE + " "
        + _SURFACE_NOTE, _DOMAIN_CONTEXT),
)

_SHAPE_ORDER = ("PLANE", "SPHERE", "CONIC", "EVEN_ASPHERE")


# --------------------------------------------------------------------------------------------- number helpers

def _computed(value: float) -> Decimal:
    """A computed float rounded to ``DIGITS`` significant digits."""

    return to_decimal(Decimal(format(value, f".{DIGITS}g")))


def _exact(value: Fraction | Decimal) -> Decimal:
    """A ratio of the Project's exact numbers, to 17 significant digits (exact when it terminates sooner)."""

    with localcontext() as context:
        context.prec = 17
        number = Decimal(value.numerator) / Decimal(value.denominator) if isinstance(value, Fraction) else +value
    return to_decimal(number)


def _rounded(value: float, rounding: str) -> Decimal:
    """A computed float rounded to ``DIGITS`` significant digits toward ``rounding`` (``ROUND_FLOOR`` /
    ``ROUND_CEILING``): a bound stays on its conservative side."""

    with localcontext() as context:
        context.prec = DIGITS
        context.rounding = rounding
        return to_decimal(+Decimal(value))


def _place(value: float) -> str:
    text = number_text(to_decimal(Decimal(format(value, f".{LOCATION_DIGITS}g"))))
    assert text is not None
    return text


def _text(value: Decimal) -> str:
    text = number_text(value)
    assert text is not None
    return text


def _outline_diameter(outline: Outline) -> Decimal:
    return 2 * sm.outline_radius(outline)


# --------------------------------------------------------------------------------------------- subjects and context

def _element_subject(element_id: str) -> Subject:
    return Subject(LENS_ELEMENT, element_id, element_id=element_id)


def _surface_subject(element_id: str, surface_id: str, domain: str | None = None) -> Subject:
    sid = f"{element_id}/{surface_id}" + ("" if domain is None else f"@{domain}")
    return Subject(SURFACE, sid, element_id=element_id, surface_id=surface_id, domain=domain)


def _base_context(part: LensPart) -> dict[str, Any]:
    return {"material": part.material.material_id,
            "element_shape": "ROUND" if part.outline.shape == CIRCLE else "RECTANGULAR",
            "outline_diameter_mm": _outline_diameter(part.outline)}


def _element_context(part: LensPart) -> dict[str, Any]:
    context = _base_context(part)
    diameters = [2 * r for r in (sm.clear_radius_mm(s) for s in part.surfaces) if r is not None]
    if diameters:
        context["clear_diameter_mm"] = max(diameters)
    shapes = [sm.shape_of(s) for s in part.surfaces]
    if all(shape is not None for shape in shapes):
        context["surface_shape"] = max(shapes, key=lambda shape: _SHAPE_ORDER.index(str(shape)))
    return context


def _surface_context(part: LensPart, surface: LensSurface, form: str | None,
                     domain: str | None = None) -> dict[str, Any]:
    context = _base_context(part)
    clear = sm.clear_radius_mm(surface)
    if clear is not None:
        context["clear_diameter_mm"] = 2 * clear
    shape = sm.shape_of(surface)
    if shape is not None:
        context["surface_shape"] = shape
    if form is not None:
        context["surface_form"] = form
    if domain is not None:
        context["domain"] = domain
    return context


# --------------------------------------------------------------------------------------------- element thickness

def _annulus_note(part: LensPart, r: float) -> list[str]:
    notes = []
    for s in part.surfaces:
        if s.edge is not None and s.edge.shape == CIRCLE and r >= s.edge.radius - 1e-9:
            notes.append(f"{s.surface_id} held flat beyond its own edge (r >= {_place(s.edge.radius)} mm)")
    return notes


def thickness_measurement(metric_id: str, what: str, part: LensPart, subject: Subject, context: dict[str, Any],
                           found: th.Minimum) -> Measurement:
    """An edge or minimum thickness (``thickness.Minimum``): EXACT when certified tight, else BOUNDED between the
    certified lower bound (rounded down) and the attained value (rounded up), ``NOT_TIGHT``."""

    details: dict[str, Any] = {}
    if found.r_mm is not None:
        location: dict[str, Any] = {"r_mm": _place(found.r_mm), "region": found.region}
        notes = _annulus_note(part, found.r_mm)
        if notes:
            details["notes"] = notes
    else:
        location = {"x_mm": _place(found.x_mm), "y_mm": _place(found.y_mm), "region": found.region}
    where = ", ".join(f"{k.removesuffix('_mm')} = {v}" for k, v in location.items() if k != "region")
    value = _computed(found.value)
    message = f"{what} of {part.element_id}: {_text(value)} mm at {where} mm ({found.region})."
    if found.tight:
        return _m(metric_id, subject, EXACT, context, value=value, location=location, details=details,
                  message=message)
    lower = _rounded(found.bound, ROUND_FLOOR) if math.isfinite(found.bound) else None
    upper = _rounded(found.value, ROUND_CEILING)
    shown = f"[{'-inf' if lower is None else _text(lower)}, {_text(upper)}]"
    details["method"] = "certified lower bound not tight" + (" (search budget used up)" if found.exhausted else "")
    return Measurement(metric_id, subject, BOUNDED, value=value, lower=lower, upper=upper, reason=sm.NOT_TIGHT,
                       message=f"{message} Certified bounds: {shown}.", location=location, context=context,
                       details=details)


# --------------------------------------------------------------------------------------------- measurements

def _m(metric_id: str, subject: Subject, state: str, context: dict[str, Any], *, value: Decimal | None = None,
       reason: str | None = None, message: str | None = None, location: dict[str, Any] | None = None,
       details: dict[str, Any] | None = None) -> Measurement:
    return Measurement(metric_id, subject, state, value=value, reason=reason, message=message,
                       location=location or {}, context=context, details=details or {})


def wall_measurements(part: LensPart, minimum: th.Minimum, edge: th.Minimum, *,
                      outer_radius_mm: float, rims: dict[str, Any]) -> list[Measurement]:
    """Apply the same thickness metrics to the finished contour selected by a pose check."""

    context = _element_context(part)
    if rims:
        context["outline_diameter_mm"] = Decimal(str(outer_radius_mm)) * 2
    subject = _element_subject(part.element_id)
    result = []
    for metric_id, name, found in (("min_thickness_mm", "Smallest glass thickness", minimum),
                                   ("edge_thickness_mm", "Edge thickness", edge)):
        measure = thickness_measurement(metric_id, name, part, subject, context, found)
        if rims:
            measure.details.pop("notes", None)  # an explicit shoulder can replace the nominal flat hold
            measure.details["rims"] = rims
        result.append(measure)
    return result


def _chamfer_cuts(part: LensPart, req: rq.PartRequirements) -> tuple[dict[str, th.ChamferCut], dict[str, Any]]:
    """The chamfers stated for the part: the modelled cuts by surface id, and every one as the rows' details (a
    chamfer without ``axial_mm`` is not modelled)."""

    cuts: dict[str, th.ChamferCut] = {}
    details: dict[str, Any] = {}
    for surface in part.surfaces:
        stated = req.surface(surface.surface_id).chamfer
        if stated is None or stated.chamfer.none:
            continue
        entry = details[surface.surface_id] = stated.as_dict()
        cut = th.chamfer_cut(part, surface, stated.chamfer)
        if cut is not None:
            cuts[surface.surface_id] = cut
            entry.update(axial_mm=_text(_computed(cut.axial_mm)), radial_mm=_text(_computed(cut.rim_mm - cut.start_mm)))
    return cuts, details


def _chamfered(found: Measurement, details: dict[str, Any], modelled: bool) -> Measurement:
    """``found`` with its chamfers stated; without a model of every one, only an upper bound of the thickness."""

    named = ", ".join(f"{sid} {entry['text']}" for sid, entry in details.items())
    merged = {**found.details, "chamfers": details}
    if modelled:
        return replace(found, details=merged, message=f"{found.message} Chamfers deducted: {named}.")
    upper = found.value if found.state == EXACT else found.upper
    return replace(found, state=BOUNDED, lower=None, upper=upper, reason="CHAMFER_NOT_MODELLED", details=merged,
                   message=f"{found.message} An upper bound: the chamfers ({named}) are not modelled on this part.")


def _element_measurements(part: LensPart, req: rq.PartRequirements) -> list[Measurement]:
    subject = _element_subject(part.element_id)
    context = _element_context(part)
    ct = Decimal(part.centre_thickness_text)
    out = [_m("centre_thickness_mm", subject, EXACT, context, value=ct, location={"r_mm": "0", "region": sm.VERTEX},
              message=f"Centre thickness of {part.element_id}: {_text(ct)} mm.")]
    try:
        cuts, chamfers = _chamfer_cuts(part, req)
    except sm.Unsupported:  # a profile not defined at the outline: both thicknesses refuse it below
        cuts, chamfers = {}, {}
    modelled = len(cuts) == len(chamfers)
    for metric_id, what, compute in (("edge_thickness_mm", "Edge thickness", th.edge),
                                     ("min_thickness_mm", "Smallest glass thickness", th.minimum)):
        try:
            found = compute(part, cuts=cuts if modelled else None)
        except sm.Unsupported as exc:
            out.append(_m(metric_id, subject, OUT_OF_MODEL_SCOPE, context, reason=exc.code, message=exc.message))
            continue
        row = thickness_measurement(metric_id, what, part, subject, context, found)
        out.append(_chamfered(row, chamfers, modelled) if chamfers else row)
    out.append(_oversize_edge(part, subject, context))
    diameter = _outline_diameter(part.outline)
    ratio = _exact(Fraction(diameter) / Fraction(ct))
    out.append(_m("outline_to_centre_thickness_ratio", subject, EXACT, context, value=ratio,
                  details={"outline_diameter_mm": _text(diameter), "centre_thickness_mm": _text(ct)},
                  message=f"Outline diameter {_text(diameter)} mm over centre thickness {_text(ct)} mm of "
                          f"{part.element_id}: {_text(ratio)}."))
    return out


#: Radial allowance of the oversize blank (mm): a diameter 1 mm larger than the finished part.
OVERSIZE_ALLOWANCE_MM = Decimal("0.5")


def _oversize_edge(part: LensPart, subject: Subject, context: dict[str, Any]) -> Measurement:
    """``edge_thickness_oversize_mm``: the thickness at the outline radius + 0.5 mm, the surfaces continued past the
    outline (held flat beyond an own edge, as ``LensPart.thickness_at`` does everywhere)."""

    metric_id = "edge_thickness_oversize_mm"
    outline = part.outline
    if outline.shape != CIRCLE or not th.radial(part):
        return _m(metric_id, subject, OUT_OF_MODEL_SCOPE, context, reason="OVERSIZE_BLANK_NOT_MODELLED",
                  message=f"{part.element_id}: the oversize blank is modelled for a round, rotationally symmetric "
                          "part only.")
    r_text = Decimal(outline.half_widths_text[0]) + OVERSIZE_ALLOWANCE_MM
    thickness = part.thickness_at(float(r_text), 0.0)
    if thickness is None:
        return _m(metric_id, subject, OUT_OF_MODEL_SCOPE, context, reason="PROFILE_UNDEFINED_IN_DOMAIN",
                  message=f"A surface profile of {part.element_id} is not defined at r = {_text(r_text)} mm (the "
                          "oversize blank).")
    value = _computed(thickness)
    return _m(metric_id, subject, EXACT, context, value=value, location={"r_mm": _text(r_text), "region": sm.RIM},
              details={"outline_radius_mm": outline.half_widths_text[0], "allowance_mm": _text(OVERSIZE_ALLOWANCE_MM)},
              message=f"Edge thickness of {part.element_id}'s oversize blank: {_text(value)} mm at r = "
                      f"{_text(r_text)} mm.")


def _extent(outline: Outline) -> tuple[Decimal, Decimal]:
    hx, hy = (Decimal(t) for t in outline.half_widths_text)
    return hx, hy


def _surface_measurements(part: LensPart, surface: LensSurface, form: str | None) -> list[Measurement]:
    subject = _surface_subject(part.element_id, surface.surface_id)
    context = _surface_context(part, surface, form)
    name = f"{part.element_id}/{surface.surface_id}"
    clear = surface.clear_aperture
    if clear is None:
        return [_m(metric_id, subject, MISSING_INPUT, context, reason="NO_CLEAR_APERTURE",
                   message=f"{name} states no clear aperture.")
                for metric_id in ("aperture_margin_mm", "clear_to_physical_diameter_ratio")]
    edge = sm.machined_outline(part, surface)
    which = "own edge" if surface.edge is not None else "part outline"
    if clear.shape == CIRCLE and edge.shape == CIRCLE:
        margin = _extent(edge)[0] - _extent(clear)[0]
        how = "edge radius minus clear radius"
    elif edge.shape == CIRCLE:
        margin = _extent(edge)[0] - sm.outline_radius(clear)
        how = "edge radius minus the clear aperture's half diagonal"
    else:
        (ex, ey), (cx, cy) = _extent(edge), _extent(clear)
        margin = min(ex - cx, ey - cy)
        how = "smallest per-axis difference of the half widths"
    margin = to_decimal(margin)
    clear_d, edge_d = 2 * sm.outline_radius(clear), 2 * sm.outline_radius(edge)
    ratio = _exact(Fraction(clear_d) / Fraction(edge_d))
    details = {"clear_diameter_mm": _text(to_decimal(clear_d)), "physical_diameter_mm": _text(to_decimal(edge_d)),
               "physical_edge": "OWN_EDGE" if surface.edge is not None else "OUTLINE"}
    return [
        _m("aperture_margin_mm", subject, EXACT, context, value=margin, details={**details, "convention": how},
           message=f"Clear-aperture margin of {name} to its {which}: {_text(margin)} mm ({how})."),
        _m("clear_to_physical_diameter_ratio", subject, EXACT, context, value=ratio, details=details,
           message=f"Clear diameter {details['clear_diameter_mm']} mm over the {which} diameter "
                   f"{details['physical_diameter_mm']} mm of {name}: {_text(ratio)}."),
    ]


DOMAIN_METRICS = ("max_slope_deg", "min_concave_radius_mm", "vertex_radius_to_diameter_ratio", "max_departure_um",
                  "max_departure_slope_um_per_mm", "inflection_count")
#: The ``SurfaceAnalysis.unresolved`` field each domain metric reads.
_FACT_OF = {"max_slope_deg": "max_slope_deg", "min_concave_radius_mm": "min_concave_radius_mm",
            "max_departure_um": "max_abs_departure_um",
            "max_departure_slope_um_per_mm": "max_abs_departure_slope_um_per_mm",
            "inflection_count": "inflections_r_mm"}


def _domain_radii(part: LensPart, surface: LensSurface, overrun: rq.OverrunRequirement | None
                  ) -> dict[str, Decimal | None]:
    """The surface's domains and their radii (``None``: no clear aperture to measure from)."""

    clear = sm.clear_radius_mm(surface)
    radii = {CLEAR: clear, MACHINED: sm.machined_radius_mm(part, surface)}
    if overrun is not None:
        radii[OVERRUN] = None if clear is None else clear + overrun.width_mm
    return radii


def _analyse(part: LensPart, surface: LensSurface, domain: str, radii: Mapping[str, Decimal | None],
             shared: sm.SharedAnalyses) -> sm.SurfaceAnalysis | sm.Unsupported | None:
    radius, clear, machined = radii[domain], radii[CLEAR], radii[MACHINED]
    if radius is None:
        return None
    assert machined is not None
    if domain != MACHINED and clear is not None and clear > machined:
        return sm.Unsupported("CLEAR_APERTURE_BEYOND_SURFACE", f"the clear aperture of {part.element_id}/"
                              f"{surface.surface_id} (radius {_text(clear)} mm) reaches beyond its physical edge "
                              f"(radius {_text(machined)} mm)")
    if domain == OVERRUN and surface.edge is not None and radius > machined:
        return sm.Unsupported("OVERRUN_BEYOND_SURFACE", f"the polishing overrun of {part.element_id}/"
                              f"{surface.surface_id} (to r = {_text(radius)} mm) runs onto the flat annulus beyond the "
                              f"surface's own edge (radius {_text(machined)} mm)")
    try:
        return shared.analyse(surface, part.element_id, domain, radius)
    except sm.Unsupported as exc:
        return exc


def _location(extremum: Any) -> dict[str, Any]:
    return {"r_mm": _place(extremum.r_mm), "region": extremum.region}


def _domain_measurements(part: LensPart, surface: LensSurface, domain: str, radius: Decimal | None,
                         overrun: rq.OverrunRequirement | None,
                         analysis: sm.SurfaceAnalysis | sm.Unsupported | None) -> list[Measurement]:
    name = f"{part.element_id}/{surface.surface_id}"
    subject = _surface_subject(part.element_id, surface.surface_id, domain)
    if analysis is None:
        context = _surface_context(part, surface, None, domain)
        return [_m(metric_id, subject, MISSING_INPUT, context, reason="NO_CLEAR_APERTURE",
                   message=f"{name} states no clear aperture, so it has no {domain} domain.")
                for metric_id in DOMAIN_METRICS]
    if isinstance(analysis, sm.Unsupported):
        context = _surface_context(part, surface, None, domain)
        return [_m(metric_id, subject, OUT_OF_MODEL_SCOPE, context, reason=analysis.code, message=analysis.message)
                for metric_id in DOMAIN_METRICS]
    facts = analysis.facts
    context = _surface_context(part, surface, facts.form, domain)
    assert radius is not None
    span = f"the {domain} domain of {name} (r <= {_text(radius)} mm)"
    base: dict[str, Any] = {"domain_radius_mm": _text(radius)}
    if domain == MACHINED and surface.edge is not None:
        base["flat_annulus"] = {"from_r_mm": _text(radius), "to_r_mm": _text(sm.outline_radius(part.outline)),
                                "note": "beyond its own edge the surface is held flat out to the outline; the "
                                        "annulus is not part of this domain"}
    if domain == OVERRUN and overrun is not None:
        base["polishing_overrun"] = overrun.as_dict()
        beyond = radius - sm.outline_radius(part.outline)
        if beyond > 0:
            base["beyond_outline_mm"] = _text(beyond)
            base["overrun_note"] = "the profile is continued past the outline, as on an oversize blank"
    if domain != MACHINED and surface.clear_aperture is not None and surface.clear_aperture.shape != CIRCLE:
        base["domain_note"] = "rectangular clear aperture: the radial domain reaches its half diagonal"
    out: list[Measurement] = []

    def add(metric_id: str, value: Decimal | None, message: str, location: dict[str, Any] | None = None,
            details: dict[str, Any] | None = None, state: str = EXACT, reason: str | None = None,
            bounds: tuple[Decimal | None, Decimal | None] | None = None) -> None:
        fact = _FACT_OF.get(metric_id, "")
        unresolved = analysis.unresolved.get(fact)
        merged = {**base, **(details or {})}
        if unresolved is not None and state in (EXACT, NOT_APPLICABLE):
            if value is not None:
                merged["estimate"] = _text(value)
            out.append(_m(metric_id, subject, UNRESOLVED, context, reason=unresolved, location=location,
                          details=merged, message=f"{message} Unresolved: {unresolved}."))
            return
        if bounds is not None and state == EXACT:
            lower, upper = bounds
            shown = f"[{'-inf' if lower is None else _text(lower)}, {'+inf' if upper is None else _text(upper)}]"
            out.append(Measurement(metric_id, subject, BOUNDED, value=value, lower=lower, upper=upper,
                                   reason=analysis.bounded.get(fact, sm.NOT_TIGHT), location=location or {},
                                   context=context, details=merged,
                                   message=f"{message} Certified bounds: {shown}."))
            return
        out.append(_m(metric_id, subject, state, context, value=value if state == EXACT else None, reason=reason,
                      location=location, details=merged, message=message))

    def largest(extremum: Extremum) -> tuple[Decimal, tuple[Decimal, Decimal] | None]:
        """A largest value and, when it carries a bound, ``[value rounded down, bound rounded up]``."""

        value = _computed(extremum.value)
        if extremum.bound is None:
            return value, None
        return value, (_rounded(extremum.value, ROUND_FLOOR), _rounded(extremum.bound, ROUND_CEILING))

    slope = facts.max_slope_deg
    value, bounds = largest(slope)
    add("max_slope_deg", value, f"Largest slope over {span}: {_text(value)} deg at r = {_place(slope.r_mm)} mm "
        f"({slope.region}).", _location(slope), {"slope_at_rim_deg": _text(_computed(analysis.slope_at_rim_deg))},
        bounds=bounds)

    concave = facts.min_concave_radius_mm
    if concave is None and "min_concave_radius_mm" in analysis.unresolved:
        add("min_concave_radius_mm", None, f"Whether a point of {span} is concave seen from the air side could not "
            "be decided: the certified bound on its curvature straddles zero.")
    elif concave is None:
        add("min_concave_radius_mm", None, f"No point of {span} is concave seen from the air side.",
            state=NOT_APPLICABLE, reason="NO_CONCAVE_POINT")
    else:
        value = _computed(concave.value)
        radius_bounds = None if concave.bound is None else (
            _rounded(concave.bound, ROUND_FLOOR), _rounded(concave.value, ROUND_CEILING))
        add("min_concave_radius_mm", value, f"Smallest concave local radius over {span}: {_text(value)} mm "
            f"({analysis.concave_kind}) at r = {_place(concave.r_mm)} mm ({concave.region}).", _location(concave),
            {"kind": analysis.concave_kind}, bounds=radius_bounds)

    if surface.radius_text is None:
        add("vertex_radius_to_diameter_ratio", None, f"{name} has no vertex radius (a plane base).",
            state=NOT_APPLICABLE, reason="NO_VERTEX_RADIUS")
    else:
        vertex = Decimal(surface.radius_text)
        ratio = _exact(Fraction(abs(vertex)) / (2 * Fraction(radius)))
        add("vertex_radius_to_diameter_ratio", ratio, f"|vertex radius| {_text(abs(vertex))} mm over the diameter "
            f"{_text(2 * radius)} mm of {span}: {_text(ratio)}.", None,
            {"vertex_radius_mm": _text(vertex), "domain_diameter_mm": _text(2 * radius)})

    departure, departure_slope = facts.max_abs_departure_um, facts.max_abs_departure_slope_um_per_mm
    if facts.shape in ("PLANE", "SPHERE"):
        for metric_id in ("max_departure_um", "max_departure_slope_um_per_mm"):
            add(metric_id, None, f"{name} is a {facts.shape.lower()}: no departure from a reference sphere.",
                state=NOT_APPLICABLE, reason=f"{facts.shape}_SURFACE")
    else:
        reference = {"reference": "VERTEX_AND_RIM",
                     "reference_radius_mm": None if facts.reference_radius_mm is None
                     else _text(_computed(facts.reference_radius_mm)),
                     "sag_at_rim_mm": _text(_computed(facts.sag_at_rim_mm))}
        if facts.reference_radius_mm is None:
            reference["reference_note"] = "zero sag at the rim: the reference is the plane z = 0"
        if departure is None:
            add("max_departure_um", None, f"The departure over {span} is not defined.", state=UNRESOLVED,
                reason=analysis.unresolved.get("max_abs_departure_um", sm.NON_FINITE_DERIVATIVE), details=reference)
        else:
            value, bounds = largest(departure)
            add("max_departure_um", value, f"Largest departure from the vertex-and-rim sphere over {span}: "
                f"{_text(value)} um at r = {_place(departure.r_mm)} mm ({departure.region}).", _location(departure),
                reference, bounds=bounds)
        if departure_slope is None:
            add("max_departure_slope_um_per_mm", None, f"The departure slope over {span} is not finite (a vertical "
                "tangent).", state=UNRESOLVED, reason=analysis.unresolved.get(
                    "max_abs_departure_slope_um_per_mm", sm.NON_FINITE_DERIVATIVE), details=reference)
        else:
            value, bounds = largest(departure_slope)
            add("max_departure_slope_um_per_mm", value, f"Largest departure slope over {span}: {_text(value)} um/mm "
                f"at r = {_place(departure_slope.r_mm)} mm ({departure_slope.region}).", _location(departure_slope),
                reference, bounds=bounds)

    radii = [_place(r) for r in facts.inflections_r_mm]
    lower, upper = facts.inflection_bounds()
    where = "" if not radii else f" at r = {', '.join(radii)} mm"
    inflection_details: dict[str, Any] = {"r_mm": radii}
    count_bounds: tuple[Decimal | None, Decimal | None] | None = None
    if lower == upper:
        message = f"{lower} inflection(s) of the tangential curvature inside {span}{where}."
    else:
        count_bounds = (Decimal(lower), None if upper is None else Decimal(upper))
        inflection_details["undecided_r_mm"] = [[_place(a), _place(b)] for a, b in analysis.inflections_undecided_r_mm]
        message = (f"{len(radii)} proven inflection(s) of the tangential curvature inside {span}{where}; a "
                   "sub-interval could not be decided.")
    add("inflection_count", Decimal(lower), message, {"r_mm": radii}, inflection_details, bounds=count_bounds)
    return out


def _part_measurements(part: LensPart, req: rq.PartRequirements, shared: sm.SharedAnalyses) -> list[Measurement]:
    out = _element_measurements(part, req)
    for surface in part.surfaces:
        overrun = req.surface(surface.surface_id).polishing_overrun
        radii = _domain_radii(part, surface, overrun)
        analyses = {domain: _analyse(part, surface, domain, radii, shared) for domain in radii}
        machined = analyses[MACHINED]
        form = machined.facts.form if isinstance(machined, sm.SurfaceAnalysis) else None
        out += _surface_measurements(part, surface, form)
        for domain, radius in radii.items():
            out += _domain_measurements(part, surface, domain, radius, overrun, analyses[domain])
    return out


#: Element metrics a problem element gets.
ELEMENT_METRICS = ("centre_thickness_mm", "edge_thickness_mm", "edge_thickness_oversize_mm", "min_thickness_mm",
                   "outline_to_centre_thickness_ratio")


def _problem_measurements(problem: ElementProblem) -> list[Measurement]:
    subject = _element_subject(problem.element_id)
    state = NOT_APPLICABLE if problem.code == "NOT_A_LENS" else OUT_OF_MODEL_SCOPE
    details = problem.as_dict()
    return [_m(metric_id, subject, state, {}, reason=problem.code, message=problem.message, details=details)
            for metric_id in ELEMENT_METRICS]


def measure(parts: Sequence[LensPart], problems: Sequence[ElementProblem],
            part_requirements: Mapping[str, rq.PartRequirements] | None = None, *,
            shared: sm.SharedAnalyses | None = None) -> list[Measurement]:
    """One measurement of every DFM metric for every part (element, surface and surface-domain subjects), and of
    every element metric for every problem element, in part order then problem order. ``part_requirements``
    (``requirements.for_parts``) state the chamfers and polishing overruns; ``shared`` the check's surface analyses."""

    shared = sm.SharedAnalyses() if shared is None else shared
    out: list[Measurement] = []
    for part in parts:
        out += _part_measurements(part, rq.lookup(part_requirements, part.element_id), shared)
    for problem in problems:
        out += _problem_measurements(problem)
    return out
