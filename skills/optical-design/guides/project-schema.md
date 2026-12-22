---
name: project-schema
description: A quick reference of the Project fields a design writes most - targets, observations, environment, components, optical models and surfaces, materials, compute budget - and where the Engine states the rest.
version: 0.1.0
command: none
requires: os-optics>=0.18,<0.19
kind: guide
---

# project-schema

## When to use

- Writing a Project by hand.

## When not to use

- Changing a value by ID: `tools/edit.md`. Starting points: `workflows/run-case.md`, `os-optics project example`.

## Inputs

The Engine decides: `os-optics schema project` (definitions under `$defs`, e.g. `TargetV1`) and
`os-optics capabilities` (`target_metrics` with units, `optical_roles`, `example_kinds`, `compute_budget`
defaults, `project_ops`). A decimal field takes a JSON number or a decimal string.

| Field | Facts |
| --- | --- |
| Project | `schema`, `project_schema_version`; lists `components`, `observations`, `targets`; optional `environment`, `materials` (catalog), `optical_models`, `model_materials`, `compute_budget`, `design_intent` (`OPTICAL_SYSTEM`: no mechanics), `configurations`, `system_aperture` |
| `targets[]` | `target_id`, `metric` (only names in `target_metrics`; the unit is the metric's), `observation_id`, optional `source_id`, `wavelength_nm`; `minimum`/`maximum`, or `target_value` with `tolerance_abs`/`tolerance_rel` |
| `observations[]` | `observation_id`, `pose` (frame as components), `aperture` (`radius_mm`; or `half_width_mm`, `half_height_mm`), `medium`, `absorbing` |
| `environment` | `air_model`, `temperature_c`, `pressure_pa` (0: vacuum); absent: air at 20 C, 101325 Pa |
| `components[]` | `instance_id`, `optical_role`, `nominal_pose` (`position_mm`, `quaternion_wxyz`; `[0.5,0.5,0.5,0.5]` turns local +Z to global +X); then `product` (`optical_sku`) or `custom_part` (`custom_part_key`, `description`) with `optical_model_id`; a source: `source_model` (`GAUSSIAN_BEAM`: `wavelength_nm`, `power_w`, `waist_radius_mm`, `waist_position_mm`, `m2`, `polarization`) |
| `optical_models[]` | `model_id`, `model` by `model_kind`: `SURFACE_SEQUENCE` (`surfaces`, `media`, `fidelity`, `valid_band_nm`, `approximations`, `status`), `IDEAL_THIN_LENS`, ...; `os-optics project model-from-catalog SKU` prints a catalog lens as one, with its materials |
| a surface | `surface_id` (`S1`...), `vertex_z_mm` (increasing), `traced` (`TRANSMITTED`; a mirror `REFLECTED`), `status`; `radius_mm` (+: centre on the +Z side; none: plane), `conic`, `aspheric_coefficients` (A4, A6, ...), one of `clear_radius_mm` and `clear_half_widths_mm`, `coating_id` (none: bare Fresnel). `media[i]` (material ids) fills `surfaces[i]` to `surfaces[i+1]` |
| `model_materials[]` | `material_id` (uppercase), `display_name`, `dispersion` (`kind`: `SELLMEIER`, `CONSTANT_INDEX` with `refractive_index`, ...), `valid_band_nm` (`min_nm`, `max_nm`, `status`: `SPECIFIED`); optional `bulk_loss`; the only material source of declared models |
| `compute_budget` | `pupil_ring_count` (8), `pupil_points_per_ring` (12), `max_paths` (512), ... |

No target metric reads a wavefront: `os-optics results wavefront RUN --monitor M --path P` gives RMS and PV.

## Outputs

A Project `os-optics project check P.json` accepts; its problems name the field.

## Minimal example

```sh
os-optics project model-from-catalog OS-OPT-LENS-... > lens.json
os-optics catalog materials --search "N-BK7" --limit 3
os-optics project check P.json
```

## Limits

- A digest of os-optics 0.17: on any doubt read the definition in `os-optics schema project`.

## Version

0.1.0: first version.
