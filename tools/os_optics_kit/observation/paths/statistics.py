"""Weighted crossing counts. No path history, geometry or re-tracing is required."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
import math

from ..._path_records import index, number, text

TRACE_FIELDS = ("engine_input_hash", "trace_hash")


def source_key(row: dict) -> str | tuple | None:
    """Identify one sampled emission process, independent of downstream branches.

    Ordinary emitter lines share the launch sequence. Beam scatter starts a new one per origin, possibly
    more than once on the same physical face. Keep the native line ordinal when supplied.
    """
    if row.get("source_id") is None:
        return None
    source = text(row["source_id"], "source_id")
    if row.get("scatter_surface_id") is None:
        return source
    if row.get("parent_path_id") is None or row.get("spectral_index") is None:
        return None
    ordinal = index(row["line_index"]) if row.get("line_index") is not None else None
    return (source, text(row["scatter_surface_id"], "scatter_surface_id"), text(row["parent_path_id"], "parent_path_id"),
            index(row["spectral_index"]), ordinal)


def crossing_stats(rows: Sequence[dict]) -> dict:
    """Power and distinct identities within one selected set of crossings.

    Use the Engine's spectral and branch weights as recorded. Launch samples are shared between spectral
    lines, and one branch can cross a receiver more than once. Missing identities leave the corresponding
    count unknown. Each supplied snapshot identifier must agree across all rows that carry it.
    The Kish effective sample count measures power concentration across launch identities.
    It is neither a convergence test nor evidence of independent random draws.
    """
    sample_watts: dict[tuple[str | tuple, int], float] = defaultdict(float)
    branches: set[tuple[str | tuple, int, int, str]] = set()
    seen: set[tuple[str | tuple, int, int]] = set()
    samples_known = branches_known = True
    watts = []
    plane = None
    snapshot: dict[str, str] = {}
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("expected one object per crossing")
        if not i:
            plane = row.get("observation_id")
        if row.get("observation_id") != plane:
            raise ValueError("select a single observation_id before adding crossing powers")
        for field in TRACE_FIELDS:
            value = row.get(field)
            if value and snapshot.setdefault(field, value) != value:
                raise ValueError(f"conflicting {field} values, select crossings from a single trace")
        try:
            power = number(row.get("power_W"))
        except (ValueError, OverflowError) as exc:
            raise ValueError("power_W must be a finite number") from exc
        if power < 0:
            raise ValueError("power_W must be nonnegative")
        watts.append(power)
        source = source_key(row)
        if source is None:
            samples_known = branches_known = False
            continue
        line = None if row.get("spectral_index") is None else index(row["spectral_index"])
        if line is not None and row.get("row_index") is not None:
            identity = source, line, index(row["row_index"])
            if identity in seen:
                raise ValueError("duplicate native crossing (source, spectral_index, row_index) on this plane")
            seen.add(identity)
        if row.get("sample_index") is None:
            samples_known = branches_known = False
            continue
        sample = index(row["sample_index"])
        sample_watts[source, sample] += power
        if line is None or row.get("path_id") is None:
            branches_known = False
        else:
            branches.add((source, sample, line, text(row["path_id"], "path_id")))
    try:
        total = math.fsum(watts)
    except OverflowError as exc:
        raise ValueError("sum of power_W is too large") from exc
    effective = None
    if samples_known and total > 0:
        concentration = math.fsum((p / total) ** 2 for p in sample_watts.values())
        effective = min(float(len(sample_watts)), max(1.0, 1 / concentration))
    return dict(power_W=total, crossings=len(rows), samples=len(sample_watts) if samples_known else None,
                branches=len(branches) if branches_known else None, effective_samples=effective)
