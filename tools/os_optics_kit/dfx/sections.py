"""Continuous axial clearance of round singlets at their actual Engine placements.

The Engine resolves the finite rim (if requested). The Kit splits at its knots and uses the same interval
search and analytic profile as for DFM thickness. No mesh, chord or ray sample enters the clearance bound.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from typing import Any

from ..cad.lens_model import LensPart, LensSurface
from . import interval as iv
from . import surface_metrics as sm
from . import thickness as th
from .model import to_decimal


def mm(value: float) -> Fraction:
    """Preserve an input dimension's round-trip decimal through translations and allowance deductions."""

    return Fraction(to_decimal(value))


def enclosure(value: Fraction) -> iv.Interval:
    """Adjacent floats bracketing an exact dimension, coincident for a representable value such as zero."""

    nearest = float(value)
    return iv.Interval(math.nextafter(nearest, -math.inf) if nearest > value else nearest,
                       math.nextafter(nearest, math.inf) if nearest < value else nearest)


@dataclass(frozen=True)
class Face:
    """One face in the Engine's local model frame, with the exact profile coefficients of the CAD part."""

    surface: LensSurface
    native: Any

    @property
    def rim(self) -> Any:
        return getattr(self.native, "rim", None)

    @property
    def cuts(self) -> tuple[float, ...]:
        if self.rim is not None:
            return self.rim.knots_mm
        return () if self.surface.edge is None else (self.surface.edge.radius,)

    def layer(self, r: float) -> str:
        rim = self.rim
        if rim is None:
            return "PLATFORM" if self.surface.edge is not None and r > self.surface.edge.radius else "PROFILE"
        if r <= rim.profile_stop_mm:
            return "PROFILE"
        if r < rim.platform_start_mm:
            return "SHOULDER"
        return "BEVEL" if r > rim.bevel_start_mm else "PLATFORM"

    def height(self, hi: float, *, relative: bool = False) -> Callable[[Any], Any]:
        """Local z on one closed piece, optionally relative to the vertex for axial clearances.

        Apply the same change of origin to every Engine knot, preserving the joins with the profile.
        """

        vertex = self.native.vertex_z

        def level(z: float) -> Callable[[Any], Any]:
            exact = Fraction(z) - Fraction(vertex) + (Fraction() if relative else mm(vertex))
            point, bounds = float(exact), enclosure(exact)
            return lambda r: point if isinstance(r, (float, int)) else bounds

        rim = self.rim
        if rim is None or hi <= rim.profile_stop_mm:
            sag = th.radial_sag(self.surface, hi)
            if relative:
                return sag
            base = level(vertex)
            return lambda r: base(r) + sag(r)
        if hi <= rim.platform_start_mm:
            arc = rim.shoulder
            centre = level(arc.center_z_mm)

            def shoulder(r: Any) -> Any:
                d = arc.center_r_mm - r
                return centre(r) + arc.sign * iv.sqrt((arc.radius_mm - d) * (arc.radius_mm + d))

            return shoulder
        platform = level(rim.platform_z_mm)
        if hi > rim.bevel_start_mm:
            return lambda r: platform(r) + rim.bevel_slope * (r - rim.bevel_start_mm)
        return platform


def _minimum(faces: Sequence[Face], start: float, stop: float, combine: Callable[..., Any], *,
             relative: bool = False) -> th.Minimum:
    """Search each smooth piece, including both sides of every join."""

    cuts = sorted({x for face in faces for x in face.cuts if start < x < stop})
    pieces = list(zip([start, *cuts], [*cuts, stop]))
    functions = []
    for _, hi in pieces:
        heights = tuple(face.height(hi, relative=relative) for face in faces)
        functions.append(lambda r, heights=heights: combine(r, *(height(r) for height in heights)))
    found = th.radial_minimum(pieces, functions)
    r = found.r
    return th.Minimum(found.value, found.bound, found.tight, r, 0.0, r, sm.region(r, 0.0, stop), found.exhausted)


def evidence(found: th.Minimum, *faces: Face) -> dict[str, Any]:
    """Retain the attained value, its location and the independent lower bound, even when tight."""

    return {"value_mm": found.value, "lower_mm": found.bound if math.isfinite(found.bound) else None,
            "tight": found.tight, "exhausted": found.exhausted, "r_mm": found.r_mm, "region": found.region,
            "faces": [{"surface_id": face.surface.surface_id, "layer": face.layer(found.x_mm)} for face in faces]}


@dataclass(frozen=True)
class Section:
    """One finite rotational singlet at the current pose. The native body and CAD part share face IDs."""

    part: LensPart
    placed: Any

    @property
    def radius(self) -> float:
        return self.placed.body.pieces[0].outline.r

    @property
    def faces(self) -> tuple[Face, Face]:
        front, back = self.placed.body.surfaces
        return Face(self.part.front, front), Face(self.part.back, back)

    @property
    def directed(self) -> tuple[Face, Face]:
        front, back = self.faces
        return (front, back) if self.placed.axis[2] >= 0 else (back, front)

    @property
    def axial(self) -> bool:
        return self.placed.axis[:2] == (0.0, 0.0)

    def datum(self, face: Face) -> Fraction:
        """Design Z of the reference plane used by height(relative=True)."""

        vertex = mm(face.native.vertex_z)
        return mm(self.placed.position_mm[2]) + mm(self.placed.axis[2]) * vertex

    def wall(self) -> tuple[th.Minimum, th.Minimum]:
        """In the part frame, independent of tilt. Keep the unmodified DFM result for the nominal contour."""

        faces = self.faces
        if all(s.rim is None for s in faces):
            return th.minimum(self.part), th.edge(self.part)

        def difference(r: Any, front: Any, back: Any) -> Any:
            return back - front

        return (_minimum(faces, 0.0, self.radius, difference),
                _minimum(faces, self.radius, self.radius, difference))

    def extreme(self, sign: int) -> th.Minimum:
        """Minimum design Z (+1) or negative maximum design Z (-1), including tilt of every ring."""

        x, y, z = self.placed.axis
        origin = self.placed.position_mm[2]
        face = self.directed[0 if sign > 0 else 1]

        def projected(r: Any, height: Any) -> Any:
            tilt = iv.sqrt(th._const(x, r) ** 2 + th._const(y, r) ** 2)
            return sign * (origin + z * height) - tilt * r

        return _minimum((face,), 0.0, self.radius, projected)

    @cached_property
    def envelopes(self) -> list[tuple[iv.Interval, iv.Interval]]:
        """Enclose every point of the tilted lens in design (radius, Z) boxes.

        A ring of radius r projects into a transverse ellipse with semiaxes r and |axis_z| r. The centre
        moves with its local z. Enclose the whole solid between both faces on each radial interval, including
        the depth of the ellipse along design Z. Finer subdivisions can tighten, never establish a witness.
        """

        x, y, z = self.placed.position_mm
        ax, ay, az = self.placed.axis
        sine = iv.sqrt(iv.Interval(ax) ** 2 + iv.Interval(ay) ** 2)
        cuts = sorted({0.0, self.radius, *(k for face in self.faces for k in face.cuts)})
        boxes = []
        for a, b in zip(cuts, cuts[1:]):
            heights = [face.height(b) for face in self.faces]
            n = max(1, math.ceil(128 * ((b - a) / self.radius)))
            ends = [a, *(a + (b - a) * (i / n) for i in range(1, n)), b]
            for lo, hi in zip(ends, ends[1:]):
                local = iv.hull(*(iv.enclose(height, (lo, hi)) for height in heights))
                offset = iv.sqrt((x + local * ax) ** 2 + (y + local * ay) ** 2)
                radial = iv.Interval(max(0.0, (iv.Interval(lo) * abs(az) - offset).lo), (hi + offset).hi)
                axial = z + az * local + iv.Interval(-hi, hi) * sine
                boxes.append((radial, axial))
        return boxes

    def ring(self, inner: float, outer: float, low: Fraction, high: Fraction) -> dict[str, Any]:
        """Signed separation from a finite annular seat, possibly swept over relative axial travel."""

        if not self.axial or self.placed.position_mm[:2] != (0.0, 0.0):
            bottom, top = enclosure(low), enclosure(high)
            inside, outside = enclosure(mm(inner)), enclosure(mm(outer))
            bound = min(max((z - top).lo, (bottom - z).lo, (r - outside).lo, (inside - r).lo)
                        for r, z in self.envelopes)
            return {"method": "ANNULAR_BOUNDS", "lower_mm": bound if math.isfinite(bound) else None}
        if inner > self.radius:
            gap = mm(inner) - mm(self.radius)
            return {"method": "RADIAL", "value_mm": gap, "lower_mm": gap}
        faces = self.directed
        low, high = low - self.datum(faces[1]), high - self.datum(faces[0])
        bottom, top = enclosure(low), enclosure(high)
        direction = self.placed.axis[2]

        def distance(r: Any, front: Any, back: Any) -> Any:
            lo, hi = (float(low), float(high)) if isinstance(r, (float, int)) else (bottom, top)
            return iv.fmax(direction * front - hi, lo - direction * back)

        found = _minimum(faces, inner, min(outer, self.radius), distance, relative=True)
        # Re-evaluate the witness before rounding the band ends. A rounded end alone can create a contact.
        r = found.x_mm
        start, stop = (Fraction(direction * face.height(r, relative=True)(r)) for face in faces)
        return {"method": "AXIAL", **evidence(found, *faces), "value_mm": max(start - high, low - stop)}

    def lip(self, opening: float, z_mm: float, slope: float) -> dict[str, Any]:
        """Axial clearance to the rear surface of a front lip, a plane or cone about design Z."""

        slope_bounds, opening_bounds = enclosure(mm(slope)), enclosure(mm(opening))
        if not self.axial or self.placed.position_mm[:2] != (0.0, 0.0):
            bound = min(((z - (z_mm + slope_bounds * (r - opening_bounds))).lo
                         for r, z in self.envelopes if r.hi >= opening_bounds.lo), default=math.inf)
            if bound == math.inf:
                return {"method": "RADIAL", "lower_mm": min((opening_bounds - r).lo for r, _ in self.envelopes)}
            return {"method": "ANNULAR_BOUNDS", "lower_mm": bound if math.isfinite(bound) else None}
        if opening > self.radius:
            return {"reason": "NO_COMMON_RADII", "lower_mm": None}
        face = self.directed[0]
        direction = self.placed.axis[2]

        def clearance(r: Any, height: Any) -> Any:
            if isinstance(r, (float, int)):
                return direction * height - slope * (r - opening)
            return direction * height - slope_bounds * (r - opening_bounds)

        found = _minimum((face,), opening, self.radius, clearance, relative=True)
        r = found.x_mm
        base = self.datum(face) - mm(z_mm)
        point = base + Fraction(direction * face.height(r, relative=True)(r)) - mm(slope) * (mm(r) - mm(opening))
        return _axial_evidence(found, base, point, face)


def _axial_evidence(found: th.Minimum, base: Fraction, point: Fraction, *faces: Face) -> dict[str, Any]:
    """Restore the vertex separation without rounding it against the next command or allowance."""

    result = evidence(found, *faces)
    if result["lower_mm"] is not None:
        result["lower_mm"] = min(point, base + Fraction(found.bound))
    result["value_mm"] = point
    return result


def axial_gap(first: Section, second: Section, *, required_mm: float = 0.0) -> dict[str, Any]:
    """Smallest signed second-front minus first-back Z. Off axis return only a lower bound.

    Separating planes are the cheap bound. When it does not reach ``required_mm``, compare the faces ring by ring too."""

    a, b = first.placed, second.placed
    if not (first.axial and second.axial and a.position_mm[:2] == b.position_mm[:2]):
        back, front = first.extreme(-1), second.extreme(1)
        bound = (iv.Interval(back.bound) + front.bound).lo
        method = "SEPARATING_PLANES"
        if bound <= 0 or bound < required_mm:
            # Overlapping or close Z ranges can still have a wider gap at every transverse position. Any shared
            # design point must belong to at least one pair of these closed radial intervals.
            local = min(((zb - za).lo for ra, za in first.envelopes for rb, zb in second.envelopes
                         if ra.lo <= rb.hi and rb.lo <= ra.hi), default=-math.inf)
            if local > bound:
                bound, method = local, "ANNULAR_BOUNDS"
        return {"method": method, "lower_mm": bound if math.isfinite(bound) else None,
                "tight": False, "exhausted": back.exhausted or front.exhausted,
                "negative_max_z": evidence(back, first.directed[1]),
                "min_z": evidence(front, second.directed[0])}
    faces = first.directed[1], second.directed[0]
    stop = min(first.radius, second.radius)

    def gap(r: Any, rear: Any, front: Any) -> Any:
        return b.axis[2] * front - a.axis[2] * rear

    minimum = _minimum(faces, 0.0, stop, gap, relative=True)
    r = minimum.x_mm
    bases = first.datum(faces[0]), second.datum(faces[1])
    points = [[p.position_mm[0] + r, p.position_mm[1], base + Fraction(p.axis[2] * f.height(r, relative=True)(r))]
              for p, f, base in zip((a, b), faces, bases)]
    facts = _axial_evidence(minimum, bases[1] - bases[0], points[1][2] - points[0][2], *faces)
    return {"method": "COAXIAL", "common_radius_mm": stop, "points_mm": points, **facts}
