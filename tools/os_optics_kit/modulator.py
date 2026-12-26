"""Generic spatial light modulator profiles, drive patterns and their quantization for os-optics MODULATOR devices.

usage:
  os-optics-kit modulator profiles [--mechanism LCOS_PHASE|DMD_BINARY_TILT] [--wavelength-nm W] [--pitch-um P]
                                   [--resolution COLSxROWS]
  os-optics-kit modulator profile NAME [--wavelength-nm W] [--out MODEL.json] [--overwrite]
  os-optics-kit modulator pattern KIND (--profile NAME | --model MODEL.json) --out FILE.npy [options]
  os-optics-kit modulator place PROJECT --instance-id ID (--profile NAME | --model MODEL.json | --sku SKU)
                                [--position X,Y,Z] [--quaternion W,X,Y,Z | --face-beam DX,DY,DZ [--aoi-deg A]
                                [--tilt-axis-deg T]] [--reflectance R] [--pattern KIND [options]] [--out NEW.json]
  os-optics-kit modulator set-pattern PROJECT --instance-id ID --pattern KIND [options] [--out NEW.json]
  os-optics-kit modulator analyze RUN --device ID [--request R.json | --fourier-lens-mm F |
                                  --orders PX,PY [--max-order N|P,Q] | --collection OBS] [--out ANALYSIS.json]

Profiles are vendor-neutral device templates (an LCOS phase modulator or a DMD of a common pixel grid). ``profile``
emits the template as an os-optics ``ModulatorModelV1`` JSON, validated with the installed engine's contract, with
status ``DECLARED`` (the values a Project author states for a device the Project declares) and every response
``data_kind`` ``ASSUMED``; ``assumptions`` lists the values that are generic rather than a product's.

Patterns are generated, never stored: ``pattern`` computes the pixel array for the device's grid, wraps it, optionally
quantizes it to drive levels and writes a NumPy ``.npy`` file (``allow_pickle`` false). Stdout states its SHA-256 and
the ``ModulatorPatternV1`` FILE JSON that binds it to a placed component; ``--png`` also writes a grayscale PNG for a
display upload (generic 8- or 16-bit, no device packing).

Conventions (the engine's ``ModulatorModelV1``): arrays are ``[row][column]``; column ``c`` lies at
``x = (c - (Nx - 1) / 2) * pitch_x``, row ``r`` at ``y = ((Ny - 1) / 2 - r) * pitch_y``, so row 0 is at +Y and
column 0 at -X: pixel (0, 0) is the top-left pixel seen from +Z (the side light arrives from) with +Y up. A pixel
multiplies the reflected field by ``exp(+i phase)``; a phase rising along +X steers the first order toward +X. Gratings
and checkerboards start at pixel (0, 0) (a P-pixel blaze over P levels is the staircase 0, 1, ..., P - 1); the vortex
and lens phases are centred on the array centre (or ``--centre-mm``).

Pattern kinds (LCOS phase unless noted; ``period_px`` counts pixels on the lattice, angles go from +X toward +Y):
  uniform        --value (phase in rad; 0 or 1 on a DMD)
  blaze          --period-px P [--angle-deg A] [--sign 1|-1]: phase = sign 2 pi u / P
  binary-grating --period-px P [--angle-deg A] [--duty D] [--depth-rad PHI]: 1 on the first duty fraction of each
                 period (LCOS phase = PHI, default pi); also on a DMD (``stripes`` is the same kind)
  checkerboard   [--cell-px N] [--depth-rad PHI]: cells of N x N pixels; also on a DMD
  vortex         --charge L [--centre-mm X,Y]: phase = L atan2(y - Y, x - X), +L winds counterclockwise seen from +Z
  lens           --focal-length-mm F --wavelength-nm W [--centre-mm X,Y]: phase = -pi r^2 / (W F), F > 0 focuses
  vortex-blaze   the vortex plus the blaze
where u = c cos(A) - r sin(A) for column c and row r (row indices run along -Y).

Wrapping and quantization: phases are wrapped to [0, 2 pi) (``--wrap none`` keeps them). ``--levels N`` and/or
``--response`` quantize to drive levels: ``--response FILE`` (a LINEAR or TABLE phase response JSON),
``--response model`` (the device's response at ``--wavelength-nm``) or none (LINEAR, 2 pi over N levels at
``--wavelength-nm``). Each pixel gets the level whose phase is nearest modulo 2 pi (any table, monotonic or not;
ties to the lowest level). TABLE amplitude does not affect level selection or the reported phase error.
``--wrap stroke`` instead takes ``round(phase N / stroke) mod N`` of a LINEAR response.
``quantization.error_rad`` states the wrapped error of the shown phase. The file holds levels (``LEVELS``, uint8 up
to 256 levels, else uint16) unless ``--content PHASE_RAD`` asks for the phases of the chosen levels.

Placing (``place``) adds the device the normal way, through engine Project operations checked with the pattern
files: a profile through the engine's native class (``modulator.lcos_phase`` / ``modulator.dmd_tilt``: a declared
model and a ``custom_part`` component), a model file as a declared model, or a catalog product by ``optical_sku``. The
pose is ``--position`` plus ``--quaternion``, or ``--face-beam``: the face turned toward light travelling along that
direction, arriving ``--aoi-deg`` off the normal about the device's in-plane axis at ``--tilt-axis-deg`` from +X (on
the generic DMD, ``--aoi-deg 24 --tilt-axis-deg 45`` sends the on light along the face normal). The pattern options
generate the ``.npy`` beside the output Project and bind it (``FILE`` + SHA-256); ``uniform`` states a ``UNIFORM``
value; without ``--pattern`` the device shows phase 0 / every mirror on. ``place`` and ``set-pattern`` refuse
``--levels`` or a ``--response`` file without ``--pattern`` or beside ``uniform`` (``BAD_ARGUMENT``). The engine reads a ``LEVELS`` file through the
placed model's own response, so ``place`` and ``set-pattern`` refuse a missing calibration wavelength or other level phases
(``RESPONSE_NOT_IN_MODEL``); ``place --profile NAME --response FILE`` states FILE as the placed device's response in
place of the template's. ``set-pattern`` changes the pattern of a
placed device (engine ``set_value``). ``analyze`` runs the engine's ``results modulator`` analysis of a run and
summarizes it: the power basis, incident and delivered power, the focal-plane peak and ring diameter, the strongest
orders or the collected power. ``--max-order`` is one largest order for both axes or ``P,Q`` per axis (columns, rows):
the engine refuses an order table of too many direction bins (``MODULATOR_FIELD_GRID_TOO_LARGE``), so bound each
axis by the orders it needs: orders along an axis of period P are lambda / (P pitch) apart, and 8-column stripes take
``--orders 8,1 --max-order 40,6`` (one bound of 40 is more bins than one evaluation holds: os-optics 0.19.0 refuses it,
an Engine that takes the table one lattice period at a time gives the same orders more slowly).

Exit codes: 0 COMPLETED / EDITED, 2 INCOMPLETE (an analysis a budget stopped), 4 refused (``PROFILE_UNKNOWN``, ``PATTERN_KIND_UNSUPPORTED``, ``PARAMETER_MISSING``,
``RESPONSE_NOT_AT_WAVELENGTH``, ``RESPONSE_NOT_IN_MODEL``, ``OUTPUT_EXISTS``, ``ENGINE_FEATURE_UNAVAILABLE``, ...).

Python: ``profiles(...)``, ``profile(NAME)``, ``generate(KIND, MODEL, **params)``, ``quantize(PHASE, RESPONSE)``,
``npy_bytes(ARRAY)``, ``png_bytes(ARRAY, CONTENT)``, ``pattern(KIND, OUT, ...)``; ``modulator_place.place(...)``,
``set_pattern(...)``, ``analyze(RUN, DEVICE, REQUEST)``, ``facing_pose(...)``.
"""

from __future__ import annotations

import copy
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import struct
from typing import Any
import zlib

from . import workflow_common as wc
from ._engine import require_engine

PROG = "os-optics-kit modulator"
PROFILES_SCHEMA = "os-optics-kit.modulator-profiles"
PROFILE_SCHEMA = "os-optics-kit.modulator-profile"
PATTERN_SCHEMA = "os-optics-kit.modulator-pattern"
SCHEMA_VERSION = 1
EXIT_CODES = {**wc.WORKFLOW_EXIT_CODES, "COMPLETED": 0, "EDITED": 0, "INCOMPLETE": 2}
TWO_PI_TEXT = "6.283185307179586"
TWO_PI = 2.0 * math.pi
PITCH_TOLERANCE = 0.005  # relative: a --pitch-um request matches a profile within 0.5 %
MECHANISMS = ("LCOS_PHASE", "DMD_BINARY_TILT")
CONTENTS = ("PHASE_RAD", "LEVELS", "BINARY")
LCOS_KINDS = ("uniform", "blaze", "binary-grating", "stripes", "checkerboard", "vortex", "lens", "vortex-blaze")
DMD_KINDS = ("uniform", "binary-grating", "stripes", "checkerboard")
KINDS = LCOS_KINDS
CONVENTIONS = ("array [row][column]; row 0 at +Y, column 0 at -X (pixel (0, 0) top-left seen from +Z, +Y up); "
               "a pixel multiplies the reflected field by exp(+i phase); a phase rising along +X steers toward +X")

_GENERIC_SOURCE = "os-optics-kit generic template: a 2 pi calibration over {levels} levels assumed, not measured"


def _linear(wavelength_nm: str, levels: int) -> dict:
    return {"kind": "LINEAR", "wavelength_nm": wavelength_nm, "levels": levels, "stroke_rad": TWO_PI_TEXT,
            "data_kind": "ASSUMED", "source": _GENERIC_SOURCE.format(levels=levels)}


def _lcos(columns: int, rows: int, pitch_mm: str, fill: str, wavelengths: tuple[str, ...], levels: int) -> dict:
    return {"model_kind": "MODULATOR", "model_version": "1", "mechanism": "LCOS_PHASE",
            "pixel_count": [columns, rows], "pitch_mm": [pitch_mm, pitch_mm], "fill_factor": fill,
            "modulated_polarization_angle_deg": "0",
            "phase_responses": [_linear(w, levels) for w in wavelengths], "status": "DECLARED"}


def _dmd(columns: int, rows: int, pitch_mm: str, fill: str) -> dict:
    return {"model_kind": "MODULATOR", "model_version": "1", "mechanism": "DMD_BINARY_TILT",
            "pixel_count": [columns, rows], "pitch_mm": [pitch_mm, pitch_mm], "fill_factor": fill,
            "on_tilt_deg": "12", "off_tilt_deg": "-12", "tilt_axis_angle_deg": "45", "status": "DECLARED"}


_LCOS_ASSUMPTIONS = [
    {"field": "modulated_polarization_angle_deg",
     "note": "0: the modulated linear polarization lies along the long side (+X, the column direction); the "
             "orthogonal component is reflected unmodulated"},
    {"field": "phase_responses",
     "note": "LINEAR 2 pi calibrations (data_kind ASSUMED) at the listed wavelengths; measure the drive-to-phase "
             "table of a real device and state it as a TABLE response"},
    {"field": "reflectance",
     "note": "unstated: every power behind the device is an upper bound until a measured reflectance is stated"},
    {"field": "edge_half_widths_mm", "note": "unstated: the device face is the pixel array"},
]
_DMD_ASSUMPTIONS = [
    {"field": "fill_factor", "note": "0.92: a typical micromirror array fill; state the product's value"},
    {"field": "on_tilt_deg",
     "note": "+12 deg (pattern value 1) and -12 deg (0) about the diagonal at 45 deg from +X toward +Y: the ON normal "
             "leans toward the +X -Y corner, so light arriving 24 deg off the normal from that diagonal leaves along "
             "the array normal; which product corner that is follows from the component pose"},
    {"field": "mirror_reflectance",
     "note": "unstated: every power behind the device is an upper bound until a measured reflectance is stated"},
    {"field": "edge_half_widths_mm", "note": "unstated: the device face is the mirror array"},
]

#: Vendor-neutral device templates: name -> title, model (ModulatorModelV1 JSON), assumptions.
PROFILES: dict[str, dict[str, Any]] = {
    "lcos-phase-1920x1200-8um": {
        "title": "Reflective LCOS phase modulator, 1920 x 1200 pixels, 8 um pitch",
        "model": _lcos(1920, 1200, "0.008", "0.9555", ("450", "532", "808"), 256),
        "assumptions": [
            {"field": "fill_factor",
             "note": "0.9555 = (7.82 / 8)^2: an 8 um pixel with a 0.18 um gap on both axes, as the area fraction"},
            *_LCOS_ASSUMPTIONS],
    },
    "lcos-phase-1920x1080-8um": {
        "title": "Reflective LCOS phase modulator, 1920 x 1080 pixels, 8 um pitch (historical test dimension)",
        "model": _lcos(1920, 1080, "0.008", "0.9555", ("450", "532", "808"), 256),
        "assumptions": [
            {"field": "pixel_count",
             "note": "1920 x 1080 is a historical test dimension of the 8 um class; a 1920 x 1200 panel is "
                     "lcos-phase-1920x1200-8um"},
            {"field": "fill_factor", "note": "0.9555 = (7.82 / 8)^2, as for the 1920 x 1200 template"},
            *_LCOS_ASSUMPTIONS],
    },
    "lcos-phase-3840x2160-3.74um": {
        "title": "Reflective LCOS phase modulator, 4K class 3840 x 2160 pixels, 3.74 um pitch, 10-bit",
        "model": _lcos(3840, 2160, "0.00374", "0.9", ("532", "1064"), 1024),
        "assumptions": [
            {"field": "pixel_count", "note": "3840 x 2160: the 4K class grid; products of this pitch vary"},
            {"field": "fill_factor", "note": "0.9: a typical fill of a small-pitch panel; state the product's value"},
            *_LCOS_ASSUMPTIONS],
    },
    "dmd-1920x1080-7.56um": {
        "title": "Digital micromirror device, 1920 x 1080 mirrors, 7.56 um pitch, +/-12 deg diagonal tilt",
        "model": _dmd(1920, 1080, "0.00756", "0.92"),
        "assumptions": _DMD_ASSUMPTIONS,
    },
    "dmd-1920x1080-10.8um": {
        "title": "Digital micromirror device, 10.8 um class: 1920 x 1080 mirrors, +/-12 deg diagonal tilt",
        "model": _dmd(1920, 1080, "0.0108", "0.92"),
        "assumptions": _DMD_ASSUMPTIONS,
    },
}


# --------------------------------------------------------------------------------------------- engine contract

def _contract():
    """The engine's modulator contract module (``ENGINE_FEATURE_UNAVAILABLE`` when the engine has none)."""
    installed = require_engine()
    name = "os_optics._vendor.shared_contracts.design_catalog.modulator"
    try:
        import importlib

        return importlib.import_module(name)
    except ImportError as exc:
        if exc.name is not None and not name.startswith(exc.name):
            raise
        raise wc.WorkflowError("ENGINE_FEATURE_UNAVAILABLE",
                               "modulator profiles and patterns need an os-optics build with the MODULATOR model",
                               installed=installed) from None


def _invalid(code: str, what: str, exc: Exception) -> wc.WorkflowError:
    errors = getattr(exc, "errors", None)
    problems = [f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg')}" for e in errors()] if errors else [
        str(exc)]
    return wc.WorkflowError(code, f"{what}: {'; '.join(problems[:5])}", problems=problems[:20])


def validate_model(model: dict) -> dict:
    """``model`` validated as a ``ModulatorModelV1`` and dumped as JSON (``MODEL_INVALID`` otherwise)."""
    contract = _contract()
    try:
        parsed = contract.ModulatorModelV1.model_validate(model)
    except ValueError as exc:
        raise _invalid("MODEL_INVALID", "not a valid ModulatorModelV1", exc) from None
    return parsed.model_dump(mode="json", exclude_none=True)


def validate_response(response: dict) -> dict:
    """A LINEAR or TABLE phase response validated with the engine contract (``RESPONSE_INVALID`` otherwise)."""
    contract = _contract()
    kinds = {"LINEAR": contract.LinearPhaseResponseV1, "TABLE": contract.TabulatedPhaseResponseV1}
    kind = response.get("kind") if isinstance(response, dict) else None
    if kind not in kinds:
        raise wc.WorkflowError("RESPONSE_INVALID", "a phase response has kind LINEAR or TABLE")
    try:
        parsed = kinds[kind].model_validate(response)
    except ValueError as exc:
        raise _invalid("RESPONSE_INVALID", f"not a valid {kind} phase response", exc) from None
    return parsed.model_dump(mode="json", exclude_none=True)


def validate_file_pattern(document: dict) -> dict:
    contract = _contract()
    try:
        parsed = contract.FilePatternV1.model_validate(document)
    except ValueError as exc:
        raise _invalid("PATTERN_INVALID", "not a valid FILE modulator pattern", exc) from None
    return parsed.model_dump(mode="json", exclude_none=True)


# --------------------------------------------------------------------------------------------- profiles

def _wavelengths(model: dict) -> list[float]:
    return [float(r["wavelength_nm"]) for r in model.get("phase_responses") or ()]


def response_selection(model: dict, wavelength_nm: float | None) -> dict | None:
    """The response at (``AT``) or nearest (``NEAREST``) to ``wavelength_nm`` of an LCOS model; ``None`` without a
    wavelength or for a DMD (no phase response)."""
    if wavelength_nm is None or model["mechanism"] != "LCOS_PHASE":
        return None
    responses = list(model.get("phase_responses") or ())
    if not responses:
        return {"match": "NONE", "wavelength_nm": None, "offset_nm": None, "response": None}
    best = min(responses, key=lambda r: (abs(float(r["wavelength_nm"]) - wavelength_nm), float(r["wavelength_nm"])))
    offset = float(best["wavelength_nm"]) - wavelength_nm
    return {"match": "AT" if offset == 0 else "NEAREST", "wavelength_nm": float(best["wavelength_nm"]),
            "offset_nm": offset, "response": copy.deepcopy(best)}


def _row(name: str, wavelength_nm: float | None) -> dict:
    entry = PROFILES[name]
    model = entry["model"]
    pitch_um = [float(Decimal(p) * 1000) for p in model["pitch_mm"]]
    columns, rows = model["pixel_count"]
    row = {"name": name, "title": entry["title"], "mechanism": model["mechanism"], "pixel_count": [columns, rows],
           "pitch_um": pitch_um, "fill_factor": float(model["fill_factor"]),
           "active_area_mm": [float(columns * Decimal(model["pitch_mm"][0])),
                              float(rows * Decimal(model["pitch_mm"][1]))]}
    if model["mechanism"] == "LCOS_PHASE":
        row["wavelengths_nm"] = _wavelengths(model)
        row["levels"] = sorted({int(r["levels"]) for r in model["phase_responses"]})
        row["response"] = response_selection(model, wavelength_nm)
    else:
        row["tilt_deg"] = [float(model["on_tilt_deg"]), float(model["off_tilt_deg"])]
        row["tilt_axis_angle_deg"] = float(model["tilt_axis_angle_deg"])
    return row


def _resolution(text: str | None) -> tuple[int, int] | None:
    if text is None:
        return None
    parts = text.lower().replace(" ", "").split("x")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise wc.WorkflowError("BAD_ARGUMENT", f"--resolution is COLUMNSxROWS, for example 1920x1200, not {text!r}")
    return int(parts[0]), int(parts[1])


def profiles(mechanism: str | None = None, wavelength_nm: float | None = None, pitch_um: float | None = None,
             resolution: tuple[int, int] | str | None = None) -> list[dict]:
    """The profiles matching every given filter (pitch within 0.5 %, resolution exactly), in table order. With a
    wavelength, each LCOS row states the response at or nearest to it. Needs no engine."""
    if mechanism is not None and mechanism not in MECHANISMS:
        raise wc.WorkflowError("BAD_ARGUMENT", f"mechanism is one of {', '.join(MECHANISMS)}")
    if isinstance(resolution, str):
        resolution = _resolution(resolution)
    for value, flag in ((wavelength_nm, "--wavelength-nm"), (pitch_um, "--pitch-um")):
        if value is not None and not (math.isfinite(value) and value > 0):
            raise wc.WorkflowError("BAD_ARGUMENT", f"{flag} must be a positive number")
    rows = []
    for name, entry in PROFILES.items():
        model = entry["model"]
        if mechanism is not None and model["mechanism"] != mechanism:
            continue
        if pitch_um is not None and not all(abs(float(p) * 1000 - pitch_um) <= PITCH_TOLERANCE * pitch_um
                                            for p in model["pitch_mm"]):
            continue
        if resolution is not None and tuple(model["pixel_count"]) != tuple(resolution):
            continue
        rows.append(_row(name, wavelength_nm))
    return rows


def profile(name: str, wavelength_nm: float | None = None) -> dict:
    """The named profile: its ``ModulatorModelV1`` JSON validated with the installed engine, its generic assumptions
    and, with a wavelength, the response at or nearest to it."""
    if name not in PROFILES:
        raise wc.WorkflowError("PROFILE_UNKNOWN", f"no profile {name!r}; 'modulator profiles' lists them",
                               known=sorted(PROFILES))
    if wavelength_nm is not None and not (math.isfinite(wavelength_nm) and wavelength_nm > 0):
        raise wc.WorkflowError("BAD_ARGUMENT", "--wavelength-nm must be a positive number")
    entry = PROFILES[name]
    model = validate_model(copy.deepcopy(entry["model"]))
    return {"schema": PROFILE_SCHEMA, "schema_version": SCHEMA_VERSION, "status": "COMPLETED", "name": name,
            "title": entry["title"], "model": model, "assumptions": copy.deepcopy(entry["assumptions"]),
            "response": response_selection(model, wavelength_nm), "conventions": CONVENTIONS}


# --------------------------------------------------------------------------------------------- patterns

def _grid(model: dict):
    """``(u_px, v_px, x_mm, y_mm)``, each ``[row][column]``: ``u_px = c`` and ``v_px = -r`` count pixels along +X and +Y
    from pixel (0, 0) (the lattice of the gratings); ``x_mm``, ``y_mm`` are the pixel centres in the device frame."""
    import numpy as np

    columns, rows = (int(n) for n in model["pixel_count"])
    px, py = (float(p) for p in model["pitch_mm"])
    u_px, v_px = np.meshgrid(np.arange(columns, dtype=np.float64), -np.arange(rows, dtype=np.float64))
    return u_px, v_px, (u_px - (columns - 1) / 2.0) * px, (v_px + (rows - 1) / 2.0) * py


def _need(params: dict, key: str, kind: str) -> Any:
    value = params.get(key)
    if value is None:
        raise wc.WorkflowError("PARAMETER_MISSING", f"pattern {kind} needs {key}", kind=kind, parameter=key)
    return value


def _positive(params: dict, key: str, kind: str) -> float:
    value = float(_need(params, key, kind))
    if not (math.isfinite(value) and value > 0):
        raise wc.WorkflowError("BAD_ARGUMENT", f"{key} of pattern {kind} must be positive", parameter=key)
    return value


def _turn(angle_deg: float) -> tuple[float, float]:
    """``(cos, sin)`` of ``angle_deg``, exact (0 or +-1) on a multiple of 90 deg: cos(pi) and sin(pi) are not, and
    their last-digit residue times a pixel index pushes the exact period boundaries of a binary grating across
    ``mod 1``, so stripes at 180 or 270 deg would drift by a column from row to row."""
    if not math.isfinite(angle_deg):
        raise wc.WorkflowError("BAD_ARGUMENT", "angle_deg is finite")
    quarter, rest = divmod(angle_deg, 90.0)
    if rest == 0.0:
        return ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[int(quarter) % 4]
    angle = math.radians(angle_deg)
    return math.cos(angle), math.sin(angle)


def _lattice(u_px, v_px, params: dict) -> Any:
    cos, sin = _turn(float(params.get("angle_deg") or 0.0))
    return cos * u_px + sin * v_px


def _binary(kind: str, u_px, v_px, params: dict):
    """0/1 array (uint8) of a binary grating or a checkerboard."""
    import numpy as np

    if kind == "checkerboard":
        cell = params.get("cell_px") or 1
        if isinstance(cell, bool) or int(cell) != cell or cell < 1:
            raise wc.WorkflowError("BAD_ARGUMENT", "cell_px of a checkerboard is a positive integer")
        rows, columns = u_px.shape
        r = np.arange(rows)[:, None] // int(cell)
        c = np.arange(columns)[None, :] // int(cell)
        return ((r + c) % 2).astype(np.uint8)
    period = _positive(params, "period_px", kind)
    duty = 0.5 if params.get("duty") is None else float(params["duty"])
    if not 0 < duty < 1:
        raise wc.WorkflowError("BAD_ARGUMENT", "duty of a binary grating lies in (0, 1)")
    fraction = np.mod(_lattice(u_px, v_px, params) / period, 1.0)
    return (fraction < duty).astype(np.uint8)


def _centre(params: dict) -> tuple[float, float]:
    centre = params.get("centre_mm") or (0.0, 0.0)
    if len(centre) != 2 or not all(math.isfinite(float(v)) for v in centre):
        raise wc.WorkflowError("BAD_ARGUMENT", "centre_mm is two finite numbers X,Y")
    return float(centre[0]), float(centre[1])


def _blaze(u_px, v_px, params: dict, kind: str):
    period = _positive(params, "period_px", kind)
    sign = params.get("sign", 1)
    if sign not in (1, -1):
        raise wc.WorkflowError("BAD_ARGUMENT", "sign of a blaze is 1 or -1")
    return sign * TWO_PI * _lattice(u_px, v_px, params) / period


def _vortex(x_mm, y_mm, params: dict, kind: str):
    import numpy as np

    charge = _need(params, "charge", kind)
    if isinstance(charge, bool) or int(charge) != charge:
        raise wc.WorkflowError("BAD_ARGUMENT", "charge of a vortex is an integer")
    cx, cy = _centre(params)
    return int(charge) * np.arctan2(y_mm - cy, x_mm - cx)


def generate(kind: str, model: dict, **params: Any):
    """The unwrapped pattern of ``kind`` on the grid of ``model`` (``ModulatorModelV1`` JSON), shape ``(rows,
    columns)``: phases in rad (float64) on an LCOS, mirror states 0/1 (uint8) on a DMD. ``params`` take the names
    of the CLI options with underscores (``period_px``, ``angle_deg``, ``sign``, ``duty``, ``depth_rad``,
    ``cell_px``, ``charge``, ``centre_mm``, ``focal_length_mm``, ``wavelength_nm``, ``value``)."""
    import numpy as np

    kind = "binary-grating" if kind == "stripes" else kind
    mechanism = model["mechanism"]
    allowed = LCOS_KINDS if mechanism == "LCOS_PHASE" else DMD_KINDS
    if kind not in allowed:
        raise wc.WorkflowError("PATTERN_KIND_UNSUPPORTED", f"a {mechanism} device shows no {kind} pattern",
                               kind=kind, mechanism=mechanism, supported=list(allowed))
    u_px, v_px, x_mm, y_mm = _grid(model)
    if kind == "uniform":
        value = float(params.get("value") or 0.0)
        if mechanism == "DMD_BINARY_TILT":
            if value not in (0.0, 1.0):
                raise wc.WorkflowError("BAD_ARGUMENT", "a uniform DMD pattern shows 0 or 1")
            return np.full(u_px.shape, int(value), dtype=np.uint8)
        if not math.isfinite(value):
            raise wc.WorkflowError("BAD_ARGUMENT", "a uniform phase is finite")
        return np.full(u_px.shape, value, dtype=np.float64)
    if kind in ("binary-grating", "checkerboard"):
        states = _binary(kind, u_px, v_px, params)
        if mechanism == "DMD_BINARY_TILT":
            return states
        depth = math.pi if params.get("depth_rad") is None else float(params["depth_rad"])
        if not math.isfinite(depth):
            raise wc.WorkflowError("BAD_ARGUMENT", "depth_rad is finite")
        return states.astype(np.float64) * depth
    if kind == "blaze":
        return _blaze(u_px, v_px, params, kind)
    if kind == "vortex":
        return _vortex(x_mm, y_mm, params, kind)
    if kind == "vortex-blaze":
        return _vortex(x_mm, y_mm, params, kind) + _blaze(u_px, v_px, params, kind)
    # lens: a converging (F > 0) thin-lens phase in the exp(+i phase) convention
    focal = float(_need(params, "focal_length_mm", kind))
    wavelength_mm = _positive(params, "wavelength_nm", kind) * 1e-6
    if not math.isfinite(focal) or focal == 0:
        raise wc.WorkflowError("BAD_ARGUMENT", "focal_length_mm of a lens is finite and not zero")
    cx, cy = _centre(params)
    return -math.pi * ((x_mm - cx) ** 2 + (y_mm - cy) ** 2) / (wavelength_mm * focal)


def wrap_phase(phase, modulus: float = TWO_PI):
    """``phase`` wrapped to ``[0, modulus)`` (a negative modulus wraps to ``(modulus, 0]``)."""
    import numpy as np

    wrapped = np.mod(phase, modulus)
    # np.mod can return the modulus itself for a tiny negative input: fold it back
    return np.where(wrapped == modulus, 0.0, wrapped)


# --------------------------------------------------------------------------------------------- quantization

def linear_response(levels: int, wavelength_nm: float, stroke_rad: float | str = TWO_PI_TEXT) -> dict:
    """A LINEAR response JSON: ``levels`` levels over ``stroke_rad`` at ``wavelength_nm``, data_kind ASSUMED."""
    if isinstance(levels, bool) or int(levels) != levels or not 2 <= int(levels) <= 65536:
        raise wc.WorkflowError("BAD_ARGUMENT", "levels is an integer from 2 to 65536")
    return {"kind": "LINEAR", "wavelength_nm": str(wavelength_nm), "levels": int(levels),
            "stroke_rad": str(stroke_rad), "data_kind": "ASSUMED",
            "source": _GENERIC_SOURCE.format(levels=int(levels)) if str(stroke_rad) == TWO_PI_TEXT
            else "os-optics-kit generic LINEAR response"}


def level_phases(response: dict):
    """Phase (rad, float64) of every drive level of a LINEAR or TABLE response."""
    import numpy as np

    if response["kind"] == "LINEAR":
        levels = int(response["levels"])
        return float(response["stroke_rad"]) * np.arange(levels, dtype=np.float64) / levels
    return np.array([float(v) for v in response["phase_rad"]], dtype=np.float64)


def wrapped_error(achieved, target):
    """``achieved - target`` wrapped to ``[-pi, pi)``."""
    import numpy as np

    return np.mod(achieved - target + math.pi, TWO_PI) - math.pi


def quantize(phase, response: dict, wrap: str = "2pi"):
    """Drive levels showing ``phase`` (rad) through ``response`` (LINEAR or TABLE JSON). ``wrap="2pi"``: each pixel
    gets the level whose phase is nearest modulo 2 pi (ties to the lowest level); ``wrap="stroke"`` (LINEAR only):
    ``round(phase levels / stroke) mod levels``. TABLE selection uses phase alone, regardless of ``amplitude``.
    Returns ``(levels, shown_phase, error_stats)``."""
    import numpy as np

    table = level_phases(response)
    count = table.size
    target = np.asarray(phase, dtype=np.float64)
    if wrap == "stroke":
        if response["kind"] != "LINEAR":
            raise wc.WorkflowError("WRAP_STROKE_NEEDS_LINEAR", "--wrap stroke quantizes through a LINEAR response")
        stroke = float(response["stroke_rad"])
        index = np.mod(np.rint(target * count / stroke), count).astype(np.int64)
    elif wrap == "2pi":
        q = wrap_phase(table)
        order = np.lexsort((np.arange(count), q))  # by wrapped phase, then level
        qs = q[order]
        first = np.searchsorted(qs, qs, side="left")  # equal phases: the lowest level of the run
        representative = order[first]
        t = wrap_phase(target)
        i = np.searchsorted(qs, t, side="right")
        lo, hi = np.mod(i - 1, count), np.mod(i, count)
        d_lo = np.mod(t - qs[lo], TWO_PI)
        d_hi = np.mod(qs[hi] - t, TWO_PI)
        chosen = np.where(d_hi < d_lo, hi, lo)
        tie = d_hi == d_lo
        chosen = np.where(tie & (representative[hi] < representative[lo]), hi, chosen)
        index = representative[chosen]
    else:
        raise wc.WorkflowError("BAD_ARGUMENT", "wrap is 2pi or stroke for a quantized pattern")
    shown = table[index]
    error = wrapped_error(shown, target)
    stats = {"rms": float(np.sqrt(np.mean(error * error))), "max_abs": float(np.max(np.abs(error))),
             "mean": float(np.mean(error))}
    dtype = np.uint8 if count <= 256 else np.uint16
    return index.astype(dtype), shown, stats


# --------------------------------------------------------------------------------------------- encoding

def _canonical_array(array, content: str):
    import numpy as np

    array = np.asarray(array)
    if content == "PHASE_RAD":
        if not np.all(np.isfinite(array)):
            raise wc.WorkflowError("PATTERN_INVALID", "a PHASE_RAD pattern holds finite phases")
        return np.ascontiguousarray(array, dtype="<f8")
    if content == "BINARY":
        return np.ascontiguousarray(array, dtype="|u1")
    if array.dtype == np.uint8 or (array.dtype != np.uint16 and int(array.max(initial=0)) < 256):
        return np.ascontiguousarray(array, dtype="|u1")
    return np.ascontiguousarray(array, dtype="<u2")


def npy_bytes(array, content: str = "PHASE_RAD") -> bytes:
    """The ``.npy`` bytes (format 1.0, C order, little-endian, no pickle) of a pattern: float64 phases, uint8 0/1
    states, uint8 or uint16 levels. The same array always gives the same bytes and SHA-256."""
    import io

    import numpy as np

    buffer = io.BytesIO()
    np.lib.format.write_array(buffer, _canonical_array(array, content), version=(1, 0), allow_pickle=False)
    return buffer.getvalue()


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def png_gray(array, bits: int) -> bytes:
    """A grayscale PNG (8 or 16 bits) of an integer array ``[row][column]``; row 0 is the image's top row."""
    import numpy as np

    rows, columns = array.shape
    samples = np.ascontiguousarray(array, dtype=">u2" if bits == 16 else "u1")
    raw = b"".join(b"\x00" + samples[r].tobytes() for r in range(rows))
    header = struct.pack(">IIBBBBB", columns, rows, bits, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header) + _png_chunk(b"IDAT", zlib.compress(raw, 9))
            + _png_chunk(b"IEND", b""))


def png_values(array, content: str, bits: int = 8):
    """Gray values of a pattern for a display upload: PHASE_RAD -> ``round(phase / 2 pi * 2^bits) mod 2^bits``
    (2 pi = full scale), LEVELS -> the level itself, BINARY -> 0 or ``2^bits - 1``."""
    import numpy as np

    if bits not in (8, 16):
        raise wc.WorkflowError("BAD_ARGUMENT", "a PNG has 8 or 16 bits")
    full = 1 << bits
    array = np.asarray(array)
    if content == "PHASE_RAD":
        return np.mod(np.rint(wrap_phase(array) / TWO_PI * full), full).astype(np.int64)
    if content == "BINARY":
        return array.astype(np.int64) * (full - 1)
    if array.size and int(array.max()) >= full:
        raise wc.WorkflowError("PNG_BITS_TOO_FEW", f"levels up to {int(array.max())} do not fit a {bits}-bit PNG")
    return array.astype(np.int64)


def png_bytes(array, content: str, bits: int = 8) -> bytes:
    return png_gray(png_values(array, content, bits), bits)


def _write_new(path: Path, data: bytes, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise wc.WorkflowError("OUTPUT_EXISTS", f"{path.as_posix()} exists; use --overwrite to replace it",
                               out=path.as_posix())
    with wc.atomic_output(path) as temporary:
        temporary.write_bytes(data)


def _statistics(array, content: str) -> dict:
    import numpy as np

    if content == "BINARY":
        return {"on_fraction": float(np.mean(array))}
    return {"min": float(np.min(array)), "max": float(np.max(array)), "mean": float(np.mean(array))}


# --------------------------------------------------------------------------------------------- pattern command

def _load_model(profile_name: str | None, model: dict | str | Path | None) -> tuple[dict, dict]:
    if (profile_name is None) == (model is None):
        raise wc.WorkflowError("BAD_ARGUMENT", "give the device as exactly one of --profile NAME or --model FILE")
    if profile_name is not None:
        return profile(profile_name)["model"], {"profile": profile_name, "model_file": None}
    source = None
    if isinstance(model, (str, Path)):
        source = Path(model).as_posix()
        try:
            model = wc.read_json(model)
        except (OSError, ValueError) as exc:
            raise wc.WorkflowError("MODEL_UNREADABLE", f"cannot read {source}: {exc}") from None
    if isinstance(model, dict) and isinstance(model.get("model"), dict) and "model_kind" not in model:
        model = model["model"]  # the stdout document of 'modulator profile'
    if not isinstance(model, dict):
        raise wc.WorkflowError("MODEL_INVALID", "the device model is a ModulatorModelV1 JSON object")
    return validate_model(model), {"profile": None, "model_file": source}


def _response_for(model: dict, response: dict | str | Path | None, levels: int | None,
                  wavelength_nm: float | None) -> dict:
    if response is None:
        if levels is None:
            raise wc.WorkflowError("BAD_ARGUMENT", "quantization needs --levels or --response")
        if wavelength_nm is None:
            raise wc.WorkflowError("PARAMETER_MISSING", "a generated LINEAR response needs --wavelength-nm",
                                   parameter="wavelength_nm")
        chosen = validate_response(linear_response(levels, wavelength_nm))
    elif response == "model":
        if wavelength_nm is None:
            raise wc.WorkflowError("PARAMETER_MISSING", "--response model needs --wavelength-nm",
                                   parameter="wavelength_nm")
        selection = response_selection(model, wavelength_nm)
        if selection is None or selection["match"] != "AT":
            raise wc.WorkflowError("RESPONSE_NOT_AT_WAVELENGTH",
                                   f"the device states no phase response at {wavelength_nm} nm",
                                   available_nm=_wavelengths(model))
        chosen = validate_response(selection["response"])
    else:
        if isinstance(response, (str, Path)):
            try:
                response = wc.read_json(response)
            except (OSError, ValueError) as exc:
                raise wc.WorkflowError("RESPONSE_UNREADABLE", f"cannot read the response: {exc}") from None
        chosen = validate_response(response)  # type: ignore[arg-type]
        if wavelength_nm is not None and float(chosen["wavelength_nm"]) != float(wavelength_nm):
            raise wc.WorkflowError("RESPONSE_WAVELENGTH_MISMATCH",
                                   f"the response is at {chosen['wavelength_nm']} nm, not {wavelength_nm} nm")
    count = int(chosen["levels"]) if chosen["kind"] == "LINEAR" else len(chosen["phase_rad"])
    if levels is not None and levels != count:
        raise wc.WorkflowError("LEVELS_MISMATCH", f"--levels {levels} differs from the response's {count} levels")
    return chosen


def _in_model(model: dict, response: dict) -> bool:
    for stated in model.get("phase_responses") or ():
        if float(stated["wavelength_nm"]) == float(response["wavelength_nm"]):
            return validate_response(stated) == response
    return False


def pattern(kind: str, out: str | Path, *, profile_name: str | None = None, model: dict | str | Path | None = None,
            params: dict | None = None, levels: int | None = None, response: dict | str | Path | None = None,
            wrap: str | None = None, content: str | None = None, png: str | Path | None = None, png_bits: int = 8,
            overwrite: bool = False) -> dict:
    """Generate, wrap, optionally quantize and write one pattern (``out``: a ``.npy`` path); returns the stdout
    document with the file's SHA-256 and the ``ModulatorPatternV1`` FILE JSON."""
    params = dict(params or {})
    out = Path(out)
    device, origin = _load_model(profile_name, model)
    contract = _contract()
    mechanism = device["mechanism"]
    quantized = levels is not None or response is not None
    if mechanism == "DMD_BINARY_TILT":
        if quantized or (content not in (None, "BINARY")) or wrap not in (None, "none"):
            raise wc.WorkflowError("BAD_ARGUMENT", "a DMD pattern is binary: no --levels, --response, --wrap or "
                                   "--content other than BINARY")
        content = "BINARY"
    elif content == "BINARY":
        raise wc.WorkflowError("BAD_ARGUMENT", "an LCOS pattern holds PHASE_RAD or LEVELS")
    elif content == "LEVELS" and not quantized:
        raise wc.WorkflowError("BAD_ARGUMENT", "a LEVELS pattern needs --levels or --response")
    if content is not None and content not in contract.PATTERN_CONTENTS_BY_MECHANISM[mechanism]:
        raise wc.WorkflowError("PATTERN_CONTENT_UNSUPPORTED", f"a {mechanism} device shows no {content} pattern")
    # check the file name before any work: the engine binds it as a bare .npy name
    file_pattern = {"kind": "FILE", "content": content or ("LEVELS" if quantized else "PHASE_RAD"),
                    "file_name": out.name, "sha256": "0" * 64}
    validate_file_pattern(file_pattern)
    for path in (out, Path(png) if png is not None else None):
        if path is not None and path.exists() and not overwrite:
            raise wc.WorkflowError("OUTPUT_EXISTS", f"{path.as_posix()} exists; use --overwrite to replace it",
                                   out=path.as_posix())
    if png is not None and Path(png).resolve() == out.resolve():
        raise wc.WorkflowError("BAD_ARGUMENT", "--png and --out name the same file")

    raw = generate(kind, device, **params)
    quantization = None
    if mechanism == "DMD_BINARY_TILT":
        array = raw
        wrap_used = "none"
    elif quantized:
        wrap_used = wrap or "2pi"
        if wrap_used not in ("2pi", "stroke"):
            raise wc.WorkflowError("BAD_ARGUMENT", "a quantized pattern wraps by 2pi or stroke")
        chosen = _response_for(device, response, levels, params.get("wavelength_nm"))
        indices, shown, error = quantize(raw, chosen, wrap_used)
        content = content or "LEVELS"
        array = indices if content == "LEVELS" else shown
        quantization = {"levels": int(level_phases(chosen).size), "response": chosen, "wrap": wrap_used,
                        "error_rad": error, "levels_used": [int(indices.min()), int(indices.max())],
                        "response_in_model": _in_model(device, chosen)}
    else:
        wrap_used = wrap or "2pi"
        if wrap_used not in ("2pi", "none"):
            raise wc.WorkflowError("BAD_ARGUMENT", "an unquantized phase pattern wraps by 2pi or none")
        content = "PHASE_RAD"
        array = wrap_phase(raw) if wrap_used == "2pi" else raw

    assert content is not None  # set by every branch above
    data = npy_bytes(array, content)
    digest = hashlib.sha256(data).hexdigest()
    _write_new(out, data, overwrite)
    file_pattern = validate_file_pattern({"kind": "FILE", "content": content, "file_name": out.name,
                                          "sha256": digest})
    png_record = None
    if png is not None:
        png_path = Path(png)
        png_data = png_bytes(array, content, png_bits)
        _write_new(png_path, png_data, overwrite)
        png_record = {"path": png_path.as_posix(), "bits": png_bits, "sha256": hashlib.sha256(png_data).hexdigest(),
                      "mapping": {"PHASE_RAD": "round(phase / 2 pi * 2^bits) mod 2^bits",
                                  "LEVELS": "gray = level", "BINARY": "0 or 2^bits - 1"}[content],
                      "orientation": "PNG row 0 = pattern row 0 (top, +Y), seen from +Z"}
    import numpy as np

    canonical = np.load(out, allow_pickle=False)
    return {
        "schema": PATTERN_SCHEMA, "schema_version": SCHEMA_VERSION, "status": "COMPLETED",
        "device": {**origin, "mechanism": mechanism, "pixel_count": list(device["pixel_count"]),
                   "pitch_mm": list(device["pitch_mm"])},
        "pattern": {"kind": "binary-grating" if kind == "stripes" else kind,
                    "parameters": {k: v for k, v in sorted(params.items()) if v is not None}, "wrap": wrap_used},
        "content": content,
        "file": {"path": out.as_posix(), "sha256": digest, "bytes": len(data), "dtype": canonical.dtype.str,
                 "shape": list(canonical.shape)},
        "modulator_pattern": file_pattern,
        "quantization": quantization,
        "statistics": _statistics(canonical, content),
        "png": png_record,
        "conventions": CONVENTIONS,
    }


# --------------------------------------------------------------------------------------------- CLI

def _pair(text: str) -> tuple[float, float]:
    parts = text.split(",")
    try:
        if len(parts) == 2:
            return float(parts[0]), float(parts[1])
    except ValueError:
        pass
    raise ValueError(f"expected X,Y, got {text!r}")


TOP_ORDERS_DEFAULT = 10


def _numbers(text: str, count: int, cast=float) -> tuple:
    parts = text.split(",")
    try:
        if len(parts) == count:
            values = tuple(cast(p) for p in parts)
            if all(math.isfinite(v) for v in values):
                return values
    except ValueError:
        pass
    raise ValueError(f"expected {count} comma-separated numbers, got {text!r}")


def _triple(text: str) -> tuple:
    return _numbers(text, 3)


def _quad(text: str) -> tuple:
    return _numbers(text, 4)


def _pair_int(text: str) -> tuple:
    return _numbers(text, 2, int)


def _max_order(text: str) -> int | list[int]:
    """``--max-order``: ``N`` (the same largest order along both axes) or ``P,Q`` (columns, rows), as the engine's
    ``ORDERS`` request takes ``max_order`` (one value or ``[p, q]``; the engine bounds it)."""
    import argparse

    parts = text.split(",")
    try:
        values = [int(part.strip()) for part in parts]
    except ValueError:
        values = []
    if len(parts) not in (1, 2) or len(values) != len(parts) or min(values, default=-1) < 0:
        raise argparse.ArgumentTypeError(f"expected N or P,Q (non-negative integers: the largest |p| and |q|), "
                                         f"got {text!r}")
    return values[0] if len(values) == 1 else values


def _pattern_options(parser) -> None:
    """The pattern options shared by ``pattern``, ``place`` and ``set-pattern``."""
    parser.add_argument("--value", type=float, help="uniform: phase in rad (LCOS) or 0/1 (DMD)")
    parser.add_argument("--period-px", type=float, help="grating period in pixels")
    parser.add_argument("--angle-deg", type=float, help="grating direction from +X toward +Y (default 0)")
    parser.add_argument("--sign", type=int, choices=(1, -1), help="blaze direction (default 1: rising along the angle)")
    parser.add_argument("--duty", type=float, help="binary grating: fraction of the period at 1 (default 0.5)")
    parser.add_argument("--depth-rad", type=float, help="LCOS binary grating / checkerboard phase of 1 (default pi)")
    parser.add_argument("--cell-px", type=int, help="checkerboard cell in pixels (default 1)")
    parser.add_argument("--charge", type=int, help="vortex topological charge")
    parser.add_argument("--centre-mm", type=_pair, help="vortex / lens centre X,Y in mm (default 0,0)")
    parser.add_argument("--focal-length-mm", type=float, help="lens focal length (> 0 focuses)")
    parser.add_argument("--wavelength-nm", type=float, help="lens design wavelength; response wavelength")
    parser.add_argument("--levels", type=int, help="quantize to N drive levels")
    parser.add_argument("--response", help="LINEAR/TABLE response JSON file, or 'model' (the device's response). "
                        "TABLE quantization selects levels by phase alone, regardless of amplitude. "
                        "With place --profile, the file is the placed device's response")
    parser.add_argument("--wrap", choices=("2pi", "stroke", "none"), help="phase wrap (default 2pi)")
    parser.add_argument("--content", choices=CONTENTS, help="file content (default LEVELS when quantized)")


def _placement_pattern(parser) -> None:
    parser.add_argument("--pattern", choices=sorted(set(LCOS_KINDS)),
                        help="the pattern kind shown (default: uniform phase 0 / all mirrors on)")
    parser.add_argument("--pattern-file", help="the .npy file name beside the Project (default ID-KIND.npy)")
    parser.add_argument("--out", type=Path, help="write the edited Project here (default: edit PROJECT in place)")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing --out or pattern file")
    _pattern_options(parser)


def _recipe_of(args) -> dict | None:
    from . import modulator_place as mp

    if args.pattern is None:
        if args.levels is not None or args.response is not None:
            raise wc.WorkflowError(
                "BAD_ARGUMENT",
                "--levels and --response quantize a pattern, and none is named (--pattern KIND): they would be "
                "discarded; nothing was written. Name the pattern: for a measured table, 'modulator place BASE.json "
                "--instance-id ID --profile NAME --pattern KIND ... --response TABLE.json --wavelength-nm W --out "
                "NEW.json' (KIND such as vortex or blaze, with its options); to quantize through the placed model's "
                "own response, '--pattern KIND ... --response model --wavelength-nm W'. A DMD takes neither option.")
        return None
    params = {name: getattr(args, name) for name in PATTERN_PARAMETERS
              if name != "value" and getattr(args, name) is not None}
    if params.get("centre_mm") is not None:
        params["centre_mm"] = list(params["centre_mm"])
    return mp.pattern_recipe("binary-grating" if args.pattern == "stripes" else args.pattern, value=args.value,
                             params=params, levels=args.levels, response=args.response, wrap=args.wrap,
                             content=args.content, file_name=args.pattern_file)


def _analysis_request(args) -> dict | None:
    if args.request is not None:
        try:
            return wc.read_json(args.request)
        except (OSError, ValueError) as exc:
            raise wc.WorkflowError("REQUEST_UNREADABLE", f"cannot read the request: {exc}") from None
    if args.fourier_lens_mm is not None:
        output = {"kind": "FOURIER_LENS", "focal_length_mm": args.fourier_lens_mm,
                  "half_extent_mm": args.half_extent_mm, "samples": args.samples}
    elif args.orders is not None:
        output = {"kind": "ORDERS", "period_px": list(args.orders), "max_order": args.max_order}
    elif args.collection is not None:
        output = {"kind": "COLLECTION", "observation_id": args.collection}
    else:
        return None if args.wavelength_nm is None else {"wavelength_nm": args.wavelength_nm,
                                                        "output": {"kind": "DEVICE_PLANE"}}
    request: dict = {"output": output}
    if args.wavelength_nm is not None:
        request["wavelength_nm"] = args.wavelength_nm
    return request


def build_parser():
    import argparse

    parser = wc.ArgumentParser(prog=PROG, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("profiles", help="list the generic device profiles (no engine needed)")
    listing.add_argument("--mechanism", choices=MECHANISMS)
    listing.add_argument("--wavelength-nm", type=float, help="state each LCOS profile's response at or nearest to it")
    listing.add_argument("--pitch-um", type=float, help="pixel pitch to match within 0.5 %%")
    listing.add_argument("--resolution", help="COLUMNSxROWS, for example 1920x1200")
    one = commands.add_parser("profile", help="one profile as a validated ModulatorModelV1 JSON")
    one.add_argument("name")
    one.add_argument("--wavelength-nm", type=float, help="state the response at or nearest to it")
    one.add_argument("--out", type=Path, help="also write the model JSON to this file")
    one.add_argument("--overwrite", action="store_true", help="replace an existing --out file")
    make = commands.add_parser("pattern", help="generate a pattern .npy for a device")
    make.add_argument("kind", choices=sorted(set(LCOS_KINDS)))
    device = make.add_mutually_exclusive_group(required=True)
    device.add_argument("--profile", help="profile name")
    device.add_argument("--model", type=Path, help="ModulatorModelV1 JSON (or the stdout of 'modulator profile')")
    make.add_argument("--out", type=Path, required=True, help="the .npy file to write (a bare .npy file name)")
    make.add_argument("--overwrite", action="store_true", help="replace existing --out / --png files")
    _pattern_options(make)
    make.add_argument("--png", type=Path, help="also write a grayscale PNG for a display upload")
    make.add_argument("--png-bits", type=int, choices=(8, 16), default=8, help="PNG bit depth (default 8)")

    place = commands.add_parser("place", help="add a modulator component to a Project, with the pattern it shows")
    place.add_argument("project", type=Path, help="the Project JSON to edit")
    place.add_argument("--instance-id", required=True, help="the new component's id")
    source = place.add_mutually_exclusive_group(required=True)
    source.add_argument("--profile", help="a kit profile, built with the engine's native class")
    source.add_argument("--model", type=Path, help="a ModulatorModelV1 JSON, added as a declared model")
    source.add_argument("--sku", help="a catalog product (optical_sku)")
    place.add_argument("--catalog-version", help="pin the product's catalog release (--sku)")
    place.add_argument("--catalog", type=Path, help="a catalog file to resolve --sku with (default: the active one)")
    place.add_argument("--model-id", help="declared model id (default: lcos or dmd)")
    place.add_argument("--display-name", help="declared model display name")
    place.add_argument("--reflectance", type=float,
                       help="state the LCOS reflectance / DMD mirror reflectance (profile or model)")
    place.add_argument("--position", type=_triple, default=(0.0, 0.0, 0.0), help="X,Y,Z in mm (default 0,0,0)")
    orientation = place.add_mutually_exclusive_group()
    orientation.add_argument("--quaternion", type=_quad, help="W,X,Y,Z orientation")
    orientation.add_argument("--face-beam", type=_triple, help="DX,DY,DZ: turn the face toward light travelling "
                             "along this direction")
    place.add_argument("--aoi-deg", type=float, default=0.0, help="with --face-beam: angle of incidence")
    place.add_argument("--tilt-axis-deg", type=float, default=0.0,
                       help="with --face-beam: in-plane axis of the AOI turn from +X (0 X, 90 Y, 45 diagonal)")
    _placement_pattern(place)

    change = commands.add_parser("set-pattern", help="change the pattern a placed modulator shows")
    change.add_argument("project", type=Path, help="the Project JSON to edit")
    change.add_argument("--instance-id", required=True, help="the modulator component's id")
    change.add_argument("--catalog", type=Path, help="a catalog file for a catalog component's model")
    _placement_pattern(change)

    analysis = commands.add_parser("analyze", help="summarize the engine's modulator field analysis of a run")
    analysis.add_argument("run", type=Path, help="a run directory")
    analysis.add_argument("--device", required=True, help="the modulator's component id")
    what = analysis.add_mutually_exclusive_group()
    what.add_argument("--request", type=Path, help="a modulator-field-request JSON")
    what.add_argument("--fourier-lens-mm", type=float, help="FOURIER_LENS: focal length of the ideal lens")
    what.add_argument("--orders", type=_pair_int, help="ORDERS: pattern period PX,PY in pixels")
    what.add_argument("--collection", help="COLLECTION: an observation id of the run")
    analysis.add_argument("--half-extent-mm", type=float, default=0.5, help="FOURIER_LENS half width (default 0.5)")
    analysis.add_argument("--samples", type=int, default=201, help="FOURIER_LENS points per axis (default 201)")
    analysis.add_argument("--max-order", type=_max_order, default=3,
                          help="ORDERS largest |p| and |q|: N, or P,Q per axis (default 3)")
    analysis.add_argument("--wavelength-nm", type=float, help="the wavelength analysed (default: the only one)")
    analysis.add_argument("--top", type=int, default=TOP_ORDERS_DEFAULT, help="orders listed (default 10)")
    analysis.add_argument("--out", type=Path, help="also write the engine's analysis document here")
    analysis.add_argument("--overwrite", action="store_true", help="replace an existing --out file")
    return parser


PATTERN_PARAMETERS = ("value", "period_px", "angle_deg", "sign", "duty", "depth_rad", "cell_px", "charge",
                      "centre_mm", "focal_length_mm", "wavelength_nm")


def _edit_command(args) -> dict:
    from . import modulator_place as mp

    if args.command == "analyze":
        return mp.analyze(args.run, args.device, _analysis_request(args), out=args.out, overwrite=args.overwrite,
                          top=args.top)
    recipe = _recipe_of(args)
    if args.command == "set-pattern":
        return mp.set_pattern(args.project, args.instance_id, recipe, out=args.out, catalog=args.catalog,
                              overwrite=args.overwrite)
    if args.face_beam is None and (args.aoi_deg or args.tilt_axis_deg):
        raise wc.WorkflowError("BAD_ARGUMENT", "--aoi-deg and --tilt-axis-deg turn a --face-beam orientation")
    return mp.place(args.project, args.instance_id, profile=args.profile, model=args.model, sku=args.sku,
                    catalog_version=args.catalog_version, catalog=args.catalog, model_id=args.model_id,
                    display_name=args.display_name, reflectance=args.reflectance, position_mm=args.position,
                    quaternion_wxyz=args.quaternion, face_beam=args.face_beam, aoi_deg=args.aoi_deg,
                    tilt_axis_deg=args.tilt_axis_deg, pattern=recipe, out=args.out, overwrite=args.overwrite)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()

    def workflow():
        try:
            args = parser.parse_args(argv)
        except ValueError as exc:
            raise wc.WorkflowError("BAD_ARGUMENT", str(exc)) from None
        wc.refuse_directory(getattr(args, "out", None))
        if args.command == "profiles":
            rows = profiles(args.mechanism, args.wavelength_nm, args.pitch_um, args.resolution)
            return {"schema": PROFILES_SCHEMA, "schema_version": SCHEMA_VERSION, "status": "COMPLETED",
                    "filters": {"mechanism": args.mechanism, "wavelength_nm": args.wavelength_nm,
                                "pitch_um": args.pitch_um, "resolution": args.resolution},
                    "count": len(rows), "profiles": rows}
        if args.command == "profile":
            document = profile(args.name, args.wavelength_nm)
            if args.out is not None:
                text = json.dumps(document["model"], indent=2, sort_keys=True, ensure_ascii=True) + "\n"
                _write_new(args.out, text.encode("utf-8"), args.overwrite)
                document["out"] = args.out.as_posix()
            return document
        if args.command in ("place", "set-pattern", "analyze"):
            return _edit_command(args)
        params = {name: getattr(args, name) for name in PATTERN_PARAMETERS if getattr(args, name) is not None}
        return pattern(args.kind, args.out, profile_name=args.profile, model=args.model, params=params,
                       levels=args.levels, response=args.response, wrap=args.wrap, content=args.content,
                       png=args.png, png_bits=args.png_bits, overwrite=args.overwrite)

    return wc.emit(lambda: wc.refuse_denied_output(workflow), EXIT_CODES)


__all__ = ["CONVENTIONS", "EXIT_CODES", "KINDS", "PROFILES", "generate", "level_phases", "linear_response", "main",
           "npy_bytes", "pattern", "png_bytes", "png_gray", "png_values", "profile", "profiles", "quantize",
           "response_selection", "validate_file_pattern", "validate_model", "validate_response", "wrap_phase",
           "wrapped_error"]
