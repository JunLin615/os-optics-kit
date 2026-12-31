"""Optional area and angular normalization of sampled watts. No implicit spectral response."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ..._path_records import index, number, text
from ...geometry3d import add, cross, dot, scale, sub, unit
from .geometry import MissingGeometry, Window, checked_keys, require_frame


def _segment(angle: float) -> float:
    """Area of the segment of a unit circle with half-angle 'angle'."""
    if angle < 0.001:
        return angle ** 3 * (2 / 3 - angle ** 2 * 2 / 15)
    return angle - math.cos(angle) * math.sin(angle)


def _cone_angles(angle_deg: float, axial_cosine: float) -> tuple[float, float]:
    """Integrate 1 and |n·d| over a cone, including cones meeting both sides of the plane.

    For a cap crossing the horizon, its signed projection is the projected boundary ellipse.
    The projection of the hidden part is a unit-circle segment minus an ellipse segment. Add it
    twice to obtain the absolute projection. Caps over a hemisphere use the complementary cap.
    """
    theta = math.radians(angle_deg)
    omega = 4 * math.pi * math.sin(theta / 2) ** 2
    angle = min(theta, math.pi - theta)
    s, c = math.sin(angle), math.cos(angle)
    t = min(1.0, abs(axial_cosine))
    projected = math.pi * t * s * s
    if s > t:
        span = math.sqrt((s - t) * (s + t))
        projected += 2 * (_segment(math.atan2(span, c)) - t * s * s * _segment(math.atan2(span, c * t)))
    return omega, projected if angle_deg <= 90 else 2 * math.pi - projected


def _band_part(low: float, high: float, t: float, h: float) -> tuple[float, float]:
    """Difference of two coaxial cap integrals in one hemisphere, with |n·d| projection.

    Use the input width directly, even for two almost equal caps. The cosines are evaluated
    at the complementary angles so that a rim on the receiver horizon has exactly zero cosine.
    """
    sa, sb = math.sin(math.radians(low)), math.sin(math.radians(high))
    ca, cb = math.sin(math.radians(90 - low)), math.sin(math.radians(90 - high))
    dc = 2 * math.sin(math.radians((low + high) / 2)) * math.sin(math.radians(high - low) / 2)
    omega = math.tau * dc
    ds2 = (ca + cb) * dc  # sin²(high) - sin²(low)
    one_minus_t = h * h / (1 + t)

    def span_squared(s, c):
        return (s - t) * (s + t) if s <= c else (h - c) * (h + c)

    upper = span_squared(sb, cb)
    if upper <= 0:
        return omega, math.pi * t * ds2

    # Separate any one-sided part at sin(theta) = t. The remaining rims straddle the horizon.
    lower = span_squared(sa, ca)
    one_side = 0.
    if lower <= 0:
        one_side = math.pi * t * max(0., ds2 - upper)
        sa, ca, lower = t, h, 0.
        ds2 = min(ds2, upper)
        dc = ds2 / (ca + cb)
    ra, rb = math.sqrt(lower), math.sqrt(lower + ds2)

    # The two-sided cap projection is 2 [x - r c + t s² (pi/2 - y)] for r² = s² - t²,
    # x = atan2(r, c), y = atan2(r, t c). Form the increments by determinants, using
    # rb - ra = ds2 / (rb + ra), including for a narrow band tangent to the horizon.
    det = ca * ds2 / (ra + rb) + ra * dc
    xdot, ydot = ra * rb + ca * cb, ra * rb + t * t * ca * cb
    dx, dy = math.atan2(det, xdot), math.atan2(t * det, ydot)
    delta = math.atan2(one_minus_t * (ra * rb - t * ca * cb) * det, xdot * ydot + t * det * det)

    # Retain the small residual D(dx) - t sa² D(dy), D(z) = z - sin(z), when t is near 1.
    # delta is dx - dy. The segment identity gives D without subtracting two nearly equal numbers.
    difference = 4 * (math.copysign(_segment(abs(delta) / 4), delta)
                      + math.sin(delta / 2) * math.sin((dx + dy) / 4) ** 2)
    residual = (one_minus_t + t * ca * ca) * 2 * _segment(dx / 2) + t * sa * sa * difference
    weight = ((ra + rb) ** 2 + dc * dc) / 2 + t * t * ds2 / ((sa + sb) * sb)
    projected = one_side + 2 * (residual + weight * math.sin(dx) + t * ds2 * math.atan2(t * cb, rb))
    return omega, projected


def _band_angles(inner: float, outer: float, axis: list[float], normal: list[float]) -> tuple[float, float]:
    """Antipodal directions have the same absolute projection. Fold the far side before differencing."""
    # A small tilt still matters near the horizon, even if its cosine rounds to one.
    t, h = abs(dot(axis, normal)), math.hypot(*cross(axis, normal))
    length = math.hypot(t, h)
    t, h = t / length, h / length
    if outer <= 90:
        return _band_part(inner, outer, t, h)
    if inner >= 90:
        return _band_part(180 - outer, 180 - inner, t, h)
    front, front_projected = _band_part(inner, 90., t, h)
    back, back_projected = _band_part(180 - outer, 90., t, h)
    return front + back, front_projected + back_projected


def _segment_projection(corners: list[list[float]], normal: list[float]) -> float:
    """Projection on one side of a plane, by the boundary integral 1/2 ∮ d × dd on the unit sphere."""
    polygon = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        u, v = dot(a, normal), dot(b, normal)
        if u >= 0:
            polygon.append(a)
        if u < 0 < v or v < 0 < u:
            polygon.append(add(a, scale(sub(b, a), u / (u - v))))
    if len(polygon) < 3:
        return 0.0
    # Translate the polygon's vector-area sum to its first vertex. The leading terms of
    # successive arcs would otherwise cancel almost completely in a narrow off-axis window.
    base = polygon[0]
    b_norm = math.hypot(*base)
    offsets = []
    for q in polygon:
        delta = sub(q, base)
        length = math.hypot(*q)
        dr = dot(add(q, base), delta) / (length + b_norm)
        offsets.append(scale(sub(delta, scale(base, dr / b_norm)), 1 / length))
    terms = []
    origin = scale(base, 1 / b_norm)
    for a, b in zip(offsets, offsets[1:] + offsets[:1]):
        terms.append(dot(cross(a, b), normal))
        arc = cross(add(origin, a), sub(b, a))
        sine = math.hypot(*arc)
        if sine:
            angle = math.atan2(sine, dot(add(origin, a), add(origin, b)))
            correction = angle / sine - 1 if angle > 0.001 else angle ** 2 / 6 + 7 * angle ** 4 / 360
            terms.append(dot(arc, normal) * correction)
    return abs(math.fsum(terms)) / 2


def _slope_angles(bounds: list[float], normal: list[float]) -> tuple[float, float]:
    """Rectangle in x/z, y/z. Reversing every direction leaves the absolute projection unchanged."""
    x0, y0, x1, y1 = bounds
    if x0 == x1 or y0 == y1:
        return 0.0, 0.0
    corners = [[x, y, 1.0] for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    a, b, c, d = [unit(q) for q in corners]
    # Both triangles have the same unnormalized triple product.
    determinant = (x1 - x0) * (y1 - y0) / math.hypot(*corners[0]) / math.hypot(*corners[2])
    omega = math.fsum(2 * math.atan2(determinant / math.hypot(*vertex), 1 + dot(a, p) + dot(p, q) + dot(q, a))
                      for p, q, vertex in ((b, c, corners[1]), (c, d, corners[3])))
    return omega, _segment_projection(corners, normal) + _segment_projection(corners, scale(normal, -1))


def _disc_angles(w: Window, grid: tuple[int, int, int]) -> tuple[float, float]:
    """Midpoint quadrature over a rectangle and a circular aperture. No automatic refinement."""
    assert w.center is not None and w.region_mm is not None
    u0, v0, u1, v1 = w.region_mm
    n, nr, na = grid
    center, axis = w.center, w.axis
    if not w.local:
        f = require_frame(w.frame)
        center, axis = f.local(sub(center, f.center)), f.local(axis)
    tangent = unit(cross([1, 0, 0] if abs(axis[0]) < 0.9 else [0, 1, 0], axis))
    bitangent = cross(axis, tangent)
    cos_limit = math.cos(math.radians(w.half_angle_deg)) if w.half_angle_deg is not None else 0.0
    # Equal-area rings and azimuth sectors. The pupil axis follows the arriving light.
    def contributions():
        for ir in range(nr):
            radius = w.radius * math.sqrt((ir + 0.5) / nr)
            for ia in range(na):
                phi = math.tau * (ia + 0.5) / na
                qx, qy, qz = add(center, add(scale(tangent, radius * math.cos(phi)),
                                             scale(bitangent, radius * math.sin(phi))))
                for i in range(n):
                    x = qx - (u0 + (u1 - u0) * (i + 0.5) / n)
                    for j in range(n):
                        y = qy - (v0 + (v1 - v0) * (j + 0.5) / n)
                        distance = math.hypot(x, y, qz)
                        if distance == 0:
                            raise MissingGeometry("pupil meets the receiver at a quadrature point")
                        incidence = (x * axis[0] + y * axis[1] + qz * axis[2]) / distance
                        if incidence > 0 and incidence >= cos_limit:
                            weight = (w.radius / distance) ** 2 * incidence
                            yield weight, weight * abs(qz / distance)

    omega = projected = 0.0
    for dw, dp in contributions():
        omega += dw
        projected += dp
    factor = math.pi / (nr * na * n * n)
    omega, projected = omega * factor, projected * factor
    if not (0 < omega <= math.tau and 0 < projected <= math.pi):
        raise MissingGeometry("pupil extent unresolved on this quadrature grid")
    return omega, projected


@dataclass(frozen=True)
class Photometry:
    efficacy: dict[float, float]
    calibration: str | None
    grid: tuple[int, int, int] | None


def photometry(settings: dict) -> Photometry:
    checked_keys(settings, {"efficacy_lm_W", "calibration", "quadrature"}, "photometry")
    response = settings.get("efficacy_lm_W", {})
    if not isinstance(response, dict):
        raise ValueError("efficacy_lm_W maps each wavelength in nm to its luminous efficacy")
    efficacy = {}
    for name, value in response.items():
        wavelength = number(float(name) if isinstance(name, str) else name)
        if wavelength <= 0 or wavelength in efficacy or number(value) < 0:
            raise ValueError("efficacy_lm_W needs unique positive wavelengths and nonnegative lm/W")
        efficacy[wavelength] = float(value)
    calibration = text(settings["calibration"], "calibration") if "calibration" in settings else None
    grid = None
    if "quadrature" in settings:
        values = settings["quadrature"]
        if not isinstance(values, (list, tuple)) or len(values) != 3 or any(index(n) < 1 for n in values):
            raise ValueError("quadrature requires positive [receiver_per_axis, radial, azimuth] counts")
        grid = values[0], values[1], values[2]
    return Photometry(efficacy, calibration, grid)


def _extent(w: Window, settings: Photometry) -> dict:
    if w.region_mm is None:
        return {"reason": "supply region_mm for an area denominator"}
    u0, v0, u1, v1 = w.region_mm
    area = (u1 - u0) * (v1 - v0)
    if area <= 0:
        return {"reason": "the selected region has zero area"}
    result: dict = {"area_mm2": area}
    try:
        if w.kind == "cone":
            assert w.half_angle_deg is not None
            if w.inner_half_angle_deg:
                normal = [0.0, 0.0, 1.0] if w.local else require_frame(w.frame).normal
                omega, projected = _band_angles(w.inner_half_angle_deg, w.half_angle_deg, w.axis, normal)
                result["method"] = "analytic_cone_band"
            else:
                cosine = w.axis[2] if w.local else dot(w.axis, require_frame(w.frame).normal)
                omega, projected = _cone_angles(w.half_angle_deg, cosine)
                result["method"] = "analytic_cone"
        elif w.bounds is not None:
            normal = [0.0, 0.0, 1.0] if w.local else require_frame(w.frame).normal
            omega, projected = _slope_angles(w.bounds, normal)
            result["method"] = "spherical_polygon"
        elif w.center is not None:
            if settings.grid is None:
                raise MissingGeometry("supply quadrature for a finite pupil extent")
            result.update(method="midpoint_pupil", quadrature=list(settings.grid),
                          evaluations=settings.grid[0] ** 2 * settings.grid[1] * settings.grid[2])
            omega, projected = _disc_angles(w, settings.grid)
        else:
            raise MissingGeometry("supply an angular window for a radiance denominator")
        if projected <= 0 or omega <= 0:
            raise MissingGeometry("zero projected solid angle")
        result.update(solid_angle_sr=omega, projected_solid_angle_sr=projected,
                      projected_area_mm2=area * projected / omega, extent_m2_sr=area * 1e-6 * projected)
    except MissingGeometry as exc:
        result["reason"] = str(exc)
    return result


def _flux(rows: list[dict], table: dict[float, float]) -> float | None:
    if not table or any(row.get("wavelength_nm") not in table for row in rows if row["power_W"]):
        return None
    return math.fsum(row["power_W"] * table[row["wavelength_nm"]] for row in rows if row["power_W"])


def measure(rows: list[dict], main: list[dict] | None, w: Window, settings: Photometry,
            *, limits: list[str] | None = None) -> dict:
    """Mean over the declared spatial and angular window. Powers already include spectral weights."""
    extent = _extent(w, settings)
    area = extent.get("area_mm2")
    g = extent.get("extent_m2_sr")
    result: dict = {"geometry": extent, "basis": "sampled_model", "calibration": settings.calibration,
                    "efficacy_lm_W": {str(k): v for k, v in settings.efficacy.items()}}
    for prefix, sample in (("", rows), ("main_", main)):
        if sample is None:
            continue
        if limits or not sample:
            result[prefix + "coverage_issue"] = ", ".join(limits) if limits else "no sampled crossings"
            for key in ("irradiance_W_m2", "radiance_W_m2_sr", "luminous_flux_lm", "luminance_cd_m2"):
                result[prefix + key] = None
            continue
        power = math.fsum(r["power_W"] for r in sample)
        flux = _flux(sample, settings.efficacy)
        result[prefix + "irradiance_W_m2"] = power / (area * 1e-6) if area else None
        result[prefix + "radiance_W_m2_sr"] = power / g if g else None
        result[prefix + "luminous_flux_lm"] = flux
        result[prefix + "luminance_cd_m2"] = flux / g if g and flux is not None else None
        if flux is None:
            result[prefix + "spectral_issue"] = "supply efficacy_lm_W for each contributing wavelength"
    return result
