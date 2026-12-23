"""Common-plane discrete focus, same-lens acceptance and independent axial exclusion diagnostics."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from decimal import Decimal, InvalidOperation

from ... import workflow_common as wc
from .. import compensation, locked_focus
from .assemblies import sample_id, verify_table
from .geometry import axial_gates, joint
from .measurement import POSITION, evaluate, producer
from .profile import finite, positive, require

OUTCOMES = {"PASS", "FAIL", "UNKNOWN"}
COMPACT = "os-optics-kit.imaging-position-summary.v1"
FOCUS = "os-optics-kit.common-focus.v1"


def offsets(half_stroke_um: float, n: int) -> list[float]:
    require(positive(half_stroke_um) and type(n) is int and n > 0, "positive stroke and grid size required")
    stroke_mm = Decimal(str(half_stroke_um)) / 1000
    return [float(stroke_mm * j / n) for j in range(-n, n + 1)]


def _length(value) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise wc.WorkflowError("IMAGING_INVALID", "expected a decimal dimension") from exc
    require(number.is_finite(), "nonfinite dimension")
    return number


def exclusions(profile: dict, positions: Iterable[dict]) -> dict:
    """One common denominator over actual unit-position pairs, independent of optical execution."""
    seen = set()
    known = ttl = rear = both = 0
    for row in positions:
        key = row["sample_id"], row["shift_mm"]
        require(key not in seen and finite(row["shift_mm"]), "duplicate or invalid unit-position")
        seen.add(key)
        if _length(row["ttl_mm"]) is None or _length(row["rear_mm"]) is None:
            continue
        known += 1
        gates = axial_gates(row, profile)
        ttl += gates["ttl"] == "FAIL"
        rear += gates["rear"] == "FAIL"
        both += gates["ttl"] == gates["rear"] == "FAIL"
    return {"planned": len(seen), "known": known, "missing": len(seen) - known,
            "coverage": known / len(seen) if seen else None, "ttl": ttl, "rear": rear, "both": both,
            "ttl_fraction": ttl / known if known else None, "rear_fraction": rear / known if known else None}


def _check_position(row: dict, profile: dict) -> None:
    source = row["producer"]
    require(source == producer(**source), "unknown producer")
    schema = row.get("schema")
    if schema in (POSITION, COMPACT):
        label = "position_sha256" if schema == POSITION else "summary_sha256"
        require(row.get(label) == wc.canonical_digest({k: v for k, v in row.items() if k != label}),
                "position evidence changed")
        require(row["status"] in ("CONVERGED", "PHYSICAL_VETO", "EXECUTION_ERROR", "UNSUPPORTED", "UNKNOWN")
                and (row["status"] == "CONVERGED" or row["min_mtf"] is None)
                and (row["status"] in ("CONVERGED", "PHYSICAL_VETO") or row["outcome"] == "UNKNOWN"),
                "unresolved measurement cannot establish an outcome")
    else:
        require(schema is None and source["kind"] == "synthetic", "scalar fixtures require a synthetic producer")
    value = row["min_mtf"]
    require(value is None or finite(value) and 0 <= value <= 1, "invalid minimum MTF")
    require(row["admissible"] in OUTCOMES and row["outcome"] in OUTCOMES, "invalid acceptance state")
    gates = axial_gates(row, profile)
    require(joint({**gates, "other": row["admissible"]}) == row["admissible"], "axial constraints omitted")
    mtf = "UNKNOWN" if value is None else ("PASS" if value >= profile["base_min_mtf"] else "FAIL")
    require(joint({"other": row["admissible"], "mtf": mtf}) == row["outcome"], "inconsistent joint verdict")
    require(row["admissible"] != "FAIL" or row.get("reason"), "infeasible position needs a reason")


def _summary(row: dict) -> dict:
    return {k: row[k] for k in ("shift_mm", "ttl_mm", "rear_mm", "min_mtf", "outcome", "admissible", "reason")}


def resolve(profile: dict, positions: list[dict], n: int) -> dict:
    """Select among feasible, exact trials only. A missing candidate can leave a known pass intact."""
    moves = offsets(profile["half_stroke_um"], n)
    index = {p["shift_mm"]: p for p in positions}
    require(len(positions) == len(moves) and set(index) == set(moves), "need one reading at every declared command")
    identity = {k: positions[0][k] for k in (
        "sample_id", "assembly_sha256", "key", "catalog", "profile_sha256", "producer", "ordinals")}
    require(all(all(row[k] == v for k, v in identity.items()) for row in positions)
            and identity["profile_sha256"] == wc.canonical_digest(profile), "mixed assemblies or settings")
    for position in positions:
        _check_position(position, profile)
        for name in ("ttl_mm", "rear_mm"):
            initial, value = _length(index[0][name]), _length(position[name])
            if initial is not None and value is not None:
                require(abs(value - initial - Decimal(str(position["shift_mm"]))) <= Decimal("1e-12"),
                        "positions do not share one axial datum")

    def loss(values: dict) -> float:
        row = index[values["sensor"]]
        if row["admissible"] != "PASS" or row["min_mtf"] is None:
            raise compensation.NotExact({"code": row.get("reason") or "NO_EXACT_READING"})
        return -row["min_mtf"]

    order = sorted(moves, key=lambda shift: (abs(shift), shift))
    optimum = locked_focus._grid(order, "sensor", loss)
    selected = None if "offsets" not in optimum else index[optimum["offsets"]["sensor"]]
    pending = [row for row in positions if row["admissible"] != "FAIL" and
               (row["admissible"] == "UNKNOWN" or row["min_mtf"] is None)]
    lower = selected["min_mtf"] if selected is not None else None
    upper = max(([lower] if lower is not None else []) +
                [1.0 if row["min_mtf"] is None else row["min_mtf"] for row in pending], default=None)
    outcomes = {r["outcome"] for r in positions}
    outcome = "PASS" if "PASS" in outcomes else "UNKNOWN" if "UNKNOWN" in outcomes else "FAIL"
    state = "UNKNOWN" if pending else "INFEASIBLE" if selected is None else "KNOWN"
    reasons = sorted({p["reason"] for p in positions if p.get("reason")})
    report = {"schema": FOCUS, **identity, "n": n, "outcome": outcome, "optimum": state,
              "best_mtf_bounds": [lower, upper], "best_mtf": lower if state == "KNOWN" else None,
              "selected": _summary(selected) if selected is not None else None, "uncompensated": _summary(index[0]),
              "reasons": reasons, "exclusions": exclusions(profile, positions)}
    return {**report, "decision_sha256": wc.canonical_digest(report)}


def focus(assembly: dict, n: int, source: dict, measure: Callable[[dict], dict]) -> dict:
    """Measure the actual geometry and imaging at each move. Keep every raw receipt for replay."""
    require(assembly["unit"] is not None, "cannot compensate the nominal sensor")
    p = assembly["profile"]
    positions = [evaluate(assembly, shift, source, measure) for shift in offsets(p["half_stroke_um"], n)]
    return {**resolve(p, positions, n), "batch": assembly["batch"], "unit": assembly["unit"], "positions": positions}


def qualify(profile: dict, nominal: dict, units: list[dict], table: dict) -> dict:
    """Bound the pass count for this prescription only. This supplies gates, never a portfolio score."""
    verify_table(profile, table)
    require(nominal["sample_id"] == "nominal" and nominal["shift_mm"] == 0 and
            nominal["profile_sha256"] == wc.canonical_digest(profile), "expected an uncompensated nominal")
    _check_position(nominal, profile)
    require(table["namespace"] in ("validation", "sealed") and
            len(units) == table["count"] and {u["sample_id"] for u in units} ==
            {sample_id(table, i) for i in range(table["count"])}, "need one complete paired batch")
    require(all(u["key"] == nominal["key"] and u["catalog"] == nominal["catalog"] and u["ordinals"] == nominal["ordinals"]
                and u["profile_sha256"] == nominal["profile_sha256"]
                and u["producer"] == nominal["producer"] and u["outcome"] in OUTCOMES for u in units)
            and len({u["n"] for u in units}) == 1, "different lens, catalog, ordinal map, producer, profile or focus setting")
    require(len({u["assembly_sha256"] for u in units}) == len(units), "reused assembly identity")
    for unit in units:
        summary = {k: v for k, v in unit.items() if k not in ("batch", "unit", "positions", "decision_sha256")}
        require(summary["schema"] == FOCUS and wc.canonical_digest(summary) == unit["decision_sha256"],
                "focus decision changed")
        if "positions" in unit:
            require(unit["batch"] == table and sample_id(table, unit["unit"]) == unit["sample_id"]
                    and resolve(profile, unit["positions"], unit["n"])["decision_sha256"] == unit["decision_sha256"],
                    "unit evidence differs from its focus decision")
    count = sum(u["outcome"] == "PASS" for u in units)
    unknown = sum(u["outcome"] == "UNKNOWN" for u in units)
    threshold = profile["min_passes"]
    decision = "PASS" if count >= threshold else ("FAIL" if count + unknown < threshold else "UNKNOWN")
    value, ttl = nominal["min_mtf"], _length(nominal["ttl_mm"])
    target = joint({"base": nominal["outcome"], "mtf": "UNKNOWN" if value is None else (
        "PASS" if value >= profile["target_min_mtf"] else "FAIL"), "ttl": "UNKNOWN" if ttl is None else (
        "PASS" if ttl <= Decimal(str(profile["target_max_ttl_mm"])) else "FAIL")})
    return {"key": nominal["key"], "catalog": nominal["catalog"], "producer": nominal["producer"],
            "profile_sha256": nominal["profile_sha256"],
            "batch_sha256": wc.canonical_digest(table), "n": units[0]["n"], "passed": count, "unknown": unknown,
            "count_bounds": [count, count + unknown], "count_gate": decision, "nominal_target": target,
            "joint": joint({"target": target, "count": decision})}
