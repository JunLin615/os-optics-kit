"""Bind native measurements to one verified trace and retain a replayable evidence directory."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from ..optical_paths import _digest, optical_paths

_SCHEMA = "os-optics-kit/mechanical-check/1"
_REQUIRED = {"frame", "roles", "state"}
_OPTIONAL = {"positions", "requirements", "gauges", "bindings"}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def read_object(path: Path) -> dict:
    data = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object in {path.name}")
    return data


def _verified_run(run):
    from os_optics.results import load_run

    results = load_run(run, verify=True)
    if results.integrity_problems != ():
        raise ValueError(f"optical run verification failed: {results.integrity_problems}")
    return results


def _optics(results, scene, per_group, ray_indices):
    if not results.has_ray_data:
        raise ValueError("this run has no traced ray_data; run the Project with full ray recording")
    identity = results.identity()
    packet = optical_paths(results.ray_data, source=identity["trace_hash"], state=scene["state"],
                           frame=scene["frame"], project=results.project, per_group=per_group, ray_indices=ray_indices)
    packet["metadata"].update(project_binding="verified_run", run=identity)
    manifest = results.manifest
    optical = dict(run=identity, scene_content_hash=manifest["optical_view"]["scene_content_hash_osc1"],
                   optical_status=manifest["status"]["validation_status"], recorded_status=manifest["status"],
                   later_attempt_present=results.later_attempt is not None, recording=packet["metadata"]["recording"])
    return optical, packet


def _bindings(run, scene, identity, fit):
    if "bindings" not in scene:
        return None
    from os_optics.assembly_plan.workflow import read_run_record

    from .bindings import bind_occurrences

    return bind_occurrences(scene["bindings"], instances=fit["instances"], frame=scene["frame"],
                            project_hash=identity["project_hash"], configuration_id=identity.get("configuration_id"),
                            validation_hash=read_run_record(run).record_hash())


def _summary(optical, packet, reports, bindings):
    paths, fit = reports["paths"], reports["assembly"]
    gauge = reports.get("gauges", {})
    counts = Counter(row["status"] for row in paths["paths"])
    states = ("blocked", "unknown", "clear")
    if (counts != Counter(paths["by_path"]) or set(counts) - set(states)
            or paths["status"] != next((s for s in states if counts[s]), None)):
        raise ValueError("inconsistent OS Mech path results")
    failures = {fit["status"], gauge.get("status")}
    if paths["status"] == "blocked":
        status = "BLOCKED"
    elif "fail" in failures:
        status = "FAIL"
    elif "unknown" in failures or paths["status"] == "unknown" or paths["coverage"]["unresolved_pairs"]:
        status = "UNKNOWN"
    else:
        status = "CLEAR"

    meta = packet["metadata"]
    events = [dict(path_id=row["id"], ray_index=meta["rays"][row["id"]]["ray_index"], **event)
              for row in paths["paths"] for event in row["events"]]
    return dict(schema=_SCHEMA, **optical, state=meta["state"], status=status,
                scope="Mechanical only. Finite paths at this pose and requested fit checks. "
                      "No continuous beam, throughput or unrequested pair assessment.",
                units="mm", coordinates="assembly world", frame=packet["frame"], roles=paths["roles"],
                assembly_id=paths["assembly_id"], pose_id=paths["pose_id"], positions=paths["positions"],
                versions=paths["versions"], query_id=paths["query_id"], input_id=paths["input_id"],
                observation_id=reports.get("observation", {}).get("observation_id"),
                by_path=paths["by_path"], unresolved_pairs=paths["coverage"]["unresolved_pairs"],
                coverage=meta["coverage"], events=events, fit_status=fit["status"], checks=fit["checks"],
                requirements_id=fit["requirements_id"], gauge_status=gauge.get("status", "not_run"),
                gauge_checks=gauge.get("checks", []), gauge_query_id=gauge.get("query_id"), bindings=bindings)


def _view(base, packet, reports, report):
    from .geometry import registered_view

    keys = ("scene_content_hash", "assembly_id", "pose_id", "query_id", "observation_id", "by_path", "state",
            "fit_status", "unresolved_pairs")
    evidence = {key: report[key] for key in keys}
    return registered_view(base, packet=packet, reports=reports, evidence=dict(evidence, export_authorized=True),
                           occurrences=(report["bindings"] or {}).get("occurrences", {}))


def _read_evidence(directory, *, view):
    """Verify one completed check, following only known document names."""
    old = read_object(directory / "report.json")
    if old.get("schema") != _SCHEMA or old.get("report_sha256") != _digest(
            {k: v for k, v in old.items() if k != "report_sha256"}):
        raise ValueError("invalid or modified mechanical check report")
    if view and not old.get("observation_id"):
        raise ValueError("a registered view requires mechanical check --view --allow-export")
    required = {"packet", "paths", "assembly"}
    if old.get("observation_id"):
        required.add("observation")
    if not isinstance(old.get("documents"), dict) or not required <= old["documents"].keys():
        raise ValueError("incomplete mechanical check evidence")
    documents = {}
    for name in ("packet", "paths", "assembly", "gauges", "observation"):
        if name in old["documents"]:
            doc = read_object(directory / f"{name}.json")
            if _digest(doc) != old["documents"][name]:
                raise ValueError(f"modified comparison evidence: {name}")
            documents[name] = doc
    return old, documents


def _previous(directory, report, view):
    old, reports = _read_evidence(directory, view=view)
    for key in ("run", "input_id", "scene_content_hash", "roles"):
        if old[key] != report[key]:
            raise ValueError(f"comparison requires the same optical sample, registration and roles (different {key})")
    reports.pop("packet")
    return old, reports


def _compare(before, after):
    baseline = {row["id"]: row["status"] for row in before["paths"]["paths"]}
    return [dict(path_id=row["id"], before=baseline[row["id"]], after=row["status"])
            for row in after["paths"]["paths"] if row["status"] != baseline[row["id"]]]


def check(run: Path, assembly: dict, scene: dict, *, out: Path, mech: str | Path = "os-mech",
          timeout: float = 120, view: bool = False, allow_export: bool = False, compare: Path | None = None,
          per_group: int | None = None, ray_indices: list[int] | None = None) -> dict:
    """Measure the delivered rays against obstacles, plus any requested joint, fit and gauge checks.

    The run directory selects the actual Engine configuration. The scene's state names that optical
    condition. Compare revisions or positions with the same registered paths and occurrence roles.
    Only opt in to standalone views with rights to export all inputs, including any prior observation.
    """
    from .bridge import measure

    if not isinstance(scene, dict) or not _REQUIRED <= scene.keys() <= _REQUIRED | _OPTIONAL:
        raise ValueError("scene requires frame, roles and state; optional positions, requirements, gauges, bindings")
    if not isinstance(assembly, dict) or assembly.get("schema") != "os-mech/assembly/1":
        raise ValueError("expected an os-mech/assembly/1 document")
    if view and allow_export is not True:
        raise ValueError("--view requires --allow-export and rights to all geometry and evidence")
    out, run = Path(out), Path(run)
    if out.exists() or out.is_symlink() or run.resolve() in out.resolve().parents:
        raise ValueError("choose a new output directory outside the optical run")

    optical, packet = _optics(_verified_run(run), scene, per_group, ray_indices)
    reports = measure(assembly, packet, scene["roles"], positions=scene.get("positions"),
                      requirements=scene.get("requirements"), gauges=scene.get("gauges"),
                      observe=view, executable=mech, timeout=timeout)
    bindings = _bindings(run, scene, optical["run"], reports["assembly"])
    report = _summary(optical, packet, reports, bindings)
    report.update(scene_sha256=_digest(scene), assembly_sha256=_digest(assembly))
    previous = None
    if compare is not None:
        old, prior = _previous(Path(compare), report, view)
        report["comparison"] = dict(previous_report_sha256=old["report_sha256"], previous_pose_id=old["pose_id"],
                                    previous_by_path=old["by_path"], previous_fit_status=old["fit_status"],
                                    previous_gauge_status=old["gauge_status"],
                                    path_changes=_compare(prior, reports))
    if view:
        from os_optics.viewer import load_view

        from .presentation import write_views

        base = load_view(run)
        if base.identity["scene_content_hash"] != optical["scene_content_hash"]:
            raise ValueError("optical scene changed after verification")
        current = _view(base, packet, reports, report)
        if compare is not None:
            previous = (_view(base, packet, prior, old), old)

    documents = dict(packet=packet, **reports)
    report["documents"] = {name: _digest(data) for name, data in documents.items()}
    report["report_sha256"] = _digest(report)
    # A new directory prevents accidental overwrites. Write the report last as the completion record.
    out.mkdir(parents=True)
    if view:
        write_views(out, current, report, previous=previous)
    for name, data in {**documents, "report": report}.items():
        (out / f"{name}.json").write_text(json.dumps(data, allow_nan=False) + "\n", encoding="utf-8")
    return report
