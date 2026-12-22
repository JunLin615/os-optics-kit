# Optical MTF of an imaging run

[os-optics-kit](../../README.md) · English · [简体中文](../zh-CN/mtf.md)

`os-optics-kit mtf` turns the engine's imaging analysis into an MTF table, a JSON
document and one figure per spectral line or requested spectral sum. The numbers are the engine's
(`os-optics results imaging`, `RunResults.imaging`): the tool reads them, states
their status and draws them; it computes no MTF of its own.

It is the optical MTF only: no pixel aperture, no sampling and no slanted-edge
SFR. A measured SFR is [`os-optics-kit sfr`](sfr.md); a design-side SFR (optical
MTF × pixel aperture) is JunLin615/os-optics#42. There is no PASS/FAIL and no
target here; an MTF floor in a design loop is a constraint of `optimize` and the
[evaluation adapter](evaluation-adapter.md).

## Run

From a saved run (one imaging analysis, in-process):

```bash
os-optics project run project.json --out-dir run
os-optics-kit mtf run --monitor image_plane --request imaging-request.json --out mtf
```

The analysis is kept as `mtf/imaging.json`. You can read a saved analysis without
rerunning the Engine. With `--run`, the analysis must state both `engine_input_hash`
and `run_result_hash`, and both must match the run. Omit `--run` to inspect an
older document with incomplete run identity on its own.

```bash
os-optics results imaging run --monitor image_plane --request imaging-request.json > imaging.json
os-optics-kit mtf --imaging imaging.json --run run --out mtf
```

A run of a Project with configurations holds one run per configuration: name it
with `--configuration ID` (without it the command lists the ids,
`CONFIGURATION_REQUIRED`). `--no-figures` writes the table and the document only
and needs no matplotlib. `--theme presentation|report|FILE` and
`--set KEY=VALUE` (for example `--set language=zh-CN`) style the figures as in
[presentation](presentation.md). The output directory must be new or empty;
`--overwrite` replaces this command's own files in it.

The request is the engine's (`os-optics schema imaging-request`). Two settings
decide whether the table is what you expect:

- `frequencies_cyc_per_mm`: without it every line gets its own axis, 33 points
  from 0 to its cut-off 2 NA/λ, so lines do not share rows.
- `fields`: without it the engine analyses only the sources that reach the
  plane inside its aperture. The tool lists every line the plane clips as
  `OUTSIDE_ACTIVE_AREA` (RUN mode, or `--imaging` with `--run`); name the field
  in `fields` or widen the plane to analyse it.

A fast lens needs a dense `launch_grid`: below it the engine declines the
diffraction MTF (`PUPIL_UNDERSAMPLED`) and the table says so.

## Polychromatic transfer

Check `os-optics schema imaging-request` for `polychromatic` before running a new analysis.
If it is absent, use an [Engine checkout](https://github.com/JunLin615/os-optics)
with that option. With the checkouts side by side, run `python -m pip install -e ../os-optics`
from the Kit root in its environment. Engine 0.18.0 from PyPI supports the default
single-line analysis and refuses the spectral-sum request. Reading a saved analysis with `--imaging` and
`--no-figures` needs only Kit.

From the Kit repository root, save this request as `color.json` for the achromatic lens.
The three weights follow the order of `wavelengths_nm`. Omit `spectral_weights` to use
the relative source powers.

```json
{
  "fields": ["SRC"],
  "polychromatic": true,
  "wavelengths_nm": [486.1327, 587.5618, 656.2725],
  "spectral_weights": [1, 2, 1],
  "frequencies_cyc_per_mm": [0, 10, 20, 40],
  "launch_grid": 40,
  "psf_samples": 128,
  "psf_half_width_um": 80
}
```

```bash
os-optics project run cases/achromatic-imaging/project.json --out-dir run-color
os-optics-kit mtf run-color --monitor image --request color.json --out color --no-figures
os-optics-kit mtf --imaging color/imaging.json --out color-replay --no-figures
```

Use `SRC#poly` explicitly to read the sum. The original `SRC#0`, `SRC#1` and `SRC#2`
keep their own frequency axes and normalizations. The sum has no single wavelength.
Its CSV rows leave that cell empty and give `ABSENT` for the geometric and diffraction-limit
curves. The `mtf.json` entry includes the spectrum, reference line, signed `otf` pairs
`[real, imaginary]`, `sampling` for each launch grid and `absolute_difference` at each
frequency when both grids are resolved. The optional `mtf-SRC-poly.png` uses dashed
lines for the coarser grid. The lower panel shows the absolute differences between
the two grids at each frequency. Inspect the status returned with each sample.

On replay the reader checks the monitor, selected source lines, spectral weights,
frequency axis and finest grid. When the individual complex transfers are stored,
the reader also checks their signed weighted sum. An inconsistent sum returns
`NO_CURVE`. You can still inspect the original single-line curves.

```python
from os_optics_kit import imaging_results as ir

doc = ir.load("color/imaging.json")
mtf = ir.curve(doc, "SRC#poly", "mtf", "tangential")
otf = ir.curve(doc, "SRC#poly", "otf", "tangential")
print(ir.value_at(mtf, 40), ir.otf_at(otf, 40))
print(ir.spectral_sampling(doc, "SRC#poly")["absolute_difference"])
```

A missing requested sum is `POLYCHROMATIC_MISSING`. A declined sum without an axis
appears under `not_analysed` with the Engine reason and grid diagnostics. For example,
`COATING_OUT_OF_RANGE` identifies samples outside the coating data or its published
range. A null sample exceeds the shared Nyquist frequency. Kit never reconstructs a
missing sum from single-line magnitudes.

## Read the results

`mtf.csv` has one row per line × direction × frequency of that line's axis:

| Column | Meaning |
| --- | --- |
| `field` | a spectral line such as `SRC#0` or a spectral sum such as `SRC#poly` |
| `source_id`, `wavelength_nm` | the source and the line's vacuum wavelength |
| `direction` | `tangential` or `sagittal` |
| `frequency_cyc_per_mm` | the engine's frequency, cycles/mm |
| `mtf`, `diffraction_limited_mtf`, `geometric_mtf` | the engine's values, unchanged |
| `*_status` | why a value is there or not (below) |
| `unit` | `1`: MTF is a modulation ratio |

| Status | Value | Meaning |
| --- | --- | --- |
| `KNOWN` | yes | the engine's value |
| `NOT_CONVERGED` | yes | the grid comparison exceeded its tolerance or the coarse grid was unresolved |
| `BEYOND_NYQUIST` | empty | above the PSF map's Nyquist frequency |
| `OUT_OF_MODEL_SCOPE`, `UNKNOWN`, `NOT_COMPUTED` | empty | the engine declines the curve; `mtf.json` has its reason |
| `ABSENT` | empty | the analysis states no such curve |
| `NO_CURVE` | empty | the array or frequency axis is missing, invalid or assigned to the wrong spectral sum |

A declined curve is never written, even when the engine's JSON keeps an array
for it (a geometric MTF outside its regime, the curves of a stand-in pupil).
`os_optics_kit.mtf.read_csv(path)` reads the table back as the same records.

`mtf.json` (schema `os-optics-kit.mtf`, version 1) holds:

- `input`: mode (`run` or `imaging`), run, monitor, configuration, the
  analysis file and its sha256, the request file;
- `identity`: the run's (`RunResults.identity()`: hashes, engine build,
  catalog) and the analysis's (`identity.physical`, request, analysis
  version);
- `conventions`: the rules on this page and the engine's own plane and axes
  text;
- `lines`: per line the wavelength, the image point (`reference` `CENTROID` or
  `CHIEF`, `point_mm`, `image_axis`, `tangential_axis`), the PSF window's light
  share and Nyquist frequency, and every curve with state, reason, model
  basis, convergence and value kind (values only for a usable curve);
- `not_analysed`: fields that are no beam source (`FIELD_NOT_A_BEAM_SOURCE`),
  lines without an arrival (`NO_ARRIVAL`), requested fields or wavelengths that
  gave no line (`NO_LINE`, `WAVELENGTH_NOT_ANALYSED`) and clipped lines
  (`OUTSIDE_ACTIVE_AREA`);
- `counts` and `files`.

Each single-line figure `mtf-<source>-<index>.png` shows tangential and sagittal MTF (solid)
and their diffraction limits (dashed). A curve without values is not drawn and
is named in the figure; an unconverged curve is labelled.

The status is `COMPLETED` (exit 0) when every line's tangential and sagittal
MTF is `KNOWN` and nothing was left out, else `INCOMPLETE` (exit 2, all files
written). Refusals exit 4 with a JSON error on stderr: `BAD_ARGUMENT`,
`OUTPUT_EXISTS`, `IMAGING_INVALID`, `MONITOR_NOT_FOUND`,
`CONFIGURATION_REQUIRED`, `IMAGING_RUN_MISMATCH`, `RUN_UNREADABLE`,
`ANALYSIS_REFUSED` (with the engine's `engine_code`), `PLOT_EXTRA_MISSING`.

## Conventions

- The engine uses the configured source wavefront. A finite-distance geometric
  aperture analysis does not change that wavefront.
- Single-line MTF(0) equals the light share inside the PSF window. For `#poly`
  the engine normalizes each line to unit DC, retains its phase on the shared
  image plane, adds the weighted complex OTFs and then takes the magnitude.
  This preserves lateral colour. Both results exclude pixel response.
- The PSF and MTF lie on the plane normal to the line's image-space axis through
  its reference point, not on a tilted detector. Tangential is the image
  plane's normal projected on that plane; on axis it is the plane's u axis.

## Verification

Recorded with os-optics 0.15.0. The sonnar-telephoto-lens case (85 mm, f/2.4,
0°, 7° and 14° fields at 587.56 nm, the case's request):

| Line | Direction | MTF 20 | MTF 40 | MTF 100 | Diffraction limit 40 | Geometric MTF |
| --- | --- | --- | --- | --- | --- | --- |
| SRC0#0 (0°) | T | 0.9015 | 0.7039 | 0.0995 | 0.9267 | `OUT_OF_MODEL_SCOPE` |
| SRC1#0 (7°) | T | 0.6699 | 0.3491 | 0.1069 | 0.9266 | 0.3188 at 40 |
| SRC1#0 (7°) | S | 0.3762 | 0.0597 | 0.0240 | 0.9260 | 0.0624 at 40 |
| SRC2#0 (14°) | T | 0.7158 | 0.5533 | 0.3352 | 0.8680 | `OUT_OF_MODEL_SCOPE` |

The tables equal the engine's arrays value for value (tests on the saved
analysis `tests/data/mtf-sonnar-imaging.json`). On the achromatic-imaging case (its
request, three lines on axis) the command's 24 MTF values equal the case's
recorded `data/snapshot.json` exactly, for example 0.6891 / 0.6323 / 0.5889 at
40 cycles/mm for 486 / 588 / 656 nm. The case figure scripts of
sonnar-telephoto-lens, aspheric-lens and midwave-infrared-imager now run the
analysis in-process and read it through the same reader, and redraw their
recorded figures byte for byte. An engine test runs the command once on the
achromatic-imaging Project and checks that exactly one analysis runs, that the
table equals a direct `RunResults.imaging` call, that a rerun from the saved
`imaging.json` gives the same table and that a tampered document is refused.

## Reuse from Python

```python
from os_optics_kit import imaging_results, mtf

document = mtf.imaging_of("run", "image_plane", {"frequencies_cyc_per_mm": [10, 20, 40]})
for row in mtf.rows(document):          # the mtf.csv records
    print(row["field"], row["direction"], row["frequency_cyc_per_mm"], row["mtf"], row["mtf_status"])
curve = imaging_results.curve(document, "SRC#0", "mtf", "tangential")
imaging_results.value_at(curve, 20.0)   # (value, status): a frequency of the line's own axis
```

`imaging_of(run, monitor, request, saved=FILE)` reads a saved analysis and
checks it against the run instead of running one; `mtf.analyse(out_dir, ...)`
is the whole command.

Related: JunLin615/os-optics-kit#31, JunLin615/os-optics#42.
