"""Power-weighted geometry of a single receiver's crossings. No trace or extra sampling.

All transverse distances are in the receiver's (u, v) frame. The optional world frame
projects finite design targets onto it. Their normal displacement is reported separately.
A focus scan propagates the very same sample in uniform space, including for negative offsets.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
import math

from .. import geometry3d as g

Pair = tuple[float, float]
Point = tuple[float, float, float]
Target = tuple[float, float, float | None]
GroupKey = tuple[str | None, str | None, Point | None]


def _number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} exceeds floating-point range") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _vector(values, n: int, name: str) -> list[float]:
    if not isinstance(values, (tuple, list)) or len(values) != n:
        raise ValueError(f"{name} requires {n} coordinates")
    return [_number(x, name) for x in values]


def _point(values, name: str) -> Point:
    x, y, z = _vector(values, 3, name)
    return x, y, z


def _plane(frame: dict, *, normalize: bool = False) -> tuple[Point, Point]:
    if not isinstance(frame, dict):
        raise ValueError("a plane requires center_mm and normal")
    center = _point(frame.get("center_mm"), "center_mm")
    normal = _point(frame.get("normal"), "normal")
    size = math.hypot(*normal)
    if not size or not math.isfinite(size):
        raise ValueError("a plane normal must have finite positive length")
    if normalize:
        normal = normal[0] / size, normal[1] / size, normal[2] / size
    elif abs(size - 1) > 1e-9:
        raise ValueError("receiver normal must be a unit vector")
    return center, normal


def _reflect(p: Point, center: Point, normal: Point) -> Point:
    h = 2 * g.dot(g.sub(p, center), normal)
    if not math.isfinite(h):
        raise ValueError("mirror distance exceeds floating-point range")
    return p[0] - h * normal[0], p[1] - h * normal[1], p[2] - h * normal[2]


def mirror_point(point_mm: Sequence[float], frame: dict) -> list[float]:
    """Reflect a world point across the plane defined by center_mm and a nonzero normal."""
    return _vector(_reflect(_point(point_mm, "point_mm"), *_plane(frame, normalize=True)), 3, "mirror point")


class _Receiver:
    def __init__(self, frame: dict):
        self.center, self.normal = _plane(frame)
        self.u = _point(frame.get("u"), "frame.u")
        self.v = _point(frame.get("v"), "frame.v")
        if max(abs(math.hypot(*axis) - 1) for axis in (self.u, self.v)) > 1e-9 or max(
            abs(g.dot(a, b)) for a, b in ((self.u, self.v), (self.u, self.normal), (self.v, self.normal))
        ) > 1e-9:
            raise ValueError("frame.u, frame.v and frame.normal must be orthonormal")
        self.id = frame.get("id")

    def components(self, v: Sequence[float]) -> Point:
        return g.dot(v, self.u), g.dot(v, self.v), g.dot(v, self.normal)

    def project(self, point: Point) -> Point:
        return self.components(g.sub(point, self.center))


def _target_rule(options: dict, frame: _Receiver | None) -> Callable[[dict, Point | None], Target | None]:
    def world(point: Point) -> Target:
        if frame is None:
            raise ValueError("world targets require a receiver frame")
        return frame.project(point)

    def target(spec, name: str) -> Target:
        if name == "target_uv_mm" or (name == "targets" and isinstance(spec, (list, tuple)) and len(spec) == 2):
            u, v = _vector(spec, 2, name)
            return u, v, None
        return world(_point(spec, name))

    keys = {"board", "target_mm", "target_uv_mm", "targets"} & options.keys()
    if len(keys) > 1:
        raise ValueError("choose only one of board, target_mm, target_uv_mm and targets")
    if "board" in keys:
        plane = _plane(options["board"], normalize=True)
        if frame is None:
            raise ValueError("board requires a receiver frame")
        return lambda row, origin: None if origin is None else world(_reflect(origin, *plane))
    if "targets" in keys:
        values = options["targets"]
        if not isinstance(values, dict) or any(not isinstance(k, str) or not k.strip() for k in values):
            raise ValueError("targets must map source IDs to local pairs or world triples")
        table = {k: target(v, "targets") for k, v in values.items()}
        return lambda row, origin: table.get(row.get("source_id"))
    if keys:
        key = next(iter(keys))
        common = target(options[key], key)
        return lambda row, origin: common

    def per_row(row: dict, origin: Point | None) -> Target | None:
        local = row.get("target_uv_mm")
        xyz = row.get("target_mm")
        if local is not None and xyz is not None:
            raise ValueError("a crossing cannot specify both target_mm and target_uv_mm")
        if local is not None:
            return target(local, "target_uv_mm")
        return None if xyz is None else target(xyz, "target_mm")

    return per_row


def _slope(row: dict, frame: _Receiver | None) -> Pair | None:
    local = [row.get(key) for key in ("direction_u", "direction_v", "direction_n")]
    if all(x is not None for x in local):
        u, v, n = _point(local, "local direction")
    elif frame is not None and row.get("direction") is not None:
        u, v, n = frame.components(_point(row["direction"], "direction"))
    else:
        return None
    if n == 0:
        return None
    return _number(u / n, "u slope"), _number(v / n, "v slope")


@dataclass(frozen=True, slots=True)
class _Ray:
    uv: Pair
    power: float
    sample: int | None
    origin: Point | None
    target: Target | None
    slope: Pair | None


def _group(rows: Iterable[dict], options: dict, frame: _Receiver | None,
           focus: bool) -> tuple[dict[GroupKey, list[_Ray]], str | None]:
    """Keep declared but empty fields visible. Never merge two receivers."""
    group_by_origin = options.get("group_by_origin", False)
    if not isinstance(group_by_origin, bool):
        raise ValueError("group_by_origin must be a boolean")
    target = _target_rule(options, frame)
    groups: dict[GroupKey, list[_Ray]] = {}
    plane = None
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each crossing must be a record")
        source, field, oid = (row.get(key) for key in ("source_id", "field_id", "observation_id"))
        if any(x is not None and (not isinstance(x, str) or not x.strip()) for x in (source, field, oid)):
            raise ValueError("source_id, field_id and observation_id must be nonempty strings")
        if oid is not None:
            if plane is not None and oid != plane:
                raise ValueError("select one receiver before measuring spots")
            if frame is not None and frame.id is not None and frame.id != oid:
                raise ValueError("receiver frame.id differs from observation_id")
            plane = oid
        origin = _point(row["origin_mm"], "origin_mm") if row.get("origin_mm") is not None else None
        power = _number(row.get("power_W"), "power_W")
        if power < 0:
            raise ValueError("power_W cannot be negative")
        uv = _number(row.get("u_mm"), "u_mm"), _number(row.get("v_mm"), "v_mm")
        sample = row.get("sample_index")
        if sample is not None and (type(sample) is not int or sample < 0):
            raise ValueError("sample_index must be a nonnegative integer")
        key = source, field, origin if group_by_origin else None
        ray = _Ray(uv, power, sample, origin, target(row, origin), _slope(row, frame) if focus else None)
        groups.setdefault(key, []).append(ray)
    sources = {key[0] for key in groups}
    for source in options.get("targets", {}):
        if source not in sources:
            groups[source, None, None] = []
    return groups, plane


def _inside(uv: Pair, window: list[float] | None) -> bool:
    return window is None or window[0] <= uv[0] <= window[2] and window[1] <= uv[1] <= window[3]


def _mean(values: list[Pair], weights: list[float]) -> Pair:
    # Anchoring preserves identical values exactly, in particular for bundles of parallel rays.
    a, b = values[0]
    return (a + math.fsum(w * (p[0] - a) for p, w in zip(values, weights)),
            b + math.fsum(w * (p[1] - b) for p, w in zip(values, weights)))


def _subtract(p: Pair, q: Pair) -> Pair:
    return p[0] - q[0], p[1] - q[1]


def _rms(values: list[Pair], weights: list[float]) -> list[float]:
    return [math.sqrt(math.fsum(w * p[k] ** 2 for p, w in zip(values, weights))) for k in (0, 1)]


def _power_units(rays: list[_Ray]) -> list[int]:
    """Express the original positive powers in a common exact binary unit for both radial sorts."""
    # Every denominator is a power of two. Normalizing first can put an exact 8/10
    # below 0.8, for example with three powers 1, 7, 2 in order of increasing radius.
    ratios = [r.power.as_integer_ratio() for r in rays]
    scale = max(d for _, d in ratios)
    return [n * (scale // d) for n, d in ratios]


def _radius(values: list[Pair], units: list[int], fraction: float) -> float:
    """Smallest radius enclosing at least the specified fraction of the selected power."""
    if fraction == 1:
        return max(math.hypot(*p) for p in values)
    ranked = sorted((math.hypot(*p), w) for p, w in zip(values, units, strict=True))
    full = sum(units)
    total = 0
    for radius, power in ranked:
        total += power
        # Round the dimensionless share once, to the precision of the requested fraction.
        if total / full >= fraction:
            return radius
    return ranked[-1][0]


def _spread(name: str, values: list[Pair], weights: list[float], units: list[int], fraction: float | None) -> dict:
    rms = _rms(values, weights) if values else None
    result = {f"{name}_rms_uv_mm": rms, f"{name}_rms_mm": math.hypot(*rms) if rms else None}
    if fraction is None:
        return result
    radius = _radius(values, units, fraction) if values else None
    result[f"{name}_radius_mm"] = radius
    if fraction == 0.8:
        result[f"{name}_r80_mm"] = radius
    return result


def _spot(rays: list[_Ray], centered: list[Pair], errors: list[Pair], weights: list[float],
          options: dict, out: dict) -> None:
    fraction = options["fraction"]
    units = _power_units(rays) if rays and fraction is not None and fraction < 1 else []
    out.update(_spread("centroid", centered, weights, units, fraction))
    out.update(_spread("target", errors, weights, units, fraction))
    out["sigma_uv_mm"] = out["centroid_rms_uv_mm"]
    out["bias_uv_mm"] = list(_mean(errors, weights)) if errors else None
    normal = out["target_normal_rms_mm"]
    out["target_3d_rms_mm"] = math.hypot(out["target_rms_mm"], normal) if normal is not None else None
    out["distortion_fraction"] = None
    if not errors:
        out["distortion_status"] = out["target_status"]
    elif out["kind"] == "extended" or out["target_uv_mm"] is None:
        out["distortion_status"] = "multiple_points"
    else:
        center = options["distortion_center_uv_mm"]
        ideal = math.dist(out["target_uv_mm"], center)
        out["distortion_status"] = "available" if ideal else "at_center"
        if ideal:
            out["distortion_fraction"] = (math.dist(out["centroid_uv_mm"], center) - ideal) / ideal


def _project(values: list[Pair], slopes: list[Pair], offset: float) -> list[Pair]:
    return [(u + offset * du, v + offset * dv) for (u, v), (du, dv) in zip(values, slopes)]


def _optimum(name: str, values: list[Pair], slopes: list[Pair], weights: list[float],
             bounds: list[float], frame: _Receiver | None, out: dict) -> None:
    """Minimize each quadratic sum of squared transverse errors on a closed interval."""
    lo, hi = bounds
    offsets: list[float | None] = []
    rms: list[float | None] = []
    status = []
    for k in (0, 1):
        offset = best = None
        if not values or not slopes:
            state = out["status"] if out["status"] != "ok" else out["target_status"]
        else:
            denominator = math.fsum(w * s[k] ** 2 for s, w in zip(slopes, weights))
            if denominator:
                numerator = math.fsum(w * p[k] * s[k] for p, s, w in zip(values, slopes, weights))
                offset = max(lo, min(-numerator / denominator, hi))
                state = "lower_bound" if offset == lo else "upper_bound" if offset == hi else "interior"
            else:
                state = "flat"
            best = math.sqrt(math.fsum(w * (p[k] + (offset or 0.0) * s[k]) ** 2
                                       for p, s, w in zip(values, slopes, weights)))
        offsets.append(offset)
        rms.append(best)
        status.append(state)
    out[f"best_{name}_offset_uv_mm"] = offsets
    out[f"best_{name}_rms_uv_mm"] = rms
    out[f"best_{name}_status_uv"] = status
    if frame is not None:
        out[f"best_{name}_plane_centers_mm"] = [
            None if distance is None else g.add(frame.center, g.scale(frame.normal, distance))
            for distance in offsets
        ]


def _focus(rays: list[_Ray], centered: list[Pair], errors: list[Pair], weights: list[float],
           options: dict, frame: _Receiver | None, out: dict) -> None:
    slopes = [r.slope for r in rays if r.slope is not None]
    if len(slopes) != len(rays):
        out["status"] = "incomplete_directions"
        slopes = []
    mean = _mean(slopes, weights) if slopes else (0.0, 0.0)
    tilts = [_subtract(s, mean) for s in slopes]
    _optimum("centroid", centered, tilts, weights, options["range_mm"], frame, out)
    _optimum("target", errors, slopes, weights, options["range_mm"], frame, out)
    curve = []
    if slopes and options.get("offsets_mm"):
        uv = [ray.uv for ray in rays]
        for z in options.get("offsets_mm", []):
            pos = _project(centered, tilts, z)
            err = _project(errors, slopes, z)
            curve.append({
                "offset_mm": z, "sigma_uv_mm": _rms(pos, weights),
                "target_rms_uv_mm": _rms(err, weights) if err else None,
                "outside_window_W": None if options["window_mm"] is None else math.fsum(
                    ray.power for ray, position in zip(rays, _project(uv, slopes, z))
                    if not _inside(position, options["window_mm"])
                ),
            })
    out["curve"] = curve


def _field(key: GroupKey, all_rays: list[_Ray], options: dict, frame: _Receiver | None, focus: bool) -> dict:
    inside = [r for r in all_rays if _inside(r.uv, options["window_mm"])]
    outside_power = math.fsum(r.power for r in all_rays if not _inside(r.uv, options["window_mm"]))
    rays = [r for r in inside if r.power > 0]
    power = math.fsum(r.power for r in rays)
    weights = [r.power / power for r in rays]
    origins = {r.origin for r in rays if r.origin is not None}
    known = bool(rays) and all(r.origin is not None for r in rays)
    kind = "extended" if len(origins) > 1 else "point" if known else "unknown"
    target = [r.target for r in rays if r.target is not None]
    mapped = bool(rays) and len(target) == len(rays)
    uv = [r.uv for r in rays]
    centroid = _mean(uv, weights) if uv else None
    centered = [_subtract(p, centroid) for p in uv] if centroid is not None else []
    errors = [(p[0] - t[0], p[1] - t[1]) for p, t in zip(uv, target)] if mapped else []
    distinct_uv = {(t[0], t[1]) for t in target}
    normal = [t[2] for t in target if t[2] is not None]
    world = mapped and len(normal) == len(rays)
    total = power + outside_power
    status = "ok" if rays else "no_crossings" if not all_rays else "empty_window" if not inside else "zero_power"
    out = {
        "source_id": key[0], "field_id": key[1], "status": status, "kind": kind,
        "origin_mm": list(next(iter(origins))) if kind == "point" else list(key[2]) if key[2] else None,
        "origin_count": len(origins) if known else None,
        "crossings": len(inside), "power_W": power,
        "samples": None if any(r.sample is None for r in inside) else len({r.sample for r in inside}),
        "window_excluded_crossings": len(all_rays) - len(inside), "window_excluded_W": outside_power,
        "window_excluded_fraction": outside_power / total if total else None,
        "centroid_uv_mm": list(centroid) if centroid is not None else None,
        "target_status": ("available" if mapped else status if not rays else
                          "incomplete_mapping" if target or "board" in options else "no_target"),
        "unmapped_W": math.fsum(r.power for r in rays if r.target is None),
        "target_uv_mm": list(next(iter(distinct_uv))) if mapped and len(distinct_uv) == 1 else None,
        "target_normal_mean_mm": math.fsum(w * n for n, w in zip(normal, weights)) if world else None,
        "target_normal_rms_mm": math.sqrt(math.fsum(w * n ** 2 for n, w in zip(normal, weights))) if world else None,
    }
    if focus:
        _focus(rays, centered, errors, weights, options, frame, out)
    else:
        _spot(rays, centered, errors, weights, options, out)
    return out


def _measure(rows: Iterable[dict], options: dict | None, *, focus: bool) -> dict:
    if isinstance(rows, (dict, str, bytes)) or not isinstance(rows, Iterable):
        raise ValueError("rows must contain the selected receiver's crossing records")
    if options is not None and not isinstance(options, dict):
        raise ValueError("options must be an object")
    opts = dict(options or {})
    # The caller may supply a board automatically for array data. Explicit null
    # opts out while keeping any targets attached directly to the rows.
    if opts.get("board") is None:
        opts.pop("board", None)
    allowed = {"frame", "board", "target_uv_mm", "target_mm", "targets", "window_mm", "group_by_origin"}
    specific = {"range_mm", "offsets_mm"} if focus else {"fraction", "distortion_center_uv_mm"}
    if extra := set(opts) - allowed - specific:
        raise ValueError(f"unknown measurement options: {sorted(extra)}")
    frame = _Receiver(opts["frame"]) if "frame" in opts else None
    window = None
    if "window_mm" in opts:
        window = _vector(opts["window_mm"], 4, "window_mm")
        if window[2] < window[0] or window[3] < window[1]:
            raise ValueError("window_mm must be [u_min, v_min, u_max, v_max]")
    opts["window_mm"] = window
    result: dict = {"window_mm": window}
    if focus:
        lo, hi = _vector(opts.get("range_mm"), 2, "range_mm")
        if lo >= hi:
            raise ValueError("range_mm must be an increasing interval")
        offsets = opts.get("offsets_mm", [])
        if not isinstance(offsets, (tuple, list)) or any(not lo <= _number(z, "offsets_mm") <= hi for z in offsets):
            raise ValueError("offsets_mm must be a list of offsets in range_mm")
        result.update({"method": "straight_line_fixed_sample", "range_mm": [lo, hi], "offsets_mm": list(offsets)})
    else:
        fraction = opts.setdefault("fraction", 0.8)
        if fraction is not None and not 0 < _number(fraction, "fraction") <= 1:
            raise ValueError("fraction must be in (0, 1] or null to skip radii")
        center = _vector(opts.get("distortion_center_uv_mm", [0, 0]), 2, "distortion_center_uv_mm")
        opts["distortion_center_uv_mm"] = center
        result.update({"method": "power_weighted_geometry", "fraction": opts["fraction"],
                       "distortion_center_uv_mm": center})
    try:
        groups, plane = _group(rows, opts, frame, focus)
        fields = [_field(key, rays, opts, frame, focus) for key, rays in groups.items()]
    except OverflowError as exc:
        raise ValueError("measurement exceeds floating-point range") from exc
    _check_finite(fields)
    result.update({"observation_id": plane, "input_crossings": sum(map(len, groups.values())), "fields": fields})
    return result


def _check_finite(value) -> None:
    """Arithmetic well outside the model scale must not leak NaN/Infinity into saved evidence."""
    if isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            _check_finite(item)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("measurement exceeds floating-point range")


def spot_metrics(rows: Iterable[dict], options: dict | None = None) -> dict:
    """Measure receiver footprints and, independently, errors from the selected mapping.

    A target may be a local target_uv_mm, a world target_mm, a table of targets by
    source ID, a board for reflecting each origin_mm or either target on each row.
    Use a receiver frame for world coordinates. Only measured crossings are available.
    """
    return _measure(rows, options, focus=False)


def focus_scan(rows: Iterable[dict], options: dict) -> dict:
    """Minimize transverse squared error on range_mm along the receiver normal.

    Propagation is mathematical, without any intervening interfaces or occlusion.
    The input window fixes the sample. Only offsets_mm explicitly asked for are tabulated.
    """
    return _measure(rows, options, focus=True)


__all__ = ["focus_scan", "mirror_point", "spot_metrics"]
