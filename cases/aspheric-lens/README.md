# Even aspheres widen the field of a five-element lens, compared at f/15.6

[简体中文](README.zh-CN.md) · [Agent case sheet](CASE.md)

A five-element lens for the visible band (N-BK7, N-BK7, F2, N-BK7, F2) with a 50 mm focal length and
an f/3.5 stop, laid out for a 25° half field and evaluated at 486, 588 and 656 nm. Four surfaces
carry an even asphere: a conic plus an A4 term. To show what the aspheres buy, the same elements
were also optimised with every radius spherical, and both versions went through the engine under
identical conditions — same stop, same source, same budget, same imaging request.

**The aperture of the figures.** Each source is a collimated beam of 1.6 mm radius, and
`imaging-request.json` launches one beam radius (`launch_radius_beam_radii` 1.0). That lights 5 % of
the stop's area: the engine reports an on-axis `image_space_na` of 0.032, which is **f/15.6**. Strehl
ratios, spots, MTF and targets on this page are at f/15.6 unless a line says f/3.5. What is left of
them with the stop filled is under [At the full f/3.5 stop](#at-the-full-f35-stop).

![3D view: the nine field and wavelength sources, the five-element lens AS and the image plane](images/iso.png)

## The lens

![Section through the lens axis, true scale: the stop, L1–L5, the image plane and the traced rays](images/section.png)

The stop ahead of the first element has a 7.143 mm semi-diameter (14.29 mm across), which makes the
50 mm lens f/3.5 when light fills it. The aspheric terms sit on S1 and S3 (the fronts of the first
two elements) and on S9 and S10 (both faces of the last one):

| surface | role | conic | A4 |
| --- | --- | --- | --- |
| S1 | front of L1 | −1.7752 | 2.064e−06 |
| S3 | front of L2 | 42.8691 | −9.612e−06 |
| S9 | front of L5 | 9.6022 | −2.047e−06 |
| S10 | back of L5 | 4.0369 | 4.320e−06 |

The A4 terms do real work: at the 19.98 mm clear radius of S10, A4·r⁴ is 0.689 mm, more than half
the 1.17 mm sag of the base conic there, and it trims the outer zone where the spherical version
cannot.

## What the aspheres buy

![Diffraction MTF of the even-asphere version at 12.5° and f/15.6](images/mtf.png)

| at f/15.6 | even-asphere version | spherical control |
| --- | --- | --- |
| half field | 0, 12.5, 25° | 0, 10, 20° |
| Strehl on axis | 0.773 / 0.999 / 0.952 | 0.505 / 1.000 / 0.948 |
| Strehl off axis | **0.254 / 0.416 / 0.483** | 0.023 / 0.065 / 0.139 |
| ray spot off axis | **9.87–11.32 µm** | 23.70–36.59 µm |
| sources on the plane | 9/9, 14 quantities each | 9/9, 14 quantities each |
| KNOWN quantities | 110 of 126 | 114 of 126 |

![Strehl ratio against field at f/15.6, even-asphere version](images/strehl.png)

The spherical control holds its first field only out to 20° — past that its rays stop reaching the
image plane at all — and at its 10° off-axis field its Strehl ratio is only 0.023–0.139. The aspheric
version holds 0.254–0.483 at 12.5°, a field 25 % further out. On axis the two are
close at 588 and 656 nm and the aspheric version is better at 486 nm (0.773 against 0.505); the large
difference is in the outer field.

The control also pays by hiding in near-plane surfaces: to hold 20° it drives S4 to R = 443 mm and
S10 to R = −794 mm. The aspheric version keeps every radius between −96 mm and +173 mm.

![Ray spot radius per field and wavelength at f/15.6, even-asphere version](images/spot.png)

## At the full f/3.5 stop

`studies/full-stop-request.json` is the same request with a launch disc of 4.7 beam radii, so the
stop itself bounds the light (on-axis `image_space_na` 0.141, f/3.5). Both versions keep the image
plane at their paraxial focus for 588 nm. RMS ray spots in µm at 486 / 588 / 656 nm:

| | even-asphere version (0, 12.5, 25°) | spherical control (0, 10, 20°) |
| --- | --- | --- |
| f/15.6, on axis | 5.72 / 0.75 / 3.72 | 9.46 / 0.42 / 3.60 |
| f/15.6, middle field | 11.3 / 9.9 / 10.6 | 36.6 / 27.6 / 23.7 |
| f/15.6, edge field | 84 / 72 / 61 | 142 / 133 / 129 |
| f/3.5, on axis | 32.3 / 58.4 / 71.3 | 77.6 / 38.0 / 22.0 |
| f/3.5, middle field | 36.3 / 48.9 / 58.7 | 208 / 169 / 153 |
| f/3.5, edge field | 368 / 284 / 235 | 440 / 399 / 380 |

The advantage in the outer field holds: at 12.5° the aspheric spot is 2.6 to 5.7 times smaller than
the control's at 10°. On axis neither wins: the aspheric version is better at 486 nm, the control
at 588 and 656 nm. At the edge field 62–82 % of the light that passes the stop
reaches the image plane, against 66–68 % for the control.

Neither version is a corrected f/3.5 lens. On axis the aspheric one has 1.0–2.5 waves RMS of
wavefront error and a Strehl ratio of 0.006–0.042; at 25° the wavefront varies too fast for the ray
grid and the engine declines the diffraction quantities (`PUPIL_UNDERSAMPLED`).

## Reading the engine's verdict

Verified with os-optics 0.19.0: every target and imaging quantity equals its os-optics 0.13.0 value. The Project
states vacuum (`environment.pressure_pa` 0) and lossless glass (`absorption_coefficient_per_mm` 0), the medium and
glass of that first record; os-optics 0.14 would otherwise use standard air and leave the power through the glass
unknown. The execution is COMPLETED: os-optics 0.14 no longer lets the untraced-light probe, which still runs out
of its budget (`max_trace_steps` from os-optics 0.16, `max_paths` before), make the run PARTIAL.

The run status is **FAIL** and `in_model_scope` is **false**, and neither is a statement about the
optics. The engine files two findings:

- `GAUSSIAN_ABERRATION_DOMINATED`: *"the Engine's pupil rays spread 4.65 times as wide as an
  aberration-free beam with this Gaussian envelope can (… limit 2): the beam is aberration dominated
  and its Gaussian metrics are not valid"*. A 25° wide-field lens is not a Gaussian-beam system;
  this finding says the Gaussian model does not describe it. It is not a quality measure.
- `GAUSSIAN_SEVERE_TRUNCATION`: *"aperture truncates 0.1462 of the beam power"* at L5's rear face,
  where the outermost field's beam meets the ground edge.

What the engine does still report is the imaging chain:
`results imaging` returns 14 quantities for each of the nine sources, and **110 of the 126 are
KNOWN** — image-space NA, ray spot, wavefront RMS and PV, Strehl ratio, tangential and sagittal
diffraction MTF with its limit, and the 50 % / 80 % encircled radii. The 16 it declines are the
`geometric_mtf_*` pair of eight fields, with the reason `GEOMETRIC_REGIME_NOT_MET`: *"diffraction sets
the MTF here: read mtf_tangential"* (the wavefront error, 0.0797 waves RMS on axis at 486 nm, is
below one wave). That is the same boundary the [mid-wave infrared case](../midwave-infrared-imager/README.md)
shows from the other side: where diffraction sets the image, as at f/15.6 here, the ray-based MTF has
no meaning.

The nine targets are `spot_rms_mm` at 0.05 mm: six MET (on axis 1.00–5.42 µm, 12.5° 9.80–11.08 µm)
and three UNMET at 25° (61.93–86.22 µm). `expected.json` records that verdict as it stands. The
targets read the spot of the run's own trace of the 1.6 mm beams; the table and the spot figure read the ray spot of
`results imaging`, which launches its own ray grid (`imaging-request.json`), so the two sets of
numbers differ slightly.

## Reproducing it

```bash
os-optics project check project.json
os-optics project run project.json --out-dir run
os-optics results targets run
os-optics results imaging run --monitor image_plane --request imaging-request.json
os-optics results imaging run --monitor image_plane --request studies/full-stop-request.json
os-optics view run --no-browser --snapshot views --views iso --size 960x540
os-optics view run --no-browser --snapshot views --section ALL --size 1600x700
python figures.py run --out images
```

The 3D view and the section are the engine's snapshots of a run of `project.json` (the two `os-optics view`
lines above, with the recorded options; in a kit checkout `os-optics-kit cases images aspheric-lens`
re-renders them exactly as recorded in `images.json`).
`figures.py` draws the MTF, Strehl and spot figures from that run with the same `results imaging` call
(matplotlib comes with `pip install "os-optics-kit[plot]"`); the spherical control has no Project in
this case, so its numbers stay in the tables above. To run it, put the surfaces of
`studies/spherical-control.csv` into `project.json`, turn the off-axis sources about
the centre of the stop to 10 and 20° and move the image plane to x = 91.7331 mm: that Project repeats the
control's recorded values and gave its f/3.5 rows.
The full-stop request takes about 4 GB of memory and several minutes.
The same curves as a table with their status, one figure per field and wavelength:
`os-optics-kit mtf run --monitor image_plane --request imaging-request.json --out mtf`.

`data/engine-aspheric.json` preserves the historical os-optics 0.13.0 comparison of both designs, including
the original states, reasons and messages. Current case verification uses `expected.json` independently of this
record. `studies/aspheric.csv` and
`studies/spherical-control.csv` are the two surface tables; `prescription.csv` is the aspheric one, and
`input_prescription.csv` is the input prescription, without the stop row.

`studies/optimize-aspheric.json` is an `os-optics-kit optimize` spec on this Project: five surface and image-plane
variables, the nine spot targets as objectives, the paraxial EFL held at 50 ± 0.25 mm, glass at least 3 mm thick and
the vignetting bounded (the spot RMS counts arriving rays only). It runs in about five minutes (150 engine
evaluations); the kit's optimization guide compares its two solvers on it:

```bash
os-optics-kit optimize studies/optimize-aspheric.json --out opt
```

The surface table imports directly:

```bash
os-optics project import-prescription prescription.csv --model-id AS
```
