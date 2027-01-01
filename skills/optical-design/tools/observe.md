---
name: observe
description: Measure finite emitters, receivers, off-axis images, reflection groups and viewing windows. Build arrays or inspect recorded paths in 3D. 阵列镜、等效负折射、空中实像、清晰度、残像、杂散光、视点、光路。
version: 0.1.0
command: os-optics-kit observe
requires: os-optics>=0.19,<0.20
kind: tool
---

# observe

## When to use

- An extended source, a finite screen, a detector or a pupil. Work in the system's actual coordinates.
- For periodic mirrors see `tools/observe/layout.md`. Distinguish crossed strips from channel walls.
- For sharpness, brightness, leakage or optimization see `tools/observe/measure.md`. If inputs are sparse,
  state assumptions. Separate a conditional demonstration from a reproduced failure.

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
- `search Q.json --out S.json` compares designs. Inspect `execution` and `stop_reason` even on exit 0.
- `scene E.json [--plane ID] [--layout RUN] --out view.html` shows recorded paths or hits in interactive
  3D without tracing. Request `--representatives 8` on a trace for examples or `--record events` for
  detailed paths (large). A matching native RUN adds geometry. RUN alone gives hits without path history.

## Outputs

Use fresh destinations or `--overwrite`. Inspect applicability, missing terms, independent samples and
decisions. A target can concern power alone. E.json saves partial evidence. For the full viewer use
`os-optics project run P.json --out-dir RUN`. In Live, select a plane for recorded hits and ±normal
views. Read coating values separately from colors. Incomplete `run` exits 2, usage or input errors 4.

## Minimal example

Choose only what you need.

```sh
os-optics-kit observe example layers --out layout.json
os-optics-kit observe run layout.json --checks placement
os-optics-kit observe run layout.json --representatives 8 --save evidence.json --out report.json
os-optics-kit observe run evidence.json --read-only --checks paths
os-optics-kit observe scene evidence.json --out view.html
```

## Limits

Treat example numbers as assumptions. Record unknown roughness, scatter, diffraction, branch truncation,
observer geometry and calibration. Display lines alone cannot establish a path distribution or a measured image.

## Version

0.1.0 introduces independent finite-source observation tools.
