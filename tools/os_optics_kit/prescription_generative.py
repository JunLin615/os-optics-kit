"""Spherical generative_optical_design exports as standalone, editable OS Projects."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from . import workflow_common as wc
from ._generative_geometry import Geometry, read_geometry
from ._generative_optics import LINES_NM, WEIGHTS, materials, physical_stop


def _adapt(geometry: Geometry, stop_radius_mm: float | None):
    from os_optics.prescription import ImportWarning, SourceLocation, ir

    definitions, mapping = materials(geometry.elements)
    radius, stop = physical_stop(geometry, stop_radius_mm)
    surfaces = []
    for i, face in enumerate(geometry.surfaces):
        is_stop = i == geometry.stop_index
        label = "STOP" if is_stop else f"S{i + 1}"
        where = SourceLocation(surface=label, section="sequence")
        glass = face.element_index
        clear = radius if is_stop else face.semi_diameter_mm
        if clear is None:
            raise ValueError(f"{label} needs a clear semi-diameter in mm")
        surfaces.append(ir.IrSurface(
            label, where, clear,
            radius_mm=face.radius_mm, thickness_mm=face.thickness_mm, is_stop=is_stop,
            material=None if glass is None else ir.MaterialRef(mapping[glass]["id"], where),
        ))

    warnings = [ImportWarning(
        "CLEAR_APERTURE_PRECISION",
        "Exported clear radii can be rounded. Matching clipping requires full-precision apertures, the same "
        "physical stop and identical ray launches.", SourceLocation(section="clear_semi_diam_mm"),
    )]
    if stop_radius_mm is None:
        warnings.append(ImportWarning(
            "STOP_RADIUS_ESTIMATED",
            "The physical stop radius is estimated by paraxial propagation from the entrance pupil. "
            "Supply --stop-radius-mm in source mm for a known opening.", surfaces[geometry.stop_index].location,
        ))
    source = geometry.source
    zero = Decimal(0)
    rx = ir.Prescription(
        source_format="generative_optical_design", name=source.get("name"), source_sha256=geometry.source_sha256,
        input_unit="mm", surfaces=tuple(surfaces), materials=definitions, warnings=tuple(warnings),
        object=ir.ObjectSpace(SourceLocation(section="focal_length"), infinite=True),
        image=SourceLocation(section="d-line paraxial focus"),
        environment=ir.ReferenceEnvironment(Decimal(20), zero),
        band_nm=(LINES_NM[0], LINES_NM[-1]), wavelengths_nm=LINES_NM, wavelength_weights=WEIGHTS,
        primary_wavelength_index=1, fields=((zero, zero), (zero, source["half_field_deg"])),
        field_location=SourceLocation(section="half_field_deg"),
    )
    # Retain source dimensions independently of the scaled, merged surface table. Performance metadata
    # stays outside the Project and the report so it cannot be mistaken for a native evaluation.
    audit = {
        "source": {k: v for k, v in source.items() if k not in ("headroom", "wave_headroom")},
        "scale": geometry.scale, "materials": mapping, "stop": stop,
        "apertures": {
            "source": "clear_semi_diam_mm", "unit": "mm",
            "surfaces": [{"surface": s.label, "clear_radius_mm": s.clear_semi_diameter_mm}
                         for s in surfaces if not s.is_stop],
        },
        "focus": {
            "convention": "d-line paraxial focus for an object at infinity, BFL from the last glass vertex",
            "efl_mm": geometry.efl_mm, "bfl_mm": geometry.bfl_mm, "scoring_refocus": False,
        },
    }
    return rx, audit


def _dimensions(value):
    """Preserve decimal spelling in the dimensional record, as in the Engine's prescription report."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _dimensions(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_dimensions(item) for item in value]
    return value


def generative_project(source: Path, report: dict, *, scale: float = 1.0, stop_radius_mm: float | None = None,
                       require_full_rims: bool = False):
    """Adapt one local spherical camera prescription and check its native payload before publication."""
    from os_optics.prescription import project as engine

    build = getattr(engine, "project_from_prescription", None)
    if build is None:
        raise wc.WorkflowError("ENGINE_UNSUPPORTED", "This format requires an Engine with project_from_prescription.")
    try:
        geometry = read_geometry(source, scale=scale)
        rx, audit = _adapt(geometry, stop_radius_mm)
    except (ValueError, ArithmeticError) as exc:
        raise wc.WorkflowError("GENERATIVE_INVALID", f"Invalid spherical prescription {source}: {exc}",
                               source=str(source)) from exc
    project = build(rx, report=report, unknown_glass="refuse", require_full_rims=require_full_rims)
    checked = wc.check(project.payload())
    if not checked["ok"]:
        raise wc.WorkflowError("PROJECT_INVALID", "The imported prescription failed native Project validation.",
                               source=str(source), problems=checked["error"]["problems"])
    report["warnings"].extend(checked["warnings"])
    report["assumptions"].extend([
        "The supplied F, d and C indices apply directly with surrounding index 1 at 20 °C and 0 Pa. "
        "Bulk absorption is set to zero for geometric tracing.",
        "Axial and full-field probes use the native pupil model. Import does not evaluate diffraction or scoring.",
    ])
    report["generative"] = _dimensions(audit)
    return project
