# Thermal drift of a mounted singlet train

[Studies](studies.md) · English · [简体中文](../zh-CN/thermal-study.md)

Use `os_optics_kit.study.thermal.plan_thermal_study` to compare the same Project targets at different
uniform temperatures. The study is opt-in. It leaves the base Project, its targets and other studies unchanged.

## Example

Run from the Kit checkout with the Engine installed. This example uses a copy of the
[cylindrical light sheet](../../cases/cylindrical-light-sheet) and **synthetic** coefficients. The extra target
measures signed waist distance from the moving observation plane. The 2 mm tolerance belongs only to this example.

```python
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from os_optics_kit.study import aggregate_generic, execute_study
from os_optics_kit.study.thermal import Expansion, plan_thermal_study

doc = json.loads(Path("cases/cylindrical-light-sheet/project.json").read_text(encoding="utf-8"))
glass = doc["model_materials"][0]
glass["thermo_optic"] = {
    "kind": "SCHOTT_DN_DT", "d0": "0.00002", "d1": "0", "d2": "0", "e0": "0", "e1": "0",
    "lambda_tk_um": "0.1", "reference_temperature_c": "20", "valid_temperature_c": ["0", "45"],
    "basis": "Synthetic index law for this example only",
}
doc["targets"].append({"target_id": "focus", "metric": "waist_distance_y_mm",
                       "observation_id": "nominal-focus", "unit": "mm", "target_value": 0, "tolerance_abs": 2})

with TemporaryDirectory() as folder:
    study = plan_thermal_study(
        folder, doc, [20, 40, 50], datum_z_mm=20,
        barrel=Expansion(22, (0, 60), "Synthetic barrel"),
        expansion_by_material={glass["material_id"]: Expansion(8, (0, 60), "Synthetic lens")},
    )
    execute_study(study)
    rows = aggregate_generic(study)["rows"]
    for row in rows:
        drift_um = None
        if rows[0]["target:focus:exact"] and row["target:focus:exact"]:
            drift_um = round((row["target:focus"] - rows[0]["target:focus"]) * 1000, 3)
        print(row["param:temperature_c"], row["thermal_coverage"], row["solid_status"], drift_um)
```

The last column is the change in waist distance in µm from 20 °C. It is zero at the reference and about
30 µm at 40 °C. At 50 °C the geometry remains valid but the index correction is outside its stated range.
The change is unknown (`None`). Only exact readings enter a difference.

For a persistent study pass an empty output directory in place of the temporary one. After planning,
`os-optics-kit study run DIR` executes and aggregates it. Each request holds the reference Project, temperature,
datum and expansion data, including their basis. These inputs enter the request hash for resume. A traced
sample stores the actual conditioned `project.json` and run. Inspect `sample.json` for solid issues,
`table.csv` for target values and `thermal_reasons` for missing or out-of-range data.

## Reference and mounting

The drawing temperature is `environment.temperature_c` (Engine default 20 °C). Each condition starts from the
drawing. The reference runs the unchanged Project even if expansion data are unavailable. Pressure stays fixed.
The Engine evaluates air and the original material dispersion at each temperature, respecting vacuum wavelengths,
index conventions, the material's own reference temperature and the applicable wavelength band.

Supply a linear expansion coefficient in ppm/K, its inclusive range in °C and a source or assumption for the
barrel and each used `material_id`. A scale is `1 + ppm_per_k × 10⁻⁶ × (T − T_drawing)`. With barrel scale
`b`, the midpoint `m` of each pair of axial vertices moves to `datum_z_mm + b × (m − datum_z_mm)`. The lens
expands freely about that midpoint with its own scale `f`. Radii, thickness and apertures scale by `f`.
Sag follows `z_new(r) = f × z_old(r/f)`, so a coefficient of order `p` scales by `f^(1-p)`. The conic stays fixed.
Simple stops expand with the barrel. Observation planes move with it and retain their aperture sizes.
External sources stay fixed.

## Reading a condition

| `thermal_coverage` | Meaning |
| --- | --- |
| `REFERENCE` | Original drawing temperature and geometry |
| `DEFINED` | Expansion and index data cover the temperature interval. The Engine still checks optical scope. |
| `UNKNOWN` | Missing coefficient, index law or temperature range. Use `None` for missing expansion or omit the material key. |
| `OUT_OF_MODEL` | The interval exceeds a stated range or the size scale is nonpositive. |

Away from the reference, each substrate needs a declared `SCHOTT_DN_DT` with `valid_temperature_c` or
`TEMPERATURE_SELLMEIER` with `temperature_k_range`. A zero expansion coefficient is an explicit assumption.
The evaluator checks the Engine's actual optical solids whenever the geometry can be constructed, even if
the index is unknown. `solid_status` is independent of thermal coverage. Missing geometry leaves it
`NOT_CHECKED`. Invalid solids produce an error. Undetermined contact or missing temperature data leaves
targets unevaluated. No blocked condition receives a nominal optical result.

Use a single configuration of centred +Z, declared homogeneous isotropic singlets and optional simple stops.
For a configured Project pass `load_project(doc).configured(id).payload()` from `os_optics.local`.
Cemented stacks, tilted mounts, crystal or gradient media, freeform sag and shaped openings are unsupported.
The model omits gradients in temperature, coating changes, stress, preload and the mechanics of the barrel.
A clear optical assembly establishes no mechanical fit or athermal tolerance.
