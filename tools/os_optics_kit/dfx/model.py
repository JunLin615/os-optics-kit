"""Records shared by the DFX checker (``os-optics-kit dfx``): subjects, metric definitions, measurements, units and the
outcome vocabulary. Pure Python, no third-party or Engine import.

The checker has three layers, kept apart so that evaluation is a pure function:

1. **Facts.** The family modules (``dfm``, ``dfa``, ``dft``) turn already-loaded inputs (``LensPart`` records, the
   Engine's optical-solid report, an assembly plan's findings, structured requirements) into ``Measurement`` records:
   one value of one metric for one subject, with its unit, convention, location and the scope attributes a limit can
   be selected by (``context``). A measurement that cannot be made carries ``value None`` and a ``state`` that says why.
2. **Evaluation** (``evaluate``): the active capability profile's rules (rule -> metric, comparator) and limit rows
   (scope, value, unit, policy, sources) applied to the measurements. Deterministic, no file access.
3. **Writing** (``report``): JSON, Markdown and CSV of the evaluated report.

Numbers that a person writes (profile limits, requirement tolerances, Project decimals) are ``decimal.Decimal``;
computed geometry is a float converted with ``to_decimal`` (shortest round-trip text, never NaN or infinity).
Comparisons between a measurement and a limit are exact (``fractions.Fraction``) after a unit conversion by an exact
factor (``UNITS``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Any

# --------------------------------------------------------------------------------------------- families, outcomes

#: The rule families. ``dfx check --family`` selects any combination.
FAMILIES = ("DFM", "DFA", "DFT")

#: Outcome of one (rule, subject) row, the checker's own vocabulary:
#: PASS: the measurement meets the limit; ADVISORY: it does not, under an advisory policy; MANUAL_REVIEW: a person
#: must decide (manual policy, or a case the rule routes to review); FAIL: it does not, under a hard policy;
#: NOT_EVALUATED: no decision (missing input, no limit in scope, unsupported model, unresolved boundary);
#: NOT_APPLICABLE: the rule does not concern this subject (an asphere rule on a sphere).
PASS = "PASS"
ADVISORY = "ADVISORY"
MANUAL_REVIEW = "MANUAL_REVIEW"
FAIL = "FAIL"
NOT_EVALUATED = "NOT_EVALUATED"
NOT_APPLICABLE = "NOT_APPLICABLE"
OUTCOMES = (PASS, ADVISORY, MANUAL_REVIEW, FAIL, NOT_EVALUATED, NOT_APPLICABLE)

#: The Engine's status vocabulary and its "worst of" order (``LocalValidationStatusV1``): a row's ``status``.
STATUS_ORDER = ("NOT_APPLICABLE", "PASS", "WARNING", "UNKNOWN", "OUT_OF_MODEL_SCOPE", "FAIL")

#: Measurement states. ``EXACT``: ``value`` is the metric (a model number, or a computed extremum whose certified
#: bound meets the attained value to rounding level); ``BOUNDED``: the true value certainly lies in ``[lower, upper]``
#: (``value`` the best estimate inside: an attained extremum, a proven count); the other states carry no value:
#: ``MISSING_INPUT`` (an input the metric needs was not given: no spec, no plan, no requirement, no qualified
#: uncertainty), ``OUT_OF_MODEL_SCOPE`` (the geometry or model is outside what the metric is defined for: a Zernike
#: surface, a thin lens), ``NOT_APPLICABLE`` (the metric does not exist for this subject: the departure of a sphere),
#: ``UNRESOLVED`` (no usable value: the computation did not converge, or a quantity is not finite or not decided).
EXACT = "EXACT"
BOUNDED = "BOUNDED"
MISSING_INPUT = "MISSING_INPUT"
OUT_OF_MODEL_SCOPE = "OUT_OF_MODEL_SCOPE"
UNRESOLVED = "UNRESOLVED"
MEASUREMENT_STATES = (EXACT, BOUNDED, MISSING_INPUT, OUT_OF_MODEL_SCOPE, NOT_APPLICABLE, UNRESOLVED)

#: Limit policies (per limit row; a supplier sets its own): a measurement that does not meet the limit is FAIL (HARD),
#: ADVISORY (ADVISORY) or MANUAL_REVIEW (MANUAL); one that meets it is PASS. DISABLED rows are not evaluated (the
#: rule's coverage says so).
HARD = "HARD"
ADVISORY_POLICY = "ADVISORY"
MANUAL = "MANUAL"
DISABLED = "DISABLED"
POLICIES = (HARD, ADVISORY_POLICY, MANUAL, DISABLED)
VIOLATION_OUTCOME = {HARD: FAIL, ADVISORY_POLICY: ADVISORY, MANUAL: MANUAL_REVIEW}

COMPARATORS = ("<=", "<", ">=", ">")

# --------------------------------------------------------------------------------------------- subjects

#: Subject kinds a metric is measured on.
LENS_ELEMENT = "LENS_ELEMENT"      # one glass element (``L1``, ``SN/L4:G1``)
SURFACE = "SURFACE"                # one surface of a glass element, over one domain
BODY_PAIR = "BODY_PAIR"            # two placed optical bodies of the Project
UNIT = "UNIT"                      # a compound unit of the Project
PLAN_ITEM = "PLAN_ITEM"            # an item (or item pair) of an assembly plan revision
PLAN = "PLAN"                      # an assembly plan revision as a whole
SUBJECT_KINDS = (LENS_ELEMENT, SURFACE, BODY_PAIR, UNIT, PLAN_ITEM, PLAN)


@dataclass(frozen=True)
class Subject:
    """What a row is about. ``subject_id`` is unique per kind within one report and stable across runs of the same
    inputs: ``L1`` (element), ``L1/S2@CLEAR`` (surface over a domain), ``L1+L2`` (pair, ids sorted), ``plan:r0003``,
    ``plan:r0003/item-7``. ``element_id`` / ``surface_id`` / ``domain`` name the parts when they apply."""

    kind: str
    subject_id: str
    element_id: str | None = None
    surface_id: str | None = None
    domain: str | None = None
    label: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "id": self.subject_id}
        for key in ("element_id", "surface_id", "domain", "label"):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        return out

    def sort_key(self) -> tuple[str, str]:
        return (self.kind, self.subject_id)


# --------------------------------------------------------------------------------------------- units

#: Unit dimensions and their units, each an exact factor to the dimension's canonical unit (the first entry).
#: ``length``: mm; ``angle``: deg; ``slope``: um/mm (a height change per lateral distance: departure slope, slope
#: error); ``ratio``: a pure number; ``count``: an integer number of things.
UNITS: dict[str, dict[str, Fraction]] = {
    "length": {"mm": Fraction(1), "um": Fraction(1, 1000), "nm": Fraction(1, 1000000), "m": Fraction(1000)},
    "angle": {"deg": Fraction(1), "arcmin": Fraction(1, 60), "arcsec": Fraction(1, 3600)},
    "slope": {"um/mm": Fraction(1), "nm/mm": Fraction(1, 1000)},
    "ratio": {"1": Fraction(1), "%": Fraction(1, 100)},
    "count": {"count": Fraction(1)},
}


def unit_dimension(unit: str) -> str | None:
    """The dimension of ``unit`` (``"um"`` -> ``"length"``), ``None`` for an unknown unit."""

    for dimension, units in UNITS.items():
        if unit in units:
            return dimension
    return None


def convert(value: Decimal | Fraction | int, from_unit: str, to_unit: str) -> Fraction:
    """``value`` in ``from_unit`` expressed exactly in ``to_unit`` (same dimension; ``ValueError`` otherwise)."""

    source, target = unit_dimension(from_unit), unit_dimension(to_unit)
    if source is None or target is None or source != target:
        raise ValueError(f"cannot convert {from_unit!r} to {to_unit!r}")
    units = UNITS[source]
    return Fraction(value) * units[from_unit] / units[to_unit]


def to_decimal(value: float | int | Decimal | Fraction | str) -> Decimal:
    """A finite number as ``Decimal``: a float by its shortest round-trip text (``repr``), a Fraction to 17
    significant digits; ``ValueError`` for NaN, infinity or a non-number."""

    if isinstance(value, bool):
        raise ValueError("a boolean is not a number")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"not a finite number: {value!r}")
        number = Decimal(repr(value))
    elif isinstance(value, Fraction):
        with localcontext() as context:
            context.prec = 17
            number = Decimal(value.numerator) / Decimal(value.denominator)
        number = number.normalize() if number != 0 else Decimal(0)
    else:
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            raise ValueError(f"not a number: {value!r}") from None
    if not number.is_finite():
        raise ValueError(f"not a finite number: {value!r}")
    return number


def number_text(value: Decimal | None) -> str | None:
    """Plain decimal text without exponent or trailing zeros (``Decimal("1.50")`` -> ``"1.5"``), ``None`` stays."""

    if value is None:
        return None
    if value == 0:
        return "0"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


# --------------------------------------------------------------------------------------------- metrics

#: Scope attributes a limit row may constrain, with their kind: ``enum`` attributes match a ``A|B`` list, ``number``
#: attributes an interval ``[a,b)`` in the attribute's unit (the suffix of its name). A measurement's ``context``
#: supplies them; an attribute a measurement does not supply never matches a row that constrains it.
SCOPE_ATTRIBUTES: dict[str, str] = {
    "process": "enum",              # fabrication route id (profile ``processes``): --process, or the profile's default
    "surface_shape": "enum",        # PLANE | SPHERE | CONIC | EVEN_ASPHERE (rotationally symmetric shapes)
    "surface_form": "enum",         # CONVEX | CONCAVE | PLANO | MIXED (sign of the local curvature over the domain)
    "domain": "enum",               # CLEAR | MACHINED | OVERRUN (the region a surface metric covers)
    "material": "enum",             # the element's material id (N-BK7, ...)
    "characteristic": "enum",       # DFT: SURFACE_FORM, ...
    "element_shape": "enum",        # ROUND | RECTANGULAR outline
    "coating_kind": "enum",         # the kind of the surface's coating record, NONE without a coating (COATING_KINDS)
    "outline_diameter_mm": "number",  # an element's outline diameter (a rectangle: its diagonal)
    "clear_diameter_mm": "number",    # the larger clear-aperture diameter of the element's two surfaces / the surface's
    "test_diameter_mm": "number",     # DFT: the diameter of the required test domain
    "form_definition": "enum",        # IRREGULARITY | TOTAL: what a requested form PV covers (power excluded or not)
    "slope_window_mm": "number",      # the evaluation window of a requested slope error (requirements window_mm)
    "access_purpose": "enum",         # DFA: what a declared access region is for (ACCESS_PURPOSES), NONE: none declared
}

#: Values of the enum scope attributes the checker itself produces (a profile may also name process / material /
#: characteristic ids it declares).
SURFACE_SHAPES = ("PLANE", "SPHERE", "CONIC", "EVEN_ASPHERE")
SURFACE_FORMS = ("CONVEX", "CONCAVE", "PLANO", "MIXED")
DOMAINS = ("CLEAR", "MACHINED", "OVERRUN")
CHARACTERISTICS = ("SURFACE_FORM",)
ELEMENT_SHAPES = ("ROUND", "RECTANGULAR")
#: The Engine's coating kinds; ``NONE``: the Project puts no coating on the surface, or states it uncoated;
#: ``UNSTATED``: it names a coating whose record or kind is not known.
COATING_KINDS = ("NONE", "ANTI_REFLECTION", "DIELECTRIC_HIGH_REFLECTOR", "METALLIC_REFLECTOR", "BEAMSPLITTER",
                 "DICHROIC", "BANDPASS", "EDGEPASS", "NOTCH", "NEUTRAL_DENSITY", "UNSTATED")
#: What a declared access region of an assembly plan is for (requirements ``access_regions``): ``TOOL`` a key or
#: screwdriver at a fastener, ``ADJUSTMENT`` a hand or a tool at an adjuster, ``HAND`` a hand placing or holding a part;
#: ``NONE``: the requirements declare no region.
ACCESS_PURPOSES = ("TOOL", "ADJUSTMENT", "HAND", "NONE")
#: What a requested surface form PV covers (requirements ``form.definition``): ``IRREGULARITY`` the deviation left
#: after the power (the best-fit radius change) is removed, as the irregularity of ISO 10110-5 and of supplier tables;
#: ``TOTAL`` the whole deviation from the nominal surface, power included.
FORM_DEFINITIONS = ("IRREGULARITY", "TOTAL")
#: Numbers the checker reads from a requirements file or a limit row: ``0`` or a magnitude in
#: ``[1e-NUMBER_EXPONENT_LIMIT, 1e+NUMBER_EXPONENT_LIMIT)``, so that a report never expands a number such as
#: ``1e999999`` into a million digits.
NUMBER_EXPONENT_LIMIT = 12


def within_number_limit(number: Decimal) -> bool:
    """Whether a finite ``number`` is 0 or its magnitude is in ``[1e-12, 1e12)`` (``NUMBER_EXPONENT_LIMIT``)."""

    return number == 0 or -NUMBER_EXPONENT_LIMIT <= number.adjusted() < NUMBER_EXPONENT_LIMIT


@dataclass(frozen=True)
class MetricDef:
    """One metric the checker can measure. ``metric_id`` is stable (rules refer to it); ``unit`` is the canonical unit
    its values are in (a limit may use any unit of the same ``dimension``); ``definition`` says exactly what is
    measured, including the convention (reference sphere, domain, sign) and the numerical method; ``subject`` the
    subject kind; ``context`` the scope attributes its measurements supply. ``defining_scope``: the context attributes
    that are part of the quantity's definition (a slope error's window, what a form PV covers): every limit row of the
    metric that is not DISABLED must state them, a number attribute as one value ``[w,w]`` (``profile`` refuses it
    otherwise), so a limit is never compared with a request of another definition."""

    metric_id: str
    family: str
    subject: str
    unit: str
    title: str
    definition: str
    context: tuple[str, ...] = ()
    conventions: tuple[tuple[str, str], ...] = ()
    defining_scope: tuple[str, ...] = ()

    @property
    def dimension(self) -> str:
        dimension = unit_dimension(self.unit)
        assert dimension is not None, self.unit
        return dimension

    def as_dict(self) -> dict[str, Any]:
        return {"metric_id": self.metric_id, "family": self.family, "subject": self.subject, "unit": self.unit,
                "dimension": self.dimension, "title": self.title, "definition": self.definition,
                "context": list(self.context), "conventions": dict(self.conventions),
                "defining_scope": list(self.defining_scope)}


@dataclass(frozen=True)
class Measurement:
    """One value of one metric for one subject.

    ``value``: the measured value in the metric's canonical unit, ``None`` unless ``state`` is EXACT or BOUNDED.
    ``lower`` / ``upper``: for BOUNDED, the interval that certainly holds the true value (either may be ``None`` for a
    one-sided bound); a limit is decided only when the whole interval falls on one side of it.
    ``reason``: a stable code for a state without a value (``NO_SPEC``, ``SURFACE_SHAPE_UNSUPPORTED``, ...) or a
    qualifier of a value; ``message``: one sentence for a person.
    ``conversion``: how the value follows from a text of the inputs (an ISO 10110 indication, its wavelength); every
    row with the value shows it, in its message, its ``details.conversion`` and the Markdown report.
    ``covers``: what part of the subject the value holds for, where that is less than the whole (the rays of a run reach
    r = 4.2 mm of a 9 mm clear radius); every row with the value shows it the same way (``details.covers``).
    ``location``: where the value occurs (``{"r_mm": "17.098", "region": "INTERIOR"}``), as JSON-safe texts.
    ``context``: the scope attributes (``SCOPE_ATTRIBUTES``) of this subject: numbers as ``Decimal``, enums as text.
    ``details``: anything else a reader needs (the candidate methods of a DFT row, the Engine finding of a DFA row),
    JSON-safe."""

    metric_id: str
    subject: Subject
    state: str
    value: Decimal | None = None
    lower: Decimal | None = None
    upper: Decimal | None = None
    reason: str | None = None
    message: str | None = None
    location: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)
    conversion: str | None = None
    covers: str | None = None

    def __post_init__(self) -> None:
        if self.state not in MEASUREMENT_STATES:
            raise ValueError(f"unknown measurement state {self.state!r}")
        has_value = self.state in (EXACT, BOUNDED)
        if has_value and self.value is None:
            raise ValueError(f"{self.metric_id}: a {self.state} measurement needs a value")
        if not has_value and self.value is not None:
            raise ValueError(f"{self.metric_id}: a {self.state} measurement carries no value")
        for name in ("value", "lower", "upper"):
            number = getattr(self, name)
            if number is not None and (not isinstance(number, Decimal) or not number.is_finite()):
                raise ValueError(f"{self.metric_id}: {name} must be a finite Decimal, got {number!r}")
        if self.state == EXACT and (self.lower is not None or self.upper is not None):
            raise ValueError(f"{self.metric_id}: an EXACT measurement has no bounds")

    def bounds(self) -> tuple[Decimal | None, Decimal | None]:
        """The interval the true value lies in: ``(value, value)`` when EXACT, ``(lower, upper)`` when BOUNDED."""

        if self.state == EXACT:
            return self.value, self.value
        return self.lower, self.upper


# --------------------------------------------------------------------------------------------- surface facts

@dataclass(frozen=True)
class Extremum:
    """An extreme value of a function over a radial domain and where it is: ``r_mm`` (the radial coordinate),
    ``region`` ``"VERTEX"`` (r = 0), ``"INTERIOR"`` or ``"RIM"`` (the domain's outer end). ``value`` in the unit
    the field that holds it names: attained at ``r_mm`` (a real point evaluation, or beside a ``bound`` the certified
    end of one). ``bound``: a certified value at or beyond the true extremum on the conservative side (above a largest
    value; below a smallest radius), the true extremum lying between ``value`` and ``bound``; ``None`` when the
    extremum is exact (certified to rounding level)."""

    value: float
    r_mm: float
    region: str
    bound: float | None = None


@dataclass(frozen=True)
class SurfaceFacts:
    """The shape facts of one rotationally symmetric surface over one domain ``[0, domain_radius_mm]``, in the part
    frame of ``lens_model`` (sag along +Z from the vertex; ``material_side`` +1 when the glass lies on the +Z side of
    the surface, the element's front surface, -1 for its back surface).

    Produced by ``surface_metrics.surface_facts`` (DFM) and read by the DFT method checks. Conventions:

    * ``max_slope_deg``: the largest angle between the surface normal and the axis, ``atan|dz/dr|``, over the domain;
    * local radii: tangential ``R_t = (1 + z'^2)^(3/2) / z''`` and sagittal ``R_s = r sqrt(1 + z'^2) / z'`` (``R_s`` at
      r = 0 is the vertex radius), signed so that a positive radius is convex seen from the air side (the curvature
      centre inside the glass); ``min_concave_radius_mm`` is the smallest ``|R|`` of either kind where it is negative
      (``None``: no concave point), ``min_convex_radius_mm`` likewise for positive radii;
    * reference sphere: ``reference_radius_mm`` is the sphere through the vertex and the profile point at the domain's
      rim (``VERTEX_AND_RIM``: vertex fixed, no tilt), ``None`` with the departure fields for a plane or sphere;
      ``departure`` is the axial difference ``z(r) - z_ref(r)`` (um); ``departure_slope`` its radial derivative
      (um/mm); both report the largest absolute value over the domain;
    * ``inflections_r_mm``: radii where the tangential curvature certainly changes sign inside the domain (sorted,
      each located to rounding level); ``inflection_count``: ``(lower, upper)`` bounds on the number of sign changes
      when some sub-interval could not be decided (``upper`` ``None``: no finite bound), ``None`` when the number is
      exactly ``len(inflections_r_mm)``;
    * ``sag_range_mm``: the largest minus the smallest sag over the domain (the depth a sag-limited instrument must
      cover; ``None`` when unresolved). It equals ``|sag_at_rim_mm|`` for a monotonic profile only.
      ``sag_range_bound_mm``: a certified upper bound on it when it is not exact (``None``: exact);
    * ``form``: ``None`` when the sign of the local curvature could not be decided everywhere.

    Each extremum is exact or carries a certified ``bound`` (``Extremum``). ``state``: ``EXACT`` (every fact exact),
    ``BOUNDED`` (some fact carries a bound or a count interval, none unresolved) or ``UNRESOLVED`` (``reason`` says
    why; the numeric fields may be ``None``)."""

    element_id: str
    surface_id: str
    domain: str
    domain_radius_mm: float
    shape: str
    form: str | None
    material_side: int
    vertex_radius_mm: float | None
    sag_at_rim_mm: float
    max_slope_deg: Extremum
    min_concave_radius_mm: Extremum | None
    min_convex_radius_mm: Extremum | None
    reference_radius_mm: float | None
    max_abs_departure_um: Extremum | None
    max_abs_departure_slope_um_per_mm: Extremum | None
    inflections_r_mm: tuple[float, ...] = ()
    state: str = EXACT
    reason: str | None = None
    method: str = ""
    sag_range_mm: float | None = None
    inflection_count: tuple[int, int | None] | None = None
    sag_range_bound_mm: float | None = None

    def inflection_bounds(self) -> tuple[int, int | None]:
        """``(lower, upper)`` bounds on the number of inflections (``upper`` ``None``: no finite bound)."""

        if self.inflection_count is not None:
            return self.inflection_count
        return len(self.inflections_r_mm), len(self.inflections_r_mm)
