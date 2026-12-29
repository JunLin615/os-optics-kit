"""What ``cad export`` does with each field of the Engine's surface and element models: the one table (``FIELDS``).

A lens part is read from Engine records (``lens_source``). Every field of those records has a rule here:

* ``CARRIED``: the solid, the drawing or ``export.json`` holds it (the text says where);
* ``STATED``: these files do not hold it, and an element that states it says so (``Omission``: ``omitted`` in
  ``export.json``, and a drawing note when ``drawn``, for a field that may concern how the part is made);
* ``REFUSED``: the element is not exported (the text is the problem code);
* ``LABEL``: how the simulation reads the record (its kind, status, band). It says nothing about the part.

A field without a rule comes from a newer Engine. On a surface or an element it may change the shape, so the element is
refused (``FIELD_UNSUPPORTED``); on any other record it is stated as omitted.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .lens_model import Omission

CARRIED, STATED, REFUSED, LABEL = "CARRIED", "STATED", "REFUSED", "LABEL"


@dataclass(frozen=True)
class Rule:
    handling: str
    text: str = ""
    drawn: bool = False


def _carried(text: str) -> Rule:
    return Rule(CARRIED, text)


def _stated(text: str, *, drawn: bool = False) -> Rule:
    return Rule(STATED, text, drawn)


def _refused(code: str) -> Rule:
    return Rule(REFUSED, code)


_LABEL = Rule(LABEL)
_PROFILE = _carried("solid, drawing, report")
_PLACEMENT = "how the Project places the element; the files use the part frame"
_SIMULATION = "a property for the simulation, not a material specification"

FIELDS: dict[str, dict[str, Rule]] = {
    "surface": {
        "surface_id": _carried("drawing, report"),
        "vertex_z_mm": _PROFILE,
        "radius_mm": _PROFILE,
        "conic": _PROFILE,
        "aspheric_coefficients": _PROFILE,
        "odd_aspheric_coefficients": _refused("SURFACE_SHAPE_UNSUPPORTED"),
        "rim_finish": _refused("SURFACE_SHAPE_UNSUPPORTED"),
        "substrate_free": _refused("NOT_A_LENS"),
        "surface_quality": _stated("transfer the declared imperfections and roughness to the drawing spec", drawn=True),
        "linear_sag_coefficient": _PROFILE,
        "cylinder_axis": _PROFILE,
        "sag": _refused("SURFACE_SHAPE_UNSUPPORTED"),
        "clear_radius_mm": _carried("drawing, report"),
        "clear_half_widths_mm": _carried("drawing, report"),
        "aperture_center_mm": _refused("CLEAR_APERTURE_UNSUPPORTED"),
        "clear_shape": _refused("CLEAR_APERTURE_UNSUPPORTED"),
        "holes": _refused("CLEAR_APERTURE_UNSUPPORTED"),
        "scatter": _stated("the design model scatters light at this surface; its texture is not derived from that, "
                           "state it as the spec's roughness", drawn=True),
        "diffractive": _carried("drawing, report; the solid is the base surface"),
        "edge_radius_mm": _PROFILE,
        "edge_half_widths_mm": _refused("OWN_EDGE_UNSUPPORTED"),  # (inside the outline)
        "coating_id": _carried("drawing (as design information), report"),
        "traced": _refused("SURFACE_NOT_TRANSMITTING"),  # (unless TRANSMITTED)
        "status": _LABEL,
    },
    "diffractive": {
        "normalization_radius_mm": _carried("drawing, report"),
        "coefficients_rad": _carried("drawing, report"),
        "order": _carried("drawing, report"),
        "relief": _carried("drawing, report"),
        "ideal_efficiency": _carried("report"),
    },
    "relief": {
        "depth_um": _carried("drawing, report"),
        "design_wavelength_nm": _carried("drawing, report"),
        "blaze_order": _carried("drawing, report"),
        "levels": _carried("drawing, report"),
    },
    "sequence": {
        "model_kind": _LABEL, "model_version": _LABEL, "fidelity": _LABEL, "valid_band_nm": _LABEL,
        "approximations": _LABEL, "status": _LABEL,
        "surfaces": _PROFILE,
        "media": _carried("solid, drawing, report"),
        "edge_radius_mm": _PROFILE,
        "edge_half_widths_mm": _PROFILE,
        "paraxial": _stated("the model's focal lengths and principal planes"),
    },
    "model": {
        "model_id": _carried("report"),
        "display_name": _carried("report"),
        "model": _carried("the element"),
        "frame": _stated(_PLACEMENT),
        "design_geometry": _stated("the Project states an outer body of its own; the part has the outline of the "
                                   "model's surfaces", drawn=True),
        "power_ratings": _stated("the Project states a power rating; it is no laser damage specification, state that "
                                 "as the spec's 6/", drawn=True),
        "optic_axes": _refused("MATERIAL_UNSUPPORTED"),
    },
    "material": {
        "material_id": _carried("solid, drawing, report"),
        "display_name": _carried("drawing, report"),
        "identity": _carried("drawing (the maker), report"),
        "dispersion": _LABEL, "valid_band_nm": _LABEL, "status": _LABEL,
        "material_source": _stated("the source and conditions of the optical data"),
        "model_glass": _stated("a model glass does not specify a purchasable grade", drawn=True),
        "basis": _stated("where the material data come from"),
        "copied_from": _stated("the catalog release the material was copied from"),
        "absorption_coefficient_per_mm": _stated(_SIMULATION),
        "scattering_coefficient_per_mm": _stated(_SIMULATION),
        "anisotropy_g": _stated(_SIMULATION),
        "index_reference": _stated(_SIMULATION),
        "bulk_loss": _stated(_SIMULATION),
        "thermo_optic": _stated(_SIMULATION),
        "birefringence": _refused("MATERIAL_UNSUPPORTED"),
        "gradient": _refused("MATERIAL_UNSUPPORTED"),
        "axial_gradient": _refused("MATERIAL_UNSUPPORTED"),
    },
    "member": {
        "member_id": _carried("drawing, report"),
        "model_id": _carried("report"),
        "pose": _LABEL,
        "array": _carried("drawing and report (a note)"),
    },
    "unit": {
        "model_kind": _LABEL, "model_version": _LABEL, "envelope": _LABEL,
        "members": _carried("one part each"),
        "ports": _stated(_PLACEMENT),
        "joints": _refused("NOT_A_LENS"),  # (the Engine joins members of plane faces only: prisms)
    },
    "component": {
        "instance_id": _carried("drawing, report"),
        "optical_role": _LABEL, "nominal_pose": _LABEL,
        "product": _carried("report"),
        "custom_part": _carried("report"),
        "optical_model_id": _carried("report"),
        "selected_parameters": _stated("proposed parameter values of the component"),
        "retained_dofs": _stated(_PLACEMENT),
        "source_model": _refused("NOT_A_LENS"),
        "modulator_pattern": _refused("NOT_A_LENS"),
        # (the medium a source's light starts in: the Engine lets only an optical_role "source" component state one)
        "medium": _refused("NOT_A_LENS"),
    },
}


def stated(record: Any) -> Iterator[str]:
    """The names of the fields the Engine record states (a value other than the field's default)."""

    for name, info in getattr(type(record), "model_fields", {}).items():
        value = getattr(record, name)
        if info.is_required() or (value is not None and value != info.get_default(call_default_factory=True)):
            yield name


def unknown(scope: str, record: Any) -> list[str]:
    """The stated fields of ``record`` that have no rule."""

    return [name for name in stated(record) if name not in FIELDS[scope]]


def omissions(scope: str, where: str, record: Any) -> list[Omission]:
    """What the files leave out of ``record``, in the model's field order."""

    found = []
    for name in stated(record):
        rule = FIELDS[scope].get(name)
        if rule is None:
            found.append(Omission(where, name, "this os-optics-kit does not know the field", True))
        elif rule.handling == STATED:
            found.append(Omission(where, name, rule.text, rule.drawn))
    return found


def is_outline(geometry: Any, model: Any) -> bool:
    """Whether a stated outer body only restates the model's outline: the same cross-section, no longer than the glass."""

    if geometry.kind == "CYLINDER" and model.edge_radius_mm is not None:
        same = Decimal(geometry.diameter_mm) == 2 * Decimal(model.edge_radius_mm)
        low, high = Decimal(geometry.z_min_mm), Decimal(geometry.z_max_mm)
    elif geometry.kind == "BOX" and model.edge_half_widths_mm is not None:
        x, y, z = map(Decimal, geometry.center_mm)
        hx, hy, hz = map(Decimal, geometry.half_extents_mm)
        same = (x, y) == (0, 0) and (hx, hy) == tuple(map(Decimal, model.edge_half_widths_mm))
        low, high = z - hz, z + hz
    else:
        return False
    first, last = model.outline_z_range_mm()
    return same and first <= low and high <= last
