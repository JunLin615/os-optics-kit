"""Clip with the Engine first, then recover and check DESIGN points of the surviving direct rays."""

from __future__ import annotations

from ._engine import require_engine
from ._path_records import Record, number, text, vector


def sequential_records(project: dict, launch: dict, metadata: dict):
    version = require_engine()
    import numpy as np
    from os_optics.local import lower_project
    from os_optics.optics.surfaces.sag import sag
    from os_optics.results.sequential import LOSS_NAMES, sequential_train

    if not isinstance(launch, dict) or set(launch) - {
        "observation_id", "wavelength_nm", "origins_mm", "directions", "optical_axis", "stop_surface_id"
    }:
        raise ValueError("invalid sequential launch fields")
    obs = text(launch["observation_id"], "observation_id")
    wave = number(launch["wavelength_nm"])
    p = np.array([vector(row) for row in launch["origins_mm"]])
    d = np.array([vector(row) for row in launch["directions"]])
    if wave <= 0 or not len(p) or p.shape != d.shape or np.any(abs(np.linalg.norm(d, axis=1) - 1) > 1e-9):
        raise ValueError("provide a positive wavelength and a unit direction per sequential launch")
    axis = None
    if "optical_axis" in launch:
        x, y, z = vector(launch["optical_axis"])
        axis = (x, y, z)
    train = sequential_train(lower_project(project).request, obs, optical_axis=axis,
                             stop_surface_id=launch.get("stop_surface_id"))
    medium = train.medium(wave)
    trace = train.trace(medium, p, d, power=False)
    kept = np.flatnonzero(trace.passed)
    surfaces = [face.surface_id for face in train.faces]
    verify_opl = all(face.interaction.diffractive is None for face in train.faces)
    metadata.update(kind="sequential", engine_version=version, train=surfaces, observation_id=obs,
                    optical_axis=train.axis.tolist(), opl_check=verify_opl and bool(kept.size),
                    reconstruction_tolerance=1e-7)
    points: dict[int, list] = {}
    if kept.size:
        # continue_rays alone ignores stops and extends each face outside the aperture.
        # Its local coordinates acquire meaning here only after the clipped trace.
        route = train.continue_rays(medium, p[kept], d[kept])
        vertices = [p[kept]]
        for face, uv in zip(train.faces, route.hits, strict=True):
            xy = uv[:, :1] * face.u_axis + uv[:, 1:] * face.v_axis
            radius2 = np.sum(uv**2, axis=1)
            if face.geometry == "sphere":
                with np.errstate(invalid="ignore"):
                    axial = np.sqrt(face.radius**2 - radius2)
                hit = face.center + xy + axial[:, None] * face.cap_axis
            else:
                height, _ = sag(face, radius2)
                hit = face.origin + xy + height[:, None] * face.normal
            vertices.append(hit)
        vertices.append(trace.point[kept])
        xyz = np.stack(vertices, axis=1)
        delta = np.diff(xyz, axis=1)
        lengths = np.linalg.norm(delta, axis=2)
        with np.errstate(invalid="ignore", divide="ignore"):
            directions = delta / lengths[:, :, None]
        ok = route.ok & np.all(np.isfinite(xyz), axis=(1, 2))
        for a, b in ((route.point, trace.point[kept]), (directions[:, 0], d[kept]),
                     (directions[:, -1], trace.direction[kept]), (route.direction, trace.direction[kept])):
            ok &= np.linalg.norm(a - b, axis=1) <= 1e-7
        # Diffractive phase terms in the Engine's OPL are absent from a length-weighted sum.
        if verify_opl:
            ok &= abs(lengths @ np.asarray(medium.indices) - trace.opl[kept]) <= 1e-7
        points = {int(i): xyz[k].tolist() for k, i in enumerate(kept) if ok[k]}
    for i, passed in enumerate(trace.passed):
        end = LOSS_NAMES[int(trace.loss[i])]
        ray: dict[str, object] = dict(
            id=f"launch/{i}", path_id=None, source_id=None, sample_index=i, wavelength_nm=wave,
            origin_mm=p[i].tolist(), direction=d[i].tolist(), termination=end,
            passed=bool(passed), counted=None, lost_at=int(trace.lost_at[i]) if not passed else None)
        if not passed:
            yield Record(ray, [], end)
        elif i not in points:
            yield Record(ray, [], "reconstruction_mismatch")
        else:
            ray.update(surface_ids=[None, *surfaces, train.image.surface_id], opl_mm=float(trace.opl[i]))
            yield Record(ray, points[i])
