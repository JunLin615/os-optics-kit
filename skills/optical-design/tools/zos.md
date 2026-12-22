---
name: zos
description: Read saved OpticStudio spectral RELI and direct FFT or field scans at fixed focus. Check a screening table or launch an explicitly supplied standalone adapter in a fresh directory.
version: 0.1.0
command: os-optics-kit zos
requires: none
kind: tool
---

# zos

## When to use

- Audit a local external archive in place, including unsuccessful readings, sampling sensitivity and direct checks
  of dips in a field scan. Offline commands need only Python and the kit.
- With a licensed installation, run a trusted local adapter in a fresh standalone process or replay its request.

## When not to use

- Use `mtf` for the Engine's spectral line curves and `field-points` for Engine chief rays.
- Never use a screening prediction to certify a lens. A reported RELI zero alone says nothing about physical flux.

## Inputs

Each command reads JSON paths relative to its spec. `reli` and `mtf` sources carry `path`, `sha256`,
`prescription_sha256`, `version`, `distance_mm` (positive or `"inf"`) and `focus_mm`. Require matching conditions.
`waves` is an ordered list of [nm, positive weight] pairs and `chief_wave_index` is one-based.

- `reli` takes `sources` (CSV), `waves`, `chief_wave_index`, `sampling_requested`, increasing `heights_mm`
  and a fractional `threshold`. Columns are `field,angle,chief_y,sampling` followed by wavelengths in nm.
- `mtf` takes `direct` and `versus_field` source lists, `frequencies_cyc_per_mm` and optional `recheck_tolerance`
  in the object coordinate. Each source adds `waves`, `chief_wave_index`, `grid`, `rows` per curve and
  `fields` in report order (signed `chief_y_mm` and `object_y_mm` or `angle_deg` at infinity).
  A scan adds `density`. The scan map starts on axis.
- `proxy` takes disjoint `calibration`, `holdout` and `queries` with per-wave predictions.
  See the repository's ZOS guide for paired errors, refusals and examples.
- `probe --bridge FILE.py --out DIR` starts a standalone application, records its build, mode and license,
  then closes it without opening a model. A Windows Python.NET example is in the repository's ZOS guide.
- `run` requires `code`, `model`, `version` and `settings` plus an explicit `--bridge FILE.py`.
  The trusted module supplies `connection()` and `measure(system, settings)`. `--replay PREVIOUS.run.json`
  checks the request hash. `--wait-s` and `--timeout-s` bound lock and worker time separately.

## Outputs

`--out` creates one JSON report, or a new directory for `probe` or `run` with a private model, adapter, probe, log,
readback and `CODE.run.json`. The command prints a compact summary. Exit 0 for completion, 2 for readings needing
review, 4 for rejected input or job failure and 130 for interruption. Inspect individual channels and warnings.

## Minimal example

```sh
os-optics-kit zos reli spectral.json --out readings.json
os-optics-kit zos mtf reports.json --out paired.json
```

## Limits

UTF-8 or BOM-marked UTF-16, English or Chinese headings, one meridian at one focus. No frequency interpolation.
Relative field follows the object coordinate. Read actual image heights from chief rays. Field scans include
interpolation. Their plotted rows do not count as independent direct measurements.

## Version

0.1.0 (unreleased). First version.
