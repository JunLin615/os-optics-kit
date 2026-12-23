"""The input manifest and the readings of an independent evaluation, checked before anything uses them.

A manifest (``MANIFEST``) is written by the evaluator and holds nothing about the search::

    {"schema": "os-optics-kit.independent-evaluation.v1",
     "software": {"engine_version", "engine_build_id", "kit_version", "kit_source_sha256"},
     "producer": {"kind": "engine" | "synthetic", "name", "revision", "wheel_sha256"},
     "keys": "PHYSICAL" | "OPAQUE",
     "conditions": {ID: {"task": {"id", "revision"}, "profile": {...}, "materials": {"version", "sha256"} | null,
                         "batch": {"namespace", "count", "table": {...}} | null,
                         "compensation": {"half_stroke_um", "steps_per_side"} | null, "min_passes": N | null}},
     "queue": [{"key": KEY, "condition": ID}]}

A reader (``Reader``) returns one reading for the nominal prescription and one per unit of the batch. ``check_reading``
refuses a reading that claims more than its status supports: only ``MEASURED`` can pass, only ``MEASURED`` and
``PHYSICAL_VETO`` can fail, and everything else is ``UNKNOWN`` with a reason. Its ``grid`` holds the value in every
direction at every sensor position, which a check of the field or pupil sampling needs::

    {"directions": [{"field", "r", "azimuth_deg", "axes": [A, B]}],
     "positions": [{"shift_mm", "state": "MEASURED" | "VETOED" | "UNKNOWN", "outcome", "reasons", "pupil_samples",
                    "mtf": [[A, B]], "relative_illumination": [...], "distortion": [...]}]}
"""

from __future__ import annotations

from decimal import Decimal
import math
import re
from typing import Any, Mapping, Protocol

from .. import workflow_common as wc
from ..study.requests import valid_sample_id

MANIFEST = "os-optics-kit.independent-evaluation.v1"
READING = "os-optics-kit.independent-evaluation-reading.v1"
RESULT = "os-optics-kit.independent-evaluation-result.v1"

OUTCOMES = ("PASS", "FAIL", "UNKNOWN")
STATUS = ("MEASURED", "PHYSICAL_VETO", "UNSUPPORTED", "UNKNOWN", "EXECUTION_ERROR")
CERTAINTY = ("KNOWN", "UNKNOWN", "INFEASIBLE")
POSITIONS = ("planned", "measured", "vetoed", "unknown", "unreached")
#: Reported physical values. A reader leaves out (or gives null for) what it did not measure.
VALUES = ("min_mtf", "ttl_mm", "rear_mm", "f_eff_mm", "paraxial_efl_mm", "f_number", "min_relative_illumination",
          "max_distortion")
SOFTWARE = ("engine_version", "engine_build_id", "kit_version", "kit_source_sha256")
NAMESPACES = ("development", "validation", "sealed")
#: Words of the study's own bookkeeping. A field, condition or key named with one was joined to the search.
FOREIGN = frozenset(("arm", "arms", "history", "membership", "memberships", "rank", "ranking", "ranks", "run", "runs",
                     "score", "scores", "snapshot", "snapshots", "submission", "submissions", "submitted", "team",
                     "teams", "trial", "trials"))
HEX64 = re.compile(r"[0-9a-f]{64}")
CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")


class Reader(Protocol):
    """What measures. ``producer`` states its origin and must equal the manifest's.

    A reader that measures nothing must state ``synthetic``. The queue cannot check that statement.
    ``configuration`` states as JSON every setting that can change a reading, or ``{}`` when there is none. Its digest
    is part of the evaluation. Leave out counters and caches.
    """

    producer: Mapping[str, Any]
    configuration: Mapping[str, Any]

    def identify(self, project: dict, condition: dict) -> dict:
        """``{"prescription", "method", "physical_key", "project_hash", "engine_input_hash", "materials_checked"}``.

        Projects with one ``prescription`` digest share a measurement, so they must agree in all that decides it.
        """

    def nominal(self, project: dict, condition: dict) -> dict:
        """The reading of the prescription as designed, its sensor fixed."""

    def unit(self, project: dict, condition: dict, index: int) -> dict:
        """The reading of one unit of the condition's batch (zero-based)."""


def refuse(code: str, message: str, **details: Any) -> wc.WorkflowError:
    return wc.WorkflowError(code, message, **details)


def _need(test: Any, message: str, **details: Any) -> None:
    if not test:
        raise refuse("EVALUATION_INVALID", message, **details)


def number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _exact(value: Any, keys: tuple[str, ...], where: str) -> dict:
    _need(isinstance(value, dict), f"{where} must be an object")
    _need(value.keys() == set(keys), f"{where} has missing or unknown fields",
          missing=sorted(set(keys) - value.keys()), unknown=sorted(str(k) for k in value.keys() - set(keys)))
    return value


def _label(value: Any, where: str) -> None:
    _need(isinstance(value, str) and LABEL.fullmatch(value), f"{where} must be a short ASCII label")


def _digest(value: Any, where: str) -> None:
    _need(isinstance(value, str) and HEX64.fullmatch(value), f"{where} must be 64 lowercase hex digits")


def foreign_word(name: str, words: frozenset[str] = FOREIGN) -> bool:
    """``runId``, ``ARMName``, ``run-03`` and ``trial_arm`` are foreign, ``samples`` and ``armature`` are not."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return any(word.rstrip("0123456789").lower() in words for word in re.split(r"[^A-Za-z0-9]+", spaced))


def check_json(value: Any, where: str, *, foreign: bool = False) -> None:
    """Plain finite JSON. ``foreign``: also refuse the study's bookkeeping names at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            _need(isinstance(key, str), f"{where} has a key that is no text")
            _need(not (foreign and foreign_word(key)), f"{where} carries study bookkeeping", field=key)
            check_json(item, where, foreign=foreign)
    elif isinstance(value, list):
        for item in value:
            check_json(item, where, foreign=foreign)
    else:
        _need(value is None or isinstance(value, (str, bool)) or number(value), f"{where} must be finite JSON")


def check_producer(value: Any) -> dict:
    p = _exact(value, ("kind", "name", "revision", "wheel_sha256"), "producer")
    _need(p["kind"] in ("engine", "synthetic"), "producer kind must be engine or synthetic")
    _label(p["name"], "producer name")
    _label(p["revision"], "producer revision")
    if p["kind"] == "engine":
        _need(re.fullmatch("[0-9a-f]{40}", p["revision"]), "an engine producer needs its full Git revision")
        _digest(p["wheel_sha256"], "producer wheel_sha256")
    else:
        _need(p["wheel_sha256"] is None, "a synthetic producer has no wheel")
    return p


def _condition(name: str, value: Any) -> None:
    where = f"condition {name}"
    c = _exact(value, ("task", "profile", "materials", "batch", "compensation", "min_passes"), where)
    task = _exact(c["task"], ("id", "revision"), f"{where} task")
    for key in task:
        _label(task[key], f"{where} task {key}")
    _need(isinstance(c["profile"], dict) and c["profile"], f"{where} needs a profile")
    if c["materials"] is not None:
        materials = _exact(c["materials"], ("version", "sha256"), f"{where} materials")
        _label(materials["version"], f"{where} materials version")
        _digest(materials["sha256"], f"{where} materials sha256")
    batch = c["batch"]
    if batch is not None:
        _exact(batch, ("namespace", "count", "table"), f"{where} batch")
        _need(batch["namespace"] in NAMESPACES, f"{where} batch namespace must be one of {list(NAMESPACES)}")
        _need(type(batch["count"]) is int and batch["count"] > 0, f"{where} batch needs a positive count")
        _need(isinstance(batch["table"], dict) and batch["table"], f"{where} batch needs its table")
    travel = c["compensation"]
    if travel is not None:
        _exact(travel, ("half_stroke_um", "steps_per_side"), f"{where} compensation")
        _need(batch is not None, f"{where} compensates no batch")
        _need(number(travel["half_stroke_um"]) and travel["half_stroke_um"] > 0
              and type(travel["steps_per_side"]) is int and travel["steps_per_side"] > 0,
              f"{where} compensation needs a positive travel and step count")
    least = c["min_passes"]
    _need(least is None or batch is not None and type(least) is int and 0 < least <= batch["count"],
          f"{where} min_passes must lie within the batch")
    check_json(c, where, foreign=True)


def draws(batch: dict) -> str:
    """The table without its role, size and measuring profile: equal in two namespaces, one batch is used twice."""
    role = ("namespace", "count", "commitment_sha256", "profile_sha256")
    table = {k: v for k, v in batch["table"].items() if k not in role}
    return wc.canonical_digest(table)


def check_manifest(value: Any) -> dict:
    """The manifest, unchanged, or ``EVALUATION_INVALID``."""
    m = _exact(value, ("schema", "software", "producer", "keys", "conditions", "queue"), "the manifest")
    _need(m["schema"] == MANIFEST, "unknown manifest version", schema=str(m["schema"]))
    producer = check_producer(m["producer"])
    versions = _exact(m["software"], SOFTWARE, "software")
    for key, item in versions.items():
        _need(item is None or isinstance(item, str) and LABEL.fullmatch(item),
              f"software {key} must be a label or null")
        _need(item is not None or producer["kind"] == "synthetic", f"an engine producer needs software {key}")
    _need(m["keys"] in ("PHYSICAL", "OPAQUE"), "keys must be PHYSICAL or OPAQUE")
    conditions = m["conditions"]
    _need(isinstance(conditions, dict) and conditions, "at least one condition is required")
    used: dict[tuple[str, str], str] = {}
    for name, condition in conditions.items():
        _need(valid_sample_id(name) and not foreign_word(name), "a condition id is a short neutral lower-case name",
              condition=name)
        _condition(name, condition)
        if condition["batch"]:
            role = condition["batch"]["namespace"]
            batch = condition["task"]["id"], draws(condition["batch"])
            _need(used.setdefault(batch, role) == role, "one batch serves two namespaces", condition=name)
    _need(isinstance(m["queue"], list) and m["queue"], "the queue is empty")
    for row in m["queue"]:
        _exact(row, ("key", "condition"), "a queue row")
        _need(valid_sample_id(row["key"]) and not foreign_word(row["key"]),
              "a prescription key is an opaque lower-case name")
        _need(row["condition"] in conditions, "a queue row names an unknown condition", condition=str(row["condition"]))
    return m


# ------------------------------------------------------------------------------------------------- readings

class ReadingRefused(Exception):
    """A reading that contradicts itself or its condition. The step is recorded as an execution error."""


def _sound(test: Any, message: str) -> None:
    if not test:
        raise ReadingRefused(message)


def joint(*outcomes: str) -> str:
    """FAIL when one fails, PASS when all pass, else UNKNOWN."""
    return "FAIL" if "FAIL" in outcomes else "PASS" if outcomes and set(outcomes) == {"PASS"} else "UNKNOWN"


def directions_of(profile: dict) -> list[tuple] | None:
    """(r, azimuth) of every direction a profile asks for, the axis once, or None where it does not say so."""
    radii, azimuths = profile.get("field_radii"), profile.get("azimuths_deg")
    if not (isinstance(radii, list) and isinstance(azimuths, list) and all(number(v) for v in radii + azimuths)):
        return None
    return [(r, azimuth) for r in radii for azimuth in (azimuths if r else [0])]


def step_of(shift_mm: float, travel: dict | None) -> int | None:
    """The signed step of an allowed sensor position, or None. Decimal residuals far below one step are accepted.

    Compare positions by this number and never by their length in mm."""
    if travel is None:
        return 0 if abs(shift_mm) <= 1e-9 else None
    step = shift_mm * 1000 * travel["steps_per_side"] / travel["half_stroke_um"]
    near = round(step)
    return near if abs(step - near) <= 1e-6 and abs(near) <= travel["steps_per_side"] else None


def shift_of(step: int, travel: dict | None) -> float:
    """The one length in mm that is kept for a step, whatever residual the reader returned."""
    return float(Decimal(str(travel["half_stroke_um"])) / 1000 * step / travel["steps_per_side"]) if travel else 0.0


def _codes(value: Any) -> list[str]:
    _sound(isinstance(value, list) and all(isinstance(c, str) and CODE.fullmatch(c) for c in value),
           "reasons must be a list of codes")
    return sorted(set(value))


def _state(value: Any, *, compensated: dict | None = None) -> dict:
    """One sensor position: its outcome, values and worst reading. ``compensated``: the condition's travel."""
    keys = {"outcome", "values", "worst", "reasons"}
    if compensated:
        keys |= {"shift_mm", "certainty", "at_limit", "best_mtf_bounds"}
    _sound(isinstance(value, dict) and value.keys() == keys, "a position has missing or unknown fields")
    _sound(value["outcome"] in OUTCOMES, "unknown outcome")
    values = value["values"]
    _sound(isinstance(values, dict) and values.keys() <= set(VALUES)
           and all(v is None or number(v) for v in values.values()), "values must be known finite quantities")
    row: dict = {"outcome": value["outcome"], "values": {k: values.get(k) for k in VALUES},
                 "reasons": _codes(value["reasons"])}
    mtf = row["values"]["min_mtf"]
    _sound(mtf is None or 0 <= mtf <= 1, "MTF lies between 0 and 1")
    for name in ("min_relative_illumination", "max_distortion"):
        _sound(row["values"][name] is None or row["values"][name] >= 0, f"{name} cannot be negative")
    _sound(row["outcome"] != "PASS" or mtf is not None, "a pass needs a measured MTF")
    _sound(row["outcome"] == "PASS" or row["reasons"], "an outcome other than PASS needs a reason")
    worst = value["worst"]
    if worst is not None:
        _sound(isinstance(worst, dict) and worst.keys() == {"field", "r", "azimuth_deg", "axis"}
               and all(isinstance(worst[k], str) and LABEL.fullmatch(worst[k]) for k in ("field", "axis"))
               and number(worst["r"]) and number(worst["azimuth_deg"]), "the worst reading needs its field and axis")
    row["worst"] = worst
    if compensated:
        shift, certainty = value["shift_mm"], value["certainty"]
        _sound(certainty in CERTAINTY and type(value["at_limit"]) is bool, "unknown certainty")
        _sound(shift is None or number(shift), "the shift must be a number")
        if shift is not None:
            step = step_of(shift, compensated)
            _sound(step is not None, "the shift is not one of the allowed positions")
            assert step is not None
            _sound(value["at_limit"] == (abs(step) == compensated["steps_per_side"]), "wrong travel limit flag")
            shift = shift_of(step, compensated)
        _sound((shift is not None and mtf is not None) if certainty == "KNOWN" else
               (shift is None and row["outcome"] != "PASS") if certainty == "INFEASIBLE" else True,
               "the selected position and its certainty disagree")
        _sound(row["outcome"] != "PASS" or shift is not None, "a pass needs the position that passes")
        bounds = value["best_mtf_bounds"]
        _sound(isinstance(bounds, list) and len(bounds) == 2
               and all(b is None or number(b) and 0 <= b <= 1 for b in bounds)
               and (None in bounds or bounds[0] <= bounds[1]), "invalid MTF bounds")
        row.update(shift_mm=shift, certainty=certainty, at_limit=value["at_limit"], best_mtf_bounds=bounds)
    return row


def _numerical(value: Any) -> dict:
    keys = {"converged", "pupil_samples", "positions"}
    _sound(isinstance(value, dict) and value.keys() == keys, "numerical evidence has missing or unknown fields")
    _sound(value["converged"] is None or type(value["converged"]) is bool, "converged is true, false or null")
    levels, positions = value["pupil_samples"], value["positions"]
    _sound(isinstance(levels, list) and all(type(n) is int and n > 0 for n in levels), "invalid pupil samples")
    _sound(isinstance(positions, dict) and positions.keys() == set(POSITIONS)
           and all(type(n) is int and n >= 0 for n in positions.values())
           and positions["planned"] == sum(positions[k] for k in POSITIONS[1:]), "position counts do not add up")
    # A measured position is one whose grids agree. One that did not converge is unknown, and a veto needs no grid.
    _sound(value["converged"] is not False or positions["unknown"], "a position that did not converge is unknown")
    _sound(value["converged"] is None or len(set(levels)) > 1, "convergence compares two pupil densities")
    _sound(not positions["measured"] or levels, "a measured position needs its pupil sampling")
    _sound(not positions["measured"] or len(set(levels)) == 1 or value["converged"] is not None,
           "several pupil densities need their comparison")
    return {"converged": value["converged"], "pupil_samples": levels, "positions": dict(positions)}


def _list(value: Any, count: int, upper: float = math.inf) -> bool:
    return isinstance(value, list) and len(value) == count and all(number(v) and 0 <= v <= upper for v in value)


def _directions(value: Any, profile: dict) -> int:
    _sound(isinstance(value, list) and value and all(
        isinstance(d, dict) and d.keys() == {"field", "r", "azimuth_deg", "axes"} and isinstance(d["field"], str)
        and LABEL.fullmatch(d["field"]) and number(d["r"]) and number(d["azimuth_deg"]) and isinstance(d["axes"], list)
        and len(d["axes"]) == 2 and all(isinstance(a, str) and LABEL.fullmatch(a) for a in d["axes"])
        for d in value), "a direction needs its field, radius, azimuth and two axes")
    places = {(d["r"], d["azimuth_deg"]) for d in value}
    _sound(len(places) == len({d["field"] for d in value}) == len(value), "a direction is repeated")
    declared = directions_of(profile)
    _sound(declared is None or places == set(declared), "the grid does not hold the directions of the profile")
    return len(value)


def _position(value: Any, count: int, levels: list[int]) -> None:
    keys = {"shift_mm", "state", "outcome", "reasons", "pupil_samples", "mtf", "relative_illumination", "distortion"}
    _sound(isinstance(value, dict) and value.keys() == keys and number(value["shift_mm"]),
           "a grid position has missing or unknown fields")
    _sound(value["outcome"] in {"MEASURED": OUTCOMES, "VETOED": ("FAIL",), "UNKNOWN": ("UNKNOWN",)}.get(
        value["state"], ()), "the state of a position cannot establish its outcome")
    _sound(bool(_codes(value["reasons"])) != (value["outcome"] == "PASS"), "a position other than PASS needs a reason")
    if value["state"] == "MEASURED":
        _sound(value["pupil_samples"] in levels, "a measured position needs its pupil density")
        _sound(isinstance(value["mtf"], list) and len(value["mtf"]) == count
               and all(_list(pair, 2, 1) for pair in value["mtf"]), "a measured position needs both MTFs everywhere")
        _sound(all(value[k] is None or _list(value[k], count) for k in ("relative_illumination", "distortion")),
               "illumination and distortion are given for every direction or not at all")
    else:
        _sound(all(value[k] is None for k in ("pupil_samples", "mtf", "relative_illumination", "distortion")),
               "only a measured position has values")


def extremes(position: dict) -> dict:
    """The worst values over all directions of one measured position."""
    dim, bent = position["relative_illumination"], position["distortion"]
    return {"min_mtf": min(min(pair) for pair in position["mtf"]) if position["mtf"] else None,
            "min_relative_illumination": min(dim) if dim else None, "max_distortion": max(bent) if bent else None}


def _grid(value: Any, row: dict, condition: dict, travel: dict | None) -> dict | None:
    """Every direction at every position, equal to what the reading says about the positions it names."""
    if value is None:
        return None
    _sound(isinstance(value, dict) and value.keys() == {"directions", "positions"}
           and isinstance(value["positions"], list), "the grid has missing or unknown fields")
    count = _directions(value["directions"], condition["profile"])
    for position in value["positions"]:
        _position(position, count, row["numerical"]["pupil_samples"])
    side = travel["steps_per_side"] if travel else 0
    steps = [step_of(p["shift_mm"], travel) for p in value["positions"]]
    _sound(len(steps) == 2 * side + 1 and set(steps) == set(range(-side, side + 1)),
           "the grid needs every allowed position once")
    at = {step: {**p, "shift_mm": shift_of(step or 0, travel)} for step, p in zip(steps, value["positions"])}
    states = [p["state"] for p in value["positions"]]
    held = row["numerical"]["positions"]
    _sound([states.count(s) for s in ("MEASURED", "VETOED", "UNKNOWN")]
           == [held[k] for k in ("measured", "vetoed", "unknown")], "the grid and the position counts differ")
    _sound(at[0]["outcome"] == row["original"]["outcome"], "the grid and the original position differ")
    named = [(row["original"], at[0])]
    if travel and row["compensated"]["shift_mm"] is not None:
        named.append((row["compensated"], at[step_of(row["compensated"]["shift_mm"], travel)]))
    for state, position in named:
        for name, worst in extremes(position).items():
            stated = state["values"][name]
            _sound(stated == worst or name != "min_mtf" and None in (stated, worst),
                   f"the grid and the reading differ in {name}")
    judged, position = named[-1]
    _sound(judged["outcome"] != "PASS" or position["outcome"] == "PASS", "a pass at a position the grid does not pass")
    return {**value, "positions": list(at.values())}


def _travel(row: dict, travel: dict) -> None:
    """The decision and the optimum against every position the reading states: its grid, or else the original one."""
    first, best, held = row["original"], row["compensated"], row["numerical"]["positions"]
    stated = [(first["outcome"], first["values"]["min_mtf"])] if row["grid"] is None else [
        (p["outcome"], extremes(p)["min_mtf"]) for p in row["grid"]["positions"]]
    outcomes = {outcome for outcome, _ in stated}
    _sound(row["outcome"] != "FAIL" or outcomes == {"FAIL"}, "a failure although a position passes or is undecided")
    step = None if best["shift_mm"] is None else step_of(best["shift_mm"], travel)
    if step == 0:
        _sound(best["outcome"] != "PASS" or first["outcome"] == "PASS", "a pass unmoved, where the original does not")
        _sound(all(None in (first["values"][k], best["values"][k]) or first["values"][k] == best["values"][k]
                   for k in VALUES), "two readings of the original position")
    elif step is not None and best["values"]["min_mtf"] is not None and best["outcome"] != "UNKNOWN":
        # The moved position is a measured one. The counts must hold the original position beside it.
        room = held["measured"] - 1
        if first["outcome"] == "UNKNOWN":
            room += held["unknown"] + held["unreached"]
        elif first["values"]["min_mtf"] is None:
            room += held["vetoed"]
        _sound(held["measured"] and room > 0, "the position counts do not hold both positions of the reading")
    if best["certainty"] == "INFEASIBLE":
        _sound(outcomes == {"FAIL"}, "no usable position, although one passes or is undecided")
    elif best["certainty"] == "KNOWN":
        _sound("UNKNOWN" not in outcomes, "a settled optimum needs every position decided")
        _sound(all(outcome != "PASS" or mtf <= best["values"]["min_mtf"] for outcome, mtf in stated),
               "a position that passes is better than the settled optimum")


def too_long(profile: dict, values: dict) -> bool:
    """The track length alone rules the target out. It needs no imaging."""
    limit, ttl = profile.get("target_max_ttl_mm"), values.get("ttl_mm")
    return number(limit) and ttl is not None and Decimal(str(ttl)) > Decimal(str(limit))


def check_reading(value: Any, condition: dict, *, unit: bool) -> dict:
    """The reading without its private ``detail`` and ``evidence``, or ``ReadingRefused``."""
    keys = {"status", "outcome", "sample", "assembly", "original", "numerical", "reasons", "detail", "evidence", "grid"}
    keys.add("compensated" if unit else "target")
    _sound(isinstance(value, dict) and value.keys() == keys, "a reading has missing or unknown fields")
    status, outcome = value["status"], value["outcome"]
    _sound(status in STATUS and outcome in OUTCOMES, "unknown status or outcome")
    _sound(value["detail"] is None or isinstance(value["detail"], str), "detail must be text")
    _sound(value["evidence"] is None or isinstance(value["evidence"], dict), "evidence must be an object")
    for name in ("sample", "assembly"):
        _sound(value[name] is None or isinstance(value[name], str) and HEX64.fullmatch(value[name]),
               f"{name} must be a SHA-256")
    row: dict = {"status": status, "outcome": outcome, "reasons": _codes(value["reasons"]), "sample": value["sample"],
                 "assembly": value["assembly"], "original": _state(value["original"]),
                 "numerical": _numerical(value["numerical"])}
    counts, declared = row["numerical"]["positions"], condition["profile"].get("pupil_samples")
    _sound(not isinstance(declared, list) or all(n in declared for n in row["numerical"]["pupil_samples"]),
           "the profile does not hold this pupil density")
    undecided = counts["unknown"] + counts["unreached"]
    _sound(outcome != "FAIL" or not undecided, "a failure needs every position decided")
    _sound(status != "PHYSICAL_VETO" or counts["vetoed"] == counts["planned"], "a veto must cover every position")
    _sound(status != "MEASURED" or counts["measured"], "a measurement needs a measured position")
    _sound(row["original"]["outcome"] == "UNKNOWN" or counts["measured"] + counts["vetoed"],
           "nothing was measured that could decide the original position")
    allowed = {"MEASURED": OUTCOMES, "PHYSICAL_VETO": ("FAIL",)}.get(status, ("UNKNOWN",))
    _sound(outcome in allowed, f"{status} cannot establish {outcome}")
    _sound(outcome == "PASS" or row["reasons"], "an outcome other than PASS needs a reason")
    _sound(status != "MEASURED" or row["assembly"] is not None, "a measurement needs its assembly")
    _sound((status == "MEASURED") == (counts["measured"] > 0) or outcome == "UNKNOWN",
           "a decided reading must agree with its measured positions")
    judged = row["original"]
    travel = condition["compensation"] if unit else None
    if unit:
        _sound(outcome == "UNKNOWN" or row["sample"] is not None and row["assembly"] is not None,
               "a decided unit needs its sample and its assembly")
        _sound((value["compensated"] is None) == (travel is None), "the reading ignores the compensation condition")
        row["compensated"] = _state(value["compensated"], compensated=travel) if travel else None
        judged = row["compensated"] or judged
        if travel and judged["certainty"] != "UNKNOWN":
            _sound(not undecided, "a settled optimum needs every position decided")
            _sound(judged["certainty"] == "INFEASIBLE" or status == "MEASURED", "a settled optimum needs a measurement")
        _sound(row["sample"] is not None or status != "MEASURED", "a measured unit needs its sample")
        _sound(counts["planned"] == (2 * travel["steps_per_side"] + 1 if travel else 1), "wrong number of positions")
        _sound(not (travel and row["original"]["outcome"] == "PASS") or outcome == "PASS",
               "a unit that passes unmoved passes with travel")
    else:
        target = value["target"]
        _sound(target in OUTCOMES, "the nominal reading needs a target outcome")
        long = too_long(condition["profile"], row["original"]["values"])
        _sound(target == "FAIL" if long else target == "UNKNOWN" or status in ("MEASURED", "PHYSICAL_VETO"),
               "without a measurement only an excessive track length decides the target")
        _sound(target != "PASS" or outcome == "PASS", "the target includes the base requirements")
        _sound(target == "FAIL" or outcome != "FAIL", "a failed prescription misses its target")
        _sound(counts["planned"] == 1, "the nominal sensor is fixed")
        row["target"] = target
    _sound(judged["outcome"] == outcome, "the outcome differs from the judged position")
    row["grid"] = _grid(value["grid"], row, condition, travel)
    if travel:
        _travel(row, travel)
    return row


def blank(status: str, reasons: list[str], condition: dict, *, unit: bool, detail: str | None = None,
          sample: str | None = None, assembly: str | None = None, values: dict | None = None,
          evidence: dict | None = None, reached: bool = False) -> dict:
    """A reading without a measurement: a veto (``PHYSICAL_VETO``, FAIL) or an honest UNKNOWN.

    ``reached``: every position was tried and none gave an answer. Otherwise none was tried."""
    outcome = "FAIL" if status == "PHYSICAL_VETO" else "UNKNOWN"
    travel = condition["compensation"] if unit else None
    planned = 2 * travel["steps_per_side"] + 1 if travel else 1
    state = {"outcome": outcome, "values": values or {}, "worst": None, "reasons": reasons}
    veto = planned if outcome == "FAIL" else 0
    row: dict = {"status": status, "outcome": outcome, "reasons": reasons, "sample": sample, "assembly": assembly,
                 "original": state, "detail": detail, "evidence": evidence,
                 "numerical": {"converged": None, "pupil_samples": [], "positions": {
                     "planned": planned, "measured": 0, "vetoed": veto, "unknown": planned - veto if reached else 0,
                     "unreached": 0 if reached else planned - veto}}, "grid": None}
    if not unit:
        return {**row, "target": "FAIL" if too_long(condition["profile"], values or {}) else outcome}
    moved = {**state, "values": {}, "shift_mm": None, "certainty": "INFEASIBLE" if veto else "UNKNOWN",
             "at_limit": False, "best_mtf_bounds": [None, None if veto else 1.0]}
    return {**row, "compensated": moved if travel else None}
