"""Edit a Project by object ID with explicit units; validate with the Engine; save it as a new file.

Usage:
  os-optics-kit edit BASE.json --edits EDITS.json --out NEW.json [--run RUN_DIR]
  os-optics-kit edit BASE.json --describe [--ids L2,focus]

EDITS.json is a JSON list of operations (or {"ops": [...]}). The operations are the Designer's ``updateProject``
vocabulary, applied in order to a copy of BASE; ``changes`` objects are merged and a ``null`` value removes a field:

  set_component_pose     {instance_id, position_mm?, quaternion_wxyz?}     absolute nominal pose, design frame
  set_source_model       {instance_id, changes}   e.g. {"wavelength_nm": 532, "power_w": {"value": 5, "unit": "mW"}}
  set_observation_pose   {observation_id, position_mm?, quaternion_wxyz?} (device frame when device_instance_id)
  set_observation        {observation_id, changes}
  set_target             {target_id, changes}     bounds in the target's unit (changes.unit when given)
  set_component_product  {instance_id, optical_sku, catalog_version?}
  set_component_model    {instance_id, optical_model_id, custom_part_key?, description?}
  set_retained_dofs      {instance_id, retained_dofs: [{axis, control}]}   set_retained_dof {instance_id, axis, control|null}
  set_design_intent      {design_intent: LAB_ASSEMBLY|OPTICAL_SYSTEM|null}
  set_compute_budget     {compute_budget: {max_paths, max_trace_steps, max_interactions_per_path, max_interference_pairs}|null}
  add_component / remove_component, add_observation / remove_observation, add_target / remove_target
  add_optical_model / update_optical_model / remove_optical_model, add_model_material / update_model_material /
  remove_model_material, add_model_coating / remove_model_coating
  set_value              {address, value}   any other field, at an address of stable ids: "environment/pressure_pa",
                          "observations/image/aperture/radius_mm" (null removes the field)
  set_optical_model_value {model_id, path, value}   one number of a declared model's document, by JSON pointer
                          into "model" (e.g. "/surfaces/1/radius_mm", "/surfaces/0/aspheric_coefficients/0"); the
                          member must exist and hold a number or a decimal string (a string stays a string, written
                          with repr); value in the unit of the member's name suffix or {"value", "unit"}. Applied as
                          the Engine's update_optical_model with the whole model document. The DERIVED envelope of a
                          compound unit grows with a member that the edit moves past it; a stated one stays
  transform_member       {model_id, member_id, translation_mm?, rotation?: {axis, angle_deg} | {quaternion_wxyz}}
                          rigid move of one member of a compound unit (model_id: the unit's optical model), in the
                          member's own axes: the rotation turns it about its own origin, translation_mm is along its
                          axes as they were before the rotation. Every component using the unit gets the move, every
                          copy of an arrayed member turns about its own origin; the DERIVED envelope grows as above,
                          except in a unit with an arrayed member, where it stays
  transform              {selector: {ids|groups|instances|kinds}, translation_mm?, rotation?: {axis, angle_deg} |
                          {quaternion_wxyz}, frame?: "design" | {"component": ID}, pivot?: "frame_origin" |
                          "selection_centroid" | {"point_mm": [x, y, z]} | {"component": ID}}
                          rigid move computed by os_optics.composition; translation and axis are in the frame's
                          axes, so frame {"component": "L2"} with translation_mm [0, 0, 5] moves L2 5 mm along its
                          own optical axis (local +Z). Workspace frames {"group": ID} and {"instance": ID} need a
                          Designer workspace; a Project file has neither, so the Engine refuses them (FRAME_INVALID)

Units: a number is in the field's schema unit (name suffix _mm, _nm, _w/_W, _deg, _rad; target bounds in the
target's unit) or is given as {"value": x, "unit": "u"} with u in nm/um/mm/m, deg/rad/mrad/urad, W/mW/uW. Rotation
angles are degrees; quaternions [w, x, y, z] are unitless. An unknown or incompatible unit refuses the edit.

An argument that is left out is refused (BAD_ARGUMENT), as in the Designer; give null to release a DOF
(set_retained_dof control) or to remove the design intent.

Atomic and retry-safe: every operation applies to the unchanged BASE (never modified); the edited Project is checked
with json_api.check_project and written only when the Engine accepts it, as the normalized document. The modulator
pattern files it binds are read beside BASE and copied beside NEW (OUTPUT_EXISTS when another file of that name is
there, unless --overwrite). The change record
(NEW.changes.json, or --changes) holds every operation as given and normalized, the sha256 digest of the normalized
operations (numbers in schema units and compared as floats, so the same edit written in other units has the same
digest), before/after values of every affected field, the base and output project hashes and the output file sha256.
A field is one changed value, also inside lists: path "model.surfaces[S2].radius_mm" (list elements by their *_id
when they carry one, else by index), pointer "/model/surfaces/1/radius_mm" (RFC 6901, relative to the object, with
the index, as set_optical_model_value takes it); a list element added or removed whole is one field with change
"added" / "removed" (schema_version 2).
A repeated command whose existing record has the same base hash and operations digest, and whose output file still
matches it, reports already_applied: true and writes nothing. Any other existing output is refused unless
--overwrite. --expect-base-hash H refuses (BASE_CHANGED, with the current hash) when BASE no longer hashes to H.

--describe prints a compact index of the Project's objects (id, kind, role); with --ids it adds, per object, the
current editable values with units and frames, the supported operations, retained DOFs, transform frames and pivots,
the numbers of its optical model by the JSON pointer set_optical_model_value takes (an optical model id is an id too),
and the model / catalog wavelength bands from public data (advisory: the Engine run decides validity).

Output: one JSON document on stdout. Exit 0 edited / already applied / described. With --run, status and exit
follow the selected requirements: 0 PASS/NOT_APPLICABLE, 1 FAIL, 2 UNKNOWN, 3 OUT_OF_MODEL_SCOPE when a selected
target is outside its applicable model; run.status keeps the Engine's aggregate status,
and a run the Engine refuses gives RUN_REFUSED (exit 4). A Project with configurations runs each of them:
run.configurations holds their results, and the least favourable one decides status and exit. Exit 4 also for a refused edit or invalid input (JSON
error on stderr).
"""

from __future__ import annotations

import argparse
import copy
import math
from pathlib import Path

from . import geometry3d as g3
from . import pattern_files, project_diff, unit_envelope
from . import workflow_common as wc
from .design_scope import guard_delivery

PROG = "os-optics-kit edit"
TARGET_VALUE_KEYS = ("minimum", "maximum", "target_value", "tolerance_abs")
RECORD_KIND = "opensci-example.project-edit"
#: 2: ``changes[].affected[].fields[]`` open lists (``path`` with list segments, ``pointer``, ``change``); records
#: without ``schema_version`` hold a changed list whole under its dict path.
RECORD_SCHEMA_VERSION = 2
#: Operations of the kit applied as Engine operations (``engine_op``): their record keeps them as given.
KIT_OPS = ("set_optical_model_value", "transform_member")
#: Operations that move an object from where it is: the value that leaves the Project unchanged is 0.
RELATIVE_OPS = ("transform", "transform_member")


class EditError(wc.WorkflowError):
    """A refused edit. ``code``: PROJECT_OP_INVALID (``op_index``, ``op_code``: UNKNOWN_OP, NOT_FOUND, DUPLICATE_ID,
    BAD_ARGUMENT, IN_USE, UNIT_UNKNOWN, UNIT_INCOMPATIBLE), WORKSPACE_OPERATION_REFUSED (a transform; ``problems``),
    PROJECT_REJECTED (the Engine check; ``problems``), BASE_CHANGED, OUTPUT_EXISTS."""


def _op_error(op_code, message, index):
    prefix = "" if index is None else f"op {index}: "
    return EditError("PROJECT_OP_INVALID", f"{prefix}{message}", op_index=index, op_code=op_code)


# --------------------------------------------------------------------------------------------- normalization

def _target_unit_for(unit):
    def unit_for(key):
        return unit if key in TARGET_VALUE_KEYS else wc.field_unit(key)
    return unit_for


def normalize_op(op, index, document):
    """The op with every quantity converted to its schema unit (D3); raises EditError for unknown units."""
    if not isinstance(op, dict):
        raise _op_error("BAD_ARGUMENT", "each op must be an object", index)
    from os_optics.local.project_ops import PROJECT_OPS

    name = op.get("op")
    if name not in PROJECT_OPS and name not in KIT_OPS:
        raise _op_error("UNKNOWN_OP", f"unknown op {name!r}; known: {', '.join((*PROJECT_OPS, *KIT_OPS))}", index)
    if name == "set_optical_model_value":
        return _normalize_model_value(op, index)
    try:
        if name in ("set_target", "add_target"):
            if name == "set_target":
                current = next((t for t in document.get("targets") or [] if t.get("target_id") == op.get("target_id")),
                               {})
                changes = op.get("changes") if isinstance(op.get("changes"), dict) else {}
                unit = changes.get("unit") or current.get("unit")
            else:
                unit = (op.get("target") or {}).get("unit") if isinstance(op.get("target"), dict) else None
            return wc.normalize_quantities(op, unit_for=_target_unit_for(unit))
        if name in ("add_optical_model", "update_optical_model", "add_model_material", "update_model_material",
                    "add_model_coating"):
            return copy.deepcopy(op)  # model documents use decimal strings; passed through as given
        if name in RELATIVE_OPS:
            out = wc.normalize_quantities({k: v for k, v in op.items() if k != "rotation"})
            if "rotation" in op:
                rotation = op["rotation"]
                if isinstance(rotation, dict) and "angle_deg" in rotation:
                    rotation = {**rotation, "angle_deg": wc.to_unit(rotation["angle_deg"], "deg",
                                                                     path="rotation.angle_deg")}
                out["rotation"] = wc.normalize_quantities(rotation, path="rotation")
            if name == "transform_member":
                _check_member_move(out, index)
            return out
        return wc.normalize_quantities(op)
    except wc.WorkflowError as exc:
        if exc.code in ("UNIT_UNKNOWN", "UNIT_INCOMPATIBLE", "BAD_ARGUMENT"):
            raise EditError("PROJECT_OP_INVALID", f"op {index}: {exc}", op_index=index, op_code=exc.code,
                            **exc.details) from None
        raise


def _pointer(path, index):
    """The reference tokens of a JSON pointer (RFC 6901) to a member of a model document."""
    if not isinstance(path, str) or not path.startswith("/") or path == "/":
        raise _op_error("BAD_ARGUMENT", f"path must be a JSON pointer to a member of the model, e.g. "
                        f"\"/surfaces/0/radius_mm\"; got {path!r}", index)
    return [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]


def _member_unit(tokens):
    """Schema unit of a model member: the suffix of its name, or of the list holding it (``position_mm/2``)."""
    named = [t for t in tokens if not t.isdigit()]
    return wc.field_unit(named[-1]) if named else None


def _normalize_model_value(op, index):
    unknown = sorted(set(op) - {"op", "model_id", "path", "value"})
    if unknown:
        raise _op_error("BAD_ARGUMENT", f"set_optical_model_value takes model_id, path and value, not "
                        f"{', '.join(unknown)}", index)
    for key in ("model_id", "path", "value"):
        if key not in op:
            raise _op_error("BAD_ARGUMENT", f"set_optical_model_value needs {key}", index)
    if not isinstance(op["model_id"], str) or not op["model_id"]:
        raise _op_error("BAD_ARGUMENT", "model_id must be a model id", index)
    tokens = _pointer(op["path"], index)
    unit = _member_unit(tokens)
    value = op["value"]
    try:
        if wc.is_quantity(value):
            if unit is None:
                if value["unit"] not in wc.UNITLESS:
                    raise wc.WorkflowError("UNIT_INCOMPATIBLE", f"value: member {op['path']} has no unit; got "
                                           f"{value['unit']!r}", path="value", unit=value["unit"])
                value = value["value"]
            else:
                value = wc.to_unit(value, unit, path="value")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise wc.WorkflowError("BAD_ARGUMENT", f"value: expected a finite number, got {value!r}", path="value")
    except wc.WorkflowError as exc:
        raise EditError("PROJECT_OP_INVALID", f"op {index}: {exc}", op_index=index, op_code=exc.code,
                        **exc.details) from None
    return {"op": "set_optical_model_value", "model_id": op["model_id"], "path": op["path"], "value": float(value)}


def _is_vector(value, size):
    return (isinstance(value, list) and len(value) == size
            and all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in value))


def _check_member_move(op, index):
    unknown = sorted(set(op) - {"op", "model_id", "member_id", "translation_mm", "rotation"})
    if unknown:
        raise _op_error("BAD_ARGUMENT", "transform_member takes model_id, member_id, translation_mm and rotation, "
                        f"not {', '.join(unknown)}", index)
    for key in ("model_id", "member_id"):
        if not isinstance(op.get(key), str) or not op[key]:
            raise _op_error("BAD_ARGUMENT", f"transform_member needs {key}", index)
    if "translation_mm" not in op and "rotation" not in op:
        raise _op_error("BAD_ARGUMENT", "transform_member needs translation_mm, rotation or both", index)
    if "translation_mm" in op and not _is_vector(op["translation_mm"], 3):
        raise _op_error("BAD_ARGUMENT", "translation_mm must be three finite lengths", index)
    if "rotation" not in op:
        return
    rotation = op["rotation"] if isinstance(op["rotation"], dict) else {}
    if set(rotation) == {"axis", "angle_deg"}:
        valid = (_is_vector(rotation["axis"], 3) and any(rotation["axis"])
                 and _is_vector([rotation["angle_deg"]], 1))
    else:
        valid = (set(rotation) == {"quaternion_wxyz"} and _is_vector(rotation["quaternion_wxyz"], 4)
                 and any(rotation["quaternion_wxyz"]))
    if not valid:
        raise _op_error("BAD_ARGUMENT", "rotation must be {axis: [x, y, z], angle_deg} or {quaternion_wxyz}, with "
                        "finite numbers that are not all zero", index)


def _moved_unit(op, document, index):
    """The model document of a compound unit with the member of a normalized ``transform_member`` moved. A part of
    the pose that the move leaves alone keeps its numbers."""
    entry = next((m for m in document.get("optical_models") or []
                  if isinstance(m, dict) and m.get("model_id") == op["model_id"]), None)
    if entry is None or not isinstance(entry.get("model"), dict):
        raise _op_error("NOT_FOUND", f"optical model {op['model_id']!r} does not exist", index)
    model = copy.deepcopy(entry["model"])
    member = next((m for m in model.get("members") or [] if m.get("member_id") == op["member_id"]), None)
    if member is None:
        known = [m.get("member_id") for m in model.get("members") or []]
        raise _op_error("NOT_FOUND", f"optical model {op['model_id']!r} has no member {op['member_id']!r}"
                        + (f"; members: {', '.join(known)}" if known else " (it is not a compound unit)"), index)
    pose = member["pose"]
    q = pose.get("quaternion_wxyz") or [1.0, 0.0, 0.0, 0.0]
    step = op.get("translation_mm") or [0.0, 0.0, 0.0]
    if any(step):
        pose["position_mm"] = [a + b for a, b in zip(pose["position_mm"], g3.rotate(q, step))]
    rotation = op.get("rotation") or {"axis": [0.0, 0.0, 1.0], "angle_deg": 0.0}
    if "axis" in rotation:
        length = g3.norm(rotation["axis"])
        turn = g3.axis_angle([c / length for c in rotation["axis"]], math.radians(rotation["angle_deg"]))
    else:
        turn = rotation["quaternion_wxyz"]
    if any(turn[1:]):
        turned = g3.qmul(q, turn)
        length = math.sqrt(math.fsum(c * c for c in turned))
        pose["quaternion_wxyz"] = [c / length for c in turned]
    return model


def _model_member(document, model_id, path, index):
    """``(model document copy, parent container, key)`` of the member ``path`` of declared model ``model_id``."""
    entry = next((m for m in document.get("optical_models") or []
                  if isinstance(m, dict) and m.get("model_id") == model_id), None)
    if entry is None or not isinstance(entry.get("model"), dict):
        raise _op_error("NOT_FOUND", f"optical model {model_id!r} does not exist", index)
    model = copy.deepcopy(entry["model"])
    parent, key = None, None
    node = model
    for token in _pointer(path, index):
        parent = node
        if isinstance(node, dict) and token in node:
            key = token
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            key = int(token)
        else:
            raise _op_error("NOT_FOUND", f"optical model {model_id!r} has no member {path}", index)
        node = node[key]
    return model, parent, key


def _as_number(value):
    """A model member's number: a JSON number or a decimal string (``None`` for anything else)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def model_value(document, model_id, path):
    """The number a ``set_optical_model_value`` op with ``model_id`` and ``path`` would replace (a decimal string read
    as a float); raises ``EditError`` (``PROJECT_OP_INVALID``, ``NOT_FOUND`` / ``BAD_ARGUMENT``)."""
    _, parent, key = _model_member(document, model_id, path, None)
    number = _as_number(parent[key])
    if number is None:
        raise _op_error("BAD_ARGUMENT", f"member {path} of optical model {model_id!r} is not a number", None)
    return number


def engine_op(op, document, index):
    """The Engine operation of a normalized op on the current ``document``: a ``set_optical_model_value`` becomes
    ``update_optical_model`` with the model's document and that one member replaced, a ``transform_member`` the same
    with the unit's member moved; every other op is returned as is."""
    if op.get("op") == "transform_member":
        return {"op": "update_optical_model", "model_id": op["model_id"],
                "changes": {"model": _moved_unit(op, document, index)}}
    if op.get("op") != "set_optical_model_value":
        return op
    model, parent, key = _model_member(document, op["model_id"], op["path"], index)
    current = parent[key]
    if _as_number(current) is None:
        raise _op_error("BAD_ARGUMENT", f"member {op['path']} of optical model {op['model_id']!r} holds "
                        f"{current!r}, not a number or a decimal string", index)
    parent[key] = repr(float(op["value"])) if isinstance(current, str) else float(op["value"])
    return {"op": "update_optical_model", "model_id": op["model_id"], "changes": {"model": model}}


# Engine operations own edit semantics; the adapter below records display differences.

_COLLECTIONS = (("components", "instance_id", "component"), ("observations", "observation_id", "observation"),
                ("targets", "target_id", "target"), ("optical_models", "model_id", "optical_model"),
                ("model_materials", "material_id", "model_material"), ("model_coatings", "coating_id", "model_coating"))


def _diff(before, after):
    return project_diff.diff(before, after)


def _affected(before, after):
    """Objects whose content differs between two documents, with their changed fields (``project_diff.diff``:
    ``path`` label, ``pointer`` relative to the object, ``before`` / ``after`` of each changed leaf or list
    element)."""
    out = []
    for collection, key, kind in _COLLECTIONS:
        old = {item.get(key): item for item in before.get(collection) or []}
        new = {item.get(key): item for item in after.get(collection) or []}
        for ident in list(old) + [i for i in new if i not in old]:
            if old.get(ident) != new.get(ident):
                entry = {"kind": kind, "id": ident,
                         "fields": _diff(old.get(ident, project_diff.MISSING), new.get(ident, project_diff.MISSING))}
                if ident not in new:
                    entry["removed"] = True
                elif ident not in old:
                    entry["added"] = True
                out.append(entry)
    rest_a = {k: v for k, v in before.items() if k not in {c for c, _, _ in _COLLECTIONS}}
    rest_b = {k: v for k, v in after.items() if k not in {c for c, _, _ in _COLLECTIONS}}
    fields = _diff(rest_a, rest_b)
    if fields:
        out.append({"kind": "project", "id": None, "fields": fields})
    return out


def ops_digest(normalized_ops):
    """sha256 of the normalized operations with every number as a float: the same edit written in other units (1 mm,
    1000 um) or as 1 / 1.0 has the same digest."""
    return wc.canonical_digest(wc.canonical_numbers(normalized_ops))


def normalize_ops(document, ops):
    if isinstance(ops, dict) and "ops" in ops:
        ops = ops["ops"]
    if not isinstance(ops, list) or not ops:
        raise EditError("PROJECT_OP_INVALID", "ops must be a non-empty array", op_index=-1, op_code="BAD_ARGUMENT")
    return list(ops), [normalize_op(op, index, document) for index, op in enumerate(ops)]


def apply_edits(document, ops, *, validate=True, expected_project_hash=None, pattern_dir=None, follow=True):
    """Normalize explicit units, delegate semantic edits to the Engine, and record the change.

    The Engine applies the whole batch before validation. A refused operation or final
    check leaves the original document and files unchanged. ``pattern_dir``: the folder of the
    Project file, where the check reads its modulator pattern files. ``follow=False``: only what the operations
    themselves write, without the derived envelope that ``unit_envelope`` makes follow them.
    """
    from os_optics.local.project_ops import (
        ProjectOpError, ProjectUpdateError, apply_project_ops, update_project,
    )

    base = copy.deepcopy(document)
    given, normalized = normalize_ops(base, ops)
    changes, current, applied = [], base, []
    try:
        for index, op in enumerate(normalized):
            before = current
            applied.append(engine_op(op, current, index))  # a kit op becomes an Engine op on the current document
            current = apply_project_ops(current, [applied[-1]])
            if follow and op["op"] in KIT_OPS:
                for follow_up in unit_envelope.follow(before, current, op["model_id"]):
                    applied.append(follow_up)
                    current = apply_project_ops(current, [follow_up])
            changes.append({"op_index": index, "op": op["op"], "affected": _affected(before, current)})
        # require_check: an edited Project that does not pass the Engine's check is refused (PROJECT_REJECTED with
        # the check's problems), not returned with an unchecked result
        updated = update_project(base, applied, expected_project_hash=expected_project_hash,
                                 require_check=True, pattern_dir=pattern_dir) if validate else None
    except (ProjectOpError, ProjectUpdateError) as exc:
        details = exc.as_dict()
        code, message = details.pop("code"), details.pop("message")
        if isinstance(exc, ProjectOpError):
            details["op_index"] = index
        elif code == "PROJECT_REJECTED" and pattern_dir is not None:
            # the kit's own report names the folder for a file with another SHA-256 too
            details["problems"] = pattern_files.find(current, pattern_dir)[1] or details.get("problems")
        raise EditError(code, message, **details) from None
    record = {"kind": RECORD_KIND, "schema_version": RECORD_SCHEMA_VERSION, "ops": given, "normalized_ops": normalized,
              "ops_digest": ops_digest(normalized), "changes": changes, "warnings": []}
    if updated is None:
        return {"project": current, "record": record}
    checked, base_check = updated.check, wc.check(base, pattern_dir)
    record["warnings"] = updated.warnings
    record["engine_update"] = {k: v for k, v in updated.as_dict().items() if k != "project"}
    record["base"] = {"project_hash": updated.base_project_hash, "document_sha256": wc.canonical_digest(base),
                      "engine_input_hash": base_check.get("engine_input_hash"),
                      "check": "accepted" if base_check.get("ok") else "refused"}
    record["result"] = {"project_hash": updated.project_hash, "engine_input_hash": checked["engine_input_hash"],
                        "catalog_version": checked.get("catalog_version")}
    record["engine"] = wc.engine_identity()
    return {"project": updated.project, "record": record}


def base_hash(document):
    """Engine project hash of ``document`` (None when the Engine refuses it)."""
    return wc.check(document).get("project_hash")


def _replay_key(record):
    base = record.get("base") or {}
    return base.get("project_hash") or base.get("document_sha256"), record.get("ops_digest")


def edit_file(base_path, ops, out_path, *, changes_path=None, overwrite=False, expect_base_hash=None):
    """File workflow of the CLI: read BASE, apply, write OUT + change record (atomic, retry-safe; module docstring).
    The modulator pattern files the edited Project binds are copied from beside BASE to beside OUT.

    Returns ``{"status": "EDITED" | "ALREADY_APPLIED", ...}``."""
    guard_delivery("edit")
    base_path, out_path = Path(base_path), Path(out_path)
    changes_path = Path(changes_path) if changes_path else out_path.with_name(out_path.stem + ".changes.json")
    if out_path.resolve() == base_path.resolve():
        raise EditError("BAD_ARGUMENT", "--out must differ from the base file (the base is never modified)")
    if changes_path.resolve() in (base_path.resolve(), out_path.resolve()):
        raise EditError("BAD_ARGUMENT", "the change record must differ from both the base and output Project files")
    document = wc.read_json(base_path)
    try:
        edited = apply_edits(document, ops, expected_project_hash=expect_base_hash, pattern_dir=base_path.parent)
    except EditError as exc:
        if exc.code == "PROJECT_CHANGED":
            raise EditError("BASE_CHANGED", str(exc), expected_hash=expect_base_hash,
                            current_hash=exc.details.get("project_hash")) from None
        raise
    key = _replay_key(edited["record"])  # the base hash (or digest) and ops digest apply_edits recorded
    if out_path.exists() and not overwrite:
        record = wc.read_json(changes_path) if changes_path.exists() else None
        if record is None:
            raise EditError("OUTPUT_EXISTS", f"{out_path} exists without a change record; use --overwrite to "
                            "replace it", out=out_path.as_posix(), mismatch=["RECORD_MISSING"])
        mismatch = []
        if _replay_key(record)[0] != key[0]:
            mismatch.append("BASE_CHANGED")
        if record.get("ops_digest") != key[1]:
            mismatch.append("OPS_CHANGED")
        if (record.get("output") or {}).get("sha256") != wc.sha256_file(out_path):
            mismatch.append("OUTPUT_MODIFIED")
        if mismatch:
            raise EditError("OUTPUT_EXISTS", f"{out_path} holds a different edit ({', '.join(mismatch)}); use "
                            "--overwrite to replace it", out=out_path.as_posix(), mismatch=mismatch,
                            recorded_base_hash=_replay_key(record)[0], current_base_hash=key[0],
                            recorded_ops_digest=record.get("ops_digest"), ops_digest=key[1])
        pattern_files.carry(edited["project"], base_path.parent, out_path.parent)
        return {"status": "ALREADY_APPLIED", "already_applied": True, "out": out_path.as_posix(),
                "changes": changes_path.as_posix(), "project_hash": record["result"]["project_hash"],
                "base_project_hash": key[0], "ops_digest": key[1]}
    text = wc.json_text(edited["project"])
    record = edited["record"]
    record["base"]["file"] = base_path.as_posix()
    record["output"] = {"file": out_path.as_posix(), "sha256": wc.sha256_bytes(text.encode("utf-8"))}
    record["created"] = wc.utc_now()
    pattern_files.carry(edited["project"], base_path.parent, out_path.parent, overwrite=overwrite)
    wc.write_text_atomic(out_path, text)
    wc.write_text_atomic(changes_path, wc.json_text(record))
    return {"status": "EDITED", "already_applied": False, "out": out_path.as_posix(),
            "changes": changes_path.as_posix(), "project_hash": record["result"]["project_hash"],
            "base_project_hash": key[0], "ops_digest": key[1], "warnings": record["warnings"],
            "affected": [{"op_index": c["op_index"], "op": c["op"],
                          "objects": [{"kind": a["kind"], "id": a["id"], "fields": [f["path"] for f in a["fields"]]}
                                      for a in c["affected"]]} for c in record["changes"]]}


# --------------------------------------------------------------------------------------------- describe

def _rotate(q, v):
    w, x, y, z = q
    n = (w * w + x * x + y * y + z * z) ** 0.5 or 1.0
    w, x, y, z = w / n, x / n, y / n, z / n
    matrix = ((1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)),
              (2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)),
              (2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)))
    return [round(sum(matrix[r][c] * v[c] for c in range(3)), 12) + 0.0 for r in range(3)]


def _pose_view(pose, frame):
    q = pose.get("quaternion_wxyz", [1.0, 0.0, 0.0, 0.0])
    return {"frame": frame, "position_mm": pose.get("position_mm"), "quaternion_wxyz": q,
            "local_axes": {axis: _rotate(q, vec) for axis, vec in (("x", (1, 0, 0)), ("y", (0, 1, 0)),
                                                                   ("z", (0, 0, 1)))}}


def _with_units(values):
    out = {}
    for key, value in (values or {}).items():
        unit = wc.field_unit(key)
        out[key] = {"value": value, "unit": unit} if unit and not isinstance(value, dict) else value
    return out


def _catalog_band(sku):
    from os_optics.local import json_api

    reply = json_api.catalog_product(sku)
    if not reply.get("ok"):
        codes = [p.get("code") for p in reply.get("error", {}).get("problems", [])]
        return {"available": False, "codes": codes}
    product = reply["product"]
    return {"catalog_version": reply["catalog_version"],
            "working_band_nm": (product.get("specifications") or {}).get("working_band_nm"),
            "model_valid_band_nm": [m.get("valid_band_nm") for m in product.get("simulation_models") or []]}


CONVENTIONS = {
    "transform": {"frames": ["design", {"component": "<id>"}],
                  "pivots": ["frame_origin", "selection_centroid", {"point_mm": "[x, y, z] in the frame"},
                             {"component": "<id>"}],
                  "rotation": "{axis, angle_deg} or {quaternion_wxyz}; axis and translation_mm in the frame's axes"},
    "pose": "x_design = R(quaternion_wxyz) x_local + position_mm; local_axes = local x, y, z in design axes",
    "component_origin": "transmissive element: first surface vertex on axis, local +Z = optical axis; reflector or "
                        "plate: coated-face centre, local +Z = outward normal",
    "observation_plane": "local +Z = plane normal; u, v = local x, y",
    "units": "bare numbers in the field's unit (name suffix); or {value, unit}: nm/um/mm/m, deg/rad/mrad/urad, W/mW/uW",
    "retained_dofs": "design intent only (axes Tx..Rz in the component frame); they do not drive a run",
}


#: Longest list of plain numbers (a sampled map, a coefficient table) that ``--describe`` writes out.
LISTED_NUMBERS = 32


def _model_values(node, pointer=""):
    """``{JSON pointer: value with unit}`` of the numbers ``set_optical_model_value`` reaches in a model document, but
    those the document marks ``DERIVED``. A list of more than ``LISTED_NUMBERS`` numbers is one entry."""
    if isinstance(node, dict):
        if node.get("status") == "DERIVED":
            return {}
        items = [(str(key).replace("~", "~0").replace("/", "~1"), value) for key, value in node.items()
                 if key != "model_version"]
    elif isinstance(node, list):
        if len(node) > LISTED_NUMBERS and all(_as_number(value) is not None for value in node):
            return {pointer: {"numbers": len(node), "indices": f"{pointer}/0 to {pointer}/{len(node) - 1}"}}
        items = [(str(i), value) for i, value in enumerate(node)]
    else:
        number = _as_number(node)
        if number is None:
            return {}
        unit = _member_unit(pointer[1:].split("/"))
        return {pointer: {"value": number, "unit": unit} if unit else number}
    return {path: value for token, member in items for path, value in _model_values(member, f"{pointer}/{token}").items()}


def _describe_model(model_id, model):
    """A declared model's kind and editable numbers; a compound's members with the models that hold their surfaces."""
    entry = {"optical_model_id": model_id, "model_kind": model.get("model_kind")}
    if model.get("members"):
        entry["members"] = [{"member_id": m.get("member_id"), "optical_model_id": m.get("model_id")}
                            for m in model["members"]]
        entry["detail"] = "a member's surfaces: --ids with its optical_model_id"
    entry["values"] = _model_values(model)
    return entry


def describe(document, ids=None):
    """Compact object index (``ids`` None) or per-object editing facts (module docstring)."""
    comps = document.get("components") or []
    obs = document.get("observations") or []
    targets = document.get("targets") or []
    models = {m.get("model_id"): m for m in document.get("optical_models") or []}
    if ids is None:
        index = []
        for c in comps:
            binding = (c.get("product") or {}).get("optical_sku") or c.get("optical_model_id") or (
                "source_model" if c.get("source_model") else None)
            index.append({"id": c["instance_id"], "kind": "component", "role": c.get("optical_role"),
                          "binding": binding, "position_mm": (c.get("nominal_pose") or {}).get("position_mm")})
        for o in obs:
            index.append({"id": o["observation_id"], "kind": "observation",
                          "position_mm": (o.get("pose") or {}).get("position_mm"),
                          **({"device_instance_id": o["device_instance_id"]} if o.get("device_instance_id") else {})})
        for t in targets:
            index.append({"id": t["target_id"], "kind": "target", "metric": t.get("metric"), "unit": t.get("unit"),
                          "observation_id": t.get("observation_id")})
        return {"objects": index, "detail": "add --ids ID[,ID...] for editable values, units, frames and ops"}
    units = wc.target_metric_units()
    details, missing = [], []
    for ident in ids:
        c = next((x for x in comps if x.get("instance_id") == ident), None)
        o = next((x for x in obs if x.get("observation_id") == ident), None)
        t = next((x for x in targets if x.get("target_id") == ident), None)
        if c is not None:
            entry = {"id": ident, "kind": "component", "role": c.get("optical_role"),
                     "pose": _pose_view(c.get("nominal_pose") or {}, "design"),
                     "retained_dofs": c.get("retained_dofs") or [],
                     "ops": ["set_component_pose", "transform", "set_retained_dof", "set_retained_dofs",
                             "remove_component"], "applicability": {}}
            if c.get("source_model"):
                entry["source_model"] = _with_units(c["source_model"])
                entry["ops"].insert(1, "set_source_model")
            if c.get("product"):
                entry["product"] = c["product"]
                entry["ops"] += ["set_component_product", "set_component_model"]
                entry["applicability"]["catalog"] = _catalog_band(c["product"].get("optical_sku"))
            if c.get("optical_model_id"):
                model = (models.get(c["optical_model_id"]) or {}).get("model") or {}
                entry["optical_model"] = _describe_model(c["optical_model_id"], model)
                entry["ops"] += ["set_component_model", "set_component_product", "update_optical_model",
                                 "set_optical_model_value", *(["transform_member"] if model.get("members") else [])]
                entry["applicability"]["model_valid_band_nm"] = model.get("valid_band_nm")
            details.append(entry)
        elif o is not None:
            frame = {"component": o["device_instance_id"]} if o.get("device_instance_id") else "design"
            details.append({"id": ident, "kind": "observation", "pose": _pose_view(o.get("pose") or {}, frame),
                            "values": _with_units({k: v for k, v in o.items() if k not in ("pose", "observation_id")}),
                            "targets": [x["target_id"] for x in targets if x.get("observation_id") == ident],
                            "ops": ["set_observation_pose", "set_observation", "transform", "remove_observation"]})
        elif t is not None:
            entry = {"id": ident, "kind": "target", "metric": t.get("metric"), "unit": t.get("unit"),
                     "metric_unit": units.get(t.get("metric")), "observation_id": t.get("observation_id"),
                     "bounds": {k: t[k] for k in ("minimum", "maximum", "target_value", "tolerance_abs",
                                                  "tolerance_rel") if t.get(k) is not None},
                     "bounds_unit": t.get("unit"), "ops": ["set_target", "remove_target"]}
            if entry["metric_unit"] is not None and entry["metric_unit"] != t.get("unit"):
                entry["warning"] = "TARGET_UNIT_MISMATCH"
            details.append(entry)
        elif ident in models:
            model = models[ident].get("model") or {}
            details.append({"id": ident, "kind": "optical_model", **_describe_model(ident, model),
                            "used_by": [x["instance_id"] for x in comps if x.get("optical_model_id") == ident]
                            + [m["model_id"] for m in models.values() if any(
                                part.get("model_id") == ident for part in (m.get("model") or {}).get("members") or [])],
                            "ops": ["set_optical_model_value", *(["transform_member"] if model.get("members") else []),
                                    "update_optical_model", "remove_optical_model"]})
        else:
            missing.append(ident)
    return {"objects": details, "missing": missing, "conventions": CONVENTIONS}


# --------------------------------------------------------------------------------------------- CLI

def main(argv=None):
    def workflow():
        parser = wc.ArgumentParser(prog=PROG, description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
        parser.add_argument("base", type=Path, help="Base Project JSON (never modified)")
        parser.add_argument("--edits", type=Path, help="JSON list of operations, or {\"ops\": [...]}")
        parser.add_argument("--out", type=Path, help="New Project file to write")
        parser.add_argument("--changes", type=Path, help="Change record path (default: OUT stem + .changes.json)")
        parser.add_argument("--overwrite", action="store_true", help="Replace an existing OUT holding another edit")
        parser.add_argument("--expect-base-hash", help="Refuse with BASE_CHANGED unless BASE has this project hash")
        parser.add_argument("--run", type=Path, help="Also run the edited Project into this run directory "
                            "(reused without rerunning when it already holds a CURRENT run of it)")
        parser.add_argument("--describe", action="store_true", help="Print the object index instead of editing")
        parser.add_argument("--ids", help="With --describe: comma-separated object ids to detail")
        args = parser.parse_args(argv)
        if args.describe:
            ids = [i for i in args.ids.split(",") if i] if args.ids else None
            document = wc.read_json(args.base)
            if not isinstance(document, dict) or document.get("schema") != "opensci.project":
                raise wc.WorkflowError("PROJECT_INVALID", f"{args.base} is not an OS Optics Project (its schema is not "
                                       f"opensci.project); 'os-optics project check \"{args.base}\"' says more")
            return {"status": "DESCRIBED", **describe(document, ids)}
        if args.edits is None or args.out is None:
            raise ValueError("--edits and --out are required (or use --describe)")
        wc.refuse_directory(args.out)
        wc.refuse_directory(args.changes)
        result = edit_file(args.base, wc.read_json(args.edits), args.out, changes_path=args.changes,
                           overwrite=args.overwrite, expect_base_hash=args.expect_base_hash)
        if args.run is not None:
            result["run"] = run_edited(args.out, args.run)
            result["status"] = outcome_status(result["run"])
        return result

    return wc.emit(lambda: wc.refuse_denied_output(workflow), {**wc.WORKFLOW_EXIT_CODES, "DESCRIBED": 0, "RUN_REFUSED": 4},
                   execution_of=lambda summary: (summary.get("run") or {}).get("execution"))


def outcome_status(run):
    """Exit status of the selected requirements; the execution is kept separately in ``run`` (a PARTIAL run exits 3
    whatever this status, ``wc.requirement_exit_code``)."""
    outcome = run.get("outcome")
    if outcome == "OUT_OF_MODEL":
        return "OUT_OF_MODEL_SCOPE"
    if outcome in ("UNKNOWN", "FAIL"):
        return outcome
    return outcome or run["status"]


def _fed_run(project_path, run_dir):
    """The run through the Kit's live feed, where the environment asks for one (``live.auto.fed_run``): the Engine's
    exit code, 0 to 3 when the run directory now holds the run. Anything else (no feed asked for, a run the feed or
    the Engine refused) leaves the run to ``run_edited``, whose own run reports a refusal with its problems."""
    try:
        from .live.auto import fed_run

        return fed_run(project_path, run_dir)
    except Exception:  # noqa: BLE001 - the feed is never a reason for an edit's run to fail
        return None


def run_edited(project_path, run_dir):
    """Run a saved Project into ``run_dir`` (or reuse a CURRENT run there); compact summary with the outcome. A Project
    with configurations runs each of them (``_configurations_summary``)."""
    guard_delivery("run_edited")
    from os_optics.local import LocalRunError, load_project, run_optical_project
    from os_optics.local.configurations import run_configured_project

    run_dir = Path(run_dir)
    configured = bool(wc.read_json(project_path).get("configurations"))
    reused = False
    if (run_dir / ("comparison.json" if configured else "local_validation.json")).exists() and \
            wc.freshness(project_path, run_dir)["freshness"] == "CURRENT":
        reused = True
    elif _fed_run(project_path, run_dir) not in (0, 1, 2, 3):  # no live feed, or no run through it
        try:
            run = run_configured_project if configured else run_optical_project
            run(load_project(wc.read_json(project_path)), output_dir=run_dir, pattern_dir=Path(project_path).parent)
        except LocalRunError as exc:
            return {"status": "RUN_REFUSED", "run_dir": run_dir.as_posix(),
                    "problems": [p.as_dict() for p in exc.problems]}
    return _configurations_summary(run_dir, reused) if configured else _run_summary(run_dir, reused)


#: Which configuration's outcome stands for the run, most decisive first.
CONFIGURATION_OUTCOMES = ("ERROR", "FAIL", "OUT_OF_MODEL", "UNKNOWN", "PASS", "NOT_APPLICABLE")


def _configurations_summary(run_dir, reused):
    """The summary of every configuration of the run; ``outcome`` is the least favourable one of them, ``execution`` the
    first that did not complete, as the Engine's exit code of such a run takes them."""
    from .run_configurations import configuration_runs

    rows = [{"configuration_id": entry["configuration_id"],
             **({"status": "RUN_REFUSED", "outcome": "ERROR", "execution": entry.get("execution"),
                 "problems": entry.get("problems")} if directory is None else _run_summary(directory, reused))}
            for entry, directory in configuration_runs(run_dir)]
    decisive = min(rows, key=lambda row: CONFIGURATION_OUTCOMES.index(row["outcome"]))
    execution = next((row["execution"] for row in rows if (row["execution"] or {}).get("outcome") != "COMPLETED"),
                     decisive["execution"])
    return {"status": decisive["status"], "outcome": decisive["outcome"], "reused": reused,
            "run_dir": run_dir.as_posix(), "execution": execution, "configurations": rows}


def _run_summary(run_dir, reused):
    summary, fields = wc.read_saved_run(run_dir)
    return {"status": summary["status"], "outcome": fields["outcome"], "reused": reused,
            "run_dir": run_dir.as_posix(), "targets": fields["targets"],
            "execution": fields["execution"], "requirements": fields["requirements"],
            "model_scope_issues": fields["model_scope_issues"], "out_of_model_issues": fields["out_of_model_issues"],
            "warnings": fields["warnings"], "identity": fields["identity"]}


if __name__ == "__main__":
    raise SystemExit(main())
