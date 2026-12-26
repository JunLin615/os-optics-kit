"""Structured requirements per part and surface for the DFX checker (``dfx check --requirements REQ.json``), merged
with the numeric tolerances of a lens spec (``--spec SPEC.json``, ``cad.lens_spec``).

The requirements file (JSON, UTF-8)::

    {
      "schema": "os-optics-kit.dfx-requirements",
      "schema_version": 1,
      "description": "optional text",
      "defaults": {"centre_thickness_tolerance_mm": "0.1",
                   "surfaces": {"*": {"form": {"pv": {"value": "0.5", "unit": "um"}}}}},
      "parts": {
        "L1": {"part_id": "P-1A2B3C4D5E", "centre_thickness_tolerance_mm": "0.05",
               "outline_tolerance_mm": {"plus": "0", "minus": "0.05"},
               "surfaces": {"S1": {"form": {"pv": {"value": "100", "unit": "nm"}, "rms": null,
                                            "definition": "IRREGULARITY", "test_domain": {"diameter_mm": "36"}},
                                   "slope_error": {"value": "1", "unit": "um/mm", "window_mm": "1"},
                                   "radius_tolerance": {"percent": "0.1"},
                                   "polishing_overrun_mm": "1.5",
                                   "mount_opening_diameter_mm": "37"},
                            "*": {"form": {"indication": "3/ 2(0.5); λ = 632.8 nm"},
                                  "chamfer": {"width_mm": "0.3", "angle_deg": "45"}}}}
      }
    }

Numbers are JSON numbers or decimal texts (``"0.05"``), read exactly as ``Decimal``; they must be finite, 0 or of a
magnitude in ``[1e-12, 1e12)`` (``model.within_number_limit``), and tolerances positive (a two-sided
``{"plus", "minus"}`` tolerance may have one side zero). Units are explicit and
closed: ``nm``, ``um`` or ``mm`` for a form PV or RMS, ``um/mm`` or ``nm/mm`` for a slope error. ``radius_tolerance``
is ``{"percent": x}`` (``±`` x % of the vertex radius) or ``{"mm": x}`` (``±`` x mm). ``test_domain`` is
``"CLEAR_APERTURE"`` (the default when absent: the clear aperture the Project states for the surface) or
``{"diameter_mm": x}`` (a centred circle). ``definition`` states what the form PV and RMS cover
(``model.FORM_DEFINITIONS``): ``"IRREGULARITY"`` (power removed, as ISO 10110-5 irregularity) or ``"TOTAL"`` (the
whole deviation from the nominal surface, power included); a form tolerance without it finds no limit (a limit row
states the definition its value holds for). ``chamfer`` is the protective chamfer where the surface meets the part's
cylindrical edge, as the lens spec states it (``cad.lens_model.Chamfer``: ``width_mm`` the width of the chamfer face,
``angle_deg`` its angle to the surface, or ``"none"``); it is a nominal dimension, deducted from the edge and minimum
thickness (``thickness``). ``polishing_overrun_mm`` is how far the polishing tool runs radially beyond the clear
aperture: it adds the OVERRUN domain to the surface's measurements (``dfm``). ``mount_opening_diameter_mm`` is the free
diameter the mount leaves in front of the surface: the bore of its seat, spacer or retaining ring (``mounting``).

A form requirement is stated by numbers (``pv``, ``rms``), by an ``"indication"`` or as a ``"text"``. An indication is
an ISO 10110-5 ``3/A(B/C)`` text, read by ``iso10110``: its irregularity B, converted to nm, is the PV tolerance
(``FormReading``). One that cannot be read, or states no PV tolerance for the test domain, gives no number and says
why. A ``"text"`` (fringes, waves) is carried as a declaration and never interpreted, whatever it says: a metric that
needs a number reports ``UNINTERPRETED_DECLARATION``.

``access_regions`` (optional) declares the room a tool, an adjustment or a hand needs at a part of an assembly plan
(``insertion``: ``plan_access_region_blocked_count``)::

    "access_regions": [
      {"region_id": "M1-knobs", "holding": "L1", "purpose": "ADJUSTMENT", "needed": "ASSEMBLED",
       "box_mm": {"min": ["-35", "-20", "0"], "max": ["-12", "20", "40"]}, "note": "tip/tilt knobs at the back"},
      {"region_id": "H2-screw", "item": "hld-2", "purpose": "TOOL", "needed": "AT_PLACEMENT",
       "box_mm": {"min": [15, -6, 2], "max": [60, 6, 14]}}
    ]

``region_id`` is unique (letters, digits and ``. _ -``). The region belongs to one plan item: ``item`` (a plan item id,
``hld-2``) or ``holding`` (the design instance of an optic: the item that carries it, its mount). ``box_mm`` is a box
in that item's own frame (the frame its mechanical identity and its plan pose use), ``min`` below ``max`` on every
axis. ``purpose`` is ``TOOL`` (a key or a screwdriver at a fastener), ``ADJUSTMENT`` (a hand or a tool at an
adjuster) or ``HAND`` (a hand placing or holding the part). ``needed``: ``AT_PLACEMENT`` (while the item is set, in
the plan's order: the parts set before it count) or ``ASSEMBLED`` (with every part of the plan in place). The region
is free room the user states; nothing about it is inferred.

``parts`` is keyed by exact glass-element IDs (``L1``, ``SN/L4``, ``SN/L4:G1``), checked against the Project by
``check_part_keys``. ``part_id`` (optional) states the part an entry was written for (``cad.part_ids``).
``defaults`` holds the other part fields for every part and ``surfaces: {"*": ...}`` only; a part may use
``"*"`` for both its surfaces, and name a surface by its model ID (``S1``) or its face (``front``, ``back``, as in the lens
spec: ``cad.lens_spec.own_surface_entries``). A surface field is taken from the part's own surface entry, then the part's ``"*"``,
then the defaults' ``"*"``; a part field from the part, then the defaults. ``null`` states "no requirement" and hides
the layers below it. A ``"*"`` radius tolerance is not applied to a surface without a radius (a plane).

Merging with a lens spec (``for_parts``): the spec's numeric tolerances (centre thickness, outline, radius) are used as
they are, and so is its chamfer (without its width tolerance). Its ``3/`` form is an indication; its other ISO 10110
code texts (``4/`` centering, ``5/``, ``6/``, ``0/``-``2/``) and its roughness are declarations: each text with what it
states in fixed units (``Declaration.reading``), of which ``screening`` measures the tilt and the imperfection size. A
field the requirements file states (in any layer, ``null`` included) replaces the spec's value of the same field. Every
value records its source (``requirements:parts.L1.surfaces.S1.form``, ``spec:parts.L1.surfaces.S1.form``).

Refusals (``WorkflowError``): ``REQUIREMENTS_UNREADABLE`` (not a readable UTF-8 JSON file) and ``REQUIREMENTS_INVALID``
with ``problems`` ``[{code, path, message}]`` (every problem found, not only the first).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Collection, Mapping, Sequence

from .. import iso10110, workflow_common as wc
from ..cad import lens_model as lm, part_ids
from .model import FORM_DEFINITIONS, NUMBER_EXPONENT_LIMIT, UNITS, number_text, within_number_limit

SCHEMA = "os-optics-kit.dfx-requirements"
SCHEMA_VERSION = 1
WILDCARD = "*"

PART_FIELDS = (part_ids.FIELD, "centre_thickness_tolerance_mm", "outline_tolerance_mm", "surfaces")
SURFACE_FIELDS = ("form", "slope_error", "radius_tolerance", "chamfer", "polishing_overrun_mm",
                  "mount_opening_diameter_mm")
FORM_FIELDS = ("pv", "rms", "definition", "test_domain", "text", "indication")
SLOPE_ERROR_FIELDS = ("value", "unit", "window_mm", "text")
#: Units a form PV / RMS may be given in, and a slope error.
FORM_UNITS = ("nm", "um", "mm")
SLOPE_UNITS = tuple(UNITS["slope"])
#: ``test_domain`` token for the surface's clear aperture.
CLEAR_APERTURE = "CLEAR_APERTURE"
#: ``FormDomain.kind`` of a stated diameter.
DIAMETER = "DIAMETER"
TEXT_LIMIT = 200
ACCESS_FIELDS = ("region_id", "item", "holding", "purpose", "needed", "box_mm", "note")
#: Declared access purposes (``model.ACCESS_PURPOSES`` without ``NONE``) and when the room is needed.
DECLARED_PURPOSES = ("TOOL", "ADJUSTMENT", "HAND")
NEEDED = ("AT_PLACEMENT", "ASSEMBLED")
REGION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

#: Problem codes of ``validate`` / ``REQUIREMENTS_INVALID``.
SCHEMA_MISMATCH = "SCHEMA_MISMATCH"
UNKNOWN_FIELD = "UNKNOWN_FIELD"
MISSING_FIELD = "MISSING_FIELD"
BAD_TYPE = "BAD_TYPE"
BAD_NUMBER = "BAD_NUMBER"
NOT_POSITIVE = "NOT_POSITIVE"
WRONG_UNIT = "WRONG_UNIT"
BAD_TEST_DOMAIN = "BAD_TEST_DOMAIN"
BAD_DEFINITION = "BAD_DEFINITION"
BAD_INDICATION = "BAD_INDICATION"
BAD_WILDCARD = "BAD_WILDCARD"
UNKNOWN_PART = "UNKNOWN_PART"
PART_IS_GROUP = "PART_IS_GROUP"
UNKNOWN_SURFACE = "UNKNOWN_SURFACE"
NO_RADIUS = "NO_RADIUS"
BAD_REGION = "BAD_REGION"
DUPLICATE_REGION = "DUPLICATE_REGION"


# --------------------------------------------------------------------------------------------- records

@dataclass(frozen=True)
class Quantity:
    """A number with its unit, exactly as stated (``Decimal("100")``, ``"nm"``)."""

    value: Decimal
    unit: str

    def as_dict(self) -> dict[str, Any]:
        return {"value": number_text(self.value), "unit": self.unit}


@dataclass(frozen=True)
class Tolerance:
    """A two-sided tolerance ``+plus / -minus`` (both >= 0, not both 0) in ``unit`` (``mm``; ``%`` for a radius
    tolerance given in percent), and where it was stated."""

    plus: Decimal
    minus: Decimal
    unit: str
    source: str

    @property
    def half_band(self) -> Decimal:
        """Half the tolerance band, ``(plus + minus) / 2``: the ``±`` value of a symmetric tolerance."""

        return (self.plus + self.minus) / 2

    def as_dict(self) -> dict[str, Any]:
        return {"plus": number_text(self.plus), "minus": number_text(self.minus), "unit": self.unit,
                "source": self.source}


@dataclass(frozen=True)
class FormDomain:
    """Where a form requirement applies: ``CLEAR_APERTURE`` (the surface's clear aperture) or ``DIAMETER`` (a centred
    circle of ``diameter_mm``). ``source``: where it was stated, ``"default"`` when the requirement states none."""

    kind: str
    diameter_mm: Decimal | None = None
    source: str = "default"

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "source": self.source}
        if self.diameter_mm is not None:
            out["diameter_mm"] = number_text(self.diameter_mm)
        return out


@dataclass(frozen=True)
class FormReading:
    """What an ISO 10110-5 indication gives the checker: the PV tolerance ``pv`` in nm with its ``definition``, or
    ``None`` and the ``reason`` (``UNINTERPRETED_DECLARATION``: not read; ``NO_PV_TOLERANCE``: read, but it states
    none). ``message`` shows the conversion or says why there is no number. ``indication``: the parsed terms, ``None``
    when the text was not read. The power A and the RMS terms are reported and never turned into a PV."""

    pv: Quantity | None
    definition: str | None
    message: str
    reason: str | None = None
    indication: iso10110.FormIndication | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"pv": None if self.pv is None else self.pv.as_dict(), "definition": self.definition,
                               "reason": self.reason, "message": self.message}
        if self.indication is not None:
            out.update(indication=iso10110.format_form(self.indication),
                       in_nanometres=iso10110.format_form(iso10110.in_nanometres(self.indication)),
                       wavelength_nm=number_text(self.indication.wavelength),
                       wavelength_stated=self.indication.wavelength_stated)
        return out


def read_indication(text: str) -> FormReading:
    """The PV form tolerance an ISO 10110-5 ``3/`` text states: its irregularity B. With A = 0 there is no power beside
    it, so B covers the whole deviation (``TOTAL``)."""

    try:
        form = iso10110.parse_form(text)
    except iso10110.IndicationError as exc:
        return FormReading(None, None, f"{text!r} is not interpreted: {exc}", "UNINTERPRETED_DECLARATION")
    b = form.irregularity
    if b is None:
        return FormReading(None, None, f"{text!r} states no irregularity (B), and neither the power nor an RMS value "
                           "gives a PV", "NO_PV_TOLERANCE", form)
    if form.test_field_mm is not None:
        return FormReading(None, None, f"{text!r} holds for every Ø{number_text(form.test_field_mm)} mm field of the "
                           "surface, which states no PV over the whole test domain", "NO_PV_TOLERANCE", form)
    if b.number == 0:
        return FormReading(None, None, f"{text!r} asks for zero irregularity, which cannot be made or inspected",
                           "NO_PV_TOLERANCE", form)
    height = b.nanometres(form.wavelength)
    message = f"{text!r} states B = {b.text()}"
    if b.unit == iso10110.FRINGE:
        origin = "stated" if form.wavelength_stated else "not stated: the ISO 10110-5 default"
        message += (f" fringe spacing{'' if b.number == 1 else 's'} of {number_text(form.wavelength)} nm / 2 = "
                    f"{number_text(height)} nm PV (wavelength {origin})")
    no_power = form.power is not None and form.power.number == 0
    return FormReading(Quantity(height, "nm"), "TOTAL" if no_power else "IRREGULARITY", message, None, form)


@dataclass(frozen=True)
class FormRequirement:
    """A surface form requirement: the PV and RMS tolerances (``None`` when not stated), what they cover
    (``definition``: ``IRREGULARITY`` or ``TOTAL``, ``None`` when not stated), the test domain, and a text declared
    with it (``text``). ``pv``, ``rms`` and ``definition`` are the stated ones. An ISO 10110-5 indication is a ``text``
    with a ``reading``. ``pv_tolerance`` and ``pv_definition`` are what a metric uses, from either."""

    pv: Quantity | None
    rms: Quantity | None
    domain: FormDomain
    source: str
    text: str | None = None
    definition: str | None = None
    reading: FormReading | None = None

    @property
    def pv_tolerance(self) -> Quantity | None:
        return self.reading.pv if self.reading is not None else self.pv

    @property
    def pv_definition(self) -> str | None:
        return self.reading.definition if self.reading is not None else self.definition

    def no_pv(self) -> tuple[str, str]:
        """Why ``pv_tolerance`` is ``None``: a reason code and a sentence part."""

        if self.reading is not None:
            return self.reading.reason or "", self.reading.message
        if self.text is not None:
            return "UNINTERPRETED_DECLARATION", (
                f"the form requirement is the text {self.text!r}, which the checker does not interpret (state form.pv "
                "with an explicit unit, or an ISO 10110-5 3/A(B/C) text as form.indication)")
        return "NO_PV_TOLERANCE", "the form requirement states no PV tolerance"

    def as_dict(self) -> dict[str, Any]:
        out = {"pv": None if self.pv is None else self.pv.as_dict(),
               "rms": None if self.rms is None else self.rms.as_dict(), "definition": self.definition,
               "test_domain": self.domain.as_dict(), "text": self.text, "source": self.source}
        if self.reading is not None:
            out["reading"] = self.reading.as_dict()
        return out


@dataclass(frozen=True)
class SlopeErrorRequirement:
    """A slope error tolerance (``value`` in a slope unit) over an evaluation window (``window_mm``, ``None`` when not
    stated), or a declaration ``text`` only (``value`` ``None``)."""

    value: Quantity | None
    window_mm: Decimal | None
    source: str
    text: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"value": None if self.value is None else self.value.as_dict(),
                "window_mm": number_text(self.window_mm), "text": self.text, "source": self.source}


@dataclass(frozen=True)
class ChamferRequirement:
    """The protective chamfer stated for a surface's rim (``chamfer.none``: stated to have none) and where."""

    chamfer: lm.Chamfer
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {"width_mm": self.chamfer.width_text, "angle_deg": self.chamfer.angle_deg_text,
                "text": self.chamfer.text(), "source": self.source}


@dataclass(frozen=True)
class OverrunRequirement:
    """How far polishing runs beyond the clear aperture (mm, radially) and where it was stated."""

    width_mm: Decimal
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {"width_mm": number_text(self.width_mm), "source": self.source}


@dataclass(frozen=True)
class MountOpeningRequirement:
    """The free diameter the mount leaves in front of the surface (mm) and where it was stated."""

    diameter_mm: Decimal
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {"diameter_mm": number_text(self.diameter_mm), "source": self.source}


@dataclass(frozen=True)
class Declaration:
    """A text of the lens spec: ``field`` its path in the part (``centering``, ``surfaces.S1.imperfections``),
    ``reading`` what an ISO 10110 code text states in fixed units, or why it is not read (``iso10110.reading``; ``None``
    for the roughness, which has no code)."""

    field: str
    text: str
    source: str
    reading: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"field": self.field, "text": self.text, "source": self.source}
        return out if self.reading is None else {**out, "reading": self.reading}


@dataclass(frozen=True)
class SurfaceRequirements:
    """The requirements of one surface (``None``: not stated) and the other declarations of its spec (``5/``, ``6/``,
    roughness)."""

    surface_id: str
    form: FormRequirement | None = None
    slope_error: SlopeErrorRequirement | None = None
    radius_tolerance: Tolerance | None = None
    declarations: tuple[Declaration, ...] = ()
    chamfer: ChamferRequirement | None = None
    polishing_overrun: OverrunRequirement | None = None
    mount_opening: MountOpeningRequirement | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"form": None if self.form is None else self.form.as_dict(),
                "slope_error": None if self.slope_error is None else self.slope_error.as_dict(),
                "radius_tolerance": None if self.radius_tolerance is None else self.radius_tolerance.as_dict(),
                "chamfer": None if self.chamfer is None else self.chamfer.as_dict(),
                "polishing_overrun": None if self.polishing_overrun is None else self.polishing_overrun.as_dict(),
                "mount_opening": None if self.mount_opening is None else self.mount_opening.as_dict(),
                "declarations": [d.as_dict() for d in self.declarations]}


@dataclass(frozen=True)
class PartRequirements:
    """The requirements of one glass element: centre thickness and outline tolerances, per-surface requirements, and
    the part-level declarations of its spec (``4/`` centering, ``0/``-``2/`` material codes)."""

    element_id: str
    centre_thickness_tolerance: Tolerance | None = None
    outline_tolerance: Tolerance | None = None
    surfaces: dict[str, SurfaceRequirements] = field(default_factory=dict)
    declarations: tuple[Declaration, ...] = ()

    def surface(self, surface_id: str) -> SurfaceRequirements:
        return self.surfaces.get(surface_id) or SurfaceRequirements(surface_id)

    def as_dict(self) -> dict[str, Any]:
        return {"element_id": self.element_id,
                "centre_thickness_tolerance": None if self.centre_thickness_tolerance is None
                else self.centre_thickness_tolerance.as_dict(),
                "outline_tolerance": None if self.outline_tolerance is None else self.outline_tolerance.as_dict(),
                "surfaces": {sid: s.as_dict() for sid, s in sorted(self.surfaces.items())},
                "declarations": [d.as_dict() for d in self.declarations]}


@dataclass(frozen=True)
class AccessRegion:
    """A declared access region (``access_regions``): its id, the plan item it belongs to (``item``) or the optic whose
    carrier it belongs to (``holding``), what it is for, when it is needed, its box in the item's own frame (mm) and
    where it was stated."""

    region_id: str
    item: str | None
    holding: str | None
    purpose: str
    needed: str
    box_min_mm: tuple[Decimal, Decimal, Decimal]
    box_max_mm: tuple[Decimal, Decimal, Decimal]
    source: str
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"region_id": self.region_id, "purpose": self.purpose, "needed": self.needed,
                               "box_mm": {"min": [number_text(v) for v in self.box_min_mm],
                                          "max": [number_text(v) for v in self.box_max_mm]},
                               "source": self.source}
        out.update({"item": self.item} if self.item is not None else {"holding": self.holding})
        return out if self.note is None else {**out, "note": self.note}


@dataclass(frozen=True)
class RequirementsDocument:
    """A validated requirements file: its name, the SHA-256 of its bytes, its ``defaults`` and ``parts`` entries
    (numbers as ``Decimal``) and its declared ``access_regions``."""

    name: str
    sha256: str
    defaults: dict
    parts: dict[str, dict]
    description: str | None = None
    access_regions: tuple[AccessRegion, ...] = ()


# --------------------------------------------------------------------------------------------- validation

class _Problems:
    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []

    def add(self, code: str, path: str, message: str) -> None:
        self.items.append({"code": code, "path": path, "message": f"{path}: {message}" if path else message})


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _keys(entry: Any, path: str, allowed: Sequence[str], problems: _Problems,
          required: Sequence[str] = ()) -> dict | None:
    if not isinstance(entry, dict):
        problems.add(BAD_TYPE, path, "must be an object")
        return None
    for key in entry:
        if key not in allowed:
            problems.add(UNKNOWN_FIELD, _join(path, str(key)), f"is not a field here (allowed: {', '.join(allowed)})")
    for key in required:
        if key not in entry:
            problems.add(MISSING_FIELD, _join(path, key), "is required")
    return entry


def _decimal(value: Any, path: str, problems: _Problems, *, positive: bool = True,
             allow_zero: bool = False) -> Decimal | None:
    """A finite decimal from a JSON number or a decimal text; ``positive``: > 0 (or >= 0 with ``allow_zero``)."""

    if isinstance(value, bool) or not isinstance(value, (int, Decimal, str)):
        problems.add(BAD_TYPE, path, "must be a number or a decimal text")
        return None
    if isinstance(value, str):
        text = value
        try:
            number = Decimal(text)
        except InvalidOperation:
            number = None
        if number is None or text != text.strip() or not text:
            problems.add(BAD_NUMBER, path, f"{value!r} is not a decimal number")
            return None
    else:
        number = Decimal(value)
    if not number.is_finite():
        problems.add(BAD_NUMBER, path, "must be a finite number")
        return None
    if not within_number_limit(number):
        problems.add(BAD_NUMBER, path, f"{value!r} is out of range: a number is 0 or its magnitude is between "
                     f"1e-{NUMBER_EXPONENT_LIMIT} and 1e{NUMBER_EXPONENT_LIMIT}")
        return None
    if positive and (number < 0 or (number == 0 and not allow_zero)):
        problems.add(NOT_POSITIVE, path, "must not be negative" if allow_zero else "must be positive")
        return None
    return number


def _text(value: Any, path: str, problems: _Problems) -> str | None:
    if not isinstance(value, str) or not value.strip():
        problems.add(BAD_TYPE, path, "must be a non-empty text")
        return None
    if len(value) > TEXT_LIMIT or "\n" in value or "\r" in value:
        problems.add(BAD_TYPE, path, f"must be one line of at most {TEXT_LIMIT} characters")
        return None
    return value.strip()


def _tolerance(value: Any, path: str, problems: _Problems) -> dict | None:
    """``x`` (``±x`` mm) or ``{"plus": , "minus": }`` -> ``{"plus": Decimal, "minus": Decimal}``."""

    if isinstance(value, dict):
        entry = _keys(value, path, ("plus", "minus"), problems, ("plus", "minus"))
        if entry is None or "plus" not in entry or "minus" not in entry:
            return None
        plus = _decimal(entry["plus"], f"{path}.plus", problems, allow_zero=True)
        minus = _decimal(entry["minus"], f"{path}.minus", problems, allow_zero=True)
        if plus is None or minus is None:
            return None
        if plus == 0 and minus == 0:
            problems.add(NOT_POSITIVE, path, "a zero tolerance cannot be made or inspected")
            return None
        return {"plus": plus, "minus": minus}
    number = _decimal(value, path, problems)
    return None if number is None else {"plus": number, "minus": number}


def _quantity(value: Any, path: str, units: Sequence[str], problems: _Problems) -> dict | None:
    entry = _keys(value, path, ("value", "unit"), problems, ("value", "unit"))
    if entry is None or "value" not in entry or "unit" not in entry:
        return None
    number = _decimal(entry["value"], f"{path}.value", problems)
    unit = entry["unit"]
    if unit not in units:
        problems.add(WRONG_UNIT, f"{path}.unit", f"{unit!r} is not a unit here (allowed: {', '.join(units)})")
        return None
    return None if number is None else {"value": number, "unit": unit}


def _form(value: Any, path: str, problems: _Problems) -> dict | None:
    entry = _keys(value, path, FORM_FIELDS, problems)
    if entry is None:
        return None
    out: dict[str, Any] = {}
    for key in ("pv", "rms"):
        if entry.get(key) is not None:
            out[key] = _quantity(entry[key], f"{path}.{key}", FORM_UNITS, problems)
    if entry.get("text") is not None:
        out["text"] = _text(entry["text"], f"{path}.text", problems)
    if entry.get("indication") is not None:
        where = f"{path}.indication"
        out["indication"] = _text(entry["indication"], where, problems)
        if out["indication"] is not None and not re.match(r"3\s*/", out["indication"]):
            problems.add(BAD_INDICATION, where, "must be an ISO 10110 indication starting with 3/ (e.g. 3/ 2(0.5))")
        beside = [key for key in ("pv", "rms", "definition", "text") if entry.get(key) is not None]
        if beside:
            problems.add(BAD_INDICATION, where, f"states the form tolerance itself, so it cannot stand beside "
                         f"{', '.join(beside)}")
    definition = entry.get("definition")
    if definition is not None:
        if definition in FORM_DEFINITIONS:
            out["definition"] = definition
        else:
            problems.add(BAD_DEFINITION, f"{path}.definition", f"must be one of {', '.join(FORM_DEFINITIONS)} "
                         "(what the form PV covers: power removed, or the whole deviation)")
    domain = entry.get("test_domain")
    if domain is not None:
        if domain == CLEAR_APERTURE:
            out["test_domain"] = CLEAR_APERTURE
        elif isinstance(domain, dict):
            item = _keys(domain, f"{path}.test_domain", ("diameter_mm",), problems, ("diameter_mm",))
            if item is not None and "diameter_mm" in item:
                diameter = _decimal(item["diameter_mm"], f"{path}.test_domain.diameter_mm", problems)
                if diameter is not None:
                    out["test_domain"] = {"diameter_mm": diameter}
        else:
            problems.add(BAD_TEST_DOMAIN, f"{path}.test_domain",
                         f'must be "{CLEAR_APERTURE}" or {{"diameter_mm": x}}')
    statements = ("pv", "rms", "text", "indication")
    if all(out.get(k) is None for k in statements):
        if not any(entry.get(k) is not None for k in statements):
            problems.add(MISSING_FIELD, path, "states no pv, rms, indication or text (use null to state no form "
                         "requirement)")
        return None
    return out


def _slope_error(value: Any, path: str, problems: _Problems) -> dict | None:
    entry = _keys(value, path, SLOPE_ERROR_FIELDS, problems)
    if entry is None:
        return None
    out: dict[str, Any] = {}
    if entry.get("text") is not None:
        out["text"] = _text(entry["text"], f"{path}.text", problems)
    has_value = entry.get("value") is not None or entry.get("unit") is not None
    if has_value:
        out["value"] = _quantity({k: entry.get(k) for k in ("value", "unit") if entry.get(k) is not None}, path,
                                 SLOPE_UNITS, problems)
    elif out.get("text") is None:
        problems.add(MISSING_FIELD, f"{path}.value", "states no value and unit, nor a text")
        return None
    if entry.get("window_mm") is not None:
        out["window_mm"] = _decimal(entry["window_mm"], f"{path}.window_mm", problems)
    return out


def _radius_tolerance(value: Any, path: str, problems: _Problems) -> dict | None:
    if not isinstance(value, dict) or len(value) != 1 or next(iter(value)) not in ("percent", "mm"):
        problems.add(BAD_TYPE, path, 'must be {"percent": x} or {"mm": x}')
        return None
    key = next(iter(value))
    number = _decimal(value[key], f"{path}.{key}", problems)
    if number is None:
        return None
    if key == "percent" and number >= 100:
        problems.add(NOT_POSITIVE, f"{path}.percent", "must be less than 100 (a radius tolerance in % of the radius)")
        return None
    return {key: number}


def _chamfer(value: Any, path: str, problems: _Problems) -> lm.Chamfer | None:
    if value == "none":
        return lm.Chamfer(none=True)
    entry = _keys(value, path, ("width_mm", "angle_deg"), problems, ("width_mm", "angle_deg"))
    if entry is None or "width_mm" not in entry or "angle_deg" not in entry:
        return None
    width = _decimal(entry["width_mm"], f"{path}.width_mm", problems)
    angle = _decimal(entry["angle_deg"], f"{path}.angle_deg", problems)
    if angle is not None and angle >= 90:
        problems.add(BAD_NUMBER, f"{path}.angle_deg", "must be less than 90 degrees (the angle to the surface)")
        return None
    return None if width is None or angle is None else lm.Chamfer(number_text(width), number_text(angle))


def _surface(entry: Any, path: str, problems: _Problems) -> dict:
    checked = _keys(entry, path, SURFACE_FIELDS, problems)
    if checked is None:
        return {}
    out: dict[str, Any] = {}
    for key, value in checked.items():
        if key not in SURFACE_FIELDS:
            continue
        if value is None:
            out[key] = None
        elif key == "form":
            out[key] = _form(value, f"{path}.form", problems)
        elif key == "slope_error":
            out[key] = _slope_error(value, f"{path}.slope_error", problems)
        elif key == "chamfer":
            out[key] = _chamfer(value, f"{path}.chamfer", problems)
        elif key in ("polishing_overrun_mm", "mount_opening_diameter_mm"):
            out[key] = _decimal(value, f"{path}.{key}", problems)
        else:
            out[key] = _radius_tolerance(value, f"{path}.radius_tolerance", problems)
    return out


def _entry(entry: Any, path: str, problems: _Problems, *, defaults: bool) -> dict:
    checked = _keys(entry, path, PART_FIELDS, problems)
    if checked is None:
        return {}
    out: dict[str, Any] = {}
    for key, value in checked.items():
        where = f"{path}.{key}"
        if key not in PART_FIELDS:
            continue
        if key == part_ids.FIELD:
            if defaults:
                problems.add(UNKNOWN_FIELD, where, "names one part: state it under parts")
            elif value is not None and not part_ids.valid(value):
                problems.add(BAD_TYPE, where, part_ids.RULE)
            else:
                out[key] = value
            continue
        if key == "surfaces":
            if not isinstance(value, dict):
                problems.add(BAD_TYPE, where, "must be an object keyed by surface ID (S1, S2, ...), front, back or \"*\"")
                continue
            surfaces = {}
            for surface_id, surface in value.items():
                if defaults and surface_id != WILDCARD:
                    problems.add(BAD_WILDCARD, f"{where}.{surface_id}", 'defaults state surfaces under "*" only')
                    continue
                if not surface_id.strip():
                    problems.add(BAD_TYPE, where, "surface IDs must not be empty")
                    continue
                surfaces[surface_id] = _surface(surface, f"{where}.{surface_id}", problems)
            out[key] = surfaces
        elif value is None:
            out[key] = None
        else:
            out[key] = _tolerance(value, where, problems)
    return out


def _vector(value: Any, path: str, problems: _Problems) -> tuple[Decimal, Decimal, Decimal] | None:
    if not isinstance(value, list) or len(value) != 3:
        problems.add(BAD_TYPE, path, "must be a list of three numbers (x, y, z in mm)")
        return None
    numbers = [_decimal(v, f"{path}[{k}]", problems, positive=False) for k, v in enumerate(value)]
    return None if any(n is None for n in numbers) else (numbers[0], numbers[1], numbers[2])  # type: ignore[return-value]


def _access_regions(value: Any, problems: _Problems) -> list[AccessRegion]:
    """The ``access_regions`` list, validated."""

    if not isinstance(value, list):
        problems.add(BAD_TYPE, "access_regions", "must be a list of regions")
        return []
    out: list[AccessRegion] = []
    seen: set[str] = set()
    for index, entry in enumerate(value):
        path = f"access_regions[{index}]"
        checked = _keys(entry, path, ACCESS_FIELDS, problems, ("region_id", "purpose", "needed", "box_mm"))
        if checked is None:
            continue
        region_id = checked.get("region_id")
        if not isinstance(region_id, str) or not REGION_ID.fullmatch(region_id):
            problems.add(BAD_REGION, f"{path}.region_id", "is a letter or digit, then letters, digits and . _ - (at "
                         "most 64 characters)")
            region_id = None
        elif region_id in seen:
            problems.add(DUPLICATE_REGION, f"{path}.region_id", f"{region_id!r} is declared twice")
        if region_id is not None:
            seen.add(region_id)
        anchors = [key for key in ("item", "holding") if checked.get(key) is not None]
        if len(anchors) != 1:
            problems.add(BAD_REGION, path, "names its part by exactly one of item (a plan item id) or holding (the "
                         "design instance of the optic its carrier holds)")
        else:
            _text(checked[anchors[0]], f"{path}.{anchors[0]}", problems)
        purpose, needed = checked.get("purpose"), checked.get("needed")
        if "purpose" in checked and purpose not in DECLARED_PURPOSES:
            problems.add(BAD_REGION, f"{path}.purpose", f"must be one of {', '.join(DECLARED_PURPOSES)}")
        if "needed" in checked and needed not in NEEDED:
            problems.add(BAD_REGION, f"{path}.needed", f"must be one of {', '.join(NEEDED)}")
        note = None if checked.get("note") is None else _text(checked["note"], f"{path}.note", problems)
        box = _keys(checked.get("box_mm", {}), f"{path}.box_mm", ("min", "max"), problems, ("min", "max")) \
            if "box_mm" in checked else None
        low = high = None
        if box is not None and "min" in box and "max" in box:
            low, high = _vector(box["min"], f"{path}.box_mm.min", problems), _vector(box["max"], f"{path}.box_mm.max",
                                                                                      problems)
            if low is not None and high is not None and any(a >= b for a, b in zip(low, high)):
                problems.add(BAD_REGION, f"{path}.box_mm", "needs min below max on every axis")
                low = None
        if region_id is None or len(anchors) != 1 or purpose not in DECLARED_PURPOSES or needed not in NEEDED \
                or low is None or high is None:
            continue
        out.append(AccessRegion(region_id, checked.get("item"), checked.get("holding"), str(purpose), str(needed),
                                low, high, f"requirements:{path}", note))
    return out


def validate(document: Any) -> tuple[dict, dict[str, dict], list[dict[str, str]]]:
    """Validate a parsed requirements document: ``(defaults, parts, problems)`` with numbers as ``Decimal``; the
    entries are usable only when ``problems`` is empty (``access_regions``: ``validate_access_regions``)."""

    problems = _Problems()
    top = _keys(document, "", ("schema", "schema_version", "description", "defaults", "parts", "access_regions"),
                problems, ("schema", "schema_version"))
    if top is None:
        return {}, {}, problems.items
    if "schema" in top and top["schema"] != SCHEMA:
        problems.add(SCHEMA_MISMATCH, "schema", f"must be {SCHEMA!r}")
    version = top.get("schema_version")
    if "schema_version" in top and (isinstance(version, bool) or version != SCHEMA_VERSION):
        problems.add(SCHEMA_MISMATCH, "schema_version", f"must be {SCHEMA_VERSION}")
    if top.get("description") is not None:
        _text(top["description"], "description", problems)
    defaults = _entry(top.get("defaults", {}), "defaults", problems, defaults=True)
    parts: dict[str, dict] = {}
    entries = top.get("parts", {})
    if not isinstance(entries, dict):
        problems.add(BAD_TYPE, "parts", "must be an object keyed by element ID")
    else:
        for element_id, entry in entries.items():
            if not element_id.strip() or element_id == WILDCARD:
                problems.add(UNKNOWN_PART, "parts", "element IDs must be exact glass-element IDs (no empty or \"*\")")
                continue
            parts[element_id] = _entry(entry, f"parts.{element_id}", problems, defaults=False)
    if "access_regions" in top:
        _access_regions(top["access_regions"], problems)
    return defaults, parts, problems.items


def validate_access_regions(document: Any) -> tuple[list[AccessRegion], list[dict[str, str]]]:
    """The declared access regions of a parsed requirements document and the problems found in them."""

    problems = _Problems()
    value = document.get("access_regions", []) if isinstance(document, dict) else []
    return _access_regions(value, problems), problems.items


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON number")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    entry: dict[str, Any] = {}
    for key, value in pairs:
        if key in entry:
            raise ValueError(f"duplicate key {key!r}")
        entry[key] = value
    return entry


def parse(data: bytes, name: str) -> RequirementsDocument:
    """A requirements document from the file's bytes (``REQUIREMENTS_UNREADABLE``, ``REQUIREMENTS_INVALID``)."""

    try:
        document = json.loads(data.decode("utf-8-sig"), parse_float=Decimal, parse_constant=_reject_constant,
                              object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, ValueError) as exc:
        raise wc.WorkflowError("REQUIREMENTS_UNREADABLE", f"the requirements file {name} is not UTF-8 JSON: {exc}",
                               requirements=name) from None
    defaults, parts, problems = validate(document)
    if problems:
        raise wc.WorkflowError("REQUIREMENTS_INVALID", f"the requirements file {name} is not valid: "
                               f"{problems[0]['message']}" + (f" (and {len(problems) - 1} more)"
                                                              if len(problems) > 1 else ""),
                               requirements=name, problems=problems)
    description = document.get("description")
    regions, _problems = validate_access_regions(document)
    return RequirementsDocument(name=name, sha256=hashlib.sha256(data).hexdigest(), defaults=defaults, parts=parts,
                                description=None if description is None else str(description).strip(),
                                access_regions=tuple(regions))


def load_requirements(path: Path) -> RequirementsDocument:
    """Read and validate a requirements file (``REQUIREMENTS_UNREADABLE``, ``REQUIREMENTS_INVALID``). Part IDs are
    checked against the Project by ``check_part_keys``, surface IDs against each part by ``for_parts``."""

    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise wc.WorkflowError("REQUIREMENTS_UNREADABLE", f"cannot read the requirements file {path.name}: "
                               f"{exc.strerror or exc}", requirements=path.name) from None
    return parse(data, path.name)


def check_part_keys(doc: RequirementsDocument, lens_ids: Collection[str]) -> None:
    """Refuse (``REQUIREMENTS_INVALID``) a ``parts`` key that names no lens element of the Project (``UNKNOWN_PART``)
    or one that names a unit or a lens of several glass elements (``PART_IS_GROUP``): a requirement states one glass
    part."""

    ids = set(lens_ids)
    groups = {i for i in ids if any(o.startswith(i + ":") or o.startswith(i + "/") for o in ids)}
    parts = sorted(ids - groups)
    problems = _Problems()
    for key in doc.parts:
        if key not in ids:
            problems.add(UNKNOWN_PART, f"parts.{key}", "names no lens element of the Project (its glass elements: "
                         f"{', '.join(parts[:20]) or 'none'})")
        elif key in groups:
            inside = sorted(o for o in parts if o.startswith(key + ":") or o.startswith(key + "/"))
            problems.add(PART_IS_GROUP, f"parts.{key}", f"names several glass elements; give each its own entry: "
                         f"{', '.join(inside[:20])}")
    if problems.items:
        raise wc.WorkflowError("REQUIREMENTS_INVALID", f"the requirements file {doc.name}: "
                               f"{problems.items[0]['message']}", requirements=doc.name, problems=problems.items,
                               parts=parts[:50])


# --------------------------------------------------------------------------------------------- resolution

def _tol(value: dict, unit: str, source: str) -> Tolerance:
    return Tolerance(plus=value["plus"], minus=value["minus"], unit=unit, source=source)


def _from_spec_tolerance(tolerance: lm.Tolerance, source: str) -> Tolerance:
    return Tolerance(plus=Decimal(tolerance.plus_text), minus=Decimal(tolerance.minus_text), unit=tolerance.unit,
                     source=source)


def _spec_source(spec: lm.PartSpec, path: str) -> str:
    """``spec:parts.L1.surfaces.S1.form`` for a spec field path (``PartSpec.sources`` names the entry)."""

    label = spec.sources.get(path, "spec")
    leaf = path.rsplit(".", 1)[-1]
    if path.startswith("surfaces."):
        return f"{label}.{leaf}"
    return f"{label}.{path}"


def _declaration(spec: lm.PartSpec, path: str, text: str) -> Declaration:
    from ..cad import lens_spec

    coded = path.rsplit(".", 1)[-1] in lens_spec.ISO_CODES
    return Declaration(path, text, _spec_source(spec, path), lens_spec.read_indication(text) if coded else None)


def _form_requirement(value: dict, source: str) -> FormRequirement:
    domain_value = value.get("test_domain")
    if isinstance(domain_value, dict):
        domain = FormDomain(DIAMETER, domain_value["diameter_mm"], f"{source}.test_domain")
    elif domain_value == CLEAR_APERTURE:
        domain = FormDomain(CLEAR_APERTURE, None, f"{source}.test_domain")
    else:
        domain = FormDomain(CLEAR_APERTURE, None, "default")
    pv, rms, indication = value.get("pv"), value.get("rms"), value.get("indication")
    if indication is not None:
        return FormRequirement(None, None, domain, source, text=indication, reading=read_indication(indication))
    return FormRequirement(pv=None if pv is None else Quantity(pv["value"], pv["unit"]),
                           rms=None if rms is None else Quantity(rms["value"], rms["unit"]),
                           domain=domain, source=source, text=value.get("text"), definition=value.get("definition"))


def _slope_requirement(value: dict, source: str) -> SlopeErrorRequirement:
    quantity = value.get("value")
    return SlopeErrorRequirement(value=None if quantity is None else Quantity(quantity["value"], quantity["unit"]),
                                 window_mm=value.get("window_mm"), source=source, text=value.get("text"))


def _invalid(doc_name: str, code: str, path: str, message: str) -> wc.WorkflowError:
    problem = {"code": code, "path": path, "message": f"{path}: {message}"}
    return wc.WorkflowError("REQUIREMENTS_INVALID", f"the requirements file {doc_name}: {problem['message']}",
                            requirements=doc_name, problems=[problem])


def _requirements_layers(doc: RequirementsDocument | None, part: lm.LensPart):
    """The defaults, the part's entry, its ``"*"`` surface entry and its own surface entries by model surface ID (each
    with the key it is stated under: the ID or the face, ``cad.lens_spec.own_surface_entries``)."""

    if doc is None:
        return {}, {}, {}, {}
    from ..cad import lens_spec

    entry = doc.parts.get(part.element_id, {})
    surfaces = entry.get("surfaces", {})
    own = lens_spec.own_surface_entries(part, surfaces, f"parts.{part.element_id}.surfaces",
                                        lambda path, message, ids: _invalid(doc.name, UNKNOWN_SURFACE, path, message))
    return doc.defaults, entry, surfaces.get(WILDCARD, {}), own


def part_requirements(part: lm.LensPart, requirements_doc: RequirementsDocument | None,
                      spec_doc: Any = None) -> PartRequirements:
    """The ``PartRequirements`` of ``part``: the requirements file's values over the lens spec's (``spec_doc``: a
    ``cad.lens_spec.SpecDocument`` or ``None``). ``REQUIREMENTS_INVALID`` for a surface ID the part does not have or
    a radius tolerance stated on a surface without a radius; the spec's own refusals (``SPEC_INVALID``) pass
    through."""

    spec: lm.PartSpec | None = None
    if spec_doc is not None:
        from ..cad import lens_spec

        spec = lens_spec.resolve(part, spec_doc)
    defaults, entry, own_wildcard, own_surfaces = _requirements_layers(requirements_doc, part)
    element_id = part.element_id
    own_label, default_label = f"requirements:parts.{element_id}", "requirements:defaults"

    def part_field(key: str) -> tuple[bool, Any, str]:
        for layer, label in ((entry, own_label), (defaults, default_label)):
            if key in layer:
                return True, layer[key], f"{label}.{key}"
        return False, None, ""

    tolerances: dict[str, Tolerance | None] = {}
    for key, spec_key in (("centre_thickness_tolerance_mm", "centre_thickness_tolerance"),
                          ("outline_tolerance_mm", "outline_tolerance")):
        given, value, source = part_field(key)
        if given:
            tolerances[spec_key] = None if value is None else _tol(value, "mm", source)
        elif spec is not None and getattr(spec, spec_key) is not None:
            tolerances[spec_key] = _from_spec_tolerance(getattr(spec, spec_key), _spec_source(spec, spec_key))
        else:
            tolerances[spec_key] = None

    declarations: list[Declaration] = []
    if spec is not None:
        for name in ("centering", "stress_birefringence", "bubbles", "inhomogeneity"):
            text = getattr(spec, name)
            if text is not None:
                path = name if name == "centering" else f"material.{name}"
                declarations.append(_declaration(spec, path, text))

    surfaces: dict[str, SurfaceRequirements] = {}
    for surface in part.surfaces:
        sid = surface.surface_id
        own, named = own_surfaces.get(sid, ({}, sid))
        layers = [(own, f"{own_label}.surfaces.{named}", False),
                  (own_wildcard, f"{own_label}.surfaces.*", True),
                  (defaults.get("surfaces", {}).get(WILDCARD, {}), f"{default_label}.surfaces.*", True)]
        stated: dict[str, tuple[Any, str]] = {}
        for key in SURFACE_FIELDS:
            for layer, label, wildcard in layers:
                if key not in layer:
                    continue
                if key == "radius_tolerance" and surface.radius_text is None:
                    if wildcard:
                        continue
                    if layer[key] is not None:
                        raise _invalid(requirements_doc.name if requirements_doc else "", NO_RADIUS,
                                       f"parts.{element_id}.surfaces.{named}.radius_tolerance",
                                       f"{sid} has no radius (a plane or an axicon)")
                stated[key] = (layer[key], f"{label}.{key}")
                break
        surface_spec = None if spec is None else spec.surface(sid)

        form: FormRequirement | None = None
        if "form" in stated:
            value, source = stated["form"]
            form = None if value is None else _form_requirement(value, source)
        elif surface_spec is not None and surface_spec.form is not None:
            source = _spec_source(spec, f"surfaces.{sid}.form") if spec is not None else "spec"
            form = FormRequirement(pv=None, rms=None, domain=FormDomain(CLEAR_APERTURE, None, "default"),
                                   source=source, text=surface_spec.form, reading=read_indication(surface_spec.form))

        slope: SlopeErrorRequirement | None = None
        if "slope_error" in stated:
            value, source = stated["slope_error"]
            slope = None if value is None else _slope_requirement(value, source)

        radius: Tolerance | None = None
        if "radius_tolerance" in stated:
            value, source = stated["radius_tolerance"]
            if value is not None:
                key = next(iter(value))
                radius = Tolerance(value[key], value[key], "%" if key == "percent" else "mm", source)
        elif surface_spec is not None and surface_spec.radius_tolerance is not None and spec is not None:
            radius = _from_spec_tolerance(surface_spec.radius_tolerance,
                                          _spec_source(spec, f"surfaces.{sid}.radius_tolerance"))

        chamfer: ChamferRequirement | None = None
        if "chamfer" in stated:
            value, source = stated["chamfer"]
            chamfer = None if value is None else ChamferRequirement(value, source)
        elif surface_spec is not None and surface_spec.chamfer is not None and spec is not None:
            chamfer = ChamferRequirement(surface_spec.chamfer, _spec_source(spec, f"surfaces.{sid}.chamfer"))
        overrun, overrun_source = stated.get("polishing_overrun_mm", (None, ""))
        opening, opening_source = stated.get("mount_opening_diameter_mm", (None, ""))

        surface_declarations: list[Declaration] = []
        if surface_spec is not None and spec is not None:
            for name in ("imperfections", "laser_damage", "roughness"):
                text = getattr(surface_spec, name)
                if text is not None:
                    path = f"surfaces.{sid}.{name}"
                    surface_declarations.append(_declaration(spec, path, text))
        surfaces[sid] = SurfaceRequirements(
            sid, form=form, slope_error=slope, radius_tolerance=radius, declarations=tuple(surface_declarations),
            chamfer=chamfer,
            polishing_overrun=None if overrun is None else OverrunRequirement(overrun, overrun_source),
            mount_opening=None if opening is None else MountOpeningRequirement(opening, opening_source))

    return PartRequirements(element_id=element_id,
                            centre_thickness_tolerance=tolerances["centre_thickness_tolerance"],
                            outline_tolerance=tolerances["outline_tolerance"], surfaces=surfaces,
                            declarations=tuple(declarations))


def for_parts(parts: Sequence[lm.LensPart], requirements_doc: RequirementsDocument | None,
              spec_doc: Any = None) -> dict[str, PartRequirements]:
    """``element_id`` -> ``PartRequirements`` of every part (an empty record when neither input states anything)."""

    return {part.element_id: part_requirements(part, requirements_doc, spec_doc) for part in parts}


def lookup(part_requirements_map: Mapping[str, PartRequirements] | None, element_id: str) -> PartRequirements:
    """The requirements of ``element_id`` in a ``for_parts`` result, an empty record when it has none."""

    found = None if part_requirements_map is None else part_requirements_map.get(element_id)
    return found if found is not None else PartRequirements(element_id)
