"""Local evidence limits for a selected view, independent of other views and of tracing."""

from __future__ import annotations

import math

from ..._path_records import index, number, vector
from ...geometry3d import angle_deg, norm, scale, sub, unit
from .geometry import ANGLE_EPS_RAD, MissingGeometry, Window, checked_keys, rectangle, require_frame, window


def _rect_coverage(region, box):
    u0, v0, u1, v1 = region
    left, bottom, right, top = box
    if left <= u0 and bottom <= v0 and u1 <= right and v1 <= top:
        return "inside"
    if u1 < left or v1 < bottom or u0 > right or v0 > top:
        return "outside"
    return "partial"


def _corners(region):
    x0, y0, x1, y1 = region
    return [(x0, y0), (x0, y1), (x1, y0), (x1, y1)]


def _aperture_coverage(region, frame):
    """Containment of the whole nominal rectangle, including the interior of a central obscuration."""
    aperture = frame.get("aperture") or {}
    if not aperture:
        if frame.get("size_mm") is None:
            return "unrestricted"
        w, h = vector(frame["size_mm"], 2)
        return _rect_coverage(region, (-w / 2, -h / 2, w / 2, h / 2))
    shape = aperture.get("shape")
    cx, cy = vector(aperture.get("center_offset_mm", [0, 0]), 2)
    if shape == "rectangle":
        a, b = number(aperture.get("half_width_mm")), number(aperture.get("half_height_mm"))
        return _rect_coverage(region, (cx - a, cy - b, cx + a, cy + b))
    if shape == "circle":
        radius = number(aperture.get("radius_mm"))
        blocked = number(aperture.get("obstruction_radius_mm", 0))
        x0, y0, x1, y1 = region
        nearest = math.hypot(max(x0 - cx, cx - x1, 0), max(y0 - cy, cy - y1, 0))
        farthest = max(math.hypot(x - cx, y - cy) for x, y in _corners(region))
        if nearest > radius or farthest < blocked:
            return "outside"
        return "inside" if nearest >= blocked and farthest <= radius else "partial"
    # The native Project admits circles and rectangles. An unsupported receiver shape may
    # contain an internal gap even if all four corners are inside it.
    return "unknown"


def _caps(view: Window):
    """Enclosing cones in receiver coordinates, sufficient to prove angular containment.

    For a slope box the four corners generate a convex cone. A finite pupil is bounded
    by the sphere around its aperture from each corner of the spatial window.
    """
    def local(d):
        return d if view.local else require_frame(view.frame).local(d)

    if view.bounds is not None:
        return [(local(scale(unit([x, y, 1.0]), view.axis[2])), 0.) for x, y in _corners(view.bounds)]
    if view.half_angle_deg is not None:
        return [(local(view.axis), view.half_angle_deg)]
    if view.center is not None and view.region_mm is not None:
        center = view.center
        if not view.local:
            f = require_frame(view.frame)
            center = f.local(sub(center, f.center))
        caps = []
        for x, y in _corners(view.region_mm):
            offset = sub(center, [x, y, 0.])
            length = norm(offset)
            if length <= view.radius:
                return []
            caps.append((unit(offset), math.degrees(math.asin(view.radius / length))))
        return caps
    return []


def _band_coverage(view: Window, direction, axis, limit, inner=0.0, *, two_sided=False):
    """Bound all angles to the earlier axis, including directions absent from the surviving rows."""
    lo, hi = view.inner_half_angle_deg, view.half_angle_deg
    assert hi is not None
    offset = angle_deg(direction, axis)
    if offset == 0 or (two_sided and offset == 180):
        if (inner and hi <= inner) or (lo and lo >= limit and not two_sided):
            return "outside"
        if lo >= inner and (hi <= limit or (two_sided and lo >= 180 - limit)):
            return "inside"
        if two_sided and lo >= limit and hi < 180 - limit:
            return "outside"
        return "partial"
    # Extreme separations occur on the great circle of the two axes, or at the axis or its antipode.
    near = max(0., offset - hi, lo - offset)
    far = min(180., offset + hi, (180 - offset) + (180 - lo))
    margin = 2 * math.degrees(ANGLE_EPS_RAD)
    if two_sided and near > 180 - limit + margin:
        return "inside"
    if (limit == 180 or far < limit - margin) and (not inner or near > inner + margin):
        return "inside"
    if far < inner - margin or (near > limit + margin and (not two_sided or far < 180 - limit - margin)):
        return "outside"
    return "partial"


def _angular_coverage(view: Window, axis, limit, *, two_sided=False):
    if limit >= (90 if two_sided else 180):
        return "inside"
    caps = _caps(view)
    if view.inner_half_angle_deg:
        return _band_coverage(view, caps[0][0], axis, limit, two_sided=two_sided)
    if not caps:
        return "unknown"
    directions = [axis, scale(axis, -1)] if two_sided else [axis]
    for candidate in directions:
        # A single spherical cap admits the triangle inequality even past a hemisphere.
        if len(caps) > 1 and limit > 90:
            return "unknown"
        if all(angle_deg(d, candidate) + radius <= limit + 1e-11 for d, radius in caps):
            return "inside"
    if len(caps) == 1 and all(angle_deg(caps[0][0], a) > limit + caps[0][1] + 1e-11 for a in directions):
        return "outside"
    return "partial" if view.kind in ("cone", "slopes") else "unknown"


def _prior_coverage(view: Window, prior: Window):
    """A prior gate can remove directions even if all surviving rows pass the requested view."""
    if prior.kind == "cone":
        if view.inner_half_angle_deg or prior.inner_half_angle_deg:
            if view.kind != "cone":
                return "unknown"
            direction, axis = view.axis, prior.axis
            if view.local != prior.local:
                direction, axis = _caps(view)[0][0], _caps(prior)[0][0]
            return _band_coverage(view, direction, axis, prior.half_angle_deg, prior.inner_half_angle_deg)
        axis = prior.axis if prior.local else require_frame(prior.frame).local(prior.axis)
        return _angular_coverage(view, axis, prior.half_angle_deg)
    if prior.bounds is not None:
        if view.bounds is not None and view.local == prior.local:
            if view.axis[2] != prior.axis[2]:
                return "outside"
            return _rect_coverage(view.bounds, prior.bounds)
        x0, y0, x1, y1 = prior.bounds
        normals: list[list[float]] = [[1, 0, -x0], [-1, 0, x1], [0, 1, -y0], [0, -1, y1], [0, 0, 1]]
        tests = []
        for normal in normals:
            axis = scale(unit(normal), prior.axis[2])
            if not prior.local:
                axis = require_frame(prior.frame).local(axis)
            tests.append(_angular_coverage(view, axis, 90))
        return next((s for s in ("outside", "partial", "unknown") if s in tests), "inside")
    if (prior.center is not None and view.center is not None and prior.local == view.local
            and prior.center == view.center and prior.axis == view.axis and view.radius <= prior.radius
            and (view.half_angle_deg if view.half_angle_deg is not None else 90)
            <= (prior.half_angle_deg if prior.half_angle_deg is not None else 90)):
        return "inside"
    return "unknown"


def coverage_limits(view: Window, options: dict, config: dict) -> tuple[str, list[str]]:
    """Check only evidence boundaries actually supplied by the caller."""
    frame = options.get("frame") or config.get("frame") or {}
    region = view.region_mm
    tests = {}
    if options.get("selection_unaccepted"):
        tests["unaccepted_only"] = "unknown"
    if options.get("counted_only"):
        if region is not None:
            tests["receiver_aperture"] = _aperture_coverage(region, frame)
        acceptance = frame.get("acceptance_half_angle_deg")
        if acceptance is not None and view.kind != "all":
            try:
                tests["receiver_acceptance"] = _angular_coverage(view, [0., 0., 1.], number(acceptance), two_sided=True)
            except MissingGeometry:
                tests["receiver_acceptance"] = "unknown"
    if region is not None and options.get("selection_region_mm") is not None:
        tests["selected_region"] = _rect_coverage(region, rectangle(options["selection_region_mm"]))
    if options.get("selection_view") is not None:
        prior = window({"frame": frame or None, **options["selection_view"]})
        if region is not None and prior.region_mm is not None:
            tests["selected_view_region"] = _rect_coverage(region, prior.region_mm)
        if prior.kind != "all" and (view.kind != "all" or prior.inner_half_angle_deg):
            try:
                tests["selected_view_direction"] = _prior_coverage(view, prior)
            except MissingGeometry:
                tests["selected_view_direction"] = "unknown"
    state = next((s for s in ("outside", "partial", "unknown", "inside") if s in tests.values()), "unrestricted")
    return state, [name for name, value in tests.items() if value not in ("unrestricted", "inside")]


def _sampling(stats: dict, prefix: str) -> list[str]:
    if not stats.get(prefix + "power_W"):
        return ["sampled_zero"]
    samples = stats.get(prefix + "samples")
    if samples is None:
        return ["unknown_launch_count"]
    if samples < 2 or (stats.get(prefix + "effective_samples") or 0) <= 1:
        return ["single_launch"]
    return []


def sampling_policy(spec: dict) -> dict:
    """Validate only the requested, inclusive per-window limits."""
    checked_keys(spec, {"min_samples", "min_effective_samples", "max_half_relative_difference"}, "sampling_policy")
    for name, value in spec.items():
        try:
            if name == "min_samples":
                index(value)
            elif number(value) < 0:
                raise ValueError
        except (ValueError, OverflowError) as exc:
            kind = "integer" if name == "min_samples" else "finite number"
            raise ValueError(f"sampling_policy.{name} must be a nonnegative {kind}") from exc
    return spec


def _policy_value(stats: dict, prefix: str, name: str) -> tuple[float | None, str | None]:
    """Use only the counts and half-sample estimate already measured for this population."""
    if stats["status"] == "missing_geometry":
        return None, stats["reason"]
    if prefix and stats.get("main_issue"):
        return None, stats["main_issue"]
    power = stats[prefix + "power_W"]
    if name == "max_half_relative_difference":
        half = stats.get("half_sample")
        if half is None:
            return None, "half_sample disabled"
        if "reason" in half:
            return None, half["reason"]
        if not power:
            return None, "zero full-sample power"
        return half[prefix + "difference_W"] / power, None
    value = stats[prefix + name.removeprefix("min_")]
    if value is None:
        missing_identity = stats[prefix + "samples"] is None
        return None, "missing launch identity" if missing_identity else "zero full-sample power"
    return value, None


def _policy_checks(stats: dict, prefix: str, policy: dict, issues: list[str]) -> dict:
    checks = {}
    for name, threshold in policy.items():
        value, reason = _policy_value(stats, prefix, name)
        item = {"threshold": threshold, "value": value}
        if value is None:
            item.update(state="undecided", reason=reason)
            issues.append(name + "_unavailable")
        elif (value > threshold if name == "max_half_relative_difference" else value < threshold):
            item.update(state="missed")
            issues.append(name + "_missed")
        else:
            item.update(state="met")
        checks[name] = item
    return checks


def quality(stats: dict, state: str, limits: list[str], classes: set[str], incomplete: bool,
            policy: dict | None = None) -> dict:
    """One launch cannot provide a between-launch comparison. More launches do not prove convergence."""
    shared = [*limits, *(["incomplete_sequence"] if incomplete else [])]
    if stats["status"] == "missing_geometry":
        issues = ["missing_geometry"]
        main_issues = ["missing_geometry"]
    else:
        issues = shared + _sampling(stats, "")
        main_issues = shared + (["unresolved_main"] if stats.get("main_issue") else _sampling(stats, "main_"))
    checks = {}
    if policy:
        checks["total"] = _policy_checks(stats, "", policy, issues)
        if classes:
            checks["main"] = _policy_checks(stats, "main_", policy, main_issues)
    return {
        **({"sampling_policy": checks} if checks else {}),
        "state": "limited" if issues or (classes and main_issues) else "supported",
        "coverage": state, "issues": issues, "main_issues": main_issues if classes else [],
        "decision_supported": not issues, "main_decision_supported": bool(classes) and not main_issues,
    }
