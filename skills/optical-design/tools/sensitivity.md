---
name: sensitivity
description: Finite-difference sensitivity of selected targets to explicit design parameters, with two step sizes checked against each other and every sample saved; ranks parameters per target. Use it to find which positions, angles or values a target depends on most.
version: 0.5.0
command: os-optics-kit sensitivity
requires: os-optics>=0.19,<0.20
kind: tool
---

# sensitivity

## When to use

- Rank parameters by their effect on a target around the nominal design.
- Compare saved parts at held and re-solved focus with `--intervene` (`tools/sensitivity/interventions.md`).
- Check whether a target sits at an extremum (`NEAR_EXTREMUM`: read the second difference).

## When not to use

- Large ranges or non-linear behaviour: use `sweep`. Random offsets and yield: use `tolerance`.

## Inputs

`SPEC.json` (quantities: a number in the parameter's unit or `{"value", "unit"}`):

- `base_project` (relative to the spec; `--base` overrides) or `design` `{builder, arguments}` (a builder
  of `os_optics_kit.optical_designs`); `configuration` when the Project has some.
- `targets` (default: all), `max_evaluations` (optional cap; the study needs 1 + 2 x steps per parameter).
- `parameters`: `{name, unit, ops, nominal?, steps? (>= 1 size; two enable the step check), scale?}`; `ops` use the `edit`
  vocabulary with `"$value"` = nominal + perturbation. An omitted nominal is the base value of the
  field a `set_*` op writes (0 for `transform` and `transform_member`); a stated one must reproduce the base (`NOMINAL_MISMATCH`).
- Optional `consistency_threshold`, `resolution` per target, `value_use` (`exact` default, or `reported`).
- Optional per parameter `binds` `{element, surface, field}`: `tools/export/tolerance-report.md`.

Options: `--out STUDY_DIR`, `--overwrite`, `--no-plots`, `--no-report`.
Execution (`tools/study.md`): `--workers N|auto` (worker processes, same results as one), `--resume`
(continue a planned or interrupted study), `--plan-only` (then `os-optics-kit study run DIR`),
`--time-limit-s`, `--max-memory-mib` (per evaluation), `--ray-data summary`.

## Outputs

`study.json`, `samples/`, `table.csv`, `sensitivity.csv`, `summary.json`, `plots/` (bars and tornado
per target; skipped with a recorded reason without matplotlib), `report/`. Stdout: per target the ranked
parameters with derivative, unit, method (central / forward / backward), step ratio, second difference
and flags (STEP_DEPENDENT, NEAR_EXTREMUM, ONE_SIDED, NO_CHANGE, ...); `node` (the study's node: `tools/node/runs.md`).
Derivatives, plots and report are computed from the saved samples. Exit 0 every derivative has a value
(or planned), 2 some unavailable, 4 refused spec or invalid input, 130 cancelled (resumable).

## Minimal example

`sensitivity.json`:

```
{"base_project": "project.json", "targets": ["focus_position", "spot_radius"], "max_evaluations": 5,
 "parameters": [{"name": "L1_axial", "unit": "mm", "nominal": 0, "steps": [0.01, 0.1],
   "ops": [{"op": "transform", "selector": {"ids": ["L1"]}, "frame": {"component": "L1"},
            "translation_mm": [0, 0, "$value"]}]}]}
```

```
os-optics project example --kind focus > project.json
os-optics-kit sensitivity sensitivity.json --out sens
```

## Limits

- Finite differences vary one parameter at a time.
- Units: target unit per parameter unit; a `scale` normalizes parameters with different units.

## Version

os-optics-kit 0.10.0 adds grouped interventions.
0.5.0: `node`.
0.4.0: optional `binds`.
0.3.0 (os-optics-kit 0.4.0), verified with os-optics 0.13.0 and catalog release 2026-10-28.1.
