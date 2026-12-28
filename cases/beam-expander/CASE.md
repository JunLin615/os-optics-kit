---
name: beam-expander
title: Catalog beam expander: swap a lens, sweep its spacing, restore collimation
summary: Two catalog plano-convex lenses (50 and 100 mm) expand a 780 nm Gaussian beam from a 1 mm waist radius to 1.99622 mm in air. Swap L2 for a 100.3 mm fused-silica lens, sweep its position and apply the best shift.
class: free-space
domain: gaussian-beam
provenance: self-built
publication: own-work
engine: 0.19.0
catalog: 2026-12-03.1
project: project.json
tools: candidates, edit, sweep, compare, plot, report
tags: beam-expander, lens-swap, parameter-sweep, edit-by-id
license: MIT
---

## What it shows

Standard air (20 °C, 101325 Pa) matches the N-BK7 index reference. At fixed spacing (152.841 mm), vacuum gives
1.97410 mm, UNMET. Swapping L2 in air drops the waist to 1.4420 mm (exit 1) while `output_beam_radius` stays MET.
Five of twelve shifts meet both size targets. The closest waist is 1.99691 mm at +0.54 mm. Fused-silica bulk loss
is unspecified, so power and validation status after the move remain UNKNOWN.

## Run

For `candidates`, select 2026-12-03.1 with `os-optics catalog use 2026-12-03.1` if a different release is active after sync.

```bash
os-optics catalog sync --release 2026-12-03.1
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics-kit candidates --category LENS --form PLANO_CONVEX_LENS --wavelength-nm 780 \
  --range focal_length_mm=95..105 --range outer_diameter_mm=12.7..12.7 --near focal_length_mm=100 --limit 8
os-optics-kit edit project.json --edits studies/beam_expander_swap_l2.json --out swapped.json --run swapped-run
os-optics-kit sweep studies/beam_expander_l2_sweep.json --base swapped.json --out l2-sweep
os-optics-kit plot sweep l2-sweep --y target:expanded_waist
os-optics-kit edit swapped.json --edits studies/beam_expander_move_l2.json --out final.json --run final-run
os-optics-kit compare run swapped-run final-run --project final.json --out compare
os-optics-kit report l2-sweep --project final.json --plots l2-sweep/plots --changes swapped.changes.json
```

## Targets

| Target | Metric | Plane | Bound | Verified |
| --- | --- | --- | --- | --- |
| `expanded_waist` | `waist_radius_x_mm` | `output` | 1.99612 mm ± 1 % | 1.99622 mm, MET |

## Baseline

os-optics 0.19.0, catalog 2026-12-03.1. Run PASS. N-BK7 loss covers 780 nm. Output power is BOUNDED
(0.959898 mW traced, 0.960318 mW upper bound). Run `os-optics-kit cases verify beam-expander` to compare.

## Files

- `project.json`, `expected.json` and the swap, sweep and move in `studies/`.
- `README.md`, `README.zh-CN.md` and the views in `images/` recorded in `images.json`.
