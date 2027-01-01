"""Local, signed projection across a caller-established clear span in one medium."""

from __future__ import annotations

import math

from ..._path_records import index, number, vector
from .history import MissingEvidence


class UnavailableProjection(MissingEvidence):
    """No physically supported segment to the requested parallel section."""


def _can_continue(row: dict, absorbing: bool | None) -> None:
    flag = row.get("absorbing")
    extent = row.get("absorbing_extent")
    if flag is not None and not isinstance(flag, bool):
        raise ValueError("absorbing must be boolean")
    if extent not in (None, "NONE", "ACTIVE_AREA", "UNBOUNDED_PLANE"):
        raise ValueError("unknown absorbing_extent")
    if extent == "ACTIVE_AREA" and row.get("on_area") is False and row.get("counted") is not True:
        return
    if extent in ("ACTIVE_AREA", "UNBOUNDED_PLANE") or flag is True:
        raise UnavailableProjection("cannot project past an absorbing receiver")
    if flag is False or extent == "NONE":
        return
    if absorbing is not False:
        raise UnavailableProjection("forward projection requires a known transparent crossing")


def projected_uv(row: dict, offset_mm: float, *, absorbing: bool | None = None) -> list[float]:
    """Return the local [u, v] in mm on a parallel section at signed normal offset.

    The caller establishes unobstructed straight propagation. Explicit receiver data takes precedence over
    the optional absorption fallback. A positive path length points along the ray even for a negative offset
    on a plane the ray crossed from the back.
    """
    offset = number(offset_mm)
    if absorbing is not None and not isinstance(absorbing, bool):
        raise ValueError("absorbing must be boolean")
    if row.get("u_mm") is None or row.get("v_mm") is None:
        raise UnavailableProjection("missing local crossing position")
    u, v = number(row["u_mm"]), number(row["v_mm"])
    if offset == 0:
        return [u, v]
    if any(row.get(k) is None for k in ("direction_u", "direction_v", "direction_n")):
        raise UnavailableProjection("missing crossing direction")
    du, dv, dn = number(row["direction_u"]), number(row["direction_v"]), number(row["direction_n"])
    if abs(dn) <= 1e-12:
        raise UnavailableProjection("direction nearly parallel to the observation plane")
    t = offset / dn
    if t > 0:
        _can_continue(row, absorbing)
    elif row.get("point_mm") is not None and row.get("history_complete", True) is True:
        events = row.get("events")
        prior = events[-1].get("point_mm") if events else row.get("origin_mm") if events == [] else None
        if prior is not None:
            distance = math.dist(vector(prior), vector(row["point_mm"]))
            if -t * math.hypot(du, dv, dn) > distance + 32 * math.ulp(max(1.0, distance)):
                raise UnavailableProjection("projection extends beyond the previous physical event or launch")
    return [number(u + t * du), number(v + t * dv)]


def _pair(value, check):
    pair = value if isinstance(value, (tuple, list)) else (value, value)
    if len(pair) != 2 or any(check(v) <= 0 for v in pair):
        raise ValueError("counts, pitch_mm and opening_mm need one positive value or a pair")
    return pair


class _Apertures:
    """A finite union of identical rectangular openings. The centre belongs to the entire array."""

    def __init__(self, spec: dict):
        if not isinstance(spec, dict) or set(spec) - {"pitch_mm", "opening_mm", "counts", "center_mm", "azimuth_deg"}:
            raise ValueError("apertures accepts pitch_mm, opening_mm, counts, center_mm and azimuth_deg")
        self.center = vector(spec.get("center_mm", [0, 0]), 2)
        angle = math.radians(number(spec.get("azimuth_deg", 0)))
        self.c, self.s = math.cos(angle), math.sin(angle)
        self.axes = list(zip(_pair(spec.get("counts"), index), _pair(spec.get("pitch_mm"), number),
                             _pair(spec.get("opening_mm"), number)))

    def contains(self, u: float, v: float) -> bool:
        x, y = u - self.center[0], v - self.center[1]
        for pos, (n, pitch, width) in zip((x * self.c + y * self.s, y * self.c - x * self.s), self.axes):
            mid = (n - 1) / 2
            cell = min(n - 1, max(0, round(pos / pitch + mid)))
            center = (cell - mid) * pitch
            eps = 8 * math.ulp(max(abs(x), abs(y), abs(center), width))
            if abs(pos - center) > width / 2 + eps:
                return False
        return True


class ProjectedRegion:
    """Filter by a displaced rectangle, a finite opening array, or their intersection."""

    def __init__(self, spec: dict):
        if not isinstance(spec, dict) or set(spec) - {"offset_mm", "region_mm", "apertures", "absorbing"}:
            raise ValueError("projected_region accepts offset_mm, region_mm, apertures and absorbing")
        self.offset = number(spec.get("offset_mm", 0))
        self.absorbing = spec.get("absorbing")
        if self.absorbing is not None and not isinstance(self.absorbing, bool):
            raise ValueError("absorbing must be boolean")
        self.region = vector(spec["region_mm"], 4) if "region_mm" in spec else None
        if self.region and (self.region[0] > self.region[2] or self.region[1] > self.region[3]):
            raise ValueError("projected_region requires [umin, vmin, umax, vmax]")
        self.apertures = _Apertures(spec["apertures"]) if "apertures" in spec else None
        if self.region is None and self.apertures is None:
            raise ValueError("projected_region requires region_mm or apertures")

    def contains(self, row: dict) -> bool:
        u, v = projected_uv(row, self.offset, absorbing=self.absorbing)
        if self.region is not None:
            u0, v0, u1, v1 = self.region
            if not (u0 <= u <= u1 and v0 <= v <= v1):
                return False
        return self.apertures is None or self.apertures.contains(u, v)
