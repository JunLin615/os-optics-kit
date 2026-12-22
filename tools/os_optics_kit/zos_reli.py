"""Spectral external readings and a separate check of a user-supplied screening table."""

from __future__ import annotations

from collections import defaultdict
import math
from pathlib import Path

from .zos import condition, count, csv_rows, digest, name, number, source_bytes, spectrum


def _mean(values, waves):
    return math.fsum(v * w["weight"] for v, w in zip(values, waves, strict=True)) / math.fsum(
        w["weight"] for w in waves
    )


def _reading(row, waves, chief, file_index, line):
    wavelength = waves[chief - 1]["column"]
    actual = number(row.get("chief_y", row.get(f"chief{wavelength}")), "chief_y")
    target = number(row.get("target_mm") or actual, "target_mm")
    sample = count(row.get("sampling", row.get("samp")), "sampling")
    if "samp" in row and count(row["samp"], "samp") != sample:
        raise ValueError("conflicting sampling requests in RELI row")
    if f"chief{wavelength}" in row and abs(number(row[f"chief{wavelength}"], "chief height") - actual) > 1e-5:
        raise ValueError("conflicting chief heights in RELI row")
    readings = [number(row[w["column"]], "RELI") for w in waves]
    if min(readings) < 0:
        raise ValueError("negative RELI reading")
    weighted = _mean(readings, waves)
    zeros = [w["index"] for w, v in zip(waves, readings) if v == 0]
    if row.get("weighted") and abs(number(row["weighted"], "weighted") - weighted) > 2e-12:
        raise ValueError("weighted RELI differs from the explicit wavelengths")
    if row.get("zero") and number(row["zero"], "zero") != len(zeros):
        raise ValueError("inconsistent zero count")
    return dict(source=file_index, row=line, field_index=count(row["field"], "field"),
                angle_deg=number(row["angle"], "angle"), chief_y_mm=actual, target_mm=target,
                mapped=abs(target - actual) <= 1e-5,
                sampling_requested=sample,
                sampling_actual=count(row["sampling_actual"], "sampling_actual") if row.get("sampling_actual") else None,
                zero_indices=zeros, values={**{w["column"]: v for w, v in zip(waves, readings)}, "weighted": weighted})


def _channel(rows, key, heights, sample, threshold):
    in_range = [r for r in rows if heights[0] - 1e-7 <= r["target_mm"] <= heights[-1] + 1e-7]
    mapped = [r for r in in_range if r["mapped"]]
    curve = sorted((r for r in mapped if r["sampling_requested"] == sample), key=lambda r: r["target_mm"])

    def point(r):
        return dict(value=r["values"][key], angle_deg=r["angle_deg"], chief_y_mm=r["chief_y_mm"],
                    sampling_requested=r["sampling_requested"], source=r["source"], row=r["row"])

    def low(group):
        return point(min(group, key=lambda r: r["values"][key])) if group else None

    def zero(r):
        return bool(r["zero_indices"]) if key == "weighted" else r["values"][key] == 0

    missing = [h for h in heights if not any(abs(r["target_mm"] - h) < 1e-7 for r in curve)]
    groups = defaultdict(list)
    for row in mapped:
        groups[round(row["target_mm"], 7), round(row["angle_deg"], 8)].append(row)
    crossings = []
    conflicts = []
    for group in groups.values():
        values = [r["values"][key] for r in group]
        settings = {r["sampling_requested"] for r in group}
        if len(settings) > 1 and min(values) < threshold <= max(values):
            crossings.append([point(r) for r in group])
        if any(len({r["values"][key] for r in group if r["sampling_requested"] == n}) > 1 for n in settings):
            conflicts.append([point(r) for r in group])

    # Runs denote adjacent *observed* points only. Preserve even the arithmetic
    # weighted values when one of the contributing channels was reported as zero.
    zero_runs = []
    previous_zero = False
    trough = None
    rebound = None
    for row in curve:
        if zero(row):
            if not previous_zero:
                zero_runs.append([])
            zero_runs[-1].append(point(row))
        previous_zero = zero(row)
        value = row["values"][key]
        if trough is None or value < trough["value"]:
            trough = point(row)
        delta = value - trough["value"]
        if delta > 0 and (rebound is None or delta > rebound["change"]):
            rebound = {"from": trough, "to": point(row), "change": delta}

    if len(mapped) != len(in_range):
        status = "UNMAPPED"
    elif any(zero(r) for r in mapped):
        status = "ZERO_REPORTED"
    elif any(abs(r["angle_deg"]) < 1e-10 and abs(r["values"][key] - 1) > 1e-6 for r in mapped):
        status = "AXIS_NOT_NORMALIZED"
    elif conflicts:
        status = "CONFLICTING_REPEATS"
    elif crossings:
        status = "SAMPLING_SENSITIVE"
    elif missing:
        status = "INCOMPLETE"
    elif any(r["values"][key] < threshold for r in mapped):
        status = "BELOW_AT_SAMPLES"
    else:
        status = "ABOVE_OR_EQUAL_AT_SAMPLES"
    return dict(status=status, minimum=low(curve), minimum_all_requests=low(mapped), points=len(curve),
                missing_mm=missing, sampling_crossings=crossings, conflicting_repeats=conflicts, zero_runs=zero_runs,
                zero_count=sum(zero(r) for r in mapped), rebound=rebound)


def reli(spec, root=Path(".")):
    """Read one fixed-focus meridian. Wave 0 stays opaque, including its raw columns."""
    waves = spectrum(spec)
    chief = count(spec["chief_wave_index"], "chief_wave_index")
    if chief > len(waves):
        raise ValueError("chief wave outside spectrum")
    sample = count(spec["sampling_requested"], "sampling_requested")
    threshold = number(spec["threshold"], "threshold", positive=True)
    heights = [number(x, "heights_mm") for x in spec["heights_mm"]]
    if not heights or heights != sorted(set(heights)):
        raise ValueError("expected increasing required heights in mm")
    sources = spec["sources"]
    if not sources:
        raise ValueError("no RELI sources")
    setup = condition(sources[0])
    rows = []
    legacy = []
    cases = set()
    for i, source in enumerate(sources):
        if (condition(source) != setup or ("waves" in source and spectrum(source) != waves)
                or count(source.get("chief_wave_index", chief), "chief_wave_index") != chief):
            raise ValueError("RELI source identity mismatch")
        for line, row in enumerate(csv_rows(source_bytes(root, source)), 2):
            if "rx" in row and digest(row["rx"]) != setup["prescription_sha256"]:
                raise ValueError("CSV prescription mismatch")
            if row.get("case"):
                cases.add(row["case"])
            if row.get("kind") == "axisEFNO":
                continue
            indices = [entry[key] for entry in (source, row) for key in ("Wave", "wave", "wave_index")
                       if key in entry]
            if any(number(index, "wave index") != 0 for index in indices):
                raise ValueError("expected one explicit column per wavelength")
            if "RELI" in row or "ri120" in row or indices:
                legacy.append(dict(source=i, row=line, raw=row))
                continue
            if not all(w["column"] in row for w in waves):
                raise ValueError("missing explicit RELI wavelength column")
            if (condition({**setup, **row}) != setup
                    or count(row.get("chief_wave_index", chief), "chief_wave_index") != chief):
                raise ValueError("RELI CSV identity mismatch")
            rows.append(_reading(row, waves, chief, i, line))
    if len(cases) > 1:
        raise ValueError("mixed cases in RELI inputs")
    channels = {key: _channel(rows, key, heights, sample, threshold)
                for key in [w["column"] for w in waves] + ["weighted"]}
    primary = waves[chief - 1]["column"]
    summary = dict(primary=channels[primary]["status"], weighted=channels["weighted"]["status"],
                   legacy_rows=len(legacy), explicit_rows=len(rows),
                   sampling_changes=sum(r["sampling_actual"] not in (None, r["sampling_requested"]) for r in rows))
    complete = {"BELOW_AT_SAMPLES", "ABOVE_OR_EQUAL_AT_SAMPLES"}
    summary["review_channels"] = [key for key, channel in channels.items() if channel["status"] not in complete]
    status = "UNKNOWN" if summary["review_channels"] else "COMPLETED"
    return dict(status=status, summary=summary, operand="RELI", unit="1", condition=setup, sources=sources,
                waves=waves, chief_wave_index=chief, sampling_requested=sample, heights_mm=heights, threshold=threshold,
                readings=rows, channels=channels, legacy_wave_zero=legacy)


def proxy(spec, root=Path(".")):
    """Evaluate saved screening residuals only. A held-out error can veto, never fit, the calibration."""
    waves = spectrum(spec)
    threshold = number(spec["threshold"], "threshold", positive=True)
    guard = number(spec["guard"], "guard", positive=True)
    version = name(spec["version"], "version")
    sample = count(spec["sampling_requested"], "sampling_requested")
    reference = {"proxy_version": name(spec["proxy_version"], "proxy_version"),
                 "source": name(spec["source"], "source"), "version": version, "sampling_requested": sample}
    groups = {}
    seen = set()
    for split in ("calibration", "holdout", "queries"):
        rows = spec[split]
        hashes = {digest(row["prescription_sha256"]) for row in rows}
        if not rows or hashes.intersection(seen):
            raise ValueError("use nonempty, disjoint prescription sets for calibration, holdout and queries")
        seen.update(hashes)
        groups[split] = rows

    def values(row, column):
        series = row.get(column)
        if not isinstance(series, list) or len(series) != len(waves) or None in series:
            return None
        return [number(value, column) for value in series]

    def settings_match(row):
        return (not any(key in row for key in ("wave", "Wave", "wave_index", "ri120", "RELI"))
                and ("waves" not in row or spectrum(row) == waves)
                and row.get("version") == version and row.get("sampling_requested") == sample
                and row.get("proxy_version", reference["proxy_version"]) == reference["proxy_version"])

    errors = {}
    for split in ("calibration", "holdout"):
        residuals = []
        for row in groups[split]:
            predicted, measured = values(row, "predicted"), values(row, "measured")
            number(row["angle_deg"], "angle_deg")
            if (not settings_match(row) or predicted is None or measured is None
                    or min(*predicted, *measured) <= 0 or row.get("zero_band") is not False):
                raise ValueError(f"{split} requires matching settings and explicit positive reference channels")
            residuals.append([100 * (p - m) for p, m in zip(predicted, measured)])
        errors[split] = dict(signed_error_pp=residuals, max_abs_pp=max(abs(x) for row in residuals for x in row),
                             mean_abs_pp=math.fsum(abs(x) for row in residuals for x in row) / (len(residuals)*len(waves)))
    margin = max(guard, errors["calibration"]["max_abs_pp"] / 100)
    domain = list(zip(*[[float(row["angle_deg"]), *map(float, row["predicted"])] for row in groups["calibration"]]))
    decisions = []
    for row in groups["queries"]:
        reasons = []
        if not settings_match(row):
            reasons.append("SETTINGS_CHANGED")
        if row.get("zero_band") is not False:
            reasons.append("ZERO_BAND_OR_UNKNOWN")
        if errors["holdout"]["max_abs_pp"] > margin * 100:
            reasons.append("HOLDOUT_ERROR")
        predicted = values(row, "predicted")
        if predicted is None:
            reasons.append("MISSING_WAVELENGTH")
        else:
            position = [number(row["angle_deg"], "angle_deg"), *predicted]
            if any(x < min(column) or x > max(column) for x, column in zip(position, domain)):
                reasons.append("EXTRAPOLATION")
            if min(predicted) <= 0:
                reasons.append("NONPOSITIVE")
            if any(abs(x - threshold) <= margin + 1e-12 for x in [*predicted, _mean(predicted, waves)]):
                reasons.append("NEAR_THRESHOLD")
        decisions.append(dict(prescription_sha256=row["prescription_sha256"], reasons=reasons,
                              action="MEASURE_EXPLICITLY" if reasons else "SCREEN_ONLY"))
    required = sum(bool(d["reasons"]) for d in decisions)
    return dict(status="UNKNOWN" if required else "COMPLETED", summary={"measure_explicitly": required},
                reference=reference, waves=waves, threshold=threshold, guard_used=margin, samples=groups,
                errors=errors, decisions=decisions)
