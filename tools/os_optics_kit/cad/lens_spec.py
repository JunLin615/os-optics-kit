"""The manufacturing specification of exported lens parts (``os-optics-kit cad export --spec SPEC.json``).

The Engine's model states the nominal geometry only. Tolerances, ISO 10110 codes, coatings, chamfers and part numbers
come from a spec file the user writes; nothing here invents one. A part whose spec lacks a required value is drawn as a
quotation draft that lists what is missing (``PartSpec.missing``, the rule is ``required_fields``).

The spec file (JSON, UTF-8)::

    {
      "schema": "os-optics-kit.lens-spec",
      "schema_version": 1,
      "defaults": {
        "revision": "A",
        "centre_thickness_tolerance": 0.1,
        "outline_tolerance": {"plus": 0, "minus": 0.05},
        "centering": "4/ 3'",
        "material": {"stress_birefringence": "0/ 20", "bubbles": "1/ 3×0.16", "inhomogeneity": "2/ 1;1"},
        "surfaces": {"*": {"form": "3/ 3(1)", "imperfections": "5/ 3×0.16",
                           "chamfer": {"width_mm": 0.3, "angle_deg": 45, "width_tolerance_mm": 0.1}}},
        "notes": ["Edges fine ground."]
      },
      "parts": {
        "L1": {"part_id": "P-1A2B3C4D5E", "part_number": "OSK-1001", "title": "Biconvex lens f 100", "material": {"designation": "N-BK7 (SCHOTT)"},
               "surfaces": {"S1": {"radius_tolerance": {"percent": 0.2}, "coating": "AR 400-700 nm, Ravg < 0.5%"},
                            "S2": {"radius_tolerance": {"mm": 0.05}, "coating": "AR 400-700 nm, Ravg < 0.5%"}}},
        "D1:G1": {"part_number": "OSK-1002", "centering": "4/ 1'"}
      }
    }

``parts`` is keyed by exact element IDs (``L1``, ``SN/L4``, ``SN/L4:G1``: one glass element each, never a unit or a
cemented lens as a whole). ``defaults`` holds values for every part (all part fields except ``part_id`` and ``part_number``) and may
carry ``surfaces: {"*": {...}}``; a part may also use ``"*"`` for both its surfaces. A value is taken from, in order:
the part's own surface entry, the part's ``"*"``, the defaults' ``"*"`` (surface fields); the part, the defaults (part
fields; ``material`` field by field). ``null`` states "not specified" and hides a default. ``notes``: the defaults'
notes, then the part's. A ``"*"`` coating is not applied to a cemented surface, a ``"*"`` radius tolerance not to a
surface without a radius (a plane, an axicon); stating either on that surface itself is allowed (a plane's radius
tolerance is refused: give its power deviation in ``3/``).

``part_id`` (optional) states the part an entry was written for, as ``os-optics-kit cad spec`` writes it. An export refuses a
spec whose entry is then found at another part (``part_ids``); an entry without one is taken by its element ID alone.

Part fields: ``part_number`` (default: the element ID with ``/`` and ``:`` as ``-``), ``revision``, ``title``,
``material`` (a designation text, or ``{"designation", "stress_birefringence" (0/), "bubbles" (1/), "inhomogeneity"
(2/)}``), ``centre_thickness_tolerance`` and ``outline_tolerance`` (the diameter, or both widths of a rectangle; a
number is ``±`` mm, or ``{"plus": , "minus": }`` mm), ``centering`` (ISO 10110-6 ``4/σ``, applied to each surface
relative to the outline's axis), ``surfaces`` keyed by the model's surface IDs (``S1``, ``S2``, ... as in the part) or by
face (``front``: the surface light meets first, ``back``: the other; one surface under one key only), ``notes`` (texts).
A face key stays with its face when a layer added to or removed from a cemented lens numbers the model's surfaces
otherwise; ``cad spec`` writes them. Surface fields: ``radius_tolerance`` (a number or ``{"mm": }`` for ``±`` mm, ``{"plus": , "minus":
}`` mm, ``{"percent": }`` ``±`` % of the radius), ``form`` (ISO 10110-5 ``3/A(B/C)``), ``imperfections`` (ISO 10110-7
``5/N×A``), ``laser_damage`` (``6/``), ``coating`` (a text, e.g. an ISO 10110-9 indication), ``chamfer``
(``{"width_mm": , "angle_deg": , "width_tolerance_mm"?: }`` or ``"none"``), ``roughness`` (ISO 10110-8 text),
``diffractive_tolerance`` (a text: the tolerances of the surface's diffractive structure, e.g. ``depth ±5 %, zone radii
±2 µm``; a ``"*"`` one is not applied to a surface without such a structure).

The ISO code texts are read by ``iso10110`` (``indications``): the export states what each means in fixed units, or why it
is not read. A text that is not read is still drawn as given. ``0/``, ``1/`` and ``2/`` may name the raw material instead
(``00/``, ``01/``, ``02/``).

Texts are single lines of characters the drawings can print: Windows-1252 plus the Greek letters and signs of the PDF's
Symbol font (so ``Ø ± ° × µ σ λ ≤ ≥ ≈`` are fine; ``drawing_pdf.can_print``). ISO code texts are kept as given and must start with their code (``"3/ 2(0.5)"``).
Numbers are JSON numbers; their decimal text is kept as written (``0.050`` prints ``0.050``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Collection

from .. import iso10110, workflow_common as wc
from . import lens_model as lm, part_ids

SCHEMA = "os-optics-kit.lens-spec"
SCHEMA_VERSION = 1

#: Printed for a value the spec does not state (optional) and for a required one it lacks.
NOT_SPECIFIED = "-"
MISSING = "missing"

#: Longest texts (characters): short texts are table cells and title block fields, notes wrap on the drawing.
TEXT_LIMIT = 80
PART_NUMBER_LIMIT = 40
NOTE_LIMIT = 240
NOTES_LIMIT = 12
NUMBER_DIGITS_LIMIT = 16

ISO_CODES = {"form": "3/", "imperfections": "5/", "laser_damage": "6/", "centering": "4/",
             "stress_birefringence": "0/", "bubbles": "1/", "inhomogeneity": "2/"}
#: The codes that may name the raw material with a zero before them (``01/3 × 0,5``).
RAW_MATERIAL_CODES = ("0/", "1/", "2/")
PART_FIELDS = (part_ids.FIELD, "part_number", "revision", "title", "material", "centre_thickness_tolerance", "outline_tolerance",
               "centering", "surfaces", "notes")
MATERIAL_FIELDS = ("designation", "stress_birefringence", "bubbles", "inhomogeneity")
SURFACE_FIELDS = ("radius_tolerance", "form", "imperfections", "laser_damage", "coating", "chamfer", "roughness",
                  "diffractive_tolerance")
#: The path of a relief the Project does not state (never a spec field).
RELIEF = "diffractive_relief"
WILDCARD = "*"
#: Surface keys that name a face of the part, not a model surface: they stay with the face when the model's surfaces are
#: numbered otherwise (a layer added to or removed from a cemented lens).
FRONT, BACK = "front", "back"
FACES = (FRONT, BACK)

_GAP = re.compile(r"^(?P<base>.+):G(?P<index>\d+)$")
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


@dataclass(frozen=True)
class SpecDocument:
    """A validated spec file: its file name and SHA-256, and its ``defaults`` and ``parts`` entries (numbers as
    ``decimal.Decimal``, exactly as written)."""

    name: str
    sha256: str
    defaults: dict
    parts: dict[str, dict]


def _invalid(field: str, message: str, **details: Any) -> wc.WorkflowError:
    return wc.WorkflowError("SPEC_INVALID", f"{field}: {message}" if field else message, field=field, **details)


# --------------------------------------------------------------------------------------------- texts

def printable_char(ch: str) -> bool:
    """Whether the drawings (PDF WinAnsi + Symbol fonts, DXF) print ``ch``: exactly the characters the PDF writer
    prints (``drawing_pdf.can_print``: Windows-1252, the Greek letters and signs of the Symbol font), no control
    character."""

    from .drawing_pdf import can_print

    code = ord(ch)
    if code < 0x20 or code == 0x7F:
        return False
    return can_print(ch)


def printable(text: str, replacement: str = "?") -> str:
    """``text`` with every character the drawings cannot print replaced (for texts the Project states: ids, material
    and coating names)."""

    return "".join(ch if printable_char(ch) else replacement for ch in text)


def _text(value: Any, field: str, limit: int = TEXT_LIMIT, code: str | None = None) -> str:
    if not isinstance(value, str):
        raise _invalid(field, "must be a text")
    text = value.strip()
    if not text:
        raise _invalid(field, "must not be empty")
    bad = sorted({ch for ch in text if not printable_char(ch)})
    if bad:
        raise _invalid(field, "has characters the drawing cannot print (only Windows-1252, Greek letters and the Symbol font's signs, one line): "
                       + ", ".join(f"U+{ord(ch):04X}" for ch in bad), characters=[f"U+{ord(ch):04X}" for ch in bad])
    if len(text) > limit:
        raise _invalid(field, f"is longer than {limit} characters", length=len(text), limit=limit)
    codes = () if code is None else (code, f"0{code}") if code in RAW_MATERIAL_CODES else (code,)
    if code is not None and not any(text.startswith(c) and text[len(c):].strip() for c in codes):
        raise _invalid(field, f"must be an ISO 10110 indication starting with {code} (e.g. {_EXAMPLES[code]})")
    return text


_EXAMPLES = {"3/": "3/ 2(0.5)", "4/": "4/ 2'", "5/": "5/ 3×0.16", "6/": "6/ 10 J/cm²; 1064 nm; 10 ns",
             "0/": "0/ 20", "1/": "1/ 3×0.16", "2/": "2/ 1;1"}


# --------------------------------------------------------------------------------------------- numbers

def _number(value: Any, field: str, *, positive: bool = False) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise _invalid(field, "must be a number")
    number = Decimal(value)
    if not number.is_finite():
        raise _invalid(field, "must be a finite number")
    if number < 0 or (positive and number == 0):
        raise _invalid(field, "must be positive" if positive else "must not be negative")
    if len(_number_text(number)) > NUMBER_DIGITS_LIMIT:
        raise _invalid(field, f"has more than {NUMBER_DIGITS_LIMIT} characters as a decimal")
    return number


def _number_text(number: Decimal) -> str:
    """The decimal text as written, without exponent (``0.050`` stays ``0.050``, ``5E-2`` is ``0.05``)."""

    return format(abs(number) if number == 0 else number, "f")


def _check_keys(entry: Any, field: str, allowed: Collection[str], required: Collection[str] = ()) -> dict:
    if not isinstance(entry, dict):
        raise _invalid(field, "must be an object")
    unknown = sorted(key for key in entry if key not in allowed)
    if unknown:
        where = f"{field}.{unknown[0]}" if field else unknown[0]
        raise _invalid(where, f"is not a field here (allowed: {', '.join(allowed)})", allowed=list(allowed))
    absent = [key for key in required if key not in entry]
    if absent:
        raise _invalid(f"{field}.{absent[0]}" if field else absent[0], "is required")
    return entry


def _tolerance(value: Any, field: str) -> lm.Tolerance:
    """A length tolerance: a number (``±`` mm) or ``{"plus": , "minus": }`` (mm)."""

    if isinstance(value, dict):
        _check_keys(value, field, ("plus", "minus"), ("plus", "minus"))
        plus = _number(value["plus"], f"{field}.plus")
        minus = _number(value["minus"], f"{field}.minus")
    else:
        plus = minus = _number(value, field)
    if plus == 0 and minus == 0:
        raise _invalid(field, "a zero tolerance cannot be made or inspected")
    return lm.Tolerance(_number_text(plus), _number_text(minus), "mm")


def _radius_tolerance(value: Any, field: str) -> lm.Tolerance:
    if isinstance(value, dict) and len(value) == 1 and "mm" in value:
        return _tolerance(value["mm"], f"{field}.mm")
    if isinstance(value, dict) and len(value) == 1 and "percent" in value:
        percent = _number(value["percent"], f"{field}.percent", positive=True)
        if percent >= 100:
            raise _invalid(f"{field}.percent", "must be less than 100")
        text = _number_text(percent)
        return lm.Tolerance(text, text, "%")
    if isinstance(value, dict) and set(value) - {"plus", "minus"}:
        raise _invalid(field, 'must be a number, {"mm": }, {"plus": , "minus": } or {"percent": }')
    return _tolerance(value, field)


def _chamfer(value: Any, field: str) -> lm.Chamfer:
    if value == "none":
        return lm.Chamfer(none=True)
    if not isinstance(value, dict):
        raise _invalid(field, 'must be {"width_mm": , "angle_deg": , "width_tolerance_mm"?: } or "none"')
    _check_keys(value, field, ("width_mm", "angle_deg", "width_tolerance_mm"), ("width_mm", "angle_deg"))
    width = _number(value["width_mm"], f"{field}.width_mm", positive=True)
    angle = _number(value["angle_deg"], f"{field}.angle_deg", positive=True)
    if angle >= 90:
        raise _invalid(f"{field}.angle_deg", "must be less than 90 degrees")
    tolerance = None
    if value.get("width_tolerance_mm") is not None:
        tolerance = _tolerance(value["width_tolerance_mm"], f"{field}.width_tolerance_mm")
    return lm.Chamfer(width_text=_number_text(width), angle_deg_text=_number_text(angle), width_tolerance=tolerance)


# --------------------------------------------------------------------------------------------- validation

def _validate_surface(entry: Any, field: str) -> dict:
    _check_keys(entry, field, SURFACE_FIELDS)
    out: dict[str, Any] = {}
    for key, value in entry.items():
        where = f"{field}.{key}"
        if value is None:
            out[key] = None
        elif key == "radius_tolerance":
            _radius_tolerance(value, where)
            out[key] = value
        elif key == "chamfer":
            _chamfer(value, where)
            out[key] = value
        else:
            out[key] = _text(value, where, code=ISO_CODES.get(key))
    return out


def _validate_material(value: Any, field: str) -> dict:
    if isinstance(value, str):
        return {"designation": _text(value, field)}
    _check_keys(value, field, MATERIAL_FIELDS)
    return {key: None if item is None else _text(item, f"{field}.{key}", code=ISO_CODES.get(key))
            for key, item in value.items()}


def _validate_entry(entry: Any, field: str, *, defaults: bool) -> dict:
    allowed = tuple(f for f in PART_FIELDS if not (defaults and f in (part_ids.FIELD, "part_number")))
    _check_keys(entry, field, allowed)
    out: dict[str, Any] = {}
    for key, value in entry.items():
        where = f"{field}.{key}"
        if value is None:
            if key in ("surfaces", "material", "notes"):
                raise _invalid(where, "must not be null (leave it out)")
            out[key] = None
        elif key in ("centre_thickness_tolerance", "outline_tolerance"):
            _tolerance(value, where)
            out[key] = value
        elif key == "material":
            out[key] = _validate_material(value, where)
        elif key == "surfaces":
            if not isinstance(value, dict):
                raise _invalid(where, "must be an object keyed by surface ID (S1, S2, ...), front or back")
            surfaces = {}
            for surface_id, surface in value.items():
                if defaults and surface_id != WILDCARD:
                    raise _invalid(f"{where}.{surface_id}", 'defaults state surfaces under "*" only (every surface)')
                if not isinstance(surface_id, str) or not surface_id:
                    raise _invalid(where, "surface IDs must be texts")
                surfaces[surface_id] = _validate_surface(surface, f"{where}.{surface_id}")
            out[key] = surfaces
        elif key == "notes":
            if not isinstance(value, list):
                raise _invalid(where, "must be a list of texts")
            if len(value) > NOTES_LIMIT:
                raise _invalid(where, f"has more than {NOTES_LIMIT} notes")
            out[key] = [_text(note, f"{where}[{i}]", NOTE_LIMIT) for i, note in enumerate(value)]
        elif key == part_ids.FIELD:
            if not part_ids.valid(value):
                raise _invalid(where, part_ids.RULE)
            out[key] = value
        elif key == "part_number":
            out[key] = _text(value, where, PART_NUMBER_LIMIT)
        else:
            out[key] = _text(value, where, code=ISO_CODES.get(key))
    return out


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON number")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    entry: dict[str, Any] = {}
    for key, value in pairs:
        if key in entry:
            raise ValueError(f"duplicate key {key!r}")
        entry[key] = value
    return entry


def load_spec(path: Path) -> SpecDocument:
    """Read and validate a spec file (``SPEC_UNREADABLE``: not a readable UTF-8 JSON file; ``SPEC_INVALID``: the field
    path of the first problem in ``details.field``). Surface IDs are checked against each part by ``resolve``."""

    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise wc.WorkflowError("SPEC_UNREADABLE", f"cannot read the spec file {path.name}: {exc.strerror or exc}",
                               spec=path.name) from None
    try:
        document = json.loads(data.decode("utf-8-sig"), parse_float=Decimal, parse_constant=_reject_constant,
                              object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, ValueError) as exc:
        raise wc.WorkflowError("SPEC_UNREADABLE", f"the spec file {path.name} is not UTF-8 JSON: {exc}",
                               spec=path.name) from None
    _check_keys(document, "", ("schema", "schema_version", "description", "defaults", "parts"),
                ("schema", "schema_version"))
    if document["schema"] != SCHEMA:
        raise _invalid("schema", f"must be {SCHEMA!r}", expected=SCHEMA)
    version = document["schema_version"]
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise _invalid("schema_version", f"must be {SCHEMA_VERSION} (this os-optics-kit reads version "
                       f"{SCHEMA_VERSION})", expected=SCHEMA_VERSION)
    if "description" in document:
        _text(document["description"], "description", NOTE_LIMIT)
    defaults = _validate_entry(document.get("defaults", {}), "defaults", defaults=True)
    parts_entry = document.get("parts", {})
    if not isinstance(parts_entry, dict):
        raise _invalid("parts", "must be an object keyed by element ID")
    parts = {}
    for element_id, entry in parts_entry.items():
        if not element_id.strip():
            raise _invalid("parts", "element IDs must not be empty")
        parts[element_id] = _validate_entry(entry, f"parts.{element_id}", defaults=False)
    return SpecDocument(name=path.name, sha256=hashlib.sha256(data).hexdigest(), defaults=defaults, parts=parts)


def check_part_keys(doc: SpecDocument, lens_ids: Collection[str]) -> None:
    """Refuse (``SPEC_PART_UNKNOWN``) a ``parts`` key that names no lens element of the Project, or that names a unit
    or a lens of several glass elements (``SN``, ``SN/L4`` when ``SN/L4:G1`` exists): a spec states one glass part."""

    ids = set(lens_ids)
    groups = {i for i in ids if any(o.startswith(i + ":") or o.startswith(i + "/") for o in ids)}
    parts = sorted(ids - groups)
    for key in doc.parts:
        if key not in ids:
            raise wc.WorkflowError("SPEC_PART_UNKNOWN", f"the spec names part {key!r}, which is not a lens element "
                                   "of the Project", part=key, field=f"parts.{key}", parts=parts[:50])
        if key in groups:
            inside = sorted(o for o in parts if o.startswith(key + ":") or o.startswith(key + "/"))
            raise wc.WorkflowError("SPEC_PART_UNKNOWN", f"the spec part {key!r} names several glass elements; give "
                                   f"each its own entry: {', '.join(inside[:20])}", part=key, field=f"parts.{key}",
                                   parts=inside[:50])


# --------------------------------------------------------------------------------------------- resolve

def default_part_number(element_id: str) -> str:
    """The part number of a part the spec gives none: its element ID with ``/`` and ``:`` as ``-`` (``SN/L4:G1`` ->
    ``SN-L4-G1``), printable."""

    return printable(element_id.replace("/", "-").replace(":", "-"), "_")


def face_keys(part: lm.LensPart) -> dict[str, str]:
    """The model surface ID each face key names: ``front`` (the surface light meets first, along +Z) and ``back``."""

    return {FRONT: part.front.surface_id, BACK: part.back.surface_id}


def own_surface_entries(part: lm.LensPart, own: dict, field: str, invalid: Any) -> dict[str, tuple[dict, str]]:
    """The part's own surface entries (``own``, a ``surfaces`` object) by model surface ID, each with the key it is stated
    under: the model's ID (``S3``) or the face (``front``, ``back``). ``invalid(path, message, surfaces)`` makes the
    refusal of a key that names no surface of the part, or of one surface stated under two keys."""

    surface_ids = [s.surface_id for s in part.surfaces]
    faces = face_keys(part)
    found: dict[str, tuple[dict, str]] = {}
    for key, entry in own.items():
        if key == WILDCARD:
            continue
        if key in faces:
            sid = faces[key]
            if key in surface_ids and key != sid:
                raise invalid(f"{field}.{key}", f"{key} names the {key} face of {part.element_id}, which is {sid}, and also "
                              f"its surface {key}: state that surface under its other name", surface_ids)
        elif key in surface_ids:
            sid = key
        else:
            raise invalid(f"{field}.{key}", f"{part.element_id} has no surface {key} (its surfaces: {', '.join(surface_ids)}; "
                          f"or {FRONT}, {BACK})", surface_ids)
        if sid in found:
            raise invalid(f"{field}.{key}", f"{sid} of {part.element_id} is stated twice: as {found[sid][1]} and as {key}",
                          surface_ids)
        found[sid] = (entry, key)
    return found


def face_entries(part: lm.LensPart, surfaces: dict) -> tuple[dict, dict[str, str]]:
    """``surfaces`` (an entry's ``surfaces`` object, valid for ``part``) with each model surface ID replaced by its face
    key, and what was replaced (model ID -> face key)."""

    faces = {sid: key for key, sid in face_keys(part).items()}
    renamed = {key: faces[key] for key in surfaces if key in faces and key not in FACES}
    return {renamed.get(key, key): value for key, value in surfaces.items()}, renamed


def cemented_surfaces(part: lm.LensPart) -> tuple[str, ...]:
    """The IDs of the part's surfaces it shares with a glass element of its group (``:G<n>`` neighbours)."""

    match = _GAP.match(part.element_id)
    if match is None or not part.group:
        return ()
    base, index = match.group("base"), int(match.group("index"))
    out = []
    if f"{base}:G{index - 1}" in part.group:
        out.append(part.front.surface_id)
    if f"{base}:G{index + 1}" in part.group:
        out.append(part.back.surface_id)
    return tuple(out)


def required_fields(part: lm.LensPart) -> tuple[str, ...]:
    """The fields a production (non-draft) drawing of ``part`` needs, as paths. The rule: the outline tolerance, the
    centre thickness tolerance and the centering (``4/``); per surface the surface form (``3/``) and the surface
    imperfections (``5/``), the radius tolerance of a surface with a radius (not a plane, not an axicon without a base
    radius), the coating of a surface the model coats, and the relief and tolerances of a diffractive structure (its
    relief comes from the Project, no spec states it). Everything else is stated where specified."""

    fields = ["outline_tolerance", "centre_thickness_tolerance", "centering"]
    for surface in part.surfaces:
        sid = surface.surface_id
        if surface.radius_text is not None:
            fields.append(f"surfaces.{sid}.radius_tolerance")
        fields += [f"surfaces.{sid}.form", f"surfaces.{sid}.imperfections"]
        if surface.coating is not None:
            fields.append(f"surfaces.{sid}.coating")
        if surface.diffractive is not None:
            if not surface.diffractive.states_relief:
                fields.append(f"surfaces.{sid}.{RELIEF}")
            fields.append(f"surfaces.{sid}.diffractive_tolerance")
    return tuple(fields)


def resolve(part: lm.LensPart, doc: SpecDocument | None) -> lm.PartSpec:
    """The ``PartSpec`` of ``part``: its spec entry over the defaults, ``missing`` from ``required_fields``,
    ``sources`` per field path. ``SPEC_INVALID`` for a surface ID the part does not have or a radius tolerance stated on
    a surface without a radius."""

    element_id = part.element_id
    defaults = {} if doc is None else doc.defaults
    entry = {} if doc is None else doc.parts.get(element_id, {})
    own_label, default_label = f"spec:parts.{element_id}", "spec:defaults"
    sources: dict[str, str] = {}

    def pick(key: str) -> Any:
        for source, label in ((entry, own_label), (defaults, default_label)):
            if key in source:
                if source[key] is not None:
                    sources[key] = label
                return source[key]
        return None

    own_surfaces = entry.get("surfaces", {})
    own = own_surface_entries(part, own_surfaces, f"parts.{element_id}.surfaces",
                              lambda path, message, ids: _invalid(path, message, surfaces=ids))
    cemented = cemented_surfaces(part)
    surfaces: dict[str, lm.SurfaceSpec] = {}
    for surface in part.surfaces:
        sid = surface.surface_id
        stated, named = own.get(sid, ({}, sid))
        layers = [(stated, f"{own_label}.surfaces.{named}", False),
                  (own_surfaces.get(WILDCARD, {}), f"{own_label}.surfaces.*", True),
                  (defaults.get("surfaces", {}).get(WILDCARD, {}), f"{default_label}.surfaces.*", True)]
        values: dict[str, Any] = {}
        for key in SURFACE_FIELDS:
            for layer, label, wildcard in layers:
                if key not in layer:
                    continue
                if key == "radius_tolerance" and surface.radius_text is None:
                    if wildcard:
                        continue
                    if layer[key] is not None:
                        raise _invalid(f"parts.{element_id}.surfaces.{named}.radius_tolerance",
                                       f"{sid} has no radius (a plane or an axicon); state its form in 3/")
                if key == "coating" and wildcard and sid in cemented:
                    continue
                if key == "diffractive_tolerance" and surface.diffractive is None:
                    if wildcard:
                        continue
                    if layer[key] is not None:
                        raise _invalid(f"parts.{element_id}.surfaces.{named}.diffractive_tolerance",
                                       f"the Project states no diffractive structure on {sid}")
                if layer[key] is not None:
                    sources[f"surfaces.{sid}.{key}"] = label
                values[key] = layer[key]
                break
        where = f"surfaces.{sid}"
        surfaces[sid] = lm.SurfaceSpec(
            radius_tolerance=None if values.get("radius_tolerance") is None
            else _radius_tolerance(values["radius_tolerance"], f"{where}.radius_tolerance"),
            form=values.get("form"), imperfections=values.get("imperfections"),
            laser_damage=values.get("laser_damage"), coating=values.get("coating"),
            chamfer=None if values.get("chamfer") is None else _chamfer(values["chamfer"], f"{where}.chamfer"),
            roughness=values.get("roughness"), diffractive_tolerance=values.get("diffractive_tolerance"))

    material: dict[str, Any] = {}
    for key in MATERIAL_FIELDS:
        for source, label in ((entry.get("material", {}), own_label), (defaults.get("material", {}), default_label)):
            if key in source:
                if source[key] is not None:
                    sources[f"material.{key}"] = label
                material[key] = source[key]
                break

    part_number = pick("part_number")
    if part_number is None:
        part_number = default_part_number(element_id)
        sources["part_number"] = "element_id"
    ct = pick("centre_thickness_tolerance")
    outline = pick("outline_tolerance")
    notes = tuple(defaults.get("notes", ())) + tuple(entry.get("notes", ()))
    spec = lm.PartSpec(
        element_id=element_id, part_number=part_number, revision=pick("revision"), title=pick("title"),
        material_designation=material.get("designation"), stress_birefringence=material.get("stress_birefringence"),
        bubbles=material.get("bubbles"), inhomogeneity=material.get("inhomogeneity"), centering=pick("centering"),
        centre_thickness_tolerance=None if ct is None else _tolerance(ct, "centre_thickness_tolerance"),
        outline_tolerance=None if outline is None else _tolerance(outline, "outline_tolerance"),
        surfaces=surfaces, notes=notes, sources=dict(sorted(sources.items())))
    _check_limits(part, spec)
    missing = tuple(path for path in required_fields(part) if _value(spec, path) is None)
    return replace(spec, missing=missing)


def _check_limits(part: lm.LensPart, spec: lm.PartSpec) -> None:
    """``SPEC_INVALID`` for a tolerance whose lower limit is not positive at this part's nominal (``5 ±6``, a radius
    ``R 50 ±60`` whose limits run through a plane into the other sign): no part is made to such limits."""

    hx, hy = (Decimal(t) for t in part.outline.half_widths_text)
    checks: list[tuple[str, Decimal, lm.Tolerance | None, str]] = [
        ("centre_thickness_tolerance", Decimal(part.centre_thickness_text), spec.centre_thickness_tolerance,
         "centre thickness"),
        ("outline_tolerance", 2 * min(hx, hy), spec.outline_tolerance,
         "outline diameter" if part.outline.shape == lm.CIRCLE else "smaller outline width")]
    for surface in part.surfaces:
        sid = surface.surface_id
        surface_spec = spec.surface(sid)
        if surface.radius_text is not None:
            checks.append((f"surfaces.{sid}.radius_tolerance", abs(Decimal(surface.radius_text)),
                           surface_spec.radius_tolerance, f"{sid} radius"))
        chamfer = surface_spec.chamfer
        if chamfer is not None and chamfer.width_text is not None:
            checks.append((f"surfaces.{sid}.chamfer", Decimal(chamfer.width_text), chamfer.width_tolerance,
                           f"{sid} chamfer width"))
    for path, nominal, tolerance, what in checks:
        bounds = None if tolerance is None else tolerance.limits(nominal)
        if tolerance is None or bounds is None or bounds[0] > 0:
            continue
        label = spec.sources.get(path, "spec").removeprefix("spec:")
        field = label if label.endswith(path.rsplit(".", 1)[-1]) else f"{label}.{path.rsplit('.', 1)[-1]}"
        raise _invalid(field, f"{tolerance.text()} on the {what} of {part.element_id} ({lm.decimal_text(nominal)} mm) "
                       f"gives a lower limit of {lm.decimal_text(bounds[0])} mm: a tolerance must leave a positive "
                       "lower limit", element=part.element_id, nominal_mm=lm.decimal_text(nominal),
                       lower_mm=lm.decimal_text(bounds[0]))


def _value(spec: lm.PartSpec, path: str) -> Any:
    parts = path.split(".")
    if parts[0] == "surfaces":
        return None if parts[2] == RELIEF else getattr(spec.surface(parts[1]), parts[2])
    return getattr(spec, parts[0])


def read_indication(text: str) -> dict[str, Any]:
    """``iso10110.reading`` of a code text of a part, which is one glass element: a cement wedge (``4/Δτ``) is not read."""

    reading = iso10110.reading(text)
    if "cement_wedge" in reading["terms"]:
        return iso10110.unread("NOT_FOR_ONE_ELEMENT", "4/Δτ states the wedge of a cemented joint, and the part is one glass "
                                                      "element")
    return reading


def indications(part: lm.LensPart, spec: lm.PartSpec) -> dict[str, dict[str, Any]]:
    """Every ISO code text of ``spec`` by its field path: ``text`` as given and its ``read_indication``."""

    texts = {f"material.{key}": getattr(spec, key) for key in MATERIAL_FIELDS if key in ISO_CODES}
    texts["centering"] = spec.centering
    for surface in part.surfaces:
        for key in SURFACE_FIELDS:
            if key in ISO_CODES:
                texts[f"surfaces.{surface.surface_id}.{key}"] = getattr(spec.surface(surface.surface_id), key)
    return {path: {"text": text, **read_indication(text)} for path, text in texts.items() if text is not None}


def describe_missing(part: lm.LensPart, path: str) -> str:
    """A missing field path in words, for the drawing's "Missing production data" list."""

    names = {"outline_tolerance": "outline tolerance (" + ("diameter" if part.outline.shape == lm.CIRCLE
                                                           else "both widths") + ")",
             "centre_thickness_tolerance": "centre thickness tolerance", "centering": "centering 4/",
             "radius_tolerance": "radius tolerance", "form": "surface form 3/",
             "imperfections": "surface imperfections 5/", "coating": "coating",
             "diffractive_tolerance": "tolerances of the diffractive structure",
             RELIEF: "relief depth or design wavelength (missing in the Project; the spec cannot state it)"}
    keys = path.split(".")
    if keys[0] != "surfaces":
        return f"{path}: {names.get(path, path)}"
    sid, key = keys[1], keys[2]
    text = f"{path}: {sid} {names.get(key, key)}"
    if key == "coating":
        surface = next(s for s in part.surfaces if s.surface_id == sid)
        if surface.coating is not None:
            text += f" (the model coats it with {_coating_name(surface.coating)})"
    return text


# --------------------------------------------------------------------------------------------- drawing tables

def file_stem(part_number: str) -> str:
    """A file name stem for ``part_number`` that is safe on Windows, macOS and Linux: ASCII letters, digits, ``.``,
    ``-`` and ``_`` (every other run of characters becomes ``_``), no leading or trailing ``.``/``-``/``_``, not a
    Windows device name, at most 64 characters; ``part`` when nothing is left."""

    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", part_number)
    stem = stem[:64].strip("._-")
    if not stem:
        return "part"
    if stem.split(".")[0].upper() in _WINDOWS_RESERVED:
        stem = f"{stem}_"
    return stem


def _double(text: str) -> str:
    return lm.decimal_text(Decimal(text) * 2)


def _outline_text(outline: lm.Outline) -> str:
    """An outline as its diameter or its widths, exact (``20``, ``20 × 10``)."""

    if outline.shape == lm.CIRCLE:
        return _double(outline.half_widths_text[0])
    return f"{_double(outline.half_widths_text[0])} × {_double(outline.half_widths_text[1])}"


def _coating_name(coating: lm.Coating) -> str:
    name = coating.display_name or coating.coating_id
    if coating.display_name and coating.display_name != coating.coating_id:
        name = f"{coating.display_name} ({coating.coating_id})"
    return printable(name)


def radius_text(surface: lm.LensSurface) -> str:
    """The ISO 10110 radius entry: the magnitude as the model states it with ``CX``/``CC`` (``50 CX``), ``PL`` for a
    plane; ``ASPH`` for an asphere's vertex radius, ``cyl. X`` for a cylinder (straight along X)."""

    if surface.radius_text is None:
        text = "PL" if surface.is_plane else "ASPH, no base radius"
    else:
        text = f"{surface.radius_text.lstrip('-')} {surface.convexity}"
        if surface.is_aspheric:
            text += " ASPH"
    if surface.cylinder_axis is not None:
        text += f" cyl. {surface.cylinder_axis}"
    return text


def _chamfer_text(chamfer: lm.Chamfer) -> str:
    if chamfer.none:
        return "none"
    tolerance = "" if chamfer.width_tolerance is None else f" {chamfer.width_tolerance.text()}"
    return f"{chamfer.width_text}{tolerance} × {chamfer.angle_deg_text}°"


def coefficient_text(text: str) -> str:
    """A model coefficient for the asphere table: the same number, exactly, in ``E`` notation when it is smaller than
    0.001 or not below 10^6 (``0.00000206374318835`` -> ``2.06374318835E-6``), as stated otherwise."""

    number = Decimal(text)
    if number == 0 or Decimal("0.001") <= abs(number) < Decimal("1000000"):
        return lm.decimal_text(number)
    sign, digits, exponent = number.normalize().as_tuple()
    assert isinstance(exponent, int)
    mantissa = "".join(map(str, digits))
    power = exponent + len(mantissa) - 1
    body = mantissa[0] + ("." + mantissa[1:] if len(mantissa) > 1 else "")
    return f"{'-' if sign else ''}{body}E{power}"


def _asphere_table(part: lm.LensPart, surface: lm.LensSurface) -> dict[str, Any]:
    sid = surface.surface_id
    if surface.cylinder_axis is None:
        height = ("h", "sqrt(x² + y²), radial height", "mm")
    else:
        across = "y" if surface.cylinder_axis == "X" else "x"
        height = ("h", f"|{across}|, cylindrical surface straight along {surface.cylinder_axis}", "mm")
    side = "into" if surface.role == lm.FRONT else "out of"
    terms = ["h²/(R·(1 + sqrt(1 - (1 + k)·h²/R²)))" if surface.radius_text is not None else "0"]
    rows: list[list[str]] = [["z", f"sag from the vertex along the axis, + left to right ({side} the glass)", "mm"],
                             list(height)]
    if surface.radius_text is not None:
        rows.append(["R", surface.radius_text, "mm"])
        rows.append(["k", lm.decimal_text(surface.conic_text) if surface.conic_text is not None else "0", "-"])
    if surface.linear_text is not None:
        terms.append("A1·h")
        rows.append(["A1", coefficient_text(surface.linear_text), "-"])
    for i, value in enumerate(surface.coefficients_text):
        n = 4 + 2 * i
        terms.append(f"A{n}·h^{n}")
        rows.append([f"A{n}", coefficient_text(value), f"mm^{1 - n}"])
    equation = "z(h) = " + " + ".join(terms)
    if terms[0] == "0" and len(terms) > 1:
        equation = "z(h) = " + " + ".join(terms[1:])
    return {"surface_id": sid, "title": f"Asphere {sid} (ISO 10110-12)", "equation": equation, "rows": rows}


def _exact(value: Fraction) -> str | None:
    """A fraction as decimal text when that is exact, else ``None``."""

    rest = value.denominator
    for factor in (2, 5):
        while rest % factor == 0:
            rest //= factor
    if rest != 1:
        return None
    with localcontext() as context:
        context.prec = 200
        return lm.decimal_text(Decimal(value.numerator) / Decimal(value.denominator))


def _diffractive_table(surface: lm.LensSurface, phase: lm.Diffractive) -> dict[str, Any]:
    """The structure as the Project states it, with its exact numbers."""

    sid = surface.surface_id
    terms = [f"C{i}·(r/r0)^{2 * i}" for i in range(1, len(phase.coefficients_text) + 1)]
    rows = [["φ", "phase of the structure about the axis", "rad"], ["r", "sqrt(x² + y²), radial height", "mm"],
            ["r0", phase.normalization_radius_text, "mm"]]
    rows += [[f"C{i}", coefficient_text(c), "rad"] for i, c in enumerate(phase.coefficients_text, start=1)]
    rows.append(["m", f"{phase.order}, traced diffraction order", "-"])
    if not phase.states_relief:
        rows.append(["Relief", f"{MISSING}: the Project states no depth", "-"])
        return {"surface_id": sid, "title": f"Diffractive structure {sid}", "equation": "φ(r) = " + " + ".join(terms),
                "rows": rows}
    blaze = phase.blaze_order if phase.blaze_order is not None else phase.order or 1
    if phase.depth_um_text is not None:
        rows.append(["h", f"{phase.depth_um_text}, height of the continuous sawtooth", "µm"])
        rows.append(["b", f"{'+' if blaze > 0 else '-'}, sign of the blazed order", "-"])
    else:
        rows.append(["λ0", f"{phase.design_wavelength_nm_text} in vacuum, sets the sawtooth height h = |b|·λ0/|n2 - n1|",
                     "nm"])
        rows.append(["b", f"{blaze}, blazed order", "-"])
    if phase.levels is None:
        rows.append(["Levels", "none: a continuous slope", "-"])
    else:
        n = phase.levels
        step, etch = f"h/{n}", f"{n - 1}·h/{n}"
        if phase.depth_um_text is not None:
            depth = Fraction(phase.depth_um_text)
            values = _exact(depth / n), _exact(depth * (n - 1) / n)
            if None not in values:
                step, etch = f"{step} = {values[0]} µm", f"{etch} = {values[1]} µm"
        rows.append(["Levels", f"{n}, equal steps of {step}; deepest etch {etch}", "-"])
    return {"surface_id": sid, "title": f"Diffractive structure {sid}", "equation": "φ(r) = " + " + ".join(terms),
            "rows": rows}


def drawing_tables(part: lm.LensPart, spec: lm.PartSpec) -> dict[str, Any]:
    """Every text table of the part's drawing (plain strings, Windows-1252 + Greek):

    * ``iso_table``: the ISO 10110 table, ``columns`` (left surface, material, right surface; the surface met first
      by the light is on the left) and ``rows`` ``[label, left, material, right]``: R, Øe, protective chamfer, coating,
      surface texture, 3/, 4/, 5/, 6/ on the surface columns; the material, 0/, 1/, 2/ on the material column;
    * ``asphere_tables``: one per aspheric surface (ISO 10110-12): ``surface_id``, ``title``, ``equation`` and ``rows``
      ``[name, value, unit]`` with the model's exact numbers;
    * ``diffractive_tables``: one per diffractive surface, in the same form;
    * ``notes``: the general notes;
    * ``missing``: the required fields the spec lacks, in words (empty: a production drawing).

    ``-`` marks a value the spec does not state, ``missing`` a required one it lacks."""

    required = set(required_fields(part))
    cemented = cemented_surfaces(part)

    def cell(value: str | None, path: str) -> str:
        if value is not None:
            return value
        return MISSING if path in required else NOT_SPECIFIED

    def surface_row(label: str, render: Any) -> list[str]:
        return [label, render(part.front), "", render(part.back)]

    def r_cell(surface: lm.LensSurface) -> str:
        text = radius_text(surface)
        tolerance = spec.surface(surface.surface_id).radius_tolerance
        if tolerance is not None:
            return f"{text} {tolerance.text()}"
        if surface.radius_text is not None:
            return f"{text}, tolerance {MISSING}"
        return text

    def ca_cell(surface: lm.LensSurface) -> str:
        return NOT_SPECIFIED if surface.clear_aperture is None else _outline_text(surface.clear_aperture)

    def chamfer_cell(surface: lm.LensSurface) -> str:
        chamfer = spec.surface(surface.surface_id).chamfer
        return NOT_SPECIFIED if chamfer is None else _chamfer_text(chamfer)

    def coating_cell(surface: lm.LensSurface) -> str:
        coating = spec.surface(surface.surface_id).coating
        if coating is None and surface.surface_id in cemented and surface.coating is None:
            return "cemented"
        return cell(coating, f"surfaces.{surface.surface_id}.coating")

    def field(name: str) -> Any:
        return lambda s: cell(getattr(spec.surface(s.surface_id), name), f"surfaces.{s.surface_id}.{name}")

    centering = cell(spec.centering, "centering")
    material = spec.material_designation or _model_material(part)
    rows = [
        surface_row("R", r_cell),
        surface_row("Øe", ca_cell),
        surface_row("Protective chamfer", chamfer_cell),
        surface_row("Coating", coating_cell),
        surface_row("Surface texture", field("roughness")),
        surface_row("3/ Surface form", field("form")),
        surface_row("4/ Centering", lambda s: centering),
        surface_row("5/ Surface imperfections", field("imperfections")),
        surface_row("6/ Laser damage threshold", field("laser_damage")),
        *([surface_row("Diffractive tolerances", field("diffractive_tolerance"))]
          if any(s.diffractive is not None for s in part.surfaces) else []),
        ["Material", "", material, ""],
        ["0/ Stress birefringence", "", cell(spec.stress_birefringence, "stress_birefringence"), ""],
        ["1/ Bubbles and inclusions", "", cell(spec.bubbles, "bubbles"), ""],
        ["2/ Inhomogeneity and striae", "", cell(spec.inhomogeneity, "inhomogeneity"), ""],
    ]
    columns = [f"Left surface {part.front.surface_id}", "Material", f"Right surface {part.back.surface_id}"]
    asphere_tables = [_asphere_table(part, s) for s in part.surfaces if s.is_aspheric]
    return {"iso_table": {"columns": columns, "rows": rows}, "asphere_tables": asphere_tables,
            "diffractive_tables": [_diffractive_table(s, s.diffractive) for s in part.surfaces if s.diffractive is not None],
            "notes": _notes(part, spec, cemented), "missing": [describe_missing(part, p) for p in spec.missing]}


def _model_material(part: lm.LensPart) -> str:
    material = part.material
    text = material.display_name or material.material_id
    if material.maker:
        text += f" ({material.maker})"
    return printable(text)


def _notes(part: lm.LensPart, spec: lm.PartSpec, cemented: tuple[str, ...]) -> list[str]:
    front, back = part.front.surface_id, part.back.surface_id
    notes = ["Dimensions in mm. Drawing indications per ISO 10110.",
             f"Surfaces are numbered along the model axis: {front} (left), then {back} (right).",
             "Values marked - are not specified; no general tolerance is implied."]
    if spec.centering is not None:
        datum = read_indication(spec.centering)["terms"].get("datum")
        notes.append("4/: tilt tolerance of each surface relative to the axis of the outline." if datum is None else
                     f"4/: datum {datum['value']} is not marked on this drawing.")
    if part.outline.shape == lm.RECTANGLE:
        notes.append(f"Outline {_outline_text(part.outline)}; the outline tolerance applies to both widths.")
    for surface in part.surfaces:
        sid = surface.surface_id
        if surface.edge is not None and _inside(surface.edge, part.outline):
            within = ("Ø" if surface.edge.shape == lm.CIRCLE else "") + _outline_text(surface.edge)
            notes.append(f"{sid}: optical surface within {within}, then a flat annulus (perpendicular to the axis) "
                         "out to the outline.")
        if surface.cylinder_axis is not None:
            notes.append(f"{sid}: cylindrical surface, straight along {surface.cylinder_axis}.")
        if surface.is_aspheric:
            notes.append(f"{sid}: aspheric surface, see the table Asphere {sid}.")
        if surface.diffractive is not None:
            notes.append(f"{sid}: diffractive structure on this surface, see the table Diffractive structure {sid}. The "
                         "views, the dimensions and the STEP solid show its base surface only.")
            notes.append(f"{sid}: along the surface n2·k2 = n1·k1 + m·(λ/2π)·grad φ, light from left to right. The design "
                         "model does not state which side of the surface the relief is cut into.")
    if part.group:
        surfaces = f" (cemented surface {', '.join(cemented)})" if cemented else ""
        notes.append(f"Cemented group: cemented to {', '.join(printable(g) for g in part.group)}{surfaces}.")
    for surface in part.surfaces:
        if surface.coating is not None:
            kind = f", {printable(surface.coating.kind)}" if surface.coating.kind else ""
            notes.append(f"{surface.surface_id}: design model coating {_coating_name(surface.coating)}{kind}; design "
                         "information, not a coating specification.")
        elif spec.surface(surface.surface_id).coating is not None:
            notes.append(f"{surface.surface_id}: coating specified; the design model has no coating on this surface.")
    if spec.material_designation is None:
        notes.append(f"Material: the design model's {_model_material(part)}; no designation specified.")
    notes += [printable(note) for note in part.notes]
    notes += [printable(f"{o.where}: {o.field} is not in these files: {o.message}.") for o in part.omissions if o.drawn]
    notes += list(spec.notes)
    return notes


def _inside(edge: lm.Outline, outline: lm.Outline) -> bool:
    """Whether an own edge lies strictly inside the outline somewhere (a flat annulus exists)."""

    if edge.shape == lm.CIRCLE and outline.shape == lm.CIRCLE:
        return edge.half_widths[0] < outline.half_widths[0]
    ex, ey = edge.half_widths
    ox, oy = outline.half_widths
    if edge.shape == lm.CIRCLE:
        return ex < outline.radius
    return ex < ox or ey < oy
