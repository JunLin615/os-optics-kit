"""The Engine side of the lens part export: a Project's selected lens elements as ``LensPart`` records.

``read_selection(source, requested)`` reads a Project (a JSON file, or a saved run directory's ``project.json``),
lowers it with the Engine (geometry only: no source, solids reported but not refused) and resolves each requested
element ID into its glass elements:

* ``L1``: a component whose model is a ``SURFACE_SEQUENCE`` (declared, or a catalog product's simulation model);
* ``SN/L4``: member ``L4`` of the COMPOUND unit ``SN``; ``SN``: every lens member of the unit (its stops, mirrors and
  other members are left out); an array member is one part (each cell is the same glass; the cell count is noted) and a
  cell ID (``SN/LA_0_1``) selects its member;
* a sequence with several glass gaps (a cemented doublet: media ``N-BK7``, ``F2``) is one part per glass gap,
  ``SN/L4:G1``, ``SN/L4:G2`` (glass gaps numbered along +Z, air gaps skipped); its ID selects all of them, and each
  part's ``group`` lists the other glass elements cemented to it (a run of glass gaps with no air between them).

The geometry is the Engine's contract model (``SurfaceSequenceModelV1``), the exact decimal texts of the Project: each
glass gap is bounded by its two surfaces over the gap's glass outline (``gap_outline_mm``: the larger of the two surface
edges); a surface whose own edge is smaller than that outline is held flat beyond it (a flat annulus). The part frame
is the model frame shifted so that the gap's front vertex is at the origin.

An element that cannot be manufactured from the model is an ``ElementProblem`` (the other selected elements are still
exported): ``NOT_A_LENS`` (a stop, mirror, prism, source or any model without glass between two surfaces),
``THIN_LENS_HAS_NO_BODY`` (an ideal or tabulated thin lens), ``SURFACE_SHAPE_UNSUPPORTED`` (a two-variable ``sag``:
Zernike, XY polynomial, biconic, toroid, or an odd asphere or explicit flat rim),
``CLEAR_APERTURE_UNSUPPORTED`` (a shaped or off-centre clear aperture, holes),
``SURFACE_NOT_TRANSMITTING`` (a reflecting surface), ``MATERIAL_UNSUPPORTED`` (a gradient-index or birefringent
medium), ``FIELD_UNSUPPORTED`` (a surface or element field this kit does not know),
``OWN_EDGE_UNSUPPORTED`` (a rectangular own edge smaller than the outline: the Engine holds it flat along the ray from the axis, which is no manufacturable shape), ``GLASS_BODY_INVALID`` (a profile not defined over the outline,
or a thickness that is not positive somewhere, found by the Engine's solid check or by sampling the part).

``lens_fields`` holds what becomes of every field of the Engine's records. A diffractive surface is a part with its base
surface as geometry and the structure as data (``LensSurface.diffractive``).

Refusals (``WorkflowError``, before anything is written): ``PROJECT_UNREADABLE``, ``PROJECT_INVALID``,
``CONFIGURATION_REQUIRED`` / ``CONFIGURATION_UNKNOWN``, ``CATALOG_UNAVAILABLE``, ``ELEMENT_NOT_FOUND`` (an ID naming
nothing in the Project; the lens IDs are listed), ``ELEMENT_ID_AMBIGUOUS`` (a selected ID that two elements share, such
as a component named ``D1:G1`` next to the cemented ``D1``) and ``BAD_ARGUMENT`` (no ID given).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from . import lens_fields
from .lens_model import (
    BACK, CIRCLE, FRONT, RECTANGLE, BodyFace, Coating, Diffractive, ElementProblem, GlassBody, LensPart, LensSurface, Material,
    Omission, Outline, PartSource, decimal_text,
)

#: The file a saved run directory keeps its Project in (``os_optics.local.PROJECT_FILE``).
RUN_PROJECT_FILE = "project.json"
#: Media that are not glass (``RESERVED_MEDIA`` of the contract).
NON_GLASS_MEDIA = frozenset({"AIR", "VACUUM"})
THIN_LENS_KINDS = frozenset({"IDEAL_THIN_LENS", "TABULATED_THIN_LENS"})
#: Engine solid-check codes that concern one element's own glass (not its placement against others).
GLASS_SOLID_CODES = frozenset({"SAG_DOMAIN_INSIDE_OUTLINE", "SURFACES_INTERSECT"})
#: Samples per half width (and rings) of the part check (``_body_problem``).
CHECK_SAMPLES = 24


@dataclass(frozen=True)
class Selection:
    """The resolved selection: ``parts`` (every exportable glass element, in selection order, no duplicates),
    ``problems`` (every selected element or glass element that cannot be exported), ``selected`` (per requested ID:
    ``{"requested", "element_ids"}``), ``lens_ids`` (every spelling of a lens element of the Project: components, units,
    ``UNIT/MEMBER`` and ``:Gn`` IDs), ``project`` (``{"name", "sha256", "catalog_version", "configuration"}``) and
    ``solids``: the Engine's optical-solid report of the lowered Project (``OpticalSolidsReport.as_dict()``; ``None``
    when the lowering states none), ``bodies``: every placed glass body of the Project, selected or not, ``mirrors``:
    every placed reflecting surface with the substrate behind it, and ``other_solids``: the IDs of the other optical
    bodies (prisms, stops, plates without a surface sequence, mirrors with a surface the parts do not describe), and
    ``part_ids``: the part ID of every glass element, selected or not (``None``: it is no exportable part)."""

    parts: tuple[LensPart, ...]
    problems: tuple[ElementProblem, ...]
    selected: tuple[dict, ...]
    lens_ids: frozenset[str]
    project: dict = field(default_factory=dict)
    solids: dict | None = None
    bodies: tuple[GlassBody, ...] = ()
    mirrors: tuple[GlassBody, ...] = ()
    other_solids: tuple[str, ...] = ()
    part_ids: dict[str, str | None] = field(default_factory=dict)

    @property
    def element_ids(self) -> frozenset[str]:
        """The glass elements of ``parts`` and the elements of ``problems``."""

        return frozenset(p.element_id for p in self.parts) | frozenset(p.element_id for p in self.problems)


# --------------------------------------------------------------------------------------------- reading

def _read_source(source: Path) -> tuple[dict, str, str | None]:
    """The Project document, its name (no directories above the file or run) and the sha256 of its bytes."""

    path = Path(source)
    wc.refuse_unreadable(path)  # a closed Project or run is READ_DENIED
    if path.is_dir():
        file = path / RUN_PROJECT_FILE
        if not file.is_file():
            raise wc.WorkflowError("PROJECT_UNREADABLE", f"{path.name}: a directory that holds no {RUN_PROJECT_FILE} "
                                   "(give a Project file or a saved run directory)", source=path.name)
        name = f"{path.name}/{RUN_PROJECT_FILE}"
    else:
        file, name = path, path.name
    try:
        data = file.read_bytes()
    except OSError as exc:
        raise wc.denied_read(exc) or wc.WorkflowError("PROJECT_UNREADABLE", f"{name}: {exc.strerror or exc}",
                                                      source=name) from None
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise wc.WorkflowError("PROJECT_UNREADABLE", f"{name} is not a JSON Project: {exc}", source=name) from None
    if not isinstance(document, dict):
        raise wc.WorkflowError("PROJECT_UNREADABLE", f"{name} is not a JSON Project object", source=name)
    return document, name, hashlib.sha256(data).hexdigest()


def _configured(document: dict, configuration: str | None) -> dict:
    """``wc.configured``, with the Engine's refusal of the Project as ``PROJECT_INVALID``."""
    from os_optics.local import LocalRunError

    try:
        return wc.configured(document, configuration)
    except LocalRunError as exc:
        raise wc.WorkflowError("PROJECT_INVALID", f"the Engine refuses the Project: {exc}",
                               problems=_problems(exc)) from None
    except (ValueError, TypeError) as exc:
        raise wc.WorkflowError("PROJECT_INVALID", f"the Engine refuses the Project: {str(exc).splitlines()[0]}") from None


def _problems(exc: Any) -> list[dict]:
    out = []
    for problem in list(getattr(exc, "problems", ()))[:10]:
        code = getattr(problem.code, "value", problem.code)
        out.append({"code": str(code), "message": problem.message,
                    **({"location": problem.location} if getattr(problem, "location", None) else {})})
    return out


def _catalog_failure(exc: Any) -> bool:
    return any(str(getattr(p.code, "value", p.code)).startswith("CATALOG_") for p in getattr(exc, "problems", ()))


def _lower(document: dict, catalog: Path | None) -> tuple[Any, Any, Any]:
    """``(project, lowered, catalog)``: the Engine's Project, its lowering and the catalog its catalog parts use
    (``None`` without catalog parts)."""

    from os_optics.local import LocalRunError, load_project, load_public_catalog, lower_project

    try:
        project = load_project(document)
    except LocalRunError as exc:
        raise wc.WorkflowError("PROJECT_INVALID", f"the Engine refuses the Project: {exc}",
                               problems=_problems(exc)) from None
    catalog_doc = None
    if catalog is not None:
        try:
            catalog_doc = load_public_catalog(Path(catalog))
        except LocalRunError as exc:
            raise wc.WorkflowError("CATALOG_UNAVAILABLE", f"the catalog {Path(catalog).name} could not be read: {exc}",
                                   problems=_problems(exc)) from None
    try:
        lowered = lower_project(project, catalog_doc, check_solids=False, require_source=False,
                                require_pattern_files=False)
    except LocalRunError as exc:
        if _catalog_failure(exc):
            raise wc.WorkflowError("CATALOG_UNAVAILABLE", f"the Project's catalog parts need the public catalog: {exc}. "
                                   "Give --catalog FILE, or sync the catalog", problems=_problems(exc)) from None
        raise wc.WorkflowError("PROJECT_INVALID", f"the Engine refuses the Project: {exc}",
                               problems=_problems(exc)) from None
    if lowered.catalog_version is not None and catalog_doc is None:
        try:
            catalog_doc = load_public_catalog(None, catalog_version=lowered.catalog_version)
        except LocalRunError as exc:
            raise wc.WorkflowError("CATALOG_UNAVAILABLE", f"the catalog release {lowered.catalog_version} could not be "
                                   f"read: {exc}", problems=_problems(exc)) from None
    return project, lowered, catalog_doc


# --------------------------------------------------------------------------------------------- the element index

def _value(item: Any) -> Any:
    return getattr(item, "value", item)


@dataclass
class _Element:
    """A selectable element: a component or a compound member, its compiled body and contract model."""

    element_id: str
    component: dict
    member_id: str | None
    body: Any = None            # the CompiledElement (a member: the first cell of an array)
    model: Any = None           # the contract model (SurfaceSequenceModelV1, ...)
    model_kind: str | None = None
    model_id: str | None = None
    cells: int = 1
    array: Any = None
    member: Any = None          # the compound member record
    glass: list[tuple[str, int]] = field(default_factory=list)  # (glass element id, gap index)

    @property
    def kind(self) -> str:
        if self.glass:
            return "LENS"
        if self.model_kind in THIN_LENS_KINDS:
            return "THIN_LENS"
        return "OTHER"


class _Index:
    def __init__(self, document: dict, project: Any, lowered: Any, catalog: Any) -> None:
        self.document = document
        self.project = project
        self.lowered = lowered
        self.catalog = catalog
        self.elements: dict[str, _Element] = {}
        self.units: dict[str, list[str]] = {}       # unit id -> its member element ids
        self.cells: dict[str, str] = {}             # UNIT/cell id -> UNIT/member id
        self.glass: dict[str, tuple[_Element, int]] = {}
        self.ambiguous: set[str] = set()            # IDs two elements would share (a component named ``D1:G1``)
        components: dict[str, dict] = {str(c.get("instance_id")): c for c in document.get("components") or []
                                       if isinstance(c, dict)}
        compiled = {e.instance_id: e for e in lowered.elements}
        for instance_id, component in components.items():
            element = compiled.get(instance_id)
            if element is None:  # a source or any component the lowering does not make an optical body of
                self._add(_Element(instance_id, component, None))
            elif element.is_compound:
                self._add_unit(instance_id, component, element)
            else:
                self._add(_Element(instance_id, component, None, element, element.model,
                                   _value(getattr(element.model, "model_kind", None)), component.get("optical_model_id")))

    def _add(self, element: _Element) -> None:
        own = element.element_id
        if (own in self.elements and self.elements[own] is not element) or (own in self.glass
                                                                            and self.glass[own][0] is not element):
            self.ambiguous.add(own)
        self.elements[element.element_id] = element
        model = element.model
        if element.model_kind != "SURFACE_SEQUENCE" or model is None:
            return
        gaps = [k for k, medium in enumerate(model.media) if medium not in NON_GLASS_MEDIA]
        if len(gaps) == 1:
            element.glass = [(element.element_id, gaps[0])]
        else:
            element.glass = [(f"{element.element_id}:G{n}", k) for n, k in enumerate(gaps, start=1)]
        for glass_id, k in element.glass:
            other = self.elements.get(glass_id)
            if (glass_id in self.glass and self.glass[glass_id][0] is not element) or (other is not None
                                                                                       and other is not element):
                self.ambiguous.add(glass_id)
            self.glass[glass_id] = (element, k)

    def _add_unit(self, unit_id: str, component: dict, element: Any) -> None:
        bodies = {b.identity.member_id: b for b in element.bodies()}
        members = getattr(element.model, "members", None) or ()
        ids: list[str] = []
        if members:  # a declared COMPOUND unit: one element per member, an array as its first cell
            for member in members:
                cells = member.cell_ids()
                body = bodies.get(cells[0])
                element_id = f"{unit_id}/{member.member_id}"
                for cell in cells:
                    if cell != member.member_id:
                        self.cells[f"{unit_id}/{cell}"] = element_id
                model = None if body is None else body.model
                self._add(_Element(element_id, component, member.member_id, body, model,
                                   None if model is None else _value(model.model_kind), member.model_id,
                                   len(cells), member.array, member))
                ids.append(element_id)
        else:  # a catalog unit of joined bodies
            for member_id, body in bodies.items():
                element_id = f"{unit_id}/{member_id}"
                self._add(_Element(element_id, component, member_id, body, body.model,
                                   _value(getattr(body.model, "model_kind", None)), body.identity.optical_model_id))
                ids.append(element_id)
        self.units[unit_id] = ids
        self.elements[unit_id] = _Element(unit_id, component, None, element, element.model, "COMPOUND",
                                          component.get("optical_model_id"))

    def lens_ids(self) -> frozenset[str]:
        ids: set[str] = set(self.glass)
        for element in self.elements.values():
            if element.kind == "LENS":
                ids.add(element.element_id)
        for unit_id, members in self.units.items():
            if any(self.elements[m].kind == "LENS" for m in members):
                ids.add(unit_id)
        return frozenset(ids)

    def expand(self, requested: str) -> list[str] | None:
        """The element IDs ``requested`` stands for (glass IDs, or element IDs that are not lenses), ``None`` when it
        names nothing."""

        if requested in self.glass:
            return [requested]
        requested = self.cells.get(requested, requested)
        if requested in self.units:
            members = [self.elements[m] for m in self.units[requested]]
            lenses = [m for m in members if m.kind in ("LENS", "THIN_LENS")]
            if not lenses:
                return [requested]
            return [gid for m in lenses for gid in ([g for g, _ in m.glass] or [m.element_id])]
        element = self.elements.get(requested)
        if element is None:
            return None
        return [gid for gid, _ in element.glass] or [requested]


# --------------------------------------------------------------------------------------------- parts

def _outline(round_: bool, hx: Decimal, hy: Decimal) -> Outline:
    if round_:
        return Outline(CIRCLE, (float(hx), float(hx)), (decimal_text(hx), decimal_text(hx)))
    return Outline(RECTANGLE, (float(hx), float(hy)), (decimal_text(hx), decimal_text(hy)))


def _clear(surface: Any) -> Outline:
    if surface.clear_radius_mm is not None:
        r = Decimal(surface.clear_radius_mm)
        return _outline(True, r, r)
    hx, hy = (Decimal(v) for v in surface.clear_half_widths_mm)
    return _outline(False, hx, hy)


def _own_edge(surface: Any, outline: tuple[Decimal, Decimal]) -> Outline | None:
    """The surface's own edge when it lies inside the part outline on some axis (else it reaches the outline)."""

    if surface.edge_radius_mm is not None:
        r = Decimal(surface.edge_radius_mm)
        return _outline(True, r, r) if r < outline[0] or r < outline[1] else None
    if surface.edge_half_widths_mm is not None:
        hx, hy = (Decimal(v) for v in surface.edge_half_widths_mm)
        return _outline(False, hx, hy) if hx < outline[0] or hy < outline[1] else None
    return None


def _diffractive(surface: Any) -> Diffractive | None:
    phase = getattr(surface, "diffractive", None)
    if phase is None:
        return None
    relief = phase.relief

    def text(value: Any) -> str | None:
        return None if value is None else decimal_text(value)

    return Diffractive(
        decimal_text(phase.normalization_radius_mm), tuple(decimal_text(a) for a in phase.coefficients_rad), phase.order,
        **({} if relief is None else {
            "depth_um_text": text(relief.depth_um), "design_wavelength_nm_text": text(relief.design_wavelength_nm),
            "blaze_order": relief.blaze_order, "levels": relief.levels}),
        ideal_efficiency=bool(phase.ideal_efficiency))


#: What a dispersion record says beside the law itself: where a table comes from, how well it holds and at which temperatures.
_LAW_NOTES = ("origin", "measurement", "max_interpolation_error", "temperature_k_range")
#: Paired lists of a law whose order means nothing (the terms of a sum).
_LAW_TERMS = {"SELLMEIER": ("b", "c_um2"), "POWER_SERIES": ("exponents", "coefficients"),
              "TEMPERATURE_SELLMEIER": ("s_coefficients", "pole_coefficients_um")}


def _index_law(record: Any) -> str:
    """The refractive index a material record states, as one canonical text: its dispersion law and, for a law that is not on
    vacuum wavelengths and absolute, the reference air. Numbers written differently (``1.50``, ``1.5``), the order of a sum's
    terms, the names, sources, valid band, loss and thermal data leave it as it is."""

    def plain(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: plain(item) for key, item in sorted(value.items())}
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        try:
            return decimal_text(value) if isinstance(value, (str, int)) and Decimal(value).is_finite() else value
        except ArithmeticError:
            return value

    law = {key: plain(value) for key, value in record.dispersion.model_dump(mode="json", exclude_none=True).items() if key not in _LAW_NOTES}
    if names := _LAW_TERMS.get(law.get("kind", "")):
        law["terms"] = sorted(zip(*(law.pop(name) for name in names)))
    reference = getattr(record, "index_reference", None)
    if reference is not None and (reference.air_wavelength or reference.relative_to_air):
        law["reference"] = [reference.air_wavelength, reference.relative_to_air,
                            plain(reference.reference_air.model_dump(mode="json"))]
    return json.dumps(law, sort_keys=True, separators=(",", ":"))


#: What a coating record says beside its performance: its id, names, sources and how each value was stated.
_COATING_NOTES = frozenset({"coating_id", "display_name", "basis", "status"})


def _coating_record(record: Any) -> str:
    """The performance a coating record states, as one canonical text: its kind, R / T bands, spectrum or angle-resolved
    table, phase, group delay bound and the angles of incidence they hold for. Numbers written differently (``0.50``,
    ``0.5``), the names, the basis text and the status of each value leave it as it is."""

    def plain(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: plain(item) for key, item in sorted(value.items()) if key not in _COATING_NOTES}
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        try:
            return decimal_text(value) if isinstance(value, (str, int)) and not isinstance(value, bool) and Decimal(value).is_finite() else value
        except ArithmeticError:
            return value

    return json.dumps(plain(record.model_dump(mode="json", exclude_none=True)), sort_keys=True, separators=(",", ":"))


def _nonzero(value: Any) -> str | None:
    return None if value is None or Decimal(value) == 0 else decimal_text(value)


def solid_gaps(report: Mapping[str, Any]) -> dict[tuple[str, str | None, str, str], dict]:
    """Index each reported gap by its placed component, member and ordered surface pair."""

    return {(str(body["instance_id"]), body.get("member_id"), gap["from_surface"], gap["to_surface"]): gap
            for body in report.get("elements") or () for gap in body.get("gaps") or ()}


def _unsupported_profile(surface: Any) -> str | None:
    for name in ("odd_aspheric_coefficients", "rim_finish"):
        if getattr(surface, name, None) is not None:
            return name
    return None


def _shape_problem(surface: Any, outline: tuple[Decimal, Decimal]) -> str | None:
    """The code of a surface whose shape ``LensSurface`` does not describe."""

    if lens_fields.unknown("surface", surface):
        return "FIELD_UNSUPPORTED"
    if surface.sag is not None or _unsupported_profile(surface):
        return "SURFACE_SHAPE_UNSUPPORTED"
    if surface.holes:
        return "CLEAR_APERTURE_UNSUPPORTED"
    own = surface.edge_half_widths_mm
    if own is not None and any(Decimal(a) < b for a, b in zip(own, outline)):
        return "OWN_EDGE_UNSUPPORTED"
    return None


class _Builder:
    """Parts and problems of glass elements, from the index's contract models."""

    def __init__(self, index: _Index) -> None:
        self.index = index
        project = index.project
        self.materials = {m.material_id: m for m in project.model_materials or ()}
        self.coatings = {c.coating_id: c for c in project.model_coatings or ()}
        self.models = {m.model_id: m for m in project.optical_models or ()}
        report = getattr(index.lowered, "solids", None)
        payload: dict = report.as_dict() if report is not None else {}
        self.solid_gaps = solid_gaps(payload)
        self.solid_findings: dict[tuple[str, str | None], list[dict]] = {}
        for issue in payload.get("issues") or []:
            if issue.get("code") in GLASS_SOLID_CODES and issue.get("severity") == "ERROR":
                key = (str(issue.get("instance_id")), issue.get("member_id"))
                self.solid_findings.setdefault(key, []).append(issue)

    # ----------------------------------------------------------------------------- records

    def coating(self, element: _Element, coating_id: str | None) -> Coating | None:
        if coating_id is None:
            return None
        record = self.coatings.get(coating_id) if not self._catalog(element) else None
        if record is None and self.index.catalog is not None and self._catalog(element):
            record = self.index.catalog.coating(coating_id)
        if record is None:
            return Coating(coating_id)
        angles = record.valid_aoi_deg
        return Coating(coating_id, None if record.kind is None else str(_value(record.kind)), record.display_name,
                       (decimal_text(angles.min_deg), decimal_text(angles.max_deg)), str(_value(record.aoi_reference)),
                       record=_coating_record(record))

    def material(self, element: _Element, material_id: str) -> Material:
        if self._catalog(element):
            record = None if self.index.catalog is None else self.index.catalog.material(material_id)
            if record is None:
                return Material(material_id)
            identity = getattr(record, "identity", None)
            return Material(material_id, record.display_name, getattr(identity, "manufacturer", None),
                            gradient=False, birefringent=getattr(record, "birefringence", None) is not None,
                            index_law=_index_law(record))
        record = self.materials.get(material_id)
        if record is None:
            return Material(material_id)
        declared = self.models.get(element.model_id or "")
        axes = {getattr(a, "material_id", None) for a in getattr(declared, "optic_axes", None) or ()}
        return Material(material_id, record.display_name, None,
                        gradient=record.gradient is not None or record.axial_gradient is not None,
                        birefringent=record.birefringence is not None or material_id in axes,
                        index_law=_index_law(record))

    def _catalog(self, element: _Element) -> bool:
        identity = getattr(element.body, "identity", None)
        return bool(getattr(identity, "is_catalog", False))

    def source(self, element: _Element) -> PartSource:
        component = element.component
        custom: dict = component.get("custom_part") or {}
        product: dict = component.get("product") or {}
        identity = getattr(element.body, "identity", None)
        catalog = self._catalog(element)
        catalog_version = None
        if catalog:
            catalog_version = product.get("catalog_version") or getattr(self.index.catalog, "catalog_version", None)
        return PartSource(
            component_id=str(component.get("instance_id")), member_id=element.member_id,
            kind="CATALOG" if catalog else "DECLARED",
            model_id=None if catalog else element.model_id,
            optical_sku=getattr(identity, "optical_sku", None) if catalog else None,
            display_name=getattr(identity, "label", None),
            custom_part_key=custom.get("custom_part_key"), description=custom.get("description"),
            catalog_version=catalog_version)

    def notes(self, element: _Element) -> tuple[str, ...]:
        notes: list[str] = []
        if element.array is not None:
            nx, ny = element.array.counts
            px, py = (decimal_text(v) for v in element.array.pitch_mm)
            notes.append(f"array member: {element.cells} cells ({nx} x {ny}, {_value(element.array.layout)}, pitch "
                         f"{px} x {py} mm); the part is one cell")
        if self._catalog(element) and self.index.catalog is not None:
            sku = getattr(element.body.identity, "optical_sku", None)
            product = self.index.catalog.get(sku) if sku else None
            for notice in getattr(product, "notices", None) or ():
                notes.append(f"catalog notice: {notice}")
        return tuple(notes)

    def omissions(self, element: _Element, k: int) -> tuple[Omission, ...]:
        """What the Project states of the glass element and an export leaves out (``lens_fields``)."""

        instance = str(element.component.get("instance_id"))
        material_id = element.model.media[k]
        material = (self.index.catalog.material(material_id) if self._catalog(element) and self.index.catalog is not None
                    else self.materials.get(material_id))
        model = self.models.get(element.model_id or "")
        unit = self.index.elements.get(instance) if element.member is not None else None
        records = [("surface", s.surface_id, s) for s in element.model.surfaces[k:k + 2]]
        records += [("sequence", element.element_id, element.model), ("material", material_id, material),
                    ("model", element.model_id or "", model), ("member", element.element_id, element.member),
                    ("unit", instance, None if unit is None else unit.model),
                    ("component", instance, next((c for c in self.index.project.components
                                                  if c.instance_id == instance), None))]
        return tuple(o for scope, where, record in records if record is not None
                     for o in lens_fields.omissions(scope, where, record)
                     if not (o.field == "design_geometry"
                             and lens_fields.is_outline(record.design_geometry, element.model)))

    # ----------------------------------------------------------------------------- one glass element

    def build(self, glass_id: str) -> LensPart | ElementProblem:
        part = self.geometry(glass_id)
        if isinstance(part, ElementProblem):
            return part
        element, k = self.index.glass[glass_id]
        invalid = self._body_problem(part, element, element.model.surfaces[k], element.model.surfaces[k + 1])
        return part if invalid is None else replace(invalid, part=part)

    def geometry(self, glass_id: str) -> LensPart | ElementProblem:
        """The part as the Project states it, before the check that its glass is a valid body."""

        element, k = self.index.glass[glass_id]
        model = element.model
        front, back = model.surfaces[k], model.surfaces[k + 1]
        problem = self._unsupported(glass_id, element, k, front, back)
        if problem is not None:
            return problem
        outline_dec = model.gap_outline_mm(k)
        outline = _outline(model.edge_radius_mm is not None, *outline_dec)
        origin = Decimal(front.vertex_z_mm)
        surfaces = [self._surface(element, s, role, origin, outline_dec) for s, role in ((front, FRONT), (back, BACK))]
        group = self._group(element, k)
        return LensPart(
            element_id=glass_id, source=self.source(element), material=self.material(element, model.media[k]),
            outline=outline, front=surfaces[0], back=surfaces[1],
            centre_thickness_text=decimal_text(Decimal(back.vertex_z_mm) - origin), model_vertex_z_mm=float(origin),
            glass_index=None if len(element.glass) == 1 else [g for g, _ in element.glass].index(glass_id) + 1,
            group=group, notes=self.notes(element), omissions=self.omissions(element, k))

    def _surface(self, element: _Element, s: Any, role: str, origin: Decimal,
                 outline: tuple[Decimal, Decimal]) -> LensSurface:
        return LensSurface(
            surface_id=s.surface_id, role=role, vertex_z_mm=float(Decimal(s.vertex_z_mm) - origin),
            radius_text=None if s.radius_mm is None else decimal_text(s.radius_mm), conic_text=_nonzero(s.conic),
            coefficients_text=tuple(decimal_text(a) for a in s.aspheric_coefficients or ()),
            linear_text=_nonzero(s.linear_sag_coefficient),
            cylinder_axis=None if s.cylinder_axis is None else str(_value(s.cylinder_axis)),
            clear_aperture=_clear(s), edge=_own_edge(s, outline), coating=self.coating(element, s.coating_id),
            diffractive=_diffractive(s))

    def _group(self, element: _Element, k: int) -> tuple[str, ...]:
        media = element.model.media
        lo = k
        while lo > 0 and media[lo - 1] not in NON_GLASS_MEDIA:
            lo -= 1
        hi = k
        while hi + 1 < len(media) and media[hi + 1] not in NON_GLASS_MEDIA:
            hi += 1
        return tuple(gid for gid, gap in element.glass if lo <= gap <= hi and gap != k)

    def _unsupported(self, glass_id: str, element: _Element, k: int, front: Any, back: Any) -> ElementProblem | None:
        phases = [(s.surface_id, getattr(s, "diffractive", None)) for s in (front, back)]
        for scope, where, record in (
                *(("surface", s.surface_id, s) for s in (front, back)), ("sequence", None, element.model),
                *(("diffractive", sid, phase) for sid, phase in phases),
                *(("relief", sid, getattr(phase, "relief", None)) for sid, phase in phases)):
            for name in lens_fields.unknown(scope, record):
                return ElementProblem(glass_id, "FIELD_UNSUPPORTED", f"{where or glass_id} states {name}, which this "
                                      "os-optics-kit does not know: it may change the part. Update os-optics-kit", where,
                                      {"field": name})
        for s in (front, back):
            sid = s.surface_id
            field = _unsupported_profile(s)
            if field:
                return ElementProblem(glass_id, "SURFACE_SHAPE_UNSUPPORTED",
                                      f"surface {sid} states {field}, which the CAD profile cannot represent",
                                      sid, {"field": field})
            if s.sag is not None:
                shape = str(_value(s.sag.kind))
                return ElementProblem(glass_id, "SURFACE_SHAPE_UNSUPPORTED", f"surface {sid} is a {shape} sag surface: "
                                      "the export writes planes, spheres, conics, even aspheres, axicon terms and "
                                      "cylinders only", sid, {"shape": shape})
            centre = s.aperture_center_mm
            off_centre = centre is not None and any(Decimal(v) != 0 for v in centre)
            if s.clear_shape is not None or s.holes or off_centre:
                what = ("a shaped clear aperture" if s.clear_shape is not None else "holes" if s.holes
                        else "an off-centre clear aperture")
                return ElementProblem(glass_id, "CLEAR_APERTURE_UNSUPPORTED", f"surface {sid} has {what}: the export "
                                      "draws a round or rectangular clear aperture centred on the axis only", sid)
            traced = str(_value(s.traced))
            if traced != "TRANSMITTED":
                return ElementProblem(glass_id, "SURFACE_NOT_TRANSMITTING", f"surface {sid} is traced {traced}: a "
                                      "reflecting surface is a mirror, not a lens surface", sid, {"traced": traced})
            if s.edge_half_widths_mm is not None:
                hx, hy = (Decimal(v) for v in s.edge_half_widths_mm)
                ox, oy = element.model.gap_outline_mm(k)
                if hx < ox or hy < oy:
                    return ElementProblem(glass_id, "OWN_EDGE_UNSUPPORTED", f"surface {sid} has a rectangular own edge "
                                          "inside the part outline: the Engine holds it flat along the ray from the "
                                          "axis, which is no manufacturable shape", sid)
        material = self.material(element, element.model.media[k])
        if material.gradient or material.birefringent:
            what = "a gradient-index" if material.gradient else "a birefringent"
            return ElementProblem(glass_id, "MATERIAL_UNSUPPORTED", f"the medium {material.material_id} is {what} "
                                  "material: the export states a homogeneous isotropic glass only", None,
                                  {"material_id": material.material_id})
        return None

    def _body_problem(self, part: LensPart, element: _Element, front: Any, back: Any) -> ElementProblem | None:
        ids = {front.surface_id, back.surface_id}
        key = (str(element.component.get("instance_id")), getattr(element.body.identity, "member_id", None))
        for issue in self.solid_findings.get(key, []):
            if issue.get("surface_id") in ids and issue.get("other_surface_id") in (None, *ids):
                # A positive finite-body thickness and a rejected profile comparison can coexist.
                # Preserve both at the original subject, even on Engines with no comparison breakdown.
                details = {"engine_code": issue.get("code"), "engine_finding": issue}
                gap = self.solid_gaps.get((*key, front.surface_id, back.surface_id))
                if gap is not None:
                    details["engine_gap"] = gap
                return ElementProblem(part.element_id, "GLASS_BODY_INVALID", f"the Engine's solid check: "
                                      f"{issue.get('message')}", issue.get("surface_id"), details)
        hx, hy = part.outline.half_widths
        if part.outline.shape == CIRCLE:
            points = [(r * hx / CHECK_SAMPLES * math.cos(a), r * hx / CHECK_SAMPLES * math.sin(a))
                      for r in range(CHECK_SAMPLES + 1) for a in (0.0, math.pi / 4, math.pi / 2, 3 * math.pi / 4)]
        else:
            points = [(i * hx / CHECK_SAMPLES, j * hy / CHECK_SAMPLES)
                      for i in range(-CHECK_SAMPLES, CHECK_SAMPLES + 1) for j in range(-CHECK_SAMPLES, CHECK_SAMPLES + 1)]
        for x, y in points:
            t = part.thickness_at(x, y)
            if t is None:
                return ElementProblem(part.element_id, "GLASS_BODY_INVALID", f"a surface profile is not defined at "
                                      f"({x:.4g}, {y:.4g}) mm inside the outline", None,
                                      {"position_mm": [round(x, 6), round(y, 6)]})
            if t <= 0.0:
                return ElementProblem(part.element_id, "GLASS_BODY_INVALID", f"the glass is {t:.4g} mm thick at "
                                      f"({x:.4g}, {y:.4g}) mm: the surfaces meet or cross inside the outline", None,
                                      {"position_mm": [round(x, 6), round(y, 6)], "thickness_mm": round(t, 6)})
        return None

    def problem(self, element_id: str) -> ElementProblem:
        """The problem of a selected element that has no glass element."""

        element = self.index.elements[element_id]
        if element.kind == "THIN_LENS":
            return ElementProblem(element_id, "THIN_LENS_HAS_NO_BODY", f"{element_id} is an {element.model_kind} "
                                  "model: a focal length without surfaces or thickness, so there is no glass body to "
                                  "export", None, {"model_kind": element.model_kind})
        if element.model_kind == "COMPOUND":
            message = f"{element_id} is a unit without lens members"
        elif element.model_kind == "SURFACE_SEQUENCE":
            message = f"{element_id} has no glass between two surfaces (a mirror or a surface in air)"
        elif element.model_kind is None:
            role = element.component.get("optical_role")
            message = f"{element_id} is a {role or 'component'} without an optical body"
        else:
            message = f"{element_id} is not a lens: its model is {element.model_kind}"
        return ElementProblem(element_id, "NOT_A_LENS", message, None,
                              {"model_kind": element.model_kind, "optical_role": element.component.get("optical_role")})


    # ----------------------------------------------------------------------------- placed bodies

    def part_ids(self) -> dict[str, str | None]:
        """The part ID of every glass element of the Project (``Selection.part_ids``)."""

        found = {glass_id: self.geometry(glass_id) for glass_id in self.index.glass if glass_id not in self.index.ambiguous}
        return {glass_id: part.part_id if isinstance(part, LensPart) else None for glass_id, part in found.items()}

    def bodies(self) -> tuple[tuple[GlassBody, ...], tuple[GlassBody, ...], tuple[str, ...]]:
        """Every glass body and every mirror where the Project places it, array cells included, and the IDs of the other
        optical bodies (``Selection``)."""

        from os_optics.optical_solids import placed_elements
        from os_optics.optical_solids.bodies import body_of

        poses = {c.instance_id: c.nominal_pose for c in self.index.project.components}
        placed, _units = placed_elements(self.index.lowered.elements, poses)
        glass: list[GlassBody] = []
        mirrors: list[GlassBody] = []
        others: dict[str, None] = {}
        faces: dict[str, list[Any]] = {}  # per element: the runs of glass sections, or the mirror's one
        for item in placed:
            instance = str(item.instance_id or item.element.instance_id)
            own = instance if item.member_id is None else f"{instance}/{item.member_id}"
            element = self.index.elements.get(self.index.cells.get(own, own))
            if element is None:
                continue
            if element.element_id not in faces and element.glass:
                faces[element.element_id] = self._runs(element)
            elif element.element_id not in faces:
                solid = body_of(item.element, member_id=item.member_id, design_geometry=item.design_geometry,
                                instance_id=instance)
                faces[element.element_id] = self._mirror(element, solid)
                if not faces[element.element_id] and solid.pieces:
                    others[element.element_id] = None
            x, y, z = (float(v) for v in item.position_mm)
            qw, qx, qy, qz = (float(v) for v in item.quaternion_wxyz)
            (glass if element.glass else mirrors).extend(
                GlassBody(element.element_id, instance, item.member_id, run[0][0], run[-1][1], (x, y, z),
                          (qw, qx, qy, qz), element.array, run if len(run) > 1 else ()) for run in faces[element.element_id])
        return tuple(glass), tuple(mirrors), tuple(others)

    def _face(self, element: _Element, surface: Any, outline: tuple[Decimal, Decimal], role: str) -> BodyFace:
        """A face by its shape alone: what its glass or coating is does not matter here."""

        vertex, shape = Decimal(surface.vertex_z_mm), _outline(element.model.edge_radius_mm is not None, *outline)
        problem = _shape_problem(surface, outline)
        if problem is not None:
            return BodyFace(surface.surface_id, vertex, shape, problem=problem)
        return BodyFace(surface.surface_id, vertex, shape, self._surface(element, surface, role, vertex, outline))

    def _runs(self, element: _Element) -> list[tuple[tuple[BodyFace, BodyFace], ...]]:
        """Each run of glass gaps with no air between them, as the faces of every stretch of it that has one outline."""

        runs: list[list[list[int]]] = []
        for _, k in element.glass:
            if not runs or runs[-1][-1][-1] != k - 1:
                runs.append([[k]])
            elif element.model.gap_outline_mm(k) == element.model.gap_outline_mm(k - 1):
                runs[-1][-1].append(k)
            else:
                runs[-1].append([k])
        surfaces, outline = element.model.surfaces, element.model.gap_outline_mm
        return [tuple((self._face(element, surfaces[gaps[0]], outline(gaps[0]), FRONT),
                       self._face(element, surfaces[gaps[-1] + 1], outline(gaps[-1]), BACK)) for gaps in run)
                for run in runs]

    def _mirror(self, element: _Element, solid: Any) -> list[tuple[tuple[BodyFace, BodyFace], ...]]:
        """The reflecting surface of a mirror and the far face of its substrate (twice the surface when the Project states
        no substrate); nothing for any other element, or for a surface the parts do not describe."""

        model = element.model
        if element.model_kind != "SURFACE_SEQUENCE" or len(model.surfaces) != 1 or \
                str(_value(model.surfaces[0].traced)) != "REFLECTED":
            return []
        round_ = model.edge_radius_mm is not None
        hx, hy = (model.edge_radius_mm,) * 2 if round_ else model.edge_half_widths_mm
        outline = Decimal(hx), Decimal(hy)
        face = self._face(element, model.surfaces[0], outline, BACK)
        if face.surface is None:
            return []
        far = getattr(solid.pieces[0], "front", None)  # the light meets the reflecting surface from +Z
        if far is None:
            return [((face, face),)]
        vertex = Decimal(repr(float(far.vertex_z)))
        plane = LensSurface(far.surface_id, FRONT, 0.0)
        return [((BodyFace(far.surface_id, vertex, face.outline, plane), face),)]


# --------------------------------------------------------------------------------------------- entry point

def read_selection(source: Path, requested: Sequence[str], *, configuration: str | None = None,
                   catalog: Path | None = None, all_lenses: bool = False,
                   document: dict | None = None) -> Selection:
    """The parts and problems of the ``requested`` element IDs of the Project ``source`` (a Project JSON file or a saved
    run directory), in its ``configuration`` (required when the Project declares configurations); ``catalog``: a public
    catalog file for its catalog parts (default: the release they pin, from the local catalog store).

    ``all_lenses``: with no ``requested`` ID, select every lens of the Project (each lens or thin-lens component and
    each unit with such members, in the Project's component order: a thin lens becomes a ``THIN_LENS_HAS_NO_BODY``
    problem, so it is reported, not skipped) instead of refusing (``BAD_ARGUMENT``); a Project without lenses then
    selects nothing. ``document``: the Project already in memory (an assembly plan's Project, say): ``source``
    then only names it and ``project["sha256"]`` is ``None`` (the caller states its input's hash)."""

    if document is None:
        document, name, sha256 = _read_source(Path(source))
    else:
        name, sha256 = Path(source).name, None
    configured = _configured(document, configuration)
    project, lowered, catalog_doc = _lower(configured, catalog)
    index = _Index(configured, project, lowered, catalog_doc)
    lens_ids = index.lens_ids()
    if not requested and all_lenses:
        order = [str(c.get("instance_id")) for c in configured.get("components") or [] if isinstance(c, dict)]
        requested = [i for i in order if _lens_like(index, lens_ids, i) and i not in index.ambiguous]
    if not requested and not all_lenses:
        raise wc.WorkflowError("BAD_ARGUMENT", "name at least one lens element with --lens", lens_ids=sorted(lens_ids))
    expanded: list[tuple[str, list[str]]] = []
    unknown = []
    for rid in requested:
        ids = index.expand(rid)
        if ids is None:
            unknown.append(rid)
        else:
            expanded.append((rid, ids))
    clashes = sorted({i for rid, ids in expanded for i in (rid, *ids) if i in index.ambiguous})
    if clashes:
        raise wc.WorkflowError("ELEMENT_ID_AMBIGUOUS", f"the ID {', '.join(repr(c) for c in clashes)} names two "
                               "elements of the Project (a component ID that is also a cemented glass ID UNIT:Gn or a "
                               "member ID UNIT/MEMBER); rename the component to export it", ambiguous=clashes)
    if unknown:
        raise wc.WorkflowError("ELEMENT_NOT_FOUND", f"no element {', '.join(repr(u) for u in unknown)} in the Project; "
                               f"its lens elements are: {', '.join(sorted(lens_ids)) or 'none'}",
                               unknown=unknown, lens_ids=sorted(lens_ids))
    builder = _Builder(index)
    parts: list[LensPart] = []
    problems: list[ElementProblem] = []
    seen: set[str] = set()
    for _rid, ids in expanded:
        for element_id in ids:
            if element_id in seen:
                continue
            seen.add(element_id)
            result = builder.build(element_id) if element_id in index.glass else builder.problem(element_id)
            (parts if isinstance(result, LensPart) else problems).append(result)  # type: ignore[arg-type]
    bodies, mirrors, others = builder.bodies()
    return Selection(
        parts=tuple(parts), problems=tuple(problems),
        selected=tuple({"requested": rid, "element_ids": ids} for rid, ids in expanded),
        lens_ids=lens_ids,
        project={"name": name, "sha256": sha256, "catalog_version": lowered.catalog_version,
                 "configuration": configuration},
        solids=_solids_report(lowered), bodies=bodies, mirrors=mirrors, other_solids=others,
        part_ids=builder.part_ids())


def _lens_like(index: _Index, lens_ids: frozenset[str], ident: str) -> bool:
    """Whether the component ``ident`` is a lens, a thin lens or a unit with such members (``all_lenses``)."""

    if ident in lens_ids:
        return True
    element = index.elements.get(ident)
    if element is not None and element.kind == "THIN_LENS":
        return True
    members = index.units.get(ident) or []
    return any(index.elements[m].kind in ("LENS", "THIN_LENS") for m in members)


def _solids_report(lowered: Any) -> dict | None:
    report = getattr(lowered, "solids", None)
    return None if report is None else report.as_dict()
