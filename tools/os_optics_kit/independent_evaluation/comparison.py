"""Check one sampling against another on the same designs: focus steps, field directions or pupil density.

Two conditions may be compared when they differ in nothing else. What must agree depends on what differs:

* focus steps: the decision of every unit, whether it has a usable position at all, and the best MTF of a stated share
  of them. Each side has its own best position, so a few may move more.
* field directions or pupil density: at every common sensor position of every unit, each common direction and the
  worst values over all directions. No share is excused here, and no requirement, MTF included, may change its answer
  at a position, also where the unit's own decision rests on another one.

In every case a reading without a usable position on either side must fail for the same reasons at each position both
sides tried.
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..study.pairing import paired_counts
from .contract import directions_of, draws, extremes, number, refuse, step_of
from .results import document
from .store import guard, load

COMPARISON = "os-optics-kit.independent-evaluation-comparison.v1"
#: Agreement of two conditions, unless the evaluator states another rule. ``fraction`` is for focus steps only.
POLICY = {"max_flips": 0, "fraction": 0.95, "mtf_tolerance": 0.005, "illumination_tolerance": 0.01}
#: Profile entries that choose the sampling. The first of a group must differ, the others may go with it.
_FIELDS = ("field_radii", "azimuths_deg")
_PUPIL = ("pupil_samples", "refinement", "sampling_qualification", "mtf_tolerance", "illumination_tolerance")


def _policy(value: dict | None) -> dict:
    if value is not None and not isinstance(value, dict):
        raise refuse("BAD_ARGUMENT", "a comparison policy is a JSON object")
    policy = {**POLICY, **(value or {})}
    good = (policy.keys() == POLICY.keys() and type(policy["max_flips"]) is int and policy["max_flips"] >= 0
            and all(number(policy[k]) and policy[k] >= 0 for k in policy) and 0 < policy["fraction"] <= 1)
    if not good:
        raise refuse("BAD_ARGUMENT", f"a comparison policy sets {sorted(POLICY)}")
    return policy


def varied(left: dict, right: dict) -> tuple[list[str], list[str]]:
    """What two conditions sample differently (FOCUS, FIELDS, PUPIL), and what else differs between them."""
    kinds, other = [], [k for k in ("task", "materials", "min_passes") if left[k] != right[k]]
    a, b = left["profile"], right["profile"]
    changed = {k for k in a.keys() | b.keys() if k not in a or k not in b or a[k] != b[k]}
    places = [directions_of(p) for p in (a, b)]
    if None not in places and set(places[0] or ()) != set(places[1] or ()):
        kinds.append("FIELDS")
        changed -= set(_FIELDS)
    if "pupil_samples" in changed:
        kinds.append("PUPIL")
        changed -= set(_PUPIL)
    other += [f"profile.{k}" for k in sorted(changed)]
    batches = [c["batch"] and (c["batch"]["namespace"], c["batch"]["count"], draws(c["batch"])) for c in (left, right)]
    if batches[0] != batches[1]:
        other.append("batch")
    travel = [c["compensation"] or {"half_stroke_um": None, "steps_per_side": None} for c in (left, right)]
    if travel[0]["half_stroke_um"] != travel[1]["half_stroke_um"]:
        other.append("compensation.half_stroke_um")
    elif travel[0] != travel[1]:
        kinds.append("FOCUS")
    return sorted(kinds), other


def _delta(a: float, b: float) -> Decimal:
    return abs(Decimal(str(a)) - Decimal(str(b)))


def _certainty(unit: dict) -> str:
    """Whether the unit's best MTF is settled, impossible to have, or open."""
    if unit["compensated"]:
        return unit["compensated"]["certainty"]
    if unit["status"] == "PHYSICAL_VETO":
        return "INFEASIBLE"
    return "KNOWN" if unit["status"] == "MEASURED" and unit["original"]["values"]["min_mtf"] is not None else "UNKNOWN"


def _at(reading: dict, travel: dict | None) -> dict:
    """The positions of a reading's grid by their share of the travel."""
    steps = travel["steps_per_side"] if travel else 1
    return {Fraction(step_of(p["shift_mm"], travel) or 0, steps): p for p in reading["grid"]["positions"]}


def _causes(pair: list[dict], travels: list[dict | None], differs: list[str], open_: list[str]) -> None:
    """Why both readings fail, at every position both tried. A veto without a grid fails everywhere for its reasons."""
    if any(row["grid"] is None and row["status"] != "PHYSICAL_VETO" for row in pair):
        open_.append("VETO_CAUSE_MISSING")
        return
    at = [None if row["grid"] is None else _at(row, travel) for row, travel in zip(pair, travels)]
    places = [side.keys() for side in at if side is not None]
    for place in set(places[0]).intersection(*places) if places else {Fraction(0)}:
        one, two = (set((side[place] if side else row)["reasons"]) for side, row in zip(at, pair))
        if one != two:
            differs.append("VETO_CAUSES")


class _Grids:
    """Every direction at every common position of two samplings, over all readings of one design."""

    def __init__(self, kinds: list[str], travels: list[dict | None], policy: dict) -> None:
        self.kinds, self.travels = kinds, travels
        self.limits = {"mtf": Decimal(str(policy["mtf_tolerance"])),
                       "relative_illumination": Decimal(str(policy["illumination_tolerance"]))}
        self.differs: set[str] = set()
        self.open: set[str] = set()
        self.largest = {"mtf": Decimal(0), "relative_illumination": Decimal(0), "distortion": Decimal(0)}
        self.positions = self.moved = 0

    def _value(self, name: str, a: float, b: float) -> None:
        gap = _delta(a, b)
        self.largest[name] = max(self.largest[name], gap)
        if name in self.limits and gap > self.limits[name]:
            self.differs.add("FIELD_" + name.upper())

    def add(self, pair: list[dict], *, unit: bool) -> None:
        if all(row["status"] == "PHYSICAL_VETO" for row in pair):
            return  # nothing was measured, and ``_causes`` compares the vetoes
        if any(row["grid"] is None for row in pair):
            self.open.add("GRID_MISSING")
            return
        places = [{(d["r"], d["azimuth_deg"]): i for i, d in enumerate(row["grid"]["directions"])} for row in pair]
        common = [(places[0][p], places[1][p]) for p in places[0] if p in places[1]]
        if not common:
            self.open.add("NO_COMMON_DIRECTION")
            return
        whole = len(common) == len(places[0]) == len(places[1])
        if any(pair[0]["grid"]["directions"][i]["axes"] != pair[1]["grid"]["directions"][j]["axes"] for i, j in common):
            self.open.add("AXES_DIFFER")
            return
        at = [_at(row, travel if unit else None) for row, travel in zip(pair, self.travels)]
        shared = at[0].keys() & at[1].keys()
        for place in shared:
            self._position([side[place] for side in at], common, whole, pair)

    def _position(self, two: list[dict], common: list[tuple[int, int]], whole: bool, pair: list[dict]) -> None:
        a, b = two
        if "UNKNOWN" in (a["outcome"], b["outcome"]):
            self.open.add("POSITIONS_UNRESOLVED")
        elif a["state"] != b["state"] or set(a["reasons"]) != set(b["reasons"]):  # a pass has no reasons
            self.differs.add("REQUIREMENTS")
        if not a["state"] == b["state"] == "MEASURED":
            return
        self.positions += 1
        if (a["pupil_samples"] == b["pupil_samples"]) == ("PUPIL" in self.kinds):
            self.open.add("PUPIL_NOT_AS_STATED")
        for i, j in common:
            for x, y in zip(a["mtf"][i], b["mtf"][j]):
                self._value("mtf", x, y)
        for name in ("relative_illumination", "distortion"):
            if a[name] is None or b[name] is None:
                self.open.add(name.upper() + "_MISSING")
                continue
            for i, j in common:
                self._value(name, a[name][i], b[name][j])
        if whole:
            return
        ends = [extremes(p) for p in two]
        for name, end in (("mtf", "min_mtf"), ("relative_illumination", "min_relative_illumination"),
                          ("distortion", "max_distortion")):
            if ends[0][end] is not None and ends[1][end] is not None:
                self._value(name, ends[0][end], ends[1][end])
        worst = []
        for p, row in zip(two, pair):
            i = min(range(len(p["mtf"])), key=lambda n: min(p["mtf"][n]))
            place = row["grid"]["directions"][i]
            worst.append((place["r"], place["azimuth_deg"]))
        self.moved += worst[0] != worst[1]

    def report(self) -> dict:
        return {"positions": self.positions, "worst_field_moved": self.moved,
                **{f"largest_{k}_difference": float(v) for k, v in self.largest.items()}}


def _nominal(a: dict | None, b: dict | None, policy: dict, differs: list[str], open_: list[str]) -> dict:
    found: dict[str, Any] = {}
    if a is None or b is None:
        open_.append("NOMINAL_MISSING")
        return found
    for name in ("outcome", "target"):
        if "UNKNOWN" in (a[name], b[name]):
            open_.append("NOMINAL_UNRESOLVED")
        elif a[name] != b[name]:
            differs.append("NOMINAL_" + name.upper())
    if not a["status"] == b["status"] == "MEASURED":
        if a["outcome"] == b["outcome"] == "FAIL":
            _causes([a, b], [None, None], differs, open_)
        return found
    for name, key in (("min_mtf", "mtf_tolerance"), ("min_relative_illumination", "illumination_tolerance")):
        one, two = a["original"]["values"][name], b["original"]["values"][name]
        if one is None or two is None:
            open_.append("NOMINAL_UNRESOLVED")
            continue
        delta = _delta(one, two)
        found[name] = float(delta)
        if delta > Decimal(str(policy[key])):
            differs.append("NOMINAL_" + name.upper())
    return found


def _units(sides: list[dict], rows: list[dict], shared: list[str], fraction: float, policy: dict, differs: list[str],
           open_: list[str]) -> dict:
    planned = [side["robust"]["counts"]["planned"] if side["robust"] else 0 for side in sides]
    if planned[0] != planned[1] or len(shared) != planned[0]:
        open_.append("UNITS_MISSING")
    counts = None
    flips = 0
    if shared:
        counts = paired_counts(*({s: side[s]["outcome"] for s in shared} for side in rows))
        flips = counts["gain"] + counts["loss"]
        if flips > policy["max_flips"]:
            differs.append("UNIT_FLIPS")
        if counts["unknown"]:
            open_.append("UNITS_UNRESOLVED")
    gaps, uncertain, infeasible, one_sided = {}, 0, 0, 0
    for sample in shared:
        both = [side[sample] for side in rows]
        states = [_certainty(unit) for unit in both]
        values = [(unit["compensated"] or unit["original"])["values"]["min_mtf"] for unit in both]
        if states == ["INFEASIBLE", "INFEASIBLE"]:
            infeasible += 1
            _causes(both, [side["compensation"] for side in sides], differs, open_)
        elif set(states) == {"INFEASIBLE", "KNOWN"}:  # one sampling found a usable position, the other proved none
            one_sided += both[0]["outcome"] == both[1]["outcome"]  # else it is a flip already
        elif states != ["KNOWN", "KNOWN"] or None in values:
            uncertain += 1
        else:
            gaps[sample] = _delta(*values)
    if one_sided and flips + one_sided > policy["max_flips"]:
        differs.append("UNIT_FEASIBILITY")
    within = sum(g <= Decimal(str(policy["mtf_tolerance"])) for g in gaps.values())
    if not gaps:
        open_.append("NO_COMPARABLE_READING")
    # Units still open could all agree. Only a shortfall that survives them is a difference.
    spare = max(planned) - len(shared) + uncertain
    if gaps and within + spare < Decimal(str(fraction)) * (len(gaps) + spare):
        differs.append("UNIT_MTF")
    if uncertain:
        open_.append("UNITS_UNRESOLVED")
    gates = [side["robust"]["gate"] if side["robust"] else "UNKNOWN" for side in sides]
    if "UNKNOWN" not in gates and gates[0] != gates[1]:
        differs.append("ROBUST_GATE")
    return {"paired": len(shared), "planned": planned, "decisions": counts, "comparable": len(gaps), "within": within,
            "infeasible": infeasible, "infeasible_on_one_side": one_sided, "unresolved": uncertain,
            "largest_mtf_difference": float(max(gaps.values())) if gaps else None, "gates": gates}


def _pair(sides: list[dict], kinds: list[str], other: list[str], policy: dict) -> dict:
    """Two conditions of one prescription. A difference is certain, agreement needs every pair resolved."""
    differs: list[str] = []
    open_ = [] if kinds and not other else ["CONDITIONS_NOT_COMPARABLE"]
    ends = [side["nominal"] for side in sides]
    report: dict = {"nominal": _nominal(ends[0], ends[1], policy, differs, open_), "units": None, "grid": None}
    rows = [{u["sample"]: u for u in side["units"] if u["sample"] is not None} for side in sides]
    shared = sorted(rows[0].keys() & rows[1].keys())
    for sample in shared:
        one, two = (side[sample]["assembly"] for side in rows)
        if one is not None and two is not None and one != two:
            raise refuse("PAIR_MISMATCH", "a shared sample names two assemblies", key=sides[0]["key"], sample=sample)
    if any(side["robust"] for side in sides):
        fraction = policy["fraction"] if kinds == ["FOCUS"] else 1
        report["units"] = _units(sides, rows, shared, fraction, policy, differs, open_)
    elif "min_mtf" not in report["nominal"]:
        open_.append("NO_COMPARABLE_READING")
    if {"FIELDS", "PUPIL"} & set(kinds):
        grids = _Grids(kinds, [side["compensation"] for side in sides], policy)
        if None not in ends:
            grids.add(ends, unit=False)
        for sample in shared:
            grids.add([side[sample] for side in rows], unit=True)
        if not grids.positions:
            open_.append("NO_COMPARABLE_READING")
        differs += grids.differs
        open_ += grids.open
        report["grid"] = grids.report()
    state = "DIFFERS" if differs else "UNRESOLVED" if open_ else "AGREES"
    return {"state": state, "differs": sorted(set(differs)), "open": sorted(set(open_)), **report}


def compare(folder: str | Path, left: str, right: str, policy: dict | None = None) -> dict:
    """Pair every prescription measured under both conditions.

    ``AGREES`` needs two conditions that differ in their sampling only, equal nominal and yield decisions, no more
    decision flips than the policy allows, readings within the tolerances, and nothing unresolved. ``varied`` names
    the sampling that differs, ``not_comparable`` anything else that does.
    """
    folder = Path(folder)
    guard(folder)
    evaluation = load(folder)
    rule = _policy(policy)
    sides = [{e["key"]: e for e in evaluation["entries"] if e["condition"] == name} for name in (left, right)]
    keys = sorted(sides[0].keys() & sides[1].keys())
    if left == right or not keys:
        raise refuse("PAIR_MISMATCH", "name two conditions that share a prescription")
    conditions = evaluation["manifest"]["conditions"]
    kinds, other = varied(conditions[left], conditions[right])
    rows = {key: _pair([document(evaluation, folder, side[key], grid=True) for side in sides], kinds, other, rule)
            for key in keys}
    states = {row["state"] for row in rows.values()}
    state = "DIFFERS" if "DIFFERS" in states else "UNRESOLVED" if "UNRESOLVED" in states else "AGREES"
    return {"schema": COMPARISON, "state": state, "left": left, "right": right, "varied": kinds,
            "not_comparable": other, "policy": rule, "synthetic": evaluation["manifest"]["producer"]["kind"] == "synthetic",
            "unpaired": len(sides[0].keys() ^ sides[1].keys()), "prescriptions": rows}
