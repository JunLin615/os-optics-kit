"""``export agf``: the glasses a Project declares, as an AGF glass catalog (the text format of sequential lens programs),
with its loss log.

The installed Engine reads AGF files (``os_optics.prescription.read_agf_catalog``) but writes none, so this writer is the
reader's inverse: each record states exactly what the Engine reads back from it, and the command reads its own file
back with that reader and compares every glass before it keeps the file.

A glass is written when the format states its index exactly:

* its law is one of the reader's three formulas: Schott power series (formula 1: exponents among 0, 2, -2, -4, -6, -8),
  Sellmeier with up to three terms (formula 2) or Herzberger (formula 3); the coefficients are the Project's own decimal
  texts, a missing term is written as 0;
* the law takes air wavelengths and gives the index relative to air at 20 C and 101325 Pa (``index_reference``), the
  convention of a catalog glass. A law on vacuum wavelengths or of the absolute index (a Project's own convention, and that
  of every glass that states no ``index_reference``) would change by the index of air, about 2.7e-4, so it is refused
  (``AGF_INDEX_CONVENTION``) and not refitted;
* it is isotropic and homogeneous: a crystal or a gradient index is refused (``AGF_MEDIUM_UNREPRESENTABLE``).

Each record: ``NM`` (the name, the formula, a glass code and n_d / V_d, which the law gives at the d, F and C air lines),
``GC`` (the Project's material id), ``ED``, ``CD`` (the law), ``TD`` (a Schott dn/dT), ``LD`` (the band, in air
micrometres) and ``IT`` (internal transmittance rows). The Project states no thermal expansion, density or partial
dispersion, so ``ED`` is ``0 0 0 0 1``: thermal expansion ignored (``AGF_ED_NOT_STATED``). What a written glass states and
the file does not (a scalar or extinction loss, scattering, the temperatures its dn/dT holds for) is ``DEGRADED`` and
named in the loss log; a band narrower than its law's source band is written rounded inward to 1e-6 um
(``AGF_BAND_ROUNDED``). An AGF reader takes CD as the index relative to air at TD's reference temperature, so a dn/dT
whose reference temperature is not 20 C (the law's reference air) makes the glass ``DEGRADED`` (``AGF_TD_REFERENCE_AIR``):
the index read differs by the change of the index of air, a few 1e-6 for 5 C.

A Project with a refused glass still gets the file of the others and exits 1; with no glass written, only the loss log
is written. The file is ASCII with CRLF line ends, the same bytes on every platform.
"""

from __future__ import annotations

import hashlib
import re
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from pathlib import Path
from typing import Any

from . import _engine, _version, export_tool as zmx, workflow_common as wc

AGF_NAME = "glasses.agf"
#: The command's own outputs: an --overwrite removes exactly these before writing.
PRODUCED = (AGF_NAME, zmx.LOSS_LOG_NAME)
WRITER = "os-optics-kit.agf/1"
#: The catalogue tag and release label the read-back gives the file (any valid ones: the reader needs both).
READ_TAG, READ_VERSION = "KIT", "2000-01-01.1"
#: Exponents of AGF formula 1 (Schott), in the order of its coefficients.
SCHOTT_EXPONENTS = (0, 2, -2, -4, -6, -8)
SELLMEIER_TERMS = 3
#: The reference air of an AGF law (the reader's ``STANDARD_REFERENCE_AIR``).
REFERENCE_AIR = (Decimal(20), Decimal(101325))
#: LD rounds a band inward to this step (um).
BAND_STEP_UM = Decimal("0.000001")
LIMITATIONS = (
    "Only the materials the Project declares (model_materials) are written; the glass of a catalog product is in the "
    "catalog, not in the Project.",
    "Each written law is the Project's own, read back by the Engine's AGF reader and compared; no lens program is "
    "installed or claimed to open the file.",
    "An AGF file does not state the air model: a reader converts air wavelengths with its own.",
    "n_d and V_d on the NM line are the law's values at the d, F and C air lines; a reader takes the index from CD.",
)


def _codes() -> Any:
    """The Engine's pieces the writer and its read-back use, or ``ENGINE_FEATURE_UNAVAILABLE``."""

    try:
        from os_optics.native_library.materials import dispersion_index
        from os_optics.prescription import AgfSource, read_agf_catalog
        from os_optics.prescription.air_band import private_vacuum_band
        from os_optics.prescription.surface_table import (C_LINE_AIR_NM, D_LINE_AIR_NM, F_LINE_AIR_NM, ND_QUANTUM,
                                                          VD_QUANTUM)
        from os_optics.project_document import parse_project_document
    except ImportError as exc:
        raise wc.WorkflowError("ENGINE_FEATURE_UNAVAILABLE", f"The installed os-optics has no AGF reader or material law "
                               f"evaluation ({exc}); install an os-optics build that provides "
                               "os_optics.prescription.read_agf_catalog to export an AGF file.",
                               installed=_engine.engine_version()) from None
    return {"index": dispersion_index, "source": AgfSource, "read": read_agf_catalog, "band": private_vacuum_band,
            "lines": (D_LINE_AIR_NM, F_LINE_AIR_NM, C_LINE_AIR_NM), "quanta": (ND_QUANTUM, VD_QUANTUM),
            "parse": parse_project_document}


def _entry(code: str, status: str, where: str | None, field: str | None, detail: str) -> dict:
    return {"source": "kit", "code": code, "status": status, "where": where, "field": field, "detail": detail}


def _text(value: Any) -> str:
    """A decimal as AGF text: plain digits, no exponent."""

    number = Decimal(str(value))
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _um(nm: Any) -> str:
    return _text(Decimal(str(nm)).scaleb(-3))


def _ascii(text: str) -> str:
    return re.sub(r"[^\x20-\x7e]", "?", " ".join(str(text).split()))


def _name(material: Any, taken: set[str]) -> str:
    """The AGF name: the display name in upper case, other characters than letters, digits and ``_.+-`` as ``_``;
    the material id where that name is empty or already taken."""

    for candidate in (material.display_name, material.material_id):
        name = re.sub(r"[^A-Z0-9_.+-]", "_", str(candidate).upper()).strip("_")[:64]
        if name and not name[0].isalnum():
            name = f"G{name}"[:64]
        if name and name not in taken:
            return name
    base, number = re.sub(r"[^A-Z0-9_.+-]", "_", material.material_id.upper())[:60] or "GLASS", 2
    while f"{base}_{number}" in taken:
        number += 1
    return f"{base}_{number}"


def _law(dispersion: Any) -> tuple[int, list[str]] | str:
    """``(formula, CD coefficients)`` of a law, or why the format cannot state it exactly."""

    kind = dispersion.kind
    if kind == "SELLMEIER":
        terms = list(zip(dispersion.b, dispersion.c_um2))
        if len(terms) > SELLMEIER_TERMS:
            return (f"its Sellmeier law has {len(terms)} terms; AGF formula 2 holds {SELLMEIER_TERMS} (the reader reads no "
                    "longer Sellmeier formula)")
        terms += [("0", "0")] * (SELLMEIER_TERMS - len(terms))
        return 2, [_text(v) for term in terms for v in term]
    if kind == "POWER_SERIES":
        by_exponent: dict[int, str] = {}
        for exponent, coefficient in zip(dispersion.exponents, dispersion.coefficients):
            if exponent not in SCHOTT_EXPONENTS or exponent in by_exponent:
                return (f"its power series has the exponents {list(dispersion.exponents)}; AGF formula 1 holds each of "
                        f"{list(SCHOTT_EXPONENTS)} once")
            by_exponent[exponent] = coefficient
        return 1, [_text(by_exponent.get(e, "0")) for e in SCHOTT_EXPONENTS]
    if kind == "HERZBERGER":
        return 3, [_text(v) for v in dispersion.coefficients]
    return f"its law is {kind}, which no AGF formula that the reader reads states exactly"


def _convention(material: Any) -> str | None:
    """Why the material's law is not in the AGF convention (air wavelengths, index relative to air at 20 C, 101325 Pa)."""

    reference = material.index_reference
    shift = ("written with the same coefficients, the index would change by the index of air (about 2.7e-4), and the "
             "writer does not refit them; a glass copied from the catalog states the AGF convention")
    if reference is None:
        return ("the law states no index_reference, so it takes vacuum wavelengths and gives the absolute index; AGF states "
                f"air wavelengths and the index relative to air: {shift}")
    if reference.wavelength != "AIR" or reference.index != "RELATIVE_TO_AIR":
        return (f"the law takes {reference.wavelength} wavelengths and gives the {reference.index} index; AGF states air "
                f"wavelengths and the index relative to air: {shift}")
    air = reference.reference_air
    if (Decimal(air.temperature_c), Decimal(air.pressure_pa)) != REFERENCE_AIR:
        return (f"the law is relative to air at {air.temperature_c} C and {air.pressure_pa} Pa; an AGF law is relative to "
                "air at 20 C and 101325 Pa, so the same coefficients would state another index, and the writer does not "
                "refit them")
    return None


def _td_reference_shift(reference_temperature_c: Any, nd: str) -> float | None:
    """About how much the relative index an AGF reader takes from CD differs from the Project's when TD's reference
    temperature is not the law's reference air (20 C): the reader takes the index relative to air at TD's temperature.
    ``None`` when the two agree. Air's refractivity (about 2.7e-4 at 20 C) scales with 1/T at a fixed pressure."""

    t0 = Decimal(reference_temperature_c)
    if t0 == REFERENCE_AIR[0]:
        return None
    n = float(nd) if Decimal(nd) > 1 else 1.0
    return abs(n * 2.7e-4 * float(t0 - REFERENCE_AIR[0]) / (273.15 + float(t0)))


def _nominal(material: Any, codes: dict) -> tuple[str, str, str, bool]:
    """n_d, V_d and the glass code of the NM line (the law at the d, F and C air lines), and whether the lines are
    inside the law's source band."""

    d, f, c = codes["lines"]
    nd_quantum, vd_quantum = codes["quanta"]
    low, high = map(Decimal, material.index_reference.source_band_nm)
    inside = low <= f and c <= high
    try:
        nd_value, f_value, c_value = (codes["index"](material.dispersion, line) for line in (d, f, c))
        with localcontext() as context:
            context.prec = 40
            vd_value = (nd_value - 1) / (f_value - c_value)
    except (ValueError, ArithmeticError):
        return "0", "0", "0", inside
    nd, vd = nd_value.quantize(nd_quantum), vd_value.quantize(vd_quantum)
    code = f"{max(0, min(999, int((nd - 1) * 1000 + Decimal('0.5')))):03d}{max(0, min(999, int(vd * 10 + Decimal('0.5')))):03d}"
    return _text(nd), _text(vd), code, inside


def _whole_band(material: Any, codes: dict) -> bool:
    """Whether the valid band is the law's whole source band: its vacuum wavelengths rounded inward, to the contract's
    step (``IndexReferenceV1.vacuum_band``, as a catalog copy states it) or to the reader's finer one."""

    reference = material.index_reference
    valid = Decimal(material.valid_band_nm.min_nm), Decimal(material.valid_band_nm.max_nm)
    return valid in (tuple(reference.vacuum_band()), tuple(codes["band"](reference)))


def _band(material: Any, codes: dict) -> tuple[tuple[str, str], str | None]:
    """The LD band (air um) and, where it is not the law's source band, why: the Project's valid band is narrower, so
    its air wavelengths are written rounded inward."""

    reference = material.index_reference
    valid = Decimal(material.valid_band_nm.min_nm), Decimal(material.valid_band_nm.max_nm)
    if _whole_band(material, codes):
        return (_um(reference.source_band_nm[0]), _um(reference.source_band_nm[1])), None
    low = reference.law_wavelength_exact(valid[0]).scaleb(-3).quantize(BAND_STEP_UM, rounding=ROUND_CEILING)
    high = reference.law_wavelength_exact(valid[1]).scaleb(-3).quantize(BAND_STEP_UM, rounding=ROUND_FLOOR)
    band = _text(low), _text(high)
    return band, (f"the valid band {_text(valid[0])}-{_text(valid[1])} nm (vacuum) is narrower than the law's source band "
                  f"{reference.source_band_nm[0]}-{reference.source_band_nm[1]} nm (air): LD states its air wavelengths "
                  f"rounded inward, {band[0]}-{band[1]} um")


def _record(material: Any, name: str, codes: dict) -> tuple[list[str] | None, list[dict], dict]:
    """The AGF lines of one material (``None``: refused), its loss-log entries and its row of ``materials``."""

    mid = material.material_id
    row: dict[str, Any] = {"material_id": mid, "name": None, "formula": None, "written": False}
    medium = [what for what, present in (("birefringence", material.birefringence), ("gradient", material.gradient),
                                         ("axial_gradient", material.axial_gradient)) if present is not None]
    if medium:
        return None, [_entry("AGF_MEDIUM_UNREPRESENTABLE", "REFUSED", mid, medium[0], f"{mid} states {medium[0]}: an AGF "
                             "glass is isotropic and homogeneous, so it is not written")], row
    law = _law(material.dispersion)
    if isinstance(law, str):
        return None, [_entry("AGF_LAW_UNREPRESENTABLE", "REFUSED", mid, "dispersion", f"{mid} is not written: {law}")], row
    why = _convention(material)
    if why is not None:
        return None, [_entry("AGF_INDEX_CONVENTION", "REFUSED", mid, "index_reference", f"{mid} is not written: {why}")], row
    formula, coefficients = law
    entries = [_entry("AGF_GLASS", "EXACT", mid, "dispersion", f"{mid} is written as {name} (formula {formula}) with the "
                      "Project's coefficients")]
    nd, vd, code, inside = _nominal(material, codes)
    if not inside:
        entries.append(_entry("AGF_NOMINAL_OUTSIDE_BAND", "DEGRADED", mid, "nd", f"the d, F or C line lies outside the law's "
                              f"source band, so n_d {nd} and V_d {vd} on the NM line of {name} extrapolate the law"))
    band, narrowed = _band(material, codes)
    if narrowed:
        entries.append(_entry("AGF_BAND_ROUNDED", "DEGRADED", mid, "valid_band_nm", f"{name}: {narrowed}"))
    lines = [f"NM {name} {formula} {code} {nd} {vd} 0 0 0", f"GC {_ascii(mid)}", "ED 0 0 0 0 1",
             "CD " + " ".join(coefficients)]
    thermo = material.thermo_optic
    if thermo is not None:
        if thermo.kind == "SCHOTT_DN_DT":
            lines.append("TD " + " ".join(_text(getattr(thermo, k)) for k in ("d0", "d1", "d2", "e0", "e1", "lambda_tk_um",
                                                                              "reference_temperature_c")))
            shift = _td_reference_shift(thermo.reference_temperature_c, nd)
            if shift is not None:
                entries.append(_entry("AGF_TD_REFERENCE_AIR", "DEGRADED", mid, "thermo_optic.reference_temperature_c",
                                      f"{name}: TD states the reference temperature {thermo.reference_temperature_c} C, "
                                      "and an AGF reader takes CD as the index at that temperature relative to air at "
                                      f"that temperature, while the Project's law is relative to air at 20 C; the index "
                                      f"it reads differs by about {shift:.1e} (the change of the index of air), and the "
                                      "coefficients are not refitted"))
            if thermo.valid_temperature_c is not None:
                entries.append(_entry("AGF_FIELD_NOT_WRITTEN", "DEGRADED", mid, "thermo_optic.valid_temperature_c",
                                      f"{name}: TD states no temperature interval; the Project's dn/dT holds for "
                                      f"{thermo.valid_temperature_c[0]} to {thermo.valid_temperature_c[1]} C"))
        else:
            entries.append(_entry("AGF_FIELD_NOT_WRITTEN", "DEGRADED", mid, "thermo_optic", f"{name}: its {thermo.kind} "
                                  "thermo-optic law is not a Schott dn/dT, so no TD line is written"))
    lines.append(f"LD {band[0]} {band[1]}")
    loss = material.bulk_loss
    if loss is not None and loss.kind == "INTERNAL_TRANSMITTANCE":
        lines += [f"IT {_um(w)} {_text(t)} {_text(d)}" for w, t, d in
                  zip(loss.wavelength_nm, loss.internal_transmittance, loss.thickness_mm)]
    elif loss is not None:
        entries.append(_entry("AGF_FIELD_NOT_WRITTEN", "DEGRADED", mid, "bulk_loss", f"{name}: its {loss.kind} loss is not "
                              "an internal transmittance at a thickness, so no IT line is written and a reader takes "
                              "the glass as lossless"))
    for field, what in (("absorption_coefficient_per_mm", "bulk absorption"), ("scattering_coefficient_per_mm", "bulk "
                        "scattering"), ("anisotropy_g", "scattering anisotropy")):
        value = getattr(material, field)
        if value is not None and Decimal(value) != 0:
            entries.append(_entry("AGF_FIELD_NOT_WRITTEN", "DEGRADED", mid, field, f"{name}: its {what} {value} "
                                  f"({field}) has no AGF line; a reader takes the glass without it"))
    row.update(name=name, formula=formula, written=True)
    return lines, entries, row


def agf_text(materials: list[Any], codes: dict) -> tuple[str | None, list[dict], list[dict]]:
    """The AGF text of the materials (``None``: none written), the loss-log entries and the ``materials`` rows."""

    taken: set[str] = set()
    records, entries, rows = [], [], []
    for material in materials:
        name = _name(material, taken)
        lines, found, row = _record(material, name, codes)
        entries += found
        rows.append(row)
        if lines is not None:
            taken.add(name)
            records.append(lines)
    if not records:
        return None, entries, rows
    entries.append(_entry("AGF_ED_NOT_STATED", "DEGRADED", None, "ED", "the Project states no thermal expansion, density or "
                          "partial dispersion of its glasses: each ED line is 0 0 0 0 1, thermal expansion ignored"))
    head = ["CC os-optics-kit export agf", f"CC {len(records)} glasses"]
    return "\r\n".join(head + [line for record in records for line in record]) + "\r\n", entries, rows


def _same(material: Any, read: Any, codes: dict) -> list[str]:
    """What the reader's material says otherwise than the Project's: the index at the d, F and C lines and the band
    ends, the band, the dn/dT and the transmittance rows."""

    differences = []
    low, high = map(Decimal, read.index_reference.source_band_nm)
    waves = sorted({low, high, *(w for w in codes["lines"] if low <= w <= high)})
    for wave in waves:
        try:
            ours, theirs = codes["index"](material.dispersion, wave), codes["index"](read.dispersion, wave)
        except (ValueError, ArithmeticError) as exc:
            differences.append(f"the index at {wave} nm cannot be compared: {exc}")
            continue
        if ours != theirs:
            differences.append(f"the index at {wave} nm is {theirs}, not {ours}")
    if _whole_band(material, codes):
        ours_band = tuple(map(Decimal, material.index_reference.source_band_nm))
        if (low, high) != ours_band:
            differences.append(f"the source band is {_text(low)}-{_text(high)} nm (air), not "
                               f"{_text(ours_band[0])}-{_text(ours_band[1])} nm")
    else:
        valid = Decimal(material.valid_band_nm.min_nm), Decimal(material.valid_band_nm.max_nm)
        theirs_band = Decimal(read.valid_band_nm.min_nm), Decimal(read.valid_band_nm.max_nm)
        if theirs_band[0] < valid[0] or theirs_band[1] > valid[1]:
            differences.append(f"the valid band {_text(theirs_band[0])}-{_text(theirs_band[1])} nm reaches beyond "
                               f"{_text(valid[0])}-{_text(valid[1])} nm")
    thermo, other = material.thermo_optic, read.thermo_optic
    if thermo is not None and thermo.kind == "SCHOTT_DN_DT":
        keys = ("d0", "d1", "d2", "e0", "e1", "lambda_tk_um", "reference_temperature_c")
        if other is None or any(Decimal(getattr(thermo, k)) != Decimal(getattr(other, k)) for k in keys):
            differences.append("the dn/dT differs")
    loss, other_loss = material.bulk_loss, read.bulk_loss
    if loss is not None and loss.kind == "INTERNAL_TRANSMITTANCE":
        rows = sorted(zip(*(map(Decimal, getattr(loss, k)) for k in ("wavelength_nm", "internal_transmittance",
                                                                     "thickness_mm"))))
        theirs = [] if other_loss is None else sorted(zip(*(map(Decimal, getattr(other_loss, k)) for k in (
            "wavelength_nm", "internal_transmittance", "thickness_mm"))))
        if rows != theirs:
            differences.append("the internal transmittance rows differ")
    return differences


def read_back(text: str, materials: list[Any], rows: list[dict], codes: dict) -> tuple[dict, list[dict]]:
    """The file read with the Engine's AGF reader and compared, glass by glass, with the Project's materials."""

    data = text.encode("ascii")
    written = {row["material_id"]: row["name"] for row in rows if row["written"]}
    reader = "os_optics.prescription.read_agf_catalog (the Engine's own reader, not an independent program)"
    try:
        catalog = codes["read"]({READ_TAG: codes["source"](data, hashlib.sha256(data).hexdigest())},
                                catalog_version=READ_VERSION,
                                materials={mid: f"{READ_TAG}:{name}" for mid, name in written.items()})
    except Exception as exc:  # noqa: BLE001 - the reader's refusal is the finding
        detail = f"the Engine's AGF reader refuses the file: {exc}"
        return ({"reader": reader, "status": "REFUSED", "differences": [detail]},
                [_entry("AGF_READ_BACK_DIFFERENT", "REFUSED", None, None, detail)])
    differences, entries = [], []
    for material in materials:
        if material.material_id not in written:
            continue
        found = _same(material, catalog.material(material.material_id), codes)
        differences += [f"{material.material_id}: {d}" for d in found]
        if found:
            entries.append(_entry("AGF_READ_BACK_DIFFERENT", "REFUSED", material.material_id, "dispersion",
                                  f"read back, {written[material.material_id]} differs from {material.material_id}: "
                                  + "; ".join(found)))
    return {"reader": reader, "status": "DIFFERENT" if differences else "EQUAL", "differences": differences}, entries


def _worst(entries: list[dict]) -> str:
    return max((e["status"] for e in entries), key=zmx.STATUSES.index, default="EXACT")


def export_agf(args: Any) -> dict:
    project_path = zmx.project_file(args.project)
    out_dir = Path(args.out).absolute()
    document, data = zmx._project(project_path)
    keep = (project_path,)
    wc.check_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    codes = _codes()
    try:
        project = codes["parse"](document)
    except (ValueError, TypeError) as exc:  # pydantic's ValidationError is a ValueError
        raise wc.WorkflowError("PROJECT_INVALID", f"the Project is not a valid Project document: {exc}") from None
    materials = list(project.model_materials or ())
    text, entries, rows = agf_text(materials, codes)
    check = None
    if text is not None:
        check, found = read_back(text, materials, rows, codes)
        entries += found
        if found:  # a file that says something else than the Project is never kept
            text = None
    if not materials:
        entries.append(_entry("AGF_NO_GLASS", "REFUSED", None, "model_materials", "the Project declares no materials "
                              "(model_materials): there is no glass to write"))
    out = wc.prepare_output(out_dir, args.overwrite, PRODUCED, keep=keep)
    files: dict[str, dict] = {}
    if text is not None:
        wc.write_text_atomic(out / AGF_NAME, text)
        files["agf"] = zmx._file(out / AGF_NAME, text.encode("ascii"))
    loss_log = {
        "schema": zmx.LOSS_LOG_SCHEMA, "schema_version": zmx.LOSS_LOG_VERSION,
        "export": "agf", "status": _worst(entries), "written": text is not None,
        "inputs": {"project": {"path": project_path.as_posix(), "sha256": wc.sha256_bytes(data)}},
        "producer": {"kit_version": _version.__version__, **wc.engine_identity(), "writer": WRITER},
        "files": files,
        "counts": zmx._counts(entries),
        "refused": sorted({e["code"] for e in entries if e["status"] == "REFUSED"}),
        "materials": rows,
        "entries": entries,
        "notes": list(LIMITATIONS),
        "read_back": check,
    }
    wc.write_json_atomic(out / zmx.LOSS_LOG_NAME, loss_log)
    return {
        "status": "REFUSED" if loss_log["refused"] else "EXPORTED",
        "export_status": loss_log["status"],
        "out": out.as_posix(),
        "files": {key: value["name"] for key, value in files.items()} | {"loss_log": zmx.LOSS_LOG_NAME},
        "glasses": {"written": sum(row["written"] for row in rows), "declared": len(rows)},
        "counts": loss_log["counts"],
        "refused": zmx.refused_entries(entries),
        "degraded": sorted({e["code"] for e in entries if e["status"] == "DEGRADED"}),
    }


def add_parser(commands: Any) -> None:
    """The ``agf`` subcommand of ``os-optics-kit export``."""

    parser = commands.add_parser(
        "agf", help="the Project's glasses as an AGF glass catalog, with its loss log",
        description="Write every material PROJECT declares whose index AGF states exactly (a Schott, Sellmeier or "
        "Herzberger law on air wavelengths, relative to air at 20 C) as OUT/glasses.agf, read it back with the Engine's "
        "AGF reader and compare it, and list every glass, field and refusal in OUT/loss-log.json. A refused glass is "
        "left out and the command exits 1 (with the file of the others); with none written only the loss log is written; "
        "an invalid Project exits 4.")
    parser.add_argument("project", type=Path, help="the native Project JSON, or a run directory")
    parser.add_argument("--out", type=Path, required=True, help="the output directory (new or empty, or --overwrite)")
    parser.add_argument("--overwrite", action="store_true", help="replace this command's outputs in --out")
