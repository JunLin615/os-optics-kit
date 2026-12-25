"""The ISO 10110 style manufacturing drawing of one lens part, as a PDF and an editable DXF from one drawing model.

``layout(part, spec, tables, context)`` builds the drawing model (``Sheet``): an ISO A3 landscape sheet (paper mm,
origin lower left, y up) with its frame, a title block, the ISO 10110 table, the asphere tables, the general notes and,
for a quotation draft, a "missing production data" box and a watermark; and one or two section views of the part
(its XZ meridian plane, and YZ for a part that is not rotationally symmetric). A view holds the part's geometry in the
part frame (u = z along the model axis, v = the transverse coordinate, mm at true size) with a uniform ISO scale chosen
to fit, and its annotations: linear dimensions (outline diameter or widths with their tolerance, centre thickness
with its tolerance, clear aperture ``Øe`` and own-edge diameters per surface, the edge thickness as a reference
``(...)``) and leaders (each surface's radius ``S1  R 50 CX``, protective chamfers). ``build_drawing`` writes the model
with ``drawing_pdf`` (Kit-owned PDF writer) and ``drawing_dxf`` (ezdxf: the part at true size in model space with real
DIMENSION entities, the sheet scaled by 1/scale around it).

The sheet: the frame (ISO 5457), the title block (part number, element, title, material, part ID, scale, sheet, units,
revision, drawing status, project file and short sha256, the Kit and Engine versions, ``ISO 10110``) in the lower right corner, a
text column above it (the draft's missing data, the asphere tables, the notes), the ISO 10110 table under the views or
in the column, and the views at the largest ISO scale at which the whole sheet is legible: every annotation text clear
of the section, the lines and the other texts, every number inside its table cell (``layout_problems`` states what is
not). Surface callouts: ``R`` with the model's radius
text, ``CX``/``CC`` (ISO 10110, seen from the air), ``ASPH`` for a conic or asphere (see its table), ``CYL`` for a
cylindrical surface (drawn curved in the section across its straight axis; the other section says ``CYL, see section
..``), ``PL`` for a plane. Clear apertures: ``Øe`` for a round one, ``CA`` and the width for a rectangular one (per
section). An own edge narrower than the outline (the flat annulus) is dimensioned as a reference ``(Ø..)``: the
Project states where the optical surface ends, not a tolerance for it. Chamfer callouts appear only where the spec
states a chamfer; the solid outline stays sharp (the chamfer is a callout, as in the STEP file).

Numbers on the drawing (``exact_number``): every dimension the model states prints its exact decimal value, never
rounded, so a toleranced dimension's limits (``limits``) are the specified ones around the solid's nominal: centre
thickness, outline diameter or widths (twice the stated half width, exactly), radii, clear apertures and own edges.
Only the reference edge thickness, which the drawing computes from the surfaces, is rounded half up to
``MAX_DECIMALS`` (4) decimals (``drawing_number``). A toleranced callout whose nominal is not the model's exact value
is never drawn (``DrawingNotExact``). Manufacturing values (tolerances, ISO codes, coatings, chamfers, part numbers) come
only from the ``PartSpec`` and the tables built from it; nothing is filled in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from itertools import chain
import math
import re
from typing import Any, Callable, Iterable, Iterator, Sequence, Union

from . import drawing_pdf as pdf
from .lens_model import CIRCLE, LensPart, LensSurface, Outline, PartSpec, Tolerance, decimal_text

Point = tuple[float, float]
Box = tuple[float, float, float, float]

#: an ISO A3 landscape sheet (mm)
SHEET_SIZE = (420.0, 297.0)
SHEET_NAME = "A3"
#: the drawing frame (ISO 5457: 20 mm filing margin on the left, 10 mm elsewhere): left, bottom, right, top
FRAME: Box = (20.0, 10.0, 410.0, 287.0)
#: the title block's width (ISO 7200: at most 180 mm), in the frame's lower right corner
TITLE_BLOCK_WIDTH = 180.0
#: ISO 3098 text heights (capital height, mm): the least on the sheet, and titles
TEXT_HEIGHT = 2.5
TITLE_HEIGHT = 3.5
LINE_PITCH = 1.6
#: the ISO 5455 scales the drawing chooses from (paper : part), largest first
SCALES = ((50, 1), (20, 1), (10, 1), (5, 1), (2, 1), (1, 1), (1, 2), (1, 5), (1, 10), (1, 20), (1, 50))
#: at most this many decimals in a computed reference value on the drawing (the edge thickness)
MAX_DECIMALS = 4
#: the rule of the numbers on the drawing, as the export report states it
ROUNDING_RULE = ("dimension and callout values print the exact decimal value the model states, never rounded "
                 "(diameters and widths are exactly twice the stated half widths), so toleranced limits are the "
                 "specified limits around the STEP nominal; only the computed reference edge thickness is rounded "
                 f"half up to {MAX_DECIMALS} decimals")
#: dimension geometry on paper (mm): first dimension line from the part, the step between parallel dimension lines,
#: arrowhead length and half width, extension line overshoot, text gap from the dimension line
DIM_FIRST = 10.0
DIM_STEP = 8.0
ARROW = 3.0
ARROW_HALF = 0.5
EXTENSION = 2.0
TEXT_GAP = 1.0
#: the chord tolerance of sampled profiles (mm, at true size)
CHORD_MM = 0.0005
HATCH_SPACING = 2.0
#: the room left and right of a table cell's text (paper mm)
CELL_PAD = 1.2
PRODUCTION = "PRODUCTION"
DRAFT_STATUS = "QUOTATION DRAFT - NOT FOR PRODUCTION"
STANDARD = "ISO 10110"


@dataclass(frozen=True)
class DrawingContext:
    """Identity texts the title block prints: the Project's file name and sha256, the Kit and Engine versions."""

    project_name: str
    project_sha256: str
    kit_version: str
    engine_version: str


@dataclass(frozen=True)
class Drawing:
    """One part's drawing: the PDF and DXF bytes, the dimensions and callouts drawn (``feature``, ``text`` as printed,
    ``value_mm`` nominal, ``tolerance`` text or ``None``), the sheet (``A3``) and the scale (``5:1``)."""

    pdf: bytes
    dxf: bytes
    callouts: tuple[dict, ...]
    sheet: str
    scale: str


@dataclass(frozen=True)
class LayerStyle:
    """How a layer draws: line width (paper mm), dash pattern (paper mm), gray level (0 black), and its DXF colour,
    lineweight (1/100 mm) and linetype."""

    width: float
    dash: tuple[float, ...] = ()
    gray: float = 0.0
    dxf_color: int = 7
    dxf_lineweight: int = 25
    dxf_linetype: str = "Continuous"


LAYER_STYLES = {
    "OUTLINE": LayerStyle(0.5, dxf_lineweight=50),
    "HATCH": LayerStyle(0.18, dxf_color=8, dxf_lineweight=18),
    "CENTER": LayerStyle(0.25, (8.0, 1.5, 1.0, 1.5), dxf_color=1, dxf_linetype="OS_CENTER"),
    "DIMENSION": LayerStyle(0.25, dxf_color=3),
    "TEXT": LayerStyle(0.25),
    "TABLE": LayerStyle(0.25),
    "FRAME": LayerStyle(0.7, dxf_lineweight=70),
    "DRAFT": LayerStyle(0.35, gray=0.82, dxf_color=9, dxf_lineweight=35),
}


@dataclass(frozen=True)
class Polyline:
    points: tuple[Point, ...]
    layer: str
    closed: bool = False
    #: a line width other than the layer's (paper mm)
    width: float | None = None


@dataclass(frozen=True)
class Arc:
    """A counter-clockwise circular arc (degrees from +u)."""

    center: Point
    radius: float
    start_deg: float
    end_deg: float
    layer: str


@dataclass(frozen=True)
class Fill:
    """A filled polygon (arrowheads)."""

    points: tuple[Point, ...]
    layer: str
    gray: float = 0.0


@dataclass(frozen=True)
class Hatch:
    """Section hatching: lines at ``angle_deg`` every ``spacing`` paper mm inside ``boundary``."""

    boundary: tuple[Point, ...]
    layer: str
    angle_deg: float = 45.0
    spacing: float = HATCH_SPACING


@dataclass(frozen=True)
class Text:
    """One line of text: ``height`` is the ISO capital height (mm on paper); the baseline starts, centres or ends
    (``align``) at ``position`` and turns counter-clockwise by ``rotation`` degrees about it. ``limit``: the width
    (mm) of the cell or column the text was wrapped into, which a number too wide for it overflows (``wrap``)."""

    position: Point
    text: str
    height: float
    layer: str
    align: str = "left"
    bold: bool = False
    rotation: float = 0.0
    gray: float = 0.0
    limit: float | None = None

    @property
    def width(self) -> float:
        return pdf.text_width(self.text, self.height, self.bold)

    def box(self) -> Box:
        """The paper box the text covers (capitals to descenders), axis aligned."""

        em = pdf.font_size(self.height)
        w = self.width
        x0 = {"left": 0.0, "center": -0.5 * w, "right": -w}[self.align]
        corners = [(x0, -pdf.DESCENDER * em), (x0 + w, -pdf.DESCENDER * em), (x0, self.height), (x0 + w, self.height)]
        a = math.radians(self.rotation)
        c, s = math.cos(a), math.sin(a)
        xs = [self.position[0] + x * c - y * s for x, y in corners]
        ys = [self.position[1] + x * s + y * c for x, y in corners]
        return min(xs), min(ys), max(xs), max(ys)


Primitive = Union[Polyline, Arc, Fill, Hatch, Text]


@dataclass(frozen=True)
class Transform:
    """Part coordinates (u, v) of a view to paper: ``origin + scale * (u, v)``."""

    origin: Point
    scale: float

    @staticmethod
    def identity() -> Transform:
        return Transform((0.0, 0.0), 1.0)

    def __call__(self, point: Point) -> Point:
        return self.origin[0] + self.scale * point[0], self.origin[1] + self.scale * point[1]

    def inverse(self, point: Point) -> Point:
        return (point[0] - self.origin[0]) / self.scale, (point[1] - self.origin[1]) / self.scale


@dataclass(frozen=True)
class Annotation:
    """A dimension (``kind`` ``LINEAR``) or a leader callout (``LEADER``) and its paper graphics.

    LINEAR: ``p1``/``p2`` the measured feature points (part coordinates of the view), ``direction`` ``H`` (along u)
    or ``V`` (along v), ``line_at`` the dimension line's coordinate (v for ``H``, u for ``V``, part mm), ``prefix``
    (``Ø``, ``Øe ``), ``nominal`` the number text, ``decimals`` its decimals, ``reference`` for ``(...)``,
    ``stated``: the nominal is a value the model states (exact), not the computed reference edge thickness;
    ``text_line``: the dimension line's extension (paper) under a text moved beyond the line's end, if any.
    LEADER: ``points`` from the feature (the arrow tip) to the shoulder's end (part coordinates)."""

    feature: str
    kind: str
    text: str
    value_mm: float | None
    tolerance: Tolerance | None
    graphics: tuple[Primitive, ...]
    label: Text
    p1: Point = (0.0, 0.0)
    p2: Point = (0.0, 0.0)
    direction: str = "H"
    line_at: float = 0.0
    prefix: str = ""
    nominal: str = ""
    decimals: int = 0
    reference: bool = False
    points: tuple[Point, ...] = ()
    stated: bool = True
    text_line: Polyline | None = None

    def callout(self) -> dict[str, Any]:
        """The structured callout: the printed text, the value, the model's exact ``nominal`` text (``None`` for the
        computed edge thickness, whose printed text is rounded), the tolerance as printed and the limits it gives
        (``limits``), in mm."""

        entry: dict[str, Any] = {"feature": self.feature, "text": self.text, "value_mm": self.value_mm,
                                 "nominal": (self.nominal or None) if self.stated else None,
                                 "tolerance": None if self.tolerance is None else self.tolerance.text()}
        if self.tolerance is not None and self.nominal:
            entry["limits_mm"] = limits(self.nominal, self.tolerance)
        return entry


@dataclass(frozen=True)
class View:
    """A section view: ``plane`` ``XZ`` or ``YZ``, its title, the part-to-paper transform, the part geometry (part
    coordinates) and the annotations."""

    plane: str
    title: str
    transform: Transform
    geometry: tuple[Primitive, ...]
    annotations: tuple[Annotation, ...]
    section: tuple[Point, ...]

    def section_box(self) -> Box:
        return _bounds([self.transform(p) for p in self.section])


@dataclass(frozen=True)
class Region:
    """A named area of the sheet (a table, the title block, a view) used for the layout and its checks."""

    name: str
    box: Box


@dataclass(frozen=True)
class Sheet:
    """The drawing model. ``underlay``: drawn first (the draft watermark); ``items``: the sheet's own primitives
    (frame, title block, tables, notes, view titles), in paper mm."""

    width: float
    height: float
    title: str
    scale: float
    scale_text: str
    views: tuple[View, ...]
    items: tuple[Primitive, ...]
    underlay: tuple[Primitive, ...]
    regions: tuple[Region, ...]
    draft: bool
    callouts: tuple[dict, ...] = field(default=())


# --------------------------------------------------------------------------------------------------------- numbers


def drawing_number(value: str | float | Decimal) -> str:
    """The text of a computed reference value (the edge thickness): its exact decimal text rounded half up to
    ``MAX_DECIMALS`` decimals only when it has more; no exponent, no trailing zeros (``"12.42450612"`` ->
    ``"12.4245"``, ``2 * 12.7`` -> ``"25.4"``). Values the model states print exactly (``exact_number``)."""

    number = value if isinstance(value, Decimal) else Decimal(value if isinstance(value, str) else repr(float(value)))
    exponent = number.as_tuple().exponent
    if isinstance(exponent, int) and -exponent > MAX_DECIMALS:
        number = number.quantize(Decimal(1).scaleb(-MAX_DECIMALS), rounding=ROUND_HALF_UP)
    return decimal_text(number)


def exact_number(value: str | Decimal) -> str:
    """The exact decimal text of a value the model states (``"5.000049"``, ``"1.50"`` -> ``"1.5"``): no rounding, no
    exponent, no trailing zeros."""

    return decimal_text(value if isinstance(value, Decimal) else Decimal(value))


def limits(nominal: str, tolerance: Tolerance) -> dict[str, str] | None:
    """The limits a tolerance gives a nominal, exact (``{"lower", "upper"}`` decimal texts, mm): ``mm`` adds
    ``+plus``/``-minus``, ``%`` scales by ``1 + plus/100`` and ``1 - minus/100``; ``None`` for an angle."""

    bounds = tolerance.limits(Decimal(nominal))
    return None if bounds is None else {"lower": decimal_text(bounds[0]), "upper": decimal_text(bounds[1])}


def _decimals(text: str) -> int:
    return len(text.split(".", 1)[1]) if "." in text else 0


def _twice(text: str) -> str:
    return exact_number(Decimal(text) * 2)


# --------------------------------------------------------------------------------------------------------- geometry


def _bounds(points: Iterable[Point]) -> Box:
    pts = list(points)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _union(boxes: Iterable[Box]) -> Box:
    bs = list(boxes)
    return min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)


def boxes_overlap(a: Box, b: Box, margin: float = 0.0) -> bool:
    return a[0] < b[2] + margin and b[0] < a[2] + margin and a[1] < b[3] + margin and b[1] < a[3] + margin


def primitive_box(item: Primitive, transform: Transform | None = None) -> Box:
    """The paper box of a primitive (``transform`` maps part coordinates for view geometry)."""

    t = transform or Transform.identity()
    if isinstance(item, Text):
        return item.box()
    if isinstance(item, Hatch):
        return _bounds(t(p) for p in item.boundary)
    if isinstance(item, Arc):
        points = [t(p) for p in _arc_samples(item, 64)]
        return _bounds(points)
    return _bounds(t(p) for p in item.points)


def _arc_samples(arc: Arc, count: int) -> list[Point]:
    sweep = (arc.end_deg - arc.start_deg) % 360.0 or 360.0
    return [(arc.center[0] + arc.radius * math.cos(math.radians(arc.start_deg + sweep * i / count)),
             arc.center[1] + arc.radius * math.sin(math.radians(arc.start_deg + sweep * i / count)))
            for i in range(count + 1)]


def _refine(f: Callable[[float], float], lo: float, hi: float, tol: float, depth: int = 0) -> list[float]:
    mid = 0.5 * (lo + hi)
    flo, fhi, fmid = f(lo), f(hi), f(mid)
    q1, q3 = 0.5 * (lo + mid), 0.5 * (mid + hi)
    off = max(abs(fmid - 0.5 * (flo + fhi)), abs(f(q1) - 0.5 * (flo + fmid)), abs(f(q3) - 0.5 * (fmid + fhi)))
    if depth >= 14 or off <= tol:
        return [lo]
    return _refine(f, lo, mid, tol, depth + 1) + _refine(f, mid, hi, tol, depth + 1)


def _sample(f: Callable[[float], float], a: float, b: float, breaks: Sequence[float] = ()) -> list[Point]:
    """Points ``(f(t), t)`` from ``t = a`` to ``b`` whose chords stay within ``CHORD_MM`` of the curve."""

    knots = sorted({a, b, *[x for x in breaks if a < x < b]})
    ts: list[float] = []
    for lo, hi in zip(knots, knots[1:]):
        for i in range(16):
            ts += _refine(f, lo + (hi - lo) * i / 16, lo + (hi - lo) * (i + 1) / 16, CHORD_MM)
    ts.append(b)
    return [(f(t), t) for t in ts]


class _Profile:
    """One surface in one section plane: its height ``u(t)`` and the primitives that draw it."""

    def __init__(self, surface: LensSurface, plane: str, half: float) -> None:
        self.surface = surface
        self.plane = plane
        self.half = half
        self.edge = half
        if surface.edge is not None:
            hx, hy = surface.edge.half_widths
            e = hx if surface.edge.shape == CIRCLE or plane == "XZ" else hy
            self.edge = min(e, half)
        axis = surface.cylinder_axis
        self.straight = surface.is_plane or (axis == "X" and plane == "XZ") or (axis == "Y" and plane == "YZ")

    def point(self, t: float) -> tuple[float, float]:
        return (t, 0.0) if self.plane == "XZ" else (0.0, t)

    def u(self, t: float) -> float:
        z = self.surface.z(*self.point(t))
        if z is None:
            # at the very rim of a hemisphere the conic's root can round below zero
            z = self.surface.z(*self.point(t * (1.0 - 1e-12)))
        if z is None:
            raise ValueError(f"surface {self.surface.surface_id} is not defined at {abs(t):g} mm from the axis")
        return z

    def primitives(self) -> list[Primitive]:
        s, half, e = self.surface, self.half, self.edge
        if self.straight:
            u0 = self.u(0.0)
            return [Polyline(((u0, -half), (u0, half)), "OUTLINE")]
        items: list[Primitive] = []
        if s.is_sphere and s.radius_text is not None:
            r = float(s.radius_text)
            a = math.degrees(math.asin(min(1.0, e / abs(r))))
            centre = (s.vertex_z_mm + r, 0.0)
            start, end = (180.0 - a, 180.0 + a) if r > 0 else (-a, a)
            items.append(Arc(centre, abs(r), start, end, "OUTLINE"))
        else:
            items.append(Polyline(tuple(self.profile_points(-e, e)), "OUTLINE"))
        if e < half:
            ue = self.u(e)
            items.append(Polyline(((ue, e), (ue, half)), "OUTLINE"))
            items.append(Polyline(((ue, -half), (ue, -e)), "OUTLINE"))
        return items

    def profile_points(self, a: float, b: float) -> list[Point]:
        breaks = [0.0, -self.edge, self.edge]
        return _sample(self.u, a, b, breaks)


class _Section:
    """A part's section in one plane (part coordinates u = z, v = t)."""

    def __init__(self, part: LensPart, plane: str) -> None:
        hx, hy = part.outline.half_widths
        self.plane = plane
        self.half = hx if part.outline.shape == CIRCLE or plane == "XZ" else hy
        self.front = _Profile(part.front, plane, self.half)
        self.back = _Profile(part.back, plane, self.half)
        h = self.half
        front = self.front.profile_points(-h, h) if not self.front.straight else [(self.front.u(0), -h),
                                                                                    (self.front.u(0), h)]
        back = self.back.profile_points(-h, h) if not self.back.straight else [(self.back.u(0), -h),
                                                                                (self.back.u(0), h)]
        self.boundary = tuple(list(reversed(front)) + back)
        self.box = _bounds(self.boundary)

    def geometry(self) -> list[Primitive]:
        h = self.half
        uf, ub = self.front.u(h), self.back.u(h)
        ufl, ubl = self.front.u(-h), self.back.u(-h)
        items: list[Primitive] = [Hatch(self.boundary, "HATCH")]
        items += self.front.primitives() + self.back.primitives()
        items.append(Polyline(((uf, h), (ub, h)), "OUTLINE"))
        items.append(Polyline(((ufl, -h), (ubl, -h)), "OUTLINE"))
        return items


# ------------------------------------------------------------------------------------------------------ annotations


def _arrow(tip: Point, toward: Point) -> Fill:
    """A filled arrowhead with its tip at ``tip``, pointing away from ``toward`` (paper)."""

    dx, dy = tip[0] - toward[0], tip[1] - toward[1]
    n = math.hypot(dx, dy) or 1.0
    dx, dy = dx / n, dy / n
    base = (tip[0] - ARROW * dx, tip[1] - ARROW * dy)
    return Fill((tip, (base[0] - ARROW_HALF * dy, base[1] + ARROW_HALF * dx),
                 (base[0] + ARROW_HALF * dy, base[1] - ARROW_HALF * dx)), "DIMENSION")


def _tolerance_suffix(tolerance: Tolerance | None) -> str:
    return "" if tolerance is None else " " + tolerance.text()


def _linear(view_t: Transform, *, feature: str, p1: Point, p2: Point, direction: str, line_paper: float,
            prefix: str, nominal: str, tolerance: Tolerance | None, reference: bool, value_mm: float,
            side: int, stated: bool = True, crossing: Sequence[float] = ()) -> Annotation:
    """A linear dimension between two feature points of a view. ``line_paper``: the dimension line's paper x (``V``)
    or y (``H``); ``side``: the side its extension lines leave the part toward (+1 right/up, -1 left/down);
    ``crossing``: where the extension lines of the dimensions farther out cross this one's line (paper), which its
    text keeps clear of."""

    body = prefix + nominal + _tolerance_suffix(tolerance)
    text = f"({body})" if reference else body
    a, b = view_t(p1), view_t(p2)
    g: list[Primitive] = []
    if direction == "V":
        e1, e2 = (line_paper, a[1]), (line_paper, b[1])
        g.append(Polyline((a, (line_paper + side * EXTENSION, a[1])), "DIMENSION"))
        g.append(Polyline((b, (line_paper + side * EXTENSION, b[1])), "DIMENSION"))
    else:
        e1, e2 = (a[0], line_paper), (b[0], line_paper)
        g.append(Polyline((a, (a[0], line_paper + side * EXTENSION)), "DIMENSION"))
        g.append(Polyline((b, (b[0], line_paper + side * EXTENSION)), "DIMENSION"))
    span = math.dist(e1, e2)
    k = 1 if direction == "V" else 0
    lo, hi = (e1, e2) if e1[k] <= e2[k] else (e2, e1)
    rotation = 90.0 if direction == "V" else 0.0
    probe = Text((0.0, 0.0), text, TEXT_HEIGHT, "DIMENSION", align="center", rotation=rotation)
    if span >= 2 * ARROW + 2.0:
        g.append(Polyline((lo, hi), "DIMENSION"))
        g.append(_arrow(lo, hi))
        g.append(_arrow(hi, lo))
    else:
        out_lo = (lo[0], lo[1] - ARROW - 2.0) if k else (lo[0] - ARROW - 2.0, lo[1])
        out_hi = (hi[0], hi[1] + ARROW + 2.0) if k else (hi[0] + ARROW + 2.0, hi[1])
        g.append(Polyline((out_lo, hi), "DIMENSION"))
        g.append(Polyline((lo, out_hi), "DIMENSION"))
        g.append(_arrow(lo, out_lo))
        g.append(_arrow(hi, out_hi))
    room = span - 2 * ARROW - 2.0
    mid = 0.5 * (lo[k] + hi[k])
    # the text sits above (H) or left of (V) the dimension line, centred. When it is wider than the room between the
    # arrows: on the side away from the part it stays centred, clear of the extension lines' overshoot; on the side
    # toward the part (where the extension lines run) it moves beyond the upper (V) or right (H) end of the line. It
    # moves there too, and past the last of them, where the extension lines of dimensions farther out would cross it
    text_side = 1 if direction == "H" else -1
    offset = TEXT_GAP
    text_line: Polyline | None = None
    # the room at each end of a moved text: the font a CAD program puts in Helvetica's place runs up to 1/7 wider
    spare = probe.width / 14.0

    def crossed(centre: float) -> bool:
        return any(abs(at - centre) < 0.5 * probe.width + spare + 0.5 for at in crossing)

    if probe.width > room:
        if text_side == side and not crossed(mid):
            offset = EXTENSION + TEXT_GAP
        else:
            start = hi[k] + (ARROW + 2.0 if span < 2 * ARROW + 2.0 else 1.5) + spare
            if crossed(start + 0.5 * probe.width):
                start = max(start, max(crossing) + 1.5 + spare)
            far = start + probe.width + spare + 1.0
            text_line = Polyline((hi, (hi[0], far) if k else (far, hi[1])), "DIMENSION")
            g.append(text_line)
            mid = start + 0.5 * probe.width
    if direction == "V":
        label = Text((line_paper - offset, mid), text, TEXT_HEIGHT, "DIMENSION", align="center", rotation=90.0)
    else:
        label = Text((mid, line_paper + offset), text, TEXT_HEIGHT, "DIMENSION", align="center")
    g.append(label)
    line_at = view_t.inverse((line_paper, line_paper))[0 if direction == "V" else 1]
    return Annotation(feature=feature, kind="LINEAR", text=text, value_mm=value_mm, tolerance=tolerance,
                      graphics=tuple(g), label=label, p1=p1, p2=p2, direction=direction, line_at=line_at,
                      prefix=prefix, nominal=nominal, decimals=_decimals(nominal), reference=reference,
                      stated=stated, text_line=text_line)


def _leader(view_t: Transform, *, feature: str, tip: Point, knee: Point, side: int, text: str,
            value_mm: float | None, tolerance: Tolerance | None, nominal: str = "") -> Annotation:
    """A leader from a feature point (part coordinates) to a knee (paper) and a shoulder under the text, which reads
    away from the part (``side`` -1: to the left, +1: to the right)."""

    a = view_t(tip)
    probe = Text((0.0, 0.0), text, TEXT_HEIGHT, "DIMENSION")
    end = (knee[0] + side * (probe.width + 2.0), knee[1])
    label = Text((knee[0] + side * 1.0, knee[1] + TEXT_GAP), text, TEXT_HEIGHT, "DIMENSION",
                 align="left" if side > 0 else "right")
    g: list[Primitive] = [Polyline((a, knee, end), "DIMENSION"), _arrow(a, knee), label]
    points = (tip, view_t.inverse(knee), view_t.inverse(end))
    return Annotation(feature=feature, kind="LEADER", text=text, value_mm=value_mm, tolerance=tolerance,
                      graphics=tuple(g), label=label, points=points, nominal=nominal, decimals=_decimals(nominal))


def _radius_text(surface: LensSurface, spec: PartSpec, profile: _Profile,
                 other_plane: str | None) -> tuple[str, str, float | None, str]:
    """(feature, text, value, exact nominal text) of a surface's leader callout in a view."""

    sid = surface.surface_id
    if surface.is_plane:
        return f"radius:{sid}", f"{sid}  PL", None, ""
    if profile.straight:
        return f"surface:{sid}:{profile.plane}", f"{sid}  CYL, see section {other_plane}", None, ""
    tol = spec.surface(sid).radius_tolerance
    words = [sid, ""]
    value, nominal = None, ""
    if surface.radius_text is not None:
        nominal = exact_number(surface.radius_text.lstrip("-+"))
        value = float(nominal)
        words.append(f"R {nominal}{_tolerance_suffix(tol)} {surface.convexity}")
    if surface.is_aspheric:
        words.append("ASPH")
    if not surface.rotational:
        words.append("CYL")
    return f"radius:{sid}", " ".join(words), value, nominal


def _view(part: LensPart, spec: PartSpec, plane: str, transform: Transform, first: bool,
          other_plane: str | None) -> View:
    sec = _Section(part, plane)
    t = transform
    h = sec.half
    umin, vmin, umax, vmax = sec.box
    left, bottom = t((umin, vmin))
    right, top = t((umax, vmax))
    geometry = sec.geometry()
    overshoot = 4.0 / t.scale
    geometry.append(Polyline(((umin - overshoot, 0.0), (umax + overshoot, 0.0)), "CENTER"))
    annotations: list[Annotation] = []
    view_key = "" if part.rotational else f":{'X' if plane == 'XZ' else 'Y'}"

    # vertical dimensions: the front surface's on the left, the back's and the outline on the right, smallest nearest
    def outline_widths(surface_outline: Outline | None) -> tuple[str, str] | None:
        if surface_outline is None:
            return None
        if surface_outline.shape == CIRCLE:
            return ("circle", surface_outline.half_widths_text[0]) if first else None
        return ("rect", surface_outline.half_widths_text[0 if plane == "XZ" else 1])

    def vertical_items(profile: _Profile) -> list[tuple[float, dict[str, Any]]]:
        s = profile.surface
        items = []
        ca = outline_widths(s.clear_aperture)
        if ca is not None:
            shape, half_text = ca
            half_v = min(float(half_text), h)
            items.append((half_v, dict(feature=f"clear_aperture:{s.surface_id}" + ("" if shape == "circle" else
                                                                                   view_key),
                                       half=half_v, u=profile.u(half_v),
                                       prefix="Øe " if shape == "circle" else "CA ", nominal=_twice(half_text),
                                       tolerance=None, reference=False)))
        edge = outline_widths(s.edge)
        if edge is not None and profile.edge < h:
            shape, half_text = edge
            items.append((profile.edge, dict(feature=(f"edge_diameter:{s.surface_id}" if shape == "circle" else
                                                      f"edge_width:{s.surface_id}{view_key}"),
                                             half=profile.edge, u=profile.u(profile.edge),
                                             prefix="Ø" if shape == "circle" else "", nominal=_twice(half_text),
                                             tolerance=None, reference=True)))
        return sorted(items, key=lambda item: item[0])

    left_items = vertical_items(sec.front)
    right_items = vertical_items(sec.back)
    if part.outline.shape == CIRCLE:
        if first:
            right_items.append((h, dict(feature="outline_diameter", half=h, u=sec.back.u(h), prefix="Ø",
                                        nominal=_twice(part.outline.half_widths_text[0]),
                                        tolerance=spec.outline_tolerance, reference=False)))
    else:
        i = 0 if plane == "XZ" else 1
        right_items.append((h, dict(feature="outline_width" + view_key.replace(":", "_").lower(), half=h,
                                    u=sec.back.u(h), prefix="", nominal=_twice(part.outline.half_widths_text[i]),
                                    tolerance=spec.outline_tolerance, reference=False)))
    for side, items, base in ((-1, left_items, left), (1, right_items, right)):
        for n, (_, d) in enumerate(items):
            line = base + side * (DIM_FIRST + DIM_STEP * n)
            crossing = [t((0.0, sign * half))[1] for half, _ in items[n + 1:] for sign in (1, -1)]
            annotations.append(_linear(t, feature=d["feature"], p1=(d["u"], d["half"]), p2=(d["u"], -d["half"]),
                                       direction="V", line_paper=line, prefix=d["prefix"], nominal=d["nominal"],
                                       tolerance=d["tolerance"], reference=d["reference"],
                                       value_mm=float(Decimal(d["nominal"])), side=side, crossing=crossing))

    # horizontal dimensions: the centre thickness below, the edge thickness (reference) above
    chamfers = [(s, spec.surface(s.surface_id).chamfer) for s in part.surfaces]
    chamfers = [(s, c) for s, c in chamfers if c is not None and not c.none and c.width_text is not None]
    centre: list[Annotation] = []
    if first:
        ct = exact_number(part.centre_thickness_text)
        below = bottom - DIM_FIRST - (4.0 if chamfers else 0.0)
        centre.append(_linear(t, feature="centre_thickness", p1=(part.front.vertex_z_mm, 0.0),
                              p2=(part.back.vertex_z_mm, 0.0), direction="H", line_paper=below, prefix="",
                              nominal=ct, tolerance=spec.centre_thickness_tolerance, reference=False,
                              value_mm=float(Decimal(ct)), side=-1))
    clear = _Clearance(t, geometry, sec.boundary, [*annotations, *centre])

    def place(options: Iterator[Annotation], preferred: Callable[[Annotation], bool] = lambda a: True) -> None:
        """The first option whose text meets nothing and whose lines cross no other text (else the first one), a
        ``preferred`` one before any other."""

        first_option = next(options)
        chosen = first_free = None
        for a in chain([first_option], options):
            if clear.free(a):
                first_free = first_free or a
                if preferred(a):
                    chosen = a
                    break
        chosen = chosen or first_free or first_option
        clear.add(chosen)
        annotations.append(chosen)

    # the edge thickness is on the first line above the part, or above the texts that stand beside it there
    uf, ub = sec.front.u(h), sec.back.u(h)
    et = drawing_number(ub - uf)
    text_top = max([top] + [a.label.box()[3] for a in annotations])
    place(_linear(t, feature="edge_thickness" + ("" if part.rotational else f":{plane}"), p1=(uf, h), p2=(ub, h),
                  direction="H", line_paper=line, prefix="", nominal=et, tolerance=None, reference=True,
                  value_mm=ub - uf, side=1, stated=False)
          for line in (top + DIM_FIRST, max(top + DIM_FIRST, text_top + TEXT_GAP + 1.0)))
    annotations += centre

    # leaders: each surface's radius above, the protective chamfers below, each at the first knee (outward, then
    # higher or lower) where it crosses no other annotation and its text meets nothing. A radius with no free knee
    # above goes below, and either one, last, beside the part beyond its vertical dimensions. A radius leader reaches
    # its surface through the air, not through the glass of a concave surface's rim, where a knee allows it
    top_text = max([top] + [a.label.box()[3] for a in annotations])
    low = min([bottom] + [a.label.box()[1] for a in annotations if a.direction == "V"])
    drops = (6.0, 12.0, 18.0, 24.0)

    def beside(side: int) -> list[Point]:
        count = len(left_items if side < 0 else right_items)
        x = (left if side < 0 else right) + side * (DIM_FIRST + DIM_STEP * count)
        return [(x, bottom + (top - bottom) * i / 8 - TEXT_HEIGHT) for i in range(8, -1, -1)]

    def through_air(a: Annotation) -> bool:
        (u0, v0), (u1, v1) = a.points[:2]
        surface, side = (sec.front, -1) if u1 < u0 else (sec.back, 1)
        # from the tip to the rim's height (or the knee), the leader's distance from the surface, up to 1 mm of paper
        end = (math.copysign(h, v1) - v0) / (v1 - v0) if abs(v1) > h else 1.0
        return all(side * (u0 + f * end * (u1 - u0) - surface.u(v0 + f * end * (v1 - v0))) * t.scale >= f
                   for f in (i / 32 for i in range(1, 33)))

    for side, profile in ((-1, sec.front), (1, sec.back)):
        s = profile.surface
        feature, text, value, nominal = _radius_text(s, spec, profile, other_plane)
        tp = 0.55 * profile.edge
        if s.clear_aperture is not None:
            tp = min(tp, 0.55 * min(s.clear_aperture.half_widths))
        tol = spec.surface(s.surface_id).radius_tolerance if feature.startswith("radius:") and value else None
        x0 = left if side < 0 else right
        knees = [(tp, (x0 + side * dx, top_text + dy)) for dy in drops[:3] for dx in (3.0, 8.0, 14.0, 20.0, 28.0)]
        knees += [(-tp, (x0 + side * dx, low - dy)) for dy in drops for dx in (3.0, 8.0, 14.0, 20.0, 28.0)]
        knees += [(tp, knee) for knee in beside(side)]
        place((_leader(t, feature=feature, tip=(profile.u(v), v), knee=knee, side=side, text=text, value_mm=value,
                       tolerance=tol, nominal=nominal) for v, knee in knees), through_air)
    if first:
        for s, chamfer in chamfers:
            assert chamfer is not None and chamfer.width_text is not None
            front = s is part.front
            corner = ((sec.front if front else sec.back).u(-h), -h)
            side = -1 if front else 1
            x0 = left if front else right
            corners = [(x0 + side * dx, low - dy) for dy in drops for dx in (3.0, 8.0, 14.0, 20.0)]
            place(_leader(t, feature=f"chamfer:{s.surface_id}", tip=corner, knee=knee, side=side,
                          text=f"{s.surface_id}  chamfer {chamfer.text()}", value_mm=float(chamfer.width_text),
                          tolerance=chamfer.width_tolerance, nominal=exact_number(chamfer.width_text))
                  for knee in corners + beside(side)[::-1])
    title = f"SECTION {plane} ({'y' if plane == 'XZ' else 'x'} = 0)"
    return View(plane=plane, title=title, transform=t, geometry=tuple(geometry), annotations=tuple(annotations),
                section=sec.boundary)


class _Clearance:
    """What a new annotation of a view must keep clear of: the section, the part's lines and the annotations placed
    so far (their texts and lines)."""

    def __init__(self, transform: Transform, geometry: Sequence[Primitive], section: Sequence[Point],
                 annotations: Sequence[Annotation]) -> None:
        self.section = _bounds(transform(p) for p in section)
        self.lines: list[tuple[str, tuple[Point, Point]]] = []
        for item in geometry:
            if not isinstance(item, Hatch):
                self.lines += [("geometry", seg) for seg in _segments(item, transform)]
        self.labels: list[tuple[str, Box]] = []
        for a in annotations:
            self.add(a)

    def add(self, annotation: Annotation) -> None:
        self.labels.append((annotation.feature, _shrink(annotation.label.box(), -0.5)))
        for item in annotation.graphics:
            self.lines += [(annotation.feature, seg) for seg in _segments(item, Transform.identity())]

    def free(self, annotation: Annotation) -> bool:
        box = _shrink(annotation.label.box(), -0.5)
        if boxes_overlap(box, self.section) or any(boxes_overlap(box, b) for _, b in self.labels):
            return False
        if any(segment_hits_box(p, q, box) for _, (p, q) in self.lines):
            return False
        own = [seg for item in annotation.graphics for seg in _segments(item, Transform.identity())]
        if any(segment_hits_box(p, q, _shrink(annotation.label.box(), 0.05)) for p, q in own):
            return False
        return not any(segment_hits_box(p, q, b) for p, q in own for _, b in self.labels)


def view_box(view: View) -> Box:
    """The paper box of a view: its geometry and annotations (without its title)."""

    boxes = [primitive_box(item, view.transform) for item in view.geometry]
    boxes += [primitive_box(item) for a in view.annotations for item in a.graphics]
    return _union(boxes)


# -------------------------------------------------------------------------------------------------------- the sheet


#: one number as a drawing prints it: digits with decimal or thousands separators, an exponent, a percent
_NUMBER = r"\d+(?:[.,]\d+)*(?:[eE][+\-]?\d+)?%?"
#: a number with its sign, or numbers joined into one value (a range ``400-700``, a count ``3×0.16``): ``wrap`` never
#: breaks inside one
NUMBER = re.compile(rf"[+\-±]?{_NUMBER}(?:[-–×]{_NUMBER})*")


def _cuts(word: str) -> list[int]:
    """Where a word may break, preferred first: after a ``/`` (between the two limits of a tolerance), then between
    any two characters that are not inside one number."""

    inside = {i for m in NUMBER.finditer(word) for i in range(m.start() + 1, m.end())}
    allowed = [i for i in range(1, len(word)) if i not in inside]
    return [i for i in allowed if word[i - 1] == "/"] + [i for i in allowed if word[i - 1] != "/"]


def wrap(text: str, width: float, height: float = TEXT_HEIGHT, bold: bool = False, *,
         whole_numbers: bool = True) -> list[str]:
    """The text (as the PDF prints it) broken into lines no wider than ``width`` mm, at spaces; a word longer than a
    line breaks after a ``/``, else between characters, but never inside a number (``NUMBER``): a number wider than
    the line stays whole on its own line and overflows it (``layout_problems`` reports a text wider than its
    ``limit``). ``whole_numbers`` False (identifiers: a part number, a project name) breaks digits like letters."""

    return list(_wrapped(text, width, height, bold, whole_numbers))


@lru_cache(maxsize=2048)  # the same texts are wrapped again for every scale tried
def _wrapped(text: str, width: float, height: float, bold: bool, whole_numbers: bool) -> tuple[str, ...]:
    lines: list[str] = []
    line = ""
    for word in pdf.printable(text).split(" "):
        candidate = word if not line else f"{line} {word}"
        if pdf.text_width(candidate, height, bold) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
        while pdf.text_width(word, height, bold) > width:
            cuts = _cuts(word) if whole_numbers else list(range(1, len(word)))
            fitting = [c for c in cuts if pdf.text_width(word[:c], height, bold) <= width]
            if fitting:
                slash = [c for c in fitting if word[c - 1] == "/"]
                cut = max(slash) if slash else max(fitting)
            elif cuts:
                # the shortest unbreakable start (a number, with the "/" after it): it overflows the line
                cut = min(cuts)
                cut += word[cut:cut + 1] == "/"
                if cut >= len(word):
                    break
            else:
                break
            lines.append(word[:cut])
            word = word[cut:]
        line = word
    lines.append(line)
    return tuple(lines)


def _pitch(height: float) -> float:
    return LINE_PITCH * height


class _Block:
    """A block of the sheet's text column: measured at a width, then drawn at a place."""

    def __init__(self, name: str, draw: Callable[[float, float, float], tuple[list[Primitive], float]]) -> None:
        self.name = name
        self._draw = draw

    def height(self, width: float) -> float:
        return self._draw(0.0, 0.0, width)[1]

    def draw(self, x: float, top: float, width: float) -> list[Primitive]:
        return self._draw(x, top, width)[0]


def _table(x: float, top: float, widths: Sequence[float], rows: Sequence[Sequence[str]], *, header: bool = True,
           bold_first_column: bool = False) -> tuple[list[Primitive], float]:
    """A ruled table: each cell's text wrapped to its column; returns its primitives and height."""

    pad = CELL_PAD
    pitch = _pitch(TEXT_HEIGHT)
    items: list[Primitive] = []
    y = top
    xs = [x]
    for w in widths:
        xs.append(xs[-1] + w)
    row_tops = [y]
    for r, row in enumerate(rows):
        bold_row = header and r == 0
        cells = [wrap(str(cell), widths[c] - 2 * pad, TEXT_HEIGHT, bold_row or (bold_first_column and c == 0))
                 for c, cell in enumerate(row)]
        lines = max(len(c) for c in cells)
        height = lines * pitch + 2 * pad - (pitch - TEXT_HEIGHT * 1.3)
        for c, cell_lines in enumerate(cells):
            for i, line in enumerate(cell_lines):
                baseline = y - pad - TEXT_HEIGHT - i * pitch
                items.append(Text((xs[c] + pad, baseline), line, TEXT_HEIGHT, "TABLE",
                                  bold=bold_row or (bold_first_column and c == 0), limit=widths[c] - 2 * pad))
        y -= height
        row_tops.append(y)
    for yy in row_tops:
        items.append(Polyline(((xs[0], yy), (xs[-1], yy)), "TABLE"))
    for xx in xs:
        items.append(Polyline(((xx, row_tops[0]), (xx, row_tops[-1])), "TABLE"))
    return items, top - y


def _heading(x: float, top: float, text: str, width: float) -> tuple[list[Primitive], float]:
    lines = wrap(text, width, TITLE_HEIGHT, True)
    items: list[Primitive] = [Text((x, top - TITLE_HEIGHT - i * _pitch(TITLE_HEIGHT)), line, TITLE_HEIGHT, "TEXT",
                                   bold=True, limit=width) for i, line in enumerate(lines)]
    return items, len(lines) * _pitch(TITLE_HEIGHT) + 0.5


def _column_widths(width: float, columns: Sequence[Sequence[str]]) -> list[float]:
    """The widths of a table's columns: equal, but a column holding a number that needs more gets what it needs and
    the others share the rest (equal again when the numbers need more than the table has)."""

    # wrapped at no width at all, a cell breaks everywhere it may: what is left is its numbers
    least = [max((pdf.text_width(piece, TEXT_HEIGHT) for cell in column for piece in wrap(cell, 0.0)), default=0.0)
             + 2 * CELL_PAD + 0.1 for column in columns]
    share = width / len(columns)
    if sum(least) > width:
        return [share] * len(columns)
    wide: dict[int, float] = {}
    while more := [c for c in range(len(columns)) if c not in wide and least[c] > share]:
        wide.update((c, least[c]) for c in more)
        share = (width - sum(wide.values())) / max(1, len(columns) - len(wide))
    return [wide.get(c, share) for c in range(len(columns))]


def _iso_table_block(tables: dict) -> _Block:
    iso = tables.get("iso_table") or {}
    columns = [str(c) for c in iso.get("columns", ["Left surface", "Material", "Right surface"])]
    rows = [[str(cell) for cell in row] for row in iso.get("rows", [])]

    def draw(x: float, top: float, width: float) -> tuple[list[Primitive], float]:
        labels = [row[0] for row in rows] if rows else [""]
        first = min(max(pdf.text_width(label, TEXT_HEIGHT, True) for label in labels) + 3.0, 0.22 * width)
        first = max(first, 12.0)
        rest = _column_widths(width - first, [[row[c] for row in rows if c < len(row)] for c in (1, 2, 3)])
        items, height = _heading(x, top, "ISO 10110 SPECIFICATION", width)
        cells, th = _table(x, top - height, [first, *rest], [[""] + columns] + rows,
                           bold_first_column=True)
        return items + cells, height + th

    return _Block("iso_table", draw)


def _asphere_block(table: dict, name: str = "asphere") -> _Block:
    """The table of an asphere, or of a diffractive structure (``name``)."""

    def draw(x: float, top: float, width: float) -> tuple[list[Primitive], float]:
        title = str(table.get("title") or f"Asphere {table.get('surface_id', '')}")
        items, height = _heading(x, top, title, width)
        equation = str(table.get("equation") or "")
        if equation:
            for line in wrap(equation, width):
                items.append(Text((x, top - height - TEXT_HEIGHT), line, TEXT_HEIGHT, "TABLE", limit=width))
                height += _pitch(TEXT_HEIGHT)
            height += 0.8
        rows = [[str(c) for c in row] for row in table.get("rows", [])]
        if rows:
            w0 = min(max(pdf.text_width(r[0], TEXT_HEIGHT, True) for r in rows) + 3.0, 0.3 * width)
            w2 = min(max(pdf.text_width(r[2] if len(r) > 2 else "", TEXT_HEIGHT) for r in rows) + 3.0, 0.3 * width)
            w2 = max(w2, 10.0)
            cells, th = _table(x, top - height, [w0, width - w0 - w2, w2],
                               [(r + ["", "", ""])[:3] for r in rows], header=False, bold_first_column=True)
            items += cells
            height += th
        return items, height

    return _Block(f"{name}:{table.get('surface_id', '')}", draw)


def _notes_block(notes: Sequence[str]) -> _Block:
    def draw(x: float, top: float, width: float) -> tuple[list[Primitive], float]:
        items, height = _heading(x, top, "NOTES", width)
        for n, note in enumerate(notes, start=1):
            number = f"{n}."
            indent = 6.0
            items.append(Text((x, top - height - TEXT_HEIGHT), number, TEXT_HEIGHT, "TEXT"))
            for line in wrap(str(note), width - indent):
                items.append(Text((x + indent, top - height - TEXT_HEIGHT), line, TEXT_HEIGHT, "TEXT",
                                  limit=width - indent))
                height += _pitch(TEXT_HEIGHT)
            height += 0.6
        return items, height

    return _Block("notes", draw)


def _missing_block(missing: Sequence[str]) -> _Block:
    def draw(x: float, top: float, width: float) -> tuple[list[Primitive], float]:
        pad = 2.0
        inner = width - 2 * pad
        items, height = _heading(x + pad, top - pad, "MISSING PRODUCTION DATA", inner)
        height += pad
        intro = "This drawing is a quotation draft: the spec does not state these required values."
        for line in wrap(intro, inner):
            items.append(Text((x + pad, top - height - TEXT_HEIGHT), line, TEXT_HEIGHT, "TEXT", limit=inner))
            height += _pitch(TEXT_HEIGHT)
        entries = [f"- {m}" for m in missing]
        widest = max((pdf.text_width(e, TEXT_HEIGHT) for e in entries), default=0.0)
        columns = max(1, min(3, int(inner // (widest + 4.0)) if widest else 1))
        col_w = inner / columns
        per_column = math.ceil(len(entries) / columns) if entries else 0
        used = 0.0
        for c in range(columns):
            col_height = 0.0
            for entry in entries[c * per_column:(c + 1) * per_column]:
                for line in wrap(entry, col_w - 2.0):
                    items.append(Text((x + pad + c * col_w, top - height - col_height - TEXT_HEIGHT), line,
                                      TEXT_HEIGHT, "TEXT", limit=col_w - 2.0))
                    col_height += _pitch(TEXT_HEIGHT)
            used = max(used, col_height)
        height += used + pad
        items.append(Polyline(((x, top), (x + width, top), (x + width, top - height), (x, top - height)), "FRAME",
                              closed=True))
        return items, height

    return _Block("missing", draw)


def _title_block(part: LensPart, spec: PartSpec, context: DrawingContext, scale_text: str,
                 draft: bool) -> tuple[list[Primitive], Box]:
    x0 = FRAME[2] - TITLE_BLOCK_WIDTH
    material = spec.material_designation or part.material.material_id + (
        f" ({part.material.maker})" if part.material.maker else "")
    title = spec.title or part.source.display_name or part.source.description
    if not title:
        title = f"Lens element {part.element_id}"
    elif not spec.title and (part.group or part.source.member_id or ":" in part.element_id):
        title = f"{title}, element {part.element_id}"
    sha = context.project_sha256[:12]
    rows: list[list[tuple[str, str, float, bool]]] = [
        [("Title", title, 180.0, True)],
        [("Part number", spec.part_number, 80.0, True), ("Element", part.element_id, 60.0, False),
         ("Revision", spec.revision or "-", 40.0, False)],
        [("Material", material, 80.0, False), ("Part ID", part.part_id, 36.0, False), ("Scale", scale_text, 28.0, True),
         ("Sheet", SHEET_NAME, 18.0, False), ("Units", "mm", 18.0, False)],
        [("Drawing status", DRAFT_STATUS if draft else PRODUCTION, 120.0, True), ("Standard", STANDARD, 60.0, False)],
        [("Project", f"{context.project_name} (sha256 {sha})", 100.0, False),
         ("Generated by", f"os-optics-kit {context.kit_version}, os-optics {context.engine_version}", 80.0, False)],
    ]
    pad = 1.2
    label_h = TEXT_HEIGHT
    laid: list[tuple[float, list[tuple[str, list[str], float, bool, float]]]] = []
    for row in rows:
        cells = []
        row_h = 0.0
        for label, value, width, emphasised in row:
            vh = TITLE_HEIGHT if emphasised else TEXT_HEIGHT
            # identifiers (part number, element, project): long ones break anywhere, as before
            lines = wrap(value, width - 2 * pad, vh, emphasised, whole_numbers=False)
            cells.append((label, lines, width, emphasised, vh))
            row_h = max(row_h, pad + label_h + 1.6 + (len(lines) - 1) * _pitch(vh) + vh + pad + 0.6)
        laid.append((row_h, cells))
    total = sum(h for h, _ in laid)
    items: list[Primitive] = []
    top = FRAME[1] + total
    y = top
    for row_h, cells in laid:
        x = x0
        for label, lines, width, emphasised, vh in cells:
            items.append(Text((x + pad, y - pad - label_h), label, label_h, "TABLE", gray=0.35))
            for i, line in enumerate(lines):
                items.append(Text((x + pad, y - pad - label_h - 1.6 - vh - i * _pitch(vh)), line, vh, "TABLE",
                                  bold=emphasised))
            items.append(Polyline(((x, y), (x, y - row_h)), "TABLE"))
            x += width
        items.append(Polyline(((x0, y - row_h), (FRAME[2], y - row_h)), "TABLE"))
        y -= row_h
    items.append(Polyline(((x0, FRAME[1]), (x0, top), (FRAME[2], top)), "FRAME"))
    return items, (x0, FRAME[1], FRAME[2], top)


def _frame() -> list[Primitive]:
    l, b, r, t = FRAME
    w, h = SHEET_SIZE
    items: list[Primitive] = [Polyline(((l, b), (r, b), (r, t), (l, t)), "FRAME", closed=True)]
    # ISO 5457 centring marks, from the sheet's edge to the frame
    items += [Polyline(((w / 2, 0.0), (w / 2, b)), "FRAME"), Polyline(((w / 2, h), (w / 2, t)), "FRAME"),
              Polyline(((0.0, h / 2), (l, h / 2)), "FRAME"), Polyline(((w, h / 2), (r, h / 2)), "FRAME")]
    return items


def _watermark() -> list[Primitive]:
    cx, cy = 0.5 * (FRAME[0] + FRAME[2]), 0.5 * (FRAME[1] + FRAME[3]) + 20.0
    angle = 25.0
    a = math.radians(angle)
    lines = ["QUOTATION DRAFT", "NOT FOR PRODUCTION"]
    out: list[Primitive] = []
    for i, line in enumerate(lines):
        offset = (0.5 - i) * 26.0
        position = (cx - offset * math.sin(a), cy + offset * math.cos(a))
        out.append(Text(position, line, 18.0, "DRAFT", align="center", bold=True, rotation=angle, gray=0.86))
    return out


def _scale_text(scale: tuple[int, int]) -> str:
    return f"{scale[0]}:{scale[1]}"


def _fits(box: Box, region: Box) -> bool:
    return box[0] >= region[0] and box[1] >= region[1] and box[2] <= region[2] and box[3] <= region[3]


class DrawingDoesNotFit(ValueError):
    """The part's drawing cannot be laid out legibly on one A3 sheet (``problems``: what stays illegible)."""

    code = "DRAWING_DOES_NOT_FIT"

    def __init__(self, message: str, problems: list[str]) -> None:
        super().__init__(message)
        self.problems = problems


class DrawingNotExact(DrawingDoesNotFit):
    """A toleranced callout whose printed nominal is not the model's exact value: its limits would not be the
    specified limits around the solid's nominal."""

    code = "DIMENSION_NOT_EXACT"


def exact_nominals(part: LensPart, plane: str) -> dict[str, Decimal]:
    """The exact nominal (mm) of every feature a toleranced callout of a ``plane`` view may carry, from the model's
    decimal texts (diameters and widths are twice the stated half widths)."""

    hx, hy = (Decimal(t) for t in part.outline.half_widths_text)
    values = {"centre_thickness": Decimal(part.centre_thickness_text), "outline_diameter": 2 * hx,
              "outline_width_x": 2 * hx, "outline_width_y": 2 * hy,
              "outline_width": 2 * (hx if plane == "XZ" else hy)}
    for s in part.surfaces:
        if s.radius_text is not None:
            values[f"radius:{s.surface_id}"] = abs(Decimal(s.radius_text))
    return values


def nominal_problems(sheet: Sheet, part: LensPart, spec: PartSpec) -> list[str]:
    """Toleranced callouts whose printed nominal is not the model's exact value (``[]`` when every one is)."""

    problems = []
    for view in sheet.views:
        exact = exact_nominals(part, view.plane)
        for s in part.surfaces:
            chamfer = spec.surface(s.surface_id).chamfer
            if chamfer is not None and chamfer.width_text is not None:
                exact[f"chamfer:{s.surface_id}"] = Decimal(chamfer.width_text)
        for a in view.annotations:
            if a.tolerance is None:
                continue
            expected = exact.get(a.feature)
            if expected is None or not a.nominal or Decimal(a.nominal) != expected:
                problems.append(f"{a.feature} prints the nominal {a.nominal or '(none)'} with {a.tolerance.text()}; "
                                f"the model states {'(unknown)' if expected is None else decimal_text(expected)}")
    return problems


def layout(part: LensPart, spec: PartSpec, tables: dict, context: DrawingContext) -> Sheet:
    """The drawing model of a part: the sheet, the views, the tables and the title block at the largest ISO scale at
    which they are legible together (``layout_problems``); when none is, a layout that shows what is not.

    The title block is in the frame's lower right corner with a text column above it (the missing production data of
    a draft, the asphere and diffractive tables, the notes). The ISO 10110 table goes under the views (tried first) or into the text
    column; a block the column cannot hold goes above the views. The views take the left of the sheet, or the whole
    width under the text column, whichever holds them at the larger scale."""

    best: tuple[int, Sheet] | None = None
    for sheet in _sheets(part, spec, tables, context):
        problems = len(layout_problems(sheet))
        if not problems:
            return sheet
        if best is None or problems < best[0]:
            best = (problems, sheet)
    shown = next(_sheets(part, spec, tables, context, legible_texts=False), None) if best is None else best[1]
    if shown is None:
        reasons = _no_fit_problems(part, spec, tables, context)
        raise DrawingDoesNotFit(f"the views of {part.element_id} with their dimension texts do not fit a free "
                                f"area of the A3 sheet at any scale down to 1:50: " + "; ".join(reasons), reasons)
    return shown


def _planes(part: LensPart) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The part's section planes and the arrangements of their views to try."""

    return (("XZ",), ("row",)) if part.rotational else (("XZ", "YZ"), ("row", "column"))


def _sheets(part: LensPart, spec: PartSpec, tables: dict, context: DrawingContext,
            legible_texts: bool = True) -> Iterator[Sheet]:
    """Every sheet that holds the part's views, the largest scale first; with ``legible_texts``, only those whose
    tables, notes and title block are legible by themselves (no view changes them)."""

    planes, arrangements = _planes(part)
    draft = not spec.complete
    for scale in SCALES:
        for iso_place in ("bottom", "column"):
            text_items, text_regions, areas = _place_text(part, spec, tables, context, _scale_text(scale), iso_place)
            if legible_texts and _text_problems([i for i in text_items if isinstance(i, Text)], text_regions):
                continue
            for area in areas:
                for arrangement in arrangements:
                    views, titles = _place_views(part, spec, planes, scale[0] / scale[1], area, arrangement)
                    if views is None:
                        continue
                    yield Sheet(width=SHEET_SIZE[0], height=SHEET_SIZE[1], title=f"{spec.part_number} {part.element_id}",
                                scale=scale[0] / scale[1], scale_text=_scale_text(scale), views=tuple(views),
                                items=tuple(_frame() + text_items + titles),
                                underlay=tuple(_watermark()) if draft else (),
                                regions=(*text_regions, *(Region(f"view:{v.plane}", view_box(v)) for v in views)),
                                draft=draft, callouts=tuple(a.callout() for v in views for a in v.annotations))


def _place_text(part: LensPart, spec: PartSpec, tables: dict, context: DrawingContext, scale_text: str,
                iso_place: str) -> tuple[list[Primitive], list[Region], list[Box]]:
    """The title block, the text column and the ISO table (``iso_place``: ``bottom``, under the views, or ``column``);
    returns their primitives, their regions and the areas the views may take."""

    draft = not spec.complete
    iso = _iso_table_block(tables)
    column = [_missing_block(list(tables.get("missing") or spec.missing))] if draft else []
    if iso_place == "column":
        column.append(iso)
    column += [_asphere_block(a) for a in tables.get("asphere_tables", [])]
    column += [_asphere_block(d, "diffractive") for d in tables.get("diffractive_tables", [])]
    notes = [str(n) for n in tables.get("notes", [])]
    if notes:
        column.append(_notes_block(notes))

    l, b, r, t = FRAME
    gap = 5.0
    out: list[Primitive] = []
    regs: list[Region] = []
    tb_items, tb_box = _title_block(part, spec, context, scale_text, draft)
    out += tb_items
    regs.append(Region("title_block", tb_box))
    left_x0, left_x1 = l + gap, tb_box[0] - gap
    lw = left_x1 - left_x0
    floor_left = b + gap
    if iso_place == "bottom":
        h = iso.height(lw)
        out += iso.draw(left_x0, floor_left + h, lw)
        regs.append(Region(iso.name, (left_x0, floor_left, left_x1, floor_left + h)))
        floor_left += h + gap
    col_x0, col_x1 = tb_box[0] + gap, r - gap
    width = col_x1 - col_x0
    y = t - gap
    floor = tb_box[3] + gap
    spill_top = t - gap
    for block in column:
        h = block.height(width)
        if y - h >= floor:
            out += block.draw(col_x0, y, width)
            regs.append(Region(block.name, (col_x0, y - h, col_x1, y)))
            y -= h + gap
        else:
            h = block.height(lw)
            out += block.draw(left_x0, spill_top, lw)
            regs.append(Region(block.name, (left_x0, spill_top - h, left_x1, spill_top)))
            spill_top -= h + gap
    areas = [(left_x0, floor_left, left_x1, spill_top),
             (left_x0, max(floor_left, tb_box[3] + gap), r - gap, min(spill_top, y))]
    return out, regs, areas


#: room above a view for its title (paper mm)
TITLE_ROOM = 4.0 + TITLE_HEIGHT + 1.0
VIEW_SPACING = 12.0


def _probes(part: LensPart, spec: PartSpec, planes: Sequence[str],
            s: float) -> list[tuple[str, str | None, Box, View]]:
    """Each view at scale ``s`` at the origin: its plane, the other plane, its paper box with title room, the view."""

    probes = []
    for i, plane in enumerate(planes):
        other = planes[1 - i] if len(planes) == 2 else None
        v = _view(part, spec, plane, Transform((0.0, 0.0), s), i == 0, other)
        bx = view_box(v)
        probes.append((plane, other, (bx[0], bx[1], bx[2], bx[3] + TITLE_ROOM), v))
    return probes


def _need(probes: Sequence[tuple[str, str | None, Box, View]], arrangement: str) -> tuple[float, float]:
    """The paper width and height the views take in an arrangement (``_place_views``)."""

    boxes = [bx for _, _, bx, _ in probes]
    if arrangement == "row":
        return (sum(b[2] - b[0] for b in boxes) + VIEW_SPACING * (len(boxes) - 1),
                max(b[3] for b in boxes) - min(b[1] for b in boxes))
    return (max(b[2] for b in boxes) - min(b[0] for b in boxes),
            sum(b[3] - b[1] for b in boxes) + VIEW_SPACING * (len(boxes) - 1))


def _no_fit_problems(part: LensPart, spec: PartSpec, tables: dict, context: DrawingContext) -> list[str]:
    """Why no arrangement of the views fits the sheet at the smallest scale: what they need, the free areas, and the
    widest annotation texts (whose paper size no scale reduces)."""

    scale = SCALES[-1]
    planes, arrangements = _planes(part)
    areas = _place_text(part, spec, tables, context, _scale_text(scale), "column")[2]
    probes = _probes(part, spec, planes, scale[0] / scale[1])
    problems = []
    for arrangement in arrangements:
        w, h = _need(probes, arrangement)
        problems.append(f"the views ({arrangement}) need {w:.1f} x {h:.1f} mm at {_scale_text(scale)}, their "
                        "annotation texts and titles included")
    for area in areas:
        problems.append(f"a free sheet area is {area[2] - area[0]:.1f} x {area[3] - area[1]:.1f} mm")
    labels = sorted((a.label for _, _, _, v in probes for a in v.annotations), key=lambda t: -t.width)
    for label in labels[:3]:
        problems.append(f"the annotation text {label.text!r} is {label.width:.1f} mm long at any scale")
    return problems


def _place_views(part: LensPart, spec: PartSpec, planes: Sequence[str], s: float, area: Box,
                 arrangement: str) -> tuple[list[View] | None, list[Primitive]]:
    """The views at scale ``s``, side by side with their axes on one line (``row``) or one above the other with their
    front vertices on one vertical line (``column``), centred in ``area`` with their titles above them; ``None`` when
    they do not fit."""

    probes = _probes(part, spec, planes, s)
    area_w, area_h = area[2] - area[0], area[3] - area[1]
    origins: list[Point] = []
    need_w, need_h = _need(probes, arrangement)
    if need_w > area_w or need_h > area_h:
        return None, []
    if arrangement == "row":
        lo = min(bx[1] for _, _, bx, _ in probes)
        x = area[0] + 0.5 * (area_w - need_w)
        axis = area[1] + 0.5 * (area_h - need_h) - lo
        for _, _, bx, _ in probes:
            origins.append((x - bx[0], axis))
            x += bx[2] - bx[0] + VIEW_SPACING
    else:
        lo = min(bx[0] for _, _, bx, _ in probes)
        vertex = area[0] + 0.5 * (area_w - need_w) - lo
        y = area[3] - 0.5 * (area_h - need_h)
        for _, _, bx, _ in probes:
            origins.append((vertex, y - bx[3]))
            y -= bx[3] - bx[1] + VIEW_SPACING
    views: list[View] = []
    titles: list[Primitive] = []
    for i, ((plane, other, _, _), origin) in enumerate(zip(probes, origins)):
        v = _view(part, spec, plane, Transform(origin, s), i == 0, other)
        views.append(v)
        box = view_box(v)
        titles.append(Text((0.5 * (box[0] + box[2]), box[3] + 4.0), v.title, TITLE_HEIGHT, "TEXT", align="center",
                           bold=True))
    return views, titles


def _segments(item: Primitive, transform: Transform) -> list[tuple[Point, Point]]:
    if isinstance(item, Polyline):
        pts = [transform(p) for p in item.points]
        if item.closed:
            pts.append(pts[0])
        return list(zip(pts, pts[1:]))
    if isinstance(item, Arc):
        pts = [transform(p) for p in _arc_samples(item, 48)]
        return list(zip(pts, pts[1:]))
    return []


def segment_hits_box(p: Point, q: Point, box: Box) -> bool:
    """Whether the segment ``pq`` meets the box (Liang-Barsky clipping)."""

    x0, y0, x1, y1 = box
    dx, dy = q[0] - p[0], q[1] - p[1]
    lo, hi = 0.0, 1.0
    for pk, qk in ((-dx, p[0] - x0), (dx, x1 - p[0]), (-dy, p[1] - y0), (dy, y1 - p[1])):
        if pk == 0.0:
            if qk < 0.0:
                return False
            continue
        ratio = qk / pk
        if pk < 0.0:
            lo = max(lo, ratio)
        else:
            hi = min(hi, ratio)
        if lo > hi:
            return False
    return True


def _shrink(box: Box, by: float) -> Box:
    return box[0] + by, box[1] + by, box[2] - by, box[3] - by


def _view_problems(views: Sequence[View]) -> list[str]:
    """Overlaps inside the views: an annotation's text against another text, any line of the part or of another
    annotation, or the section itself."""

    problems: list[str] = []
    labels: list[tuple[str, Box]] = []
    lines: list[tuple[str, tuple[Point, Point]]] = []
    sections: list[Box] = []
    for v in views:
        sections.append(v.section_box())
        for item in v.geometry:
            if not isinstance(item, Hatch):
                lines += [("geometry", seg) for seg in _segments(item, v.transform)]
        for a in v.annotations:
            labels.append((a.feature, _shrink(a.label.box(), 0.05)))
            for item in a.graphics:
                lines += [(a.feature, seg) for seg in _segments(item, Transform.identity())]
    for i, (fa, ba) in enumerate(labels):
        for fb, bb in labels[i + 1:]:
            if boxes_overlap(ba, bb, 0.3):
                problems.append(f"text of {fa} overlaps text of {fb}")
        for sb in sections:
            if boxes_overlap(ba, sb):
                problems.append(f"text of {fa} overlaps the section")
        for owner, (p, q) in lines:
            if segment_hits_box(p, q, ba):
                problems.append(f"text of {fa} crosses a line of {owner}")
                break
    return problems


def layout_problems(sheet: Sheet) -> list[str]:
    """Legibility problems of a drawing model: text under ``TEXT_HEIGHT``, items outside the frame, a text wider than
    the cell it was wrapped into (a number ``wrap`` cannot break), overlapping regions, texts overlapping one another,
    and annotation texts on lines or on the section. ``[]`` when clean."""

    texts: list[Text] = [i for i in sheet.items if isinstance(i, Text)]
    texts += [a.label for v in sheet.views for a in v.annotations]
    return _view_problems(sheet.views) + _text_problems(texts, sheet.regions)


def _text_problems(texts: Sequence[Text], regions: Sequence[Region]) -> list[str]:
    """The problems of ``layout_problems`` that need only the texts and the regions."""

    problems: list[str] = []
    for text in texts:
        if text.height < TEXT_HEIGHT - 1e-9:
            problems.append(f"text {text.text!r} is {text.height} mm high")
        if not _fits(text.box(), FRAME):
            problems.append(f"text {text.text!r} leaves the frame")
        if text.limit is not None and text.width > text.limit + 1e-9:
            problems.append(f"text {text.text!r} is {text.width:.1f} mm wide, wider than its {text.limit:.1f} mm "
                            "cell (a number is never broken)")
    boxes = [_shrink(x.box(), 0.05) for x in texts]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if boxes_overlap(boxes[i], boxes[j]):
                problems.append(f"text {texts[i].text!r} overlaps text {texts[j].text!r}")
    for i in range(len(regions)):
        if not _fits(regions[i].box, FRAME):
            problems.append(f"{regions[i].name} leaves the frame")
        for j in range(i + 1, len(regions)):
            if boxes_overlap(regions[i].box, regions[j].box):
                problems.append(f"{regions[i].name} overlaps {regions[j].name}")
    return problems


def build_drawing(part: LensPart, spec: PartSpec, tables: dict, context: DrawingContext) -> Drawing:
    """The part's drawing: the model laid out once, written as PDF and DXF. ``DrawingNotExact`` when a toleranced
    callout's nominal is not the model's exact value (``nominal_problems``), ``DrawingDoesNotFit`` when no layout is
    legible (``layout_problems``): neither sheet is ever written."""

    from . import drawing_dxf

    sheet = layout(part, spec, tables, context)
    inexact = nominal_problems(sheet, part, spec)
    if inexact:
        raise DrawingNotExact(f"the drawing of {part.element_id} would print toleranced dimensions whose limits do not "
                              "hold the model's nominal: " + "; ".join(inexact[:5]), inexact)
    problems = layout_problems(sheet)
    if problems:
        raise DrawingDoesNotFit(f"the drawing of {part.element_id} is not legible on one A3 sheet (shorten the spec's "
                                f"notes or texts): " + "; ".join(problems[:5]), problems)
    return Drawing(pdf=pdf.render(sheet), dxf=drawing_dxf.render(sheet), callouts=sheet.callouts, sheet=SHEET_NAME,
                   scale=sheet.scale_text)
