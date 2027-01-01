---
name: architecture
description: Build native lens groups from signed powers, adapt a donor or split and bend a singlet. Spend a protected first-order recovery budget, check a direct pupil path and optionally retain the trial and evidence on a design-tree solution.
version: 0.1.0
command: os-optics-kit architecture
requires: os-optics>=0.20,<0.21
kind: tool
---

# architecture

## When to use

Build an imaging lens from a brief (`workflows/design-from-scratch.md`). Reserve the same recovery allowance for independent designs
or compare a mutation with an unchanged donor under the same conditions.

## When not to use

Optional Lens retrieval (guidance on or explicit request) uses `workflows/lens-starting-point.md`. Refine mature designs with
`tools/optimize.md`. Check real fields with `tools/field-points.md`.

## Inputs

In one JSON file give either a profile as below or `project` (path relative to the file or Project object),
`components` in propagation order, `source_id`, `wavelength_nm`, `plane`, and `configuration` when applicable.
Optional `lens` accepts the inspect_donor response or its path with the matching original Project file
and your `reuse_review` text. Review the terms before use.

- `groups` lists thick native singlets with signed `power_per_mm` and native material and diameter parameters,
  or circular stops with `opening_diameter_mm`. Give `gap_mm` before each group after the first.
  Component and model ids are G1, G2, etc.
- Each optional `mutations` row has `op`, `model_id` and the following fields. Start with `substitute`
  (`from_surface_id`, `to_surface_id`, `material_id` from the Project or new native `materials` records).
  Then `bend` (`delta_curvature_per_mm` on both faces), `split` (`new_id`, `gap_mm`, `fraction`) or
  `spherize` (`surface_id`, `fraction` of conic and even terms to remove).
- Optional `recovery` sets radius bounds, evaluation cap, EFL and/or BFL goals and absolute tolerances in mm.

## Outputs

`architecture.json` records origin, group signatures, budget, first-order checks, trace and exit reason.
`trial/project.json` and `trial/run/` hold the tested design even on a missed goal.
`--branch NEW` records the trial and evidence in the tree. `--parent REF` checks an existing donor.

## Minimal example

Save as `start.json`.

```json
{"wavelength_nm":550,"waist_radius_mm":0.8,"image_distance_mm":48,
 "groups":[{"power_per_mm":0.02,"diameter_mm":12,"center_thickness_mm":4,
            "material":{"constant_index":1.5,"valid_band_nm":[400,700]}}],
 "mutations":[{"op":"split","model_id":"G1","new_id":"G1B","gap_mm":0.5,"fraction":0.5}],
 "recovery":{"max_evaluations":25,"efl_mm":{"goal":45,"tolerance":0.001},
             "radii":[{"model_id":"G1","surface_id":"S1","bounds_mm":[20,90]}]}}
```

```
os-optics-kit architecture start.json --out start
```

## Limits

One coaxial native path and one wavelength. RECOVERED requires the first-order goals and a direct
pupil arrival. Read target assessments separately. The coarse group signature cannot prove independent origin.

## Version

0.1.0 (os-optics-kit 0.10.0): first version.
