"""Weighted crossing counts. No path history, geometry or re-tracing is required."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
import math

from ..._path_records import index, number, text


def crossing_stats(rows: Sequence[dict]) -> dict:
    """Power and distinct identities within one selected set of crossings.

    Use the Engine's spectral and branch weights as recorded. Launch samples are shared between spectral
    lines, and one branch can cross a receiver more than once. Missing identities leave the corresponding
    count unknown. The Kish effective sample count measures power concentration across launch identities.
    It is neither a convergence test nor evidence of independent random draws.
    """
    sample_watts: dict[tuple[str, int], float] = defaultdict(float)
    branches: set[tuple[str, int, int, str]] = set()
    seen: set[tuple[str, int, int]] = set()
    samples_known = branches_known = True
    watts = []
    plane = None
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("expected one object per crossing")
        if not i:
            plane = row.get("observation_id")
        if row.get("observation_id") != plane:
            raise ValueError("select a single observation_id before adding crossing powers")
        try:
            power = number(row.get("power_W"))
        except (ValueError, OverflowError) as exc:
            raise ValueError("power_W must be a finite number") from exc
        if power < 0:
            raise ValueError("power_W must be nonnegative")
        watts.append(power)
        if row.get("source_id") is None:
            samples_known = branches_known = False
            continue
        source = text(row["source_id"], "source_id")
        line = None if row.get("spectral_index") is None else index(row["spectral_index"])
        if line is not None and row.get("row_index") is not None:
            identity = source, line, index(row["row_index"])
            if identity in seen:
                raise ValueError("duplicate native crossing (source_id, spectral_index, row_index) on this plane")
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
