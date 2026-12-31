"""Partition uniform cells into native member arrays and carry logical ids through the partition."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from typing import Iterator

from ...geometry3d import add, cross, frame, rotate
from .frames import Record, Vec, extra_frame
from .native import Coatings, box, component, decimals, member_model, observation, pose
from .surfaces import Faces

MAX_ARRAY_CELLS = 256  # Native MemberArrayV1 limit. Single copies are plain compound members.
Index = tuple[int, int]


@dataclass
class Cell:
    name: str
    center: Vec
    faces: Faces
    model_id: str
    offset: float = 0.

    def matches(self, other: Cell | None) -> bool:
        return (other is not None and self.model_id == other.model_id and self.center[2] == other.center[2]
                and self.offset == other.offset)


def _rectangles(cells: dict[Index, Cell], limit: int) -> Iterator[tuple[Index, Index]]:
    """Grow maximal homogeneous runs across a row, then adjacent rows, respecting the native cap."""
    todo = set(cells)
    for i, j in cells:  # The generators insert cells in row-major order.
        if (i, j) not in todo:
            continue
        ref = cells[i, j]
        width = height = 1
        while width < limit and (i+width, j) in todo and ref.matches(cells[i+width, j]):
            width += 1
        while width*(height+1) <= limit and all(
            (k, j+height) in todo and ref.matches(cells[k, j+height]) for k in range(i, i+width)
        ):
            height += 1
        todo.difference_update((i+a, j+b) for b in range(height) for a in range(width))
        yield (i, j), (width, height)


class Assembly:
    def __init__(self, board: Record, coatings: Coatings, limit: int, overrides: Record, reserved: set[str]):
        self.board, self.coatings = board, coatings
        self.limit = limit
        self.overrides = overrides
        self._reserved = reserved
        self.components: list[Record] = []
        self.models: list[Record] = []
        self._models: dict[str, str] = {}
        self.members: dict[str, Record] = {}
        self.groups: dict[str, list[str]] = {}
        self.group_planes: dict[str, Record] = {}
        self.face_sets: dict[str, list[Record]] = {}
        self._face_ids: dict[tuple, str] = {}
        self.tiles: list[Record] = []
        self.edge_planes: list[Record] = []
        self.dropped: list[str] = []
        self.clipped: list[str] = []
        self.bounds: list[float] = []

    def _name(self, base: str) -> str:
        """Keep supplied emitter and monitor ids even when one happens to equal a generated id."""
        name, index = base, 0
        while name in self._reserved:
            index += 1
            name = f"{base}.{index}"
        self._reserved.add(name)
        return name

    def place(self, cells: dict[Index, Cell], index: Index, name: str, center: Vec, faces: Faces | None,
              offset: float = 0.) -> None:
        if faces is None:
            self.dropped.append(name)
            return
        if faces.clipped:
            self.clipped.append(name)
        key = json.dumps([faces.surfaces, faces.body, faces.vertex], separators=(",", ":"))
        if key not in self._models:
            model = f"faces{len(self._models)}"
            self.models.append(member_model(model, faces.surfaces, faces.body, self.coatings.band))
            self._models[key] = model
        cells[index] = Cell(name, center, faces, self._models[key], offset)
        self.bounds.extend((center[2] - faces.depth/2, center[2] + faces.depth/2))

    def _face_set(self, cell: Cell, rotation: Vec) -> str:
        """One set of world directions and side responses per distinct member model and orientation."""
        faces = cell.faces
        key = (cell.model_id, tuple(rotation), tuple(faces.labels))
        if key not in self._face_ids:
            name = f"F{len(self.face_sets)}"
            self._face_ids[key] = name
            entries: list[Record] = []
            for role, surface, (front, back) in zip(faces.labels, faces.surfaces, faces.responses):
                n = list(rotate(rotation, list(map(float, surface["normal"]))))
                u = list(rotate(rotation, list(map(float, surface["u_axis"]))))
                local = add(faces.vertex, list(map(float, surface["origin_mm"])))
                entries.append({"role": role, "normal": n, "u": u, "v": cross(n, u),
                                "center_offset_mm": list(rotate(rotation, local)),
                                "positive": front.describe(),
                                "negative": back.describe() if back else {"action": "blocked"}})
            self.face_sets[name] = entries
        return self._face_ids[key]

    def pack(self, cells: dict[Index, Cell], pitch: Vec, rotation: Vec, *, channels: bool) -> None:
        """A rectangular tile owns one COMPOUND. Only its instance id depends on packing."""
        u, v, n = map(list, frame(rotation))

        def world(p: Vec) -> list[float]:
            return add(self.board["center_mm"], rotate(rotation, p))

        for (i, j), (nx, ny) in _rectangles(cells, self.limit):
            instance = self._name(f"T{len(self.tiles)}")
            ref = cells[i, j]
            faces = ref.faces
            extent = [(nx-1)*pitch[0]/2, (ny-1)*pitch[1]/2, 0.]
            center = add(ref.center, extent)
            member: Record = {"member_id": "E", "model_id": ref.model_id, "pose": pose(faces.vertex)}
            if nx*ny > 1:
                member["array"] = {"layout": "RECTANGULAR", "counts": [nx, ny], "pitch_mm": decimals(pitch)}
            if channels:
                # The skins cover the entire pitch around a channel, including tile boundaries.
                envelope = box([0., 0., 0.], [nx*pitch[0]/2, ny*pitch[1]/2, faces.depth/2])
            else:
                body = faces.body
                envelope = box(add(faces.vertex, list(map(float, body["center_mm"]))),
                               add(extent, list(map(float, body["half_extents_mm"]))))
            model = f"tile{len(self.tiles)}"
            self.models.append({"model_id": model, "display_name": "Finite array tile", "model": {
                "model_kind": "COMPOUND", "model_version": "1", "members": [member], "envelope": envelope}})
            self.components.append(component(instance, world(center), rotation, model))
            self.tiles.append({"instance_id": instance, "first": ref.name, "counts": [nx, ny]})
            for row in range(ny):
                for col in range(nx):
                    current = cells[i+col, j+row]
                    mid = "E" if nx*ny == 1 else f"E_{row}_{col}"
                    ids = [f"{instance}/{mid}-{s['surface_id']}" for s in current.faces.surfaces]
                    for label, sid in zip(current.faces.labels, ids):
                        if "." in label:
                            self.groups[label.rsplit(".", 1)[0]].append(sid)
                    self.members[current.name] = {
                        "instance_id": instance, "member_id": mid, "center_mm": world(current.center),
                        "u": u, "v": v, "normal": n, "face_set_id": self._face_set(current, rotation),
                        "surface_ids": ids, "surface_labels": current.faces.labels,
                    }
                    if current.faces.opening_area is not None:
                        self.members[current.name]["opening_area_mm2"] = current.faces.opening_area
                    for (x, y), (a, b) in current.faces.extra_edges:
                        name = self._name(f"EDGE{len(self.edge_planes)}")
                        spec = {"id": name, "center_mm": world(add(current.center, [(x+a)/2, (y+b)/2, 0.])),
                                "up": n, "normal": rotate(rotation, [b-y, x-a, 0.]),
                                "size_mm": [math.hypot(a-x, b-y), current.faces.depth]}
                        self.edge_planes.append(observation(spec, extra_frame(spec, {}, self.board), baffle=True))
                        self.members[current.name].setdefault("edge_baffle_ids", []).append(name)
