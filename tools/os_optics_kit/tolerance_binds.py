"""What a tolerance or sensitivity parameter perturbs: its element, surface and manufacturing field (``binds``).

A parameter of a ``tolerance`` or ``sensitivity`` spec (and a compensator) may state ``"binds": {"element": ID,
"surface": ID or null, "field": NAME}``. ``validate`` checks that object; the study tools carry it into
``study.json`` and ``summary.json`` only when it is given, so a spec without it writes the same outputs as before.

``infer(ops, project)`` reads the binding from the parameter's op templates where it is unambiguous: every op that
carries the ``"$value"`` placeholder must name the same element, surface and field, and the placeholder must sit in
one place. The rules (``project``: the study's base Project; ``None`` leaves the rules that need it unresolved):

* ``set_optical_model_value {model_id, path}``: the element is the one component whose ``optical_model_id`` is the
  model (the Project is needed); a path ``/surfaces/<i>/<member>`` names the surface ``surface_id`` of entry ``i``
  (``S<i+1>`` when the entry has none) and the field ``FIELD_NAMES`` gives the member (``radius_mm`` -> ``R``,
  ``conic``, ``aspheric_coefficients/<j>`` -> ``aspheric_coefficient[<j>]``, ``vertex_z_mm`` -> ``vertex_z``,
  ``clear_radius_mm`` -> ``clear_radius``; another member: its name without the unit suffix); any other path names
  no surface and the member as the field. A model that one member of a compound unit uses is bound to that member,
  ``UNIT/MEMBER`` as in ``cad export``, when the reader asks for members (the tolerance report); a study's own checks
  leave it unbound, so their records do not change.
* ``transform`` of one element by id (``selector: {"ids": [ID]}``, a component or an observation plane): a
  translation along one axis of the element's own frame is ``axial`` (local Z) or ``decentre_x`` / ``decentre_y``; a
  rotation about one of its own axes through its origin is ``tilt_x`` / ``tilt_y`` or ``roll`` (local Z). The move is
  stated in its ``frame``; the frame of the element itself needs no Project, another frame (``design``, another
  component) needs the element's pose from the Project, and a pivot that is not the element's origin, a move that
  mixes axes or a selection of several elements is not bound.
* ``transform_member``: the same fields for the member of the one component that uses the unit, ``UNIT/MEMBER``; the
  move is always stated in the member's own axes about its origin.
* ``set_component_pose`` with the placeholder in one ``position_mm`` component: that design axis mapped to the
  element's own axes, as for a design-frame translation.
* ``set_source_model {instance_id, changes}`` with the placeholder in one change: the source and that field
  (without its unit suffix: ``waist_radius_mm`` -> ``waist_radius``).

Anything else (other ops, a build function without ops, placeholders in several places, ops binding different
fields) is unbound, with the reason. The report lists an unbound parameter as ``PARAM_UNBOUND``.
"""

from __future__ import annotations

import math

from . import workflow_common as wc

BIND_KEYS = ("element", "surface", "field")
PLACEHOLDER = "$value"
#: Field names of an optical model's surface members (``set_optical_model_value`` paths).
FIELD_NAMES = {"radius_mm": "R", "conic": "conic", "aspheric_coefficients": "aspheric_coefficient",
               "vertex_z_mm": "vertex_z", "clear_radius_mm": "clear_radius"}
TRANSLATION_FIELDS = ("decentre_x", "decentre_y", "axial")
ROTATION_FIELDS = ("tilt_x", "tilt_y", "roll")
#: How far from 1 the component of a unit axis may be and still count as that axis; positions agree within this (mm).
AXIS_TOLERANCE = 1e-9
_UNIT_SUFFIXES = ("_mm", "_nm", "_um", "_deg", "_rad", "_w", "_W")


# --------------------------------------------------------------------------------------------- validation

def validate(raw, name, *, code="SPEC_INVALID"):
    """The validated ``binds`` of parameter ``name`` (``{element, surface, field}``, surface None when omitted), or
    None when ``raw`` is None. Raises ``WorkflowError(code)`` for anything else."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise wc.WorkflowError(code, f"parameter {name!r}: binds must be an object {{element, surface, field}}",
                               parameter=name)
    unknown = sorted(set(raw) - set(BIND_KEYS))
    if unknown:
        raise wc.WorkflowError(code, f"parameter {name!r}: binds has unknown keys {unknown}; known: "
                               f"{list(BIND_KEYS)}", parameter=name)
    out = {}
    for key in BIND_KEYS:
        value = raw.get(key)
        if value is None and key == "surface":
            out[key] = None
            continue
        if not isinstance(value, str) or not value.strip():
            raise wc.WorkflowError(code, f"parameter {name!r}: binds.{key} must be a non-empty string"
                                   + (" or null" if key == "surface" else ""), parameter=name)
        out[key] = value
    return out


def check_against(binds, name, project, *, code="BINDS_INVALID"):
    """Refuse a binding whose element is not a component or observation plane of ``project``, or whose surface is not
    a ``surface_id`` of the element's surface model."""
    elements = {**_unit_members(project), **_elements(project)}
    element = elements.get(binds["element"])
    if element is None:
        raise wc.WorkflowError(code, f"parameter {name!r}: binds.element {binds['element']!r} is not a component, "
                               "observation plane or unit member of the Project", parameter=name, known=sorted(elements))
    surfaces = _surface_ids(project, element)
    if binds["surface"] is not None and surfaces and binds["surface"] not in surfaces:
        raise wc.WorkflowError(code, f"parameter {name!r}: binds.surface {binds['surface']!r} is not a surface of "
                               f"{binds['element']!r}", parameter=name, known=surfaces)


# --------------------------------------------------------------------------------------------- project facts

def _elements(project):
    """``{id: component or observation}`` of ``project`` ({} without one)."""
    if not isinstance(project, dict):
        return {}
    out = {}
    for component in project.get("components") or []:
        if isinstance(component, dict) and isinstance(component.get("instance_id"), str):
            out[component["instance_id"]] = component
    for observation in project.get("observations") or []:
        if isinstance(observation, dict) and isinstance(observation.get("observation_id"), str):
            out.setdefault(observation["observation_id"], observation)
    return out


def _unit_members(project):
    """``{UNIT/MEMBER: {"optical_model_id"}}`` of the members of the compound units among the components."""
    return {f"{element_id}/{member['member_id']}": {"optical_model_id": member.get("model_id")}
            for element_id, element in _elements(project).items()
            for member in (model_of(project, element) or {}).get("members") or []
            if isinstance(member, dict) and isinstance(member.get("member_id"), str)}


def model_of(project, element):
    """The optical model document (``model``) of a component, or None."""
    model_id = element.get("optical_model_id") if isinstance(element, dict) else None
    for entry in (project or {}).get("optical_models") or []:
        if isinstance(entry, dict) and entry.get("model_id") == model_id and model_id is not None:
            return entry.get("model") if isinstance(entry.get("model"), dict) else None
    return None


def _surface_ids(project, element):
    model = model_of(project, element)
    surfaces = (model or {}).get("surfaces")
    if not isinstance(surfaces, list):
        return []
    return [surface_label(surfaces, i) for i in range(len(surfaces))]


def surface_label(surfaces, index):
    """``surface_id`` of entry ``index`` of a model's surfaces, or ``S<index+1>``."""
    entry = surfaces[index] if 0 <= index < len(surfaces) else None
    if isinstance(entry, dict) and isinstance(entry.get("surface_id"), str):
        return entry["surface_id"]
    return f"S{index + 1}"


def _pose(element):
    """``(position, quaternion)`` of a component's nominal pose or a free observation plane's pose, or None."""
    if not isinstance(element, dict):
        return None
    pose = element.get("nominal_pose") if "instance_id" in element else (
        None if element.get("device_instance_id") is not None else element.get("pose"))
    if not isinstance(pose, dict):
        return None
    position, q = pose.get("position_mm"), pose.get("quaternion_wxyz", [1.0, 0.0, 0.0, 0.0])
    if not (_vector(position, 3) and _vector(q, 4)):
        return None
    norm = math.sqrt(math.fsum(c * c for c in q))
    if not norm > 0:
        return None
    return [float(c) for c in position], [c / norm for c in q]


def _vector(value, size):
    return (isinstance(value, list) and len(value) == size
            and all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in value))


def _rotate(q, v):
    """``q v q*`` for a unit quaternion ``[w, x, y, z]``."""
    w, x, y, z = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return [v[0] + w * tx + (y * tz - z * ty), v[1] + w * ty + (z * tx - x * tz), v[2] + w * tz + (x * ty - y * tx)]


def _conjugate(q):
    return [q[0], -q[1], -q[2], -q[3]]


def _local_axis(direction):
    """Index 0, 1 or 2 of the local axis a unit ``direction`` lies along, or None."""
    for index, component in enumerate(direction):
        if abs(abs(component) - 1.0) <= AXIS_TOLERANCE:
            return index
    return None


# --------------------------------------------------------------------------------------------- inference

def is_placeholder(value):
    return value == PLACEHOLDER or (isinstance(value, dict) and set(value) == {PLACEHOLDER})


def has_placeholder(value):
    if is_placeholder(value):
        return True
    if isinstance(value, dict):
        return any(has_placeholder(item) for item in value.values())
    if isinstance(value, list):
        return any(has_placeholder(item) for item in value)
    return False


class _Unbound(Exception):
    """A rule that does not bind; the message is the reason."""


def infer(ops, project=None, *, members=False):
    """``{"binds": {...}, "rule": text}`` when the op templates bind the parameter (module docstring), else
    ``{"binds": None, "reason": text}``. ``members``: also bind a surface of a compound unit's member."""
    if not isinstance(ops, list) or not ops:
        return {"binds": None, "reason": "the parameter has no ops (a build function): state its binds"}
    found = []
    try:
        for index, op in enumerate(ops):
            if not has_placeholder(op):
                continue
            name = op.get("op") if isinstance(op, dict) else None
            rule = _RULES.get(name)
            if rule is None:
                raise _Unbound(f"op {index} ({name}) does not perturb an element, surface and manufacturing field "
                               "the kit can name: state binds")
            found.append(rule(op, project, members) if rule is _model_value else rule(op, project))
    except _Unbound as exc:
        return {"binds": None, "reason": str(exc)}
    if not found:
        return {"binds": None, "reason": "no op carries the \"$value\" placeholder"}
    bindings = {wc.canonical_json(binds) for binds, _rule in found}
    if len(bindings) > 1:
        return {"binds": None, "reason": "the ops perturb several fields (" + "; ".join(
            f"{b['element']} {b['surface'] or '-'} {b['field']}" for b, _rule in found) + "): state binds"}
    return {"binds": found[0][0], "rule": "; ".join(sorted({rule for _binds, rule in found}))}


def _model_value(op, project, members=False):
    model_id, path = op.get("model_id"), op.get("path")
    if not isinstance(model_id, str) or not isinstance(path, str) or not path.startswith("/"):
        raise _Unbound("set_optical_model_value without a model_id and a JSON pointer path")
    if has_placeholder(path) or not is_placeholder(op.get("value")):
        raise _Unbound("set_optical_model_value whose placeholder is not its value")
    if not isinstance(project, dict):
        raise _Unbound(f"the component of optical model {model_id!r} needs the Project")
    placed = {**_elements(project), **(_unit_members(project) if members else {})}
    users = sorted(name for name, element in placed.items() if element.get("optical_model_id") == model_id)
    if len(users) != 1:
        raise _Unbound(f"optical model {model_id!r} is used by {len(users)} components"
                       + (f" ({', '.join(users)})" if users else "") + ": state binds")
    element = users[0]
    parts = [p.replace("~1", "/").replace("~0", "~") for p in path.split("/")[1:]]
    if len(parts) >= 3 and parts[0] == "surfaces" and parts[1].isdigit():
        model = model_of(project, placed[element]) or {}
        surfaces = model.get("surfaces") if isinstance(model.get("surfaces"), list) else []
        surface = surface_label(surfaces, int(parts[1]))
        field = _field(parts[2], parts[3:])
    else:
        surface, field = None, _field(parts[0], parts[1:]) if parts else None
    if not field:
        raise _Unbound(f"set_optical_model_value path {path!r} names no member")
    return {"element": element, "surface": surface, "field": field}, f"set_optical_model_value {path}"


def _field(member, rest):
    name = FIELD_NAMES.get(member)
    if name is None:
        name = next((member[:-len(s)] for s in _UNIT_SUFFIXES if member.endswith(s) and len(member) > len(s)), member)
    return name + "".join(f"[{part}]" for part in rest)


def _placeholder_index(vector, what):
    if not isinstance(vector, list) or len(vector) != 3:
        raise _Unbound(f"{what} is not a 3-vector")
    marked = [i for i, c in enumerate(vector) if has_placeholder(c)]
    if len(marked) != 1 or not is_placeholder(vector[marked[0]]):
        raise _Unbound(f"{what} carries the placeholder in {len(marked)} components: the move mixes axes")
    if not all(isinstance(c, (int, float)) and not isinstance(c, bool) for i, c in enumerate(vector) if i != marked[0]):
        raise _Unbound(f"{what} has components that are not numbers")
    return marked[0]


def _element_pose(project, element_id, why):
    if not isinstance(project, dict):
        raise _Unbound(f"{why} needs the Project (the pose of {element_id!r})")
    element = _elements(project).get(element_id)
    if element is None:
        raise _Unbound(f"{element_id!r} is not a component or observation plane of the Project")
    pose = _pose(element)
    if pose is None:
        raise _Unbound(f"{element_id!r} has no pose of its own in the Project (an attached plane)")
    return pose


def _frame(op, element_id, project):
    """``(quaternion of the frame, position of its origin)``; quaternion None when it is the element's own frame."""
    frame = op.get("frame")
    if frame is None or frame == "design":
        return [1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    if isinstance(frame, dict) and set(frame) == {"component"}:
        if frame["component"] == element_id:
            return None, None
        position, q = _element_pose(project, frame["component"], "a transform in another component's frame")
        return q, position
    raise _Unbound(f"transform frame {frame!r} is not the design frame or a component frame")


def _in_element(direction, frame_q, element_id, project, why):
    """``direction`` (in the frame) in the element's own axes."""
    if frame_q is None:
        return direction
    _position, q = _element_pose(project, element_id, why)
    return _rotate(_conjugate(q), _rotate(frame_q, direction))


def _transform_element(op):
    selector = op.get("selector")
    ids = selector.get("ids") if isinstance(selector, dict) and set(selector) == {"ids"} else None
    if not isinstance(ids, list) or len(ids) != 1 or not isinstance(ids[0], str):
        return None
    return ids[0]


def _transform(op, project):
    element_id = _transform_element(op)
    if element_id is None:
        raise _Unbound("the transform does not select one element by id")
    translation, rotation = op.get("translation_mm"), op.get("rotation")
    if has_placeholder(translation) and has_placeholder(rotation):
        raise _Unbound("the transform carries the placeholder in both its translation and its rotation")
    frame_q, frame_origin = _frame(op, element_id, project)
    if has_placeholder(translation):
        axis = [0.0, 0.0, 0.0]
        axis[_placeholder_index(translation, "translation_mm")] = 1.0
        local = _local_axis(_in_element(axis, frame_q, element_id, project, "a design-frame translation"))
        if local is None:
            raise _Unbound(f"the translation of {element_id!r} is not along one of its own axes")
        frame = "own" if frame_q is None else "mapped"
        return ({"element": element_id, "surface": None, "field": TRANSLATION_FIELDS[local]},
                f"transform translation ({frame} axes)")
    if not isinstance(rotation, dict) or set(rotation) != {"axis", "angle_deg"} or not is_placeholder(
            rotation["angle_deg"]) or not _vector(rotation["axis"], 3):
        raise _Unbound("the transform's placeholder is not the angle of an axis rotation with a numeric axis")
    norm = math.sqrt(math.fsum(c * c for c in rotation["axis"]))
    if not norm > 0:
        raise _Unbound("the rotation axis is zero")
    axis = [c / norm for c in rotation["axis"]]
    _check_pivot(op, element_id, frame_q, frame_origin, project)
    local = _local_axis(_in_element(axis, frame_q, element_id, project, "a design-frame rotation"))
    if local is None:
        raise _Unbound(f"the rotation of {element_id!r} is not about one of its own axes")
    return ({"element": element_id, "surface": None, "field": ROTATION_FIELDS[local]},
            "transform rotation about the element's origin")


def _transform_member(op, project):
    model_id, member_id = op.get("model_id"), op.get("member_id")
    if not isinstance(project, dict):
        raise _Unbound(f"the component of optical model {model_id!r} needs the Project")
    users = sorted(name for name, element in _elements(project).items() if element.get("optical_model_id") == model_id)
    if len(users) != 1:
        raise _Unbound(f"optical model {model_id!r} is used by {len(users)} components"
                       + (f" ({', '.join(users)})" if users else "") + ": state binds")
    element_id = f"{users[0]}/{member_id}"
    if element_id not in _unit_members(project):
        raise _Unbound(f"optical model {model_id!r} has no member {member_id!r}")
    own = {**op, "selector": {"ids": [element_id]}, "frame": {"component": element_id}}
    binds, _rule = _transform(own, project)
    return binds, "transform_member (the member's own axes)"


def _check_pivot(op, element_id, frame_q, frame_origin, project):
    """Refuse (unbound) a rotation whose pivot is not the element's own origin."""
    pivot = op.get("pivot", "frame_origin")
    if pivot == "selection_centroid" or pivot == {"component": element_id}:
        return
    if frame_q is None and (pivot in (None, "frame_origin") or pivot == {"point_mm": [0, 0, 0]}):
        return
    position, _q = _element_pose(project, element_id, "a rotation about another pivot")
    if pivot in (None, "frame_origin"):
        point = frame_origin if frame_q is not None else position
    elif isinstance(pivot, dict) and set(pivot) == {"point_mm"} and _vector(pivot["point_mm"], 3):
        if frame_q is None:
            frame_position, own_q = _element_pose(project, element_id, "a pivot point")
            frame_q, frame_origin = own_q, frame_position
        point = [a + b for a, b in zip(_rotate(frame_q, [float(c) for c in pivot["point_mm"]]), frame_origin)]
    elif isinstance(pivot, dict) and set(pivot) == {"component"} and isinstance(pivot["component"], str):
        point = _element_pose(project, pivot["component"], "a rotation about another component")[0]
    else:
        raise _Unbound(f"pivot {pivot!r} is not understood")
    if max(abs(a - b) for a, b in zip(point, position)) > AXIS_TOLERANCE:
        raise _Unbound(f"the rotation of {element_id!r} turns about a point other than its origin (tilt and "
                       "decentre together)")


def _component_pose(op, project):
    element_id = op.get("instance_id")
    if not isinstance(element_id, str):
        raise _Unbound("set_component_pose without an instance_id")
    if has_placeholder(op.get("quaternion_wxyz")):
        raise _Unbound("set_component_pose with the placeholder in its quaternion")
    axis = [0.0, 0.0, 0.0]
    axis[_placeholder_index(op.get("position_mm"), "position_mm")] = 1.0
    local = _local_axis(_in_element(axis, [1.0, 0.0, 0.0, 0.0], element_id, project, "set_component_pose"))
    if local is None:
        raise _Unbound(f"the position change of {element_id!r} is not along one of its own axes")
    return {"element": element_id, "surface": None, "field": TRANSLATION_FIELDS[local]}, "set_component_pose position"


def _source_model(op, project):
    element_id, changes = op.get("instance_id"), op.get("changes")
    if not isinstance(element_id, str) or not isinstance(changes, dict):
        raise _Unbound("set_source_model without an instance_id and changes")
    marked = [key for key, value in changes.items() if has_placeholder(value)]
    if len(marked) != 1 or not is_placeholder(changes[marked[0]]):
        raise _Unbound(f"set_source_model carries the placeholder in {len(marked)} changes")
    return {"element": element_id, "surface": None, "field": _field(marked[0], [])}, "set_source_model change"


_RULES = {"set_optical_model_value": _model_value, "transform": _transform, "transform_member": _transform_member,
          "set_component_pose": _component_pose, "set_source_model": _source_model}


def binding(parameter, project=None, *, code="BINDS_INVALID", members=False):
    """The binding of a study parameter (or compensator): its stated ``binds`` (validated, and checked against
    ``project`` when given) or the inferred one (``members``: ``infer``). ``{"binds", "source": "spec" | "inferred" | None, "rule",
    "reason"}``."""
    name = parameter.get("name")
    stated = validate(parameter.get("binds"), name, code=code)
    if stated is not None:
        if isinstance(project, dict):
            check_against(stated, name, project, code=code)
        return {"binds": stated, "source": "spec", "rule": None, "reason": None}
    inferred = infer(parameter.get("ops"), project, members=members)
    if inferred["binds"] is None:
        return {"binds": None, "source": None, "rule": None, "reason": inferred["reason"]}
    return {"binds": inferred["binds"], "source": "inferred", "rule": inferred["rule"], "reason": None}


_POSE_VECTORS = ("position_mm", "quaternion_wxyz")


def _pose_assignments(op):
    """Absolute writes as (element, vector, optional index, value), including constant coordinates."""
    action = op.get("op")
    if action == "set_component_pose":
        element, pose = op.get("instance_id"), op
    elif action == "set_observation_pose":
        element, pose = op.get("observation_id"), op
    elif action == "set_observation" and isinstance(op.get("changes"), dict) and "pose" in op["changes"]:
        element, pose = op.get("observation_id"), op["changes"]["pose"]
    elif action == "set_value" and isinstance(op.get("address"), str):
        parts = op["address"].lstrip("/").split("/")
        if len(parts) < 3 or (parts[0], parts[2]) not in (("components", "nominal_pose"), ("observations", "pose")):
            return
        element, pose = parts[1], op.get("value")
        if len(parts) > 3:
            if parts[3] in _POSE_VECTORS:
                yield element, parts[3], parts[4] if len(parts) == 5 else None, pose
            return
    else:
        return
    # Replacing the whole pose also discards an omitted quaternion.
    for key in _POSE_VECTORS:
        if action in ("set_observation", "set_value") or key in pose:
            yield element, key, None, pose.get(key) if isinstance(pose, dict) else None


def _position_indices(op, member):
    """Design coordinates a single-axis translation changes, for indexed set_value writes."""
    if op.get("frame") in (None, "design"):
        return [str(i) for i, item in enumerate(op["translation_mm"]) if has_placeholder(item)]
    pose, bind = member["pose"], member["binds"]
    if not pose or not bind or bind["field"] not in TRANSLATION_FIELDS:
        return [None]  # no Project at spec-only normalization; a whole-vector write still conflicts
    axis = [0.0, 0.0, 0.0]
    axis[TRANSLATION_FIELDS.index(bind["field"])] = 1.0
    direction = _rotate(pose["quaternion_wxyz"], axis)
    return [str(i) for i, component in enumerate(direction) if abs(component) > AXIS_TOLERANCE]


def _writes_member_pose(op):
    """Whether an absolute write replaces the pose of a member of the unit ``model_id``."""
    if op.get("op") == "set_optical_model_value":
        parts = str(op.get("path")).split("/")
        return parts[1:2] == ["members"] and parts[3:4] in ([], ["pose"])
    return op.get("op") == "update_optical_model" and "model" in (op.get("changes") or {})


def check_pose_writes(parameters, members, *, code):
    """Track sampled vectors in edit order. A later absolute write replaces even axes without a placeholder."""
    sampled = {}
    moved_units = {}  # unit's optical model -> the parameter whose transform_member moves one of its members
    for parameter in parameters:
        name = parameter["name"]
        for op in parameter["ops"]:
            if not isinstance(op, dict):
                continue
            if op.get("op") == "transform":
                element = _transform_element(op)
                if element is None:
                    raise wc.WorkflowError(code, f"parameter {name!r}: a physical transform must select one element "
                                           "by id; put separate elements in the same channel")
                if has_placeholder(op.get("translation_mm")):
                    owners = sampled.setdefault((element, "position_mm"), {})
                    owners.update({i: name for i in _position_indices(op, members[name])})
                if has_placeholder(op.get("rotation")):
                    sampled[element, "quaternion_wxyz"] = {None: name}
                continue
            if op.get("op") == "transform_member":
                moved_units[op.get("model_id")] = name
            elif _writes_member_pose(op) and op.get("model_id") in moved_units:
                raise wc.WorkflowError(code, f"parameter {name!r}: {op['op']} overwrites the member pose of "
                                       f"{op['model_id']!r} sampled by {moved_units[op['model_id']]!r}; "
                                       "use transform_member")
            for element, key, index, value in _pose_assignments(op):
                if not isinstance(element, str):
                    continue
                owners = sampled.setdefault((element, key), {})
                whole = index is None or key == "quaternion_wxyz"
                previous = next(iter(owners.values()), None) if whole else owners.get(index)
                if previous is not None:
                    raise wc.WorkflowError(code, f"parameter {name!r}: {op['op']} overwrites {key} of {element!r} "
                                           f"sampled by {previous!r}; use a relative transform")
                if index is None and isinstance(value, list):
                    owners.update({str(i): name for i, item in enumerate(value) if has_placeholder(item)})
                elif has_placeholder(value):
                    owners[index] = name


def _check_physical_ops(parameter, project):
    """A declared field cannot disguise a second edit or an amplified rigid motion."""
    name, ops = parameter.get("name"), parameter.get("ops") or []
    rigid = [op for op in ops if isinstance(op, dict) and op.get("op") in ("transform", "transform_member",
                                                                              "set_component_pose")]
    inferred = infer(ops, project)
    if parameter.get("binds") and inferred["binds"] and parameter["binds"] != inferred["binds"]:
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: binds conflicts with the edited field",
                               stated=parameter["binds"], inferred=inferred["binds"])
    if not rigid:
        return
    if len(ops) != 1:
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: use one rigid edit per physical parameter "
                               "and put separate elements in the same channel")
    op = rigid[0]
    if op["op"] == "set_component_pose" and (parameter.get("distribution") or {}).get("group_kind") == "radial":
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: set_component_pose overwrites the other "
                               "radial component; use one relative transform per axis")
    vector = op.get("translation_mm", op.get("position_mm")) or []
    angle = (op.get("rotation") or {}).get("angle_deg") if isinstance(op.get("rotation"), dict) else None
    values = [v for v in [*(vector if isinstance(vector, list) else []), angle] if is_placeholder(v)]
    if len(values) != 1 or (project is not None and not inferred["binds"]):
        raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: a physical rigid edit must move one "
                               "element along or about one of its local axes", reason=inferred.get("reason"))
    if isinstance(values[0], dict):
        scale = (values[0][PLACEHOLDER] or {}).get("scale", 1)
        if isinstance(scale, bool) or scale != 1:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: a physical rigid edit needs scale +1 "
                                   "to preserve the signed channel offset")


def physical_mapping(parameter, project=None):
    """Frame and edit identity of a physical error. Preserve the actual op, including its axis sign and pivot.

    A body-local error is the same perturbation even if a design moves the whole body. A design-frame or
    other-frame edit depends on the placement as well. Record that dependence explicitly for comparisons.
    """
    _check_physical_ops(parameter, project)
    result = binding(parameter, project, code="SPEC_INVALID")
    binds = result["binds"]
    ops = parameter.get("ops") or []
    pose = None
    if binds and project is not None:
        element = _elements(project).get(binds["element"])
        position = _pose(element)
        if position is not None:
            pose = {"position_mm": position[0], "quaternion_wxyz": position[1]}
            if binds["surface"] is not None:
                surfaces = (model_of(project, element) or {}).get("surfaces") or []
                for index, surface in enumerate(surfaces):
                    if surface_label(surfaces, index) == binds["surface"] and isinstance(surface, dict):
                        pose["surface_vertex_z_mm"] = surface.get("vertex_z_mm")
                        break
    external = any(op.get("op") == "set_component_pose" or (
        op.get("op") == "transform" and (
            not binds or op.get("frame") != {"component": binds["element"]} or
            op.get("pivot", "frame_origin") not in (None, "frame_origin", "selection_centroid",
                                                     {"component": binds["element"]})))
        for op in ops if isinstance(op, dict))
    mapping = {"binds": binds, "ops_sha256": wc.canonical_digest(ops), "pose": pose, "external_frame": external}
    if external:
        # A rotation in another element's frame also depends on that frame's pose.
        frames = [op.get(key) for op in ops if isinstance(op, dict) for key in ("frame", "pivot")]
        elements = _elements(project)
        ids = {f["component"] for f in frames if isinstance(f, dict) and isinstance(f.get("component"), str)}
        for op in ops:
            if isinstance(op, dict) and isinstance(op.get("selector"), dict):
                ids.update(i for i in (op["selector"].get("ids") or []) if isinstance(i, str))
        mapping["reference_poses"] = {i: wc.json_safe(_pose(elements.get(i))) for i in sorted(ids)}
    return mapping
