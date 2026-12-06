"""Hand-built lens parts, surface facts and test-method records for the DFT lane's tests (``dfx.requirements``,
``dfx.screening``, ``dfx.dft``). Pure Python: no Engine.

* ``part(...)``: a round glass element (``LensPart``) from exact decimal texts;
* ``conic_example()``: the DFM-vs-DFT example part: S1 a convex conic R0 = 50 mm, k = -3, no aspheric terms, clear
  aperture Ø36, outline Ø40, centre thickness 6, S2 plane. Over the clear aperture: sag 3.0535 mm, departure from the
  vertex-and-rim sphere 65.88 um, departure slope 28.52 um/mm, surface slope 17.79 deg at the rim, no inflection;
* ``facts(...)``: a ``SurfaceFacts`` record with chosen values;
* ``method(...)`` and ``example_methods()``: test-method records as the profile holds them (validated dicts);
* ``parse(...)``, ``spec_document(...)`` and ``SPEC``: a requirements document and a lens spec from dicts.
"""

from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import shutil
import tempfile
from typing import Any

from os_optics_kit.cad import lens_model as lm
from os_optics_kit.cad import lens_spec
from os_optics_kit.dfx import requirements as rq
from os_optics_kit.dfx.model import EXACT, Extremum, SurfaceFacts


def outline(radius: str) -> lm.Outline:
    return lm.Outline(lm.CIRCLE, (float(radius), float(radius)), (radius, radius))


def rectangle(hx: str, hy: str) -> lm.Outline:
    return lm.Outline(lm.RECTANGLE, (float(hx), float(hy)), (hx, hy))


def surface(surface_id: str, role: str, vertex_z: float, *, radius: str | None = None, conic: str | None = None,
            coefficients: tuple[str, ...] = (), clear: str | lm.Outline | None = "9", edge: str | None = None,
            cylinder_axis: str | None = None) -> lm.LensSurface:
    clear_outline = outline(clear) if isinstance(clear, str) else clear
    return lm.LensSurface(surface_id=surface_id, role=role, vertex_z_mm=vertex_z, radius_text=radius,
                          conic_text=conic, coefficients_text=coefficients, cylinder_axis=cylinder_axis,
                          clear_aperture=clear_outline, edge=None if edge is None else outline(edge))


def part(element_id: str = "L1", *, front: lm.LensSurface | None = None, back: lm.LensSurface | None = None,
         ct: str = "5", outline_radius: str = "10", material: str = "N-BK7",
         shape: lm.Outline | None = None) -> lm.LensPart:
    front = front or surface("S1", lm.FRONT, 0.0, radius="50")
    back = back or surface("S2", lm.BACK, float(ct), radius="-50")
    return lm.LensPart(element_id=element_id,
                       source=lm.PartSource(component_id=element_id, member_id=None, kind="DECLARED",
                                            model_id=element_id),
                       material=lm.Material(material), outline=shape or outline(outline_radius), front=front,
                       back=back, centre_thickness_text=ct)


def conic_example(element_id: str = "L1") -> lm.LensPart:
    """S1 convex conic R0 50, k -3, CA Ø36, outline Ø40, CT 6, S2 plane (CA Ø36)."""

    return part(element_id, front=surface("S1", lm.FRONT, 0.0, radius="50", conic="-3", clear="18"),
                back=surface("S2", lm.BACK, 6.0, clear="18"), ct="6", outline_radius="20")


def sphere_part(element_id: str = "L1", *, radius: str = "50", clear: str = "11", outline_radius: str = "12.5",
                ct: str = "5") -> lm.LensPart:
    """A plano-convex sphere (S1 R ``radius``, S2 plane)."""

    return part(element_id, front=surface("S1", lm.FRONT, 0.0, radius=radius, clear=clear),
                back=surface("S2", lm.BACK, float(ct), clear=clear), ct=ct, outline_radius=outline_radius)


def facts(*, shape: str = "CONIC", form: str = "CONVEX", slope: float = 17.79, departure: float | None = 65.9,
          departure_slope: float | None = 28.5, sag: float = 3.054, inflections: tuple[float, ...] = (),
          vertex_radius: float | None = 50.0, state: str = EXACT, radius: float = 18.0,
          slope_bound: float | None = None, reason: str | None = None,
          sag_range: float | None = None, inflection_count: tuple[int, int | None] | None = None,
          sag_range_bound: float | None = None) -> SurfaceFacts:
    def ext(value: float | None, bound: float | None = None) -> Extremum | None:
        return None if value is None else Extremum(value, radius, "RIM", bound)

    return SurfaceFacts(
        element_id="L1", surface_id="S1", domain="CLEAR", domain_radius_mm=radius, shape=shape, form=form,
        material_side=1, vertex_radius_mm=vertex_radius, sag_at_rim_mm=sag,
        max_slope_deg=Extremum(slope, radius, "RIM", slope_bound), min_concave_radius_mm=None,
        min_convex_radius_mm=ext(50.0), reference_radius_mm=None if departure is None else 54.58,
        max_abs_departure_um=ext(departure), max_abs_departure_slope_um_per_mm=ext(departure_slope),
        inflections_r_mm=inflections, state=state, reason=reason, method="hand-made",
        sag_range_mm=abs(sag) if sag_range is None else sag_range, inflection_count=inflection_count,
        sag_range_bound_mm=sag_range_bound)


def method(method_id: str, *, coverage: str = "FULL_AREAL", dedicated: bool = False,
           uncertainty: dict[str, Any] | None = None, characteristics: tuple[str, ...] = ("SURFACE_FORM",),
           **envelope: Any) -> dict[str, Any]:
    return {"method_id": method_id, "title": method_id.replace("-", " ").title(),
            "characteristics": list(characteristics), "coverage": coverage, "dedicated_tooling": dedicated,
            "envelope": envelope, "published_specs": [], "expanded_uncertainty": uncertainty,
            "source_refs": [f"src-{method_id.lower()}"], "note": None}


#: An ``applies_to`` every surface of the fixtures satisfies.
ANY_SURFACE = {"surface_shape": "PLANE|SPHERE|CONIC|EVEN_ASPHERE"}


def qualified_u(value: str = "150", unit: str = "nm", k: str = "2", basis: str = "USER_QUALIFIED", *,
                applies_to: dict[str, str] | None = ANY_SURFACE, subjects: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"value": Decimal(value), "unit": unit, "k": Decimal(k), "basis": basis,
                           "conditions": "user's own qualification on a reference asphere", "source_refs": []}
    if applies_to is not None:
        out["applies_to"] = dict(applies_to)
    if subjects is not None:
        out["subjects"] = list(subjects)
    return out


ALL_SHAPES = ["PLANE", "SPHERE", "CONIC", "EVEN_ASPHERE"]


def example_methods(*, profilometer_u: dict[str, Any] | None = None,
                    profilometer_coverage: str = "FULL_AREAL") -> list[dict[str, Any]]:
    """The four method classes of the DFM-vs-DFT example: subaperture stitching (departure <= 50 um), a non-null
    Fizeau (departure slope <= 10 um/mm; both from the VERTEX_AND_RIM sphere), a 3D profilometer (slope <= 75 deg, diameter <= 200, sag <= 45) and a CGH
    null test (dedicated tooling, no numeric envelope)."""

    return [
        method("STITCH", coverage="STITCHED_AREAL", shapes=ALL_SHAPES, max_departure_um=Decimal("50"),
               departure_reference="VERTEX_AND_RIM", max_test_diameter_mm=Decimal("200")),
        method("NON-NULL", shapes=ALL_SHAPES, max_departure_slope_um_per_mm=Decimal("10"),
               departure_reference="VERTEX_AND_RIM", max_test_diameter_mm=Decimal("100")),
        method("PROFILOMETER", coverage=profilometer_coverage, shapes=ALL_SHAPES, max_slope_deg=Decimal("75"),
               max_test_diameter_mm=Decimal("200"), max_sag_mm=Decimal("45"), uncertainty=profilometer_u),
        method("CGH", dedicated=True, shapes=["CONIC", "EVEN_ASPHERE"]),
    ]


def write_json(directory: Path, name: str, document: Any) -> Path:
    path = directory / name
    path.write_text(json.dumps(document, indent=1), encoding="utf-8")
    return path


def requirements(parts: dict[str, Any] | None = None, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    document: dict[str, Any] = {"schema": "os-optics-kit.dfx-requirements", "schema_version": 1}
    if defaults is not None:
        document["defaults"] = defaults
    if parts is not None:
        document["parts"] = parts
    return document


def parse(document: Any) -> rq.RequirementsDocument:
    """A validated requirements document from a dict (``REQUIREMENTS_INVALID`` when it is not valid)."""

    return rq.parse(json.dumps(document).encode("utf-8"), "req.json")


def spec_document(document: Any) -> lens_spec.SpecDocument:
    """A validated lens spec (``cad.lens_spec.load_spec``) from a dict."""

    directory = Path(tempfile.mkdtemp(prefix="opensci-dfx-"))
    try:
        return lens_spec.load_spec(write_json(directory, "spec.json", document))
    finally:
        shutil.rmtree(directory, ignore_errors=True)


#: A lens spec with numeric tolerances and ISO 10110 code texts (for a biconvex ``L1``: R 50 / -50).
SPEC = {"schema": "os-optics-kit.lens-spec", "schema_version": 1,
        "defaults": {"centre_thickness_tolerance": 0.1, "centering": "4/ 3'",
                     "material": {"bubbles": "1/ 3\u00d70.16"},
                     "surfaces": {"*": {"form": "3/ 2(0.5)", "imperfections": "5/ 3\u00d70.16"}}},
        "parts": {"L1": {"outline_tolerance": {"plus": 0, "minus": 0.05},
                         "surfaces": {"S1": {"radius_tolerance": {"percent": 0.2}},
                                      "S2": {"radius_tolerance": {"mm": 0.05}, "roughness": "Rq 2 nm"}}}}}
