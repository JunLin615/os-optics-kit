# A cooled 3-5 µm imager with the cold stop as its aperture stop

English · [简体中文](README.zh-CN.md) · [Agent case sheet](CASE.md)

A four-element F/2 imager for 3-5 µm in front of a cooled detector, laid out the way a direct (non-reimaging)
cooled camera has to be: **the aperture stop is the detector's cold stop**, in image space, and the F-number,
the entrance pupil and the size of the front element all follow from where that stop sits.

![3D view: the nine field and wavelength sources, the four lenses, the dewar window, the cold filter, the cold stop and the focal plane](images/iso.png)

| | |
| --- | --- |
| Band | 3-5 µm, traced at 3.0, 4.0 and 5.0 µm |
| EFL | 100.01 mm at 4 µm |
| Detector | 320 × 256, 15 µm pixels: 4.80 × 3.84 mm, half diagonal 3.073 mm |
| Field | half field 1.76° = atan(3.073 / 100), evaluated at 0, 1.25 and 1.76° |
| Cold stop | Ø10.0 mm opening, CSH = 20.0 mm in front of the focal plane |
| Focal ratio | F/2 = CSH / D; entrance pupil Ø49.8 mm |
| Dewar | 1.0 mm Si window (warm), 9 mm gap, 0.5 mm Si cold-filter substrate, 0.5 mm, cold stop |

## The layout

![Section through the lens axis, true scale: L1-L4, the window L5, the cold filter L6, the cold stop and the focal plane](images/section.png)

| element | material | R1 / R2 (mm) | centre thickness | clear radius | role |
| --- | --- | --- | --- | --- | --- |
| L1 | Si | 294.48 / 370.46 | 10.85 mm | 36.6 mm | weak positive meniscus |
| L2 | ZnSe | 84.41 / 166.75 | 9.30 mm | 33.7 mm | carries most of the power |
| L3 | CaF2 | -88.70 / -83.72 | 12.00 mm | 30.7 mm | thick meniscus, near zero power |
| L4 | sapphire | 281.35 / 228.01 | 3.24 mm | 24.3 mm | weak negative: colour |
| L5 | Si | flat | 1.00 mm | 12.0 mm | dewar window, warm |
| L6 | Si | flat | 0.50 mm | 8.0 mm | cold-filter substrate |

The cold stop is a 5 mm radius opening in a plate that reaches the 12 mm cold-shield wall: light outside the
opening is blocked, not passed around it.

## Why the stop decides the rest

**The focal ratio follows from the stop and its distance.** With the stop in the converging beam and nothing
refracting behind it, the axial cone that fills a Ø10 mm opening 20 mm from focus has F# = CSH / D = 2.0. The
engine's first-order image of that stop (`system_aperture` with `FLOAT_BY_STOP`, `os-optics project pupil`) is
an entrance pupil of Ø49.8 mm, so EFL / EPD = 2.0 from the other side.

**The entrance pupil is virtual and far away.** By Newton's equation, a stop CSH in front of the rear focal point
images to EFL² / CSH = 500 mm beyond the front focal point. The engine puts the pupil 411 mm behind L1 (the front
focal point is 86.5 mm in front of it). Every off-axis beam therefore crosses L1 displaced: the 1.76° chief ray
at 12.6 mm, so L1 is Ø73 mm for a Ø50 mm beam. This is the price of a direct cooled layout, and the reason a
wider field uses a relay that puts a real pupil image on the cold stop.

**The window is warm, the filter is cold.** The window is the vacuum boundary of the dewar and lies in front of
the cold stop; the cold-filter substrate is modelled 0.5 mm in front of the cold-stop plate. Both are flat Si plates in the converging
beam, so they are in the traced path and the design focuses through them.

## What the engine reports

Each source is aimed along its chief ray through the pupil centre, with a 25.9 mm waist: the engine's
equal-power pupil rings then reach the rim of the real pupil and the outermost ring falls on the stop plate. The
spot targets therefore measure the whole F/2 cone at every field, not a paraxial core. Each ray carries an equal
share of the source power, so the rays are denser where the Gaussian beam is brighter (at the pupil rim its
intensity is about 16 % of the centre's): the spot RMS values weight the pupil by source power and read roughly
10-20 % below those of a uniformly filled pupil.

| field | 3 µm | 4 µm | 5 µm |
| --- | --- | --- | --- |
| 0° | 3.4 µm | 15.7 µm | 4.3 µm |
| 1.25° | 5.0 µm | 13.3 µm | 5.7 µm |
| 1.76° | 7.3 µm | 13.0 µm | 8.2 µm |

All nine `spot_rms_mm` targets (≤ 0.020 mm) are MET. `results imaging` with `imaging-request.json`, whose launch
disc is wider than the pupil so the cold stop alone bounds it, measures the full aperture:

| quantity | 3 µm | 4 µm | 5 µm |
| --- | --- | --- | --- |
| image-space NA | 0.240-0.242 | 0.239-0.241 | 0.240-0.242 |
| Strehl ratio | 0.67-0.86 | 0.10-0.32 | 0.84-0.92 |
| spot RMS radius, uniform pupil | 3.9-7.8 µm | 14.6-17.6 µm | 5.0-9.0 µm |

The NA, sin(atan(5 / 20)) = 0.243 for the paraxial cone, confirms that the cold stop is the aperture stop.

**4 µm is the residual.** Si, ZnSe, CaF2 and sapphire correct the primary colour but leave a secondary spectrum:
3 and 5 µm come to focus together while 4 µm focuses about 0.08 mm behind them, beyond the ±0.032 mm depth of
focus at F/2 and 4 µm. Removing it needs a material with a different partial dispersion; this case keeps the four
the catalog publishes across the band and states the cost.

The run status is `OUT_OF_MODEL_SCOPE`: beams of 26 mm radius have no valid Gaussian state at these curvatures
(`GAUSSIAN_SURFACE_TOO_STRONG`), so the engine withholds the Gaussian beam metrics. The spots and the imaging
quantities come from the traced pupil rays and remain valid. Every material reports `BULK_LOSS_NOT_ESTABLISHED`:
the catalog's 3-5 µm records carry dispersion but no measured absorption, and the faces are uncoated, so
transmitted power is an upper bound.

## Reproducing it

```bash
os-optics project check project.json
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics project pupil project.json --source SRC_f1p76deg_4000nm
os-optics results imaging run --monitor focal_plane --request imaging-request.json
os-optics view run --no-browser --snapshot views --views iso --size 960x540
os-optics view run --no-browser --snapshot views --section ALL --frame=scene --size 1200x420
```

The two images are the engine's snapshots of a run of `project.json`; in a kit checkout
`os-optics-kit cases images cooled-mwir-imager` renders them as recorded in `images.json`. `prescription.csv`
carries the four materials' Sellmeier coefficients (copied from the public optical catalog), so it imports
without a catalog:

```bash
os-optics project import-prescription prescription.csv --model-id prescription --glass-source inline
```
