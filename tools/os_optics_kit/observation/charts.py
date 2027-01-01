"""Finite-source test charts from already selected, wavelength-weighted crossings of one receiver.

The pattern attenuates the *launch*, while the detector bins the *arrival*. A separate reference
map labels detector areas. No tracing, image registration, path inference or pupil selection here.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable
from dataclasses import dataclass

from .._path_records import index, number, text, vector
from ..geometry3d import cross, dot, norm, scale, sub, unit

_LAYERS = ("main", "ghost", "background", "unassigned")
_FIELDS = ("baseline", "composite", *_LAYERS)
_UNIFORM = ("white", "black")
_LINES = ("vertical", "horizontal")
_PERIODIC = (*_LINES, "grid", "dots", "checkerboard")
_PATTERNS = (*_UNIFORM, *_PERIODIC, "split", "mask")
_OPTIONS = {
    "pattern", "pitch_mm", "duty", "offset_mm", "mask", "dark_fraction",
    "source", "image", "board", "image_to_source", "center_uv_mm", "size_mm", "shape",
    "layers", "maps", "contrast", "black_rows", "black_power_W", "black_floor_W",
}
_Mask = Callable[[float, float], bool | None]


def _power(value: object) -> float:
    power = number(value)
    if power < 0.0:
        raise ValueError("power_W must be nonnegative")
    return power


def _size(value: object) -> tuple[float, float]:
    width, height = vector(value, 2)
    if min(width, height) <= 0:
        raise ValueError("size_mm requires positive width and height")
    return width, height


def _frame(options: dict, name: str) -> dict:
    frame = options.get(name, {})
    if not isinstance(frame, dict):
        raise ValueError(f"{name} must be a frame")
    return frame


def _axes(frame: dict, name: str) -> tuple[list[float], list[float], list[float]]:
    if not {"center_mm", "u", "v"} <= frame.keys():
        raise ValueError(f"{name} requires center_mm and unit axes u, v")
    u, v = vector(frame["u"]), vector(frame["v"])
    if max(abs(norm(u) - 1), abs(norm(v) - 1), abs(dot(u, v))) > 1e-9:
        raise ValueError(f"{name} axes must be orthonormal")
    return vector(frame["center_mm"]), u, v


@dataclass(frozen=True)
class _Window:
    rows: int
    cols: int
    left: float
    bottom: float
    right: float
    top: float
    du: float
    dv: float

    @classmethod
    def from_options(cls, options: dict, image: dict) -> _Window:
        shape = options.get("shape", [32, 32])
        if not isinstance(shape, (list, tuple)) or len(shape) != 2 or not all(index(n) for n in shape):
            raise ValueError("shape requires positive integer rows and columns")
        rows, cols = shape
        u, v = vector(options.get("center_uv_mm", [0, 0]), 2)
        if "size_mm" not in options and "size_mm" not in image:
            raise ValueError("set size_mm or image.size_mm to define the finite detector window")
        width, height = _size(options.get("size_mm", image.get("size_mm")))
        left, right, bottom, top = u - width / 2, u + width / 2, v - height / 2, v + height / 2
        du, dv = width / cols, height / rows
        if not (left < right and bottom < top and 0 < du * dv < math.inf):
            raise ValueError("detector window or pixel area is outside numerical precision")
        return cls(rows, cols, number(left), number(bottom), number(right), number(top), du, dv)

    def bin(self, row: dict) -> int | None:
        u, v = number(row.get("u_mm")), number(row.get("v_mm"))
        if not self.left <= u <= self.right or not self.bottom <= v <= self.top:
            return None
        col = min(self.cols - 1, int((u - self.left) / self.du))
        y = min(self.rows - 1, int((v - self.bottom) / self.dv))
        return (self.rows - 1 - y) * self.cols + col

    def center(self, i: int) -> tuple[float, float]:
        y, x = divmod(i, self.cols)
        return self.left + (x + 0.5) * self.du, self.top - (y + 0.5) * self.dv


def _pattern(options: dict, source: dict) -> tuple[dict, _Mask]:
    name = options.get("pattern", "white")
    if name not in _PATTERNS:
        raise ValueError(f"pattern must be one of {_PATTERNS}")
    dark = number(options.get("dark_fraction", 0))
    if not 0 <= dark <= 1:
        raise ValueError("dark_fraction must be between 0 and 1")
    spec = {"pattern": name, "dark_fraction": dark, "model": "virtual attenuation of traced baseline"}
    if name in _UNIFORM:
        return spec, lambda u, v: name == "white"
    size = _size(source["size_mm"]) if "size_mm" in source else None
    x0, y0 = vector(options.get("offset_mm", [0, 0]), 2)
    spec.update(offset_mm=[x0, y0], source_size_mm=list(size) if size else None)
    # A rigid transform and projection back onto the emitter can land a few ULPs either
    # side of an exact chart edge. Resolve those ties in the source frame, in mm.
    center = vector(source.get("center_mm", [0, 0, 0]))
    extent = max(abs(x) for x in (*center, *(size or ())))
    source_eps = 16 * math.ulp(extent)
    extent = max(extent, abs(x0), abs(y0))
    if name == "mask":
        mask = options.get("mask")
        if not size:
            raise ValueError("a bitmap mask needs source.size_mm")
        if (not isinstance(mask, list) or not mask
                or any(not isinstance(row, list) or not row or len(row) != len(mask[0])
                       or any(value not in (0, 1) for value in row) for row in mask)):
            raise ValueError("mask requires rectangular rows of zeros and ones")
        spec["mask"] = [[int(val) for val in row] for row in mask]
    elif name in _PERIODIC:
        if "pitch_mm" not in options:
            raise ValueError(f"{name} needs a source pitch_mm")
        pitch = number(options.get("pitch_mm"))
        if pitch <= 0:
            raise ValueError("pitch_mm must be a positive source period")
        duty = 0.5 if name == "checkerboard" else number(options.get("duty", 0.5))
        if not 0 < duty < 1:
            raise ValueError("duty must be strictly between zero and one")
        spec.update(pitch_mm=pitch, duty=duty)
        extent = max(extent, pitch)

    eps = 16 * math.ulp(extent)
    spec.update(edge_roundoff_mm=eps, source_roundoff_mm=source_eps)

    def phase(coord: float) -> float:
        residue = coord % pitch
        if min(residue, pitch - residue) <= eps:
            return 0.0
        if abs(residue - duty * pitch) <= eps:
            return duty
        return residue / pitch

    def cell(coord: float, length: float, count: int) -> int:
        position = (coord / length + 0.5) * count
        nearest = round(position)
        if abs(position - nearest) <= eps * count / length:
            return min(count - 1, max(0, nearest))
        return min(count - 1, max(0, int(position)))

    def is_bright(u: float, v: float) -> bool | None:
        if size and (abs(u) > size[0] / 2 + source_eps or abs(v) > size[1] / 2 + source_eps):
            return None
        x, y = u - x0, v - y0
        if name == "mask" and size:
            bitmap = spec["mask"]
            # Outside a translated bitmap the finite source is dark.
            if abs(x) > size[0] / 2 + eps or abs(y) > size[1] / 2 + eps:
                return False
            iy = cell(y, size[1], len(bitmap))
            ix = cell(x, size[0], len(bitmap[0]))
            return bool(bitmap[-1 - iy][ix])
        if name == "split":
            return x >= -eps
        a, b = phase(x), phase(y)
        if name == "checkerboard":
            return (a < 0.5) == (b < 0.5)
        if name == "dots":
            return math.hypot(min(a, 1 - a), min(b, 1 - b)) <= duty / 2 + eps / pitch
        return (a < duty and name != "horizontal") or (b < duty and name != "vertical")

    return spec, is_bright


def _mapping(options: dict, source_axes: tuple, image: dict, window: _Window) -> dict:
    """Return an affine receiver -> source reference, independent of where light actually arrived."""
    if "image_to_source" in options:
        matrix = options["image_to_source"]
        if not isinstance(matrix, (list, tuple)) or len(matrix) != 2:
            raise ValueError("image_to_source must be a 2x3 affine map")
        return {"method": "affine", "image_to_source": [vector(row) for row in matrix]}
    if "board" not in options:
        return {"method": "assumed_same_uv", "image_to_source": [[1, 0, 0], [0, 1, 0]]}
    board = _frame(options, "board")
    q, n = vector(board.get("center_mm")), unit(vector(board.get("normal")))
    center, u, v = _axes(image, "image")
    origin, x, y = source_axes

    def reflect(direction):
        return sub(direction, scale(n, 2 * dot(direction, n)))

    ru, rv = reflect(u), reflect(v)
    residual = sub(reflect(sub(center, q)), sub(origin, q))
    matrix = [[number(dot(axis, col)) for col in (ru, rv, residual)] for axis in (x, y, cross(x, y))]
    a, b, c = matrix.pop()
    error = max(abs(a * i + b * j + c) for i in (window.left, window.right) for j in (window.bottom, window.top))
    return {"method": "mirror_then_project_to_source", "image_to_source": matrix,
            "max_plane_mismatch_mm": number(error)}


def _layers(value: dict) -> dict[str, str]:
    if not isinstance(value, dict) or not value.keys() <= set(_LAYERS[:-1]):
        raise ValueError("layers maps main, ghost and background to disjoint lists of class names")
    labels: dict[str, str] = {}
    for name, classes in value.items():
        if not isinstance(classes, list):
            raise ValueError(f"layers.{name} requires a list of class names")
        for label in classes:
            if text(label, "class") == "unknown" or label in labels:
                raise ValueError("each known class can be assigned at most once, unknown stays unassigned")
            labels[label] = name
    return labels


def _check_plane(row: dict, plane: str | None) -> str | None:
    if not isinstance(row, dict):
        raise ValueError("expected a crossing dictionary")
    supplied = row.get("observation_id")
    if supplied is None:
        return plane
    if plane is not None and supplied != plane:
        raise ValueError("chart and black-state crossings must refer to a single receiver")
    return text(supplied, "observation_id")


def _field(options: dict, white: float, plane: str | None, window: _Window) -> dict:
    """Compare two full-field states. The synthetic mask is never the black measurement."""
    floor = _power(options.get("black_floor_W", 0))
    black = None
    mode = None
    if "black_rows" in options:
        if "black_power_W" in options or not isinstance(options["black_rows"], list):
            raise ValueError("provide black_rows as a list or supply black_power_W separately")
        mode = "crossings"
        for row in options["black_rows"]:
            plane = _check_plane(row, plane)
            if window.bin(row) is not None:
                black = number((black or 0) + _power(row.get("power_W")))
    elif "black_power_W" in options:
        mode = "integral"
        black = _power(options["black_power_W"])
    reason = None
    if white <= 0:
        reason = "no_white_field_support"
    elif black is None:
        reason = "no_black_field_in_window"
    elif black <= floor:
        reason = "black_field_unresolved"
    elif not math.isfinite(white / black):
        reason = "field_ratio_out_of_range"
    bound = white / floor if reason == "black_field_unresolved" and floor > 0 else None
    return {
        "black_input": mode, "black_power_W": black, "black_floor_W": floor,
        "field_white_black_ratio": number(white / black) if black is not None and not reason else None,
        "field_ratio_lower_bound": bound if bound is not None and math.isfinite(bound) else None,
        "field_ratio_reason": reason,
    }


def _measure(mask: _Mask, spec: dict, mapping: dict, window: _Window,
             occupied: dict[int, float], signal: dict[int, float], maps: bool) -> tuple[dict, list]:
    """Compare means per detector area in the bright and dark reference regions, including empty bins."""
    pattern = spec["pattern"]
    reference: list = []
    regions: dict[str, dict] = {label: {"pixels": 0, "supported_pixels": 0, "power_W": 0.0}
                                for label in ("bright", "dark", "outside")}
    if mapping:
        (a, b, c), (d, e, f) = mapping["image_to_source"]
        for i in range(window.rows * window.cols):
            u, v = window.center(i)
            bright = mask(a * u + b * v + c, d * u + e * v + f)
            label = "outside" if bright is None else "bright" if bright else "dark"
            region = regions[label]
            region["pixels"] += 1
            region["supported_pixels"] += int(occupied.get(i, 0) > 0)
            region["power_W"] += signal.get(i, 0)
            if maps:
                reference.append(None if bright is None else int(bright))
    else:
        region = regions["bright" if pattern == "white" else "dark"]
        region["pixels"] = window.rows * window.cols
        region["supported_pixels"] = len(occupied)
        region["power_W"] = math.fsum(signal.values())
        if maps:
            reference = [int(pattern == "white")] * (window.rows * window.cols)

    def density(label):
        area = number(regions[label]["pixels"] * window.du * window.dv)
        density = number(regions[label]["power_W"] / area) if area else None
        regions[label].update(area_mm2=area, mean_W_per_mm2=density)
        return density

    high, low = density("bright"), density("dark")
    density("outside")
    reason = None
    if pattern in _UNIFORM:
        reason = "uniform_pattern"
    elif high is None or low is None:
        reason = "both_reference_regions_required"
    elif min(regions[r]["supported_pixels"] for r in ("bright", "dark")) == 0:
        reason = "insufficient_region_support"
    elif low == 0:
        reason = "dark_region_unresolved"
    elif not math.isfinite(high / low):
        reason = "chart_ratio_out_of_range"
    ratio = None if reason else number(high / low)
    cycles = None
    modulation_reason = reason if pattern in _LINES else "requires_line_pairs"
    if pattern in _LINES:
        # A rotated chart has a frequency component in each detector direction.
        a, b, _ = mapping["image_to_source"][_LINES.index(pattern)]
        cycles = [number(a * window.du / spec["pitch_mm"]), number(b * window.dv / spec["pitch_mm"])]
        if any(abs(frequency) > 0.5 + 8 * math.ulp(0.5) for frequency in cycles):
            modulation_reason = "line_pair_aliasing"
    modulation = number((high - low) / (high + low)) if not modulation_reason else None
    return {
        "regions": regions, "chart_white_black_ratio": ratio, "chart_ratio_reason": reason,
        "line_pair_modulation": modulation, "modulation_reason": modulation_reason,
        "line_pair_cycles_per_pixel_uv": cycles,
    }, reference


def chart_metrics(rows: list[dict], options: dict) -> dict:
    """Reweight finite-emitter crossings by a binary test chart. All positions in mm and all powers in W.

    size_mm or image.size_mm sets the detector window. shape is [rows, columns].
    pattern defaults to an unmodulated white field. Other spatial patterns need source
    and origin_mm. maps=True adds per-pixel watts. contrast=False skips reference
    geometry, mask and contrast estimates, independently of the requested power maps.
    """
    if not isinstance(options, dict) or options.keys() - _OPTIONS:
        raise ValueError(f"chart options must be a dictionary using only {sorted(_OPTIONS)}")
    maps = options.get("maps", False)
    compare = options.get("contrast", True)
    if not isinstance(maps, bool) or not isinstance(compare, bool):
        raise ValueError("maps and contrast must be booleans")
    image, source = _frame(options, "image"), _frame(options, "source")
    window = _Window.from_options(options, image)
    spec, mask = _pattern(options, source)
    pattern = spec["pattern"]
    axes = _axes(source, "source") if pattern not in _UNIFORM else None
    mapping = _mapping(options, axes, image, window) if compare and axes else {}
    if axes:
        spec.update(center_mm=axes[0], u=axes[1], v=axes[2])
    layer_for = _layers(options.get("layers", {}))
    plane = text(image["id"], "image.id") if image.get("id") is not None else None
    source_id = text(source["id"], "source.id") if source.get("id") is not None else None
    max_source_offset = None
    source_normal = cross(axes[1], axes[2]) if axes else None
    counts = 0
    known = unknown = 0
    unknown_W = 0.0
    missing_id = False
    emissions = set()
    clipped = 0.0
    layer_W = dict.fromkeys(_LAYERS, 0.0)
    bins: dict[str, dict[int, float]] = {field: {} for field in _FIELDS}
    for row in rows:
        plane = _check_plane(row, plane)
        power = _power(row.get("power_W"))
        i = window.bin(row)
        if i is None:
            clipped += power
            continue
        counts += 1
        sid, sample = row.get("source_id"), row.get("sample_index")
        if sid is None or sample is None:
            missing_id = True
        else:
            emissions.add((text(sid, "source_id"), index(sample)))
        if power == 0:
            continue
        bright = pattern == "white"
        if axes and source_normal:
            if source_id is None:
                source_id = sid
            if sid is not None and sid != source_id:
                raise ValueError("select crossings from the one source described by the chart frame")
            if row.get("origin_mm") is None:
                raise ValueError("a spatial chart requires launch origin_mm for every contributing crossing")
            delta = sub(vector(row["origin_mm"]), axes[0])
            max_source_offset = max(max_source_offset or 0.0, abs(dot(delta, source_normal)))
            value = mask(dot(delta, axes[1]), dot(delta, axes[2]))
            if value is None:
                raise ValueError("launch falls outside source.size_mm, check the source frame")
            bright = value
        label = text(row["class"], "class") if row.get("class") is not None else ""
        layer = layer_for.get(label, "unassigned")
        weighted = power if bright else power * spec["dark_fraction"]
        layer_W[layer] += weighted
        if label in ("", "unknown"):
            unknown += 1
            unknown_W += weighted
        else:
            known += 1
        for field, amount in (("baseline", power), ("composite", weighted), (layer, weighted)):
            if maps or field in ("baseline", "composite"):
                bins[field][i] = bins[field].get(i, 0.0) + amount

    baseline, composite = bins["baseline"], bins["composite"]
    # Unclassified paths may contribute to any selected layer. Retain observed contributions
    # but never report an unrequested or unsupported layer as a measured zero.
    if not layer_for:
        scope = "not_selected"
    elif not known:
        scope = "no_class_evidence"
    else:
        scope = "partial" if unknown else "classified"
    available = {"baseline", "composite", "unassigned"}
    if known:
        available.update(label for label in layer_for.values() if not unknown_W or layer_W[label] > 0)
    powers = {field: number(watts) if field in available else None for field, watts in layer_W.items()}
    powers.update(baseline=number(math.fsum(baseline.values())), composite=number(math.fsum(composite.values())))
    contrast = None
    if compare:
        contrast, reference = _measure(mask, spec, mapping, window, baseline, composite, maps)
        contrast.update(_field(options, number(powers["baseline"]), plane, window))
    result: dict = {
        "chart": spec, "mapping": mapping,
        "layer_scope": {"status": scope, "classified_crossings": known, "unknown_crossings": unknown,
                        "unknown_power_W": number(unknown_W)},
        "layers": {name: sorted(key for key, layer in layer_for.items() if layer == name) for name in _LAYERS[:-1]},
        "detector": {
            "observation_id": plane,
            "shape": [window.rows, window.cols], "u_bounds_mm": [window.left, window.right],
            "v_bounds_mm": [window.bottom, window.top], "pixel_pitch_mm": [window.du, window.dv],
            "orientation": "+u right, +v up", "normalization": "integrated watts per pixel, no rescaling",
        },
        "sampling": {
            "crossings": len(rows), "window_crossings": counts,
            "unique_emissions": None if missing_id else len(emissions),
            "identity": "source_id, sample_index", "supported_pixels": len(baseline),
            "window_pixels": window.rows * window.cols, "outside_baseline_W": number(clipped),
            "max_source_plane_offset_mm": None if max_source_offset is None else number(max_source_offset),
            "convergence_checked": False,
        },
        "power_W": powers, "contrast": contrast,
    }
    if maps:
        nx = window.cols
        result["maps_W"] = {field: [[data.get(j * nx + k, 0.0) for k in range(nx)] for j in range(window.rows)]
                            for field, data in bins.items() if field in available}
        if compare:
            result["reference_mask"] = [reference[start:start + nx] for start in range(0, len(reference), nx)]
        result["preview_peak_W"] = max(baseline.values(), default=0.0)
    return result


def chart_png(result: dict, layer: str = "composite", *, peak_W: float | None = None) -> bytes:
    """Encode one chart layer as an sRGB grayscale PNG. Transparent pixels lack baseline support.

    The default display peak is shared across all layers of a chart. Use the same explicit
    peak_W across designs with matching pixel area. The reference shows the binary mask.
    """
    if "maps_W" not in result or layer not in (*_FIELDS, "reference"):
        raise ValueError(f"request maps=true and choose a layer in {(*_FIELDS, 'reference')}")
    if layer != "reference" and layer not in result["maps_W"]:
        raise ValueError(f"no {layer} map, check layers and layer_scope")
    if layer == "reference" and "reference_mask" not in result:
        raise ValueError("request contrast=true for the independent reference map")
    if peak_W is not None and number(peak_W) <= 0:
        raise ValueError("peak_W must be positive")
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError("install os-optics-kit[image] to write PNG previews") from error

    peak = peak_W or result["preview_peak_W"] or 1.0
    height, width = result["detector"]["shape"]
    pixels = bytearray()
    for j in range(height):
        for i in range(width):
            if layer == "reference":
                bit = result["reference_mask"][j][i]
                pixels.extend((255 if bit else 0, 0 if bit is None else 255))
            else:
                x = min(1.0, result["maps_W"][layer][j][i] / peak)
                srgb = 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055
                pixels.extend((round(255 * srgb), 255 if result["maps_W"]["baseline"][j][i] else 0))
    buffer = io.BytesIO()
    Image.frombytes("LA", (width, height), bytes(pixels)).save(buffer, format="PNG")
    return buffer.getvalue()
