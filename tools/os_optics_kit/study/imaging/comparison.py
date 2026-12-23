"""Compare two readings of one assembly that differ only in their sampling. No nesting, study or batch is needed.

Use it for a fixed density against a denser or refined one, for two field sets, and for two sets of sensor moves.
"""
from __future__ import annotations

from decimal import Decimal

from ... import workflow_common as wc
from ..pairing import transition
from .focus import FOCUS
from .geometry import joint
from .measurement import POSITION
from .profile import limit, require

SCHEMA = "os-optics-kit.imaging-comparison.v1"
IDENTITY = ("key", "catalog", "sample_id", "assembly_sha256", "profile_sha256", "producer")


def _delta(a: float, b: float) -> Decimal:
    return abs(Decimal(str(a)) - Decimal(str(b)))


def _checked(item: dict, label: str) -> dict:
    require(item.get(label) == wc.canonical_digest({k: v for k, v in item.items() if k != label}), "saved evidence changed")
    return item


def _extremes(position: dict) -> dict:
    """The worst value over all fields, where it occurs, and one decision per kind of gate."""
    level = position["levels"][-1]
    rows = level["raw"]["fields"]
    names = [name for name in level["readings"] if not name.endswith("/illumination")]
    worst = min(names, key=level["readings"].__getitem__)
    dim = min(rows, key=lambda row: row["relative_illumination"])
    bent = max(rows, key=lambda row: row["distortion"])
    where = {row["id"]: row["direction"] for row in rows}
    kinds: dict[str, dict] = {}
    for name, gate in position["gates"].items():
        kinds.setdefault(name.rsplit("/", 1)[-1] if name.split("/")[0] in where else name, {})[name] = gate
    return {"values": {"mtf": level["readings"][worst], "illumination": dim["relative_illumination"],
                       "distortion": bent["distortion"]},
            "directions": {"mtf": where[worst.split("/")[0]], "illumination": dim["direction"], "distortion": bent["direction"]},
            "fields": len(rows), "gates": {kind: joint(gates) for kind, gates in kinds.items()}}


def _positions(before: dict, after: dict, tolerances: dict) -> dict:
    """Common fields are compared one by one. Different field sets are compared by their worst values."""
    pair = [_checked(p, "position_sha256") for p in (before, after)]
    require(before["shift_mm"] == after["shift_mm"], "compare one sensor position, or two focus results")
    if any(p["min_mtf"] is None for p in pair):
        # A proven failure on one side only is a real disagreement. Otherwise there is nothing to compare.
        states = {p["outcome"] for p in pair}
        settled = "UNKNOWN" not in states and len(states) > 1
        return {"basis": None, "differences": {}, "exceeded": [], "flips": ["outcome"] if settled else [],
                "comparable": settled}
    levels = [p["levels"][-1] for p in pair]
    same = [f["direction"] for f in levels[0]["raw"]["fields"]] == [f["direction"] for f in levels[1]["raw"]["fields"]]
    if same:
        distortion = [{f["id"] + "/distortion": f["distortion"] for f in level["raw"]["fields"]} for level in levels]
        old, new = ({**level["readings"], **d} for level, d in zip(levels, distortion, strict=True))
        gates = [p["gates"] for p in pair]
        detail = {}
    else:
        worst = [_extremes(p) for p in pair]
        old, new = (w["values"] for w in worst)
        gates = [w["gates"] for w in worst]
        detail = {name: [w[name] for w in worst] for name in ("directions", "fields")}
    require(old.keys() == new.keys(), "different readings")
    differences = {name: _delta(old[name], new[name]) for name in old}
    exceeded = []
    for name, difference in differences.items():
        allowed = tolerances.get(name.rsplit("/", 1)[-1], tolerances["mtf"])  # MTF names end in their axis
        if allowed is not None and difference > Decimal(str(allowed)):
            exceeded.append(name)
    flips = sorted(k for k in gates[0].keys() | gates[1].keys() if gates[0].get(k) != gates[1].get(k))
    if levels[0]["target_mtf"] != levels[1]["target_mtf"]:
        flips.append("target_mtf")
    return {"basis": "FIELDS" if same else "EXTREMES", "values": [old, new],
            "differences": {k: float(v) for k, v in differences.items()}, "exceeded": exceeded, "flips": flips,
            "comparable": True, **detail}


def _focused(before: dict, after: dict, tolerances: dict) -> dict:
    """Any two sets of moves. Each side keeps its own best position."""
    pair = [{k: v for k, v in f.items() if k not in ("batch", "unit", "positions")} for f in (before, after)]
    for item in pair:
        _checked(item, "decision_sha256")
    change = transition(before["outcome"], after["outcome"])
    flips = ["outcome"] if change in ("gain", "loss") else []
    known = all(f["optimum"] == "KNOWN" for f in pair)
    infeasible = [f["optimum"] == "INFEASIBLE" for f in pair]
    if infeasible[0] != infeasible[1] and "UNKNOWN" not in (before["optimum"], after["optimum"]) and not flips:
        flips = ["feasible"]
    difference = _delta(before["best_mtf"], after["best_mtf"]) if known else None
    exceeded = ["best_mtf"] if difference is not None and difference > Decimal(str(tolerances["mtf"])) else []
    return {"basis": "FOCUS", "differences": {} if difference is None else {"best_mtf": float(difference)},
            "selected_mm": [f["selected"] and f["selected"]["shift_mm"] for f in pair],
            "reasons": [f["reasons"] for f in pair], "exceeded": exceeded, "flips": flips, "comparable": known or bool(flips)}


def compare(before: dict, after: dict, *, mtf_tolerance: float, illumination_tolerance: float | None = None,
            distortion_tolerance: float | None = None) -> dict:
    """PASS when every tolerance holds and no decision changes, UNKNOWN when there is no common evidence.

    Both sides are positions, or both are focus results, of the same manufactured lens, profile and producer. Agreement
    describes this pair. It gives neither side the status CONVERGED. A tolerance left out is reported without a limit."""
    tolerances = {"mtf": mtf_tolerance, "illumination": illumination_tolerance, "distortion": distortion_tolerance}
    require(limit(mtf_tolerance) and all(v is None or limit(v) for v in tolerances.values()), "invalid tolerance")
    schemas = {before.get("schema"), after.get("schema")}
    require(schemas in ({POSITION}, {FOCUS}), "compare two full positions or two focus results")
    require(all(before[k] == after[k] for k in IDENTITY), "different lens, draw, profile or producer")
    report = (_positions if schemas == {POSITION} else _focused)(before, after, tolerances)
    comparable = report.pop("comparable")
    labels = ("settings", "n", "shifts_mm", "convergence", "sampling_qualification")
    return {"schema": SCHEMA, **{k: before[k] for k in IDENTITY}, "tolerances": tolerances,
            "sides": [{k: side[k] for k in labels if k in side} for side in (before, after)], **report,
            "outcome": "FAIL" if report["exceeded"] or report["flips"] else "PASS" if comparable else "UNKNOWN"}
