---
name: dmd-diffraction-orders
title: Diffraction orders of a generic micromirror device
summary: A 532 nm beam meets a generic 1920 x 1080, 7.56 µm, ±12° DMD at 24° along its tilt diagonal. On and off light follow the law of reflection; the orders of 4-on/4-off stripes match an independent array-factor computation, and a moved far-field aperture collects them.
class: free-space
domain: diffraction, beam-steering
provenance: self-built
publication: own-work
engine: 0.15.0
catalog: none
project: project.json
tools: modulator
tags: dmd, spatial-light-modulator, independent-reference, model-validation, edit-by-id
license: MIT
---

## What it shows

`DMD` is the kit profile `dmd-1920x1080-7.56um` (fill 0.92, ±12° about the 45° diagonal) placed with
`os-optics-kit modulator place --reflectance 0.88 --face-beam 0,0,-1 --aoi-deg 24 --tilt-axis-deg 45`: on light
leaves along the device normal, off light 48° from it, a flat face would reflect at 24°. It shows 8-column stripes
(BINARY, regenerated from `patterns.json`). `check_orders.py`: all-on/all-off directions (< 1e-6°; trace power an
upper bound, 0.8096 mW); a half split (each state 0.46, flux conserved per state); the ten strongest orders (grating
equation; within 1 % of an array factor × mirror envelope, (32, −4) 0.20716 vs 0.20720); a 9 mm aperture at 3000 mm
(far field) across (32, −4) and (33, −4), KNOWN, while 0.3 mm at 120 mm is OUT_OF_MODEL_SCOPE; trace bounds on
ON/OFF vs the far-field collection; reflectance removed, rebuild, rerun, synthetic test product.

## Run

```bash
os-optics-kit cases copy dmd-diffraction-orders --dest .
cd dmd-diffraction-orders
os-optics-kit cases patterns dmd-diffraction-orders --dest .
os-optics project run project.json --out-dir run
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40,6
python check_orders.py check --out checks
```

## Targets

| Target | Metric | Bound | Verified |
| --- | --- | --- | --- |
| `on_direction_u`, `on_direction_v` | `direction_cosine_u` / `_v` on `ON` | ± 1e-6 | 0, MET |
| `off_direction_u`, `off_direction_v` | `direction_cosine_u` / `_v` on `OFF` | ± 1e-6 | 0, MET |

No power target: behind the mirrors the trace states only upper bounds (`MODULATOR_DIFFRACTION_IN_ANALYSIS`), so it
stays INDETERMINATE; `modulator analyze --collection` gives far-field power.

## Baseline

os-optics 0.15.0, no catalog, vacuum: execution COMPLETED (`expected.json`). `cases verify` regenerates the
pattern (integers: a platform-independent SHA-256), checks it against `project.json`, then runs.

## Files

`project.json`, `patterns.json`, `expected.json`; `check_orders.py` (build, checks, figure); `README.md`,
`README.zh-CN.md`; `images.json` records `images/iso.png` and `images/order-map.png`.
