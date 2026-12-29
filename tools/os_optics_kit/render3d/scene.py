"""Map one verified ViewerScene to OS Render primitives and their source identities."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from urllib.parse import quote

_DISPLAY_CLASSES = {"SOURCE", "OBSERVATION_PLANE", "TARGET_PLANE"}
_DISPLAY_MATERIALS = {"element_marker", "polarization_axis", "grating_rule"}
_INLINE_ROWS = 100_000


def write_geometry(objects: list[dict], output: Path) -> None:
    """Keep small exports self-contained and avoid expanding large CAD arrays into JSON."""
    import numpy as np

    folder = output / "meshes"
    for index, obj in enumerate(objects):
        if isinstance(obj["vertices"], list):
            continue
        folder.mkdir(exist_ok=True)
        obj["mesh_npy"] = {}
        for key in ("vertices", "triangles"):
            path = folder / f"{index}-{key}.npy"
            np.save(path, obj.pop(key), allow_pickle=False)
            obj["mesh_npy"][key] = path.relative_to(output).as_posix()


def _linear(rgb) -> list[float]:
    """Viewer colours are display sRGB. OS Render shades and blends in linear RGB."""
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]


def _studio(mesh, repeated_hardware: bool) -> dict:
    """Illustrative finishes. Use one nominal relative index per dielectric interface."""
    if mesh.material == "mechanical":
        # Keep the same finish as clearance changes. Contrast recurring hardware
        # (often fasteners) in brushed silver against the satin gunmetal parts.
        color = [0.68, 0.72, 0.78] if repeated_hardware else [0.16, 0.22, 0.30]
        return dict(kind="metal", color=color, roughness=0.235, smooth=True)
    color = _linear(mesh.rgb)
    if mesh.transmission > 0:
        # Per-interface transmission compounds rapidly in a stack. Keep polished
        # glass nearly clear and reserve stronger tint and scatter for ground edges.
        ground = mesh.roughness >= 0.5
        tint = max(mesh.tint, 0.55 if ground else 0.27)
        return dict(kind="glass", color=[1 - (1 - c) * tint for c in color],
                    roughness=0.22 if ground else 0.01, smooth=True,
                    ior=mesh.ior if mesh.ior is not None else 1.50)
    if mesh.material == "stop_plate":
        # The stop is a single sheet. Show both sides even when seen from behind.
        return dict(kind="diffuse", color=color)
    if mesh.metallic > 0:
        return dict(kind="metal", color=color, roughness=mesh.roughness, smooth=True)
    return dict(kind="diffuse", color=color)


def _visible(part, mesh, mechanical, style: str) -> bool:
    if style != "product":
        return True
    if mechanical is not None:
        return mechanical["role"] == "obstacle"
    return part.part_class not in _DISPLAY_CLASSES and mesh.material not in _DISPLAY_MATERIALS


def meshes(scene, style: str) -> tuple[list[dict], dict[str, dict]]:
    """Return all candidates, including hidden ones for explicit visibility control.

    Positions already include the Engine element and member poses and the inverse
    mechanical registration. Preserve winding and local triangle and corner order
    so a mechanical hit can be sent back to the original observation.
    """
    if scene.view_kind != "OPTICAL_SIMULATION_VIEW" or scene.frame != "PROJECT_DESIGN_FRAME":
        raise ValueError("expected an optical simulation view in PROJECT_DESIGN_FRAME")
    if style not in ("engineering", "section", "product"):
        raise ValueError(f"unknown render style {style!r}")
    counts = Counter(p.facts["mechanical"]["design_id"] for p in scene.parts if p.part_class == "MECHANICAL")
    objects: list[dict] = []
    records: dict[str, dict] = {}
    for part in scene.parts:
        surfaces = {s["surface_id"]: s for s in part.surfaces}
        mech = part.facts.get("mechanical")
        facts = {k: v for k, v in part.facts.items() if k not in ("mechanical", "footprints", "triangle_faces")}
        repeats: Counter[str] = Counter()
        for index, mesh in enumerate(part.meshes):
            surface = surfaces[mesh.surface_id] if mesh.surface_id is not None else None
            member = getattr(mesh, "member_id", None) or (surface and surface.get("member_id"))
            # Only disambiguate repeated roles *within* a surface. Adding a
            # source or changing the tessellation leaves other IDs stable.
            fields = [part.part_id, member or "", mesh.surface_id or "", mesh.material]
            base = "mesh/" + "/".join(quote(field, safe="") for field in fields)
            key = f"{base}/{repeats[base]}"
            repeats[base] += 1
            if key in records:
                raise ValueError(f"duplicate mesh identity {key}")
            if style == "product":
                finish = _studio(mesh, mech is not None and counts[mech["design_id"]] > 1)
            else:
                finish = dict(kind="diffuse", color=_linear(mesh.rgb), alpha=mesh.alpha)
            large = len(mesh.positions) + len(mesh.triangles) > _INLINE_ROWS
            obj = dict(id=key, vertices=mesh.positions if large else mesh.positions.tolist(),
                       triangles=mesh.triangles if large else mesh.triangles.tolist(), material=finish)
            if mech is not None:
                obj.update(instance=mech["instance"], design_id=mech["design_id"])
                if "triangle_faces" in part.facts:
                    obj["triangle_faces"] = part.facts["triangle_faces"]
            objects.append(obj)
            record = dict(part_id=part.part_id, kind=part.part_class, label=part.label, sku=part.sku,
                          facts=facts, member_id=member, surface_id=mesh.surface_id, surface=surface,
                          role=mesh.material, mesh_index=index, mechanical=mech, finish=finish,
                          default_visible=_visible(part, mesh, mech, style),
                          viewer=dict(rgb=list(mesh.rgb), alpha=mesh.alpha, metallic=mesh.metallic,
                                      roughness=mesh.roughness, transmission=mesh.transmission,
                                      ior=mesh.ior, thickness_mm=mesh.thickness_mm, tint=mesh.tint))
            # The Engine writes the plane followed by its footprints in path order.
            if mesh.material.startswith("footprint_"):
                record["footprint"] = part.facts["footprints"][index - 1]
            records[key] = record
    return objects, records
