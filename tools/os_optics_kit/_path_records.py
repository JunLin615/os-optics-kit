"""Finite DESIGN-frame observations from the Engine. Keep one row per ray and branch."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .geometry3d import add, cross, dot, scale


def text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError(f"{name} must be a nonblank printable string")
    return value


def number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("expected a finite real number")
    return float(value)


def index(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("expected a nonnegative integer index")
    return value


def vector(value: Any, size: int = 3) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError(f"expected {size} coordinates")
    return [number(x) for x in value]


def checked_frame(value: object) -> dict:
    if not isinstance(value, dict) or set(value) != {"origin", "x", "z"}:
        raise ValueError("frame requires origin, x and z in assembly coordinates")
    result = {key: vector(v) for key, v in value.items()}
    x, z = result["x"], result["z"]
    if max(abs(math.hypot(*a) - 1) for a in (x, z)) > 1e-9 or abs(dot(x, z)) > 1e-9:
        raise ValueError("frame x and z must be perpendicular unit vectors")
    return result


def fields(row, *names):
    return {k: row[k] for k in names if k in row}


@dataclass
class Record:
    ray: dict
    vertices: list
    reason: str | None = None
    opl: list = field(default_factory=list)
    # One departure per finite leg. A joined prefix can have directions even when its child lacks them.
    departures: list = field(default_factory=list)


def _join(record: Record, branches: dict) -> Record:
    """Walk up *local* paths. The branch can start in the middle of a parent, even on a repeated face."""
    child = record
    ray = record.ray.copy()
    vertices = record.vertices
    surfaces = ray["surface_ids"]
    events = ray.get("events", [])
    departures = record.departures
    lineage = [ray["path_id"]]
    while (parent_id := child.ray["parent_path_id"]) is not None:
        if parent_id in lineage:
            raise ValueError(f"cycle in branch ancestry at {parent_id}")
        parent = branches.get((parent_id, ray.get("ray_index")))
        if parent is None:
            return Record(ray, [], "missing_parent_ray")
        if any(parent.ray.get(k) != ray.get(k) for k in ("source_id", "wavelength_nm", "spectral_index", "launch_offset")):
            return Record(ray, [], "parent_ray_mismatch")
        if not vertices or not surfaces[0]:
            return Record(ray, [], "missing_branch_point")
        # A returning beam may hit the same surface at the same XYZ. Compare the accumulated
        # optical length when defined. A grating can leave later optical lengths undefined.
        length = child.opl[0] if child.opl else None
        matches = [
            i for i, p in enumerate(parent.vertices)
            if parent.ray["surface_ids"][i] == surfaces[0] and math.dist(p, vertices[0]) <= 1e-7
            and (length is None or not parent.opl or parent.opl[i] is None
                 or math.isclose(length, parent.opl[i], rel_tol=0, abs_tol=1e-7))
        ]
        if len(matches) != 1:
            return Record(ray, [], "ambiguous_branch_point" if matches else "disconnected_branch")
        i = matches[0]
        if "physical" in ray:
            # The split point closes the parent's incoming leg and starts the child's outgoing leg.
            # Either side can be a reference axis. Never inherit flags from a later parent segment.
            before, after = parent.ray["physical"], ray["physical"]
            ray["physical"] = before[:i] + [before[i] and after[0]] + after[1:]
        vertices = parent.vertices[:i] + vertices
        surfaces = parent.ray["surface_ids"][:i] + surfaces
        events = parent.ray.get("events", [])[:i] + events
        departures = parent.departures[:i] + departures
        lineage.append(parent_id)
        child = parent
    ray.update(surface_ids=surfaces, ancestry=lineage[::-1])
    if events:
        ray["events"] = events
    return Record(ray, vertices, record.reason, departures=departures)


def _beam_termination(ray: dict, surfaces: list) -> None:
    """A pupil sample removed upstream cannot inherit the chief's later detector or escape."""
    end = ray["end"]
    terminal = ray.get("termination_surface_id")
    last = surfaces[-1] if surfaces else None
    if (end == "NOT_FOLLOWED" or (terminal is not None and last != terminal)
            or (end == "STOPPED_AT_SURFACE" and
                (terminal is None or ray.get("end_surface_id") != terminal))):
        ray.update(path_termination=ray["termination"], path_termination_surface_id=terminal,
                   termination=end, termination_surface_id=ray.get("end_surface_id"))


def _indexed(paths: list) -> dict:
    result = {}
    for path in paths:
        key = text(path["path_id"], "path_id")
        text(path["source_id"], "source_id")
        text(path["termination"], "termination")
        if key in result:
            raise ValueError(f"duplicate path_id: {key}")
        if path["parent_path_id"] is not None:
            text(path["parent_path_id"], "parent_path_id")
        result[key] = path
    return result


def beam_records(doc: dict, metadata: dict, join: bool):
    if doc["schema_version"] not in ("2.0", "2.1") or (doc["length_unit"], doc["frame"]) != ("mm", "DESIGN"):
        raise ValueError("expected opensci.ray_data 2.0 or 2.1 in DESIGN mm")
    recording = doc.get("recording", "full")
    if recording not in ("full", "summary"):
        raise ValueError("unknown ray recording level")
    metadata.update(kind="ray_data", recording=recording, pupil_sampling={}, recorded_roots=0,
                    **fields(doc, "input_hash", "trace_hash", "status", "message", "schema_version"))
    if doc["status"] != "TRACED":
        if doc["status"] != "NOT_TRACED" or doc["paths"]:
            raise ValueError("inconsistent ray_data trace status")
        return
    branches = {}
    for pid, path in _indexed(doc["paths"]).items():
        pupil = path["pupil"]
        n = index(pupil["ray_count"])
        rays = pupil["rays"] if recording == "full" else []
        if recording == "summary" and pupil.get("rays"):
            raise ValueError("a summary recording cannot contain pupil rays")
        if path["parent_path_id"] is None:
            metadata["recorded_roots"] += len(rays) + 1
        metadata["pupil_sampling"][pid] = dict(
            recorded=len(rays), **fields(pupil, "ray_count", "ring_count", "points_per_ring", "power_weight_per_ray")
        )
        for sample in [path["chief"], *rays]:
            k = 0 if sample is path["chief"] else index(sample["ray_index"])
            if (pid, k) in branches or k > n:
                raise ValueError(f"duplicate or out-of-range ray_index at {pid}/{k}")
            points = [vector(p) for p in sample["points_mm"]]
            surfaces = sample["surface_ids"]
            opl = sample.get("opl_mm", [])
            if not isinstance(surfaces, list) or len(points) != len(surfaces) or (opl and len(opl) != len(points)):
                raise ValueError(f"misaligned points and surface history at {pid}/{k}")
            if k and sample["end"] not in ("PATH_END", "STOPPED_AT_SURFACE", "NOT_FOLLOWED"):
                raise ValueError(f"invalid pupil end at {pid}/{k}")
            if k and "launch_offset" in sample:
                vector(sample["launch_offset"], 2)
            departures: list = [None] * (len(points) - 1)
            if "directions" in sample:
                if len(sample["directions"]) != len(points):
                    raise ValueError(f"misaligned directions at {pid}/{k}")
                departures = [vector(d) for d in sample["directions"][:-1]]
            ray = dict(
                id=f"{pid}/{k}", path_id=pid, parent_path_id=path["parent_path_id"], ray_index=k,
                source_id=path["source_id"], wavelength_nm=path["wavelength_nm"], surface_ids=surfaces,
                termination=path["termination"], counted=None,
                **fields(path, "termination_surface_id", "source_component_id", "spectral_index",
                         "branch_kind", "branch_surface_id"),
                **fields(sample, "launch_offset", "ring_index", "ring_position_index", "end", "end_surface_id",
                         "next_surface_id", "counted_with_chief"),
            )
            if k:
                _beam_termination(ray, surfaces)
            elif doc["schema_version"] == "2.1":
                physical = sample.get("physical")
                if (not isinstance(physical, list) or len(physical) != len(points)
                        or any(not isinstance(flag, bool) for flag in physical)):
                    raise ValueError(f"expected one physical flag per chief point at {pid}")
                ray["physical"] = physical
            reason = "not_followed" if sample.get("end") == "NOT_FOLLOWED" else None
            branches[pid, k] = Record(ray, points, reason, opl, departures)
    for record in branches.values():
        yield _join(record, branches) if join else record


def pupil_records(doc: dict, metadata: dict, observation: str | None, join: bool):
    metadata.update(kind="trace_system_pupil", issues=doc.get("issues", []), recorded_launches=len(doc["rays"]),
                    pupil=fields(doc, "kind", "source_id", "configuration_id", "entrance_pupil_z_mm",
                                 "entrance_pupil_radius_mm", "stop_surface_id", "primary_wavelength_nm"))
    for j, sample in enumerate(doc["rays"]):
        common = dict(sample_index=j, source_id=doc["source_id"], wavelength_nm=sample["wavelength_nm"],
                      pupil_coordinate=vector(sample["pupil_coordinate"], 2), origin_mm=vector(sample["origin_mm"]),
                      **fields(sample, "inside_system_aperture", "reference_only", "spectral_weight", "direction"))
        paths = _indexed(sample["paths"])
        crossings: dict[str, list] = {pid: [] for pid in paths}
        for hit in sample["observations"]:
            if hit["path_id"] not in paths or not isinstance(hit["counted"], bool):
                raise ValueError("observation must identify a traced path and its counted flag")
            crossings[hit["path_id"]].append(hit)
        if not paths:
            yield Record(dict(id=f"{j}/missing", path_id=None, counted=None, **common), [], "missing_trace")
        branches = {}
        for pid, path in paths.items():
            if path["wavelength_nm"] != common["wavelength_nm"] or path["source_id"] != common["source_id"]:
                raise ValueError(f"source or wavelength mismatch at {pid}")
            hits = [h for h in crossings[pid] if h["observation_id"] == observation]
            ray = dict(id=f"{j}/{pid}", path_id=pid, parent_path_id=path["parent_path_id"],
                       termination=path["termination"], observations=crossings[pid],
                       counted=any(h["counted"] for h in hits) if hits else None,
                       **common, **fields(path, "termination_surface_id", "spectral_index", "branch_kind",
                                         "branch_surface_id", "lineage"))
            vertices: list = []
            surfaces = [path.get("branch_surface_id")]
            events = []
            segments = path["segments"]
            for i, seg in enumerate(segments):
                start = vector(seg["start_mm"])
                if not vertices:
                    if path["parent_path_id"] is None and math.dist(start, common["origin_mm"]) > 1e-7:
                        raise ValueError(f"launch mismatch at {pid}")
                    vertices.append(start)
                elif math.dist(start, vertices[-1]) > 1e-7:
                    raise ValueError(f"discontinuous segments at {pid}")
                if seg["end_mm"] is None:
                    if i != len(segments) - 1 or seg["end_surface_id"] is not None:
                        raise ValueError(f"missing segment endpoint at {pid}")
                    ray["open_tail"] = True
                    break
                vertices.append(vector(seg["end_mm"]))
                surfaces.append(seg["end_surface_id"])
                events.append(seg["end_event"])
            ray.update(surface_ids=surfaces, events=events)
            branches[pid, None] = Record(ray, vertices)
        for record in branches.values():
            yield _join(record, branches) if join else record


def crossing_records(doc: dict, metadata: dict, spans: dict):
    """Project each recorded crossing on its own line, only across the user's declared straight span."""
    if not isinstance(spans, dict) or not spans:
        raise ValueError("crossing_spans needs a normal-offset pair per observation")
    metadata.update(kind="sampled_light", crossing_spans=spans, issues=doc.get("issues", []), samples=[],
                    execution=doc.get("outcome", {}).get("execution"),
                    **fields(doc.get("manifest", {}), "engine_version", "engine_build_id", "input_hash", "trace_hash"))
    planes = {p["observation_id"]: p for p in doc["observations"]}
    if len(planes) != len(doc["observations"]) or not spans.keys() <= planes.keys():
        raise ValueError("missing or duplicate observation_id")
    for name, offsets in spans.items():
        text(name, "observation_id")
        bounds = vector(offsets, 2)
        if bounds[0] == bounds[1]:
            raise ValueError("crossing span needs two distinct offsets")
        obs = planes[name]
        plane = obs["plane"]
        frame = checked_frame(dict(origin=plane["origin_mm"], x=plane["u_axis"], z=plane["normal"]))
        u, n, v = frame["x"], frame["z"], vector(plane["v_axis"])
        # ObservationPlaneFrame always resolves origin and axes in DESIGN. pose_frame records
        # how the Project specified the pose, so a device attachment needs no second transform.
        if plane["pose_frame"] not in ("DESIGN", "DEVICE_LOCAL") or math.dist(cross(n, u), v) > 1e-9:
            raise ValueError("crossing plane must have right-handed DESIGN axes")
        absorbing = plane.get("absorbing", False)
        extent = plane.get("absorbing_extent", "NONE")
        if not isinstance(absorbing, bool) or extent not in ("NONE", "ACTIVE_AREA", "UNBOUNDED_PLANE"):
            raise ValueError("invalid observation plane absorption")
        for group, light in enumerate(obs["sampled_light"]):
            c = light["crossings"]
            count = index(light["sample_count"])
            columns = ("sample_index", "u_mm", "v_mm", "direction_u", "direction_v", "direction_n", "counted")
            if any(len(c[k]) != index(light["crossing_count"]) for k in columns):
                raise ValueError("misaligned sampled_light crossings")
            if "counted_crossing_count" in light and index(light["counted_crossing_count"]) != sum(c["counted"]):
                raise ValueError("inconsistent counted crossing total")
            common = dict(observation_id=name, source_id=text(light["source_id"], "source_id"), wavelength_nm=light["wavelength_nm"],
                          spectral_index=index(light["spectral_index"]), path_id=None, termination=None)
            metadata["samples"].append({
                **common, **fields(plane, "pose_frame", "device_id", "absorbing", "absorbing_extent"),
                **fields(light, "sample_count", "samples_traced", "crossing_count", "counted_crossing_count"),
            })
            seen = set()
            for i, sample_index in enumerate(c["sample_index"]):
                if index(sample_index) >= count or not isinstance(c["counted"][i], bool):
                    raise ValueError("invalid crossing sample index or counted flag")
                seen.add(sample_index)
                x, y, du, dv, dn = (number(c[k][i]) for k in columns[1:-1])
                position = add(frame["origin"], add(scale(u, x), scale(v, y)))
                direction = add(add(scale(u, du), scale(v, dv)), scale(n, dn))
                if abs(math.hypot(*direction) - 1) > 1e-9:
                    raise ValueError("crossing direction must have unit length")
                ray = dict(id=f"{name}/{group}/{i}", sample_index=sample_index, crossing_index=i, **common,
                           counted=c["counted"][i], position_mm=position, direction=direction)
                if not ray["counted"] or abs(dn) <= 1e-12:
                    yield Record(ray, [], "not_counted" if not ray["counted"] else "parallel_to_plane")
                elif (absorbing or extent != "NONE") and any(z / dn > 0 for z in bounds):
                    yield Record(ray, [], "past_absorber")
                else:
                    yield Record(ray, [add(position, scale(direction, t)) for t in sorted(z / dn for z in bounds)])
            for j in sorted(set(range(count)) - seen):
                yield Record(dict(id=f"{name}/{group}/missing/{j}", sample_index=j, counted=None, **common),
                             [], "missing_crossing")
