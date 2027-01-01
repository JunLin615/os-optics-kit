"""On-demand evaluations. An operation can fail without consuming or discarding its neighbors."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._limits import Limits, Stopped
from ._measure import Missing, decision, measure
from ._plan import _SAMPLED, Input, _uses_groups, normalize
from ._support import measurement_support
from .evidence import compact, digest, from_evaluation, report_scope, write_evidence


def _failure(exc):
    if isinstance(exc, Stopped):
        status = exc.status
    elif isinstance(exc, (ImportError, Missing, FileNotFoundError)):
        status = "unavailable"
    elif isinstance(exc, (ValueError, KeyError, TypeError)):
        status = "invalid"
    else:
        status = "error"
    return {"status": status, "reason": str(exc) or type(exc).__name__}


def _prepare(request, limits, cache_dir):
    data = Input(request, *normalize(request))
    try:
        if data.checks:
            limits.check()
            data.prepare(cache_dir)
    except Exception as exc:
        # Geometry-only requests can still be answerable even with an invalid file or a missing dependency.
        for key, item in list(data.checks.items()):
            if item["kind"] != "placement":
                data.errors[key] = _failure(exc)
                del data.checks[key]
        data.outputs = []
        data.notes.append(str(exc))
    return data


def _allowed(data, limits):
    limits.before_trace(data.estimate["samples"], exact=data.estimate["count_known"], passes=data.estimate["trace_passes"])


def plan(request: dict, *, cache_dir=None) -> dict:
    """Resolve inputs, validate requested scope and describe prospective work. Does not start a trace."""
    limits = Limits(request.get("budget", {}) if isinstance(request, dict) else {})
    data = _prepare(request, limits, cache_dir)
    summary = data.description()
    if data.live:
        try:
            _allowed(data, limits)
        except Stopped as exc:
            summary.update(would_trace=False, blocked=_failure(exc))
    elif data.outputs and data.evidence is None:
        summary["blocked"] = {"status": "unavailable", "reason": "read-only input or matching evidence required"}
    return summary


def _capture(data, limits, monitor, save):
    _allowed(data, limits)
    from os_optics.local import EvaluationSession

    policy = data.recording
    args: dict[str, Any] = {}
    if policy["detail"] != "none":
        try:
            from os_optics.local import SampleHistory
        except ImportError:
            data.notes.append("Engine lacks optional SampleHistory, only native crossings available")
            policy = {"detail": "none"}
            data.cache_file = data.cache_key = data.memory_cache = None
        else:
            args["sample_history"] = SampleHistory(observation_ids=data.planes, surface_groups=data.groups, **policy)
    if data.project_path is not None:
        args["pattern_dir"] = data.project_path.parent
    session = EvaluationSession(**args)
    _allowed(data, limits)
    try:
        with limits.monitor(monitor) as active:
            ev = session.evaluate(data.project, outputs=tuple(data.outputs), monitor=active)
    finally:
        if limits.cost["traces"]:
            # A cancelled trace still consumed the candidate's allowance. Never re-spend it on a later candidate.
            prefix = "excitation_" if limits.cost["traces"] < data.estimate["trace_passes"] else ""
            limits.cost.update(samples=data.estimate[prefix + "samples"],
                               spectral_launches=data.estimate[prefix + "spectral_launches"])
    stats = session.statistics()
    limits.cost.update(executions=stats["executions"], traces=data.estimate["trace_passes"],
                       samples=data.estimate["samples"], spectral_launches=data.estimate["spectral_launches"])
    persist = (save is not None or data.cache_file) and limits.budget.get("max_storage_bytes", 1)
    columns = bool(persist or data.memory_cache or any(c["kind"] in _SAMPLED for c in data.checks.values()))
    data.evidence = from_evaluation(ev, planes=data.planes, frames=data.frames, groups=data.groups, columns=columns,
                                    cache_key=data.cache_key, recording=policy, input_key=data.input_key,
                                    generated_groups=data.generated_groups)
    data.currentness = "current"
    if data.evidence["identity"].get("catalog_version") is not None:
        data.cache_file = data.memory_cache = None
        data.notes.append("automatic cache skipped for a resolved catalog dependency")


def _conditions(data):
    """Quantities kept fixed in a default comparison. Do not imply comparability from a score."""
    evidence = data.evidence
    if not evidence:
        return {}
    ids = data.planes
    planes = {k: v["frame"] for k, v in evidence["planes"].items() if k in ids}
    sources = [
        {k: line[k] for k in ("source_id", "spectral_index", "wavelength_nm", "emitted_W", "angular_law",
                             "shape", "area_mm2") if k in line} for line in evidence["sources"]]
    sampling = [{k: line[k] for k in ("source_id", "spectral_index", "seed", "sequence", "sample_count")
                 if k in line} for line in evidence["sources"]]
    choices = {name: {k: v for k, v in item.items() if k != "test"} for name, item in data.checks.items()}
    board = data.frames.get("board")
    board = board if isinstance(board, dict) else {}
    mapping = {k: board[k] for k in ("center_mm", "normal", "u", "v") if k in board}
    identity = evidence.get("identity", {})
    extra = {}
    # Labels alone cannot detect a reversal of X and Y in a user-defined mapping. Array builders
    # generate surface IDs from cell counts, so compare their roles without freezing the geometry.
    if any(map(_uses_groups, data.checks.values())):
        extra["group_roles"] = sorted(data.groups)
        if not data.generated_groups and data.groups:
            extra["group_digest"] = digest({k: sorted(set(v)) for k, v in data.groups.items()})
    return {**extra, "engine_build_id": identity.get("engine_build_id"),
            "catalog_version": identity.get("catalog_version"),
            "plane": ids[0] if len(ids) == 1 else ids, "frame": planes, "sources": sources,
            "source_inputs": evidence.get("source_inputs"),
            "source_frame": data.frames.get("source"), "reference_plane": mapping,
            "sampling": sampling, "measurements": choices}


def _applicability(kind, result, coverage, evidence):
    """Distinguish completeness of a requested quantity from success of the numerical routine."""
    if kind == "placement":
        return "supported"
    via = coverage.get("via", {})
    upstream = via.get("upstream_coverage", {})
    if (coverage.get("power_out_of_scope") or upstream.get("power_out_of_scope")
            or coverage.get("model_limits") or upstream.get("model_limits")
            or result.get("quantity_state") == "OUT_OF_MODEL_SCOPE"):
        return "out_of_scope"
    if coverage.get("unresolved_crossings") or via.get("unresolved") or upstream.get("unresolved_crossings"):
        return "partial"
    if kind == "power" and (result.get("bounds_issue") or result.get("quantity_state") not in ("KNOWN", "KNOWN_ZERO")):
        return "partial"
    if kind == "paths" and result["coverage"]["unknown_crossings"]:
        return "partial"
    if kind == "chart" and result["layer_scope"]["status"] in ("partial", "no_class_evidence"):
        return "partial"
    if kind in ("focus", "spot") and any(
            field["target_status"] == "incomplete_mapping" or field["status"] != "ok" for field in result["fields"]):
        return "partial"
    execution = ((evidence or {}).get("outcome") or {}).get("execution", {})
    if not execution.get("complete", True):
        return "partial"
    if kind == "views":
        relevant = "main_decision_supported" if result.get("main_classes") else "decision_supported"
        limited = [v["id"] for v in result["views"] if v.get("main_issue") or v["status"] == "missing_geometry"
                   or not (v.get("quality") or {}).get(relevant, True)]
        if limited:
            coverage["limited_views"] = limited
            if len(limited) == len(result["views"]):
                return "partial"
    return "supported"


def _answer(item, data, by_plane, limits):
    limits.check()
    limits.cost["operations"] += 1
    result, coverage = measure(item, data.evidence, data.frames, data.groups, by_plane)
    applicability = _applicability(item["kind"], result, coverage, data.evidence)
    response = {"status": "ok", "applicability": applicability, "result": result, "coverage": coverage}
    verdict = decision(result, item.get("test"))
    if item["kind"] == "power" and verdict["state"] in ("met", "missed"):
        resolution = result.get("power_sampling_resolution_W")
        test = item["test"]
        if (resolution and test["path"] == "power_W"
                and any(abs(verdict["value"] - test[k]) <= resolution for k in ("min", "max") if k in test)):
            verdict = {"state": "undecided", "reason": "threshold within sampling resolution", "test": test}
    if verdict["state"] in ("met", "missed") and (
            measurement_support(response, ("result", *item["test"]["path"].split("."))) != "supported"
            or (item["kind"] != "placement" and data.currentness in ("historical", "unverified"))):
        verdict = {"state": "undecided", "reason": "limited or historical evidence", "test": item["test"]}
    return {**response, "decision": verdict}


def _persist(data, limits, save, overwrite):
    destinations = []
    if save is not None:
        destinations.append(("artifact", Path(save)))
    if data.source == "evaluation" and data.cache_file is not None:
        destinations.append(("cache", data.cache_file))
    output = {}
    content = None
    if data.source == "evaluation" and data.memory_cache and data.evidence:
        try:
            limits.check()
            if data.memory_cache.max_bytes != 0:
                content = (compact(data.evidence) + "\n").encode()
                limits.cost["cache_bytes"] = data.memory_cache.store(data.cache_key, data.evidence, content=content)
            else:
                limits.cost["cache_bytes"] = 0
        except (Stopped, MemoryError) as exc:
            data.notes.append(f"memory cache skipped: {exc}")
    for name, path in destinations:
        try:
            if data.evidence is None:
                raise Missing("no trace evidence to store")
            if content is None:
                limits.before_save(1)
                content = (compact(data.evidence) + "\n").encode()
            size = write_evidence(path, content, limits=limits, overwrite=overwrite or name == "cache")
            output[name] = {"status": "ok", "path": str(path), "bytes": size}
        except Exception as exc:
            output[name] = _failure(exc)
    return output


def evaluate(request: dict, *, cache_dir=None, save=None, overwrite=False, monitor=None, cancel=None) -> dict:
    """Run only selected checks. Use mode=read_only to forbid tracing even on a cache miss.

    Geometry does not need an Engine. Supplying an artifact or run always measures the saved snapshot.
    Live measurements share an evaluation. Derived emission can require a preceding excitation trace.
    """
    limits = Limits(request.get("budget", {}) if isinstance(request, dict) else {}, cancel)
    data = _prepare(request, limits, cache_dir)
    answers = data.errors.copy()
    by_plane: dict = {}
    for name, item in data.checks.items():
        if item["kind"] == "placement":
            try:
                answers[name] = _answer(item, data, by_plane, limits)
            except Exception as exc:
                answers[name] = _failure(exc)
    failure = None
    if data.live:
        try:
            _capture(data, limits, monitor, save)
        except Exception as exc:
            failure = _failure(exc)
    for name, item in data.checks.items():
        if name not in answers:
            try:
                answers[name] = failure or _answer(item, data, by_plane, limits)
            except Exception as exc:
                answers[name] = _failure(exc)
    storage = _persist(data, limits, save, overwrite)
    identity = dict((data.evidence or {}).get("identity", {}), currentness=data.currentness)
    if data.evidence:
        identity["evidence_digest"] = data.evidence["digest"]
    status = "completed" if answers else "skipped"
    if any(row["status"] != "ok" for row in [*answers.values(), *storage.values()]):
        status = "partial" if any(a["status"] == "ok" for a in answers.values()) else "incomplete"
    return {
        "schema": "os-optics-kit.observation-report/1", "execution": status,
        "source": data.source, "identity": identity, "conditions": _conditions(data),
        "checks": answers, "storage": storage, "notes": data.notes,
        "evidence": report_scope(data.evidence) if data.evidence else None,
        "assumptions": request.get("assumptions", []), "cost": limits.summary(),
    }
