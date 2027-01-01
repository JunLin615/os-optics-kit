"""One key per physical prescription, whatever its author calls the parts or in which order they are listed."""
from __future__ import annotations

from typing import Any

from .. import workflow_common as wc

# Text, provenance, computation controls and requirements. Patterns are addressed by content, not file name.
NOT_PHYSICAL = ("display_name", "description", "label", "custom_part_key", "file_name", "targets", "compute_budget",
                "numerical_settings", "retained_dofs", "copied_from", "prescription_import_losses")
# Fields that name another object of the same Project. Reserved media such as AIR keep their own names.
MEDIA = ("material_id", "cement_material_id", "media", "medium", "medium_front", "medium_back",
         "medium_positive_z", "medium_negative_z")
PARTS = ("instance_id", "device_instance_id", "source_ids")
# A surface names the coating of its face, and of its back or outside face where the Engine states one.
COATINGS = ("coating_id", "back_coating_id", "outside_coating_id")


def _physical(value: Any) -> Any:
    if isinstance(value, dict):
        result = {k: _physical(v) for k, v in value.items()
                  if k not in NOT_PHYSICAL and not (k == "basis" and isinstance(v, str))}
        # Catalog FactStatus describes how a value was established. Keep it in the native
        # Project and its hash, but count the same glass, band and surfaces only once.
        if result.get("status") in ("SPECIFIED", "DERIVED", "DESIGN_BASIS", "NOMINAL", "TYPICAL", "DECLARED"):
            del result["status"]
        # Sequential importers may state either the requested spectrum or the full range
        # of the same glass. This is the sequence model's scope. Keep material and coating
        # bands here, and retain every scope limit for lowering and measurement requests.
        if result.get("model_kind") == "SURFACE_SEQUENCE" and result.get("media"):
            result.pop("valid_band_nm", None)
        # Engine uses the rotation, independent of quaternion sign and magnitude. Dividing by the
        # signed largest component avoids overflow and gives q and -q the same representation.
        if "quaternion_wxyz" in result:
            q = result["quaternion_wxyz"]
            pivot = max(q, key=abs)
            result["quaternion_wxyz"] = [x / pivot if x else 0.0 for x in q]
        return result
    if isinstance(value, list):
        return [_physical(v) for v in value]
    if type(value) is int and abs(value) <= 2 ** 53:
        return float(value)
    return 0.0 if isinstance(value, float) and value == 0 else value


def _rename(value: Any, names: dict[str, dict]) -> Any:
    """Copy ``value`` with the ids in each field of ``names`` replaced. Undeclared ids stay as written."""
    if isinstance(value, list):
        return [_rename(v, names) for v in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        table = names.get(key)
        if table is None:
            result[key] = _rename(item, names)
        elif isinstance(item, list):
            result[key] = [table.get(v, v) for v in item]
        else:
            result[key] = table.get(item, item)
    return result


def _sorted(items: list) -> list:
    return sorted(items, key=wc.canonical_json)


def _contents(items: list, key: str) -> dict[str, str]:
    return {item[key]: wc.canonical_digest({k: v for k, v in item.items() if k != key}) for item in items}


def _definitions(data: dict, ordered: bool) -> tuple[dict, dict, dict]:
    """Replace the declared libraries by content digests. Definitions nothing refers to disappear with them."""
    materials = _contents(data.pop("model_materials", None) or [], "material_id")
    coatings = _contents(data.pop("model_coatings", None) or [], "coating_id")
    models = _rename(data.pop("optical_models", None) or [], {**dict.fromkeys(MEDIA, materials),
                                                              **dict.fromkeys(COATINGS, coatings)})
    data.pop("materials", None)  # the Engine lists these as inputs it does not simulate
    for model in models:
        if "optic_axes" in model:
            model["optic_axes"] = _sorted(model["optic_axes"])
    units = [m for m in models if m["model"]["model_kind"] == "COMPOUND"]
    digests = _contents([m for m in models if m["model"]["model_kind"] != "COMPOUND"], "model_id")
    members = {}
    for unit in units:
        model = unit["model"]
        bodies = _rename(model["members"], {"model_id": digests})
        if not ordered:
            bodies.sort(key=lambda m: wc.canonical_json({**m, "member_id": None}))
        names = {body["member_id"]: f"M{i}" for i, body in enumerate(bodies)}
        members[unit["model_id"]] = names
        model["members"] = _rename(bodies, {"member_id": names})
        if model.get("joints"):
            model["joints"] = _sorted(_rename(model["joints"], {"member_a": names, "member_b": names}))
    return materials, {**digests, **_contents(units, "model_id")}, members


def _stop(aperture: dict, units: dict[str, dict]) -> None:
    """Split a stop reference into its component, compound member and face."""
    if not aperture.get("stop_surface_id"):
        return
    part, _, face = aperture.pop("stop_surface_id").partition("/")
    member, dash, surface = face.rpartition("-")
    names = units.get(part, {})
    if dash and member not in names:  # one cell of a member array: <member>_<row>_<column>
        base, *cell = member.rsplit("_", 2)
        member = "_".join([names.get(base, base), *cell])
    aperture["stop"] = {"instance_id": part, "member": names.get(member, member), "surface": surface}


def _view(data: dict, labels: dict[str, dict], ordered: bool) -> dict:
    """The document under these labels, with every list whose order has no meaning sorted."""
    doc = _rename(data, {**dict.fromkeys(PARTS, labels["components"]), "observation_id": labels["observations"]})
    for sensor in doc["observations"]:
        modulation = ((sensor.get("detection") or {}).get("lock_in") or {}).get("modulation") or {}
        if "source_ids" in modulation:
            modulation["source_ids"].sort()
    listed = [ordered and c.get("optical_role") != "source" for c in doc["components"]]
    doc["components"] = (_sorted([c for c, keep in zip(doc["components"], listed) if not keep]) +
                         [c for c, keep in zip(doc["components"], listed) if keep])
    for state in doc.get("configurations") or []:
        for name in ("component_poses", "observation_poses", "source_models"):
            if name in state:
                state[name] = _sorted(state[name])
    for name in ("observations", "configurations", "material_budget_selections"):
        if doc.get(name):
            doc[name] = _sorted(doc[name])
    return doc


def _canonical(document: dict) -> dict:
    """Label each part by its content and its relations. Equal results always describe the same Project.

    Refine the labels against the whole document until all differ, so a stop, an attached detector or a
    configuration separates otherwise equal parts. Interchangeable parts are then told apart one at a time.
    """
    data = _physical(document)
    states = data.get("configurations") or []
    apertures = [s["system_aperture"] for s in (data, *states) if s.get("system_aperture")]
    # The Engine walks the optics in listed order to image a floating stop or to scale an image f-number.
    ordered = any(a.get("kind") in ("FLOAT_BY_STOP", "IMAGE_F_NUMBER") for a in apertures)
    materials, models, members = _definitions(data, ordered)
    units = {c["instance_id"]: members[c["optical_model_id"]] for c in data["components"]
             if c.get("optical_model_id") in members}
    for aperture in apertures:
        _stop(aperture, units)
    for state in states:
        del state["configuration_id"]
    data = _rename(data, {"optical_model_id": models,
                          "medium": {f"project:{k}": f"project:{v}" for k, v in materials.items()}})
    ids = {"components": "instance_id", "observations": "observation_id"}
    blank: dict[str, dict] = {table: {item[key]: "" for item in data[table]} for table, key in ids.items()}
    fields = {**dict.fromkeys(PARTS, blank["components"]), "observation_id": blank["observations"]}
    labels = {table: {item[key]: wc.canonical_digest(_rename(item, fields)) for item in data[table]}
              for table, key in ids.items()}
    while True:
        tied = sorted((label, table, name) for table, names in labels.items() for name, label in names.items()
                      if list(names.values()).count(label) > 1)
        if not tied:
            return _view(data, labels, ordered)
        refined = {table: {name: wc.canonical_digest(
            [label, _view(data, {**labels, table: {**names, name: "*"}}, ordered)])
            for name, label in names.items()} for table, names in labels.items()}
        if all(len(set(refined[t].values())) == len(set(labels[t].values())) for t in labels):
            label, table, name = tied[0]
            labels[table][name] = wc.canonical_digest([label, "first"])
        else:
            labels = refined


def _stated(document: dict) -> dict:
    """Write out the defaults from the Engine's own contract. Refuse a guess when they are unstated and it is absent."""
    try:
        from os_optics import local
    except ImportError:
        if document.get("environment") and document.get("design_intent"):
            return document
        raise wc.WorkflowError("ENGINE_NOT_INSTALLED", "the Engine supplies this Project's unstated environment "
                               "and design intent") from None
    try:
        project = local.load_project(document)
    except local.LocalRunError as exc:
        raise wc.WorkflowError("PROJECT_INCOMPLETE", "the Engine cannot read the Project", problems=str(exc)) from None
    return {**project.payload(), "environment": project.effective_environment.model_dump(mode="json"),
            "design_intent": project.effective_design_intent.value}


def physical_key(document: dict, catalog: dict | None) -> str:
    """Digest the Project's physical data. Keep the complete original as a different identity.

    Local ids, list order, unused definitions, stated Engine defaults, computation controls, targets and display
    text do not count. The order of the optics counts only where the Engine reads it, under a floating stop or an
    image f-number. Without the Engine, give a Project the Engine has normalized.

    A model's ``approximations`` do count. The list says which model of the lens the Project declares, and the Engine reads
    ``EDGE_AS_OPAQUE_RIM`` from it to trace a glass wall. The other names are statements only, but leaving them out now would
    change the key of every saved delivery, imaging request and receipt.
    """
    # Only products depend on an external release. For a self-contained prescription the embedded
    # material data define the lens. The evaluator's comparison catalog belongs to each measurement.
    pinned = catalog if any(c.get("product") for c in document["components"]) else None
    return wc.canonical_digest({"schema": "os-optics-kit.prescription.v1", "catalog": pinned,
                                "project": _canonical(_stated(document))})
