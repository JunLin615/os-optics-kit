"""On-demand evaluations. An operation can fail without consuming or discarding its neighbors."""

from __future__ import annotations

from pathlib import Path

from ._limits import Limits, Stopped
from ._measure import Missing, decision, measure
from ._plan import Input, normalize
from .evidence import from_evaluation, report_scope, save_evidence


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
    limits.before_trace(data.estimate["samples"], exact=data.estimate["count_known"])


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


def _capture(data, limits, monitor):
    from os_optics.local import EvaluationSession

    _allowed(data, limits)
    policy = data.recording
    args = {}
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
            limits.cost.update(samples=data.estimate["samples"], spectral_launches=data.estimate["spectral_launches"])
    stats = session.statistics()
    limits.cost.update(executions=stats["executions"], traces=stats["executions"].get("beam_trace", 0),
                       samples=data.estimate["samples"], spectral_launches=data.estimate["spectral_launches"])
    data.evidence = from_evaluation(ev, planes=data.planes, frames=data.frames, groups=data.groups,
                                    cache_key=data.cache_key, recording=policy, input_key=data.input_key)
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
    return {"plane": ids[0] if len(ids) == 1 else ids, "frame": planes, "sources": sources,
            "source_frame": data.frames.get("source"), "sampling": sampling, "measurements": choices}


def _answer(item, data, by_plane, limits):
    limits.check()
    limits.cost["operations"] += 1
    result, coverage = measure(item, data.evidence, data.frames, data.groups, by_plane)
    applicability = "supported"
    if coverage.get("power_out_of_scope"):
        applicability = "out_of_scope"
    elif item["kind"] == "paths" and result["coverage"]["unknown_crossings"]:
        applicability = "partial"
    elif item["kind"] != "placement" and data.evidence:
        execution = (data.evidence.get("outcome") or {}).get("execution", {})
        if not execution.get("complete", True):
            applicability = "partial"
    verdict = decision(result, item.get("test"))
    if verdict["state"] in ("met", "missed") and (
            applicability != "supported" or data.currentness == "historical"):
        verdict = {"state": "undecided", "reason": "limited or historical evidence", "test": item["test"]}
    return {"status": "ok", "applicability": applicability, "result": result, "coverage": coverage,
            "decision": verdict}


def _persist(data, limits, save):
    destinations = []
    if save is not None:
        destinations.append(("artifact", Path(save)))
    if data.source == "evaluation" and data.cache_file is not None:
        destinations.append(("cache", data.cache_file))
    output = {}
    if data.source == "evaluation" and data.memory_cache and data.evidence:
        try:
            limits.check()
            limits.cost["cache_bytes"] = data.memory_cache.store(data.cache_key, data.evidence)
        except (Stopped, MemoryError) as exc:
            data.notes.append(f"memory cache skipped: {exc}")
    for name, path in destinations:
        try:
            if data.evidence is None:
                raise Missing("no trace evidence to store")
            size = save_evidence(path, data.evidence, limits=limits)
            output[name] = {"status": "ok", "path": str(path), "bytes": size}
        except Exception as exc:
            output[name] = _failure(exc)
    return output


def evaluate(request: dict, *, cache_dir=None, save=None, monitor=None, cancel=None) -> dict:
    """Run only selected checks. Use mode=read_only to forbid tracing even on a cache miss.

    Geometry does not need an Engine. Supplying an artifact or run always measures the saved snapshot.
    A live input is evaluated at most once for the union of the chosen scientific dependencies.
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
            _capture(data, limits, monitor)
        except Exception as exc:
            failure = _failure(exc)
    for name, item in data.checks.items():
        if name not in answers:
            try:
                answers[name] = failure or _answer(item, data, by_plane, limits)
            except Exception as exc:
                answers[name] = _failure(exc)
    storage = _persist(data, limits, save)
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
