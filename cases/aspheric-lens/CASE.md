---
name: aspheric-lens
title: Even aspheres widen the field of a five-element lens, compared at f/15.6
summary: A 50 mm lens with an f/3.5 stop, evaluated with 1.6 mm radius beams (f/15.6). With even aspheres on four surfaces, light reaches the image plane at 25 deg half field; with spheres only, at 20 deg. Scalar diffraction MTF at every field and wavelength.
class: lens
domain: imaging, diffraction
provenance: self-built
publication: own-work
engine: 0.19.0
catalog: none
project: project.json
tools: summary
tags: aspheric, wide-field, design-comparison, mtf
license: MIT
---

## What it shows

Figures here are at f/15.6 (1.6 mm beam radius, launched to one beam radius, `image_space_na`
0.032), not at the f/3.5 stop (7.143 mm). On axis the Strehl ratio is 0.77–0.999; over the full stop
it is 0.006–0.042, spot 32–71 µm.

The value is the comparison. An all-spherical control, optimised over the field it can carry, loses
the image plane past 20°. At 10° its Strehl ratio is 0.023–0.139; the aspheric version at 12.5° holds
0.254–0.483. Full stop: spots 36–59 µm at 12.5° against 153–208 µm at 10°.

`in_model_scope: false` (`GAUSSIAN_ABERRATION_DOMINATED`) concerns the Gaussian model; 110 of 126
imaging quantities are KNOWN, the rest `GEOMETRIC_REGIME_NOT_MET`.

## Run

```bash
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics results imaging run --monitor image_plane --request imaging-request.json
```

## Targets

Nine `spot_rms_mm` targets on `image_plane` for the 1.6 mm beams, at most 0.05 mm, one per field and
wavelength (486 / 588 / 656 nm). Six are MET (on axis 1.00–5.42 µm, 12.5° 9.80–11.08 µm); the three 25° ones
are UNMET at 61.93–86.22 µm. Status FAIL comes from the model scope, not the targets.

## Baseline

os-optics 0.19.0, vacuum and lossless glass, as on 0.13.0: every value unchanged; execution COMPLETED (0.13.0: PARTIAL).
The spherical control (same stop, source, budget, imaging request) reports 114/126 KNOWN.

## Files

- `prescription.csv`, `input_prescription.csv`: optimised aspheric and input surface tables
- `project.json`, `expected.json`, `imaging-request.json`: Project, verdict, imaging request
- `studies/`: both tables, the optimize spec and `full-stop-request.json` (the f/3.5 stop filled).
  `data/engine-aspheric.json` is a historical 0.13.0 comparison.
- `README.md`, `README.zh-CN.md`; `images/` recorded in `images.json` (iso, section, MTF, Strehl, spot)
- `figures.py`: `python figures.py RUN --out images` draws the figures
