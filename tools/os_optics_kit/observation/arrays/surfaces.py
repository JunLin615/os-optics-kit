"""Clip physical surfaces against a finite board in the lattice frame, before replication."""

from __future__ import annotations

from dataclasses import dataclass, field
import math

from ...geometry3d import sub
from .frames import Record, Vec
from .native import BASIS, BLACK, Coatings, Response, box, decimals

Point = tuple[float, float]
Polygon = list[Point]
Window = list[tuple[float, float, float]]
# Only for shared vertices at a floating-point rotation, never an aperture clearance.
EPS = 1e-12


def board_window(center: Vec, width: Vec, angle: float) -> Window:
    """Board sides in the current member's xy, as a x + b y <= c."""
    c, s = math.cos(angle), math.sin(angle)
    out = []
    for x, y, size in ((c, -s, width[0]), (s, c, width[1])):
        shift = x * center[0] + y * center[1]
        for sign in (-1, 1):
            out.append((sign * x, sign * y, size / 2 - sign * shift))
    return out


def _rectangle(low: Vec, high: Vec) -> Polygon:
    x, y = low
    u, v = high
    return [(x, y), (u, y), (u, v), (x, v)]


def _clip(poly: Polygon, window: Window) -> Polygon:
    """Sutherland-Hodgman against the sides of the board, preserving counterclockwise order."""
    for a, b, c in window:
        if len(poly) < 3:
            return []
        result: Polygon = []
        x, y = poly[-1]
        d = a * x + b * y - c
        for u, v in poly:
            e = a * u + b * v - c
            if (d < -EPS and e > EPS) or (d > EPS and e < -EPS):
                t = d / (d - e)
                result.append((x + (u - x) * t, y + (v - y) * t))
            if e <= EPS:
                result.append((u, v))
            x, y, d = u, v, e
        poly = result
    return poly if len(poly) >= 3 else []


def _bounds(poly: Polygon) -> tuple[Point, Point]:
    xs, ys = zip(*poly)
    return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2), (
        (max(xs) - min(xs)) / 2, (max(ys) - min(ys)) / 2)


def _edges(poly: Polygon):
    return zip(poly, poly[1:] + poly[:1])


def _area(poly: Polygon) -> float:
    return abs(math.fsum(a[0]*b[1] - a[1]*b[0] for a, b in _edges(poly))) / 2


def _uncovered(a: Point, b: Point, walls: list[tuple[Point, Point]]):
    """Leave an existing mirror at a flush board cut. A second coincident stop would hide it."""
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = math.hypot(dx, dy)
    if length <= EPS:
        return
    spans = [(0., 1.)]
    for wall in walls:
        if any(abs(dx*(y-a[1]) - dy*(x-a[0])) > EPS*length for x, y in wall):
            continue
        lo, hi = sorted(((x-a[0])*dx + (y-a[1])*dy) / length**2 for x, y in wall)
        spans = [(s, t) for p, q in spans for s, t in ((p, min(q, lo)), (max(p, hi), q)) if (t-s)*length > EPS]
    for start, end in spans:
        yield (a[0]+start*dx, a[1]+start*dy), (a[0]+end*dx, a[1]+end*dy)


def _cut_segment(p: Point, q: Point, window: Window) -> tuple[Point, Point] | None:
    x, y = p
    dx, dy = q[0] - x, q[1] - y
    low, high = 0., 1.
    for a, b, c in window:
        d = c - a * x - b * y
        rate = a * dx + b * dy
        if abs(rate) <= EPS:
            if d < -EPS:
                return None
        elif rate > 0:
            high = min(high, d / rate)
        else:
            low = max(low, d / rate)
    if high - low <= EPS:
        return None
    return (x + low * dx, y + low * dy), (x + high * dx, y + high * dy)


@dataclass
class Faces:
    coatings: Coatings
    depth: float
    surfaces: list[Record] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    responses: list[tuple[Response, Response | None]] = field(default_factory=list)
    vertex: list[float] = field(default_factory=list)
    body: Record = field(default_factory=dict)
    clipped: bool = False
    extra_edges: list[tuple[Point, Point]] = field(default_factory=list)
    opening_area: float | None = None

    def add(self, label: str, origin: list[float], normal: Vec, u: Vec, half: Vec, front: Response,
            back: Response | None = None, **aperture) -> None:
        # Native SURFACE_SET uses the first vertex for its element origin.
        if not self.surfaces:
            self.vertex = origin
        self.surfaces.append({
            "surface_id": f"S{len(self.surfaces) + 1}", "origin_mm": decimals(sub(origin, self.vertex)),
            "normal": decimals(normal), "u_axis": decimals(u), "clear_half_widths_mm": decimals(half),
            **aperture, "medium_front": "AIR", "medium_back": "AIR", "status": BASIS,
            **self.coatings.interaction(front, back)})
        self.labels.append(label)
        # A same-medium transmitting face is reciprocal. A one-sided mirror blocks a reverse hit.
        self.responses.append((front, back if back is not None or not front.t else front))

    def wall(self, label: str, start: Point, end: Point, response: Response = BLACK,
             reverse: bool = False, back: Response | None = None) -> None:
        """A vertical rectangle. Its normal points right of start -> end, or left when reversed."""
        x, y = start
        a, b = end
        length = math.hypot(a - x, b - y)
        if length <= EPS:
            return
        dx, dy = (a - x) / length, (b - y) / length
        nx, ny = (-dy, dx) if reverse else (dy, -dx)
        self.add(label, [(a+x)/2, (b+y)/2, 0.], [nx, ny, 0.], [dx, dy, 0.], [length/2, self.depth/2],
                 response, back)

    def skins(self, polygon: Polygon, hole: tuple[Vec, Vec] | None = None) -> None:
        """Black entrance and exit films. The u,v basis on the entrance has v = -Y."""
        if not polygon:
            return
        (x, y), half = _bounds(polygon)
        if min(half) <= EPS:
            return
        rect = len(polygon) == 4 and all(
            abs(abs(a-x)-half[0]) <= EPS and abs(abs(b-y)-half[1]) <= EPS for a, b in polygon)
        for sign in (-1, 1):
            ap: Record = {}
            support = half
            if not rect:
                # The native support must contain every stated decimal vertex, including the last
                # binary rounding bit of a translated corner. Keep the actual cut polygon unchanged.
                xy = [(a-x, sign*(b-y)) for a, b in polygon[::sign]]
                support = max(abs(a) for a, _ in xy), max(abs(b) for _, b in xy)
                ap["clear_shape"] = {"kind": "POLYGON", "vertices_mm": [decimals(p) for p in xy]}
            if hole:
                center, widths = hole
                ap["holes"] = [{"center_mm": decimals([center[0]-x, sign*(center[1]-y)]),
                                "half_widths_mm": decimals(widths)}]
            self.add("entrance" if sign < 0 else "exit", [x, y, sign*self.depth/2], [0, 0, sign],
                     [1, 0, 0], support, BLACK, **ap)

    def outline(self, center: Point, half: Point) -> None:
        self.body = box(sub([*center, 0.], self.vertex), [*half, self.depth/2])


def strip(coatings: Coatings, window: Window, group: str, pitch: float, length: float, width: float,
          depth: float, front: Response, back: Response) -> Faces | None:
    """A sheet at exactly one x or a slat with a rectangular section, black ends and caps."""
    faces = Faces(coatings, depth)
    w, h = width / 2, length / 2
    if width == 0:
        endpoints = ((0., -h), (0., h))
        line = _cut_segment(*endpoints, window)
        if not line:
            return None
        # The front normal points along -X. Its reverse side shares this one physical surface.
        faces.wall(group + ".both", *line, front, reverse=True, back=back)
        faces.clipped = line != endpoints
        # The native design box must have a positive extent, even for a zero-width optical sheet.
        faces.outline((0., (line[0][1] + line[1][1])/2),
                      (min(pitch, depth) / 200, (line[1][1] - line[0][1])/2))
    else:
        rect = _rectangle((-w, -h), (w, h))
        footprint = _clip(rect, window)
        if not footprint:
            return None
        faces.clipped = rect != footprint
        for a, b in _edges(footprint):
            if abs(a[0] + w) <= EPS and abs(b[0] + w) <= EPS:
                faces.wall(group + ".front", a, b, front)
            elif abs(a[0] - w) <= EPS and abs(b[0] - w) <= EPS:
                faces.wall(group + ".back", a, b, back)
            else:
                faces.wall("edge", a, b)
        faces.skins(footprint)
        faces.outline(*_bounds(footprint))
    return faces


def channel(coatings: Coatings, window: Window, pitch: Vec, opening: Vec, offset: Vec, depth: float,
            front: list[Response], back: list[Response], perimeter: tuple[bool, ...], seal: bool) -> Faces | None:
    """An air channel through a carrier. Only the nominal outside edges receive a side coating."""
    w, h = pitch[0]/2, pitch[1]/2
    u, v = opening[0]/2, opening[1]/2
    x, y = offset
    if abs(x)+u >= w or abs(y)+v >= h:
        raise ValueError("opening_mm with opening_offset_mm must lie strictly inside the channel pitch")
    rect = _rectangle((-w, -h), (w, h))
    footprint = _clip(rect, window)
    if not footprint:
        return None
    hole = _rectangle((x-u, y-v), (x+u, y+v))
    clear = _clip(hole, window)
    faces = Faces(coatings, depth, clipped=footprint != rect, opening_area=_area(clear))
    walls = []
    for (start, end), (label, response) in zip(_edges(hole), (
            ("Y.back", back[1]), ("X.front", front[0]), ("Y.front", front[1]), ("X.back", back[0]))):
        cut = _cut_segment(start, end, window)
        if clear and cut:
            faces.wall(label, *cut, response, reverse=True)
            walls.append(cut)
    if not faces.clipped or all(a*px+b*py < c-EPS for px, py in hole for a, b, c in window):
        faces.skins(footprint, ((x, y), (u, v)))
    else:
        # A crop can cut an opening in two. Clip the four non-overlapping parts of the surrounding
        # film instead of inventing a smaller hole or requiring it to be enclosed by the cropped cell.
        for low, high in (((-w, -h), (x-u, h)), ((x+u, -h), (w, h)),
                          ((x-u, -h), (x+u, y-v)), ((x-u, y+v), (x+u, h))):
            faces.skins(_clip(_rectangle(low, high), window))
    if seal:
        for a, b in _edges(footprint):
            sides = (-h, w, h, -w)
            interior = any(not perimeter[i] and abs(a[k]-side) <= EPS and abs(b[k]-side) <= EPS
                           for i, (k, side) in enumerate(zip((1, 0, 1, 0), sides)))
            at_cut = any(abs(rx*a[0]+ry*a[1]-c) <= EPS and abs(rx*b[0]+ry*b[1]-c) <= EPS for rx, ry, c in window)
            if not interior or at_cut:
                for start, end in _uncovered(a, b, walls):
                    if len(faces.surfaces) < 16:
                        faces.wall("edge", start, end)
                    else:
                        # A cut through all four corners can exhaust the native SURFACE_SET limit.
                        # Retain the exact remaining black edges as finite absorbing planes.
                        faces.extra_edges.append((start, end))
    if not faces.surfaces:
        return None
    # Design boxes locate the channel walls. The zero-thickness films extend to the true cell
    # boundaries, covered by the compound envelope. No artificial slit is left at a tile seam.
    if clear:
        faces.outline(*_bounds(clear))
    else:
        center, half = _bounds(footprint)
        faces.outline(center, (half[0]/2, half[1]/2))
    return faces
