"""Geometry-only placements. No Project, material lookup, tracing or numerical extras are needed."""

from __future__ import annotations

from collections.abc import Sequence
import math
from typing import Any

from ...geometry3d import add, axis_angle, cross, dot, frame, norm, qmul, rotate, scale, sub, unit
from ..imaging import mirror_point

Record = dict[str, Any]
Vec = Sequence[float]
X, Y, Z = [1., 0., 0.], [0., 1., 0.], [0., 0., 1.]
ZERO, IDENTITY = [0., 0., 0.], [1., 0., 0., 0.]
POINT_SIZE_MM = 1e-4
_CORNER_SIGNS = ((-1, -1), (1, -1), (1, 1), (-1, 1))


def number(value: Any, key: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError(f"{key} needs a finite number")
    if positive and value <= 0:
        raise ValueError(f"{key} must be positive")
    return float(value)


def integer(value: Any, key: str, low: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < low:
        raise ValueError(f"{key} must be an integer of at least {low}")
    return value


def vector(value: Any, key: str, length: int = 3, *, positive: bool = False) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise ValueError(f"{key} needs {length} coordinates")
    return [number(item, key, positive=positive) for item in value]


def pair(value: Any, key: str, *, positive: bool = True) -> list[float]:
    return vector([value, value] if isinstance(value, (int, float)) else value, key, 2, positive=positive)


def check_keys(obj: Any, allowed: set[str], name: str) -> None:
    if not isinstance(obj, dict):
        raise ValueError(f"{name} must be an object")
    extra = set(obj) - allowed
    if extra:
        raise ValueError(f"{name} has unknown fields: {', '.join(sorted(extra))}")


def _quaternion(q: Any) -> list[float]:
    quat = vector(q, "quaternion_wxyz", 4)
    length = math.hypot(*quat)
    if not math.isfinite(length) or not length:
        raise ValueError("quaternion_wxyz needs a nonzero rotation quaternion")
    return [x / length for x in quat]


def _axes(normal: Vec, up: Vec, *, given_up: bool) -> list[float]:
    """Aim +Z, then roll +Y into the projection of up. Choose a pole only for an implicit up."""
    n = unit(normal)
    if norm(cross(unit(up), n)) < 1e-12:
        if given_up:
            raise ValueError("up must not be parallel to normal")
        up = min((X, Y, Z), key=lambda a: abs(dot(n, a)))
    u = unit(cross(up, n))
    transverse = math.hypot(n[0], n[1])
    axis = [-n[1] / transverse, n[0] / transverse, 0.] if transverse else X
    swing = axis_angle(axis, math.atan2(transverse, n[2]))
    x, y, _ = frame(swing)
    return qmul(swing, axis_angle(Z, math.atan2(dot(u, y), dot(u, x))))


def _placement(spec: Record, center: Vec | None, normal: Vec, up: Vec, size: Vec | None = None) -> Record:
    p = vector(spec.get("center_mm", center), "center_mm")
    if "quaternion_wxyz" in spec:
        if "normal" in spec or "up" in spec:
            raise ValueError("give quaternion_wxyz or normal and up, not both")
        rotation = _quaternion(spec["quaternion_wxyz"])
    else:
        rotation = _axes(vector(spec.get("normal", normal), "normal"), vector(spec.get("up", up), "up"),
                         given_up="up" in spec)
    return _describe(p, rotation, spec.get("size_mm", size))


def _describe(center: Vec, rotation: Vec, size: Vec | None) -> Record:
    u, v, n = map(list, frame(rotation))
    plane: Record = {"center_mm": list(center), "u": u, "v": v, "normal": n, "quaternion_wxyz": list(rotation)}
    if size is not None:
        w, h = plane["size_mm"] = pair(size, "size_mm")
        plane["corners_mm"] = [add(center, add(scale(u, i * w / 2), scale(v, j * h / 2))) for i, j in _CORNER_SIGNS]
    return plane


def _reflect(direction: Vec, normal: Vec) -> list[float]:
    return sub(direction, scale(normal, 2 * dot(direction, normal)))


def _mapped(plane: Record, transform: Record) -> Record:
    q = _quaternion(transform.get("quaternion_wxyz", IDENTITY))
    pos = vector(transform.get("position_mm", ZERO), "transform.position_mm")
    return _describe(add(pos, rotate(q, plane["center_mm"])), qmul(q, plane["quaternion_wxyz"]), plane.get("size_mm"))


def _board_size(spec: Record) -> list[float] | None:
    if "size_mm" in spec.get("board", {}):
        return pair(spec["board"]["size_mm"], "board.size_mm")
    if "counts" in spec and "pitch_mm" in spec:
        widths = pair(spec["pitch_mm"], "pitch_mm")
        return [c * w for c, w in zip(pair(spec["counts"], "counts"), widths)]
    return None


def array_frames(spec: Record) -> dict[str, Record]:
    """Place a board, optional source, mirrored reference and receiver.

    Lengths are in mm. The board normal points towards the nominal output half space. The source
    emits around +normal. The two reflected tangents keep their signs, so the reference normal is
    the negative of the reflected source normal. Corners start at (-u,-v) and run counterclockwise
    viewed from +normal with +v up. A transform moves the whole assembly after these choices.
    """
    if not isinstance(spec, dict):
        raise ValueError("array frames need a specification object")
    for key in ("board", "source", "image"):
        if key in spec and not isinstance(spec[key], dict) and (key == "board" or spec[key] is not None):
            raise ValueError(f"{key} must be an object")
    transform = spec.get("transform", {})
    check_keys(transform, {"position_mm", "quaternion_wxyz"}, "transform")
    board = _placement(spec.get("board", {}), ZERO, Z, Y, _board_size(spec))
    planes = {"board": board}
    source_spec = spec.get("source")
    if source_spec is not None:
        center = vector(source_spec.get("center_mm"), "source.center_mm")
        toward = sub(board["center_mm"], center)
        if not norm(toward) and "normal" not in source_spec and "quaternion_wxyz" not in source_spec:
            raise ValueError("a source at the board center needs its emission normal")
        src = _placement(source_spec, center, toward, board["v"], [POINT_SIZE_MM] * 2)
        if "size_mm" not in src:
            raise ValueError("a finite source needs size_mm, omit it for a point approximation")
        planes["source"] = src
        n = board["normal"]
        ref = _placement({}, mirror_point(center, board), scale(_reflect(src["normal"], n), -1),
                         _reflect(src["v"], n), src["size_mm"])
        planes["reference"] = ref
        if spec.get("image", {}) is not None:
            footprint = board["size_mm"] if "size_mm" in board else src["size_mm"]
            size = [max(a, b) for a, b in zip(src["size_mm"], footprint)]
            planes["image"] = _placement(spec.get("image", {}), ref["center_mm"], ref["normal"], ref["v"], size)
    elif spec.get("image") is not None:
        planes["image"] = _placement(spec["image"], None, board["normal"], board["v"], board.get("size_mm"))
    if transform:
        planes = {name: _mapped(info, transform) for name, info in planes.items()}
    if "source" in planes:
        planes["source"]["id"] = spec["source"].get("id", "SRC")
        planes["source"]["point_approximation"] = "size_mm" not in spec["source"]
    if "image" in planes:
        planes["image"]["id"] = spec.get("image", {}).get("id", "IMG")
    for plane in planes.values():
        b = planes["board"]
        if "corners_mm" in plane and plane is not b:
            depths = [dot(sub(corner, b["center_mm"]), b["normal"]) for corner in plane["corners_mm"]]
            plane["board_z_range_mm"] = [min(depths), max(depths)]
    return planes


def extra_frame(spec: Record, transform: Record, board: Record) -> Record:
    """An independent baffle or observation, specified before the whole-assembly transform."""
    plane = _placement(spec, None, board["normal"], board["v"])
    return _mapped(plane, transform) if transform else plane
