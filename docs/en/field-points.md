# Field points from a Project

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/field-points.md)

`os-optics-kit field-points` evaluates stated field points of a native Project at a
fixed image plane: field angles, object heights or real image heights. For each
point it reports the chief ray's hit point, image height and angle on the plane,
a first-order comparison and, on request, the tangential and sagittal optical MTF
of each spectral line from the Engine's imaging analysis, with sampled field minima.
The input Project is never modified.

## Run

```bash
os-optics-kit field-points project.json --plane image_plane --out fp \
    --angles-deg 0,5,10 --mtf-frequencies 20,40 --launch-grid 128
```

- **Field kind**, one per request: `--angles-deg` (ANGULAR, degrees from the
  reference axis), `--object-heights-mm` (OBJECT_HEIGHT, finite object only) or
  `--image-heights-mm` (IMAGE_HEIGHT, the real chief-ray height on the plane,
  solved). Giving two refuses with `FIELD_KIND_MIXED`. `--expect-field-kind KIND`
  refuses a request of another kind (`FIELD_KIND_MISMATCH`): pass the kind the
  Project's documentation states, so an angle is never read as a height.
- **Direction**: `--azimuth-deg` (default 0) is the field direction in the plane's
  (u, v) axes, measured from +u toward +v. An ANGULAR beam is turned toward it, so
  a lens of positive power images it on that side; an OBJECT_HEIGHT object point
  moves along it, and its real, inverted image lies on the opposite side.
- **Reference source**: `--source SRC` names the source on the optical axis (the
  Project's only source by default). Its emission axis is the request's optical
  axis. By default the field points use its spectral lines. Reordering the same
  lines with `--wavelengths-nm` preserves each wavelength's power. A different set
  shares the total power equally. Set `--chief-ray-wavelength-nm` to keep the same
  chief ray wavelength across permutations. The first line is the default.
- **Configurations**: a Project that declares configurations needs
  `--configuration ID` (`CONFIGURATION_REQUIRED` lists them, `CONFIGURATION_UNKNOWN`
  refuses an id that is not one of them); that configuration
  is flattened with the Engine's configured Project.
- **MTF plane**. Read `conditions.mtf_image_plane` in `field-points.json`. The default
  `BEAM_NORMAL` plane is perpendicular to each line’s image-space beam axis. Off axis,
  its tangential frequency scale can differ from the detector’s. Check `os-optics schema imaging-request` first.
  Engine 0.19 lacks `image_plane`. When the schema supports it, for the fixed detector
  plane save `{"image_plane": "OBSERVATION"}` as `detector.json` and add
  `--imaging-request detector.json` to the MTF command. Without MTF the field is null.
- **MTF**: `--mtf-frequencies F,..` (cycles/mm) runs one imaging analysis on the
  evaluated Project (32 field points per call). `--launch-grid`, `--no-convergence`
  and `--imaging-request FILE` (any other key of `os-optics schema imaging-request`)
  set the pupil sampling; the command sets the fields, lines, frequencies and the
  chief ray's crossing itself. The imaging analysis is the expensive step: one
  unpolarized line of the 30-surface Yutong P2b lens at the default launch grid
  (64, refined to 128) takes about 13 minutes here, the field-point geometry of
  eleven points 2 minutes.
- **Files**: `--out DIR` must be new or empty (`--overwrite` replaces this
  command's files). `--overwrite` also removes the run and the imaging documents that
  an earlier `field-points` left there, even when the new request writes none, so
  `mtf DIR/run` never reads an earlier request. They are recognized by what the
  earlier report or evaluated Project recorded; any other file stays, including
  your own `run/`, `imaging.json` or notes inside `DIR/run`. `--write-run` also writes the evaluated run `DIR/run`, which
  `os-optics-kit field`, `fans` and `mtf` read; it is a full run (minutes on a large
  lens).

## Rigid focus at several distances

```bash
os-optics-kit field-points objective.json --source SRC --plane sensor --out table \
    --image-heights-mm 0,1,2 --objective IRIS,L --focus-range-mm=-0.1,2 \
    --focus-distances-mm 100,1000,5000,inf --focus-shifts-mm auto,auto,auto,0 --working-f
```

In this example the diaphragm `IRIS` and lens `L` move together toward the object for
a positive shift. The first three rows solve for nominal focus. The last row measures
the input position at infinity. Omit `--focus-shifts-mm` to solve every row. Use a
centred, rotationally symmetric system along design +Z. List the entire moving front
objective. Keep any fixed parallel cover in a separate component. The sensor pose
remains unchanged. Measure each distance from the shifted first optical vertex,
excluding a preceding diaphragm.

Automatic focus minimizes axial geometric RMS radius. The Engine traces equal-area
physical stop rings (`--focus-rings`, default 32 per line) weighted by spectral line
powers. In air behind the objective and fixed parallel plates, each intercept changes
linearly with shift. The weighted mean squared radius gives a quadratic with one
stationary point. Fresh traces check the minimum and both sides at `--focus-check-mm`
(default 0.001 mm) against its prediction. A clipped ring or an out-of-range or
unverified minimum leaves the row incomplete. The checks concern the axial optical
path. They do not certify mechanical clearance or continuous pupil transmission.

Read `focus-table.json` for the distance, nominal shift, RMS radius, two-sided checks,
travel span and links to each positioned Project and field report. The command
re-aims the requested image heights together at that distance. A prescribed position
has no minimum claim. Tolerance compensation stays separate in the tolerance study.

A finite point at a zero-offset Gaussian waist defines the chief-ray geometry and
the physical pupil trace. The Gaussian imaging grid there launches parallel rays.
For such rows `spot.basis` is `GAUSSIAN_PROBE_ONLY`. Requested MTF samples remain
unavailable with `FINITE_PUPIL_REQUIRED` and the table is incomplete. Read
`nominal.rms_radius_mm` for the physical stop result.

## Aperture measurements and sampled field

`--working-f` works with a single state or a focus table. In `field-points.json` the
`working_f` entry separates EFL divided by paraxial entrance diameter from the
geometric working f-number, 1/(2 image-space NA). Trace both Y semi-diameters at
the chief wavelength to twice the projected stop radius. Refine the first clear-to-
blocked boundary and verify the surface sequence against the axial ray. A missing
bracket, sampled hole or asymmetric result leaves the rim unresolved.
The lens may lie along any straight design axis, such as the +X of a lens record. A
glass that states no bulk loss does not matter: no power is read. The focus table still
needs the axis on design +Z.
`field_domain.samples` pairs the actual angle, image height and CRA. The `sampled_max_*`
values include hits measured on a widened plane. The `in_aperture_max_*` values use only
the samples within the original active area. Neither estimates a continuous limit. At infinity
`distortion_pct` compares each chief ray on the paraxial focal plane with EFL tan(angle).
`image_plane_distortion_pct` uses the measured height on the selected observation plane
with that same reference and includes any defocus. Both give signed percentages.
A finite conjugate uses the magnification comparison only.

To compare saved axial EFNO samples add `--efno-csv rim.csv --efno-version VERSION
--prescription-sha256 DIGEST --efno-wave-index 1 --efno-field-index 1`. Supply the
external prescription digest, field and line mapping. Wave index zero leaves the
external wavelength unspecified. The reader selects the same distance and nominal
shift (zero in a standalone Project), preserves every sampling and readback, and
reports successive changes separately from the geometric f-number. Missing sampling
readbacks remain unverified. An unmatched operand leaves the report incomplete
with an `efno_error` and preserves the native measurements.

## Method

A field point is a copy of the reference source **turned** about a design-frame
axis across the beam (`reference axis x field direction`) and placed so that its
chief ray, the beam-centre ray the Engine traces, crosses the centre of the
aperture stop. All points are extra source components of one evaluated Project,
which is the input (flattened) with its other sources and its targets removed;
one evaluation and one imaging call cover them. Field points are not
configurations: in a lens Project configurations are design states.

- **Object conjugate** follows a declared `FINITE` system aperture at zero waist
  offset, with the object at the source origin. Otherwise, within one Rayleigh range
  of the source origin the rays leave nearly parallel, so the object is at
  infinity; a waist at least ten Rayleigh ranges upstream is a point object at the
  waist. Anything between is refused (`CONJUGATE_UNDETERMINED`). The numbers are in
  `conditions.conjugate`. An object height at infinity is refused
  (`OBJECT_AT_INFINITY`).
- **Ray aiming**: three probe chief rays give a paraxial entrance-pupil estimate;
  each point then starts with its chief ray through that estimate and its lateral
  offset (ANGULAR) or aim point (OBJECT_HEIGHT) is corrected until the chief ray
  crosses the stop plane within `--aim-tolerance-mm` (default 0.001 mm) of the stop
  centre. The crossing is read from the Engine's chief-ray segments, so nothing is
  added to the evaluated Project. Aiming evaluations trace the chief-ray line of
  each point alone, linearly polarized: a chief ray's path does not depend on the
  polarization or on the other lines. Without an aperture stop, `--pivot-mm X,Y,Z`
  turns the points about that point instead (`aim: NOT_AIMED`); without either the
  command refuses (`NO_APERTURE_STOP`).
- **Image heights** are measured on the plane from the on-axis chief ray's hit
  point. An IMAGE_HEIGHT request solves the angle (object at infinity) or object
  height (finite object) from the first-order guess until the height is within
  `--height-tolerance-mm` (default 1e-4 mm). When a solved chief ray does not reach
  the plane through the on-axis surfaces, the solve steps back towards the last one
  that did. A height beyond the field ends there: `reason` is why the chief ray was
  lost (`NO_ARRIVAL`, `CHIEF_RAY_PATH_DIFFERS`) and `message` gives the largest
  height reached with its angle or object height. An on-axis point is always traced
  (a requested zero, or `FP_AXIS`).
- **Plane aperture**. An omitted or null aperture leaves the plane unbounded during
  aiming and evaluation. Both aperture fields in the report are then `null`, and
  every hit is within the active area. For a bounded plane, aiming temporarily widens
  the active area. The evaluated Project widens it only if needed to hold the field
  points (`plane.widened`), keeping the pose unchanged.
  `within_declared_aperture` says, per point, whether the declared plane holds it.
- **Trace budget**: the input's compute budget was set for its own sources. When the
  field points' chief-ray paths need more, the evaluated Project raises `max_paths`
  and `max_trace_steps` to twice their need (`derivation.compute_budget`), so the
  Engine traces every field point before their reflections. `evaluated.execution` is
  the Engine's execution record; a line a budget still left untraced reads
  `TRACE_BUDGET_EXHAUSTED`.
- **First-order comparison** (`FIRST_ORDER_COMPARISON`, not a distortion figure):
  object at infinity, `f tan(theta)` with the EFL of the Engine's paraxial analysis
  of the elements on the reference axis at the chief-ray wavelength, and the
  paraxial focus's distance from the plane; finite object, the height of the paraxial
  chief ray, `|chief_ray_magnification| h`. That is `A + B u`, with the paraxial ABCD
  from the object plane to the plane and `u` the chief ray's slope per mm of object
  height through the entrance pupil, so it holds on a defocused plane too.
  `magnification` (A alone) equals it on the object's paraxial image;
  `paraxial_image_from_plane_mm` says how far that lies from the plane (positive:
  beyond it, null: at infinity). With the entrance pupil unknown (a probe chief ray
  missed the stop), a plane that is not the paraxial image has no reference
  (`PLANE_NOT_CONJUGATE`). When the paraxial analysis is refused the reference is
  null with its reason.
- **MTF**: per point, line, direction and frequency, read through the kit's
  imaging reader, never interpolated: `value`, `status`, `value_kind`, `reason`,
  `converged`, `model_basis`. Only `EXACT` values (state `KNOWN`, converged,
  in-model) count as confirmed.

## Read the results

Stdout is one compact JSON document; its `files` (and each focus row's `fields`) are
paths under `--out` that open from the working directory. File names inside
`field-points.json` are relative to its own directory.

`field-points.json` (schema `os-optics-kit.field-points` v1):

- `input`: `path`, `sha256` of the bytes as read, `sha256_lf` (after CRLF -> LF),
  the Engine's `project_hash`, `engine_input_hash`, `catalog_version`, and
  `configuration_id`.
- `evaluated`: `evaluated-project.json` with its hashes, the Engine's `execution`
  record and `derivation` (removed sources and targets, added sources with their
  poses, `spectrum` with the reference's declared emission, the copies' evaluated one
  and the rule `REFERENCE_LINES` or `EQUAL_SHARES`, the plane's declared and
  evaluated aperture, the compute budget); `engine` version and build.
- `conditions`: field kind and unit, azimuth and field direction, `requested` (in
  request order), conjugate, reference source facts (its axis, the plane normal,
  its chief ray's hit and stop offset), chief-ray wavelength, lines and their
  powers, frequencies, the imaging request, the aim (`pupil_magnification`,
  `entrance_pupil_from_stop_mm`) and the first-order reference.
- `points[]`: `status` (`EVALUATED` or `NOT_EVALUATED` with `reason`: `NO_ARRIVAL`,
  `OUTSIDE_PLANE`, `STOP_NOT_REACHED`, `CHIEF_RAY_PATH_DIFFERS`, `AIM_NOT_CONVERGED`,
  `HEIGHT_NOT_REACHED`, `TRACE_BUDGET_EXHAUSTED`), `field` (angle, object height), `pose`, `chief_ray`
  (`image_point_uv_mm`, `image_height_mm`, `image_azimuth_deg`, `angle_deg` to the
  plane normal, `stop_offset_mm`, `aim`, `iterations`, `within_declared_aperture`),
  `first_order`, `spot` (pupil rays launched and arrived, and their RMS radius), `lines`
  (the same per spectral line) and `mtf[]`. The spot takes the equal-power rays of the
  declared Gaussian source, as a spot target does; the MTF fills the stop evenly. A beam
  narrower than the stop therefore gives a smaller spot than the MTF shows.
- `minima[]` per frequency: `per_line` (each wavelength) and `all_lines`, with
  `field_grid`, `directions`, `value`, `status` and `limiting_sample`. `CONFIRMED`
  needs every sample to be `EXACT`; otherwise `UNCONFIRMED`, `value` is the minimum
  of the exact samples with `bound: UPPER`, and `missing[]` names each other sample
  and its reason. `metric: per_line_minimum`: a per-line worst case is not a
  spectrally weighted (multispectral) MTF.
- `imaging[]`: each imaging file, its identity and its request. `scope` states what
  is supported.

Exit codes: 0 `COMPLETED` (every point evaluated, every MTF sample exact), 2
`INCOMPLETE` (everything is still written; stdout `mtf_unavailable` counts the MTF
samples without a value by reason, with the Engine's advice), 4 refused, with a JSON
error on stderr.

A CHIEF_RAY_PATH_DIFFERS point meets other surfaces than the on-axis chief ray (it
misses an element, or is reflected): it lies beyond the system's field.

## Four traps of hand-made field points

The reference page `skills/optical-design/tools/field-points/traps.md` (`os-optics-kit skills show field-points
traps.md`) states each with its symptom; the
Engine-side issue is [os-optics#87](https://github.com/JunLin615/os-optics/issues/87).

1. **Shifted, not turned**: the run completes, the image stays near the axis while
   the incidence angle changes, or a model-scope finding appears; nothing says the
   field was not applied.
2. **Turned about the beam's own axis**: the quaternion changes, the result equals
   the 0° field.
3. **The plane's aperture clips the beam**: the point has no arrival (it is under
   `outside_active_area`) and a default imaging request leaves it out silently.
4. **`readings` leaves `quantity_state` at `NOT_COMPUTED`**: the arrivals are there;
   only the plane's power bounds (`plane_bounds`) were not computed.

## Lens records

For an os-optics-lens record, bind facts to the committed Project only:

| Lens | Report |
|---|---|
| `native_project.sha256` | `input.sha256_lf` |
| `configuration_id` | `input.configuration_id` |
| image plane (fixed) | `plane.observation_id`; the pose never changes |
| `field.kind` | `conditions.field_kind` (pass it as `--expect-field-kind`) |
| `field_basis` | the request, e.g. image-height fractions of the image-circle radius along `--azimuth-deg` |
| `sampled_field_fractions` | `conditions.requested` divided by that radius, same order |
| `frequency_lp_mm` | `minima[].frequency_cyc_per_mm` (numerically the same) |
| directions | `minima[].directions` |
| `limiting_sample` | `minima[].all_lines.limiting_sample` |
| spectrum | `conditions.wavelengths_nm` and `line_powers_w` |

The minimum is per line (`per_line_minimum`): a record whose metric is a spectrally
weighted MTF states other conditions. Per-point numbers are Engine-computed, a
minimum over the sampled points is derived from them. `evaluated.derivation` lists
every change from the committed Project.

## Verification

Verified with os-optics 0.15.0:

- **aspheric-lens case** (stop in front of five elements, EFL 49.9967 mm at
  587.5618 nm): the 12.5° chief ray lands 11.0997738 mm from the axis, the height of
  the case's own stop-aimed 12.5° source within 1e-6 mm; f tan(theta) is
  11.0840111 mm (+0.14 %). An 80° request misses the elements
  (`CHIEF_RAY_PATH_DIFFERS`) and leaves the minimum `UNCONFIRMED`. The tangential and
  sagittal MTF equal a direct imaging call with the same request
  (`tests/test_field_points_engine.py`).
- **lenslibrary-528155** (Dagor, f/8, EFL 239.8934 mm): aimed chief rays at 5°,
  17.7° and 26.6° land at 20.98841, 76.58583 and 120.25078 mm, within 0.11 % of
  f tan(theta), on a plane widened from its declared 19.6045 mm radius. The same 5°
  source turned about its own origin and not aimed (`--pivot-mm=-100,0,0`) crosses
  the stop 8.91 mm from its centre and lands at 20.8662 mm (-0.58 %): an unaimed
  chief ray reads as distortion.
- **Yutong P2b** (`--source F0W1`, eleven real image heights 0 to 0.8 of 21.635 mm
  along the sensor diagonal at 587 nm): the solved field angles reproduce the
  record's stop-aimed sources within 2e-4° (6.58848° at 0.1, 42.78214° at 0.8), with
  a chief-ray angle of 14.4153° at 0.8.

## Comparison with the saved P2b evidence

The Lens record's MTF evidence (engine 0.13.0) is a weighted multispectral MTF; `field-points` reports the
MTF of each spectral line. At 40 cycles/mm on the same eleven heights (launch grid 64, refined to 128):

The comparison is the record of the os-optics 0.14.0 run. On os-optics 0.15.0 only the 0.8 height was analysed
again (`--chief-ray-wavelength-nm 587 --wavelengths-nm 486,587,656`): its 0.697 sagittal value at 486 nm, its
tangential 0.832 / 0.878 / 0.827 and the stop offsets of item 4 are reproduced. The other ten heights were not
analysed again, so the minimum over all of them, the count of exact samples and the convergence findings at 0.55
and 0.6 are the 0.14.0 results.

| | value | where |
| --- | --- | --- |
| kit `minima[].all_lines` (`per_line_minimum`) | 0.697, `UNCONFIRMED` upper bound (55 of 66 samples exact) | 0.8, sagittal, 486 nm |
| record `mtf_field_minimum` (complex-OTF sum, weights 1, 1, 1) | 0.723 | 0.8, tangential |
| kit at 0.8, tangential 486 / 587 / 656 nm | 0.832 / 0.878 / 0.827 | |
| record at 0.8, weighted tangential | 0.723 | |

The two are different metrics and are not filed under each other's conditions. The differences:

1. **Metric.** A modulus per line against a complex-OTF sum of three lines; lateral colour and OTF phase are lost
   per line, so neither bounds the other.
2. **Plane.** os-optics 0.14.0 puts each line's MTF on the plane normal to its image-space axis (14.4° from the sensor
   at 0.8); the record uses the sensor plane.
3. **Reference point.** Each line's own centroid; the record combines about one common point.
4. **Aiming.** One source per point, aimed for 587 nm (486 and 656 nm cross the stop 0.16 and 0.07 mm off centre at 0.8); the
   record aims every line.
5. **Weights.** No weighting across lines; the record states equal incident weights.
6. **Sampling and version.** The 0.55 and 0.6 fields are not converged at grid 128, and 0.6 at 486 nm is
   `PUPIL_UNDERSAMPLED`; engine 0.14.0 against 0.13.0.
7. **Kernel.** 0.14.0 uses its vector Debye kernel at this NA (0.22).

The weighted MTF on a stated plane is an Engine capability, requested in
[os-optics#97](https://github.com/JunLin615/os-optics/issues/97); the kit does not combine per-line moduli.

## Reuse from Python

```python
from os_optics_kit import field_points

request = field_points.Request(project="project.json", plane="image_plane", kind="ANGULAR",
                               values=[0.0, 5.0, 10.0], mtf_frequencies=[20.0, 40.0])
report = field_points.run(request, "fp")
report["minima"][0]["all_lines"]
```

`field_points.minima(samples, frequencies, wavelengths, field_grid)` and the
geometry in `os_optics_kit.field_geometry` (turned poses, the conjugate rule, aiming)
are usable on their own.

Related: [os-optics#87](https://github.com/JunLin615/os-optics/issues/87),
`os-optics-kit field`, `os-optics-kit mtf`.
