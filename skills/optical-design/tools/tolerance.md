---
name: tolerance
description: Draw or replay tolerance samples and count designs meeting selected targets. Supports independent parameters, physical error groups and compensation.
version: 0.7.0
command: os-optics-kit tolerance
requires: os-optics>=0.19,<0.20
kind: tool
---

# tolerance

## When to use

- Estimate a simulated PASS fraction or audit a saved sample set.

## When not to use

- Use `sensitivity` for ranking and `sweep` for systematic scans.
- Nobody asked for a yield: offer it (`workflows/delivery-depth.md`).

## Inputs

`SPEC.json`:

- `base_project` or `design`, `configuration` (as in `sensitivity`); `--base` overrides.
- `targets` (all must PASS), `samples`, `seed` (integer >= 0), optional `max_evaluations` (at least samples + 1).
- `parameters`: `{name, unit, ops, nominal? (as in sensitivity), distribution, binds?}` with distribution
  `{"kind": "uniform", "low", "high"}` or `{"kind": "normal", "sigma", "mean_offset"?, "truncate_sigma" | "bounds"}`
  (offsets from nominal, parameter unit). Optional `value_use` (`exact` default, or `reported`). `binds`:
  `tools/export/tolerance-report.md`.
- For shared, radial or surface PV errors use `physical_groups` and optional `--replay-samples DIR`.
  See `tools/tolerance/physical-groups.md`.
- For per-sample `compensation` and both result stages, see `tools/tolerance/compensation.md`.

Options: `--out STUDY_DIR`, `--seed N`, `--samples N`, `--zero-tolerance` (all offsets 0),
`--draw-only` (incompatible with `--plan-only`), `--verify-seed STUDY_DIR`,
`--overwrite`, `--no-plots`, `--no-report`, `--no-compensation` (same samples, as-built only).
See `tools/study.md` for `--workers N|auto`, `--resume`, `--plan-only`, `--time-limit-s`,
`--max-memory-mib` and `--ray-data summary`. Increase `--samples` with `--resume` to extend a draw.
For `--evaluator session` see `tools/study/session.md`.

## Outputs

`sampling.json` and `samples.csv` (written before any run), `samples/`, `table.csv`, `summary.json`,
`plots/`, `report/`. Stdout: counts per outcome, PASS fraction, per-target percentiles,
unsuccessful samples, the `compensation` block, `node` (`tools/node/runs.md`). Exit 0 at least one PASS sample (or drawn,
planned), 1 no PASS sample or a `--verify-seed` mismatch, 4 refused spec or invalid input, 130 cancelled
(resumable).

## Minimal example

`tolerance.json`:

```
{"base_project": "project.json", "targets": ["spot_radius"], "samples": 20, "seed": 7, "max_evaluations": 21,
 "parameters": [{"name": "L1_axial", "unit": "mm", "nominal": 0,
   "distribution": {"kind": "normal", "sigma": 0.1, "truncate_sigma": 3},
   "ops": [{"op": "transform", "selector": {"ids": ["L1"]}, "frame": {"component": "L1"},
            "translation_mm": [0, 0, "$value"]}]}]}
```

```
os-optics project example --kind focus > project.json
os-optics-kit tolerance tolerance.json --out tol
os-optics-kit tolerance --verify-seed tol
```

## Limits

- Fractions describe simulated samples under the declared distributions. Report apart, a row each: the yield of the
  metrics the Engine perturbed; estimates derived per sample; independent checks; a yield conditional on an assumed
  budget (name it); effects not verified. A yield goal you chose is not a delivery condition.
- For each sampling rule, the same seed and spec reproduce `samples.csv`.

## Version

os-optics-kit 0.10.0 adds physical groups and replay.
0.7.0: `node`.
0.6.0: optional `binds`.
0.5.0: `--evaluator session`, `--keep-runs`.
0.4.0 (os-optics-kit 0.5.0): caller-declared compensation, for os-optics 0.14.
0.3.0 (os-optics-kit 0.4.0): first version.
