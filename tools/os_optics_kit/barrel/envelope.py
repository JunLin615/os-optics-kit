"""The housed elements about their common axis: outer radius (never the clear aperture) and axial extent, measured on the
bodies the Engine's own solid check uses.

The barrel frame is the frame of the first named lens: origin at that component's position, +Z along its local Z. A compound
unit is bounded by its declared envelope, which the Engine keeps free of every other body, so nothing can stand closer to its
members than that; its members are still listed with their own radii."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from .. import geometry3d as g
from .. import workflow_common as wc
from ..cad import lens_source

#: Element axes this close to the barrel's axis (mm, rad) are on it.
COAXIAL_MM = 1e-6
COAXIAL_RAD = 1e-6
HOUSED_KINDS = frozenset({"SURFACE_SEQUENCE", "APERTURE_STOP", "IDEAL_THIN_LENS", "TABULATED_THIN_LENS"})


@dataclass(frozen=True)
class Frame:
    """The barrel frame in the design frame."""

    position_mm: tuple[float, float, float]
    quaternion_wxyz: tuple[float, float, float, float]

    @classmethod
    def of(cls, position_mm: Sequence[float], quaternion_wxyz: Sequence[float]) -> Frame:
        x, y, z = map(float, position_mm)
        a, b, c, d = map(float, quaternion_wxyz)
        return cls((x, y, z), (a, b, c, d))

    @property
    def axis(self) -> tuple[float, float, float]:
        return g.rotate(self.quaternion_wxyz, (0.0, 0.0, 1.0))

    def local(self, point: Sequence[float]) -> tuple[float, float, float]:
        w, x, y, z = self.quaternion_wxyz
        return g.rotate((w, -x, -y, -z), g.sub(point, self.position_mm))

    def pose(self) -> dict[str, Any]:
        return {"position_mm": list(self.position_mm), "quaternion_wxyz": list(self.quaternion_wxyz)}


@dataclass(frozen=True)
class Extent:
    """Something round about the axis: its largest radius and its axial extent (mm, barrel frame)."""

    outer_radius: float
    z0: float
    z1: float


@dataclass(frozen=True)
class Element:
    """A housed element (``L1``, ``OBJ/L1``): its extent, its largest clear radius and the prefix of its surface ids."""

    element_id: str
    extent: Extent
    clear_radius: float | None
    model_kind: str
    surface_prefix: str

    def as_dict(self) -> dict[str, Any]:
        return {"element_id": self.element_id, "model_kind": self.model_kind, "outer_radius_mm": round(self.extent.outer_radius, 9),
                "clear_radius_mm": self.clear_radius, "z_mm": [round(self.extent.z0, 9), round(self.extent.z1, 9)]}


@dataclass(frozen=True)
class Housed:
    """What bounds the bore, per named lens: a component's own extent, or a compound unit's envelope."""

    lens_id: str
    extent: Extent
    unit: bool
    elements: tuple[Element, ...]


@dataclass
class Layout:
    frame: Frame
    housed: list[Housed]
    warnings: list[dict[str, Any]] = field(default_factory=list)
    #: every other placed body: (id, model kind, extent)
    others: list[tuple[str, str, Extent]] = field(default_factory=list)

    @property
    def elements(self) -> list[Element]:
        return [e for h in self.housed for e in h.elements]


def read(document: dict[str, Any], lenses: Sequence[str], *, catalog: Any = None, ignore: Iterable[str] = ()) -> Layout:
    """The layout of the components ``lenses`` of a configured Project (``ignore``: components left out of ``others``)."""

    from os_optics.optical_solids import placed_elements
    from os_optics.optical_solids.bodies import body_of

    if not lenses or len(set(lenses)) != len(lenses):
        raise wc.WorkflowError("BAD_ARGUMENT", "name each lens to house once with --lens")
    project, lowered, _catalog = lens_source._lower(document, catalog)
    poses = {c.instance_id: c.nominal_pose for c in project.components}
    bodies = {e.instance_id for e in lowered.elements}
    unknown = [i for i in lenses if i not in bodies]
    if unknown:
        raise wc.WorkflowError("ELEMENT_NOT_FOUND", f"no optical component {', '.join(map(repr, unknown))} in the Project (a "
                               "member of a compound unit is housed with its whole unit)", unknown=unknown,
                               components=sorted(bodies))
    first = poses[lenses[0]]
    frame = Frame.of(first.position_mm, first.quaternion_wxyz)
    layout = Layout(frame, [])
    placed, units = placed_elements(lowered.elements, poses)
    envelopes = {u.instance_id: u for u in units}
    members: dict[str, list[Element]] = {i: [] for i in lenses}
    ignored = set(ignore)
    for item in placed:
        owner = str(item.instance_id or item.element.instance_id)
        name = owner if item.member_id is None else f"{owner}/{item.member_id}"
        body = body_of(item.element, member_id=item.member_id, design_geometry=item.design_geometry)
        extent = _extent(body, item, frame)
        kind = str(body.model_kind)
        if owner not in members:
            if owner not in ignored and extent is not None:
                layout.others.append((name, kind, extent))
            continue
        _supported(name, kind, item, frame)
        if extent is None:
            raise wc.WorkflowError("DIMENSIONS_MISSING", f"{name} states no outer dimensions (its {kind} model has no body): a "
                                   "barrel cannot be sized around it", element_id=name)
        clear = _clear_radius(item.element.model)
        element = Element(name, extent, clear, kind, f"{owner}/" if item.member_id is None else f"{name}-")
        members[owner].append(element)
        if clear is not None and extent.outer_radius <= clear and kind != "APERTURE_STOP":
            layout.warnings.append({"code": "OUTER_RADIUS_IS_CLEAR_RADIUS", "element_id": name, "message":
                                    f"{name}'s outer radius equals its clear radius ({clear:g} mm): the prescription states no "
                                    "glass beyond the clear aperture, so nothing is left to seat it by"})
        if extent.z1 - extent.z0 <= 0.0 and kind != "APERTURE_STOP":
            layout.warnings.append({"code": "ELEMENT_WITHOUT_BODY", "element_id": name, "message":
                                    f"{name} is a plane without thickness ({kind}): the real lens needs more length"})
    for lens in lenses:
        layout.housed.append(_housed(lens, members[lens], envelopes.get(lens), frame))
    layout.housed.sort(key=lambda h: h.extent.z0)
    return layout


def _supported(name: str, kind: str, item: Any, frame: Frame) -> None:
    reflecting = [str(s.surface_id) for s in getattr(item.element.model, "surfaces", ()) or ()
                  if str(getattr(s.traced, "value", s.traced)) == "REFLECTED"]
    if kind not in HOUSED_KINDS or reflecting:
        what = f"reflects at {', '.join(reflecting)}" if reflecting else f"is a {kind} element"
        raise wc.WorkflowError("LAYOUT_UNSUPPORTED", f"{name} {what}: a barrel is generated around coaxial refracting elements and "
                               "stops only. Model this housing in CAD and add it with 'os-optics-kit cad import --into'",
                               element_id=name)
    local = frame.local(item.position_mm)
    offset = math.hypot(local[0], local[1])
    axis = g.rotate(item.quaternion_wxyz, (0.0, 0.0, 1.0))
    tilt = math.asin(min(1.0, g.norm(g.cross(axis, frame.axis))))
    if offset > COAXIAL_MM or tilt > COAXIAL_RAD:
        raise wc.WorkflowError("LAYOUT_NOT_COAXIAL", f"{name} lies {offset:.6g} mm off the axis of the first lens and is tilted by "
                               f"{math.degrees(tilt):.6g} deg to it: a barrel is generated around coaxial elements only. House "
                               "them separately, or start from the nominal Project", element_id=name, offset_mm=offset,
                               tilt_deg=math.degrees(tilt))


def _extent(body: Any, item: Any, frame: Frame) -> Extent | None:
    """The extent of a body's boundary points about the barrel axis; its radius is exact for a body on that axis."""

    radii, heights = [], []
    for piece in body.pieces:
        if hasattr(piece, "vertices"):
            points = [tuple(map(float, v)) for v in piece.vertices]
        else:
            points = [p for patch in piece.patches() for p in _grid(patch)]
        for point in points:
            local = frame.local(g.add(item.position_mm, g.rotate(item.quaternion_wxyz, point)))
            radii.append(math.hypot(local[0], local[1]))
            heights.append(local[2])
    if not radii:
        return None
    return Extent(max(radii), min(heights), max(heights))


def _grid(patch: Any) -> list[Any]:
    rows, columns = patch.grid
    points = (patch.point(i / rows, j / columns) for i in range(rows + 1) for j in range(columns + 1))
    return [p for p in points if p is not None]


def _clear_radius(model: Any) -> float | None:
    """The largest clear radius of an element (a rectangle: to its corner; a stop: its opening)."""

    def reach(owner: Any, radius: str, half_widths: str) -> float | None:
        r, h = getattr(owner, radius, None), getattr(owner, half_widths, None)
        return float(r) if r is not None else math.hypot(*map(float, h)) if h is not None else None

    found = [reach(s, "clear_radius_mm", "clear_half_widths_mm") for s in getattr(model, "surfaces", ()) or ()]
    found += [reach(model, "clear_radius_mm", "clear_half_widths_mm"), reach(model, "opening_radius_mm", "opening_half_widths_mm")]
    return max((r for r in found if r is not None), default=None)


def _housed(lens: str, elements: list[Element], unit: Any, frame: Frame) -> Housed:
    if unit is None:
        return Housed(lens, Extent(max(e.extent.outer_radius for e in elements), min(e.extent.z0 for e in elements),
                                   max(e.extent.z1 for e in elements)), False, tuple(elements))
    shape = unit.envelope
    if str(shape.kind) != "CYLINDER":
        raise wc.WorkflowError("LAYOUT_UNSUPPORTED", f"the envelope of the unit {lens} is a {shape.kind}: a barrel is generated "
                               "around a cylindrical envelope", element_id=lens)
    ends = [frame.local(g.add(unit.position_mm, g.rotate(unit.quaternion_wxyz, (0.0, 0.0, float(z)))))
            for z in (shape.z_min_mm, shape.z_max_mm)]
    if max(math.hypot(e[0], e[1]) for e in ends) > COAXIAL_MM:
        raise wc.WorkflowError("LAYOUT_NOT_COAXIAL", f"the unit {lens} is not on the axis of the first lens", element_id=lens)
    heights = sorted(e[2] for e in ends)
    return Housed(lens, Extent(float(shape.diameter_mm) / 2.0, heights[0], heights[1]), True, tuple(elements))
