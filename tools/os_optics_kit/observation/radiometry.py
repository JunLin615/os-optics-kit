"""Convert a specified uniform Lambertian source to the Engine's emitted spectral powers."""

from __future__ import annotations

import math

from .._path_records import number, text, vector


def lambertian_source(size_mm, luminance_cd_m2, spectrum, *, calibration=None):
    """Compute a one-sided, rectangular emitter with a declared *radiant* spectrum.

    Each line supplies wavelength_nm, relative_power (a bin integral) and efficacy_lm_W. The latter
    is the caller's luminous response per watt at that wavelength. No illuminant, response curve,
    bandwidth or validity of the calibration is inferred from a color name or from a measured lux value.
    """
    width, height = vector(size_mm, 2)
    level = number(luminance_cd_m2)
    if min(width, height, level) <= 0:
        raise ValueError("a nonzero emitter requires positive size_mm and luminance_cd_m2")
    if not isinstance(spectrum, (tuple, list)) or not spectrum:
        raise ValueError("provide at least one spectral line with its relative radiant power and luminous efficacy")
    weights = {}
    response = {}
    for line in spectrum:
        if not isinstance(line, dict) or set(line) != {"wavelength_nm", "relative_power", "efficacy_lm_W"}:
            raise ValueError("each line requires wavelength_nm, relative_power and efficacy_lm_W")
        wavelength = number(line["wavelength_nm"])
        weight = number(line["relative_power"])
        efficacy = number(line["efficacy_lm_W"])
        if wavelength in weights or not wavelength > 0 or not weight > 0 or efficacy < 0:
            raise ValueError("use distinct positive wavelengths, positive weights and nonnegative lm/W")
        weights[wavelength] = weight
        response[wavelength] = efficacy
    scale = max(weights.values())
    weights = {w: p / scale for w, p in weights.items()}
    norm = math.fsum(weights.values())
    photopic = math.fsum(response[w] * (p / norm) for w, p in weights.items())
    if not photopic > 0:
        raise ValueError("the supplied spectrum has no luminous response")
    area = (width * 1e-3) * (height * 1e-3)
    lumens = math.pi * area * level
    watts = lumens / photopic
    lines = [{"wavelength_nm": w, "power_w": watts * (p / norm)} for w, p in weights.items()]
    if not all(0 < v < math.inf for v in [area, lumens, watts, *(line["power_w"] for line in lines)]):
        raise ValueError("source calibration exceeds the representable power range")
    source = {"size_mm": [width, height], "angular_law": "LAMBERTIAN",
              **(lines[0] if len(lines) == 1 else {"spectral_lines": lines})}
    return {
        "source": source,
        "photometry": {"efficacy_lm_W": {str(w): v for w, v in response.items()},
                       "calibration": "assumed" if calibration is None else text(calibration, "calibration")},
        "luminance_cd_m2": level, "area_m2": area, "projected_solid_angle_sr": math.pi,
        "luminous_flux_lm": lumens, "weighted_efficacy_lm_W": photopic, "power_W": watts,
        "basis": "uniform one-sided Lambertian rectangle, caller-supplied radiant weights and lm/W per line",
    }
