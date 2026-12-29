"""Verify the optical run and optional mechanical check before exporting any geometry."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from ..mechanical import workflow
from ..optical_paths import _digest

if TYPE_CHECKING:
    from os_optics.viewer import ViewerScene


def _attach(scene, results, directory):
    report, reports = workflow._read_evidence(directory, view=True)
    packet = reports.pop("packet")
    # Reconstruct the finite sample from the verified trace. A checksummed packet
    # alone doesn't establish that its endpoints belong to this run.
    selection = packet["metadata"]["selection"]
    optical, expected = workflow._optics(results, report, selection["per_group"], selection["ray_indices"])
    expected["metadata"]["kit_version"] = packet["metadata"]["kit_version"]
    if (_digest(expected) != report["documents"]["packet"]
            or packet["path_ids"] != [row["id"] for row in reports["paths"]["paths"]]):
        raise ValueError("stale mechanical paths: check the optical run and sample")

    summary = workflow._summary(optical, packet, reports, report["bindings"])
    for key, value in summary.items():
        # A newer stopped attempt can coexist with the verified completed run.
        if key != "later_attempt_present" and report[key] != value:
            raise ValueError(f"stale mechanical evidence: different {key}")
    current = workflow._view(scene, packet, reports, report)
    # registered_view has checked each face range against the original triangle
    # order. Pass those ordinals through to Render without bloating Viewer HTML.
    faces = {item["id"]: item["triangle_faces"] for item in reports["observation"]["instances"]}
    current = replace(current, parts=tuple(
        replace(part, facts=dict(part.facts, triangle_faces=faces[part.facts["mechanical"]["instance"]]))
        if part.part_class == "MECHANICAL" else part for part in current.parts))
    keys = ("report_sha256", "assembly_sha256", "assembly_id", "pose_id", "query_id", "input_id", "observation_id",
            "by_path", "status", "fit_status", "gauge_status", "state", "positions", "roles", "unresolved_pairs",
            "scope", "coverage", "frame")
    return current, {key: report[key] for key in keys}


def load(run: Path, mechanical: Path | None, *, allow_export: bool) -> tuple[ViewerScene, dict]:
    """Accept only a completed optical run, never a preview package or caller-supplied scene."""
    if allow_export is not True:
        raise ValueError("rendering requires --allow-export and rights to all geometry and evidence")
    if not isinstance(run, (str, Path)):
        raise ValueError("expected an optical run directory")
    from os_optics.viewer import OPTICAL_VIEW, load_view

    results = workflow._verified_run(Path(run))
    scene = load_view(Path(run))
    if (scene.view_kind != OPTICAL_VIEW or scene.frame != "PROJECT_DESIGN_FRAME"
            or "mechanical" in scene.identity or any(m.preview_ranges for p in scene.parts for m in p.meshes)):
        raise ValueError("expected an unmodified optical run view without restricted assembly previews")
    manifest = results.manifest
    identity = results.identity()
    scene_hash = manifest["optical_view"]["scene_content_hash_osc1"]
    if (scene.identity["scene_content_hash"] != scene_hash
            or any(scene.identity[k] != identity[k] for k in ("project_hash", "engine_input_hash"))):
        raise ValueError("optical scene changed after verification")
    evidence = None
    if mechanical is not None:
        try:
            scene, evidence = _attach(scene, results, Path(mechanical))
        except (KeyError, IndexError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError(f"invalid mechanical check evidence: {exc}") from exc
    return scene, dict(run=identity, scene_content_hash=scene_hash,
                       optical_status=manifest["status"]["validation_status"],
                       later_attempt_present=results.later_attempt is not None, mechanical=evidence)
