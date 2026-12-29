"""Registered OS Render cameras in the Viewer's right-handed design frame (mm)."""

from __future__ import annotations

import math

import numpy as np


def validate_camera(camera: dict) -> dict:
    """Accept a resolved camera verbatim. Never forward arbitrary renderer options."""
    if not isinstance(camera, dict) or set(camera) != {"eye", "target", "up", "span", "perspective"}:
        raise ValueError("expected a camera with eye, target, up, span and perspective")
    span = camera["span"]
    if (type(camera["perspective"]) is not bool or type(span) not in (float, int)
            or not math.isfinite(span) or span <= 0):
        raise ValueError("expected a positive finite span and a boolean perspective")
    for key in ("eye", "target", "up"):
        v = camera[key]
        if not isinstance(v, list) or len(v) != 3 or not all(type(x) in (float, int) and math.isfinite(x) for x in v):
            raise ValueError(f"expected a finite camera {key} vector")
    back = np.subtract(camera["eye"], camera["target"], dtype=float)
    length = math.hypot(*back)
    if not math.isfinite(length) or length == 0 or math.hypot(*np.cross(back / length, camera["up"])) < 1e-10:
        raise ValueError("camera eye, target and up must define a frame")
    return camera


def registered(requested, resolved):
    """Render normalizes the up vector again. Only allow roundoff."""
    validate_camera(resolved)
    return all(np.allclose(resolved[k], v, rtol=0, atol=1e-13) for k, v in requested.items())


def _pose(scene, style, view, angles):
    from os_optics.viewer import camera_from_angles, camera_presets

    if angles is not None and view is not None:
        raise ValueError("choose either view or angles")
    if angles is None and view is None and style == "product":
        # The back of a mounted optic often exposes the hardware. Roll slightly
        # so that the axis reads diagonally even for a perfectly level system.
        angles = (142 if "mechanical" in scene.identity else 69, 26, -10)
    if angles is not None:
        if len(angles) not in (2, 3) or not all(math.isfinite(a) for a in angles):
            raise ValueError("expected finite angles in degrees (axis, elevation, optional roll)")
        back, up = camera_from_angles(scene, *angles)
        return dict(view_direction=back, up=up)
    presets = camera_presets(scene)
    if view is None:
        view = "path_horizontal" if style == "section" else "iso"
    if view not in presets:
        raise ValueError(f"unknown camera view {view!r}, choose from {', '.join(presets)}")
    return presets[view]


def camera(scene, objects, *, style, size, view=None, focus=None, angles=None, perspective=False, zoom=1.0) -> dict:
    """Fit an exact part, visible product meshes, or the normal optical setup.

    Angles follow the Viewer (angle to the beam, elevation, optional roll).
    Zoom changes the span about the centre without moving the eye.
    """
    from os_optics.viewer import PartsFrame
    from os_optics.viewer.model import FIT_MARGIN, PERSPECTIVE_FOV_DEG, frame_points
    from os_optics.viewer.raster import SUPERSAMPLE, make_camera

    width, height = size
    if not math.isfinite(zoom) or zoom <= 0 or min(size) <= 0:
        raise ValueError("camera zoom and dimensions must be positive and finite")
    pose = _pose(scene, style, view, angles)
    frame = PartsFrame((focus,)) if focus is not None else None
    # Render's project operation rejects even a single vertex behind the eye.
    # Include scene extremes in the depth budget even when fitting a tiny part.
    extent = max(1.0, float(np.linalg.norm(scene.bounds_max - scene.bounds_min)))
    distance = 2 * extent
    if style != "product" and not perspective and width >= 320 and height >= 240 and frame is None:
        # Convert the Viewer's off-centre, supersampled raster to a centred
        # frustum. Render reports centres at integer coordinates (u - .5, v - .5).
        c = make_camera(scene, pose, width, height)
        back, up = -c.forward, c.up
        target = (c.target + c.right * ((width * SUPERSAMPLE / 2 - c.cx) / c.scale)
                  + up * ((c.cy - height * SUPERSAMPLE / 2) / c.scale))
        span = height * SUPERSAMPLE / c.scale
    else:
        # Fit projected vertices rather than corners of a rotated bounding box.
        if style == "product" and frame is None:
            points = np.concatenate([np.asarray(o["vertices"], dtype=float) for o in objects])
        else:
            points = frame_points(scene, frame)
        back = np.asarray(pose["view_direction"], dtype=float)
        back = back / np.linalg.norm(back)
        right = np.cross(pose["up"], back)
        right /= np.linalg.norm(right)
        up = np.cross(back, right)
        basis = np.array([right, up, back])
        xyz = points @ basis.T
        center = (xyz.min(axis=0) + xyz.max(axis=0)) / 2
        target = center @ basis
        x, y, z = (xyz - center).T
        half = np.maximum(abs(x) * (height / width), abs(y)) * FIT_MARGIN
        if perspective:
            slope = math.tan(math.radians(PERSPECTIVE_FOV_DEG / 2))
            # Each vertex needs half <= (distance - z) * slope. Keep the
            # framing tight if a remote plane forces a more distant eye.
            distance = max(float(np.max(half / slope + z)), extent * 1.1)
            half *= distance / (distance - z)
        span = float(2 * half.max())
    if style == "section" and frame is None:
        # A decentered source can skew the default depth midpoint. Keep the
        # section through the first optical component's origin when available.
        origin = next((p.facts["position_mm"] for p in scene.parts if p.surfaces and "position_mm" in p.facts), None)
        if origin is not None:
            target += back * np.dot(origin - target, back)
    return validate_camera(dict(eye=(target + distance * back).tolist(), target=target.tolist(),
                                up=up.tolist(), span=float(span / zoom), perspective=perspective))


def section_clip(camera: dict, offset: float = 0.0) -> list[float]:
    """Clip to n·p <= d. Positive offset moves the section towards the eye in mm."""
    if not math.isfinite(offset):
        raise ValueError("expected a finite section offset in mm")
    normal = np.subtract(camera["eye"], camera["target"], dtype=float)
    normal /= np.linalg.norm(normal)
    return [*normal.tolist(), float(normal @ camera["target"] + offset)]
