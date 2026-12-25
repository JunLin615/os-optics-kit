"""Requested tolerances as DFM measurements (family DFM): the tolerances a requirements file or a lens spec asks of each
part, put next to published typical capability by the profile's limits.

The metric is the request itself (``0.05`` mm for a centre thickness tolerance of ``±0.05``), never a judgment: the
profile decides with a comparator (a request tighter than a published typical capability is a warning). A part without
the requirement gets a ``NOT_APPLICABLE`` / ``NO_REQUIREMENT`` measurement (nothing is requested, so there is nothing to
screen: never a PASS), a requirement stated only as a text (fringes, waves) ``MISSING_INPUT`` /
``UNINTERPRETED_DECLARATION``. An ISO 10110-5 ``3/`` indication is converted (``requirements.read_indication``), and so
are the ``4/`` and ``5/`` texts of the lens spec (``iso10110.reading``); the row shows how.

Also home of the context helpers the DFT module shares (``surface_shape``, ``part_context``, ``surface_context``,
``problem_measurements``).
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from typing import Any, Mapping, Sequence

from .. import iso10110
from ..cad import lens_model as lm
from . import requirements as rq, surface_metrics
from .model import (
    EXACT, LENS_ELEMENT, MISSING_INPUT, NOT_APPLICABLE, OUT_OF_MODEL_SCOPE, SURFACE, Measurement, MetricDef, Subject,
    convert, number_text, to_decimal,
)

FAMILY = "DFM"

#: Problem codes (``lens_source``) whose element is no lens at all: its rows are NOT_APPLICABLE, not out of scope.
NOT_A_LENS_CODES = frozenset({"NOT_A_LENS"})

ELEMENT_CONTEXT = ("process", "surface_shape", "material", "element_shape", "outline_diameter_mm",
                   "clear_diameter_mm")
#: Surface shapes by complexity: an element's ``surface_shape`` is its most complex surface's (as in ``dfm``).
SHAPE_ORDER = ("PLANE", "SPHERE", "CONIC", "EVEN_ASPHERE")
SURFACE_CONTEXT = ("process", "surface_shape", "material", "element_shape", "outline_diameter_mm",
                   "clear_diameter_mm")

_SOURCE = ("source", "the requirements file (--requirements) over the lens spec (--spec); details.source names it")
_BAND = ("tolerance", "half the tolerance band, (plus + minus) / 2: the ± value of a symmetric tolerance, half the "
         "band of an asymmetric one (+0/-0.1 -> 0.05)")

_ISO_TEXT = ("source", "an ISO 10110 text of the lens spec (--spec), converted by iso10110.reading; a text that is not read "
             "gives no value (UNINTERPRETED_DECLARATION)")

METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        "centre_thickness_tolerance_mm", FAMILY, LENS_ELEMENT, "mm", "Requested centre thickness tolerance",
        "Half the band of the centre thickness tolerance the requirements file (centre_thickness_tolerance_mm) or the "
        "lens spec (centre_thickness_tolerance) states for the glass element, in mm: ±0.05 -> 0.05, +0/-0.1 -> 0.05. "
        "Compared with a published typical capability (a smaller value is a tighter request).",
        ELEMENT_CONTEXT, (_BAND, _SOURCE)),
    MetricDef(
        "outline_tolerance_mm", FAMILY, LENS_ELEMENT, "mm", "Requested outline (diameter) tolerance",
        "Half the band of the outline tolerance (the diameter, or both widths of a rectangle) the requirements file "
        "(outline_tolerance_mm) or the lens spec (outline_tolerance) states for the glass element, in mm.",
        ELEMENT_CONTEXT, (_BAND, _SOURCE)),
    MetricDef(
        "radius_tolerance_percent", FAMILY, SURFACE, "%", "Requested radius tolerance",
        "Half the band of the vertex radius tolerance of the surface, in percent of |R_vertex|: a tolerance given in "
        "mm is divided by |R_vertex| (exact decimal division) and multiplied by 100. NOT_APPLICABLE for a surface "
        "without a radius (a plane).",
        SURFACE_CONTEXT, (_BAND, _SOURCE, ("reference", "the vertex radius the Project states"))),
    MetricDef(
        "form_pv_tolerance_nm", FAMILY, SURFACE, "nm", "Requested surface form PV tolerance",
        "The peak-to-valley surface form tolerance the requirements file states for the surface (form.pv, explicit "
        "nm, um or mm), converted exactly to nm, over its test domain (details.test_domain; the clear aperture by "
        "default). An ISO 10110-5 3/A(B/C) indication (form.indication, or the form of the lens spec) states it by its "
        "irregularity B: a fringe spacing is half the test wavelength, 546.07 nm unless stated "
        "(details.requirement.reading). What the PV covers is part of its definition, the scope attribute "
        "form_definition (requirements "
        "form.definition): IRREGULARITY (power removed) or TOTAL (power included). A limit row states the definition "
        "its value holds for, and a request of another definition, or with none stated, finds no limit "
        "(NOT_EVALUATED). The scope attribute domain is CLEAR when the test domain lies within the surface's clear "
        "aperture, MACHINED when it is larger. A form.text (fringes, waves) is not interpreted "
        "(UNINTERPRETED_DECLARATION).",
        SURFACE_CONTEXT + ("test_diameter_mm", "form_definition", "domain"),
        (_SOURCE, ("domain", "the requirement's test domain; context domain CLEAR (within the clear aperture) or "
                             "MACHINED (larger than it), absent when the surface states no clear aperture and the "
                             "domain is a diameter"),
         ("definition", "form_definition: the requirement's form.definition, absent when it states none; "
                        "IRREGULARITY for the B of an indication, TOTAL when its power A is 0")),
        defining_scope=("form_definition",)),
    MetricDef(
        "slope_error_tolerance_um_per_mm", FAMILY, SURFACE, "um/mm", "Requested slope error tolerance",
        "The peak slope error tolerance the requirements file states for the surface (slope_error, explicit um/mm "
        "or nm/mm), in um/mm, over its evaluation window (window_mm). A slope error is an acceptance characteristic "
        "of the finished surface, not the surface slope angle nor the slope of a departure. Slope errors over "
        "different windows are not comparable, so the window is the scope attribute slope_window_mm: a limit row "
        "states the window its value holds for, and a request over another window, or with none stated, finds no "
        "limit (NOT_EVALUATED).",
        SURFACE_CONTEXT + ("slope_window_mm",),
        (_SOURCE, ("window", "slope_window_mm and details.window_mm; absent (null) when the requirement states "
                             "none")),
        defining_scope=("slope_window_mm",)),
    MetricDef(
        "centring_tilt_arcsec", FAMILY, LENS_ELEMENT, "arcsec", "Requested centring tolerance",
        "The surface tilt that the ISO 10110-6 text 4/s of the lens spec (centering) allows each surface, in seconds of arc. "
        "A lateral displacement stated with it is in details.reading. It is the tilt of a surface against the datum axis, "
        "not a beam deviation or an edge thickness difference: a limit row must state a tilt.",
        ELEMENT_CONTEXT, (_ISO_TEXT,)),
    MetricDef(
        "imperfection_size_mm", FAMILY, SURFACE, "mm", "Requested surface imperfection size",
        "The size A of the ISO 10110-7 text 5/N x A of the lens spec (imperfections), in mm: the square root of the area of "
        "the largest allowed imperfection. The number N, the total area and the terms for coatings, scratches and edge "
        "chips are in details.reading. It is no scratch-dig number. A visibility class (5/T3) states no size "
        "(NO_IMPERFECTION_SIZE).",
        SURFACE_CONTEXT, (_ISO_TEXT,)),
)


# --------------------------------------------------------------------------------------------- shared helpers

def surface_shape(surface: lm.LensSurface) -> str | None:
    """``PLANE``, ``SPHERE``, ``CONIC`` or ``EVEN_ASPHERE`` (``surface_metrics.shape_of``); ``None`` for a cylinder or a
    surface with an axicon term."""

    return surface_metrics.shape_of(surface)


def outline_diameter(outline: lm.Outline) -> Decimal:
    """A round outline's diameter, a rectangle's diagonal (``Decimal``, from the exact half-width texts)."""

    return 2 * surface_metrics.outline_radius(outline)


def part_context(part: lm.LensPart) -> dict[str, Any]:
    """The element scope attributes of ``part``: material, element shape, outline and clear diameters, and the
    element's surface shape (its most complex surface's; absent when a surface has no supported shape)."""

    context: dict[str, Any] = {
        "material": part.material.material_id,
        "element_shape": "ROUND" if part.outline.shape == lm.CIRCLE else "RECTANGULAR",
        "outline_diameter_mm": outline_diameter(part.outline)}
    clear = [outline_diameter(s.clear_aperture) for s in part.surfaces if s.clear_aperture is not None]
    if clear:
        context["clear_diameter_mm"] = max(clear)
    shapes = [surface_shape(s) for s in part.surfaces]
    if shapes and all(shape is not None for shape in shapes):
        context["surface_shape"] = max(shapes, key=lambda shape: SHAPE_ORDER.index(str(shape)))
    return context


def surface_context(part: lm.LensPart, surface: lm.LensSurface) -> dict[str, Any]:
    """The surface scope attributes: ``part_context`` with the surface's own clear diameter and its shape."""

    context = part_context(part)
    context.pop("clear_diameter_mm", None)
    context.pop("surface_shape", None)
    if surface.clear_aperture is not None:
        context["clear_diameter_mm"] = outline_diameter(surface.clear_aperture)
    shape = surface_shape(surface)
    if shape is not None:
        context["surface_shape"] = shape
    return context


def surface_subject(element_id: str, surface_id: str, domain: str | None = None) -> Subject:
    if domain is None:
        return Subject(SURFACE, f"{element_id}/{surface_id}", element_id=element_id, surface_id=surface_id)
    return Subject(SURFACE, f"{element_id}/{surface_id}@{domain}", element_id=element_id, surface_id=surface_id,
                   domain=domain)


def problem_measurements(problems: Sequence[lm.ElementProblem], metrics: Sequence[MetricDef],
                         what: str) -> list[Measurement]:
    """One measurement per metric for each element the export could not model (``problems``): NOT_APPLICABLE for an
    element that is no lens, else OUT_OF_MODEL_SCOPE, with the problem code as the reason. Surface metrics use the
    problem's surface (``Z1/S1``) or, when it names none, ``Z1/*`` (every surface of the element)."""

    out: list[Measurement] = []
    seen: set[tuple[str, str]] = set()
    for problem in problems:
        state = NOT_APPLICABLE if problem.code in NOT_A_LENS_CODES else OUT_OF_MODEL_SCOPE
        for metric in metrics:
            if metric.subject == LENS_ELEMENT:
                subject = Subject(LENS_ELEMENT, problem.element_id, element_id=problem.element_id)
            elif problem.surface_id is not None:
                subject = surface_subject(problem.element_id, problem.surface_id)
            else:
                subject = Subject(SURFACE, f"{problem.element_id}/*", element_id=problem.element_id,
                                  label=f"every surface of {problem.element_id}")
            if (metric.metric_id, subject.subject_id) in seen:
                continue
            seen.add((metric.metric_id, subject.subject_id))
            out.append(Measurement(
                metric.metric_id, subject, state, reason=problem.code,
                message=f"{problem.element_id} is not modelled for {what}: {problem.message}",
                details={"problem": problem.as_dict()}))
    return out


def _missing(metric_id: str, subject: Subject, reason: str, message: str, context: dict[str, Any],
             details: dict[str, Any] | None = None) -> Measurement:
    return Measurement(metric_id, subject, MISSING_INPUT, reason=reason, message=message, context=context,
                       details=details or {})


def _not_requested(metric_id: str, subject: Subject, message: str, context: dict[str, Any]) -> Measurement:
    return Measurement(metric_id, subject, NOT_APPLICABLE, reason="NO_REQUIREMENT", message=message, context=context)


def _tolerance_text(tolerance: rq.Tolerance) -> str:
    suffix = " %" if tolerance.unit == "%" else f" {tolerance.unit}"
    if tolerance.plus == tolerance.minus:
        return f"±{number_text(tolerance.plus)}{suffix}"
    return f"+{number_text(tolerance.plus)}/-{number_text(tolerance.minus)}{suffix}"


# --------------------------------------------------------------------------------------------- measurements

def _element_tolerance(metric_id: str, what: str, part: lm.LensPart, tolerance: rq.Tolerance | None,
                       nominal: Decimal) -> Measurement:
    subject = Subject(LENS_ELEMENT, part.element_id, element_id=part.element_id)
    context = part_context(part)
    if tolerance is None:
        return _not_requested(metric_id, subject, f"No {what} tolerance is stated for "
                        f"{part.element_id} (requirements file or lens spec).", context)
    return Measurement(
        metric_id, subject, EXACT, value=tolerance.half_band,
        message=f"{part.element_id} requests a {what} tolerance of {_tolerance_text(tolerance)} "
                f"(nominal {number_text(nominal)} mm).",
        context=context,
        details={"tolerance": tolerance.as_dict(), "nominal_mm": number_text(nominal),
                 "source": tolerance.source})


def _radius_tolerance(part: lm.LensPart, surface: lm.LensSurface, req: rq.SurfaceRequirements) -> Measurement:
    metric_id = "radius_tolerance_percent"
    subject = surface_subject(part.element_id, surface.surface_id)
    context = surface_context(part, surface)
    if surface.radius_text is None:
        return Measurement(metric_id, subject, NOT_APPLICABLE, reason="NO_RADIUS",
                           message=f"{subject.subject_id} has no vertex radius (a plane).", context=context)
    tolerance = req.radius_tolerance
    if tolerance is None:
        return _not_requested(metric_id, subject, f"No radius tolerance is stated for "
                        f"{subject.subject_id} (requirements file or lens spec).", context)
    radius = abs(Decimal(surface.radius_text))
    details: dict[str, Any] = {"tolerance": tolerance.as_dict(), "radius_mm": number_text(radius),
                               "source": tolerance.source}
    if tolerance.unit == "%":
        value = tolerance.half_band
    else:
        value = to_decimal(Fraction(tolerance.half_band) / Fraction(radius) * 100)
        details["converted_from"] = "mm"
    return Measurement(
        metric_id, subject, EXACT, value=value,
        message=f"{subject.subject_id} requests a radius tolerance of {_tolerance_text(tolerance)} on "
                f"R {number_text(radius)} mm ({number_text(value)} %).",
        context=context, details=details)


def _form_pv(part: lm.LensPart, surface: lm.LensSurface, req: rq.SurfaceRequirements) -> Measurement:
    metric_id = "form_pv_tolerance_nm"
    subject = surface_subject(part.element_id, surface.surface_id)
    context = surface_context(part, surface)
    form = req.form
    if form is None:
        return _not_requested(metric_id, subject, f"No surface form requirement is stated for "
                        f"{subject.subject_id}.", context)
    details: dict[str, Any] = {"requirement": form.as_dict(), "source": form.source,
                               "test_domain": form.domain.as_dict()}
    if form.domain.kind == rq.DIAMETER and form.domain.diameter_mm is not None:
        context["test_diameter_mm"] = form.domain.diameter_mm
        inscribed = _inscribed_diameter(surface.clear_aperture)
        if inscribed is not None:
            context["domain"] = "CLEAR" if form.domain.diameter_mm <= inscribed else "MACHINED"
    else:
        context["domain"] = "CLEAR"
        if "clear_diameter_mm" in context:
            context["test_diameter_mm"] = context["clear_diameter_mm"]
    if form.pv_definition is not None:
        context["form_definition"] = form.pv_definition
    pv = form.pv_tolerance
    if pv is None:
        reason, why = form.no_pv()
        return _missing(metric_id, subject, reason, f"{subject.subject_id}: {why}.", context, details)
    value = to_decimal(convert(pv.value, pv.unit, "nm"))
    return Measurement(
        metric_id, subject, EXACT, value=value,
        message=f"{subject.subject_id} requests a surface form of {number_text(pv.value)} {pv.unit} PV "
                f"({_definition_text(form.pv_definition)}) over {_domain_text(form.domain)}.",
        context=context, details=details, conversion=None if form.reading is None else form.reading.message)


def _inscribed_diameter(aperture: lm.Outline | None) -> Decimal | None:
    """The diameter of the largest centred circle inside a clear aperture (a rectangle's smaller width), ``None``
    when the surface states none."""

    if aperture is None:
        return None
    return 2 * min(Decimal(t) for t in aperture.half_widths_text)


def _definition_text(definition: str | None) -> str:
    if definition is None:
        return "not stated whether power is included"
    return "irregularity, power removed" if definition == "IRREGULARITY" else "total, power included"


def _domain_text(domain: rq.FormDomain) -> str:
    if domain.kind == rq.DIAMETER and domain.diameter_mm is not None:
        return f"a Ø{number_text(domain.diameter_mm)} mm test domain"
    return "the clear aperture"


def _slope_error(part: lm.LensPart, surface: lm.LensSurface, req: rq.SurfaceRequirements) -> Measurement:
    metric_id = "slope_error_tolerance_um_per_mm"
    subject = surface_subject(part.element_id, surface.surface_id)
    context = surface_context(part, surface)
    slope = req.slope_error
    if slope is None:
        return _not_requested(metric_id, subject, f"No slope error requirement is stated for "
                        f"{subject.subject_id}.", context)
    if slope.window_mm is not None:
        context["slope_window_mm"] = slope.window_mm
    details: dict[str, Any] = {"requirement": slope.as_dict(), "source": slope.source,
                               "window_mm": number_text(slope.window_mm)}
    if slope.value is None:
        return _missing(metric_id, subject, "UNINTERPRETED_DECLARATION", f"The slope error requirement of "
                        f"{subject.subject_id} is the text {slope.text!r}, which the checker does not interpret.",
                        context, details)
    value = to_decimal(convert(slope.value.value, slope.value.unit, "um/mm"))
    window = " (no evaluation window stated)" if slope.window_mm is None else \
        f" over a {number_text(slope.window_mm)} mm window"
    return Measurement(
        metric_id, subject, EXACT, value=value,
        message=f"{subject.subject_id} requests a slope error of {number_text(slope.value.value)} "
                f"{slope.value.unit}{window}.",
        context=context, details=details)


def _spec_text(metric_id: str, subject: Subject, context: dict[str, Any], what: str, term: str,
               stated: rq.Declaration | None, no_term: str = "UNINTERPRETED_DECLARATION") -> Measurement:
    """The ``term`` of an ISO 10110 text of the lens spec (``no_term``: the reason when the text states none)."""

    if stated is None:
        return _not_requested(metric_id, subject, f"No {what} is stated for {subject.subject_id} (lens spec).", context)
    reading = stated.reading or iso10110.unread("NO_CODE", "it has no code")
    details = {"text": stated.text, "reading": reading, "source": stated.source}
    if reading["indication"] is None:
        return _missing(metric_id, subject, "UNINTERPRETED_DECLARATION", f"{subject.subject_id}: {stated.text!r} is not "
                        f"interpreted: {reading['message']}.", context, details)
    conversion = f"{stated.text!r} states {iso10110.reading_text(reading)}"
    if term not in reading["terms"]:
        return _missing(metric_id, subject, no_term, f"{subject.subject_id}: {conversion}, which gives no {what}.", context,
                        details)
    value = reading["terms"][term]
    return Measurement(metric_id, subject, EXACT, value=Decimal(value["value"]), context=context, details=details,
                       message=f"{subject.subject_id} requests a {what} of {value['value']} {value['unit']}.",
                       conversion=conversion)


def _declared(declarations: Sequence[rq.Declaration], field: str) -> rq.Declaration | None:
    return next((d for d in declarations if d.field == field), None)


def measure(parts: Sequence[lm.LensPart], part_requirements: Mapping[str, rq.PartRequirements] | None,
            problems: Sequence[lm.ElementProblem] = ()) -> list[Measurement]:
    """Every screening measurement of ``parts`` (one per metric and subject) from their requirements
    (``requirements.for_parts``); ``problems``: elements that could not be modelled (their rows are out of model
    scope)."""

    out: list[Measurement] = []
    for part in parts:
        req = rq.lookup(part_requirements, part.element_id)
        out.append(_element_tolerance("centre_thickness_tolerance_mm", "centre thickness", part,
                                      req.centre_thickness_tolerance, Decimal(part.centre_thickness_text)))
        hx, hy = (Decimal(t) for t in part.outline.half_widths_text)
        out.append(_element_tolerance("outline_tolerance_mm", "outline", part, req.outline_tolerance,
                                      2 * min(hx, hy)))
        out.append(_spec_text("centring_tilt_arcsec", Subject(LENS_ELEMENT, part.element_id, element_id=part.element_id),
                              part_context(part), "centring tilt", "tilt",
                              _declared(req.declarations, "centering")))
        for surface in part.surfaces:
            surface_req = req.surface(surface.surface_id)
            out.append(_radius_tolerance(part, surface, surface_req))
            out.append(_form_pv(part, surface, surface_req))
            out.append(_slope_error(part, surface, surface_req))
            out.append(_spec_text("imperfection_size_mm", surface_subject(part.element_id, surface.surface_id),
                                  surface_context(part, surface), "surface imperfection size", "size",
                                  _declared(surface_req.declarations, f"surfaces.{surface.surface_id}.imperfections"),
                                  "NO_IMPERFECTION_SIZE"))
    out += problem_measurements(problems, METRICS, "tolerance screening")
    return out
