"""Bind an editable delivery to immutable native tree objects, never to filenames or scores."""
from __future__ import annotations

from copy import deepcopy
import json

from .. import workflow_common as wc
from ..tree import nodes, store
from .identity import physical_key


def catalog_identity(document: dict) -> dict | None:
    """Identify the release the products actually pin. An active release can be different."""
    from os_optics import catalog
    from os_optics.local import json_api

    products = [c["product"] for c in document["components"] if "product" in c]
    if not products:
        return None
    versions = {p.get("catalog_version") for p in products}
    if None in versions or len(versions) != 1:
        raise wc.WorkflowError("CATALOG_UNPINNED", "pin all products to one public catalog release")
    version = versions.pop()
    installed = json_api.catalog_status()["installed"]
    digest = next((r["sha256"] for r in installed if r["catalog_version"] == version), None)
    if not installed:
        try:
            release, data = catalog.release_bytes(version)
            if release.catalog_version == version and wc.sha256_bytes(data) == release.sha256:
                digest = release.sha256
        except catalog.CatalogError:
            pass
    if not digest:
        raise wc.WorkflowError("CATALOG_UNAVAILABLE", "cannot verify the pinned release", version=version)
    return {"version": version, "sha256": digest}


def checked(document: dict, files: dict | None = None) -> tuple[dict, dict | None]:
    """Require every configuration to lower, with the original Project and resources."""
    from os_optics.local import json_api

    catalog = catalog_identity(document)
    report = json_api.check_project(document, pattern_files=files)
    if not report.get("ok") or report.get("not_lowered"):
        raise wc.WorkflowError("PROJECT_INCOMPLETE", "the Engine could not lower the entire Project",
                               problems=report.get("error"), configurations=report.get("not_lowered"))
    if report["catalog_version"] != (catalog or {}).get("version"):
        raise wc.WorkflowError("CATALOG_MISMATCH", "the lowered release differs from the prescription")
    project = report["project"]
    if not project["observations"] or not any(c.get("source_model") for c in project["components"]) or not any(
            c.get("optical_model_id") or c.get("product") for c in project["components"]):
        raise wc.WorkflowError("PROJECT_INCOMPLETE", "delivery needs optics, illumination and a detector")
    return report, catalog


def read_node(tree: store.TreeStore, node_id: str) -> tuple[dict, dict, dict[str, bytes]]:
    """Verify the stored node, immutable Project, linked resources, ancestry and notices."""
    # Portfolio instances can outlive a file replacement. Never reuse cached nodes across transactions.
    tree = store.TreeStore._resolved(tree.workspace, design=tree.design)
    tree.require_closure(node_id)
    node = tree.read_node(node_id)["identity"]
    payload = json.loads(tree.read_object(node["project"]))
    files = {}
    for item in node["artifacts"]:
        data = tree.read_artifact(item)
        if item["role"] == "resource":
            files[item["name"]] = data
    for ref in node["resources"]:
        if not nodes.plain_name(ref["path"]) or wc.sha256_bytes(files.get(ref["path"], b"")) != ref["sha256"]:
            raise wc.WorkflowError("RESOURCE_HASH_MISMATCH", "missing or changed archived resource")
    report, catalog = checked(payload, files)
    if report["project_hash"] != node["project"]["hash"] or node["catalog"]["pinned_version"] != (
            catalog or {}).get("version"):
        raise wc.WorkflowError("PROJECT_CHANGED", "the Project or pinned catalog no longer matches the node")
    notices = {}
    for ancestor in tree.ancestry([node_id]):
        identity = tree.read_node(ancestor)["identity"]
        if ancestor != node_id:
            tree.read_object(identity["project"])
        for item in identity["artifacts"]:
            if item["role"] in ("notice", "license", "attribution"):
                notices[item["sha256"]] = tree.read_artifact(item)
    member = {"key": physical_key(report["project"], catalog), "node_id": node_id,
              "parents": node["parents"], "project_hash": report["project_hash"], "catalog": catalog,
              "engine": nodes.engine_block(), "input_hash": report["engine_input_hash"],
              "notices": sorted(notices), "prescription_sha256": (node.get("prescription") or {}).get("sha256")}
    return member, report["project"], notices


def anonymous_project(project: dict) -> dict:
    """Neutral identifiers for the self-contained sequential exchange subset. Refuse ambiguous references."""
    doc = deepcopy(project)
    if doc.get("configurations") or doc.get("material_budget_selections") or doc.get("model_coatings"):
        raise wc.WorkflowError("ANONYMIZATION_UNSUPPORTED", "review configuration or coating references before exchange")
    doc["targets"] = []
    doc.pop("compute_budget", None)
    doc.pop("numerical_settings", None)
    models = {}
    surfaces: dict[str, dict] = {}
    for index, model in enumerate(doc.get("optical_models", [])):
        mid = model["model_id"]
        model["model_id"] = models[mid] = f"M{index}"
        model["display_name"] = f"Model {index}"
        surfaces[mid] = {}
        if model["model"]["model_kind"] not in ("SURFACE_SEQUENCE", "APERTURE_STOP", "IDEAL_THIN_LENS"):
            raise wc.WorkflowError("ANONYMIZATION_UNSUPPORTED", "unsupported declared model for anonymous export")
        for k, surface in enumerate(model["model"].get("surfaces", []), 1):
            surfaces[mid][surface["surface_id"]] = f"S{k}"
            surface["surface_id"] = f"S{k}"
    stop = doc.get("system_aperture", {}).get("stop_surface_id")
    for index, c in enumerate(doc["components"]):
        cid, mid = c["instance_id"], c.get("optical_model_id")
        if c.get("modulator_pattern"):
            raise wc.WorkflowError("ANONYMIZATION_UNSUPPORTED", "external patterns require separate review")
        c["instance_id"] = f"C{index}"
        c["retained_dofs"] = []
        if mid:
            c["optical_model_id"] = models[mid]
        if stop and stop.split("/")[0] == cid:
            sid = stop.split("/")[1]
            doc["system_aperture"]["stop_surface_id"] = f"C{index}/" + surfaces.get(mid, {}).get(sid, sid)
        if "custom_part" in c:
            c["custom_part"] = {"custom_part_key": f"part-{index}", "description": f"Component {index}"}
    for index, sensor in enumerate(doc["observations"]):
        sensor["observation_id"] = f"P{index}"
        if sensor.get("device_instance_id"):
            raise wc.WorkflowError("ANONYMIZATION_UNSUPPORTED", "attached detectors require separate review")
    # Material identity and attribution survive. Human release review still covers notices and embedded text.
    result = checked(doc)[0]["project"]
    if physical_key(result, None) != physical_key(project, None):
        raise wc.WorkflowError("ANONYMIZATION_UNSUPPORTED", "anonymous Project does not preserve physical identity")
    return result
