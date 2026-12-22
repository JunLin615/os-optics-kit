"""Opt-in thermal studies of coaxial singlets using the Project's own material laws.

The request holds the reference Project and the thermal inputs. The evaluator constructs each
temperature independently, checks the resulting optical solids and delegates tracing to run_project.
See docs/en/thermal-study.md for the mounting assumptions and a runnable example.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass
from decimal import Decimal
import math
from pathlib import Path
from typing import Any

from .. import workflow_common as wc
from . import evaluators, requests, store

Document = dict[str, Any]
_EVALUATOR = "os_optics_kit.study.thermal:run_thermal"


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise wc.WorkflowError("BAD_ARGUMENT", f"{name} must be a finite number")
    return value


def _temperature(value: float) -> float:
    if _finite(value, "temperature_c") <= -273.15:
        raise wc.WorkflowError("BAD_ARGUMENT", "temperature_c must be above absolute zero")
    return value


@dataclass(frozen=True)
class Expansion:
    """Constant isotropic linear expansion in ppm/K over an inclusive temperature interval."""

    ppm_per_k: float
    valid_temperature_c: tuple[float, float]
    basis: str

    def __post_init__(self) -> None:
        _finite(self.ppm_per_k, "ppm_per_k")
        if not isinstance(self.basis, str) or not self.basis.strip():
            raise wc.WorkflowError("BAD_ARGUMENT", "state the basis for each expansion coefficient")
        bounds = self.valid_temperature_c
        if not isinstance(bounds, (tuple, list)) or len(bounds) != 2 or _temperature(bounds[0]) > _temperature(bounds[1]):
            raise wc.WorkflowError("BAD_ARGUMENT", "valid_temperature_c must be an ordered pair")


def _supported(project: Document) -> set[str]:
    """Check the mechanical model. Use placed models only, keyed by id, never by display name."""
    if project.get("configurations"):
        raise wc.WorkflowError("CONFIGURATION_NOT_SELECTED", "select one configuration with Project.configured(id)")
    aperture = project.get("system_aperture") or {}
    if aperture.get("kind") == "FLOAT_BY_STOP" and not aperture.get("stop_surface_id"):
        raise wc.WorkflowError("THERMAL_UNSUPPORTED", "a projected pupil snapshot cannot follow a moving stop")
    models = {m["model_id"]: m for m in project.get("optical_models") or []}
    materials = {m["material_id"]: m for m in project.get("model_materials") or []}
    used = set()
    for part in project["components"]:
        if part.get("source_model"):
            continue
        ident = part["instance_id"]
        entry = models.get(part.get("optical_model_id"), {})
        model = entry.get("model", {})
        pose = part["nominal_pose"]
        if any(pose["position_mm"][:2]) or any(pose["quaternion_wxyz"][1:3]):
            raise wc.WorkflowError("THERMAL_UNSUPPORTED", f"{ident}: mount must be centred along +Z")
        geometry = entry.get("design_geometry")
        if geometry and geometry["kind"] not in ("BOX", "CYLINDER"):
            raise wc.WorkflowError("THERMAL_UNSUPPORTED", f"{ident}: unsupported body geometry")
        if model.get("model_kind") == "APERTURE_STOP" and not (model.get("opening_shape") or model.get("sample")):
            continue
        if model.get("model_kind") != "SURFACE_SEQUENCE" or len(model.get("media", [])) != 1:
            raise wc.WorkflowError("THERMAL_UNSUPPORTED", f"{ident}: expected a declared singlet or simple stop")
        material_id = model["media"][0]
        material = materials.get(material_id)
        if not material or any(material.get(k) for k in ("gradient", "axial_gradient", "birefringence")):
            raise wc.WorkflowError("THERMAL_UNSUPPORTED", f"{ident}: requires a homogeneous isotropic material")
        if any(s.get(k) for s in model["surfaces"] for k in ("sag", "clear_shape", "holes")):
            raise wc.WorkflowError("THERMAL_UNSUPPORTED", f"{ident}: unsupported surface profile or opening")
        used.add(material_id)
    if not used:
        raise wc.WorkflowError("THERMAL_UNSUPPORTED", "at least one declared singlet is required")
    return used


def plan_thermal_study(study_dir: str | Path, project: Document, temperatures_c: Sequence[float], *,
                       datum_z_mm: float, barrel: Expansion | None,
                       expansion_by_material: Mapping[str, Expansion | None], resume: bool = False) -> Path:
    """Plan a standard study. Use execute_study and aggregate_generic, or the study run / aggregate commands.

    Sources stay fixed. Observation planes, simple stops and the vertex midpoint of each lens follow
    the barrel, anchored at datum_z_mm. The Project environment gives the drawing temperature.
    Missing expansion data (None or an absent material id) never means zero expansion.
    """
    from os_optics.local import load_project

    base = load_project(project)
    document = base.payload()
    used = _supported(document)
    unknown = set(expansion_by_material) - used
    if unknown:
        raise wc.WorkflowError("BAD_ARGUMENT", f"unused material ids: {sorted(unknown)}")
    temperatures = [_temperature(t) for t in temperatures_c]
    if not temperatures:
        raise wc.WorkflowError("BAD_ARGUMENT", "give at least one temperature")
    if any(x is not None and not isinstance(x, Expansion) for x in (barrel, *expansion_by_material.values())):
        raise wc.WorkflowError("BAD_ARGUMENT", "use Expansion or None for the barrel and each material")
    settings = {
        "datum_z_mm": _finite(datum_z_mm, "datum_z_mm"),
        "barrel": asdict(barrel) if barrel is not None else None,
        "expansion_by_material": {k: asdict(v) if v is not None else None for k, v in expansion_by_material.items()},
    }
    batch = []
    for sample_id, temperature in zip(requests.sample_ids(len(temperatures)), temperatures):
        thermal = {**settings, "temperature_c": temperature}
        labels = {"parameters": {"temperature_c": {"value": temperature, "unit": "degC"}},
                  "thermal": thermal, requests.EVALUATION_LABEL: wc.canonical_digest(thermal)}
        batch.append(requests.make_request(sample_id, document, labels=labels))
    folder, resuming = store.prepare_study_dir(study_dir, resume=resume)
    header = store.study_header("thermal", evaluator=_EVALUATOR, base_project={"project_hash": base.content_hash()},
                                parameters=[{"name": "temperature_c", "unit": "degC"}],
                                row_labels=["thermal_coverage", "thermal_reasons", "solid_status", "pairs_checked"])
    store.plan_study(folder, header, batch, resume=resuming)
    return folder


def _in_range(bounds: Sequence[Any], start: Decimal, end: Decimal) -> bool:
    return Decimal(str(bounds[0])) <= min(start, end) and max(start, end) <= Decimal(str(bounds[1]))


def _scale_lengths(item: Document, factor: Decimal) -> None:
    """Uniform dilation about the element origin. Scope checks exclude nested freeforms and masks."""
    for key, value in item.items():
        if not key.endswith("_mm") or value is None:
            continue
        if isinstance(value, list):
            item[key] = [str(Decimal(v) * factor) for v in value]
        else:
            item[key] = str(Decimal(value) * factor)


def _expand(project: Document, datum: Decimal, barrel: Decimal, factors: dict[str, Decimal]) -> None:
    # Each model may have several placements. Scale its local coordinates exactly once.
    placements = {}
    placed = {c.get("optical_model_id") for c in project["components"]}
    for entry in project["optical_models"]:
        model = entry["model"]
        if entry["model_id"] not in placed:
            continue
        mid, factor = Decimal(0), barrel
        if model["model_kind"] == "SURFACE_SEQUENCE":
            factor = factors[model["media"][0]]
            mid = sum((Decimal(s["vertex_z_mm"]) for s in model["surfaces"]), Decimal(0)) / 2
            model.pop("paraxial", None)  # the nominal powers and principal planes no longer describe this model
            for surface in model["surfaces"]:
                _scale_lengths(surface, factor)
                # z'(r) = f z(r/f), with the conic and linear term unchanged.
                if coefficients := surface.get("aspheric_coefficients"):
                    surface["aspheric_coefficients"] = [
                        str(Decimal(a) / factor ** (3 + 2 * i)) for i, a in enumerate(coefficients)
                    ]
        _scale_lengths(model, factor)
        _scale_lengths(entry.get("design_geometry") or {}, factor)
        placements[entry["model_id"]] = mid * (barrel - factor)

    def move(pose: Document, offset: Decimal) -> None:
        position = pose["position_mm"]
        position[2] = float(datum + (Decimal(str(position[2])) - datum) * barrel + offset)

    for part in project["components"]:
        if not part.get("source_model"):
            move(part["nominal_pose"], placements[part["optical_model_id"]])
    for observation in project.get("observations", []):
        move(observation["pose"], Decimal(0))
    aperture = project.get("system_aperture") or {}
    if aperture.get("kind") == "FLOAT_BY_STOP":
        aperture.pop("entrance_pupil_z_mm", None)
        aperture.pop("entrance_pupil_radius_mm", None)


def _condition(base: Document, settings: Document) -> tuple[Document | None, str, list[str]]:
    start = Decimal((base.get("environment") or {}).get("temperature_c", "20"))
    end = Decimal(str(settings["temperature_c"]))
    if start == end:
        return base, "REFERENCE", []
    missing: list[str] = []
    outside: list[str] = []

    def scale(name: str, data: Document | None) -> Decimal | None:
        if data is None:
            missing.append(f"{name}: missing expansion")
            return None
        factor = 1 + Decimal(str(data["ppm_per_k"])) * (end - start) / 1_000_000
        if factor <= 0 or not _in_range(data["valid_temperature_c"], start, end):
            outside.append(f"{name}: expansion outside model")
            return None
        return factor

    barrel = scale("barrel", settings["barrel"])
    factors = {}
    materials = {m["material_id"]: m for m in base["model_materials"]}
    used = _supported(base)
    for name in sorted(used):
        factor = scale(name, settings["expansion_by_material"].get(name))
        if factor is not None:
            factors[name] = factor
        material = materials[name]
        law = material["dispersion"]
        if law["kind"] == "TEMPERATURE_SELLMEIER":
            offset = Decimal("273.15")
            if not _in_range(law["temperature_k_range"], start + offset, end + offset):
                outside.append(f"{name}: outside temperature Sellmeier range")
        elif thermo := material.get("thermo_optic"):
            if not thermo.get("valid_temperature_c"):
                missing.append(f"{name}: missing thermo-optic range")
            elif not _in_range(thermo["valid_temperature_c"], start, end):
                outside.append(f"{name}: outside thermo-optic range")
        else:
            missing.append(f"{name}: missing thermo-optic data")
    coverage = "OUT_OF_MODEL" if outside else "UNKNOWN" if missing else "DEFINED"
    document = None
    if barrel is not None and len(factors) == len(used):
        document = deepcopy(base)
        document.setdefault("environment", {})["temperature_c"] = str(end)
        _expand(document, Decimal(str(settings["datum_z_mm"])), barrel, factors)
    return document, coverage, outside + missing


def run_thermal(request: Document, sample_dir: str | Path, limits: Document | None = None) -> Document:
    """Study evaluator. An unavailable model produces no traced values or stale run directory."""
    from os_optics.local import json_api

    labels = request["labels"]
    settings = labels["thermal"]
    if (wc.canonical_digest(settings) != labels[requests.EVALUATION_LABEL]
            or settings["temperature_c"] != labels["parameters"]["temperature_c"]["value"]):
        raise wc.WorkflowError("REQUEST_INVALID", "thermal inputs differ from the planned condition")
    document, coverage, reasons = _condition(request["project"], settings)
    solids = json_api.inspect_optical_solids(document) if document is not None else {}
    status = solids.get("status", "NOT_CHECKED")
    issues = solids.get("issues", [])
    if any(issue["code"] == "OPTICAL_BODIES_CONTACT_UNDETERMINED" for issue in issues) and status == "VALID":
        status = "UNDETERMINED"
    facts = {"thermal_coverage": coverage, "thermal_reasons": reasons, "solid_status": status,
             "pairs_checked": solids.get("pairs_checked"), "solid_issues": issues}
    if status == "VALID" and not reasons:
        return {**evaluators.run_project({**request, "project": document}, sample_dir, limits), **facts}

    evaluators._clear_run(sample_dir)
    (Path(sample_dir) / "project.json").unlink(missing_ok=True)
    if document is not None and (not solids.get("ok") or status == "INVALID"):
        error = solids.get("error") or {"code": "OPTICAL_SOLIDS_INVALID", "problems": issues}
        return {**wc.error_record("thermal", error["code"], error["problems"]), **facts}
    # No optical run. Keep the original targets in the study table, with explicitly unavailable values.
    outcome = "OUT_OF_MODEL" if coverage == "OUT_OF_MODEL" else "UNKNOWN"
    state = "OUT_OF_MODEL_SCOPE" if outcome == "OUT_OF_MODEL" else "UNKNOWN"
    targets = [{"id": t["target_id"], "metric": t["metric"], "unit": t.get("unit"), "value": None,
                "status": state, "quantity_state": state, "assessment": "INDETERMINATE"}
               for t in request["project"].get("targets", [])]
    return {**evaluators.empty_record(sample_dir), **facts, "status": state, "targets": targets,
            "outcome": outcome if targets else "NOT_APPLICABLE"}
