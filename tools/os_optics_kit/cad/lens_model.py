"""Records of the lens part export (``os-optics-kit cad export``), pure Python, no third-party imports.

The export turns selected lens elements of a Project into manufacturing parts: one STEP solid and one ISO 10110 style
drawing (PDF and DXF) per glass element. The modules share these records:

* ``lens_source``: the Engine side. It reads a Project, resolves the selected element IDs and states, per glass element,
  either a ``LensPart`` (the exact nominal geometry, from the Engine's ``SurfaceSequenceModelV1``) or an
  ``ElementProblem`` (why the element cannot be exported: an unsupported surface, a thin lens, ...);
* ``lens_spec``: the manufacturing specification (tolerances, ISO 10110 codes, coatings, chamfers) of each part, read
  from a spec file, as a ``PartSpec`` that lists the required fields it lacks;
* ``lens_step``: the STEP solid of a ``LensPart`` (Open CASCADE) and its check;
* ``lens_drawing``: the drawing of a ``LensPart`` with its ``PartSpec`` (PDF and DXF);
* ``lens_export``: the command: selection, statuses, files and the report.

Part frame: millimetres, the optical axis is the element model's +Z (S1 to its last surface; the direction light travels
unless the Project mounts the element reversed), S1's vertex is at the origin, X and Y are the model's local X and Y. The back vertex is at
``z = centre thickness``. The surfaces' sags are measured from their vertices along +Z (``sag``): a front surface with a
positive radius has its centre of curvature on the +Z side, inside the glass (convex, ISO 10110 ``CX``).

Numbers the Project states (radii, conics, coefficients, thicknesses, apertures) are kept as the exact decimal strings
the Engine's model holds (``*_text``), so a drawing prints what the design states; float properties serve geometry.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

#: ``Outline.shape``: a round part (``half_widths`` = (radius, radius)) or a rectangular part (half widths along X, Y).
CIRCLE = "CIRCLE"
RECTANGLE = "RECTANGLE"
#: ``LensSurface.role``: the element model's first surface (lower z; light meets it first unless the component is mounted
#: reversed) and the other one.
FRONT = "FRONT"
BACK = "BACK"
#: ``LensPart.status`` of the selected element in the result (set by ``lens_export``).
EXPORTED = "EXPORTED"
QUOTATION_DRAFT = "QUOTATION_DRAFT"
INCOMPLETE = "INCOMPLETE"
UNSUPPORTED = "UNSUPPORTED"
#: Roundoff of the dimensionless conic radicand at the domain edge, as in the Engine's surface mesh.
DOMAIN_MARGIN = 8 * math.ulp(1.0)


def conic_argument(value: float) -> float:
    """At the conic endpoint a rounding error of either sign denotes the same vertical tangent."""

    return 0.0 if abs(value) <= DOMAIN_MARGIN else value


def decimal_text(value: Any) -> str:
    """A model number as plain decimal text without exponent or trailing zeros (``"1.50"`` -> ``"1.5"``, ``"2E-6"`` ->
    ``"0.000002"``, ``"-0"`` -> ``"0"``)."""

    number = Decimal(str(value))
    if number == 0:
        return "0"
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


@dataclass(frozen=True)
class Outline:
    """A closed planar region centred on the axis: a circle (``half_widths`` both the radius) or a rectangle."""

    shape: str
    half_widths: tuple[float, float]
    #: exact decimal texts of the half widths (a circle: its radius twice)
    half_widths_text: tuple[str, str]

    @property
    def radius(self) -> float:
        """A circle's radius; a rectangle's half diagonal (the farthest point from the axis)."""

        hx, hy = self.half_widths
        return hx if self.shape == CIRCLE else math.hypot(hx, hy)

    def contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        hx, hy = self.half_widths
        if self.shape == CIRCLE:
            return math.hypot(x, y) <= hx + margin
        return abs(x) <= hx + margin and abs(y) <= hy + margin

    def as_dict(self) -> dict[str, Any]:
        if self.shape == CIRCLE:
            return {"shape": CIRCLE, "diameter_mm": 2.0 * self.half_widths[0]}
        return {"shape": RECTANGLE, "width_mm": 2.0 * self.half_widths[0], "height_mm": 2.0 * self.half_widths[1]}


@dataclass(frozen=True)
class Coating:
    """The coating the Project's model puts on a surface: its optical performance record (``model_coatings`` or the
    catalog's), not a manufacturing specification. ``aoi_deg``: the angles of incidence (smallest, largest) the record
    states its values for, read as ``aoi_reference`` says (``AIR_EQUIVALENT`` | ``INCIDENT_MEDIUM``)."""

    coating_id: str
    kind: str | None = None
    display_name: str | None = None
    aoi_deg: tuple[str, str] | None = None
    aoi_reference: str | None = None
    #: what the record states of the coating's performance, as one canonical text (``lens_source._coating_record``);
    #: ``None`` when the record is not found
    record: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Diffractive:
    """The diffractive structure the Project's model puts on a surface, as it states it: the phase ``sum C_i (r /
    r0)^(2 i)`` radians about the axis (``coefficients_text``: C1, C2, ...), the traced ``order`` and the relief: a
    sawtooth of ``depth_um_text``, or as deep as ``design_wavelength_nm_text`` needs, blazed for ``blaze_order``, in
    ``levels`` equal steps (``None``: a continuous slope). The part's geometry is the base surface without it."""

    normalization_radius_text: str
    coefficients_text: tuple[str, ...]
    order: int
    depth_um_text: str | None = None
    design_wavelength_nm_text: str | None = None
    #: as stated (``None``: the traced order)
    blaze_order: int | None = None
    levels: int | None = None
    ideal_efficiency: bool = False

    @property
    def states_relief(self) -> bool:
        return self.depth_um_text is not None or self.design_wavelength_nm_text is not None

    def relief(self) -> dict[str, Any] | None:
        """The stated relief (``None``: the Project states none)."""

        if not self.states_relief:
            return None
        facts = {"depth_um": self.depth_um_text, "design_wavelength_nm": self.design_wavelength_nm_text,
                 "blaze_order": self.blaze_order, "levels": self.levels}
        return {k: v for k, v in facts.items() if v is not None}

    def as_dict(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"normalization_radius_mm": self.normalization_radius_text,
                                 "coefficients_rad": list(self.coefficients_text), "order": self.order,
                                 "relief": self.relief()}
        if self.ideal_efficiency:
            entry["ideal_efficiency"] = True
        return entry


@dataclass(frozen=True)
class Omission:
    """A value the Project states of the element (``where``: a surface, material, model or component id) that the
    exported files do not hold, and why (``lens_fields``). ``drawn``: it may concern how the part is made, so the
    drawing says so too."""

    where: str
    field: str
    message: str
    drawn: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"where": self.where, "field": self.field, "message": self.message}


@dataclass(frozen=True)
class LensSurface:
    """One surface of a glass element, in the part frame.

    Sag (from the vertex, along +Z) at ``rho`` (``sqrt(x^2 + y^2)``; for a cylindrical surface the coordinate across its
    straight axis only: ``|y|`` when ``cylinder_axis`` is ``"X"``, ``|x|`` when ``"Y"``)::

        z(rho) = c rho^2 / (1 + sqrt(1 - (1 + k) c^2 rho^2)) + A4 rho^4 + A6 rho^6 + ... + a rho

    with ``c = 1 / radius`` (0 for a plane), ``k`` the conic, ``A4, A6, ...`` the even aspheric coefficients
    (``coefficients``, unnormalised, mm^(1 - 2i)) and ``a`` the linear (axicon) coefficient. Beyond its own mechanical
    ``edge`` (when it states one) the surface is held flat at its rim height out to the part outline: a flat annulus
    (the Engine's body convention; ``edge`` ``None``: the surface reaches the outline)."""

    surface_id: str
    role: str
    vertex_z_mm: float
    radius_text: str | None = None
    conic_text: str | None = None
    coefficients_text: tuple[str, ...] = ()
    linear_text: str | None = None
    #: ``"X"`` / ``"Y"``: the axis a cylindrical surface is straight along; ``None``: rotationally symmetric
    cylinder_axis: str | None = None
    clear_aperture: Outline | None = None
    edge: Outline | None = None
    coating: Coating | None = None
    #: a relief on the surface: no sag, solid or view holds it
    diffractive: Diffractive | None = None

    @property
    def radius_mm(self) -> float | None:
        return None if self.radius_text is None else float(self.radius_text)

    @property
    def curvature(self) -> float:
        return 0.0 if self.radius_text is None else 1.0 / float(self.radius_text)

    @property
    def conic(self) -> float:
        return 0.0 if self.conic_text is None else float(self.conic_text)

    @property
    def coefficients(self) -> tuple[float, ...]:
        return tuple(float(a) for a in self.coefficients_text)

    @property
    def linear(self) -> float:
        return 0.0 if self.linear_text is None else float(self.linear_text)

    @property
    def is_plane(self) -> bool:
        return self.radius_text is None and not self.coefficients_text and self.linear_text is None

    @property
    def is_sphere(self) -> bool:
        """A sphere or a plane: no conic, aspheric or linear term."""

        return self.conic == 0.0 and not self.coefficients_text and self.linear_text is None

    @property
    def is_aspheric(self) -> bool:
        return not self.is_sphere

    @property
    def rotational(self) -> bool:
        return self.cylinder_axis is None

    @property
    def convexity(self) -> str | None:
        """ISO 10110 ``CX`` (convex) or ``CC`` (concave) seen from the air side, by the paraxial radius; ``None`` for a
        plane (no radius)."""

        if self.radius_text is None:
            return None
        centre_inside = self.curvature > 0.0 if self.role == FRONT else self.curvature < 0.0
        return "CX" if centre_inside else "CC"

    def domain_rho(self) -> float:
        """The largest ``rho`` the conic base is defined at (``inf`` when it is defined everywhere)."""

        c, k = self.curvature, self.conic
        if c == 0.0 or 1.0 + k <= 0.0:
            return math.inf
        return 1.0 / (abs(c) * math.sqrt(1.0 + k))

    def profile_sag(self, rho: float) -> float | None:
        """The profile's own sag at ``rho`` (no flat hold), ``None`` outside its domain."""

        c, k = self.curvature, self.conic
        rho_sq = rho * rho
        root = conic_argument(1.0 - (1.0 + k) * c * c * rho_sq)
        if root < 0.0:
            return None
        z = c * rho_sq / (1.0 + math.sqrt(root))
        power = rho_sq * rho_sq
        for a in self.coefficients:
            z += a * power
            power *= rho_sq
        return z + self.linear * abs(rho)

    def held(self, x: float, y: float) -> tuple[float, float]:
        """The point whose profile height ``(x, y)`` takes: itself inside the own edge, else the edge point on the
        line from the axis through it, as the Engine holds it flat (``held_point``). ``lens_source`` refuses a
        rectangular own edge (``OWN_EDGE_UNSUPPORTED``), so exported parts only meet the round case."""

        if self.edge is None:
            return x, y
        hx, hy = self.edge.half_widths
        if self.edge.shape == CIRCLE:
            r = math.hypot(x, y)
            if r <= hx or r == 0.0:
                return x, y
            return x * hx / r, y * hx / r
        reach = max(abs(x) / hx, abs(y) / hy)
        if reach <= 1.0:
            return x, y
        return x / reach, y / reach

    def rho(self, x: float, y: float) -> float:
        if self.cylinder_axis == "X":
            return abs(y)
        if self.cylinder_axis == "Y":
            return abs(x)
        return math.hypot(x, y)

    def sag(self, x: float, y: float) -> float | None:
        """The sag at ``(x, y)`` with the flat hold beyond the own edge (``None`` outside the profile's domain)."""

        hx, hy = self.held(x, y)
        return self.profile_sag(self.rho(hx, hy))

    def z(self, x: float, y: float) -> float | None:
        """The surface's height in the part frame at ``(x, y)``."""

        s = self.sag(x, y)
        return None if s is None else self.vertex_z_mm + s


@dataclass(frozen=True)
class Material:
    """The glass of an element: the Project's material id (``N-BK7``), its display name and maker when the Project or
    catalog states them, and whether the medium is a gradient (GRIN) or birefringent one. ``index_law``: the refractive
    index the record states, as a canonical text (``lens_source._index_law``)."""

    material_id: str
    display_name: str | None = None
    maker: str | None = None
    gradient: bool = False
    birefringent: bool = False
    index_law: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class PartSource:
    """Where an element comes from in the Project: the component, the compound member (``None`` for a plain
    component), the model (declared ``optical_model_id`` or catalog ``optical_sku``), and the identity texts the
    Project gives it (custom part key and description, display name)."""

    component_id: str
    member_id: str | None
    kind: str  # "DECLARED" | "CATALOG"
    model_id: str | None = None
    optical_sku: str | None = None
    display_name: str | None = None
    custom_part_key: str | None = None
    description: str | None = None
    catalog_version: str | None = None


@dataclass(frozen=True)
class LensPart:
    """One glass element to manufacture, in the part frame.

    ``element_id``: the ID a user selects it by: ``L1`` (a component), ``SN/L4`` (a compound member) and, for a
    sequence with several glass gaps (a cemented doublet), ``SN/L4:G1``, ``SN/L4:G2`` (gap order along +Z).
    ``group``: the element IDs of the sequence's other glass elements cemented to this one (sharing a surface), in
    order; ``()`` for a free-standing element. ``model_vertex_z_mm``: the front vertex's z in the model's own frame
    (the part frame is the model frame shifted by it). ``glass_index``: ``None`` for a sequence with one glass gap, else
the gap's number 1..n along +Z. ``edge_thickness_mm``: the glass thickness at the outline
    (smallest over the outline for a non-rotational part), computed from the surfaces. ``omissions``: what the Project
    states of the element and the exported files do not hold."""

    element_id: str
    source: PartSource
    material: Material
    outline: Outline
    front: LensSurface
    back: LensSurface
    centre_thickness_text: str
    model_vertex_z_mm: float = 0.0
    glass_index: int | None = None
    group: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    omissions: tuple[Omission, ...] = ()

    @property
    def centre_thickness_mm(self) -> float:
        return float(self.centre_thickness_text)

    @property
    def surfaces(self) -> tuple[LensSurface, LensSurface]:
        return self.front, self.back

    @property
    def rotational(self) -> bool:
        """Rotationally symmetric: a round outline, rotational surfaces and round own edges."""

        return (self.outline.shape == CIRCLE and self.front.rotational and self.back.rotational
                and all(s.edge is None or s.edge.shape == CIRCLE for s in self.surfaces))

    @property
    def part_id(self) -> str:
        """An id of the nominal part itself (``P-1A2B3C4D5E``): a hash of its glass (id and refractive index), thickness,
        outline and, for the front and the back surface, the shape, clear aperture, own edge, coating (id and performance
        record) and diffractive structure. It holds no element or surface id, so renumbering the elements keeps it; a change of the part gives
        another one, and equal parts share one."""

        def number(text: str | None) -> str | None:
            return None if text is None else decimal_text(text)

        def region(outline: Outline | None) -> list[Any] | None:
            return None if outline is None else [outline.shape, *map(decimal_text, outline.half_widths_text)]

        def structure(phase: Diffractive | None) -> list[Any] | None:
            return None if phase is None else [
                number(phase.normalization_radius_text), [number(c) for c in phase.coefficients_text], phase.order,
                number(phase.depth_um_text), number(phase.design_wavelength_nm_text), phase.blaze_order, phase.levels]

        content = [self.material.material_id, self.material.index_law, number(self.centre_thickness_text), region(self.outline),
                   *([number(s.radius_text), number(s.conic_text) or "0", [number(a) for a in s.coefficients_text],
                      number(s.linear_text), s.cylinder_axis, region(s.clear_aperture), region(s.edge),
                      None if s.coating is None else [s.coating.coating_id, s.coating.record], structure(s.diffractive)]
                     for s in self.surfaces)]
        data = json.dumps(content, separators=(",", ":")).encode("ascii")
        return f"P-{hashlib.sha256(data).hexdigest()[:10].upper()}"

    def thickness_at(self, x: float, y: float) -> float | None:
        zf, zb = self.front.z(x, y), self.back.z(x, y)
        return None if zf is None or zb is None else zb - zf

    def edge_thickness_mm(self, samples: int = 360) -> float | None:
        """The smallest glass thickness on the outline (sampled; exact for a rotational part)."""

        hx, hy = self.outline.half_widths
        if self.outline.shape == CIRCLE:
            points = [(hx * math.cos(2 * math.pi * i / samples), hx * math.sin(2 * math.pi * i / samples))
                      for i in range(1 if self.rotational else samples)]
        else:
            n = max(samples // 4, 2)
            points = []
            for i in range(n + 1):
                t = -1.0 + 2.0 * i / n
                points += [(t * hx, hy), (t * hx, -hy), (hx, t * hy), (-hx, t * hy)]
        values = [self.thickness_at(x, y) for x, y in points]
        return None if any(v is None for v in values) else min(v for v in values if v is not None)


@dataclass(frozen=True)
class BodyFace:
    """An outer face of a ``GlassBody``: its vertex on the body's axis (exact, model frame), the outline of the glass
    behind it and its surface, or the ``problem`` code of a surface the parts do not describe."""

    surface_id: str
    vertex_z_mm: Decimal
    outline: Outline
    surface: LensSurface | None = None
    problem: str | None = None


@dataclass(frozen=True)
class GlassBody:
    """Glass without air inside (a singlet, a cemented group) or a mirror at its place in the Project: the two outer
    faces and the pose of the model frame. ``element_id`` is without ``:Gn``; ``cell_id`` names the placed member (of an
    array: the cell), ``array`` the array's layout. ``sections``: the faces of each run of glass gaps with one outline,
    when there are several. Equal faces: a reflecting surface with nothing stated behind it."""

    element_id: str
    instance_id: str
    cell_id: str | None
    front: BodyFace
    back: BodyFace
    position_mm: tuple[float, float, float]
    quaternion_wxyz: tuple[float, float, float, float]
    array: Any = None
    sections: tuple[tuple[BodyFace, BodyFace], ...] = ()

    @property
    def solids(self) -> tuple[tuple[BodyFace, BodyFace], ...]:
        """The front and back face of every part of the body that has one outline."""

        return self.sections or ((self.front, self.back),)


@dataclass(frozen=True)
class ElementProblem:
    """Why a selected element (or one glass element of it) is not exported: a stable ``code`` (``SURFACE_UNSUPPORTED``,
    ``THIN_LENS_HAS_NO_BODY``, ...), a message, and where (surface id, field) when it concerns one part.
    ``part``: for ``GLASS_BODY_INVALID``, the surfaces and outline as the Project states them, to measure where the
    body fails; never a part to export."""

    element_id: str
    code: str
    message: str
    surface_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    part: LensPart | None = field(default=None, compare=False, repr=False)

    def as_dict(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.surface_id is not None:
            entry["surface_id"] = self.surface_id
        entry.update(self.details)
        return entry


@dataclass(frozen=True)
class Tolerance:
    """A two-sided tolerance: ``+plus`` / ``-minus`` (both non-negative, in ``unit``), with the decimal texts as given.
    ``unit``: ``"mm"``, ``"%"`` (of the nominal) or ``"arcmin"``."""

    plus_text: str
    minus_text: str
    unit: str = "mm"

    @property
    def plus(self) -> float:
        return float(self.plus_text)

    @property
    def minus(self) -> float:
        return float(self.minus_text)

    @property
    def symmetric(self) -> bool:
        return Decimal(self.plus_text) == Decimal(self.minus_text)

    def limits(self, nominal: Decimal) -> tuple[Decimal, Decimal] | None:
        """The exact (lower, upper) limits this tolerance gives ``nominal``: ``mm`` adds ``+plus``/``-minus``, ``%``
        scales by ``1 + plus/100`` and ``1 - minus/100``; ``None`` for an angle."""

        plus, minus = Decimal(self.plus_text), Decimal(self.minus_text)
        if self.unit == "mm":
            return nominal - minus, nominal + plus
        if self.unit == "%":
            return nominal * (1 - minus / 100), nominal * (1 + plus / 100)
        return None

    def text(self) -> str:
        """``±0.05`` for a symmetric tolerance, else ``+0/-0.05``; with ``%`` appended for a percentage."""

        suffix = "%" if self.unit == "%" else ("'" if self.unit == "arcmin" else "")
        if self.symmetric:
            return f"±{self.plus_text}{suffix}"
        return f"+{self.plus_text}{suffix}/-{self.minus_text}{suffix}"


@dataclass(frozen=True)
class Chamfer:
    """A protective chamfer (bevel) of a surface's rim: face width (mm) at an angle to the surface (degrees), with an
    optional tolerance on the width; ``none`` when the spec states that the edge has no chamfer."""

    width_text: str | None = None
    angle_deg_text: str | None = None
    width_tolerance: Tolerance | None = None
    none: bool = False

    def text(self) -> str:
        if self.none:
            return "none"
        tol = "" if self.width_tolerance is None else f" {self.width_tolerance.text()}"
        return f"{self.width_text}{tol} \u00d7 {self.angle_deg_text}°"


@dataclass(frozen=True)
class SurfaceSpec:
    """The manufacturing values of one surface: radius tolerance, ISO 10110 codes 3/ (surface form), 5/ (surface
    imperfections), 6/ (laser damage threshold), the coating (ISO 10110-9 text or a designation), the protective
    chamfer and the tolerances of a diffractive structure (a text). ``None``: not specified. ISO texts are kept as given (``"3/ 2(0.5)"``)."""

    radius_tolerance: Tolerance | None = None
    form: str | None = None
    imperfections: str | None = None
    laser_damage: str | None = None
    coating: str | None = None
    chamfer: Chamfer | None = None
    roughness: str | None = None
    diffractive_tolerance: str | None = None


@dataclass(frozen=True)
class PartSpec:
    """The manufacturing specification of one part, as resolved for it (spec defaults merged with its own entry).

    ``missing``: the required fields it lacks, as paths (``centre_thickness_tolerance``, ``surfaces.S1.form``, ...);
    non-empty means the drawing is a quotation draft. ``sources``: per field path, where the value came from
    (``"spec:parts.SN/L4"``, ``"spec:defaults"``)."""

    element_id: str
    part_number: str
    revision: str | None = None
    title: str | None = None
    material_designation: str | None = None
    stress_birefringence: str | None = None   # 0/
    bubbles: str | None = None                # 1/
    inhomogeneity: str | None = None          # 2/
    centering: str | None = None              # 4/
    centre_thickness_tolerance: Tolerance | None = None
    outline_tolerance: Tolerance | None = None
    surfaces: dict[str, SurfaceSpec] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    sources: dict[str, str] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return not self.missing

    def surface(self, surface_id: str) -> SurfaceSpec:
        return self.surfaces.get(surface_id, SurfaceSpec())


@dataclass(frozen=True)
class Approximation:
    """A surface the STEP file holds approximately: the method (``BSPLINE_MERIDIAN``: a B-spline meridian curve turned
    about the axis, ``BSPLINE_EXTRUSION``: one swept along a cylindrical surface's straight axis) and the largest
    distance between it and the exact surface found by sampling (mm, along the axis)."""

    surface_id: str
    method: str
    max_deviation_mm: float
    samples: int

    def as_dict(self) -> dict[str, Any]:
        return {"surface_id": self.surface_id, "method": self.method, "max_deviation_mm": self.max_deviation_mm,
                "samples": self.samples}
