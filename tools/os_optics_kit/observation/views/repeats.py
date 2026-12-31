"""Read-only dispersion across distinct runs of the same observation."""

from __future__ import annotations

import statistics

from ..._path_records import index, number, text
from .geometry import checked_keys
from .metrics import _finite

_PHOTOMETRY = {"irradiance_W_m2", "radiance_W_m2_sr", "luminous_flux_lm", "luminance_cd_m2"}
_RATES = _PHOTOMETRY | {"main_" + name for name in _PHOTOMETRY}
_METRICS = {"power_W", "input_share", "main_power_W", "main_share"} | _RATES


def _counts(table: dict | None, name: str) -> dict:
    if not isinstance(table, dict) or not table:
        raise ValueError(f"{name} must map every source_id to an integer")
    return {text(k, "source_id"): index(v) for k, v in table.items()}


def _values(result: dict, metric: str, settings: dict, photometry: dict) -> dict:
    views = result.get("views")
    if not isinstance(views, list) or not views:
        raise ValueError("a repeated result requires one or more views")
    values = {}
    for item in views:
        if not isinstance(item, dict) or not isinstance(item.get("settings"), dict):
            raise ValueError("expected a view with settings")
        name = text(item.get("id"), "view.id")
        if name in values or settings.setdefault(name, item["settings"]) != item["settings"]:
            raise ValueError("duplicate or mismatched view settings for " + name)
        record = item
        if metric in _RATES:
            record = item.get("photometry", {})
            if record:
                identity = {k: record.get(k) for k in ("geometry", "calibration", "efficacy_lm_W")}
                if photometry.setdefault(name, identity) != identity:
                    raise ValueError("photometric settings differ for " + name)
        value = record.get(metric)
        values[name] = number(value) if value is not None else None
    return values


def compare_repeats(repeats: list[dict], options: dict | None = None) -> dict:
    """Compare at least two saved view_metrics results, requiring disjoint randomization seeds.

    Each repeat declares the same condition_id (project, sampling, source spectrum, selection and model
    apart from seeds), plus seeds and sample_counts keyed by source_id. Distinct seed labels alone do
    not establish independent randomization. Dispersion is descriptive unless declared independent.
    """
    options = {} if options is None else options
    checked_keys(options, {"metric", "independent"}, "repeat options")
    metric = text(options.get("metric", "power_W"), "metric")
    if metric not in _METRICS:
        raise ValueError(f"metric must be one of {sorted(_METRICS)}")
    independent = options.get("independent", False)
    if not isinstance(independent, bool):
        raise ValueError("independent must be a boolean")
    if not isinstance(repeats, (list, tuple)) or len(repeats) < 2:
        raise ValueError("dispersion needs at least two independent runs or distinct recorded repeats")
    seen: set[int] = set()
    seeds = []
    settings: dict = {}
    photometry: dict = {}
    columns: dict[str, list] = {}
    baseline = None
    for i, repeat in enumerate(repeats):
        checked_keys(repeat, {"condition_id", "seeds", "sample_counts", "result"}, "repeat")
        condition = text(repeat.get("condition_id"), "condition_id")
        counts = _counts(repeat.get("sample_counts"), "sample_counts")
        draws = _counts(repeat.get("seeds"), "seeds")
        if draws.keys() != counts.keys() or 0 in counts.values():
            raise ValueError("each source needs a seed and a positive sample count")
        if not seen.isdisjoint(draws.values()):
            raise ValueError("a seed is reused across repeats")
        seeds.append(draws)
        seen.update(draws.values())
        result = repeat.get("result")
        if not isinstance(result, dict):
            raise ValueError("result must be a view_metrics output")
        plane = text(result.get("observation_id"), "observation_id")
        sequences = result.get("sequence_sources", {})
        if (result.get("input", {}).get("samples") is None or not sequences.keys() <= counts.keys()
                or set(result.get("source_ids", ())) != set(sequences.values())):
            raise ValueError("missing or unmatched source/sample identities")
        if any(counts.get(k) != v for k, v in result.get("sample_counts", {}).items()):
            raise ValueError("sample_counts disagree with recorded counts")
        if result.get("incomplete_sources"):
            raise ValueError("incomplete launch sequence in a repeated result")
        identity = (condition, counts, plane, result.get("scope"), result.get("main_classes"),
                    result.get("selection", {}))
        if i and identity != baseline:
            raise ValueError("conditions, counts, receiver or class selection differ across repeats")
        baseline = identity
        values = _values(result, metric, settings, photometry)
        if i and values.keys() != columns.keys():
            raise ValueError("view ids differ across repeats")
        for name, value in values.items():
            columns.setdefault(name, []).append(value)
    views = []
    for name, samples in columns.items():
        item: dict = dict(id=name, values=samples, mean=None, sd=None, relative_sd=None)
        if None in samples:
            item["reason"] = "metric unavailable in one or more repeats"
        else:
            mean, sd = statistics.mean(samples), statistics.stdev(samples)
            item.update(mean=mean, sd=sd, relative_sd=sd / abs(mean) if mean else None)
        views.append(item)
    output = dict(condition_id=condition, observation_id=plane, metric=metric, repeat_count=len(repeats), seeds=seeds,
                  sample_counts=counts, independent_declared=independent, views=views,
                  basis="sample standard deviation across repeats (n-1), no confidence interval")
    _finite(output)
    return output
