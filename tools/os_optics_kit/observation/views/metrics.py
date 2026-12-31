"""Compare discrete observation windows on an existing set of sampled crossings."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import json
import math

from ..._path_records import index, number, text
from ..paths import crossing_stats
from ..paths.statistics import source_key
from .geometry import ANGLE_EPS_RAD, MissingGeometry, checked_frame, checked_keys, direction, window
from .photometry import measure, photometry
from .quality import coverage_limits, quality, sampling_policy


def _classify(rows: list[dict], classes: set[str], result: dict) -> list[dict] | None:
    """Distinguish an unmatched path from a missing history. Keep bounds when data are partial."""
    unknown = math.fsum(r["power_W"] for r in rows if r.get("class") in (None, "unknown"))
    result.update(unknown_power_W=unknown, main_power_W=None, main_share=None)
    if not classes:
        return None
    main = [r for r in rows if r.get("class") in classes]
    main_stats = crossing_stats(main)
    power = main_stats["power_W"]
    if not rows:
        result["main_issue"] = "no recorded crossings in this window"
        return None
    result["main_bounds_W"] = [power, power + unknown]
    if unknown:
        result["main_issue"] = "unclassified crossings carry power"
        return None
    result.update(main_power_W=power, main_share=power / result["power_W"] if result["power_W"] else None,
                  main_samples=main_stats["samples"], main_crossings=main_stats["crossings"],
                  main_effective_samples=main_stats["effective_samples"])
    return main


def _sequence(row: dict) -> str | None:
    """Make a JSON object key. Escape leading @ for a literal source named like a scatter tuple."""
    key = source_key(row)
    if isinstance(key, tuple):
        return "@" + json.dumps(key, ensure_ascii=False, separators=(",", ":"))
    return "@" + key if key is not None and key.startswith("@") else key


def _half_sample(rows: list[dict], counts: dict, classes: set[str], stats: dict) -> dict:
    """Double the first half by launch index. Never estimate sample_count from accepted hits."""
    if not rows:
        return {"reason": "no recorded crossings"}
    per_source = dict(counts)
    first = []
    for r in rows:
        source, sample = _sequence(r), r.get("sample_index")
        if source is None or sample is None:
            return {"reason": "missing launch identity"}
        sizes = {n for n in (per_source.get(source), r.get("sample_count")) if n is not None}
        if r.get("half_sample_count") is not None:
            sizes.add(2 * index(r["half_sample_count"]))
        if len(sizes) != 1:
            return {"reason": "missing or inconsistent sample count for " + source}
        count = index(sizes.pop())
        if count % 2 or sample >= count:
            return {"reason": "half-sample comparison requires even counts and valid launch indices"}
        if r.get("samples_traced") is not None and r["samples_traced"] != count:
            return {"reason": "incomplete launch sequence"}
        per_source[source] = count
        if sample < count // 2:
            first.append(r)
    power = 2 * math.fsum(r["power_W"] for r in first)
    out = dict(sample_counts=per_source, first_half_estimate_W=power, difference_W=abs(power - stats["power_W"]),
               basis="twice the first half by launch index, for sensitivity only")
    if stats["main_power_W"] is not None:
        power = 2 * math.fsum(r["power_W"] for r in first if r.get("class") in classes)
        out.update(main_first_half_estimate_W=power, main_difference_W=abs(power - stats["main_power_W"]))
    return out


def _histogram(rows: list[dict], bins, frame, classes: set[str]) -> dict:
    if not isinstance(bins, (list, tuple)) or len(bins) != 2 or any(index(n) < 1 for n in bins):
        raise ValueError("direction_bins requires [polar_count, azimuth_count] with positive counts")
    n, m = bins
    grouped: dict[tuple[int, int], list[dict]] = defaultdict(list)

    def index_at(angle, period, count):
        # A rigid transform may place an exact boundary on either adjacent float.
        value = angle * count / period
        nearest = round(value)
        return nearest if abs(value - nearest) <= ANGLE_EPS_RAD * count / period else int(value)

    for row in rows:
        u, v, normal = direction(row, True, frame)
        transverse = math.hypot(u, v)
        if transverse <= ANGLE_EPS_RAD:
            # A pole has no azimuth. Use the same zero-angle tolerance as an axial cone.
            cell = (0 if normal > 0 else n - 1, 0)
        else:
            theta = math.atan2(transverse, normal)
            phi = math.atan2(v, u) % math.tau
            cell = (min(n - 1, index_at(theta, math.pi, n)), index_at(phi, math.tau, m) % m)
        grouped[cell].append(row)
    occupied = []
    for (i, j), group in sorted(grouped.items()):
        stats = crossing_stats(group)
        _classify(group, classes, stats)
        occupied.append(dict(polar=i, azimuth=j, **stats))
    return dict(coordinates="local", polar_step_deg=180 / n, azimuth_step_deg=360 / m, occupied=occupied)


def _summary(views: list[dict], classes: set[str], threshold: float | None) -> dict:
    key = "main_power_W" if classes else "power_W"
    inside = [v for v in views if v["region"] == "inside"]
    outside = [v for v in views if v["region"] == "outside"]
    valid = [v for v in inside if v.get(key) is not None]

    def supported(group, main):
        field = "main_decision_supported" if main else "decision_supported"
        return bool(group) and all(v["quality"][field] for v in group)

    out = dict(basis=key, scope="discrete_views", inside_count=len(inside), outside_count=len(outside),
               quality={"inside_decision_supported": supported(inside, bool(classes)),
                        "outside_decision_supported": supported(outside, False),
                        "outside_main_decision_supported": supported(outside, True)},
               unresolved_ids=[v["id"] for v in inside if v.get(key) is None],
               sampled_zero_ids=[v["id"] for v in views if v.get("power_W") == 0],
               weakest_id=None, min_power_W=None, max_power_W=None, uniformity=None, coverage=None,
               coverage_threshold_W=threshold, outside_max_power_W=None, outside_max_main_power_W=None)
    if inside and len(valid) == len(inside):
        weakest = min(valid, key=lambda v: v[key])
        low, high = weakest[key], max(v[key] for v in valid)
        out.update(weakest_id=weakest["id"], min_power_W=low, max_power_W=high, uniformity=low / high if high else None)
        if threshold is not None:
            out.update(coverage=sum(v[key] >= threshold for v in valid) / len(valid))
    if outside and all(v.get("power_W") is not None for v in outside):
        out.update(outside_max_power_W=max(v["power_W"] for v in outside))
        if all(v.get("main_power_W") is not None for v in outside):
            out.update(outside_max_main_power_W=max(v["main_power_W"] for v in outside))
    return out


def _main_classes(options) -> set[str]:
    if "main_classes" not in options:
        return set()
    names = options["main_classes"]
    if not isinstance(names, (list, tuple)) or not names:
        raise ValueError("main_classes must be a nonempty array of class names")
    classes = {text(name, "class") for name in names}
    if "unknown" in classes:
        raise ValueError("unknown classifications cannot certify a main path")
    return classes


def _sample_counts(rows: list[dict], declared: dict) -> dict:
    """Retain count metadata for replay. Contradictions are not resolved by guessing."""
    counts = dict(declared)
    incomplete = set()
    sequences = {}
    for row in rows:
        source = _sequence(row)
        if source is None:
            continue
        sequences[source] = row["source_id"]
        if row.get("sample_count") is not None:
            n = index(row["sample_count"])
            if counts.setdefault(source, n) != n:
                counts[source] = None
            if row.get("samples_traced") is not None and row["samples_traced"] != n:
                incomplete.add(source)
    return {"sample_counts": counts, "sequence_sources": sequences, "incomplete_sources": sorted(incomplete)}


def _finite(data) -> None:
    if isinstance(data, dict):
        for value in data.values():
            _finite(value)
    elif isinstance(data, (tuple, list)):
        for value in data:
            _finite(value)
    elif isinstance(data, float) and not math.isfinite(data):
        raise ValueError("observation values exceed the finite numeric range")


def view_metrics(rows: list[dict], options: dict | None = None) -> dict:
    """Summarize one receiver. Input selection and physical path classification are the caller's choice.

    Options: views (defaults to the whole receiver), frame, region_mm, main_classes, min_power_W,
    direction_bins, half_sample, sample_counts, sampling_policy and photometry. Set views=[] for a histogram alone.
    A view's region_mm replaces the common default. Overlapping views are never summed together.
    """
    options = {} if options is None else options
    scope_keys = {"counted_only", "selection_region_mm", "selection_view", "selection_unaccepted"}
    checked_keys(options, {"views", "frame", "region_mm", "main_classes", "min_power_W", "direction_bins",
                           "half_sample", "sample_counts", "sampling_policy", "photometry"} | scope_keys, "view options")
    for flag in ("counted_only", "selection_unaccepted"):
        if flag in options and not isinstance(options[flag], bool):
            raise ValueError(f"{flag} must be boolean")
    if "selection_view" in options and not isinstance(options["selection_view"], dict):
        raise ValueError("selection_view must be a view object")
    records = crossing_stats(rows)
    classes = _main_classes(options)
    views = options.get("views", [{"id": "all", "kind": "all"}])
    if not isinstance(views, (list, tuple)):
        raise ValueError("views must be an array")
    threshold = number(options["min_power_W"]) if "min_power_W" in options else None
    if threshold is not None and threshold < 0:
        raise ValueError("min_power_W must be nonnegative")
    policy = sampling_policy(options.get("sampling_policy", {}))
    half = options.get("half_sample", "max_half_relative_difference" in policy)
    if not isinstance(half, bool):
        raise ValueError("half_sample must be a boolean")
    counts = options.get("sample_counts", {})
    if not isinstance(counts, dict):
        raise ValueError("sample_counts maps source_id to declared launch count")
    counts = {text(k, "source_id"): index(v) for k, v in counts.items()}
    settings = photometry(options["photometry"]) if "photometry" in options else None
    defaults = {k: options[k] for k in ("region_mm", "frame") if k in options}
    sequences = _sample_counts(rows, counts)
    incomplete = bool(sequences["incomplete_sources"])
    computed: list[dict] = []
    seen: set[str] = set()
    for i, item in enumerate(views):
        if not isinstance(item, dict):
            raise ValueError("each view must be an object")
        config = {**defaults, **item}
        w = window(config)
        name = config.get("id", str(i))
        if name in seen:
            raise ValueError("each view needs a unique id")
        seen.add(name)
        stats = dict(id=name, kind=w.kind, region=config.get("region", "inside"), settings=deepcopy(config))
        if w.center is not None:
            stats.update(projection="virtual_unobstructed_pupil")
        try:
            selected = [r for r in rows if w.accepts(r)]
        except MissingGeometry as exc:
            stats.update(status="missing_geometry", reason=str(exc), power_W=None, main_power_W=None)
            stats["quality"] = quality(stats, "unknown", [], classes, incomplete, policy)
            computed.append(stats)
            continue
        stats.update(crossing_stats(selected))
        stats.update(status="sampled_zero" if stats["power_W"] == 0 else "sampled",
                     input_share=stats["power_W"] / records["power_W"] if records["power_W"] else None)
        main = _classify(selected, classes, stats)
        state, limits = coverage_limits(w, options, config)
        if half:
            stats["half_sample"] = _half_sample(selected, counts, classes, stats)
        stats["quality"] = quality(stats, state, limits, classes, incomplete, policy)
        if settings is not None:
            stats["photometry"] = measure(selected, main, w, settings, limits=limits)
        computed.append(stats)
    output: dict = {
        "input": records,
        "observation_id": rows[0].get("observation_id") if rows else (options.get("frame") or {}).get("id"),
        "source_ids": sorted({r["source_id"] for r in rows if r.get("source_id") is not None}),
        **sequences,
        "selection": {k: deepcopy(v) for k, v in options.items() if k in scope_keys},
        "main_classes": sorted(classes), "scope": "provided crossings only", "views": computed,
        "summary": _summary(computed, classes, threshold),
    }
    if "direction_bins" in options:
        try:
            w = window({"kind": "all", **defaults})
            scoped = [r for r in rows if w.accepts(r)]
            output["directions"] = _histogram(scoped, options["direction_bins"], checked_frame(options.get("frame")),
                                              classes)
            output["directions"]["region_mm"] = w.region_mm
        except MissingGeometry as exc:
            output["directions"] = {"reason": str(exc)}
    _finite(output)
    return output
