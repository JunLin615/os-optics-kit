"""Local export, registered comparisons and source-aware pixel queries."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .._tempdir import TemporaryDirectory, private_mkdir
from ..mechanical.workflow import read_object
from ..optical_paths import _digest

_SCHEMA = "os-optics-kit/render3d/1"


def _files(directory: Path) -> dict[str, str]:
    # Only Kit and Render outputs, never paths supplied in an input document.
    files = [directory / "objects.json", *directory.glob("request-*.json")]
    files.extend(directory / name for name in ("product.png", "overlay.png") if (directory / name).exists())
    for name in ("frame", "paths", "clips", "comparison", "meshes"):
        folder = directory / name
        if folder.is_symlink():
            raise ValueError("expected local render evidence")
        if folder.exists():
            files.extend(p for p in folder.iterdir() if p.suffix in {".npy", ".npz", ".json", ".png", ".bin"})
    result = {}
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected regular render evidence: {path.name}")
        with path.open("rb") as stream:
            result[path.relative_to(directory).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def _saved(directory: Path) -> dict:
    manifest = read_object(directory / "render.json")
    if (manifest.get("schema") != _SCHEMA
            or manifest.get("sha256") != _digest({k: v for k, v in manifest.items() if k != "sha256"})
            or manifest["files"] != _files(directory)):
        raise ValueError("incomplete or modified render evidence")
    return manifest


def _write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _visible(objects, records, only, hide):
    def expand(selectors):
        ids = set()
        for key in selectors:
            matches = {uid for uid, m in records.items()
                       if key and key in (uid, m["part_id"], m["kind"], m["member_id"], m["surface_id"])}
            if not matches:
                raise ValueError(f"unknown object or group {key!r}, see objects.json from an unfiltered view")
            ids.update(matches)
        return ids

    visible = expand(only) if only else {uid for uid, m in records.items() if m["default_visible"]}
    visible -= expand(hide)
    if not visible:
        raise ValueError("no visible geometry")
    for uid, m in records.items():
        m["visible"] = uid in visible
    return [obj for obj in objects if obj["id"] in visible]


def render(run: str | Path, *, out: str | Path, allow_export: bool = False,
           renderer: str | Path = "os-render", mechanical: str | Path | None = None,
           style: str = "engineering", rays: str | None = None, paths: tuple[str, ...] = (),
           only: tuple[str, ...] = (), hide: tuple[str, ...] = (), size: tuple[int, int] | None = None,
           view: str | None = None, focus: str | None = None, angles: tuple[float, ...] | None = None,
           roll: float | None = None, zoom: float = 1, perspective: bool = False, offset: float = 0,
           camera_from: str | Path | None = None, compare: str | Path | None = None,
           device: str = "cpu", spp: int = 64, exposure: float = 0,
           preset: str | None = None, denoise: str | None = None,
           memory_mb: int = 4096, vram_mb: int = 2048) -> dict:
    """Render a verified optical run. Return the manifest saved in the new export directory.

    Consent includes the selected optical and CAD geometry, diagnostic evidence and any
    previous export. Supply a trusted OS Render executable. A completed render does not
    imply a passing optical result, mechanical fit or unobstructed beam.

    Use angles=(axis, elevation) with optional roll in degrees, or pass all three angles
    together. Product lighting presets are precision (default), product and science.
    Display denoising is kit (default), none or optix (explicit CUDA only).
    """
    if allow_export is not True:
        raise ValueError("rendering requires --allow-export and rights to export all geometry and evidence")
    output = Path(out)
    inputs = (run, mechanical, compare, camera_from)
    if (output.exists() or output.is_symlink()
            or any(output.resolve().is_relative_to(Path(p).resolve()) for p in inputs if p is not None)):
        raise ValueError("choose a fresh directory outside the optical run and evidence directories")
    if rays is None:
        rays = "none" if style == "product" else "checked" if mechanical is not None else "viewer"
    if rays not in ("none", "viewer", "chief", "checked") or (rays == "checked" and mechanical is None):
        raise ValueError("choose viewer, chief, none or checked (requires --mechanical)")
    if (rays != "none" and style == "product") or (rays == "none" and paths):
        raise ValueError("ray overlays require engineering or section style and a ray selection")
    if offset and style != "section":
        raise ValueError("only section views take a clip offset")
    if roll is not None:
        if angles is None or len(angles) != 2:
            raise ValueError("--roll requires exactly two --angles values (axis and elevation)")
        angles = (*angles, roll)
    if camera_from is not None and compare is not None:
        raise ValueError("--compare already locks the camera")
    previous = compare if compare is not None else camera_from
    prior = None
    if previous is not None:
        if view is not None or angles is not None or focus is not None or zoom != 1 or perspective:
            raise ValueError("cannot reframe a saved camera")
        prior = _saved(Path(previous))
        if size is not None and list(size) != prior["size"]:
            raise ValueError("saved camera requires matching size")
        size = tuple(prior["size"])
        if compare is not None and (style != prior["style"] or offset != prior["offset"]):
            raise ValueError("comparison requires matching style and section offset")
    if size is None:
        size = (960, 540)
    if len(size) != 2 or any(type(x) is not int or x <= 0 for x in size):
        raise ValueError("expected positive integer width and height")
    from . import camera, client, evidence, finish, rays as projection, scene

    source, identity = evidence.load(Path(run), Path(mechanical) if mechanical is not None else None,
                                     allow_export=allow_export)
    objects, records = scene.meshes(source, style)
    visible = _visible(objects, records, only, hide)
    cam = camera.validate_camera(prior["camera"]) if prior else camera.camera(
        source, visible, style=style, size=size, view=view, focus=focus, angles=angles, zoom=zoom, perspective=perspective)
    clip = camera.section_clip(cam, offset) if style == "section" else None
    request = client.frame_request(visible, cam, size, style=style, clip=clip, device=device,
                                   spp=spp, exposure=exposure, memory_mb=memory_mb, vram_mb=vram_mb,
                                   preset=preset, denoise=denoise)
    private_mkdir(output, parents=True)
    _write(output / "objects.json", records)
    scene.write_geometry(visible, output)

    def call(q):
        if q["op"] == "paths":
            q["memory_mb"] = memory_mb
        return client.invoke(renderer, output, q)

    call(request)
    frame = read_object(output / "frame" / "frame.json")
    if (frame["size"] != list(size) or [o["id"] for o in frame["objects"]] != [o["id"] for o in visible]
            or not camera.registered(cam, frame["camera"])
            or not set(request["outputs"]) <= set(frame["outputs"])
            or not (output / "frame" / "rgb.png").is_file()):
        raise ValueError("renderer output does not match the requested frame")
    cam = frame["camera"]
    studio = {}
    if style == "product":
        method = denoise or "kit"
        finish.verify(frame, request["preset"], method)
        studio = dict(preset=frame["settings"]["preset"], denoise=method, studio_plan=frame["studio_plan"])
    overlay = None
    if rays != "none":
        overlay = projection.overlay(source, output, cam, size, rays=rays, paths=paths, call=call)
    diff = None
    if compare is not None and prior:
        baseline = Path(compare).resolve() / "frame"
        try:
            before = Path(os.path.relpath(baseline, output.resolve())).as_posix()
        except ValueError:  # Different Windows drives.
            before = str(baseline)
        delta = call(dict(op="compare", before=before,
                          after="frame", out="comparison", memory_mb=memory_mb))
        diff = dict(before_sha256=prior["sha256"], before=prior["source"], **delta,
                    scope="Visible frame channels only. Ray overlays excluded. No inference of fit or clearance.")
    image = overlay["image"] if overlay else "frame/rgb.png"
    if studio.get("denoise") == "kit":
        image = finish.product(output)
    manifest = dict(schema=_SCHEMA, source=identity, frame=source.frame, units="mm",
                    camera=cam, size=list(size), style=style, clip=clip, offset=offset, settings=frame["settings"],
                    notes=list(source.notes),
                    selection=dict(only=list(only), hide=list(hide), rays=rays, paths=list(paths)),
                    objects=len(visible), geometry_id=frame["geometry_id"], device=device,
                    backend=frame["backend"], fallback=frame["fallback"], outputs=frame["outputs"],
                    image=image, overlay=overlay,
                    comparison=diff, files=_files(output), **studio,
                    appearance=("Illustrative Studio finishes, nominal interface IOR (1.5 if missing), "
                                f"reconstructed normals. Display denoising is set to {studio['denoise']}. "
                                "No optical performance inference." if studio else
                                "Display colours and alpha. Mesh picks refer to the original frame. "
                                "Ray overlays ignore occlusion. Section cuts are uncapped."))
    manifest["sha256"] = _digest(manifest)
    _write(output / "render.json", manifest)
    return manifest


def pick(directory: str | Path, x: int, y: int, *, renderer: str | Path = "os-render", layer: str = "frame") -> dict:
    """Read a pixel at top-left-based integer coordinates. Keep ambiguity explicit.

    A unique mechanical result can go directly to mechanical.pick with the original
    assembly and observation for an independent CAD projection.
    """
    from . import client, rays as projection

    root = Path(directory).resolve()
    manifest = _saved(root)
    if manifest["style"] == "product":
        raise ValueError("for geometric picks render an engineering frame with --camera-from this directory")
    with TemporaryDirectory(prefix="optics-pick-") as tmp:
        def call(q):
            return client.invoke(renderer, Path(tmp), q)

        if layer != "frame":
            return projection.pick_path(root, x, y, call=call, layer=layer)
        hit = call(dict(op="pick", out=str(root / "frame"), pixel=[x, y]))
    records = read_object(root / "objects.json")
    for item in ([hit] if hit["status"] == "ok" else hit.get("candidates", [])):
        item["object"] = records[item["id"]]
        mechanical = item["object"]["mechanical"]
        if mechanical:
            item.update(instance=mechanical["instance"], observation_id=mechanical["observation_id"])
    return hit
