"""Bridge Engine evaluations, verified runs and portable, partial observation evidence.

The evidence file is a projection of completed work. It is neither a Project nor a Validation run.
Power columns are authoritative even when the optional event recorder ran out of room.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import hashlib
import json
from pathlib import Path
from typing import Any

from .. import geometry3d as geo
from ..workflow_common import read_json, write_text_atomic

SCHEMA = "os-optics-kit.observation-evidence/1"
COLUMNS = ("sample_index", "u_mm", "v_mm", "direction_u", "direction_v", "direction_n", "power_W", "counted")


def compact(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    """Stable content identity for JSON inputs, independent of key order and indentation."""
    return hashlib.sha256(compact(value).encode()).hexdigest()


def physics_key(project):
    """The requested readings and ledger evaluate no target. A changed test threshold does not move a ray."""
    return digest({key: value for key, value in project.items() if key != "targets"})


def _read(value):
    return value if isinstance(value, dict) else read_json(value)


def load_evidence(value):
    data = _read(value)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError(f"expected {SCHEMA}")
    if data.get("digest") != digest({k: v for k, v in data.items() if k != "digest"}):
        raise ValueError("observation evidence checksum mismatch")
    return data


def save_evidence(path, evidence, *, limits=None):
    """Atomic partial save. Never calls Engine.run, write_run or extend."""
    content = compact(load_evidence(evidence)) + "\n"
    size = len(content.encode())
    if limits is not None:
        limits.before_save(size)
    write_text_atomic(path, content)
    if limits is not None:
        limits.cost["storage_bytes"] += size
    return size


class ObservationCache:
    """Optional, process-local cache of the last physical input. No writes or shared mutable result objects.

    Use one per serial worker. To share observations on disk, pass a directory instead. A byte cap
    affects retention only. It never removes, hides or truncates any of the caller's measurements.
    """

    def __init__(self, max_bytes=None):
        if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 0):
            raise ValueError("max_bytes must be a nonnegative integer")
        self.max_bytes = max_bytes
        self._entry = None

    def clear(self):
        self._entry = None

    def get(self, key):
        entry = self._entry
        return json.loads(entry[1]) if entry and entry[0] == key else None

    def store(self, key, evidence):
        if self.max_bytes == 0:
            return 0
        data = compact(evidence).encode()
        if self.max_bytes is not None and len(data) > self.max_bytes:
            return 0
        self._entry = key, data
        return len(data)


def _dump(value):
    return value.model_dump(mode="json", exclude_none=True) if hasattr(value, "model_dump") else value


def _frame(observation):
    if observation.plane is None:
        return None
    frame = _dump(observation.plane)
    aperture = frame.get("aperture", {})
    result = {
        "id": observation.observation_id, "center_mm": frame["origin_mm"],
        "u": frame["u_axis"], "v": frame["v_axis"], "normal": frame["normal"],
        "aperture": aperture, "absorbing": frame.get("absorbing"), "absorbing_extent": frame.get("absorbing_extent"),
    }
    if aperture.get("shape") == "rectangle" and not any(aperture.get("center_offset_mm", ())):
        result["size_mm"] = [2 * aperture["half_width_mm"], 2 * aperture["half_height_mm"]]
    return result


def _plane(observation, bounds):
    # Avoid dumping arrivals or paths. Each spectral line retains every crossing, including uncounted ones.
    data = {
        "frame": _frame(observation),
        "power_W": observation.total_power_W,
        "beam_arrivals": len(observation.arrivals),
        "lines": [_dump(item) for item in observation.sampled_light],
        "diagnostic_status": str(observation.status),
        "value_basis": _dump(observation.value_basis) if observation.value_basis is not None else None,
        "bounds_computed": bounds,
        "quantity_state": _dump(observation.quantity_state),
    }
    if bounds:
        for key in ("power_complete", "power_upper_bound_W", "untraced_power_W"):
            data[key] = _dump(getattr(observation, key))
    return data


def _projected(result, *, identity, scope, planes, history=None, frames=None, targets=(), groups=None,
               model_issues=(), cache_key=None, recording=None):
    selected = set(planes) if planes is not None else None
    capabilities = set(scope.get("executed", []))
    complete = bool(scope.get("complete"))
    bounds = complete or "plane_bounds" in capabilities
    observations = {
        ob.observation_id: _plane(ob, bounds) for ob in result.observations
        if selected is None or ob.observation_id in selected
    }
    ledger = None
    if (complete or "power_ledger" in capabilities) and result.power_budget is not None:
        ledger = _dump(result.power_budget)
    all_issues = [_dump(i) for i in result.issues]
    evidence = {
        "schema": SCHEMA, "identity": identity, "scope": scope, "cache_key": cache_key,
        "planes": observations, "frames": frames or {}, "groups": groups or {},
        "target_planes": sorted(set(targets)), "history": history, "recording": recording,
        "ledger": ledger, "sources": [_dump(s) for s in result.sampled_sources],
        "issues": all_issues, "model_issues": [_dump(s) for s in model_issues or ()],
        "outcome": _dump(result.outcome),
    }
    # A serialized checksum permits a lightweight replay to check its own inputs without loading a full run.
    return {**evidence, "digest": digest(evidence)}


def target_planes(document):
    return sorted({t["observation_id"] for t in document.get("targets", []) if t.get("observation_id")})


def from_evaluation(evaluation, *, planes=None, frames=None, groups=None, cache_key=None, recording=None,
                    input_key=None):
    """Extract only what was actually computed. Does not complete the evaluation."""
    return _projected(
        evaluation.result, identity={**evaluation.identity, "physics_key": input_key},
        scope=evaluation.describe_scope(), planes=planes, frames=frames, groups=groups,
        history=getattr(evaluation, "sample_history", None),
        targets=[t.observation_id for t in evaluation.project.targets if getattr(t, "observation_id", None)],
        model_issues=evaluation.model_scope_issues, cache_key=cache_key, recording=recording,
    )


def from_run(directory, *, planes=None):
    """Read a saved Engine run, verifying the files. Never turn its display paths into sample histories."""
    from os_optics.results import load_run

    loaded = load_run(directory, verify=True)
    document = _read(Path(directory) / "project.json")
    return _projected(
        loaded.result, identity={**loaded.identity(), "physics_key": physics_key(document)},
        scope={"complete": True, "source": "verified_run"}, planes=planes, targets=target_planes(document),
    )


def plane_info(plane):
    """Whole registered reading, explicitly distinguished from any filtered sample population."""
    lines = plane["lines"]
    result = {
        **{key: value for key, value in plane.items() if key != "lines"},
        "sampled_lines": len(lines), "crossings": sum(line["crossing_count"] for line in lines),
        "counted_crossings": sum(line["counted_crossing_count"] for line in lines),
        "basis": "Engine plane reading including beams, independent of path filters",
    }
    return result


def _xyz(frame, row):
    # Plane axes are those resolved by the Engine, including attached monitors.
    point = geo.add(frame["center_mm"], geo.add(geo.scale(frame["u"], row["u_mm"]),
                                               geo.scale(frame["v"], row["v_mm"])))
    direction = geo.add(geo.add(geo.scale(frame["u"], row["direction_u"]),
                                geo.scale(frame["v"], row["direction_v"])),
                        geo.scale(frame["normal"], row["direction_n"]))
    return point, direction


def crossing_rows(evidence, plane_id) -> Iterable[dict[str, Any]]:
    """One row per native crossing. Bind optional history by the exact native column position.

    A missing history is never an empty event list. Keep every native row if a recorder hit its cap.
    """
    plane = evidence["planes"][plane_id]
    frame = plane["frame"]
    extra = {}
    for record in (evidence.get("history") or {}).get("crossings", ()):
        if record["observation_id"] == plane_id:
            key = (record["source_id"], record["spectral_index"], record["row_index"])
            if key in extra:
                raise ValueError(f"ambiguous sampled path identity {key}")
            extra[key] = record
    for line_index, line in enumerate(plane["lines"]):
        columns = line["crossings"]
        if any(len(columns[k]) != line["crossing_count"] for k in COLUMNS):
            raise ValueError(f"inconsistent native crossing count on {plane_id}")
        base = {k: line[k] for k in ("source_id", "spectral_index", "wavelength_nm", "sample_count",
                "half_sample_count", "samples_traced", "scatter_surface_id", "parent_path_id") if k in line}
        for i in range(line["crossing_count"]):
            native = {key: columns[key][i] for key in COLUMNS}
            detail = None
            if line.get("scatter_surface_id") is None:
                detail = extra.pop((line["source_id"], line["spectral_index"], i), None)
            if detail is not None and any(detail[k] != native[k] for k in COLUMNS):
                raise ValueError(f"history disagrees with native crossing {plane_id}, row {i}")
            row = {**base, **(detail or {}), **native, "observation_id": plane_id, "row_index": i,
                   "line_index": line_index}
            if frame:
                row.update(absorbing=frame.get("absorbing"), absorbing_extent=frame.get("absorbing_extent"))
            if frame and "point_mm" not in row:
                row["point_mm"], row["direction"] = _xyz(frame, row)
            yield row
    if extra:
        raise ValueError("sample history has no matching native crossing")


def report_scope(evidence):
    history = evidence.get("history")
    issue_counts = Counter(i.get("code", "unspecified") for i in evidence["issues"])
    visible = ("requested", "executed", "complete", "source", "targets_not_evaluated")
    return {
        "scope": {k: evidence["scope"][k] for k in visible if k in evidence["scope"]},
        "plane_ids": list(evidence["planes"]), "issue_counts": dict(issue_counts),
        "model_issues": evidence["model_issues"], "recording": evidence.get("recording"),
        "history_available": history is not None, "truncated": (history or {}).get("truncated", False),
        "engine_execution": (evidence.get("outcome") or {}).get("execution"),
    }
