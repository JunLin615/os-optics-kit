"""Common-plane discrete focus, same-lens acceptance and independent axial exclusion diagnostics."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from decimal import Decimal, InvalidOperation

from ... import workflow_common as wc
from .. import compensation, locked_focus
from .assemblies import sample_id, verify_table
from .geometry import axial_gates, joint, verdict
from .measurement import POSITION, evaluate, evaluate_together, producer
from .profile import UNIT_LIMITS, finite, needs, positive, require, unchecked, with_settings

#: NOT_ASSESSED: every check that ran passed, and the profile declares no limit to judge against.
OUTCOMES = {"PASS", "FAIL", "UNKNOWN", "NOT_ASSESSED"}
COMPACT = "os-optics-kit.imaging-position-summary.v1"
FOCUS = "os-optics-kit.common-focus.v1"


def offsets(half_stroke_um: float, n: int) -> list[float]:
    require(positive(half_stroke_um) and type(n) is int and n > 0, "positive stroke and grid size required")
    stroke_mm = Decimal(str(half_stroke_um)) / 1000
    return [float(stroke_mm * j / n) for j in range(-n, n + 1)]


def moves(profile: dict, n: int | None = None, shifts_mm: list[float] | None = None) -> list[float]:
    """Sensor moves to try: ``n`` equal steps to each side of the stroke, or any distinct signed moves in mm.

    Listed moves need no equal spacing, no zero and no symmetry. A declared stroke still limits them."""
    require((n is None) != (shifts_mm is None), "give either the steps per side or a list of sensor moves")
    if shifts_mm is None:
        needs(profile, "equal steps", "half_stroke_um")
        assert n is not None
        return offsets(profile["half_stroke_um"], n)
    require(isinstance(shifts_mm, list) and shifts_mm and all(finite(z) for z in shifts_mm), "list finite sensor moves in mm")
    answer = sorted({float(z) if z else 0.0 for z in shifts_mm})
    require(len(answer) == len(shifts_mm), "repeated sensor move")
    if "half_stroke_um" in profile:
        low, _, high = offsets(profile["half_stroke_um"], 1)
        require(low <= answer[0] and answer[-1] <= high, "actuator outside travel")
    return answer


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
        long, close = (gates.get(name) == "FAIL" for name in ("ttl", "rear"))
        ttl += long
        rear += close
        both += long and close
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
        # One fixed density gives MEASURED, never CONVERGED. A comparison gives CONVERGED, never a bare reading.
        labels = unchecked(with_settings(profile, row.get("settings")))
        read = "MEASURED" if labels else "CONVERGED"
        require(row["status"] in (read, "PHYSICAL_VETO", "EXECUTION_ERROR", "UNSUPPORTED", "UNKNOWN")
                and (row["status"] == read or row["min_mtf"] is None)
                and (row["status"] in (read, "PHYSICAL_VETO") or row["outcome"] == "UNKNOWN"),
                "unresolved measurement cannot establish an outcome")
        require({k: row[k] for k in ("convergence", "sampling_qualification") if k in row} == labels,
                "the sampling evidence differs from the settings")
    else:
        require(schema is None and source["kind"] == "synthetic", "scalar fixtures require a synthetic producer")
    value = row["min_mtf"]
    require(value is None or finite(value) and 0 <= value <= 1, "invalid minimum MTF")
    require(row["admissible"] in OUTCOMES and row["outcome"] in OUTCOMES, "invalid acceptance state")
    gates = axial_gates(row, profile)
    require(joint({**gates, "other": row["admissible"]}) == row["admissible"], "axial constraints omitted")
    gates = {"other": row["admissible"]}
    if "base_min_mtf" in profile:
        gates["mtf"] = "UNKNOWN" if value is None else ("PASS" if value >= profile["base_min_mtf"] else "FAIL")
    require(verdict(gates, profile, made=row["sample_id"] != "nominal") == row["outcome"], "inconsistent joint verdict")
    require(row["admissible"] != "FAIL" or row.get("reason"), "infeasible position needs a reason")


def _summary(row: dict) -> dict:
    return {k: row[k] for k in ("shift_mm", "ttl_mm", "rear_mm", "min_mtf", "outcome", "admissible", "reason")}


def resolve(profile: dict, positions: list[dict], n: int | None = None, *, shifts_mm: list[float] | None = None) -> dict:
    """Select among feasible, exact trials only. A missing candidate can leave a known pass intact."""
    commands = moves(profile, n, shifts_mm)
    index = {p["shift_mm"]: p for p in positions}
    require(len(positions) == len(commands) and set(index) == set(commands), "need one reading at every declared command")
    identity = {k: positions[0][k] for k in (
        "sample_id", "assembly_sha256", "key", "catalog", "profile_sha256", "producer", "ordinals")}
    settings = positions[0].get("settings")
    require(all(all(row[k] == v for k, v in identity.items()) and row.get("settings") == settings for row in positions)
            and identity["profile_sha256"] == wc.canonical_digest(profile), "mixed assemblies or settings")
    datum = positions[0]
    for position in positions:
        _check_position(position, profile)
        for name in ("ttl_mm", "rear_mm"):
            initial, value = _length(datum[name]), _length(position[name])
            if initial is not None and value is not None:
                moved = Decimal(str(position["shift_mm"])) - Decimal(str(datum["shift_mm"]))
                require(abs(value - initial - moved) <= Decimal("1e-12"), "positions do not share one axial datum")

    def loss(values: dict) -> float:
        row = index[values["sensor"]]
        if row["admissible"] != "PASS" or row["min_mtf"] is None:
            raise compensation.NotExact({"code": row.get("reason") or "NO_EXACT_READING"})
        return -row["min_mtf"]

    order = sorted(commands, key=lambda shift: (abs(shift), shift))
    optimum = locked_focus._grid(order, "sensor", loss)
    selected = None if "offsets" not in optimum else index[optimum["offsets"]["sensor"]]
    pending = [row for row in positions if row["admissible"] != "FAIL" and
               (row["admissible"] == "UNKNOWN" or row["min_mtf"] is None)]
    lower = selected["min_mtf"] if selected is not None else None
    upper = max(([lower] if lower is not None else []) +
                [1.0 if row["min_mtf"] is None else row["min_mtf"] for row in pending], default=None)
    outcomes = {r["outcome"] for r in positions}
    outcome = next(state for state in ("PASS", "NOT_ASSESSED", "UNKNOWN", "FAIL") if state in outcomes)
    state = "UNKNOWN" if pending else "INFEASIBLE" if selected is None else "KNOWN"
    reasons = sorted({p["reason"] for p in positions if p.get("reason")})
    report = {"schema": FOCUS, **identity, "n": n, "outcome": outcome, "optimum": state,
              "best_mtf_bounds": [lower, upper], "best_mtf": lower if state == "KNOWN" else None,
              "selected": _summary(selected) if selected is not None else None,
              "uncompensated": _summary(index[0]) if 0 in index else None,
              "reasons": reasons, "exclusions": exclusions(profile, positions),
              **({"shifts_mm": commands} if n is None else {}), **({"settings": settings} if settings is not None else {}),
              **unchecked(with_settings(profile, settings))}
    return {**report, "decision_sha256": wc.canonical_digest(report)}


def focus(assembly: dict, n: int | None, source: dict, measure: Callable, *, shifts_mm: list[float] | None = None,
          settings: dict | None = None, together: bool = False) -> dict:
    """Measure the actual geometry and imaging at each move. Keep every raw receipt for replay.

    ``measure`` takes one request and returns its receipt. With ``together`` it takes a list of requests that differ only
    in their sensor position, such as ``acquire.measure_positions``, and returns their receipts in the same order."""
    p = assembly["profile"]
    commands = moves(p, n, shifts_mm)
    positions = (evaluate_together(assembly, commands, source, measure, settings=settings) if together else
                 [evaluate(assembly, shift, source, measure, settings=settings) for shift in commands])
    return {**resolve(p, positions, n, shifts_mm=shifts_mm), "batch": assembly["batch"], "unit": assembly["unit"],
            "positions": positions}


def qualify(profile: dict, nominal: dict, units: list[dict], table: dict) -> dict:
    """Bound the pass count for this prescription only. This supplies gates, never a portfolio score.

    The caller chooses the batch. A yield claim needs draws that no design choice used, so a result on any other
    namespace than validation or sealed names it."""
    needs(profile, "a pass count", "min_passes")
    require(UNIT_LIMITS & profile.keys(), "a pass count needs at least one limit that every unit is judged on")
    verify_table(profile, table)
    require(nominal["sample_id"] == "nominal" and nominal["shift_mm"] == 0 and
            nominal["profile_sha256"] == wc.canonical_digest(profile), "expected an uncompensated nominal")
    _check_position(nominal, profile)
    require(len(units) == table["count"] and {u["sample_id"] for u in units} ==
            {sample_id(table, i) for i in range(table["count"])}, "need one complete paired batch")
    require(all(u["key"] == nominal["key"] and u["catalog"] == nominal["catalog"] and u["ordinals"] == nominal["ordinals"]
                and u["profile_sha256"] == nominal["profile_sha256"]
                and u["producer"] == nominal["producer"] and u.get("settings") == nominal.get("settings")
                and u["outcome"] in OUTCOMES for u in units)
            and all(u["n"] == units[0]["n"] and u.get("shifts_mm") == units[0].get("shifts_mm") for u in units), "different lens, catalog, ordinal map, producer, profile or focus setting")
    require(len({u["assembly_sha256"] for u in units}) == len(units), "reused assembly identity")
    for unit in units:
        summary = {k: v for k, v in unit.items() if k not in ("batch", "unit", "positions", "decision_sha256")}
        require(summary["schema"] == FOCUS and wc.canonical_digest(summary) == unit["decision_sha256"],
                "focus decision changed")
        if "positions" in unit:
            require(unit["batch"] == table and sample_id(table, unit["unit"]) == unit["sample_id"]
                    and resolve(profile, unit["positions"], unit["n"], shifts_mm=unit.get("shifts_mm"))["decision_sha256"] == unit["decision_sha256"],
                    "unit evidence differs from its focus decision")
    count = sum(u["outcome"] == "PASS" for u in units)
    unknown = sum(u["outcome"] == "UNKNOWN" for u in units)
    threshold = profile["min_passes"]
    decision = "PASS" if count >= threshold else ("FAIL" if count + unknown < threshold else "UNKNOWN")
    value, ttl = nominal["min_mtf"], _length(nominal["ttl_mm"])
    gates = {"base": nominal["outcome"]}
    if "target_min_mtf" in profile:
        gates["mtf"] = "UNKNOWN" if value is None else "PASS" if value >= profile["target_min_mtf"] else "FAIL"
    if "target_max_ttl_mm" in profile:
        gates["ttl"] = "UNKNOWN" if ttl is None else (
            "PASS" if ttl <= Decimal(str(profile["target_max_ttl_mm"])) else "FAIL")
    target = joint(gates)
    return {"key": nominal["key"], "catalog": nominal["catalog"], "producer": nominal["producer"],
            "profile_sha256": nominal["profile_sha256"],
            "batch_sha256": wc.canonical_digest(table), "n": units[0]["n"], "passed": count, "unknown": unknown,
            "count_bounds": [count, count + unknown], "count_gate": decision, "nominal_target": target,
            "joint": joint({"target": target, "count": decision}),
            **{k: units[0][k] for k in ("shifts_mm", "settings", "convergence", "sampling_qualification") if k in units[0]},
            **({"namespace": table["namespace"]} if table["namespace"] not in ("validation", "sealed") else {})}
