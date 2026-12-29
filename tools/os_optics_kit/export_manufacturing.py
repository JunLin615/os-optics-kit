"""``export manufacturing``: the lens manufacturing parameter table of a coaxial Project, with its loss log.

The nominal optics come from the Engine's surface table (``os_optics.prescription.extract_surface_table``): radii,
conics, aspheric terms, centre thicknesses, clear and mechanical semi-diameters, the glass with its catalog provenance and
n_d / V_d, all as the table's exact decimal strings. Each glass element of the table is joined with the kit's own part
facts (``cad.lens_source``: edge thickness and sags, computed from the nominal model) and with the manufacturing values a
user states (``--spec``, read by ``cad.lens_spec``; ``--requirements``, read by ``dfx.requirements``). Every manufacturing
field is ``{value, unit, iso10110, source}``; a field no input states is ``null`` and is listed in the loss log as
``SPEC_FIELD_MISSING`` (one entry per element and field, in table order).

A field stated by an ISO 10110 code text (``0/`` to ``6/``) also has a ``reading`` (``iso10110.reading``): its terms in
fixed units, for a form in fringe spacings with the wavelength used. A text that is not read is written as given, its
``reading`` says why, and the loss log lists it as ``INDICATION_NOT_READ``.

n_d and V_d are written only where the glass's declared validity band (``valid_band_nm``, vacuum wavelengths) holds
the lines they are defined on: the d line for n_d; the d, F and C lines for V_d. The lines are the surface table's own
standard air lines in vacuum, by the Engine's air model. A value the table states for a glass whose band does not hold
them is an extrapolation of its index law: it is not written, and the field is missing with the band and the lines
outside it in the loss log. A glass with a constant index (``CONSTANT_INDEX``) has no dispersion of its own, so no V_d:
the table's value, relative to air, differs between the F and C lines only by the air's dispersion and is not written.

Elements are the glass elements of the table, in sequence: a component's instance id (``L1``), or ``L2:G1``, ``L2:G2``
for the glass gaps of a cemented component. The Engine has no stable element uid, so an edit that renumbers the
components renames the rows. ``part_id`` (``cad.lens_model.LensPart``) does not depend on the numbering: it is the same in
the table, on the lens drawing and in the STEP file as long as the nominal part is the same.

With ``--tolerance`` (and ``--sensitivity``) each element also lists the parameters of a saved study that perturb it,
with their contributions to each target, and the fields the study left at nominal (``join_tolerances``). They are what
was simulated, never a drawing tolerance. ``--xlsx`` writes the same tables as a workbook, ``--pdf`` the Markdown file
typeset as a PDF (``export_pdf``, with matplotlib: the ``plot`` extra).

A system the surface table refuses (folded, decentred, tilted, a mirror, an unsupported surface, ...) writes only the
loss log, which names each refusal, and exits 1: no table that silently leaves an element out is ever written. An
invalid Project, an unknown or missing ``--configuration``, an unreadable or invalid spec or requirements file and an
Engine without ``extract_surface_table`` exit 4 with the error on stderr.
"""

from __future__ import annotations

import csv
import functools
import inspect
import io
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any, Iterator

from . import _engine, _version, export_tool as zmx, iso10110, workflow_common as wc

JSON_NAME = "manufacturing.json"
CSV_NAME = "manufacturing.csv"
MD_NAME = "manufacturing.md"
XLSX_NAME = "manufacturing.xlsx"
PDF_NAME = "manufacturing.pdf"
TOLERANCES_NAME = "manufacturing-tolerances.csv"
#: The command's own outputs: an --overwrite removes exactly these before writing.
PRODUCED = (JSON_NAME, CSV_NAME, MD_NAME, XLSX_NAME, PDF_NAME, TOLERANCES_NAME, zmx.LOSS_LOG_NAME)
SCHEMA = "os-optics-kit.manufacturing"
SCHEMA_VERSION = 1
WRITER = "os-optics-kit.manufacturing/1"
#: Values the kit computes from the nominal model (edge thickness, sags) are written with this many decimals (mm).
COMPUTED_DECIMALS = 6
SURFACE_TABLE = "surface_table"
LENS_PART = "lens_part"
#: Fields the spec (``--spec``) or the requirements file (``--requirements``) can state, for the loss log's advice.
REQUIREMENT_FIELDS = ("centre_thickness_tolerance", "outline_tolerance", "radius_tolerance", "form", "chamfer")
REQUIREMENTS_ONLY = ("slope_error",)
LIMITATIONS = (
    "Elements are keyed by the Project's component instance id (L2:G1 for a glass gap of a cemented component): an edit "
    "that renumbers the components renames the rows. part_id identifies the nominal part itself (glass, thickness, "
    "outline, surfaces, coatings): it survives renumbering, changes with the part, and equal parts share it.",
    "Mirrors are not in the table: the Engine's surface table holds transmitting surfaces on one axis only, so a system "
    "with a mirror is refused.",
    "An ISO 10110 text is converted to fixed units as far as it is read; this states no conformity with the standard.",
    "Edge thickness and sags are computed by the kit from the nominal model and written to 1e-6 mm; every other "
    "number is the surface table's or an input file's exact decimal text.",
    "Sags are measured from the surface vertex along +Z (the direction light travels); a surface whose mechanical "
    "edge lies inside the part outline is held flat beyond it.",
    "n_d is written only where the glass's declared validity band (vacuum wavelengths) holds the d line, and V_d only "
    "where it holds the d, F and C lines; a value the surface table extrapolates beyond the band is not written. A "
    "constant-index glass has no V_d.",
    "The PDF (--pdf) is the Markdown file typeset in one monospaced font (export_pdf); a character the font does not "
    "hold is printed as ? and listed in the loss log (PDF_CHARACTER_REPLACED).",
)
WITHOUT_STUDY = "No tolerance study was given (--tolerance): the simulated tolerances of the elements are not stated."
WITH_STUDY = ("The tolerances of an element are the offsets a study sampled, not drawing tolerances: those are the *_tolerance "
              "fields, stated in --spec or --requirements. A contribution is |sensitivity x "
              "tolerance|, plus the second-order term where the first derivative is near zero.")


def _limitations(study: bool) -> list[str]:
    return [*LIMITATIONS, WITH_STUDY if study else WITHOUT_STUDY]


def _extractor():
    """The Engine's surface table extraction, or ``ENGINE_FEATURE_UNAVAILABLE`` when the installed Engine has none."""
    from os_optics import prescription

    extract = getattr(prescription, "extract_surface_table", None)
    if extract is None:
        raise wc.WorkflowError(
            "ENGINE_FEATURE_UNAVAILABLE", "The installed os-optics has no surface table extraction "
            "(os_optics.prescription.extract_surface_table); install an os-optics build that provides it to export a "
            "manufacturing table.", installed=_engine.engine_version())
    # Both manufacturing and nominal comparison require a coaxial sequence.
    # Engines predating placed tables already enforce that constraint.
    if "placed" in inspect.signature(extract).parameters:
        return functools.partial(extract, placed=False)
    return extract


# --------------------------------------------------------------------------------------------- glass lines

#: The standard lines each glass number is defined on (the surface table's names): n_d the d line, V_d the d, F and C.
LINES_NEEDED = {"nd": ("d",), "vd": ("d", "F", "C")}
SYMBOLS = {"nd": "n_d", "vd": "V_d"}
#: The dispersion kind of a constant index: no dispersion of its own, so no V_d (the Engine's .zmx writer refuses it
#: too).
CONSTANT_INDEX = "CONSTANT_INDEX"


@functools.lru_cache(maxsize=1)
def standard_lines() -> tuple[tuple[str, Decimal, Decimal], ...]:
    """``(name, air_nm, vacuum_nm)`` of the d, F and C lines at which the Engine's surface table evaluates n_d and V_d:
    its standard air lines (20 C, 101325 Pa) converted to vacuum by its own air model, the convention of a material's
    ``valid_band_nm``."""
    from os_optics.prescription import surface_table

    try:
        lines = (("d", surface_table.D_LINE_AIR_NM), ("F", surface_table.F_LINE_AIR_NM),
                 ("C", surface_table.C_LINE_AIR_NM))
        to_vacuum = surface_table.air_to_vacuum_nm
        temperature, pressure = surface_table.STANDARD_TEMPERATURE_C, surface_table.STANDARD_PRESSURE_PA
    except AttributeError as exc:
        raise wc.WorkflowError(
            "ENGINE_FEATURE_UNAVAILABLE", "The installed os-optics states no standard d, F and C lines of its surface "
            "table (os_optics.prescription.surface_table): n_d and V_d cannot be checked against a glass's validity "
            "band.", installed=_engine.engine_version()) from exc
    return tuple((name, Decimal(air), to_vacuum(Decimal(air), temperature, pressure)) for name, air in lines)


def _band(record: dict) -> tuple[str, str] | None:
    """The glass's declared validity band ``(min_nm, max_nm)`` as its texts, or ``None`` when the table states none
    that reads as two numbers."""
    band: Any = (record.get("definition") or {}).get("valid_band_nm")
    try:
        low, high = str(band["min_nm"]), str(band["max_nm"])
        finite = Decimal(low).is_finite() and Decimal(high).is_finite()
    except (TypeError, KeyError, ArithmeticError):
        return None
    return (low, high) if finite else None


def lines_outside(record: dict, symbol: str) -> list[tuple[str, Decimal, Decimal]] | None:
    """The lines of ``symbol`` (``nd``, ``vd``) that the glass's declared band does not hold, a closed interval of
    vacuum wavelengths; ``None`` when it declares no band."""
    band = _band(record)
    if band is None:
        return None
    low, high = Decimal(band[0]), Decimal(band[1])
    return [line for line in standard_lines() if line[0] in LINES_NEEDED[symbol] and not low <= line[2] <= high]


def _glass_number(record: dict, symbol: str) -> str | None:
    """The table's n_d or V_d of the glass when its declared band holds every line the number is defined on, else
    ``None`` (an extrapolation of the index law is no catalogue number)."""
    value = record[symbol]
    if value is None or (symbol == "vd" and record.get("dispersion_kind") == CONSTANT_INDEX):
        return None
    return value if lines_outside(record, symbol) == [] else None


def _nm(value: Decimal, band: tuple[str, str]) -> str:
    """A line's vacuum wavelength to 4 decimals, or to as many more as keep it outside ``band`` as printed."""
    low, high = Decimal(band[0]), Decimal(band[1])
    with localcontext() as context:
        context.prec = 60
        for places in (4, 6, 9, 12, 20):
            text = format(value.quantize(Decimal(1).scaleb(-places)), "f")
            if not low <= Decimal(text) <= high:
                return text
    return format(value, "f")


def _and(names: tuple[str, ...] | list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _glass_detail(element_id: str, symbol: str, record: dict) -> str:
    """Why the element states no n_d or V_d, from what the table shows: the glass's band and the lines it leaves out,
    and whether the table's value was withheld. No cause the table does not show is named."""
    name = SYMBOLS[symbol]
    glass = f"the glass {record['material_id']} of {element_id}"
    needed = _and(LINES_NEEDED[symbol])
    if symbol == "vd" and record.get("dispersion_kind") == CONSTANT_INDEX:
        return (f"{glass} has a constant index ({CONSTANT_INDEX}), with no dispersion of its own: V_d is not defined"
                + ("; the surface table's value is not written" if record[symbol] is not None else ""))
    band = _band(record)
    outside = lines_outside(record, symbol)
    if band is None or outside is None:
        return (f"{glass} declares no validity band, so its {name} cannot be checked against the {needed} "
                f"line{'s' if len(LINES_NEEDED[symbol]) > 1 else ''}: {name} is not written")
    span = f"{band[0]}-{band[1]} nm (vacuum)"
    if not outside:
        return f"the surface table states no {name} for {glass}; its declared band {span} holds the {needed} line" + (
            "s" if len(LINES_NEEDED[symbol]) > 1 else "")
    lines = _and([f"{line} ({_nm(vacuum, band)} nm in vacuum, {air} nm in standard air)"
                  for line, air, vacuum in outside])
    withheld = record[symbol] is not None
    return (f"{glass} declares the validity band {span}, which does not hold the {lines} line"
            f"{'s' if len(outside) > 1 else ''} that {name} is defined on"
            + ("; the surface table's value extrapolates the index law beyond the band and is not written" if withheld
               else "; the surface table states no value"))


# --------------------------------------------------------------------------------------------- fields

def _field(value: Any = None, unit: str | None = None, iso: str | None = None, source: str | None = None,
           reading: dict | None = None) -> dict:
    """One manufacturing field. A field without a value or an ISO 10110 text has no source; ``reading`` only where a code
    text states it."""
    stated = value is not None or iso is not None
    field = {"value": value, "unit": unit, "iso10110": iso, "source": source if stated else None}
    return field if reading is None else {**field, "reading": reading}


def _is_field(item: Any) -> bool:
    return isinstance(item, dict) and set(item) - {"reading"} == {"value", "unit", "iso10110", "source"}


def _missing(field: dict) -> bool:
    return field["value"] is None and field["iso10110"] is None


def fields(element: dict) -> Iterator[tuple[str, dict]]:
    """Every ``(path, field)`` of an element in its fixed order (``material.nd``, ``surfaces.S1.form``, ...)."""

    def walk(prefix: str, entry: dict) -> Iterator[tuple[str, dict]]:
        for key, item in entry.items():
            if _is_field(item):
                yield prefix + key, item
            elif key == "material":
                yield from walk(prefix + "material.", item)
            elif key == "surfaces":
                for surface in item:
                    yield from walk(f"{prefix}surfaces.{surface['surface_id']}.", surface)

    return walk("", element)


def _double(text: str) -> str:
    """Twice a decimal text, exactly (a semi-diameter's diameter)."""
    from .cad.lens_model import decimal_text

    with localcontext() as context:
        context.prec = 200
        return decimal_text(Decimal(text) * 2)


def _fixed(value: float | None) -> str | None:
    if value is None:
        return None
    text = f"{value:.{COMPUTED_DECIMALS}f}"
    return text[1:] if text.startswith("-") and not text.strip("-0.") else text


def _number(value: Decimal | None) -> str | None:
    from .cad.lens_model import decimal_text

    return None if value is None else decimal_text(value)


def _spec_source(spec: Any, path: str) -> str:
    """``spec:parts.L1.centering``, ``spec:defaults.surfaces.*.form``: the entry ``PartSpec.sources`` names, then the
    field."""
    label = spec.sources.get(path, "spec")
    if label == "element_id":
        return label
    leaf = path.rsplit(".", 1)[-1] if path.startswith("surfaces.") else path
    return f"{label}.{leaf}"


def _text_field(spec: Any, path: str, text: str | None, iso: bool) -> dict:
    from .cad import lens_spec

    return _field(text, None, text if iso else None, _spec_source(spec, path),
                  lens_spec.read_indication(text) if iso and text is not None else None)


def _tolerance_field(tolerance: Any) -> dict:
    """A tolerance of ``dfx.requirements`` (the requirements file's value, or the spec's)."""
    from .cad.lens_model import Tolerance

    if tolerance is None:
        return _field()
    plus, minus = _number(tolerance.plus), _number(tolerance.minus)
    text = Tolerance(plus or "0", minus or "0", tolerance.unit).text()
    return _field({"plus": plus, "minus": minus}, tolerance.unit, text, tolerance.source)


def _form_field(form: Any) -> dict:
    if form is None:
        return _field()
    domain = {key: item for key, item in form.domain.as_dict().items() if key != "source"}
    value: Any = None
    if form.pv is not None or form.rms is not None:
        value = {"pv": None if form.pv is None else form.pv.as_dict(),
                 "rms": None if form.rms is None else form.rms.as_dict(),
                 "definition": form.definition, "test_domain": domain}
    elif form.domain.source != "default":  # a test domain stated beside a text
        value = {"test_domain": domain}
    iso = form.text if form.text is not None and (form.reading is not None or form.text.startswith("3/")) else None
    if form.text is not None and iso is None:
        value = form.text if value is None else {**value, "text": form.text}
    # (form.text of a requirements file is a declaration, which nothing interprets: it has no reading)
    return _field(value, None, iso, form.source,
                  iso10110.reading(form.text) if form.text is not None and form.reading is not None else None)


def _slope_field(slope: Any) -> dict:
    if slope is None:
        return _field()
    if slope.value is None:
        return _field(slope.text, None, None, slope.source)
    value = {"slope": slope.value.as_dict(), "window_mm": _number(slope.window_mm)}
    if slope.text is not None:
        value["text"] = slope.text
    return _field(value, None, None, slope.source)


def _chamfer_field(stated: Any) -> dict:
    if stated is None:
        return _field()
    chamfer = stated.chamfer
    if chamfer.none:
        value: Any = "none"
    else:
        tolerance = chamfer.width_tolerance
        value = {"width": chamfer.width_text, "angle_deg": chamfer.angle_deg_text,
                 "width_tolerance": None if tolerance is None
                 else {"plus": tolerance.plus_text, "minus": tolerance.minus_text}}
    return _field(value, "mm", chamfer.text(), stated.source)


# --------------------------------------------------------------------------------------------- the model

class _Mismatch(Exception):
    """The surface table and the kit's part disagree about a nominal value: a refusal, never a silent choice."""

    def __init__(self, field: str, detail: str) -> None:
        super().__init__(detail)
        self.field = field


def _check(field: str, table_value: Any, part_value: Any, what: str) -> None:
    same = (table_value is None and part_value is None) or (
        table_value is not None and part_value is not None and Decimal(str(table_value)) == Decimal(str(part_value)))
    if not same:
        raise _Mismatch(field, f"the surface table states {what} {table_value} and the lens part {part_value}")


def _surface(part: Any, surface: Any, index: int, row: dict, spec: Any, requirements: Any) -> dict:
    from .cad import lens_spec

    sid = surface.surface_id
    _check(f"surfaces.{sid}.radius", row["radius_mm"], surface.radius_text, f"the radius of {sid} as")
    _check(f"surfaces.{sid}.clear_aperture_diameter", row["clear_semi_diameter_mm"],
           surface.clear_aperture.half_widths_text[0], f"the clear semi-diameter of {sid} as")
    if "profile_semi_diameter_mm" in row:
        _check(f"surfaces.{sid}.profile_semi_diameter_mm", row["profile_semi_diameter_mm"],
               (surface.edge or part.outline).half_widths_text[0], f"the profile semi-diameter of {sid} as")
    at = f"{SURFACE_TABLE}:surfaces[{index}]"
    surface_spec = spec.surface(sid)
    surface_req = requirements.surface(sid)
    entry: dict[str, Any] = {"surface_id": sid, "role": surface.role, "table_index": index}
    entry["radius"] = _field(row["radius_mm"], "mm" if row["radius_mm"] is not None else None,
                             lens_spec.radius_text(surface), f"{at}.radius_mm")
    entry["conic"] = _field(row["conic"] if row["conic"] is not None else "0", None, None, f"{at}.conic")
    if row["r2_coefficient"] is not None or row["aspheric_mm"]:
        entry["asphere"] = _field({"r2": row["r2_coefficient"], "coefficients_mm": list(row["aspheric_mm"])}, None,
                                  None, f"{at}.aspheric_mm")
    phase = row.get("diffractive")
    if phase is not None:
        entry["diffractive"] = _field({k: v for k, v in phase.items() if k != "relief"}, None, None, f"{at}.diffractive")
        entry["diffractive_relief"] = _field(phase.get("relief"), None, None, f"{at}.diffractive.relief")
        entry["diffractive_tolerance"] = _text_field(spec, f"surfaces.{sid}.diffractive_tolerance",
                                                     surface_spec.diffractive_tolerance, iso=False)
    if surface.radius_text is not None:
        entry["radius_tolerance"] = _tolerance_field(surface_req.radius_tolerance)
    entry["clear_aperture_diameter"] = _field(_double(row["clear_semi_diameter_mm"]), "mm", None,
                                              f"{at}.clear_semi_diameter_mm")
    entry["mechanical_diameter"] = _field(_double(row["mechanical_semi_diameter_mm"]), "mm", None,
                                          f"{at}.mechanical_semi_diameter_mm")
    clear = surface.clear_aperture.half_widths[0]
    outline = part.outline.half_widths[0]
    entry["sag_at_clear_aperture"] = _field(_fixed(surface.sag(clear, 0.0)), "mm", None,
                                            f"{LENS_PART}:surfaces.{sid}.sag_at_clear_aperture")
    entry["sag_at_outline"] = _field(_fixed(surface.sag(outline, 0.0)), "mm", None,
                                     f"{LENS_PART}:surfaces.{sid}.sag_at_outline")
    if row["coating_id"] is not None:
        entry["model_coating"] = _field(row["coating_id"], None, None, f"{at}.coating_id")
    entry["form"] = _form_field(surface_req.form)
    entry["slope_error"] = _slope_field(surface_req.slope_error)
    for name in ("imperfections", "laser_damage"):
        entry[name] = _text_field(spec, f"surfaces.{sid}.{name}", getattr(surface_spec, name), iso=True)
    entry["roughness"] = _text_field(spec, f"surfaces.{sid}.roughness", surface_spec.roughness, iso=False)
    entry["coating"] = _text_field(spec, f"surfaces.{sid}.coating", surface_spec.coating, iso=False)
    entry["chamfer"] = _chamfer_field(surface_req.chamfer)
    return entry


def _material(part: Any, rows: list[dict], indices: tuple[int, int], table: dict, spec: Any) -> dict:
    front = rows[indices[0]]
    if front["material"] != part.material.material_id:
        raise _Mismatch("material", f"the surface table states the medium {front['material']} after "
                        f"{part.front.surface_id} and the lens part {part.material.material_id}")
    position, record = next((i, m) for i, m in enumerate(table["materials"]) if m["material_id"] == front["material"])
    at = f"{SURFACE_TABLE}:materials[{position}]"
    return {
        "material_id": record["material_id"], "name": record["display_name"], "catalog": record["catalog"],
        "nd": _field(_glass_number(record, "nd"), None, None, f"{at}.nd"),
        "vd": _field(_glass_number(record, "vd"), None, None, f"{at}.vd"),
        "designation": _text_field(spec, "material.designation", spec.material_designation, iso=False),
        "stress_birefringence": _text_field(spec, "material.stress_birefringence", spec.stress_birefringence, iso=True),
        "bubbles": _text_field(spec, "material.bubbles", spec.bubbles, iso=True),
        "inhomogeneity": _text_field(spec, "material.inhomogeneity", spec.inhomogeneity, iso=True),
    }


def _element(part: Any, table: dict, indices: tuple[int, int], spec: Any, requirements: Any) -> dict:
    rows = table["surfaces"]
    front = rows[indices[0]]
    _check("centre_thickness", front["thickness_mm"], part.centre_thickness_text, "the centre thickness as")
    # A cemented face's mechanical envelope can include the larger neighbouring lens. This glass
    # extends to the larger of its two profile radii. Older tables gave only mechanical radii.
    outline_key = "profile_semi_diameter_mm" if "profile_semi_diameter_mm" in front else "mechanical_semi_diameter_mm"
    outline_index = max(indices, key=lambda i: Decimal(rows[i][outline_key]))
    outline_semi = rows[outline_index][outline_key]
    _check("outline_diameter", outline_semi, part.outline.half_widths_text[0], "the outline semi-diameter as")
    element: dict[str, Any] = {
        "element_id": part.element_id, "part_id": part.part_id, "component": part.source.component_id,
        "glass_index": part.glass_index,
        "cemented_to": list(part.group), "table_surfaces": list(indices),
        "part_number": _field(spec.part_number, None, None, _spec_source(spec, "part_number")),
        "revision": _text_field(spec, "revision", spec.revision, iso=False),
        "title": _text_field(spec, "title", spec.title, iso=False),
        "material": _material(part, rows, indices, table, spec),
        "centre_thickness": _field(front["thickness_mm"], "mm", None,
                                   f"{SURFACE_TABLE}:surfaces[{indices[0]}].thickness_mm"),
        "centre_thickness_tolerance": _tolerance_field(requirements.centre_thickness_tolerance),
        "edge_thickness": _field(_fixed(part.edge_thickness_mm()), "mm", None, f"{LENS_PART}:edge_thickness"),
        "outline_diameter": _field(_double(outline_semi), "mm", None,
                                   f"{SURFACE_TABLE}:surfaces[{outline_index}].{outline_key}"),
        "outline_tolerance": _tolerance_field(requirements.outline_tolerance),
        "centering": _text_field(spec, "centering", spec.centering, iso=True),
        "surfaces": [_surface(part, surface, index, rows[index], spec, requirements)
                     for surface, index in zip(part.surfaces, indices)],
    }
    element["missing"] = [path for path, field in fields(element) if _missing(field)]
    element["missing_required"] = []  # (set by build_model: the fields a production drawing needs)
    element["notes"] = list(part.notes)
    return element


def _aperture(row: dict, index: int) -> dict:
    at = f"{SURFACE_TABLE}:surfaces[{index}]"
    return {"element": row["element"], "table_index": index, "stop": row["stop"],
            "clear_diameter": _field(_double(row["clear_semi_diameter_mm"]), "mm", None, f"{at}.clear_semi_diameter_mm"),
            "mechanical_diameter": _field(_double(row["mechanical_semi_diameter_mm"]), "mm", None,
                                          f"{at}.mechanical_semi_diameter_mm")}


def _kit_entry(code: str, status: str, where: str | None, field: str | None, detail: str) -> dict:
    return {"source": "kit", "code": code, "status": status, "where": where, "field": field, "detail": detail}


def _missing_detail(element_id: str, path: str, required: bool, glass: dict) -> str:
    leaf = path.rsplit(".", 1)[-1]
    if path in ("material.nd", "material.vd"):
        return _glass_detail(element_id, leaf, glass)
    if leaf == "diffractive_relief":
        return (f"{element_id} states no {path}: required for a production drawing; the relief is the design's: state its "
                "depth_um or design_wavelength_nm in the Project")
    if leaf in REQUIREMENTS_ONLY:
        where = "--requirements"
    elif leaf in REQUIREMENT_FIELDS:
        where = "--spec or --requirements"
    else:
        where = "--spec"
    need = ("required for a production drawing ('cad export' draws a quotation draft without it)" if required
            else "optional")
    return f"{element_id} states no {path}: {need}; give it in {where}"


def build_model(table: Any, parts: list, problems: list, lens_ids: frozenset, spec_doc: Any = None,
                requirements_doc: Any = None) -> tuple[dict, list[dict]]:
    """The ManufacturingModel body (``elements``, ``apertures``, ``other_elements``) of an extracted surface ``table``
    joined with the lens ``parts`` of the same Project and configuration, and the kit's loss-log entries.

    A table element that has no part (a problem of ``cad.lens_source``, an ambiguous id) or whose part disagrees with
    the table is a ``REFUSED`` entry: the caller then writes no table."""
    from .cad import lens_spec
    from .dfx import requirements as reqs

    data = table.as_dict()
    rows = data["surfaces"]
    by_component: dict[str, list] = {}
    for part in parts:
        by_component.setdefault(part.source.component_id, []).append(part)
    with_problem = {problem.element_id.split(":")[0] for problem in problems}
    entries: list[dict] = []
    for problem in problems:  # a lens of the Project without a manufacturable glass body: never left out silently
        entries.append(_kit_entry(problem.code, "REFUSED", problem.element_id, problem.surface_id,
                                  f"{problem.element_id} has no manufacturable glass body: {problem.message}"))
    elements: list[dict] = []
    apertures: list[dict] = []
    others: list[dict] = []
    order: list[str] = []
    positions: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        if row["element"] not in positions:
            order.append(row["element"])
        positions.setdefault(row["element"], []).append(index)
    for component in sorted(set(by_component) - set(positions)):
        entries.append(_kit_entry("ELEMENT_NOT_IN_TABLE", "REFUSED", component, None,
                                  f"{component} is a lens of the Project that the surface table does not hold"))
    for component in order:
        indices = positions[component]
        if all(rows[i]["kind"] == "APERTURE" for i in indices):
            apertures += [_aperture(rows[i], i) for i in indices]
            continue
        component_parts = by_component.get(component, [])
        if not component_parts:
            if component in with_problem:
                continue
            if component in lens_ids or any(i.startswith(f"{component}:") for i in lens_ids):
                entries.append(_kit_entry("ELEMENT_ID_AMBIGUOUS", "REFUSED", component, None,
                                          f"{component} names two elements of the Project; rename the component"))
            else:
                others.append({"element": component, "table_surfaces": indices})
                entries.append(_kit_entry("NOT_A_LENS", "DEGRADED", component, None,
                                          f"{component} has surfaces in the table but no glass between them; it is "
                                          "listed under other_elements, without manufacturing fields"))
            continue
        surface_index = {rows[i]["element_surface"]: i for i in indices}
        # A shared face spans both adjoining glass outlines, even when their diameters differ.
        envelope: dict[str, Decimal] = {}
        for part in component_parts:
            for surface in part.surfaces:
                sid = surface.surface_id
                envelope[sid] = max(envelope.get(sid, Decimal(0)), Decimal(part.outline.half_widths_text[0]))
        for part in component_parts:
            spec = lens_spec.resolve(part, spec_doc)
            requirements = reqs.part_requirements(part, requirements_doc, spec_doc)
            try:
                if part.front.surface_id not in surface_index or part.back.surface_id not in surface_index:
                    raise _Mismatch("surfaces", f"the surface table holds surfaces {', '.join(surface_index)} of "
                                    f"{component}, not {part.front.surface_id} and {part.back.surface_id}")
                pair = (surface_index[part.front.surface_id], surface_index[part.back.surface_id])
                element = _element(part, data, pair, spec, requirements)
                for i in pair:
                    if "profile_semi_diameter_mm" in rows[i]:
                        sid = rows[i]["element_surface"]
                        _check(f"surfaces.{sid}.mechanical_diameter", rows[i]["mechanical_semi_diameter_mm"],
                               envelope[sid], f"the mechanical semi-diameter of {sid} as")
            except _Mismatch as exc:
                entries.append(_kit_entry("TABLE_PART_MISMATCH", "REFUSED", part.element_id, exc.field, str(exc)))
                continue
            glass = next(m for m in data["materials"] if m["material_id"] == element["material"]["material_id"])
            required = set(lens_spec.required_fields(part))
            element["missing_required"] = [path for path in element["missing"] if path in required]
            elements.append(element)
            for path in element["missing"]:
                entries.append(_kit_entry("SPEC_FIELD_MISSING", "DEGRADED", part.element_id, path,
                                          _missing_detail(part.element_id, path, path in required, glass)))
            for path, field in fields(element):
                if "reading" in field and field["reading"]["indication"] is None:
                    entries.append(_kit_entry("INDICATION_NOT_READ", "DEGRADED", part.element_id, path,
                                              f"{part.element_id} states {field['iso10110']!r} for {path}, which is written as "
                                              f"given and not converted: {field['reading']['message']}"))
            for surface in element["surfaces"]:
                if "model_coating" in surface:
                    sid = surface["surface_id"]
                    entries.append(_kit_entry(
                        "COATING_PERFORMANCE_ONLY", "DEGRADED", f"{part.element_id}/{sid}",
                        f"surfaces.{sid}.model_coating",
                        f"the design coats {sid} with {surface['model_coating']['value']}, a performance record for "
                        "the simulation, not a coating specification; state the coating in --spec"))
                if "diffractive" in surface:
                    sid = surface["surface_id"]
                    entries.append(_kit_entry(
                        "DIFFRACTIVE_BASE_SURFACE", "DEGRADED", f"{part.element_id}/{sid}", f"surfaces.{sid}.diffractive",
                        f"{sid} has a diffractive structure, listed as the design states it; the radius, sags and "
                        "thicknesses are those of its base surface"))
    return {"elements": elements, "apertures": apertures, "other_elements": others}, entries


# --------------------------------------------------------------------------------------------- simulated tolerances

def join_tolerances(body: dict, report: dict) -> None:
    """Give each element of ``body`` the parameters of a tolerance ``report`` (``export_tolerance.build_report``) that
    perturb it: ``tolerances``, and ``not_simulated`` for its fields the study left at nominal. A parameter of a whole
    component is listed with each of its glasses, one of a cemented face with both glasses it bounds (``also``). A
    parameter bound to nothing, or to something that is no element here, is kept in ``other_tolerances``."""
    budgets: dict[str, list[dict]] = {}
    for budget in report["budgets"]:
        for row in budget["rows"]:
            budgets.setdefault(row["parameter"], []).append(
                {"target": budget["target"], "unit": budget["unit"],
                 **{k: row[k] for k in ("sensitivity", "sensitivity_unit", "second_difference",
                                        "second_difference_unit", "contribution", "rss_share", "inverse_tolerance",
                                        "flags")},
                 "reason": row["reason"] or row["inverse_tolerance_reason"]})

    def holders(component: str | None, surface: str | None) -> list[dict]:
        return [e for e in body["elements"] if e["component"] == component
                and (surface is None or surface in {s["surface_id"] for s in e["surfaces"]})]

    for element in body["elements"]:
        element["tolerances"], element["not_simulated"] = [], []
    body["other_tolerances"] = []
    for parameter in report["parameters"]:
        binds = parameter["binds"]
        row = {"parameter": parameter["name"], "surface": None if binds is None else binds["surface"],
               "field": None if binds is None else binds["field"], "unit": parameter["unit"],
               **{k: parameter[k] for k in ("nominal", "low", "high", "tolerance", "distribution", "binds_source")},
               "targets": budgets.get(parameter["name"], []), "source": f"tolerance_study:parameters.{parameter['name']}"}
        found = [] if binds is None else holders(binds["element"], binds["surface"])
        for element in found:
            also = [e["element_id"] for e in found if e is not element]
            element["tolerances"].append({**row, "also": also})
        if not found:
            body["other_tolerances"].append({**row, "element": None if binds is None else binds["element"],
                                             "reason": parameter["unbound_reason"] if binds is None else
                                             f"{binds['element']} is not a glass element of this table"})
    for row in report["not_simulated"]:
        for element in holders(row["element"], row["surface"]):
            element["not_simulated"].append({k: row[k] for k in ("surface", "field", "reason")})


def _table_entries(entries: list[dict]) -> list[dict]:
    """The study's loss-log entries that concern the table: not its yield or compensators, which are not written. A
    study run with every offset at zero is stated: it simulated none of the tolerances listed."""
    left_out = ("yield", "locked_focus", "compensator:")
    return [e for e in entries if e["code"] == "ZERO_TOLERANCE_STUDY" or not str(e["where"]).startswith(left_out)]


# --------------------------------------------------------------------------------------------- writers

def _render(value: Any, nested: bool = False) -> str:
    """A field value as one line of text: decimal texts as they are, a quantity as ``value unit``, a tolerance as
    ``+plus/-minus``, any other record as ``key=value`` pairs (a nested record in parentheses)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ", ".join(_render(item, True) for item in value)
    if isinstance(value, dict):
        if set(value) == {"value", "unit"}:
            return f"{value['value']} {value['unit']}"
        if set(value) == {"plus", "minus"}:
            return f"+{value['plus']}/-{value['minus']}"
        text = "; ".join(f"{key}={_render(item, True)}" for key, item in value.items() if item is not None)
        return f"({text})" if nested else text
    return str(value)


def _cell(field: dict | None) -> str:
    """A field in one CSV or summary cell: its ISO 10110 text when it has one (a tolerance, a code), else its value."""
    if field is None:
        return ""
    if field["iso10110"] is not None:
        return field["iso10110"]
    text = _render(field["value"])
    if text and field["unit"] and not isinstance(field["value"], str):
        text = f"{text} ({field['unit']})"
    return text


def _test_diameter(field: dict) -> str | None:
    """The test diameter (mm) stated beside the field's ISO 10110 text, which cannot hold it."""
    value = field["value"]
    return value.get("test_domain", {}).get("diameter_mm") if field["iso10110"] and isinstance(value, dict) else None


def _converted(field: dict) -> str:
    """What the field's ISO 10110 code text states in fixed units, or why it is not read, and the test diameter stated
    beside it."""
    diameter = _test_diameter(field)
    return "; ".join(([iso10110.reading_text(field["reading"])] if "reading" in field else [])
                     + ([f"test diameter {diameter} mm"] if diameter else []))


PART_COLUMNS = ("element_id", "component", "glass_index", "cemented_to", "part_number", "material_id", "material_name",
                "catalog_material_id", "catalog_version", "nd", "vd", "designation", "stress_birefringence",
                "bubbles", "inhomogeneity", "centre_thickness_mm", "centre_thickness_tolerance", "edge_thickness_mm",
                "outline_diameter_mm", "outline_tolerance", "centering")
SURFACE_COLUMNS = ("surface", "table_index", "radius_mm", "radius_iso10110", "conic", "asphere", "radius_tolerance",
                   "clear_aperture_diameter_mm", "mechanical_diameter_mm", "sag_clear_aperture_mm", "sag_outline_mm",
                   "form", "slope_error", "imperfections", "laser_damage", "roughness", "coating", "model_coating",
                   "chamfer")
#: Converted ISO 10110 texts: of the element, and of each surface.
CONVERTED = ("stress_birefringence", "bubbles", "inhomogeneity", "centering")
SURFACE_CONVERTED = ("form", "imperfections", "laser_damage")
COLUMNS = (PART_COLUMNS + tuple(f"{side}_{c}" for side in ("front", "back") for c in SURFACE_COLUMNS)
           + ("missing_fields", "part_id") + tuple(f"{c}_converted" for c in CONVERTED)
           + tuple(f"{side}_{c}_converted" for side in ("front", "back") for c in SURFACE_CONVERTED))
#: Added after ``COLUMNS`` when a surface of the table is diffractive.
DIFFRACTIVE_FIELDS = ("diffractive", "diffractive_relief", "diffractive_tolerance")
DIFFRACTIVE_COLUMNS = tuple(f"{side}_{name}" for side in ("front", "back") for name in DIFFRACTIVE_FIELDS)


def _element_table(model: dict) -> tuple[tuple[str, ...], list[list[str]]]:
    elements = model["elements"]
    rows = [_row(element) for element in elements]
    if not any("diffractive" in surface for element in elements for surface in element["surfaces"]):
        return COLUMNS, rows
    return COLUMNS + DIFFRACTIVE_COLUMNS, [
        row + [_cell(surface.get(name)) for surface in element["surfaces"] for name in DIFFRACTIVE_FIELDS]
        for element, row in zip(elements, rows)]


def _row(element: dict) -> list[str]:
    material = element["material"]
    catalog = material["catalog"] or {}
    cells = [element["element_id"], element["component"],
             "" if element["glass_index"] is None else str(element["glass_index"]), ";".join(element["cemented_to"]),
             _cell(element["part_number"]), material["material_id"], material["name"],
             catalog.get("material_id") or "", catalog.get("catalog_version") or "", _cell(material["nd"]),
             _cell(material["vd"]), _cell(material["designation"]), _cell(material["stress_birefringence"]),
             _cell(material["bubbles"]), _cell(material["inhomogeneity"]), _cell(element["centre_thickness"]),
             _cell(element["centre_thickness_tolerance"]), _cell(element["edge_thickness"]),
             _cell(element["outline_diameter"]), _cell(element["outline_tolerance"]), _cell(element["centering"])]
    for surface in element["surfaces"]:
        radius = surface["radius"]
        cells += [surface["surface_id"], str(surface["table_index"]), radius["value"] or "", radius["iso10110"] or "",
                  _cell(surface["conic"]), _cell(surface.get("asphere")), _cell(surface.get("radius_tolerance")),
                  _cell(surface["clear_aperture_diameter"]), _cell(surface["mechanical_diameter"]),
                  _cell(surface["sag_at_clear_aperture"]), _cell(surface["sag_at_outline"]), _cell(surface["form"]),
                  _cell(surface["slope_error"]), _cell(surface["imperfections"]), _cell(surface["laser_damage"]),
                  _cell(surface["roughness"]), _cell(surface["coating"]), _cell(surface.get("model_coating")),
                  _cell(surface["chamfer"])]
    cells += [str(len(element["missing"])), element["part_id"]]
    cells += [_converted({**material, **element}[name]) for name in CONVERTED]
    cells += [_converted(surface[name]) for surface in element["surfaces"] for name in SURFACE_CONVERTED]
    return cells


def _csv(columns: tuple[str, ...], rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return buffer.getvalue()


def csv_text(model: dict) -> str:
    """One row per glass element, in table order; UTF-8 text with LF line ends."""
    return _csv(*_element_table(model))


TOLERANCE_COLUMNS = ("element_id", "surface", "field", "parameter", "unit", "nominal", "low", "high", "tolerance",
                     "distribution", "target", "target_unit", "sensitivity", "sensitivity_unit", "contribution",
                     "rss_share", "inverse_tolerance", "note")


def tolerance_rows(model: dict) -> list[list[str]]:
    """One row per element, simulated parameter and target; the parameters of no element last, without an element."""
    rows = []
    for element_id, entries in [*((e["element_id"], e["tolerances"]) for e in model["elements"]),
                                ("", model["other_tolerances"])]:
        for entry in entries:
            for target in entry["targets"] or [{}]:
                note = "; ".join(filter(None, (
                    entry.get("reason"), target.get("reason"), ", ".join(target.get("flags") or ()),
                    f"the same parameter as in {', '.join(entry['also'])}" if entry.get("also") else None)))
                rows.append([_render(v) for v in (
                    element_id, entry["surface"], entry["field"], entry["parameter"], entry["unit"], entry["nominal"],
                    entry["low"], entry["high"], entry["tolerance"], entry["distribution"], target.get("target"),
                    target.get("unit"), target.get("sensitivity"), target.get("sensitivity_unit"),
                    target.get("contribution"), target.get("rss_share"), target.get("inverse_tolerance"), note)])
    return rows


#: Columns of the workbook that hold numbers; any other cell stays a text (a part number 0012 is one).
NUMBER_COLUMNS = frozenset(
    {c for c in COLUMNS if c.endswith(("_mm", "_conic", "_table_index")) or c in ("glass_index", "nd", "vd", "missing_fields")}
    | {"nominal", "low", "high", "tolerance", "sensitivity", "contribution", "rss_share", "inverse_tolerance"})
INDICATION_COLUMNS = ("element_id", "part_id", "field", "iso10110", "term", "value", "unit", "applies_to",
                      "reference_wavelength_nm", "wavelength_stated", "note")


def indication_rows(model: dict) -> list[list[str]]:
    """One row per term of every ISO 10110 code text, in fixed units; one with a note for a text without terms. A test
    diameter stated beside a text is a term of it."""
    rows = []
    for element in model["elements"]:
        for path, field in fields(element):
            if "reading" not in field:
                continue
            reading = field["reading"]
            terms = dict(reading["terms"] or {"": {"value": "", "unit": None}})
            if diameter := _test_diameter(field):
                terms["test_diameter"] = {"value": diameter, "unit": "mm"}
            for term, entry in terms.items():
                rows.append([_render(v) for v in (
                    element["element_id"], element["part_id"], path, field["iso10110"], term, entry["value"], entry["unit"],
                    reading.get("applies_to"), reading.get("reference_wavelength_nm"), reading.get("wavelength_stated"),
                    "" if term else iso10110.reading_text(reading))])
    return rows


LOSS_COLUMNS = ("source", "code", "status", "where", "field", "detail")


def xlsx_bytes(model: dict, entries: list[dict]) -> bytes:
    """The tables and the loss log as one workbook."""
    from .export_xlsx import workbook

    sheets: list[Any] = [("Elements", *_element_table(model), NUMBER_COLUMNS)]
    if indications := indication_rows(model):
        sheets.append(("Indications", INDICATION_COLUMNS, indications, ("value", "reference_wavelength_nm")))
    if model["study"] is not None:
        sheets.append(("Tolerances", TOLERANCE_COLUMNS, tolerance_rows(model), NUMBER_COLUMNS))
    sheets.append(("Losses", LOSS_COLUMNS, [[_render(e.get(c)) for c in LOSS_COLUMNS] for e in entries], ()))
    sheets.append(("Limitations", ("limitation",), [[text] for text in model["limitations"]], ()))
    return workbook(sheets)


def _md(text: Any) -> str:
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _tolerance_table(entries: list[dict]) -> list[str]:
    if not entries:
        return ["The study perturbs nothing of this element."]
    lines = ["| Surface | Field | Offset | Parameter | Target | Contribution | RSS share |",
             "| --- | --- | --- | --- | --- | --- | --- |"]

    def number(value: float | None, unit: str | None = None) -> str:
        return "missing" if value is None else f"{value:.6g}{' ' + unit if unit else ''}"

    for entry in entries:
        offset = f"{entry['low']:.6g} to {entry['high']:.6g} {entry['unit'] or ''}".strip()
        for target in entry["targets"] or [{}]:
            lines.append("| " + " | ".join(_md(c) for c in (
                entry["surface"] or "", entry["field"], offset, entry["parameter"], target.get("target") or "",
                number(target.get("contribution"), target.get("unit")), number(target.get("rss_share")))) + " |")
    return lines


def markdown_text(model: dict) -> str:
    """A summary table, one detail table per element (every field with its unit, ISO 10110 text and source), the
    apertures, the missing fields and the limitations."""
    project = model["project"]
    lines = ["# Manufacturing parameters", "",
             f"Project `{_md(project['name'])}` (SHA-256 `{project['sha256']}`), configuration "
             f"{'`' + _md(project['configuration']) + '`' if project['configuration'] else 'none'}. "
             f"Surface table `{model['surface_table']['schema']}` version {model['surface_table']['version']}, "
             f"{model['surface_table']['surfaces']} surfaces. Lengths in mm.", "",
             "| Element | Material | n_d | V_d | CT | ET | Outline Ø | R front | R back | Missing |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for element in model["elements"]:
        material = element["material"]
        front, back = element["surfaces"]
        lines.append("| " + " | ".join(_md(c) for c in (
            element["element_id"], material["name"], _cell(material["nd"]), _cell(material["vd"]),
            _cell(element["centre_thickness"]), _cell(element["edge_thickness"]), _cell(element["outline_diameter"]),
            front["radius"]["iso10110"], back["radius"]["iso10110"], len(element["missing"]))) + " |")
    for element in model["elements"]:
        material = element["material"]
        catalog = material["catalog"]
        origin = "no catalog provenance" if catalog is None else (
            f"catalog {catalog['material_id']}, release {catalog['catalog_version']}, edition "
            f"{catalog['source_edition']}")
        lines += ["", f"## {_md(element['element_id'])}", "",
                  f"Part `{element['part_id']}`, component `{_md(element['component'])}`, table surfaces "
                  f"{', '.join(str(i) for i in element['table_surfaces'])}"
                  + (f", cemented to {', '.join(element['cemented_to'])}" if element["cemented_to"] else "")
                  + f". Glass `{_md(material['material_id'])}` ({_md(material['name'])}; {_md(origin)}).", "",
                  "| Field | Value | Unit | ISO 10110 | Source |", "| --- | --- | --- | --- | --- |"]
        for path, field in fields(element):
            value = ("missing" if _missing(field) else _converted(field) if "reading" in field
                     else _render(field["value"]))
            lines.append("| " + " | ".join(_md(c) for c in (path, value, field["unit"] or "", field["iso10110"] or "",
                                                              field["source"] or "")) + " |")
        for note in element["notes"]:
            lines += ["", f"Note: {_md(note)}"]
        if element["tolerances"] is not None:
            lines += ["", "Simulated tolerances:", "", *_tolerance_table(element["tolerances"])]
            left = [f"{row['surface'] + ' ' if row['surface'] else ''}{row['field']}" for row in element["not_simulated"]]
            lines += ["", f"Not simulated: {', '.join(left) or 'none listed'}."]
    if model["apertures"]:
        lines += ["", "## Apertures", "", "| Element | Table surface | Stop | Clear Ø | Mechanical Ø |",
                  "| --- | --- | --- | --- | --- |"]
        for aperture in model["apertures"]:
            lines.append("| " + " | ".join(_md(c) for c in (
                aperture["element"], aperture["table_index"], "yes" if aperture["stop"] else "no",
                _cell(aperture["clear_diameter"]), _cell(aperture["mechanical_diameter"]))) + " |")
    if model["other_elements"]:
        lines += ["", "## Other elements", ""]
        lines += [f"- `{_md(o['element'])}`: table surfaces {', '.join(map(str, o['table_surfaces']))}, no glass"
                  for o in model["other_elements"]]
    if model["other_tolerances"]:
        lines += ["", "## Simulated tolerances of no element", ""]
        lines += [f"- `{_md(row['parameter'])}`: {_md(row['reason'])}" for row in model["other_tolerances"]]
    lines += ["", "## Missing fields", ""]
    missing = [e for e in model["elements"] if e["missing"]]
    lines += [f"- {_md(e['element_id'])}: {', '.join(_md(p) for p in e['missing'])}" for e in missing] or ["None."]
    lines += ["", "## Limitations", ""] + [f"- {_md(note)}" for note in model["limitations"]]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------- the command

def _input_file(path: Path | None) -> dict | None:
    if path is None:
        return None
    return {"path": Path(path).absolute().as_posix(), "sha256": wc.sha256_file(path)}


def _loss_log(status: str, written: bool, inputs: dict, files: dict, entries: list[dict], limitations: list[str]) -> dict:
    return {
        "schema": zmx.LOSS_LOG_SCHEMA, "schema_version": zmx.LOSS_LOG_VERSION,
        "export": "manufacturing", "status": status, "written": written,
        "inputs": inputs,
        "producer": {"kit_version": _version.__version__, **wc.engine_identity(), "writer": WRITER},
        "files": files,
        "counts": zmx._counts(entries),
        "refused": sorted({e["code"] for e in entries if e["status"] == "REFUSED"}),
        "entries": entries,
        "notes": limitations,
        "read_back": None,
    }


def _worst(entries: list[dict]) -> str:
    return max((e["status"] for e in entries), key=zmx.STATUSES.index, default="EXACT")


def _summary(status: str, out_dir: Path, files: dict, loss_log: dict, model: dict | None) -> dict:
    entries = loss_log["entries"]
    missing = [e for e in entries if e["code"] == "SPEC_FIELD_MISSING"]
    return {
        "status": status,
        "export_status": loss_log["status"],
        "out": out_dir.as_posix(),
        "files": {key: value["name"] for key, value in files.items()} | {"loss_log": zmx.LOSS_LOG_NAME},
        "elements": None if model is None else len(model["elements"]),
        "counts": loss_log["counts"],
        "missing_fields": {"total": len(missing),
                           "required": 0 if model is None else sum(len(e["missing_required"]) for e in model["elements"])},
        "refused": zmx.refused_entries(entries),
        "degraded": sorted({e["code"] for e in entries if e["status"] == "DEGRADED"}),
    }


def _pdf_module() -> Any:
    """``export_pdf``, imported after ``_mplconfig.prepare`` has given matplotlib a folder this process may write: of the
    ``export`` commands only ``manufacturing --pdf`` draws, so only it prepares (``cli.MATPLOTLIB_COMMANDS`` leaves
    ``export`` out, kit#213)."""

    from . import _mplconfig

    _mplconfig.prepare()
    from . import export_pdf

    return export_pdf


def export_manufacturing(args) -> dict:
    from .cad import lens_source, lens_spec, part_ids
    from .dfx import requirements as reqs

    project_path = zmx.project_file(args.project)
    out_dir = Path(args.out).absolute()
    document, data = zmx._project(project_path)
    keep = (project_path, args.spec, args.requirements, args.tolerance, args.sensitivity)
    if args.sensitivity is not None and args.tolerance is None:
        raise wc.WorkflowError("BAD_ARGUMENT", "--sensitivity weighs the parameters of a tolerance study: give --tolerance")
    wc.check_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    if args.pdf:
        _pdf_module().check_available()
    spec_doc = None if args.spec is None else lens_spec.load_spec(args.spec)
    requirements_doc = None if args.requirements is None else reqs.load_requirements(args.requirements)
    study = None
    if args.tolerance is not None:
        from . import export_tolerance

        study = export_tolerance.report_for(document, args.configuration, args.tolerance, args.sensitivity)
    limitations = _limitations(study is not None)
    extract = _extractor()
    table, engine_entries = extract(document, configuration_id=args.configuration)
    entries = [{"source": "engine", **entry.as_dict()} for entry in engine_entries]
    inputs = {"project": {"path": project_path.as_posix(), "sha256": wc.sha256_bytes(data)},
              "configuration": args.configuration, "spec": _input_file(args.spec),
              "requirements": _input_file(args.requirements),
              **{name: None if path is None else {"path": Path(path).absolute().as_posix(),
                                                  "summary_sha256": wc.sha256_file(Path(path) / "summary.json")}
                 for name, path in (("tolerance", args.tolerance), ("sensitivity", args.sensitivity))}}

    def refuse() -> dict:
        out = wc.prepare_output(out_dir, args.overwrite, PRODUCED, keep=keep)
        loss_log = _loss_log(_worst(entries), False, inputs, {}, entries, limitations)
        wc.write_json_atomic(out / zmx.LOSS_LOG_NAME, loss_log)
        invalid = next((e for e in entries if e["status"] == "REFUSED" and e["code"] in zmx.INPUT_ERRORS), None)
        if invalid is not None:
            raise wc.WorkflowError(invalid["code"], invalid["detail"], where=invalid.get("where"),
                                   field=invalid.get("field"), loss_log=(out / zmx.LOSS_LOG_NAME).as_posix())
        return _summary("REFUSED", out, {}, loss_log, None)

    if table is None:
        return refuse()
    selection = lens_source.read_selection(project_path, [], configuration=args.configuration, all_lenses=True,
                                           document=document)
    for doc in (spec_doc, requirements_doc):
        if doc is not None:
            part_ids.refuse(doc, selection, selection.element_ids)
    if spec_doc is not None:
        lens_spec.check_part_keys(spec_doc, selection.lens_ids)
    if requirements_doc is not None:
        reqs.check_part_keys(requirements_doc, selection.lens_ids)
    body, kit_entries = build_model(table, list(selection.parts), list(selection.problems), selection.lens_ids,
                                    spec_doc, requirements_doc)
    entries += kit_entries
    if any(e["status"] == "REFUSED" for e in entries):
        return refuse()
    body["other_tolerances"] = None
    for element in body["elements"]:
        element["tolerances"] = element["not_simulated"] = None
    if study is not None:  # what the study refuses is null in the table, which is still written
        join_tolerances(body, study[0])
        entries += _table_entries(study[1])
    table_data = table.as_dict()
    table_text = wc.json_text(table_data)
    model = {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION,
        "project": {"name": project_path.name, "sha256": wc.sha256_bytes(data), "configuration": args.configuration},
        "surface_table": {"schema": table_data["schema"], "version": table_data["version"],
                          "sha256": wc.sha256_bytes(table_text.encode("utf-8")), "surfaces": len(table.surfaces)},
        "inputs": {key: None if value is None else {"name": Path(value).name, "sha256": wc.sha256_file(value)}
                   for key, value in (("spec", args.spec), ("requirements", args.requirements))},
        "producer": {"kit_version": _version.__version__, **wc.engine_identity(), "writer": WRITER},
        "units": "mm",
        "study": None if study is None else {k: study[0]["inputs"][k] for k in ("tolerance", "sensitivity")},
        **body,
        "limitations": limitations,
    }
    texts = {"json": (JSON_NAME, wc.json_text(model)), "csv": (CSV_NAME, csv_text(model)),
             "md": (MD_NAME, markdown_text(model))}
    if study is not None:
        texts["tolerances_csv"] = (TOLERANCES_NAME, _csv(TOLERANCE_COLUMNS, tolerance_rows(model)))
    out = wc.prepare_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    files: dict[str, dict] = {}
    for key, (name, text) in texts.items():
        wc.write_text_atomic(out / name, text)
        files[key] = zmx._file(out / name, text.encode("utf-8"))
    if args.pdf:
        export_pdf = _pdf_module()
        data, replaced = export_pdf.pdf_bytes(texts["md"][1], f"{PDF_NAME}: {project_path.name}")
        with wc.atomic_output(out / PDF_NAME) as staged:
            staged.write_bytes(data)
        files["pdf"] = zmx._file(out / PDF_NAME, data)
        if replaced:
            entries.append(export_pdf.replaced_entry(replaced, PDF_NAME))
    if args.xlsx:
        data = xlsx_bytes(model, entries)
        with wc.atomic_output(out / XLSX_NAME) as staged:
            staged.write_bytes(data)
        files["xlsx"] = zmx._file(out / XLSX_NAME, data)
    loss_log = _loss_log(_worst(entries), True, inputs, files, entries, limitations)
    wc.write_json_atomic(out / zmx.LOSS_LOG_NAME, loss_log)
    return _summary("REFUSED" if loss_log["refused"] else "EXPORTED", out, files, loss_log, model)


def add_parser(commands: Any) -> None:
    """The ``manufacturing`` subcommand of ``os-optics-kit export``."""
    parser = commands.add_parser(
        "manufacturing", help="a lens manufacturing parameter table (JSON, CSV, Markdown), with its loss log",
        description="Write one row per glass element of PROJECT's coaxial optics: the Engine's surface table (radii, "
        "thicknesses, diameters, glass, n_d, V_d) joined with the kit's part facts (edge thickness, sags) and the "
        "manufacturing values of --spec and --requirements, ISO 10110 texts also converted to fixed units, as "
        "OUT/manufacturing.json, OUT/manufacturing.csv and "
        "OUT/manufacturing.md. OUT/loss-log.json lists every missing field (SPEC_FIELD_MISSING), an n_d or V_d that "
        "the glass's band or index law does not support included. A refused system writes only the loss log and exits "
        "1; a sensitivity study that does not fit the tolerance study also exits 1, with its quantities null in the "
        "table; an invalid input exits 4.")
    parser.add_argument("project", type=Path, help="the native Project JSON, or a run directory")
    parser.add_argument("--out", type=Path, required=True, help="the output directory (new or empty, or --overwrite)")
    parser.add_argument("--configuration", metavar="ID", help="the configuration of a Project that has several")
    parser.add_argument("--spec", type=Path, metavar="SPEC.json", help="the lens spec of 'cad export': part numbers, "
                        "tolerances, ISO 10110 codes, coatings, chamfers")
    parser.add_argument("--requirements", type=Path, metavar="REQ.json", help="the structured requirements of 'dfx "
                        "check': tolerances, form PV/RMS, slope error (they replace the spec's value of a field)")
    parser.add_argument("--tolerance", type=Path, metavar="STUDY_DIR", help="an aggregated tolerance study of the Project: "
                        "each element lists the parameters that perturb it (also as OUT/manufacturing-tolerances.csv)")
    parser.add_argument("--sensitivity", type=Path, metavar="STUDY_DIR", help="a sensitivity study of the same Project: "
                        "adds each parameter's contribution and its share of the budget")
    parser.add_argument("--xlsx", action="store_true", help="also write the tables and the loss log as "
                        "OUT/manufacturing.xlsx")
    parser.add_argument("--pdf", action="store_true", help="also write the Markdown table typeset as OUT/manufacturing.pdf "
                        "(needs matplotlib: the plot extra)")
    parser.add_argument("--overwrite", action="store_true", help="replace this command's outputs in --out")
