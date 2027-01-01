"""Bridge Engine evaluations, verified runs and portable, partial observation evidence.

The evidence file is a projection of completed work. It is neither a Project nor a Validation run.
Power columns are authoritative even when the optional event recorder ran out of room.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

from .. import geometry3d as geo
from ..workflow_common import WorkflowError, atomic_output, read_json, temporary_beside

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


def _normalized(document):
    from os_optics.project_document import parse_project_document

    return _dump(parse_project_document(document))


def matches_input(identity, project, input_key):
    """Compare raw inputs first. Stored runs and direct evaluations have already applied Project defaults."""
    if input_key == identity.get("physics_key"):
        return True
    canonical = identity.get("normalized_physics_key")
    if canonical is None:
        return None
    try:
        return physics_key(_normalized(project)) == canonical
    except (ImportError, ValueError, TypeError):
        return None


def bind_reference(evidence, frames, groups, targets, *, generated_groups=False):
    """Bind current analysis inputs without changing the original trace, group tallies or their identities."""
    if (evidence.get("frames") == frames and evidence.get("groups") == groups
            and evidence["target_planes"] == targets and evidence.get("generated_groups", False) == generated_groups):
        return evidence
    data = {k: v for k, v in evidence.items() if k != "digest"}
    data.update(frames=frames, groups=groups, target_planes=targets, generated_groups=generated_groups)
    return {**data, "digest": digest(data)}


def _read(value):
    return value if isinstance(value, dict) else read_json(value)


def load_evidence(value):
    data = _read(value)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError(f"expected {SCHEMA}")
    if data.get("digest") != digest({k: v for k, v in data.items() if k != "digest"}):
        raise ValueError("observation evidence checksum mismatch")
    return data


def ensure_new(path):
    path = Path(path)
    if path.exists() or path.is_symlink():
        raise WorkflowError("OUTPUT_EXISTS", f"{path} exists. Choose another path or use --overwrite.")


def write_output(path, content, *, overwrite=False):
    """Publish a complete file. Concurrent writers cannot clobber a new user output by default."""
    path = Path(path)
    if overwrite:
        with atomic_output(path) as tmp:
            tmp.write_bytes(content)
        return
    ensure_new(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = temporary_beside(path)
    try:
        tmp.write_bytes(content)
        if os.name == "nt":
            os.rename(tmp, path)  # Windows rejects an existing destination.
        else:
            os.link(tmp, path)
    except FileExistsError as exc:
        raise WorkflowError("OUTPUT_EXISTS", f"{path} was created concurrently.") from exc
    finally:
        tmp.unlink(missing_ok=True)


def write_evidence(path, content, *, limits=None, overwrite=False):
    size = len(content)
    if limits is not None:
        limits.before_save(size)
    write_output(path, content, overwrite=overwrite)
    if limits is not None:
        limits.cost["storage_bytes"] += size
    return size


def save_evidence(path, evidence, *, limits=None, overwrite=False):
    """Atomic partial save. Never calls Engine.run, write_run or extend."""
    content = (compact(load_evidence(evidence)) + "\n").encode()
    return write_evidence(path, content, limits=limits, overwrite=overwrite)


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

    @property
    def planes(self):
        return sorted(self._entry[2]) if self._entry else []

    def get(self, key):
        entry = self._entry
        return json.loads(entry[1]) if entry and entry[0] == key else None

    def store(self, key, evidence, *, content=None):
        if self.max_bytes == 0:
            return 0
        data = content if content is not None else compact(evidence).encode()
        if self.max_bytes is not None and len(data) > self.max_bytes:
            return 0
        self._entry = key, data, tuple(evidence["planes"])
        return len(data)


def _dump(value):
    # The Engine qualifies individual fields with a mapping of typed ValueBasis records.
    if isinstance(value, dict):
        return {key: _dump(item) for key, item in value.items()}
    if hasattr(value, "as_dict"):
        return value.as_dict()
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
    if "acceptance_half_angle_deg" in frame:
        result["acceptance_half_angle_deg"] = frame["acceptance_half_angle_deg"]
    return result


def _plane(observation, bounds, columns):
    # Avoid dumping arrivals or paths. Each spectral line retains every crossing, including uncounted ones.
    data = {
        "frame": _frame(observation),
        "power_W": observation.total_power_W,
        "beam_arrivals": len(observation.arrivals),
        "lines": [(_dump(item) if columns else item.model_dump(mode="json", exclude_none=True, exclude={"crossings"}))
                  for item in observation.sampled_light],
        "diagnostic_status": str(observation.status),
        "value_basis": _dump(observation.value_basis) if observation.value_basis is not None else None,
        "bounds_computed": bounds,
        "quantity_state": _dump(observation.quantity_state),
        "power_sampling_resolution_W": observation.power_sampling_resolution_W,
        "power_lower_bound_W": observation.power_lower_bound_W,
    }
    if bounds:
        for key in ("power_complete", "power_upper_bound_W", "untraced_power_W"):
            data[key] = _dump(getattr(observation, key))
    return data


def _source_inputs(document):
    """Include unsampled sources, their poses and emission settings without copying large pattern payloads."""
    return sorted(({
        "id": c["instance_id"], "pose": c.get("nominal_pose"), "model": c["source_model"].get("model_kind"),
        "digest": digest(c),
    } for c in document.get("components", ()) if c.get("source_model")), key=lambda row: row["id"])


def _projected(result, *, document, identity, scope, planes, history=None, frames=None, groups=None,
               model_issues=(), cache_key=None, recording=None, columns=True, generated_groups=False):
    selected = set(planes) if planes is not None else None
    capabilities = set(scope.get("executed", []))
    complete = bool(scope.get("complete"))
    bounds = complete or "plane_bounds" in capabilities
    observations = {
        ob.observation_id: _plane(ob, bounds, columns) for ob in result.observations
        if selected is None or ob.observation_id in selected
    }
    ledger = None
    if (complete or "power_ledger" in capabilities) and result.power_budget is not None:
        ledger = _dump(result.power_budget)
    all_issues = [_dump(i) for i in result.issues]
    evidence = {
        "schema": SCHEMA, "identity": identity, "scope": scope, "cache_key": cache_key,
        "generated_groups": generated_groups,
        "planes": observations, "crossing_columns": columns, "frames": frames or {}, "groups": groups or {},
        "target_planes": target_planes(document), "all_plane_ids": [ob.observation_id for ob in result.observations],
        "source_inputs": _source_inputs(document), "history": history, "recording": recording,
        "ledger": ledger, "sources": [_dump(s) for s in result.sampled_sources],
        "issues": all_issues, "model_issues": [_dump(s) for s in model_issues or ()],
        "outcome": _dump(result.outcome),
    }
    # A serialized checksum permits a lightweight replay to check its own inputs without loading a full run.
    return {**evidence, "digest": digest(evidence)}


def target_planes(document):
    return sorted({t["observation_id"] for t in document.get("targets", []) if t.get("observation_id")})


def from_evaluation(evaluation, *, planes=None, frames=None, groups=None, cache_key=None, recording=None,
                    input_key=None, columns=True, generated_groups=False):
    """Extract only what was actually computed. Does not complete the evaluation."""
    document = _dump(evaluation.project)
    canonical = physics_key(document)
    return _projected(
        evaluation.result, document=document, identity={**evaluation.identity, "physics_key": input_key or canonical,
                                                        "normalized_physics_key": canonical},
        scope=evaluation.describe_scope(), planes=planes, frames=frames, groups=groups,
        history=getattr(evaluation, "sample_history", None),
        model_issues=evaluation.model_scope_issues, cache_key=cache_key, recording=recording, columns=columns,
        generated_groups=generated_groups,
    )


def _verified_run(directory):
    """Keep the result, project and manifest from one verified Engine load."""
    from os_optics.results import load_run

    loaded = load_run(directory, verify=True)
    # Engine verification reports inconsistencies without necessarily refusing to load the run.
    if loaded.integrity_problems is None:
        raise ValueError("saved run integrity was not checked")
    if loaded.integrity_problems:
        raise ValueError("saved run integrity check failed (" + ", ".join(loaded.integrity_problems) + ")")
    if loaded.project is None:
        raise ValueError("saved run has no project document")
    return loaded


def _from_verified_run(loaded, *, planes=None):
    """Project a verified snapshot without reopening files a producer could already have replaced."""
    document = loaded.project
    try:
        normalized = _normalized(document)
    except (ImportError, ValueError, TypeError):
        normalized = document
    return _projected(
        loaded.result, document=normalized, identity={**loaded.identity(), "physics_key": physics_key(document),
                                                     "normalized_physics_key": physics_key(normalized)},
        scope={"complete": True, "source": "verified_run"}, planes=planes,
        model_issues=((loaded.manifest or {}).get("status") or {}).get("model_scope_issues", ()),
    )


def from_run(directory, *, planes=None):
    """Read a saved Engine run, verifying the files. Never turn its display paths into sample histories."""
    return _from_verified_run(_verified_run(directory), planes=planes)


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
    if not evidence.get("crossing_columns", True):
        raise ValueError("snapshot did not retain individual crossing columns")
    plane = evidence["planes"][plane_id]
    frame = plane["frame"]
    identity = evidence.get("identity") or {}
    hashes = {k: identity[k] for k in ("engine_input_hash", "trace_hash") if identity.get(k) is not None}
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
            row = {**base, **(detail or {}), **native, **hashes, "observation_id": plane_id, "row_index": i,
                   "line_index": line_index}
            if frame:
                row.update(absorbing=frame.get("absorbing"), absorbing_extent=frame.get("absorbing_extent"))
            if frame and "point_mm" not in row:
                row["point_mm"], row["direction"] = _xyz(frame, row)
            yield row
    if extra:
        raise ValueError("sample history has no matching native crossing")


def _observed_limits(evidence):
    """Report only limits already recorded. A system-wide loss has no implied destination."""
    limits: dict[str, Any] = {}
    planes = {
        pid: {k: plane.get(k) for k in ("quantity_state", "power_complete", "value_basis", "power_lower_bound_W", "power_upper_bound_W")}
        for pid, plane in evidence["planes"].items()
        if plane.get("power_complete") is False or plane.get("value_basis")
    }
    if planes:
        limits["planes"] = planes
    totals = (evidence.get("ledger") or {}).get("total_sinks") or {}
    loss = totals.get("TERMINATED_OUT_OF_MODEL")
    if loss is None:
        loss = math.fsum(s["power_W"] for s in (evidence.get("history") or {}).get("sinks", ())
                         if s.get("kind") == "TERMINATED_OUT_OF_MODEL" and s.get("power_W") is not None)
    if loss:
        limits["global_terminated_out_of_model_W"] = loss
    return limits


def report_scope(evidence):
    history = evidence.get("history")
    issue_counts = Counter(i.get("code", "unspecified") for i in evidence["issues"])
    visible = ("requested", "executed", "complete", "source", "targets_not_evaluated")
    return {
        "scope": {k: evidence["scope"][k] for k in visible if k in evidence["scope"]},
        "plane_ids": list(evidence["planes"]), "issue_counts": dict(issue_counts),
        "recorded_limits": _observed_limits(evidence),
        "crossing_columns": evidence.get("crossing_columns", True),
        "model_issues": evidence["model_issues"], "recording": evidence.get("recording"),
        "history_available": history is not None, "truncated": (history or {}).get("truncated", False),
        "engine_execution": (evidence.get("outcome") or {}).get("execution"),
    }
