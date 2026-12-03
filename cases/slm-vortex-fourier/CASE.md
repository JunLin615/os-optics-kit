---
name: slm-vortex-fourier
title: Charge +5 vortex on a generic LCOS phase modulator
summary: A 532 nm Gaussian beam on a generic 1920 x 1200, 8 µm LCOS showing an l = +5 vortex as drive levels; the engine's Fourier-lens analysis gives the focal ring, its winding and the blaze side, checked against a Hankel integral.
class: free-space
domain: diffraction, beam-shaping
provenance: self-built
publication: own-work
engine: 0.15.0
catalog: none
project: project.json
tools: modulator
tags: spatial-light-modulator, vortex-beam, independent-reference, model-validation, scipy
license: MIT
---

## What it shows

`SLM` is the kit profile `lcos-phase-1920x1200-8um` placed with `os-optics-kit modulator place` (engine native
class `modulator.lcos_phase`, fill 0.9555, LINEAR 2π over 256 levels, no reflectance). It shows `5 atan2(y, x)` as
LEVELS through that response: `slm-vortex.npy` is regenerated from `patterns.json` (SHA-256 bound in
`project.json`). Beam: 1 mW, w = 0.5 mm, waist on the device, normal incidence, polarized along device +X.
`check_vortex.py` checks the ring of an ideal f = 100 mm lens (183.49 µm vs Hankel 183.56 µm), the windings +5 / −5,
the 8-pixel blaze at ±0.830 mm (λf/P = 0.831 mm), the 1920 × 1080 device, a rerun of `RUN/project.json` and a
switch to a synthetic test product.

## Run

```bash
os-optics-kit cases copy slm-vortex-fourier --dest .
cd slm-vortex-fourier
os-optics-kit cases patterns slm-vortex-fourier --dest .
os-optics project run project.json --out-dir run
os-optics-kit modulator analyze run --device SLM --fourier-lens-mm 100 --half-extent-mm 0.15
python check_vortex.py check --out checks
```

## Targets

| Target | Metric on `OUT` | Bound | Verified |
| --- | --- | --- | --- |
| `reflected_direction_u`, `_v` | direction cosines | ± 0.001 | 0, MET |
| `reflected_power` | `power_W` | 0.9–1 mW | bounded ≤ 0.9555 mW, INDETERMINATE |

The trace states the beam's power only as an upper bound (the pixel lattice and the vortex diffract it:
`MODULATOR_DIFFRACTION_IN_ANALYSIS`) and no reflectance is stated (`REFLECTANCE_NOT_STATED` in the analysis), so the
power stays bounded instead of invented.

## Baseline

os-optics 0.15.0, no catalog, vacuum: execution COMPLETED (`expected.json`). `cases verify` regenerates the
pattern, compares its SHA-256 with `project.json`, then runs. Scalar Fraunhofer model; integer levels keep the
digest platform-independent except a phase within one ulp of a level boundary.

## Files

`project.json`, `patterns.json`, `expected.json`; `check_vortex.py` (build, checks, figure); `README.md`,
`README.zh-CN.md`; `images.json` records `images/iso.png` and `images/focal-ring.png`.
