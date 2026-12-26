"""The Wilson score interval of a pass fraction, shared by ``export tolerance-report`` and a delivery's comparison of
tolerance studies (``tree.criteria``). Standard library only, so a module that needs the interval imports no export
code (and through it, no plotting library)."""

from __future__ import annotations

import math

#: z of the two-sided 95 % normal quantile (Phi^-1(0.975)), used by the Wilson score interval.
Z95 = 1.959963984540054


def _count(value):
    """Whether ``value`` is a sample count: a non-negative int, not a bool."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def wilson(passes, n, z=Z95):
    """``{"low", "high"}`` of the Wilson score interval (as ``export_tolerance.DEFINITIONS["wilson_95"]`` states it), or
    None for n = 0; ``passes`` and ``n`` must be counts with ``0 <= passes <= n`` (ValueError otherwise)."""
    if not (_count(passes) and _count(n) and passes <= n):
        raise ValueError(f"wilson: passes and n must be integer counts with 0 <= passes <= n, got passes={passes!r}, "
                         f"n={n!r}")
    if not n:
        return None
    p = passes / n
    z2 = z * z
    denominator = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denominator
    half = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n)) / denominator
    # No pass and no failure end the interval exactly at 0 and 1, where the difference leaves round-off.
    return {"low": max(0.0, centre - half) if passes else 0.0, "high": min(1.0, centre + half) if passes < n else 1.0}
