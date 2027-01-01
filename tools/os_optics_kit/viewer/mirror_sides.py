"""Optional Live inspector facts, bound to the Project that supplied this exact scene."""

from __future__ import annotations

from typing import Any


def _coating(coating: Any) -> dict[str, Any]:
    """Allow only public enums and validated decimal strings. Never sample a spectrum or average s and p."""
    aoi = coating.valid_aoi_deg
    result: dict[str, Any] = {
        "kind": coating.kind.value, "aoi_reference": coating.aoi_reference.value,
        "min_deg": aoi.min_deg, "max_deg": aoi.max_deg,
    }
    if coating.bands:
        bands = []
        for band in coating.bands:
            keys = (("reflectance_s", "transmittance_s", "reflectance_p", "transmittance_p")
                    if band.polarization_resolved else ("reflectance", "transmittance"))
            bands.append({key: getattr(band, key) for key in ("min_nm", "max_nm", *keys)})
        result["bands"] = bands
    else:
        spectrum = coating.angular_spectrum or coating.spectrum
        result["response"] = "angular_spectrum" if coating.angular_spectrum else "spectrum"
        result["min_nm"], result["max_nm"] = spectrum.wavelength_nm[0], spectrum.wavelength_nm[-1]
    return result


def mirror_sides(document: dict[str, Any] | None, scene: dict[str, Any]) -> dict[str, Any] | None:
    """One face list per member array and one copy of each referenced coating, outside the Engine document.

    Only the applied layout or a verified run may supply a Project. Archived scenes without one retain
    just their explicit side facts. In particular, neither a material name nor a REFLECT role by itself
    identifies the side of a mirror in a SURFACE_SEQUENCE.
    """
    project_hash = (scene.get("identity") or {}).get("project_hash")
    if not project_hash or not isinstance(document, dict) or not document.get("optical_models"):
        return None
    from os_optics.project_document import parse_project_document

    try:
        project = parse_project_document(document)
        if project.content_hash() != project_hash:
            return None
    except (TypeError, ValueError):
        return None

    models = {entry.model_id: entry.model for entry in project.optical_models or ()}
    components = {c.instance_id: c.optical_model_id for c in project.components if c.optical_model_id}
    coatings = {c.coating_id: c for c in project.model_coatings or ()}
    used: dict[str, int] = {}

    def coating_index(key: str | None) -> int | None:
        return used.setdefault(key, len(used)) if key is not None and key in coatings else None

    def declaration(side: str | None, default: str, coating: str | None, reverse: str | None) -> dict[str, Any]:
        row: dict[str, Any] = {
            "reflective_side": side or default, "defaulted": side is None, "coating": coating_index(coating),
        }
        if reverse is not None:
            row["reverse_coating"] = coating_index(reverse)
        return row

    parts = {}
    for part in scene.get("parts") or []:
        facts = part.get("facts") or {}
        model_id = components.get(part.get("id"))
        if not model_id or model_id != facts.get("optical_model_id") or model_id not in models:
            continue
        if facts.get("geometry_preview_only") and facts.get("geometry_basis") != "PROJECT_DECLARED_MODEL":
            continue
        model = models[model_id]
        bodies = [(member.cell_ids(), models.get(member.model_id)) for member in model.members] if (
            model.model_kind == "COMPOUND") else [((None,), model)]
        surfaces = {(s.get("member_id"), s.get("surface_id"), s.get("reflective_side"))
                    for s in part.get("surfaces") or () if s.get("role") == "REFLECT"}
        groups = []
        for members, body in bodies:
            if body is None:
                continue
            faces: list[dict[str, Any]] = []
            if body.model_kind == "FACET_SOLID":
                for index, facet in enumerate(body.facet_groups or ()):
                    if facet.traced == "REFLECTED":
                        row = declaration(facet.reflective_side, "INSIDE", facet.coating_id, facet.outside_coating_id)
                        faces.append({"group_index": index, **row})
            elif body.model_kind == "SURFACE_SET":
                for face in body.surfaces:
                    if face.traced != "REFLECTED":
                        continue
                    # Check both IDs against the GLB, without parsing delimiters in user-defined member IDs.
                    if not all((mid, f"{mid}-{face.surface_id}" if mid else face.surface_id, face.reflective_side)
                               in surfaces for mid in members):
                        continue
                    row = declaration(face.reflective_side, "FRONT", face.coating_id, face.back_coating_id)
                    faces.append({"surface_id": face.surface_id, **row})
            if faces:
                groups.append({"members": list(members), "faces": faces})
        if groups:
            parts[part["id"]] = groups
    return {"parts": parts, "coatings": [_coating(coatings[key]) for key in used]} if parts else None
