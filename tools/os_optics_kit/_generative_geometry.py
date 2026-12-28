"""Read spherical generative_optical_design exports and trace a paraxial d-line ray."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
import hashlib
import math
from pathlib import Path
from typing import Any

from .prescription_inputs import read_mapping


@dataclass(frozen=True)
class Surface:
    """Scaled surface. element_index identifies the glass after it, or None for air."""

    radius_mm: Decimal | None
    thickness_mm: Decimal
    semi_diameter_mm: Decimal | None
    element_index: int | None


@dataclass(frozen=True)
class Geometry:
    """Unscaled source and glass rows, then the merged train at the requested scale."""

    source: dict[str, Any]
    source_sha256: str
    elements: tuple[dict[str, Any], ...]
    surfaces: tuple[Surface, ...]
    stop_index: int
    scale: float
    efl_mm: float
    bfl_mm: float
    stop_height_ratio: float


def _number(value, field: str, *, signed: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not math.isfinite(float(value)):
        raise ValueError(f"{field} must be a finite JSON number")
    if not float(value) or (value < 0 and not signed):
        raise ValueError(f"{field} must be {'nonzero' if signed else 'positive'}")
    return value


def _unsupported(row: dict, allowed: set[str], field: str) -> None:
    if extra := row.keys() - allowed:
        raise ValueError(f"{field} contains unsupported fields: {', '.join(sorted(extra))}")


def _header(data: dict) -> None:
    _unsupported(data, {
        "name", "label", "layout", "unit", "units", "focal_length", "f_number", "half_field_deg",
        "back_focus", "back_focus_min", "back_focus_max", "sequence", "clear_semi_diam_mm",
        "headroom", "wave_headroom",
    }, "prescription")
    if any(data.get(key, "mm") != "mm" for key in ("unit", "units")):
        raise ValueError("generative_optical_design requires units of mm")
    for key in ("focal_length", "f_number", "half_field_deg"):
        _number(data.get(key), key)
    if data["half_field_deg"] >= 90:
        raise ValueError("half_field_deg must be less than 90 degrees")
    if "back_focus" in data:
        _number(data["back_focus"], "back_focus")
    for key in ("back_focus_min", "back_focus_max", "headroom", "wave_headroom"):
        value = data.get(key)
        if value is not None and (not isinstance(value, Decimal) or not math.isfinite(float(value)) or value < 0):
            raise ValueError(f"{key} must be a finite nonnegative number or null")
    for key in ("name", "label"):
        if key in data and not isinstance(data[key], str):
            raise ValueError(f"{key} must be a string")


def _gap(row: dict, field: str, last: bool) -> Decimal:
    if not last:
        return _number(row.get("air_after"), f"{field}.air_after")
    if "air_after" in row:
        raise ValueError(f"{field}.air_after is ambiguous on the last row. Omit it for paraxial focus.")
    return Decimal(0)  # Filled after tracing the d line.


def _surfaces(data: dict) -> tuple[list[Surface], int]:
    sequence = data.get("sequence")
    if not isinstance(sequence, list) or len(sequence) < 2 or not all(isinstance(row, dict) for row in sequence):
        raise ValueError("sequence must list at least one lens and one stop as JSON objects")
    if sum(row.get("stop") is True for row in sequence) != 1:
        raise ValueError("sequence must contain exactly one standalone stop with stop=true")
    apertures = data.get("clear_semi_diam_mm")
    if not isinstance(apertures, list) or len(apertures) != len(sequence) - 1:
        raise ValueError("clear_semi_diam_mm requires a [front, back] pair per lens, excluding the stop")

    surfaces: list[Surface] = []
    groups: list[str] = []
    stop_index = -1
    element = 0
    for i, row in enumerate(sequence):
        field = f"sequence[{i}]"
        last = i == len(sequence) - 1
        if row.get("stop") is True:
            _unsupported(row, {"stop", "air_after"}, field)
            stop_index = len(surfaces)
            surfaces.append(Surface(None, _gap(row, field, last), None, None))
            groups.append("|")
            continue

        _unsupported(row, {
            "radius_front", "radius_back", "thickness", "glass", "nd", "nF", "nC", "vd",
            "cemented_to_next", "air_after",
        }, field)
        if not isinstance(row.get("glass"), str) or not row["glass"].strip():
            raise ValueError(f"{field}.glass must name a glass")
        for key in ("nd", "nF", "nC"):
            if _number(row.get(key), f"{field}.{key}") <= 1:
                raise ValueError(f"{field}.{key} must exceed the surrounding index of 1")
        if "vd" in row:
            _number(row["vd"], f"{field}.vd")
        pair = apertures[element]
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(f"clear_semi_diam_mm[{element}] requires a [front, back] pair")
        radii: list[Decimal | None] = []
        for j, key in enumerate(("radius_front", "radius_back")):
            if key not in row:
                raise ValueError(f"{field}.{key} is required. Use null for a plane.")
            radius = None if row[key] is None else _number(row[key], f"{field}.{key}", signed=True)
            clear = _number(pair[j], f"clear_semi_diam_mm[{element}][{j}]")
            if radius is not None and clear > abs(radius):
                raise ValueError(f"clear_semi_diam_mm[{element}][{j}] exceeds the sphere at {field}.{key}")
            radii.append(radius)

        # At a cemented joint the following front face represents the one shared surface.
        # Compare source decimals before converting them to the native trace precision.
        letter = chr(ord("A") + element)
        if i and sequence[i - 1].get("cemented_to_next"):
            if sequence[i - 1]["radius_back"] != row["radius_front"]:
                raise ValueError(f"cemented sequence[{i - 1}].radius_back and {field}.radius_front must agree")
            if apertures[element - 1][1] != pair[0]:
                raise ValueError(f"cemented {field}.radius_front has conflicting clear_semi_diam_mm")
            groups[-1] += letter
        else:
            groups.append(letter)
        thickness = _number(row.get("thickness"), f"{field}.thickness")
        surfaces.append(Surface(radii[0], thickness, pair[0], element))
        cemented = row.get("cemented_to_next", False)
        if not isinstance(cemented, bool):
            raise ValueError(f"{field}.cemented_to_next must be boolean")
        if cemented:
            if last or sequence[i + 1].get("stop") or "air_after" in row:
                raise ValueError(f"{field}.cemented_to_next requires a following lens and no air_after")
        else:
            surfaces.append(Surface(radii[1], _gap(row, field, last), pair[1], None))
        element += 1

    if "layout" in data and (not isinstance(data["layout"], str) or data["layout"].split() != groups):
        raise ValueError(f"layout conflicts with sequence. Expected {' '.join(groups)!r}")
    return surfaces, stop_index


def read_geometry(path: Path, *, scale: float = 1.0) -> Geometry:
    if isinstance(scale, bool) or not math.isfinite(scale) or scale <= 0:
        raise ValueError("scale must be finite and positive")
    raw = path.read_bytes()
    data = read_mapping(raw)
    _header(data)
    surfaces, stop_index = _surfaces(data)
    elements = tuple(row for row in data["sequence"] if not row.get("stop"))

    # Unit-height axial ray from infinity in air. Refraction changes reduced slope n*u,
    # translation changes height. Stop placement does not change the lens power.
    y, nu, n = Decimal(1), Decimal(0), Decimal(1)
    stop_height = Decimal(0)
    for i, face in enumerate(surfaces):
        if i == stop_index:
            stop_height = y
        n_after = Decimal(1) if face.element_index is None else elements[face.element_index]["nd"]
        if face.radius_mm is not None:
            nu -= y * (n_after - n) / face.radius_mm
        n = n_after
        y += face.thickness_mm * nu / n
    if nu >= 0 or y <= 0 or not all(map(math.isfinite, (nu, y, stop_height))):
        raise ValueError("expected a positive d-line EFL and real paraxial focus beyond the final surface")
    efl = -1 / nu
    image_gap = -y / nu
    # BFL is measured from the last lens vertex even when an iris follows it.
    bfl = image_gap + (surfaces[-2].thickness_mm if stop_index == len(surfaces) - 1 else Decimal(0))
    surfaces[-1] = replace(surfaces[-1], thickness_mm=image_gap)

    factor = Decimal(str(scale))

    def scaled(length: Decimal) -> Decimal:
        result = length if factor == 1 else length * factor
        if not math.isfinite(float(result)) or not float(result):
            raise ValueError("scale gives an unrepresentable dimension")
        return result

    train = tuple(Surface(
        None if face.radius_mm is None else scaled(face.radius_mm),
        scaled(face.thickness_mm),
        None if face.semi_diameter_mm is None else scaled(face.semi_diameter_mm),
        face.element_index,
    ) for face in surfaces)
    return Geometry(data, hashlib.sha256(raw).hexdigest(), elements, train, stop_index, scale,
                    float(scaled(efl)), float(scaled(bfl)), float(stop_height))
