"""A read-only, interactive selection of observed light, using the Engine's offline viewer."""

from __future__ import annotations

from dataclasses import replace
import hashlib
from importlib import resources
from pathlib import Path

from ._plan import _default_plane
from .evidence import _from_verified_run, _verified_run, load_evidence, report_scope
from .scene_selection import select_scene

# Display colours identify classes in this view, never wavelength, coating or power.
_COLORS = ((.08, .65, .62), (.96, .51, .08), (.31, .48, .95), (.83, .27, .58), (.51, .36, .86), (.56, .62, .17))
_KEYS = {"artifact", "run", "plane", "limit", "select", "view"}


def _layout(directory, observation, verified):
    """Bind a rendered layout to the verified full run and the original sampled trace.

    A partial measurement need not share the full run's result hash. Never mix optical
    inputs, Engine builds, Projects, or sampled traces. No beam is borrowed from the run.
    """
    from os_optics.optical_view import GLB_FILE, SCENE_FILE, OpticalSimulationSceneV1, parse_glb
    from os_optics.viewer.optical import optical_scene_from

    original, full = observation["identity"], verified.identity()
    for key in ("project_hash", "engine_input_hash", "engine_build_id", "trace_hash"):
        if not full.get(key) or original.get(key) != full[key]:
            raise ValueError(f"cannot combine evidence and layout with different or missing {key}")
    saved = {r["name"]: r for r in verified.manifest["files"]}

    def content(name):
        data = (directory / name).read_bytes()
        info = saved.get(name, {})
        if info.get("bytes") != len(data) or info.get("sha256") != hashlib.sha256(data).hexdigest():
            raise ValueError(f"{name} changed or is absent from this verified run")
        return data

    record = OpticalSimulationSceneV1.model_validate_json(content(SCENE_FILE))
    gltf, binary = parse_glb(content(GLB_FILE))
    if gltf["asset"].get("extras", {}).get("scene_content_hash") != record.content_hash():
        raise ValueError("run geometry and scene do not match")
    scene = optical_scene_from(record, gltf, binary)
    binding = scene.source_scene.engine_run
    if (scene.identity["project_hash"] != full["project_hash"]
            or scene.identity["engine_input_hash"] != full["engine_input_hash"]
            or binding.result_hash.digest != full["result_hash"] or binding.trace_hash != full["trace_hash"]):
        raise ValueError("layout changed or does not belong to this verified run")
    return scene


def _geometry(parts):
    """Keep optical geometry, omitting any separate beam footprints baked into the plane nodes."""
    for part in parts:
        if part.part_class in {"OBSERVATION_PLANE", "TARGET_PLANE"} and part.facts.get("footprints"):
            meshes = tuple(m for m in part.meshes if not m.material.startswith("footprint_"))
            part = replace(part, meshes=meshes, facts={**part.facts, "footprints": []})
        yield part


def _reference(frame, role, name, rgb):
    """A reference surface only. Do not imply a volume, clear aperture lattice or optical material."""
    import numpy as np
    from os_optics.viewer.model import ViewMesh, ViewPart

    if not frame or not all(k in frame for k in ("center_mm", "u", "v")):
        return None
    aperture = frame.get("aperture") or {}
    center, u, v = (np.asarray(frame[k], dtype=float) for k in ("center_mm", "u", "v"))
    if any(a.shape != (3,) or not np.all(np.isfinite(a)) for a in (center, u, v)):
        raise ValueError("expected finite 3D plane coordinates")
    if aperture:
        du, dv = aperture.get("center_offset_mm", (0, 0))
        center = center + u * du + v * dv
    if aperture.get("shape") == "rectangle":
        width, height = aperture["half_width_mm"], aperture["half_height_mm"]
    elif aperture.get("shape") == "circle":
        width = height = aperture["radius_mm"]
    elif not aperture and frame.get("size_mm") and not frame.get("point_approximation"):
        width, height = (float(x) * .5 for x in frame["size_mm"])
    else:
        return None
    if width <= 0 or height <= 0:
        return None
    if aperture.get("shape") == "circle":
        # A drawing approximation of the recorded outline. No aperture classification uses this mesh.
        n = 96
        angles = np.arange(n) * (2 * np.pi / n)
        ring = np.outer(np.cos(angles), u) + np.outer(np.sin(angles), v)
        inner = aperture.get("obstruction_radius_mm", 0)
        if not 0 <= inner < width:
            raise ValueError("invalid central obstruction")
        i, j = np.arange(n), (np.arange(n) + 1) % n
        if inner:
            points = center + np.vstack([width * ring, inner * ring])
            faces = np.vstack([np.column_stack((i, j, n + j)), np.column_stack((i, n + j, n + i))])
        else:
            points = center + np.vstack([width * ring, np.zeros(3)])
            faces = np.column_stack((i, j, np.full(n, n)))
    else:
        p, q = width * u, height * v
        points = center + np.asarray([-p - q, p - q, p + q, -p + q])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
    if not np.all(np.isfinite(points)):
        raise ValueError("non-finite reference plane")
    mesh = ViewMesh(points, faces, rgb, .28, "preview")
    return ViewPart(name, role, name, None, (mesh,), facts={"position_mm": center.tolist()})


def _reference_parts(observation, plane_id):
    frames = observation.get("frames") or {}
    source = frames.get("source") or {}
    plane = observation["planes"][plane_id].get("frame") or {}
    specs = [
        (source, "SOURCE", f"Source · {source.get('id') or 'S'}", (.91, .36, .10)),
        (frames.get("board"), "OTHER_OPTICAL", "Reference", (.31, .54, .69)),
        (plane, "OBSERVATION_PLANE", f"Plane · {plane_id}", (.92, .69, .20)),
    ]
    return tuple(part for spec in specs if (part := _reference(*spec)) is not None)


def _document(observation, selection, layout):
    import numpy as np
    from os_optics.viewer.model import OPTICAL_VIEW, ViewBeam, ViewMarker, ViewerScene, view_document

    plane_id = selection["observation_id"]
    items = selection["items"]
    parts = tuple(_geometry(layout.parts)) if layout is not None else _reference_parts(observation, plane_id)
    beams, markers, bounds = [], [], []
    colors = {}
    for part in parts:
        if part.meshes:
            bounds.extend(part.bounds)
    for i, row in enumerate(items):
        key = row["class"]
        rgb = colors.setdefault(key, _COLORS[len(colors) % len(_COLORS)])
        point = np.asarray(row["point_mm"], dtype=float)
        markers.append(ViewMarker(f"H{i + 1}", "OBSERVED_HIT", plane_id, point, {"position_mm": point.tolist()}))
        bounds.append(point)
        if row["points_mm"]:
            poly = np.array(row["points_mm"], dtype=float)
            bounds.extend((poly.min(axis=0), poly.max(axis=0)))
            beams.append(ViewBeam(f"sample-{i}", rgb, None, (("PRIMARY", poly),)))
    if not bounds:
        raise ValueError("no displayable reference frames or sampled hits in the requested selection")
    lo = np.min(bounds, axis=0)
    hi = np.max(bounds, axis=0)
    if not np.isfinite([lo, hi]).all():
        raise ValueError("invalid bounds in observed scene")
    if np.array_equal(lo, hi):
        # A single recorded hit with no physical aperture still needs a nonzero camera box.
        lo, hi = lo - .5, hi + .5
    identity = {k: v for k, v in observation["identity"].items()
                if v and k in ("project_hash", "engine_input_hash", "engine_build_id", "trace_hash")}
    if layout is not None:
        identity["scene_content_hash"] = layout.identity["scene_content_hash"]
    if observation.get("digest"):
        identity["evidence_digest"] = observation["digest"]
    scene = ViewerScene(
        view_kind=OPTICAL_VIEW, frame="PROJECT_DESIGN_FRAME", title="Recorded receiver crossings",
        parts=parts, beams=tuple(beams), markers=tuple(markers), focus_min=lo, focus_max=hi, bounds_min=lo,
        bounds_max=hi, identity=identity,
    )
    doc = view_document(scene)
    # The viewer normally rounds preview coordinates to 1e-4 mm. Keep sub-micron
    # events in the optical data and the display document on the same coordinates.
    for beam, item in zip(doc["beams"], (r for r in items if r["points_mm"]), strict=True):
        beam["runs"][0]["points"] = item["points_mm"]
    if markers:
        doc["classes"].append(dict(key="OBSERVED_HIT", rgb=[.85, .23, .42], alpha=1.,
                                   en="Sampled hits", zh="采样落点"))
        for mark, item in zip(doc["markers"], items, strict=True):
            mark["position_mm"] = item["point_mm"]
    frame = observation["planes"][plane_id].get("frame") or {}
    plane = _reference(frame, "OBSERVATION_PLANE", plane_id, (.92, .69, .20))
    scope = report_scope(observation)
    doc["observation"] = {
        **selection, "class_colors": colors,
        "scope": {k: scope[k] for k in ("issue_counts", "recorded_limits", "history_available", "truncated")},
        "geometry": "verified_run" if layout is not None else "reference_frames",
        "normal": frame.get("normal"), "up": frame.get("v"),
        "receiver_outline": plane.meshes[0].positions.tolist() if plane else None,
    }
    return doc


def scene_document(request: dict) -> dict:
    """Build an interactive view from a checksummed artifact, verified run or both. Never trace."""
    if not isinstance(request, dict) or set(request) - _KEYS:
        raise ValueError("scene accepts artifact, run, plane, limit, select and view. Save observations before rendering.")
    if "artifact" not in request and "run" not in request:
        raise ValueError("scene needs an observation artifact or a saved run")
    data = load_evidence(request["artifact"]) if "artifact" in request else None
    layout = None
    if "run" in request:
        directory = Path(request["run"])
        full = _verified_run(directory)
        if data is None:
            data = _from_verified_run(full)
        layout = _layout(directory, data, full)
    assert data is not None
    image = (data.get("frames") or {}).get("image") or {}
    plane = _default_plane(request, data.get("all_plane_ids", list(data["planes"])),
                           data.get("target_planes", []), image.get("id"))
    if not plane:
        raise ValueError(f"choose a receiver with --plane from {list(data['planes'])}")
    selection = select_scene(data, plane, limit=request.get("limit", 32),
                             select=request.get("select"), view=request.get("view"))
    return _document(data, selection, layout)


def scene_html(document: dict) -> bytes:
    """Single offline HTML document. All user data remains in the viewer's escaped JSON block."""
    from os_optics.viewer.page import standalone_html

    page = standalone_html(document)
    panel = resources.files(__package__).joinpath("scene_panel.js").read_bytes()
    body, closing, tail = page.rpartition(b"</body>")
    if not closing:
        raise ValueError("installed viewer has no closing body")
    return body + b"<script>\n" + panel + b"\n</script>\n" + closing + tail
