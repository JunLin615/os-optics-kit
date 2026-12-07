"""Spot diagrams of a finished run for the broadcast page: where the run's own pupil rays land on its image plane.

Read from the run directory the Engine wrote (``ray_data.json`` for the rays, ``simulation_result.json`` for the
observation plane's axes), only once the hub has accepted that run as an attempt's current result. Points are in the
plane's own (u, v) axes, in mm, relative to each field's centroid over all its wavelengths, so one field's colours
overlay as in an ordinary spot diagram. Presentation only: the targets and their values stay the Engine's.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

MAX_FIELDS = 4
MAX_POINTS = 96


def _vec(value: Any) -> list[float] | None:
    if isinstance(value, list) and len(value) == 3 and all(isinstance(c, (int, float)) for c in value):
        return [float(c) for c in value]
    return None


def _planes(result: dict[str, Any]) -> dict[str, tuple[list[float], list[float], list[float] | None]]:
    planes = {}
    for obs in result.get("observations") or []:
        plane = obs.get("plane") if isinstance(obs, dict) else None
        if not isinstance(plane, dict):
            continue
        u, v = _vec(plane.get("u_axis")), _vec(plane.get("v_axis"))
        if u and v and isinstance(obs.get("observation_id"), str):
            planes[obs["observation_id"]] = (u, v, _vec(plane.get("normal")))
    return planes


def _ends(path: dict[str, Any]) -> dict[str, list[list[float]]]:
    """Where the path's pupil rays cross an observation plane (the last plane each ray met), by plane."""
    ends: dict[str, list[list[float]]] = {}
    for ray in (path.get("pupil") or {}).get("rays") or []:
        if not isinstance(ray, dict):
            continue
        surfaces, points = ray.get("surface_ids"), ray.get("points_mm")
        if not isinstance(surfaces, list) or not isinstance(points, list) or len(points) != len(surfaces):
            continue
        for surface, point in zip(reversed(surfaces), reversed(points)):
            if isinstance(surface, str) and surface.startswith("observation/"):
                hit = _vec(point)
                if hit:
                    ends.setdefault(surface[len("observation/"):], []).append(hit)
                break
    return ends


def _launch(path: dict[str, Any]) -> list[float] | None:
    directions = (path.get("chief") or {}).get("directions")
    first = _vec(directions[0]) if isinstance(directions, list) and directions else None
    if not first:
        return None
    n = math.sqrt(sum(c * c for c in first)) or 1.0
    return [c / n for c in first]


def _thin(points: list[list[float]], limit: int) -> list[list[float]]:
    if len(points) <= limit:
        return points
    step = len(points) / limit
    return [points[int(i * step)] for i in range(limit)]


def spot_diagrams(run_dir: str | Path, *, max_fields: int = MAX_FIELDS,
                  max_points: int = MAX_POINTS) -> list[dict[str, Any]]:
    """``[{"field_deg", "observation_id", "rms_mm", "extent_mm", "rays": [{"wavelength_nm", "points": [[u, v]]}]}]``.

    One entry per field (a launch direction of the rays, its angle to the plane's normal in ``field_deg``) on an
    observation plane, first ``max_fields`` in the run's order; an empty list when the run has no pupil rays on a plane (a non-imaging Project) or its files are not
    readable as expected."""
    root = Path(run_dir)
    try:
        rays = json.loads((root / "ray_data.json").read_text(encoding="utf-8"))
        result = json.loads((root / "simulation_result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(rays, dict) or not isinstance(result, dict):
        return []
    planes = _planes(result)
    # A field is one launch direction of the rays (a source's angle), whatever its wavelengths.
    fields: dict[tuple[str, tuple[float, ...]], list[tuple[float | None, list[list[float]]]]] = {}
    launches: dict[tuple[str, tuple[float, ...]], list[float] | None] = {}
    for path in rays.get("paths") or []:
        if not isinstance(path, dict):
            continue
        launch = _launch(path)
        wavelength = path.get("wavelength_nm")
        for obs_id, ends in _ends(path).items():
            if obs_id not in planes:
                continue
            key = (obs_id, tuple(round(c, 4) for c in launch) if launch else (len(fields),))
            if key not in fields and len(fields) >= max_fields:
                continue
            launches[key] = launch
            fields.setdefault(key, []).append(
                (float(wavelength) if isinstance(wavelength, (int, float)) else None, ends))
    out = []
    for key, groups in fields.items():
        obs_id = key[0]
        u, v, normal = planes[obs_id]
        launch = launches.get(key)
        field_deg = None
        if launch and normal:
            cos = abs(sum(a * b for a, b in zip(launch, normal))) / (math.sqrt(sum(c * c for c in normal)) or 1.0)
            field_deg = float(f"{math.degrees(math.acos(min(1.0, cos))):.3g}")
        flat = [p for _, ends in groups for p in ends]
        cx = sum(p[0] for p in flat) / len(flat)
        cy = sum(p[1] for p in flat) / len(flat)
        cz = sum(p[2] for p in flat) / len(flat)

        def uv(p: list[float]) -> list[float]:
            d = (p[0] - cx, p[1] - cy, p[2] - cz)
            return [d[0] * u[0] + d[1] * u[1] + d[2] * u[2], d[0] * v[0] + d[1] * v[1] + d[2] * v[2]]

        all_uv = [uv(p) for p in flat]
        rms = math.sqrt(sum(a * a + b * b for a, b in all_uv) / len(all_uv))
        extent = max(max(abs(a), abs(b)) for a, b in all_uv)
        out.append({
            "field_deg": field_deg,
            "observation_id": obs_id,
            "rms_mm": float(f"{rms:.6g}"),
            "extent_mm": float(f"{extent:.6g}"),
            "rays": [{"wavelength_nm": wavelength,
                      "points": [[float(f"{a:.5g}"), float(f"{b:.5g}")] for a, b in
                                 (uv(p) for p in _thin(ends, max_points))]}
                     for wavelength, ends in groups],
        })
    return out


def thinned(spots: list[dict[str, Any]], max_points: int) -> list[dict[str, Any]]:
    """The same diagrams with at most ``max_points`` points per wavelength (for a result's history)."""
    return [{**field, "rays": [{**ray, "points": _thin(ray["points"], max_points)} for ray in field["rays"]]}
            for field in spots]
