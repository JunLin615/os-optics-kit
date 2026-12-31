"""Small native Project building blocks, kept separate from lattice layout."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .frames import IDENTITY, Record, Vec, check_keys, integer, number

POSE_KEYS = {"center_mm", "normal", "up", "quaternion_wxyz", "size_mm"}
SOURCE_KEYS = POSE_KEYS | {"id", "sample_count", "seed", "angular_law", "cone_half_angle_deg",
                           "cosine_power_exponent", "values", "wavelength_nm", "power_w", "spectral_lines"}
PLANE_KEYS = POSE_KEYS | {"id", "absorbing", "acceptance_half_angle_deg"}
BASIS = "DESIGN_BASIS"


def decimal(value: float) -> str:
    """Native optical decimal, including very small positive dimensions (no exponent)."""
    return format(Decimal(str(value)), "f") if value else "0"


def decimals(values: Vec) -> list[str]:
    return [decimal(x) for x in values]


def pose(center: Vec, q: Vec = IDENTITY) -> Record:
    return {"position_mm": list(center), "quaternion_wxyz": list(q)}


def _identifier(value: Any) -> str:
    """OpenSciId bounds on native component and observation ids."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 128 or value[0].isspace() or "/" in value
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value)):
        raise ValueError("a native id needs 1..128 characters with no initial whitespace, slash or control")
    return value


def component(name: str, center: Vec, rotation: Vec, model_id: str | None) -> Record:
    kind = "source" if model_id is None else "other_optical"
    key = _identifier(name)
    return {"instance_id": name, "optical_role": kind, "nominal_pose": pose(center, rotation),
            "custom_part": {"custom_part_key": f"array-{key}" if len(key) <= 122 else key, "description": "Finite planar " + (
                "emitter" if model_id is None else "array")},
            **({"optical_model_id": model_id} if model_id else {})}


def _line(spec: Record) -> Record:
    return {"wavelength_nm": number(spec.get("wavelength_nm"), "wavelength_nm", positive=True),
            "power_w": number(spec.get("power_w"), "power_w", positive=True)}


def source(spec: Record, plane: Record) -> Record:
    check_keys(spec, SOURCE_KEYS, "source")
    rec = component(plane["id"], plane["center_mm"], plane["quaternion_wxyz"], None)
    width, height = plane["size_mm"]
    count = integer(spec.get("sample_count", 1024), "sample_count")
    if count & (count - 1) or not 16 <= count <= 65536:
        raise ValueError("native sample_count must be a power of two in 16..65536 per spectral line")
    law = spec.get("angular_law", "LAMBERTIAN")
    if law not in ("LAMBERTIAN", "ISOTROPIC", "COLLIMATED", "UNIFORM_CONE", "COSINE_POWER"):
        raise ValueError(f"unsupported angular_law {law!r}")
    seed = integer(spec.get("seed", 0), "seed", 0)
    if seed > 2**53-1:
        raise ValueError("native seed must fit an exact JSON integer up to 2**53-1")
    model: Record = {"angular_law": law, "sampling": {"sample_count": count, "seed": seed}}
    if "spectral_lines" in spec:
        lines = spec["spectral_lines"]
        if "wavelength_nm" in spec or "power_w" in spec or not isinstance(lines, list) or len(lines) < 2:
            raise ValueError("give wavelength_nm with power_w or a spectral_lines array with two or more lines")
        for line in lines:
            check_keys(line, {"wavelength_nm", "power_w"}, "spectral line")
        model["spectral_lines"] = [_line(line) for line in lines]
        if len({line["wavelength_nm"] for line in lines}) != len(lines):
            raise ValueError("spectral_lines must use distinct wavelengths")
    else:
        model.update(_line({"wavelength_nm": spec.get("wavelength_nm", 550), "power_w": spec.get("power_w", .001)}))
    for key, kind, limit in (("cone_half_angle_deg", "UNIFORM_CONE", 90),
                             ("cosine_power_exponent", "COSINE_POWER", 10000)):
        if (key in spec) != (law == kind):
            raise ValueError(f"{key} is required for {kind} and applies only to that law")
        if key in spec:
            model[key] = number(spec[key], key, positive=True)
            if model[key] > limit:
                raise ValueError(f"native {key} must be at most {limit}")
    if law in ("LAMBERTIAN", "ISOTROPIC") and "values" not in spec:
        model.update(model_kind="EXTENDED_EMITTER", emitting_surface={
            "shape": "RECTANGLE", "width_mm": width, "height_mm": height})
    else:
        values = spec.get("values", [[1.]])
        if (not isinstance(values, list) or not 1 <= len(values) <= 256 or
                not all(isinstance(row, list) and 1 <= len(row) == len(values[0]) <= 256 for row in values)):
            raise ValueError("source.values must be a rectangular native grid, 1..256 rows and columns")
        if any(number(v, "source.values") < 0 for row in values for v in row) or not any(map(any, values)):
            raise ValueError("source.values needs a nonnegative map with some emission")
        nx, ny = len(values[0]), len(values)
        model.update(model_kind="SAMPLED_INTENSITY", intensity_map={
            "unit": "RELATIVE", "interpolation": "PIECEWISE_CONSTANT", "values": values,
            "grid": {"column_count": nx, "row_count": ny, "pitch_mm": [width / nx, height / ny]}})
    return {**rec, "source_model": model}


def observation(spec: Record, plane: Record, *, baffle: bool = False) -> Record:
    check_keys(spec, PLANE_KEYS, "observation")
    name = plane.get("id") or spec.get("id")
    if not name:
        raise ValueError("each additional observation or baffle needs an id")
    absorbing = spec.get("absorbing", baffle)
    if not isinstance(absorbing, bool) or (baffle and not absorbing):
        raise ValueError("absorbing must be a boolean and true on a baffle")
    if baffle and "size_mm" not in plane:
        raise ValueError("a finite baffle needs size_mm")
    rec: Record = {"observation_id": _identifier(name), "pose": pose(plane["center_mm"], plane["quaternion_wxyz"]),
                   "absorbing": absorbing}
    if "size_mm" in plane:
        width, height = plane["size_mm"]
        rec["aperture"] = {"shape": "rectangle", "half_width_mm": width / 2, "half_height_mm": height / 2}
    if "acceptance_half_angle_deg" in spec:
        angle = number(spec["acceptance_half_angle_deg"], "acceptance_half_angle_deg", positive=True)
        if angle > 90:
            raise ValueError("acceptance_half_angle_deg must be at most 90")
        rec["acceptance_half_angle_deg"] = angle
    return rec


def box(center: Vec, half_widths: Vec) -> Record:
    return {"kind": "BOX", "center_mm": decimals(center), "half_extents_mm": decimals(half_widths), "status": "NOMINAL"}


@dataclass(frozen=True)
class Response:
    """Power fractions. The remainder is coating absorption."""
    r: float
    t: float = 0.

    def __post_init__(self) -> None:
        r, t = number(self.r, "reflectance"), number(self.t, "transmittance")
        if r < 0 or t < 0 or Decimal(str(r)) + Decimal(str(t)) > 1:
            raise ValueError("a passive face needs R >= 0, T >= 0 and R + T <= 1")

    def describe(self) -> Record:
        action = "split" if self.r and self.t else "reflect" if self.r else "transmit" if self.t else "absorb"
        return {"action": action, "reflectance": self.r, "transmittance": self.t}


BLACK = Response(0.)


class Coatings:
    """Reuse a coating for each distinct (R,T). The input spectrum is never folded into a mean."""

    def __init__(self, wavelengths: list[float], band: Any = None):
        if band is None:
            band = [min(400., *wavelengths) if wavelengths else 400.,
                    max(700., *wavelengths) if wavelengths else 700.]
        if not isinstance(band, (list, tuple)) or len(band) != 2:
            raise ValueError("valid_band_nm needs [short, long]")
        low, high = [number(x, "valid_band_nm", positive=True) for x in band]
        if low >= high:
            raise ValueError("valid_band_nm needs short < long")
        self.band = {"min_nm": decimal(low), "max_nm": decimal(high), "status": BASIS}
        self.coatings: dict[Response, Record] = {}

    def _id(self, face: Response) -> str:
        if face not in self.coatings:
            self.coatings[face] = {
                "coating_id": f"ARRAY_{len(self.coatings)}",
                "kind": "BEAMSPLITTER" if face.t else "METALLIC_REFLECTOR",
                "display_name": f"R={face.r:g}, T={face.t:g}",
                "valid_aoi_deg": {"min_deg": "0", "max_deg": "90", "status": BASIS},
                "basis": "Declared angle and polarization independent power fractions on a planar surface",
                "bands": [{**self.band, "reflectance": decimal(face.r), "transmittance": decimal(face.t)}],
            }
        return self.coatings[face]["coating_id"]

    def interaction(self, front: Response, back: Response | None) -> Record:
        if front.t or (back is not None and back.t):
            if back is not None and back != front:
                raise ValueError("a transmitting zero-width sheet has one reciprocal R,T pair for both directions")
            return {"traced": "TRANSMITTED_AND_REFLECTED" if front.r else "TRANSMITTED",
                    "coating_id": self._id(front)}
        data: Record = {"traced": "REFLECTED"}
        if front.r != 1 or (back is not None and back != front):
            data["coating_id"] = self._id(front)
        if back is not None:
            data["reflective_side"] = "BOTH"
            if back != front:
                data["back_coating_id"] = self._id(back)
        return data


def member_model(name: str, surfaces: list[Record], body: Record, band: Record) -> Record:
    if len(surfaces) > 16:
        raise ValueError("over 16 physical faces on one clipped native member; use a separate outer baffle")
    approximations = ["IDEAL_SURFACE_FIGURE"]
    if any("coating_id" in s for s in surfaces):
        approximations += ["COATING_AT_SPECIFIED_BOUND", "COATING_PHASE_NOT_MODELLED",
                           "POLARIZATION_INDEPENDENT_COATING"]
    if any(s["traced"] == "REFLECTED" for s in surfaces):
        approximations.append("TRANSMITTED_LIGHT_NOT_TRACED")
    return {"model_id": name, "display_name": "Finite planar faces", "design_geometry": body,
            "model": {"model_kind": "SURFACE_SET", "model_version": "1", "fidelity": "SPECIFICATION_ENVELOPE",
                      "surfaces": surfaces, "valid_band_nm": band, "approximations": approximations, "status": BASIS}}
