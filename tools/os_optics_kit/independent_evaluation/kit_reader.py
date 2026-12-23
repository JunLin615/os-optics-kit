"""The reader of the installed Kit and Engine. It asks their public functions and judges only what they return.

Every Project is loaded through the Engine (``json_api.check_project``). Optical bodies the Engine finds invalid are a
physical veto. Any other refusal says nothing about the lens and stays unknown.

Polychromatic diffraction on one fixed sensor comes from the Kit's common-plane study (``os_optics_kit.study.imaging``)
with a measurement function (``measure``) that answers its requests. ``study.imaging.acquire.measure`` asks the installed
Engine. Without a function, or without a material release in the condition, each reading is ``UNSUPPORTED``. The older
per-line MTF of a run is not used in their place: it normalizes every colour by itself, so it cannot show lateral colour.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
import importlib
from types import SimpleNamespace
from typing import Any

from .. import geometry3d as geo, workflow_common as wc
from .contract import CODE, blank, shift_of, step_of, too_long

#: The interface of ``study.imaging`` this reader was written for.
IMAGING_API = "os-optics-kit.common-plane.v1"
_PACKAGE = "os_optics_kit.study.imaging"
#: Words about a glass. The imaging study does not compare them with the release.
NOT_COMPARED = ("material_id", "display_name", "basis", "copied_from", "status", "identity")
_MODULES = ("assemblies", "focus", "geometry", "measurement", "prescription", "profile")
#: Gate names of the imaging study -> reason codes. The part before a slash may name a field or a body and is dropped.
_GATES = {"efl": "EFL", "f_number": "F_NUMBER", "ttl": "TTL", "rear": "REAR_CLEARANCE",
          "rear_surface": "REAR_CLEARANCE", "solids": "SOLIDS", "order": "ELEMENT_ORDER",
          "inspection": "GEOMETRY_UNRESOLVED",
          "transmission": "OBSTRUCTED", "convergence": "NOT_CONVERGED", "measurement": "MEASUREMENT_UNAVAILABLE",
          "execution": "EXECUTION_ERROR", "mtf": "MTF", "illumination": "ILLUMINATION", "distortion": "DISTORTION",
          "active_area": "ACTIVE_AREA", "glass": "GLASS_THICKNESS", "air": "AIR_GAP"}
#: One pupil density gives MEASURED, several that agree CONVERGED.
_STATUS = {"CONVERGED": "MEASURED", "MEASURED": "MEASURED", "PHYSICAL_VETO": "PHYSICAL_VETO", "UNSUPPORTED": "UNSUPPORTED",
           "EXECUTION_ERROR": "EXECUTION_ERROR", "UNKNOWN": "UNKNOWN"}


#: The two directions of the MTF, in the order of a receipt: on the axis, then off it.
_AXES = (("x", "y"), ("radial", "perpendicular"))


def imaging() -> SimpleNamespace | None:
    """The modules of the imaging study, or None where this Kit has none or another interface."""
    try:
        importlib.import_module(_PACKAGE)
    except ModuleNotFoundError as exc:
        if exc.name != _PACKAGE:  # the study is there and something it needs is missing
            raise
        return None
    api = SimpleNamespace(**{name: importlib.import_module(f"{_PACKAGE}.{name}") for name in _MODULES})
    return api if api.measurement.API == IMAGING_API else None


def physical_key() -> Callable[[dict, dict | None], str] | None:
    """The Kit's digest of a prescription's physical data, where this Kit has it."""
    name = "os_optics_kit.delivery.native"
    try:
        return importlib.import_module(name).physical_key
    except ModuleNotFoundError as exc:
        if exc.name not in (name, "os_optics_kit.delivery"):
            raise
        return None


def _code(value: Any) -> str | None:
    return value if isinstance(value, str) and CODE.fullmatch(value) else None


def reasons(gates: Mapping[str, str], state: str) -> list[str]:
    names = []
    for name, outcome in gates.items():
        if outcome == state:
            parts = name.split("/")  # "ttl", "air/<body>" or "<field>/<quantity>"
            names.append(_GATES.get(parts[0] if parts[0] in ("air", "glass") else parts[-1], "OTHER_REQUIREMENT"))
    return sorted(set(names))


def verdict(row: Mapping[str, Any]) -> tuple[str, list[str]]:
    """Outcome and reason codes of one position. A reading that no declared limit judges is measured and undecided."""
    outcome = row["outcome"]
    if outcome == "NOT_ASSESSED":
        return "UNKNOWN", ["NO_LIMIT_DECLARED"]
    return outcome, [] if outcome == "PASS" else reasons(row["gates"], outcome)


def _limits(project: dict) -> list[str]:
    """What the Kit's physical digest leaves out although it can decide whether a Project is measured.

    These are the declared bands and computation limits, bodies that share one model, and each glass in use under its
    own name: the imaging study looks a glass up in the release by that name and compares the data stated with it."""
    shared = Counter(c.get("optical_model_id") for c in project["components"])
    found = [wc.canonical_digest(["shared_model", n]) for name, n in shared.items() if name is not None and n > 1]
    glasses = {m["material_id"]: m for m in project.get("model_materials") or []}
    used: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("valid_band_nm", "compute_budget", "numerical_settings"):
                    found.append(wc.canonical_digest([key, item]))
                if key == "media" and isinstance(item, list):
                    used.update(m for m in item if m in glasses)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(project)
    found += [wc.canonical_digest(["glass", name, {k: v for k, v in glasses[name].items() if k not in NOT_COMPARED}])
              for name in used]
    return sorted(found)


def _refused_glass(error: wc.WorkflowError) -> bool:
    """This Project states other data for a glass than the release. That says nothing about the release or the queue."""
    return error.code == "CATALOG_MISMATCH" and "material" in error.details


class KitReader:
    """``measure(request) -> receipt`` answers one common-plane request (see the imaging study)."""

    #: Everything else that decides a reading is the condition, the software or the measurement function.
    configuration = {"imaging_api": IMAGING_API}

    def __init__(self, producer: Mapping[str, Any], *, measure: Callable[[dict], dict] | None = None) -> None:
        self.producer = producer
        self.measure = measure
        self._held: tuple[str, Any] | None = None

    # ---------------------------------------------------------------------------------------- identity

    def identify(self, project: dict, condition: dict) -> dict:
        _consistent(condition)
        checked = self._materials(condition["materials"])
        report = wc.check(project)
        row = {"prescription": wc.canonical_digest(project), "method": "PROJECT_BYTES",
               "physical_key": None, "project_hash": None,
               "engine_input_hash": None, "materials_checked": False}
        if not report.get("ok"):
            return row  # the nominal reading states why
        row.update(prescription=report["project_hash"], method="PROJECT_HASH", project_hash=report["project_hash"],
                   engine_input_hash=report["engine_input_hash"])
        key = physical_key()
        if key is not None and not any("product" in c for c in report["project"]["components"]):
            physical = key(report["project"], None)
            row.update(prescription=wc.canonical_digest([physical, _limits(report["project"])]), method="PHYSICAL_KEY",
                       physical_key=physical)
        if checked and self._imaging(condition):
            try:
                self._prescription(project, condition)
                row["materials_checked"] = True
            except wc.WorkflowError as exc:
                if exc.code == "CATALOG_MISMATCH" and not _refused_glass(exc):
                    raise
        return row

    @staticmethod
    def _materials(materials: dict | None) -> bool:
        """The release the condition names must be the one this machine holds."""
        if materials is None:
            return False
        from os_optics import catalog

        try:
            release, data = catalog.release_bytes(materials["version"])
        except catalog.CatalogError as exc:
            raise wc.WorkflowError("CATALOG_UNAVAILABLE", "the material release is not installed",
                                   version=materials["version"]) from exc
        if release.catalog_version != materials["version"] or wc.sha256_bytes(data) != materials["sha256"]:
            raise wc.WorkflowError("CATALOG_MISMATCH", "the material release differs from the condition",
                                   version=materials["version"])
        return True

    # ---------------------------------------------------------------------------------------- readings

    def _imaging(self, condition: dict) -> SimpleNamespace | None:
        return imaging() if condition["materials"] is not None else None

    def _prescription(self, project: dict, condition: dict) -> Any:
        api = imaging()
        assert api is not None
        token = wc.canonical_digest([project, condition["profile"], condition["materials"]])
        if self._held is None or self._held[0] != token:
            self._held = token, api.prescription.prepare(project, condition["profile"],
                                                         condition["materials"]["version"])
        return self._held[1]

    def _answer(self, request: dict) -> dict:
        if self.measure is not None:
            return self.measure(request)
        spec = request["labels"]["imaging"]
        return {**{k: spec[k] for k in ("api", "model", "producer", "units", "pupil_samples")},
                "request_hash": request["request_hash"], "status": "UNSUPPORTED", "seconds": 0.0,
                "reason": "no measurement function was supplied"}

    def nominal(self, project: dict, condition: dict) -> dict:
        report = wc.check(project)
        if not report.get("ok"):
            solids = report.get("optical_solids") or {}
            if solids.get("status") == "INVALID":
                codes = [c for i in solids["issues"]
                         if i.get("severity", "ERROR") == "ERROR" and (c := _code(i["code"]))]
                return blank("PHYSICAL_VETO", ["SOLIDS", *codes], condition, unit=False,
                             evidence={"optical_solids": solids}, detail="the Engine found invalid optical bodies")
            error = report.get("error") or {}
            codes = [c for p in error.get("problems") or [error] if (c := _code(p.get("code")))]
            return blank("UNKNOWN", ["PROJECT_REFUSED", *codes], condition, unit=False, detail=str(error))
        values = {"paraxial_efl_mm": _paraxial(report["project"], condition["profile"].get("chief_nm"))}
        api = self._imaging(condition)
        if api is None:
            return blank("UNSUPPORTED", ["DIFFRACTION_UNAVAILABLE"], condition, unit=False, values=values,
                         evidence={"optical_solids": report["optical_solids"]},
                         detail="this Kit has no common-plane imaging study, or the condition names no materials")
        assembly, refused = self._assembly(api, project, condition, None)
        if refused is not None:
            return refused
        p = condition["profile"]
        position = api.measurement.evaluate(assembly, 0.0, dict(self.producer), self._answer)
        state = _position(api, p, position)
        state["values"].update(values)
        target = _target(p, position, state["values"])
        return {"status": _STATUS[position["status"]], "outcome": state["outcome"], "target": target,
                "sample": assembly["sample_id"] if len(assembly["sample_id"]) == 64 else None,
                "assembly": assembly["project_sha256"], "original": state, "numerical": _numerical([position]),
                "grid": _grid(api, p, [position]), "reasons": state["reasons"], "detail": position["reason"], "evidence": position}

    def unit(self, project: dict, condition: dict, index: int) -> dict:
        api = self._imaging(condition)
        if api is None:
            return blank("UNSUPPORTED", ["DIFFRACTION_UNAVAILABLE"], condition, unit=True)
        assembly, refused = self._assembly(api, project, condition, index)
        if refused is not None:
            return refused
        p, travel = condition["profile"], condition["compensation"]
        common = {"sample": assembly["sample_id"], "assembly": assembly["project_sha256"]}
        if travel is None:
            position = api.measurement.evaluate(assembly, 0.0, dict(self.producer), self._answer)
            state = _position(api, p, position)
            return {**common, "status": _STATUS[position["status"]], "outcome": state["outcome"], "original": state,
                    "compensated": None, "numerical": _numerical([position]), "grid": _grid(api, p, [position]),
                    "reasons": state["reasons"],
                    "detail": position["reason"], "evidence": position}
        steps = travel["steps_per_side"]
        # The condition states the whole travel. A profile that declares none is moved to the same positions.
        n, listed = (steps, None) if "half_stroke_um" in p else (
            None, [shift_of(step, travel) for step in range(-steps, steps + 1)])
        report = api.focus.focus(assembly, n, dict(self.producer), self._answer, shifts_mm=listed)
        positions = {step_of(row["shift_mm"], travel): row for row in report["positions"]}
        original = _position(api, p, positions[0])
        chosen = step_of(report["selected"]["shift_mm"], travel) if report["selected"] else None
        moved = _position(api, p, positions[chosen]) if chosen is not None else {
            "values": {}, "worst": None, "reasons": []}
        judged = [verdict(row) for row in positions.values()]
        unjudged = report["outcome"] == "NOT_ASSESSED"
        outcome = "UNKNOWN" if unjudged else report["outcome"]
        codes = sorted({c for state, found in judged if state == outcome != "PASS" for c in found})
        # Without a limit no position is known to be usable, so the best MTF is reported and the optimum stays open.
        moved.update(outcome=outcome, reasons=codes, certainty="UNKNOWN" if unjudged else report["optimum"],
                     shift_mm=None if chosen is None else shift_of(chosen, travel),
                     best_mtf_bounds=report["best_mtf_bounds"],
                     at_limit=chosen is not None and abs(chosen) == steps)
        states = {_STATUS[row["status"]] for row in positions.values()}
        if outcome == "UNKNOWN":
            status: str = next(s for s in ("UNSUPPORTED", "EXECUTION_ERROR", "UNKNOWN", "MEASURED") if s in states)
        else:
            status = "MEASURED" if "MEASURED" in states else "PHYSICAL_VETO"
        return {**common, "status": status, "outcome": outcome, "original": original, "compensated": moved,
                "numerical": _numerical(list(positions.values())), "grid": _grid(api, p, list(positions.values())),
                "reasons": codes,
                "detail": "; ".join(report["reasons"]) or None, "evidence": report}

    def _assembly(self, api: SimpleNamespace, project: dict, condition: dict, index: int | None) -> tuple[Any, Any]:
        """The nominal or perturbed assembly, or the reading that says why there is none."""
        unit = index is not None
        try:
            prescription = self._prescription(project, condition)
        except wc.WorkflowError as exc:
            if exc.code not in ("IMAGING_UNSUPPORTED", "IMAGING_INVALID") and not _refused_glass(exc):
                raise
            status, codes = (("UNSUPPORTED", ["PRESCRIPTION_UNSUPPORTED"]) if exc.code == "IMAGING_UNSUPPORTED" else
                             ("UNKNOWN", ["PRESCRIPTION_REFUSED", *([exc.code] if _refused_glass(exc) else [])]))
            return None, blank(status, codes, condition, unit=unit, detail=f"{exc} {exc.details or ''}".strip())
        table = condition["batch"]["table"] if unit else None
        return api.assemblies.assemble(prescription, table, index), None


def _consistent(condition: dict) -> None:
    """What the condition says beside its profile and table must be what they say."""
    profile, batch, travel = condition["profile"], condition["batch"], condition["compensation"]
    pairs = [("half_stroke_um", travel and travel["half_stroke_um"], profile),
             ("min_passes", condition["min_passes"], profile)]
    if batch:
        pairs += [(name, batch[name], batch["table"]) for name in ("count", "namespace")]
    for name, ours, theirs in pairs:
        if ours is not None and name in theirs and theirs[name] != ours:
            raise wc.WorkflowError("PROFILE_MISMATCH", f"the condition and its profile or table differ in {name}")


def _paraxial(project: dict, wavelength_nm: Any) -> float | None:
    """Focal length of the refracting bodies along the sensor's normal, or None where the Engine declines it."""
    from os_optics.local import json_api

    sensors = project["observations"]
    if len(sensors) != 1 or not isinstance(wavelength_nm, (int, float)):
        return None
    normal = geo.frame(sensors[0]["pose"]["quaternion_wxyz"])[2]
    kinds = {m["model_id"]: m["model"]["model_kind"] for m in project.get("optical_models", [])}
    lenses = [c for c in project["components"]
              if kinds.get(c.get("optical_model_id")) in ("SURFACE_SEQUENCE", "COMPOUND", "IDEAL_THIN_LENS")]
    if not lenses:
        return None
    lenses.sort(key=lambda c: sum(a * b for a, b in zip(c["nominal_pose"]["position_mm"], normal)))
    reply = json_api.paraxial_analysis(project, {"components": [c["instance_id"] for c in lenses],
                                                 "wavelength_nm": wavelength_nm})
    return reply["system"]["efl_mm"] if reply.get("ok") else None


def _position(api: SimpleNamespace, profile: dict, row: dict) -> dict:
    """One sensor position of the imaging study in the evaluation's terms."""
    outcome, codes = verdict(row)
    lengths = {k: None if row[k] is None else float(row[k]) for k in ("ttl_mm", "rear_mm")}
    values = {**lengths, "min_mtf": row["min_mtf"]}
    worst = None
    if _STATUS[row["status"]] == "MEASURED":
        level = row["levels"][-1]
        raw = level["raw"]
        values.update(f_eff_mm=raw["f_eff_mm"], f_number=raw["f_number"],
                      min_relative_illumination=min(f["relative_illumination"] for f in raw["fields"]),
                      max_distortion=max(f["distortion"] for f in raw["fields"]))
        name, _, axis = row["limiting"].partition("/")
        field = next(f for f in api.profile.fields(profile) if f["id"] == name)
        worst = {"field": name, "r": field["r"], "azimuth_deg": field["azimuth_deg"], "axis": axis}
    return {"outcome": outcome, "values": values, "worst": worst, "reasons": codes}


def _grid(api: SimpleNamespace, profile: dict, rows: list[dict]) -> dict:
    """Every direction at every position, from the densest pupil of each measured one."""
    positions = []
    for row in rows:
        state = {"MEASURED": "MEASURED", "PHYSICAL_VETO": "VETOED"}.get(_STATUS[row["status"]], "UNKNOWN")
        level = row["levels"][-1] if state == "MEASURED" else None
        fields = level["raw"]["fields"] if level else []
        outcome, codes = verdict(row)
        positions.append({
            "shift_mm": row["shift_mm"], "state": state, "outcome": outcome, "reasons": codes,
            "pupil_samples": level["samples"] if level else None, "mtf": [f["mtf"] for f in fields] if level else None,
            **{k: [f[k] for f in fields] if level else None for k in ("relative_illumination", "distortion")}})
    return {"directions": [{"field": f["id"], "r": f["r"], "azimuth_deg": f["azimuth_deg"], "axes": list(_AXES[f["r"] > 0])}
                           for f in api.profile.fields(profile)], "positions": positions}


def _target(profile: dict, row: dict, values: dict) -> str:
    """The stricter nominal limits the profile declares, on the same reading: base requirements, MTF, track length.

    The track length belongs to the prescription, so an excessive one misses the target whether or not the image could
    be measured. Every other miss needs a measurement or a veto.
    """
    if too_long(profile, values):
        return "FAIL"
    if _STATUS[row["status"]] not in ("MEASURED", "PHYSICAL_VETO"):
        return "UNKNOWN"
    mtf, least = row["min_mtf"], profile.get("target_min_mtf")
    if row["outcome"] == "FAIL" or None not in (mtf, least) and mtf < least:
        return "FAIL"
    unread = "target_max_ttl_mm" in profile and values["ttl_mm"] is None
    return "PASS" if row["outcome"] == "PASS" and not unread else "UNKNOWN"


def _numerical(positions: list[dict]) -> dict:
    states = [_STATUS[row["status"]] for row in positions]
    measured, vetoed = states.count("MEASURED"), states.count("PHYSICAL_VETO")
    # A veto at a denser grid leaves the comparisons before it behind. They say nothing about the veto.
    compared = [row["comparisons"][-1]["converged"] for row, state in zip(positions, states)
                if row["comparisons"] and state != "PHYSICAL_VETO"]
    return {"converged": all(compared) if compared else None,
            "pupil_samples": sorted({level["samples"] for row in positions for level in row["levels"]}),
            "positions": {"planned": len(positions), "measured": measured, "vetoed": vetoed,
                          "unknown": len(positions) - measured - vetoed, "unreached": 0}}


reader = KitReader
