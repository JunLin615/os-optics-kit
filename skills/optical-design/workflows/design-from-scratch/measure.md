# Measure and revise the saved trial

Evaluate the saved Project with `tools/field-points.md`. Use the same stop, plane,
fields, lines and sampling for all comparisons. Here the observation named
`image` is 43.5 mm past the last vertex.

```sh
os-optics-kit field-points focus/trial/project.json --plane image --angles-deg 0,5 --wavelengths-nm 486,550,656 --mtf-frequencies 20 --out focus-fields
```

Open `focus-fields/field-points.json`. Check the input hash, chief-ray aim, plane
aperture, every point, line, direction and convergence flag. Missing or unconverged
samples cannot establish compliance. For PUPIL_UNDERSAMPLED increase
`--launch-grid` and recheck. The measurement uses a filled stop for diffraction
MTF and keeps the Gaussian spot diagnostic separate.

The weakest sample was sagittal at 5° and 486 nm (0.0113). Blue bends more strongly
in this model. Try a shorter common image distance to improve blue, checking the
cost at red. Copy `focus.json` to `revise.json`, changing only `image_distance_mm`
to 43.25. Rebuild and remeasure every sample.

```sh
os-optics-kit architecture revise.json --out revise
os-optics project check revise/trial/project.json
os-optics-kit field-points revise/trial/project.json --plane image --angles-deg 0,5 --wavelengths-nm 486,550,656 --mtf-frequencies 20 --out revise-fields
```

## Example handoff

Engine a5ef9ea, synthetic glass, no catalog. At 20 cycles/mm the lower of tangential
and sagittal optical MTF at each sample was as follows (rounded).

| Field | nm | 43.5 mm | 43.25 mm |
| --- | --- | --- | --- |
| 0° | 486 | 0.2964 | 0.7457 |
| 0° | 550 | 0.8165 | 0.7879 |
| 0° | 656 | 0.6363 | 0.1799 |
| 5° | 486 | 0.0113 | 0.1752 |
| 5° | 550 | 0.1920 | 0.4265 |
| 5° | 656 | 0.5640 | 0.6235 |

Both reports have 12 converged EXACT samples (launch grid 64), stop-aimed
fields and no plane widening. These are per-line values only. Retain
`revise/trial/project.json` for its better worst sample. EFL remains 45.000 mm.
Blue at 5° and red on axis fall below 0.30 in both directions. Even the blue
sagittal value of 0.29935 falls short. No Project target was assessed. The 550 nm probe had 96/96 direct pupil
arrivals, Gaussian truncation at the stop and unspecified bulk loss. Throughput
is unverified.

Include both input files and output directories with the Project, including
`architecture.json`, `trial/run/`, the evaluated Projects and imaging reports.
For further correction consider positive and negative powers with contrasting
dispersion, bend for off-axis errors and retest the same grid after recovery.
For a different brief evaluate its actual metrics, bounds and conditions.
