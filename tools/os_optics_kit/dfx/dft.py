"""Design-for-test measurements (family DFT): can the surface form a part requires be verified, and how accurately?

For every surface of every glass element, over its form test domain (the form requirement's ``test_domain``; the
clear aperture when the requirement states none, or when there is no form requirement), each test method of the
capability profile whose ``characteristics`` include ``SURFACE_FORM`` is checked against the surface's shape facts
(``surface_metrics.surface_facts``) with the predicates of its ``envelope``:

==================================  ======================================================================
``shapes``                          the surface shape (PLANE, SPHERE, CONIC, EVEN_ASPHERE) is listed
``forms``                           the surface form over the test domain (CONVEX, CONCAVE, PLANO, MIXED) is listed
``max_test_diameter_mm``            test-domain diameter <= value
``min_test_diameter_mm``            test-domain diameter >= value
``min_r_number``                    |R_vertex| / test-domain diameter >= value (a plane: infinite, passes)
``max_convex_radius_mm``            a surface convex at its vertex has |R_vertex| <= value (others pass)
``max_abs_radius_mm``               |R_vertex| <= value (a plane: infinite, fails)
``max_slope_deg``                   largest surface-normal angle over the test domain <= value
``max_departure_um``                largest |departure| from the VERTEX_AND_RIM sphere of the test domain <= value
                                    (planes and spheres: 0)
``max_departure_slope_um_per_mm``   largest |radial derivative of that departure| <= value (planes, spheres: 0)
``inflection_allowed``              ``false``: no inflection inside the test domain
``max_sag_mm``                      largest minus smallest sag over the test domain <= value
==================================  ======================================================================

A predicate is PASS, FAIL or UNKNOWN (a fact the surface model could not resolve, a limit between a fact's attained
value and its certified bound, or a key named in ``requires`` that the envelope does not state). The shape facts are
certified (``surface_metrics``): a bounded fact passes only when its conservative bound does, an inflection count
fails when its proven part exceeds 0 and passes only when its upper bound is 0, a form passes only when the sign of
the curvature was decided. A method is FEASIBLE when every predicate passes, INFEASIBLE when one fails, else
UNDETERMINED. A key the envelope does not state and ``requires`` does not name is not checked.

Geometric feasibility is kept apart from accuracy: the counts say how many methods can measure the surface; the
uncertainty ratio ``T / (2U)`` uses only methods with a qualified expanded uncertainty (``expanded_uncertainty`` with a
basis: user-qualified, calibration report or supplier statement; never a brochure's repeatability or resolution).
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from typing import Any, Callable, Collection, Mapping, Sequence

from ..cad import lens_model as lm
from . import requirements as rq, surface_metrics
from .model import (
    BOUNDED, EXACT, MISSING_INPUT, NOT_APPLICABLE, OUT_OF_MODEL_SCOPE, SURFACE, UNRESOLVED, Extremum, Measurement, MetricDef,
    SurfaceFacts, convert, number_text, to_decimal,
)
from .screening import problem_measurements, surface_context, surface_subject

FAMILY = "DFT"
CHARACTERISTIC = "SURFACE_FORM"

#: Envelope predicates, in the order they are checked and reported.
ENVELOPE_KEYS = ("shapes", "forms", "max_test_diameter_mm", "min_test_diameter_mm", "min_r_number",
                 "max_convex_radius_mm", "max_abs_radius_mm", "max_slope_deg", "max_departure_um",
                 "max_departure_slope_um_per_mm", "inflection_allowed", "max_sag_mm")
#: Method coverages that verify the form over the whole test area (a LINE_PROFILE does not).
AREAL = ("FULL_AREAL", "STITCHED_AREAL")
#: Bases of an expanded uncertainty the ratio accepts.
QUALIFIED_BASES = ("USER_QUALIFIED", "CALIBRATION_REPORT", "SUPPLIER_STATED")

PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
FEASIBLE, INFEASIBLE, UNDETERMINED = "FEASIBLE", "INFEASIBLE", "UNDETERMINED"
#: ``Subject.domain`` of a test domain other than the clear aperture (a stated diameter).
TEST_DOMAIN = "TEST"

CONTEXT = ("surface_shape", "surface_form", "material", "element_shape", "outline_diameter_mm", "clear_diameter_mm",
           "test_diameter_mm", "characteristic", "domain")

_DOMAIN = ("domain", "the form requirement's test domain: the clear aperture (subject L1/S1@CLEAR) by default and "
           "when no form requirement is stated, or a stated diameter (subject L1/S1@TEST, context test_diameter_mm)")
_REFERENCE = ("reference_sphere", "VERTEX_AND_RIM: through the vertex and the profile point at the test-domain rim")
_COUNT_BOUNDS = ("bounds", "BOUNDED [feasible, feasible + undetermined] when some counted method is UNDETERMINED")

METRICS: tuple[MetricDef, ...] = (
    MetricDef(
        "form_test_methods_standard_count", FAMILY, SURFACE, "count", "Standard form test methods",
        "Number of the profile's SURFACE_FORM test methods with areal coverage (FULL_AREAL or STITCHED_AREAL) and no "
        "dedicated tooling whose every envelope predicate passes for the surface over its form test domain "
        "(details.candidates lists every method with its predicate checks).",
        CONTEXT, (_DOMAIN, _REFERENCE, _COUNT_BOUNDS)),
    MetricDef(
        "form_test_methods_any_count", FAMILY, SURFACE, "count", "Form test methods including dedicated tooling",
        "Number of the profile's SURFACE_FORM test methods with areal coverage (FULL_AREAL or STITCHED_AREAL), "
        "dedicated tooling (a CGH null) included, whose every envelope predicate passes for the surface over its "
        "form test domain.",
        CONTEXT, (_DOMAIN, _REFERENCE, _COUNT_BOUNDS)),
    MetricDef(
        "form_test_uncertainty_ratio", FAMILY, SURFACE, "1", "Form test uncertainty ratio T / (2U)",
        "T / (2U), the largest over the methods that are feasible for the surface, have areal coverage and state a "
        "qualified expanded uncertainty U (basis USER_QUALIFIED, CALIBRATION_REPORT or SUPPLIER_STATED; its k in "
        "details): T is the required PV form tolerance (form.pv), U converted exactly to T's unit. BOUNDED when an "
        "UNDETERMINED method would give a larger ratio. No form requirement: NOT_APPLICABLE (nothing to verify); "
        "no PV tolerance, no qualified U or no feasible method: MISSING_INPUT with the reason.",
        CONTEXT, (_DOMAIN, ("definition", "T / (2U): the tolerance band over twice the expanded uncertainty"))),
)

#: A shape-fact function with ``surface_metrics.surface_facts``'s signature (tests pass hand-made facts).
FactsFunction = Callable[[lm.LensSurface, str, str, Decimal], SurfaceFacts]
#: The computed ``SurfaceFacts`` fields (unknown when the facts are UNRESOLVED and no finer per-field statement is
#: available).
COMPUTED_FIELDS = frozenset({"max_slope_deg", "min_concave_radius_mm", "min_convex_radius_mm", "max_abs_departure_um",
                             "max_abs_departure_slope_um_per_mm", "inflections_r_mm", "sag_range_mm"})


# --------------------------------------------------------------------------------------------- predicates

def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float):
        return number_text(to_decimal(value))
    if isinstance(value, (Decimal, int, Fraction)):
        return number_text(to_decimal(value))
    return str(value)


def _limit(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return to_decimal(value)
    except ValueError:
        return None


def _tokens(value: Any) -> list[str]:
    if isinstance(value, str):
        return [t for t in value.split("|") if t]
    return [str(t) for t in value or ()]


def _check(predicate: str, required: Any, actual: Any, result: str, note: str | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"predicate": predicate, "required": required, "actual": actual, "result": result}
    if note:
        entry["note"] = note
    return entry


def _at_most(predicate: str, limit: Decimal, actual: Extremum | Decimal | float | None,
             note: str | None = None, bound_of: float | None = None) -> dict[str, Any]:
    """``actual <= limit``; an ``Extremum`` with a conservative ``bound`` (or a number with ``bound_of``) passes only
    when the bound does."""

    required = f"<= {number_text(limit)}"
    if actual is None:
        return _check(predicate, required, None, UNKNOWN, note or "the surface model did not resolve this fact")
    if isinstance(actual, Extremum):
        value = Fraction(to_decimal(actual.value))
        bound = None if actual.bound is None else Fraction(to_decimal(actual.bound))
        shown: Any = {"value": _text(actual.value), "r_mm": _text(actual.r_mm), "region": actual.region}
        if bound is not None:
            shown["bound"] = _text(actual.bound)
    else:
        value = Fraction(to_decimal(actual))
        bound = None if bound_of is None else Fraction(to_decimal(bound_of))
        shown = _text(actual) if bound is None else {"value": _text(actual), "bound": _text(bound_of)}
    if value > Fraction(limit):
        return _check(predicate, required, shown, FAIL, note)
    if bound is not None and bound > Fraction(limit):
        return _check(predicate, required, shown, UNKNOWN, "the limit lies between the value and its bound")
    return _check(predicate, required, shown, PASS, note)


def _at_least(predicate: str, limit: Decimal, actual: Decimal | None, note: str | None = None) -> dict[str, Any]:
    required = f">= {number_text(limit)}"
    if actual is None:
        return _check(predicate, required, "infinite", PASS, note)
    result = PASS if Fraction(actual) >= Fraction(limit) else FAIL
    return _check(predicate, required, _text(actual), result, note)


def _form_convex(facts: SurfaceFacts) -> bool | None:
    return None if facts.form is None else {"CONVEX": True, "CONCAVE": False, "PLANO": False}.get(facts.form)


def check_method(method: Mapping[str, Any], facts: SurfaceFacts, test_diameter_mm: Decimal, *,
                 vertex_radius_mm: Decimal | None = None, convex: bool | None = None,
                 radius_known: bool | None = None, unresolved: Collection[str] | None = None) -> dict[str, Any]:
    """The candidate record of one test ``method`` for a surface over a test domain of ``test_diameter_mm``:
    ``{method_id, verdict, coverage, dedicated_tooling, checks, uncertainty, source_refs}``.

    ``facts``: the surface's shape facts over the test domain. ``vertex_radius_mm``: |R_vertex| exactly (default: from
    ``facts.vertex_radius_mm``; ``None`` with ``radius_known`` true or a PLANE shape: no radius, infinite).
    ``convex``: whether the surface is convex at its vertex seen from the air (default: from ``facts.form``).
    ``unresolved``: the ``SurfaceFacts`` fields the surface model could not resolve (default: every computed field
    when ``facts.state`` is UNRESOLVED); a predicate on such a field is UNKNOWN. A bounded fact (its certified bound,
    ``inflection_count``, ``sag_range_bound_mm``) is checked on its conservative side."""

    envelope = method.get("envelope") or {}
    requires = set(_tokens(envelope.get("requires")))
    if vertex_radius_mm is None and facts.vertex_radius_mm is not None and not radius_known:
        vertex_radius_mm = abs(to_decimal(facts.vertex_radius_mm))
    if convex is None:
        convex = _form_convex(facts)
    flat_reference = facts.shape in ("PLANE", "SPHERE")
    if unresolved is None:
        unresolved = () if facts.state in (EXACT, BOUNDED) else COMPUTED_FIELDS
    open_fields = set(unresolved)
    checks: list[dict[str, Any]] = []
    for key in ENVELOPE_KEYS:
        value = envelope.get(key)
        if value is None:
            if key in requires:
                checks.append(_check(key, None, None, UNKNOWN, "the method's envelope does not state this limit, "
                                     "which it requires"))
            continue
        if key in ("shapes", "forms"):
            allowed = _tokens(value)
            actual = facts.shape if key == "shapes" else facts.form
            if key == "forms" and (actual is None or open_fields & {"min_concave_radius_mm", "min_convex_radius_mm"}):
                checks.append(_check(key, allowed, actual, UNKNOWN, "the surface model did not resolve the sign of "
                                     "the local curvature everywhere"))
            else:
                checks.append(_check(key, allowed, actual, PASS if actual in allowed else FAIL))
            continue
        if key == "inflection_allowed":
            bounds: tuple[int, int | None] | None = (0, 0) if flat_reference else (
                None if "inflections_r_mm" in open_fields else facts.inflection_bounds())
            count: Any = None if bounds is None else (bounds[0] if bounds[0] == bounds[1] else
                                                      {"value": bounds[0], "lower": bounds[0], "upper": bounds[1]})
            if value is True:
                checks.append(_check(key, True, count, PASS))
            elif bounds is None:
                checks.append(_check(key, False, None, UNKNOWN, "the surface model did not resolve inflections"))
            else:
                note = None if not facts.inflections_r_mm or flat_reference else "inflections at r = " + ", ".join(
                    _text(r) or "" for r in facts.inflections_r_mm) + " mm"
                if bounds[0] > 0:
                    result = FAIL
                elif bounds[1] == 0:
                    result = PASS
                else:
                    result = UNKNOWN
                    note = "an inflection could not be ruled out" + (f"; {note}" if note else "")
                checks.append(_check(key, False, count, result, note))
            continue
        limit = _limit(value)
        if limit is None:
            checks.append(_check(key, _text(value), None, UNKNOWN, "the limit is not a number"))
            continue
        if key == "max_test_diameter_mm":
            checks.append(_at_most(key, limit, test_diameter_mm))
        elif key == "min_test_diameter_mm":
            checks.append(_at_least(key, limit, test_diameter_mm))
        elif key == "min_r_number":
            r_number = None if vertex_radius_mm is None else Fraction(vertex_radius_mm) / Fraction(test_diameter_mm)
            checks.append(_at_least(key, limit, None if r_number is None else to_decimal(r_number),
                                    "no vertex radius (plane): infinite" if r_number is None else None))
        elif key == "max_convex_radius_mm":
            if vertex_radius_mm is None:
                checks.append(_check(key, f"<= {number_text(limit)}", "infinite", PASS, "no vertex radius: not convex"))
            elif convex is None:
                checks.append(_check(key, f"<= {number_text(limit)}", _text(vertex_radius_mm), UNKNOWN,
                                     "whether the surface is convex at its vertex is not known"))
            elif not convex:
                checks.append(_check(key, f"<= {number_text(limit)}", _text(vertex_radius_mm), PASS,
                                     "not convex: the limit concerns convex surfaces"))
            else:
                checks.append(_at_most(key, limit, vertex_radius_mm))
        elif key == "max_abs_radius_mm":
            if vertex_radius_mm is None:
                checks.append(_check(key, f"<= {number_text(limit)}", "infinite", FAIL, "no vertex radius (plane)"))
            else:
                checks.append(_at_most(key, limit, vertex_radius_mm))
        elif key == "max_slope_deg":
            checks.append(_at_most(key, limit, None if key in open_fields else facts.max_slope_deg))
        elif key in ("max_departure_um", "max_departure_slope_um_per_mm"):
            if flat_reference:
                checks.append(_at_most(key, limit, Decimal(0), f"a {facts.shape.lower()} is its own reference"))
            else:
                field = "max_abs_departure_um" if key == "max_departure_um" else "max_abs_departure_slope_um_per_mm"
                checks.append(_at_most(key, limit, None if field in open_fields else getattr(facts, field)))
        elif key == "max_sag_mm":
            checks.append(_at_most(key, limit, None if "sag_range_mm" in open_fields else facts.sag_range_mm,
                                   bound_of=facts.sag_range_bound_mm))
    results = {c["result"] for c in checks}
    verdict = INFEASIBLE if FAIL in results else (UNDETERMINED if UNKNOWN in results else FEASIBLE)
    return {"method_id": method.get("method_id"), "title": method.get("title"), "verdict": verdict,
            "coverage": method.get("coverage"), "dedicated_tooling": bool(method.get("dedicated_tooling")),
            "checks": checks, "uncertainty": _uncertainty(method), "source_refs": list(method.get("source_refs") or ())}


def _uncertainty(method: Mapping[str, Any]) -> dict[str, Any] | None:
    """The method's qualified expanded uncertainty as JSON-safe texts with ``qualified`` (a usable value, unit, k and
    basis), ``None`` when it states none."""

    entry = method.get("expanded_uncertainty")
    if not entry:
        return None
    value, k = _limit(entry.get("value")), _limit(entry.get("k"))
    unit, basis = entry.get("unit"), entry.get("basis")
    qualified = (value is not None and value > 0 and k is not None and k > 0 and basis in QUALIFIED_BASES
                 and isinstance(unit, str) and unit in ("nm", "um", "mm", "m"))
    return {"value": _text(value), "unit": unit, "k": _text(k), "basis": basis,
            "conditions": entry.get("conditions"), "source_refs": list(entry.get("source_refs") or ()),
            "qualified": qualified}


def form_methods(methods: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The methods whose ``characteristics`` include ``SURFACE_FORM``, sorted by ``method_id``."""

    found = [m for m in methods if CHARACTERISTIC in _tokens(m.get("characteristics"))]
    return sorted(found, key=lambda m: str(m.get("method_id")))


# --------------------------------------------------------------------------------------------- metrics

def _count(candidates: list[dict[str, Any]], *, dedicated: bool) -> tuple[int, int, list[str], list[str]]:
    eligible = [c for c in candidates if c["coverage"] in AREAL and (dedicated or not c["dedicated_tooling"])]
    feasible = [c["method_id"] for c in eligible if c["verdict"] == FEASIBLE]
    undetermined = [c["method_id"] for c in eligible if c["verdict"] == UNDETERMINED]
    return len(feasible), len(undetermined), feasible, undetermined


def count_measurement(metric_id: str, subject: Any, candidates: list[dict[str, Any]], context: dict[str, Any],
                      details: dict[str, Any], location: dict[str, Any], *, dedicated: bool) -> Measurement:
    feasible, undetermined, feasible_ids, undetermined_ids = _count(candidates, dedicated=dedicated)
    what = "including dedicated tooling" if dedicated else "without dedicated tooling"
    details = dict(details, counted=feasible_ids, undetermined=undetermined_ids)
    if undetermined:
        return Measurement(
            metric_id, subject, BOUNDED, value=Decimal(feasible), lower=Decimal(feasible),
            upper=Decimal(feasible + undetermined), reason="METHOD_FEASIBILITY_UNDETERMINED",
            message=f"{feasible} to {feasible + undetermined} areal form test methods {what} can measure "
                    f"{subject.subject_id} ({len(undetermined_ids)} undetermined).",
            location=location, context=context, details=details)
    return Measurement(
        metric_id, subject, EXACT, value=Decimal(feasible),
        message=f"{feasible} areal form test method{'s' if feasible != 1 else ''} {what} can measure "
                f"{subject.subject_id}.",
        location=location, context=context, details=details)


def _ratio(form: rq.FormRequirement | None, candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """The uncertainty ratio as ``{state, value?, lower?, upper?, reason?, message, details}``."""

    if form is None:
        return {"state": NOT_APPLICABLE, "reason": "NO_FORM_REQUIREMENT",
                "message": "no surface form requirement is stated, so there is no tolerance to verify"}
    if form.pv is None:
        if form.text is not None:
            return {"state": MISSING_INPUT, "reason": "UNINTERPRETED_DECLARATION",
                    "message": f"the form requirement is the text {form.text!r}, which the checker does not "
                               "interpret (state form.pv with an explicit unit)"}
        return {"state": MISSING_INPUT, "reason": "NO_PV_TOLERANCE",
                "message": "the form requirement states no PV tolerance"}
    tolerance_mm = convert(form.pv.value, form.pv.unit, "mm")
    usable = [c for c in candidates if c["coverage"] in AREAL and c["verdict"] in (FEASIBLE, UNDETERMINED)]
    ratios: list[tuple[Fraction, dict[str, Any]]] = []
    for candidate in usable:
        uncertainty = candidate["uncertainty"]
        if not uncertainty or not uncertainty["qualified"]:
            continue
        u_mm = convert(Decimal(uncertainty["value"]), uncertainty["unit"], "mm")
        ratios.append((tolerance_mm / (2 * u_mm), candidate))
    entries = [{"method_id": c["method_id"], "verdict": c["verdict"], "ratio": number_text(to_decimal(r)),
                "uncertainty": c["uncertainty"]} for r, c in ratios]
    details = {"tolerance": form.pv.as_dict(), "ratios": entries}
    feasible = [(r, c) for r, c in ratios if c["verdict"] == FEASIBLE]
    undetermined = [(r, c) for r, c in ratios if c["verdict"] == UNDETERMINED]
    if not feasible:
        if undetermined:
            return {"state": UNRESOLVED, "reason": "METHOD_FEASIBILITY_UNDETERMINED", "details": details,
                    "message": "only methods whose feasibility is undetermined state a qualified uncertainty"}
        if usable:
            return {"state": MISSING_INPUT, "reason": "NO_QUALIFIED_UNCERTAINTY", "details": details,
                    "message": "no feasible areal method states a qualified expanded uncertainty"}
        return {"state": MISSING_INPUT, "reason": "NO_FEASIBLE_METHOD", "details": details,
                "message": "no areal form test method is feasible for the surface"}
    best, best_candidate = max(feasible, key=lambda item: (item[0], str(item[1]["method_id"])))
    uncertainty = best_candidate["uncertainty"]
    details.update(method_id=best_candidate["method_id"], k=uncertainty["k"], expanded_uncertainty=uncertainty)
    message = (f"T / (2U) = {number_text(form.pv.value)} {form.pv.unit} / (2 x {uncertainty['value']} "
               f"{uncertainty['unit']}, k = {uncertainty['k']}) = {number_text(to_decimal(best))} with "
               f"{best_candidate['method_id']}")
    higher = [r for r, _ in undetermined if r > best]
    if higher:
        return {"state": BOUNDED, "value": to_decimal(best), "lower": to_decimal(best),
                "upper": to_decimal(max(higher)), "reason": "METHOD_FEASIBILITY_UNDETERMINED", "details": details,
                "message": message + "; an undetermined method could give more"}
    return {"state": EXACT, "value": to_decimal(best), "details": details, "message": message}


def _inscribed_radius(outline: lm.Outline) -> Decimal:
    hx, hy = (Decimal(t) for t in outline.half_widths_text)
    return hx if outline.shape == lm.CIRCLE else min(hx, hy)


def _facts(facts_of: FactsFunction | None, surface: lm.LensSurface, element_id: str, domain: str,
           radius: Decimal) -> tuple[SurfaceFacts, Collection[str] | None]:
    """The surface's facts and its unresolved fields (``surface_metrics.analyse_surface``), or a given function's
    facts (unresolved fields then follow ``facts.state``)."""

    if facts_of is None:
        analysis = surface_metrics.analyse_surface(surface, element_id, domain, radius)
        return analysis.facts, tuple(analysis.unresolved)
    return facts_of(surface, element_id, domain, radius), None


def _surface_measurements(part: lm.LensPart, surface: lm.LensSurface, req: rq.SurfaceRequirements,
                          methods: list[Mapping[str, Any]], facts_of: FactsFunction | None) -> list[Measurement]:
    form = req.form
    domain = form.domain if form is not None else rq.FormDomain(rq.CLEAR_APERTURE)
    context = surface_context(part, surface)
    context["characteristic"] = CHARACTERISTIC
    test_info: dict[str, Any] = domain.as_dict()
    if domain.kind == rq.DIAMETER and domain.diameter_mm is not None:
        token = TEST_DOMAIN
        diameter = domain.diameter_mm
        radius = diameter / 2
    else:
        token = "CLEAR"
        context["domain"] = "CLEAR"
        if surface.clear_aperture is None:
            diameter = radius = Decimal(0)
        else:
            radius = surface_metrics.outline_radius(surface.clear_aperture)
            diameter = 2 * radius
            if surface.clear_aperture.shape != lm.CIRCLE:
                test_info["note"] = ("a rectangular clear aperture is evaluated over the circle through its corners "
                                     "(radius = half diagonal)")
    subject = surface_subject(part.element_id, surface.surface_id, token)
    test_info["diameter_mm"] = number_text(diameter)
    location = {"test_domain": token, "diameter_mm": number_text(diameter)}
    details: dict[str, Any] = {"test_domain": test_info,
                               "requirement": None if form is None else form.as_dict()}

    def all_three(state: str, reason: str, message: str) -> list[Measurement]:
        return [Measurement(m.metric_id, subject, state, reason=reason, message=message, location=location,
                            context=context, details=details) for m in METRICS]

    if token == "CLEAR" and surface.clear_aperture is None:
        context.pop("domain", None)
        return all_three(MISSING_INPUT, "NO_CLEAR_APERTURE", f"{subject.subject_id}: the Project states no clear "
                         "aperture for the surface, so its form test domain is not known.")
    context["test_diameter_mm"] = diameter
    machined = _inscribed_radius(surface.edge if surface.edge is not None else part.outline)
    if token == TEST_DOMAIN and diameter / 2 > machined:
        return all_three(OUT_OF_MODEL_SCOPE, "TEST_DOMAIN_BEYOND_SURFACE",
                         f"The form test domain of {subject.subject_id} (Ø{number_text(diameter)} mm) is larger than "
                         f"the surface's polished region (Ø{number_text(2 * machined)} mm).")
    try:
        facts, unresolved = _facts(facts_of, surface, part.element_id, token, radius)
    except surface_metrics.Unsupported as exc:
        return all_three(OUT_OF_MODEL_SCOPE, exc.code, f"The shape of {subject.subject_id} is outside the surface "
                         f"model of the test-method check: {exc.message}")
    if facts.form is not None:
        context["surface_form"] = facts.form
    context.setdefault("surface_shape", facts.shape)
    details["facts"] = {"state": facts.state, "reason": facts.reason, "shape": facts.shape, "form": facts.form,
                        "unresolved": sorted(unresolved) if unresolved is not None else None,
                        "method": facts.method}
    if not methods:
        return all_three(MISSING_INPUT, "NO_TEST_METHODS", "The capability profile declares no SURFACE_FORM test "
                         f"method to check {subject.subject_id} against.")
    radius_text = surface.radius_text
    vertex_radius = None if radius_text is None else abs(Decimal(radius_text))
    convexity = surface.convexity
    convex = None if convexity is None else convexity == "CX"
    candidates = [check_method(m, facts, diameter, vertex_radius_mm=vertex_radius, convex=convex,
                               radius_known=True, unresolved=unresolved) for m in methods]
    details["candidates"] = candidates
    out = [count_measurement("form_test_methods_standard_count", subject, candidates, context, details, location,
                             dedicated=False),
           count_measurement("form_test_methods_any_count", subject, candidates, context, details, location,
                             dedicated=True)]
    ratio = _ratio(form, candidates)
    ratio_details = dict(details, ratio=ratio.get("details"))
    out.append(Measurement(
        "form_test_uncertainty_ratio", subject, ratio["state"], value=ratio.get("value"), lower=ratio.get("lower"),
        upper=ratio.get("upper"), reason=ratio.get("reason"),
        message=f"{subject.subject_id}: {ratio['message']}.", location=location, context=context,
        details=ratio_details))
    return out


def measure(parts: Sequence[lm.LensPart], problems: Sequence[lm.ElementProblem],
            part_requirements: Mapping[str, rq.PartRequirements] | None, methods: Sequence[Mapping[str, Any]], *,
            facts: FactsFunction | None = None) -> list[Measurement]:
    """Every DFT measurement: per surface of each part, the standard and any method counts and the uncertainty ratio
    over its form test domain; ``problems`` (elements the export cannot model) give out-of-scope rows. ``methods``:
    the effective profile's method records (validated dicts); ``facts``: the shape-fact function (default
    ``surface_metrics.surface_facts``)."""

    candidates = form_methods(methods)
    out: list[Measurement] = []
    for part in parts:
        req = rq.lookup(part_requirements, part.element_id)
        for surface in part.surfaces:
            out += _surface_measurements(part, surface, req.surface(surface.surface_id), candidates, facts)
    out += problem_measurements(problems, METRICS, "the form test-method check")
    return out
