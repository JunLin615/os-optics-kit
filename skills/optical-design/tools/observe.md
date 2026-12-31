---
name: observe
description: Measure finite emitters, receiver planes, off-axis images, reflection groups, residual light and viewing windows. Build finite arrays or analyze existing evidence. 阵列镜、等效负折射、空中实像、图像清晰度、残像、杂散光、视点。
version: 0.1.0
command: os-optics-kit observe
requires: os-optics>=0.19,<0.20
kind: tool
---

# observe

## When to use

- An extended source, a finite screen, a detector or a pupil. Work in the system's actual coordinates.
- For periodic mirrors, crossed strips or channel walls see `tools/observe/layout.md`. These systems can
  be designed from stated assumptions without a lens prescription. Keep the two geometries distinct.
- For sharpness, brightness, leakage or optimization see `tools/observe/measure.md`. If inputs are sparse,
  explain what can be tested conditionally. Separate a missing case file from a failure you can reproduce.

## When not to use

- For single-beam field imaging use `tools/field-points.md`. A field refusal on an emitter says nothing about
  the number of ghosts. Use sampled crossings here. For exported ray segments use `tools/optical-paths.md`.

## Inputs

Prefix commands with `os-optics-kit observe`. Select any operations, including none.

- `catalog` lists dependencies. `example placement|layers|channels|views|photometry|chart|search --out Q.json`
  writes editable inputs. Adjust dimensions, poses, spectral power, sample count and checks. Preserve assumptions.
- `estimate Q.json` gives bounds before building members. `source lamp.json` converts specified Lambertian
  luminance and a spectrum to emitted powers. For cd/m² see `tools/observe/photometry.md`.
- `build Q.json --out P.json --map M.json` writes a native Project and separate frames, groups and member IDs.
- `plan Q.json` previews cost and scope. `run Q.json [--save E.json] [--out R.json]` shares one evaluation.
  `run P.json --plane ID --checks power flux` also accepts a saved run directory or E.json.
  `--read-only` forbids tracing. `--cache-dir DIR` enables opt-in content reuse. See `tools/observe/scope.md`.
- `search Q.json --out S.json` uses a search request. No automatic follow-up, convergence study or export.

## Outputs

Use fresh destinations or `--overwrite` for an earlier output. Read each check's status, applicability,
coverage, result and optional decision. A registered target verdict
can concern power alone. Inspect missing terms and independent sample counts. A saved evidence file is partial.
A native full run for the viewer remains available through `os-optics project run P.json --out-dir RUN`.
Keep E.json alongside it for optional event replay. In Live, inspect the selected plane from either side
and check actual coating values separately from rendered colors.
Exit 0 for a completed command, 2 for incomplete check requests, 4 for usage or input errors.

## Minimal example

Choose any independent call. For a hypothetical two-layer demonstrator, the first command writes all inputs.

```sh
os-optics-kit observe example layers --out layout.json
os-optics-kit observe run layout.json --checks placement
os-optics-kit observe run layout.json --save evidence.json --out report.json
os-optics-kit observe run evidence.json --read-only --checks paths
```

## Limits

Treat example numbers as assumptions. Record unknown roughness, scatter, diffraction, branch truncation,
observer geometry and calibration. Display lines alone cannot establish a path distribution or a measured image.

## Version

0.1.0 introduces independent finite-source observation tools.
