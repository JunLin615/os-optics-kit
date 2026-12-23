"""Physical order and material identity for air-separated, rotational surface prescriptions."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from ... import geometry3d as geo, workflow_common as wc
from ...design_scope import guard_delivery
from ...cad.lens_model import decimal_text
from ...delivery import native
from .profile import check_profile, require

PRESCRIPTION = "os-optics-kit.imaging-prescription.v1"


def _scope(supported: bool, message: str) -> None:
    require(supported, message, code="IMAGING_UNSUPPORTED")


def layout(project: dict, *, temperature_c: float | None = None) -> tuple[list[tuple[dict, dict]], dict]:
    """Return references to each body, object side first, and the single sensor.

    An instance owns a complete cemented sequence. Its local origin is the first vertex.
    Ambiguous layouts require an explicit import, including shared editable models.
    """
    observations = project["observations"]
    _scope(len(observations) == 1 and not project.get("configurations"),
           "select one configuration and one flat sensor")
    sensor = observations[0]
    _scope(not sensor.get("device_instance_id") and sensor.get("medium", "air") == "air"
           and geo.frame(sensor["pose"]["quaternion_wxyz"])[2] == (0, 0, 1),
           "a fixed planar +Z sensor in air is required")
    _scope(sensor.get("acceptance_half_angle_deg") in (None, 90), "angular detector acceptance needs ray evidence")
    aperture = project.get("system_aperture", {})
    _scope(aperture.get("object_conjugate") == "INFINITE", "declare the infinity conjugate")
    env = project.get("environment", {})
    _scope(env.get("air_model") is not None and Decimal(env.get("pressure_pa", "0")) > 0,
           "declare positive-pressure air")
    _scope(temperature_c is None or Decimal(env.get("temperature_c", "NaN")) == Decimal(str(temperature_c)),
           "temperature differs from the task profile")
    models = {m["model_id"]: m["model"] for m in project["optical_models"]}
    bodies = []
    used = set()
    irises = []
    surfaces = set()
    for component in project["components"]:
        if "source_model" in component:
            continue
        key = component.get("optical_model_id")
        _scope(key in models and key not in used, "use one independent native model per optical body")
        used.add(key)
        model = models[key]
        _scope(geo.frame(component["nominal_pose"]["quaternion_wxyz"])[2][2] > 0, "backwards body")
        if model["model_kind"] == "APERTURE_STOP":
            irises.append(component["instance_id"] + "/stop")
            _scope(float(model.get("plane_z_mm", 0)) == 0, "put the stop origin on its plane")
        else:
            _scope(model["model_kind"] == "SURFACE_SEQUENCE" and "edge_radius_mm" in model,
                   "round surface prescriptions with explicit mechanical rims required")
            _scope(bool(model["media"]) and float(model["surfaces"][0]["vertex_z_mm"]) == 0 and
                   len(model["media"]) + 1 == len(model["surfaces"]) and
                   all(str(m).lower() != "air" for m in model["media"]), "split air-spaced groups at each air gap")
            for surface in model["surfaces"]:
                surfaces.add(component["instance_id"] + "/" + surface["surface_id"])
                other_shapes = {"linear_sag_coefficient", "cylinder_axis", "sag", "clear_half_widths_mm",
                                "aperture_center_mm", "clear_shape", "holes", "edge_half_widths_mm"}
                _scope(not other_shapes.intersection(surface) and len(surface.get("aspheric_coefficients", [])) <= 7 and
                       surface.get("traced") == "TRANSMITTED" and "clear_radius_mm" in surface,
                       "transmitting plane, sphere, conic or even asphere through A16 required")
        bodies.append((component, model))
    stop = aperture.get("stop_surface_id")
    _scope(bool(surfaces) and (len(irises) == 1 and stop in (None, irises[0]) or not irises and stop in surfaces),
           "identify one physical aperture stop and at least one refractor")
    # A stop at a first vertex precedes that lens. The order of the component list has no meaning.
    bodies.sort(key=lambda item: (item[0]["nominal_pose"]["position_mm"][2], "surfaces" in item[1], item[0]["instance_id"]))
    return bodies, sensor


def _materials(project: dict, profile: dict, catalog_version: str | None) -> dict:
    """Pin the glass data. With a catalog version, also compare each material with that exact release."""
    from os_optics import catalog, local

    sha256 = store = None
    if catalog_version is not None:
        release, data = catalog.release_bytes(catalog_version)
        sha256 = release.sha256
        require(catalog_version == release.catalog_version and wc.sha256_bytes(data) == sha256,
                "catalog snapshot identity mismatch", code="CATALOG_MISMATCH")
        store = local.load_public_catalog(catalog_version=catalog_version)
    embedded = {m["material_id"]: m for m in project.get("model_materials", [])}
    used = set()
    for _, model in layout(project, temperature_c=profile.get("temperature_c"))[0]:
        used.update(model.get("media", []))
        if "media" in model:
            band = model.get("valid_band_nm", {})
            _scope(all(float(band.get("min_nm", 0)) <= w <= float(band.get("max_nm", 0))
                       for w in profile["wavelengths_nm"]), "prescription band misses requested wavelengths")
    for mid in sorted(used):
        require(mid in profile.get("materials", embedded) and mid in embedded, "unapproved or absent material", material=mid)
        record = embedded[mid]
        if store is not None:
            material = store.material(mid)
            require(material is not None, "material absent from catalog", material=mid)
            assert material is not None
            record = material.model_dump(mode="json", exclude_none=True)
        # Compare all physical properties, including declared-only loss or gradient terms.
        nonphysical = {"material_id", "display_name", "basis", "copied_from", "status", "identity"}
        for field in sorted((record.keys() | embedded[mid].keys()) - nonphysical):
            require(embedded[mid].get(field) == record.get(field), "catalog material data differ",
                    code="CATALOG_MISMATCH", material=mid, field=field)
        band = record["valid_band_nm"]
        _scope(all(float(band["min_nm"]) <= w <= float(band["max_nm"]) for w in profile["wavelengths_nm"]),
               "catalog band misses requested wavelengths")
    return {"version": catalog_version, "sha256": sha256, "materials": sorted(used),
            "materials_sha256": wc.canonical_digest([embedded[k] for k in sorted(used)])}


def prepare(project: dict, profile: dict, catalog_version: str | None = None) -> dict:
    """Check the editable Project through the Engine. Keep the source Project and exact material data.

    Without a catalog version the embedded glass data stand as given and no release is claimed."""
    guard_delivery("prepare")
    check_profile(profile)
    report, _ = native.checked(project)
    doc = report["project"]
    catalog = _materials(doc, profile, catalog_version)
    return {"schema": PRESCRIPTION, "project": doc, "profile": deepcopy(profile),
            "catalog": catalog, "settings_sha256": wc.canonical_digest([profile, catalog]),
            "key": native.physical_key(doc, catalog), "project_hash": report["project_hash"]}


def import_prescription(path: str | Path, profile: dict, catalog_version: str | None = None) -> dict:
    """Refuse glass substitution and stated rims the Engine cannot keep, on both sequential import paths.

    A file that states no rim gets the Engine's documented default."""
    guard_delivery("import_prescription")
    from os_optics import local, prescription

    path = Path(path)
    if path.suffix.lower() == ".json":
        doc = wc.read_json(path)
    else:
        require(catalog_version is not None, "a sequential file names its glasses, so state the catalog version")
        report: dict = {}
        source = prescription.read_prescription_project(
            path, catalog=local.load_public_catalog(catalog_version=catalog_version), report=report,
            unknown_glass="refuse", require_full_rims=True)
        doc = source.payload()
    return prepare(doc, profile, catalog_version)


def dimensions(project: dict, *, order: list[str] | None = None) -> dict:
    """Design Z from first refractor vertex and from last vertex to the sensor, in mm.

    Preserve decimal boundary inputs. The last vertex follows the perturbed group axis.
    """
    bodies, sensor = layout(project)
    if order is not None:
        bodies.sort(key=lambda item: order.index(item[0]["instance_id"]))
    groups = [(c["nominal_pose"], m) for c, m in bodies if "surfaces" in m]
    first = Decimal(str(groups[0][0]["position_mm"][2]))
    last, model = groups[-1]
    vertex = Decimal(model["surfaces"][-1]["vertex_z_mm"])
    rear = Decimal(str(last["position_mm"][2])) + Decimal(str(geo.frame(last["quaternion_wxyz"])[2][2])) * vertex
    z = Decimal(str(sensor["pose"]["position_mm"][2]))
    return {"ttl_mm": decimal_text(z - first), "rear_mm": decimal_text(z - rear)}
