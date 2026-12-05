"""Optics recognized from CAD bodies (``os_optics_kit.cad.optics``), on synthetic bodies.

Each body is built from analytic faces in a local frame (light along local +Z) and placed in the CAD frame by a rigid
motion; a fake ``Geometry`` answers ``pierce`` and ``meridian`` exactly from the same faces. The declared models are
checked by the Engine (``check_project``, ``paraxial_analysis``) where it is installed.
"""

from __future__ import annotations

import math
import unittest

from os_optics_kit import workflow_common as wc
from os_optics_kit.cad import optics
from os_optics_kit.cad.model import Body, Face, Hit, Mesh, Surface
from tests.workflow_fixtures import requires_engine

EPS = 1e-9
N_INDEX = 1.5168
N_FLINT = 1.6727
BAND = (400.0, 1100.0)


# ------------------------------------------------------------------------------------------------------- vector helpers

def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def mul(a, s):
    return tuple(x * s for x in a)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def unit(a):
    n = math.sqrt(dot(a, a))
    return tuple(x / n for x in a)


def rotate(q, v):
    """``v`` rotated by the unit quaternion ``q = (w, x, y, z)``."""
    w, x, y, z = q
    u = (x, y, z)
    t = mul((u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]), 2.0)
    return add(add(v, mul(t, w)), (u[1] * t[2] - u[2] * t[1], u[2] * t[0] - u[0] * t[2], u[0] * t[1] - u[1] * t[0]))


class Placement:
    """A rigid motion local -> CAD: rotation by ``angle`` (rad) about ``axis`` then translation ``shift``."""

    def __init__(self, axis=(0.0, 0.0, 1.0), angle=0.0, shift=(0.0, 0.0, 0.0)):
        a = unit(axis)
        self.q = (math.cos(angle / 2), *mul(a, math.sin(angle / 2)))
        self.qi = (self.q[0], -self.q[1], -self.q[2], -self.q[3])
        self.shift = tuple(shift)

    def point(self, p):
        return add(rotate(self.q, p), self.shift)

    def vector(self, v):
        return rotate(self.q, v)

    def local_point(self, p):
        return rotate(self.qi, sub(p, self.shift))

    def local_vector(self, v):
        return rotate(self.qi, v)


IDENTITY = Placement()
#: Local +Z (light) along CAD (1, 2, -2) / 3, with a translation: every axis component is non-trivial.
OBLIQUE = Placement((-0.6, 0.3, 0.2), 1.1, (12.0, -7.0, 30.0))


def roots(a, b, c):
    if abs(a) < 1e-15:
        return [] if abs(b) < 1e-15 else [-c / b]
    disc = b * b - 4 * a * c
    if disc < -1e-9 * max(1.0, b * b):
        return []
    s = math.sqrt(max(disc, 0.0))
    return sorted({(-b - s) / (2 * a), (-b + s) / (2 * a)})


def circle(radius, z, n=36):
    return [(radius * math.cos(2 * math.pi * k / n), radius * math.sin(2 * math.pi * k / n), z) for k in range(n)]


# ------------------------------------------------------------------------------------------------------- faces (local)

class Shape:
    """A face in the local frame: ``hits(o, d)`` -> ``[(t, outward normal)]``, boundary and sample point."""

    area = 1.0

    def hits(self, o, d):
        return [(t, self.normal(p)) for t in self.ts(o, d) for p in [add(o, mul(d, t))] if self.contains(p)]


class Cap(Shape):
    """Sphere face through the vertex ``(0, 0, zv)``, signed radius ``radius`` along +Z, up to ``extent`` from the axis;
    ``outward``: -1 when the outward normal faces -Z at the vertex. ``keep``: a predicate cutting the face (seams)."""

    def __init__(self, zv, radius, extent, outward, keep=lambda p: True):
        self.zv, self.r, self.a, self.out, self.keep = zv, radius, extent, outward, keep
        self.c = (0.0, 0.0, zv + radius)
        self.area = 2 * math.pi * abs(radius) * abs(self.sag(extent))

    def sag(self, rho):
        return self.r - math.copysign(math.sqrt(self.r ** 2 - rho ** 2), self.r)

    def edge_z(self):
        return self.zv + self.sag(self.a)

    def ts(self, o, d):
        oc = sub(o, self.c)
        return roots(dot(d, d), 2 * dot(oc, d), dot(oc, oc) - self.r ** 2)

    def contains(self, p):
        return (math.hypot(p[0], p[1]) <= self.a + EPS and (p[2] - self.c[2]) * (self.zv - self.c[2]) > 0
                and self.keep(p))

    def normal(self, p):
        return mul(sub(p, self.c), -self.out / self.r)

    def surface(self, pl):
        return Surface("sphere", "ANALYTIC", "SPHERICAL_SURFACE", origin=pl.point(self.c), radius=abs(self.r))

    def boundary(self):
        rim = [p for p in circle(self.a, self.edge_z()) if self.keep(p)]
        seam = [(0.0, y, self.zv + self.sag(abs(y))) for y in (self.a * (k / 8 - 1) for k in range(17))]
        return rim + ([p for p in seam if not self.keep((1.0, 0.0, 0.0)) or not self.keep((-1.0, 0.0, 0.0))])

    def sample(self):
        p = next(q for q in ((self.a / 2, 0.0, 0.0), (-self.a / 2, 0.0, 0.0)) if self.keep(q))
        p = (p[0], p[1], self.zv + self.sag(self.a / 2))
        return p, self.normal(p)


class Flat(Shape):
    """A plane through ``point`` with outward normal ``out``, bounded by ``inside``; its stated surface normal is
    ``-out`` (a CAD plane's normal is not oriented to the solid)."""

    def __init__(self, point, out, inside, boundary, area=1.0):
        self.p, self.n, self.inside, self.edge, self.area = point, unit(out), inside, boundary, area

    def ts(self, o, d):
        den = dot(d, self.n)
        return [] if abs(den) < 1e-15 else [dot(sub(self.p, o), self.n) / den]

    def contains(self, p):
        return self.inside(p)

    def normal(self, p):
        return self.n

    def surface(self, pl):
        return Surface("plane", "ANALYTIC", "PLANE", origin=pl.point(self.p), axis=pl.vector(mul(self.n, -1.0)))

    def boundary(self):
        return self.edge

    def sample(self):
        return self.edge[0] if not self.inside(self.p) else self.p, self.n


def disk(z, extent, outward, inner=0.0):
    edge = circle(extent, z) + (circle(inner, z) if inner else [])
    return Flat((0.0, 0.0, z), (0.0, 0.0, outward),
                lambda p: inner - EPS <= math.hypot(p[0], p[1]) <= extent + EPS, edge,
                math.pi * (extent ** 2 - inner ** 2))


def rect(z, hx, hy, outward):
    edge = [(x, y, z) for x, y in ((hx, hy), (-hx, hy), (-hx, -hy), (hx, -hy))]
    edge += [(0.0, hy, z), (0.0, -hy, z), (hx, 0.0, z), (-hx, 0.0, z)]
    return Flat((0.0, 0.0, z), (0.0, 0.0, outward), lambda p: abs(p[0]) <= hx + EPS and abs(p[1]) <= hy + EPS,
                edge, 4 * hx * hy)


class Rim(Shape):
    """The cylinder ``rho = radius`` about local Z between ``zlo`` and ``zhi`` (outward normal away from the axis)."""

    def __init__(self, radius, zlo, zhi):
        self.r, self.zlo, self.zhi = radius, zlo, zhi
        self.area = 2 * math.pi * radius * (zhi - zlo)

    def ts(self, o, d):
        return roots(d[0] ** 2 + d[1] ** 2, 2 * (o[0] * d[0] + o[1] * d[1]), o[0] ** 2 + o[1] ** 2 - self.r ** 2)

    def contains(self, p):
        return self.zlo - EPS <= p[2] <= self.zhi + EPS

    def normal(self, p):
        return (p[0] / self.r, p[1] / self.r, 0.0)

    def surface(self, pl):
        return Surface("cylinder", "ANALYTIC", "CYLINDRICAL_SURFACE", origin=pl.point((0.0, 0.0, self.zlo)),
                       axis=pl.vector((0.0, 0.0, 1.0)), radius=self.r)

    def boundary(self):
        return circle(self.r, self.zlo) + circle(self.r, self.zhi)

    def sample(self):
        p = (self.r, 0.0, (self.zlo + self.zhi) / 2)
        return p, self.normal(p)


class Cone(Shape):
    """The cone ``z = za + slope * rho`` up to ``extent`` from the axis (apex on the axis at ``za``)."""

    def __init__(self, za, slope, extent, outward, axis_sign=-1.0):
        self.za, self.slope, self.a, self.out, self.axis_sign = za, slope, extent, outward, axis_sign
        self.area = math.pi * extent * math.hypot(extent, slope * extent)

    def edge_z(self):
        return self.za + self.slope * self.a

    def ts(self, o, d):
        L2, w0 = self.slope ** 2, o[2] - self.za
        return roots(L2 * (d[0] ** 2 + d[1] ** 2) - d[2] ** 2, 2 * (L2 * (o[0] * d[0] + o[1] * d[1]) - w0 * d[2]),
                     L2 * (o[0] ** 2 + o[1] ** 2) - w0 ** 2)

    def contains(self, p):
        return math.hypot(p[0], p[1]) <= self.a + EPS and (p[2] - self.za) * self.slope >= -EPS

    def normal(self, p):
        rho = math.hypot(p[0], p[1])
        n = (0.0, 0.0, 1.0) if rho < 1e-12 else unit((-self.slope * p[0] / rho, -self.slope * p[1] / rho, 1.0))
        return mul(n, self.out)

    def surface(self, pl):
        return Surface("cone", "ANALYTIC", "CONICAL_SURFACE", origin=pl.point((0.0, 0.0, self.za)),
                       axis=pl.vector((0.0, 0.0, self.axis_sign)), semi_angle=math.atan(1 / abs(self.slope)))

    def boundary(self):
        return circle(self.a, self.edge_z())

    def sample(self):
        p = (self.a / 2, 0.0, self.za + self.slope * self.a / 2)
        return p, self.normal(p)


class CylinderFace(Shape):
    """A cylinder face straight along local X through the vertex ``(0, 0, zv)``, signed radius along +Z, inside
    ``|x| <= hx``, ``|y| <= hy``."""

    def __init__(self, zv, radius, hx, hy, outward):
        self.zv, self.r, self.hx, self.hy, self.out = zv, radius, hx, hy, outward
        self.zc = zv + radius
        self.area = 2 * hx * 2 * abs(radius) * math.asin(min(1.0, hy / abs(radius)))

    def sag(self, y):
        return self.r - math.copysign(math.sqrt(self.r ** 2 - y ** 2), self.r)

    def ts(self, o, d):
        oz = o[2] - self.zc
        return roots(d[1] ** 2 + d[2] ** 2, 2 * (o[1] * d[1] + oz * d[2]), o[1] ** 2 + oz ** 2 - self.r ** 2)

    def contains(self, p):
        return (abs(p[0]) <= self.hx + EPS and abs(p[1]) <= self.hy + EPS
                and (p[2] - self.zc) * (self.zv - self.zc) > 0)

    def normal(self, p):
        return mul((0.0, p[1], p[2] - self.zc), -self.out / self.r)

    def surface(self, pl):
        return Surface("cylinder", "ANALYTIC", "CYLINDRICAL_SURFACE", origin=pl.point((-self.hx, 0.0, self.zc)),
                       axis=pl.vector((1.0, 0.0, 0.0)), radius=abs(self.r))

    def boundary(self):
        ys = [self.hy * (k / 6 - 1) for k in range(13)]
        return ([(x, y, self.zv + self.sag(y)) for x in (-self.hx, self.hx) for y in ys]
                + [(self.hx * (k / 4 - 1), y, self.zv + self.sag(y)) for k in range(9) for y in (-self.hy, self.hy)])

    def sample(self):
        p = (0.0, self.hy / 2, self.zv + self.sag(self.hy / 2))
        return p, self.normal(p)


class Freeform(Shape):
    """A free-form (B-spline in the file) rotational face ``z = zv + sag(rho)`` up to ``extent``; answered only for
    lines close to the axis direction."""

    area = 1.0

    def __init__(self, zv, sag, extent, outward):
        self.zv, self.sag, self.a, self.out = zv, sag, extent, outward

    def edge_z(self):
        return self.zv + self.sag(self.a)

    def ts(self, o, d):
        if abs(d[2]) < 0.5:
            return []

        def g(t):
            p = add(o, mul(d, t))
            rho = math.hypot(p[0], p[1])
            return p[2] - self.zv - self.sag(min(rho, self.a))

        lo, hi = (self.zv - 20 - o[2]) / d[2], (self.zv + 20 - o[2]) / d[2]
        lo, hi = min(lo, hi), max(lo, hi)
        if g(lo) * g(hi) > 0:
            return []
        for _ in range(200):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if g(lo) * g(mid) > 0 else (lo, mid)
        return [(lo + hi) / 2]

    def contains(self, p):
        return math.hypot(p[0], p[1]) <= self.a + EPS

    def normal(self, p):
        rho = math.hypot(p[0], p[1])
        h = 1e-6
        slope = (self.sag(rho + h) - self.sag(max(rho - h, 0.0))) / (rho + h - max(rho - h, 0.0))
        n = (0.0, 0.0, 1.0) if rho < 1e-12 else unit((-slope * p[0] / rho, -slope * p[1] / rho, 1.0))
        return mul(n, self.out)

    def surface(self, pl):
        return Surface("other", "NONE", "B_SPLINE")

    def boundary(self):
        return circle(self.a, self.edge_z())

    def sample(self):
        p = (self.a / 2, 0.0, self.zv + self.sag(self.a / 2))
        return p, self.normal(p)


class FreeformHalf(Freeform):
    """One half (``side`` x >= 0 or x <= 0) of a free-form face split along a seam through its vertex."""

    def __init__(self, zv, sag, extent, outward, side):
        super().__init__(zv, sag, extent, outward)
        self.side = side

    def contains(self, p):
        return super().contains(p) and p[0] * self.side >= -EPS

    def boundary(self):
        seam = [(0.0, y, self.zv + self.sag(abs(y))) for y in (self.a * (k / 8 - 1) for k in range(17))]
        return [p for p in circle(self.a, self.edge_z()) if p[0] * self.side >= -EPS] + seam

    def sample(self):
        p = (self.side * self.a / 2, 0.0, self.zv + self.sag(self.a / 2))
        return p, self.normal(p)


class TipCone(Cone):
    """A cone face cut off at ``tip`` from the axis (a flat closes it there); ``tilt`` turns its stated axis about X and
    ``deviation`` is its stated recognition deviation (a recognized, not analytic, face when non-zero)."""

    def __init__(self, za, slope, extent, outward, tip=0.0, tilt=0.0, deviation=0.0):
        super().__init__(za, slope, extent, outward)
        self.tip, self.tilt, self.deviation = tip, tilt, deviation

    def contains(self, p):
        return super().contains(p) and math.hypot(p[0], p[1]) >= self.tip - EPS

    def boundary(self):
        return super().boundary() + (circle(self.tip, self.za + self.slope * self.tip) if self.tip else [])

    def surface(self, pl):
        s = super().surface(pl)
        axis = pl.vector((0.0, math.sin(self.tilt) * self.axis_sign, math.cos(self.tilt) * self.axis_sign))
        return Surface(s.kind, "RECOGNIZED" if self.deviation else s.basis, s.source_type, origin=s.origin, axis=axis,
                       semi_angle=s.semi_angle, deviation_mm=self.deviation)


class OffsetRim(Rim):
    """A rim whose stated axis is moved ``shift`` (local) off the optical axis, parallel to it."""

    def __init__(self, radius, zlo, zhi, shift):
        super().__init__(radius, zlo, zhi)
        self.shift = shift

    def surface(self, pl):
        s = super().surface(pl)
        return Surface(s.kind, s.basis, s.source_type, origin=pl.point(add((0.0, 0.0, self.zlo), self.shift)),
                       axis=s.axis, radius=s.radius)


def tipped_axicon(tip, placement=IDENTITY, **cone):
    """An axicon (cone slope 0.2, apex at the origin, rim 12.5, flat back at z = 5) whose cone is cut flat at ``tip``
    from the axis: faces F1 cone, F2 flat tip, F3 back, F4 rim."""
    front = TipCone(0.0, 0.2, 12.5, -1, tip=tip, **cone)
    flat = disk(0.2 * tip, tip, -1)
    return Solid("B1", [front, flat, disk(5.0, 12.5, 1), Rim(12.5, front.edge_z(), 5.0)], placement)


# -------------------------------------------------------------------------------------------------- bodies and geometry

class Solid:
    """A body from local shapes placed by ``placement``."""

    def __init__(self, body_id, shapes, placement=IDENTITY, name=None, centroid=None):
        self.shapes = {f"F{k}": s for k, s in enumerate(shapes, start=1)}
        self.placement = pl = placement
        faces = []
        for fid, s in self.shapes.items():
            point, normal = s.sample()
            faces.append(Face(fid, s.surface(pl), s.area, pl.point(point), pl.vector(normal),
                              tuple(pl.point(p) for p in s.boundary()), 1,
                              tuple(f for f in self.shapes if f != fid)))
        points = [p for f in faces for p in f.boundary]
        low = tuple(min(p[i] for p in points) for i in range(3))
        high = tuple(max(p[i] for p in points) for i in range(3))
        centre = pl.point(centroid) if centroid is not None else tuple(sum(p[i] for p in points) / len(points)
                                                                         for i in range(3))
        self.body = Body(body_id, name, (), "SOLID", tuple(faces), 1.0, 1.0, (low, high), centre)


class FakeGeometry:
    """``model.Geometry`` answered exactly from the solids' local shapes."""

    def __init__(self, *solids):
        self.solids = {s.body.body_id: s for s in solids}

    def _hits(self, solid, face_ids, origin, direction):
        pl = solid.placement
        o, d = pl.local_point(origin), pl.local_vector(direction)
        out = []
        for fid in face_ids:
            for t, n in solid.shapes[fid].hits(o, d):
                out.append(Hit(t, add(origin, mul(direction, t)), fid, pl.vector(n)))
        return sorted(out, key=lambda h: h.t)

    def pierce(self, body, origin, direction):
        solid = self.solids[body.body_id]
        return self._hits(solid, list(solid.shapes), origin, direction)

    def meridian(self, body, face_id, origin, axis, toward, radii):
        solid = self.solids[body.body_id]
        out = []
        for r in radii:
            hits = self._hits(solid, [face_id], add(origin, mul(toward, r)), axis)
            out.append(min((h.t for h in hits), key=abs) if hits else None)
        return out


def lens(body_id, front, back, thickness, rim, placement=IDENTITY, *, front_extent=None, back_extent=None,
         name=None, z0=0.0, keep=None):
    """A round singlet: profiles ``None`` (plane), a signed radius, ``("cone", slope)`` or ``("free", sag)``; faces up
    to their extents (default the rim radius) with a flat step out to the rim when smaller."""
    shapes = []
    edges = []
    for profile, z, extent, out in ((front, z0, front_extent or rim, -1), (back, z0 + thickness, back_extent or rim, 1)):
        if profile is None:
            face = disk(z, extent, out)
            edge = z
        elif isinstance(profile, tuple) and profile[0] == "cone":
            face = Cone(z, profile[1], extent, out)
            edge = face.edge_z()
        elif isinstance(profile, tuple) and profile[0] == "free":
            face = Freeform(z, profile[1], extent, out)
            edge = face.edge_z()
        elif keep is not None and out == -1:
            face = [Cap(z, profile, extent, out, keep=k) for k in keep]
            edge = face[0].edge_z()
        else:
            face = Cap(z, profile, extent, out)
            edge = face.edge_z()
        shapes += face if isinstance(face, list) else [face]
        if extent < rim:
            shapes.append(disk(edge, rim, out, inner=extent))
        edges.append(edge)
    shapes.append(Rim(rim, min(edges), max(edges)))
    return Solid(body_id, shapes, placement, name)


def cylinder_lens(body_id, radius, thickness, hx, hy, placement=IDENTITY):
    """A rectangular plano-convex cylindrical lens: curved face at z = 0 (straight along local X), plane at
    ``thickness``, four side planes."""
    curved = CylinderFace(0.0, radius, hx, hy, -1)
    z_edge = curved.zv + curved.sag(hy)
    box = lambda p: abs(p[0]) <= hx + EPS and abs(p[1]) <= hy + EPS and -EPS <= p[2] <= thickness + EPS  # noqa: E731
    sides = [Flat((s * hx, 0.0, thickness / 2), (s, 0.0, 0.0), box,
                  [(s * hx, y, z) for y in (-hy, hy) for z in (z_edge, thickness)]) for s in (1, -1)]
    sides += [Flat((0.0, s * hy, (z_edge + thickness) / 2), (0.0, s, 0.0),
                   lambda p: abs(p[0]) <= hx + EPS and z_edge - EPS <= p[2] <= thickness + EPS,
                   [(x, s * hy, z) for x in (-hx, hx) for z in (z_edge, thickness)]) for s in (1, -1)]
    return Solid(body_id, [curved, rect(thickness, hx, hy, 1)] + sides, placement)


def right_angle_prism(body_id, placement=IDENTITY, *, midpoints=True):
    """Legs 10 mm along x and z, height 10 mm along y (y = -5 .. 5): five planar faces."""
    tri = [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)]

    def loop(points):
        out = list(points)
        if midpoints:
            out += [mul(add(a, b), 0.5) for a, b in zip(points, points[1:] + points[:1])]
        return out

    def face(point, normal, corners, area):
        return Flat(point, normal, lambda p: True, loop(corners), area)

    shapes = [
        face((5.0, 0.0, 0.0), (0.0, 0.0, -1.0), [(0.0, -5.0, 0.0), (10.0, -5.0, 0.0), (10.0, 5.0, 0.0), (0.0, 5.0, 0.0)],
             100.0),
        face((0.0, 0.0, 5.0), (-1.0, 0.0, 0.0), [(0.0, -5.0, 0.0), (0.0, 5.0, 0.0), (0.0, 5.0, 10.0), (0.0, -5.0, 10.0)],
             100.0),
        face((5.0, 0.0, 5.0), (1.0, 0.0, 1.0), [(10.0, -5.0, 0.0), (0.0, -5.0, 10.0), (0.0, 5.0, 10.0), (10.0, 5.0, 0.0)],
             100.0 * math.sqrt(2)),
        face((3.0, 5.0, 3.0), (0.0, 1.0, 0.0), [(x, 5.0, z) for x, z in tri], 50.0),
        face((3.0, -5.0, 3.0), (0.0, -1.0, 0.0), [(x, -5.0, z) for x, z in tri], 50.0),
    ]
    return Solid(body_id, shapes, placement, centroid=(10 / 3, 0.0, 10 / 3))


# ---------------------------------------------------------------------------------------------------------- Engine glue

def material(material_id, index):
    return {"material_id": material_id, "display_name": f"constant index {index}",
            "dispersion": {"kind": "CONSTANT_INDEX", "refractive_index": str(index)},
            "valid_band_nm": {"min_nm": "400", "max_nm": "1100", "status": "DECLARED"}}


def project(element, role="lens", materials=()):
    """A Project of the element at its CAD pose and a laser 60 mm before it along its local +Z, in vacuum (so a
    constant index is the index the lens formulas use)."""
    pose = element.pose_in_cad
    laser = {"instance_id": "SRC", "optical_role": "source",
             "custom_part": {"custom_part_key": "laser", "description": "test laser"},
             "nominal_pose": {"position_mm": list(to_cad(element, (0.0, 0.0, -60.0))),
                              "quaternion_wxyz": pose["quaternion_wxyz"]},
             "source_model": {"model_kind": "GAUSSIAN_BEAM", "wavelength_nm": 587.6, "power_w": 0.001,
                              "waist_radius_mm": 1.0, "waist_position_mm": 0.0, "m2": 1.0,
                              "polarization": {"kind": "LINEAR", "angle_deg": 0.0}}}
    doc = {"schema": "opensci.project", "project_schema_version": "2.0", "design_intent": "OPTICAL_SYSTEM",
           "components": [laser, {"instance_id": "E1", "optical_role": role,
                           "custom_part": {"custom_part_key": "cad-e1", "description": "imported from CAD"},
                           "nominal_pose": element.pose_in_cad,
                           "optical_model_id": element.optical_model["model_id"]}],
           "observations": [], "targets": [], "optical_models": [element.optical_model],
           "environment": {"pressure_pa": "0"}}
    if materials:
        doc["model_materials"] = list(materials)
    return doc


def engine_check(test, doc):
    from os_optics.local import json_api

    result = json_api.check_project(doc)
    test.assertTrue(result["ok"], result.get("error"))
    return result


def engine_efl(test, doc, axis=None):
    from os_optics.local import json_api

    request = {"components": ["E1"], "wavelength_nm": 587.6}
    if axis:
        request["axis"] = axis
    result = json_api.paraxial_analysis(doc, request)
    test.assertTrue(result["ok"], result.get("error") or result.get("problems"))
    return result["system"]["efl_mm"]


def thick_lens_efl(n, r1, r2, t):
    c1 = 0.0 if r1 is None else 1 / r1
    c2 = 0.0 if r2 is None else 1 / r2
    return 1 / ((n - 1) * (c1 - c2 + (n - 1) * t * c1 * c2 / n))


def build(solids, role="lens", materials=None, **options):
    geometry = FakeGeometry(*solids)
    bodies = [s.body for s in solids]
    materials = {b.body_id: "GLASS" for b in bodies} if materials is None else materials
    return optics.build_element(bodies, role=role, materials=materials, model_id="cad-e1", geometry=geometry,
                                band_nm=BAND, **options)


def surfaces(element):
    return element.optical_model["model"]["surfaces"]


def to_cad(element, local):
    """A point of the element frame in the CAD frame (through ``pose_in_cad``)."""
    pose = element.pose_in_cad
    return add(rotate(pose["quaternion_wxyz"], local), pose["position_mm"])


# ------------------------------------------------------------------------------------------------------------- tests

class RecognitionTest(unittest.TestCase):
    def test_biconvex_lens_axis_order_and_signed_radii(self):
        solid = lens("B1", 50.0, -80.0, 5.0, 12.7, OBLIQUE)
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(candidate, optics.Candidate)
        self.assertEqual(candidate.kind, "LENS")
        axis = OBLIQUE.vector((0.0, 0.0, 1.0))
        expected = axis if max(axis, key=abs) > 0 else mul(axis, -1.0)
        for a, b in zip(candidate.z_axis, expected):
            self.assertAlmostEqual(a, b, places=12)
        self.assertEqual([s.face_id for s in candidate.surfaces], ["F1", "F2"])
        self.assertAlmostEqual(candidate.surfaces[0].radius_mm, 50.0, places=9)
        self.assertAlmostEqual(candidate.surfaces[1].radius_mm, -80.0, places=9)
        self.assertEqual(candidate.side_faces, ("F3",))
        self.assertEqual(candidate.outline, "ROUND")

    def test_reversed_light_direction_reverses_surfaces_and_signs(self):
        solid = lens("B1", 50.0, -80.0, 5.0, 12.7, OBLIQUE)
        default = optics.recognize(solid.body, FakeGeometry(solid))
        flipped = optics.recognize(solid.body, FakeGeometry(solid), axis_direction=mul(default.z_axis, -1.0))
        self.assertEqual([s.face_id for s in flipped.surfaces], ["F2", "F1"])
        self.assertAlmostEqual(flipped.surfaces[0].radius_mm, 80.0, places=9)
        self.assertAlmostEqual(flipped.surfaces[1].radius_mm, -50.0, places=9)

    def test_default_light_direction_is_the_canonical_axis_sign(self):
        # local +Z placed along CAD -Z, and along (-1, 1, 0) (a tie between x and y: x decides)
        for placement, cad in ((Placement((1.0, 0.0, 0.0), math.pi), (0.0, 0.0, 1.0)),
                               (Placement((-1.0, -1.0, 0.0), math.pi / 2), (1.0, -1.0, 0.0))):
            solid = lens("B1", 40.0, None, 4.0, 10.0, placement)
            candidate = optics.recognize(solid.body, FakeGeometry(solid))
            for a, b in zip(candidate.z_axis, unit(cad)):
                self.assertAlmostEqual(a, b, places=12)

    def test_seam_split_face_is_one_optical_surface(self):
        solid = lens("B1", 30.0, -30.0, 6.0, 10.0, keep=(lambda p: p[0] >= -EPS, lambda p: p[0] <= EPS))
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(candidate, optics.Candidate)
        self.assertEqual(sorted(candidate.surfaces[0].face_ids), ["F1", "F2"])

    def test_window_axicon_and_cylinder_kinds(self):
        window = lens("B1", None, None, 3.0, 12.5)
        self.assertEqual(optics.recognize(window.body, FakeGeometry(window)).kind, "WINDOW")
        axicon = lens("B2", ("cone", 0.2), None, 5.0, 12.5)
        self.assertEqual(optics.recognize(axicon.body, FakeGeometry(axicon)).kind, "AXICON")
        cyl = cylinder_lens("B3", 25.0, 4.0, 10.0, 6.0, OBLIQUE)
        candidate = optics.recognize(cyl.body, FakeGeometry(cyl))
        self.assertEqual((candidate.kind, candidate.outline), ("CYLINDRICAL_LENS", "RECTANGULAR"))
        straight = OBLIQUE.vector((1.0, 0.0, 0.0))
        self.assertAlmostEqual(abs(dot(candidate.x_axis, straight)), 1.0, places=12)

    def test_polyhedron_is_a_prism(self):
        solid = right_angle_prism("B1")
        self.assertEqual(optics.recognize(solid.body, FakeGeometry(solid)).kind, "PRISM")

    def test_non_coaxial_spheres_are_refused(self):
        solid = lens("B1", 50.0, -50.0, 5.0, 12.7)
        shifted = Cap(5.0, -50.0, 12.7, 1)
        shifted.c = (0.3, 0.0, shifted.c[2])
        solid = Solid("B1", [solid.shapes["F1"], shifted, solid.shapes["F3"]])
        result = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(result, optics.Unrecognized)
        self.assertEqual(result.code, "OPTIC_NOT_RECOGNIZED")
        self.assertEqual(result.details["faces"], ["F2"])

    def test_cone_apex_off_the_axis_is_refused(self):
        solid = lens("B1", ("cone", 0.2), None, 5.0, 12.5)
        cone = solid.shapes["F1"]

        class Offset(Cone):
            def surface(self, pl):
                s = super().surface(pl)
                return Surface(s.kind, s.basis, s.source_type, origin=add(s.origin, (0.0, 0.5, 0.0)), axis=s.axis,
                               semi_angle=s.semi_angle)

        moved = Offset(cone.za, cone.slope, cone.a, cone.out)
        solid = Solid("B1", [moved, solid.shapes["F2"], solid.shapes["F3"]])
        result = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(result, optics.Unrecognized)
        self.assertEqual(result.details["faces"], ["F1"])

    def test_three_optical_faces_on_the_axis_are_refused(self):
        solid = lens("B1", 50.0, -50.0, 5.0, 12.7)
        inner = disk(2.5, 5.0, 1)
        solid = Solid("B1", list(solid.shapes.values()) + [inner])
        result = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(result, optics.Unrecognized)
        self.assertEqual(result.code, "OPTIC_NOT_RECOGNIZED")
        self.assertEqual(result.details["faces"], ["F1", "F4", "F2"])

    def test_tilted_plane_on_the_axis_is_refused(self):
        solid = lens("B1", 50.0, None, 5.0, 12.7)
        tilt = (math.sin(0.01), 0.0, math.cos(0.01))
        wedge = Flat((0.0, 0.0, 5.0), tilt, lambda p: math.hypot(p[0], p[1]) <= 12.7, circle(12.7, 5.0), 500.0)
        solid = Solid("B1", [solid.shapes["F1"], wedge, solid.shapes["F3"]])
        result = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(result, optics.Unrecognized)
        self.assertEqual(result.details["faces"], ["F2"])

    def test_mesh_and_open_shell_are_not_optics(self):
        mesh_body = Body("B1", None, (), "MESH", (), 1.0, 1.0, ((0, 0, 0), (1, 1, 1)), (0.5, 0.5, 0.5))
        self.assertEqual(optics.recognize(mesh_body, FakeGeometry()).code, "OPTIC_NOT_ANALYTIC")
        solid = lens("B2", 50.0, -50.0, 5.0, 12.7)
        solid.body.kind = "OPEN_SHELL"
        self.assertEqual(optics.recognize(solid.body, FakeGeometry(solid)).code, "OPTIC_NOT_RECOGNIZED")

    def test_an_axicons_small_flat_tip_is_the_cone_apex(self):
        solid = tipped_axicon(0.25, OBLIQUE)
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(candidate, optics.Candidate)
        self.assertEqual(candidate.kind, "AXICON")
        front = candidate.surfaces[0] if candidate.surfaces[0].profile == "cone" else candidate.surfaces[1]
        self.assertEqual((front.profile, sorted(front.face_ids)), ("cone", ["F1", "F2"]))
        for a, b in zip(front.point, OBLIQUE.point((0.0, 0.0, 0.0))):  # the apex, not the flat
            self.assertAlmostEqual(a, b, places=9)
        self.assertAlmostEqual(front.deviation_mm, 0.05, places=12)  # the flat lies 0.2 * 0.25 mm short of the apex
        self.assertAlmostEqual(abs(front.linear_sag_coefficient), 0.2, places=12)
        self.assertEqual([n["code"] for n in front.notes], ["AXICON_TIP_AS_APEX"])
        self.assertIn("AXICON_TIP_AS_APEX", [n["code"] for n in candidate.notes])

    def test_a_flat_beyond_the_tip_limit_stays_a_plane(self):
        solid = tipped_axicon(2.0)  # 2 mm of a 12.5 mm reach is more than optics.AXICON_TIP_LIMIT
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertEqual(candidate.kind, "WINDOW")
        self.assertEqual([s.profile for s in candidate.surfaces], ["plane", "plane"])
        self.assertNotIn("AXICON_TIP_AS_APEX", [n["code"] for n in candidate.notes])

    def test_an_edge_face_slightly_off_the_axis_is_noted_and_one_far_off_is_refused(self):
        base = lens("B1", 50.0, -50.0, 5.0, 12.7)
        rim = base.shapes["F3"]
        for shift, accepted in ((0.05, True), (0.5, False)):  # the limit: optics.EDGE_DECENTRE_LIMIT of the 12.7 reach
            solid = Solid("B1", [base.shapes["F1"], base.shapes["F2"], OffsetRim(rim.r, rim.zlo, rim.zhi, (shift, 0, 0))])
            result = optics.recognize(solid.body, FakeGeometry(solid))
            if accepted:
                self.assertIsInstance(result, optics.Candidate)
                self.assertEqual(result.kind, "LENS")
                note = next(n for n in result.notes if n["code"] == "EDGE_DECENTRED")
                self.assertEqual(note["faces"], ["F3"])
                self.assertIn("0.05 mm", note["message"])
            else:
                self.assertIsInstance(result, optics.Unrecognized)
                self.assertIn("not coaxial", result.message)

    def test_an_axicon_whose_cone_is_off_its_rim_takes_the_cones_axis(self):
        # the cone's apex 0.05 mm off the rim's axis (within the edge limit): the optical axis is the cone's, the rim
        # the decentred edge
        solid = tipped_axicon(0.25)
        cone = solid.shapes["F1"]

        class Shifted(TipCone):
            def surface(self, pl):
                s = super().surface(pl)
                return Surface(s.kind, s.basis, s.source_type, origin=add(s.origin, (0.05, 0.0, 0.0)), axis=s.axis,
                               semi_angle=s.semi_angle)

        moved = Shifted(cone.za, cone.slope, cone.a, cone.out, tip=cone.tip)
        solid = Solid("B1", [moved] + [solid.shapes[f] for f in ("F2", "F3", "F4")])
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(candidate, optics.Candidate)
        self.assertEqual(candidate.kind, "AXICON")
        for a, b in zip(candidate.origin, (0.05, 0.0, 0.0)):
            self.assertAlmostEqual(a, b, places=12)
        note = next(n for n in candidate.notes if n["code"] == "EDGE_DECENTRED")
        self.assertEqual(note["faces"], ["F4"])

    def test_a_recognized_faces_tolerance_widens_by_its_deviation(self):
        # a free-form cone recognized within 2e-5 mm whose axis is 1.4e-6 rad off: within its own tolerance (the
        # deviation over the face's size), not within the analytic direction tolerance of 1e-6 rad
        for deviation, accepted in ((2e-5, True), (0.0, False)):
            solid = tipped_axicon(0.25, tilt=1.4e-6, deviation=deviation)
            result = optics.recognize(solid.body, FakeGeometry(solid))
            if accepted:
                self.assertIsInstance(result, optics.Candidate)
                self.assertEqual(result.kind, "AXICON")
                self.assertGreaterEqual(max(s.deviation_mm for s in result.surfaces), deviation)
            else:
                self.assertIsInstance(result, optics.Unrecognized)

    def test_faces_that_reach_a_fraction_of_the_body_are_a_stem_not_an_optic(self):
        # the axis crosses two small spherical ends of a large body (a ball-tipped screw seen along its axis)
        solid = lens("B1", 3.0, -3.0, 5.0, 12.7, front_extent=2.0, back_extent=2.0)
        result = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(result, optics.Unrecognized)
        self.assertIn("stem, tip or hole", result.message)
        self.assertEqual(result.details["faces"], ["F1", "F3"])

    def test_light_beside_the_axis_must_cross_only_the_optical_faces(self):
        base = lens("B1", 50.0, -50.0, 5.0, 12.7)
        ring = disk(2.5, 9.0, 1, inner=4.0)  # an inner annular face the axis misses but light at 6.35 mm meets
        solid = Solid("B1", list(base.shapes.values()) + [ring])
        result = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(result, optics.Unrecognized)
        self.assertIn("crosses the body at faces F1, F4, F2", result.message)

    def test_a_plano_cylindrical_lens_is_not_read_as_a_window_along_its_cylinder(self):
        # the cylinder's axis runs inside the body (radius 3 < thickness 4): along it the body is a window between the
        # end faces, across it a cylindrical lens
        solid = cylinder_lens("B1", 3.0, 4.0, 10.0, 2.0)
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(candidate, optics.Candidate)
        self.assertEqual(candidate.kind, "CYLINDRICAL_LENS")
        self.assertAlmostEqual(abs(candidate.surfaces[0].radius_mm), 3.0, places=12)

    def test_free_form_halves_through_the_vertex_are_one_surface(self):
        sag = even_asphere(30.0, -0.5, [1e-5])
        halves = [FreeformHalf(0.0, sag, 10.0, -1, side) for side in (1, -1)]
        back = disk(5.0, 10.0, 1)
        solid = Solid("B1", halves + [back, Rim(10.0, halves[0].edge_z(), 5.0)])
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(candidate, optics.Candidate)
        self.assertEqual((candidate.surfaces[0].profile, sorted(candidate.surfaces[0].face_ids)), ("fit", ["F1", "F2"]))

    def test_no_axis_names_the_free_form_faces(self):
        front = Freeform(0.0, even_asphere(30.0, -0.5, [1e-5]), 10.0, -1)
        solid = Solid("B1", [front, disk(5.0, 10.0, 1)])
        result = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertIsInstance(result, optics.Unrecognized)
        self.assertTrue(result.message.startswith("no optical axis"))
        self.assertIn("faces F1 are free-form", result.message)
        self.assertEqual(result.details["faces"], ["F1"])


class LensModelTest(unittest.TestCase):
    def test_singlet_model_pose_and_vertices(self):
        solid = lens("B1", 50.0, -80.0, 5.0, 12.7, OBLIQUE, name="L1")
        element = build([solid])
        model = element.optical_model["model"]
        self.assertEqual(element.kind, "LENS")
        self.assertEqual([(s["vertex_z_mm"], s["radius_mm"]) for s in surfaces(element)],
                         [("0", "50"), ("5", "-80")])
        self.assertEqual((model["edge_radius_mm"], surfaces(element)[0]["clear_radius_mm"]), ("12.7", "12.7"))
        self.assertEqual(element.optical_model["frame"]["symmetry"], "ROTATIONAL_ABOUT_LOCAL_Z")
        self.assertEqual(element.accuracy, {"basis": "ANALYTIC", "max_deviation_mm": 0.0})
        # local (0, 0, z) of each vertex lands on the CAD axis point of the face
        for local, cad in (((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)), ((0.0, 0.0, 5.0), (0.0, 0.0, 5.0))):
            for a, b in zip(to_cad(element, local), OBLIQUE.point(cad)):
                self.assertAlmostEqual(a, b, places=9)
        # local +Z is the light direction; the sphere centre of S1 is 50 mm along it
        centre = to_cad(element, (0.0, 0.0, 50.0))
        for a, b in zip(centre, OBLIQUE.point((0.0, 0.0, 50.0))):
            self.assertAlmostEqual(a, b, places=9)

    @requires_engine
    def test_singlet_focal_length_matches_the_thick_lens_formula(self):
        for front, back, t in ((50.0, -80.0, 5.0), (-60.0, 25.0, 4.0), (None, -40.0, 3.0)):
            element = build([lens("B1", front, back, t, 12.0, OBLIQUE)])
            doc = project(element, materials=[material("GLASS", N_INDEX)])
            engine_check(self, doc)
            self.assertAlmostEqual(engine_efl(self, doc) / thick_lens_efl(N_INDEX, front, back, t), 1.0, delta=1e-9)

    @requires_engine
    def test_smaller_faces_get_their_own_edges(self):
        element = build([lens("B1", 60.0, -60.0, 6.0, 12.7, OBLIQUE, front_extent=11.0, back_extent=12.0)])
        rows = surfaces(element)
        self.assertEqual(element.optical_model["model"]["edge_radius_mm"], "12.7")
        self.assertEqual((rows[0]["clear_radius_mm"], rows[0]["edge_radius_mm"]), ("11", "11"))
        self.assertEqual(rows[1]["clear_radius_mm"], "12")
        self.assertNotIn("edge_radius_mm", rows[1])
        engine_check(self, project(element, materials=[material("GLASS", N_INDEX)]))

    def test_outline_shrinks_when_the_largest_face_cannot_reach_it(self):
        element = build([lens("B1", 12.0, -12.0, 8.0, 12.7, front_extent=11.5, back_extent=11.5)])
        self.assertEqual(element.optical_model["model"]["edge_radius_mm"], "11.5")
        self.assertEqual([w["code"] for w in element.warnings], ["OUTLINE_REDUCED"])

    @requires_engine
    def test_axicon_sag_follows_the_cone(self):
        for slope in (0.2, -0.15):
            solid = lens("B1", ("cone", slope), None, 6.0, 12.5, OBLIQUE)
            element = build([solid])
            self.assertEqual(element.kind, "AXICON")
            coefficient = float(surfaces(element)[0]["linear_sag_coefficient"])
            self.assertAlmostEqual(coefficient, slope, places=12)
            # a point of the CAD cone face, seen in the element frame, lies at z = L * rho
            cone = solid.shapes["F1"]
            for rho in (3.0, 9.0):
                cad = OBLIQUE.point((rho * 0.6, rho * 0.8, cone.za + cone.slope * rho))
                local = rotate((element.pose_in_cad["quaternion_wxyz"][0],
                                *[-c for c in element.pose_in_cad["quaternion_wxyz"][1:]]),
                               sub(cad, element.pose_in_cad["position_mm"]))
                # (the fake pierces the apex through a double root: its vertex is good to ~1e-7 mm)
                self.assertAlmostEqual(local[2], coefficient * math.hypot(local[0], local[1]), delta=1e-6)
            engine_check(self, project(element, materials=[material("GLASS", N_INDEX)]))

    def test_axicon_with_light_reversed_has_the_apex_last(self):
        solid = lens("B1", ("cone", 0.2), None, 6.0, 12.5)
        element = build([solid], axis_direction=(0.0, 0.0, -1.0))
        rows = surfaces(element)
        self.assertNotIn("linear_sag_coefficient", rows[0])
        self.assertAlmostEqual(float(rows[1]["linear_sag_coefficient"]), -0.2, places=12)
        self.assertAlmostEqual(float(rows[1]["vertex_z_mm"]), 6.0, places=9)

    @requires_engine
    def test_cylindrical_lens_focuses_along_y(self):
        element = build([cylinder_lens("B1", 25.0, 4.0, 10.0, 6.0, OBLIQUE)])
        model = element.optical_model["model"]
        rows = surfaces(element)
        self.assertEqual((rows[0]["radius_mm"], rows[0]["cylinder_axis"]), ("25", "X"))
        self.assertEqual(model["edge_half_widths_mm"], ["10", "6"])
        self.assertEqual(rows[0]["clear_half_widths_mm"], ["10", "6"])
        self.assertEqual(element.optical_model["frame"]["symmetry"], "NONE")
        straight = OBLIQUE.vector((1.0, 0.0, 0.0))
        self.assertAlmostEqual(abs(dot(rotate(element.pose_in_cad["quaternion_wxyz"], (1.0, 0.0, 0.0)), straight)),
                               1.0, places=12)
        doc = project(element, materials=[material("GLASS", N_INDEX)])
        engine_check(self, doc)
        self.assertAlmostEqual(engine_efl(self, doc, axis="Y") / thick_lens_efl(N_INDEX, 25.0, None, 4.0), 1.0,
                               delta=1e-9)

    @requires_engine
    def test_cemented_doublet_is_one_sequence(self):
        crown = lens("B1", 50.0, -45.0, 5.0, 12.7, OBLIQUE, name="crown")
        flint = lens("B2", -45.0, -200.0, 2.0, 12.7, OBLIQUE, z0=5.0, name="flint")
        loose = lens("B3", 40.0, None, 3.0, 12.7, OBLIQUE, z0=20.0)
        groups = optics.group_cemented([loose.body, flint.body, crown.body], FakeGeometry(crown, flint, loose))
        self.assertEqual([[b.body_id for b in g] for g in groups], [["B3"], ["B1", "B2"]])
        element = build([flint, crown], materials={"B1": "CROWN", "B2": "FLINT"})
        self.assertEqual((element.kind, element.bodies, element.media), ("CEMENTED", ("B1", "B2"), ("CROWN", "FLINT")))
        self.assertEqual([(s["vertex_z_mm"], s["radius_mm"]) for s in surfaces(element)],
                         [("0", "50"), ("5", "-45"), ("7", "-200")])
        self.assertIn("CEMENT_LAYER_NOT_MODELLED", element.optical_model["model"]["approximations"])
        doc = project(element, materials=[material("CROWN", N_INDEX), material("FLINT", N_FLINT)])
        engine_check(self, doc)
        # ABCD of three refractions and two transfers, reduced angles
        m = [[1.0, 0.0], [0.0, 1.0]]
        for n1, n2, r, gap in ((1.0, N_INDEX, 50.0, 0.0), (N_INDEX, N_FLINT, -45.0, 5.0 / N_INDEX),
                               (N_FLINT, 1.0, -200.0, 2.0 / N_FLINT)):
            m = [[m[0][0] + gap * m[1][0], m[0][1] + gap * m[1][1]], m[1]]
            power = (n2 - n1) / r
            m = [m[0], [m[1][0] - power * m[0][0], m[1][1] - power * m[0][1]]]
        self.assertAlmostEqual(engine_efl(self, doc) / (-1 / m[1][0]), 1.0, delta=1e-9)

    def test_bodies_with_a_gap_are_not_cemented(self):
        crown = lens("B1", 50.0, -45.0, 5.0, 12.7)
        flint = lens("B2", -45.0, -200.0, 2.0, 12.7, z0=5.2)
        groups = optics.group_cemented([crown.body, flint.body], FakeGeometry(crown, flint))
        self.assertEqual([[b.body_id for b in g] for g in groups], [["B1"], ["B2"]])
        with self.assertRaises(wc.WorkflowError) as caught:
            build([crown, flint])
        self.assertEqual(caught.exception.code, "OPTIC_NOT_RECOGNIZED")

    def test_material_is_required(self):
        with self.assertRaises(wc.WorkflowError) as caught:
            build([lens("B1", 50.0, -50.0, 5.0, 12.7)], materials={})
        self.assertEqual((caught.exception.code, caught.exception.details["bodies"]), ("MATERIAL_REQUIRED", ["B1"]))

    def test_unrecognized_body_is_refused_with_its_reason(self):
        solid = lens("B1", 50.0, -50.0, 5.0, 12.7)
        solid = Solid("B1", list(solid.shapes.values()) + [disk(2.5, 5.0, 1)])
        with self.assertRaises(wc.WorkflowError) as caught:
            build([solid])
        self.assertEqual(caught.exception.code, "OPTIC_NOT_RECOGNIZED")


def even_asphere(radius, conic, coefficients):
    return lambda rho: optics.asphere_sag(rho, radius, conic, coefficients)


class AsphereTest(unittest.TestCase):
    TRUTH = (20.0, -0.6, (2e-5, -3e-8))

    def test_free_form_face_needs_the_fit_flag(self):
        solid = lens("B1", ("free", even_asphere(*self.TRUTH)), -60.0, 6.0, 8.0, OBLIQUE)
        candidate = optics.recognize(solid.body, FakeGeometry(solid))
        self.assertEqual(candidate.fit_faces, ("F1",))
        with self.assertRaises(wc.WorkflowError) as caught:
            build([solid])
        self.assertEqual((caught.exception.code, caught.exception.details["faces"]), ("OPTIC_NOT_ANALYTIC", ["B1/F1"]))

    @requires_engine
    def test_fitted_asphere_reproduces_the_face(self):
        sag = even_asphere(*self.TRUTH)
        element = build([lens("B1", ("free", sag), -60.0, 6.0, 8.0, OBLIQUE)], fit_aspheres=True)
        row = element.surfaces[0]
        self.assertEqual((row["kind"], row["basis"], element.accuracy["basis"]), ("asphere", "FITTED", "FITTED"))
        self.assertLessEqual(row["fit"]["max_mm"], optics.ASPHERE_FIT_TARGET_MM)
        s1 = surfaces(element)[0]
        fitted = even_asphere(float(s1["radius_mm"]), float(s1.get("conic", 0)),
                              [float(a) for a in s1.get("aspheric_coefficients", [])])
        self.assertLess(max(abs(fitted(r) - sag(r)) for r in (k * 0.08 for k in range(101))), 1e-6)
        self.assertAlmostEqual(float(s1["radius_mm"]), 20.0, delta=1e-5)
        engine_check(self, project(element, materials=[material("GLASS", N_INDEX)]))

    def test_fit_recovers_an_exact_conic(self):
        sag = even_asphere(-35.0, -1.0, ())
        fit = optics.fit_even_asphere([(r, sag(r)) for r in (k * 0.25 for k in range(41))])
        self.assertAlmostEqual(fit.radius_mm, -35.0, places=6)
        self.assertAlmostEqual(fit.conic, -1.0, places=5)
        self.assertEqual(fit.coefficients, ())
        self.assertLess(fit.max_mm, 1e-9)

    def test_non_rotational_face_is_refused(self):
        sag = even_asphere(*self.TRUTH)
        solid = lens("B1", ("free", sag), -60.0, 6.0, 8.0)
        face = solid.shapes["F1"]
        base_hits = face.hits
        # a 20 um astigmatic term: the face is no longer a surface of revolution
        face.hits = lambda o, d: [(t + 2e-2 * (o[0] ** 2 - o[1] ** 2) / 64.0, n) for t, n in base_hits(o, d)]
        with self.assertRaises(wc.WorkflowError) as caught:
            build([solid], fit_aspheres=True)
        self.assertEqual(caught.exception.code, "OPTIC_NOT_ANALYTIC")
        self.assertGreater(caught.exception.details["fit"]["max_mm"], optics.ASPHERE_FIT_LIMIT_MM)


class MirrorTest(unittest.TestCase):
    @requires_engine
    def test_concave_mirror_has_a_positive_radius_toward_the_light(self):
        solid = lens("B1", -200.0, None, 6.0, 12.7, OBLIQUE)
        element = build([solid], role="mirror", materials={})
        rows = surfaces(element)
        self.assertEqual((element.kind, rows[0]["traced"], rows[0]["radius_mm"]), ("MIRROR", "REFLECTED", "200"))
        self.assertEqual(element.optical_model["model"]["media"], [])
        # local +Z is the coated face's outward normal (toward the light, CAD -Z of the lens frame)
        z = rotate(element.pose_in_cad["quaternion_wxyz"], (0.0, 0.0, 1.0))
        self.assertAlmostEqual(dot(z, OBLIQUE.vector((0.0, 0.0, -1.0))), 1.0, places=12)
        geometry = element.optical_model["design_geometry"]
        self.assertEqual((geometry["kind"], geometry["diameter_mm"]), ("CYLINDER", "25.4"))
        self.assertAlmostEqual(float(geometry["z_min_mm"]), -6.0, places=9)
        self.assertAlmostEqual(float(geometry["z_max_mm"]), 200 - math.sqrt(200 ** 2 - 12.7 ** 2), places=9)
        self.assertEqual(element.warnings[0]["code"], "IDEAL_REFLECTOR")
        engine_check(self, project(element, role="mirror"))

    def test_flat_mirror_needs_the_coated_face(self):
        solid = lens("B1", None, None, 6.0, 12.7)
        with self.assertRaises(wc.WorkflowError) as caught:
            build([solid], role="mirror", materials={})
        self.assertEqual(caught.exception.code, "MIRROR_FACE_REQUIRED")
        self.assertEqual(sorted(c["face_id"] for c in caught.exception.details["candidates"]), ["F1", "F2"])

    @requires_engine
    def test_flat_mirror_on_the_named_face(self):
        solid = lens("B1", None, None, 6.0, 12.7, OBLIQUE)
        element = build([solid], role="mirror", materials={}, reflect_face="F2")
        self.assertNotIn("radius_mm", surfaces(element)[0])
        for a, b in zip(element.pose_in_cad["position_mm"], OBLIQUE.point((0.0, 0.0, 6.0))):
            self.assertAlmostEqual(a, b, places=9)
        engine_check(self, project(element, role="mirror"))

    def test_unknown_face_is_refused(self):
        with self.assertRaises(wc.WorkflowError) as caught:
            build([lens("B1", None, None, 6.0, 12.7)], role="mirror", materials={}, reflect_face="F9")
        self.assertEqual(caught.exception.code, "FACE_NOT_FOUND")

    def test_a_rectangular_spherical_mirror_is_centred_on_its_outline(self):
        # a concave sphere face cut to 24 x 6 mm, its boundary sampled unevenly (dense toward -x): the vertex is the
        # middle of the outline, so the half widths are the box's, not grown by an off-centre vertex
        hx, hy, thickness = 12.0, 3.0, 6.0

        class RectCap(Cap):
            def contains(self, p):
                return abs(p[0]) <= hx + EPS and abs(p[1]) <= hy + EPS and super().contains(p)

            def boundary(self):
                xs = [-hx + 2 * hx * (k / 40) ** 3 for k in range(41)]
                ys = [hy * (k / 6 - 1) for k in range(13)]
                return ([(x, y, self.zv + self.sag(math.hypot(x, y))) for x in xs for y in (-hy, hy)]
                        + [(x, y, self.zv + self.sag(math.hypot(x, y))) for x in (-hx, hx) for y in ys])

        cap = RectCap(0.0, -60.0, math.hypot(hx, hy), -1)
        box = lambda p: abs(p[0]) <= hx + EPS and abs(p[1]) <= hy + EPS  # noqa: E731
        sides = [Flat((s * hx, 0.0, thickness / 2), (s, 0.0, 0.0), box,
                      [(s * hx, y, z) for y in (-hy, hy) for z in (cap.sag(math.hypot(hx, y)), thickness)])
                 for s in (1, -1)]
        sides += [Flat((0.0, s * hy, thickness / 2), (0.0, s, 0.0), box,
                       [(x, s * hy, z) for x in (-hx, hx) for z in (cap.sag(math.hypot(x, hy)), thickness)])
                  for s in (1, -1)]
        for placement in (IDENTITY, OBLIQUE):
            solid = Solid("B1", [cap, rect(thickness, hx, hy, 1)] + sides, placement)
            element = build([solid], role="mirror", materials={}, reflect_face="F1")
            model = element.optical_model["model"]
            widths = sorted(float(w) for w in model["edge_half_widths_mm"])
            self.assertEqual(len(widths), 2)
            self.assertAlmostEqual(widths[0], hy, delta=1e-6)
            self.assertAlmostEqual(widths[1], hx, delta=1e-6)
            clear = sorted(float(w) for w in model["surfaces"][0]["clear_half_widths_mm"])
            self.assertAlmostEqual(clear[0], hy, delta=1e-6)
            self.assertAlmostEqual(clear[1], hx, delta=1e-6)
            self.assertEqual(model["surfaces"][0]["radius_mm"], "60")
            for a, b in zip(element.pose_in_cad["position_mm"], placement.point((0.0, 0.0, 0.0))):
                self.assertAlmostEqual(a, b, delta=1e-6)


class PrismTest(unittest.TestCase):
    @requires_engine
    def test_prism_is_an_exact_facet_solid(self):
        solid = right_angle_prism("B1", OBLIQUE)
        element = build([solid], role="prism")
        model = element.optical_model["model"]
        self.assertEqual((model["model_kind"], model["approximation"], model["medium"]),
                         ("FACET_SOLID", "FACETED_EXACT", "GLASS"))
        self.assertEqual(len(model["vertices_mm"]), 6)
        self.assertEqual(len(model["triangles"]), 8)
        vertices = [tuple(float(c) for c in v) for v in model["vertices_mm"]]
        volume = sum(dot(vertices[a], (vertices[b][1] * vertices[c][2] - vertices[b][2] * vertices[c][1],
                                       vertices[b][2] * vertices[c][0] - vertices[b][0] * vertices[c][2],
                                       vertices[b][0] * vertices[c][1] - vertices[b][1] * vertices[c][0]))
                     for a, b, c in model["triangles"]) / 6
        self.assertAlmostEqual(volume, 500.0, places=3)
        self.assertEqual(element.accuracy["basis"], "FACETED_EXACT")
        for a, b in zip(element.pose_in_cad["position_mm"], OBLIQUE.point((10 / 3, 0.0, 10 / 3))):
            self.assertAlmostEqual(a, b, places=9)
        engine_check(self, project(element, role="prism", materials=[material("GLASS", N_INDEX)]))

    def test_mirrored_prism_face_is_a_reflecting_group(self):
        element = build([right_angle_prism("B1")], role="prism", reflect_face="F3")
        groups = element.optical_model["model"]["facet_groups"]
        self.assertEqual(groups, [{"triangles": next(r["triangles"] for r in element.surfaces if r["face_id"] == "F3"),
                                   "traced": "REFLECTED"}])
        self.assertEqual(len(groups[0]["triangles"]), 2)

    def test_caller_mesh_is_used_and_must_lie_on_the_faces(self):
        corners = [(0.0, -5.0, 0.0), (10.0, -5.0, 0.0), (0.0, -5.0, 10.0),
                   (0.0, 5.0, 0.0), (10.0, 5.0, 0.0), (0.0, 5.0, 10.0)]
        triangles = ((0, 4, 1), (0, 3, 4), (0, 2, 5), (0, 5, 3), (1, 4, 5), (1, 5, 2), (3, 5, 4), (0, 1, 2))
        element = build([right_angle_prism("B1")], role="prism", mesh=Mesh(tuple(corners), triangles))
        self.assertEqual(element.optical_model["model"]["triangles"], [list(t) for t in triangles])
        bent = list(corners)
        bent[5] = (0.0, 5.0, 10.5)
        with self.assertRaises(wc.WorkflowError) as caught:
            build([right_angle_prism("B1")], role="prism", mesh=Mesh(tuple(bent), triangles))
        self.assertEqual(caught.exception.code, "OPTIC_NOT_RECOGNIZED")


if __name__ == "__main__":
    unittest.main()
