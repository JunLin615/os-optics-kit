"""Parameter edits, units and target selection shared by studies and offline replay."""

from __future__ import annotations

import copy
import math
import sys

from .. import sweep_parameters as sweep, tolerance_binds, workflow_common as wc
from ..edit_project import RELATIVE_OPS, EditError, apply_edits

KNOWN_UNITS = ("nm", "um", "µm", "mm", "m", "deg", "rad", "mrad", "urad", "W", "mW", "uW")


def common_parameter(parameter, index, *, build=None, base=None):
    """Name, unit, nominal (in the parameter's unit), its source and op templates of one parameter.

    ``nominal_source``: ``given`` (stated in the spec), ``base`` (omitted, read from the field its set_* ops edit in
    the ``base`` document, ``base_nominal``) or ``default`` (omitted: 0, for transform ops, which move by the
    perturbation, for a build function, and without a base document)."""
    if not isinstance(parameter, dict):
        raise wc.WorkflowError("SPEC_INVALID", f"parameters[{index}] must be an object")
    name = parameter.get("name")
    if not isinstance(name, str) or not name:
        raise wc.WorkflowError("SPEC_INVALID", f"parameters[{index}] needs a name")
    unit = parameter.get("unit")
    if unit is not None and unit not in wc.UNITLESS and unit not in KNOWN_UNITS:
        raise wc.WorkflowError("UNIT_UNKNOWN", f"parameter {name!r}: unknown unit {unit!r}; known: "
                               f"{list(KNOWN_UNITS)} or omitted for a plain number", unit=unit, parameter=name)
    ops = parameter.get("ops")
    if build is None:
        if not isinstance(ops, list) or not ops:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: ops must be a non-empty list of op templates "
                                   "(only a study run from Python with its own build function states none)")
        if sweep.substitute(ops, 0.0, unit) == sweep.substitute(ops, 1.0, unit):
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: the ops contain no \"$value\" placeholder")
    if "nominal" in parameter:
        nominal, source = quantity(parameter["nominal"], unit, f"parameter {name} nominal"), "given"
    else:
        found = None if build is not None or base is None else base_nominal(base, {"name": name, "unit": unit,
                                                                                    "ops": ops})
        nominal, source = (0.0, "default") if found is None else (found, "base")
    out = {"name": name, "unit": unit, "nominal": nominal, "nominal_source": source, "ops": ops or []}
    if parameter.get("binds") is not None:  # carried only when stated: a spec without it is unchanged
        out["binds"] = tolerance_binds.validate(parameter["binds"], name)
    return out


#: placeholder values of the two probe edits ``base_nominal`` applies to find the fields a parameter's ops write
_PROBES = (1.0, 2.0)


def _written_fields(before, after, document):
    """``{(kind, id, path): (base value, written value, field unit)}`` of the numeric fields that differ, list
    members included (``path``: the change record's label, e.g. ``nominal_pose.position_mm[2]`` or
    ``model.surfaces[S2].radius_mm``). An optical model's decimal strings are read as numbers."""
    from ..edit_project import TARGET_VALUE_KEYS, _affected, _as_number
    from ..project_diff import pointer_name

    targets = {t.get("target_id"): t for t in after.get("targets") or []}
    out = {}
    for entry in _affected(before, after):
        for field in entry["fields"]:
            if field.get("change"):
                continue  # a whole list element added, removed or moved: no single number
            key = pointer_name(field["pointer"])
            unit = (targets.get(entry["id"], {}).get("unit") if entry["kind"] == "target"
                    and key in TARGET_VALUE_KEYS else wc.field_unit(key))
            a, b = field["before"], field["after"]
            if entry["kind"] == "optical_model" and isinstance(b, str) and _as_number(b) is not None:
                a, b = (_as_number(a) if isinstance(a, str) and _as_number(a) is not None else a), _as_number(b)
            if a != b and isinstance(b, (int, float)) and not isinstance(b, bool):
                out[(entry["kind"], entry["id"], field["path"])] = (a, b, unit)
    return out


def base_nominal(document, parameter):
    """The parameter value that reproduces ``document``: read from the scalar fields its set_* ops write (a
    ``changes`` field of set_source_model / set_observation / set_target, a ``position_mm`` component of
    set_component_pose / set_observation_pose, a compute_budget field, a member of an optical model that
    set_optical_model_value writes, read from the edit's change record), converted from the field's schema unit (the
    target's unit for target bounds) to the parameter's unit, with a ``{"$value": {scale, offset}}`` rule inverted.
    ``None`` for transform and transform_member ops (they move by the perturbation) and when no written field has a number in the base.
    Placeholders whose fields give different values refuse the parameter (``NOMINAL_AMBIGUOUS``)."""
    ops, unit, name = parameter["ops"], parameter["unit"], parameter["name"]
    if any(isinstance(op, dict) and op.get("op") in RELATIVE_OPS for op in ops):
        return None
    probes = []
    for value in _PROBES:
        try:
            probes.append(apply_edits(document, sweep.substitute(copy.deepcopy(ops), value, unit),
                                      validate=False, follow=False)["project"])
        except EditError as exc:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {name!r}: {exc}", parameter=name,
                                   error=exc.as_dict()) from None
    first, second = (_written_fields(document, probe, document) for probe in probes)
    candidates = {}
    for key in sorted(set(first) | set(second), key=repr):
        base_value, _, field_unit = (first.get(key) or second[key])
        if isinstance(base_value, bool) or not isinstance(base_value, (int, float)):
            continue
        # a field one probe leaves unchanged was written with its base value (both probes write the same fields)
        written = [first[key][1] if key in first else base_value, second[key][1] if key in second else base_value]

        def in_parameter_unit(value, field_unit=field_unit):
            if field_unit is None or unit is None or unit in wc.UNITLESS:
                return float(value)
            return float(wc.convert(value, field_unit, unit, path=f"parameter {name} nominal"))

        x_base = in_parameter_unit(base_value)
        x1, x2 = (in_parameter_unit(v) for v in written)
        if math.isclose(x1, _PROBES[0], rel_tol=1e-12) and math.isclose(x2, _PROBES[1], rel_tol=1e-12):
            nominal = x_base  # plain "$value": the field holds the parameter value itself
        else:
            slope = (x2 - x1) / (_PROBES[1] - _PROBES[0])
            nominal = _PROBES[0] + (x_base - x1) / slope
        candidates[".".join(str(part) for part in key if part is not None)] = nominal
    if not candidates:
        return None
    values = sorted(set(candidates.values()))
    if len(values) > 1:
        raise wc.WorkflowError("NOMINAL_AMBIGUOUS", f"parameter {name!r}: the fields its ops write hold different "
                               "base values; state the parameter's nominal", parameter=name, base_values=candidates)
    return values[0]


def quantity(value, unit, path):
    """A bare number in ``unit`` or {"value", "unit"} converted to ``unit``."""
    number = value["value"] if wc.is_quantity(value) else value
    if isinstance(number, int) and abs(number) > sys.float_info.max:  # math.isfinite would raise OverflowError
        raise wc.WorkflowError("SPEC_INVALID", f"{path}: expected a finite number, got an integer beyond the "
                               "float range", path=path)
    if wc.is_quantity(value):
        if unit is None or unit in wc.UNITLESS:
            if value["unit"] not in wc.UNITLESS:
                raise wc.WorkflowError("UNIT_INCOMPATIBLE", f"{path}: the parameter has no unit; got "
                                       f"{value['unit']!r}", path=path, unit=value["unit"])
            number = value["value"]
            if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
                raise wc.WorkflowError("SPEC_INVALID", f"{path}: expected a finite number as the quantity value, got "
                                       f"{number!r}", path=path)
            return float(number)
        return float(wc.convert(value["value"], value["unit"], unit, path=path))
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise wc.WorkflowError("SPEC_INVALID", f"{path}: expected a finite number or a quantity, got {value!r}",
                               path=path)
    return float(value)


def parameter_ops(parameter, offset):
    """Op templates of ``parameter`` with "$value" = nominal + offset (in the parameter's unit)."""
    return sweep.substitute(copy.deepcopy(parameter["ops"]), parameter["nominal"] + offset, parameter["unit"])


def offset_document(base, parameters, offsets, *, build=None):
    """The Project at the given offsets from nominal: ``build`` of the applied values, or the ops of every parameter
    with an offset applied in parameter order to a copy of ``base``. Raises EditError for a refused op."""
    if build is not None:
        return build({p["name"]: p["nominal"] + offsets.get(p["name"], 0.0) for p in parameters})
    ops = []
    for parameter in parameters:
        if parameter["name"] in offsets:
            ops.extend(parameter_ops(parameter, offsets[parameter["name"]]))
    if not ops:
        return copy.deepcopy(base)
    return apply_edits(base, ops, validate=False)["project"]


def check_base(document, parameters, *, build=None, pattern_dir=None):
    """Refuse an invalid base Project, unknown units in any op, and ops that change the base at zero offset.
    ``pattern_dir``: the folder of the base Project's modulator pattern files."""
    checked = wc.check(document, pattern_dir)
    if not checked.get("ok"):
        problems = checked["error"].get("problems", [])
        raise wc.WorkflowError("PROJECT_REJECTED", "os-optics refused the base Project; nothing was run",
                               problems=problems)
    if build is not None:
        return checked
    mismatched = []
    for parameter in parameters:
        try:
            zero = apply_edits(document, parameter_ops(parameter, 0.0), validate=False)["project"]
        except EditError as exc:
            raise wc.WorkflowError("SPEC_INVALID", f"parameter {parameter['name']!r}: {exc}",
                                   parameter=parameter["name"], error=exc.as_dict()) from None
        if parameter.get("nominal_source") == "base":
            continue  # the nominal was read from the base: the zero-offset ops write the base values back
        if wc.check(zero, pattern_dir).get("project_hash") != checked["project_hash"]:
            mismatched.append(parameter["name"])
    if mismatched:
        base_values = {}
        for parameter in parameters:
            if parameter["name"] in mismatched:
                try:
                    base_values[parameter["name"]] = base_nominal(document, parameter)
                except wc.WorkflowError as exc:
                    base_values[parameter["name"]] = exc.details.get("base_values")
        raise wc.WorkflowError("NOMINAL_MISMATCH", "at zero perturbation the ops of these parameters change the base "
                               "Project; set each parameter's nominal to the base value of the field it edits, or "
                               "omit it to use the base value", parameters=mismatched, base_values=base_values)
    return checked


def selected_targets(document, targets):
    known = [t.get("target_id") for t in document.get("targets") or []]
    if targets is None:
        return known
    if not isinstance(targets, list) or not targets:
        raise wc.WorkflowError("SPEC_INVALID", "targets must be a non-empty list of target ids")
    unknown = [t for t in targets if t not in known]
    if unknown:
        raise wc.WorkflowError("TARGET_UNKNOWN", f"targets {unknown} are not in the base Project; known: {known}",
                               unknown=unknown, known=known)
    return list(targets)


def target_units(document):
    return {t.get("target_id"): t.get("unit") for t in document.get("targets") or []}
