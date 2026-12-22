"""Per-piece exchange tables from verified, already evaluated physical samples."""

from __future__ import annotations

import csv
import io
import math
from pathlib import Path

from . import tolerance_binds as tb, workflow_common as wc
from .study.holdout import verify_commitment
from .study.tolerance_results import read_results

FILES = ("pieces.csv", "perturbations.csv", "measurements.csv")
WIZARD = ("wizard_average", "wizard_unit", "wizard_criterion", "wizard_outcome")
MEASUREMENTS = ("sample_id", "physical_sha256", "stage", "condition", "distance_mm", "focus_mm",
                "target", "observation_id", "source_id", "wavelength_nm", "field", "azimuth_deg", "direction",
                "frequency_lp_mm", "unit", "value", "value_kind",
                "minimum", "maximum", "assessment", "operator", "threshold", "use", "margin", "outcome", "reason")


def _wizard_trials(path, pieces):
    """A trial number alone is insufficient. Require evidence of the same piece and the same design."""
    raw = Path(path).read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    headers = reader.fieldnames or []
    required = {"sample_id", "physical_sha256", "request_hash", *WIZARD}
    indices = {"index_0", "index_1"}.intersection(headers)
    if not required.issubset(headers) or not indices or len(headers) != len(set(headers)):
        raise wc.WorkflowError("TRIAL_INVALID", f"expected unique columns {sorted(required)} and index_0 or index_1")
    trials = {}
    for row in reader:
        sid = row["sample_id"]
        identity = pieces.get(sid, {}).get("identity", {})
        if (sid in trials or sid not in pieces or None in row or None in row.values()
                or any(row[k] != str(identity[k]) for k in ("physical_sha256", "request_hash", *indices))
                or ("record_sha256" in row and row["record_sha256"] != identity.get("record_sha256"))):
            raise wc.WorkflowError("TRIAL_INVALID", f"{sid}: unknown, repeated or mismatched trial identity")
        try:
            average = float(row["wizard_average"])
        except ValueError:
            average = math.nan
        if (not math.isfinite(average) or not row["wizard_unit"].strip() or not row["wizard_criterion"].strip()
                or row["wizard_outcome"] not in ("PASS", "FAIL", "UNKNOWN")):
            raise wc.WorkflowError("TRIAL_INVALID", f"{sid}: invalid wizard value, unit, criterion or outcome")
        trials[sid] = {key: row[key] for key in WIZARD}
    return trials, wc.sha256_bytes(raw)


def _coordinates(project, parameter, binding):
    """The pose in the request is the realized pose before any compensator move."""
    if project is None or not binding:
        return None, None
    # A simultaneous tilt may have moved the local axes away from the nominal edit's frame.
    pose = tb.physical_mapping({"name": parameter["name"], "binds": binding}, project)["pose"]
    surface_index = None
    if binding.get("surface") is not None:
        element = next((c for c in project.get("components", []) if c["instance_id"] == binding["element"]), None)
        surfaces = (tb.model_of(project, element) or {}).get("surfaces", [])
        surface_index = next((i for i in range(len(surfaces))
                              if tb.surface_label(surfaces, i) == binding["surface"]), None)
    return pose, surface_index


def _perturbations(piece, groups, parameters):
    draw, record = piece["draw"], piece["record"]
    for group in groups:
        gid = group["id"]
        for channel, names in group["channels"].items():
            for name in names:
                mapping = group["mapping"][name]
                binding = mapping["binds"]
                pose, surface = _coordinates(piece["project"], parameters[name], binding)
                yield {"sample_id": draw["sample_id"], "physical_sha256": draw["physical_sha256"],
                       "group": gid, "kind": group["kind"], "channel": channel, "parameter": name,
                       "standard": draw["standard"][gid][channel], "offset": draw["offsets"][name],
                       "limit": group["limit"], "amplitude": draw["amplitudes"][gid], "unit": group["unit"],
                       "nominal": parameters[name]["nominal"], "value": record["parameters"][name]["value"],
                       **{key: (binding or {}).get(key) for key in tb.BIND_KEYS},
                       "surface_index_0": surface, "surface_index_1": None if surface is None else surface + 1,
                       "nominal_pose": mapping["pose"], "as_built_pose": pose, "ops_sha256": mapping["ops_sha256"],
                       "external_frame": mapping["external_frame"]}


def _measurements(piece):
    identity = {key: piece["identity"][key] for key in ("sample_id", "physical_sha256")}
    record = piece["record"]
    final = (record.get("compensation") or {}).get("compensated") or {}
    targets = {t["target_id"]: t for t in (piece["project"] or {}).get("targets", [])}
    for stage, source in (("as_built", record), ("compensated", final)):
        for t in source.get("targets") or []:
            target = targets.get(t["id"], {})
            yield {**identity, "stage": stage, "target": t["id"], "value": t.get("value"), "unit": t.get("unit"),
                   "observation_id": target.get("observation_id"), "wavelength_nm": target.get("wavelength_nm"),
                   "value_kind": wc.target_value_use(t)["kind"], "assessment": t.get("assessment"),
                   **wc.target_bounds(t)}
    for condition in piece["conditions"]:
        for component in condition["components"]:
            scope = component.get("mtf") or targets.get(component["target"], {})
            yield {**component, **identity, "stage": "locked_focus", "condition": condition["name"],
                   "observation_id": scope.get("observation", scope.get("observation_id")),
                   "source_id": scope.get("source_id"), "wavelength_nm": scope.get("wavelength_nm"),
                   "distance_mm": condition["distance_mm"], "focus_mm": condition["focus_mm"]}


def tables(tolerance, args):
    """Prepare every row and validate the optional external trial table before touching the output directory."""
    result = read_results(tolerance["dir"], summary=tolerance["summary"], keep_details=True)
    seal = verify_commitment([result], args.commitment, args.commitment_sha256)
    pieces, physical = result["pieces"], result["physical"]
    trials, digest = _wizard_trials(args.wizard_trials, pieces) if args.wizard_trials else ({}, None)
    parameters = {p["name"]: p for p in tolerance["study"]["normalized"]["parameters"]}
    rows, offsets, readings = [], [], []
    for sid, piece in pieces.items():
        block = piece["record"].get("compensation") or {}
        commands = {c["name"]: c["focus_mm"] for c in piece["conditions"]}
        rows.append({**piece["identity"], "standard_sha256": piece["draw"]["standard_sha256"],
                     "seed": physical["seed"], "cohort": physical["cohort"], "project_sha256": result["project_sha256"],
                     **piece["decisions"], "error_code": (piece["record"].get("error") or {}).get("code"),
                     "compensation_state": block.get("state"), "compensation_error": (block.get("reason") or {}).get("code"),
                     "focus_mm": commands or None, "compensators": block.get("compensators"),
                     **{key: trials.get(sid, {}).get(key) for key in WIZARD}})
        offsets.extend(_perturbations(piece, physical["groups"], parameters))
        readings.extend(_measurements(piece))
    metadata = {"files": list(FILES), "count": len(rows), "decision": result["decision"],
                "commitment_sha256": seal, "input_sha256": physical["input_sha256"],
                "samples_csv_sha256": physical["samples_csv_sha256"], "cohort": physical["cohort"],
                "wizard_trials_sha256": digest, "wizard_trials": len(trials),
                "wizard_average": "externally supplied only, excluded from optical and joint decisions",
                "pose": "position_mm and quaternion_wxyz in design coordinates, surface_vertex_z_mm in the element frame"}
    return metadata, {FILES[0]: (rows, list(rows[0])), FILES[1]: (offsets, list(offsets[0])),
                      FILES[2]: (readings, MEASUREMENTS)}
