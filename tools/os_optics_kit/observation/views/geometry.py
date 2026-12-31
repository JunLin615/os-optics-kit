"""Geometric windows on one plane's sampled crossings. Distances are millimetres."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ..._path_records import number, text, vector
from ...geometry3d import add, dot, norm, scale, sub, unit
from ..paths.projection import UnavailableProjection, _can_continue

ANGLE_EPS_RAD = 8 * math.ulp(1.0)


class MissingGeometry(ValueError):
    """A valid window needs evidence that a saved row or plane lacks."""


def checked_keys(obj, allowed: set[str], name: str) -> None:
    if not isinstance(obj, dict):
        raise ValueError(f"{name} must be an object")
    extra = set(obj) - allowed
    if extra:
        raise ValueError(f"unknown {name} keys: {sorted(map(str, extra))}")


def rectangle(value, name: str = "region_mm") -> list[float]:
    """Closed local bounds. Degenerate intervals can select points but have no area."""
    u0, v0, u1, v1 = vector(value, 4)
    if u0 > u1 or v0 > v1:
        raise ValueError(f"{name} requires [u_min, v_min, u_max, v_max] in ascending order")
    return [u0, v0, u1, v1]


@dataclass(frozen=True)
class Frame:
    center: list[float]
    u: list[float]
    v: list[float]
    normal: list[float]
    observation_id: str | None

    def check(self, row: dict) -> None:
        if self.observation_id is not None and row.get("observation_id") not in (None, self.observation_id):
            raise ValueError("frame.id differs from crossing observation_id")

    def local(self, direction) -> list[float]:
        return [dot(direction, axis) for axis in (self.u, self.v, self.normal)]

    def world(self, uvn) -> list[float]:
        return [uvn[0] * self.u[i] + uvn[1] * self.v[i] + uvn[2] * self.normal[i] for i in range(3)]


def checked_frame(frame: dict | None) -> Frame | None:
    if frame is None:
        return None
    if not isinstance(frame, dict):
        raise ValueError("frame must contain center_mm, u, v and normal")
    center, u, v, n = [vector(frame.get(k)) for k in ("center_mm", "u", "v", "normal")]
    error = max(abs(dot(a, b)) for a, b in ((u, v), (u, n), (v, n)))
    if max(abs(norm(a) - 1) for a in (u, v, n)) > 1e-9 or error > 1e-9:
        raise ValueError("frame.u, v and normal must be orthonormal")
    return Frame(center, u, v, n, text(frame["id"], "frame.id") if frame.get("id") is not None else None)


def require_frame(frame: Frame | None) -> Frame:
    if frame is None:
        raise MissingGeometry("supply the observation frame to convert between local and world coordinates")
    return frame


def _uv(row: dict, frame: Frame | None) -> tuple[float, float]:
    if row.get("u_mm") is not None and row.get("v_mm") is not None:
        return number(row["u_mm"]), number(row["v_mm"])
    if row.get("point_mm") is None:
        raise MissingGeometry("crossing lacks a point on the observation plane")
    f = require_frame(frame)
    p = sub(vector(row["point_mm"]), f.center)
    return dot(p, f.u), dot(p, f.v)


def direction(row: dict, local: bool, frame: Frame | None) -> list[float]:
    if not local and row.get("direction") is not None:
        return unit(vector(row["direction"]))
    if row.get("direction_u") is not None and row.get("direction_v") is not None and row.get("direction_n") is not None:
        xyz = [number(row[k]) for k in ("direction_u", "direction_v", "direction_n")]
        return unit(xyz if local else require_frame(frame).world(xyz))
    if row.get("direction") is None:
        raise MissingGeometry("crossing lacks a propagation direction")
    return unit(require_frame(frame).local(vector(row["direction"])))


@dataclass(frozen=True)
class Window:
    """A receiver selection, a cone in propagation directions or an ideal circular entrance pupil."""

    kind: str
    local: bool
    frame: Frame | None
    region_mm: list[float] | None
    axis: list[float]
    half_angle_deg: float | None
    center: list[float] | None
    radius: float
    bounds: list[float] | None
    inner_half_angle_deg: float = 0.0

    def accepts(self, row: dict) -> bool:
        if self.frame is not None:
            self.frame.check(row)
        uv = None
        if self.region_mm is not None:
            u0, v0, u1, v1 = self.region_mm
            uv = _uv(row, self.frame)
            if not (u0 <= uv[0] <= u1 and v0 <= uv[1] <= v1):
                return False
        if self.kind == "all":
            return True
        d = direction(row, self.local, self.frame)
        cosine = dot(self.axis, d)
        if self.bounds is not None:
            x0, y0, x1, y1 = self.bounds
            return cosine > 0 and x0 <= d[0] / d[2] <= x1 and y0 <= d[1] / d[2] <= y1
        if self.half_angle_deg is not None:
            # atan2 of the chord and its complement also resolves very small angular windows.
            angle = 2 * math.atan2(norm(sub(d, self.axis)), norm(add(d, self.axis)))
            if angle > math.radians(self.half_angle_deg) + ANGLE_EPS_RAD:
                return False
            # Complement exactly the closed cone at the shared edge, including its roundoff tolerance.
            if self.inner_half_angle_deg and angle <= math.radians(self.inner_half_angle_deg) + ANGLE_EPS_RAD:
                return False
        if self.center is None:
            return True
        # The pupil normal points back towards the subject. Only front arrivals in forward time count.
        if cosine <= 0:
            return False
        if not self.local and row.get("point_mm") is not None:
            point = vector(row["point_mm"])
        else:
            u, v = uv if uv is not None else _uv(row, self.frame)
            point = [u, v, 0.0]
            if not self.local:
                f = require_frame(self.frame)
                point = add(f.center, f.world(point))
        offset = sub(self.center, point)
        t = dot(offset, self.axis) / cosine
        if t <= 0:
            return False
        radial = math.hypot(*sub(offset, scale(d, t)))
        if radial > self.radius + 8 * math.ulp(self.radius):
            return False
        # A virtual clear-span estimate is useful when the receiver type is unknown. An explicit
        # absorber on this ray is positive evidence against that continuation.
        try:
            _can_continue(row, False)
        except UnavailableProjection as exc:
            raise MissingGeometry(str(exc)) from exc
        return True


def window(view: dict) -> Window:
    if not isinstance(view, dict):
        raise ValueError("view must be an object")
    kind = view.get("kind")
    if kind not in ("all", "cone", "slopes", "pupil", "camera"):
        raise ValueError("view.kind must be all, cone, slopes, pupil or camera")
    allowed = {"id", "kind", "region", "coordinates", "frame", "region_mm"}
    if kind == "cone":
        allowed.update({"axis", "inner_half_angle_deg"})
    if kind == "slopes":
        allowed.update({"bounds", "side"})
    if kind in ("cone", "camera"):
        allowed.add("half_angle_deg")
    if kind in ("pupil", "camera"):
        allowed.update({"center_mm", "normal", "diameter_mm"})
    checked_keys(view, allowed, "view")
    if "id" in view:
        text(view["id"], "view.id")
    if view.get("region", "inside") not in ("inside", "outside"):
        raise ValueError("view.region must be inside or outside")
    if view.get("coordinates", "world") not in ("local", "world"):
        raise ValueError("view.coordinates must be local or world")
    frame = checked_frame(view.get("frame"))
    region = rectangle(view["region_mm"]) if "region_mm" in view else None
    local = view.get("coordinates") == "local"
    axis = unit(vector(view.get("axis"))) if kind == "cone" else [0.0, 0.0, 1.0]
    angle = center = bounds = None
    inner = radius = 0.0
    if kind == "slopes":
        if view.get("side", "positive") not in ("positive", "negative"):
            raise ValueError("slopes.side must be positive or negative")
        bounds = rectangle(view.get("bounds"), "bounds")
        if view.get("side") == "negative":
            axis = [0.0, 0.0, -1.0]
    if kind in ("cone", "camera"):
        angle = number(view.get("half_angle_deg"))
        limit = 90 if kind == "camera" else 180
        if not 0 <= angle <= limit:
            raise ValueError(f"{kind} half_angle_deg must be in [0, {limit}]")
        if "inner_half_angle_deg" in view:
            inner = number(view["inner_half_angle_deg"])
            if inner < 0 or (inner and inner >= angle):
                raise ValueError("inner_half_angle_deg must be zero or strictly between zero and half_angle_deg")
            if inner and math.radians(inner) + ANGLE_EPS_RAD >= math.radians(angle):
                raise ValueError("cone band width is below angular resolution (8 ulps of 1 radian)")
    if kind in ("pupil", "camera"):
        center = vector(view.get("center_mm"))
        axis = scale(unit(vector(view.get("normal"))), -1)
        radius = number(view.get("diameter_mm")) / 2
        if radius <= 0:
            raise ValueError("pupil diameter_mm must be positive")
    return Window(kind, local, frame, region, axis, angle, center, radius, bounds, inner)


def in_view(row: dict, view: dict) -> bool:
    """Test one crossing. A pupil or camera assumes a straight, unobstructed virtual continuation."""
    return window(view).accepts(row)
