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
``PHYSICAL_VETO`` can fail, and everything else is ``UNKNOWN`` with a reason.
"""

from __future__ import annotations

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

    A reader that measures nothing must state ``synthetic``. The queue cannot check that statement. An object with
    settings of its own can state them as JSON in ``configuration``. Their digest is then part of the evaluation.
    """

    producer: Mapping[str, Any]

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


def foreign_word(name: str) -> bool:
    """``runId``, ``run-03`` and ``trial_arm`` are foreign, ``samples`` and ``armature`` are not."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return any(word.rstrip("0123456789").lower() in FOREIGN for word in re.split(r"[^A-Za-z0-9]+", spaced))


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


def _draws(batch: dict) -> str:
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
            draws = condition["task"]["id"], _draws(condition["batch"])
            _need(used.setdefault(draws, role) == role, "one batch serves two namespaces", condition=name)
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
            step = shift * 1000 * compensated["steps_per_side"] / compensated["half_stroke_um"]
            _sound(abs(step - round(step)) <= 1e-6 and abs(round(step)) <= compensated["steps_per_side"],
                   "the shift is not one of the allowed positions")
            _sound(value["at_limit"] == (abs(round(step)) == compensated["steps_per_side"]), "wrong travel limit flag")
        _sound((shift is not None and mtf is not None) if certainty == "KNOWN" else
               (shift is None and row["outcome"] != "PASS") if certainty == "INFEASIBLE" else True,
               "the selected position and its certainty disagree")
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
    names = {"planned", "measured", "vetoed", "unknown"}
    _sound(isinstance(positions, dict) and positions.keys() == names
           and all(type(n) is int and n >= 0 for n in positions.values())
           and positions["planned"] == sum(positions[k] for k in names - {"planned"}), "position counts do not add up")
    # A measured position is one whose grids agree. One that did not converge is unknown, and a veto needs no grid.
    _sound(value["converged"] is not False or positions["unknown"], "a position that did not converge is unknown")
    _sound(value["converged"] is None or len(set(levels)) > 1, "convergence compares two pupil densities")
    _sound(not positions["measured"] or levels, "a measured position needs its pupil sampling")
    _sound(not positions["measured"] or len(set(levels)) == 1 or value["converged"] is not None,
           "several pupil densities need their comparison")
    return {"converged": value["converged"], "pupil_samples": levels, "positions": dict(positions)}


def check_reading(value: Any, condition: dict, *, unit: bool) -> dict:
    """The reading without its private ``detail`` and ``evidence``, or ``ReadingRefused``."""
    keys = {"status", "outcome", "sample", "assembly", "original", "numerical", "reasons", "detail", "evidence"}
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
    counts = row["numerical"]["positions"]
    _sound(outcome != "FAIL" or not counts["unknown"], "a failure needs every position decided")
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
    if unit:
        travel = condition["compensation"]
        _sound((value["compensated"] is None) == (travel is None), "the reading ignores the compensation condition")
        row["compensated"] = _state(value["compensated"], compensated=travel) if travel else None
        judged = row["compensated"] or judged
        if travel and judged["certainty"] != "UNKNOWN":
            _sound(not counts["unknown"], "a settled optimum needs every position decided")
            _sound(judged["certainty"] == "INFEASIBLE" or status == "MEASURED", "a settled optimum needs a measurement")
        _sound(row["sample"] is not None or status != "MEASURED", "a measured unit needs its sample")
        _sound(counts["planned"] == (2 * travel["steps_per_side"] + 1 if travel else 1), "wrong number of positions")
        _sound(not (travel and row["original"]["outcome"] == "PASS") or outcome == "PASS",
               "a unit that passes unmoved passes with travel")
    else:
        target = value["target"]
        _sound(target in OUTCOMES, "the nominal reading needs a target outcome")
        _sound(target == "UNKNOWN" or status in ("MEASURED", "PHYSICAL_VETO"),
               "without a measurement the target is unknown")
        _sound(target != "PASS" or outcome == "PASS", "the target includes the base requirements")
        _sound(target == "FAIL" or outcome != "FAIL", "a failed prescription misses its target")
        _sound(counts["planned"] == 1, "the nominal sensor is fixed")
        row["target"] = target
    _sound(judged["outcome"] == outcome, "the outcome differs from the judged position")
    return row


def blank(status: str, reasons: list[str], condition: dict, *, unit: bool, detail: str | None = None,
          sample: str | None = None, assembly: str | None = None, values: dict | None = None,
          evidence: dict | None = None) -> dict:
    """A reading without a measurement: a veto (``PHYSICAL_VETO``, FAIL) or an honest UNKNOWN."""
    outcome = "FAIL" if status == "PHYSICAL_VETO" else "UNKNOWN"
    travel = condition["compensation"] if unit else None
    planned = 2 * travel["steps_per_side"] + 1 if travel else 1
    state = {"outcome": outcome, "values": values or {}, "worst": None, "reasons": reasons}
    veto = planned if outcome == "FAIL" else 0
    row: dict = {"status": status, "outcome": outcome, "reasons": reasons, "sample": sample, "assembly": assembly,
                 "original": state, "detail": detail, "evidence": evidence,
                 "numerical": {"converged": None, "pupil_samples": [], "positions": {
                     "planned": planned, "measured": 0, "vetoed": veto, "unknown": planned - veto}}}
    if not unit:
        return {**row, "target": outcome}
    moved = {**state, "values": {}, "shift_mm": None, "certainty": "INFEASIBLE" if veto else "UNKNOWN",
             "at_limit": False, "best_mtf_bounds": [None, None if veto else 1.0]}
    return {**row, "compensated": moved if travel else None}
