"""Place a spatial light modulator into a Project, set the pattern it shows, and summarize its field analysis.

The ``place``, ``set-pattern`` and ``analyze`` subcommands of ``os-optics-kit modulator`` (``modulator.py`` holds the
profiles and the pattern generator). Every Project change is an engine operation (``os_optics.local.project_ops``:
``add_optical_model``, ``add_component``, ``set_value``) checked with ``json_api.check_project`` together with the
pattern files before anything is written.

Device sources:

* ``profile``: a kit profile, built with the engine's native class (``modulator.lcos_phase`` / ``modulator.dmd_tilt``):
  a declared optical model (``optical_models``) and a component with a ``custom_part``; the native class records the
  model with status ``DESIGN_BASIS`` (the template says ``DECLARED``) and adds ``edge_half_widths_mm``;
* ``model``: a ``ModulatorModelV1`` JSON, added as a declared optical model as given;
* ``sku``: a catalog product (``optical_sku``), resolved with the active catalog or ``catalog`` (a catalog file).

Pose: ``position_mm`` and ``quaternion_wxyz``, or ``facing_pose(incoming, aoi_deg, tilt_axis_deg)``: the device face
turned toward light travelling along ``incoming`` (design frame) so that the light arrives ``aoi_deg`` off the face
normal, rotated about the device's in-plane axis at ``tilt_axis_deg`` from its +X (0: about X, 90: about Y, 45: the
diagonal). The light then comes from the direction ``R(axis, aoi) (+Z)`` of the device frame: on the generic DMD
(on = +12 deg about the 45 deg diagonal) ``aoi_deg = 24, tilt_axis_deg = 45`` sends the on light along the face normal.
The device +X stays as close to the design +X as the face allows (design +Y when the face normal is along X).

Pattern recipe (the ``pattern`` argument, and one entry of a case's ``patterns.json``): ``{"kind": "uniform", "value":
V, "content"?}`` for a ``UNIFORM`` pattern, else ``{"kind", "params", "levels"?, "response"?, "wrap"?, "content"?,
"file_name"?}`` with the ``modulator pattern`` options (``modulator.pattern``); the ``.npy`` is written beside the
output Project and bound by its SHA-256 (``FILE``).

The engine reads a ``LEVELS`` file through the device model's own phase response. The model must state a response at
the quantization wavelength and give every level the same phase (``RESPONSE_NOT_IN_MODEL`` otherwise). With
``profile``, a supplied LCOS response (a ``response`` file or object) is the placed device's: it replaces the template's
assumed responses in the declared model, and the recipe states ``"response": "model"``. A ``model`` or catalog device,
and ``set_pattern``, keep their model as it is.
"""

from __future__ import annotations

import copy
from decimal import Decimal
import json
import math
from pathlib import Path
import shutil
from typing import Any

from . import _tempdir
from . import modulator as mod
from . import workflow_common as wc
from .pattern_files import references

PLACE_SCHEMA = "os-optics-kit.modulator-place"
ANALYSIS_SCHEMA = "os-optics-kit.modulator-analysis"
SCHEMA_VERSION = 1
NATIVE_CLASSES = {"LCOS_PHASE": "modulator.lcos_phase", "DMD_BINARY_TILT": "modulator.dmd_tilt"}
#: The pattern a placed device shows when none is given (the engine's native start patterns).
START_PATTERNS = {"LCOS_PHASE": {"kind": "UNIFORM", "content": "PHASE_RAD", "value": "0"},
                  "DMD_BINARY_TILT": {"kind": "UNIFORM", "content": "BINARY", "value": "1"}}
RECIPE_KEYS = ("kind", "params", "levels", "response", "wrap", "content", "file_name", "value")
TOP_ORDERS = 10
#: Two responses show the same levels when every level's phase agrees modulo 2 pi within this (rad).
SAME_PHASE_RAD = 1e-9
#: Synthetic catalog for tests and case scripts only: SIMULATION_ONLY test products, never product data.
TEST_CATALOG_VERSION = "2000-01-01.1"
TEST_PRODUCTS = {"lcos-phase-1920x1200-8um": "OS-OPT-TEST-SLM-1920X1200-8UM",
                 "lcos-phase-1920x1080-8um": "OS-OPT-TEST-SLM-1920X1080-8UM",
                 "dmd-1920x1080-7.56um": "OS-OPT-TEST-DMD-1920X1080-7P56UM"}


# --------------------------------------------------------------------------------------------- geometry

def _unit(v) -> tuple[float, float, float]:
    x, y, z = (float(c) for c in v)
    n = math.sqrt(x * x + y * y + z * z)
    if not (math.isfinite(n) and n > 0):
        raise wc.WorkflowError("BAD_ARGUMENT", "a direction is three finite numbers, not all zero")
    return x / n, y / n, z / n


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _angle_deg(a, b) -> float:
    """The angle between two unit vectors. The arccosine of the dot product alone loses half the digits near 0 and 180
    degrees, so that parallel directions can read 1e-6 degrees apart."""
    c = _cross(a, b)
    return math.degrees(math.atan2(math.sqrt(_dot(c, c)), _dot(a, b)))


def _rotate(v, axis, angle_rad):
    """``v`` turned by ``angle_rad`` about the unit ``axis`` (right-hand rule, Rodrigues)."""
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    k = _cross(axis, v)
    d = _dot(axis, v) * (1.0 - c)
    return tuple(v[i] * c + k[i] * s + axis[i] * d for i in range(3))


def reflect(d, n):
    k = 2.0 * _dot(d, n)
    return tuple(d[i] - k * n[i] for i in range(3))


def quaternion_of(x_axis, y_axis, z_axis) -> list[float]:
    """The unit quaternion (w, x, y, z) of the rotation whose matrix columns are the device axes in the design frame."""
    m = [[x_axis[0], y_axis[0], z_axis[0]], [x_axis[1], y_axis[1], z_axis[1]], [x_axis[2], y_axis[2], z_axis[2]]]
    trace = m[0][0] + m[1][1] + m[2][2]
    if trace > 0:
        s = 2.0 * math.sqrt(trace + 1.0)
        q = (0.25 * s, (m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s)
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = 2.0 * math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2])
        q = ((m[2][1] - m[1][2]) / s, 0.25 * s, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s)
    elif m[1][1] > m[2][2]:
        s = 2.0 * math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2])
        q = ((m[0][2] - m[2][0]) / s, (m[0][1] + m[1][0]) / s, 0.25 * s, (m[1][2] + m[2][1]) / s)
    else:
        s = 2.0 * math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1])
        q = ((m[1][0] - m[0][1]) / s, (m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, 0.25 * s)
    sign = -1.0 if q[0] < 0 else 1.0
    norm = math.sqrt(sum(c * c for c in q))
    return [round(sign * c / norm, 15) + 0.0 for c in q]


def facing_pose(incoming, aoi_deg: float = 0.0, tilt_axis_deg: float = 0.0) -> dict:
    """The device orientation that receives light travelling along ``incoming`` at ``aoi_deg`` off its face normal,
    turned about its in-plane axis at ``tilt_axis_deg`` from +X (module docstring): quaternion, axes, the
    specular (flat-face) direction and the angle of incidence."""
    for value, name in ((aoi_deg, "aoi_deg"), (tilt_axis_deg, "tilt_axis_deg")):
        if not math.isfinite(float(value)):
            raise wc.WorkflowError("BAD_ARGUMENT", f"{name} is a finite angle in degrees")
    if abs(float(aoi_deg)) >= 90.0:
        raise wc.WorkflowError("BAD_ARGUMENT", "aoi_deg lies within (-90, 90): the light reaches the face")
    d = _unit(incoming)
    n0 = (-d[0], -d[1], -d[2])
    ref = (1.0, 0.0, 0.0) if abs(n0[0]) < 0.9 else (0.0, 1.0, 0.0)
    x0 = _unit(tuple(ref[i] - _dot(ref, n0) * n0[i] for i in range(3)))
    y0 = _cross(n0, x0)
    a = math.radians(float(tilt_axis_deg))
    axis = tuple(math.cos(a) * x0[i] + math.sin(a) * y0[i] for i in range(3))
    turn = -math.radians(float(aoi_deg))  # the frame turns by -aoi so that the light comes from R(axis, aoi) +Z
    x, y, n = (_rotate(v, axis, turn) for v in (x0, y0, n0))
    return {"quaternion_wxyz": quaternion_of(x, y, n), "x_axis": list(x), "y_axis": list(y), "normal": list(n),
            "incoming": list(d), "aoi_deg": _angle_deg(n0, n),
            "specular_direction": list(reflect(d, n))}


def _device_axes(quaternion) -> tuple[tuple, tuple, tuple]:
    w, x, y, z = (float(c) for c in quaternion)
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    w, x, y, z = w / norm, x / norm, y / norm, z / norm
    return ((1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)),
            (2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x)),
            (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)))


def mirror_directions(model: dict, quaternion, incoming) -> dict | None:
    """For a DMD, the directions light along ``incoming`` leaves on and off mirrors (design frame), from the model's
    tilts about its in-plane axis (Rodrigues); ``None`` for an LCOS."""
    if model.get("mechanism") != "DMD_BINARY_TILT":
        return None
    xa, ya, n = _device_axes(quaternion)
    a = math.radians(float(model["tilt_axis_angle_deg"]))
    axis = tuple(math.cos(a) * xa[i] + math.sin(a) * ya[i] for i in range(3))
    d = _unit(incoming)
    out = {}
    for state, key in (("on", "on_tilt_deg"), ("off", "off_tilt_deg")):
        normal = _rotate(n, axis, math.radians(float(model[key])))
        leaving = reflect(d, normal)
        out[state] = {"direction": list(leaving),
                      "from_face_normal_deg": _angle_deg(leaving, n)}
    return out


# --------------------------------------------------------------------------------------------- documents

def read_project(path) -> dict:
    try:
        document = wc.read_json(path)
    except (OSError, ValueError) as exc:
        raise (wc.denied_read(exc) if isinstance(exc, OSError) else None) or \
            wc.WorkflowError("PROJECT_UNREADABLE", f"cannot read the Project {Path(path).as_posix()}: {exc}") from None
    if not isinstance(document, dict):
        raise wc.WorkflowError("PROJECT_INVALID", "the Project is a JSON object")
    return document


def project_text(document: dict) -> str:
    """The Project in the engine's normalized form (indent 2, sorted keys, LF, final newline)."""
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _catalog_bytes(catalog) -> bytes | None:
    if catalog is None:
        return None
    if isinstance(catalog, (bytes, bytearray)):
        return bytes(catalog)
    if isinstance(catalog, dict):
        return json.dumps(catalog).encode("utf-8")
    try:
        return Path(catalog).read_bytes()
    except OSError as exc:
        raise wc.WorkflowError("CATALOG_UNREADABLE", f"cannot read the catalog {Path(catalog).as_posix()}: {exc}") from None


def component_of(document: dict, instance_id: str) -> dict:
    for component in document.get("components") or ():
        if isinstance(component, dict) and component.get("instance_id") == instance_id:
            return component
    raise wc.WorkflowError("COMPONENT_NOT_FOUND", f"the Project has no component {instance_id!r}",
                           known=[c.get("instance_id") for c in document.get("components") or () if isinstance(c, dict)])


def device_model(document: dict, instance_id: str, catalog=None) -> dict:
    """The ``MODULATOR`` model a component of ``document`` is simulated with: its declared model, or its catalog
    product's (read with the engine, ``catalog`` a catalog file or the active release)."""
    from os_optics.local import json_api

    component_of(document, instance_id)
    reply = json_api.read_project_value(document, f"components/{instance_id}/model", catalog=_catalog_bytes(catalog))
    if not reply.get("ok"):
        error = reply.get("error") or {}
        raise wc.WorkflowError("MODEL_NOT_RESOLVED", f"the model of component {instance_id!r} cannot be read: "
                               f"{error.get('message') or error}", engine_error=error)
    model = reply["value"]
    if not isinstance(model, dict) or model.get("model_kind") != "MODULATOR":
        raise wc.WorkflowError("NOT_A_MODULATOR", f"component {instance_id!r} is simulated with a "
                               f"{(model or {}).get('model_kind')} model, not a MODULATOR")
    return model


# --------------------------------------------------------------------------------------------- patterns

def _recipe(pattern: dict | None) -> dict | None:
    if pattern is None:
        return None
    if not isinstance(pattern, dict) or not isinstance(pattern.get("kind"), str):
        raise wc.WorkflowError("BAD_ARGUMENT", "a pattern recipe is an object with a kind")
    unknown = sorted(set(pattern) - set(RECIPE_KEYS) - {"component"})
    if unknown:
        raise wc.WorkflowError("BAD_ARGUMENT", f"unknown pattern recipe keys {unknown}; known: {list(RECIPE_KEYS)}")
    return {k: v for k, v in pattern.items() if v is not None}


def _refuse_unapplied(levels, response) -> None:
    """Refuse ``--levels`` or a supplied response beside a ``UNIFORM`` pattern: its value is stated as it is, so they
    would be neither applied nor checked. ``"model"`` supplies nothing: the placed model's response is the one read."""
    if levels is None and response in (None, "model"):
        return
    raise wc.WorkflowError(
        "BAD_ARGUMENT",
        "a uniform pattern states its --value as it is: --levels and a --response file would not be applied or "
        "checked; nothing was written. Without them, '--pattern uniform --content LEVELS --value N' is a level of the "
        "placed model's own response. To use a measured table, place the profile with it under a generated pattern, "
        "'modulator place BASE.json --instance-id ID --profile NAME --pattern blaze --period-px 8 --response "
        "TABLE.json --wavelength-nm W --out NEW.json', then 'modulator set-pattern NEW.json --instance-id ID "
        "--pattern uniform --content LEVELS --value N'; or put the TABLE in your model's phase_responses and use "
        "'modulator place BASE.json --instance-id ID --model M.json --pattern uniform --content LEVELS --value N'. "
        "A DMD takes neither option.")


def uniform_pattern(model: dict, value, content: str | None = None) -> dict:
    """A ``UNIFORM`` pattern JSON for ``model``: PHASE_RAD (LCOS) or BINARY (DMD) unless ``content`` says LEVELS."""
    mechanism = model["mechanism"]
    content = content or ("BINARY" if mechanism == "DMD_BINARY_TILT" else "PHASE_RAD")
    number = float(value)
    if not math.isfinite(number):
        raise wc.WorkflowError("BAD_ARGUMENT", "a uniform pattern value is finite")
    if content in ("BINARY", "LEVELS") and number != int(number):
        raise wc.WorkflowError("BAD_ARGUMENT", f"a uniform {content} value is an integer")
    text = str(int(number)) if content in ("BINARY", "LEVELS") else repr(number)
    pattern = {"kind": "UNIFORM", "content": content, "value": text}
    contract = mod._contract()
    try:
        contract.UniformPatternV1.model_validate(pattern)
    except ValueError as exc:
        raise mod._invalid("PATTERN_INVALID", "not a valid UNIFORM modulator pattern", exc) from None
    return pattern


class StagedPattern:
    """A generated pattern file held in a staging directory beside its destination until ``commit``: an edit the
    engine refuses leaves the destination (and any file a Project still binds there) untouched."""

    def __init__(self, staged: Path, final: Path, pattern: dict, document: dict):
        self.staged, self.final, self.pattern, self.document = staged, final, pattern, document

    @property
    def data(self) -> bytes:
        return self.staged.read_bytes()

    def commit(self) -> None:
        self.staged.replace(self.final)
        self.discard()

    def discard(self) -> None:
        shutil.rmtree(self.staged.parent, ignore_errors=True)


def _check_read_through(document: dict, model: dict) -> None:
    """Require matching level phases at the quantization wavelength. The Engine checks the light wavelength,
    which can be different and have a valid response of its own."""
    quantization = document.get("quantization")
    if document["content"] != "LEVELS" or quantization is None:
        return
    used = quantization["response"]
    wavelength = float(used["wavelength_nm"])
    responses = model.get("phase_responses")
    if not responses:
        # With no response at all the Engine already rejects LEVELS as PROJECT_REJECTED.
        return
    for stated in responses:
        if float(stated["wavelength_nm"]) != wavelength:
            continue
        ours, theirs = mod.level_phases(used), mod.level_phases(stated)
        if ours.size == theirs.size and float(abs(mod.wrapped_error(ours, theirs)).max()) <= SAME_PHASE_RAD:
            return
        raise wc.WorkflowError(
            "RESPONSE_NOT_IN_MODEL",
            f"the levels were quantized through a response ({ours.size} levels) whose level phases differ from the "
            f"one the device model states at {used['wavelength_nm']} nm ({theirs.size} levels); the engine reads a "
            "LEVELS file through the model's, so the simulated phase would be wrong; nothing was written. Either put "
            "your response in the model and quantize with --response model: for a kit profile, 'modulator place "
            "BASE.json --instance-id ID --profile NAME --pattern KIND ... --response TABLE.json --out NEW.json' "
            "places the profile with that response; for your own model, put the TABLE in its phase_responses at "
            "that wavelength and use 'modulator place BASE.json --instance-id ID --model M.json --pattern KIND ... "
            f"--response model --wavelength-nm {used['wavelength_nm']}'. Or write the phases of your response's "
            "levels instead of levels: repeat this command with --content PHASE_RAD.",
            wavelength_nm=wavelength, quantization_levels=int(ours.size), model_levels=int(theirs.size))
    raise wc.WorkflowError(
        "RESPONSE_NOT_IN_MODEL",
        f"The device model has no phase response at the quantization wavelength of {used['wavelength_nm']} nm. "
        "Use a response calibrated at the light wavelength, for example --response model --wavelength-nm W "
        "with W in the model's phase responses.",
        wavelength_nm=wavelength, available_nm=mod._wavelengths(model))


def _supplied_response(recipe: dict | None, device: dict) -> tuple[dict | None, dict, dict | None]:
    """For an LCOS profile placed with a response file (or object) in its pattern recipe: that response is the
    device's. It replaces the template's assumed ``phase_responses`` and the recipe quantizes through ``"model"`` at
    its wavelength: ``(recipe, device, the response or None)``."""
    if (recipe is None or recipe["kind"] == "uniform" or device["mechanism"] != "LCOS_PHASE"
            or recipe.get("response") in (None, "model")):
        return recipe, device, None
    params = dict(recipe.get("params") or {})
    chosen = mod._response_for(device, recipe["response"], recipe.get("levels"), params.get("wavelength_nm"))
    params.setdefault("wavelength_nm", float(chosen["wavelength_nm"]))
    return {**recipe, "params": params, "response": "model"}, {**device, "phase_responses": [chosen]}, chosen


def stage_pattern(recipe: dict, model: dict, directory, *, default_name: str = "pattern.npy",
                  overwrite: bool = False) -> tuple[dict, StagedPattern | None]:
    """Generate the pattern of ``recipe`` for ``model`` into a staging directory inside ``directory`` (``FILE``) or
    state it (``uniform``): ``(modulator_pattern JSON, the staged file or None)``. A ``LEVELS`` file without matching
    level phases at the quantization wavelength is refused (``RESPONSE_NOT_IN_MODEL``). An existing destination with the same
    bytes is kept; one with other bytes is refused (``OUTPUT_EXISTS``) unless ``overwrite``. Nothing replaces the
    destination before ``StagedPattern.commit``."""
    recipe = _recipe(recipe) or {}
    if recipe["kind"] == "uniform":
        _refuse_unapplied(recipe.get("levels"), recipe.get("response"))
        return uniform_pattern(model, recipe.get("value", 0), recipe.get("content")), None
    name = recipe.get("file_name") or default_name
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    staging = Path(_tempdir.mkdtemp(prefix=".pattern-", dir=directory))
    try:
        document = mod.pattern(recipe["kind"], staging / name, model=model, params=dict(recipe.get("params") or {}),
                               levels=recipe.get("levels"), response=recipe.get("response"), wrap=recipe.get("wrap"),
                               content=recipe.get("content"))
        _check_read_through(document, model)
        final = directory / name
        if final.exists() and not overwrite and final.read_bytes() != (staging / name).read_bytes():
            raise wc.WorkflowError("OUTPUT_EXISTS", f"{final.as_posix()} exists with other content; use --overwrite "
                                   "to replace it, or name another --pattern-file", out=final.as_posix())
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    document["file"]["path"] = final.as_posix()
    return document["modulator_pattern"], StagedPattern(staging / name, final, document["modulator_pattern"], document)


def write_pattern(recipe: dict, model: dict, directory, *, default_name: str = "pattern.npy",
                  overwrite: bool = False) -> tuple[dict, dict | None]:
    """``stage_pattern`` and commit at once: ``(modulator_pattern JSON, the 'modulator pattern' document or
    None)``."""
    shown, staged = stage_pattern(recipe, model, directory, default_name=default_name, overwrite=overwrite)
    if staged is None:
        return shown, None
    staged.commit()
    return shown, staged.document


def pattern_recipe(kind: str | None = None, *, value=None, params: dict | None = None, levels: int | None = None,
                   response=None, wrap: str | None = None, content: str | None = None,
                   file_name: str | None = None) -> dict | None:
    """A recipe from ``modulator pattern``-style arguments (``None`` without a kind)."""
    if kind is None:
        return None
    if kind == "uniform":
        _refuse_unapplied(levels, response)
        return _recipe({"kind": "uniform", "value": 0 if value is None else value, "content": content})
    return _recipe({"kind": kind, "params": {k: v for k, v in (params or {}).items() if v is not None} or None,
                    "levels": levels, "response": response, "wrap": wrap, "content": content, "file_name": file_name})


# --------------------------------------------------------------------------------------------- place

def _decimal_text(value) -> str:
    text = format(Decimal(str(value)).normalize(), "f")
    return text


def native_parameters(model: dict, model_id: str, display_name: str | None) -> dict:
    """The native class parameters building ``model`` (a profile's ``ModulatorModelV1``)."""
    pitch_x, pitch_y = (Decimal(str(p)) * 1000 for p in model["pitch_mm"])
    params: dict[str, Any] = {"pixel_count": list(model["pixel_count"]), "pitch_um": _decimal_text(pitch_x),
                              "fill_factor": str(model["fill_factor"]), "model_id": model_id}
    if pitch_y != pitch_x:
        params["pitch_y_um"] = _decimal_text(pitch_y)
    if model.get("edge_half_widths_mm"):
        params["width_mm"] = _decimal_text(2 * Decimal(str(model["edge_half_widths_mm"][0])))
        params["height_mm"] = _decimal_text(2 * Decimal(str(model["edge_half_widths_mm"][1])))
    if display_name:
        params["display_name"] = display_name
    if model["mechanism"] == "LCOS_PHASE":
        params["modulated_polarization_angle_deg"] = str(model.get("modulated_polarization_angle_deg") or "0")
        if model.get("phase_responses"):
            params["phase_responses"] = copy.deepcopy(list(model["phase_responses"]))
        if model.get("reflectance") is not None:
            params["reflectance"] = str(model["reflectance"])
    else:
        for key in ("on_tilt_deg", "off_tilt_deg", "tilt_axis_angle_deg"):
            params[key] = str(model[key])
        if model.get("mirror_reflectance") is not None:
            params["mirror_reflectance"] = str(model["mirror_reflectance"])
    return params


def _with_reflectance(model: dict, reflectance) -> dict:
    if reflectance is None:
        return model
    value = float(reflectance)
    if not (math.isfinite(value) and 0 < value <= 1):
        raise wc.WorkflowError("BAD_ARGUMENT", "a reflectance lies in (0, 1]")
    key = "reflectance" if model["mechanism"] == "LCOS_PHASE" else "mirror_reflectance"
    return {**model, key: _decimal_text(reflectance)}


def _engine_update(document: dict, ops: list[dict]) -> dict:
    from os_optics.local.project_ops import ProjectOpError, ProjectUpdateError, update_project

    try:
        return update_project(document, ops).project
    except (ProjectOpError, ProjectUpdateError) as exc:
        details = exc.as_dict()
        code, message = details.pop("code"), details.pop("message")
        raise wc.WorkflowError(code, message, **details) from None


def _check(document: dict, pattern_files: dict[str, bytes], catalog) -> dict:
    from os_optics.local import json_api

    reply = json_api.check_project(document, pattern_files, catalog=_catalog_bytes(catalog))
    if not reply.get("ok"):
        problems = (reply.get("error") or {}).get("problems") or []
        raise wc.WorkflowError("PROJECT_REJECTED", "os-optics refused the edited Project; nothing was written",
                               problems=problems)
    return reply


def _pattern_files(document: dict, *directories: Path) -> dict[str, bytes]:
    """The bytes of every pattern file the Project binds, from the first of ``directories`` that holds it."""
    files: dict[str, bytes] = {}
    for _component, name, _sha256 in references(document):
        path = next((d / name for d in directories if (d / name).is_file()), None)
        if name not in files and path is not None:
            files[name] = path.read_bytes()
    return files


def _bound_elsewhere(document: dict, project: Path, out: Path, staged: StagedPattern | None) -> None:
    """Refuse to replace a pattern file the input Project still binds with other bytes when the edited Project goes
    to another file in the same directory (the input Project would no longer match its SHA-256)."""
    if staged is None or out.resolve() == project.resolve() or staged.final.parent.resolve() != project.parent.resolve():
        return
    for component in document.get("components") or ():
        pattern = component.get("modulator_pattern") if isinstance(component, dict) else None
        if (isinstance(pattern, dict) and pattern.get("kind") == "FILE" and pattern.get("file_name") == staged.final.name
                and pattern.get("sha256") != staged.pattern.get("sha256")):
            staged.discard()
            raise wc.WorkflowError("OUTPUT_EXISTS", f"{staged.final.as_posix()} is bound by "
                                   f"{project.as_posix()} (component {component.get('instance_id')!r}) with another "
                                   "SHA-256; name another --pattern-file, or write the edit over the input Project",
                                   out=staged.final.as_posix(), bound_by=component.get("instance_id"))


def _finish(document: dict, project: Path, out: Path, staged: StagedPattern | None, catalog) -> dict:
    """Check the edited Project with every pattern file it binds (the staged one in place of any file of its name)
    and write it to ``out``, committing the staged pattern first; the patterns of other components found beside the
    input Project are copied beside ``out``. A refused Project discards the staged file and writes nothing."""
    files = _pattern_files(document, out.parent, project.parent)
    try:
        if staged is not None:
            files[staged.final.name] = staged.data
        check = _check(document, files, catalog)
    except BaseException:
        if staged is not None:
            staged.discard()
        raise
    if staged is not None:
        staged.commit()
    for name, data in files.items():
        if not (out.parent / name).is_file():
            (out.parent / name).write_bytes(data)
    wc.write_text_atomic(out, project_text(check["project"]))
    return check


def place(project, instance_id: str, *, profile: str | None = None, model=None, sku: str | None = None,
          catalog_version: str | None = None, catalog=None, model_id: str | None = None,
          display_name: str | None = None, reflectance=None, position_mm=(0.0, 0.0, 0.0), quaternion_wxyz=None,
          face_beam=None, aoi_deg: float = 0.0, tilt_axis_deg: float = 0.0, pattern: dict | None = None,
          out=None, overwrite: bool = False) -> dict:
    """Add a modulator component ``instance_id`` to the Project file ``project`` (module docstring) and write the
    Project to ``out`` (default: ``project`` itself), its pattern file beside it. With ``profile``, a response file in
    ``pattern`` becomes the placed device's phase response. Returns the stdout document."""
    from os_optics.local import json_api

    project = Path(project)
    out = Path(out) if out is not None else project
    document = read_project(project)
    if any(isinstance(c, dict) and c.get("instance_id") == instance_id for c in document.get("components") or ()):
        raise wc.WorkflowError("DUPLICATE_ID", f"the Project already has a component {instance_id!r}; use "
                               "'modulator set-pattern' to change its pattern")
    if sum(x is not None for x in (profile, model, sku)) != 1:
        raise wc.WorkflowError("BAD_ARGUMENT", "give the device as exactly one of --profile, --model or --sku")
    if quaternion_wxyz is not None and face_beam is not None:
        raise wc.WorkflowError("BAD_ARGUMENT", "give the orientation as --quaternion or --face-beam, not both")
    position = [float(v) for v in position_mm]
    if len(position) != 3 or not all(math.isfinite(v) for v in position):
        raise wc.WorkflowError("BAD_ARGUMENT", "position_mm is three finite numbers")
    facing = None
    if face_beam is not None:
        facing = facing_pose(face_beam, aoi_deg, tilt_axis_deg)
        quaternion = facing["quaternion_wxyz"]
    else:
        quaternion = [float(v) for v in (quaternion_wxyz or (1.0, 0.0, 0.0, 0.0))]
    pose = {"position_mm": position, "quaternion_wxyz": quaternion}

    ops: list[dict] = []
    origin: dict[str, Any]
    recipe = _recipe(pattern)
    if sku is not None:
        product = {"optical_sku": sku}
        if catalog_version is not None:
            product["catalog_version"] = catalog_version
        if reflectance is not None:
            raise wc.WorkflowError("BAD_ARGUMENT", "a catalog product states its own reflectance; place a declared "
                                   "model to change it")
        component = {"instance_id": instance_id, "optical_role": "other_optical", "product": product,
                     "nominal_pose": pose, "retained_dofs": [], "selected_parameters": []}
        probe = {**document, "components": [*(document.get("components") or []), component]}
        device = device_model(probe, instance_id, catalog)
        origin = {"source": "CATALOG", "optical_sku": sku, "catalog_version": catalog_version}
    else:
        if profile is not None:
            device = _with_reflectance(mod.profile(profile)["model"], reflectance)
            recipe, device, supplied = _supplied_response(recipe, device)
            model_id = model_id or profile.split("-")[0]
            name = display_name or mod.PROFILES[profile]["title"]
            built = json_api.build_native_model(NATIVE_CLASSES[device["mechanism"]],
                                                native_parameters(device, model_id, name))
            if not built.get("ok"):
                raise wc.WorkflowError("NATIVE_BUILD_REFUSED", "the engine's native class refused the profile",
                                       engine_error=built.get("error"))
            optical_model = built["optical_model"]
            component = copy.deepcopy(built["component_template"])
            origin = {"source": "PROFILE", "profile": profile, "native_class": built["class_id"]}
            if supplied is not None:
                origin["supplied_response"] = {"kind": supplied["kind"], "wavelength_nm": supplied["wavelength_nm"],
                                               "levels": int(mod.level_phases(supplied).size),
                                               "replaces": "the profile's assumed phase_responses"}
        else:
            device, _ = mod._load_model(None, model)
            device = _with_reflectance(device, reflectance)
            model_id = model_id or ("lcos" if device["mechanism"] == "LCOS_PHASE" else "dmd")
            optical_model = {"model_id": model_id, "model": device}
            if display_name:
                optical_model["display_name"] = display_name
            component = {"optical_role": "other_optical", "optical_model_id": model_id,
                         "custom_part": {"custom_part_key": model_id, "description": display_name or model_id},
                         "retained_dofs": [], "selected_parameters": []}
            origin = {"source": "MODEL", "model_file": Path(model).as_posix() if isinstance(model, (str, Path))
                      else None}
        device = optical_model["model"]
        ops.append({"op": "add_optical_model", "optical_model": optical_model})
        component.update({"instance_id": instance_id, "nominal_pose": pose})
        origin["optical_model_id"] = optical_model["model_id"]

    if out != project and out.exists() and not overwrite:
        raise wc.WorkflowError("OUTPUT_EXISTS", f"{out.as_posix()} exists; use --overwrite to replace it")
    staged = None
    if recipe is None:
        shown = copy.deepcopy(START_PATTERNS[device["mechanism"]])
    else:
        name = recipe.get("file_name") or f"{instance_id}-{recipe['kind']}.npy"
        shown, staged = stage_pattern(recipe, device, out.parent, default_name=name, overwrite=overwrite)
    _bound_elsewhere(document, project, out, staged)
    component["modulator_pattern"] = shown
    ops.append({"op": "add_component", "component": component})
    try:
        edited = _engine_update(document, ops)
    except BaseException:
        if staged is not None:
            staged.discard()
        raise
    check = _finish(edited, project, out, staged, catalog)
    pattern_doc = None if staged is None else staged.document
    result = {"schema": PLACE_SCHEMA, "schema_version": SCHEMA_VERSION, "status": "EDITED", "project": out.as_posix(),
              "instance_id": instance_id, "device": {**origin, "mechanism": device["mechanism"],
                                                     "pixel_count": list(device["pixel_count"]),
                                                     "pitch_mm": list(device["pitch_mm"])},
              "pose": pose, "facing": facing, "modulator_pattern": shown,
              "recipe": None if recipe is None else {"component": instance_id, **recipe,
                                                     **({"file_name": shown["file_name"]} if shown["kind"] == "FILE"
                                                        else {})},
              "pattern": pattern_doc, "ops": [op["op"] for op in ops],
              "project_hash": check["project_hash"], "engine_input_hash": check["engine_input_hash"]}
    if face_beam is not None:
        result["mirror_directions"] = mirror_directions(device, quaternion, face_beam)
    return result


def set_pattern(project, instance_id: str, pattern: dict | None, *, out=None, catalog=None, overwrite: bool = False) -> dict:
    """Make the modulator ``instance_id`` of the Project file ``project`` show ``pattern`` (a recipe): the engine
    ``set_value`` operation at ``components/<id>/modulator_pattern``, the file written beside ``out``."""
    project = Path(project)
    out = Path(out) if out is not None else project
    document = read_project(project)
    device = device_model(document, instance_id, catalog)
    recipe = _recipe(pattern)
    if recipe is None:
        raise wc.WorkflowError("BAD_ARGUMENT", "set-pattern needs a pattern (--pattern KIND)")
    if out != project and out.exists() and not overwrite:
        raise wc.WorkflowError("OUTPUT_EXISTS", f"{out.as_posix()} exists; use --overwrite to replace it")
    name = recipe.get("file_name") or f"{instance_id}-{recipe['kind']}.npy"
    shown, staged = stage_pattern(recipe, device, out.parent, default_name=name, overwrite=overwrite)
    _bound_elsewhere(document, project, out, staged)
    try:
        edited = _engine_update(document, [{"op": "set_value", "address": f"components/{instance_id}/modulator_pattern",
                                            "value": shown}])
    except BaseException:
        if staged is not None:
            staged.discard()
        raise
    check = _finish(edited, project, out, staged, catalog)
    pattern_doc = None if staged is None else staged.document
    return {"schema": PLACE_SCHEMA, "schema_version": SCHEMA_VERSION, "status": "EDITED", "project": out.as_posix(),
            "instance_id": instance_id, "modulator_pattern": shown,
            "recipe": {"component": instance_id, **recipe,
                       **({"file_name": shown["file_name"]} if shown["kind"] == "FILE" else {})},
            "pattern": pattern_doc, "ops": ["set_value"], "project_hash": check["project_hash"],
            "engine_input_hash": check["engine_input_hash"]}


# --------------------------------------------------------------------------------------------- test catalog

def test_catalog(profiles=tuple(TEST_PRODUCTS)) -> dict:
    """A synthetic catalog (schema 3.7) whose ``OS-OPT-TEST-*`` products carry exactly the models the named profiles
    place through the native classes (for tests and case scripts that switch a placed device to a catalog product
    with ``set_component_product``; never product data). Needs the engine."""
    from os_optics.local import json_api

    products = []
    for name in profiles:
        model = mod.profile(name)["model"]
        built = json_api.build_native_model(NATIVE_CLASSES[model["mechanism"]], native_parameters(model, "m", None))
        physics = {**built["optical_model"]["model"], "status": "SPECIFIED"}
        if model["mechanism"] == "DMD_BINARY_TILT":
            physics["mirror_reflectance"] = "0.88"
        width, height = (_decimal_text(2 * Decimal(v)) for v in physics["edge_half_widths_mm"])
        array = [_decimal_text(n * Decimal(p)) for n, p in zip(physics["pixel_count"], physics["pitch_mm"])]
        geometry = built["optical_model"]["design_geometry"]
        thickness = _decimal_text(2 * Decimal(geometry["half_extents_mm"][2]))
        lcos = model["mechanism"] == "LCOS_PHASE"
        products.append({
            "category": "MODULATOR", "commercial_readiness": "SIMULATION_ONLY", "design_geometry": geometry,
            "display_name": f"Test fixture {mod.PROFILES[name]['title']}",
            "display_name_zh_cn": f"测试样例 {mod.PROFILES[name]['title']}",
            "form": "LCOS_PHASE_MODULATOR" if lcos else "DIGITAL_MICROMIRROR_DEVICE",
            "frame": built["optical_model"]["frame"],
            "notices": ["Synthetic test fixture: not an OpenSci product; every fact of it is a test value."],
            "optical_sku": TEST_PRODUCTS[name], "simulation_models": [physics],
            "specifications": {
                "clear_aperture_dimensions_mm": {"status": "SPECIFIED", "value": array},
                "coating": "UNCOATED", "materials": [],
                "outer_dimensions_mm": {"status": "SPECIFIED", "value": [width, height, thickness]},
                "thickness_mm": {"status": "SPECIFIED", "value": thickness},
                "working_band_nm": {"max_nm": "850" if lcos else "700", "min_nm": "420" if lcos else "400",
                                    "status": "SPECIFIED"}},
            "summary": f"Synthetic test product built from the os-optics-kit profile {name}."})
    return {"catalog_version": TEST_CATALOG_VERSION, "categories_offered": ["MODULATOR"], "coatings": [],
            "materials": [], "mechanical_accessories": "CONFIGURED_PER_DESIGN", "products": products,
            "schema": "opensci.design_catalog.public_optical_catalog", "schema_version": "3.7"}


# --------------------------------------------------------------------------------------------- analyze

def _quantities(document: dict) -> dict[str, dict]:
    return {q["quantity_id"]: q for q in document.get("quantities") or ()}


def _power(quantity: dict | None) -> dict | None:
    """A quantity's value, state and interval (W or relative), compactly."""
    if quantity is None:
        return None
    entry = {"state": quantity.get("state"), "value": quantity.get("value")}
    interval = quantity.get("interval")
    if interval:
        entry["interval"] = [interval.get("lower"), interval.get("upper")]
    if quantity.get("reason"):
        entry["reason"] = quantity["reason"]
    return entry


def _peak(u, values) -> float:
    """The position of the largest value, refined by the parabola through it and its neighbours."""
    i = max(range(len(values)), key=lambda k: values[k])
    if 0 < i < len(values) - 1:
        a, b, c = values[i - 1], values[i], values[i + 1]
        denominator = a - 2.0 * b + c
        if denominator != 0:
            return float(u[i] + 0.5 * (a - c) / denominator * (u[1] - u[0]))
    return float(u[i])


def focal_summary(focal: dict) -> dict:
    """Peak and ring of a focal-plane map (rows v, columns u): the brightest sample, the intensity centroid and, when
    the centre is darker than half the peak, the ring diameter along u (and v when the map has 5 or more rows) from
    the brightest point on each side of the centroid."""
    import numpy as np

    u, v = np.asarray(focal["u_mm"], dtype=float), np.asarray(focal["v_mm"], dtype=float)
    image = np.asarray(focal["relative_irradiance_per_mm2"], dtype=float)
    total = float(image.sum())
    row, column = np.unravel_index(int(np.argmax(image)), image.shape)
    summary: dict[str, Any] = {"peak_u_mm": float(u[column]), "peak_v_mm": float(v[row]),
                               "peak_relative_irradiance_per_mm2": float(image[row, column])}
    if total <= 0:
        return summary
    cu = float((image.sum(axis=0) * u).sum() / total)
    cv = float((image.sum(axis=1) * v).sum() / total)
    summary.update({"centroid_u_mm": cu, "centroid_v_mm": cv})
    i, j = int(np.argmin(np.abs(v - cv))), int(np.argmin(np.abs(u - cu)))
    summary["centre_to_peak"] = float(image[i, j] / image[row, column])
    if summary["centre_to_peak"] >= 0.5:
        summary["shape"] = "SPOT"
        return summary
    summary["shape"] = "RING"
    diameters = []
    for axis, line, centre in (("u", image[i, :], j), ("v", image[:, j], i)):
        coordinate = u if axis == "u" else v
        if line.size < 5 or centre < 1 or centre > line.size - 2:
            continue
        low = _peak(coordinate[:centre + 1], line[:centre + 1].tolist())
        high = _peak(coordinate[centre:], line[centre:].tolist())
        diameters.append(abs(high - low))
        summary[f"ring_diameter_{axis}_um"] = abs(high - low) * 1000.0
    if diameters:
        summary["ring_diameter_um"] = sum(diameters) / len(diameters) * 1000.0
    return summary


def model_scope(document: dict) -> dict:
    """Whether the analysis stays inside its model: ``OUT_OF_MODEL_SCOPE`` when any quantity is, with their
    reasons and every validity check that failed (the model's and the quantities' own), else ``IN_MODEL_SCOPE``."""
    failed: list[dict] = []
    for check in [*(v for m in document.get("models") or () for v in m.get("validity") or ()),
                  *(v for q in document.get("quantities") or () for v in (q.get("value_basis") or {}).get("validity")
                    or ())]:
        if isinstance(check, dict) and check.get("within") is False and check not in failed:
            failed.append(check)
    out = sorted({str(q.get("reason")) for q in document.get("quantities") or ()
                  if q.get("state") == "OUT_OF_MODEL_SCOPE"})
    scope: dict[str, Any] = {"state": "OUT_OF_MODEL_SCOPE" if out or failed else "IN_MODEL_SCOPE"}
    if out:
        scope["reasons"] = out
        scope["quantities"] = sorted(q["quantity_id"] for q in document.get("quantities") or ()
                                     if q.get("state") == "OUT_OF_MODEL_SCOPE")
    if failed:
        scope["failed_validity"] = failed
    return scope


def summarize(document: dict, top: int = TOP_ORDERS) -> dict:
    """The human summary of a ``MODULATOR_FIELD`` analysis document (module docstring of ``analyze``)."""
    quantities = _quantities(document)
    arrays = document.get("arrays") or {}
    summary_block = arrays.get("summary") or {}
    settings = document.get("settings") or {}
    output = (settings.get("request") or {}).get("output") or {}
    result: dict[str, Any] = {
        "output": output.get("kind"), "wavelength_nm": settings.get("wavelength_nm"),
        "pattern": settings.get("pattern"),
        "power_basis": settings.get("power_normalization"),
        "incident_power_on_array_W": _power(quantities.get("incident_power_on_array_W")),
        "delivered_relative_power": _power(quantities.get("delivered_relative_power")),
        "delivered_power_W": _power(quantities.get("delivered_power_W")),
        "reference_direction": summary_block.get("reference_direction"),
        "roi": summary_block.get("roi"),
        "model_scope": model_scope(document),
    }
    kind = output.get("kind")
    if kind == "FOURIER_LENS" and "focal_plane" in arrays:
        result["focal_plane"] = focal_summary(arrays["focal_plane"])
        # the peak and ring come from the map: they carry its state (OUT_OF_MODEL_SCOPE beyond the model's limits)
        result["focal_plane"].update({k: v for k, v in (_power(quantities.get("focal_plane_relative_irradiance"))
                                                        or {}).items() if k in ("state", "reason")})
        result["grid_relative_power"] = _power(quantities.get("grid_relative_power"))
        result["grid_power_W"] = _power(quantities.get("grid_power_W"))
    elif kind == "ORDERS" and "orders" in arrays:
        rows = sorted(arrays["orders"].get("rows") or (), key=lambda r: -r.get("relative_power", 0.0))
        result["orders"] = [{k: r.get(k) for k in ("p", "q", "alpha", "beta", "gamma", "propagating",
                                                   "relative_power")} for r in rows[:top]]
        result["table_relative_power"] = _power(quantities.get("table_relative_power"))
        result["table_power_W"] = _power(quantities.get("table_power_W"))
    elif kind == "COLLECTION":
        result["observation_id"] = output.get("observation_id")
        result["collected_relative_power"] = _power(quantities.get("collected_relative_power"))
        result["collected_power_W"] = _power(quantities.get("collected_power_W"))
    elif kind == "DIRECTIONS":
        result["grid_relative_power"] = _power(quantities.get("grid_relative_power"))
        result["grid_power_W"] = _power(quantities.get("grid_power_W"))
    return result


def analysis_document(run, device: str, request: dict | None = None) -> dict:
    """The engine's ``MODULATOR_FIELD`` analysis document of component ``device`` of the run directory ``run``
    (``RunResults.modulator_field``), as JSON. A refusal is ``WorkflowError`` with the engine's code."""
    try:
        from os_optics.results import ModulatorFieldError, ResultsError, load_run
    except ImportError as exc:
        raise wc.WorkflowError("ENGINE_FEATURE_UNAVAILABLE", f"the installed os-optics has no modulator analysis: "
                               f"{exc}") from None
    wc.refuse_unreadable(run)  # a closed run is READ_DENIED, not the Engine's "not a run"
    try:
        doc = load_run(run).modulator_field(device, request)
    except (ModulatorFieldError, ResultsError) as exc:
        raise wc.WorkflowError(exc.code, exc.message) from None
    return doc.model_dump(mode="json", by_alias=True)


def analyze(run, device: str, request: dict | None = None, *, out=None, overwrite: bool = False,
            top: int = TOP_ORDERS) -> dict:
    """Run the engine's modulator analysis of ``device`` on the run ``run`` and summarize it: power basis, the
    incident and delivered power, and per output the focal-plane peak and ring diameter, the strongest orders or the
    collected power. ``out``: also write the engine's analysis document there."""
    document = analysis_document(run, device, request)
    written = None
    if out is not None:
        out = Path(out)
        if out.exists() and not overwrite:
            raise wc.WorkflowError("OUTPUT_EXISTS", f"{out.as_posix()} exists; use --overwrite to replace it")
        wc.write_json(out, document)
        written = {"path": out.as_posix(), "sha256": wc.sha256_file(out)}
    complete = bool((document.get("execution") or {}).get("complete", True))
    return {"schema": ANALYSIS_SCHEMA, "schema_version": SCHEMA_VERSION,
            "status": "COMPLETED" if complete else "INCOMPLETE", "run": Path(run).as_posix(), "device": device,
            "identity": (document.get("identity") or {}).get("physical"), "summary": summarize(document, top),
            "analysis": written}


__all__ = ["ANALYSIS_SCHEMA", "NATIVE_CLASSES", "PLACE_SCHEMA", "START_PATTERNS", "TEST_CATALOG_VERSION",
           "TEST_PRODUCTS", "analysis_document", "analyze", "device_model", "facing_pose", "focal_summary",
           "mirror_directions", "model_scope", "native_parameters", "pattern_recipe", "place", "project_text",
           "quaternion_of", "set_pattern", "stage_pattern", "summarize", "test_catalog", "uniform_pattern", "write_pattern"]
