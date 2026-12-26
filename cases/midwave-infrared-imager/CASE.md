---
name: midwave-infrared-imager
title: A five-element 3-5 um imager with manufacturable element thicknesses
summary: Five-element 3-5 um imager with a front stop (not a cooled-detector design), EFL 100 mm, half field 3 deg, elements held to a 2-12 mm centre and 1.5-3 mm edge. Scalar diffraction MTF at the evaluated NA 0.060 (about F/8.3).
class: lens
domain: imaging, diffraction
provenance: self-built
publication: own-work
engine: 0.19.0
catalog: none
project: project.json
tools: summary
tags: mid-infrared, manufacturability, mtf
license: MIT
---

## What it shows

A five-element imager for 3-5 µm (Si, ZnSe, CaF2, Si, ZnSe), EFL 100 mm, half field 3°, at 3/4/5 µm, every
element held to a 2-12 mm centre and 1.5-3 mm edge thickness.

**This is not a cooled-detector design.** The aperture stop (Ø50 mm, F/2 by the stop) is at the front, ahead
of L1; a cooled MWIR camera needs its cold stop in image space near the focal plane. No window, cold filter or
detector is modelled; the 3° field (5.24 mm image height) matches no stated detector. For a cooled design start
from `cooled-mwir-imager`.

The launch disc is one beam radius wide, so the evaluated cone is the stop's near-axis core:
`image_space_na` 0.060 (about F/8.3), not 0.25. There the diffraction MTF, Strehl ratio and encircled energy
are reported; the geometric MTF is out of scope (`GEOMETRIC_REGIME_NOT_MET`). 4 and 5 µm are near
diffraction-limited; 3 µm is the residual of the thickness constraint.

## Run

```bash
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics results imaging run --monitor image_plane --request imaging-request.json
```

## Targets

`spot_rms_mm` on `image_plane` of the 6 mm waist beams, ≤ 0.05 mm, per field and wavelength: all nine MET,
0.0085-0.0436 mm. Status PASS (0.13.0: WARNING).

## Baseline

os-optics 0.19.0, vacuum and lossless glass, as on 0.13.0; execution COMPLETED (0.13.0: PARTIAL).
EFL 99.9878 mm. At NA 0.060, not at F/2: Strehl 0.908-0.982 at 4 and 5 µm, 0.315-0.514 at 3 µm; on axis
at 4 µm the MTF is 0.561 at 10.3 cycles/mm against a limit of 0.571.
The run leaves 89.5 % of the input in `UNTRACED_REFLECTION` (each uncoated face's Fresnel reflection;
Si at n=3.43 reflects 0.30 per face); imaging quantities are weighted by the transmitted amplitude.

## Files

- `prescription.csv`, `input_prescription.csv`: optimised and input surface tables
- `project.json`, `expected.json`, `imaging-request.json`: Project, verdict, imaging request
- `data/engine-midwave.json` holds historical 0.13.0 output.
- `README.md`, `README.zh-CN.md`; `images/` recorded in `images.json` (iso, section, MTF, spot,
  wavefront with Strehl)
- `figures.py`: `python figures.py RUN --out images` draws the figures
