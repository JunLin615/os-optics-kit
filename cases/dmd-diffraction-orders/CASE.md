---
name: dmd-diffraction-orders
title: Diffraction orders of a generic micromirror device
summary: A 532 nm beam meets a generic 1920 x 1080, 7.56 µm, ±12° DMD at 24° along its tilt diagonal. On and off light follow the law of reflection; the orders of 4-on/4-off stripes match an independent array-factor computation, and a moved aperture collects them.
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
(BINARY, `dmd-stripes.npy` regenerated from `patterns.json`). `check_orders.py` checks all-on/all-off directions
(law of reflection, < 1e-6°), the ten strongest orders (grating equation 1e-9; powers within 1 % of a plane-wave
array factor × tilted-mirror envelope; strongest (32, −4) 0.24998 vs 0.25002), a 0.3 mm aperture moved across
(32, −4) and (33, −4) (0.1 %), an absorbing plane refused, reflectance removed with `set_value` (absolute powers
bounded, relative equal), a rerun and a switch to a synthetic test product.

## Run

```bash
os-optics-kit cases copy dmd-diffraction-orders --dest .
cd dmd-diffraction-orders
os-optics-kit cases patterns dmd-diffraction-orders --dest .
os-optics project run project.json --out-dir run
os-optics-kit modulator analyze run --device DMD --orders 8,1 --max-order 40
python check_orders.py check --out checks
```

## Targets

| Target | Metric | Bound | Verified |
| --- | --- | --- | --- |
| `on_power`, `off_power` | `power_W` on `ON` / `OFF` | ≥ 0.4008 mW | 0.4048 mW, MET |
| `on_direction_u`, `off_direction_u` | `direction_cosine_u` | ± 1e-6 | 0, MET |

Light the gaps and mirrors do not reflect has no stated fate, so plane powers are lower bounds.

## Baseline

os-optics 0.15.0, no catalog, vacuum: execution COMPLETED (`expected.json`). `cases verify` regenerates the
pattern (integers: a platform-independent SHA-256), checks it against `project.json`, then runs.

## Files

`project.json`, `patterns.json`, `expected.json`; `check_orders.py` (build, checks, figure); `README.md`,
`README.zh-CN.md`; `images.json` records `images/iso.png` and `images/order-map.png`.
