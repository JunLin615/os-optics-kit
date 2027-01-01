"""Resolve optional event history and two disjoint reflection groups for one receiver crossing."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math

from ..._path_records import text, vector
from ...geometry3d import dot, sub

CLASSES = ("one_each", "other_odd", "x_only", "y_only", "even", "zero", "bypass", "other", "unknown")
HISTORY_OPTIONS = {"axes", "surface_groups", "board"}


class MissingEvidence(ValueError):
    """The chosen operation cannot be established from the recorded crossing fields."""


def options_for(options: dict | None, keys: set[str]) -> dict:
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise ValueError("expected an options object")
    unknown = set(options) - keys - HISTORY_OPTIONS
    if unknown:
        raise ValueError(f"unknown path options: {sorted(unknown, key=str)}")
    return options


def names(value, name: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of names")
    return tuple(text(s, name) for s in value)


def _axes(value) -> tuple[str, str]:
    axes = names(value, "axes")
    if len(axes) != 2 or axes[0] == axes[1]:
        raise ValueError("axes must name two different reflection groups")
    return axes[0], axes[1]


class _Board:
    """A conservative finite box, in the coordinate frame of the plate."""

    def __init__(self, board: dict):
        if not isinstance(board, dict):
            raise ValueError("board must be a frame with size_mm and z_range_mm")
        self.center = vector(board.get("center_mm"))
        self.axes = [vector(board.get(k)) for k in ("u", "v", "normal")]
        if any(abs(dot(a, b) - float(i == j)) > 1e-9
               for i, a in enumerate(self.axes) for j, b in enumerate(self.axes)):
            raise ValueError("board requires three perpendicular unit axes")
        width, height = vector(board.get("size_mm"), 2)
        if "z_range_mm" not in board:
            raise ValueError("board needs z_range_mm along its normal, e.g. [0, 0] for a thin sheet")
        front, back = vector(board["z_range_mm"], 2)
        if min(width, height) <= 0 or front > back:
            raise ValueError("board requires positive size_mm and ordered z_range_mm")
        self.bounds = [(-width / 2, width / 2), (-height / 2, height / 2), (front, back)]

    def bypass(self, row: dict) -> bool | None:
        """Only an uninterrupted segment spanning the axial extent can prove a bypass."""
        if row.get("origin_mm") is None or row.get("point_mm") is None:
            return None
        p, q = vector(row["origin_mm"]), vector(row["point_mm"])
        # Expand the closed box by a few ulps in world coordinates. A grazing ray stays unclaimed.
        eps = 32 * math.ulp(max(1.0, *map(abs, p + q + self.center)))
        start = [dot(sub(p, self.center), a) for a in self.axes]
        end = [dot(sub(q, self.center), a) for a in self.axes]
        near, far = sorted((start[2], end[2]))
        if near >= self.bounds[2][0] - eps or far <= self.bounds[2][1] + eps:
            return None
        low, high = 0.0, 1.0
        for a, b, (lo, hi) in zip(start, end, self.bounds):
            if a == b:
                if a < lo - eps or a > hi + eps:
                    return True
                continue
            t0, t1 = sorted(((lo - eps - a) / (b - a), (hi + eps - a) / (b - a)))
            low, high = max(low, t0), min(high, t1)
        return low > high


@dataclass(slots=True)
class Path:
    label: str
    events: list[dict] | None
    axes: tuple[str, str]
    orders: tuple[int, int] | None = None
    board_bypass: bool | None = None

    def annotate(self, row: dict) -> dict:
        # Carry custom group assignments through chained selections. Do not alter native history in place.
        out = dict(row)
        out["class"] = self.label
        out["orders"] = list(self.orders) if self.orders is not None else None
        if self.axes != ("X", "Y") or "order_axes" in row:
            out["order_axes"] = list(self.axes)
        if self.events is not None:
            out["events"] = self.events
        if self.board_bypass is not None or "board_bypass" in row:
            out["board_bypass"] = self.board_bypass
        return out


class Resolver:
    """Compile group names and optional bounds once, independently of record count."""

    def __init__(self, options: dict):
        self.axes = _axes(options["axes"]) if "axes" in options else None
        self.board = _Board(options["board"]) if "board" in options else None
        groups = options.get("surface_groups", {})
        if not isinstance(groups, dict):
            raise ValueError("surface_groups maps each group name to a list of surface IDs")
        self.replaced = set(groups)
        self.by_surface: dict[str, list[str]] = defaultdict(list)
        for group, surfaces in groups.items():
            text(group, "surface_groups")
            for sid in set(names(surfaces, "surface_groups")):
                self.by_surface[sid].append(group)

    def _events(self, row: dict) -> list[dict] | None:
        raw = row.get("events")
        if raw is None or row.get("history_complete", True) is not True:
            return None
        if not isinstance(raw, list) or not all(isinstance(e, dict) for e in raw):
            raise ValueError("events must be a list of physical interactions")
        if not self.replaced and not any(e.get("kind") in ("observation", "diagnostic") for e in raw):
            return raw
        events = []
        for event in raw:
            if event.get("kind") in ("observation", "diagnostic"):
                continue
            if self.replaced:
                sid = event.get("surface_id")
                if sid is None:
                    raise MissingEvidence("surface_groups requires recorded surface_id values")
                groups = [g for g in names(event.get("groups") or [], "event groups") if g not in self.replaced]
                event = dict(event, groups=groups + self.by_surface.get(sid, []))
            events.append(event)
        return events

    def resolve(self, row: dict) -> Path:
        if not isinstance(row, dict):
            raise ValueError("expected one object per crossing")
        axes = self.axes or (_axes(row["order_axes"]) if "order_axes" in row else ("X", "Y"))
        events = self._events(row)
        if events is None:
            return Path("unknown", None, axes)
        nx = ny = 0
        other = False
        for event in events:
            if event.get("kind") == "transmission":
                continue
            if event.get("kind") != "reflection":
                return Path("unknown", events, axes)
            groups = event.get("groups")
            if not groups:
                return Path("unknown", events, axes)
            if not isinstance(groups, (list, tuple)):
                raise ValueError("expected a list of group names for each reflection")
            x, y = axes[0] in groups, axes[1] in groups
            if x and y:
                return Path("unknown", events, axes)
            other |= not (x or y)
            nx += x
            ny += y
        bypass = None
        if not events:
            bypass = self.board.bypass(row) if self.board else row.get("board_bypass")
        if other:
            label = "other"
        elif nx == ny == 0:
            label = "bypass" if bypass is True else "zero"
        elif nx == ny == 1:
            label = "one_each"
        elif nx % 2 and ny % 2:
            label = "other_odd"
        elif nx % 2:
            label = "x_only"
        elif ny % 2:
            label = "y_only"
        else:
            label = "even"
        return Path(label, events, axes, (nx, ny), bypass)


def classify(row: dict, options: dict | None = None) -> str:
    """Label recorded reflection orders. A class alone makes no claim of image quality or angular reversal."""
    return Resolver(options_for(options, set())).resolve(row).label
