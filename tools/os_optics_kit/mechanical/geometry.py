"""Attach a checked OS Mech observation and finite probe results to an optical view.

The mesh is display data only. Every highlighted interval comes from a solid query.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from .._path_records import checked_frame, fields, index
from ..optical_paths import _digest

_STEEL = (0.32, 0.43, 0.55)
_AMBER = (0.9, 0.4, 0.1)
_TEAL = (0.03, 0.66, 0.64)
_CLIP = (0.91, 0.04, 0.28)
# Bound display buffer generation separately from the native measurement workflow.
_MAX_TRIANGLES = 2_000_000
_MAX_VERTICES = 3_000_000


def _registration(packet, reports, evidence):
    paths, assembly, observation = reports["paths"], reports["assembly"], reports["observation"]
    if (observation["schema"] != "os-mech/observation/1" or observation["subject"] != "assembly"
            or observation["coordinates"] != "world" or observation["winding"] != "ccw_outward"
            or packet["units"] != "mm" or any(report["units"] != "mm" for report in reports.values())):
        raise ValueError("expected a world-space OS Mech assembly observation, CCW outward, in mm")
    body = {k: v for k, v in observation.items() if k != "observation_id"}
    if observation["observation_id"] != "sha256:" + _digest(body):
        raise ValueError("OS Mech observation content changed")
    for key in ("assembly_id", "pose_id", "positions", "versions"):
        if any(report[key] != paths[key] for report in reports.values()):
            raise ValueError(f"inconsistent OS Mech {key}")
    if (any(evidence[k] != paths[k] for k in ("assembly_id", "pose_id", "query_id"))
            or evidence["observation_id"] != observation["observation_id"]
            or paths["input_id"] != "sha256:" + _digest(packet)):
        raise ValueError("stale OS Mech evidence or optical paths")
    instances = {item["id"]: item for item in assembly["instances"]}
    observed = observation["instances"]
    if (len(instances) != len(observed) or set(instances) != {item["id"] for item in observed}
            or instances.keys() != paths["roles"].keys()):
        raise ValueError("OS Mech occurrence mismatch")
    designs = {row["part"]: row["design_id"] for row in assembly["bom"]}
    for item in observed:
        name = item["id"]
        target = instances[name]
        if (target["frame"] != item["frame"] or target["part"] != item["part"]
                or designs[item["part"]] != item["design_id"]):
            raise ValueError(f"OS Mech observation differs from posed instance {name}")
    if (sum(len(i["triangles"]) for i in observed) > _MAX_TRIANGLES
            or sum(len(i["vertices_mm"]) for i in observed) > _MAX_VERTICES):
        raise ValueError("observation exceeds viewer mesh budget, reduce CAD detail or run without a view")

    # Mech resolves sub-tolerance axis roundoff. Use those axes in the inverse
    # map. Its observation vertices and interval endpoints already include the pose.
    frame = checked_frame(paths["frame"])
    original = checked_frame(packet["frame"])
    if frame["origin"] != original["origin"] or any(
        not np.allclose(frame[k], original[k], rtol=0, atol=3e-9) for k in ("x", "z")
    ):
        raise ValueError("probe frame differs from optical paths")
    x, z = frame["x"], frame["z"]
    rotation = np.column_stack((x, np.cross(z, x), z))

    def to_design(points):
        xyz = np.asarray(points)
        if xyz.ndim != 2 or xyz.shape[1] != 3 or xyz.dtype.kind not in "ifu":
            raise ValueError("expected numeric world coordinates")
        return (xyz - frame["origin"]) @ rotation

    return to_design


def _indices(item):
    """Keep original triangle and face order so a display pick can be rechecked by OS Mech."""
    triangles = item["triangles"]
    faces = item["triangle_faces"]
    if (len(faces) != len(triangles) or not triangles
            or any(len(t) != 3 or any(type(i) is not int for i in t) for t in triangles)):
        raise ValueError("invalid observation triangle indices")
    indices = np.asarray(triangles, dtype=np.int64)
    t = v = 0
    for face_id, face in enumerate(item["faces"]):
        end = t + index(face["triangle_count"])
        stop = v + index(face["vertex_count"])
        if (index(face["first_triangle"]) != t or index(face["first_vertex"]) != v
                or not t < end <= len(faces) or not v < stop <= len(item["vertices_mm"])
                or any(index(i) != face_id for i in faces[t:end])
                or indices[t:end].min() < v or indices[t:end].max() >= stop):
            raise ValueError("invalid observation face correspondence")
        t, v = end, stop
    if t != len(triangles) or v != len(item["vertices_mm"]):
        raise ValueError("incomplete observation face ranges")
    return indices


def _checks(reports):
    """Short per-occurrence drill-down. Keep full samples and motion witnesses in the reports."""
    checks = defaultdict(list)
    for check in reports["assembly"]["checks"]:
        record = fields(check, "id", "kind", "status", "reason", "minimum_mm", "gap_mm", "interference_mm3", "coverage")
        if "witness" in check:
            record["witness"] = fields(check["witness"], "t", "positions", "gap_mm", "interference_mm3")
        for a, b in (("left", "right"), ("right", "left")):
            checks[check[a]].append(dict(record, other=check[b]))
    for check in reports.get("gauges", {}).get("checks", []):
        for row in check["instances"]:
            record = fields(row, "status", "reason", "minimum_mm", "gap_mm", "interference_mm3", "lower_bound_mm")
            checks[row["instance"]].append(dict(record, kind="gauge", id=check["id"]))
    for rows in checks.values():
        rows.sort(key=lambda row: ("fail", "unknown", "pass").index(row["status"]))
    return checks


def _parts(reports, occurrences, to_design):
    from os_optics.viewer.model import ViewMesh, ViewPart

    checks = _checks(reports)
    paths, observation = reports["paths"], reports["observation"]
    for item in observation["instances"]:
        name = item["id"]
        role = paths["roles"][name]
        pairs = paths["by_instance"][name]["pairs"] if role == "obstacle" else {}
        rows = checks[name]
        status = "clear" if pairs else "unchecked"
        if pairs.get("unknown") or any(row["status"] == "unknown" for row in rows):
            status = "unknown"
        if any(row["status"] == "fail" for row in rows):
            status = "fail"
        if pairs.get("blocked"):
            status = "blocked"
        highlighted = status in ("blocked", "fail")
        binding = fields(occurrences.get(name, {}), "occurrence_id", "sku")
        data = dict(instance=name, part=item["part"], role=role, status=status, design_id=item["design_id"],
                    observation_id=observation["observation_id"], path_counts=pairs, check_count=len(rows),
                    checks=rows[:3], **binding)
        color = _AMBER if highlighted else (0.83, 0.64, 0.2) if status == "unknown" else _STEEL
        # Optical proxies and reference volumes can cover the actual run's optics.
        alpha = 1.0 if role == "obstacle" else 0.22
        mesh = ViewMesh(to_design(item["vertices_mm"]), _indices(item), color, alpha, "mechanical",
                        metallic=0.4, roughness=0.45)
        yield ViewPart(f"mech/part/{name}", "MECHANICAL", name, binding.get("sku"), (mesh,),
                       facts=dict(mechanical=data, highlighted=highlighted))


def _probes(packet, paths, to_design):
    from os_optics.viewer.model import ViewBeam, ViewMarker

    beams, markers = [], []
    vertices = {row["id"]: row["vertices_mm"] for row in packet["paths"]}
    rays = packet.get("metadata", {}).get("rays", {})
    for row in paths["paths"]:
        name = row["id"]
        points = np.array(vertices[name], dtype=float)  # already DESIGN mm
        wave = rays.get(name, {}).get("wavelength_nm")
        data = dict(path_id=name, status=row["status"])
        beams.append(ViewBeam(f"mech/path/{name}", _TEAL, wave, (("MECH_PATH", points),), facts=dict(mechanical=data)))
        for event in row["events"]:
            # An unknown probe has no confirmed entry or thickness.
            if event["status"] != "blocked":
                continue
            instance, segment = event["instance"], index(event["segment"])
            if paths["roles"][instance] != "obstacle" or segment >= len(points) - 1:
                raise ValueError("unexpected obstacle or segment in OS Mech path report")
            for hit in event["intervals"]:
                span = to_design([hit["entry_mm"], hit["exit_mm"]])
                entry, exit_ = span.tolist()
                detail = dict(data, instance=instance, segment=segment, thickness_mm=hit["thickness_mm"],
                              entry_mm=entry, exit_mm=exit_, position_mm=entry)
                i = len(markers)
                beams.append(ViewBeam(f"mech/clip/{i}", _CLIP, wave, (("MECH_CLIP", span),),
                                      facts=dict(mechanical=detail)))
                markers.append(ViewMarker(f"mech/entry/{i}", "MECHANICAL", f"{instance} · {name} [{segment}]",
                                          span[0], facts=dict(mechanical=detail)))
    return beams, markers


def registered_view(scene, *, packet, reports, evidence, occurrences):
    """Build a DESIGN-mm viewer scene from one authorized measurement and its observation."""
    try:
        from os_optics.viewer.mechanical import with_mechanics
    except ImportError as exc:
        raise ValueError("install OS Optics with mechanical viewer support or measure without a view") from exc

    try:
        to_design = _registration(packet, reports, evidence)
        parts = tuple(_parts(reports, occurrences, to_design))
        beams, markers = _probes(packet, reports["paths"], to_design)
    except (KeyError, IndexError, TypeError, OverflowError, AttributeError) as exc:
        raise ValueError(f"invalid OS Mech observation or probe evidence: {exc}") from exc
    return with_mechanics(scene, parts=parts, beams=beams, markers=markers, evidence=evidence)
