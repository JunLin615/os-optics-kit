"""Small, self-contained Projects for the lens part export tests (``os-optics-kit cad export``).

Every builder returns a fresh Project dict (schema ``opensci.project`` 2.0) made of declared models only (no catalog
part), which passes ``os-optics project check`` and is a physically valid design: one Gaussian source on the axis,
lenses at increasing z with positive centre and edge thicknesses, an observation plane behind them. Numbers are exact
decimal texts, so a test can compare a ``LensPart``'s ``*_text`` with the values written here (``LENSES``).

* ``several_lenses_project()``: ``L1`` biconvex spherical singlet (coated), ``L2`` plano-convex whose curved surface has
  its own edge smaller than the outline (a flat annulus), ``L3`` even asphere (conic + A4, A6), ``D1`` cemented doublet
  (two glass gaps: ``D1:G1``, ``D1:G2``), ``C1`` rectangular cylindrical lens, ``T1`` ideal thin lens, ``STOP`` aperture
  stop;
* ``unsupported_project()``: ``Z1`` a lens with a Zernike sag surface and ``TR1`` a toroidal one, plus a supported
  singlet ``L1``;
* ``compound_project()``: one COMPOUND unit ``OBJ`` with members ``L1`` (meniscus singlet), ``STOP`` (aperture stop),
  ``D2`` (cemented doublet), ``LA`` (a 2 x 1 array of plano-convex lenslets);
* ``configured_project()``: ``several_lenses_project`` with two configurations (``near``, ``far``) moving ``L2``.
"""

from __future__ import annotations

import copy
from typing import Any

WAVELENGTH_NM = "587.5618"
BAND = {"min_nm": "400", "max_nm": "700", "status": "DESIGN_BASIS"}
AR_COATING = "AR-VIS"
APPROXIMATIONS = ["EDGE_AS_OPAQUE_RIM", "GHOST_REFLECTIONS_NOT_TRACED", "IDEAL_SURFACE_FIGURE", "NOMINAL_PRESCRIPTION"]
COATED_APPROXIMATIONS = sorted(APPROXIMATIONS + ["COATING_AT_SPECIFIED_BOUND", "COATING_PHASE_NOT_MODELLED",
                                                 "LOSSLESS_COATING", "POLARIZATION_INDEPENDENT_COATING"])

IDENTITY = [1.0, 0.0, 0.0, 0.0]

MATERIALS: list[dict[str, Any]] = [
    {"absorption_coefficient_per_mm": "0", "basis": "Sellmeier dispersion formula of N-BK7 (SCHOTT)",
     "dispersion": {"b": ["1.03961212", "0.231792344", "1.01046945"],
                    "c_um2": ["0.00600069867", "0.0200179144", "103.560653"], "kind": "SELLMEIER"},
     "display_name": "N-BK7", "material_id": "N-BK7",
     "valid_band_nm": {"max_nm": "2500", "min_nm": "320", "status": "SPECIFIED"}},
    {"absorption_coefficient_per_mm": "0", "basis": "Sellmeier dispersion formula of F2 (SCHOTT)",
     "dispersion": {"b": ["1.34533359", "0.209073176", "0.937357162"],
                    "c_um2": ["0.00997743871", "0.0470450767", "111.886764"], "kind": "SELLMEIER"},
     "display_name": "F2", "material_id": "F2",
     "valid_band_nm": {"max_nm": "2500", "min_nm": "320", "status": "SPECIFIED"}},
]

COATINGS: list[dict[str, Any]] = [
    {"aoi_reference": "AIR_EQUIVALENT",
     "bands": [{"max_nm": "700", "min_nm": "400", "reflectance": "0.005", "status": "DESIGN_BASIS",
                "transmittance": "0.995"}],
     "basis": "Declared anti-reflection coating (lossless: T = 1 - R)", "coating_id": AR_COATING,
     "display_name": "Visible AR R=0.5%", "kind": "ANTI_REFLECTION",
     "valid_aoi_deg": {"max_deg": "20", "min_deg": "0", "status": "DESIGN_BASIS"}},
]


def surface(surface_id: str, vertex_z: str, *, clear: str | tuple[str, str], radius: str | None = None,
            **extra: Any) -> dict[str, Any]:
    """One ``PrescriptionSurfaceV1`` dict (``clear``: a clear radius, or clear half widths)."""

    entry: dict[str, Any] = {"surface_id": surface_id, "vertex_z_mm": vertex_z, "status": "DECLARED",
                             "traced": "TRANSMITTED"}
    if radius is not None:
        entry["radius_mm"] = radius
    if isinstance(clear, tuple):
        entry["clear_half_widths_mm"] = list(clear)
    else:
        entry["clear_radius_mm"] = clear
    entry.update(extra)
    return entry


def sequence(model_id: str, display_name: str, surfaces: list[dict[str, Any]], media: list[str], *,
             edge: str | tuple[str, str]) -> dict[str, Any]:
    """A declared ``SURFACE_SEQUENCE`` model (``edge``: the outline radius, or its half widths)."""

    coated = any("coating_id" in s for s in surfaces)
    model: dict[str, Any] = {"model_kind": "SURFACE_SEQUENCE", "model_version": "2", "fidelity": "SURFACE_PRESCRIPTION",
                             "status": "DECLARED", "surfaces": surfaces, "media": media, "valid_band_nm": dict(BAND),
                             "approximations": list(COATED_APPROXIMATIONS if coated else APPROXIMATIONS)}
    if isinstance(edge, tuple):
        model["edge_half_widths_mm"] = list(edge)
    else:
        model["edge_radius_mm"] = edge
    return {"model_id": model_id, "display_name": display_name, "model": model}


def stop_model(model_id: str, opening: str, edge: str) -> dict[str, Any]:
    return {"model_id": model_id, "display_name": f"Aperture stop {model_id}",
            "model": {"model_kind": "APERTURE_STOP", "model_version": "1", "opening_radius_mm": opening,
                      "edge_radius_mm": edge, "status": "DECLARED"}}


def thin_lens_model(model_id: str, focal_length: str, clear: str, edge: str) -> dict[str, Any]:
    return {"model_id": model_id, "display_name": f"Ideal thin lens f = {focal_length} mm",
            "model": {"model_kind": "IDEAL_THIN_LENS", "model_version": "1", "focal_length_mm": focal_length,
                      "clear_radius_mm": clear, "edge_radius_mm": edge, "valid_band_nm": dict(BAND),
                      "status": "DECLARED"}}


def component(instance_id: str, model_id: str, z: float, *, role: str = "lens",
              description: str | None = None) -> dict[str, Any]:
    return {"instance_id": instance_id, "optical_role": role, "optical_model_id": model_id,
            "custom_part": {"custom_part_key": instance_id, "description": description or f"{instance_id} test part"},
            "nominal_pose": {"position_mm": [0.0, 0.0, z], "quaternion_wxyz": list(IDENTITY)},
            "retained_dofs": [], "selected_parameters": []}


def source(z: float = -20.0) -> dict[str, Any]:
    return {"instance_id": "SRC", "optical_role": "source",
            "custom_part": {"custom_part_key": "SRC", "description": "Collimated Gaussian beam on the axis"},
            "nominal_pose": {"position_mm": [0.0, 0.0, z], "quaternion_wxyz": list(IDENTITY)},
            "retained_dofs": [], "selected_parameters": [],
            "source_model": {"model_kind": "GAUSSIAN_BEAM", "m2": 1.0, "polarization": {"angle_deg": 0.0, "kind": "LINEAR"},
                             "power_w": 0.001, "waist_position_mm": 0.0, "waist_radius_mm": 1.0,
                             "wavelength_nm": float(WAVELENGTH_NM)}}


def observation(observation_id: str, z: float, radius: float = 20.0) -> dict[str, Any]:
    return {"observation_id": observation_id, "absorbing": False, "medium": "air",
            "aperture": {"shape": "circle", "radius_mm": radius, "center_offset_mm": [0.0, 0.0],
                         "obstruction_radius_mm": 0.0},
            "pose": {"position_mm": [0.0, 0.0, z], "quaternion_wxyz": list(IDENTITY)}}


def project(components: list[dict[str, Any]], models: list[dict[str, Any]], observations: list[dict[str, Any]],
            *, materials: list[dict[str, Any]] | None = None,
            coatings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"schema": "opensci.project", "project_schema_version": "2.0",
            "environment": {"air_model": "EDLEN_1953_OPTICSTUDIO", "pressure_pa": "101325", "temperature_c": "20"},
            "components": components, "optical_models": models, "observations": observations, "targets": [],
            "materials": [], "model_materials": copy.deepcopy(MATERIALS if materials is None else materials),
            "model_coatings": copy.deepcopy(COATINGS if coatings is None else coatings)}


# ---------------------------------------------------------------------------------------------- the lens models

def biconvex(model_id: str = "L1") -> dict[str, Any]:
    """Biconvex N-BK7 singlet R +50 / -50, centre thickness 5, Ø25.4, AR coated both sides."""

    return sequence(model_id, "Biconvex singlet R50", [
        surface("S1", "0", clear="11.5", radius="50", coating_id=AR_COATING),
        surface("S2", "5", clear="11.5", radius="-50", coating_id=AR_COATING),
    ], ["N-BK7"], edge="12.7")


def plano_convex_annulus(model_id: str = "L2") -> dict[str, Any]:
    """Plano-convex N-BK7 R 40 / plane, centre thickness 4, Ø25; S1 is polished to Ø20 only (own edge 10), held flat
    out to the outline (a flat annulus)."""

    return sequence(model_id, "Plano-convex with a flat annulus", [
        surface("S1", "0", clear="9", radius="40", edge_radius_mm="10"),
        surface("S2", "4", clear="11"),
    ], ["N-BK7"], edge="12.5")


def even_asphere(model_id: str = "L3") -> dict[str, Any]:
    """Even asphere: S1 R 30, k -1.2, A4 -2E-6, A6 1E-9 (exact texts), S2 sphere R -200; centre thickness 5, Ø20."""

    return sequence(model_id, "Even asphere", [
        surface("S1", "0", clear="9", radius="30", conic="-1.2", aspheric_coefficients=["-0.000002", "0.000000001"]),
        surface("S2", "5", clear="9", radius="-200"),
    ], ["N-BK7"], edge="10")


def cemented_doublet(model_id: str = "D1") -> dict[str, Any]:
    """Cemented achromat: N-BK7 (CT 5) then F2 (CT 2.5), R 62.8 / -45.7 / -128.2, Ø25.4."""

    return sequence(model_id, "Cemented doublet", [
        surface("S1", "0", clear="11.4", radius="62.8", coating_id=AR_COATING),
        surface("S2", "5", clear="11.4", radius="-45.7"),
        surface("S3", "7.5", clear="11.4", radius="-128.2", coating_id=AR_COATING),
    ], ["N-BK7", "F2"], edge="12.7")


def rectangular_cylinder(model_id: str = "C1") -> dict[str, Any]:
    """Rectangular plano-convex cylindrical lens 20 x 12: S1 R 25.979142 straight along X (curved along Y), plane S2,
    centre thickness 4."""

    return sequence(model_id, "Rectangular cylindrical lens", [
        surface("S1", "0", clear=("9", "5"), radius="25.979142", cylinder_axis="X"),
        surface("S2", "4", clear=("9", "5")),
    ], ["N-BK7"], edge=("10", "6"))


def meniscus(model_id: str) -> dict[str, Any]:
    """Positive meniscus N-BK7 R 30 / 60, centre thickness 4, Ø20."""

    return sequence(model_id, "Positive meniscus", [
        surface("S1", "0", clear="9", radius="30"),
        surface("S2", "4", clear="9", radius="60"),
    ], ["N-BK7"], edge="10")


def plano_convex_lenslet(model_id: str) -> dict[str, Any]:
    """Plano-convex lenslet N-BK7 R 10 / plane, centre thickness 1.2, Ø4."""

    return sequence(model_id, "Plano-convex lenslet", [
        surface("S1", "0", clear="1.8", radius="10"),
        surface("S2", "1.2", clear="1.8"),
    ], ["N-BK7"], edge="2")


def zernike_lens(model_id: str = "Z1") -> dict[str, Any]:
    """Singlet whose S1 adds a Zernike sag (Noll Z5, Z6) to R 50."""

    return sequence(model_id, "Freeform (Zernike) singlet", [
        surface("S1", "0", clear="9", radius="50",
                sag={"kind": "ZERNIKE", "indexing": "NOLL", "normalization": "RMS_ORTHONORMAL",
                     "normalization_radius_mm": "10",
                     "terms": [{"index": 5, "value_mm": "0.001"}, {"index": 6, "value_mm": "-0.0005"}]}),
        surface("S2", "5", clear="9", radius="-50"),
    ], ["N-BK7"], edge="10")


def toroid_lens(model_id: str = "TR1") -> dict[str, Any]:
    """Singlet whose S1 is a toroid (R_y 40 rotated about R 80), S2 plane."""

    return sequence(model_id, "Toroidal singlet", [
        surface("S1", "0", clear="9",
                sag={"kind": "TOROIDAL", "radius_y_mm": "40", "radius_of_rotation_mm": "80"}),
        surface("S2", "5", clear="9"),
    ], ["N-BK7"], edge="10")


#: element id -> (model builder, global z of its front vertex) of ``several_lenses_project``
SEVERAL_LAYOUT = (("L1", 0.0), ("L2", 20.0), ("L3", 40.0), ("D1", 60.0), ("C1", 80.0), ("T1", 100.0),
                  ("STOP", 110.0))


def several_lenses_project() -> dict[str, Any]:
    """L1 biconvex, L2 plano-convex with a flat annulus, L3 even asphere, D1 cemented doublet, C1 rectangular
    cylindrical lens, T1 ideal thin lens, STOP aperture stop."""

    models = [biconvex("L1"), plano_convex_annulus("L2"), even_asphere("L3"), cemented_doublet("D1"),
              rectangular_cylinder("C1"), thin_lens_model("T1", "100", "10", "12"), stop_model("STOP", "8", "15")]
    roles = {"STOP": "aperture"}
    components = [source()] + [component(element_id, element_id, z, role=roles.get(element_id, "lens"))
                               for element_id, z in SEVERAL_LAYOUT]
    return project(components, models, [observation("image", 160.0)])


def unsupported_project() -> dict[str, Any]:
    """L1 biconvex (supported), Z1 Zernike singlet, TR1 toroidal singlet."""

    models = [biconvex("L1"), zernike_lens("Z1"), toroid_lens("TR1")]
    components = [source(), component("L1", "L1", 0.0), component("Z1", "Z1", 20.0), component("TR1", "TR1", 40.0)]
    return project(components, models, [observation("image", 80.0)], coatings=COATINGS)


def compound_project() -> dict[str, Any]:
    """One COMPOUND unit ``OBJ`` (at z = 0): ``L1`` meniscus (unit z 0), ``STOP`` aperture stop (z 10), ``D2`` cemented
    doublet (z 15), ``LA`` 2 x 1 rectangular array of Ø4 lenslets at a 5 mm pitch (z 30)."""

    def pose(z: str) -> dict[str, Any]:
        return {"position_mm": [0.0, 0.0, float(z)], "quaternion_wxyz": list(IDENTITY)}

    unit = {"model_id": "OBJ", "display_name": "Test objective",
            "model": {"model_kind": "COMPOUND", "model_version": "1",
                      "envelope": {"kind": "CYLINDER", "diameter_mm": "30", "z_min_mm": "-1", "z_max_mm": "34",
                                   "status": "NOMINAL"},
                      "members": [
                          {"member_id": "L1", "model_id": "OBJ-L1", "pose": pose("0")},
                          {"member_id": "STOP", "model_id": "OBJ-STOP", "pose": pose("10")},
                          {"member_id": "D2", "model_id": "OBJ-D2", "pose": pose("15")},
                          {"member_id": "LA", "model_id": "OBJ-LA", "pose": pose("30"),
                           "array": {"layout": "RECTANGULAR", "pitch_mm": ["5", "5"], "counts": [2, 1]}},
                      ]}}
    models = [unit, meniscus("OBJ-L1"), stop_model("OBJ-STOP", "6", "12"), cemented_doublet("OBJ-D2"),
              plano_convex_lenslet("OBJ-LA")]
    components = [source(), component("OBJ", "OBJ", 0.0)]
    return project(components, models, [observation("image", 80.0)])


def configured_project() -> dict[str, Any]:
    """``several_lenses_project`` with configurations ``near`` / ``far`` (L2 at z 18 / 22)."""

    document = several_lenses_project()
    document["configurations"] = [
        {"configuration_id": cid, "label": cid,
         "component_poses": [{"instance_id": "L2",
                              "nominal_pose": {"position_mm": [0.0, 0.0, z], "quaternion_wxyz": list(IDENTITY)}}]}
        for cid, z in (("near", 18.0), ("far", 22.0))]
    return document
