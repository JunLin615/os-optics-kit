"""Composable crossing filters. Unknowns cannot silently turn into measured exclusions."""

from __future__ import annotations

from collections.abc import Iterable
import math

from ..._path_records import index, number, text, vector
from .history import CLASSES, MissingEvidence, Path, Resolver, names, options_for
from .projection import ProjectedRegion

_ROW_FIELDS = {"observation_ids": "observation_id", "source_ids": "source_id", "path_ids": "path_id",
               "terminations": "termination", "sample_indices": "sample_index", "spectral_indices": "spectral_index",
               "crossing_indices": "crossing_index"}
_FLAGS = {"accepted", "on_area", "counted"}
_HITS = {"surface_ids": "surface_id", "owner_ids": "owner_id", "groups": "group", "entry_surface_ids": "surface_id"}
_KEYS = set(_ROW_FIELDS) | _FLAGS | set(_HITS) | {"classes", "orders", "sequence", "region_mm", "wavelength_nm", "missing"}


def _all(checks: Iterable[bool | None]) -> bool | None:
    """Definite rejection wins over missing evidence for a different filter."""
    known = True
    for result in checks:
        if result is False:
            return False
        known &= result is not None
    return True if known else None


def _field(event: dict, key: str, allowed: set) -> bool | None:
    value = event.get("groups" if key == "group" else key)
    if value is None:
        return None
    if key == "group":
        return not allowed.isdisjoint(value)
    return value in allowed


def _hit(events: list[dict], key: str, allowed: set) -> bool | None:
    unknown = False
    for event in events:
        matched = _field(event, key, allowed)
        if matched:
            return True
        unknown |= matched is None
    return None if unknown else False


def _sequence(value) -> list[dict]:
    if not isinstance(value, list):
        raise ValueError("sequence requires a list of surfaces or event patterns")
    result = []
    for step in value:
        if isinstance(step, str):
            step = {"surface_id": step}
        if not isinstance(step, dict) or not step or set(step) - {"surface_id", "owner_id", "kind", "event", "group"}:
            raise ValueError("each sequence step needs surface_id, owner_id, kind, event or group")
        result.append({key: {text(v, f"sequence {key}")} for key, v in step.items()})
    return result


class _Filters:
    def __init__(self, opts: dict):
        self.fields: dict[str, set] = {}
        for option in opts.keys() & _ROW_FIELDS.keys():
            values = opts[option]
            if option.endswith("_indices"):
                if not isinstance(values, (list, tuple)):
                    raise ValueError(f"{option} requires a list of indices")
                self.fields[_ROW_FIELDS[option]] = {index(i) for i in values}
            else:
                self.fields[_ROW_FIELDS[option]] = set(names(values, option))
        for flag in opts.keys() & _FLAGS:
            if not isinstance(opts[flag], bool):
                raise ValueError(f"{flag} must be boolean")
            self.fields[flag] = {opts[flag]}
        self.hits = {key: set(names(opts[key], key)) for key in opts.keys() & _HITS.keys()}
        self.classes = set(names(opts["classes"], "classes")) if "classes" in opts else None
        if self.classes and self.classes.difference(CLASSES):
            raise ValueError(f"unknown classes, expected a subset of {CLASSES}")
        self.orders = None
        if "orders" in opts:
            orders = opts["orders"]
            if not isinstance(orders, (list, tuple)) or len(orders) != 2:
                raise ValueError("orders requires two reflection counts")
            self.orders = index(orders[0]), index(orders[1])
        self.sequence = _sequence(opts["sequence"]) if "sequence" in opts else None
        self.ranges = {}
        if "wavelength_nm" in opts:
            self.ranges["wavelength_nm"] = vector(opts["wavelength_nm"], 2)
        if "region_mm" in opts:
            u0, v0, u1, v1 = vector(opts["region_mm"], 4)
            self.ranges.update(u_mm=[u0, u1], v_mm=[v0, v1])
        if any(lo > hi for lo, hi in self.ranges.values()):
            raise ValueError("range lower bounds must not exceed upper bounds")

    def checks(self, row: dict, path: Path) -> Iterable[bool | None]:
        if self.classes is not None:
            unresolved_bypass = (path.label == "zero" and not path.events and path.board_bypass is None
                                 and "bypass" in self.classes and "zero" not in self.classes)
            if unresolved_bypass or (path.label == "unknown" and self.classes and "unknown" not in self.classes):
                yield None
            else:
                yield path.label in self.classes
        if self.orders is not None:
            yield None if path.orders is None else self.orders == path.orders
        for field, allowed in self.fields.items():
            yield _field(row, field, allowed)
        for field, (lo, hi) in self.ranges.items():
            yield None if row.get(field) is None else lo <= number(row[field]) <= hi
        events = path.events
        if events is None:
            if self.hits or self.sequence is not None:
                yield None
            return
        for option, choices in self.hits.items():
            hits = events[:1] if option == "entry_surface_ids" else events
            yield _hit(hits, _HITS[option], choices)
        if self.sequence is not None:
            yield len(events) == len(self.sequence)
            for step, event in zip(self.sequence, events):
                for key, choices in step.items():
                    yield _field(event, key, choices)


def select(rows: Iterable[dict], options: dict | None = None, *, coverage: dict | None = None) -> list[dict]:
    """Return matching copies annotated with class and orders, in supplied order.

    Filters are conjunctive. Lists of names select any of the named alternatives. The complete sequence filter is
    ordered and exact, including transmissions. Spatial and spectral bounds are inclusive. With missing evidence
    choose the unknown class explicitly or set missing='exclude' to keep only proven matches. Pass a dict
    as coverage to receive the count and crossing power omitted for lack of evidence on this plane.
    """
    opts = options_for(options, _KEYS | {"projected_region"})
    missing = opts.get("missing", "error")
    if missing not in ("error", "exclude"):
        raise ValueError("missing must be 'error' or 'exclude'")
    if coverage is not None and not isinstance(coverage, dict):
        raise ValueError("coverage must be a dictionary")
    resolver, filters = Resolver(opts), _Filters(opts)
    projection = ProjectedRegion(opts["projected_region"]) if "projected_region" in opts else None
    planes = set()
    selected = []
    unresolved = 0
    watts: float | None = 0.0
    correction = 0.0
    for i, row in enumerate(rows):
        try:
            path = resolver.resolve(row)
            keep = _all(filters.checks(row, path))
            if projection and keep is not False:
                planes.add(row.get("observation_id"))
                if len(planes) > 1:
                    raise ValueError("projected_region requires a single observation_id")
                if not projection.contains(row):
                    continue
        except MissingEvidence as exc:
            if missing == "error":
                raise MissingEvidence(f"crossing {i} lacks evidence for the requested selection: {exc}") from exc
            keep = None
        if keep is True:
            selected.append(path.annotate(row))
        elif keep is None:
            if missing == "error":
                raise MissingEvidence(f"crossing {i} lacks evidence for the requested selection. "
                                      "Choose missing='exclude' to keep only proven matches")
            if coverage is None:
                continue
            unresolved += 1
            if row.get("power_W") is None:
                watts = None
            if watts is not None:
                # Neumaier sum over the skipped rows only. No second pass or per-row storage.
                power = number(row["power_W"])
                total = watts + power
                if power < 0 or not math.isfinite(total):
                    raise ValueError("coverage requires nonnegative finite crossing powers and sum")
                correction += (watts - total) + power if watts >= power else (power - total) + watts
                watts = total
    if coverage is not None:
        coverage.update(unresolved_crossings=unresolved, unresolved_power_W=None if watts is None else watts + correction)
    return selected
