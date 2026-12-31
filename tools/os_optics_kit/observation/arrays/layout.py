"""Independent strip layers and channel grids, expressed as finite planar face sets."""

from __future__ import annotations

import math
import re

from ...geometry3d import add, axis_angle, cross, frame, qmul, rotate, scale
from .frames import Record, Z, check_keys, integer, number, pair, vector
from .native import Response
from .packing import Assembly, Cell, Index
from .surfaces import board_window, channel, strip

COEFFICIENTS = {"reflectance", "back_reflectance", "transmittance", "back_transmittance"}
PAIR_KEYS = COEFFICIENTS | {"counts", "pitch_mm", "depth_mm", "offset_mm"}
CROSSED_KEYS = PAIR_KEYS | {"width_mm", "length_mm", "separation_mm", "gap_mm", "order"}
CHANNEL_KEYS = PAIR_KEYS | {"opening_mm", "opening_offset_mm", "seal_edges"}
STRIP_OVERRIDE = COEFFICIENTS | {"width_mm", "length_mm", "depth_mm", "offset_mm", "z_mm"}
LAYER_KEYS = STRIP_OVERRIDE | {"id", "count", "pitch_mm", "azimuth_deg"}


def counts(spec: Record) -> tuple[int, int]:
    counts = spec.get("counts")
    if not isinstance(counts, (tuple, list)) or len(counts) != 2:
        raise ValueError("counts needs two positive integers, along lattice X and Y")
    return integer(counts[0], "counts"), integer(counts[1], "counts")


def _responses(spec: Record, *, channels: bool) -> tuple[Response, Response]:
    t = number(spec.get("transmittance", 0), "transmittance")
    front = Response(spec.get("reflectance", 0. if t else 1.), t)
    if not channels and "back_reflectance" not in spec and "back_transmittance" not in spec:
        return front, front
    return front, Response(spec.get("back_reflectance", 0.), spec.get("back_transmittance", 0.))


def _coefficients(spec: Record, axis: int) -> Record:
    return {key: pair(spec[key], key, positive=False)[axis] for key in COEFFICIENTS if key in spec}


def _side_info(direction: list[float], front: Response, back: Response) -> Record:
    return {"front_action": front.describe()["action"], "back_action": back.describe()["action"],
            "front_normal": scale(direction, -1.), "back_normal": direction,
            "reflectance": front.r, "transmittance": front.t,
            "back_reflectance": back.r, "back_transmittance": back.t}


def lattice(spec: Record, board: Record) -> Record:
    """Design directions and nominal face responses without requiring a pitch, count or depth."""
    angle = number(spec.get("azimuth_deg", 0.), "azimuth_deg")
    q = qmul(board["quaternion_wxyz"], axis_angle(Z, math.radians(angle)))
    u, v, n = map(list, frame(q))
    groups: dict[str, Record] = {}
    custom = spec.get("layers") if spec.get("kind") == "layers" else None
    entries = custom if custom is not None else [{"id": "X"}, {"id": "Y", "azimuth_deg": 90.}]
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("layers needs one or more strip groups")
    for i, group in enumerate(entries):
        name = group.get("id", f"L{i}")
        if not isinstance(name, str) or name in groups:
            raise ValueError("each layer needs a distinct string id")
        turn = number(group.get("azimuth_deg", 0.), "azimuth_deg")
        direction = list(rotate(q, [math.cos(math.radians(turn)), math.sin(math.radians(turn)), 0.]))
        info: Record = {"azimuth_deg": angle+turn, "front_normal": scale(direction, -1.), "back_normal": direction}
        try:
            values = group if custom is not None else _coefficients(spec, i)
            info.update(_side_info(direction, *_responses(values, channels=spec.get("kind") == "channels")))
        except ValueError as exc:
            # A bad coating specification cannot invalidate an otherwise defined screen pose.
            info["response_unavailable"] = str(exc)
        groups[name] = info
    return {"azimuth_deg": angle, "u": u, "v": v, "normal": n, "nominal_groups": groups}


def _axis(assembly: Assembly, name: str, direction: list[float], front: Response, back: Response, **info) -> None:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
        raise ValueError("a group id starts with a letter and may contain letters, digits, '-' and '_'")
    if name in assembly.groups:
        raise ValueError(f"duplicate group id {name}")
    assembly.groups[name] = []
    normal = assembly.board["normal"]
    center = add(add(assembly.board["center_mm"], scale(normal, info["z_mm"])), scale(direction, info["offset_mm"]))
    assembly.group_planes[name] = {
        "u": direction, "v": cross(normal, direction), "normal": normal, "center_mm": center,
        **_side_info(direction, front, back), **info,
    }


def _pair_layers(spec: Record) -> list[Record]:
    numbers = counts(spec)
    pitch = pair(spec.get("pitch_mm"), "pitch_mm")
    depth = pair(spec.get("depth_mm"), "depth_mm")
    length = (pair(spec["length_mm"], "length_mm") if "length_mm" in spec
              else [pitch[1]*numbers[1], pitch[0]*numbers[0]])
    width = pair(spec.get("width_mm", 0), "width_mm", positive=False)
    offset = vector(spec.get("offset_mm", [0., 0.]), "offset_mm", 2)
    if "separation_mm" in spec:
        if "gap_mm" in spec:
            raise ValueError("give signed center separation_mm or clear gap_mm")
        separation = number(spec["separation_mm"], "separation_mm")
    else:
        gap = number(spec.get("gap_mm"), "gap_mm")
        if gap < 0:
            raise ValueError("gap_mm must be nonnegative")
        separation = sum(depth) / 2 + gap
    if "order" in spec:
        if spec["order"] not in ("XY", "YX") or separation < 0:
            raise ValueError("order is XY or YX and applies to an unsigned separation")
        separation *= 1 if spec["order"] == "XY" else -1
    if abs(separation) < sum(depth) / 2 and not math.isclose(abs(separation), sum(depth) / 2, rel_tol=1e-14):
        raise ValueError("the crossed layers overlap in depth; use channels for walls in a common aperture")
    return [{"id": name, "count": numbers[i], "pitch_mm": pitch[i], "depth_mm": depth[i],
             "length_mm": length[i], "width_mm": width[i], "offset_mm": offset[i],
             "azimuth_deg": 90.*i, "z_mm": (i-.5)*separation, **_coefficients(spec, i)}
            for i, name in enumerate(("X", "Y"))]


def layers(spec: Record, assembly: Assembly, azimuth: float) -> None:
    entries = spec["layers"] if "layers" in spec else _pair_layers(spec)
    if not isinstance(entries, list) or not entries:
        raise ValueError("layers needs one or more strip groups")
    size = assembly.board["size_mm"]
    for k, group in enumerate(entries):
        check_keys(group, LAYER_KEYS, f"layers[{k}]")
        name = group.get("id", f"L{k}")
        count = integer(group.get("count"), "count")
        pitch = number(group.get("pitch_mm"), "pitch_mm", positive=True)
        angle = azimuth + number(group.get("azimuth_deg", 0.), "azimuth_deg")
        q = qmul(assembly.board["quaternion_wxyz"], axis_angle(Z, math.radians(angle)))
        length = number(group.get("length_mm", math.hypot(*size)), "length_mm", positive=True)
        _axis(assembly, name, list(rotate(q, (1., 0., 0.))), *_responses(group, channels=False),
              azimuth_deg=angle, count=count, pitch_mm=pitch, length_mm=length, width_mm=group.get("width_mm", 0),
              depth_mm=number(group.get("depth_mm"), "depth_mm", positive=True),
              z_mm=number(group.get("z_mm", 0.), "z_mm"), offset_mm=number(group.get("offset_mm", 0.), "offset_mm"))
        cells: dict[Index, Cell] = {}
        for i in range(count):
            logical = f"{name}[{i}]"
            patch = assembly.overrides.pop(logical, {})
            check_keys(patch, STRIP_OVERRIDE, logical)
            member = {**group, **patch}
            offset = number(member.get("offset_mm", 0.), "offset_mm")
            center = [(i - (count-1)/2)*pitch + offset, 0., number(member.get("z_mm", 0.), "z_mm")]
            width = number(member.get("width_mm", 0.), "width_mm")
            if width < 0 or width >= pitch:
                raise ValueError(f"{logical} needs a width_mm in [0, pitch_mm)")
            cut = board_window(center, size, math.radians(angle))
            faces = strip(assembly.coatings, cut, name, pitch,
                          number(member.get("length_mm", length), "length_mm", positive=True), width,
                          number(member["depth_mm"], "depth_mm", positive=True), *_responses(member, channels=False))
            assembly.place(cells, (i, 0), logical, center, faces, offset)
        assembly.pack(cells, [pitch, length], q, channels=False)


def channels(spec: Record, assembly: Assembly, azimuth: float) -> None:
    nx, ny = counts(spec)
    pitch = pair(spec.get("pitch_mm"), "pitch_mm")
    depth = number(spec.get("depth_mm"), "depth_mm", positive=True)
    shift = vector(spec.get("offset_mm", [0., 0.]), "offset_mm", 2)
    seal = spec.get("seal_edges", True)
    if not isinstance(seal, bool):
        raise ValueError("seal_edges must be boolean")
    size = assembly.board["size_mm"]
    angle = math.radians(azimuth)
    q = qmul(assembly.board["quaternion_wxyz"], axis_angle(Z, angle))
    opening = pair(spec.get("opening_mm"), "opening_mm")
    for k, name in enumerate(("X", "Y")):
        direction = list(rotate(q, (1-k, k, 0.)))
        _axis(assembly, name, direction, *_responses(_coefficients(spec, k), channels=True),
              count=(nx, ny)[k], pitch_mm=pitch[k], opening_mm=opening[k], depth_mm=depth,
              azimuth_deg=azimuth + 90*k, z_mm=0., offset_mm=shift[k])
        assembly.group_planes[name]["center_mm"] = add(assembly.board["center_mm"], rotate(q, [*shift, 0.]))
    cells: dict[Index, Cell] = {}
    for j in range(ny):
        for i in range(nx):
            logical = f"C[{i},{j}]"
            patch = assembly.overrides.pop(logical, {})
            check_keys(patch, COEFFICIENTS | {"opening_mm", "opening_offset_mm"}, logical)
            member = {**spec, **patch}
            center = [(i-(nx-1)/2)*pitch[0] + shift[0], (j-(ny-1)/2)*pitch[1] + shift[1], 0.]
            offset = vector(member.get("opening_offset_mm", [0., 0.]), "opening_offset_mm", 2)
            responses = [_responses(_coefficients(member, k), channels=True) for k in range(2)]
            faces = channel(assembly.coatings, board_window(center, size, angle), pitch,
                            pair(member["opening_mm"], "opening_mm"), offset, depth, [r[0] for r in responses],
                            [r[1] for r in responses], (j == 0, i == nx-1, j == ny-1, i == 0), seal)
            assembly.place(cells, (i, j), logical, center, faces)
    assembly.pack(cells, pitch, q, channels=True)
