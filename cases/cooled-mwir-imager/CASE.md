---
name: cooled-mwir-imager
title: A cooled 3-5 um imager with the cold stop as its aperture stop
summary: Four-element F/2 imager for 3-5 um, EFL 100 mm, half field 1.76 deg on a 320x256, 15 um detector. Its aperture stop is the detector's 10 mm cold stop, 20 mm (CSH) before the focal plane, behind a Si window and cold filter.
class: lens
domain: imaging
provenance: self-built
publication: own-work
engine: 0.19.0
catalog: none
project: project.json
tools: summary
tags: mid-infrared, aperture-stop, detector, full-aperture
license: MIT
---

## What it shows

A direct (non-reimaging) cooled layout: L1 Si, L2 ZnSe, L3 CaF2, L4 sapphire, then the dewar: a 1 mm Si
window (warm), a 0.5 mm Si cold-filter substrate and the cold stop, a 10 mm opening in a plate to the 12 mm
shield wall, CSH = 20 mm in front of the focal plane. Detector: 320 x 256, 15 um pixels, half diagonal
3.073 mm, so half field atan(3.073/100) = 1.76 deg.

- **F# = CSH / D = 20 / 10 = 2.** The entrance pupil is the cold stop's image: Ø49.8 mm (`system_aperture`
  `FLOAT_BY_STOP`), so EFL / EPD = 2.0.
- **The pupil is virtual, 411 mm behind L1**, about EFL² / CSH = 500 mm beyond the front focal point. The chief
  ray of 1.76 deg crosses L1 12.6 mm off axis, so L1 is Ø73 mm for a 50 mm beam: the price of a direct layout.
- **Every field fills the stop.** Each source aims through the pupil centre; its 25.9 mm waist puts the outer
  ring past the stop, so the targets read the F/2 cone. Equal-power rays make the spots source-power weighted
  (Gaussian, rim ≈16 %): ~10-20 % below uniform-pupil RMS.

## Run

```bash
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics project pupil project.json --source SRC_f1p76deg_4000nm
os-optics results imaging run --monitor focal_plane --request imaging-request.json
```

## Targets

`spot_rms_mm` on `focal_plane`, ≤ 0.020 mm, per field (0, 1.25, 1.76 deg) and wavelength (3, 4, 5 um):
all nine MET, 0.0034-0.0157 mm (4 um worst).

## Baseline

os-optics 0.19.0. EFL 100.01 mm at 4 um. `results imaging`, stop filled: image-space NA 0.239-0.242,
Strehl 0.67-0.92 at 3 and 5 um, 0.10-0.32 at 4 um. These four materials leave a secondary spectrum: 4 um
focuses 0.08 mm behind 3 and 5 um, beyond the ±0.032 mm depth of focus at F/2.

Status `OUT_OF_MODEL_SCOPE`: beams this wide have no valid Gaussian state at these surfaces
(`GAUSSIAN_SURFACE_TOO_STRONG`); spots and imaging come from the traced pupil rays and stay valid.
`BULK_LOSS_NOT_ESTABLISHED` for all four materials; the faces are uncoated.

## Files

- `prescription.csv` (with its four Sellmeier materials), `project.json`, `expected.json`
- `imaging-request.json`: the launch disc that fills the cold stop
- `README.md`, `README.zh-CN.md`; `images/` recorded in `images.json`
