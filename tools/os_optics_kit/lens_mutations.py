"""Local lens edits, expanded to ordinary Kit/Engine edit operations.

One prescription per variant. Split changes the part count without moving
either external vertex. Bending preserves thin power while thick EFL can change.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

from . import edit_project, unit_envelope, workflow_common as wc


def _refuse(message: str) -> wc.WorkflowError:
    return wc.WorkflowError("MUTATION_REFUSED", message)


def _one(rows: list, key: str, value: str) -> dict:
    from .optical_designs import by_id

    try:
        return by_id(rows, key, value)
    except ValueError as exc:
        raise _refuse(str(exc)) from None


def _model(document: dict, model_id: str) -> dict:
    return _one(document.get("optical_models", []), "model_id", model_id)


def _location(document: dict, model_id: str, components: list[str]) -> tuple[dict, dict | None]:
    """The only occurrence, either a component or a direct COMPOUND member."""
    uses: list[tuple[dict, dict | None]] = [
        (c, None) for c in document["components"] if c.get("optical_model_id") == model_id
    ]
    for entry in document["optical_models"]:
        uses.extend((m, entry) for m in entry["model"].get("members", []) if m["model_id"] == model_id)
    if len(uses) != 1:
        raise _refuse(f"{model_id!r} must have exactly one placement, found {len(uses)}")
    item, parent = uses[0]
    if item.get("array"):
        raise _refuse("array members do not have a unique placement")
    if parent:
        item_component = _one(document["components"], "optical_model_id", parent["model_id"])
    else:
        item_component = item
    if item_component["instance_id"] not in components:
        raise _refuse(f"{model_id!r} is outside the selected path")
    return item, parent


def _sequence(document: dict, model_id: str, components: list[str]) -> dict:
    _location(document, model_id, components)
    entry = copy.deepcopy(_model(document, model_id))
    model = entry["model"]
    if model.get("model_kind") != "SURFACE_SEQUENCE" or any(
        s.get("traced") != "TRANSMITTED" or not s.get("clear_radius_mm") or s.get("cylinder_axis") or s.get("sag")
        for s in model["surfaces"]
    ):
        raise _refuse(f"{model_id!r} must be a transmitted round surface sequence")
    # Native construction can include a derived first-order block. It describes
    # the original prescription. The Engine re-measures the new prescription.
    model.pop("paraxial", None)
    if "design_geometry" in entry:
        entry["design_geometry"] = None  # discard bounds derived from the old sag
    return entry


def _change(entry: dict) -> dict:
    changes = {"model": entry["model"]}
    if "design_geometry" in entry and entry["design_geometry"] is None:
        changes["design_geometry"] = None
    return {"op": "update_optical_model", "model_id": entry["model_id"], "changes": changes}


def _curvature(face: dict) -> float:
    return 1 / float(face["radius_mm"]) if face.get("radius_mm") is not None else 0.0


def _set_curvature(face: dict, curvature: float) -> None:
    if not curvature:
        face.pop("radius_mm", None)
    else:
        face["radius_mm"] = repr(1 / curvature)


def _split(document: dict, entry: dict, op: dict, components: list[str]) -> list[dict]:
    model, name = entry["model"], entry["model_id"]
    new, gap, fraction = op["new_id"], op["gap_mm"], op["fraction"]
    item, parent = _location(document, name, components)
    front, rear = model["surfaces"]
    thickness = float(rear["vertex_z_mm"])
    if float(front["vertex_z_mm"]) != 0 or not (0 < gap < thickness and 0 < fraction < 1):
        raise _refuse("split needs a zero first vertex, 0 < gap_mm < thickness and 0 < fraction < 1")
    if any(m["model_id"] == new for m in document["optical_models"]):
        raise _refuse(f"new_id {new!r} is already in use")
    first = (thickness - gap) * fraction
    offset = first + gap
    # Both new uncoated interfaces have the same sag, leaving the stated
    # axial air gap. The curvature difference is divided in the chosen ratio.
    middle = {"status": "DECLARED", "traced": "TRANSMITTED",
              "clear_radius_mm": str(min(float(s["clear_radius_mm"]) for s in (front, rear)))}
    _set_curvature(middle, (1 - fraction) * _curvature(front) + fraction * _curvature(rear))
    other = copy.deepcopy(entry)
    other.update(model_id=new, display_name=new)
    model["surfaces"] = [front, dict(middle, surface_id=rear["surface_id"], vertex_z_mm=repr(first))]
    other["model"]["surfaces"] = [dict(middle, surface_id=front["surface_id"], vertex_z_mm="0"),
                                    dict(rear, vertex_z_mm=repr(thickness - offset))]
    other.pop("design_geometry", None)
    ops = [_change(entry), {"op": "add_optical_model", "optical_model": other}]
    placed = copy.deepcopy(item)
    pose = placed["pose" if parent else "nominal_pose"]
    axis = edit_project._rotate(pose["quaternion_wxyz"], [0.0, 0.0, 1.0])
    pose["position_mm"] = [a + offset * b for a, b in zip(pose["position_mm"], axis)]
    if parent:
        assembly = copy.deepcopy(parent)
        members = assembly["model"]["members"]
        placed.update(member_id=new, model_id=new)
        members.insert(members.index(item) + 1, placed)
        ops.append(_change(assembly))
    else:
        placed.update(instance_id=new, optical_model_id=new, custom_part={"custom_part_key": new, "description": new})
        ops.append({"op": "add_component", "component": placed})
        components.insert(components.index(item["instance_id"]) + 1, new)
    return ops


_FIELDS = {"bend": {"delta_curvature_per_mm"}, "split": {"new_id", "gap_mm", "fraction"},
           "spherize": {"surface_id", "fraction"}, "substitute": {"from_surface_id", "to_surface_id", "material_id"}}


def _expand(document: dict, op: dict, components: list[str]) -> list[dict]:
    kind = op.get("op") if isinstance(op, dict) else None
    if not isinstance(kind, str) or kind not in _FIELDS or set(op) != {"op", "model_id"} | _FIELDS[kind]:
        raise _refuse(f"expected op, model_id and the fields of one of {sorted(_FIELDS)}")
    for k, v in op.items():
        if k.endswith("_id"):
            if not isinstance(v, str) or not v:
                raise _refuse(f"{k} must be a non-empty id")
        elif k != "op" and (isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v)):
            raise _refuse(f"{k} must be a finite number")
    entry = _sequence(document, op["model_id"], components)
    if kind == "substitute":
        # Preserve even optional keys and declared first-order metadata for
        # the Lens material-only audit. Drop stale derivations *after* this step.
        entry = copy.deepcopy(_model(document, op["model_id"]))
    model = entry["model"]
    faces = model["surfaces"]
    if kind in ("bend", "split") and len(faces) != 2:
        raise _refuse(f"{kind} requires a singlet")
    if kind == "split":
        return _split(document, entry, op, components)
    if kind == "bend":
        for face in faces:
            _set_curvature(face, _curvature(face) + op["delta_curvature_per_mm"])
    elif kind == "spherize":
        face = _one(faces, "surface_id", op["surface_id"])
        fraction = op["fraction"]
        if not 0 < fraction <= 1 or not (face.get("aspheric_coefficients") or float(face.get("conic", 0))):
            raise _refuse("spherize needs an even asphere or conic and 0 < fraction <= 1")
        if fraction == 1:
            face.pop("conic", None)
            face.pop("aspheric_coefficients", None)
        else:
            if "conic" in face:
                face["conic"] = repr((1 - fraction) * float(face["conic"]))
            if "aspheric_coefficients" in face:
                face["aspheric_coefficients"] = [repr((1 - fraction) * float(x)) for x in face["aspheric_coefficients"]]
    else:
        i = faces.index(_one(faces, "surface_id", op["from_surface_id"]))
        if i + 1 >= len(faces) or faces[i + 1]["surface_id"] != op["to_surface_id"]:
            raise _refuse("the two surfaces must delimit one material gap in propagation order")
        _one(document.get("model_materials", []), "material_id", op["material_id"])
        model["media"][i] = op["material_id"]
    return [_change(entry)]


def material_stage(document: dict, components: list[str], materials: list[dict], substitutions: list[dict]) -> dict:
    """Material-only audit candidate in the original configuration space, before Engine normalization.
    Only material definitions and assignments may differ from the original Project.
    """
    current = document
    for material in materials:
        op = {"op": "add_model_material", "material": material}
        current = edit_project.apply_edits(current, [op], validate=False)["project"]
    for substitution in substitutions:
        if substitution.get("op") != "substitute":
            raise _refuse("only material substitutions are allowed at this stage")
        batch = _expand(current, substitution, components)
        current = edit_project.apply_edits(current, batch, validate=False)["project"]
    # The Engine can normalize unrelated empty library lists on add. Preserve
    # the source's representation in the exact material-only comparison.
    return {**document, "optical_models": current["optical_models"], "model_materials": current["model_materials"]}


def mutate(document: dict, components: list[str], mutations: list[dict], *,
           varying: tuple[str, ...] = (), pattern_dir: Path | None = None) -> tuple[dict, list[str], dict | None]:
    """Expand geometry edits in order, then validate one atomic batch against the selected Project.
    ``pattern_dir``: the folder of its modulator pattern files."""
    current, path = document, list(components)
    ops: list[dict[str, Any]] = []
    for op in mutations:
        if op.get("op") == "substitute":
            raise _refuse("apply substitutions before geometry edits")
        batch = _expand(current, op, path)
        changed = edit_project.apply_edits(current, batch, validate=False)["project"]
        if grown := unit_envelope.follow(current, changed, op["model_id"]):  # as an edit of that member does
            changed = edit_project.apply_edits(changed, grown, validate=False)["project"]
        current = changed
        ops.extend([*batch, *grown])
    for name in dict.fromkeys(varying):
        entry = _sequence(current, name, path)
        if entry != _model(current, name):
            ops.append(_change(entry))
    if not ops:
        return document, path, None
    edited = edit_project.apply_edits(document, ops, pattern_dir=pattern_dir)
    return edited["project"], path, edited["record"]
