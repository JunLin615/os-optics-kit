"""Project sampled finite segments over a registered frame without testing mesh depth.

Keep the original frame intact for geometry picks. Project confirmed material intervals
separately so an overlapping probe cannot hide them or win a tie at the same depth.
"""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_right
from pathlib import Path

import numpy as np

_ALPHA = {"PRIMARY": .95, "SECONDARY": .66, "PUPIL": .52, "SECONDARY_PUPIL": .30,
          "MECH_PATH": .64, "MECH_CLIP": 1.0}


def _optical_runs(beam, source):
    """Recover original (non-consecutive) pupil indices even when a ray spans several role runs."""
    runs = iter(enumerate(beam.runs))
    for ray in (source.chief_ray, *source.pupil_rays):
        start = 0
        while start < len(ray.points_mm) - 1:
            item = next(runs, None)
            if item is None:
                raise ValueError(f"incomplete Viewer runs for {beam.beam_id}")
            index, (role, points) = item
            if len(points) < 2 or not np.array_equal(points, ray.points_mm[start:start + len(points)]):
                raise ValueError(f"Viewer run differs from optical ray for {beam.beam_id}")
            if role != "REFERENCE":  # Behind an obstruction this is only a construction axis.
                yield index, role, points, dict(ray_index=ray.ray_index, first_segment=start,
                                                source_element_id=source.source_element_id)
            start += len(points) - 1
    if next(runs, None) is not None:
        raise ValueError(f"unexpected extra Viewer runs for {beam.beam_id}")


def _select(scene, rays, paths):
    if rays not in ("viewer", "chief", "checked"):
        raise ValueError("choose viewer, chief or checked rays")
    sources = {b.path_id: b for b in scene.source_scene.beam_paths}
    selected = set(paths)
    found = set()
    layers: dict[str, list] = {"paths": [], "clips": []}
    count = 0
    for beam in scene.beams:
        mech = beam.facts.get("mechanical")
        if (rays == "checked") != bool(mech):
            continue
        path_id = mech["path_id"] if mech else beam.beam_id
        if selected and path_id not in selected:
            continue
        if mech:
            runs = ((i, role, points, dict(mechanical=mech, first_segment=mech.get("segment", 0)))
                    for i, (role, points) in enumerate(beam.runs))
        else:
            runs = _optical_runs(beam, sources[path_id])
        for index, role, points, info in runs:
            if rays == "chief" and info["ray_index"] != 0:
                continue
            count += len(points) - 1
            if count > 1_000_000:
                raise ValueError("over one million ray segments, narrow the path selection")
            if role not in _ALPHA or not np.isfinite(points).all():
                raise ValueError(f"invalid Viewer run for {path_id}")
            found.add(path_id)
            row = dict(beam_id=beam.beam_id, path_id=path_id, run=index, role=role, wavelength_nm=beam.wavelength_nm,
                       count=len(points) - 1, **info)
            layers["clips" if role == "MECH_CLIP" else "paths"].append((row, points, beam.rgb))
    if selected - found:
        raise ValueError(f"no finite {rays} ray for {sorted(selected - found)!r}")
    if rays == "checked" and not found:
        raise ValueError("checked rays require mechanical evidence with probes")
    return layers


def _project(output, layer, runs, camera, size, call):
    total = sum(row["count"] for row, _, _ in runs)
    segments = np.empty((total, 2, 3))
    colors = np.empty((total, 3))
    alpha = np.empty(total)
    waves = np.empty(total)
    first = 0
    for row, points, rgb in runs:
        row["first"] = first
        span = slice(first, first + row["count"])
        segments[span, 0], segments[span, 1] = points[:-1], points[1:]
        c = np.asarray(rgb)
        colors[span] = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055)**2.4)
        waves[span] = row["wavelength_nm"] or 0
        alpha[span] = _ALPHA[row["role"]]
        first = span.stop
    if len(runs) == 1:
        alpha[:] = 1.
    folder = output / layer
    folder.mkdir()
    rows = json.dumps([row for row, _, _ in runs], allow_nan=False, indent=2).encode()
    (folder / "rows.json").write_bytes(rows)
    request = dict(op="paths", out=layer, camera=camera, size=list(size), max_pixels=size[0]*size[1],
                   blend="opaque", source={"rows_sha256": hashlib.sha256(rows).hexdigest()})
    arrays = dict(segments_mm=segments, colors=colors)
    if np.all(waves > 0):
        arrays["wavelength_nm"] = waves
    for name, data in arrays.items():
        request[name] = f"{layer}/{name}.npy"
        np.save(output / request[name], data, allow_pickle=False)
    return call(request), alpha


def _compose(rgb, folder, alpha):
    index = np.load(folder / "segment.npy", allow_pickle=False)
    if index.shape != rgb.shape[:2] or index.min() < -1 or index.max() >= len(alpha):
        raise ValueError("unexpected OS Render path indices")
    mask = index >= 0
    linear = np.load(folder / "linear.npy", mmap_mode="r", allow_pickle=False)[mask]
    srgb = np.where(linear <= .0031308, linear * 12.92, 1.055 * linear**(1/2.4) - .055)
    opacity = alpha[index[mask], None]
    rgb[mask] = np.rint(255 * srgb.clip(0, 1) * opacity + rgb[mask] * (1 - opacity))
    if folder.name == "clips":
        # Highlight halo only. The exact queryable sample cells remain in segment.npy.
        pad = np.pad(mask, 1)
        border = (pad[1:-1, :-2] | pad[1:-1, 2:] | pad[:-2, 1:-1] | pad[2:, 1:-1]) & ~mask
        rgb[border] = .25 * rgb[border] + [175, 7, 55]


def _markers(rgb, scene, runs, camera, size, call):
    eye = np.asarray(camera["eye"])
    direction = np.subtract(camera["target"], eye)
    ids = {row["path_id"] for row, _, _ in runs}
    entries = [m for m in scene.markers if m.facts.get("mechanical", {}).get("path_id") in ids
               and (m.position - eye) @ direction > 0]
    markers = []
    w, h = size
    for start in range(0, len(entries), 4096):
        batch = entries[start:start + 4096]
        points = [m.position.tolist() for m in batch]
        pixels = call(dict(op="project", camera=camera, size=list(size), points=points))["pixels"]
        for marker, (x, y, depth) in zip(batch, pixels, strict=True):
            if not (-.5 <= x < w - .5 and -.5 <= y < h - .5):
                continue
            markers.append(dict(id=marker.marker_id, pixel=[x, y], depth_mm=depth, **marker.facts))
            left, top = max(0, int(x) - 6), max(0, int(y) - 6)
            yy, xx = np.ogrid[top:min(h, top + 14), left:min(w, left + 14)]
            d = np.hypot(xx - x, yy - y)
            patch = rgb[top:top + 14, left:left + 14]
            patch[(d >= 2) & (d <= 4.6)] = [255, 248, 243]
            patch[d < 3] = [221, 5, 61]
    return markers


def overlay(scene, output: Path, camera: dict, size: tuple[int, int], *, rays: str, paths: tuple[str, ...], call) -> dict:
    """Write a display composite plus independent OS Render pixel evidence per layer."""
    from os_optics.viewer.png import png_bytes

    layers = _select(scene, rays, paths)
    rgb = np.load(output / "frame" / "rgb.npy", allow_pickle=False)
    if rgb.shape != (size[1], size[0], 3) or rgb.dtype != np.uint8:
        raise ValueError("unexpected OS Render RGB plane")
    summary = dict(mode=rays, image="overlay.png", mesh_occlusion=False,
                   scope="Finite display samples only. Reference axes and display extensions excluded.")
    if not layers["paths"]:
        summary["warning"] = "No finite rays to display."
    for layer, runs in layers.items():
        if not runs:
            continue
        summary[layer], alpha = _project(output, layer, runs, camera, size, call)
        _compose(rgb, output / layer, alpha)
    if layers["clips"]:
        entries = _markers(rgb, scene, layers["clips"], camera, size, call)
        (output / "clips" / "entries.json").write_text(json.dumps(entries, allow_nan=False), encoding="utf8")
        summary["visible_entry_markers"] = len(entries)
    (output / "overlay.png").write_bytes(png_bytes(rgb))
    return summary


def pick_path(output: Path, x: int, y: int, *, call, layer: str = "paths") -> dict:
    """Retain OS Render's ambiguity and candidate ordering, adding the original ray and segment IDs."""
    if layer not in ("paths", "clips") or not (output / layer / "paths.json").is_file():
        raise ValueError(f"no such path layer: {layer}")
    folder = (output / layer).resolve()
    hit = call(dict(op="paths", out=str(folder), pixel=[x, y], layers=4, context_bytes=65536))
    if hit["status"] == "miss":
        return hit
    data = (folder / "rows.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != hit["source"]["rows_sha256"]:
        raise ValueError("path row map differs from projection")
    rows = json.loads(data)
    for sample in [hit.get("representative", hit), *hit.get("candidates", [])]:
        segment = sample["segment"]
        row = rows[bisect_right(rows, segment, key=lambda row: row["first"]) - 1]
        offset = segment - row["first"]
        if not 0 <= offset < row["count"]:
            raise ValueError("missing path segment in row map")
        sample["record"] = dict(row, source_segment=row["first_segment"] + offset)
    return hit
