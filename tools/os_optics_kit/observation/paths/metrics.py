"""Partition already selected observations by orders or any recorded event sequence."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from copy import deepcopy
import heapq
import math

from ..._path_records import index
from .history import CLASSES, Path, Resolver, names, options_for
from .statistics import crossing_stats

_ROW_KEYS = {"source_id", "sample_index", "spectral_index", "wavelength_nm", "path_id", "crossing_index",
             "line_index", "scatter_surface_id", "parent_path_id",
             "termination", "termination_surface_id", "accepted", "on_area", "counted"}
_EVENT_KEYS = {"kinds": "kind", "surface_ids": "surface_id", "owner_ids": "owner_id", "events": "event"}
_GROUP_KEYS = _ROW_KEYS | set(_EVENT_KEYS) | {"class", "orders", "sequence", "groups", "entry_surface_id"}


def _key(row: dict, path: Path, name: str):
    if name in _ROW_KEYS:
        return row.get(name)
    if name == "class":
        return path.label
    if name == "orders":
        return path.orders
    events = path.events
    if events is None:
        return None
    if name == "entry_surface_id":
        return events[0].get("surface_id") if events else None
    if name == "groups":
        return tuple(tuple(sorted(e["groups"])) if e.get("groups") is not None else None for e in events)
    if name == "sequence":
        return tuple((e.get("surface_id"), e.get("kind")) for e in events)
    return tuple(e.get(_EVENT_KEYS[name]) for e in events)


def _json_key(value):
    return [_json_key(x) for x in value] if isinstance(value, tuple) else value


def _rank(row: dict) -> tuple:
    # Sort only when examples are requested. Resolve equal-power ties by recorded identity, independent of preview.
    return (-row["power_W"], row.get("source_id") or "", row.get("sample_index") or 0,
            row.get("spectral_index") or 0, row.get("path_id") or "", row.get("crossing_index") or 0,
            row.get("row_index") or 0)


def path_metrics(rows: Sequence[dict], options: dict | None = None) -> dict:
    """Summarize supplied crossings on one plane. Counts and powers never depend on representative selection.

    Each crossing belongs to one class, including unknown. The optional group_by dimensions partition the
    same rows a second way. A missing history groups under null, distinct from an empty physical sequence.
    All shares use the total power of the supplied crossings. Select first/last/all and any acceptance filters
    before calling this function.
    """
    opts = options_for(options, {"representatives", "group_by"})
    resolver = Resolver(opts)
    dimensions = names(opts.get("group_by", []), "group_by")
    if len(set(dimensions)) != len(dimensions) or set(dimensions) - _GROUP_KEYS:
        raise ValueError(f"group_by requires distinct keys from {sorted(_GROUP_KEYS)}")
    limit = index(opts.get("representatives", 0))
    total = crossing_stats(rows)
    by_class: dict[str, list[dict]] = defaultdict(list)
    by_group: dict[tuple, list[dict]] = defaultdict(list)
    histories = unchecked = 0
    for row in rows:
        path = resolver.resolve(row)
        histories += path.events is not None
        unchecked += path.events == [] and path.board_bypass is None
        by_class[path.label].append(row)
        if dimensions:
            by_group[tuple(_key(row, path, name) for name in dimensions)].append(row)

    def stats(bucket: list[dict]) -> dict:
        values = total if len(bucket) == len(rows) else crossing_stats(bucket)
        return dict(values, share=values["power_W"] / total["power_W"] if total["power_W"] else None)

    classes = {}
    for label in CLASSES:
        if label not in by_class:
            continue
        bucket = by_class[label]
        classes[label] = stats(bucket)
        if limit:
            chosen = heapq.nsmallest(limit, bucket, key=_rank)
            classes[label]["representatives"] = [deepcopy(resolver.resolve(r).annotate(r)) for r in chosen]
    groups = [dict(key={k: _json_key(v) for k, v in zip(dimensions, key)}, **stats(bucket))
              for key, bucket in by_group.items()]
    coverage = dict(scope="supplied_crossings", observation_id=rows[0].get("observation_id") if rows else None,
                    history_crossings=histories, unknown_crossings=len(by_class.get("unknown", [])),
                    unknown_power_W=classes.get("unknown", {}).get("power_W", 0.0),
                    unchecked_bypass_crossings=unchecked, convergence="unchecked",
                    partition_residual_W=total["power_W"] - math.fsum(v["power_W"] for v in classes.values()))
    return dict(total=total, classes=classes, group_by=list(dimensions), groups=groups, coverage=coverage)
