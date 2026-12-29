"""Export recorded optical paths as finite millimetre polylines for an assembly probe."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path

from . import workflow_common as wc
from ._path_records import Record, beam_records, checked_frame, crossing_records, index, number, pupil_records, text
from ._path_sequential import sequential_records
from ._version import __version__


class OpticalPathError(ValueError):
    """No deliverable geometry. The exclusions remain available in `metadata`."""

    def __init__(self, metadata: dict):
        super().__init__("no usable optical paths for this selection")
        self.metadata = metadata


def _digest(value) -> str:
    # Reject a non-finite input before hashing. The ordinary workflow JSON helper would replace it by null.
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _options(values, check):
    if values is None:
        return None
    if not isinstance(values, (tuple, list)) or not values:
        raise ValueError("provide a nonempty list for each requested selection")
    return [check(v) for v in values]


def _selection(row: Record, options: dict, meta: dict) -> str | None:
    ray, points = row.ray, row.vertices
    text(ray["id"], "path id")
    if number(ray["wavelength_nm"]) <= 0:
        raise ValueError("wavelength_nm must be positive")
    surfaces = ray.get("surface_ids", [])
    expected, target = options["expected_surfaces"] or meta.get("train"), options["observation_id"]
    for s in surfaces:
        if s is not None:
            text(s, "surface_id")
    train = [s for s in surfaces if s is not None and not s.startswith("observation/")]
    ray["sequence_complete"] = (None not in surfaces[1:] and train == expected) if expected and surfaces else None
    if row.reason:
        return row.reason
    if len(points) < 2:
        return "no_finite_segment"
    if row.departures:
        ray["directions_checked"] = 0
    for i, (a, b) in enumerate(zip(points, points[1:])):
        length = math.dist(a, b)
        if not math.isfinite(length) or length <= 2e-6:
            return "degenerate_segment"
        # A clipped chief can be replaced by a representative pupil ray between two points.
        # Check the actual legs, including only the inherited prefix up to each split.
        if row.departures and (direction := row.departures[i]) is not None:
            residual = math.dist(b, [x + length * d for x, d in zip(a, direction, strict=True)])
            ray["directions_checked"] += 1
            if not residual <= 1e-7:
                ray.update(segment=i, departure=direction,
                           direction_residual_mm=residual if math.isfinite(residual) else None)
                return "direction_mismatch"
    # A reference axis may be perfectly straight. Exclude the whole path rather than
    # attributing its termination or downstream surface history to a truncated chief.
    if False in ray.get("physical", ()):
        ray["first_nonphysical_point"] = ray["physical"].index(False)
        return "nonphysical_chief"
    if target:
        hit = "observation/" + target
        if hit not in surfaces or (meta["kind"] == "trace_system_pupil" and ray["counted"] is None):
            return "missing_observation"
        if ray["counted"] is False:
            return "not_counted"
        if expected:
            # Counting a monitor before skipping the rest of the train is no evidence of imaging.
            last = max((i for i, s in enumerate(surfaces) if s and not s.startswith("observation/")), default=-1)
            if surfaces.count(hit) != 1 or surfaces.index(hit) <= last:
                ray["sequence_complete"] = False
    if ray["sequence_complete"] is False:
        return "surface_sequence_mismatch"
    for setting, key in (("terminations", "termination"), ("wavelengths_nm", "wavelength_nm"), ("ray_indices", "ray_index")):
        if options[setting] and ray[key] not in options[setting]:
            return "filtered_" + key
    return None


def _sample(rows: list[Record], limit: int | None) -> set[int]:
    """Centre first, then farthest from the selected set in equal-length vertex space."""
    if limit is None or limit >= len(rows):
        return set(range(len(rows)))
    points = [[v for p in row.vertices for v in p] for row in rows]
    center = [math.fsum(x / len(rows) for x in col) for col in zip(*points, strict=True)]
    chosen = min(range(len(rows)), key=lambda i: math.dist(center, points[i]))
    selected: set[int] = set()
    distance = [math.inf] * len(rows)
    while len(selected) < limit:
        selected.add(chosen)
        for i, path in enumerate(points):
            distance[i] = -1 if i in selected else min(distance[i], math.dist(points[chosen], path))
        chosen = max(range(len(rows)), key=distance.__getitem__)
    return selected


def _packet(records, meta: dict, options: dict, frame: dict) -> dict:
    groups = defaultdict(list)
    excluded, paths, stats = [], [], []
    ids = set()
    rays = {}
    skipped = 0
    for row in records:
        ray = row.ray
        if ray["id"] in ids:
            raise ValueError(f"duplicate optical path id {ray['id']}")
        ids.add(ray["id"])
        reason = _selection(row, options, meta)
        if ray["counted"] and ray["sequence_complete"] is False:
            skipped += 1
        if reason:
            excluded.append(dict(ray, reason=reason))
        else:
            key = (ray["source_id"], ray["wavelength_nm"], ray["termination"], ray.get("observation_id"),
                   tuple(ray.get("surface_ids", [])), len(row.vertices))
            groups[key].append(row)
    for (source, wave, end, monitor, history, size), rows in groups.items():
        selected = _sample(rows, options["per_group"])
        stats.append(dict(source_id=source, wavelength_nm=wave, termination=end, observation_id=monitor,
                          surface_ids=list(history), vertices=size, eligible=len(rows), delivered=len(selected)))
        for i, row in enumerate(rows):
            if i not in selected:
                excluded.append(dict(row.ray, reason="sampled_out"))
                continue
            key = row.ray["id"]
            paths.append(dict(id=key, vertices_mm=row.vertices))
            rays[key] = row.ray
    evaluated = meta["kind"] == "trace_system_pupil" and options["observation_id"] and options["expected_surfaces"]
    coverage = dict(scope="finite_segments_only", continuous_beam="unchecked", convergence="unchecked",
                    records=len(ids), eligible=sum(g["eligible"] for g in stats), delivered=len(paths),
                    excluded=len(excluded), counted_without_full_train=skipped if evaluated else None, groups=stats,
                    by_reason=dict(Counter(e["reason"] for e in excluded)))
    meta.update(coverage=coverage, selection=options, rays=rays, excluded=excluded)
    # Snapshot the native rows. No mutable part of the packet aliases the caller's evidence.
    meta = json.loads(json.dumps(meta, allow_nan=False))
    if not paths:
        raise OpticalPathError(meta)
    return dict(schema="os-mech/polyline-set/1", units="mm", source=meta["source"], frame=frame,
                path_ids=list(rays), paths=paths, metadata=meta)


def optical_paths(record: dict, *, source: str, state: str, frame: dict,
                  expected_surfaces: Sequence[str] | None = None, observation_id: str | None = None,
                  terminations: Sequence[str] | None = None, wavelengths_nm: Sequence[float] | None = None,
                  ray_indices: Sequence[int] | None = None, per_group: int | None = None, join: bool = True,
                  project: dict | None = None, sequential: dict | None = None, crossing_spans: dict | None = None) -> dict:
    """Convert a native ray_data or trace_system_pupil dict to an os-mech/polyline-set/1 packet.

    Supply the optical state and the rigid map from DESIGN mm to assembly world. A supplied Project for a saved
    trace is a caller attribution only. For a direct train pass the Project as record and a sequential launch.
    For sampled_light pass simulation_result and signed offsets along each selected plane's normal in mm
    (crossing_spans). The caller establishes straight propagation across each span.

    The full ordered list of physical surface IDs excludes observation planes. An observation selection checks the
    counted flag where the pupil trace records one. Each branch and polarization remains a separate observation.
    A missing sequence requirement leaves completeness unchecked. OpticalPathError retains all exclusions.
    """
    placement = checked_frame(frame)
    if not isinstance(record, dict) or (project is not None and not isinstance(project, dict)):
        raise ValueError("expected a native JSON object")
    if record.get("length_unit", "mm") != "mm" or record.get("frame", "DESIGN") != "DESIGN":
        raise ValueError("native coordinates must be in DESIGN mm")
    if not isinstance(join, bool) or (per_group is not None and not index(per_group)):
        raise ValueError("join must be boolean and per_group a positive integer")
    if observation_id is not None:
        text(observation_id, "observation_id")
    options = dict(expected_surfaces=_options(expected_surfaces, lambda v: text(v, "surface_id")),
                   observation_id=observation_id, terminations=_options(terminations, lambda v: text(v, "termination")),
                   wavelengths_nm=_options(wavelengths_nm, number), ray_indices=_options(ray_indices, index),
                   per_group=per_group, join=join)
    if any(s.startswith("observation/") for s in options["expected_surfaces"] or []):
        raise ValueError("use observation_id separately from physical surfaces")
    if any(w <= 0 for w in options["wavelengths_nm"] or []):
        raise ValueError("wavelengths_nm must be positive")
    meta = dict(schema="os-optics-kit/optical-paths/1", kit_version=__version__,
                source=text(source, "source"), state=text(state, "state"), record_sha256=_digest(record),
                native_frame="DESIGN", frame_sha256=_digest(placement),
                project_sha256=_digest(project) if project is not None else None,
                project_binding="caller" if project is not None else "unavailable")
    if ray_indices is not None and record.get("schema") != "opensci.ray_data":
        raise ValueError("ray_indices selects chief and pupil samples of ray_data")
    if sequential is not None:
        if (record.get("schema") != "opensci.project" or project is not None or crossing_spans is not None
                or not join or not isinstance(sequential, dict)):
            raise ValueError("sequential takes a native Project and a launch object")
        if observation_id is not None and observation_id != sequential.get("observation_id"):
            raise ValueError("inconsistent sequential observation_id")
        meta.update(project_sha256=meta["record_sha256"], project_binding="traced", launch_sha256=_digest(sequential))
        records = sequential_records(record, sequential, meta)
    elif crossing_spans is not None:
        if expected_surfaces or observation_id or terminations or not join:
            raise ValueError("crossing_spans describes local straight spans and has no branch or train history")
        records = crossing_records(record, meta, crossing_spans)
    elif record.get("schema") == "opensci.ray_data":
        records = beam_records(record, meta, join)
    elif "rays" in record and "source_id" in record:
        records = pupil_records(record, meta, observation_id, join)
    else:
        raise ValueError("expected ray_data, trace_system_pupil, a sequential launch or sampled_light crossing spans")
    try:
        return _packet(records, meta, options, placement)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError(f"invalid optical record: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    def workflow():
        parser = wc.ArgumentParser(prog="os-optics-kit optical-paths", description=__doc__)
        parser.add_argument("input", type=Path, help="ray_data, pupil trace, Project or simulation_result JSON")
        parser.add_argument("--source", required=True, help="original optical evidence identifier")
        parser.add_argument("--state", required=True, help="optical configuration or operating state")
        parser.add_argument("--frame", required=True, help="DESIGN to world {origin,x,z} JSON or @FILE")
        parser.add_argument("--project", type=Path, help="record caller-attributed Project digest for saved traces")
        parser.add_argument("--observation-id", help="require this monitor, counted for system pupil traces")
        parser.add_argument("--expected-surfaces", help="ordered physical surface IDs as JSON array or @FILE")
        parser.add_argument("--termination", dest="terminations", action="append", help="native termination, repeatable")
        parser.add_argument("--wavelength-nm", dest="wavelengths_nm", action="append", type=float, help="repeatable")
        parser.add_argument("--ray-index", dest="ray_indices", action="append", type=int, help="ray_data, 0 chief, repeatable")
        parser.add_argument("--per-group", type=int, help="positive sample limit per optical route and wavelength")
        parser.add_argument("--branch-local", action="store_true", help="keep branch-local segments without parent prefixes")
        parser.add_argument("--sequential", help="direct launch request JSON or @FILE for a Project")
        parser.add_argument("--crossing-spans", help="monitor to signed normal offsets (mm) JSON or @FILE")
        parser.add_argument("--out", type=Path, required=True, help="destination packet")
        args = vars(parser.parse_args(argv))
        path, out = args.pop("input"), args.pop("out")
        inputs = [path]
        if args["project"] is not None:
            inputs.append(args["project"])
            args["project"] = wc.read_json(args["project"])
        for key in ("frame", "sequential", "crossing_spans", "expected_surfaces"):
            raw = args[key]
            if raw is not None:
                if raw.startswith("@"):
                    inputs.append(Path(raw[1:]))
                    args[key] = wc.read_json(inputs[-1])
                else:
                    args[key] = json.loads(raw)
        if out.resolve() in {item.resolve() for item in inputs}:
            raise ValueError("the output would overwrite an input")
        try:
            packet = optical_paths(wc.read_json(path), join=not args.pop("branch_local"), **args)
        except OpticalPathError as exc:
            raise wc.WorkflowError("NO_OPTICAL_PATHS", str(exc), metadata=exc.metadata) from None
        except ValueError as exc:
            raise wc.WorkflowError("OPTICAL_PATHS_INVALID", str(exc)) from None
        wc.write_json_atomic(out, packet)
        coverage = packet["metadata"]["coverage"]
        return dict(status="COMPLETED", out=str(out), record_sha256=packet["metadata"]["record_sha256"],
                    coverage={k: v for k, v in coverage.items() if k != "groups"})

    return wc.emit(workflow)
