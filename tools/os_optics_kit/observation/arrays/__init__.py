"""Finite air-side planar arrays, with a native Project and a separate geometric evidence map.

Use ``array_frames`` for placement alone and ``build_array`` for an editable native model.
Neither call runs the engine. The Project, group and logical-member maps refer to the same snapshot.
"""

from __future__ import annotations

from copy import deepcopy
import math

from . import layout, native
from .frames import Record, array_frames as _placement_frames, check_keys, extra_frame, integer, mirror_point, number
from .packing import MAX_ARRAY_CELLS, Assembly

__all__ = ["array_estimate", "array_example", "array_frames", "build_array", "mirror_point"]

_COMMON = {"kind", "board", "source", "image", "transform", "azimuth_deg", "tile_limit", "overrides",
           "additional_sources", "monitors", "baffles", "targets", "compute_budget", "valid_band_nm"}


def array_example(kind: str = "layers") -> Record:
    """A fresh, editable example, independent of all measurement policies."""
    spec: Record = {
        "kind": kind, "counts": [9, 9], "pitch_mm": .8, "reflectance": .95,
        "source": {"center_mm": [-3., -2.5, -5.], "size_mm": [.25, .25], "angular_law": "LAMBERTIAN",
                   "sample_count": 1024, "seed": 7, "wavelength_nm": 550, "power_w": .001},
        "image": {"id": "IMG", "size_mm": [8., 8.]},
    }
    if kind == "layers":
        spec.update(depth_mm=.9, width_mm=.03, separation_mm=1.05, back_reflectance=.95)
    elif kind == "channels":
        spec.update(depth_mm=.98, opening_mm=.63, back_reflectance=0.)
    else:
        raise ValueError("array example kind must be layers or channels")
    return spec


def _tile_limit(spec: Record) -> int:
    limit = integer(spec.get("tile_limit", MAX_ARRAY_CELLS), "tile_limit")
    if limit > MAX_ARRAY_CELLS:
        raise ValueError(f"native member arrays support up to {MAX_ARRAY_CELLS} cells per tile")
    return limit


def array_frames(spec: Record) -> dict[str, Record]:
    """Place frames and describe nominal group normals without building the optical model."""
    frames = _placement_frames(spec)
    if spec.get("kind") in ("layers", "channels"):
        frames["board"]["lattice"] = layout.lattice(spec, frames["board"])
    return frames


def array_estimate(spec: Record) -> Record:
    """Constant work per group or source. No member enumeration, placement, validation run or tracing."""
    if not isinstance(spec, dict) or spec.get("kind") not in ("layers", "channels"):
        raise ValueError("kind must be layers or channels")
    if spec["kind"] == "channels":
        nx, ny = layout.counts(spec)
        sizes = [nx*ny]
    elif "layers" in spec:
        groups = spec["layers"]
        if not isinstance(groups, list) or not groups or not all(isinstance(g, dict) for g in groups):
            raise ValueError("layers needs one or more strip groups")
        sizes = [integer(g.get("count"), "count") for g in groups]
    else:
        sizes = list(layout.counts(spec))
    limit = _tile_limit(spec)
    n = sum(sizes)
    samples = rays = 0
    others = spec.get("additional_sources", [])
    if not isinstance(others, list):
        raise ValueError("additional_sources must be an array")
    for src in ([spec["source"]] if spec.get("source") is not None else []) + others:
        if not isinstance(src, dict) or not isinstance(src.get("spectral_lines", []), list):
            raise ValueError("expected a source object with optional spectral_lines")
        count = integer(src.get("sample_count", 1024), "sample_count")
        samples += count
        rays += count * len(src.get("spectral_lines", [src]))
    return {"requested_members": n, "tile_limit": limit,
            "tiles_at_full_utilization": sum((size + limit - 1)//limit for size in sizes),
            "max_tiles": n, "max_physical_surfaces": 16*n, "max_member_pairs": n*(n-1)//2,
            "source_samples": samples, "spectral_rays": rays,
            "cost_basis": "Before clipping, compare ideal packing with one native tile per member. "
                          "Surface maximum uses the native limit. Pair count precedes spatial filtering. "
                          "No estimate of branches, runtime or peak memory."}


def _sources(spec: Record, frames: dict[str, Record]) -> tuple[list[Record], dict[str, Record]]:
    items = spec.get("additional_sources", [])
    if not isinstance(items, list):
        raise ValueError("additional_sources must be an array")
    sources, records = [], {}
    if "source" in frames:
        sources.append(native.source(spec["source"], frames["source"]))
        records[frames["source"]["id"]] = frames["source"]
    for item in items:
        if not isinstance(item, dict) or not item.get("id") or item["id"] in records:
            raise ValueError("every additional source needs its own unique id")
        plane = _placement_frames({**spec, "source": item, "image": None})["source"]
        sources.append(native.source(item, plane))
        records[plane["id"]] = plane
    return sources, records


def _planes(spec: Record, frames: dict[str, Record]) -> list[Record]:
    observations = []
    if "image" in frames:
        observations.append(native.observation(spec.get("image", {}), frames["image"]))
    for key in ("monitors", "baffles"):
        items = spec.get(key, [])
        if not isinstance(items, list):
            raise ValueError(f"{key} must be an array of planes")
        if items:
            local = array_frames({"board": spec.get("board", {})})["board"]
            for item in items:
                check_keys(item, native.PLANE_KEYS, key)
                plane = extra_frame(item, spec.get("transform", {}), local)
                observations.append(native.observation(item, plane, baffle=key == "baffles"))
    names = [o["observation_id"] for o in observations]
    if len(set(names)) != len(names):
        raise ValueError("the receiver, monitors and baffles need unique ids")
    return observations


def _estimate(assembly: Assembly, emitters: list[Record], planes: int) -> Record:
    samples = sum(s["sampling"]["sample_count"] for s in emitters)
    lines = sum(len(s.get("spectral_lines", [s])) for s in emitters)
    rays = sum(s["sampling"]["sample_count"] * len(s.get("spectral_lines", [s])) for s in emitters)
    n = len(assembly.members)
    areas = [m["opening_area_mm2"] for m in assembly.members.values() if "opening_area_mm2" in m]
    return {"requested_members": n + len(assembly.dropped), "member_count": n,
            **({"open_channels": sum(a > 0 for a in areas), "opening_area_mm2": math.fsum(areas)} if areas else {}),
            "extra_edge_baffles": len(assembly.edge_planes),
            "clipped_count": len(assembly.clipped), "dropped_count": len(assembly.dropped),
            "tile_count": len(assembly.tiles), "tile_limit": assembly.limit,
            "largest_tile": max((t["counts"][0] * t["counts"][1] for t in assembly.tiles), default=0),
            "physical_surfaces": sum(len(m["surface_ids"]) for m in assembly.members.values()),
            "member_pairs": n*(n-1)//2, "other_tile_member_pairs": n*max(0, len(assembly.tiles)-1),
            "cost_basis": "Candidate solid pairs before spatial filtering. Lowering, contact tests and tracing "
                          "depend on geometry, engine version, branches and sampling. No runtime or peak memory bound.",
            "observation_planes": planes, "source_samples": samples, "spectral_lines": lines, "spectral_rays": rays,
            "one_crossing_payload_bytes": 57 * rays * planes,
            "payload_basis": "One crossing per launch per plane, six float64, one int64 and one flag. "
                             "Excludes branches, repeated crossings, histories, object overhead and serialization."}


def build_array(spec: Record) -> Record:
    """Build a native Project, stable logical ids, groups of physical surface ids and frame metadata.

    In the crossed shorthand, the values of a pair are for the X and Y families, respectively.
    A positive separation puts X at negative board z. For a general stack use explicit layers
    and a board size. A channels grid shares one depth. Element and film geometry is clipped at
    the board sides in the board frame. No tolerances, thresholds, or tracing are added.
    """
    if not isinstance(spec, dict) or spec.get("kind") not in ("layers", "channels"):
        raise ValueError("kind must be layers or channels")
    spec = deepcopy(spec)
    channels = spec["kind"] == "channels"
    allowed = layout.CHANNEL_KEYS if channels else ({"layers"} if "layers" in spec else layout.CROSSED_KEYS)
    check_keys(spec, _COMMON | allowed, "array")
    check_keys(spec.get("board", {}), native.POSE_KEYS, "board")
    if spec.get("source") is not None:
        check_keys(spec["source"], native.SOURCE_KEYS, "source")
    if spec.get("image") is not None:
        check_keys(spec["image"], native.PLANE_KEYS, "image")
    limit = _tile_limit(spec)
    frames = array_frames(spec)
    board = frames["board"]
    if "size_mm" not in board:
        raise ValueError("give board.size_mm for explicit layers or counts and pitch_mm for the regular lattice")
    sources, source_frames = _sources(spec, frames)
    emitters = [s["source_model"] for s in sources]
    wavelengths = [line["wavelength_nm"] for s in emitters for line in s.get("spectral_lines", [s])]
    observations = _planes(spec, frames)
    overrides = spec.get("overrides", {})
    if not isinstance(overrides, dict):
        raise ValueError("overrides maps stable member names to local parameter changes")
    coatings = native.Coatings(wavelengths, spec.get("valid_band_nm"))
    assembly = Assembly(board, coatings, limit, dict(overrides))
    place = layout.channels if channels else layout.layers
    place(spec, assembly, number(spec.get("azimuth_deg", 0.), "azimuth_deg"))
    if assembly.overrides:
        raise ValueError(f"unknown members in overrides: {', '.join(sorted(assembly.overrides))}")
    if assembly.bounds:
        board["z_range_mm"] = [min(assembly.bounds), max(assembly.bounds)]
    if assembly.edge_planes:
        names = {o["observation_id"] for o in observations}
        if names & {o["observation_id"] for o in assembly.edge_planes}:
            raise ValueError("observation id conflicts with a generated EDGE baffle")
        observations.extend(assembly.edge_planes)
    if set(source_frames) & {part["instance_id"] for part in assembly.components}:
        raise ValueError("source id conflicts with a generated array tile id")
    project: Record = {"schema": "opensci.project", "project_schema_version": "2.0",
                       "design_intent": "OPTICAL_SYSTEM", "components": [*sources, *assembly.components],
                       "observations": observations, "targets": spec.get("targets", [])}
    if assembly.models:
        project["optical_models"] = assembly.models
    if coatings.coatings:
        project["model_coatings"] = list(coatings.coatings.values())
    if "compute_budget" in spec:
        project["compute_budget"] = spec["compute_budget"]
    scope = [
        "Geometric surfaces in air. R and T are power fractions. The remainder is coating absorption. "
        "No refractive substrate, internal reflection, diffraction or scattering model.",
        "The mirrored plane is a geometric reference. A receiver records crossings, not a camera image.",
    ]
    if channels:
        scope.append("The design boxes locate the channel wall sections. Zero-thickness black entrance and exit "
                     "films cover the surrounding carrier out to the cell boundaries. Tile envelopes cover the films. "
                     "These boxes do not describe a machined solid.")
        if assembly.edge_planes:
            scope.append("Additional black edge segments beyond the native per-member surface limit are finite "
                         "absorbing baffles. Their ids are listed on the affected members.")
    else:
        scope.append("A zero-width sheet has one optical surface. Its native drawing box has width "
                     "0.01 times the smaller of pitch and depth. Finite-width slats have black edges.")
    if any(p["point_approximation"] for p in source_frames.values()):
        scope.append("An omitted source size is represented by the small square reported in its source frame.")
    return {"spec": deepcopy(spec), "project": project, "frames": frames, "source_frames": source_frames,
            "groups": assembly.groups, "group_planes": assembly.group_planes, "members": assembly.members,
            "face_sets": assembly.face_sets,
            "tiles": assembly.tiles, "clipped": assembly.clipped, "dropped": assembly.dropped,
            "estimate": _estimate(assembly, emitters, len(observations)), "assumptions": scope}
